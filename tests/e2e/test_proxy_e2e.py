"""End-to-end tests: real clients and real servers with ``mcph proxy`` between them.

The proxy is always a process of its own, started the way a client's config starts it.
"""

import asyncio
import json
import os
import queue
import signal
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport

from mcph.trace import check_trace, is_complete, read_trace

pytestmark = pytest.mark.e2e

# What a client's config runs to start mcph: a process of its own, like the `mcph` script.
MCPH = [sys.executable, "-c", "from mcph.cli import app; app()"]
DEMO = [sys.executable, "server.py"]  # in the project directory
TIMEOUT = 60  # seconds: starting a server takes a moment on a busy machine

# Records every signal it gets, then ends well (exit code 0). The file it is given exists
# as soon as the handlers are in place.
SIGNAL_RECORDER = """
import signal, sys, time

log = sys.argv[1]

def stop(signum, frame):
    with open(log, "a") as seen:
        seen.write(signal.Signals(signum).name + "\\n")
    time.sleep(0.5)  # a second signal, had the proxy sent one, arrives within this time
    sys.exit(0)

for name in ("SIGINT", "SIGTERM", "SIGHUP"):
    signal.signal(getattr(signal, name), stop)
open(log, "w").close()
time.sleep(60)
"""


def proxy(trace: Path, *server: str, options: tuple[str, ...] = ()) -> list[str]:
    """The command line of ``mcph proxy`` around a server."""
    return [*MCPH, "proxy", "--trace-out", str(trace), *options, "--", *server]


class PipeClient:
    """A bare-bones MCP client: it talks JSON lines over the pipes of a proxy process."""

    def __init__(self, command: list[str], *, cwd: Path, env: dict[str, str], directory: Path):
        self.trace = directory / "trace.jsonl"
        self.stderr_path = directory / "stderr.log"
        self.sent: list[bytes] = []
        """Every line the client wrote."""
        self.received: list[bytes] = []
        """Every line the client read."""
        self._stderr = self.stderr_path.open("wb")
        self.process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._stderr,
            cwd=cwd,
            env=env,
        )
        self._lines: queue.Queue[bytes | None] = queue.Queue()
        self._ended = False
        threading.Thread(target=self._read, daemon=True).start()

    @property
    def stderr(self) -> str:
        return self.stderr_path.read_text()

    def _read(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            self._lines.put(line)
        self._lines.put(None)

    def send(self, message: dict) -> None:
        assert self.process.stdin is not None
        line = json.dumps(message).encode() + b"\n"
        self.sent.append(line)
        self.process.stdin.write(line)
        self.process.stdin.flush()

    def request(self, request_id: int, method: str, params: dict | None = None) -> dict:
        """Send a request and read until its answer comes."""
        message: dict = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)
        while True:
            line = self._lines.get(timeout=TIMEOUT)
            assert line is not None, "the proxy ended its output before the answer came"
            self.received.append(line)
            reply = json.loads(line)
            if reply.get("id") == request_id:
                return reply

    def finish(self) -> int:
        """End the client's input, like a client that is done, and wait for the proxy to exit."""
        assert self.process.stdin is not None
        self.process.stdin.close()
        code = self.process.wait(timeout=TIMEOUT)
        self.drain()
        return code

    def drain(self) -> None:
        """Read what the proxy still printed, up to its end."""
        while not self._ended:
            line = self._lines.get(timeout=TIMEOUT)
            if line is None:
                self._ended = True
            else:
                self.received.append(line)

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        for pipe in (self.process.stdin, self.process.stdout, self._stderr):
            if pipe is not None:
                pipe.close()


