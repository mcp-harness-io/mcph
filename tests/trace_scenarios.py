"""The sessions that the golden files record, written with a fixed clock."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from mcph.trace import Redactor, TraceWriter, Upstream

C2S = "client_to_server"
S2C = "server_to_client"


class Ticks:
    """A wall clock and a monotonic timer that move forward 10 ms every time they are read."""

    def __init__(self) -> None:
        self._wall = datetime(2026, 11, 30, 10, 15, 3, 412000, tzinfo=UTC)
        self._mono = 100.0

    def now(self) -> datetime:
        self._wall += timedelta(milliseconds=10)
        return self._wall

    def monotonic(self) -> float:
        self._mono += 0.01
        return self._mono


def writer(path: Path, ticks: Ticks, *, upstream: Upstream | None = None, **options) -> TraceWriter:
    if "upstreams" not in options:
        upstream = upstream or Upstream(transport="stdio", command=["uv", "run", "python", "src/server.py"])
    return TraceWriter(
        path,
        proxy_mode=options.pop("proxy_mode", "passthrough"),
        upstream=upstream,
        session_id="20261130T101503Z-3f9a1c",
        clock=ticks.now,
        monotonic=ticks.monotonic,
        mcph_version="0.0.0-test",
        **options,
    )


def write_basic(path: Path, ticks: Ticks) -> None:
    """A whole session: handshake, tools, an error, a server request, garbage and a batch."""
    with writer(path, ticks) as trace:
        trace.message(C2S, '{"jsonrpc":"2.0","id":0,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"demo-client","version":"1.0"}}}')
        trace.message(S2C, '{"jsonrpc":"2.0","id":0,"result":{"protocolVersion":"2025-11-25","capabilities":{"tools":{}},"serverInfo":{"name":"orders","version":"1.2.3"}}}')
        trace.message(C2S, '{"jsonrpc":"2.0","method":"notifications/initialized"}')
        trace.message(C2S, '{"jsonrpc":"2.0","id":1,"method":"tools/list"}')
        trace.message(S2C, '{"jsonrpc":"2.0","id":1,"result":{"tools":[{"name":"get_order","inputSchema":{"type":"object","properties":{"order_id":{"type":"integer"}},"required":["order_id"]}}]}}')
        trace.message(C2S, '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"get_order","arguments":{"order_id":7},"_meta":{"progressToken":"p1"}}}')
        trace.message(S2C, '{"jsonrpc":"2.0","method":"notifications/progress","params":{"progressToken":"p1","progress":0.5}}')
        trace.message(S2C, '{"jsonrpc":"2.0","id":"srv-1","method":"sampling/createMessage","params":{"messages":[],"maxTokens":100}}')
        trace.message(C2S, '{"jsonrpc":"2.0","id":"srv-1","result":{"role":"assistant","content":{"type":"text","text":"ok"},"model":"m"}}')
        trace.message(S2C, '{"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"Zażółć gęślą jaźń ☃"}]}}')
        trace.message(C2S, '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"unknown_tool","arguments":{}}}')
        trace.message(S2C, '{"jsonrpc":"2.0","id":3,"error":{"code":-32602,"message":"Unknown tool: unknown_tool"}}')
        trace.message(S2C, "starting up... (a log line on stdout)")
        trace.message(C2S, '[{"jsonrpc":"2.0","id":4,"method":"ping"},{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":9}}]')
        trace.end(exit_code=0)


def write_redacted(path: Path, ticks: Ticks) -> None:
    """Frames with secrets in them, and a command line that has one too."""
    upstream = Upstream(transport="stdio", command=["server", "--token", "s3cr3t-value-123"])
    with writer(path, ticks, upstream=upstream, redactor=Redactor(["s3cr3t-value-123"])) as trace:
        trace.message(C2S, '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"fetch","arguments":{"Authorization":"Bearer abc.def.ghi","note":"call with s3cr3t-value-123 please","api_key":"k-1234567890","maxTokens":100}}}')
        trace.message(S2C, '{"jsonrpc":"2.0","id":1,"result":{"access_token":"x-token-value","token_type":"bearer","text":"Bearer zzz.yyy then eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abc-def"}}')
        trace.message(S2C, "log: Bearer qqq123 was rejected")
        trace.message(C2S, '{"jsonrpc":"2.0","method":"notifications/progress","params":{"progressToken":"keep-me","progress":1}}')
        trace.end(exit_code=0)


def write_unredacted(path: Path, ticks: Ticks) -> None:
    """The same kind of secrets with redaction turned off: nothing is hidden, the header says so."""
    with writer(path, ticks, redactor=Redactor(enabled=False)) as trace:
        trace.message(C2S, '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"fetch","arguments":{"api_key":"k-1234567890"}}}')
        trace.end(exit_code=0)


def write_gateway(path: Path, ticks: Ticks) -> None:
    """A gateway, its two servers and a client.

    The frames with a ``server`` are the gateway's conversation with that server, the frames without one are
    the client's conversation with the gateway. Each conversation has its own ids (all of them use 1, 2 and 3
    here), and a response is paired with the request of its own conversation.
    """
    servers = [
        Upstream(transport="stdio", name="orders", command=["uv", "run", "python", "orders.py"]),
        Upstream(transport="http", name="billing", url="https://billing.example/mcp"),
    ]
    initialize = '{"jsonrpc":"2.0","id":0,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"mcph-gateway","version":"0.0.0-test"}}}'
    with writer(path, ticks, upstreams=servers, namespace_tools=True, proxy_mode="reserialized") as trace:
        # as the gateway starts: a session with each server, and a count of its tools
        for name in ("orders", "billing"):
            trace.message(C2S, initialize, server=name)
            trace.message(S2C, '{"jsonrpc":"2.0","id":0,"result":{"protocolVersion":"2025-06-18","capabilities":{"tools":{}},"serverInfo":{"name":"' + name + '","version":"1.0"}}}', server=name)
            trace.message(C2S, '{"jsonrpc":"2.0","method":"notifications/initialized"}', server=name)
        trace.message(C2S, '{"jsonrpc":"2.0","id":1,"method":"tools/list"}', server="orders")
        trace.message(C2S, '{"jsonrpc":"2.0","id":1,"method":"tools/list"}', server="billing")
        trace.message(S2C, '{"jsonrpc":"2.0","id":1,"result":{"tools":[{"name":"get_order","inputSchema":{"type":"object"}}]}}', server="orders")
        trace.message(S2C, '{"jsonrpc":"2.0","id":1,"result":{"tools":[{"name":"get_order","inputSchema":{"type":"object"}},{"name":"pay","inputSchema":{"type":"object"}}]}}', server="billing")
        # a client comes: its conversation has no server, and its ids are its own
        trace.message(C2S, '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"demo-client","version":"1.0"}}}')
        trace.message(S2C, '{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-06-18","capabilities":{"tools":{}},"serverInfo":{"name":"mcph","version":"0.0.0-test"}}}')
        trace.message(C2S, '{"jsonrpc":"2.0","method":"notifications/initialized"}')
        # it asks for the tools: the gateway asks both servers (the id 2 is theirs, too) and answers with the merged list
        trace.message(C2S, '{"jsonrpc":"2.0","id":2,"method":"tools/list"}')
        trace.message(C2S, '{"jsonrpc":"2.0","id":2,"method":"tools/list"}', server="orders")
        trace.message(C2S, '{"jsonrpc":"2.0","id":2,"method":"tools/list"}', server="billing")
        trace.message(S2C, '{"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"get_order","inputSchema":{"type":"object"}}]}}', server="orders")
        trace.message(S2C, '{"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"get_order","inputSchema":{"type":"object"}},{"name":"pay","inputSchema":{"type":"object"}}]}}', server="billing")
        trace.message(S2C, '{"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"orders_get_order","inputSchema":{"type":"object"}},{"name":"billing_get_order","inputSchema":{"type":"object"}},{"name":"billing_pay","inputSchema":{"type":"object"}}]}}')
        # it calls billing_pay: the server knows the tool by its own name
        trace.message(C2S, '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"billing_pay","arguments":{"amount":5}}}')
        trace.message(C2S, '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"pay","arguments":{"amount":5}}}', server="billing")
        trace.message(S2C, '{"jsonrpc":"2.0","id":3,"result":{"content":[{"type":"text","text":"paid 5"}]}}', server="billing")
        trace.message(S2C, '{"jsonrpc":"2.0","id":3,"result":{"content":[{"type":"text","text":"paid 5"}]}}')
        trace.end()


def write_discover(path: Path, ticks: Ticks) -> None:
    """A session of the newer revision of the protocol: there is no ``initialize``. The client says who it is
    and which version it speaks in the ``_meta`` of every request, and the server says who it is in the
    ``_meta`` of every answer."""
    asking = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "demo-client", "version": "1.0"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    answering = {"io.modelcontextprotocol/serverInfo": {"name": "orders", "version": "1.2.3"}}

    def send(direction: str, frame: dict) -> None:
        trace.message(direction, json.dumps(frame, separators=(",", ":")))

    def ask(id: int | str, method: str, **params) -> None:
        send(C2S, {"jsonrpc": "2.0", "id": id, "method": method, "params": {**params, "_meta": asking}})

    def answer(id: int, **result) -> None:
        send(S2C, {"jsonrpc": "2.0", "id": id, "result": {**result, "_meta": answering, "resultType": "complete"}})

    schema = {"type": "object", "properties": {"order_id": {"type": "integer"}}, "required": ["order_id"]}
    with writer(path, ticks) as trace:
        ask(1, "server/discover")
        answer(1, supportedVersions=["2026-07-28"], capabilities={"tools": {"listChanged": True}}, ttlMs=0)
        # a stream for notifications: the request is answered when the stream ends, which is when the session does
        ask("listen:0", "subscriptions/listen", notifications={"toolsListChanged": True})
        send(S2C, {"jsonrpc": "2.0", "method": "notifications/subscriptions/acknowledged", "params": {"notifications": {"toolsListChanged": True}, "_meta": answering}})
        ask(2, "tools/list")
        answer(2, tools=[{"name": "get_order", "description": "Look up an order.", "inputSchema": schema}])
        ask(3, "tools/call", name="get_order", arguments={"order_id": 7})
        answer(3, content=[{"type": "text", "text": "order 7: shipped"}], isError=False)
        ask(4, "tools/call", name="get_order", arguments={"order_id": 0})
        answer(4, content=[{"type": "text", "text": "no order 0"}], isError=True)
        trace.end(exit_code=0)


def write_cut_short(path: Path, ticks: Ticks) -> TraceWriter:
    """A session that stops without session_end, as after a crash. The writer is still open."""
    trace = writer(path, ticks)
    trace.start()
    trace.message(C2S, '{"jsonrpc":"2.0","id":0,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"demo-client","version":"1.0"}}}')
    trace.message(S2C, '{"jsonrpc":"2.0","id":0,"result":{"protocolVersion":"2025-11-25","capabilities":{},"serverInfo":{"name":"orders","version":"1.2.3"}}}')
    return trace


SCENARIOS = {
    "session_basic": write_basic,
    "session_discover": write_discover,
    "session_gateway": write_gateway,
    "session_redacted": write_redacted,
    "session_unredacted": write_unredacted,
}
