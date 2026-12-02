"""End-to-end tests: ``mcph proxy --gateway``, every server of ``mcph.yaml`` behind one endpoint.

The gateway is a process of its own. A real client talks to it over stdio or by URL, and it
talks to real servers: demo servers as ``stdio`` servers and over HTTP, without auth, with a
bearer token and with OAuth. Clients of both protocol generations are tried.
"""

import asyncio
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx2
import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport, StreamableHttpTransport
from proxy_clients import MCPH, TIMEOUT, PipeClient, finished, free_port, handshake, messages_of, wait_for

from mcph.trace import check_trace, is_complete, read_trace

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
BOTH_NAMES = ["billing_get_order", "billing_pay", "orders_get_order", "orders_list_orders"]


def pid_of(path: Path) -> int:
    wait_for(path)
    return int(path.read_text())


@pytest.fixture
def standard(project, tmp_path, start_http_server):
    """``mcph.yaml`` with ``orders`` (a stdio server) and ``billing`` (an http server).

    ``orders`` has the tools ``get_order`` and ``list_orders``, ``billing`` has ``get_order`` and
    ``pay``. Returns the file that gets the process id of ``orders``.
    """
    pid_file = tmp_path / "orders.pid"
    url = start_http_server(tools="get_order,pay")
    project.write_config(
        project.demo_server("orders", tools="get_order,list_orders", pid_file=pid_file),
        project.http_entry("billing", url),
    )
    return pid_file


@pytest.fixture
def gateway(project, tmp_path):
    """Return a function that starts ``mcph proxy --gateway`` and gives a client of it on its pipes.

    Options are added to the command, ``env`` adds environment variables of the gateway. Every
    gateway started this way is stopped when the test ends.
    """
    clients: list[PipeClient] = []

    def start(*options: str, env: dict[str, str] | None = None) -> PipeClient:
        client = PipeClient(
            [*MCPH, "-c", str(project.config_path), "proxy", "--gateway", "--trace-out", str(tmp_path / "trace.jsonl"), *options],
            cwd=tmp_path,  # nothing may depend on where the gateway runs
            env={**os.environ, **(env or {})},
            directory=tmp_path,
        )
        clients.append(client)
        return client

    yield start

    for client in clients:
        client.stop()


def over_stdio(project, tmp_path, mode: str, *options: str, **handlers) -> Client:
    """A FastMCP client that starts the gateway the way a client's config does."""
    transport = StdioTransport(
        command=sys.executable,
        args=[
            *MCPH[1:],
            "-c",
            str(project.config_path),
            "proxy",
            "--gateway",
            "--trace-out",
            str(tmp_path / "trace.jsonl"),
            *options,
        ],
        env={"MCPH_STATE_DIR": os.environ["MCPH_STATE_DIR"]},
        keep_alive=False,
    )
    return Client(transport, mode=mode, **handlers)


def text_of(result) -> str:
    return result.content[0].text


def client_side(events):
    """The frames of the conversation between the client and the gateway: the ones without a server."""
    return [m for m in messages_of(events) if m.server is None]


def answer_to(frames, request):
    """The response in ``frames`` to ``request``: the same conversation, the same id, later."""
    after = frames[frames.index(request) + 1 :]
    return next(m for m in after if m.kind == "response" and m.server == request.server and m.request_id == request.request_id)


def calls_of(events, server: str) -> list[str]:
    """The names of the tools that the gateway called at a server, in order."""
    return [m.payload["params"]["name"] for m in messages_of(events) if m.method == "tools/call" and m.server == server]


# --- a client on stdio ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["legacy", "auto"])
def test_a_client_sees_every_server_and_each_call_goes_to_the_server_it_belongs_to(
    standard, project, tmp_path, mode
):
    async def scenario():
        async with over_stdio(project, tmp_path, mode) as client:
            names = sorted(tool.name for tool in await client.list_tools())
            answers = [
                text_of(await client.call_tool(name, {}))
                for name in ("orders_get_order", "billing_get_order", "billing_pay")
            ]
        return names, answers

    names, answers = asyncio.run(scenario())

    assert names == BOTH_NAMES
    assert answers == ["get_order called", "get_order called", "pay called"]
    events = finished(tmp_path / "trace.jsonl")
    assert calls_of(events, "orders") == ["get_order"]  # the server gets its own name for the tool
    assert calls_of(events, "billing") == ["get_order", "pay"]
    assert check_trace(events) == []


