"""How the answers of a judge come to the result of a rubric.

A judge answers every criterion that mcph asked it with ``met``, ``not_met`` or ``cannot_tell``, and writes its
evidence. It gives no number: the arithmetic is here, so that the same answers always give the same score and the
same verdict, whoever the judge is.

* A criterion whose ``needs`` are not in the material is **skipped**: it is not asked, and the reason is kept.
* The **score** is the weight of the criteria that were met, as a share of the weight of those that were answered
  (met or not met). ``cannot_tell`` and skipped criteria are in neither. It is ``None`` when nothing with a weight
  was answered.
* The check **fails** when the rubric has a ``threshold`` and the score is below it, or a ``required`` criterion is
  not met. It is **skipped**, with the reason, when there is no score, or a ``required`` criterion could not be
  decided: a rubric is never passed on a guess. Otherwise it passes. A rubric with no ``threshold`` and no
  ``required`` criterion never fails: it measures.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace

from mcph.eval.checks import CheckResult, CriterionResult, CriterionVerdict, JudgeRecord, Subject, Verdict, rubric_id, rubric_name
from mcph.eval.outcome import TOLERANCE
from mcph.eval.rubric import Criterion, Need, Rubric, RubricOrigin
from mcph.eval.suite import Task
from mcph.trace.text import clip

EVIDENCE = 200
"""How many characters of what a judge wrote fit in a line of the text; the report has all of it."""


@dataclass(frozen=True)
class Judgment:
    """What a judge said of one criterion."""

    verdict: CriterionVerdict
    """``met``, ``not_met`` or ``cannot_tell``: a judge does not skip."""
    evidence: str = ""


def missing_material(subject: Subject, task: Task | None = None) -> dict[Need, str]:
    """What a criterion could ask for and this session does not have, with the reason for each."""
    missing: dict[Need, str] = {}
    if subject.answer is None:
        missing[Need.ANSWER] = (
            "the agent gave no answer"
            if subject.run is not None
            else "a recorded trace has no answer: the final text of the agent is not part of the traffic"
        )
    if subject.run is None and (task is None or task.prompt is None):
        missing[Need.PROMPT] = "a recorded trace has no prompt unless the task it is held against has one"
    if not subject.analysis.calls:
        missing[Need.CALLS] = "the session has no tool calls"
    return missing


def asked_criteria(rubric: Rubric, missing: Mapping[Need, str] | None = None) -> list[Criterion]:
    """The criteria of the rubric that a judge is asked: those that need nothing the material lacks, in order."""
    return [criterion for criterion in rubric.criteria if not _lacking(criterion, missing or {})]


def _lacking(criterion: Criterion, missing: Mapping[Need, str]) -> list[str]:
    """Why a criterion cannot be asked: what it needs of the material and the material does not have."""
    return [missing[need] for need in dict.fromkeys(criterion.needs) if need in missing]


def score_rubric(
    name: str,
    rubric: Rubric,
    judgments: Mapping[str, Judgment],
    missing: Mapping[Need, str] | None = None,
    origin: RubricOrigin | None = None,
    judge: JudgeRecord | None = None,
) -> CheckResult:
    """The check ``rubric.<name>``: what the judgments make of the rubric.

    ``missing`` says what the material lacks (see :func:`missing_material`); a criterion that needs any of it is
    skipped. ``judgments`` has one for every other criterion (:func:`asked_criteria`), and none for a skipped one: a
    judge's answer is checked before it comes here, so a ``ValueError`` says that a caller got it wrong. ``origin``
    says which rubric it is (``ResolvedRubric.origin``) and ``judge`` who judged it; the result records them.
    """
    criteria = _criteria(rubric, judgments, missing or {})
    score = _score(criteria)
    threshold = rubric.threshold
    unmet = [criterion for criterion in criteria if criterion.verdict is CriterionVerdict.NOT_MET]
    below = threshold is not None and score is not None and score < threshold - TOLERANCE
    undecided = [
        criterion
        for criterion in criteria
        if criterion.required and criterion.verdict in (CriterionVerdict.CANNOT_TELL, CriterionVerdict.SKIPPED)
    ]
    details = {"score": score, "threshold": threshold, "criteria": tuple(criteria), "rubric": origin, "judge": judge}
    if below or any(criterion.required for criterion in unmet):
        problems = (_headline(score, threshold, below), *(_unmet(criterion) for criterion in unmet))
        return CheckResult(rubric_id(name), Verdict.FAIL, problems=problems, **details)
    if score is None:
        return CheckResult(rubric_id(name), Verdict.SKIPPED, reason="no criterion that counts was answered", **details)
    if undecided:
        ids = ", ".join(criterion.id for criterion in undecided)
        which = "criterion" if len(undecided) == 1 else "criteria"
        return CheckResult(rubric_id(name), Verdict.SKIPPED, reason=f"the required {which} {ids} could not be decided", **details)
    return CheckResult(rubric_id(name), Verdict.PASS, **details)


def unjudged(
    name: str,
    reason: str,
    origin: RubricOrigin | None = None,
    judge: JudgeRecord | None = None,
    rubric: Rubric | None = None,
) -> CheckResult:
    """The check ``rubric.<name>`` of a rubric that no judge answered: skipped, with the reason. A rubric is never
    passed on a guess, and a judge that failed is no reason to fail a run."""
    criteria: tuple[CriterionResult, ...] = ()
    threshold = None
    if rubric is not None:
        threshold = rubric.threshold
        criteria = tuple(
            CriterionResult(c.id, c.weight, CriterionVerdict.SKIPPED, required=c.required, reason=reason)
            for c in rubric.criteria
        )
    return CheckResult(
        rubric_id(name),
        Verdict.SKIPPED,
        reason=reason,
        rubric=origin,
        judge=judge,
        threshold=threshold,
        criteria=criteria,
    )


def fail_if_skipped(check: CheckResult) -> CheckResult:
    """A rubric that was skipped, as a failure: what ``--require-scores`` asks for, so that a judge that failed, or a session
    with nothing to score, does not pass for a rubric that was fine. A check that is no rubric's, or was not skipped, is returned as it was."""
    if rubric_name(check.id) is None or check.verdict is not Verdict.SKIPPED:
        return check
    return replace(check, verdict=Verdict.FAIL, problems=(f"skipped, which --require-scores does not allow: {check.reason}",), reason="")


