"""What a trace says: the tools the client was offered, the calls it made and how each went.

``storage`` reads the frames of a trace; this module reads *into* them. It pairs every request with
its answer, follows the client's lists of tools, and works out for each ``tools/call`` which server and
tool it was for. A checker (``mcph eval``) and a reader (``mcph trace print``) can then start from the
calls instead of the JSON-RPC.

The client's side of a trace is the frames without a ``server``: for a proxy of one server all of them,
for a gateway the conversation between the client and the gateway (see the Trace Format page of the documentation). The
frames with a ``server`` are the gateway's conversation with that server; they say which tools a server
has, which is how a name that the client used is traced back to its server.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from mcph.trace.schema import Direction, Message, SessionEnd, SessionStart, Upstream
from mcph.trace.storage import TraceError, check_trace

Outcome = Literal["ok", "tool_error", "protocol_error", "unanswered"]
"""How a call ended. ``tool_error``: the result says ``isError``. ``protocol_error``: a JSON-RPC error,
such as an unknown tool or arguments that the server refused. ``unanswered``: no answer was seen."""

NO_NAME = "<no name>"
"""The name of a call whose request has none (a request that is malformed)."""

# A request that opens a stream of notifications (the newer revision's `subscriptions/listen`) is answered
# when the stream ends, which is when the session does: it is not a request that nobody answered.
_STREAMS = frozenset({"subscriptions/listen"})

# The newer revision of the protocol has no `initialize`: the client says who it is and which version it
# speaks in the `_meta` of every request, and the server says who it is in the `_meta` of every answer.
_CLIENT_INFO = "io.modelcontextprotocol/clientInfo"
_SERVER_INFO = "io.modelcontextprotocol/serverInfo"
_PROTOCOL_VERSION = "io.modelcontextprotocol/protocolVersion"


@dataclass(frozen=True, slots=True)
class Peer:
    """A client or a server as it introduced itself in ``initialize``."""

    name: str
    version: str | None = None

    def __str__(self) -> str:
        return f"{self.name} {self.version}" if self.version else self.name


@dataclass(frozen=True, slots=True)
class ServerFacts:
    """One server of the trace: how it was reached, and what it called itself."""

    upstream: Upstream
    announced: Peer | None = None
    """The name and version the server gave itself: in its answer to ``initialize``, or in the ``_meta``
    of its answers (the newer revision of the protocol), whichever the trace has first."""

    @property
    def name(self) -> str | None:
        return self.upstream.name


@dataclass(frozen=True, slots=True)
class OfferedTool:
    """A tool as the client was told about it, in a ``tools/list`` answer."""

    name: str
    """The name the client sees: behind a gateway that prefixes names, the prefixed one."""
    server: str | None
    """The server it belongs to (``None``: the trace does not say)."""
    tool: str
    """Its name at that server."""
    description: str | None
    input_schema: dict[str, Any]

    @property
    def ref(self) -> str:
        """``server.tool``, or just the tool when the trace does not name its server."""
        return _ref(self.server, self.tool)


@dataclass(frozen=True, slots=True)
class Call:
    """One ``tools/call`` of the client, with its answer."""

    seq: int
    """The ``seq`` of the request."""
    request_id: int | str | None
    name: str
    """The name the client used; behind a gateway that prefixes names, the prefixed one."""
    server: str | None
    """The server the call was for (``None``: the trace does not say, or the name fits no server)."""
    tool: str
    """The tool's own name at that server (the name the client used, if the trace cannot say)."""
    arguments: Any
    """The arguments as sent: a dict, ``{}`` if there were none (anything else is kept as it came)."""
    definition: OfferedTool | None
    """The tool as the client had last been told about it before the call. ``None``: the client had
    not listed the tools yet, or its list did not have this name (it was not offered)."""
    outcome: Outcome
    result: Any
    """The ``result`` of an answer, or the ``error`` object of an error answer; ``None`` if unanswered."""
    text: str
    """The text of the result (its text parts, a line each), or the message of an error."""
    started_ms: float
    """When the request was seen, in milliseconds since the session started."""
    latency_ms: float | None
    """How long the answer took (``None`` if there was none)."""
    request_bytes: int
    response_bytes: int | None

    @property
    def ref(self) -> str:
        """``server.tool``, or just the tool when the trace does not name its server."""
        return _ref(self.server, self.tool)

    @property
    def failed(self) -> bool:
        return self.outcome in ("tool_error", "protocol_error")


