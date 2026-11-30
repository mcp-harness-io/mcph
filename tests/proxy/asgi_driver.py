"""Helpers for driving an ASGI application in-process, without a server."""

import asyncio
from dataclasses import dataclass, field

import httpx2


@dataclass
class Reply:
    """What an application answered, filled in as it sends."""

    status: int | None = None
    headers: list[tuple[str, str]] = field(default_factory=list)
    chunks: list[bytes] = field(default_factory=list)
    finished: bool = False
    seen: list[str] = field(default_factory=list)
    """What the application had done before each chunk arrived (set by ``on_chunk``)."""

    @property
    def body(self) -> bytes:
        return b"".join(self.chunks)

    def header(self, name: str) -> str | None:
        values = [value for key, value in self.headers if key == name]
        return values[-1] if values else None

    def headers_named(self, name: str) -> list[str]:
        return [value for key, value in self.headers if key == name]


def scope_for(
    method: str = "POST",
    path: str = "/mcp",
    headers: list[tuple[str, str]] | None = None,
    *,
    host: str | None = "127.0.0.1:8080",
) -> dict:
    """The scope of an HTTP request: ``headers`` are sent as they are, and a ``Host`` is added."""
    sent = list(headers or [])
    if host is not None and not any(name.lower() == "host" for name, _ in sent):
        sent.append(("host", host))
    return {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": b"",
        "headers": [(name.lower().encode("latin-1"), value.encode("latin-1")) for name, value in sent],
    }


async def call(
    app,
    reply: Reply,
    method: str = "POST",
    path: str = "/mcp",
    *,
    headers: list[tuple[str, str]] | None = None,
    body: bytes | list[bytes] = b"",
    disconnect: asyncio.Event | None = None,
    on_chunk=None,
    host: str | None = "127.0.0.1:8080",
) -> Reply:
    """Make one request to ``app`` and collect the answer in ``reply``.

    ``body`` is one chunk of the request body, or the list of its chunks. After the body,
    ``receive`` waits for ``disconnect`` to be set (the client going away). ``on_chunk`` is
    called with the reply as each chunk of the answer arrives, before it is stored.
    """
    parts = body if isinstance(body, list) else [body]
    pending = [
        {"type": "http.request", "body": part, "more_body": index < len(parts) - 1}
        for index, part in enumerate(parts)
    ]
    gone = disconnect or asyncio.Event()

    async def receive():
        if pending:
            return pending.pop(0)
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.start":
            reply.status = message["status"]
            reply.headers = [(k.decode("latin-1"), v.decode("latin-1")) for k, v in message["headers"]]
            return
        if on_chunk is not None:
            on_chunk(reply)
        reply.chunks.append(message.get("body", b""))
        reply.finished = not message.get("more_body", False)

    await app(scope_for(method, path, headers, host=host), receive, send)
    return reply


class FakeRecorder:
    """Stands in for the recorder: collects the frames synchronously, in order."""

    def __init__(self) -> None:
        self.frames: list[tuple[str, str | bytes]] = []

    def frame(self, direction: str, frame: str | bytes) -> None:
        self.frames.append((direction, frame))

    def of(self, direction: str) -> list[str | bytes]:
        return [frame for d, frame in self.frames if d == direction]


async def eventually(condition, seconds: float = 10):
    """Wait until ``condition()`` is true (or fail), and return what it returned."""
    async with asyncio.timeout(seconds):
        while not (result := condition()):
            await asyncio.sleep(0.005)
    return result


async def finishes(task: asyncio.Task, seconds: float = 2):
    """The result of ``task``, which has to end by itself within ``seconds``.

    Not ``asyncio.wait_for``: that cancels the task when the time is up, and an application
    that ends a cancelled request properly (as the proxy does) would then look as if it had
    ended by itself.
    """
    await eventually(task.done, seconds)
    return task.result()


class Chunks:
    """A body that is delivered as the test says: ``await chunks.send(b"...")``, then ``chunks.end()``."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[bytes | BaseException | None] = asyncio.Queue()
        self.closed = False
        """Whether the reader has stopped reading: the body ended, or it was given up on."""

    async def send(self, data: bytes) -> None:
        await self._queue.put(data)

    def end(self) -> None:
        self._queue.put_nowait(None)

    def fail(self, error: BaseException) -> None:
        self._queue.put_nowait(error)

    def __aiter__(self):
        return self._deliver()

    async def _deliver(self):
        try:
            while True:
                item = await self._queue.get()
                if item is None:
                    return
                if isinstance(item, BaseException):
                    raise item
                yield item
        finally:
            self.closed = True


def stream_response(chunks: Chunks, *, media: str = "text/event-stream", status: int = 200, **headers: str):
    """A response whose body is ``chunks``."""
    return httpx2.Response(status, headers={"content-type": media, **headers}, content=chunks)
