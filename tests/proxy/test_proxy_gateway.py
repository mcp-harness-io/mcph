"""The gateway: every server behind one MCP endpoint, tried with servers that live in the test.

The servers are real FastMCP servers (or scripts that say exactly what a test needs) on memory
streams, and the client is FastMCP's own, so what is tried is the gateway as a client of a
server would meet it, with no process to start. The end-to-end tests run the real thing.
"""

import asyncio
import contextlib
import errno
import json
import logging
import os
import select
import signal
import sys
import threading
from contextlib import AsyncExitStack

import anyio
import httpx2
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from gateway_servers import FakeRecorder, Peer, in_process, refusing, scripted, server_with_everything
from mcp.shared.exceptions import MCPError
from mcp_types import CONNECTION_CLOSED
from threads import wait_for_threads

from mcph.proxy import gateway as gateway_module
from mcph.proxy import listener as listener_module
from mcph.proxy.gateway import (
    GatewayError,
    RecordingTransport,
    _reason,
    http_streams,
    open_gateway,
    run_http,
    run_stdio,
    said_by_mcph,
    serve_stdio,
    server_part_problem,
)
from mcph.proxy.listener import bind, listen_options

TIMEOUT = 30.0


def run(scenario, seconds: float = TIMEOUT):
    return asyncio.run(asyncio.wait_for(scenario(), seconds))


async def names_of(client: Client) -> list[str]:
    return sorted(tool.name for tool in await client.list_tools())


async def text_of(client: Client, tool: str) -> str:
    return (await client.call_tool(tool, {})).content[0].text


# --- the extra that the gateway comes with -----------------------------------------------------------------------


def test_the_gateway_can_run_when_fastmcps_server_part_is_installed():
    assert server_part_problem() is None


@pytest.mark.parametrize("module", ["fastmcp.server.server", "fastmcp.server.context", "fastmcp.server.providers.proxy"])
def test_without_fastmcps_server_part_the_gateway_says_how_to_install_the_extra(monkeypatch, module):
    # what an install without the gateway extra looks like: these modules cannot be imported
    monkeypatch.setitem(sys.modules, module, None)

    assert server_part_problem() == (
        "--gateway needs FastMCP's server part, which cannot be loaded here: install the gateway extra "
        "with pip install 'mcph[gateway]' (or run mcph with uvx --from 'mcph[gateway]' mcph ...)"
    )


# --- servers that say odd things --------------------------------------------------------------------------------


async def never_answers(peer: Peer) -> None:
    await asyncio.sleep(60)


async def has_no_tools(peer: Peer) -> None:
    """A server that does not know ``tools/list``: it says so for every request."""
    await peer.handshake()
    while True:
        await peer.refuse(await peer.next())


async def cannot_list(peer: Peer) -> None:
    await peer.handshake({"tools": {}})
    await peer.refuse(await peer.next(), -32603, "the index is corrupt")


async def hangs_up_when_asked_again(peer: Peer) -> None:
    await peer.handshake({"tools": {}})
    await peer.answer(await peer.next(), {"tools": [{"name": "ping", "inputSchema": {"type": "object"}}]})
    await peer.next()
    peer.hang_up()
    await asyncio.sleep(60)


# --- what went wrong, in a sentence -------------------------------------------------------------------------


def wrapped(message: str, cause: BaseException) -> RuntimeError:
    """What FastMCP raises when it cannot connect: its own message, with the real reason as the cause."""
    try:
        raise RuntimeError(message) from cause
    except RuntimeError as error:
        return error


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (MCPError(-32603, "the index is corrupt"), "the index is corrupt"),
        (MCPError(CONNECTION_CLOSED, "Connection closed"), "it closed the connection before it was ready"),
        (MCPError(CONNECTION_CLOSED, "mcph proxy: cannot reach http://x"), "cannot reach http://x"),
        (
            MCPError(-32000, "mcph proxy: cannot reach http://x: ConnectError"),
            "cannot reach http://x: ConnectError",  # mcph's own words are not said twice
        ),
        (
            FileNotFoundError(errno.ENOENT, "No such file or directory", "no-such-command"),
            "cannot start 'no-such-command': No such file or directory",
        ),
        (
            PermissionError(errno.EACCES, "Permission denied", "/opt/server"),
            "cannot start '/opt/server': Permission denied",
        ),
        (TimeoutError(), "did not answer in time"),
        (RuntimeError("boom"), "RuntimeError: boom"),
        (ExceptionGroup("several", [ValueError("the first"), KeyError("the second")]), "ValueError: the first"),
        (
            wrapped("Client failed to connect: x", FileNotFoundError(errno.ENOENT, "No such file", "nope")),
            "cannot start 'nope': No such file",
        ),
        (
            wrapped(
                "Client failed to connect: Failed to initialize server session",
                wrapped("Failed to initialize server session", TimeoutError()),
            ),
            "did not answer in time",
        ),
        (RuntimeError("Client failed to connect: nothing is behind it"), "RuntimeError: Client failed to connect: nothing is behind it"),
    ],
)
def test_what_went_wrong_with_a_server_is_said_in_a_sentence(error, expected):
    assert _reason(error) == expected


