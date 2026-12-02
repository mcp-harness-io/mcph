"""End-to-end tests: ``mcph proxy --server NAME --transport http`` in front of http servers.

The proxy is a process of its own that listens on a port, a real client connects to it by
URL, and the proxy talks to real servers: the demo server over HTTP without auth, with a
bearer token and with OAuth. Clients of both protocol generations are tried.
"""

import asyncio
import os
import signal
import subprocess
import threading
import time

import httpx2
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from proxy_clients import MCPH, TIMEOUT, finished, free_port, messages_of
from stored_logins import expire_stored_token, stored_login

from mcph.trace import check_trace

pytestmark = pytest.mark.e2e

SECRET = "e2e-secret-token"  # the demo server's valid bearer token
VARIABLE = "E2E_TOKEN"
ACCEPT = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e2e", "version": "0"}},
}


class Listener:
    """``mcph proxy --server NAME --transport http`` as a process, and the URL it listens on."""

    def __init__(self, project, directory, name: str, options: tuple[str, ...], env: dict[str, str]):
        self.ready = directory / "ready.url"
        self.trace = directory / "trace.jsonl"
        self.stderr_path = directory / "proxy.stderr"
        self._stderr = self.stderr_path.open("wb")
        self.process = subprocess.Popen(
            [
                *MCPH,
                "-c",
                str(project.config_path),
                "proxy",
                "--server",
                name,
                "--transport",
                "http",
                "--ready-file",
                str(self.ready),
                "--trace-out",
                str(self.trace),
                *(options or ("--port", "0")),
            ],
            stderr=self._stderr,
            cwd=directory,  # nothing may depend on where the proxy runs
            env={**os.environ, **env},
        )
        self.url = self._wait_until_ready()

    def _wait_until_ready(self) -> str:
        deadline = time.monotonic() + TIMEOUT
        while not self.ready.exists():
            code = self.process.poll()
            assert code is None, f"the proxy ended ({code}) before it was ready:\n{self.stderr}"
            assert time.monotonic() < deadline, f"the proxy was not ready in time:\n{self.stderr}"
            time.sleep(0.02)
        return self.ready.read_text().strip()

    @property
    def stderr(self) -> str:
        return self.stderr_path.read_text()

    @property
    def port(self) -> str:
        return self.url.split(":")[2].split("/")[0]

    def stop(self, number: int = signal.SIGTERM) -> int:
        """Send a signal, as a parent or a user would, and wait for the exit code."""
        self.process.send_signal(number)
        return self.process.wait(timeout=TIMEOUT)

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        self._stderr.close()


@pytest.fixture
def listening(project, tmp_path):
    """Return a function that starts the proxy on a URL, waits until it is ready, and gives the ``Listener``.

    Options after the name replace ``--port 0``; ``env`` adds environment variables of the proxy.
    Every proxy started this way is stopped when the test ends.
    """
    started: list[Listener] = []

    def start(name: str = "docs", *options: str, env: dict[str, str] | None = None) -> Listener:
        listener = Listener(project, tmp_path, name, options, env or {})
        started.append(listener)
        return listener

    yield start

    for listener in started:
        listener.close()


def open_session(url: str) -> dict[str, str]:
    """Open a session by hand, as a client of the older revision does. Returns the headers it sends from then on."""
    answer = httpx2.post(url, json=INITIALIZE, headers=ACCEPT, timeout=TIMEOUT)
    assert answer.status_code == 200, answer.text
    session = {**ACCEPT, "Mcp-Session-Id": answer.headers["mcp-session-id"], "MCP-Protocol-Version": "2025-06-18"}
    initialized = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    assert httpx2.post(url, json=initialized, headers=session, timeout=TIMEOUT).status_code == 202
    return session


def over(url: str, mode: str, **options) -> Client:
    return Client(StreamableHttpTransport(url=url), mode=mode, **options)


