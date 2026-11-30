"""The listener: its options, its port, its safety checks, and serving (the real uvicorn, in-process)."""

import asyncio
import contextlib
import errno
import json
import os
import signal
import socket
import threading
import time
from pathlib import Path

import httpx2
import pytest
from asgi_driver import Reply, call

from mcph.proxy import listener as listener_module
from mcph.proxy.asgi import Out
from mcph.proxy.listener import (
    Bound,
    Listen,
    ListenError,
    bind,
    guard,
    is_loopback,
    listen_options,
    serve,
)


def loopback_listen(**fields) -> Listen:
    return listen_options(host="127.0.0.1", port=0, **fields)


# --- the options ----------------------------------------------------------------------------------------


def test_the_defaults_are_loopback_port_8080_and_the_path_mcp():
    assert listen_options() == Listen("127.0.0.1", 8080, "/mcp", None, False)


def test_localhost_means_one_address_so_that_the_url_says_where_it_is():
    assert listen_options(host="LocalHost").host == "127.0.0.1"


def test_an_ipv6_address_may_be_given_in_brackets():
    assert listen_options(host="[::1]").host == "::1"


@pytest.mark.parametrize("host", ["127.0.0.1", "127.8.9.10", "::1"])
def test_a_loopback_address_is_always_fine(host):
    assert listen_options(host=host).host == host


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.5", "example.com"])
def test_any_other_address_needs_allow_remote_and_the_refusal_says_why(host):
    with pytest.raises(ListenError) as refusal:
        listen_options(host=host)

    message = str(refusal.value)
    assert f"--host {host} is not a loopback address" in message
    assert "anyone who can reach this port could use it" in message
    assert "--allow-remote" in message
    assert listen_options(host=host, allow_remote=True).host == host


def test_an_empty_host_is_refused():
    with pytest.raises(ListenError, match="--host is empty"):
        listen_options(host="  ")


@pytest.mark.parametrize("port", [0, 1, 8080, 65535])
def test_a_port_number_is_accepted(port):
    assert listen_options(port=port).port == port


@pytest.mark.parametrize("port", [-1, 65536, 100000])
def test_a_number_that_is_not_a_port_is_refused_and_zero_is_explained(port):
    with pytest.raises(ListenError, match=r"is not a port number \(0 to 65535; 0 lets mcph pick a free one\)"):
        listen_options(port=port)


@pytest.mark.parametrize("path", ["/", "/mcp", "/a/b-c_d.e~f", "/tools/mcp/", "/a%20b", "/v1/mcp:stream"])
def test_a_url_path_is_accepted(path):
    assert listen_options(path=path).path == path


@pytest.mark.parametrize("path", ["", "mcp", "/a b", "/a?x=1", "/a#b", "/é", "//x y"])
def test_something_that_is_not_a_url_path_is_refused(path):
    with pytest.raises(ListenError, match="is not a URL path"):
        listen_options(path=path)


def test_a_ready_file_in_a_directory_that_exists_is_accepted(tmp_path):
    assert listen_options(ready_file=tmp_path / "ready").ready_file == tmp_path / "ready"


def test_a_ready_file_that_is_a_directory_is_refused(tmp_path):
    with pytest.raises(ListenError, match="--ready-file .* is a directory"):
        listen_options(ready_file=tmp_path)


def test_a_ready_file_in_a_directory_that_does_not_exist_is_refused(tmp_path):
    with pytest.raises(ListenError, match="the directory of --ready-file .* does not exist"):
        listen_options(ready_file=tmp_path / "missing" / "ready")


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("localhost", True),
        ("LOCALHOST", True),
        ("127.0.0.1", True),
        ("127.200.0.9", True),
        ("::1", True),
        ("[::1]", True),
        (None, False),
        ("", False),
        ("0.0.0.0", False),
        ("::", False),
        ("192.168.0.1", False),
        ("example.com", False),
        ("127.0.0.1.evil.example", False),
        ("localhost.evil.example", False),
    ],
)
def test_what_is_a_loopback_name(name, expected):
    assert is_loopback(name) is expected


# --- the port --------------------------------------------------------------------------------------------


def test_port_zero_is_a_free_port_and_the_url_says_which():
    bound = bind(loopback_listen())
    try:
        assert bound.port != 0 and bound.sock.getsockname()[1] == bound.port
        assert bound.url == f"http://127.0.0.1:{bound.port}/mcp"
        assert bound.loopback
    finally:
        bound.sock.close()


