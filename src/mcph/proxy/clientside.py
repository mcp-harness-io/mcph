"""The client's side of the gateway over a URL, for the trace.

Over stdio the gateway sees the messages of its client one by one, and records them where
they pass (see :func:`mcph.proxy.gateway.serve_stdio`). Over a URL the gateway is an ASGI
application that uvicorn serves, and what the client and the gateway exchange is HTTP.
:class:`ClientSide` wraps that application and looks at the exchange on the side, the way
the reverse proxy of ``--server NAME --transport http`` does, for the frames: the body of a
``POST``, the body of a JSON answer, and the data of every event of a stream (progress, the
server's own requests, the answer). Each is handed to the recorder *before* it is passed on,
so a request is recorded before the calls that the gateway makes to its servers for it, and
before its answer.

Only the requests for the MCP path are looked at. Nothing else is changed: the application
gets the request it would have got, and the client the answer it would have got.
"""

from __future__ import annotations

from mcp_types import INVALID_REQUEST

from mcph.proxy.asgi import (
    MAX_BODY_BYTES,
    ASGIApp,
    Gone,
    Message,
    Out,
    Receive,
    Scope,
    Send,
    TooLarge,
    media_type,
    read_body,
    refuse,
)
from mcph.proxy.events import EventSplitter
from mcph.proxy.recorder import CLIENT_TO_SERVER, SERVER_TO_CLIENT, Recorder


class ClientSide:
    """An ASGI application whose conversation with its client is recorded."""

    def __init__(self, app: ASGIApp, recorder: Recorder, *, path: str) -> None:
        self._app = app
        self._recorder = recorder
        self._path = path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] != self._path:
            await self._app(scope, receive, send)
            return
        if scope["method"] == "POST":
            try:
                body = await read_body(receive, MAX_BODY_BYTES)  # by this module's name for the limit
            except Gone:
                return  # the client left before it had said it all: nothing to record or to answer
            except TooLarge:
                await refuse(Out(send), 413, INVALID_REQUEST, f"the request is larger than {MAX_BODY_BYTES} bytes")
                return
            if body:  # recorded before it is passed on, so that it comes before what it causes
                self._recorder.frame(CLIENT_TO_SERVER, body)
            receive = _replayed(body, receive)
        await self._app(scope, receive, self._recording(send))

    def _recording(self, send: Send) -> Send:
        """``send``, with the frames of the answer handed to the recorder before the bytes that hold them."""
        kind = "other"
        splitter = EventSplitter()
        parts: list[bytes] = []

        async def record(message: Message) -> None:
            nonlocal kind
            if message["type"] == "http.response.start":
                kind = _kind_of(message)
            elif message["type"] == "http.response.body":
                data = message.get("body", b"")
                if kind == "events":
                    for frame in splitter.feed(data):
                        self._recorder.frame(SERVER_TO_CLIENT, frame)
                elif kind == "json":
                    parts.append(data)
                    if not message.get("more_body") and (whole := b"".join(parts)):
                        self._recorder.frame(SERVER_TO_CLIENT, whole)
            await send(message)

        return record


def _replayed(body: bytes, receive: Receive) -> Receive:
    """A ``receive`` that gives the body that was read, and then whatever the client does next."""
    given = False

    async def replay() -> Message:
        nonlocal given
        if not given:
            given = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return replay


def _kind_of(start: Message) -> str:
    """What the body of a response holds: the events of a stream, one JSON body, or nothing for the trace."""
    for name, value in start.get("headers", ()):
        if name.lower() == b"content-type":
            media = media_type(value.decode("latin-1"))
            if media == "text/event-stream":
                return "events"
            if media == "application/json" or media.endswith("+json"):
                return "json"
    return "other"