async def explore(url: str, mode: str):
    """What a client learns of the demo server and gets back from a tool."""
    async with over(url, mode) as client:
        tools = await client.list_tools()
        result = await client.call_tool("rich_order", {"order_id": 7})
    return (
        [tool.model_dump(mode="json") for tool in tools],
        [item.model_dump(mode="json") for item in result.content],
        result.structured_content,
    )


def tool_names(url: str, mode: str = "auto") -> list[str]:
    async def ask() -> list[str]:
        async with over(url, mode) as client:
            return [tool.name for tool in await client.list_tools()]

    return asyncio.run(ask())


# --- an http server without auth ---------------------------------------------------------------


@pytest.mark.parametrize("mode", ["legacy", "auto"])
def test_a_client_gets_the_same_through_the_url_as_straight_from_the_server(
    project, start_http_server, listening, mode
):
    url = start_http_server(rich_tool=1)
    project.write_config(project.http_entry("docs", url))
    proxy = listening("docs")

    direct = asyncio.run(explore(url, mode))
    through = asyncio.run(explore(proxy.url, mode))

    assert through == direct
    assert through[2] == {"id": 7}
    assert proxy.stop() == 0

    events = finished(proxy.trace)
    start = events[0]
    assert (start.proxy_mode, start.upstream.transport, start.upstream.name, start.upstream.url) == (
        "passthrough",
        "http",
        "docs",
        url,
    )
    assert check_trace(events) == []
    frames = messages_of(events)
    requests = [m.method for m in frames if m.kind == "request" and m.direction == "client_to_server"]
    assert requests[0] == ("initialize" if mode == "legacy" else "server/discover")
    assert requests.index("tools/list") < requests.index("tools/call") == len(requests) - 1
    answers = [m for m in frames if m.kind == "response"]
    assert answers and all(m.latency_ms is not None and m.latency_ms >= 0 for m in answers)
    for answer in answers:  # a request is always recorded before its response
        asked = next(f for f in frames if f.kind == "request" and f.request_id == answer.request_id)
        assert frames.index(asked) < frames.index(answer)
    assert events[-1].exit_code is None  # there is no server process
    lines = proxy.stderr.splitlines()
    assert lines[0].startswith("mcph proxy: recording to ")
    assert lines[1:] == ["mcph proxy: proxying the server docs (http)", f"mcph proxy: listening on {proxy.url}"]
    assert not proxy.ready.exists()  # it said "ready"; it does not say so after the end


@pytest.mark.parametrize("mode", ["legacy", "auto"])
def test_progress_that_the_server_streams_arrives_as_it_is_sent_and_is_in_the_trace(
    project, start_http_server, listening, mode
):
    project.write_config(project.http_entry("docs", start_http_server(stream_tools=1)))
    proxy = listening("docs")
    seen: list[tuple] = []

    async def count() -> str:
        async def on_progress(progress, total, message):
            seen.append((progress, total, message))

        async with over(proxy.url, mode, progress_handler=on_progress) as client:
            return (await client.call_tool("count", {"steps": 3})).content[0].text

    assert asyncio.run(count()) == "counted 3"
    assert seen == [(1, 3, "step 1"), (2, 3, "step 2"), (3, 3, "step 3")]
    assert proxy.stop() == 0

    frames = messages_of(finished(proxy.trace))
    call = next(i for i, m in enumerate(frames) if m.method == "tools/call")
    done = next(i for i, m in enumerate(frames) if m.kind == "response" and m.request_id == frames[call].request_id)
    progress = [i for i, m in enumerate(frames) if m.method == "notifications/progress"]
    assert len(progress) == 3 and all(call < i < done for i in progress)


def test_a_request_of_the_server_to_the_client_goes_through_and_so_does_the_answer(
    project, start_http_server, listening
):
    project.write_config(project.http_entry("docs", start_http_server(stream_tools=1)))
    proxy = listening("docs")

    async def ask() -> str:
        async def answer(message, response_type, params, context):
            return "Ada"

        async with over(proxy.url, "legacy", elicitation_handler=answer) as client:
            return (await client.call_tool("ask", {})).content[0].text

    assert asyncio.run(ask()) == "hello Ada"
    assert proxy.stop() == 0

    frames = messages_of(finished(proxy.trace))
    question = next(m for m in frames if m.method == "elicitation/create")
    answer = next(m for m in frames if m.kind == "response" and m.direction == "client_to_server")
    assert question.direction == "server_to_client" and answer.request_id == question.request_id
    assert answer.latency_ms is not None  # paired with the question of the server
    assert frames.index(question) < frames.index(answer)