def test_each_server_has_one_session_for_the_whole_run_so_a_stdio_server_is_one_process(
    standard, project, tmp_path
):
    async def scenario():
        async with over_stdio(project, tmp_path, "legacy") as client:
            await client.list_tools()
            first = pid_of(standard)
            for _ in range(3):
                await client.call_tool("orders_get_order", {})
                await client.call_tool("billing_pay", {})
            return first, pid_of(standard)

    first, last = asyncio.run(scenario())

    assert first == last  # a process that was started for a call would have written its own pid
    events = finished(tmp_path / "trace.jsonl")
    for server in ("orders", "billing"):
        started = [m for m in messages_of(events) if m.method == "initialize" and m.server == server]
        assert len(started) == 1, f"{server}: a new session was opened for a request"
        assert len(calls_of(events, server)) == 3


def test_the_trace_holds_the_conversation_of_the_client_and_that_of_each_server_in_the_order_it_happened(
    standard, gateway
):
    client = gateway()
    handshake(client)

    listed = client.request(2, "tools/list")["result"]["tools"]
    assert client.request(3, "tools/call", {"name": "billing_pay", "arguments": {}})["result"]["content"][0]["text"] == "pay called"
    assert client.finish() == 0

    events = finished(client.trace)
    start = events[0]
    assert start.proxy_mode == "reserialized"  # towards the client the gateway is a server of its own
    assert start.upstream is None and start.namespace_tools is True
    assert [(u.name, u.transport) for u in start.upstreams] == [("orders", "stdio"), ("billing", "http")]
    assert start.upstreams[0].command[1:] == ["server.py"] and start.upstreams[1].url.endswith("/mcp")
    assert check_trace(events) == []
    frames = messages_of(events)
    assert {m.server for m in frames} == {None, "orders", "billing"}
    assert {m.direction for m in frames} == {"client_to_server", "server_to_client"}
    # the client's side, the way a proxy of one server records its client
    mine = client_side(events)
    assert [m.method for m in mine if m.direction == "client_to_server" and m.method] == [
        "initialize",
        "notifications/initialized",
        "tools/list",
        "tools/call",
    ]
    merged = next(m for m in mine if m.kind == "response" and m.request_id == 2)
    assert sorted(tool["name"] for tool in merged.payload["result"]["tools"]) == sorted(tool["name"] for tool in listed) == BOTH_NAMES
    assert [m.payload["params"]["name"] for m in mine if m.method == "tools/call"] == ["billing_pay"]
    assert calls_of(events, "billing") == ["pay"]  # the server knows its own names
    # every conversation has its own ids: each answer is paired with its own request, and comes after it
    answers = [m for m in frames if m.kind == "response"]
    assert answers and all(m.latency_ms is not None and m.latency_ms >= 0 for m in answers)
    for answer in answers:
        asked = next(f for f in frames if f.kind == "request" and f.request_id == answer.request_id and f.server == answer.server)
        assert frames.index(asked) < frames.index(answer)
    # the client asks, the gateway asks the server, the server answers, the gateway answers the client
    asked = next(m for m in mine if m.method == "tools/call")
    passed_on = next(m for m in frames if m.server == "billing" and m.method == "tools/call")
    assert frames.index(asked) < frames.index(passed_on) < frames.index(answer_to(frames, passed_on)) < frames.index(answer_to(frames, asked))
    assert events[-1].exit_code is None  # the gateway has no server process of its own
    lines = client.stderr.splitlines()
    assert lines[0].startswith("mcph proxy: recording to ")
    assert "mcph proxy: starting the gateway for orders (stdio), billing (http)" in lines
    assert "mcph proxy: the gateway serves orders (2 tools), billing (2 tools)" in lines
    assert "Traceback" not in client.stderr