def test_the_path_is_in_the_url():
    bound = bind(listen_options(host="127.0.0.1", port=0, path="/tools/mcp"))
    try:
        assert bound.url == f"http://127.0.0.1:{bound.port}/tools/mcp"
    finally:
        bound.sock.close()


def test_an_ipv6_address_is_in_brackets_in_the_url():
    bound = Bound(sock=object(), listen=Listen("::1", 80, "/x/y", None, False), port=1234)  # type: ignore[arg-type]

    assert bound.url == "http://[::1]:1234/x/y"
    assert bound.loopback


def test_an_ipv6_loopback_address_can_be_bound():
    try:
        bound = bind(listen_options(host="::1", port=0))
    except ListenError:
        pytest.skip("no IPv6 loopback on this machine")
    try:
        assert bound.url == f"http://[::1]:{bound.port}/mcp"
    finally:
        bound.sock.close()


def test_a_port_that_is_taken_is_reported_with_a_way_out():
    first = bind(loopback_listen())
    first.sock.listen()  # a port is taken once something listens on it
    try:
        with pytest.raises(ListenError) as taken:
            bind(listen_options(host="127.0.0.1", port=first.port))
    finally:
        first.sock.close()

    assert str(taken.value) == (
        f"cannot listen on 127.0.0.1:{first.port}: Address already in use (--port 0 picks a free port)"
    )


def test_an_address_that_is_not_this_machines_is_reported_without_that_hint():
    with pytest.raises(ListenError) as refused:
        bind(listen_options(host="203.0.113.1", port=0, allow_remote=True))  # TEST-NET-3: nobody's

    assert str(refused.value).startswith("cannot listen on 203.0.113.1:0: ")
    assert "--port 0" not in str(refused.value)


def test_a_host_that_cannot_be_resolved_is_reported(monkeypatch):
    def fail(*args, **kwargs):
        raise socket.gaierror(8, "nodename nor servname provided, or not known")

    monkeypatch.setattr(listener_module.socket, "getaddrinfo", fail)

    with pytest.raises(ListenError, match="cannot listen on no.such.host: nodename nor servname"):
        bind(listen_options(host="no.such.host", allow_remote=True))


def test_binding_removes_a_ready_file_that_an_earlier_run_left(tmp_path):
    ready = tmp_path / "ready"
    ready.write_text("http://127.0.0.1:1/mcp\n")

    bound = bind(loopback_listen(ready_file=ready))
    bound.sock.close()

    assert not ready.exists()  # it would say "ready" when nothing is


def test_a_ready_file_that_cannot_be_removed_is_reported(tmp_path, monkeypatch):
    ready = tmp_path / "ready"
    ready.write_text("old\n")

    def deny(self, missing_ok=False):
        raise PermissionError(errno.EACCES, "Permission denied")

    with monkeypatch.context() as patched:
        patched.setattr(Path, "unlink", deny)
        with pytest.raises(ListenError, match=r"cannot remove the old .*ready: Permission denied"):
            bind(loopback_listen(ready_file=ready))


# --- the safety of a listener on loopback ---------------------------------------------------------------


async def through(scope, receive, send):
    out = Out(send)
    await out.start(200, [("content-length", "7")])
    await out.body(b"through")


def ask(app, *, host="127.0.0.1:8080", origin=None) -> Reply:
    headers = [("origin", origin)] if origin is not None else []
    return asyncio.run(call(app, Reply(), "POST", headers=headers, body=b"{}", host=host))


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "127.0.0.1:8080", "localhost:3000", "LOCALHOST", "[::1]:80", "127.9.9.9:1"],
)
def test_a_request_for_a_loopback_host_goes_through(host):
    reply = ask(guard(through), host=host)

    assert (reply.status, reply.body) == (200, b"through")


@pytest.mark.parametrize(
    "host",
    ["evil.example", "evil.example:8080", "127.0.0.1.evil.example", "0.0.0.0:8080", "192.168.1.5", "[::1", None],
)
def test_a_request_for_any_other_host_is_refused_with_421(host):
    logs = []

    reply = ask(guard(through, logs.append), host=host)

    assert reply.status == 421
    message = json.loads(reply.body)["error"]["message"]
    assert message.startswith("mcph proxy: refused a request for the host ")
    assert "only a loopback host name is answered" in message
    assert logs == [message]


