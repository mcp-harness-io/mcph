"""End-to-end tests: ``mcph proxy --server NAME`` in front of the servers of ``mcph.yaml``.

A real client talks to the proxy, which is a process of its own, and the proxy talks to
real servers: the demo server as a ``stdio`` server (with its environment from ``env`` and
``env_file``) and over HTTP without auth, with a bearer token and with OAuth.
"""

import asyncio
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport, StreamableHttpTransport

from mcph.trace import check_trace, is_complete, read_trace
from proxy_clients import MCPH, TIMEOUT, PipeClient, finished, handshake, messages_of
from stored_logins import expire_stored_token, replace_tokens, stored_login

pytestmark = pytest.mark.e2e

SECRET = "e2e-secret-token"  # the demo server's valid bearer token
VARIABLE = "E2E_TOKEN"


def entry(**fields) -> dict:
    """A ``servers`` entry for the demo server as a ``stdio`` server."""
    return {
        "name": "demo",
        "transport": "stdio",
        "command": sys.executable,
        "args": ["server.py"],
        **fields,
    }


def command_for(project, name: str, *options: str) -> list[str]:
    return [*MCPH, "-c", str(project.config_path), "proxy", "--server", name, *options]


@pytest.fixture
def served(project, tmp_path):
    """Return a function that starts ``mcph proxy --server NAME`` and gives a client of it.

    ``env`` adds environment variables of the proxy. Every proxy started this way is
    stopped when the test ends.
    """
    clients: list[PipeClient] = []

    def start(name: str = "docs", *, env: dict[str, str] | None = None) -> PipeClient:
        client = PipeClient(
            command_for(project, name, "--trace-out", str(tmp_path / "trace.jsonl")),
            cwd=tmp_path,  # nothing may depend on where the proxy runs
            env={**os.environ, **(env or {})},
            directory=tmp_path,
        )
        clients.append(client)
        return client

    yield start

    for client in clients:
        client.stop()


def transport_for(project, name: str, **env: str) -> StdioTransport:
    """The way a FastMCP client starts ``mcph proxy --server NAME``."""
    return StdioTransport(
        command=sys.executable,
        args=[*command_for(project, name)[1:]],
        env={"MCPH_STATE_DIR": os.environ["MCPH_STATE_DIR"], **env},
        keep_alive=False,
    )


def latest_trace(project) -> Path:
    return sorted((project.root / ".mcph" / "traces").glob("*.jsonl"))[-1]


def tool_names(project, name: str, mode: str = "auto", **env: str) -> list[str]:
    async def ask() -> list[str]:
        async with Client(transport_for(project, name, **env), mode=mode) as client:
            return [tool.name for tool in await client.list_tools()]

    return asyncio.run(ask())


# --- a stdio server of mcph.yaml ---------------------------------------------------------------


def test_a_stdio_server_runs_with_the_environment_of_its_entry_and_is_recorded_as_it_is(project):
    (project.root / ".env").write_text("E2E_TOOLS=fromFile,second_tool\n")
    project.write_config(entry(env_file=".env", env={"E2E_VERSION": "4.5.6"}))

    assert tool_names(project, "demo") == ["fromFile", "second_tool"]  # the file reached the server

    events = finished(latest_trace(project))
    start = events[0]
    assert (start.proxy_mode, start.upstream.transport, start.upstream.name) == (
        "passthrough",
        "stdio",
        "demo",
    )
    assert start.upstream.command == [sys.executable, "server.py"]
    assert check_trace(events) == []
    assert "tools/list" in [m.method for m in messages_of(events)]


def test_the_shell_does_not_reach_a_stdio_server_of_mcph_yaml(project, monkeypatch):
    monkeypatch.setenv("E2E_TOOLS", "leakedFromTheShell")
    project.write_config(entry())

    assert tool_names(project, "demo", E2E_TOOLS="leakedFromTheShell") == [
        "get_order",
        "list_orders",
    ]  # the demo server's own default


def run(project, *args: str, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [*MCPH, "-c", str(project.config_path), "proxy", *args],
        env={**os.environ, **env},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=TIMEOUT,
    )