@pytest.mark.parametrize("mode", ["legacy", "auto"])
def test_a_client_of_either_generation_is_recorded_the_way_it_spoke(standard, project, tmp_path, mode):
    async def scenario():
        async with over_stdio(project, tmp_path, mode) as client:
            await client.list_tools()
            await client.call_tool("billing_pay", {})

    asyncio.run(scenario())

    mine = client_side(finished(tmp_path / "trace.jsonl"))
    first = next(m for m in mine if m.kind == "request")
    assert first.method == ("initialize" if mode == "legacy" else "server/discover")  # the two ways to begin
    assert answer_to(mine, first).latency_ms is not None
    assert [m.payload["params"]["name"] for m in mine if m.method == "tools/call"] == ["billing_pay"]


def test_without_prefixes_the_names_are_the_servers_own_and_the_first_server_wins_a_collision(standard, gateway):
    client = gateway("--no-namespace-tools")
    handshake(client)

    listed = client.request(2, "tools/list")["result"]["tools"]
    client.request(3, "tools/call", {"name": "get_order", "arguments": {}})
    assert client.finish() == 0

    assert sorted(tool["name"] for tool in listed) == ["get_order", "list_orders", "pay"]
    events = finished(client.trace)
    assert events[0].namespace_tools is False
    assert calls_of(events, "orders") == ["get_order"] and calls_of(events, "billing") == []  # the first server won
    assert (
        "mcph proxy: the tool get_order of billing is hidden by the one of orders "
        "(without prefixes the first server of mcph.yaml wins)"
    ) in client.stderr
    assert "Duplicate" not in client.stderr  # FastMCP's own complaint is replaced by that line


@pytest.mark.parametrize("mode", ["legacy", "auto"])
def test_progress_that_a_server_reports_arrives_as_it_is_sent(project, tmp_path, mode):
    project.write_config(project.demo_server("orders", stream_tools=1))
    seen: list[tuple] = []

    async def scenario() -> str:
        async def on_progress(progress, total, message):
            seen.append((progress, total, message))

        async with over_stdio(project, tmp_path, mode, progress_handler=on_progress) as client:
            return text_of(await client.call_tool("orders_count", {"steps": 3}))

    assert asyncio.run(scenario()) == "counted 3"
    assert seen == [(1, 3, "step 1"), (2, 3, "step 2"), (3, 3, "step 3")]
    # on the client's side as on the server's: between the call and its answer
    frames = messages_of(finished(tmp_path / "trace.jsonl"))
    for side in (None, "orders"):
        call = next(m for m in frames if m.method == "tools/call" and m.server == side)
        progress = [m for m in frames if m.method == "notifications/progress" and m.server == side]
        assert len(progress) == 3 and all(m.direction == "server_to_client" for m in progress)
        assert frames.index(call) < frames.index(progress[0]) < frames.index(progress[-1]) < frames.index(answer_to(frames, call))


def test_a_question_that_a_server_asks_in_the_middle_of_a_call_reaches_the_client_and_back(project, tmp_path):
    project.write_config(project.demo_server("orders", stream_tools=1))

    async def scenario() -> str:
        async def answer(message, response_type, params, context):
            return "Ada"

        async with over_stdio(project, tmp_path, "legacy", elicitation_handler=answer) as client:
            return text_of(await client.call_tool("orders_ask", {}))

    assert asyncio.run(scenario()) == "hello Ada"
    frames = messages_of(finished(tmp_path / "trace.jsonl"))
    # the server asks the gateway, the gateway asks the client, the client answers, the gateway answers the server
    for side in ("orders", None):
        question = next(m for m in frames if m.method == "elicitation/create" and m.server == side)
        answer = answer_to(frames, question)
        assert question.direction == "server_to_client" and answer.direction == "client_to_server"
        assert answer.latency_ms is not None  # paired with the question of its own conversation
    to_the_client = next(m for m in frames if m.method == "elicitation/create" and m.server is None)
    from_the_server = next(m for m in frames if m.method == "elicitation/create" and m.server == "orders")
    assert (
        frames.index(from_the_server)
        < frames.index(to_the_client)
        < frames.index(answer_to(frames, to_the_client))
        < frames.index(answer_to(frames, from_the_server))
    )