@pytest.mark.parametrize(
    "origin", ["http://localhost:3000", "http://127.0.0.1", "https://[::1]:8443", "HTTP://LOCALHOST"]
)
def test_a_request_from_a_loopback_origin_goes_through(origin):
    assert ask(guard(through), origin=origin).status == 200


@pytest.mark.parametrize(
    "origin", ["http://evil.example", "null", "http://localhost.evil.example", "chrome-extension://abc", "evil"]
)
def test_a_request_from_any_other_origin_is_refused_with_403(origin):
    logs = []

    reply = ask(guard(through, logs.append), origin=origin)

    assert reply.status == 403
    message = json.loads(reply.body)["error"]["message"]
    assert message.startswith("mcph proxy: refused a request from the origin ")
    assert logs == [message]


def test_the_host_is_checked_before_the_origin():
    assert ask(guard(through), host="evil.example", origin="http://evil.example").status == 421


def test_a_refusal_is_said_once_however_often_it_is_tried_and_again_when_it_is_another():
    logs = []
    app = guard(through, logs.append)

    for _ in range(3):
        ask(app, host="evil.example")
    ask(app, host="other.example")
    ask(app, host="evil.example")

    assert len(logs) == 3 and "other.example" in logs[1]


def test_something_that_is_not_an_http_request_is_not_checked():
    seen = []

    async def app(scope, receive, send):
        seen.append(scope["type"])

    asyncio.run(guard(app)({"type": "lifespan"}, None, None))

    assert seen == ["lifespan"]


# --- serving: the real uvicorn, in this process ------------------------------------------------------


class Served:
    """What a test needs to serve an application and to talk to it from another thread."""

    def __init__(self, tmp_path: Path, monkeypatch, *, listen: Listen | None = None):
        monkeypatch.setattr(listener_module, "_SIGNALS", [signal.SIGUSR1])
        self.ready = tmp_path / "ready"
        self.listen = listen or loopback_listen(ready_file=self.ready)
        self.bound = bind(self.listen)
        self.logs: list[str] = []
        self.calls: list[str] = []
        self.shutdown = asyncio.Event()  # for an application that has something to end at the shutdown
        self.errors: list[BaseException] = []

    def begin_shutdown(self) -> None:
        self.calls.append("begin_shutdown")
        self.shutdown.set()

    async def close(self) -> None:
        self.calls.append("close")

    def wait_until_ready(self) -> None:
        deadline = time.monotonic() + 15
        while not any("listening on" in line for line in self.logs):
            assert time.monotonic() < deadline, "the listener did not become ready"
            time.sleep(0.01)

    def serve(self, app, then=None, *, signals: int = 1, close=None, lifespan=None) -> int:
        """Serve ``app``; ``then(url)`` runs in a thread once it is ready, and a signal ends it."""

        def drive() -> None:
            try:
                self.wait_until_ready()
                if then is not None:
                    then(self.bound.url)
            except BaseException as exc:  # noqa: BLE001  the thread must always send its signal
                self.errors.append(exc)
            finally:
                for _ in range(signals):
                    os.kill(os.getpid(), signal.SIGUSR1)
                    time.sleep(0.05)

        # With nothing to do and no signal to send, the listener ends by itself.
        thread = threading.Thread(target=drive, daemon=True) if then or signals else None
        if thread is not None:
            thread.start()
        code = serve(
            app,
            self.bound,
            begin_shutdown=self.begin_shutdown,
            close=close or self.close,
            log=self.logs.append,
            lifespan=lifespan,
        )
        if thread is not None:
            thread.join(15)
        if self.errors:
            raise self.errors[0]
        return code


async def pong(scope, receive, send):
    out = Out(send)
    await out.start(200, [("content-length", "4")])
    await out.body(b"pong")


def test_it_serves_says_where_and_stops_on_a_signal_with_exit_code_zero(tmp_path, monkeypatch):
    s = Served(tmp_path, monkeypatch)
    seen = {}

    def then(url):
        seen["reply"] = httpx2.get(url, timeout=10)
        seen["ready_file"] = s.ready.read_text()

    code = s.serve(pong, then)

    assert code == 0
    assert (seen["reply"].status_code, seen["reply"].text) == (200, "pong")
    assert seen["ready_file"] == s.bound.url + "\n"  # a whole line, in one piece
    assert s.logs == [f"mcph proxy: listening on {s.bound.url}"]
    assert s.calls == ["begin_shutdown", "close"]  # what is idle first, what was opened last
    assert not s.ready.exists()  # it said "ready"; it must not say so after the end