def test_a_session_that_a_client_leaves_open_is_ended_at_the_server_when_the_proxy_stops(
    project, start_http_server, listening, tmp_path
):
    url = start_http_server()
    project.write_config(project.http_entry("docs", url))
    server_log = tmp_path / f"http-server-{url.split(':')[2].split('/')[0]}.log"
    proxy = listening("docs")
    outcome: dict = {}

    session = open_session(proxy.url)
    with httpx2.Client(timeout=TIMEOUT) as client:
        opened = threading.Event()

        def hold_a_stream() -> None:
            try:
                with client.stream("GET", proxy.url, headers=session, timeout=TIMEOUT) as response:
                    outcome["status"] = response.status_code
                    opened.set()
                    outcome["body"] = b"".join(response.iter_bytes())
                outcome["ended"] = "cleanly"
            except httpx2.HTTPError as exc:
                outcome["ended"] = repr(exc)
            finally:
                opened.set()

        thread = threading.Thread(target=hold_a_stream, daemon=True)
        thread.start()
        assert opened.wait(TIMEOUT)
        time.sleep(0.3)  # the stream is open, and idle

        started = time.monotonic()
        code = proxy.stop()
        thread.join(TIMEOUT)

    assert code == 0
    assert time.monotonic() - started < 4  # the stream that a client keeps open does not hold the stop up
    assert outcome["status"] == 200 and outcome["ended"] == "cleanly"
    deadline = time.monotonic() + 10
    while "DELETE /mcp" not in server_log.read_text() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert "DELETE /mcp" in server_log.read_text()  # the session was ended, as the client would have
    assert check_trace(finished(proxy.trace)) == []


@pytest.mark.parametrize(("name", "number"), [("SIGTERM", signal.SIGTERM), ("SIGINT", signal.SIGINT), ("SIGHUP", signal.SIGHUP)])
def test_a_signal_stops_the_proxy_cleanly_with_exit_code_zero(project, start_http_server, listening, name, number):
    project.write_config(project.http_entry("docs", start_http_server()))
    proxy = listening("docs")
    assert tool_names(proxy.url) == ["get_order", "list_orders"]

    assert proxy.stop(number) == 0

    events = finished(proxy.trace)
    assert check_trace(events) == [] and events[-1].exit_code is None
    assert "Traceback" not in proxy.stderr
    assert not proxy.ready.exists()


def test_a_request_that_is_still_running_when_the_grace_period_is_over_is_answered_not_dropped(
    project, start_http_server, listening
):
    project.write_config(project.http_entry("docs", start_http_server(stream_tools=1)))
    proxy = listening("docs")
    outcome: dict = {}

    async def scenario() -> None:
        async with over(proxy.url, "legacy") as client:
            slow = asyncio.create_task(client.call_tool("slow", {"seconds": 60}, raise_on_error=False))
            await asyncio.sleep(1)  # the call is in progress at the server
            started = time.monotonic()
            outcome["code"] = await asyncio.to_thread(proxy.stop)
            outcome["took"] = time.monotonic() - started
            try:
                await asyncio.wait_for(slow, 30)
            except Exception as exc:  # noqa: BLE001  what the client makes of the answer is its own business
                outcome["client"] = f"{type(exc).__name__}: {exc}"

    try:
        asyncio.run(scenario())
    except Exception:  # noqa: BLE001  leaving the session fails: the proxy is gone
        pass

    assert outcome["code"] == 0
    assert 3 < outcome["took"] < 15  # it waited for the request, for the grace period, and no longer
    assert "the proxy is shutting down" in outcome.get("client", "")  # the client was told, not left to time out
    assert "Traceback" not in proxy.stderr
    events = finished(proxy.trace)
    assert check_trace(events) == []
    call = next(m for m in messages_of(events) if m.method == "tools/call")
    assert call.payload["params"]["arguments"] == {"seconds": 60}  # what was asked is in the trace


