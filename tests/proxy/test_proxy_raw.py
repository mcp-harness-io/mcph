"""The raw recorder run in-process: the client is a pair of pipes, the server a real process."""

import json
import os
import signal
import sys
import threading
import time

import pytest

from mcph.proxy import raw
from mcph.proxy.raw import exit_code, run_proxy
from mcph.trace import Message, Redactor, SessionEnd, TraceWriter, Upstream, check_trace, is_complete, read_trace
from proxy_servers import CAT_SERVER, PING_SERVER, nothing_to_run, say, script
from threads import wait_for_threads

PING = b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n'
PONG = b'{"jsonrpc":"2.0","id":1,"result":{}}\n'


class Session:
    """A client of the proxy: writes what a client would and reads what it would."""

    def __init__(
        self, command, trace_path, *, redactor=None, input_blocks=True, output_blocks=True, env=None, cwd=None
    ):
        self.command = command
        self.env, self.cwd = env, cwd
        self.trace = TraceWriter(
            trace_path,
            proxy_mode="passthrough",
            upstream=Upstream(transport="stdio", command=list(command)),
            redactor=redactor,
        )
        self.trace.start()
        self.logs: list[str] = []
        self.code: int | None = None
        self._to_proxy_r, self._to_proxy_w = os.pipe()
        self._from_proxy_r, self._from_proxy_w = os.pipe()
        os.set_blocking(self._to_proxy_r, input_blocks)  # the proxy's end of what the client writes
        os.set_blocking(self._from_proxy_w, output_blocks)  # the proxy's end of what the client reads
        self._open = {self._to_proxy_r, self._to_proxy_w, self._from_proxy_r, self._from_proxy_w}
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _close(self, fd: int) -> None:
        """Close a descriptor once. A number that is closed twice closes whatever has been given it since."""
        with self._lock:
            if fd not in self._open:
                return
            self._open.discard(fd)
        os.close(fd)

    def release(self) -> None:
        """Close what is still open: only when the proxy and its threads are over."""
        for fd in list(self._open):
            self._close(fd)

    def _run(self):
        try:
            self.code = run_proxy(
                self.command,
                self.trace,
                client_in=self._to_proxy_r,
                client_out=self._from_proxy_w,
                log=self.logs.append,
                env=self.env,
                cwd=self.cwd,
            )
        finally:
            self._close(self._from_proxy_w)  # the client sees the end of what the proxy says

    def start(self):
        self._thread.start()
        return self

    def send(self, data: bytes):
        os.write(self._to_proxy_w, data)

    def close_input(self):
        self._close(self._to_proxy_w)

    def read(self, size: int = 65536) -> bytes:
        return os.read(self._from_proxy_r, size)

    def read_all(self) -> bytes:
        chunks = []
        while chunk := os.read(self._from_proxy_r, 65536):
            chunks.append(chunk)
        return b"".join(chunks)

    def finish(self, timeout: float = 20) -> int:
        self._thread.join(timeout)
        assert not self._thread.is_alive(), "the proxy did not finish"
        return self.code


@pytest.fixture
def session(tmp_path):
    """Make a started session for a command; every pipe is closed when the test is over."""
    made: list[Session] = []

    def make(command, **options) -> Session:
        item = Session(command, tmp_path / f"trace{len(made)}.jsonl", **options).start()
        made.append(item)
        return item

    yield make
    for item in made:
        item.close_input()  # the client is gone: the input of the proxy ends
        item._close(item._from_proxy_r)  # and nobody reads what the proxy says
    for item in made:
        item._thread.join(20)  # the proxy is over
    # The threads of the proxy use the descriptors by their number: close them only when no thread
    # can still be about to use one, or the next test is handed the same numbers.
    if wait_for_threads("mcph-pump-"):
        for item in made:
            item.release()


def messages(session) -> list[Message]:
    return [event for event in read_trace(session.trace.path) if isinstance(event, Message)]


# --- what is passed on -----------------------------------------------------------------------


def test_a_request_gets_through_and_so_does_the_answer(session, tmp_path):
    proxy = session(script(tmp_path, "ping", PING_SERVER))

    proxy.send(PING)
    assert proxy.read() == PONG
    proxy.close_input()

    assert proxy.read_all() == b""
    assert proxy.finish() == 0


def test_the_bytes_are_passed_on_exactly_whatever_they_are(session, tmp_path):
    payload = os.urandom(200_000)  # newlines, invalid UTF-8, NULs: anything
    proxy = session(script(tmp_path, "cat", CAT_SERVER))
    received = []
    reader = threading.Thread(target=lambda: received.append(proxy.read_all()))
    reader.start()

    proxy.send(payload)
    proxy.close_input()
    reader.join(20)

    assert received == [payload]
    assert proxy.finish() == 0


