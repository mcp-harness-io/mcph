"""Writing the trace of a proxy from a thread of its own.

Both ways of proxying, the raw one for a ``stdio`` server (:mod:`mcph.proxy.raw`) and the
relay for an ``http`` server (:mod:`mcph.proxy.relay`), hand what they forward to a
:class:`Recorder`.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from queue import SimpleQueue

from mcph.proxy.frames import FrameSplitter
from mcph.trace import Observation, TraceError, TraceWriter
from mcph.trace.schema import Direction

CLIENT_TO_SERVER: Direction = "client_to_server"
SERVER_TO_CLIENT: Direction = "server_to_client"

_Item = tuple[Direction, "bytes | str", Observation, bool, "str | None"]


class Recorder:
    """Puts the frames that a proxy forwards into its trace, without ever holding it up.

    A proxy hands over what it reads the moment it reads it, before it passes it on:
    ``chunk`` for raw bytes, which are cut into frames here, or ``frame`` for a whole
    frame. The other side cannot answer what it has not been given, so the order of
    the calls is the order in the trace, and a request always comes before its response.
    Both only queue and never wait. A thread writes the trace, so a slow disk cannot slow
    the forwarding down, and a trace that fails is reported once (to ``log``) and then
    ignored: the forwarding goes on.
    """

    def __init__(self, trace: TraceWriter, log: Callable[[str], None]) -> None:
        self._trace = trace
        self._log = log
        self._items: SimpleQueue[_Item | None] = SimpleQueue()
        self._thread = threading.Thread(target=self._run, name="mcph-trace-writer", daemon=True)
        self._failed = False

    def start(self) -> None:
        self._thread.start()

    def chunk(self, direction: Direction, data: bytes) -> None:
        """Hand over bytes just read, which may hold several frames or part of one."""
        self._items.put((direction, data, self._trace.observe(), True, None))

    def frame(self, direction: Direction, frame: bytes | str, *, server: str | None = None) -> None:
        """Hand over one whole frame (without its newline), of ``server`` if the proxy has several."""
        self._items.put((direction, frame, self._trace.observe(), False, server))

    def stop(self) -> None:
        """Write what is queued, and the frames that were left unfinished, then wait."""
        self._items.put(None)
        self._thread.join()

    def _run(self) -> None:
        splitters = {CLIENT_TO_SERVER: FrameSplitter(), SERVER_TO_CLIENT: FrameSplitter()}
        while (item := self._items.get()) is not None:
            direction, data, observed, is_chunk, server = item
            if is_chunk:
                assert isinstance(data, bytes)
                for frame in splitters[direction].feed(data):
                    self._write(direction, frame, observed)
            else:
                self._write(direction, data, observed, server)
        observed = self._trace.observe()
        for direction, splitter in splitters.items():
            for frame in splitter.flush():
                self._write(direction, frame, observed)

    def _write(
        self, direction: Direction, frame: bytes | str, observed: Observation, server: str | None = None
    ) -> None:
        if self._failed:
            return
        try:
            self._trace.message(direction, frame, server=server, observed=observed)
        except Exception as exc:  # the trace must never break the proxying
            self._failed = True
            detail = exc if isinstance(exc, TraceError) else f"{type(exc).__name__}: {exc}"
            self._log(f"mcph proxy: the trace stopped ({detail}); forwarding goes on")


def end_trace(trace: TraceWriter, exit_code: int | None) -> None:
    """End the trace of a proxy, unless it has already failed (and said so)."""
    try:
        trace.end(exit_code=exit_code)
    except TraceError:
        pass