# --- the servers behind one endpoint -------------------------------------------------------------------------


def test_every_server_is_listed_under_its_own_name_and_a_call_goes_to_the_server_it_belongs_to():
    events, logs, recorder = [], [], FakeRecorder()

    async def scenario():
        async with AsyncExitStack() as stack:
            gateway = await open_gateway(
                stack,
                [
                    in_process("orders", "get_order", "list_orders", events=events),
                    in_process("billing", "get_order", "pay", events=events),
                ],
                recorder,
                log=logs.append,
                timeout=5,
            )
            async with Client(gateway) as client:
                listed = await names_of(client)
                answers = [await text_of(client, name) for name in ("orders_get_order", "billing_get_order", "billing_pay")]
        return listed, answers

    listed, answers = run(scenario)

    assert listed == ["billing_get_order", "billing_pay", "orders_get_order", "orders_list_orders"]
    assert answers == ["get_order of orders", "get_order of billing", "pay of billing"]
    assert logs == ["mcph proxy: the gateway serves orders (2 tools), billing (2 tools)"]
    assert sorted(events[:2]) == ["opened billing", "opened orders"]  # both open before anything is served
    assert sorted(events[2:]) == ["closed billing", "closed orders"]  # and both are closed at the end


def test_resources_templates_and_prompts_get_the_name_of_their_server_too_and_are_routed():
    async def scenario():
        async with AsyncExitStack() as stack:
            gateway = await open_gateway(
                stack,
                [
                    in_process("orders", server=server_with_everything("orders")),
                    in_process("billing", server=server_with_everything("billing")),
                ],
                None,
                log=print,
                timeout=5,
            )
            async with Client(gateway) as client:
                return (
                    sorted(str(resource.uri) for resource in await client.list_resources()),
                    sorted(template.uri_template for template in await client.list_resource_templates()),
                    sorted(prompt.name for prompt in await client.list_prompts()),
                    (await client.read_resource("data://orders/items"))[0].text,
                    (await client.read_resource("data://billing/item/7"))[0].text,
                    (await client.get_prompt("billing_greet", {"who": "Ada"})).messages[0].content.text,
                )

    resources, templates, prompts, read, read_template, prompt = run(scenario)

    assert resources == ["data://billing/items", "data://orders/items"]  # the server comes after the scheme
    assert templates == ["data://billing/item/{item_id}", "data://orders/item/{item_id}"]
    assert prompts == ["billing_greet", "orders_greet"]
    assert (read, read_template) == ("items of orders", "item 7 of billing")
    assert prompt == "Hello Ada, from billing"


def test_a_server_is_called_by_its_own_name_for_the_tool_not_the_one_the_client_uses():
    recorder = FakeRecorder()

    async def scenario():
        async with AsyncExitStack() as stack:
            gateway = await open_gateway(
                stack, [in_process("orders", "get_order"), in_process("billing", "get_order")], recorder, log=print, timeout=5
            )
            async with Client(gateway) as client:
                await text_of(client, "billing_get_order")

    run(scenario)

    [call] = [json.loads(frame) for server, way, frame in recorder.frames if '"tools/call"' in frame and way == "client_to_server"]
    assert call["params"]["name"] == "get_order"
    assert recorder.methods("billing", "client_to_server").count("tools/call") == 1
    assert recorder.methods("orders", "client_to_server").count("tools/call") == 0


