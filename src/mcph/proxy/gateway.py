"""``mcph proxy --gateway``: every server of ``mcph.yaml`` behind one endpoint.

Unlike ``--server``, which passes the protocol on as it is, a gateway ends it. Towards the
client it is an MCP server of its own that lists what all the servers have, with the name of
the server in front of tools and prompts (so that two servers can each have a ``get_order``)
and sends each call to the server it belongs to. FastMCP's proxy does that, and also
forwards progress, logging and the requests that a server makes of the client.

Towards each server the gateway is a client with **one session for the whole run**, opened
when it starts. FastMCP's default is a new session for every request, which for a ``stdio``
server means a new process for every request. All the sessions are opened at the start, in
parallel, and if one cannot be opened the gateway stops and names that server, instead of
serving fewer tools than the client expects.

The trace holds both conversations: the frames with a ``server`` are the traffic between
the gateway and that server (see :mod:`mcph.proxy.tap`: the sessions use the SDK's transports
through a tap that records every message before it passes it on), and the frames without one
are what the client and the gateway say to each other, the client's own view (one list,
prefixed names), recorded the way a proxy of one server records its client: where the messages
pass between the client and FastMCP's server over stdio (:func:`serve_stdio`), and by an ASGI
layer over a URL (:mod:`mcph.proxy.clientside`).

The merging is FastMCP's server part, which only the ``gateway`` extra of mcph installs
(``pip install 'mcph[gateway]'``). This module can be imported without it, and
:func:`server_part_problem` says whether the gateway can run.
"""

from __future__ import annotations

import contextlib
import logging
import signal
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack
from dataclasses import dataclass
from functools import partial
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import anyio
import httpx2
from fastmcp.client.transports.base import ClientTransport, TransportOptions
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError
from mcp.shared.message import SessionMessage
from mcp_types import CONNECTION_CLOSED, METHOD_NOT_FOUND

from mcph import __version__
from mcph.mcp_client import DEFAULT_TIMEOUT_SECONDS
from mcph.proxy import listener
from mcph.proxy.asgi import ASGIApp, Receive, Scope, Send
from mcph.proxy.clientside import ClientSide
from mcph.proxy.log import describe, say
from mcph.proxy.recorder import CLIENT_TO_SERVER, SERVER_TO_CLIENT, Recorder
from mcph.proxy.relay import text_of
from mcph.proxy.stdio import ClientEnd, NotJsonRpc
from mcph.proxy.tap import tap
from mcph.trace import Upstream

if TYPE_CHECKING:  # FastMCP's server part is loaded when the gateway needs it, see _server_part
    from fastmcp import FastMCP
    from fastmcp.server.providers.proxy import ProxyClient

Streams = tuple[Any, Any]
"""The two streams that the SDK's transports give a client: what the server says, and what it is told."""

_SIGNALS = [
    getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, name)
]


class GatewayError(Exception):
    """The gateway cannot start: a server cannot be reached. The message names the server and says why."""


def _server_part() -> SimpleNamespace:
    """FastMCP's server part, which the gateway is built on.

    It is imported here, when the gateway needs it, and not at the top: it comes with the
    ``gateway`` extra of mcph (``pip install 'mcph[gateway]'``), and every other command has
    to work without it. Raises ``ImportError`` if it is not installed.
    """
    import fastmcp.server.context as context
    from fastmcp import FastMCP
    from fastmcp.server.providers.proxy import ProxyClient, ProxyProvider

    return SimpleNamespace(FastMCP=FastMCP, ProxyClient=ProxyClient, ProxyProvider=ProxyProvider, context=context)


def server_part_problem() -> str | None:
    """Why the gateway cannot run in this installation, as an error message, or ``None`` if it can.

    Asked before anything starts, so that a missing extra costs no trace and no server process.
    """
    try:
        _server_part()
    except ImportError:
        return (
            "--gateway needs FastMCP's server part, which cannot be loaded here: install the gateway "
            "extra with pip install 'mcph[gateway]' (or run mcph with uvx --from 'mcph[gateway]' mcph ...)"
        )
    return None


@dataclass(frozen=True)
class Backend:
    """How the gateway reaches one server of ``mcph.yaml``."""

    name: str
    open: Callable[[], AbstractAsyncContextManager[Streams]]
    """Opens the connection to the server: the SDK's transport, which yields the two streams."""
    upstream: Upstream
    """What the trace says about the server."""
    secrets: tuple[str, ...] = ()
    """What goes to the server and must not show in the trace."""


@contextlib.asynccontextmanager
async def http_streams(url: str, client: httpx2.AsyncClient) -> AsyncIterator[Streams]:
    """The SDK's Streamable HTTP transport to ``url`` on ``client``, which is closed at the end."""
    try:
        async with streamable_http_client(url, http_client=client) as streams:
            yield streams[0], streams[1]
    finally:
        await client.aclose()