def test_lines_that_are_not_json_blank_lines_and_crlf_are_forwarded_untouched(session, tmp_path):
    raw_output = b'garbage line\n\n   \r\n{"jsonrpc":"2.0","id":1,"result":{}}\r\nno newline at the end'
    proxy = session(say(tmp_path, "odd", raw_output))

    assert proxy.read_all() == raw_output
    assert proxy.finish() == 0


def test_a_frame_of_a_megabyte_goes_both_ways_and_is_recorded_whole(session, tmp_path):
    big = b'{"jsonrpc":"2.0","id":7,"method":"ping","params":{"data":"' + b"x" * 1_000_000 + b'"}}\n'
    proxy = session(script(tmp_path, "cat", CAT_SERVER))
    received = []
    reader = threading.Thread(target=lambda: received.append(proxy.read_all()))
    reader.start()

    proxy.send(big)
    proxy.close_input()
    reader.join(30)
    proxy.finish()

    assert received == [big]
    sent, echoed = messages(proxy)
    assert sent.size_bytes == echoed.size_bytes == len(big) - 1
    assert (sent.direction, echoed.direction) == ("client_to_server", "server_to_client")
    assert len(sent.payload["params"]["data"]) == 1_000_000


def test_a_chunk_is_passed_on_before_the_frame_is_complete(session, tmp_path):
    proxy = session(script(tmp_path, "cat", CAT_SERVER))

    proxy.send(b'{"jsonrpc":"2.0","id":1,')  # half a frame, no newline yet

    assert proxy.read() == b'{"jsonrpc":"2.0","id":1,'
    proxy.close_input()
    proxy.read_all()
    proxy.finish()


# --- the environment and directory of the server ---------------------------------------------

REPORT_SERVER = """
import json, os, sys
report = {
    "cwd": os.path.realpath(os.getcwd()),
    "only": os.environ.get("ONLY"),
    "inherited": os.environ.get("MCPH_TEST_INHERITED"),
}
sys.stdout.write(json.dumps(report))
sys.stdout.flush()
"""


def test_the_server_gets_the_environment_and_the_directory_it_is_given(session, tmp_path, monkeypatch):
    monkeypatch.setenv("MCPH_TEST_INHERITED", "from the proxy")
    where = tmp_path / "project"
    where.mkdir()
    proxy = session(
        script(tmp_path, "report", REPORT_SERVER), env={"ONLY": "this", "PATH": os.environ["PATH"]}, cwd=where
    )

    report = json.loads(proxy.read_all())

    assert report == {"cwd": os.path.realpath(where), "only": "this", "inherited": None}
    assert proxy.finish() == 0


def test_without_an_environment_the_server_gets_the_one_of_the_proxy_and_its_directory(
    session, tmp_path, monkeypatch
):
    monkeypatch.setenv("MCPH_TEST_INHERITED", "from the proxy")
    proxy = session(script(tmp_path, "report", REPORT_SERVER))

    report = json.loads(proxy.read_all())

    assert report == {"cwd": os.path.realpath(os.getcwd()), "only": None, "inherited": "from the proxy"}
    assert proxy.finish() == 0


# --- what is recorded ------------------------------------------------------------------------


def test_a_request_comes_before_its_answer_in_the_trace_even_when_the_answer_is_first_to_be_passed_on(
    session, tmp_path, monkeypatch
):
    """A fast server can answer before the pump that passed the request on is back at work."""
    real_write = raw._write_all
    answer_passed_on = threading.Event()

    def write(fd, data):
        real_write(fd, data)
        if data == PING:  # the pump that has just passed the request on is held back...
            answer_passed_on.wait(5)
            time.sleep(0.1)  # ...until the answer has been passed on and has had time to be recorded
        elif data == PONG:
            answer_passed_on.set()

    monkeypatch.setattr(raw, "_write_all", write)
    proxy = session(script(tmp_path, "ping", PING_SERVER))

    proxy.send(PING)
    assert proxy.read() == PONG
    proxy.close_input()
    proxy.read_all()
    proxy.finish()

    request, answer = messages(proxy)
    assert (request.kind, answer.kind) == ("request", "response")
    assert answer.latency_ms is not None