@dataclass(frozen=True, slots=True)
class TraceDiagnostic:
    """A problem found in a trace file during validation."""

    message: str
    category: str
    seq: int | None = None
    strict_only: bool = False


@dataclass(frozen=True, slots=True)
class ErrorReply:
    """An error answer to a request that is not a tool call (a failed call is in ``Analysis.calls``)."""

    seq: int
    """The ``seq`` of the answer."""
    server: str | None
    method: str
    code: Any
    message: str


@dataclass(frozen=True, slots=True)
class Unanswered:
    """A request that was never answered and is not a tool call."""

    seq: int
    server: str | None
    method: str


@dataclass(frozen=True, slots=True)
class Analysis:
    """What one trace says. Everything in it is read from the events; nothing is guessed."""

    session_id: str
    mcph_version: str
    proxy_mode: str
    started: datetime
    complete: bool
    """Whether the trace ends with ``session_end``."""
    duration_ms: float
    """From ``session_end``, or the time of the last event of a trace that was cut short."""
    exit_code: int | None
    messages: int
    servers: tuple[ServerFacts, ...]
    """The server of a trace of one, or the servers of a gateway in the order of ``mcph.yaml``."""
    gateway: bool
    """Whether the trace is of a gateway (it lists its servers as ``upstreams``)."""
    namespace_tools: bool | None
    clients: tuple[Peer, ...]
    """The clients that said who they are (in ``initialize``, or in the ``_meta`` of a request), in order
    (several when a URL served several)."""
    protocol_version: str | None
    """The version the first ``initialize`` of the client was answered with, or, without one (the newer
    revision of the protocol), the version the client's first request says it speaks."""
    tools: tuple[OfferedTool, ...]
    """The tools the client had been offered when the trace ended."""
    calls: tuple[Call, ...]
    """Every ``tools/call`` of the client, in the order it was made."""
    client_requests: dict[str, int]
    """The client's requests by method (the client's side of the trace)."""
    server_requests: dict[str, int]
    """The servers' own requests to the client (sampling, roots, elicitation) by method."""
    frames: dict[str | None, int]
    """The number of frames of each conversation: ``None`` is the client's, a name is that server's."""
    errors: tuple[ErrorReply, ...]
    unanswered: tuple[Unanswered, ...]
    invalid: tuple[int, ...]
    """The ``seq`` of every frame that is not JSON-RPC."""
    batches: tuple[int, ...]
    """The ``seq`` of every batch frame. They are counted, not analysed."""
    structure: tuple[str, ...]
    """What ``check_trace`` finds wrong with the structure of the trace."""

    @property
    def tool_calls(self) -> tuple[Call, ...]:
        """Alias for ``calls``, for eval check hooks."""
        return self.calls

    def diagnostics(
        self,
        *,
        strict: bool = False,
        events: Sequence[SessionStart | Message | SessionEnd] | None = None,
    ) -> tuple[TraceDiagnostic, ...]:
        """Structured validation diagnostics for this session trace."""
        from mcph.trace.check import check_analysis_diagnostics

        return check_analysis_diagnostics(self, strict=strict, events=events)


def _ref(server: str | None, tool: str) -> str:
    return f"{server}.{tool}" if server else tool


def result_text(result: Any) -> str:
    """The text of the result of a tool: its text parts, one line each."""
    parts = result.get("content") if isinstance(result, dict) else None
    texts = [
        part["text"]
        for part in parts or []
        if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str)
    ]
    return "\n".join(texts)