def test_a_client_of_the_newer_generation_gets_an_error_for_a_question_of_a_server_not_a_hang(project, tmp_path):
    """The newer protocol has no channel for it that the gateway can use; FastMCP's proxy cannot forward it."""
    project.write_config(project.demo_server("orders", stream_tools=1))

    async def scenario():
        async def answer(message, response_type, params, context):
            return "Ada"  # never asked

        async with over_stdio(project, tmp_path, "auto", elicitation_handler=answer) as client:
            return await asyncio.wait_for(client.call_tool("orders_ask", {}, raise_on_error=False), 30)

    result = asyncio.run(scenario())

    assert result.is_error
    assert "elicitation/create" in text_of(result)


# --- the end of a gateway on stdio --------------------------------------------------------------------------


def test_when_the_client_leaves_the_gateway_ends_with_zero_and_the_servers_are_stopped(
    standard, gateway, wait_until_gone
):
    client = gateway()
    handshake(client)
    client.request(2, "tools/list")
    orders = pid_of(standard)

    assert client.finish() == 0

    assert wait_until_gone(orders), "the stdio server is still running"
    events = finished(client.trace)
    assert check_trace(events) == [] and events[-1].exit_code is None
    assert "has ended" not in client.stderr  # leaving is not a connection that broke
    assert "Traceback" not in client.stderr


@pytest.mark.parametrize(("name", "number"), [("SIGTERM", signal.SIGTERM), ("SIGINT", signal.SIGINT), ("SIGHUP", signal.SIGHUP)])
def test_a_signal_ends_the_gateway_with_128_plus_it_a_complete_trace_and_no_server_left(
    standard, gateway, wait_until_gone, name, number
):
    client = gateway()
    handshake(client)
    client.request(2, "tools/list")
    orders = pid_of(standard)

    client.process.send_signal(number)
    code = client.process.wait(timeout=TIMEOUT)
    client.drain()

    assert code == 128 + number
    assert wait_until_gone(orders), "the stdio server is still running"
    events = finished(client.trace)
    assert check_trace(events) == []
    assert "Traceback" not in client.stderr and "has ended" not in client.stderr


def test_a_signal_while_a_server_is_still_starting_stops_everything_and_ends_the_trace(
    project, tmp_path, start_http_server, gateway, wait_until_gone
):
    fast, slow = tmp_path / "fast.pid", tmp_path / "slow.pid"
    project.write_config(
        project.demo_server("fast", pid_file=fast),
        project.demo_server("slow", pid_file=slow, startup_delay=30),  # imports FastMCP, then sleeps
    )
    client = gateway()
    pids = (pid_of(fast), pid_of(slow))
    time.sleep(1.5)  # the fast one is up, the slow one is not

    started = time.monotonic()
    client.process.send_signal(signal.SIGTERM)
    code = client.process.wait(timeout=TIMEOUT)
    client.drain()

    assert code == 128 + signal.SIGTERM
    assert time.monotonic() - started < 15  # it did not wait for the server that is still starting
    for pid in pids:
        assert wait_until_gone(pid), "a server was left running"
    events = finished(client.trace)
    assert check_trace(events) == []
    assert "Traceback" not in client.stderr and "has ended" not in client.stderr


# --- servers that cannot be reached ------------------------------------------------------------------------------


def run_gateway(project, tmp_path, *options: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [*MCPH, "-c", str(project.config_path), "proxy", "--gateway", "--trace-out", str(tmp_path / "trace.jsonl"), *options],
        input=b"",
        capture_output=True,
        cwd=tmp_path,
        timeout=TIMEOUT,
    )


