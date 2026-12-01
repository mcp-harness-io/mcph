"""The little of ASGI that the listener needs: its types, the way out of an exchange, reading a body, an error answer."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Iterable, MutableMapping
from typing import Any

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

Header = tuple[str, str]

MAX_BODY_BYTES = 4 * 1024 * 1024
"""The largest request that is read (the SDK's own limit for a server)."""


class Out:
    """The way out of one HTTP exchange. It knows how far the response has got."""

    def __init__(self, send: Send) -> None:
        self._send = send
        self.started = False
        """Whether the status and the headers have been sent."""
        self.finished = False
        """Whether the last part of the body has been sent."""

    async def start(self, status: int, headers: Iterable[Header]) -> None:
        self.started = True
        await self._send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [(name.encode("latin-1"), value.encode("latin-1")) for name, value in headers],
            }
        )

    async def body(self, data: bytes = b"", *, more: bool = False) -> None:
        self.finished = not more
        await self._send({"type": "http.response.body", "body": data, "more_body": more})


class Gone(Exception):
    """The client went away."""


class TooLarge(Exception):
    """The request is larger than the limit."""


async def read_body(receive: Receive, limit: int = MAX_BODY_BYTES) -> bytes:
    """The whole body of a request. Raises :class:`Gone` if the client leaves first, :class:`TooLarge` over ``limit``."""
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            raise Gone
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > limit:
            raise TooLarge
        chunks.append(chunk)
        if not message.get("more_body"):
            return b"".join(chunks)


def media_type(content_type: str | None) -> str:
    """The media type of a ``Content-Type`` header, in lower case and without parameters."""
    return (content_type or "").split(";")[0].strip().lower()


def request_id(body: bytes) -> int | str | None:
    """The id of the JSON-RPC request in ``body``: ``None`` for anything that expects no answer.

    A notification has no id, and the id of a response is the one of a request of the other
    side, which is not to be answered either.
    """
    try:
        message = json.loads(body)
    except ValueError:
        return None
    if not isinstance(message, dict) or not isinstance(message.get("method"), str):
        return None
    identifier = message.get("id")
    return identifier if isinstance(identifier, int | str) and not isinstance(identifier, bool) else None


def error_body(code: int, text: str, request_id: int | str | None = None) -> bytes:
    """A JSON-RPC error that says who is speaking (``mcph proxy:``) and what is wrong."""
    return json.dumps(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": code, "message": f"mcph proxy: {text}"},
        }
    ).encode()


async def refuse(
    out: Out,
    status: int,
    code: int,
    text: str,
    *,
    headers: Iterable[Header] = (),
    request_id: int | str | None = None,
) -> None:
    """Answer with an HTTP status and a JSON-RPC error that says what is wrong.

    The body is what a client of MCP expects of a server that refuses a request: the
    error, with the id of the request if there is one. It starts with ``mcph proxy:`` so
    that it is clear who is speaking.
    """
    body = error_body(code, text, request_id)
    await out.start(
        status,
        [("content-type", "application/json"), ("content-length", str(len(body))), *headers],
    )
    await out.body(body)
