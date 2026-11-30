"""The client's end of the relay: this process's standard input and output as messages.

The SDK has a stdio transport for servers (``mcp.server.stdio.stdio_server``), but it
cannot be left while the client still holds its input open: its reader waits in a thread
that nothing can cancel, so the context never exits and the process never ends. A proxy
has to end on a signal while its client is still connected, so this is a thinner version
of the same thing. The blocking reads and writes happen in daemon threads, as in the raw
recorder, and the event loop only waits on queues: nothing here can keep the process from
ending.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator
from queue import SimpleQueue
from types import TracebackType

from mcp.shared.message import SessionMessage
from mcp_types import jsonrpc_message_adapter

from mcph.proxy.frames import FrameSplitter
from mcph.proxy.raw import _read, _write_all  # reading and writing that survive non-blocking descriptors


WRITE_DRAIN_SECONDS = 2.0
"""How long leaving the end waits for the writer to write what the client has not been given yet."""


class NotJsonRpc(Exception):
    """A line of the client that is not a JSON-RPC message; ``text`` is what was written."""

    def __init__(self, text: str, error: Exception) -> None:
        super().__init__(type(error).__name__)
        self.text = text


class _Out:
    """What the relay writes to the client."""

    def __init__(self, queue: SimpleQueue[bytes | None]) -> None:
        self._queue = queue

    async def send(self, item: SessionMessage, /) -> None:
        text = item.message.model_dump_json(by_alias=True, exclude_unset=True)
        self._queue.put(text.encode("utf-8") + b"\n")


class ClientEnd:
    """The standard input and output of this process (or two other descriptors) as a client.

    Used as ``async with ClientEnd() as (messages, out)``: ``messages`` yields what the
    client writes, one message at a time (a line that is not JSON-RPC becomes a
    :class:`NotJsonRpc`), and ends when the client closes its input or stops reading what
    is written to ``out``.
    """

    def __init__(self, fd_in: int = 0, fd_out: int = 1) -> None:
        self._fd_in = fd_in
        self._fd_out = fd_out
        self._out: SimpleQueue[bytes | None] = SimpleQueue()
        self._frames: asyncio.Queue[bytes | None] = asyncio.Queue()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._writer: threading.Thread | None = None

    async def __aenter__(self) -> tuple[AsyncIterator[SessionMessage | Exception], _Out]:
        self._loop = asyncio.get_running_loop()
        threading.Thread(target=self._read_frames, name="mcph-client-reader", daemon=True).start()
        self._writer = threading.Thread(target=self._write_lines, name="mcph-client-writer", daemon=True)
        self._writer.start()
        return self._messages(), _Out(self._out)

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        # The writer is told to end, and given a moment to write what is queued: a thread
        # that is a daemon is killed when the process ends, and the last answer must not be
        # lost. The reader is left alone: it can be waiting for the client for as long as
        # the client keeps its input open, and a daemon thread cannot hold the process.
        self._out.put(None)
        if self._writer is not None:
            self._writer.join(WRITE_DRAIN_SECONDS)

    async def _messages(self) -> AsyncIterator[SessionMessage | Exception]:
        while (frame := await self._frames.get()) is not None:
            try:
                yield SessionMessage(jsonrpc_message_adapter.validate_json(frame, by_name=False))
            except Exception as exc:
                yield NotJsonRpc(frame.decode("utf-8", errors="replace"), exc)

    def _post(self, frame: bytes | None) -> None:
        """Hand a frame, or the end, to the event loop (from a thread)."""
        assert self._loop is not None
        try:
            self._loop.call_soon_threadsafe(self._frames.put_nowait, frame)
        except RuntimeError:  # the loop is closed: the proxy is over
            pass

    def _read_frames(self) -> None:
        splitter = FrameSplitter()
        try:
            while chunk := _read_or_end(self._fd_in):
                for frame in splitter.feed(chunk):
                    self._post(frame)
            for frame in splitter.flush():
                self._post(frame)
        finally:
            self._post(None)

    def _write_lines(self) -> None:
        while (data := self._out.get()) is not None:
            try:
                _write_all(self._fd_out, data)
            except OSError:  # the client has stopped reading: the session is over
                self._post(None)
                return


def _read_or_end(fd: int) -> bytes:
    """What the client wrote, or nothing when its input has ended or is gone."""
    try:
        return _read(fd)
    except OSError:
        return b""