@pytest.mark.parametrize(
    ("broken", "message"),
    [
        (
            lambda project, down: {"name": "broken", "transport": "http", "url": down},
            "Error: the server 'broken': cannot reach http://127.0.0.1:",
        ),
        (
            lambda project, down: project.demo_server("broken", fail_on_start=1),
            "Error: the server 'broken': it closed the connection before it was ready",
        ),
        (
            lambda project, down: {"name": "broken", "transport": "stdio", "command": "/no/such/command"},
            "Error: the server 'broken': cannot start '/no/such/command': No such file or directory",
        ),
    ],
    ids=["http server down", "stdio server that exits", "command not found"],
)
def test_a_server_that_cannot_be_reached_stops_the_gateway_naming_it_and_the_others_are_stopped(
    project, tmp_path, closed_port_url, wait_until_gone, broken, message
):
    orders = tmp_path / "orders.pid"
    project.write_config(project.demo_server("orders", pid_file=orders), broken(project, closed_port_url))

    result = run_gateway(project, tmp_path)

    assert result.returncode == 1
    assert message in result.stderr.decode()
    if orders.exists():  # it may not have been started yet: the broken one can be found out at once
        assert wait_until_gone(int(orders.read_text())), "the server that was up is still running"
    events = read_trace(tmp_path / "trace.jsonl")
    assert is_complete(events) and check_trace(events) == []
    assert "Traceback" not in result.stderr.decode()


def test_an_entry_that_cannot_be_used_stops_the_gateway_before_any_server_or_trace_exists(
    project, tmp_path, monkeypatch
):
    monkeypatch.delenv(VARIABLE, raising=False)
    pid_file = tmp_path / "orders.pid"
    project.write_config(
        project.demo_server("orders", pid_file=pid_file),
        project.http_entry("billing", "http://127.0.0.1:9/mcp", token_variable=VARIABLE),
    )

    result = run_gateway(project, tmp_path)

    assert result.returncode == 1
    assert f"Error: the server 'billing': environment variable {VARIABLE} is not set (needed by auth.token)" in result.stderr.decode()
    assert not pid_file.exists()  # no server was started
    assert not (tmp_path / "trace.jsonl").exists()


# --- servers with auth ---------------------------------------------------------------------------------------------


def test_a_bearer_token_is_sent_to_the_server_that_needs_it_and_is_hidden_in_the_trace(
    project, tmp_path, start_http_server, gateway
):
    url = start_http_server(auth=1, tools="get_order,pay")
    project.write_config(
        project.demo_server("orders"), project.http_entry("billing", url, token_variable=VARIABLE)
    )
    client = gateway(env={VARIABLE: SECRET})
    handshake(client)

    called = client.request(3, "tools/call", {"name": "billing_pay", "arguments": {}})
    assert called["result"]["content"][0]["text"] == "pay called"  # the server needs the token for this
    client.request(4, "tools/call", {"name": "billing_pay", "arguments": {"note": SECRET}})  # the server may refuse it
    assert client.finish() == 0

    assert SECRET not in client.trace.read_text() and SECRET not in client.stderr
    sent = [m for m in messages_of(finished(client.trace)) if m.method == "tools/call" and m.server == "billing"]
    assert sent[-1].redacted >= 1 and sent[-1].payload["params"]["arguments"]["note"] == "***"


def test_a_bearer_token_that_is_only_in_the_env_file_of_its_entry_is_used_by_the_gateway(
    project, tmp_path, start_http_server, gateway, monkeypatch
):
    monkeypatch.delenv(VARIABLE, raising=False)
    (project.root / ".env").write_text(f"{VARIABLE}={SECRET}\n")
    billing = project.http_entry("billing", start_http_server(auth=1, tools="get_order,pay"), token_variable=VARIABLE)
    billing["env_file"] = ".env"
    project.write_config(project.demo_server("orders"), billing)
    client = gateway()  # without the variable
    handshake(client)

    called = client.request(3, "tools/call", {"name": "billing_pay", "arguments": {}})

    assert called["result"]["content"][0]["text"] == "pay called"
    assert client.finish() == 0
    assert SECRET not in client.trace.read_text() and SECRET not in client.stderr