def test_a_variable_that_is_not_set_stops_the_proxy_before_a_trace_exists(project, monkeypatch):
    monkeypatch.delenv("MCPH_E2E_UNSET", raising=False)
    project.write_config(entry(env={"E2E_TOOLS": "${MCPH_E2E_UNSET}"}))

    result = run(project, "--server", "demo")

    assert result.returncode == 1
    assert b"Error: environment variable MCPH_E2E_UNSET is not set (needed by env.E2E_TOOLS)" in result.stderr
    assert result.stdout == b""
    assert not (project.root / ".mcph").exists()


def test_a_missing_env_file_stops_the_proxy_before_a_trace_exists(project):
    project.write_config(entry(env_file="missing.env"))

    result = run(project, "--server", "demo")

    assert result.returncode == 1
    assert f"env_file {project.root / 'missing.env'} does not exist".encode() in result.stderr
    assert not (project.root / ".mcph").exists()


def test_an_unknown_server_is_reported_with_the_known_ones(project):
    project.write_config(entry())

    result = run(project, "--server", "nope")

    assert result.returncode == 2
    assert b"no server named 'nope'" in result.stderr and b"(known: demo)" in result.stderr


def test_a_server_and_a_command_exclude_each_other(project):
    project.write_config(entry())

    result = run(project, "--server", "demo", "--", sys.executable, "server.py")

    assert result.returncode == 2
    assert b"either --server NAME or a command after `--`, not both" in result.stderr


# --- an http server without auth ------------------------------------------------------------------


async def explore(transport, mode: str):
    """What a client learns of the demo server and gets back from a tool."""
    async with Client(transport, mode=mode) as client:
        tools = await client.list_tools()
        result = await client.call_tool("rich_order", {"order_id": 7})
    return (
        [tool.model_dump(mode="json") for tool in tools],
        [item.model_dump(mode="json") for item in result.content],
        result.structured_content,
    )


@pytest.mark.parametrize("mode", ["legacy", "auto"])
def test_a_client_gets_the_same_through_the_relay_as_straight_from_the_server(
    project, start_http_server, mode
):
    url = start_http_server(rich_tool=1)
    project.write_config(project.http_entry("docs", url))

    direct = asyncio.run(explore(StreamableHttpTransport(url=url), mode))
    through = asyncio.run(explore(transport_for(project, "docs"), mode))

    assert through == direct
    assert through[2] == {"id": 7}

    events = finished(latest_trace(project))
    start = events[0]
    assert (start.proxy_mode, start.upstream.transport, start.upstream.name, start.upstream.url) == (
        "reserialized",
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
    # a request is always recorded before its response
    assert all(
        frames.index(next(r for r in frames if r.kind == "request" and r.request_id == a.request_id))
        < frames.index(a)
        for a in answers
        if a.direction == "server_to_client"
    )
    assert events[-1].exit_code is None  # there is no server process


def test_the_session_at_the_server_is_ended_when_the_client_leaves(
    project, start_http_server, tmp_path
):
    url = start_http_server()
    project.write_config(project.http_entry("docs", url))
    port = url.split(":")[2].split("/")[0]
    log = tmp_path / f"http-server-{port}.log"

    tool_names(project, "docs", mode="legacy")

    deadline = time.monotonic() + 30
    while "DELETE /mcp" not in log.read_text() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert "DELETE /mcp" in log.read_text()


def test_the_relay_passes_a_conversation_on_as_it_is(project, start_http_server, served):
    url = start_http_server()
    project.write_config(project.http_entry("docs", url))
    client = served("docs")

    answer = handshake(client)
    listed = client.request(2, "tools/list")["result"]["tools"]
    called = client.request(3, "tools/call", {"name": "get_order", "arguments": {}})
    assert client.finish() == 0

    assert answer["result"]["serverInfo"]["name"] == "e2e-server"
    assert [tool["name"] for tool in listed] == ["get_order", "list_orders"]
    assert called["result"]["content"][0]["text"] == "get_order called"
    events = finished(client.trace)
    assert check_trace(events) == []
    sent = [m for m in messages_of(events) if m.direction == "client_to_server"]
    # what the client wrote is in the trace as written, ids and all
    assert [m.payload for m in sent] == [json.loads(line) for line in client.sent]
    assert events[-1].messages == len(messages_of(events))


def test_a_request_that_is_followed_at_once_by_the_end_of_the_input_still_gets_its_answer(
    project, start_http_server, tmp_path
):
    """``echo request | mcph proxy --server docs``: the way people try a server by hand."""
    url = start_http_server()
    project.write_config(project.http_entry("docs", url))
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e2e", "version": "0"}},
    }

    result = subprocess.run(
        command_for(project, "docs", "--trace-out", str(tmp_path / "trace.jsonl")),
        input=json.dumps(request).encode() + b"\n",
        capture_output=True,
        timeout=TIMEOUT,
        cwd=tmp_path,
    )

    assert result.returncode == 0
    [answer] = [json.loads(line) for line in result.stdout.splitlines()]
    assert answer["id"] == 1 and answer["result"]["serverInfo"]["name"] == "e2e-server"
    request_frame, answer_frame = messages_of(finished(tmp_path / "trace.jsonl"))
    assert (request_frame.kind, answer_frame.kind) == ("request", "response")


