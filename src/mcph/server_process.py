"""Management of child processes for command-backed servers.

When a server in ``mcph.yaml`` has a ``command``, mcph starts the process with
its environment and working directory, waits for it to become ready (for an HTTP
server), and stops it when the task or proxy session finishes.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import tempfile
import time
from collections.abc import AsyncIterator, Callable, Iterator
from io import BufferedWriter
from pathlib import Path
from typing import IO, Any

import anyio
import httpx2

from mcph.config import HttpServerConfig
from mcph.environment import EnvError, process_environment
from mcph.mcp_client import DEFAULT_TIMEOUT_SECONDS, ServerError, _STDERR_TAIL_LINES


def _tail_file(path: Path | None, max_lines: int = _STDERR_TAIL_LINES) -> str:
    """Read the last ``max_lines`` from a file, or empty string if unreadable."""
    if path is None or not path.is_file():
        return ""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        return "\n".join(lines[-max_lines:])
    except OSError:
        return ""


class ServerProcess:
    """A managed child process for a server of ``mcph.yaml``."""

    def __init__(
        self,
        server: HttpServerConfig,
        base_dir: Path,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self.server = server
        self.base_dir = base_dir
        self.timeout = timeout
        self.log = log
        self._child: subprocess.Popen[bytes] | None = None
        self._tmp_dir: tempfile.TemporaryDirectory[str] | None = None
        self._stderr_path: Path | None = None
        self._log_file: IO[bytes] | None = None

    def start(self) -> None:
        """Start the server process and wait until it is ready."""
        if self.server.command is None:
            return
        try:
            env = process_environment(self.server, self.base_dir)
        except EnvError as exc:
            raise ServerError(str(exc)) from exc

        self._tmp_dir = tempfile.TemporaryDirectory(prefix="mcph-server-")
        self._stderr_path = Path(self._tmp_dir.name) / "stderr.log"
        self._log_file = open(self._stderr_path, "wb")

        cmd = [self.server.command, *self.server.args]
        kwargs: dict[str, Any] = {
            "cwd": self.base_dir,
            "env": env,
            "stdout": self._log_file,
            "stderr": subprocess.STDOUT,
        }
        if os.name == "posix":
            kwargs["process_group"] = 0

        try:
            self._child = subprocess.Popen(cmd, **kwargs)
        except OSError as exc:
            self.stop()
            raise ServerError(
                f"cannot start {self.server.command!r}: {exc.strerror or exc}"
            ) from exc

        self._wait_ready()

    def _wait_ready(self) -> None:
        """Poll the server URL until it responds, or fail if the process exits."""
        deadline = time.monotonic() + self.timeout
        with httpx2.Client(timeout=0.5) as client:
            while time.monotonic() < deadline:
                if self._child is not None and self._child.poll() is not None:
                    code = self._child.returncode
                    self._flush_log()
                    stderr = _tail_file(self._stderr_path)
                    self.stop()
                    raise ServerError(
                        f"server process exited with code {code} before becoming ready",
                        stderr_tail=stderr,
                    )
                try:
                    client.get(self.server.url)
                    return
                except (httpx2.HTTPError, OSError):
                    pass
                time.sleep(0.05)

        self._flush_log()
        stderr = _tail_file(self._stderr_path)
        self.stop()
        raise ServerError(
            f"server did not become ready at {self.server.url} within {self.timeout}s",
            stderr_tail=stderr,
            timed_out=True,
        )

    def _flush_log(self) -> None:
        if self._log_file is not None and not self._log_file.closed:
            self._log_file.flush()

    def _close_log(self) -> None:
        if self._log_file is not None and not self._log_file.closed:
            try:
                self._log_file.close()
            except OSError:
                pass
            self._log_file = None

    def poll(self) -> int | None:
        """Check if the process has exited, returning its returncode or None."""
        return self._child.poll() if self._child is not None else None

    def stop(self) -> int:
        """Terminate the server process and clean up temporary files."""
        code = 0
        if self._child is not None:
            if self._child.poll() is None:
                try:
                    if hasattr(os, "killpg") and hasattr(os, "getpgid"):
                        try:
                            pgid = os.getpgid(self._child.pid)
                            os.killpg(pgid, signal.SIGTERM)
                        except OSError:
                            self._child.terminate()
                    else:
                        self._child.terminate()
                except OSError:
                    pass
                try:
                    self._child.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    try:
                        if hasattr(os, "killpg") and hasattr(os, "getpgid"):
                            try:
                                pgid = os.getpgid(self._child.pid)
                                os.killpg(pgid, signal.SIGKILL)
                            except OSError:
                                self._child.kill()
                        else:
                            self._child.kill()
                    except OSError:
                        pass
                    try:
                        self._child.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        pass
            code = self._child.returncode if self._child.returncode is not None else 0

        self._close_log()
        if self._tmp_dir is not None:
            try:
                self._tmp_dir.cleanup()
            except OSError:
                pass
            self._tmp_dir = None
        return code


@contextlib.asynccontextmanager
async def managed_server_process(
    server: HttpServerConfig,
    base_dir: Path,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    log: Callable[[str], None] | None = None,
) -> AsyncIterator[ServerProcess | None]:
    """Start an HTTP server's process (if it has ``command``), wait for ready, and stop it on exit."""
    if server.command is None:
        yield None
        return
    proc = ServerProcess(server, base_dir, timeout=timeout, log=log)
    await anyio.to_thread.run_sync(proc.start)
    try:
        yield proc
    finally:
        await anyio.to_thread.run_sync(proc.stop)


@contextlib.contextmanager
def sync_managed_server_process(
    server: HttpServerConfig,
    base_dir: Path,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    log: Callable[[str], None] | None = None,
) -> Iterator[ServerProcess | None]:
    """Synchronous context manager: start an HTTP server's process, wait for ready, and stop it on exit."""
    if server.command is None:
        yield None
        return
    proc = ServerProcess(server, base_dir, timeout=timeout, log=log)
    proc.start()
    try:
        yield proc
    finally:
        proc.stop()