def test_a_port_and_a_path_can_be_chosen(project, start_http_server, listening):
    project.write_config(project.http_entry("docs", start_http_server()))
    port = free_port()
    proxy = listening("docs", "--port", str(port), "--path", "/tools/mcp")

    assert proxy.url == f"http://127.0.0.1:{port}/tools/mcp"
    assert proxy.ready.read_text() == proxy.url + "\n"
    assert tool_names(proxy.url) == ["get_order", "list_orders"]
    elsewhere = httpx2.post(f"http://127.0.0.1:{port}/mcp", json=INITIALIZE, headers=ACCEPT, timeout=TIMEOUT)
    assert elsewhere.status_code == 404
    assert elsewhere.json()["error"]["message"] == (
        "mcph proxy: there is nothing at /mcp: the MCP endpoint is /tools/mcp"
    )
    assert proxy.stop() == 0


def test_two_proxies_cannot_have_the_same_port_and_the_second_says_so(
    project, start_http_server, listening, tmp_path
):
    project.write_config(project.http_entry("docs", start_http_server()))
    port = free_port()
    listening("docs", "--port", str(port))
    second = tmp_path / "second.jsonl"

    result = subprocess.run(
        [*MCPH, "-c", str(project.config_path), "proxy", "--server", "docs", "--transport", "http",
         "--port", str(port), "--trace-out", str(second)],
        capture_output=True,
        timeout=TIMEOUT,
        cwd=tmp_path,
    )

    assert result.returncode == 1
    assert f"Error: cannot listen on 127.0.0.1:{port}: Address already in use (--port 0 picks a free port)" in result.stderr.decode()
    assert not second.exists()  # nothing was recorded for a proxy that never ran


def test_a_stdio_server_cannot_be_served_on_a_url(project, tmp_path):
    project.write_config(project.demo_server("local"))

    result = subprocess.run(
        [*MCPH, "-c", str(project.config_path), "proxy", "--server", "local", "--transport", "http", "--port", "0"],
        capture_output=True,
        timeout=TIMEOUT,
        cwd=tmp_path,
    )

    assert result.returncode == 2
    assert b"'local' is a stdio server" in result.stderr.replace(b"\n", b" ")
    assert not (project.root / ".mcph").exists()


def test_a_listener_that_is_not_on_loopback_is_only_started_when_that_is_asked_for_in_so_many_words(
    project, start_http_server, listening, tmp_path
):
    project.write_config(project.http_entry("docs", start_http_server()))
    refused = subprocess.run(
        [*MCPH, "-c", str(project.config_path), "proxy", "--server", "docs", "--transport", "http", "--host", "0.0.0.0"],
        capture_output=True,
        timeout=TIMEOUT,
        cwd=tmp_path,
    )
    assert refused.returncode == 2
    assert b"--host 0.0.0.0 is not a loopback address" in refused.stderr.replace(b"\n", b" ")

    proxy = listening("docs", "--host", "0.0.0.0", "--port", "0", "--allow-remote")

    assert proxy.url.startswith("http://0.0.0.0:")
    # reachable under any name, which is what the user asked for: the checks of loopback are off
    reply = httpx2.post(
        f"http://127.0.0.1:{proxy.port}/mcp",
        json=INITIALIZE,
        headers={**ACCEPT, "Host": "any.example"},
        timeout=TIMEOUT,
    )
    assert reply.status_code == 200