def _criteria(rubric: Rubric, judgments: Mapping[str, Judgment], missing: Mapping[Need, str]) -> list[CriterionResult]:
    results = []
    for criterion in rubric.criteria:
        if lacking := _lacking(criterion, missing):
            if criterion.id in judgments:
                raise ValueError(f"the criterion {criterion.id!r} is skipped, so it has no judgment")
            results.append(
                CriterionResult(
                    criterion.id, criterion.weight, CriterionVerdict.SKIPPED, criterion.required, reason="; ".join(lacking)
                )
            )
            continue
        judgment = judgments.get(criterion.id)
        if judgment is None:
            raise ValueError(f"the criterion {criterion.id!r} has no judgment")
        if judgment.verdict is CriterionVerdict.SKIPPED:
            raise ValueError(f"a judge answers met, not_met or cannot_tell, and cannot skip the criterion {criterion.id!r}")
        results.append(
            CriterionResult(criterion.id, criterion.weight, judgment.verdict, criterion.required, evidence=judgment.evidence)
        )
    if unknown := sorted(set(judgments) - {criterion.id for criterion in rubric.criteria}):
        raise ValueError(f"judgments for criteria that the rubric does not have: {', '.join(unknown)}")
    return results


def _score(criteria: list[CriterionResult]) -> float | None:
    answered = [criterion for criterion in criteria if criterion.verdict in (CriterionVerdict.MET, CriterionVerdict.NOT_MET)]
    total = sum(criterion.weight for criterion in answered)
    if total <= 0:
        return None
    return sum(criterion.weight for criterion in answered if criterion.verdict is CriterionVerdict.MET) / total


def _headline(score: float | None, threshold: float | None, below: bool) -> str:
    """The first problem of a rubric that failed: the score against the threshold, or the score and the criterion."""
    if below:
        assert score is not None and threshold is not None
        return f"score {format_score(score, threshold)}, at least {format_threshold(threshold)} asked"
    if score is None:  # a required criterion that has no weight was not met, and nothing else was answered
        return "a required criterion is not met"
    return f"score {format_score(score)}, but a required criterion is not met"


def _unmet(criterion: CriterionResult) -> str:
    text = f"{criterion.id}{' (required)' if criterion.required else ''}: not met."
    evidence = clip(criterion.evidence, EVIDENCE)
    return f"{text} {evidence}" if evidence else text


def format_score(score: float, bar: float | None = None) -> str:
    """A score with two decimals, or as many more as it takes for a score under ``bar`` not to look like it: 0.696 against 0.70."""
    for places in range(2, 10):  # a score under the bar by more than the tolerance differs from it within 9 places
        text = f"{score:.{places}f}"
        if bar is None or score >= bar or text != f"{bar:.{places}f}":
            break
    return text


def format_mean(mean: float | None, scored: int, runs: int) -> str:
    """The mean score of the runs of a task that were scored, and how many were when it is not all of them: ``0.84``,
    ``0.84 (4/5)``, and ``none (0/5)`` when no run was."""
    if mean is None:
        return f"none ({scored}/{runs})"
    return format_score(mean) + ("" if scored == runs else f" ({scored}/{runs})")


def format_threshold(threshold: float) -> str:
    """A threshold as it was written, with at least two decimals: 0.70, 0.695."""
    text = f"{threshold:.2f}"
    return text if float(text) == threshold else repr(float(threshold))