class RecordingTransport(ClientTransport):
    """What FastMCP's client connects through: the streams of one server, copied into the trace."""

    def __init__(
        self, backend: Backend, recorder: Recorder | None, log: Callable[[str], None] = say
    ) -> None:
        self._backend = backend
        self._recorder = recorder
        self._log = log

    def _record(self, direction: Any) -> Callable[[SessionMessage | Exception], None]:
        def record(item: SessionMessage | Exception) -> None:
            if self._recorder is not None and isinstance(item, SessionMessage):
                self._recorder.frame(direction, text_of(item.message), server=self._backend.name)

        return record

    def _ended(self) -> None:
        self._log(f"mcph proxy: the connection to the server {self._backend.name!r} has ended")

    @contextlib.asynccontextmanager
    async def connect_session(self, *, transport_options=None, **session_kwargs):  # type: ignore[override]
        options = transport_options or TransportOptions()
        async with self._backend.open() as (read, write):
            async with tap(
                read,
                write,
                on_read=self._record(SERVER_TO_CLIENT),
                on_write=self._record(CLIENT_TO_SERVER),
                on_end=self._ended,
            ) as (session_read, session_write):
                async with options.session_class(session_read, session_write, **session_kwargs) as session:
                    yield session

    def __repr__(self) -> str:
        return f"<RecordingTransport({self._backend.name})>"


# --- opening the sessions ------------------------------------------------------------------------


_WRAPPERS = ("Client failed to connect", "Failed to initialize server session")
"""What FastMCP's client says when it cannot connect; the real reason is the cause of such an error."""


def _reason(error: BaseException) -> str:
    """What went wrong with a server, in a sentence."""
    while True:
        if isinstance(error, BaseExceptionGroup) and error.exceptions:
            error = error.exceptions[0]
        elif (
            isinstance(error, RuntimeError)
            and str(error).startswith(_WRAPPERS)
            and error.__cause__ is not None
        ):
            error = error.__cause__  # FastMCP's wrapper: what it wraps is what went wrong
        else:
            break
    if isinstance(error, MCPError):
        message = error.error.message
        if error.error.code == CONNECTION_CLOSED and message == "Connection closed":
            message = "it closed the connection before it was ready"  # a process that exits at start
    elif isinstance(error, OSError) and error.filename:
        message = f"cannot start {error.filename!r}: {error.strerror or 'no such file'}"
    elif isinstance(error, TimeoutError):
        message = "did not answer in time"
    else:
        message = describe(error)
    return message.removeprefix("mcph proxy: ")


async def _open_sessions(
    stack: AsyncExitStack, pairs: Sequence[tuple[Backend, ProxyClient]]
) -> None:
    """Connect to every server at once; the first that cannot be reached stops it all."""
    connected: list[ProxyClient] = []

    async def connect(backend: Backend, client: ProxyClient) -> None:
        try:
            await client.__aenter__()
        except Exception as exc:
            raise GatewayError(f"the server {backend.name!r}: {_reason(exc)}") from exc
        connected.append(client)

    try:
        async with anyio.create_task_group() as tasks:
            for backend, client in pairs:
                tasks.start_soon(connect, backend, client)
    except BaseException as error:  # a server that cannot be reached, or a signal: close what is open
        with anyio.CancelScope(shield=True):
            for client in connected:
                await client.__aexit__(None, None, None)
        if isinstance(error, BaseExceptionGroup):
            failures = [e for e in error.exceptions if isinstance(e, GatewayError)]
            if failures:
                raise GatewayError("; ".join(str(failure) for failure in failures)) from None
        raise
    for client in connected:
        stack.push_async_callback(client.__aexit__, None, None, None)


async def _count_tools(
    pairs: Sequence[tuple[Backend, ProxyClient]], namespace_tools: bool, log: Callable[[str], None]
) -> None:
    """Say what the gateway serves, and which tools a server of an earlier place hides (no prefixes)."""
    owners: dict[str, str] = {}
    counts: list[str] = []
    for backend, client in pairs:
        try:
            tools = await client.list_tools()
        except MCPError as exc:
            if exc.error.code != METHOD_NOT_FOUND:
                raise GatewayError(f"the server {backend.name!r}: {_reason(exc)}") from exc
            tools = []  # a server that has no tools
        counts.append(f"{backend.name} ({len(tools)} tool{'' if len(tools) == 1 else 's'})")
        for tool in tools:
            if namespace_tools or tool.name not in owners:
                owners.setdefault(tool.name, backend.name)
            else:
                log(
                    f"mcph proxy: the tool {tool.name} of {backend.name} is hidden by the one of "
                    f"{owners[tool.name]} (without prefixes the first server of mcph.yaml wins)"
                )
    log(f"mcph proxy: the gateway serves {', '.join(counts)}")