# --- reading ------------------------------------------------------------------------------------------


def analyze(events: Sequence[SessionStart | Message | SessionEnd]) -> Analysis:
    """Read the events of a trace (see ``read_trace``) into what they say.

    Raises :class:`TraceError` if the trace has no ``session_start``: without it nothing can be said
    about which servers were recorded.
    """
    if not events:
        raise TraceError("the trace has no events")
    if not isinstance(events[0], SessionStart):
        raise TraceError("the trace does not start with session_start")
    start = events[0]
    end = events[-1] if isinstance(events[-1], SessionEnd) else None
    messages = [event for event in events if isinstance(event, Message)]

    scan = _Scan()
    for message in messages:
        scan.read(message)
    names = _Names(start, scan.announced)

    upstreams = start.upstreams or ([start.upstream] if start.upstream else [])
    return Analysis(
        session_id=start.session_id,
        mcph_version=start.mcph_version,
        proxy_mode=start.proxy_mode,
        started=start.ts,
        complete=end is not None,
        duration_ms=end.duration_ms if end is not None else events[-1].elapsed_ms,
        exit_code=end.exit_code if end is not None else None,
        messages=len(messages),
        servers=tuple(
            # the answer of a gateway's server is in the frames with its name; a lone server's, in the client's
            ServerFacts(upstream, scan.introduced.get(upstream.name if start.upstreams else None))
            for upstream in upstreams
        ),
        gateway=bool(start.upstreams),
        namespace_tools=start.namespace_tools,
        clients=tuple(scan.clients),
        protocol_version=scan.protocol_version or scan.requested_version,
        tools=tuple(_offered_tool(tool, names) for tool in scan.offered.values()),
        calls=tuple(_call(asked, names) for asked in scan.asked),
        client_requests=scan.client_requests,
        server_requests=scan.server_requests,
        frames=scan.frames,
        errors=tuple(scan.errors),
        unanswered=tuple(scan.unanswered()),
        invalid=tuple(scan.invalid),
        batches=tuple(scan.batches),
        structure=tuple(check_trace(list(events))),
    )


@dataclass
class _Asked:
    """A tool call of the client, and its answer once it came."""

    request: Message
    name: str
    arguments: Any
    definition: dict[str, Any] | None
    answer: Message | None = None


