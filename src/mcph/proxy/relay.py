"""The relay behind ``mcph proxy --server NAME`` for an ``http`` server.

It passes the messages between a client that talks stdio and the Streamable HTTP endpoint
of a server, and writes them to a trace. Towards the server it runs on the SDK's own HTTP
client transport, and towards the client on a thin stdio end of its own
(:mod:`mcph.proxy.stdio`), so it is transparent: there is one session at the server for
the whole client session, and the messages go through as they are (ids, ``_meta``, and
the server's own requests to the client). Only the transport differs, which is why the
trace says ``reserialized``.

The one thing the SDK's *session* layer does that a relay has to do itself is to stamp
the HTTP headers that go with a message (:func:`stamp`). Without them a server of the
newer protocol revision answers 400, and a client that wanted it falls back to the older
one.
"""

from __future__ import annotations

import signal
from collections.abc import AsyncIterable, Callable
from contextlib import AbstractAsyncContextManager
from functools import partial
from typing import Protocol

import anyio
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.inbound import (
    MCP_METHOD_HEADER,
    MCP_NAME_HEADER,
    MCP_PROTOCOL_VERSION_HEADER,
    NAME_BEARING_METHODS,
    encode_header_value,
)
from mcp.shared.message import ClientMessageMetadata, SessionMessage
from mcp_types import (
    INTERNAL_ERROR,
    PARSE_ERROR,
    PROTOCOL_VERSION_META_KEY,
    ErrorData,
    JSONRPCError,
    JSONRPCMessage,
    JSONRPCNotification,
    JSONRPCRequest,
    JSONRPCResponse,
    RequestId,
)

from mcph.proxy.log import say
from mcph.proxy.recorder import CLIENT_TO_SERVER, SERVER_TO_CLIENT, Recorder
from mcph.proxy.stdio import ClientEnd, NotJsonRpc
from mcph.proxy.upstream import HttpUpstream

_SIGNALS = [
    getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, name)
]


class Sends(Protocol):
    async def send(self, item: SessionMessage, /) -> None: ...


Reads = AsyncIterable[SessionMessage | Exception]
Streams = tuple[Reads, Sends]
Connect = Callable[[], AbstractAsyncContextManager[Streams]]

DRAIN_SECONDS = 5.0
"""How long the relay waits, once the client's input has ended, for the server to answer what is still open."""


def stamp(message: JSONRPCMessage, protocol_version: str | None) -> SessionMessage:
    """Wrap a message of the client with the HTTP headers that its session layer would set.

    A request of the newer protocol revision says who it is in its ``_meta``, and has to
    say so in the headers too: the protocol version, the method and, where there is one,
    the name it is about (the tool, the prompt). A message of the older revision carries
    the version that the server chose in the handshake, once there is one
    (``protocol_version``). Responses and everything else need no stamp.
    """
    if not isinstance(message, (JSONRPCRequest, JSONRPCNotification)):
        return SessionMessage(message)
    params = message.params or {}
    meta = params.get("_meta")
    version = meta.get(PROTOCOL_VERSION_META_KEY) if isinstance(meta, dict) else None
    headers: dict[str, str] = {}
    if isinstance(version, str):
        headers[MCP_PROTOCOL_VERSION_HEADER] = version
        headers[MCP_METHOD_HEADER] = message.method
        name_key = NAME_BEARING_METHODS.get(message.method)
        name = params.get(name_key) if name_key is not None else None
        if isinstance(name, str):
            headers[MCP_NAME_HEADER] = encode_header_value(name)
    elif protocol_version is not None and message.method != "initialize":
        headers[MCP_PROTOCOL_VERSION_HEADER] = protocol_version
    return SessionMessage(message, metadata=ClientMessageMetadata(headers=headers or None))


def text_of(message: JSONRPCMessage) -> str:
    """The message as it goes on the wire to the client (the SDK writes it the same way)."""
    return message.model_dump_json(by_alias=True, exclude_unset=True)


class Session:
    """What the relay keeps of the session between the client and the server."""

    def __init__(self) -> None:
        self.pending: dict[RequestId, str] = {}
        """The requests of the client that the server has not answered yet, by id, with their method."""
        self.protocol_version: str | None = None
        """The version that the server chose in the older handshake, once it has."""

    def sent(self, message: JSONRPCMessage) -> None:
        if isinstance(message, JSONRPCRequest):
            self.pending[message.id] = message.method

    def answered(self, message: JSONRPCMessage) -> None:
        if not isinstance(message, (JSONRPCResponse, JSONRPCError)) or message.id is None:
            return
        method = self.pending.pop(message.id, None)
        if method == "initialize" and isinstance(message, JSONRPCResponse):
            version = message.result.get("protocolVersion")
            if isinstance(version, str):
                self.protocol_version = version