def test_a_page_that_rebinds_its_name_to_loopback_is_turned_away_and_leaves_no_trace(
    project, start_http_server, listening
):
    project.write_config(project.http_entry("docs", start_http_server()))
    proxy = listening("docs")

    wrong_host = httpx2.post(proxy.url, json=INITIALIZE, headers={**ACCEPT, "Host": "evil.example"}, timeout=TIMEOUT)
    wrong_origin = httpx2.post(
        proxy.url, json=INITIALIZE, headers={**ACCEPT, "Origin": "http://evil.example"}, timeout=TIMEOUT
    )
    local_origin = httpx2.post(
        proxy.url, json=INITIALIZE, headers={**ACCEPT, "Origin": "http://localhost:3000"}, timeout=TIMEOUT
    )

    assert (wrong_host.status_code, wrong_origin.status_code, local_origin.status_code) == (421, 403, 200)
    assert proxy.stop() == 0
    lines = proxy.stderr.splitlines()
    assert any("refused a request for the host 'evil.example'" in line for line in lines)
    assert any("refused a request from the origin 'http://evil.example'" in line for line in lines)
    frames = messages_of(finished(proxy.trace))
    assert [m.method for m in frames if m.kind == "request"] == ["initialize"]  # only the one that was let through


def test_a_server_that_is_down_is_answered_with_its_status_and_the_id_of_the_request(
    project, closed_port_url, listening
):
    project.write_config(project.http_entry("docs", closed_port_url))
    proxy = listening("docs")

    reply = httpx2.post(proxy.url, json={**INITIALIZE, "id": 7}, headers=ACCEPT, timeout=TIMEOUT)

    assert reply.status_code == 503
    body = reply.json()
    assert body["id"] == 7
    assert body["error"]["message"].startswith(f"mcph proxy: cannot reach {closed_port_url.rsplit('/', 1)[0]}")
    assert "cannot reach" in proxy.stderr
    assert proxy.stop() == 0
    frames = messages_of(finished(proxy.trace))
    assert [(m.direction, m.kind, m.request_id) for m in frames] == [
        ("client_to_server", "request", 7),
        ("server_to_client", "error", 7),
    ]


# --- an http server with a bearer token ------------------------------------------------------------


@pytest.fixture
def bearer_entry(project, start_http_server):
    url = start_http_server(auth=1)
    project.write_config(project.http_entry("docs", url, token_variable=VARIABLE))
    return url


@pytest.mark.parametrize("mode", ["legacy", "auto"])
def test_a_client_without_a_token_gets_through_with_the_token_of_the_entry(bearer_entry, listening, mode):
    proxy = listening("docs", env={VARIABLE: SECRET})

    assert tool_names(proxy.url, mode) == ["get_order", "list_orders"]

    assert proxy.stop() == 0
    assert SECRET not in proxy.stderr


def test_the_token_is_hidden_in_the_trace_but_not_in_what_is_sent(bearer_entry, listening):
    proxy = listening("docs", env={VARIABLE: SECRET})

    async def call() -> str:
        async with over(proxy.url, "legacy") as client:
            return (await client.call_tool("get_order", {})).content[0].text

    assert asyncio.run(call()) == "get_order called"
    session = open_session(proxy.url)
    request = {
        "jsonrpc": "2.0",
        "id": 5,
        "method": "tools/call",
        "params": {"name": "get_order", "arguments": {"note": SECRET}},
    }
    assert httpx2.post(proxy.url, json=request, headers=session, timeout=TIMEOUT).status_code == 200
    assert proxy.stop() == 0

    text = proxy.trace.read_text()
    assert SECRET not in text
    request = next(m for m in messages_of(finished(proxy.trace)) if m.request_id == 5)
    assert request.redacted >= 1 and request.payload["params"]["arguments"]["note"] == "***"


def test_a_wrong_token_is_explained_with_the_status_that_the_server_gave(bearer_entry, listening):
    proxy = listening("docs", env={VARIABLE: "not-a-valid-token"})

    reply = httpx2.post(proxy.url, json=INITIALIZE, headers=ACCEPT, timeout=TIMEOUT)

    assert reply.status_code == 401
    assert "www-authenticate" not in reply.headers  # a client must not start a sign-in of its own at the real server
    body = reply.json()
    assert body["id"] == 1
    assert body["error"]["message"].startswith(f"mcph proxy: the server rejected the token in ${VARIABLE} (HTTP 401)")
    assert "not-a-valid-token" not in reply.text
    assert proxy.stop() == 0