def test_a_wrong_bearer_token_stops_the_gateway_with_the_reason(project, tmp_path, start_http_server):
    url = start_http_server(auth=1)
    project.write_config(project.demo_server("orders"), project.http_entry("billing", url, token_variable=VARIABLE))

    result = subprocess.run(
        [*MCPH, "-c", str(project.config_path), "proxy", "--gateway", "--trace-out", str(tmp_path / "trace.jsonl")],
        input=b"",
        capture_output=True,
        cwd=tmp_path,
        env={**os.environ, VARIABLE: "not-a-valid-token"},
        timeout=TIMEOUT,
    )

    assert result.returncode == 1
    stderr = result.stderr.decode()
    assert f"Error: the server 'billing': the server rejected the token in ${VARIABLE} (HTTP 401)" in stderr
    assert "not-a-valid-token" not in stderr and "not-a-valid-token" not in (tmp_path / "trace.jsonl").read_text()


def test_an_oauth_server_is_reached_with_the_login_that_mcph_auth_login_left(
    project, tmp_path, start_http_server, browser, gateway
):
    url = start_http_server(auth="oauth", tools="get_order,pay")
    project.write_config(project.demo_server("orders"), project.http_entry("billing", url, oauth=True))
    login = project.mcph("server", "auth", "login", "billing")
    assert login.exit_code == 0, login.output
    client = gateway()
    handshake(client)

    called = client.request(3, "tools/call", {"name": "billing_pay", "arguments": {}})

    assert called["result"]["content"][0]["text"] == "pay called"
    assert client.finish() == 0
    assert len(browser) == 1  # the gateway never opens the browser
    text = client.trace.read_text()
    assert "access_token" not in text and "Bearer" not in text


def test_an_oauth_server_without_a_login_stops_the_gateway_with_what_to_do(
    project, tmp_path, start_http_server, browser
):
    url = start_http_server(auth="oauth")
    project.write_config(project.demo_server("orders"), project.http_entry("billing", url, oauth=True))

    result = run_gateway(project, tmp_path)

    assert result.returncode == 1
    assert "mcph server auth login billing" in result.stderr.decode()
    assert browser == []


# --- a client on a URL ---------------------------------------------------------------------------------------------


class UrlGateway:
    """``mcph proxy --gateway --transport http`` as a process, and the URL it listens on."""

    def __init__(self, project, directory, options: tuple[str, ...], env: dict[str, str]):
        self.ready = directory / "ready.url"
        self.trace = directory / "trace.jsonl"
        self.stderr_path = directory / "gateway.stderr"
        self._stderr = self.stderr_path.open("wb")
        self.process = subprocess.Popen(
            [
                *MCPH,
                "-c",
                str(project.config_path),
                "proxy",
                "--gateway",
                "--transport",
                "http",
                "--ready-file",
                str(self.ready),
                "--trace-out",
                str(self.trace),
                *(options or ("--port", "0")),
            ],
            stderr=self._stderr,
            cwd=directory,
            env={**os.environ, **env},
        )
        deadline = time.monotonic() + TIMEOUT
        while not self.ready.exists():
            code = self.process.poll()
            assert code is None, f"the gateway ended ({code}) before it was ready:\n{self.stderr}"
            assert time.monotonic() < deadline, f"the gateway was not ready in time:\n{self.stderr}"
            time.sleep(0.02)
        self.url = self.ready.read_text().strip()

    @property
    def stderr(self) -> str:
        return self.stderr_path.read_text()

    def stop(self, number: int = signal.SIGTERM) -> int:
        self.process.send_signal(number)
        return self.process.wait(timeout=TIMEOUT)

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        self._stderr.close()


@pytest.fixture
def listening(project, tmp_path):
    """Return a function that starts the gateway on a URL, waits until it is ready and gives the ``UrlGateway``."""
    started: list[UrlGateway] = []

    def start(*options: str, env: dict[str, str] | None = None) -> UrlGateway:
        gateway = UrlGateway(project, tmp_path, options, env or {})
        started.append(gateway)
        return gateway

    yield start

    for gateway in started:
        gateway.close()