@pytest.fixture
def pipe_client(project, tmp_path):
    """Return a function that starts the proxy around a server (by default the demo server).

    ``env`` adds environment variables, which the server inherits. Every proxy started
    this way is stopped when the test ends.
    """
    clients: list[PipeClient] = []

    def start(
        *server: str, options: tuple[str, ...] = (), env: dict[str, str] | None = None
    ) -> PipeClient:
        client = PipeClient(
            proxy(tmp_path / "trace.jsonl", *(server or DEMO), options=options),
            cwd=project.root,
            env={**os.environ, **(env or {})},
            directory=tmp_path,
        )
        clients.append(client)
        return client

    yield start

    for client in clients:
        client.stop()


def handshake(client: PipeClient) -> dict:
    """Open a session the way a client does. Returns what the server answered."""
    reply = client.request(
        1,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "e2e", "version": "0"},
        },
    )
    client.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    return reply


def wait_for(path: Path) -> None:
    deadline = time.monotonic() + TIMEOUT
    while not path.exists():
        assert time.monotonic() < deadline, f"{path.name} did not appear"
        time.sleep(0.05)


def run_proxy(project, command: list[str], **env: str) -> subprocess.CompletedProcess:
    """Run the proxy to its end, with no input, and collect its output."""
    return subprocess.run(
        command,
        cwd=project.root,
        env={**os.environ, **env},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=TIMEOUT,
    )


def test_a_conversation_is_recorded_as_the_client_and_the_server_had_it(pipe_client):
    client = pipe_client()
    handshake(client)
    tools = client.request(2, "tools/list")["result"]["tools"]
    called = client.request(3, "tools/call", {"name": "get_order", "arguments": {}})

    assert [tool["name"] for tool in tools] == ["get_order", "list_orders"]
    assert called["result"]["content"][0]["text"] == "get_order called"

    # The end of the client's input ends the server, and so the proxy.
    assert client.finish() == 0

    events = read_trace(client.trace)
    assert check_trace(events) == []
    assert is_complete(events)
    start, *messages, end = events
    assert start.upstream.transport == "stdio"
    assert start.upstream.command == DEMO
    assert {event.proxy_mode for event in events} == {"passthrough"}
    assert end.exit_code == 0
    assert end.messages == len(messages)

    # Every frame the client wrote and read is in the trace, as it was and in order.
    sent = [m for m in messages if m.direction == "client_to_server"]
    received = [m for m in messages if m.direction == "server_to_client"]
    assert [m.payload for m in sent] == [json.loads(line) for line in client.sent]
    assert [m.payload for m in received] == [json.loads(line) for line in client.received]
    assert [m.size_bytes for m in sent] == [len(line) - 1 for line in client.sent]
    assert [m.size_bytes for m in received] == [len(line) - 1 for line in client.received]
    assert {m.redacted for m in messages} == {0}

    # Responses say how long the server took.
    answers = [m for m in messages if m.kind == "response"]
    assert {m.request_id for m in answers} >= {1, 2, 3}
    assert all(m.latency_ms is not None and m.latency_ms >= 0 for m in answers)

    # The proxy says where the trace is on stderr, and puts only the server's frames on stdout.
    assert f"mcph proxy: recording to {client.trace}" in client.stderr
    assert all(json.loads(line)["jsonrpc"] == "2.0" for line in client.received)


async def explore(transport: StdioTransport):
    """What a client learns of the demo server and what it gets back from a tool."""
    async with Client(transport) as client:
        tools = await client.list_tools()
        result = await client.call_tool("rich_order", {"order_id": 7})
    return (
        [tool.model_dump(mode="json") for tool in tools],
        [item.model_dump(mode="json") for item in result.content],
        result.structured_content,
    )