def test_each_server_has_one_session_for_the_whole_run_however_many_clients_come_and_go():
    recorder = FakeRecorder()

    async def scenario():
        async with AsyncExitStack() as stack:
            gateway = await open_gateway(
                stack, [in_process("orders", "get_order"), in_process("billing", "pay")], recorder, log=print, timeout=5
            )
            for _ in range(2):  # two clients, one after the other, each with calls of its own
                async with Client(gateway) as client:
                    await text_of(client, "orders_get_order")
                    await text_of(client, "billing_pay")

    run(scenario)

    for server in ("orders", "billing"):
        sent = recorder.methods(server, "client_to_server")
        assert sent.count("initialize") == 1, f"{server}: a new session was opened (that would be a new process)"
        assert sent.count("notifications/initialized") == 1
        assert sent.count("tools/call") == 2


def test_the_traffic_with_each_server_is_recorded_in_both_directions_tagged_with_the_server():
    recorder = FakeRecorder()

    async def scenario():
        async with AsyncExitStack() as stack:
            gateway = await open_gateway(stack, [in_process("orders", "get_order")], recorder, log=print, timeout=5)
            async with Client(gateway) as client:
                await text_of(client, "orders_get_order")

    run(scenario)

    assert {server for server, _, _ in recorder.frames} == {"orders"}
    assert {way for _, way, _ in recorder.frames} == {"client_to_server", "server_to_client"}
    answered = [json.loads(frame) for _, way, frame in recorder.frames if way == "server_to_client"]
    assert any(message.get("result", {}).get("serverInfo", {}).get("name") == "orders" for message in answered)
    assert any("get_order of orders" in json.dumps(message) for message in answered)


def test_without_prefixes_the_names_are_the_servers_own_and_the_first_server_wins_which_is_said_once():
    logs = []

    async def scenario():
        with said_by_mcph(logs.append):
            async with AsyncExitStack() as stack:
                gateway = await open_gateway(
                    stack,
                    [in_process("orders", "get_order", "list_orders"), in_process("billing", "get_order", "pay")],
                    None,
                    namespace_tools=False,
                    log=logs.append,
                    timeout=5,
                )
                async with Client(gateway) as client:
                    first = await names_of(client)
                    again = await names_of(client)  # FastMCP complains at every listing; mcph said it once
                    answer = await text_of(client, "get_order")
        return first, again, answer

    first, again, answer = run(scenario)

    assert first == again == ["get_order", "list_orders", "pay"]
    assert answer == "get_order of orders"
    assert logs == [
        "mcph proxy: the tool get_order of billing is hidden by the one of orders "
        "(without prefixes the first server of mcph.yaml wins)",
        "mcph proxy: the gateway serves orders (2 tools), billing (2 tools)",
    ]


def test_a_server_without_tools_has_none_and_the_gateway_goes_on():
    logs = []

    async def scenario():
        async with AsyncExitStack() as stack:
            gateway = await open_gateway(
                stack, [in_process("orders", "get_order"), scripted("legacy", has_no_tools)], None, log=logs.append, timeout=5
            )
            async with Client(gateway) as client:
                return await names_of(client)

    assert run(scenario) == ["orders_get_order"]
    assert logs == ["mcph proxy: the gateway serves orders (1 tool), legacy (0 tools)"]


# --- servers that cannot be reached ---------------------------------------------------------------------------


def test_a_server_that_cannot_be_started_stops_the_gateway_naming_it_and_closes_the_others():
    events = []
    broken = refusing("broken", FileNotFoundError(errno.ENOENT, "No such file or directory", "no-such-command"), after=0.5)

    async def scenario():
        try:
            async with AsyncExitStack() as stack:
                await open_gateway(
                    stack, [in_process("orders", "get_order", events=events), broken], None, log=print, timeout=5
                )
        except GatewayError as stopped:
            return str(stopped), list(events)  # what had happened by the time it was raised

    message, by_then = run(scenario)

    assert message == "the server 'broken': cannot start 'no-such-command': No such file or directory"
    assert by_then == ["opened orders", "closed orders"]  # it was up, and was closed before the error came out


def test_every_server_that_cannot_be_reached_is_named():
    async def scenario():
        async with AsyncExitStack() as stack:
            await open_gateway(
                stack,
                [
                    refusing("first", FileNotFoundError(errno.ENOENT, "No such file or directory", "one")),
                    refusing("second", FileNotFoundError(errno.ENOENT, "No such file or directory", "two")),
                ],
                None,
                log=print,
                timeout=5,
            )

    with pytest.raises(GatewayError) as stopped:
        run(scenario)

    assert sorted(str(stopped.value).split("; ")) == [
        "the server 'first': cannot start 'one': No such file or directory",
        "the server 'second': cannot start 'two': No such file or directory",
    ]