@dataclass
class _Scan:
    """One pass over the frames, in the order they were written."""

    pending: dict[tuple[str | None, Direction, int | str | None], Message] = field(default_factory=dict)
    asked: list[_Asked] = field(default_factory=list)
    asked_by_seq: dict[int, _Asked] = field(default_factory=dict)
    offered: dict[str, dict[str, Any]] = field(default_factory=dict)
    """The tools the client has been told about so far, by the name it knows them by."""
    announced: dict[str, dict[str, None]] = field(default_factory=dict)
    """The tools each server of a gateway announced (the names at that server, in order)."""
    introduced: dict[str | None, Peer] = field(default_factory=dict)
    clients: list[Peer] = field(default_factory=list)
    protocol_version: str | None = None
    requested_version: str | None = None
    client_requests: dict[str, int] = field(default_factory=dict)
    server_requests: dict[str, int] = field(default_factory=dict)
    frames: dict[str | None, int] = field(default_factory=dict)
    errors: list[ErrorReply] = field(default_factory=list)
    invalid: list[int] = field(default_factory=list)
    batches: list[int] = field(default_factory=list)

    def read(self, message: Message) -> None:
        self.frames[message.server] = self.frames.get(message.server, 0) + 1
        if message.kind == "invalid":
            self.invalid.append(message.seq)
        elif message.kind == "batch":
            self.batches.append(message.seq)
        elif message.kind == "request":
            self._request(message)
        elif message.kind in ("response", "error"):
            self._answer(message)

    def unanswered(self) -> Iterator[Unanswered]:
        for asked in self.pending.values():
            method = asked.method or ""
            if method != "tools/call" and method not in _STREAMS:  # a call without an answer is in `calls`
                yield Unanswered(asked.seq, asked.server, method)

    # requests --------------------------------------------------------------------------------------

    def _request(self, message: Message) -> None:
        self.pending[(message.server, message.direction, message.request_id)] = message
        method = message.method or ""
        if message.server is not None:
            return  # a gateway talking to one of its servers: nothing the client did
        if message.direction == "server_to_client":
            self.server_requests[method] = self.server_requests.get(method, 0) + 1
            return
        self.client_requests[method] = self.client_requests.get(method, 0) + 1
        self._client_seen(message)
        if method == "tools/call":
            self._tool_called(message)

    def _client_seen(self, message: Message) -> None:
        """Who the client says it is, and the version it speaks: in ``initialize``, or in any request's ``_meta``."""
        params = _params(message)
        meta = params.get("_meta")
        meta = meta if isinstance(meta, dict) else {}
        peer = _peer(params.get("clientInfo")) if message.method == "initialize" else None
        peer = peer or _peer(meta.get(_CLIENT_INFO))
        if peer is not None and peer not in self.clients:
            self.clients.append(peer)
        version = meta.get(_PROTOCOL_VERSION)
        if self.requested_version is None and isinstance(version, str):
            self.requested_version = version

    def _tool_called(self, message: Message) -> None:
        params = _params(message)
        name = params.get("name")
        name = name if isinstance(name, str) else NO_NAME
        arguments = params.get("arguments")
        asked = _Asked(message, name, {} if arguments is None else arguments, self.offered.get(name))
        self.asked.append(asked)
        self.asked_by_seq[message.seq] = asked

    # answers ---------------------------------------------------------------------------------------

    def _answer(self, message: Message) -> None:
        request = self.pending.pop((message.server, _opposite(message.direction), message.request_id), None)
        if request is None:
            return  # an answer to nothing the trace saw
        if message.kind == "response":
            self._server_seen(message)
        method = request.method or ""
        if method == "tools/call":
            asked = self.asked_by_seq.get(request.seq)  # the gateway's call to a server is not one
            if asked is not None:
                asked.answer = message
            return
        if message.kind == "error":
            error = _payload(message).get("error")
            error = error if isinstance(error, dict) else {}
            text = error.get("message")
            self.errors.append(
                ErrorReply(
                    message.seq, message.server, method, error.get("code"), text if isinstance(text, str) else ""
                )
            )
        elif method == "initialize":
            self._initialized(message)
        elif method == "tools/list" and request.direction == "client_to_server":
            self._tools_listed(message, request)

    def _server_seen(self, message: Message) -> None:
        """Who the server says it is: in its answer to ``initialize``, or in the ``_meta`` of any answer."""
        result = _result(message)
        meta = result.get("_meta")
        peer = _peer(result.get("serverInfo")) or _peer(meta.get(_SERVER_INFO) if isinstance(meta, dict) else None)
        if peer is not None:
            self.introduced.setdefault(message.server, peer)

    def _initialized(self, message: Message) -> None:
        version = _result(message).get("protocolVersion")
        if message.server is None and self.protocol_version is None and isinstance(version, str):
            self.protocol_version = version

    def _tools_listed(self, message: Message, request: Message) -> None:
        listed = _result(message).get("tools")
        tools = [
            tool
            for tool in (listed if isinstance(listed, list) else [])
            if isinstance(tool, dict) and isinstance(tool.get("name"), str)
        ]
        if message.server is not None:
            known = self.announced.setdefault(message.server, {})
            for tool in tools:
                known.setdefault(tool["name"], None)
            return
        # The client's list: a first page replaces what it had, a page that follows a cursor adds to it.
        if not _params(request).get("cursor"):
            self.offered = {}
        for tool in tools:
            self.offered[tool["name"]] = tool


