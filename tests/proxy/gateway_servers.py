"""MCP servers that live in the test process, for the tests of the gateway.

The gateway reaches a server through a :class:`mcph.proxy.gateway.Backend`, whose ``open`` gives
the two streams of a transport. Here they are memory streams, and what is on the other end is a
FastMCP server (``in_process``) or a script that says exactly what a test wants to see
(``scripted``), so that the gateway is tried against servers that do odd things without
starting a process.
"""

import contextlib
import math
from collections.abc import AsyncIterator, Awaitable, Callable

import anyio
from fastmcp import FastMCP
from mcp.shared.message import SessionMessage
from mcp_types import (
    METHOD_NOT_FOUND,
    ErrorData,
    JSONRPCError,
    JSONRPCNotification,
    JSONRPCRequest,
    JSONRPCResponse,
)

from mcph.proxy.gateway import Backend, Streams
from mcph.trace import Upstream


class FakeRecorder:
    """Takes the place of the recorder and keeps what it is given: ``(server, direction, frame)``."""

    def __init__(self) -> None:
        self.frames: list[tuple[str | None, str, str]] = []

    def frame(self, direction, frame, *, server=None) -> None:
        self.frames.append((server, str(direction), frame if isinstance(frame, str) else frame.decode()))

    def methods(self, server: str, direction: str) -> list[str]:
        """The methods of the requests and notifications that went in this direction to or from a server."""
        import json

        found = []
        for name, way, frame in self.frames:
            message = json.loads(frame)
            if name == server and way == direction and "method" in message:
                found.append(message["method"])
        return found


def _upstream(name: str) -> Upstream:
    return Upstream(transport="stdio", name=name, command=["in-process", name])


def _tool(server: FastMCP, tool: str, owner: str) -> None:
    @server.tool(name=tool)
    def call() -> str:
        return f"{tool} of {owner}"


def server_with(name: str, *tools: str) -> FastMCP:
    """A FastMCP server whose tools answer ``"<tool> of <name>"``."""
    server = FastMCP(name)
    for tool in tools:
        _tool(server, tool, name)
    return server


def server_with_everything(name: str) -> FastMCP:
    """A FastMCP server with a tool, a resource, a resource template and a prompt, which say whose they are."""
    server = server_with(name, "get_order")

    @server.resource("data://items")
    def items() -> str:
        return f"items of {name}"

    @server.resource("data://item/{item_id}")
    def item(item_id: str) -> str:
        return f"item {item_id} of {name}"

    @server.prompt(name="greet")
    def greet(who: str) -> str:
        return f"Hello {who}, from {name}"

    return server


def in_process(
    name: str, *tools: str, events: list[str] | None = None, server: FastMCP | None = None
) -> Backend:
    """A backend for a FastMCP server that runs in the test, over memory streams.

    ``events`` is told ``"opened NAME"`` and ``"closed NAME"``, in the order they happen.
    """
    served = server or server_with(name, *tools)

    @contextlib.asynccontextmanager
    async def open_streams() -> AsyncIterator[Streams]:
        says, read = anyio.create_memory_object_stream[SessionMessage | Exception](math.inf)
        write, hears = anyio.create_memory_object_stream[SessionMessage | Exception](math.inf)
        if events is not None:
            events.append(f"opened {name}")

        async def run() -> None:
            async with served._lifespan_manager():
                await served._mcp_server.run(hears, says, served._mcp_server.create_initialization_options())

        try:
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(run)
                try:
                    yield read, write
                finally:
                    tasks.cancel_scope.cancel()
        finally:
            if events is not None:
                events.append(f"closed {name}")

    return Backend(name=name, open=open_streams, upstream=_upstream(name))


# --- servers that are not FastMCP: a script of what they say -----------------------------------------------------


class Peer:
    """The other end of a scripted server: what the gateway says, and a way to answer."""

    def __init__(self, hears, says) -> None:
        self._hears, self._says = hears, says

    async def next(self) -> SessionMessage:
        """The next message the gateway sent (``anyio.EndOfStream`` when it has said all it will)."""
        return await self._hears.receive()

    async def say(self, message: JSONRPCResponse | JSONRPCError | JSONRPCNotification | JSONRPCRequest) -> None:
        await self._says.send(SessionMessage(message))

    async def answer(self, request: SessionMessage, result: dict | None = None) -> None:
        await self.say(JSONRPCResponse(jsonrpc="2.0", id=request.message.id, result=result or {}))

    async def refuse(self, request: SessionMessage, code: int = METHOD_NOT_FOUND, message: str = "Method not found") -> None:
        await self.say(JSONRPCError(jsonrpc="2.0", id=request.message.id, error=ErrorData(code=code, message=message)))

    async def handshake(self, capabilities: dict | None = None) -> None:
        """Answer ``initialize`` and take the ``initialized`` notification that follows."""
        request = await self.next()
        assert request.message.method == "initialize"
        await self.answer(
            request,
            {
                "protocolVersion": request.message.params["protocolVersion"],
                "capabilities": capabilities or {},
                "serverInfo": {"name": "scripted", "version": "1"},
            },
        )
        initialized = await self.next()
        assert initialized.message.method == "notifications/initialized"

    def hang_up(self) -> None:
        """Close the server's side of the connection, like a process that exits."""
        self._says.close()


def scripted(
    name: str, script: Callable[[Peer], Awaitable[None]], *, events: list[str] | None = None
) -> Backend:
    """A backend whose server does whatever ``script`` says; it is cancelled when the gateway lets go."""

    @contextlib.asynccontextmanager
    async def open_streams() -> AsyncIterator[Streams]:
        says, read = anyio.create_memory_object_stream[SessionMessage | Exception](math.inf)
        write, hears = anyio.create_memory_object_stream[SessionMessage | Exception](math.inf)
        if events is not None:
            events.append(f"opened {name}")

        async def run() -> None:
            # the gateway lets go of the connection: the script has nothing more to hear
            with contextlib.suppress(anyio.EndOfStream, anyio.ClosedResourceError, anyio.BrokenResourceError):
                await script(Peer(hears, says))

        try:
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(run)
                try:
                    yield read, write
                finally:
                    tasks.cancel_scope.cancel()
        finally:
            if events is not None:
                events.append(f"closed {name}")

    return Backend(name=name, open=open_streams, upstream=_upstream(name))


class Refusing:
    """What ``open`` gives for a server that cannot be reached: entering it raises ``error``."""

    def __init__(self, error: BaseException, after: float) -> None:
        self._error, self._after = error, after

    async def __aenter__(self) -> Streams:
        await anyio.sleep(self._after)
        raise self._error

    async def __aexit__(self, *exc: object) -> None:
        return None


def refusing(name: str, error: BaseException, *, after: float = 0) -> Backend:
    """A backend whose connection cannot be opened (the command is not found, the port is closed).

    ``after`` is how long it takes to find out, so that a test can let the other servers connect first.
    """
    return Backend(name=name, open=lambda: Refusing(error, after), upstream=_upstream(name))