def test_the_trace_has_the_session_the_frames_in_order_and_the_latency(session, tmp_path):
    proxy = session(script(tmp_path, "ping", PING_SERVER))

    proxy.send(PING)
    proxy.read()
    proxy.send(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
    proxy.close_input()
    proxy.read_all()
    proxy.finish()
    events = read_trace(proxy.trace.path)

    assert check_trace(events) == [] and is_complete(events)
    assert events[0].proxy_mode == "passthrough" and events[0].upstream.command == proxy.command
    request, response, notification = messages(proxy)
    assert (request.kind, request.method, request.direction) == ("request", "ping", "client_to_server")
    assert (response.kind, response.direction, response.request_id) == ("response", "server_to_client", 1)
    assert response.latency_ms is not None and response.latency_ms >= 0
    assert (notification.kind, notification.method) == ("notification", "notifications/initialized")
    end = events[-1]
    assert isinstance(end, SessionEnd) and end.exit_code == 0 and end.messages == 3


def test_garbage_is_recorded_as_invalid_but_never_dropped(session, tmp_path):
    proxy = session(say(tmp_path, "odd", b"not json\n\n[1,2]\n"))

    assert proxy.read_all() == b"not json\n\n[1,2]\n"
    proxy.finish()

    assert [(m.kind, m.payload) for m in messages(proxy)] == [("invalid", "not json"), ("batch", [1, 2])]


def test_a_last_line_without_a_newline_is_recorded_too(session, tmp_path):
    proxy = session(say(tmp_path, "half", b'{"jsonrpc":"2.0","method":"notifications/x"}'))

    proxy.read_all()
    proxy.finish()

    [last] = messages(proxy)
    assert last.kind == "notification" and last.method == "notifications/x"


def test_secrets_in_frames_are_hidden_in_the_trace_but_not_in_what_is_forwarded(session, tmp_path):
    frame = b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"api_key":"k-1234567890"}}\n'
    proxy = session(script(tmp_path, "cat", CAT_SERVER))

    proxy.send(frame)
    assert proxy.read() == frame  # the server and the client see the real thing
    proxy.close_input()
    proxy.read_all()
    proxy.finish()

    request, _ = messages(proxy)
    assert request.payload["params"]["api_key"] == "***" and request.redacted == 1
    assert "k-1234567890" not in proxy.trace.path.read_text()


def test_nothing_is_hidden_when_redaction_is_off(session, tmp_path):
    proxy = session(script(tmp_path, "cat", CAT_SERVER), redactor=Redactor(enabled=False))

    proxy.send(b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"api_key":"k-1234567890"}}\n')
    proxy.close_input()
    proxy.read_all()
    proxy.finish()

    assert "k-1234567890" in proxy.trace.path.read_text()


# --- how the server ends ---------------------------------------------------------------------


def test_the_exit_code_of_the_server_is_the_exit_code_of_the_proxy_and_is_in_the_trace(session, tmp_path):
    proxy = session(say(tmp_path, "fails", PONG, code=3))

    assert proxy.read_all() == PONG
    assert proxy.finish() == 3
    assert read_trace(proxy.trace.path)[-1].exit_code == 3


def test_a_server_that_is_killed_leaves_a_complete_trace_with_128_plus_the_signal(session, tmp_path):
    crash = script(
        tmp_path,
        "crash",
        f"""
        import os, signal, sys
        os.write(1, {PONG!r})
        os.kill(os.getpid(), signal.SIGKILL)
        """,
    )
    proxy = session(crash)

    assert proxy.read_all() == PONG
    assert proxy.finish() == 137
    events = read_trace(proxy.trace.path)
    assert check_trace(events) == [] and is_complete(events)
    assert events[-1].exit_code == 137 and len(messages(proxy)) == 1


def test_the_stderr_of_the_server_is_not_touched(session, tmp_path, capfd):
    proxy = session(say(tmp_path, "talks", PONG, stderr="warning: something odd\n"))

    assert proxy.read_all() == PONG  # stdout carries only the protocol
    proxy.finish()

    assert "warning: something odd" in capfd.readouterr().err


def test_a_client_that_closes_its_input_lets_the_server_see_the_end(session, tmp_path):
    waits = script(
        tmp_path,
        "waits",
        """
        import os, sys
        while os.read(0, 4096):
            pass
        os.write(1, b"input closed\\n")
        """,
    )
    proxy = session(waits)

    proxy.send(b"hello\n")
    proxy.close_input()

    assert proxy.read_all() == b"input closed\n"
    assert proxy.finish() == 0


def test_a_server_that_exits_at_once_does_not_hurt_a_client_that_keeps_writing(session, tmp_path):
    proxy = session(say(tmp_path, "gone", b"bye\n", code=2))
    assert proxy.read_all() == b"bye\n"
    assert proxy.finish() == 2

    proxy.send(PING)  # nobody is reading any more; nothing breaks
    proxy.close_input()