class _Names:
    """Traces the names that the client used back to the server and the tool they stand for."""

    def __init__(self, start: SessionStart, announced: dict[str, dict[str, None]]) -> None:
        self._servers = [u.name for u in start.upstreams or [] if u.name]
        self._lone = None if start.upstreams else (start.upstream.name if start.upstream else None)
        self._prefixed = bool(start.upstreams) and bool(start.namespace_tools)
        self._owners: dict[str, list[tuple[str, str]]] = {}
        for server in self._servers:
            for tool in announced.get(server, {}):
                name = f"{server}_{tool}" if self._prefixed else tool
                self._owners.setdefault(name, []).append((server, tool))

    def resolve(self, name: str) -> tuple[str | None, str]:
        """``(server, tool)`` for a name the client used; ``(None, name)`` when the trace cannot say."""
        if not self._servers:
            return self._lone, name
        owners = self._owners.get(name, [])
        if len(owners) == 1 or (owners and not self._prefixed):
            return owners[0]  # without prefixes the first server of mcph.yaml wins, as in the gateway
        if not owners and self._prefixed:
            # No server announced it (the client asked for a tool that is not there): by the prefix.
            for server in sorted(self._servers, key=len, reverse=True):
                if name.startswith(f"{server}_") and len(name) > len(server) + 1:
                    return server, name[len(server) + 1 :]
        return None, name  # a name that no server owns, or that two of them could


# --- the pieces ---------------------------------------------------------------------------------------


def _offered_tool(tool: dict[str, Any], names: _Names) -> OfferedTool:
    server, own = names.resolve(tool["name"])
    description = tool.get("description")
    schema = tool.get("inputSchema")
    return OfferedTool(
        name=tool["name"],
        server=server,
        tool=own,
        description=description if isinstance(description, str) else None,
        input_schema=schema if isinstance(schema, dict) else {},
    )


def _call(asked: _Asked, names: _Names) -> Call:
    server, tool = names.resolve(asked.name)
    request, answer = asked.request, asked.answer
    outcome: Outcome = "unanswered"
    result: Any = None
    text = ""
    latency = size = None
    if answer is not None:
        latency = answer.latency_ms
        if latency is None:
            latency = round(answer.elapsed_ms - request.elapsed_ms, 3)
        size = answer.size_bytes
        if answer.kind == "error":
            outcome, result = "protocol_error", _payload(answer).get("error")
            message = result.get("message") if isinstance(result, dict) else None
            text = message if isinstance(message, str) else ""
        else:
            result = _payload(answer).get("result")
            outcome = "tool_error" if isinstance(result, dict) and result.get("isError") is True else "ok"
            text = result_text(result)
    return Call(
        seq=request.seq,
        request_id=request.request_id,
        name=asked.name,
        server=server,
        tool=tool,
        arguments=asked.arguments,
        definition=None if asked.definition is None else _offered_tool(asked.definition, names),
        outcome=outcome,
        result=result,
        text=text,
        started_ms=request.elapsed_ms,
        latency_ms=latency,
        request_bytes=request.size_bytes,
        response_bytes=size,
    )


def _opposite(direction: Direction) -> Direction:
    return "server_to_client" if direction == "client_to_server" else "client_to_server"


def _payload(message: Message) -> dict[str, Any]:
    return message.payload if isinstance(message.payload, dict) else {}


def _params(message: Message) -> dict[str, Any]:
    params = _payload(message).get("params")
    return params if isinstance(params, dict) else {}


def _result(message: Message) -> dict[str, Any]:
    result = _payload(message).get("result")
    return result if isinstance(result, dict) else {}


def _peer(info: Any) -> Peer | None:
    if not isinstance(info, dict) or not isinstance(info.get("name"), str):
        return None
    version = info.get("version")
    return Peer(info["name"], version if isinstance(version, str) else None)
