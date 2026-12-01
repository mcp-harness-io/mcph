"""Holding recorded traces against a suite: what ``mcph eval --trace`` does."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from mcph.eval.checks import CheckResult, Subject, Verdict, run_checks
from mcph.eval.suite import CheckSettings, EvalError, Suite, Task
from mcph.trace import TraceError, analyze, read_trace


@dataclass(frozen=True)
class TraceResult:
    """What the checks made of one trace."""

    path: str
    session_id: str
    task: str | None
    """The id of the task whose expectations the trace was held against, if there was one."""
    checks: tuple[CheckResult, ...]

    def count(self, verdict: Verdict) -> int:
        return sum(1 for check in self.checks if check.verdict is verdict)

    @property
    def failed(self) -> bool:
        return self.count(Verdict.FAIL) > 0


def check_traces(paths: Iterable[Path], suite: Suite | None = None, task_id: str | None = None) -> list[TraceResult]:
    """Hold each trace against the checks of ``suite`` (the defaults without one) and its task.

    The task is the one named, or the only one the suite has. Raises :class:`EvalError` if a trace
    cannot be read, or the task cannot be chosen; nothing is checked then.
    """
    suite = suite or Suite()
    task = suite.task_named(task_id)
    settings = suite.settings_for(task)
    subjects = [(path, _read(path)) for path in paths]  # every trace is read first: a bad one stops it all
    return [_check(path, subject, settings, task) for path, subject in subjects]


def _read(path: Path) -> Subject:
    try:
        analysis = analyze(read_trace(path))
    except TraceError as exc:
        message = str(exc)
        raise EvalError(message if str(path) in message else f"{path}: {message}") from exc
    return Subject(analysis)


def _check(path: Path, subject: Subject, settings: CheckSettings, task: Task | None) -> TraceResult:
    return TraceResult(
        path=str(path),
        session_id=subject.analysis.session_id,
        task=task.id if task is not None else None,
        checks=tuple(run_checks(subject, settings, task)),
    )