def test_a_server_that_is_down_is_answered_and_not_waited_on(project, closed_port_url, served):
    project.write_config(project.http_entry("docs", closed_port_url))
    client = served("docs")

    started = time.monotonic()
    reply = client.request(
        1,
        "initialize",
        {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e2e", "version": "0"}},
    )

    assert time.monotonic() - started < 30
    assert re.match(r"mcph proxy: cannot reach http://127\.0\.0\.1:\d+: ", reply["error"]["message"])
    assert reply["error"]["message"].removeprefix("mcph proxy: ") in client.stderr
    assert client.finish() == 0
    events = finished(client.trace)
    request, error = messages_of(events)
    assert (request.kind, error.kind, error.request_id) == ("request", "error", 1)
    assert error.latency_ms is not None


@pytest.mark.parametrize(("name", "code"), [("SIGTERM", 143), ("SIGINT", 130), ("SIGHUP", 129)])
def test_a_signal_ends_the_relay_with_a_complete_trace(project, start_http_server, served, name, code):
    url = start_http_server()
    project.write_config(project.http_entry("docs", url))
    client = served("docs")
    handshake(client)

    started = time.monotonic()
    client.process.send_signal(getattr(signal, name))

    assert client.process.wait(timeout=TIMEOUT) == code
    assert time.monotonic() - started < 15  # it does not wait for the client to leave
    events = finished(client.trace)
    assert is_complete(events) and check_trace(events) == []


def test_the_proxy_ends_when_the_client_stops_reading(project, start_http_server, tmp_path):
    url = start_http_server()
    project.write_config(project.http_entry("docs", url))
    trace = tmp_path / "trace.jsonl"
    # A client that talks and then stops reading (no helper thread: closing a pipe that
    # another thread is blocked in would block the test, not the proxy).
    process = subprocess.Popen(
        command_for(project, "docs", "--trace-out", str(trace)),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd=tmp_path,
    )
    try:
        initialize = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e2e", "version": "0"}},
        }
        process.stdin.write(json.dumps(initialize).encode() + b"\n")
        process.stdin.flush()
        assert b'"result"' in process.stdout.readline()

        process.stdout.close()  # it no longer reads what the proxy says
        process.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        process.stdin.write(b'{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n')
        process.stdin.flush()

        assert process.wait(timeout=TIMEOUT) == 0
    finally:
        process.kill()
    assert is_complete(read_trace(trace))


# --- an http server with a bearer token ------------------------------------------------------------


@pytest.fixture
def bearer_entry(project, start_http_server):
    url = start_http_server(auth=1)
    project.write_config(project.http_entry("docs", url, token_variable=VARIABLE))
    return url


