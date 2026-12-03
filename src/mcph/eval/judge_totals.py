"""What the judges did for a set of results, added up: for the line of text, and for the summary of the report."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from mcph.eval.checks import CheckResult
from mcph.eval.run import TraceResult


@dataclass(frozen=True)
class JudgeTotal:
    """What one judge did: how many rubrics it judged, and what that took."""

    name: str
    rubrics: int
    """How many rubrics of the results were judged by it, or were to be and it failed."""
    cached: int
    """How many of them were not asked: the answer was known."""
    failed: int
    """How many it gave no answer for (it failed, or the run was too large to give it)."""
    tokens_out: int | None
    """What it reported to have written, over what was asked now; ``None`` when it reported none."""
    cost_usd: float | None
    """What it reported to have cost, over what was asked now; ``None`` when it reported none."""


def judge_totals(results: Sequence[TraceResult]) -> list[JudgeTotal]:
    """The total of each judge that was asked about a rubric of the results, in the order they first come."""
    by_name: dict[str, list[CheckResult]] = {}
    for result in results:
        for check in result.checks:
            if check.judge is not None:
                by_name.setdefault(check.judge.name, []).append(check)
    totals = []
    for name, checks in by_name.items():
        records = [check.judge for check in checks if check.judge is not None]
        tokens = [record.tokens_out for record in records if record.tokens_out is not None]
        costs = [record.cost_usd for record in records if record.cost_usd is not None]
        totals.append(
            JudgeTotal(
                name=name,
                rubrics=len(records),
                cached=sum(1 for record in records if record.cached and record.samples),
                failed=sum(1 for record in records if not record.samples),
                tokens_out=sum(tokens) if tokens else None,
                cost_usd=round(sum(costs), 6) if costs else None,
            )
        )
    return totals