def test_a_server_that_does_not_answer_the_handshake_in_time_is_named_and_stopped():
    events = []

    async def scenario():
        try:
            async with AsyncExitStack() as stack:
                await open_gateway(
                    stack,
                    [in_process("orders", "get_order", events=events), scripted("slow", never_answers, events=events)],
                    None,
                    log=print,
                    timeout=0.5,
                )
        except GatewayError as stopped:
            return str(stopped), list(events)

    message, by_then = run(scenario)

    assert message == "the server 'slow': did not answer in time"
    assert sorted(by_then) == ["closed orders", "closed slow", "opened orders", "opened slow"]


def test_a_server_that_cannot_list_its_tools_stops_the_gateway_naming_it_and_closes_what_was_open():
    events = []

    async def scenario():
        try:
            async with AsyncExitStack() as stack:
                await open_gateway(
                    stack,
                    [in_process("orders", "get_order", events=events), scripted("index", cannot_list, events=events)],
                    None,
                    log=print,
                    timeout=5,
                )
        except GatewayError as stopped:
            return str(stopped), list(events)

    message, by_then = run(scenario)

    assert message == "the server 'index': the index is corrupt"
    assert sorted(by_then) == ["closed index", "closed orders", "opened index", "opened orders"]


def test_a_server_that_hangs_up_while_the_gateway_runs_is_said_once_and_the_others_go_on():
    logs = []

    async def scenario():
        with said_by_mcph(logs.append):
            async with AsyncExitStack() as stack:
                gateway = await open_gateway(
                    stack,
                    [in_process("orders", "get_order"), scripted("fragile", hangs_up_when_asked_again)],
                    None,
                    log=logs.append,
                    timeout=5,
                )
                async with Client(gateway) as client:
                    await names_of(client)  # the server hangs up when asked this the second time
                    await names_of(client)
                    return await names_of(client), await text_of(client, "orders_get_order")

    listed, answer = run(scenario)

    assert listed == ["orders_get_order"] and answer == "get_order of orders"
    assert logs.count("mcph proxy: the connection to the server 'fragile' has ended") == 1


def test_leaving_the_gateway_is_not_reported_as_a_connection_that_ended():
    logs = []

    async def scenario():
        async with AsyncExitStack() as stack:
            gateway = await open_gateway(stack, [in_process("orders", "get_order")], None, log=logs.append, timeout=5)
            async with Client(gateway) as client:
                await names_of(client)

    run(scenario)

    assert logs == ["mcph proxy: the gateway serves orders (1 tool)"]


def test_the_transport_says_which_server_it_is_for():
    assert repr(RecordingTransport(in_process("orders"), None)) == "<RecordingTransport(orders)>"


def test_something_in_the_stream_that_is_not_a_message_is_not_recorded():
    recorder = FakeRecorder()
    transport = RecordingTransport(in_process("orders", "get_order"), recorder)

    transport._record("server_to_client")(ValueError("a line that did not parse"))

    assert recorder.frames == []


def test_nothing_is_recorded_without_a_recorder_and_the_gateway_works_the_same():
    async def scenario():
        async with AsyncExitStack() as stack:
            gateway = await open_gateway(stack, [in_process("orders", "get_order")], None, log=print, timeout=5)
            async with Client(gateway) as client:
                return await text_of(client, "orders_get_order")

    assert run(scenario) == "get_order of orders"


# --- the connection to an http server ----------------------------------------------------------------------------


class FakeHttpTransport:
    """Stands in for the SDK's Streamable HTTP transport, which gives three things."""

    opened: list[tuple[str, object]] = []

    def __init__(self, url, http_client):
        self.opened.append((url, http_client))

    async def __aenter__(self):
        return ("read", "write", lambda: "session-id")

    async def __aexit__(self, *exc):
        return None


class FakeHttpClient:
    def __init__(self):
        self.closed = False

    async def aclose(self):
        self.closed = True