def test_a_fastmcp_client_gets_the_same_from_the_server_through_the_proxy(project, tmp_path):
    env = {"E2E_RICH_TOOL": "1"}
    trace = tmp_path / "trace.jsonl"

    def transport(command: str, *args: str) -> StdioTransport:
        return StdioTransport(
            command=command, args=list(args), env=env, cwd=str(project.root), keep_alive=False
        )

    direct = asyncio.run(explore(transport(*DEMO)))
    through = asyncio.run(explore(transport(*proxy(trace, *DEMO))))

    assert through == direct
    tools, content, structured = through
    assert {tool["name"] for tool in tools} == {"get_order", "list_orders", "rich_order"}
    assert structured == {"id": 7}

    events = read_trace(trace)
    assert check_trace(events) == []
    assert is_complete(events)
    # The client opens the session its own way (`initialize`, or `server/discover` in newer
    # protocol versions), then lists the tools and calls one.
    requests = [
        m.method
        for m in events
        if getattr(m, "kind", None) == "request" and m.direction == "client_to_server"
    ]
    assert requests[0] in ("initialize", "server/discover")
    assert requests.index("tools/list") < requests.index("tools/call") == len(requests) - 1
    [call] = [m for m in events if getattr(m, "method", None) == "tools/call"]
    assert call.payload["params"]["name"] == "rich_order"
    assert call.payload["params"]["arguments"] == {"order_id": 7}


def test_a_server_that_is_killed_ends_the_session_and_its_trace_with_137(pipe_client, tmp_path):
    pid_file = tmp_path / "server.pid"
    client = pipe_client(env={"E2E_PID_FILE": str(pid_file)})
    handshake(client)

    os.kill(int(pid_file.read_text()), signal.SIGKILL)

    assert client.process.wait(timeout=TIMEOUT) == 137
    events = read_trace(client.trace)
    assert is_complete(events)
    assert events[-1].exit_code == 137


def test_terminating_the_proxy_stops_the_server_and_ends_the_trace_with_143(
    pipe_client, tmp_path, wait_until_gone
):
    pid_file = tmp_path / "server.pid"
    client = pipe_client(env={"E2E_PID_FILE": str(pid_file)})
    handshake(client)
    server_pid = int(pid_file.read_text())

    client.process.send_signal(signal.SIGTERM)

    assert client.process.wait(timeout=TIMEOUT) == 143
    assert wait_until_gone(server_pid)
    events = read_trace(client.trace)
    assert is_complete(events)
    assert events[-1].exit_code == 143


@pytest.mark.parametrize("name", ["SIGINT", "SIGTERM", "SIGHUP"])
def test_a_signal_reaches_the_server_once_and_the_proxy_exits_with_the_exit_code_of_the_server(
    name, pipe_client, tmp_path
):
    log = tmp_path / "signals.log"
    recorder = tmp_path / "signal_recorder.py"
    recorder.write_text(textwrap.dedent(SIGNAL_RECORDER))
    client = pipe_client(sys.executable, str(recorder), str(log))
    wait_for(log)  # the server is running and listens for signals

    client.process.send_signal(getattr(signal, name))

    assert client.process.wait(timeout=TIMEOUT) == 0
    assert log.read_text() == f"{name}\n"
    events = read_trace(client.trace)
    assert is_complete(events)
    assert events[-1].exit_code == 0


def test_the_stderr_and_the_exit_code_of_a_server_that_does_not_start_come_through(
    project, tmp_path
):
    trace = tmp_path / "trace.jsonl"

    result = run_proxy(project, proxy(trace, *DEMO), E2E_FAIL_ON_START="1")

    assert result.returncode == 3
    assert result.stdout == b""
    assert b"boom: the demo server refuses to start" in result.stderr
    events = read_trace(trace)
    assert is_complete(events)
    assert events[-1].exit_code == 3
    assert events[-1].messages == 0


def test_a_trace_that_cannot_be_written_stops_the_proxy_before_the_server_starts(
    project, tmp_path
):
    pid_file = tmp_path / "server.pid"
    trace = tmp_path / "trace.jsonl"
    trace.write_text("precious\n")

    result = run_proxy(project, proxy(trace, *DEMO), E2E_PID_FILE=str(pid_file))

    assert result.returncode == 1
    assert result.stdout == b""
    assert b"already exists; a trace is never overwritten" in result.stderr
    assert trace.read_text() == "precious\n"
    assert not pid_file.exists()  # the server never ran
