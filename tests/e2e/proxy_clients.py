"""Helpers for the end-to-end tests of the proxy: a bare-bones client of a proxy process."""

import json
import queue
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from mcph.trace import Message, is_complete, read_trace

# What a client's config runs to start mcph: a process of its own, like the `mcph` script.
MCPH = [sys.executable, "-c", "from mcph.cli import app; app()"]
TIMEOUT = 60  # seconds: starting a server takes a moment on a busy machine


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


def free_port() -> int:
    """A port that nothing listens on (for a moment: somebody may take it before it is used)."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def finished(path: Path, *, seconds: float = 30):
    """The events of a trace once the proxy has ended it (a moment after the client left)."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        events = read_trace(path)
        if is_complete(events):
            return events
        time.sleep(0.05)
    pytest.fail(f"the trace {path} was not ended")


def messages_of(events) -> list[Message]:
    return [event for event in events if isinstance(event, Message)]
