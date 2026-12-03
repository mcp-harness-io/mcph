"""Comparing two run reports: which tasks passed in a cell before, and do not pass now.

``mcph report diff BASE HEAD`` matches the *outcomes* of two reports (the runs of a task in a cell) by suite, task
and cell. A **regression** is a task that passed in a cell in the base and does not pass in the head. A task
passes when its pass rate reaches what is asked of it (its ``pass_rate``, or that of its suite), so what a
suite accepts is not a regression: ``5/5`` to ``4/5`` where ``0.8`` is asked is a change, not a failure. The
other way round it is an *improvement*; a change of the pass rate that leaves whether the task passes as it
was is *moved*; the rest is the same.

For a regression the check that failed is what explains it, so the checks that failed in the runs of the
head are listed, with how often they failed in the base; for a rubric, the criteria that were not met.

A task that names rubrics has a **mean score** for each in each cell, over the runs that were scored. The
comparison lists the means that are not the same, and says when the two reports cannot be compared by score: the
rubric was judged by another judge, or with another version of the prompt, or it changed. Pass and fail are still
compared then. With ``score_drop`` a fall of a mean by that much or more is a *score drop*, which counts as a
regression; with ``require_scores`` the rubrics of the head that were skipped (no score) are listed.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import NamedTuple

from mcph.eval.checks import CriterionVerdict, Verdict, rubric_name
from mcph.eval.json_report import CheckEntry, OutcomeEntry, RunReport, ScoreEntry
from mcph.eval.outcome import TOLERANCE
from mcph.eval.suite import EvalError


class Where(NamedTuple):
    """What an outcome is told by: the suite, the task, and the id of the cell (within the suite)."""

    suite: str
    task: str
    cell: str


class RubricWhere(NamedTuple):
    """What a score is told by: the suite, the task, the id of the cell (within the suite) and the name of the rubric."""

    suite: str
    task: str
    cell: str
    rubric: str

    @property
    def where(self) -> Where:
        return Where(self.suite, self.task, self.cell)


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
class CriterionChange:
    """A criterion of a rubric that was not met in the runs of a task in a cell in the head: how often, and how often in the base."""

    criterion: str
    unmet_now: int
    """In how many of the runs of the head it was not met."""
    unmet_before: int
    """In how many of the runs of the base it was not met."""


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
    criteria: tuple[CriterionChange, ...] = ()
    """For a rubric: the criteria that were not met in some run of the head, in the order of the rubric."""


@dataclass(frozen=True)
class OutcomeDiff:
    """One task in one cell, in both reports."""

    where: Where
    base: OutcomeEntry
    head: OutcomeEntry
    change: Change
    checks: tuple[CheckChange, ...] = ()
    """For a regression: the checks that failed in the runs of the head, in the order that they first failed."""


SHOWN_AT = 0.005
"""A mean score is written with two decimals: a change smaller than half of the last one is not a change that shows."""


@dataclass(frozen=True)
class ScoreChange:
    """The mean score of one rubric of one task in one cell, in both reports."""

    at: RubricWhere
    base: ScoreEntry
    head: ScoreEntry
    base_runs: int
    """How many times the task was run in the cell in the base: ``base.scored`` of them were scored."""
    head_runs: int
    differences: tuple[str, ...] = ()
    """What makes the two scores not comparable: the judge, the version of its prompt, the rubric. Empty when they are."""
    drop: bool = False
    """The mean fell by as much as ``score_drop`` asks, or more. Never for scores that cannot be compared."""

    @property
    def comparable(self) -> bool:
        return not self.differences

    @property
    def delta(self) -> float | None:
        """The head's mean less the base's; ``None`` when a report has no mean (no run of it was scored)."""
        if self.base.mean is None or self.head.mean is None:
            return None
        return self.head.mean - self.base.mean

    @property
    def changed(self) -> bool:
        """The mean is not the same as far as it shows (two decimals), or only one of the reports has one, or the share of the
        runs that were scored is not the same: a mean of one run in three is not the mean of three."""
        if self.base.scored * self.head_runs != self.head.scored * self.base_runs:
            return True
        if self.base.mean is None and self.head.mean is None:
            return False
        delta = self.delta
        return delta is None or abs(delta) >= SHOWN_AT - TOLERANCE


@dataclass(frozen=True)
class Unscored:
    """A rubric of a task in a cell that was skipped in some runs of the head, and so has no score in them: which runs, and why,
    which ``require_scores`` does not allow. Runs that were skipped for the same reason are one."""

    at: RubricWhere
    repeats: tuple[int | None, ...]
    """Which of the runs of the task in the cell they are, from 1, in the order of the report (``None``: the result says no number)."""
    reason: str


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
    scores: tuple[ScoreChange, ...] = ()
    """The mean score of every rubric of a task in a cell that both reports have, in the order of the base."""
    scores_only_base: tuple[RubricWhere, ...] = ()
    """The rubrics of a task in a cell that only the base has a score entry for (the head's task does not name it, or it was left off)."""
    scores_only_head: tuple[RubricWhere, ...] = ()
    score_drop: float | None = None
    """What a fall of a mean score has to be, at least, to be a score drop (``--score-drop``); ``None`` when scores are only shown."""
    unscored: tuple[Unscored, ...] = ()
    """With ``require_scores``: every rubric of a task in a cell that was skipped in some run of the head."""

    def of(self, change: Change) -> tuple[OutcomeDiff, ...]:
        return tuple(outcome for outcome in self.compared if outcome.change is change)

    @property
    def regressions(self) -> tuple[OutcomeDiff, ...]:
        return self.of(Change.REGRESSION)

    @property
    def score_changes(self) -> tuple[ScoreChange, ...]:
        """The means that are not the same, in the order of the base."""
        return tuple(change for change in self.scores if change.changed)

    @property
    def score_drops(self) -> tuple[ScoreChange, ...]:
        return tuple(change for change in self.scores if change.drop)

    @property
    def not_comparable(self) -> dict[str, tuple[str, ...]]:
        """For each rubric whose scores of some task in some cell cannot be compared: what is not the same, as a sentence each."""
        found: dict[str, dict[str, None]] = {}
        for change in self.scores:
            if change.differences:
                found.setdefault(change.at.rubric, {}).update(dict.fromkeys(change.differences))
        return {rubric: tuple(sentences) for rubric, sentences in found.items()}


def diff_reports(
    base: RunReport,
    head: RunReport,
    *,
    base_name: str = "BASE",
    head_name: str = "HEAD",
    cells: Sequence[str] = (),
    score_drop: float | None = None,
    require_scores: bool = False,
) -> Diff:
    """Compare the outcomes of two reports; ``cells`` limits the comparison to the cells with those ids.

    ``score_drop`` makes a fall of the mean score of a rubric by that much or more (a share of the weight, 0 to 1) a score drop;
    ``require_scores`` lists the rubrics of the head that were skipped. Raises :class:`EvalError` when a report has no run that
    mcph made (a report of recorded traces), when a cell is in neither report, when the two have no task in a cell in common,
    when ``score_drop`` is not a fall between 0 and 1, or when it is asked and no mean score of the two can be compared: a
    comparison that compares nothing must not be taken for one that found nothing wrong.
    """
    for name, report in ((base_name, base), (head_name, head)):
        if not report.outcomes:
            raise EvalError(f"{name} has no runs that mcph eval made, so there is nothing to compare (a report of recorded traces has none)")
    if score_drop is not None and not 0 < score_drop <= 1:
        raise EvalError(f"--score-drop is the fall of a mean score to flag, a share of the weight of the rubric: more than 0, and at most 1 (not {score_drop:g})")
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
    scores, only_base, only_head = _score_changes(both, before, now, base, head, score_drop)
    if score_drop is not None and not any(change.comparable and change.delta is not None for change in scores):
        raise EvalError(_nothing_to_compare(scores))
    return Diff(
        base=base,
        head=head,
        base_name=base_name,
        head_name=head_name,
        compared=compared,
        only_base=tuple(where for where in before if where not in now),
        only_head=tuple(where for where in now if where not in before),
        scores=scores,
        scores_only_base=only_base,
        scores_only_head=only_head,
        score_drop=score_drop,
        unscored=_unscored(head, now) if require_scores else (),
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


def _unmet(report: RunReport, where: Where, check_id: str) -> dict[str, int]:
    """For each criterion of the rubric that the check stands for: in how many runs of a task in a cell it was not met."""
    found: dict[str, int] = {}
    for result in report.results:
        if (result.suite, result.task, result.cell) != where:
            continue
        for check in result.checks:
            if check.id == check_id:
                for criterion in check.criteria or ():
                    found.setdefault(criterion.id, 0)
                    found[criterion.id] += int(criterion.verdict is CriterionVerdict.NOT_MET)
    return found


def _check_changes(where: Where, base: RunReport, head: RunReport) -> tuple[CheckChange, ...]:
    before = _failures(base, where)
    return tuple(
        CheckChange(check, count, before.get(check, (0, None))[0], problem, _criterion_changes(where, base, head, check))
        for check, (count, problem) in _failures(head, where).items()
    )


def _criterion_changes(where: Where, base: RunReport, head: RunReport, check_id: str) -> tuple[CriterionChange, ...]:
    """For a rubric: the criteria that were not met in some run of the head, with how often in the base. None for another check."""
    if rubric_name(check_id) is None:
        return ()
    before = _unmet(base, where, check_id)
    return tuple(
        CriterionChange(criterion, count, before.get(criterion, 0)) for criterion, count in _unmet(head, where, check_id).items() if count
    )


# --- scores -----------------------------------------------------------------------------------------------------------------


class _Setup(NamedTuple):
    """What a score depends on besides the session: who judged it, with which wording, and what the rubric asked."""

    kind: str | None
    model: str | None
    prompt_version: int | None
    rubric: str | None
    """The hash of the rubric."""


_Setups = dict[tuple[Where, str], dict[_Setup, tuple[str, str]]]
"""For a task in a cell and a rubric: each way its scores were made, with the name of the judge and the pack the rubric is from."""


def _setups(report: RunReport) -> _Setups:
    found: _Setups = {}
    for result in report.results:
        if result.suite is None or result.task is None or result.cell is None:
            continue
        for check in result.checks:
            if (name := rubric_name(check.id)) is None or check.score is None:
                continue
            judge, rubric = check.judge, check.rubric
            setup = _Setup(
                judge.kind if judge else None,
                judge.model if judge else None,
                judge.prompt_version if judge else None,
                rubric.hash if rubric else None,
            )
            pack = f"{rubric.pack} {rubric.pack_version}" if rubric and rubric.pack else ""
            found.setdefault((Where(result.suite, result.task, result.cell), name), {})[setup] = (judge.name if judge else "", pack)
    return found


def _differences(before: dict[_Setup, tuple[str, str]], now: dict[_Setup, tuple[str, str]]) -> tuple[str, ...]:
    """What is not the same in the way two sets of scores were made, as sentences; empty when it is the same (or one has none)."""
    if not before or not now or set(before) == set(now):
        return ()
    sentences = []
    if {(s.kind, s.model) for s in before} != {(s.kind, s.model) for s in now}:
        sentences.append(f"the judge was {_judges(before)} in the base and {_judges(now)} in the head")
    if {s.prompt_version for s in before} != {s.prompt_version for s in now}:
        sentences.append(f"the version of the judge prompt was {_versions(before)} in the base and {_versions(now)} in the head")
    if {s.rubric for s in before} != {s.rubric for s in now}:
        packs = [", ".join(dict.fromkeys(pack for _, pack in side.values() if pack)) for side in (before, now)]
        sentences.append("the rubric is not the same" + (f" ({packs[0]} in the base, {packs[1]} in the head)" if packs[0] != packs[1] and all(packs) else ""))
    return tuple(sentences) or ("the scores were not made the same way",)


def _judges(setups: dict[_Setup, tuple[str, str]]) -> str:
    return " and ".join(dict.fromkeys(f"{name or 'a judge'} ({setup.model or setup.kind or 'not known'})" for setup, (name, _) in setups.items()))


def _versions(setups: dict[_Setup, tuple[str, str]]) -> str:
    return " and ".join(sorted({str(s.prompt_version) if s.prompt_version is not None else "not known" for s in setups}))


def _score_changes(
    both: Sequence[Where],
    before: dict[Where, OutcomeEntry],
    now: dict[Where, OutcomeEntry],
    base: RunReport,
    head: RunReport,
    score_drop: float | None,
) -> tuple[tuple[ScoreChange, ...], tuple[RubricWhere, ...], tuple[RubricWhere, ...]]:
    """The mean scores of the rubrics of the tasks in cells that both reports have, and the rubrics that only one of them has."""
    if not any(outcome.scores for where in both for outcome in (before[where], now[where])):
        return (), (), ()  # no rubric anywhere: nothing to read the runs for
    base_setups, head_setups = _setups(base), _setups(head)
    changes, only_base, only_head = [], [], []
    for where in both:
        scores_before = {score.rubric: score for score in before[where].scores or []}
        scores_now = {score.rubric: score for score in now[where].scores or []}
        for rubric, score in scores_before.items():
            if rubric not in scores_now:
                only_base.append(RubricWhere(*where, rubric))
                continue
            differences = _differences(base_setups.get((where, rubric), {}), head_setups.get((where, rubric), {}))
            change = ScoreChange(RubricWhere(*where, rubric), score, scores_now[rubric], before[where].runs, now[where].runs, differences)
            drop = score_drop is not None and change.comparable and change.delta is not None and change.delta <= -score_drop + TOLERANCE
            changes.append(replace(change, drop=drop))
        only_head += [RubricWhere(*where, rubric) for rubric in scores_now if rubric not in scores_before]
    return tuple(changes), tuple(only_base), tuple(only_head)


def _nothing_to_compare(scores: Sequence[ScoreChange]) -> str:
    """Why ``--score-drop`` has no mean score to compare, as the sentence of the error."""
    start = "--score-drop compares the mean scores of rubrics, and"
    if not scores:
        return f"{start} the two reports have no rubric of a task in a cell in common (a score is told by its suite, task, cell and rubric)"
    unlike = [sentence for change in scores for sentence in change.differences]
    if unlike:
        return f"{start} the scores of the two reports cannot be compared: {'; '.join(dict.fromkeys(unlike))}"
    return f"{start} no run of a rubric that both reports have was scored, so there is no mean to compare"


def _unscored(head: RunReport, now: dict[Where, OutcomeEntry]) -> tuple[Unscored, ...]:
    """The rubrics of the runs of the head (in the cells that are compared) that were skipped, so that they have no score: for each
    rubric of a task in a cell and each reason, the runs, in the order that the report first has them."""
    found: dict[tuple[RubricWhere, str], list[int | None]] = {}
    for result in head.results:
        if result.suite is None or result.task is None or result.cell is None or Where(result.suite, result.task, result.cell) not in now:
            continue
        for check in result.checks:
            if (name := rubric_name(check.id)) is not None and check.verdict is Verdict.SKIPPED:
                found.setdefault((RubricWhere(result.suite, result.task, result.cell, name), _why(check)), []).append(result.repeat)
    return tuple(Unscored(at, tuple(repeats), reason) for (at, reason), repeats in found.items())


def _why(check: CheckEntry) -> str:
    return check.reason or "no reason given"