def test_no_ready_file_is_needed(tmp_path, monkeypatch):
    s = Served(tmp_path, monkeypatch, listen=loopback_listen())

    code = s.serve(pong, lambda url: httpx2.get(url, timeout=10))

    assert code == 0 and s.logs == [f"mcph proxy: listening on {s.bound.url}"]


def test_a_request_for_a_host_that_is_not_loopback_is_refused_by_the_real_server(tmp_path, monkeypatch):
    s = Served(tmp_path, monkeypatch)
    seen = {}

    def then(url):
        seen["evil"] = httpx2.get(url, headers={"Host": "evil.example"}, timeout=10)
        seen["good"] = httpx2.get(url, timeout=10)

    s.serve(pong, then)

    assert (seen["evil"].status_code, seen["good"].status_code) == (421, 200)
    assert "refused a request for the host 'evil.example'" in s.logs[-1]


def test_the_checks_of_a_loopback_listener_are_off_when_the_listener_is_not_on_loopback(tmp_path, monkeypatch):
    listen = listen_options(host="0.0.0.0", port=0, allow_remote=True)
    s = Served(tmp_path, monkeypatch, listen=listen)
    seen = {}

    def then(url):
        port = s.bound.port
        seen["reply"] = httpx2.get(f"http://127.0.0.1:{port}/mcp", headers={"Host": "any.example"}, timeout=10)

    s.serve(pong, then)

    assert not s.bound.loopback
    assert seen["reply"].status_code == 200  # it is the user's decision to be reachable


def test_an_event_stream_that_a_client_keeps_open_does_not_hold_the_stop_up(tmp_path, monkeypatch):
    s = Served(tmp_path, monkeypatch)
    seen = {}

    async def stream(scope, receive, send):
        out = Out(send)
        await out.start(200, [("content-type", "text/event-stream")])
        await out.body(b": open\n\n", more=True)
        await s.shutdown.wait()  # what mcph does for its streams: end them at once
        await out.body()

    def then(url):
        with httpx2.Client(timeout=30) as client, client.stream("GET", url) as response:
            body = response.iter_bytes()
            seen["first"] = next(body)
            seen["started"] = time.monotonic()
            os.kill(os.getpid(), signal.SIGUSR1)
            seen["rest"] = b"".join(body)
            seen["ended"] = time.monotonic()

    started = time.monotonic()
    code = s.serve(stream, then)

    assert code == 0
    assert seen["first"] == b": open\n\n" and seen["rest"] == b""  # ended cleanly, not cut
    assert seen["ended"] - seen["started"] < 3  # not the whole grace period
    assert time.monotonic() - started < 4


def test_a_request_that_is_still_running_when_the_grace_is_over_is_cut_and_the_stop_goes_on(tmp_path, monkeypatch):
    monkeypatch.setattr(listener_module, "SHUTDOWN_GRACE_SECONDS", 1)
    s = Served(tmp_path, monkeypatch)
    outcome = []

    async def hang(scope, receive, send):
        await asyncio.sleep(60)

    def then(url):
        def request():
            try:
                httpx2.get(url, timeout=30)
                outcome.append("answered")
            except httpx2.HTTPError as exc:
                outcome.append(type(exc).__name__)

        thread = threading.Thread(target=request, daemon=True)
        thread.start()
        time.sleep(0.3)  # the request is in
        os.kill(os.getpid(), signal.SIGUSR1)
        thread.join(15)

    started = time.monotonic()
    code = s.serve(hang, then, signals=0)

    assert code == 0 and s.calls == ["begin_shutdown", "close"]
    assert outcome  # the client was not left waiting
    assert 0.5 < time.monotonic() - started < 10
    # what uvicorn says about it is said the way mcph says things
    assert any(line.startswith("mcph proxy: Cancel 1 running task(s)") for line in s.logs)