async def open_gateway(
    stack: AsyncExitStack,
    backends: Sequence[Backend],
    recorder: Recorder | None,
    *,
    namespace_tools: bool = True,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    log: Callable[[str], None] = say,
) -> FastMCP:
    """Connect to the servers (they stay connected until ``stack`` is closed) and build the gateway.

    Raises :class:`GatewayError` if a server cannot be reached (and closes what was opened).
    The sessions use the older (handshake) protocol, which FastMCP's proxy needs in order to
    forward the requests that a server makes of the client.
    """
    fastmcp = _server_part()
    pairs = [
        (
            backend,
            fastmcp.ProxyClient(RecordingTransport(backend, recorder, log), mode="legacy", init_timeout=timeout),
        )
        for backend in backends
    ]
    await _open_sessions(stack, pairs)
    await _count_tools(pairs, namespace_tools, log)
    gateway = fastmcp.FastMCP("mcph", version=__version__)
    for backend, client in pairs:
        provider = fastmcp.ProxyProvider(lambda client=client: client)
        gateway.add_provider(provider, namespace=backend.name if namespace_tools else "")
    return gateway


# --- what FastMCP and the SDK say -------------------------------------------------------------------


class _Said(logging.Handler):
    """Says what the libraries report (a warning or an error) the way mcph says everything: one line."""

    def __init__(self, log: Callable[[str], None]) -> None:
        super().__init__(level=logging.WARNING)
        self._log = log

    def emit(self, record: logging.LogRecord) -> None:
        message = record.getMessage().strip()
        if message.startswith("Duplicate "):
            return  # FastMCP says so on every list; mcph says it once, when it starts
        self._log(f"mcph proxy: {message}")


@contextlib.contextmanager
def said_by_mcph(log: Callable[[str], None]) -> Iterator[None]:
    """While the gateway runs, FastMCP and the SDK report through ``log``, one line each, with no traceback."""
    handler = _Said(log)
    saved = []
    for name in ("fastmcp", "mcp"):
        logger = logging.getLogger(name)
        saved.append((logger, list(logger.handlers), logger.propagate, logger.level))
        logger.handlers = [handler]
        logger.propagate = False
        logger.setLevel(logging.WARNING)
    try:
        yield
    finally:
        for logger, handlers, propagate, level in saved:
            logger.handlers, logger.propagate = handlers, propagate
            logger.setLevel(level)


# --- over stdio ---------------------------------------------------------------------------------------------------


async def _cancel_on_a_signal(scope: anyio.CancelScope, codes: list[int]) -> None:
    """Wait for the first signal; cancel ``scope`` and note the exit code for it (``128 + N``)."""
    with anyio.open_signal_receiver(*_SIGNALS) as signals:
        async for number in signals:
            codes.append(128 + number)
            scope.cancel()
            return


def _frame_of(item: SessionMessage | Exception) -> str:
    """The text of what the client sent, for the trace: the message, or the line that was not one."""
    return text_of(item.message) if isinstance(item, SessionMessage) else getattr(item, "text", "(not a JSON-RPC message)")


async def serve_stdio(
    gateway: FastMCP,
    *,
    client_in: int = 0,
    client_out: int = 1,
    recorder: Recorder | None = None,
) -> int:
    """Serve ``gateway`` on the descriptors of the client (by default this process's standard input and output).

    Returns the exit code. What passes between the client and the gateway goes to ``recorder``
    (without a ``server``), each message before it is passed on.

    The end of the client's input ends it with ``0``, a signal with ``128 + N``. FastMCP's own
    stdio end only knows the first: on a signal the process would die without cleaning up (and
    leave the trace unfinished), so the messages come through the :class:`ClientEnd` that the
    relay uses, whose threads never hold the process, and FastMCP's server loop runs on them.
    """
    context = _server_part().context
    codes: list[int] = []
    token = context.set_transport("stdio")
    try:
        async with gateway._lifespan_manager(), ClientEnd(client_in, client_out) as (messages, out):
            to_server, server_reads = anyio.create_memory_object_stream[SessionMessage | Exception](0)
            server_writes, from_server = anyio.create_memory_object_stream[SessionMessage](0)

            async def client_to_server() -> None:
                async with to_server:
                    async for item in messages:
                        if recorder is not None:
                            recorder.frame(CLIENT_TO_SERVER, _frame_of(item))
                        await to_server.send(item)

            async def server_to_client() -> None:
                async for message in from_server:
                    if recorder is not None:
                        recorder.frame(SERVER_TO_CLIENT, _frame_of(message))
                    await out.send(message)

            async with anyio.create_task_group() as tasks:
                tasks.start_soon(client_to_server)
                tasks.start_soon(server_to_client)
                tasks.start_soon(_cancel_on_a_signal, tasks.cancel_scope, codes)
                try:
                    await gateway._mcp_server.run(
                        server_reads, server_writes, gateway._mcp_server.create_initialization_options()
                    )
                finally:
                    tasks.cancel_scope.cancel()
    finally:
        context.reset_transport(token)
    return codes[0] if codes else 0