def test_a_bearer_token_from_the_environment_of_the_proxy_is_sent(bearer_entry, served):
    client = served("docs", env={VARIABLE: SECRET})

    handshake(client)
    called = client.request(2, "tools/call", {"name": "get_order", "arguments": {}})

    assert called["result"]["content"][0]["text"] == "get_order called"
    assert client.finish() == 0
    assert SECRET not in client.stderr


@pytest.mark.parametrize("mode", ["legacy", "auto"])
def test_a_client_of_either_revision_gets_through_with_a_bearer_token(bearer_entry, project, mode):
    assert tool_names(project, "docs", mode=mode, **{VARIABLE: SECRET}) == ["get_order", "list_orders"]


def test_a_bearer_token_that_is_only_in_the_env_file_of_the_entry_is_sent_to_a_client_without_variables(
    project, start_http_server, served, monkeypatch
):
    """The case of a GUI client: it starts the proxy without the variables of your shell."""
    monkeypatch.delenv(VARIABLE, raising=False)
    (project.root / ".env").write_text(f"{VARIABLE}={SECRET}\n")
    entry = project.http_entry("docs", start_http_server(auth=1), token_variable=VARIABLE)
    entry["env_file"] = ".env"
    project.write_config(entry)
    client = served("docs")  # nothing about the token in its environment

    handshake(client)
    called = client.request(2, "tools/call", {"name": "get_order", "arguments": {}})

    assert called["result"]["content"][0]["text"] == "get_order called"
    assert client.finish() == 0
    assert SECRET not in client.stderr and SECRET not in client.trace.read_text()  # hidden, wherever it came from


