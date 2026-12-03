"""What the runs of a task in a cell come to: how many passed, the pass rate, and pass^k.

An agent does not do the same thing every time, so a task may be run ``repeat`` times (the task says how
often, or else its suite). The runs of one task in one cell are an *outcome*. It passes when its pass rate,
the share of the runs that passed (all their checks), reaches what the task asks for (its ``pass_rate``, or
that of its suite, by default every run).
Pass^k says that all k runs passed, k being the number of repeats: that the agent does the task reliably,
not only sometimes.

A task that names rubrics gets a score from each of them in every run. The outcome has, for each rubric, the
**mean score** of the runs that were scored, and how many were: a run whose judge failed, or in which nothing
could be scored, has none, and is no part of the mean.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from mcph.eval.checks import CheckResult, Verdict, rubric_name

if TYPE_CHECKING:
    from mcph.eval.run import TraceResult

TOLERANCE = 1e-9
"""A pass rate of 0.8 is reached by 4 of 5 runs whatever the floating point makes of 4 / 5."""


@dataclass(frozen=True)
class Repetition:
    """Which of the runs of a task in a cell a result is, and what is asked of the task."""

    index: int
    """The number of the run, from 1."""
    of: int
    """How many times the task is run in the cell."""
    required: float
    """The pass rate that the task asks for, or its suite: the share of the runs that has to pass."""


@dataclass(frozen=True)
class RubricScore:
    """What one rubric came to over the runs of a task in a cell: the mean of the scores of the runs that have one."""

    rubric: str
    """The name that the task gives the rubric (``order-handling``, or ``core.mcp_session`` for one of a pack): its check is ``rubric.<name>``."""
    scored: int
    """How many of the runs have a score for it."""
    mean: float | None
    """The mean of their scores, 0 to 1; ``None`` when no run was scored."""


@dataclass(frozen=True)
class Outcome:
    """The runs of one task of a suite in one cell of it."""

    suite: str
    task: str
    cell: str
    """The id of the cell (within its suite)."""
    runs: int
    runs_passed: int
    """The runs that none of the checks failed."""
    required: float
    scores: tuple[RubricScore, ...] = ()
    """For each rubric that the task names, in the order the runs have them: its mean score. A rubric that every run left off
    (``--no-judge``) is not here."""

    @property
    def pass_rate(self) -> float:
        return self.runs_passed / self.runs

    @property
    def pass_k(self) -> bool:
        """Every one of the runs passed."""
        return self.runs_passed == self.runs

    @property
    def passed(self) -> bool:
        return self.pass_rate >= self.required - TOLERANCE


def outcomes(results: Sequence[TraceResult]) -> list[Outcome]:
    """The outcome of every task in every cell that was run, in the order they first came.

    A recorded trace, which mcph did not run, has none.
    """
    groups: dict[tuple[str, str, str], list[TraceResult]] = {}
    for result in results:
        if result.cell is not None and result.repetition is not None and result.task is not None:
            groups.setdefault((result.cell.suite, result.task, result.cell.id), []).append(result)
    return [
        Outcome(
            suite,
            task,
            cell,
            runs=len(group),
            runs_passed=sum(1 for result in group if not result.failed),
            required=group[0].repetition.required,  # type: ignore[union-attr]
            scores=_scores(group),
        )
        for (suite, task, cell), group in groups.items()
    ]


def _scores(group: Sequence[TraceResult]) -> tuple[RubricScore, ...]:
    """The mean score of each rubric that the runs of a task in a cell have a check for, over the runs that were scored."""
    found: dict[str, list[CheckResult]] = {}
    for result in group:
        for check in result.checks:
            if (name := rubric_name(check.id)) is not None:
                found.setdefault(name, []).append(check)
    scores = []
    for name, checks in found.items():
        if all(check.verdict is Verdict.OFF for check in checks):
            continue
        values = [check.score for check in checks if check.score is not None]
        scores.append(RubricScore(name, len(values), math.fsum(values) / len(values) if values else None))
    return tuple(scores)


def run_failed(results: Sequence[TraceResult]) -> bool:
    """Whether the results fail the run: a task that does not pass in a cell, or a recorded trace with a failed check."""
    return any(not outcome.passed for outcome in outcomes(results)) or any(
        result.failed for result in results if result.repetition is None
    )