@pytest.mark.parametrize("fails", [False, True])
def test_the_http_connection_gives_the_two_streams_and_closes_its_client_at_the_end(monkeypatch, fails):
    FakeHttpTransport.opened = []
    monkeypatch.setattr(gateway_module, "streamable_http_client", FakeHttpTransport)
    client = FakeHttpClient()
    seen = {}

    async def scenario():
        try:
            async with http_streams("http://x/mcp", client) as streams:
                seen["streams"] = streams
                assert not client.closed  # it is needed while the session lasts
                if fails:
                    raise RuntimeError("the session broke")
        except RuntimeError:
            seen["failed"] = True

    run(scenario)

    assert seen["streams"] == ("read", "write")  # the third thing, the session id, is not needed
    assert FakeHttpTransport.opened == [("http://x/mcp", client)]
    assert client.closed and seen.get("failed", False) is fails


# --- what FastMCP and the SDK report -----------------------------------------------------------------------------


def state_of_the_loggers():
    return {
        name: (list(logging.getLogger(name).handlers), logging.getLogger(name).propagate, logging.getLogger(name).level)
        for name in ("fastmcp", "mcp")
    }


@pytest.fixture
def debug_loggers():
    """The loggers at a level that is not the one the gateway sets, so that putting it back is something to see."""
    saved = {name: logging.getLogger(name).level for name in ("fastmcp", "mcp")}
    for name in saved:
        logging.getLogger(name).setLevel(logging.DEBUG)
    yield
    for name, level in saved.items():
        logging.getLogger(name).setLevel(level)


def test_what_the_libraries_report_is_said_the_way_mcph_says_things_and_put_back_afterwards(debug_loggers):
    lines = []
    before = state_of_the_loggers()

    with said_by_mcph(lines.append):
        logging.getLogger("fastmcp.server").warning("it is %s", "odd")
        logging.getLogger("mcp.client").error("it broke  \n")
        logging.getLogger("fastmcp.server").info("nobody needs to know")
        logging.getLogger("fastmcp.server").warning("Duplicate list_tools component 'tool:x@' from provider")

    assert lines == ["mcph proxy: it is odd", "mcph proxy: it broke"]
    assert state_of_the_loggers() == before


def test_the_loggers_are_put_back_when_the_gateway_fails():
    before = state_of_the_loggers()

    with pytest.raises(RuntimeError), said_by_mcph(lambda line: None):
        raise RuntimeError("boom")

    assert state_of_the_loggers() == before


# --- a client on stdio -------------------------------------------------------------------------------------------


class Talk:
    """A client that talks JSON lines over a pair of pipes, with blocking calls (for a thread of its own)."""

    def __init__(self, write_fd: int, read_fd: int) -> None:
        self._write_fd, self._read_fd, self._buffer = write_fd, read_fd, b""

    def send(self, message: dict) -> None:
        os.write(self._write_fd, json.dumps(message).encode() + b"\n")

    def send_raw(self, line: bytes) -> None:
        os.write(self._write_fd, line + b"\n")

    def request(self, identifier: int, method: str, params: dict | None = None) -> dict:
        self.send({"jsonrpc": "2.0", "id": identifier, "method": method, **({"params": params} if params else {})})
        while True:
            line = self._line()
            reply = json.loads(line)
            if reply.get("id") == identifier:
                return reply

    def _line(self) -> bytes:
        while b"\n" not in self._buffer:
            ready, _, _ = select.select([self._read_fd], [], [], 20)
            assert ready, "the gateway did not answer in time"
            chunk = os.read(self._read_fd, 65536)
            assert chunk, "the gateway ended its output"
            self._buffer += chunk
        line, _, self._buffer = self._buffer.partition(b"\n")
        return line

    def handshake(self) -> dict:
        reply = self.request(
            1,
            "initialize",
            {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "unit", "version": "0"}},
        )
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return reply


@pytest.fixture
def pipes(monkeypatch):
    """The two pipes between a client and the gateway; ends are closed the way that keeps threads off other tests' pipes."""
    monkeypatch.setattr(gateway_module, "_SIGNALS", [signal.SIGUSR1])
    proxy_in, client_writes = os.pipe()
    client_reads, proxy_out = os.pipe()
    ends = {"client_writes": client_writes, "client_reads": client_reads, "proxy_in": proxy_in, "proxy_out": proxy_out}

    class Pipes:
        fd_in, fd_out = proxy_in, proxy_out
        talk = Talk(client_writes, client_reads)

        def close(self, name: str) -> None:
            fd = ends.pop(name, None)
            if fd is not None:
                os.close(fd)

    pipes = Pipes()
    yield pipes
    pipes.close("client_writes")
    pipes.close("client_reads")
    if wait_for_threads("mcph-client-"):  # see threads.py
        pipes.close("proxy_in")
        pipes.close("proxy_out")


