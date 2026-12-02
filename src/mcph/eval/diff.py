"""Comparing two run reports: which tasks passed in a cell before, and do not pass now.

``mcph report diff BASE HEAD`` matches the *outcomes* of two reports (the runs of a task in a cell) by suite, task
and cell. A **regression** is a task that passed in a cell in the base and does not pass in the head. A task
passes when its pass rate reaches what is asked of it (its ``pass_rate``, or that of its suite), so what a
suite accepts is not a regression: ``5/5`` to ``4/5`` where ``0.8`` is asked is a change, not a failure. The
other way round it is an *improvement*; a change of the pass rate that leaves whether the task passes as it
was is *moved*; the rest is the same.

For a regression the check that failed is what explains it, so the checks that failed in the runs of the
head are listed, with how often they failed in the base.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import NamedTuple

from mcph.eval.checks import Verdict
from mcph.eval.json_report import OutcomeEntry, RunReport
from mcph.eval.suite import EvalError


class Where(NamedTuple):
    """What an outcome is told by: the suite, the task, and the id of the cell (within the suite)."""

    suite: str
    task: str
    cell: str


class Change(StrEnum):
    """What became of a task in a cell between the two reports."""

    REGRESSION = "regression"
    """It passed in the base, and does not pass in the head."""
    IMPROVEMENT = "improvement"
    """It did not pass in the base, and passes in the head."""
    MOVED = "moved"
    """The pass rate is not the same, and whether the task passes is."""
    SAME = "same"


@dataclass(frozen=True)
class CheckChange:
    """A check that failed in the runs of a task in a cell in the head: how often, and how often in the base."""

    check: str
    failed_now: int
    """In how many of the runs of the head it failed."""
    failed_before: int
    """In how many of the runs of the base it failed."""
    problem: str | None
    """The first problem it found, in the first run of the head that it failed in."""


@dataclass(frozen=True)
class OutcomeDiff:
    """One task in one cell, in both reports."""

    where: Where
    base: OutcomeEntry
    head: OutcomeEntry
    change: Change
    checks: tuple[CheckChange, ...] = ()
    """For a regression: the checks that failed in the runs of the head, in the order that they first failed."""


@dataclass(frozen=True)
class Diff:
    """The comparison of two reports."""

    base: RunReport
    head: RunReport
    base_name: str
    """What the base is called in what is written: its path."""
    head_name: str
    compared: tuple[OutcomeDiff, ...]
    """Every task in a cell that both reports have, in the order of the base."""
    only_base: tuple[Where, ...]
    """The tasks in a cell that only the base has (a task that was taken out, or not run)."""
    only_head: tuple[Where, ...]

    def of(self, change: Change) -> tuple[OutcomeDiff, ...]:
        return tuple(outcome for outcome in self.compared if outcome.change is change)

    @property
    def regressions(self) -> tuple[OutcomeDiff, ...]:
        return self.of(Change.REGRESSION)


def diff_reports(
    base: RunReport,
    head: RunReport,
    *,
    base_name: str = "BASE",
    head_name: str = "HEAD",
    cells: Sequence[str] = (),
) -> Diff:
    """Compare the outcomes of two reports; ``cells`` limits the comparison to the cells with those ids.

    Raises :class:`EvalError` when a report has no run that mcph made (a report of recorded traces), when a
    cell is in neither report, or when the two have no task in a cell in common: a comparison that compares
    nothing must not be taken for one that found nothing wrong.
    """
    for name, report in ((base_name, base), (head_name, head)):
        if not report.outcomes:
            raise EvalError(f"{name} has no runs that mcph eval made, so there is nothing to compare (a report of recorded traces has none)")
    before = {Where(o.suite, o.task, o.cell): o for o in base.outcomes or []}
    now = {Where(o.suite, o.task, o.cell): o for o in head.outcomes or []}
    if cells:
        known = sorted({where.cell for where in (*before, *now)})
        if unknown := [cell for cell in dict.fromkeys(cells) if cell not in known]:
            raise EvalError(f"no cell {', '.join(repr(cell) for cell in unknown)} in either report (known: {', '.join(known)})")
        before = {where: outcome for where, outcome in before.items() if where.cell in cells}
        now = {where: outcome for where, outcome in now.items() if where.cell in cells}
    both = [where for where in before if where in now]
    if not both:
        raise EvalError(
            "the two reports have no task in a cell in common"
            + (" among the cells chosen" if cells else "")
            + " (a task is told by its suite, its id and its cell)"
        )
    compared = tuple(_outcome_diff(where, before[where], now[where], base, head) for where in both)
    return Diff(
        base=base,
        head=head,
        base_name=base_name,
        head_name=head_name,
        compared=compared,
        only_base=tuple(where for where in before if where not in now),
        only_head=tuple(where for where in now if where not in before),
    )


def _outcome_diff(where: Where, before: OutcomeEntry, now: OutcomeEntry, base: RunReport, head: RunReport) -> OutcomeDiff:
    change = _change(before, now)
    checks = _check_changes(where, base, head) if change is Change.REGRESSION else ()
    return OutcomeDiff(where, before, now, change, checks)


def _change(before: OutcomeEntry, now: OutcomeEntry) -> Change:
    if before.passed and not now.passed:
        return Change.REGRESSION
    if now.passed and not before.passed:
        return Change.IMPROVEMENT
    # the same share, without the floating point: 5/5 and 2/2 are the same
    if before.runs_passed * now.runs == now.runs_passed * before.runs:
        return Change.SAME
    return Change.MOVED


def _failures(report: RunReport, where: Where) -> dict[str, tuple[int, str | None]]:
    """For each check that failed in the runs of a task in a cell: in how many runs, and its first problem."""
    found: dict[str, tuple[int, str | None]] = {}
    for result in report.results:
        if (result.suite, result.task, result.cell) != where:
            continue
        for check in result.checks:
            if check.verdict is Verdict.FAIL:
                count, problem = found.get(check.id, (0, None))
                found[check.id] = (count + 1, problem or (check.problems[0] if check.problems else None))
    return found


def _check_changes(where: Where, base: RunReport, head: RunReport) -> tuple[CheckChange, ...]:
    before = _failures(base, where)
    return tuple(
        CheckChange(check, count, before.get(check, (0, None))[0], problem)
        for check, (count, problem) in _failures(head, where).items()
    )