def test_a_client_that_has_gone_ends_the_server_too(session, tmp_path):
    talks = script(
        tmp_path,
        "talks",
        """
        import os, time
        while True:
            os.write(1, b"still here\\n")
            time.sleep(0.01)
        """,
    )
    proxy = session(talks)
    proxy.read()
    proxy._close(proxy._from_proxy_r)  # the client stops reading

    assert proxy.finish() == 143  # the server was asked to stop (SIGTERM)


def test_the_proxy_does_not_wait_for_something_the_server_left_holding_its_output(session, tmp_path, monkeypatch):
    monkeypatch.setattr(raw, "DRAIN_SECONDS", 0.3)
    leaves = script(
        tmp_path,
        "leaves",
        f"""
        import os, subprocess, sys
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(2)"])  # inherits stdout
        os.write(1, {PONG!r})
        """,
    )
    proxy = session(leaves)
    started = time.monotonic()

    assert proxy.read(len(PONG)) == PONG
    assert proxy.finish() == 0
    assert time.monotonic() - started < 4


# --- a server that cannot be started ---------------------------------------------------------


def test_a_command_that_does_not_exist_gives_127_and_a_trace_that_says_so(session, tmp_path):
    proxy = session([nothing_to_run(tmp_path)])

    assert proxy.finish() == 127
    assert any("cannot start" in line and "No such file" in line for line in proxy.logs)
    events = read_trace(proxy.trace.path)
    assert is_complete(events) and events[-1].exit_code == 127 and not messages(proxy)


def test_a_file_that_cannot_be_executed_gives_126(session, tmp_path):
    not_executable = tmp_path / "plain.txt"
    not_executable.write_text("hello")
    not_executable.chmod(0o644)

    proxy = session([str(not_executable)])

    assert proxy.finish() == 126
    assert any("cannot start" in line and "Permission denied" in line for line in proxy.logs)


# --- when the trace fails --------------------------------------------------------------------


def test_a_trace_that_stops_working_never_stops_the_forwarding(session, tmp_path):
    proxy = session(script(tmp_path, "cat", CAT_SERVER))

    class Full:
        def write(self, text):
            raise OSError(28, "No space left on device")

        def flush(self):  # pragma: no cover
            pass

        def close(self):
            pass

    proxy.trace._file.close()
    proxy.trace._file = Full()

    proxy.send(PING)
    assert proxy.read() == PING  # still forwarded
    proxy.send(PING)
    assert proxy.read() == PING
    proxy.close_input()
    proxy.read_all()

    assert proxy.finish() == 0
    stopped = [line for line in proxy.logs if "the trace stopped" in line]
    assert len(stopped) == 1 and "No space left on device" in stopped[0]


def test_any_failure_in_the_trace_is_reported_once_and_forwarding_goes_on(session, tmp_path, monkeypatch):
    def broken(self, *args, **kwargs):
        raise RuntimeError("bug in the trace")

    monkeypatch.setattr(TraceWriter, "message", broken)
    proxy = session(script(tmp_path, "cat", CAT_SERVER))

    proxy.send(PING)
    assert proxy.read() == PING
    proxy.send(PING)
    assert proxy.read() == PING
    proxy.close_input()
    proxy.read_all()

    assert proxy.finish() == 0
    assert [line for line in proxy.logs if "the trace stopped" in line] == [
        "mcph proxy: the trace stopped (RuntimeError: bug in the trace); forwarding goes on"
    ]


# --- the client descriptors ------------------------------------------------------------------


def test_a_closed_input_descriptor_counts_as_the_end_of_the_client(tmp_path):
    out_read, out_write = os.pipe()
    read_end, write_end = os.pipe()
    os.close(read_end)  # reading from it will fail
    trace = TraceWriter(tmp_path / "t.jsonl", proxy_mode="passthrough", upstream=Upstream(transport="stdio"))
    trace.start()
    command = say(tmp_path, "quick", b"hi\n")

    try:
        code = run_proxy(command, trace, client_in=read_end, client_out=out_write)
        os.close(out_write)
        assert os.read(out_read, 100) == b"hi\n"
    finally:
        os.close(write_end)
        os.close(out_read)

    assert code == 0


def test_a_client_input_that_never_blocks_is_waited_for_and_not_taken_for_its_end(session, tmp_path):
    proxy = session(script(tmp_path, "ping", PING_SERVER), input_blocks=False)
    time.sleep(0.3)  # the proxy finds nothing to read yet: that is not the end of the input

    proxy.send(PING)

    assert proxy.read() == PONG
    proxy.close_input()
    assert proxy.read_all() == b""
    assert proxy.finish() == 0


