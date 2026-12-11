"""Running the suites of ``eval.suites`` with an agent: what ``mcph eval`` does without ``--trace``.

Every task of a suite is run in every cell of its matrix (``mcph.eval.config``). For each run mcph writes
an MCP client configuration whose one entry starts ``mcph proxy`` for the target of the cell, runs the
command of the cell's runner in an empty temporary directory with that file, and holds the trace that the
proxy recorded, and what the agent answered, against the checks. The ``codex`` preset has no flag for such a
file, so it gets the same entry as ``{mcp_command}`` and ``{mcp_args}``, the values of two ``-c`` options.

The rubrics that the tasks name are judged after all the runs are made (``mcph.eval.judging``), by the judge of the suite.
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
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mcph.config import Config
from mcph.eval.agent import Output, TextOutput, run_command
from mcph.eval.cell import Cell
from mcph.eval.checks import CheckResult, EvalCheck, Subject, require_judge
from mcph.eval.claude import ClaudeOutput, claude_command
from mcph.eval.codex import CodexOutput, codex_command, toml_value
from mcph.eval.config import GATEWAY, SuiteConfig
from mcph.eval.judge_backend import check_installed
from mcph.eval.judge_cache import CACHE_DIR
from mcph.eval.judging import Chosen, ToJudge, choose_judge, judge_runs, submit_batch_runs
from mcph.eval.json_report import BatchEntry
from mcph.eval.outcome import Repetition
from mcph.eval.packs import pack_eval_checks, pack_rubrics
from mcph.eval.record import RunRecord
from mcph.eval.replay import replay_task, resolve_trace_path
from mcph.eval.rubric import ResolvedRubric
from mcph.eval.run import TraceResult, check_subject
from mcph.eval.runner import PLACEHOLDERS, Runner
from mcph.eval.suite import EvalError, Suite, SuiteFile, Task, load_suite
from mcph.proxy.gateway import server_part_problem
from mcph.trace import SessionStart, TraceError, TraceWriter, Upstream, analyze, read_trace
from mcph.trace.storage import default_trace_path, new_session_id
from mcph.trace.text import plural

TRACE_PATIENCE = 10.0
"""Seconds that the proxy has, once the agent is gone, to end its trace."""

PROMPT_SUITE = "agent-test"
"""What the results call the suite of a prompt that is run with ``mcph agent test``: it has no suite file."""
PROMPT_TASK = "prompt"
"""And the id of its one task."""
PRESETS = ("claude", "codex")
"""The agents that ``mcph agent test`` can run: the presets, which run in a sandbox."""

PRESET_PLACEHOLDERS = ("mcp_command", "mcp_args")
"""What only the command of a preset has: the server under test as the values of ``-c`` options (``codex``)."""

_PLACEHOLDER = re.compile(r"\{(" + "|".join([*PLACEHOLDERS, *PRESET_PLACEHOLDERS]) + r")\}")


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
    return Target(name, ("proxy", "--target", name), (Upstream(transport=server.transport, name=name),), gateway=False)


def fill(argument: str, values: Mapping[str, str]) -> str:
    """``argument`` with ``{prompt}``, ``{mcp_config}``, ``{server}``, ``{task}``, ``{workdir}`` and ``{model}`` replaced
    (and ``{mcp_command}`` and ``{mcp_args}``, where ``values`` has them: a command of a user does not)."""
    return _PLACEHOLDER.sub(lambda found: values.get(found.group(1), found.group(0)), argument)


def chosen_suites(config: Config, names: Sequence[str]) -> list[SuiteConfig]:
    """The suites of ``eval.suites`` that are named, in the order they are named, or all of them.

    Raises :class:`EvalError` when ``mcph.yaml`` has none, or a name is not one of them.
    """
    if not config.eval.suites:
        raise EvalError(
            "there are no suites in mcph.yaml: add `eval:` with `suites:`, a list with a suite (its name, its path and "
            "its runners), or check a recorded trace with --trace FILE"
        )
    if not names:
        return list(config.eval.suites)
    by_name = {suite.name: suite for suite in config.eval.suites}
    if unknown := [name for name in dict.fromkeys(names) if name not in by_name]:
        raise EvalError(f"no suite named {', '.join(repr(name) for name in unknown)} in eval.suites of mcph.yaml (known: {', '.join(by_name)})")
    return [by_name[name] for name in dict.fromkeys(names)]


@dataclass(frozen=True)
class Run:
    """One run of one task of one suite, to be made in one cell."""

    cell: Cell
    suite: SuiteFile
    task: Task
    command: tuple[str, ...]
    """The command with the placeholders still in it."""
    repetition: Repetition
    """Which of the runs of the task in the cell this is."""
    rubrics: Mapping[str, ResolvedRubric] = field(default_factory=dict, hash=False)
    """The rubrics that the task names, found: by the name the task gives each."""
    custom_checks: Mapping[str, EvalCheck] = field(default_factory=dict, hash=False)
    """The custom eval checks that the task asks for, from loaded packs."""
    suite_entry: SuiteConfig | None = None



@dataclass(frozen=True)
class Plan:
    """What is to be run, in the order it is run: the runs of a suite, a cell after the other."""

    runs: tuple[Run, ...]
    targets: Mapping[str, Target]
    """The target of each name that a cell has."""
    no_judge: bool = False
    """The rubrics of the tasks are left off (``--no-judge``): they are listed as off and do not count."""
    judges: Mapping[str, Chosen] = field(default_factory=dict, hash=False)
    """The judge of each suite whose tasks name rubrics, by the name of the suite."""
    use_cache: bool = True
    """Whether the answers of the judges that were kept are used (``--no-cache`` asks again)."""
    run_id: str = field(default_factory=new_session_id, compare=False)
    """The id of this run: the traces of its runs start with it, and so does the name of its report."""
    batch_submit: bool = False
    """Submit uncached rubric judgments to provider Batch APIs and exit without waiting."""
    submitted_batches: list[BatchEntry] = field(default_factory=list, hash=False, compare=False)

    def describe(self) -> str:
        """What is about to happen, in a line, and what the runs of ``claude`` can cost at most."""
        by_suite: dict[str, list[Run]] = {}
        for run in self.runs:
            by_suite.setdefault(run.suite.name, []).append(run)
        parts = []
        for name, runs in by_suite.items():
            cells = list(dict.fromkeys(run.cell for run in runs))
            tasks = len({run.task.id for run in runs})
            fewest, most = min(run.repetition.of for run in runs), max(run.repetition.of for run in runs)
            part = f"{name}: {plural(len(cells), 'cell')} ({', '.join(cell.id for cell in cells)}) x {plural(tasks, 'task')}"
            if most > 1:  # the tasks of a suite need not be repeated alike
                part += f" x {fewest} to {most} repeats" if fewest < most else f" x {plural(most, 'repeat')}"
            parts.append(part)
        text = f"{plural(len(self.runs), 'run')}: " + "; ".join(parts)
        cap = sum(run.cell.runner_settings.max_budget_usd for run in self.runs if run.cell.runner_settings.preset == "claude")
        text += f"; the runs of claude cost at most ${cap:.2f}" if cap else ""
        return text + "".join(self._judgments())

    def _judgments(self) -> list[str]:
        """What the judges can be asked at most, for each judge: one judgment for each rubric of each run, as often as it says."""
        asked: dict[str, int] = {}
        for run in self.runs:
            if run.suite.name in self.judges:
                chosen = self.judges[run.suite.name]
                asked[chosen.name] = asked.get(chosen.name, 0) + len(run.rubrics) * chosen.judge.samples
        named = {chosen.name: chosen.judge for chosen in self.judges.values()}
        return [
            f"; then up to {plural(count, 'judgment')} by {name}"
            + (f" (at most ${count * named[name].max_budget_usd:.2f})" if named[name].preset == "claude" else "")
            for name, count in asked.items()
            if count
        ]



def plan_run(
    config: Config,
    suites: Sequence[SuiteConfig],
    *,
    runners: Sequence[str] = (),
    models: Sequence[str] = (),
    targets: Sequence[str] = (),
    repeat: int | None = None,
    task_id: str | None = None,
    no_judge: bool = False,
    judge: str | None = None,
    use_cache: bool = True,
    batch: bool = False,
    batch_submit: bool = False,
) -> Plan:
    """The runs for every task of ``suites`` (or the one named) in every cell of the matrix of each.

    ``runners``, ``models`` and ``targets`` replace the axes of the matrix of every suite, and ``repeat``
    the number of times that every task is run, whatever the task and its suite say (otherwise a task is
    run as often as it says itself, or as its suite does). The rubrics that a task names are found (those
    of a pack in the packs under ``extends``, which are read only when a task names one) and each suite
    whose tasks name rubrics gets its judge: ``judge``, the one that the command line names, else the one
    the suite names, else the default of ``eval`` (``no_judge`` leaves the rubrics off, and needs none).
    ``use_cache`` is false to ask the judges again instead of using their answers that were kept. Raises
    :class:`EvalError` when a suite file cannot be read, there is nothing to run, a task has no prompt, names a
    rubric that is not to be found or has no judge to answer it, a judge is not one of ``judges`` or cannot
    work (its program is not on this machine), a runner cannot work (its program is not on this machine, or
    it wants a model that nothing gives it), or a target cannot be had. Nothing has been started then.
    """
    servers = [server.name for server in config.servers]
    planned: list[tuple[SuiteFile, list[Cell], SuiteConfig]] = []
    for entry in suites:
        path = config.base_dir / entry.path
        cells = entry.plan_cells(servers, runners=runners, models=models, targets=targets, available_runners=config.runners_of(entry))
        planned.append((SuiteFile(entry.name, path, load_suite(path)), cells, entry))
    tasks_of = {suite.name: [task for task in suite.suite.tasks if task_id in (None, task.id)] for suite, _, _ in planned}
    names = ", ".join(tasks_of)
    has = "has" if len(planned) == 1 else "have"
    if task_id is not None and not any(tasks_of.values()):
        known = ", ".join(sorted({task.id for suite, _, _ in planned for task in suite.suite.tasks})) or "none"
        raise EvalError(f"{names} {has} no task {task_id!r} (known: {known})")
    if not any(tasks_of.values()):
        raise EvalError(f"{names} {has} no tasks to run")
    non_replay_suites = {
        suite.name: tasks
        for suite, cells, _ in planned
        if any(cell.runner_settings.preset != "replay" for cell in cells)
        for tasks in [tasks_of[suite.name]]
    }
    if without := [f"{name}:{task.id}" for name, tasks in non_replay_suites.items() for task in tasks if task.prompt is None]:
        raise EvalError(f"there is nothing to ask the agent: the task {', '.join(without)} has no `prompt`")
    packs = pack_rubrics(
        config,
        (task for tasks in tasks_of.values() for task in tasks),
        suites=[suite.suite for suite, _, _ in planned],
    )
    eval_checks = pack_eval_checks(
        config,
        (task for tasks in tasks_of.values() for task in tasks),
    )
    rubrics_of = {
        (suite.name, task.id): suite.suite.rubrics_of(task, packs) for suite, _, _ in planned for task in tasks_of[suite.name]
    }
    judges = {} if no_judge else _judges_of(config, planned, tasks_of, judge, rubrics_of=rubrics_of)
    if batch:
        # Override judge.batch = True for API judges
        judges = {
            name: Chosen(chosen.name, chosen.judge.model_copy(update={"batch": True}) if chosen.judge.preset in ("openai", "anthropic") else chosen.judge)
            for name, chosen in judges.items()
        }
    cells_to_run = [cell for suite, cells, _ in planned if tasks_of[suite.name] for cell in cells]
    commands = {cell: _command_of(cell) for cell in cells_to_run}
    needed = {name: target_of(name, config) for name in dict.fromkeys(cell.target for cell in cells_to_run if cell.runner_settings.preset != "replay")}
    runs = []
    for suite, cells, entry in planned:
        for cell in cells:
            for task in tasks_of[suite.name]:
                times = repeat or task.repeat or entry.repeat
                required = entry.pass_rate if task.pass_rate is None else task.pass_rate
                runs += [
                    Run(
                        cell,
                        suite,
                        task,
                        commands[cell],
                        Repetition(index, times, required),
                        rubrics_of[(suite.name, task.id)],
                        custom_checks=eval_checks,
                        suite_entry=entry,
                    )
                    for index in range(1, times + 1)
                ]
    return Plan(tuple(runs), needed, no_judge, judges, use_cache, batch_submit=batch_submit)



def _judges_of(
    config: Config,
    planned: Sequence[tuple[SuiteFile, list[Cell], SuiteConfig]],
    tasks_of: Mapping[str, list[Task]],
    option: str | None,
    rubrics_of: Mapping[tuple[str, str], Mapping[str, ResolvedRubric]] | None = None,
) -> dict[str, Chosen]:
    """The judge of each suite that has a task that names a rubric, found and checked to be there to run.

    Raises :class:`EvalError` when one of those suites has none, or the one that ``option`` (``--judge``) names is not one of
    ``judges``."""
    if option is not None:
        choose_judge(config, option)  # a name that is not one is an error, even when no task needs a judge
    chosen: dict[str, Chosen] = {}
    without: list[tuple[str, Task]] = []
    for suite, _, entry in planned:
        needing = [
            task
            for task in tasks_of[suite.name]
            if (rubrics_of is not None and bool(rubrics_of.get((suite.name, task.id))))
            or (rubrics_of is None and bool(task.rubrics))
        ]
        if not needing:
            continue
        if (found := choose_judge(config, option, entry)) is None:
            without += [(suite.name, task) for task in needing]
        else:
            chosen[suite.name] = found
    require_judge(without, config.judges())
    for found in {one.name: one for one in chosen.values()}.values():
        check_installed(found.name, found.judge)
    return chosen



def plan_prompt(
    config: Config,
    prompt: str,
    *,
    agent: str | None = None,
    runner: str | None = None,
    model: str | None = None,
    target: str | None = None,
    timeout: float | None = None,
    max_turns: int | None = None,
    max_budget_usd: float | None = None,
) -> Plan:
    """The one run of ``prompt`` by the agent or preset against ``target``: ``mcph eval`` for a task that is no part of a suite.

    ``target`` is a server of ``config``, or the gateway; without it the only server, or the gateway when there are
    several. ``timeout``, ``max_turns`` and ``max_budget_usd`` replace what the agent has by default. Raises
    :class:`EvalError` when there is nothing to ask, the agent is unknown, a limit does not fit it, the target
    is unknown, or the agent cannot work (see :func:`plan_run`). Nothing has been started then.
    """
    if not prompt.strip():
        raise EvalError("there is nothing to ask the agent: the prompt is empty")
    agent_name = agent or runner or "claude"
    limits = {"max_turns": max_turns, "max_budget_usd": max_budget_usd}
    given = {"timeout": timeout, **limits}
    for name, value in given.items():
        if value is not None and value <= 0:
            raise EvalError(f"--{name.replace('_', '-')} must be above 0")

    if agent_name in config.agents:
        base_agent = config.agents[agent_name]
        if base_agent.preset == "replay":
            raise EvalError("preset: replay cannot be used with agent test (agent test executes interactive agent sessions; use replay in eval suites or with mcph eval run --trace)")
        try:
            settings = base_agent.as_runner()
        except ValueError as exc:
            raise EvalError(f"agent {agent_name!r} cannot be used as a runner: {exc}") from None
        if timeout is not None:
            settings = settings.model_copy(update={"timeout": timeout})
        if max_turns is not None:
            if settings.preset != "claude":
                raise EvalError(f"--max-turns: only for the runner claude (agent {agent_name!r} is {settings.preset or 'a command'})")
            settings = settings.model_copy(update={"max_turns": max_turns})
        if max_budget_usd is not None:
            if settings.preset != "claude":
                raise EvalError(f"--max-budget-usd: only for the runner claude (agent {agent_name!r} is {settings.preset or 'a command'})")
            settings = settings.model_copy(update={"max_budget_usd": max_budget_usd})
    elif agent_name == "replay":
        raise EvalError("preset: replay cannot be used with agent test (agent test executes interactive agent sessions; use replay in eval suites or with mcph eval run --trace)")
    elif agent_name in PRESETS:
        if agent_name == "codex" and (refused := [name for name, value in limits.items() if value is not None]):
            flags = ", ".join("--" + name.replace("_", "-") for name in refused)
            raise EvalError(f"{flags}: only for the runner claude; `codex exec` has no limit of turns or cost (--timeout is the limit of a run)")
        settings = Runner.model_validate({"preset": agent_name, **{name: value for name, value in given.items() if value is not None}})
    else:
        if config.agents:
            known = ", ".join(config.agents) + f", and presets {', '.join(PRESETS)}"
            raise EvalError(f"{agent_name!r} is not an agent of mcph.yaml (known: {known})")
        raise EvalError(f"{agent_name!r} is not an agent of mcph agent test (it runs {' or '.join(PRESETS)})")

    entry = SuiteConfig(name=PROMPT_SUITE, path="-", runners={agent_name: settings}, runner=agent_name)
    servers = [server.name for server in config.servers]
    (cell,) = entry.plan_cells(servers, models=[model] if model else [], targets=[target] if target else [])
    task = Task(id=PROMPT_TASK, prompt=prompt)
    run = Run(cell, SuiteFile(PROMPT_SUITE, Path(entry.path), Suite(tasks=[task])), task, _command_of(cell), Repetition(1, 1, 1.0))
    return Plan((run,), {cell.target: target_of(cell.target, config)})


def _command_of(cell: Cell) -> tuple[str, ...]:
    settings = cell.runner_settings
    if settings.preset == "replay":
        return ("replay",)
    if settings.preset == "claude":
        command = claude_command(settings, cell.model)
    elif settings.preset == "codex":
        command = codex_command(settings, cell.model)
    else:
        command = list(settings.command or [])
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


async def _run_all(
    config: Config,
    plan: Plan,
    progress: Callable[[str], None],
) -> list[TraceResult]:
    run_id = plan.run_id
    held = []
    for number, run in enumerate(plan.runs, start=1):
        repeats = run.repetition.of
        label = f"[{number}/{len(plan.runs)}] {_label(run)}"
        if run.cell.runner_settings.preset == "replay":
            progress(f"{label}: replaying trace")
            trace_path = resolve_trace_path(
                run.task,
                run.cell.runner_settings,
                run.suite_entry,
                config.base_dir,
                repetition=run.repetition.index,
            )
            subject, shown_path = replay_task(run.task, trace_path)
            record = subject.run
            assert record is not None
            progress(f"{label}: done in {record.duration_ms / 1000:.1f} s")
            held.append(_Held(run, _shown(trace_path), subject))
        else:
            progress(f"{label}: running {Path(run.command[0]).name}")
            name = f"{run_id}-{run.suite.name}-{run.cell.slug}-{run.task.id}" + (f"-r{run.repetition.index}" if repeats > 1 else "")
            made = await _run_task(config, run, plan.targets[run.cell.target], default_trace_path(config.base_dir, name))
            record = made.subject.run
            assert record is not None
            progress(f"{label}: done in {record.duration_ms / 1000:.1f} s" + (f" ({record.problem})" if record.problem else ""))
            held.append(made)
    if plan.batch_submit:
        scored, batches = await _submit_batches(config, plan, held, progress)
        plan.submitted_batches.extend(batches)
    else:
        scored = await _judge(config, plan, held, progress)
    return [_checked(made, plan.no_judge, answers) for made, answers in zip(held, scored, strict=True)]


def _checked(made: _Held, no_judge: bool, scored: Mapping[str, CheckResult]) -> TraceResult:
    """What the checks make of a run that was made, with the checks of its rubrics that the judge made (``scored``)."""
    run = made.run
    return check_subject(
        made.path,
        made.subject,
        run.suite.suite.settings_for(run.task),
        run.task,
        suite=run.suite.name,
        cell=run.cell,
        repetition=run.repetition,
        no_judge=no_judge,
        rubrics=run.rubrics,
        scored=scored,
        custom_checks=run.custom_checks,
    )



def _label(run: Run) -> str:
    """Which run it is: its cell, suite and task, and which of the repeats of the task."""
    label = f"{run.cell.id} {run.suite.name} {run.task.id}"
    return label + (f" ({run.repetition.index} of {run.repetition.of})" if run.repetition.of > 1 else "")


async def _judge(config: Config, plan: Plan, held: Sequence[_Held], progress: Callable[[str], None]) -> list[dict[str, CheckResult]]:
    """The check of each rubric of each run, by the name the task gives it: judged now that every run has been made."""
    scored: list[dict[str, CheckResult]] = [{} for _ in held]
    asked = [
        (index, ToJudge(made.subject, made.run.task, made.run.rubrics, plan.judges[made.run.suite.name], _label(made.run)))
        for index, made in enumerate(held)
        if made.run.rubrics and not plan.no_judge
    ]
    if asked:
        answers = await judge_runs([item for _, item in asked], config.base_dir / CACHE_DIR, use_cache=plan.use_cache, progress=progress)
        for (index, _), checks in zip(asked, answers, strict=True):
            scored[index] = checks
    return scored


async def _submit_batches(
    config: Config, plan: Plan, held: Sequence[_Held], progress: Callable[[str], None]
) -> tuple[list[dict[str, CheckResult]], list[BatchEntry]]:
    """Submit uncached rubric judgments as provider batches and return partial check results and batch entries."""
    scored: list[dict[str, CheckResult]] = [{} for _ in held]
    asked = [
        (index, ToJudge(made.subject, made.run.task, made.run.rubrics, plan.judges[made.run.suite.name], _label(made.run)))
        for index, made in enumerate(held)
        if made.run.rubrics and not plan.no_judge
    ]
    batches: list[BatchEntry] = []
    if asked:
        answers, batches = await submit_batch_runs(
            [item for _, item in asked], config.base_dir / CACHE_DIR, use_cache=plan.use_cache, progress=progress
        )
        for (index, _), checks in zip(asked, answers, strict=True):
            scored[index] = checks
    return scored, batches


@dataclass(frozen=True)
class _Held:
    """A run that was made: what the checks, and the judge, are to look at."""

    run: Run
    path: str
    """The trace of the session, as the results name it."""
    subject: Subject


async def _run_task(config: Config, run: Run, target: Target, trace: Path) -> _Held:
    task, runner = run.task, run.cell.runner_settings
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
        output: Output
        if runner.preset == "claude":
            output = ClaudeOutput(target.entry)
        elif runner.preset == "codex":
            output = CodexOutput(target.entry)
            entry = _server_entry(target, config, trace)
            values |= {"mcp_command": toml_value(entry["command"]), "mcp_args": toml_value(entry["args"])}
        else:
            output = TextOutput()
        finished = await run_command(
            [fill(argument, values) for argument in run.command],
            cwd=workdir,
            env=os.environ,
            timeout=runner.timeout,
            output=output,
            stdin_text=task.prompt if runner.preset else None,  # a preset reads its prompt on the standard input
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
    return _Held(run, _shown(trace), Subject(analysis, answer=finished.answer, run=record))


def _server_entry(target: Target, config: Config, trace: Path) -> dict[str, Any]:
    """How the agent starts the server: the proxy, which records the session."""
    arguments = ["-m", "mcph"]
    if config.path is not None:
        arguments += ["-c", str(config.path)]
    arguments += [*target.proxy_args, "--trace-out", str(trace)]
    return {"command": sys.executable, "args": arguments}


def _write_mcp_config(path: Path, target: Target, config: Config, trace: Path) -> None:
    """The file that tells the agent how to start the server (the MCP client configuration most agents take)."""
    path.write_text(json.dumps({"mcpServers": {target.entry: _server_entry(target, config, trace)}}, indent=2), encoding="utf-8")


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