async def answer(
    request_id: RequestId | None,
    code: int,
    text: str,
    *,
    to: Sends,
    recorder: Recorder,
) -> None:
    """Answer the client with an error of the proxy itself, and record it."""
    error = ErrorData(code=code, message=f"mcph proxy: {text}")
    reply = JSONRPCError(jsonrpc="2.0", id=request_id, error=error)
    recorder.frame(SERVER_TO_CLIENT, text_of(reply))
    await to.send(SessionMessage(reply))


async def relay(
    client: Streams,
    server: Streams,
    recorder: Recorder,
    session: Session,
    *,
    log: Callable[[str], None] = say,
) -> None:
    """Pass messages between the client and the server until the client is gone.

    Every message is handed to the recorder the moment it is read, before it is passed on,
    so a request is always recorded before its response. When the client's input ends, the
    relay still waits (at most ``DRAIN_SECONDS``) for the answers to the requests that are open.
    """
    client_read, client_write = client
    server_read, server_write = server

    async def from_client() -> None:
        async for item in client_read:
            if isinstance(item, Exception):
                # Not a JSON-RPC message, so it cannot go to the server: it is recorded and refused.
                log(f"mcph proxy: the client sent something that is not JSON-RPC ({type(item).__name__})")
                recorder.frame(
                    CLIENT_TO_SERVER,
                    item.text if isinstance(item, NotJsonRpc) else "(not a JSON-RPC message)",
                )
                await answer(None, PARSE_ERROR, "the message is not valid JSON-RPC", to=client_write, recorder=recorder)
                continue
            message = item.message
            recorder.frame(CLIENT_TO_SERVER, text_of(message))
            session.sent(message)
            await server_write.send(stamp(message, session.protocol_version))

    async def from_server() -> None:
        async for item in server_read:
            if isinstance(item, Exception):
                log(f"mcph proxy: the connection to the server reports {_describe(item)}")
                continue
            message = item.message
            session.answered(message)
            recorder.frame(SERVER_TO_CLIENT, text_of(message))
            await client_write.send(SessionMessage(message))

    async with anyio.create_task_group() as tasks:

        async def until_the_client_is_gone() -> None:
            await from_client()
            # The client has said all it will say. What it asked and has not been answered
            # gets a moment: a script that pipes one request and closes its input wants the answer.
            with anyio.move_on_after(DRAIN_SECONDS):
                while session.pending:
                    await anyio.sleep(0.01)
            tasks.cancel_scope.cancel()  # its end is the end of the session

        tasks.start_soon(until_the_client_is_gone)
        tasks.start_soon(from_server)


def _describe(error: BaseException) -> str:
    """One line for an error, looking inside a group for the first real cause."""
    while isinstance(error, BaseExceptionGroup) and error.exceptions:
        error = error.exceptions[0]
    return f"{type(error).__name__}: {error}" if str(error) else type(error).__name__


async def serve(
    connect_client: Connect,
    connect_server: Connect,
    recorder: Recorder,
    *,
    log: Callable[[str], None] = say,
) -> int:
    """Relay between a client and a server until the client is gone. Returns the exit code.

    The session ends when the client closes its input (the session at the server is ended
    properly), or on SIGINT, SIGTERM or SIGHUP. The exit code is ``0`` for the first,
    ``128 + N`` for a signal ``N``, and ``1`` if something broke: the requests that are
    still waiting for an answer then get one, so that nobody waits for a dead relay.
    """
    code = 0
    session = Session()

    async def on_a_signal(scope: anyio.CancelScope) -> None:
        nonlocal code
        with anyio.open_signal_receiver(*_SIGNALS) as signals:
            async for number in signals:
                code = 128 + number
                scope.cancel()
                return

    async with connect_client() as (client_read, client_write):
        try:
            async with connect_server() as (server_read, server_write):
                # A signal ends the relay, not the connection: the session at the server
                # is still ended properly when the connection is left.
                with anyio.CancelScope() as scope:
                    async with anyio.create_task_group() as watcher:
                        watcher.start_soon(on_a_signal, scope)
                        try:
                            await relay(
                                (client_read, client_write),
                                (server_read, server_write),
                                recorder,
                                session,
                                log=log,
                            )
                        finally:
                            watcher.cancel_scope.cancel()
        except Exception as exc:
            code = 1
            reason = _describe(exc)
            log(f"mcph proxy: the relay stopped ({reason})")
            for request_id in list(session.pending):
                try:
                    await answer(
                        request_id,
                        INTERNAL_ERROR,
                        f"the relay stopped: {reason}",
                        to=client_write,
                        recorder=recorder,
                    )
                except Exception:  # the client may be gone too
                    break
    return code


def run(
    upstream: HttpUpstream,
    url: str,
    recorder: Recorder,
    *,
    log: Callable[[str], None] = say,
) -> int:
    """Relay between the standard input and output of this process and the server at ``url``."""

    async def main() -> int:
        try:
            return await serve(
                ClientEnd,
                partial(streamable_http_client, url, http_client=upstream.client),
                recorder,
                log=log,
            )
        finally:
            await upstream.client.aclose()

    return anyio.run(main)
