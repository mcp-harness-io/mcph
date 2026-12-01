"""Running the tasks of suites with an agent: what ``mcph eval`` does without ``--trace``.

Every task of every suite is run in every cell of the matrix (``mcph.eval.config``). For each run mcph
writes an MCP client configuration whose one entry starts ``mcph proxy`` for the target of the cell,
runs the command of the cell's runner in an empty temporary directory with that file, and holds the
trace that the proxy recorded, and what the agent answered, against the checks.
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
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from mcph.config import Config
from mcph.eval.agent import Output, TextOutput, run_command
from mcph.eval.cell import Cell
from mcph.eval.checks import Subject
from mcph.eval.claude import ClaudeOutput, claude_command
from mcph.eval.config import GATEWAY
from mcph.eval.record import RunRecord
from mcph.eval.run import TraceResult, check_subject
from mcph.eval.runner import PLACEHOLDERS
from mcph.eval.suite import EvalError, SuiteFile, Task
from mcph.proxy.gateway import server_part_problem
from mcph.trace import SessionStart, TraceError, TraceWriter, Upstream, analyze, read_trace
from mcph.trace.storage import default_trace_path, new_session_id
from mcph.trace.text import plural

TRACE_PATIENCE = 10.0
"""Seconds that the proxy has, once the agent is gone, to end its trace."""
DEFAULT_SUITES = "evals"
"""The directory of suites that ``mcph eval`` looks for next to ``mcph.yaml`` when nothing names any."""

_PLACEHOLDER = re.compile(r"\{(" + "|".join(PLACEHOLDERS) + r")\}")


@dataclass(frozen=True)
class Target:
    """What the agent is given: one server of ``mcph.yaml``, or all of them behind the gateway."""

    entry: str
    """The name of the entry in the MCP configuration, which is ``{server}``."""
    proxy_args: tuple[str, ...]
    upstreams: tuple[Upstream, ...]
    gateway: bool


def target_of(name: str, config: Config) -> Target:
    """The target of that name: a server of ``config``, or the gateway.

    The name was checked against the servers when the cells were planned. Raises :class:`EvalError`
    when the gateway cannot be had.
    """
    if name == GATEWAY:
        if (problem := server_part_problem()) is not None:
            raise EvalError(f"the target is the gateway, and {problem}")
        upstreams = tuple(Upstream(transport=server.transport, name=server.name) for server in config.servers)
        return Target(GATEWAY, ("proxy", "--gateway"), upstreams, gateway=True)
    server = next(server for server in config.servers if server.name == name)
    return Target(name, ("proxy", "--server", name), (Upstream(transport=server.transport, name=name),), gateway=False)


def fill(argument: str, values: Mapping[str, str]) -> str:
    """``argument`` with ``{prompt}``, ``{mcp_config}``, ``{server}``, ``{task}``, ``{workdir}`` and ``{model}`` replaced."""
    return _PLACEHOLDER.sub(lambda found: values[found.group(1)], argument)


def suite_patterns(config: Config, given: Sequence[Path]) -> list[str]:
    """Where the suites are: what was given (relative to the current directory), else ``eval: suites:`` of
    ``mcph.yaml`` (relative to it), else the directory ``evals`` next to it.

    Raises :class:`EvalError` when none of them says.
    """
    if given:
        return [os.path.abspath(path) for path in given]
    if config.eval.suites:
        return list(config.eval.suites)
    if (config.base_dir / DEFAULT_SUITES).is_dir():
        return [DEFAULT_SUITES]
    raise EvalError(
        "there are no suites to run: give suite files or a directory of them, or name them in "
        f"`eval: suites:` of mcph.yaml (there is no `{DEFAULT_SUITES}` directory next to it either)"
    )


@dataclass(frozen=True)
class Run:
    """One task of one suite, to be run in one cell."""

    cell: Cell
    suite: SuiteFile
    task: Task
    command: tuple[str, ...]
    """The command with the placeholders still in it."""


@dataclass(frozen=True)
class Plan:
    """What is to be run, in the order it is run: the runs of a cell, then those of the next."""

    runs: tuple[Run, ...]
    targets: Mapping[str, Target]
    """The target of each name that a cell has."""

    @property
    def cells(self) -> list[Cell]:
        return list(dict.fromkeys(run.cell for run in self.runs))

    def describe(self) -> str:
        """What is about to happen, in one line, and what the runs of ``claude`` can cost at most."""
        cells = self.cells
        per_cell = len(self.runs) // len(cells)
        text = (
            f"{plural(len(self.runs), 'run')}: {plural(len(cells), 'cell')} "
            f"({', '.join(cell.id for cell in cells)}) x {plural(per_cell, 'task')}"
        )
        cap = sum(run.cell.settings.max_budget_usd for run in self.runs if run.cell.settings.preset == "claude")
        return text + (f"; the runs of claude cost at most ${cap:.2f}" if cap else "")


def plan_run(config: Config, suites: Sequence[SuiteFile], cells: Sequence[Cell], task_id: str | None = None) -> Plan:
    """The runs for every task of ``suites`` (or the one named) in every cell.

    Raises :class:`EvalError` when there is nothing to run, a task has no prompt, a runner cannot work
    (its program is not on this machine, or it wants a model that nothing gives it), or a target cannot
    be had. Nothing has been started then.
    """
    pairs = [(suite, task) for suite in suites for task in suite.suite.tasks if task_id in (None, task.id)]
    if task_id is not None and not pairs:
        known = ", ".join(sorted({task.id for suite in suites for task in suite.suite.tasks})) or "they have none"
        raise EvalError(f"the suites have no task {task_id!r} (known: {known})")
    if not pairs:
        raise EvalError("the suites have no tasks to run")
    if without := [f"{suite.name}:{task.id}" for suite, task in pairs if task.prompt is None]:
        raise EvalError(f"there is nothing to ask the agent: the task {', '.join(without)} has no `prompt`")
    commands = {cell: _command_of(cell) for cell in dict.fromkeys(cells)}
    targets = {name: target_of(name, config) for name in dict.fromkeys(cell.target for cell in cells)}
    runs = tuple(Run(cell, suite, task, commands[cell]) for cell in cells for suite, task in pairs)
    return Plan(runs, targets)


def _command_of(cell: Cell) -> tuple[str, ...]:
    settings = cell.settings
    command = claude_command(settings, cell.model) if settings.preset == "claude" else list(settings.command or [])
    if shutil.which(command[0]) is None:
        raise EvalError(
            f"the command {command[0]!r} of the runner {cell.runner!r} was not found: "
            "is it installed, and on the PATH?"
        )
    if cell.model is None and any("{model}" in argument for argument in command):
        raise EvalError(
            f"the runner {cell.runner!r} has {{model}} in its command, and no model is set for {cell.id}: "
            "give the runner a `model:`, or choose models with --model or the matrix"
        )
    return tuple(command)


def run_plan(
    config: Config,
    plan: Plan,
    *,
    progress: Callable[[str], None] = lambda message: None,
) -> list[TraceResult]:
    """Run what the plan says, one run after the other, and check each session.

    Raises :class:`EvalError` when a run breaks the sandbox (see :mod:`mcph.eval.claude`); nothing is
    returned then.
    """
    return asyncio.run(_run_all(config, plan, progress))


async def _run_all(config: Config, plan: Plan, progress: Callable[[str], None]) -> list[TraceResult]:
    run_id = new_session_id()
    results = []
    for number, run in enumerate(plan.runs, start=1):
        label = f"[{number}/{len(plan.runs)}] {run.cell.id} {run.suite.name} {run.task.id}"
        progress(f"{label}: running {Path(run.command[0]).name}")
        name = f"{run_id}-{run.cell.slug}-{_slug(run.suite.name)}-{run.task.id}"
        result = await _run_task(config, run, plan.targets[run.cell.target], default_trace_path(config.base_dir, name))
        record = result.run
        assert record is not None
        progress(f"{label}: done in {record.duration_ms / 1000:.1f} s" + (f" ({record.problem})" if record.problem else ""))
        results.append(result)
    return results


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text)


async def _run_task(config: Config, run: Run, target: Target, trace: Path) -> TraceResult:
    task, runner = run.task, run.cell.settings
    assert task.prompt is not None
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
            "model": run.cell.model or "",
        }
        sandboxed = runner.preset == "claude"
        output: Output = ClaudeOutput(target.entry) if sandboxed else TextOutput()
        finished = await run_command(
            [fill(argument, values) for argument in run.command],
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
        command=run.command,
        exit_code=finished.exit_code,
        timed_out=finished.timed_out,
        duration_ms=finished.duration_ms,
        answer=finished.answer,
        problem=finished.problem,
        stderr_tail=finished.stderr_tail,
        agent=finished.agent,
    )
    return check_subject(
        _shown(trace),
        Subject(analysis, answer=finished.answer, run=record),
        run.suite.suite.settings_for(task),
        task,
        suite=run.suite.name,
        cell=run.cell,
    )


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
