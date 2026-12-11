"""Holding recorded traces against a suite: what ``mcph eval --trace`` does."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from mcph.eval.cell import Cell
from mcph.eval.checks import CheckResult, EvalCheck, Subject, Verdict, require_judge, run_checks
from mcph.eval.judge_cache import CACHE_DIR
from mcph.eval.judging import Chosen, ToJudge, judge_runs
from mcph.eval.outcome import Repetition
from mcph.eval.record import RunRecord
from mcph.eval.replay import expand_trace_paths
from mcph.eval.rubric import ResolvedRubric
from mcph.eval.score import fail_if_skipped
from mcph.eval.suite import CheckSettings, EvalError, Suite, Task
from mcph.trace import TraceError, analyze, read_trace


@dataclass(frozen=True)
class TraceResult:
    """What the checks made of one trace."""

    path: str
    session_id: str
    started: datetime
    """When the session of the trace started."""
    duration_ms: float
    """How long the session lasted."""
    task: str | None
    """The id of the task whose expectations the trace was held against, if there was one."""
    settings: CheckSettings
    """What the session checks ran with: the settings of the suite, and what the task put on top."""
    checks: tuple[CheckResult, ...]
    run: RunRecord | None = None
    """How the agent was run, when mcph ran it; ``None`` for a recorded trace."""
    suite: str | None = None
    """The suite whose checks (and task) the trace was held against, as the results name it."""
    cell: Cell | None = None
    """The runner, model and target of the run, when mcph ran the agent."""
    repetition: Repetition | None = None
    """Which of the runs of its task in its cell this is, when mcph ran the agent."""

    def count(self, verdict: Verdict) -> int:
        return sum(1 for check in self.checks if check.verdict is verdict)

    @property
    def failed(self) -> bool:
        return self.count(Verdict.FAIL) > 0


def fail_unscored(results: Sequence[TraceResult]) -> list[TraceResult]:
    """The results with every rubric that was skipped made a failure: ``mcph eval --require-scores``.

    A rubric is skipped when its judge failed, when nothing that counts could be answered, or when a required criterion could
    not be decided. By default that does not fail the run, so that a judge that is down does not look like a regression."""
    return [replace(result, checks=tuple(fail_if_skipped(check) for check in result.checks)) for result in results]


def check_traces(
    paths: Iterable[Path],
    suite: Suite | None = None,
    task_id: str | None = None,
    *,
    suite_name: str | None = None,
    no_judge: bool = False,
    pack_rubrics: Mapping[str, ResolvedRubric] | None = None,
    custom_checks: Mapping[str, EvalCheck] | None = None,
    judge: Chosen | None = None,
    cache_dir: Path | None = None,
    use_cache: bool = True,
    progress: Callable[[str], None] = lambda message: None,
) -> list[TraceResult]:
    """Hold each trace against the checks of ``suite`` (the defaults without one) and its task.

    The task is the one named, or the only one the suite has. When the suite has several tasks and no
    ``task_id`` is given, trace files are matched to tasks by filename/prefix. ``suite_name`` is what the
    results call the suite. The rubrics that the tasks name are found (those of a pack in ``pack_rubrics``,
    by id: ``mcph.eval.packs``) and judged by ``judge``, which keeps its answers in ``cache_dir`` (and asks
    again, instead of looking there, unless ``use_cache``); ``no_judge`` leaves them off. A recorded trace
    has no answer of the agent, and no prompt unless the task has one: the criteria that need them are not
    asked. Raises :class:`EvalError` if a trace cannot be read, the task cannot be chosen, a rubric of a pack
    is not in ``pack_rubrics``, or a task names rubrics and there is no judge for them (nor ``no_judge``);
    nothing is checked then.
    """
    suite = suite or Suite()
    all_paths = expand_trace_paths(list(paths))

    if task_id is not None or len(suite.tasks) <= 1:
        task = suite.task_named(task_id)
        rubrics = suite.rubrics_of(task, pack_rubrics)
        judged = task is not None and bool(task.rubrics) and not no_judge
        if judged and judge is None:
            require_judge([(suite_name, task)])
        settings = suite.settings_for(task)
        subjects = [(path, _read(path)) for path in all_paths]
        scored: list[dict[str, CheckResult]] = [{} for _ in subjects]
        if judged:
            assert task is not None and judge is not None
            items = [ToJudge(subject, task, rubrics, judge, label=str(path)) for path, subject in subjects]
            scored = asyncio.run(judge_runs(items, cache_dir or Path.cwd() / CACHE_DIR, use_cache=use_cache, progress=progress))
        return [
            check_subject(
                str(path),
                subject,
                settings,
                task,
                suite=suite_name,
                no_judge=no_judge,
                rubrics=rubrics,
                scored=answers,
                custom_checks=custom_checks,
            )
            for (path, subject), answers in zip(subjects, scored, strict=True)
        ]

    # Multiple tasks in suite and no explicit task_id: match by filename
    task_per_path = []
    for path in all_paths:
        matched = next(
            (
                t
                for t in suite.tasks
                if path.stem == t.id
                or path.stem.startswith(f"{t.id}-")
                or path.stem.startswith(f"{t.id}_")
                or path.stem.startswith(f"{t.id}.")
            ),
            None,
        )
        if matched is None:
            suite.task_named(None)
        task_per_path.append(matched)

    rubrics_cache: dict[str, Mapping[str, ResolvedRubric]] = {}
    tasks_with_rubrics = [t for t in task_per_path if t is not None and bool(t.rubrics) and not no_judge]
    for t in tasks_with_rubrics:
        if t.id not in rubrics_cache:
            rubrics_cache[t.id] = suite.rubrics_of(t, pack_rubrics)
    if tasks_with_rubrics and judge is None:
        require_judge([(suite_name, t) for t in tasks_with_rubrics])

    subjects_multi = [(path, _read(path), task) for path, task in zip(all_paths, task_per_path, strict=True)]
    items_to_judge: list[tuple[int, ToJudge]] = []
    for idx, (path, subject, task) in enumerate(subjects_multi):
        if task is not None and task.rubrics and not no_judge:
            r = rubrics_cache[task.id]
            assert judge is not None
            items_to_judge.append((idx, ToJudge(subject, task, r, judge, label=str(path))))

    scored_multi: list[dict[str, CheckResult]] = [{} for _ in subjects_multi]
    if items_to_judge:
        judged_answers = asyncio.run(
            judge_runs([item for _, item in items_to_judge], cache_dir or Path.cwd() / CACHE_DIR, use_cache=use_cache, progress=progress)
        )
        for (idx, _), answers in zip(items_to_judge, judged_answers, strict=True):
            scored_multi[idx] = answers

    return [
        check_subject(
            str(path),
            subject,
            suite.settings_for(task),
            task,
            suite=suite_name,
            no_judge=no_judge,
            rubrics=rubrics_cache.get(task.id, suite.rubrics_of(task, pack_rubrics)) if task else None,
            scored=answers,
            custom_checks=custom_checks,
        )
        for (path, subject, task), answers in zip(subjects_multi, scored_multi, strict=True)
    ]


def _read(path: Path) -> Subject:
    try:
        analysis = analyze(read_trace(path))
    except TraceError as exc:
        message = str(exc)
        raise EvalError(message if str(path) in message else f"{path}: {message}") from exc
    return Subject(analysis)


def check_subject(
    path: str,
    subject: Subject,
    settings: CheckSettings,
    task: Task | None,
    *,
    suite: str | None = None,
    cell: Cell | None = None,
    repetition: Repetition | None = None,
    no_judge: bool = False,
    rubrics: Mapping[str, ResolvedRubric] | None = None,
    scored: Mapping[str, CheckResult] | None = None,
    custom_checks: Mapping[str, EvalCheck] | None = None,
) -> TraceResult:
    """Hold what one trace says (and the run that made it, if there was one) against the checks.

    ``rubrics`` has the rubrics that the task names, found (``Suite.rubrics_of``), and ``scored`` the result of each, by the
    name the task gives it, from the judge (``mcph.eval.judging``)."""
    analysis = subject.analysis
    return TraceResult(
        path=path,
        session_id=analysis.session_id,
        started=analysis.started,
        duration_ms=analysis.duration_ms,
        task=task.id if task is not None else None,
        settings=settings,
        checks=tuple(
            run_checks(
                subject,
                settings,
                task,
                no_judge=no_judge,
                rubrics=rubrics,
                scored=scored,
                custom_checks=custom_checks,
            )
        ),
        run=subject.run,
        suite=suite,
        cell=cell,
        repetition=repetition,
    )

