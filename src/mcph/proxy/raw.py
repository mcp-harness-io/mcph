"""The raw stdio recorder behind ``mcph proxy -- <command>``.

It starts a server, copies what the client writes to the server and what the server
writes to the client **byte for byte**, and records the frames it saw in a trace.
Nothing is changed or added in what the two exchange.

The copying is done by two threads, one for each direction, reading and writing
file descriptors directly (no text, no buffering), so a chunk is passed on the moment
it is read. A third thread writes the trace from a queue, so that a slow disk can
never hold up the forwarding. The server's stderr is not touched: it is the proxy's
stderr. On POSIX; Windows is not supported yet.
"""

from __future__ import annotations

import os
import select
import signal
import subprocess
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from mcph.proxy.log import say
from mcph.proxy.recorder import CLIENT_TO_SERVER, SERVER_TO_CLIENT, Recorder, end_trace
from mcph.trace import TraceWriter
from mcph.trace.schema import Direction

CHUNK = 65536
EXIT_CANNOT_EXECUTE = 126
EXIT_NOT_FOUND = 127
# How long to wait for the rest of the server's output after it has exited, in case
# something it started still holds its stdout open.
DRAIN_SECONDS = 2.0

_FORWARDED = [
    getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, name)
]


def exit_code(returncode: int) -> int:
    """The exit code of the proxy for the server's return code: 128 + N for signal N, like a shell."""
    return returncode if returncode >= 0 else 128 - returncode


def run_proxy(
    command: Sequence[str],
    trace: TraceWriter,
    *,
    client_in: int = 0,
    client_out: int = 1,
    log: Callable[[str], None] = say,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
) -> int:
    """Run ``command`` between the client and the trace, and return the proxy's exit code.

    ``trace`` must have been started. The client talks on the file descriptors
    ``client_in`` (what it writes) and ``client_out`` (what it reads); by default the
    standard input and output of this process. The server gets the environment of this
    process and runs in its directory, unless ``env`` (its whole environment) and
    ``cwd`` say otherwise. The trace is ended before returning.
    """
    try:
        child = subprocess.Popen(
            list(command),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            bufsize=0,
            env=None if env is None else dict(env),
            cwd=cwd,
            # Its own process group: a Ctrl-C in a terminal reaches only the proxy,
            # which passes the signal on once, instead of the server getting it twice.
            process_group=0,
        )
    except OSError as exc:
        code = EXIT_NOT_FOUND if isinstance(exc, FileNotFoundError) else EXIT_CANNOT_EXECUTE
        log(f"mcph proxy: cannot start {command[0]!r}: {exc.strerror or exc}")
        end_trace(trace, code)
        return code

    assert child.stdin is not None and child.stdout is not None
    recorder = Recorder(trace, log)
    to_server = threading.Thread(
        target=_pump,
        args=(client_in, child.stdin.fileno(), CLIENT_TO_SERVER, recorder),
        kwargs={"then": child.stdin.close},
        name="mcph-pump-to-server",
        daemon=True,
    )
    to_client = threading.Thread(
        target=_pump,
        args=(child.stdout.fileno(), client_out, SERVER_TO_CLIENT, recorder),
        kwargs={"on_peer_gone": child.terminate},  # nobody is reading what the server says
        name="mcph-pump-to-client",
        daemon=True,
    )
    previous = _forward_signals(child)
    try:
        recorder.start()
        to_server.start()
        to_client.start()
        returncode = child.wait()
        to_client.join(DRAIN_SECONDS)
    finally:
        _restore_signals(previous)
        recorder.stop()
    code = exit_code(returncode)
    end_trace(trace, code)
    return code


def _pump(
    read_fd: int,
    write_fd: int,
    direction: Direction,
    recorder: Recorder,
    *,
    then: Callable[[], object] | None = None,
    on_peer_gone: Callable[[], object] | None = None,
) -> None:
    """Copy bytes from one descriptor to the other until the first one ends.

    A chunk is handed to the recorder the moment it is read and only then passed on. The
    other side cannot answer what it has not been given, so a request is always recorded
    before its response (the other way round, a fast answer could overtake the request).
    Putting a chunk on the queue never waits. A chunk that cannot be delivered because
    the other side has gone is recorded all the same: it was sent.
    """
    try:
        while True:
            try:
                chunk = _read(read_fd)
            except OSError:
                break  # the descriptor is gone: treat it as the end of the stream
            if not chunk:
                break
            recorder.chunk(direction, chunk)
            try:
                _write_all(write_fd, chunk)
            except OSError:  # the other side has closed (EPIPE) or is gone
                if on_peer_gone is not None:
                    on_peer_gone()
                break
    finally:
        if then is not None:
            try:
                then()
            except OSError:  # pragma: no cover - closing a pipe that is already broken
                pass


def _read(fd: int) -> bytes:
    """Read what is there, or wait for it if the descriptor does not block and has nothing yet.

    A client may hand over such a descriptor. The proxy leaves its flags alone, because
    they belong to a file description that others may share.
    """
    while True:
        try:
            return os.read(fd, CHUNK)
        except BlockingIOError:
            select.select([fd], [], [])


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        try:
            view = view[os.write(fd, view) :]
        except BlockingIOError:  # a descriptor that does not block, and its pipe is full
            select.select([], [fd], [])


def _forward_signals(child: subprocess.Popen) -> dict[int, object]:
    """Pass SIGINT, SIGTERM and SIGHUP on to the server. Returns the handlers to restore."""
    if threading.current_thread() is not threading.main_thread():
        return {}  # a signal handler can only be set from the main thread

    def forward(signum: int, frame: object) -> None:
        child.send_signal(signum)  # does nothing if the server has just exited

    return {signum: signal.signal(signum, forward) for signum in _FORWARDED}


def _restore_signals(previous: dict[int, object]) -> None:
    for signum, handler in previous.items():
        signal.signal(signum, handler)  # type: ignore[arg-type]
