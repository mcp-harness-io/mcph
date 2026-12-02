"""What the runs of a task in a cell come to: how many passed, the pass rate, and pass^k.

An agent does not do the same thing every time, so a task may be run ``repeat`` times (the task says how
often, or else its suite). The runs of one task in one cell are an *outcome*. It passes when its pass rate,
the share of the runs that passed (all their checks), reaches what the task asks for (its ``pass_rate``, or
that of its suite, by default every run).
Pass^k says that all k runs passed, k being the number of repeats: that the agent does the task reliably,
not only sometimes.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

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
        )
        for (suite, task, cell), group in groups.items()
    ]


def run_failed(results: Sequence[TraceResult]) -> bool:
    """Whether the results fail the run: a task that does not pass in a cell, or a recorded trace with a failed check."""
    return any(not outcome.passed for outcome in outcomes(results)) or any(
        result.failed for result in results if result.repetition is None
    )