def test_a_second_signal_does_not_wait_for_the_requests_that_are_running(tmp_path, monkeypatch):
    monkeypatch.setattr(listener_module, "SHUTDOWN_GRACE_SECONDS", 60)
    s = Served(tmp_path, monkeypatch)

    async def hang(scope, receive, send):
        await asyncio.sleep(60)

    def then(url):
        threading.Thread(target=lambda: _quiet(lambda: httpx2.get(url, timeout=60)), daemon=True).start()
        time.sleep(0.3)

    started = time.monotonic()
    code = s.serve(hang, then, signals=2)

    assert code == 0
    assert time.monotonic() - started < 10  # not a minute


def _quiet(action):
    try:
        action()
    except httpx2.HTTPError:
        pass


def test_closing_what_the_application_opened_can_fail_without_failing_the_stop(tmp_path, monkeypatch):
    s = Served(tmp_path, monkeypatch)

    async def broken_close() -> None:
        raise RuntimeError("the server is gone")

    code = s.serve(pong, close=broken_close)

    assert code == 0
    assert s.logs[-1] == "mcph proxy: closing the connection to the server failed (RuntimeError: the server is gone)"


def test_a_listener_that_fails_is_reported_and_the_application_is_still_closed(tmp_path, monkeypatch):
    s = Served(tmp_path, monkeypatch)

    async def fails(self, sockets=None):
        raise RuntimeError("boom")

    monkeypatch.setattr(listener_module._Server, "serve", fails)

    code = serve(pong, s.bound, begin_shutdown=s.begin_shutdown, close=s.close, log=s.logs.append)

    assert code == 1
    assert s.logs == ["mcph proxy: the listener stopped (RuntimeError: boom)"]
    assert s.calls == ["close"] and not s.ready.exists()  # it never said "ready"


def test_a_ready_file_that_cannot_be_written_stops_the_listener_with_a_message(tmp_path, monkeypatch):
    s = Served(tmp_path, monkeypatch)

    def cannot(bound, log):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(listener_module, "_announce", cannot)

    code = s.serve(pong, signals=0)

    assert code == 1
    assert s.logs == [f"mcph proxy: cannot write {s.ready}: No space left on device"]
    assert s.calls == ["begin_shutdown", "close"]


def test_a_signal_before_the_listener_is_up_stops_it_without_saying_ready(tmp_path, monkeypatch):
    s = Served(tmp_path, monkeypatch)

    async def slow_start(self, sockets=None):  # up when it is told to stop, which is early
        while not self.should_exit:
            await asyncio.sleep(0.01)

    monkeypatch.setattr(listener_module._Server, "serve", slow_start)

    def drive() -> None:
        time.sleep(0.2)
        os.kill(os.getpid(), signal.SIGUSR1)

    threading.Thread(target=drive, daemon=True).start()
    code = serve(pong, s.bound, begin_shutdown=s.begin_shutdown, close=s.close, log=s.logs.append)

    assert code == 0 and s.logs == [] and s.calls == ["begin_shutdown", "close"]


def test_uvicorn_is_kept_from_handling_the_signals_itself(tmp_path, monkeypatch):
    """It would send the signal again when it has stopped, and the process would end before the trace does."""
    import uvicorn

    before = signal.getsignal(signal.SIGTERM)
    server = listener_module._Server(uvicorn.Config(pong))

    with server.capture_signals():
        assert signal.getsignal(signal.SIGTERM) is before

    assert signal.getsignal(signal.SIGTERM) is before


# --- an application with a lifespan (the gateway's) -------------------------------------------------------


def noting(s: Served):
    """A lifespan that notes in ``s.calls`` when it is entered and left."""

    @contextlib.asynccontextmanager
    async def lifespan():
        s.calls.append("entered")
        try:
            yield
        finally:
            s.calls.append("left")

    return lifespan


def test_a_lifespan_is_entered_before_the_port_is_served_and_left_at_the_signal_before_the_close(
    tmp_path, monkeypatch
):
    s = Served(tmp_path, monkeypatch)
    seen = {}

    def then(url):
        seen["reply"] = httpx2.get(url, timeout=10)
        seen["calls"] = list(s.calls)

    code = s.serve(pong, then, lifespan=noting(s))

    assert code == 0 and seen["reply"].status_code == 200
    assert seen["calls"] == ["entered"]  # up before the first request, and not left while serving
    assert s.calls == ["entered", "begin_shutdown", "left", "close"]
    assert s.logs == [f"mcph proxy: listening on {s.bound.url}"]


