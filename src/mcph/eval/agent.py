"""Running the command that is the agent: in its own process group, with a time limit, reading its output.

The agent starts the MCP server (``mcph proxy``, through the configuration that mcph wrote), so a run
leaves processes besides the command itself. The command runs in a process group of its own, which is
stopped as a whole when the time is up, when an output reader says so, or when mcph is interrupted,
so that no server is left behind.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from mcph.eval.suite import EvalError

LINE_LIMIT = 64 * 1024 * 1024
"""The longest line of output that is read: a line of ``stream-json`` can hold a whole tool result."""
STDERR_TAIL = 4096
"""How much of the end of the standard error is kept."""
ANSWER_LIMIT = 1024 * 1024
"""How much of what a command prints is kept as its answer."""
PIPES_PATIENCE = 2.0
"""Seconds that the pipes are read on after the command ended: a program it started may hold them open."""
GROUP_PATIENCE = 3.0
"""Seconds that the programs the command started have, once it ended, to end by themselves."""
STOP_PATIENCE = 5.0
"""Seconds between asking a process group to stop and killing it."""


class SandboxViolation(EvalError):
    """The agent has an MCP server or a tool that a run in a sandbox must not have."""


class AgentStopped(Exception):
    """The run has to stop, though the sandbox holds; the message says why."""


class Output(Protocol):
    """What reads the standard output of the command, line by line, and says what it came to."""

    def feed(self, line: bytes) -> None:
        """Take a line. May raise :class:`SandboxViolation` or :class:`AgentStopped`."""

    def finish(self, exit_code: int | None, *, killed: bool) -> tuple[str | None, str | None, dict[str, Any]]:
        """``(answer, problem, details)``: what the agent answered, why it did not end well if it did not,
        and what it reported about itself."""


class TextOutput:
    """What a command prints is its answer."""

    def __init__(self) -> None:
        self._lines: list[bytes] = []
        self._size = 0

    def feed(self, line: bytes) -> None:
        if self._size < ANSWER_LIMIT:
            self._lines.append(line)
            self._size += len(line)

    def finish(self, exit_code: int | None, *, killed: bool) -> tuple[str | None, str | None, dict[str, Any]]:
        return b"".join(self._lines).decode("utf-8", errors="replace").strip(), None, {}


@dataclass(frozen=True)
class Finished:
    """How the command ended."""

    exit_code: int | None
    timed_out: bool
    duration_ms: float
    answer: str | None
    problem: str | None
    stderr_tail: str
    agent: dict[str, Any] = field(default_factory=dict)


async def run_command(
    argv: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    timeout: float,
    output: Output,
    stdin_text: str | None = None,
) -> Finished:
    """Run ``argv`` for at most ``timeout`` seconds and read its output with ``output``.

    Raises :class:`SandboxViolation` (the process group is killed at once), or whatever starting the
    command raises (``FileNotFoundError``...).
    """
    started = time.monotonic()
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd,
        env=dict(env),
        stdin=asyncio.subprocess.PIPE if stdin_text is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
        limit=LINE_LIMIT,
    )
    group = process.pid
    stderr_tail = bytearray()
    stopped: str | None = None
    violation: SandboxViolation | None = None

    async def write_stdin() -> None:
        assert process.stdin is not None and stdin_text is not None
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):  # the command may end without reading it
            process.stdin.write(stdin_text.encode())
            await process.stdin.drain()
        process.stdin.close()

    async def read_stdout() -> None:
        nonlocal stopped, violation
        assert process.stdout is not None
        while True:
            try:
                line = await process.stdout.readline()
            except ValueError:  # a line longer than the limit
                stopped = "the agent wrote a line of output that is too long to read"
                _signal(group, signal.SIGTERM)
                return
            if not line:
                return
            try:
                output.feed(line)
            except SandboxViolation as exc:
                violation = exc
                _signal(group, signal.SIGKILL)  # nothing of the agent may run on
                return
            except AgentStopped as exc:
                stopped = str(exc)
                _signal(group, signal.SIGTERM)
                return

    async def read_stderr() -> None:
        assert process.stderr is not None
        while chunk := await process.stderr.read(4096):
            stderr_tail.extend(chunk)
            del stderr_tail[:-STDERR_TAIL]

    readers = [asyncio.create_task(read_stdout()), asyncio.create_task(read_stderr())]
    if stdin_text is not None:
        readers.append(asyncio.create_task(write_stdin()))
    timed_out = False
    try:
        if not await _exited(process, timeout):
            timed_out = True
            await _stop(process)
        await asyncio.wait(readers, timeout=PIPES_PATIENCE)
    except BaseException:  # an interrupt, a cancellation: the agent must not outlive mcph
        _signal(group, signal.SIGKILL)
        raise
    finally:
        for reader in readers:
            reader.cancel()
        await _reap(group)

    if violation is not None:
        raise violation
    exit_code = None if timed_out or stopped else process.returncode
    answer, finish_problem, agent = output.finish(exit_code, killed=timed_out or stopped is not None)
    exited = f"the command exited with {exit_code}" if exit_code else None
    problem = (
        stopped
        or (f"the command did not finish in {timeout:g} s and was stopped" if timed_out else None)
        or (f"{exited}: {finish_problem}" if exited and finish_problem else exited)  # the exit code first, then why
        or finish_problem
    )
    return Finished(
        exit_code=exit_code,
        timed_out=timed_out,
        duration_ms=round((time.monotonic() - started) * 1000, 1),
        answer=answer,
        problem=problem,
        stderr_tail=bytes(stderr_tail).decode("utf-8", errors="replace").strip(),
        agent=agent,
    )


def _signal(group: int, signum: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(group, signum)


def _alive(group: int) -> bool:
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


async def _exited(process: asyncio.subprocess.Process, patience: float) -> bool:
    """Wait for the command to have ended, and say whether it did within ``patience`` seconds.

    Not ``process.wait()``: that does not return while a program that the command started still holds
    its output open, and the command may have ended long before.
    """
    deadline = time.monotonic() + patience
    while process.returncode is None:
        if time.monotonic() >= deadline:
            return False
        await asyncio.sleep(0.02)
    return True


async def _stop(process: asyncio.subprocess.Process) -> None:
    """Ask the process group to stop, and kill it if it does not."""
    _signal(process.pid, signal.SIGTERM)
    if not await _exited(process, STOP_PATIENCE):
        _signal(process.pid, signal.SIGKILL)
        await _exited(process, STOP_PATIENCE)


async def _reap(group: int) -> None:
    """Leave no process of the group behind: let them end, then ask, then kill."""
    for patience, signum in ((GROUP_PATIENCE, None), (STOP_PATIENCE, signal.SIGTERM), (STOP_PATIENCE, signal.SIGKILL)):
        if signum is not None:
            _signal(group, signum)  # (a group that is gone is no error)
        deadline = time.monotonic() + patience
        while _alive(group) and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        if not _alive(group):
            return