@pytest.mark.parametrize("mode", ["legacy", "auto"])
def test_a_client_gets_every_server_by_url_and_a_signal_ends_the_gateway_cleanly(
    standard, listening, wait_until_gone, mode
):
    gateway = listening()

    async def scenario():
        async with Client(StreamableHttpTransport(url=gateway.url), mode=mode) as client:
            names = sorted(tool.name for tool in await client.list_tools())
            answers = [text_of(await client.call_tool(name, {})) for name in ("orders_list_orders", "billing_pay")]
        return names, answers

    names, answers = asyncio.run(scenario())
    orders = pid_of(standard)

    assert (names, answers) == (BOTH_NAMES, ["list_orders called", "pay called"])
    assert gateway.stop() == 0
    assert wait_until_gone(orders), "the stdio server is still running"
    events = finished(gateway.trace)
    assert check_trace(events) == [] and events[-1].exit_code is None
    assert events[0].proxy_mode == "reserialized" and [u.name for u in events[0].upstreams] == ["orders", "billing"]
    assert {m.server for m in messages_of(events)} == {None, "orders", "billing"}
    # the client's side is recorded by what the HTTP exchange carried: the way the client began, the merged list, the calls
    mine = client_side(events)
    first = next(m for m in mine if m.kind == "request")
    assert first.method == ("initialize" if mode == "legacy" else "server/discover")
    listing = next(m for m in mine if m.method == "tools/list")
    assert sorted(tool["name"] for tool in answer_to(mine, listing).payload["result"]["tools"]) == BOTH_NAMES
    assert [m.payload["params"]["name"] for m in mine if m.method == "tools/call"] == ["orders_list_orders", "billing_pay"]
    assert all(answer_to(mine, m).latency_ms is not None for m in mine if m.kind == "request")
    lines = gateway.stderr.splitlines()
    assert "mcph proxy: starting the gateway for orders (stdio), billing (http)" in lines
    served = lines.index("mcph proxy: the gateway serves orders (2 tools), billing (2 tools)")
    assert served < lines.index(f"mcph proxy: listening on {gateway.url}")  # it is ready once the servers are up
    assert not gateway.ready.exists()  # it said "ready"; it does not say so after the end
    assert "Traceback" not in gateway.stderr


def test_the_gateway_serves_the_path_it_was_given(standard, listening):
    gateway = listening("--port", "0", "--path", "/gateway/mcp")

    assert gateway.url.endswith("/gateway/mcp")
    assert httpx2.post(gateway.url, json=INITIALIZE, headers=ACCEPT, timeout=TIMEOUT).status_code == 200
    port = gateway.url.split(":")[2].split("/")[0]
    assert httpx2.post(f"http://127.0.0.1:{port}/mcp", json=INITIALIZE, headers=ACCEPT, timeout=TIMEOUT).status_code == 404
    assert gateway.stop() == 0


def test_a_stream_that_a_client_keeps_open_does_not_hold_the_stop_up(standard, listening):
    gateway = listening()
    answer = httpx2.post(gateway.url, json=INITIALIZE, headers=ACCEPT, timeout=TIMEOUT)
    session = {**ACCEPT, "Mcp-Session-Id": answer.headers["mcp-session-id"], "MCP-Protocol-Version": "2025-06-18"}
    initialized = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    assert httpx2.post(gateway.url, json=initialized, headers=session, timeout=TIMEOUT).status_code == 202
    outcome: dict = {}
    opened = threading.Event()

    def hold_a_stream() -> None:
        try:
            with httpx2.Client(timeout=TIMEOUT) as client, client.stream("GET", gateway.url, headers=session) as response:
                outcome["status"] = response.status_code
                opened.set()
                b"".join(response.iter_bytes())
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
    code = gateway.stop()
    thread.join(TIMEOUT)

    assert code == 0
    assert time.monotonic() - started < 5  # the stream that a client keeps open does not hold the stop up
    assert outcome == {"status": 200, "ended": "cleanly"}
    assert check_trace(finished(gateway.trace)) == []


