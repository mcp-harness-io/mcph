"""A tap on the two streams between an MCP client session and a server.

The SDK's transports give a client two streams: what the server says, and what the client
says to it. :func:`tap` puts a pair of streams in between, so that every message is seen
(and handed to the recorder) the moment it is read, *before* it is passed on. The other side
cannot answer what it has not been given, so the order of the records is the order of the
traffic, and a request is always recorded before its response, exactly as in the raw
recorder and the relay.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Callable
from typing import Any

import anyio
from mcp.shared.message import SessionMessage

Seen = Callable[[SessionMessage | Exception], None]


@contextlib.asynccontextmanager
async def tap(
    read: Any,
    write: Any,
    *,
    on_read: Seen,
    on_write: Seen,
    on_end: Callable[[], None] | None = None,
) -> AsyncIterator[tuple[Any, Any]]:
    """Yield a pair of streams for a session to use in place of ``read`` and ``write``.

    ``on_read`` is called with every item that the server says, and ``on_write`` with every
    message that the session says to it. ``on_end`` is called if the server ends its side
    (the process exited, the connection closed) while the session is still talking; it is not
    called once the session is finishing.

    Closing the session's writing side closes ``write``, as the session would have.
    """
    to_session, session_read = anyio.create_memory_object_stream[SessionMessage | Exception](0)
    session_write, from_session = anyio.create_memory_object_stream[SessionMessage](0)
    finished = False

    async def from_server() -> None:
        nonlocal finished
        gone = False  # whether the session has stopped reading
        try:
            async with to_session:
                async for item in read:
                    on_read(item)
                    if gone:
                        continue  # still recorded, though there is nobody to give it to
                    try:
                        await to_session.send(item)
                    except anyio.BrokenResourceError:
                        # The session closed its reading side: it is finishing, and the server
                        # ending its side (it is told to stop) is what is meant to happen.
                        gone = finished = True
        finally:
            if not finished and on_end is not None:
                on_end()

    async def to_server() -> None:
        nonlocal finished
        async with write:
            async for item in from_session:
                on_write(item)
                await write.send(item)
            # The session has said all it will say and is finishing: from here on the server
            # ending its side (it is told to stop) is what is meant to happen.
            finished = True

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(from_server)
        tasks.start_soon(to_server)
        try:
            yield session_read, session_write
        finally:
            finished = True
            tasks.cancel_scope.cancel()