def drive(pipes, conversation, ending: str) -> tuple[threading.Thread, dict]:
    """Run ``conversation(talk)`` in a thread, then end it: the client leaves (``close``) or a signal comes."""
    seen: dict = {}

    def target() -> None:
        try:
            conversation(pipes.talk, seen)
        except BaseException as exc:  # noqa: BLE001  whatever happens, the gateway must be told to end
            seen["error"] = exc
        finally:
            if ending == "close":
                pipes.close("client_writes")
            else:
                os.kill(os.getpid(), signal.SIGUSR1)

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread, seen


def conversation_of(recorder: FakeRecorder, server: str | None) -> list[tuple[str, dict]]:
    """What passed in one conversation, as ``(direction, message)``: with a server, or (``None``) with the client."""
    return [(way, json.loads(frame)) for name, way, frame in recorder.frames if name == server and frame.startswith("{")]


def position(recorder: FakeRecorder, server: str | None, direction: str, text: str) -> int:
    """Where in the recording the first frame of a conversation in that direction that holds ``text`` is."""
    return next(i for i, (name, way, frame) in enumerate(recorder.frames) if (name, way) == (server, direction) and text in frame)


def converse(talk: Talk, seen: dict) -> None:
    talk.handshake()
    seen["tools"] = sorted(tool["name"] for tool in talk.request(2, "tools/list")["result"]["tools"])
    seen["call"] = talk.request(3, "tools/call", {"name": "billing_pay", "arguments": {}})["result"]["content"][0]["text"]


def test_a_client_on_stdio_sees_all_the_servers_and_the_gateway_ends_with_zero_when_it_leaves(pipes):
    events, logs = [], []
    thread, seen = drive(pipes, converse, "close")

    code = run_stdio(
        [in_process("orders", "get_order", events=events), in_process("billing", "pay", events=events)],
        None,
        timeout=5,
        log=logs.append,
        client_in=pipes.fd_in,
        client_out=pipes.fd_out,
    )
    thread.join(20)

    assert "error" not in seen, seen.get("error")
    assert code == 0
    assert seen == {"tools": ["billing_pay", "orders_get_order"], "call": "pay of billing"}
    assert sorted(events[2:]) == ["closed billing", "closed orders"]  # the sessions at the servers are ended
    assert logs == ["mcph proxy: the gateway serves orders (1 tool), billing (1 tool)"]


def test_what_the_client_and_the_gateway_say_to_each_other_on_stdio_is_recorded_next_to_the_traffic_with_the_servers(pipes):
    recorder = FakeRecorder()
    thread, seen = drive(pipes, converse, "close")

    run_stdio(
        [in_process("orders", "get_order"), in_process("billing", "pay")],
        recorder,
        timeout=5,
        log=print,
        client_in=pipes.fd_in,
        client_out=pipes.fd_out,
    )
    thread.join(20)

    assert "error" not in seen, seen.get("error")
    client = conversation_of(recorder, None)  # the frames without a server
    assert [m["method"] for way, m in client if way == "client_to_server" and "method" in m] == [
        "initialize",
        "notifications/initialized",
        "tools/list",
        "tools/call",
    ]
    answers = {m["id"]: m for way, m in client if way == "server_to_client"}
    assert sorted(tool["name"] for tool in answers[2]["result"]["tools"]) == ["billing_pay", "orders_get_order"]
    assert answers[3]["result"]["content"][0]["text"] == "pay of billing"
    # the client's own view has the prefixed name; the server was told its own
    assert [m["params"]["name"] for way, m in client if m.get("method") == "tools/call"] == ["billing_pay"]
    assert [m["params"]["name"] for way, m in conversation_of(recorder, "billing") if m.get("method") == "tools/call"] == ["pay"]
    # in the order that it happened: the client asks, the gateway asks the server, the server answers, the gateway answers
    asked = position(recorder, None, "client_to_server", '"tools/call"')
    passed_on = position(recorder, "billing", "client_to_server", '"tools/call"')
    answered = position(recorder, "billing", "server_to_client", "pay of billing")
    replied = position(recorder, None, "server_to_client", "pay of billing")
    assert asked < passed_on < answered < replied