@pytest.mark.parametrize(("name", "number"), [("SIGINT", signal.SIGINT), ("SIGHUP", signal.SIGHUP)])
def test_the_other_signals_end_the_gateway_on_a_url_cleanly_too(standard, listening, wait_until_gone, name, number):
    gateway = listening()
    orders = pid_of(standard)

    assert gateway.stop(number) == 0

    assert wait_until_gone(orders), "the stdio server is still running"
    assert check_trace(finished(gateway.trace)) == []


def test_a_server_that_cannot_be_reached_stops_the_gateway_on_a_url_before_it_is_ready(
    project, tmp_path, closed_port_url, wait_until_gone
):
    orders = tmp_path / "orders.pid"
    project.write_config(
        project.demo_server("orders", pid_file=orders), {"name": "billing", "transport": "http", "url": closed_port_url}
    )
    ready = tmp_path / "ready.url"

    result = run_gateway(project, tmp_path, "--transport", "http", "--port", "0", "--ready-file", str(ready))

    assert result.returncode == 1
    assert "Error: the server 'billing': cannot reach http://127.0.0.1:" in result.stderr.decode()
    assert not ready.exists()
    if orders.exists():  # it may not have been started yet: the broken one can be found out at once
        assert wait_until_gone(int(orders.read_text())), "the server that was up is still running"
    assert is_complete(read_trace(tmp_path / "trace.jsonl"))


def test_a_port_that_is_taken_is_reported_before_any_server_is_started(project, tmp_path, start_http_server):
    pid_file = tmp_path / "orders.pid"
    project.write_config(project.demo_server("orders", pid_file=pid_file))
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", free_port()))
        taken.listen()
        port = taken.getsockname()[1]
        result = run_gateway(project, tmp_path, "--transport", "http", "--port", str(port))

    assert result.returncode == 1
    assert "Address already in use" in result.stderr.decode()
    assert not pid_file.exists() and not (tmp_path / "trace.jsonl").exists()


@pytest.mark.parametrize("mode", ["legacy", "auto"])
def test_progress_in_the_event_stream_of_a_call_is_recorded_on_the_client_side_over_a_url(project, listening, mode):
    project.write_config(project.demo_server("orders", stream_tools=1))
    gateway = listening()
    seen: list[tuple] = []

    async def scenario() -> str:
        async def on_progress(progress, total, message):
            seen.append((progress, total, message))

        async with Client(StreamableHttpTransport(url=gateway.url), mode=mode, progress_handler=on_progress) as client:
            return text_of(await client.call_tool("orders_count", {"steps": 3}))

    assert asyncio.run(scenario()) == "counted 3"
    assert len(seen) == 3
    assert gateway.stop() == 0

    frames = messages_of(finished(gateway.trace))
    call = next(m for m in frames if m.method == "tools/call" and m.server is None)
    progress = [m for m in frames if m.method == "notifications/progress" and m.server is None]
    assert len(progress) == 3 and all(m.direction == "server_to_client" for m in progress)
    # each event was recorded as it was sent, between the request and its answer
    assert frames.index(call) < frames.index(progress[0]) < frames.index(progress[-1]) < frames.index(answer_to(frames, call))


def test_a_question_of_a_server_is_recorded_on_the_client_side_over_a_url_with_its_answer(project, listening):
    project.write_config(project.demo_server("orders", stream_tools=1))
    gateway = listening()

    async def scenario() -> str:
        async def answer(message, response_type, params, context):
            return "Ada"

        async with Client(StreamableHttpTransport(url=gateway.url), mode="legacy", elicitation_handler=answer) as client:
            return text_of(await client.call_tool("orders_ask", {}))

    assert asyncio.run(scenario()) == "hello Ada"
    assert gateway.stop() == 0

    frames = messages_of(finished(gateway.trace))
    question = next(m for m in frames if m.method == "elicitation/create" and m.server is None)  # an event of the stream
    answer = answer_to(frames, question)  # a request of the client's own
    assert question.direction == "server_to_client" and answer.direction == "client_to_server"
    assert answer.latency_ms is not None
    call = next(m for m in frames if m.method == "tools/call" and m.server is None)
    assert frames.index(call) < frames.index(question) < frames.index(answer) < frames.index(answer_to(frames, call))