def test_the_authorization_of_a_client_goes_through_when_the_entry_has_no_auth(
    project, start_http_server, listening
):
    project.write_config(project.http_entry("docs", start_http_server(auth=1)))
    proxy = listening("docs")

    with_token = httpx2.post(proxy.url, json=INITIALIZE, headers={**ACCEPT, "Authorization": f"Bearer {SECRET}"}, timeout=TIMEOUT)
    without = httpx2.post(proxy.url, json=INITIALIZE, headers=ACCEPT, timeout=TIMEOUT)

    assert with_token.status_code == 200
    assert without.status_code == 401
    assert without.json()["error"]["message"].startswith(
        "mcph proxy: authentication required: the server answered 401 (add `auth` to this server in mcph.yaml)"
    )
    assert proxy.stop() == 0


def test_a_missing_bearer_variable_stops_the_proxy_before_it_listens_or_records(bearer_entry, project, tmp_path, monkeypatch):
    monkeypatch.delenv(VARIABLE, raising=False)

    result = subprocess.run(
        [*MCPH, "-c", str(project.config_path), "proxy", "--server", "docs", "--transport", "http", "--port", "0"],
        capture_output=True,
        timeout=TIMEOUT,
        cwd=tmp_path,
    )

    assert result.returncode == 1
    assert f"Error: environment variable {VARIABLE} is not set (needed by auth.token)".encode() in result.stderr
    assert not (project.root / ".mcph").exists()


# --- an http server with OAuth ---------------------------------------------------------------------


@pytest.fixture
def oauth_entry(project, start_http_server):
    url = start_http_server(auth="oauth")
    project.write_config(project.http_entry("docs", url, oauth=True))
    return url


def log_in(project) -> None:
    result = project.mcph("server", "auth", "login", "docs")
    assert result.exit_code == 0, result.output


@pytest.mark.parametrize("mode", ["legacy", "auto"])
def test_a_client_gets_through_with_the_login_and_the_token_is_renewed_in_the_middle_of_its_session(
    oauth_entry, project, browser, listening, mode
):
    log_in(project)
    proxy = listening("docs")

    async def session() -> tuple[list[str], object, object]:
        async with over(proxy.url, mode) as client:
            first = await client.call_tool("get_order", {})
            before = await asyncio.to_thread(stored_login, project)
            await asyncio.to_thread(expire_stored_token, project)  # as if it had run out while the client works
            second = await client.call_tool("get_order", {})
            after = await asyncio.to_thread(stored_login, project)
        return [first.content[0].text, second.content[0].text], before.tokens, after.tokens

    texts, before, after = asyncio.run(session())

    assert texts == ["get_order called", "get_order called"]
    assert after.access_token != before.access_token and after.refresh_token != before.refresh_token
    assert len(browser) == 1  # the proxy never opens the browser
    assert proxy.stop() == 0
    text = proxy.trace.read_text() + proxy.stderr
    assert before.access_token not in text and before.refresh_token not in text
    assert after.access_token not in text and after.refresh_token not in text


def test_without_a_login_the_client_is_told_to_log_in_and_a_login_then_works_without_a_restart(
    oauth_entry, project, browser, listening
):
    proxy = listening("docs")

    refused = httpx2.post(proxy.url, json=INITIALIZE, headers=ACCEPT, timeout=TIMEOUT)

    assert refused.status_code == 401
    assert refused.json()["error"]["message"].startswith("mcph proxy: not logged in (run `mcph server auth login docs`)")
    assert "not logged in (run `mcph server auth login docs`)" in proxy.stderr

    log_in(project)  # the user does what the message said, while the proxy runs

    assert httpx2.post(proxy.url, json=INITIALIZE, headers=ACCEPT, timeout=TIMEOUT).status_code == 200
    assert proxy.stop() == 0