class BusyServer:
    """Stands in for FastMCP's server: busy for a moment, then it notes what was recorded when a message reached it."""

    def __init__(self, recorder: FakeRecorder) -> None:
        self._recorder = recorder
        self.recorded_when_it_got_the_message: list[list] = []

    def create_initialization_options(self):
        return None

    async def run(self, reads, writes, options) -> None:
        await anyio.sleep(0.3)  # the message that comes meanwhile has to wait for it
        async for _ in reads:
            self.recorded_when_it_got_the_message.append(list(self._recorder.frames))
            return


def test_a_message_of_the_client_is_recorded_before_the_server_gets_it_even_when_the_server_is_busy(pipes):
    recorder = FakeRecorder()
    server = BusyServer(recorder)

    class FakeGateway:
        _mcp_server = server

        @contextlib.asynccontextmanager
        async def _lifespan_manager(self):
            yield

    thread, seen = drive(pipes, lambda talk, seen: talk.send({"jsonrpc": "2.0", "id": 1, "method": "ping"}), "close")

    code = asyncio.run(
        asyncio.wait_for(
            serve_stdio(FakeGateway(), client_in=pipes.fd_in, client_out=pipes.fd_out, recorder=recorder), TIMEOUT
        )
    )
    thread.join(20)

    assert "error" not in seen, seen.get("error")
    assert code == 0
    [at_that_moment] = server.recorded_when_it_got_the_message
    assert [(name, way) for name, way, frame in at_that_moment] == [(None, "client_to_server")]  # it was there already


def test_a_line_that_is_not_json_rpc_is_recorded_as_the_client_said_it_and_the_gateway_goes_on(pipes):
    recorder = FakeRecorder()

    def conversation(talk: Talk, seen: dict) -> None:
        talk.handshake()
        talk.send_raw(b"this is not json")
        seen["tools"] = sorted(tool["name"] for tool in talk.request(2, "tools/list")["result"]["tools"])

    thread, seen = drive(pipes, conversation, "close")

    run_stdio([in_process("orders", "get_order")], recorder, timeout=5, log=print, client_in=pipes.fd_in, client_out=pipes.fd_out)
    thread.join(20)

    assert "error" not in seen, seen.get("error")
    assert seen["tools"] == ["orders_get_order"]  # it was not answered, and it did not stop the gateway
    assert (None, "client_to_server", "this is not json") in recorder.frames


def test_a_signal_ends_the_gateway_on_stdio_with_128_plus_the_signal_and_closes_the_servers(pipes):
    events = []
    thread, seen = drive(pipes, converse, "signal")

    code = run_stdio([in_process("billing", "pay", events=events)], None, timeout=5, log=print, client_in=pipes.fd_in, client_out=pipes.fd_out)
    thread.join(20)

    assert "error" not in seen, seen.get("error")
    assert code == 128 + signal.SIGUSR1
    assert events == ["opened billing", "closed billing"]


def test_a_signal_after_the_client_closed_ends_cleanly_and_closes_servers(pipes):
    events = []

    def close_then_signal(talk: Talk, seen: dict) -> None:
        converse(talk, seen)
        pipes.close("client_writes")
        os.kill(os.getpid(), signal.SIGUSR1)

    thread, seen = drive(pipes, close_then_signal, "close")

    code = run_stdio([in_process("billing", "pay", events=events)], None, timeout=5, log=print, client_in=pipes.fd_in, client_out=pipes.fd_out)
    thread.join(20)

    assert "error" not in seen, seen.get("error")
    assert code in (0, 128 + signal.SIGUSR1)
    assert events == ["opened billing", "closed billing"]


def test_a_signal_while_the_servers_are_still_starting_stops_them_and_ends_with_128_plus_the_signal(pipes):
    events, logs = [], []

    def start_then_signal(talk, seen):
        deadline = 15.0
        while "opened orders" not in events and deadline > 0:  # the first server is up, the second never answers
            threading.Event().wait(0.01)
            deadline -= 0.01

    thread, seen = drive(pipes, start_then_signal, "signal")

    code = run_stdio(
        [in_process("orders", "get_order", events=events), scripted("slow", never_answers, events=events)],
        None,
        timeout=30,
        log=logs.append,
        client_in=pipes.fd_in,
        client_out=pipes.fd_out,
    )
    thread.join(20)

    assert code == 128 + signal.SIGUSR1
    assert sorted(events) == ["closed orders", "closed slow", "opened orders", "opened slow"]  # nothing is left running
    # the server that was up was closed on purpose, not dropped when the loop ended
    assert logs == []