def test_a_wrong_bearer_token_is_explained_to_the_client(bearer_entry, served):
    client = served("docs", env={VARIABLE: "not-a-valid-token"})

    reply = client.request(
        1,
        "initialize",
        {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e2e", "version": "0"}},
    )

    message = reply["error"]["message"]
    assert message.startswith(f"mcph proxy: the server rejected the token in ${VARIABLE} (HTTP 401)")
    assert "not-a-valid-token" not in message
    assert f"the server rejected the token in ${VARIABLE}" in client.stderr
    assert client.finish() == 0


def test_a_missing_bearer_variable_stops_the_proxy_before_a_trace_exists(
    bearer_entry, project, monkeypatch
):
    monkeypatch.delenv(VARIABLE, raising=False)

    result = run(project, "--server", "docs")

    assert result.returncode == 1
    assert f"Error: environment variable {VARIABLE} is not set (needed by auth.token)".encode() in result.stderr
    assert not (project.root / ".mcph").exists()


def test_the_token_is_hidden_in_the_trace_but_not_in_what_is_sent(bearer_entry, served):
    client = served("docs", env={VARIABLE: SECRET})
    handshake(client)

    client.request(2, "tools/call", {"name": "get_order", "arguments": {"note": SECRET}})
    client.finish()

    text = client.trace.read_text()
    assert SECRET not in text
    request = next(m for m in messages_of(finished(client.trace)) if m.method == "tools/call")
    assert request.redacted >= 1
    assert request.payload["params"]["arguments"]["note"] == "***"


# --- an http server with OAuth ---------------------------------------------------------------------


@pytest.fixture
def oauth_entry(project, start_http_server):
    url = start_http_server(auth="oauth")
    project.write_config(project.http_entry("docs", url, oauth=True))
    return url


def log_in(project) -> None:
    result = project.mcph("server", "auth", "login", "docs")
    assert result.exit_code == 0, result.output


def call_a_tool(client: PipeClient, request_id: int) -> dict:
    return client.request(request_id, "tools/call", {"name": "get_order", "arguments": {}})


def test_an_oauth_server_is_reached_with_the_token_of_the_login(oauth_entry, project, browser, served):
    log_in(project)
    client = served("docs")

    handshake(client)

    assert call_a_tool(client, 2)["result"]["content"][0]["text"] == "get_order called"
    assert client.finish() == 0
    assert len(browser) == 1  # the proxy never opens the browser


def test_the_token_is_renewed_in_the_middle_of_a_session(oauth_entry, project, browser, served):
    log_in(project)
    client = served("docs")
    handshake(client)
    assert "result" in call_a_tool(client, 2)
    before = stored_login(project).tokens

    expire_stored_token(project)  # as if the access token had run out while the client works
    after_expiry = call_a_tool(client, 3)

    assert after_expiry["result"]["content"][0]["text"] == "get_order called"
    renewed = stored_login(project).tokens
    assert renewed.access_token != before.access_token  # a new token was fetched and stored
    assert renewed.refresh_token != before.refresh_token  # this server rotates them
    assert len(browser) == 1
    assert client.finish() == 0


def test_the_token_is_renewed_again_and_again(oauth_entry, project, browser, served):
    log_in(project)
    client = served("docs")
    handshake(client)

    for request_id in (2, 3, 4):  # the rotated refresh token must be kept every time
        expire_stored_token(project)
        assert "result" in call_a_tool(client, request_id)

    assert len(browser) == 1
    assert client.finish() == 0


def test_a_modern_client_keeps_working_while_the_token_runs_out(oauth_entry, project, browser):
    log_in(project)

    async def session() -> tuple[str, str]:
        async with Client(transport_for(project, "docs"), mode="auto") as client:
            first = await client.call_tool("get_order", {})
            await asyncio.to_thread(expire_stored_token, project)
            second = await client.call_tool("get_order", {})
        return first.content[0].text, second.content[0].text

    assert asyncio.run(session()) == ("get_order called", "get_order called")
    assert len(browser) == 1


def test_a_token_the_server_refuses_is_renewed_and_the_request_is_tried_again(
    oauth_entry, project, browser, served
):
    log_in(project)
    client = served("docs")
    handshake(client)
    assert "result" in call_a_tool(client, 2)

    replace_tokens(project, access_token="revoked-access-token", expires_in=900)  # not expired, but refused
    answer = call_a_tool(client, 3)

    assert answer["result"]["content"][0]["text"] == "get_order called"
    assert stored_login(project).tokens.access_token != "revoked-access-token"
    assert client.finish() == 0


def test_without_a_login_the_client_is_told_to_log_in_and_a_login_then_works(
    oauth_entry, project, browser, served
):
    client = served("docs")
    init = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e2e", "version": "0"}}

    refused = client.request(1, "initialize", init)

    assert refused["error"]["message"].startswith("mcph proxy: not logged in (run `mcph server auth login docs`)")
    assert "not logged in (run `mcph server auth login docs`)" in client.stderr

    log_in(project)  # the user does what the message said, while the proxy runs

    answered = client.request(2, "initialize", init)
    client.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert "result" in answered
    assert "result" in client.request(3, "tools/list")
    assert client.finish() == 0


def test_a_refresh_token_that_is_refused_is_explained_to_the_client(
    oauth_entry, project, browser, served
):
    log_in(project)
    replace_tokens(project, refresh_token="revoked-refresh-token", expires_in=-120)
    client = served("docs")
    init = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e2e", "version": "0"}}

    reply = client.request(1, "initialize", init)

    message = reply["error"]["message"]
    assert re.search(
        r"mcph proxy: the stored token expired \d+ (?:s|min) ago and refreshing it failed: "
        r"the authorization server rejected the refresh token \(invalid_grant: [^)]*\) "
        r"\(run `mcph server auth login docs`\)",
        message,
    )
    assert "revoked-refresh-token" not in message
    assert len(browser) == 1
    assert client.finish() == 0


def test_the_tokens_never_show_up_in_the_trace_or_on_stderr(oauth_entry, project, browser, served):
    log_in(project)
    secrets = stored_login(project).tokens
    client = served("docs")
    handshake(client)

    client.request(2, "tools/call", {"name": "get_order", "arguments": {"note": secrets.access_token}})
    expire_stored_token(project)
    call_a_tool(client, 3)  # renews the token
    client.finish()

    text = client.trace.read_text() + client.stderr
    assert secrets.access_token not in text and secrets.refresh_token not in text
    request = next(m for m in messages_of(finished(client.trace)) if m.method == "tools/call")
    assert request.redacted >= 1