def test_a_client_output_that_never_blocks_is_waited_for_when_it_is_full(session, tmp_path):
    payload = os.urandom(1_000_000)  # far more than a pipe holds
    proxy = session(script(tmp_path, "cat", CAT_SERVER), output_blocks=False)

    def write_it():
        proxy.send(payload)
        proxy.close_input()

    writer = threading.Thread(target=write_it)
    writer.start()
    time.sleep(0.3)  # the client reads nothing yet, so the pipe to it fills up

    assert proxy.read_all() == payload  # nothing was lost, and the server was not taken for gone
    writer.join(20)
    assert proxy.finish() == 0


# --- signals ---------------------------------------------------------------------------------

LISTENS = """
import os, signal, sys, time
def note(signum, frame):
    os.write(1, ("got " + signal.Signals(signum).name + "\\n").encode())
    sys.exit(0)
for name in ("SIGINT", "SIGTERM", "SIGHUP"):
    signal.signal(getattr(signal, name), note)
os.write(1, b"ready\\n")
time.sleep(30)
"""


@pytest.mark.parametrize("name", ["SIGINT", "SIGTERM", "SIGHUP"])
def test_a_signal_sent_to_the_proxy_reaches_the_server_once(tmp_path, name):
    out_read, out_write = os.pipe()
    in_read, in_write = os.pipe()
    trace = TraceWriter(tmp_path / "t.jsonl", proxy_mode="passthrough", upstream=Upstream(transport="stdio"))
    trace.start()
    command = script(tmp_path, "listens", LISTENS)
    before = {n: signal.getsignal(getattr(signal, n)) for n in ("SIGINT", "SIGTERM", "SIGHUP")}

    def send_when_ready():
        assert os.read(out_read, 100) == b"ready\n"
        os.kill(os.getpid(), getattr(signal, name))

    sender = threading.Thread(target=send_when_ready, daemon=True)
    sender.start()
    try:
        code = run_proxy(command, trace, client_in=in_read, client_out=out_write)
        os.close(out_write)
        output = os.read(out_read, 100)
    finally:
        sender.join(5)
        for fd in (in_read, in_write, out_read):
            os.close(fd)

    assert output == f"got {name}\n".encode()  # once
    assert code == 0  # the server chose to exit cleanly
    assert is_complete(read_trace(trace.path))
    assert {n: signal.getsignal(getattr(signal, n)) for n in before} == before  # restored


def test_a_server_that_does_not_handle_the_signal_dies_of_it_and_the_proxy_says_so(tmp_path):
    out_read, out_write = os.pipe()
    in_read, in_write = os.pipe()
    trace = TraceWriter(tmp_path / "t.jsonl", proxy_mode="passthrough", upstream=Upstream(transport="stdio"))
    trace.start()
    sleeps = script(tmp_path, "sleeps", 'import os, time\nos.write(1, b"ready\\n")\ntime.sleep(30)\n')

    def send_when_ready():
        os.read(out_read, 100)
        os.kill(os.getpid(), signal.SIGTERM)

    sender = threading.Thread(target=send_when_ready, daemon=True)
    sender.start()
    try:
        code = run_proxy(sleeps, trace, client_in=in_read, client_out=out_write)
    finally:
        sender.join(5)
        for fd in (in_read, in_write, out_read, out_write):
            os.close(fd)

    assert code == 143
    assert read_trace(trace.path)[-1].exit_code == 143


def test_signals_are_left_alone_when_the_proxy_does_not_run_in_the_main_thread(session, tmp_path):
    seen = []
    proxy = session(script(tmp_path, "ping", PING_SERVER))
    seen.append(signal.getsignal(signal.SIGTERM))  # the session already runs in a thread

    proxy.close_input()
    proxy.read_all()
    proxy.finish()

    assert seen == [signal.getsignal(signal.SIGTERM)]


def test_the_exit_code_of_a_server_that_was_killed_by_a_signal_is_128_plus_it():
    assert [exit_code(code) for code in (0, 1, 3, 255, -9, -15, -2)] == [0, 1, 3, 255, 137, 143, 130]


def test_the_proxy_runs_the_command_it_is_given_without_a_shell(session, tmp_path):
    proxy = session([sys.executable, "-c", "import sys; sys.stdout.write(repr(sys.argv[1:]))", "a b", "*", "$HOME;"])

    assert proxy.read_all() == b"['a b', '*', '$HOME;']"
    assert proxy.finish() == 0