def test_a_server_that_cannot_be_reached_stops_the_gateway_on_stdio_with_the_error(pipes):
    with pytest.raises(GatewayError, match="^the server 'broken': cannot start 'nope': No such file or directory$"):
        run_stdio(
            [refusing("broken", FileNotFoundError(errno.ENOENT, "No such file or directory", "nope"))],
            None,
            timeout=5,
            log=print,
            client_in=pipes.fd_in,
            client_out=pipes.fd_out,
        )


# --- a client on a URL ------------------------------------------------------------------------------------------


def test_the_gateway_serves_a_url_on_the_path_asked_for_and_ends_at_a_signal_closing_the_servers(tmp_path, monkeypatch):
    monkeypatch.setattr(listener_module, "_SIGNALS", [signal.SIGUSR1])
    bound = bind(listen_options(host="127.0.0.1", port=0, path="/gateway"))
    logs, events, seen, recorder = [], [], {}, FakeRecorder()

    def client() -> None:
        try:
            deadline = 20.0
            while not any("listening on" in line for line in logs) and deadline > 0:
                threading.Event().wait(0.01)
                deadline -= 0.01

            async def use() -> None:
                async with Client(StreamableHttpTransport(url=bound.url)) as session:
                    seen["tools"] = await names_of(session)
                    seen["call"] = await text_of(session, "billing_pay")

            asyncio.run(use())
            seen["elsewhere"] = httpx2.post(f"http://127.0.0.1:{bound.port}/mcp", json={}, timeout=10).status_code
        except BaseException as exc:  # noqa: BLE001
            seen["error"] = exc
        finally:
            os.kill(os.getpid(), signal.SIGUSR1)

    thread = threading.Thread(target=client, daemon=True)
    thread.start()
    code = run_http(
        [in_process("orders", "get_order", events=events), in_process("billing", "pay", events=events)],
        recorder,
        bound,
        timeout=5,
        log=logs.append,
    )
    thread.join(20)

    assert "error" not in seen, seen.get("error")
    assert code == 0
    assert bound.url.endswith("/gateway")
    assert seen == {"tools": ["billing_pay", "orders_get_order"], "call": "pay of billing", "elsewhere": 404}
    assert sorted(events[:2]) == ["opened billing", "opened orders"]  # up before the port is served
    assert sorted(events[2:]) == ["closed billing", "closed orders"]
    assert logs[0] == "mcph proxy: the gateway serves orders (1 tool), billing (1 tool)"
    assert logs[1] == f"mcph proxy: listening on {bound.url}"
    # the client's side is recorded too, but only what is said to the MCP path: not the request that got a 404
    client = conversation_of(recorder, None)
    assert [frame for name, way, frame in recorder.frames if name is None and '"jsonrpc"' not in frame] == []
    assert [m["params"]["name"] for way, m in client if m.get("method") == "tools/call"] == ["billing_pay"]
    answers = [m for way, m in client if way == "server_to_client" and "result" in m]
    assert any(sorted(t["name"] for t in m["result"].get("tools", [])) == ["billing_pay", "orders_get_order"] for m in answers)
    asked = position(recorder, None, "client_to_server", '"tools/call"')
    passed_on = position(recorder, "billing", "client_to_server", '"tools/call"')
    replied = position(recorder, None, "server_to_client", "pay of billing")
    assert asked < passed_on < replied


def test_a_server_that_cannot_be_reached_stops_the_gateway_on_a_url_before_it_says_it_is_listening():
    bound = bind(listen_options(host="127.0.0.1", port=0))
    logs = []
    try:
        with pytest.raises(GatewayError, match="^the server 'broken': cannot start 'nope'"):
            run_http(
                [refusing("broken", FileNotFoundError(errno.ENOENT, "No such file or directory", "nope"))],
                None,
                bound,
                timeout=5,
                log=logs.append,
            )
    finally:
        bound.sock.close()

    assert logs == []  # nobody was told that it is ready