def test_the_lifespan_is_given_the_time_it_needs_to_close_what_it_opened(tmp_path, monkeypatch):
    """Closing a session takes a while (a process is told to stop); the listener must wait for it."""
    s = Served(tmp_path, monkeypatch)

    @contextlib.asynccontextmanager
    async def lifespan():
        try:
            yield
        finally:
            for _ in range(10):
                await asyncio.sleep(0.03)
            s.calls.append("closed what it opened")

    code = s.serve(pong, lifespan=lifespan)

    assert code == 0
    assert s.calls == ["begin_shutdown", "closed what it opened", "close"]


def test_the_lifespan_is_left_at_the_first_signal_so_that_a_stream_it_ends_does_not_hold_the_stop_up(
    tmp_path, monkeypatch
):
    """What FastMCP does: the streams that its clients hold open end when its lifespan ends."""
    s = Served(tmp_path, monkeypatch)
    seen = {}
    over = asyncio.Event()

    @contextlib.asynccontextmanager
    async def lifespan():
        try:
            yield
        finally:
            over.set()

    async def stream(scope, receive, send):
        out = Out(send)
        await out.start(200, [("content-type", "text/event-stream")])
        await out.body(b": open\n\n", more=True)
        await over.wait()
        await out.body()

    def then(url):
        with httpx2.Client(timeout=30) as client, client.stream("GET", url) as response:
            body = response.iter_bytes()
            seen["first"] = next(body)
            seen["started"] = time.monotonic()
            os.kill(os.getpid(), signal.SIGUSR1)
            seen["rest"] = b"".join(body)
            seen["ended"] = time.monotonic()

    code = s.serve(stream, then, lifespan=lifespan)

    assert code == 0
    assert seen["first"] == b": open\n\n" and seen["rest"] == b""  # ended cleanly, not cut
    assert seen["ended"] - seen["started"] < 3  # not the whole grace period


class Broken:
    """A lifespan that cannot be entered."""

    async def __aenter__(self):
        raise RuntimeError("the server is gone")

    async def __aexit__(self, *exc):
        return None


def test_a_lifespan_that_cannot_be_entered_stops_the_listener_and_its_error_comes_after_the_clean_up(
    tmp_path, monkeypatch
):
    s = Served(tmp_path, monkeypatch)
    watchdog = threading.Timer(10, lambda: os.kill(os.getpid(), signal.SIGUSR1))  # if it wrongly goes on serving
    watchdog.start()

    try:
        with pytest.raises(RuntimeError, match="the server is gone"):
            s.serve(pong, lifespan=Broken, signals=0)
    finally:
        watchdog.cancel()

    assert s.calls == ["close"]  # what the application opened is still closed
    assert s.logs == [] and not s.ready.exists()  # nothing was served, nobody was told it was ready


def test_a_signal_while_the_lifespan_is_still_being_entered_cancels_that_and_stops_without_serving(
    tmp_path, monkeypatch
):
    s = Served(tmp_path, monkeypatch)

    class Slow:
        async def __aenter__(self):
            s.calls.append("entering")
            try:
                await asyncio.sleep(20)
            except asyncio.CancelledError:
                s.calls.append("cancelled")
                raise

        async def __aexit__(self, *exc):
            return None

    def drive() -> None:
        deadline = time.monotonic() + 15
        while "entering" not in s.calls and time.monotonic() < deadline:
            time.sleep(0.01)
        os.kill(os.getpid(), signal.SIGUSR1)

    threading.Thread(target=drive, daemon=True).start()
    code = serve(pong, s.bound, begin_shutdown=s.begin_shutdown, close=s.close, log=s.logs.append, lifespan=Slow)

    assert code == 0 and s.logs == [] and not s.ready.exists()
    assert s.calls == ["entering", "begin_shutdown", "cancelled", "close"]


def test_a_lifespan_that_fails_when_it_is_left_is_reported_and_the_stop_goes_on(tmp_path, monkeypatch):
    s = Served(tmp_path, monkeypatch)

    class Stubborn:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *exc):
            raise RuntimeError("the session did not close")

    code = s.serve(pong, lifespan=Stubborn)

    assert code == 0 and s.calls == ["begin_shutdown", "close"]
    assert s.logs[-1] == (
        "mcph proxy: closing the connections to the servers failed (RuntimeError: the session did not close)"
    )