async def _open_unless_signalled(
    stack: AsyncExitStack,
    backends: Sequence[Backend],
    recorder: Recorder | None,
    namespace_tools: bool,
    timeout: float,
    log: Callable[[str], None],
) -> tuple[FastMCP | None, int]:
    """Open the gateway; a signal while the servers are still starting stops that.

    Returns the gateway, or ``None`` and the exit code if a signal came first (the servers that
    were up are closed by then). Starting can take a while (a server that is downloaded first),
    and the process must not be gone before the trace is ended and the servers are stopped.
    """
    codes: list[int] = []
    gateway = None
    try:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(_cancel_on_a_signal, tasks.cancel_scope, codes)
            gateway = await open_gateway(
                stack, backends, recorder, namespace_tools=namespace_tools, timeout=timeout, log=log
            )
            tasks.cancel_scope.cancel()  # the watcher of the signals
    except BaseExceptionGroup as group:
        raise group.exceptions[0] from None  # the error of the body (the watcher has none), unwrapped
    return gateway, codes[0] if codes else 0


async def _run_stdio(
    backends: Sequence[Backend],
    recorder: Recorder | None,
    namespace_tools: bool,
    timeout: float,
    log: Callable[[str], None],
    client_in: int,
    client_out: int,
) -> int:
    with said_by_mcph(log):
        async with AsyncExitStack() as stack:
            gateway, code = await _open_unless_signalled(
                stack, backends, recorder, namespace_tools, timeout, log
            )
            if gateway is None:
                return code
            return await serve_stdio(gateway, client_in=client_in, client_out=client_out, recorder=recorder)


def run_stdio(
    backends: Sequence[Backend],
    recorder: Recorder | None,
    *,
    namespace_tools: bool = True,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    log: Callable[[str], None] = say,
    client_in: int = 0,
    client_out: int = 1,
) -> int:
    """Run the gateway on the standard input and output until the client is gone. Returns the exit code.

    ``client_in`` and ``client_out`` are the descriptors of the client; they are this process's
    standard input and output, unless a test says otherwise.

    Raises :class:`GatewayError` if a server cannot be reached when it starts.
    """
    return anyio.run(
        partial(_run_stdio, backends, recorder, namespace_tools, timeout, log, client_in, client_out)
    )


# --- on a URL -------------------------------------------------------------------------------------------------------


class _Late:
    """The ASGI application of the gateway, which exists once the servers are connected."""

    def __init__(self) -> None:
        self.app: ASGIApp | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        assert self.app is not None  # nothing is served before the gateway is up
        await self.app(scope, receive, send)


def run_http(
    backends: Sequence[Backend],
    recorder: Recorder | None,
    bound: listener.Bound,
    *,
    namespace_tools: bool = True,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    log: Callable[[str], None] = say,
) -> int:
    """Run the gateway on the port that ``bound`` holds, until a signal. Returns the exit code.

    The servers are connected inside the listener's event loop, before it accepts connections,
    and FastMCP's own lifespan (which owns its sessions) is left at the first signal, so that the
    streams that clients hold open end properly and promptly. Raises :class:`GatewayError` if a
    server cannot be reached when it starts.
    """
    late = _Late()

    @contextlib.asynccontextmanager
    async def lifespan() -> AsyncIterator[None]:
        with said_by_mcph(log):
            async with AsyncExitStack() as stack:
                gateway = await open_gateway(
                    stack, backends, recorder, namespace_tools=namespace_tools, timeout=timeout, log=log
                )
                # mcph's own check of Host and Origin (listener.guard) is the one for every listener
                app = gateway.http_app(path=bound.listen.path, host_origin_protection=False)
                await stack.enter_async_context(app.lifespan(app))
                # what the client says to the gateway, and what it answers, is recorded as well
                late.app = app if recorder is None else ClientSide(app, recorder, path=bound.listen.path)
                yield

    async def nothing_to_close() -> None:
        """The sessions at the servers are closed when the lifespan is left."""

    return listener.serve(
        late,
        bound,
        begin_shutdown=lambda: None,
        close=nothing_to_close,
        log=log,
        lifespan=lifespan,
    )
