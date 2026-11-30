"""The proxy behind ``mcph proxy --server NAME --transport http``: a reverse proxy at the HTTP level.

It speaks Streamable HTTP, the current transport of MCP over HTTP, and nothing else: one
endpoint (one path) that takes ``POST``, ``GET`` and ``DELETE``. The older HTTP+SSE
transport (a ``/sse`` endpoint and a ``/messages`` one) is deprecated and is not offered.

A request to the proxy goes to the URL of the server of ``mcph.yaml`` as it is (the
method, the body, every header but the ones that belong to one hop), with the
authentication of the entry, and the answer (one JSON body, or a ``text/event-stream``,
the two forms that Streamable HTTP allows) comes back as it is. The proxy does not
interpret the protocol, which is why it works the same for both generations of Streamable
HTTP (with or without the ``initialize`` handshake and a session id), for streamed
progress, for requests of the server and for resuming a stream, and why what it records
is what client and server really exchanged (``passthrough``).

It does look at the traffic, on the side, for three things: the frames for the trace (the
body of a request, the body of a JSON answer, the data of every event of a stream), which
are recorded before they are passed on; the sessions that the server opens, so that they
can be ended when the proxy stops; and whether the client is still there, so that a
request that nobody waits for any more is not kept going.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable

import anyio
import httpx2
from mcp_types import INTERNAL_ERROR, INVALID_REQUEST

from mcph.proxy.asgi import Header, Out, Receive, Scope, Send, error_body, refuse, request_id
from mcph.proxy.events import EventSplitter
from mcph.proxy.log import describe, say
from mcph.proxy.recorder import CLIENT_TO_SERVER, SERVER_TO_CLIENT, Recorder
from mcph.proxy.upstream import HttpUpstream

MAX_BODY_BYTES = 4 * 1024 * 1024
"""The largest request that is passed on (the SDK's own limit for a server)."""
SESSION_END_SECONDS = 3.0
"""How long ending a session at the server may take, when the proxy stops."""

SESSION_HEADER = "mcp-session-id"
VERSION_HEADER = "mcp-protocol-version"

_METHODS = ("POST", "GET", "DELETE")
_HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
_NOT_SENT_ON = _HOP_BY_HOP | {
    "host",  # the server's own
    "content-length",  # worked out again from the body
    "cookie",  # those of the client's web browser, if it is one, are not for the server
    "origin",
    "accept-encoding",  # the proxy reads the answers, and an event stream must stay live
    "expect",
}
_NOT_SENT_BACK = _HOP_BY_HOP | {
    "content-length",
    "content-encoding",
    "set-cookie",
    "set-cookie2",
    "www-authenticate",  # a client must not start a sign-in of its own at the real server
    "server",
    "date",
}
_WITHOUT_BODY = (204, 304)


class _Gone(Exception):
    """The client went away."""


class _TooLarge(Exception):
    """The request is larger than ``MAX_BODY_BYTES``."""


class _Request:
    """What is known of a request, for the answers that the proxy gives itself."""

    def __init__(self, send: Send) -> None:
        self.out = Out(send)
        self.identifier: int | str | None = None
        """The id of the request that the message carries (if it is one), once it has been read."""
        self.answered = False
        """Whether the answer to that request has gone through, in an event stream."""


class ReverseProxy:
    """An ASGI application that passes the requests for one path on to an MCP server."""

    def __init__(
        self,
        upstream: HttpUpstream,
        url: str,
        recorder: Recorder,
        *,
        path: str,
        log: Callable[[str], None] = say,
    ) -> None:
        self._client = upstream.client
        self._authenticated = upstream.authenticated
        self._url = url
        self._recorder = recorder
        self._path = path
        self._log = log
        self._closing = False
        self._streams: set[anyio.CancelScope] = set()
        """The exchanges that are an event stream that a client keeps open (a ``GET``)."""
        self._sessions: dict[str, list[Header]] = {}
        """The sessions that the server opened, with the headers to repeat when ending one."""

    # --- the application ------------------------------------------------------------------

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return
        request = _Request(send)
        try:
            await self._handle(scope, receive, request)
        except _Gone:
            pass
        except anyio.get_cancelled_exc_class():
            # The listener gives up on a request that is still running when the grace period
            # of its shutdown is over. The client is told, and the cancellation stops here:
            # passed on, it would make uvicorn log a traceback and send an error page.
            with anyio.CancelScope(shield=True):
                await self._wrap_up(request)
        except Exception as exc:  # never let one request take the listener's loop down
            self._log(f"mcph proxy: a request failed ({describe(exc)})")
            if not request.out.started:
                await refuse(
                    request.out,
                    500,
                    INTERNAL_ERROR,
                    f"the request failed: {describe(exc)}",
                    request_id=request.identifier,
                )

    async def _handle(self, scope: Scope, receive: Receive, request: _Request) -> None:
        out = request.out
        headers = _pairs(scope["headers"])
        if scope["path"] != self._path:
            await refuse(
                out,
                404,
                INVALID_REQUEST,
                f"there is nothing at {scope['path']}: the MCP endpoint is {self._path}",
            )
            return
        method = scope["method"]
        if method not in _METHODS:
            await refuse(
                out,
                405,
                INVALID_REQUEST,
                f"{method} is not a method of the MCP endpoint",
                headers=[("allow", ", ".join(sorted(_METHODS)))],
            )
            return
        if self._closing:
            await refuse(out, 503, INTERNAL_ERROR, "the proxy is shutting down")
            return
        body = b""
        if method == "POST":
            try:
                body = await _read_body(receive)
            except _TooLarge:
                await refuse(out, 413, INVALID_REQUEST, f"the request is larger than {MAX_BODY_BYTES} bytes")
                return
            request.identifier = request_id(body)
            if body:  # recorded before it is passed on, so that it comes before its answer
                self._recorder.frame(CLIENT_TO_SERVER, body)
        await self._exchange(method, headers, body, receive, request)

    # --- one request, and its answer ---------------------------------------------------------

    async def _exchange(
        self, method: str, headers: list[Header], body: bytes, receive: Receive, request: _Request
    ) -> None:
        """Pass a request on and its answer back, for as long as the client is there."""
        gone = False

        async def watch(scope: anyio.CancelScope) -> None:
            nonlocal gone
            while (await receive())["type"] != "http.disconnect":
                pass
            gone = True
            scope.cancel()

        stream = method == "GET"
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(watch, tasks.cancel_scope)
            if stream:
                self._streams.add(tasks.cancel_scope)
            try:
                await self._pass(method, headers, body, request, stream=stream)
            finally:
                self._streams.discard(tasks.cancel_scope)
                tasks.cancel_scope.cancel()
        if not gone:  # cancelled, but the client is still there: the shutdown has ended this exchange
            await self._wrap_up(request)

    async def _wrap_up(self, request: _Request) -> None:
        """End an exchange that was cut short, while the client is still there, as well as can be done."""
        out = request.out
        if not out.started:
            await refuse(
                out, 503, INTERNAL_ERROR, "the proxy is shutting down", request_id=request.identifier
            )
        elif not out.finished:
            await self._end_stream(request, "the proxy is shutting down")

    async def _end_stream(self, request: _Request, reason: str | None = None) -> None:
        """End an event stream. If it is the answer to a request that has not been answered, say why.

        The reason goes to the client as one more event, the answer it was waiting for, instead
        of a stream that just ends (which a client reports as "ended without a response"). A
        stream that ends by itself is left as it is: a server may close one and let the client
        resume it.
        """
        if reason is None or request.identifier is None or request.answered:
            await request.out.body()
            return
        answer = error_body(INTERNAL_ERROR, reason, request.identifier)
        self._recorder.frame(SERVER_TO_CLIENT, answer)
        await request.out.body(b"event: message\ndata: " + answer + b"\n\n")

    async def _pass(
        self, method: str, headers: list[Header], body: bytes, request: _Request, *, stream: bool
    ) -> None:
        options = {}
        if stream:  # an event stream that is open for hours is not a request that is stuck
            base = self._client.timeout
            options["timeout"] = httpx2.Timeout(
                connect=base.connect, read=None, write=base.write, pool=base.pool
            )
        outgoing = self._client.build_request(
            method, self._url, headers=self._sent_on(headers), content=body or None, **options
        )
        try:
            response = await self._client.send(outgoing, stream=True)
        except httpx2.HTTPError as exc:
            self._log(f"mcph proxy: a request could not be passed on ({describe(exc)})")
            await refuse(
                request.out,
                502,
                INTERNAL_ERROR,
                f"the request could not be passed on: {describe(exc)}",
                request_id=request.identifier,
            )
            return
        try:
            self._keep_track_of_sessions(method, headers, response)
            await self._answer(response, request)
        finally:
            with anyio.CancelScope(shield=True):
                await response.aclose()

    async def _answer(self, response: httpx2.Response, request: _Request) -> None:
        out = request.out
        status = response.status_code
        back = _without(_pairs(response.headers.raw), _NOT_SENT_BACK)
        media = _media_type(response.headers.get("content-type"))
        if media == "text/event-stream":
            await out.start(status, back)
            await self._pass_events(response, request)
            return
        data = await response.aread()
        if data and (media == "application/json" or media.endswith("+json")):
            self._recorder.frame(SERVER_TO_CLIENT, data)
        if status not in _WITHOUT_BODY:
            back.append(("content-length", str(len(data))))
        await out.start(status, back)
        await out.body(data)

    async def _pass_events(self, response: httpx2.Response, request: _Request) -> None:
        """Pass an event stream on as it comes, recording each message before the bytes that hold it."""
        out = request.out
        splitter = EventSplitter()
        try:
            async for chunk in response.aiter_bytes():
                for data in splitter.feed(chunk):
                    self._recorder.frame(SERVER_TO_CLIENT, data)
                    if request.identifier is not None and _answers(data, request.identifier):
                        request.answered = True
                await out.body(chunk, more=True)
        except httpx2.HTTPError as exc:
            broke = f"the connection to the server broke while it was answering ({describe(exc)})"
            self._log(f"mcph proxy: {broke}")
            await self._end_stream(request, broke)
            return
        await self._end_stream(request)

    # --- what is sent on, and what is sent back --------------------------------------------------

    def _sent_on(self, headers: list[Header]) -> list[Header]:
        never = (_NOT_SENT_ON | {"authorization"}) if self._authenticated else _NOT_SENT_ON
        return [*_without(headers, never), ("accept-encoding", "identity")]

    def _carried(self, headers: list[Header]) -> list[Header]:
        """What a request says that ending its session needs to say as well."""
        wanted = {VERSION_HEADER} if self._authenticated else {VERSION_HEADER, "authorization"}
        return [header for header in headers if header[0] in wanted]

    # --- sessions, and the end ---------------------------------------------------------------------

    def _keep_track_of_sessions(
        self, method: str, headers: list[Header], response: httpx2.Response
    ) -> None:
        asked = _value(headers, SESSION_HEADER)
        issued = response.headers.get(SESSION_HEADER)
        if asked is not None and asked in self._sessions:
            if response.status_code == 404 or (method == "DELETE" and response.status_code < 300):
                del self._sessions[asked]  # it is over
            else:
                self._sessions[asked] = self._carried(headers)
        elif method == "POST" and issued and response.status_code < 300:
            self._sessions[issued] = self._carried(headers)

    def begin_shutdown(self) -> None:
        """Refuse new requests, and end the event streams that clients keep open."""
        self._closing = True
        for scope in list(self._streams):
            scope.cancel()

    async def close(self) -> None:
        """End the sessions that the server opened, as their clients would have, and close the client."""
        self.begin_shutdown()
        sessions, self._sessions = self._sessions, {}

        async def end(headers: list[Header]) -> None:
            try:
                await self._client.request("DELETE", self._url, headers=headers, timeout=SESSION_END_SECONDS)
            except httpx2.HTTPError as exc:
                self._log(f"mcph proxy: a session could not be ended at the server ({describe(exc)})")

        try:
            async with anyio.create_task_group() as tasks:
                for session, carried in sessions.items():
                    ending = [*carried, (SESSION_HEADER, session), ("accept-encoding", "identity")]
                    tasks.start_soon(end, ending)
        finally:
            await self._client.aclose()


async def _read_body(receive: Receive) -> bytes:
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            raise _Gone
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            raise _TooLarge
        chunks.append(chunk)
        if not message.get("more_body"):
            return b"".join(chunks)


def _pairs(raw: Iterable[tuple[bytes, bytes]]) -> list[Header]:
    return [(name.decode("latin-1").lower(), value.decode("latin-1")) for name, value in raw]


def _value(headers: list[Header], name: str) -> str | None:
    return next((value for key, value in headers if key == name), None)


def _without(headers: list[Header], never: Iterable[str]) -> list[Header]:
    """The headers that may be passed on: not the ones in ``never``, nor those that ``Connection`` names."""
    named = {
        token.strip().lower()
        for key, value in headers
        if key == "connection"
        for token in value.split(",")
    }
    dropped = {*never, *named}
    return [(key, value) for key, value in headers if key not in dropped]


def _answers(data: str, identifier: int | str) -> bool:
    """Whether the message in an event is the answer (a result or an error) to the request ``identifier``."""
    try:
        message = json.loads(data)
    except ValueError:
        return False
    return (
        isinstance(message, dict)
        and message.get("id") == identifier
        and ("result" in message or "error" in message)
    )


def _media_type(content_type: str | None) -> str:
    return (content_type or "").split(";")[0].strip().lower()
