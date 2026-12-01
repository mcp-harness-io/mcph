"""Running the tasks of a suite with an agent: what ``mcph eval SUITE`` does.

For each task mcph writes an MCP client configuration whose one entry starts ``mcph proxy`` for the
target, runs the agent command in an empty temporary directory with that file, and holds the trace
that the proxy recorded, and what the agent answered, against the checks.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from mcph.config import Config
from mcph.eval.agent import Output, TextOutput, run_command
from mcph.eval.checks import Subject
from mcph.eval.claude import ClaudeOutput, claude_command
from mcph.eval.record import RunRecord
from mcph.eval.run import TraceResult, check_subject
from mcph.eval.suite import PLACEHOLDERS, EvalError, Suite, Task
from mcph.proxy.gateway import server_part_problem
from mcph.trace import SessionStart, TraceError, TraceWriter, Upstream, analyze, read_trace
from mcph.trace.storage import default_trace_path, new_session_id

TRACE_PATIENCE = 10.0
"""Seconds that the proxy has, once the agent is gone, to end its trace."""

_PLACEHOLDER = re.compile(r"\{(" + "|".join(PLACEHOLDERS) + r")\}")


@dataclass(frozen=True)
class Target:
    """What the agent is given: one server of ``mcph.yaml``, or all of them behind the gateway."""

    entry: str
    """The name of the entry in the MCP configuration, which is ``{server}``."""
    proxy_args: tuple[str, ...]
    upstreams: tuple[Upstream, ...]
    gateway: bool


def target_of(suite: Suite, config: Config) -> Target:
    """The target the suite asks for. Raises :class:`EvalError` when it cannot be had."""
    names = [server.name for server in config.servers]
    wanted = suite.target or (names[0] if len(names) == 1 else "gateway")
    if wanted == "gateway":
        if (problem := server_part_problem()) is not None:
            raise EvalError(f"the target is the gateway, and {problem}")
        upstreams = tuple(Upstream(transport=server.transport, name=server.name) for server in config.servers)
        return Target("gateway", ("proxy", "--gateway"), upstreams, gateway=True)
    if wanted not in names:
        raise EvalError(
            f"the target {wanted!r} is not a server of {config.path or 'mcph.yaml'} (known: {', '.join(names)}, "
            "and gateway for all of them)"
        )
    server = next(server for server in config.servers if server.name == wanted)
    return Target(wanted, ("proxy", "--server", wanted), (Upstream(transport=server.transport, name=wanted),), gateway=False)


def fill(argument: str, values: Mapping[str, str]) -> str:
    """``argument`` with ``{prompt}``, ``{mcp_config}``, ``{server}``, ``{task}`` and ``{workdir}`` replaced."""
    return _PLACEHOLDER.sub(lambda found: values[found.group(1)], argument)


@dataclass(frozen=True)
class Plan:
    """What is to be run, and with which command, as far as the suite alone says."""

    tasks: tuple[Task, ...]
    command: tuple[str, ...]
    """The command with the placeholders still in it."""


def plan_run(suite: Suite, task_id: str | None = None) -> Plan:
    """What the suite asks to run: the tasks (the one named, or all), and the command of the runner.

    Raises :class:`EvalError` when there is nothing to run, a task has no prompt, or the command of
    the runner is not on this machine. Nothing needs ``mcph.yaml`` yet.
    """
    runner = suite.runner
    if runner is None:
        raise EvalError(
            "the suite has no `runner` that says how to run an agent (for example `runner: {preset: claude}`): "
            "or check a recorded trace with --trace FILE"
        )
    tasks = _tasks_to_run(suite, task_id)
    command = claude_command(runner) if runner.preset == "claude" else list(runner.command or [])
    if shutil.which(command[0]) is None:
        raise EvalError(f"the command {command[0]!r} was not found: is it installed, and on the PATH?")
    return Plan(tuple(tasks), tuple(command))


def run_plan(
    config: Config,
    suite: Suite,
    plan: Plan,
    *,
    progress: Callable[[str], None] = lambda message: None,
) -> list[TraceResult]:
    """Run the tasks of the plan, one after the other, and check each session.

    Raises :class:`EvalError` when the target cannot be had or a run breaks the sandbox (see
    :mod:`mcph.eval.claude`); nothing is returned then.
    """
    target = target_of(suite, config)
    return asyncio.run(_run_all(config, suite, list(plan.tasks), list(plan.command), target, progress))


def _tasks_to_run(suite: Suite, task_id: str | None) -> list[Task]:
    tasks = [task for task in [suite.task_named(task_id)] if task] if task_id else list(suite.tasks)
    if not tasks:
        raise EvalError("the suite has no tasks to run")
    if without := [task.id for task in tasks if task.prompt is None]:
        raise EvalError(f"there is nothing to ask the agent: the task {', '.join(without)} has no `prompt`")
    return tasks


async def _run_all(
    config: Config,
    suite: Suite,
    tasks: list[Task],
    command: list[str],
    target: Target,
    progress: Callable[[str], None],
) -> list[TraceResult]:
    run_id = new_session_id()
    results = []
    for task in tasks:
        progress(f"task {task.id}: running {Path(command[0]).name}")
        trace = default_trace_path(config.base_dir, f"{run_id}-{task.id}")
        result = await _run_task(config, suite, task, command, target, trace)
        run = result.run
        progress(f"task {task.id}: done in {run.duration_ms / 1000:.1f} s" + (f" ({run.problem})" if run and run.problem else ""))
        results.append(result)
    return results


async def _run_task(
    config: Config, suite: Suite, task: Task, command: list[str], target: Target, trace: Path
) -> TraceResult:
    assert suite.runner is not None and task.prompt is not None
    runner = suite.runner
    with tempfile.TemporaryDirectory(prefix="mcph-eval-") as directory:
        workdir = Path(directory)
        mcp_config = workdir / "mcp.json"
        _write_mcp_config(mcp_config, target, config, trace)
        values = {
            "prompt": task.prompt,
            "mcp_config": str(mcp_config),
            "server": target.entry,
            "task": task.id,
            "workdir": str(workdir),
        }
        sandboxed = runner.preset == "claude"
        output: Output = ClaudeOutput(target.entry) if sandboxed else TextOutput()
        finished = await run_command(
            [fill(argument, values) for argument in command],
            cwd=workdir,
            env=os.environ,
            timeout=runner.timeout,
            output=output,
            stdin_text=task.prompt if sandboxed else None,
        )
    await _wait_for_trace(trace)
    _ensure_trace(trace, target)
    analysis = analyze(read_trace(trace))
    record = RunRecord(
        prompt=task.prompt,
        command=tuple(command),
        exit_code=finished.exit_code,
        timed_out=finished.timed_out,
        duration_ms=finished.duration_ms,
        answer=finished.answer,
        problem=finished.problem,
        stderr_tail=finished.stderr_tail,
        agent=finished.agent,
    )
    return check_subject(_shown(trace), Subject(analysis, answer=finished.answer, run=record), suite.settings_for(task), task)


def _write_mcp_config(path: Path, target: Target, config: Config, trace: Path) -> None:
    """The file that tells the agent how to start the server: the proxy, which records the session."""
    arguments = ["-m", "mcph"]
    if config.path is not None:
        arguments += ["-c", str(config.path)]
    arguments += [*target.proxy_args, "--trace-out", str(trace)]
    path.write_text(
        json.dumps({"mcpServers": {target.entry: {"command": sys.executable, "args": arguments}}}, indent=2),
        encoding="utf-8",
    )


async def _wait_for_trace(path: Path) -> None:
    """Give the proxy, which the agent has closed, the time to end the trace."""
    deadline = time.monotonic() + TRACE_PATIENCE
    while not _ended(path) and time.monotonic() < deadline:
        await asyncio.sleep(0.05)


def _ended(path: Path) -> bool:
    try:
        with path.open("rb") as file:
            file.seek(0, os.SEEK_END)
            file.seek(max(0, file.tell() - 4096))
            lines = [line for line in file.read().splitlines() if line.strip()]
        return json.loads(lines[-1]).get("type") == "session_end"
    except (OSError, ValueError, IndexError, AttributeError):
        return False


def _ensure_trace(path: Path, target: Target) -> None:
    """If the agent never connected, there is no trace: write the empty one that says so."""
    try:
        events = read_trace(path)
    except TraceError:
        events = []
    if events and isinstance(events[0], SessionStart):
        return
    path.unlink(missing_ok=True)
    if target.gateway:
        writer = TraceWriter(path, proxy_mode="reserialized", upstreams=target.upstreams, namespace_tools=True)
    else:
        writer = TraceWriter(path, proxy_mode="reserialized", upstream=target.upstreams[0])
    with writer:
        pass


def _shown(path: Path) -> str:
    try:
        return str(path.relative_to(Path.cwd()))
    except ValueError:
        return str(path)
