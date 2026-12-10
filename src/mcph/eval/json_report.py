"""The run report: the results of ``mcph eval`` as one JSON file that can be read back.

The format is described on the Run Report page of the documentation; these models are its source of truth, and
``schemas/run-report.schema.json`` is generated from them (``python -m mcph.eval``).
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, PlainSerializer, ValidationError

from mcph import __version__
from mcph.eval.cell import Cell
from mcph.eval.checks import CheckResult, CriterionResult, CriterionVerdict, JudgeRecord, Verdict
from mcph.eval.judge_totals import JudgeTotal, judge_totals
from mcph.eval.outcome import Outcome, Repetition, RubricScore, outcomes, run_failed
from mcph.eval.record import RunRecord
from mcph.eval.rubric import RubricOrigin
from mcph.eval.run import TraceResult
from mcph.eval.suite import CheckSettings, EvalError

SCHEMA_VERSION = 1

_MAX_PROBLEMS = 5
"""How many problems of a report that cannot be read are written out; the rest are counted."""


def _timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


Timestamp = Annotated[datetime, PlainSerializer(_timestamp, return_type=str)]
"""UTC, ``YYYY-MM-DDTHH:MM:SS.mmmZ``, as in a trace."""


class _Model(BaseModel):
    # Fields a reader does not know are ignored, so that a later version that only adds optional
    # fields (not a breaking change) can still be read.
    model_config = ConfigDict(extra="ignore")


class Counts(_Model):
    """How many checks ended each way."""

    passed: int = 0
    failed: int = 0
    skipped: int = 0
    off: int = 0


class CriterionEntry(_Model):
    """One criterion of a rubric, as it was answered."""

    id: str
    weight: int | float
    """How much the criterion counts in the score; 0 records the answer without counting it."""
    required: bool | None = None
    """``true`` for a criterion that fails the rubric when it is not met. Left out for the others."""
    verdict: CriterionVerdict
    """``met``, ``not_met``, ``cannot_tell`` (the judge could not decide: left out of the score) or ``skipped``
    (mcph did not ask: ``reason`` says why: left out of the score)."""
    evidence: str | None = None
    """What the judge wrote for its answer."""
    reason: str | None = None
    """For a criterion that was skipped: what it needs and the session does not have."""


class RubricEntry(_Model):
    """Which rubric a check is the result of."""

    hash: str
    """The sha256 of what decides how the rubric scores: its threshold, and its criteria in order with their id,
    question, weight, ``required`` and ``needs`` (not the description, not the name or id it goes by). Two results
    of the same rubric have the same hash, whatever file it is in, and a change of what it asks changes it."""
    pack: str | None = None
    """For a rubric that a pack provides: the name of the pack. Left out for a rubric of a suite file."""
    pack_version: str | None = None
    """For a rubric that a pack provides: the version of the pack."""
    extends: str | None = None
    """The id of the rubric that this rubric extends, if any."""


class JudgeEntry(_Model):
    """Who judged a rubric, and what it took."""

    name: str
    """The name of the judge in ``eval: judges:`` of mcph.yaml."""
    kind: str
    """``claude``, ``codex`` or ``command``."""
    model: str | None = None
    """The model, as the judge said it was (``claude`` says), else the one the judge is set to. Missing when it is not known."""
    prompt_version: int
    """The version of the wording that mcph gave the judge. Scores of another version are not comparable."""
    samples: int
    """How many answers the verdicts are made of: the ``samples`` of the judge, fewer when some failed, 0 when it gave none."""
    tokens_out: int | None = None
    """What the judge reported to have written over the answers that were asked for this result. Missing when it reported none,
    and for a result that was not asked (``cached``)."""
    cost_usd: float | None = None
    """What the judge reported to have cost over the answers that were asked for this result (``claude`` says; ``codex`` and
    a command do not). Missing as ``tokens_out`` is."""
    cached: bool
    """No judgment was asked for this result: the answer was kept from before, or an identical request of the same run had it."""


class CheckEntry(_Model):
    id: str
    verdict: Verdict
    problems: list[str] | None = None
    """For a failed check: every problem it found."""
    reason: str | None = None
    """For a skipped check why it could not be answered, and for one that is off that it is."""
    score: float | None = None
    """For a rubric (a check called ``rubric.<name>``) that was answered: the weight of the criteria that were met,
    as a share of the weight of those that were answered (0 to 1). Missing when no criterion that counts was answered."""
    threshold: float | None = None
    """For a rubric: the share of the weight that it asked to be met. Missing when it did not ask for one."""
    criteria: list[CriterionEntry] | None = None
    """For a rubric that was answered: how each of its criteria ended, in the order the rubric has them."""
    rubric: RubricEntry | None = None
    """For a rubric: which rubric it is the result of, also when it was left off (``off``)."""
    judge: JudgeEntry | None = None
    """For a rubric that a judge was asked about, or failed to answer (``skipped``, with the reason): who judged it."""


class RunEntry(_Model):
    """How the agent was run, when mcph ran it (a recorded trace has none)."""

    prompt: str
    command: list[str]
    """The command as the suite has it: the placeholders are not filled in."""
    exit_code: int | None = None
    """What the command exited with. Missing when mcph stopped it before it did."""
    timed_out: bool = False
    duration_ms: float
    answer: str | None = None
    """What the agent answered: what the command printed, or for ``claude`` and ``codex`` what it said its answer was."""
    problem: str | None = None
    """Why the run did not end well, if it did not."""
    stderr_tail: str | None = None
    """The end of what the command wrote to its standard error, if anything."""
    agent: dict[str, Any] | None = None
    """What the agent reported about itself. For ``claude``: ``version``, ``model``, ``turns``,
    ``cost_usd``, and ``mcp_servers`` and ``tools``, which are what the sandbox left it. For ``codex``:
    ``tokens`` (it does not say which servers and tools it had)."""


class CellEntry(_Model):
    """One way the tasks of a suite were run: a runner, a model and a target (a cell of its matrix)."""

    suite: str
    """The name of the suite: every suite has runners and a matrix of its own, so a cell is told by this and its ``id``."""
    id: str
    """``runner/target``, with the model between them when the matrix chose one: ``claude/haiku/gateway``."""
    runner: str
    """The name of the runner in the ``runners`` of the suite in ``mcph.yaml``."""
    target: str
    """The server the agent got, or ``gateway``."""
    model: str | None = None
    """The model the agent was asked to use, if one was."""


class ScoreEntry(_Model):
    """What one rubric came to over the runs of a task in a cell."""

    rubric: str
    """The name that the task gives the rubric: ``order-handling``, or ``core.mcp_session`` for a rubric of a pack. Its check
    is ``rubric.<name>``."""
    scored: int
    """How many of the runs have a score for it. A run whose judge failed, or in which no criterion that counts was answered,
    has none."""
    mean: float | None = None
    """The mean of the scores of those runs, from 0 to 1. Missing when no run was scored."""


class OutcomeEntry(_Model):
    """What the runs of one task of a suite in one cell of it came to."""

    suite: str
    task: str
    cell: str
    """The ``id`` of the cell, within the suite."""
    runs: int
    """How many times the task was run in the cell (its ``repeat``, or that of its suite)."""
    runs_passed: int
    """How many of the runs passed: none of their checks failed."""
    pass_rate: float
    """``runs_passed`` / ``runs``."""
    pass_k: bool
    """Pass^k: every one of the ``runs`` passed, which says that the agent does the task reliably."""
    required: float
    """The pass rate that the task asks for (its ``pass_rate``, or that of its suite: by default 1, every run)."""
    passed: bool
    """``pass_rate`` reaches ``required``."""
    scores: list[ScoreEntry] | None = None
    """For each rubric that the task names: the mean of its scores over the runs that were scored, and how many were. Missing
    when the task names none, and when ``--no-judge`` left them all off."""


class TraceEntry(_Model):
    """What the checks made of one trace."""

    trace: str
    """The path of the trace, as it was given."""
    session_id: str
    started: Timestamp
    """When the session of the trace started."""
    duration_ms: float
    """How long the session lasted."""
    suite: str | None = None
    """The suite whose checks the trace was held against, if there was one: the path of its file without
    the suffix (relative to ``mcph.yaml`` when it is inside that directory) for a run, as it was given for
    a recorded trace."""
    task: str | None = None
    """The task whose expectations the trace was held against, if there was one."""
    cell: str | None = None
    """The ``id`` of the cell the run was made in (in ``cells``, with the ``suite`` of this result), when mcph ran the agent."""
    repeat: int | None = None
    """Which of the runs of the task in the cell this is, from 1 (there are ``runs`` of them in its outcome), when mcph ran the agent."""
    passed: bool
    """No check failed."""
    counts: Counts
    settings: dict[str, Any]
    """What the session checks ran with (the settings of the suite, and what the task put on top)."""
    run: RunEntry | None = None
    """How the agent was run, when mcph ran it for this trace."""
    checks: list[CheckEntry]


class JudgeSummaryEntry(_Model):
    """What one judge did for the results of the report, added up."""

    name: str
    rubrics: int
    """How many rubrics of the results it judged, or was to and failed."""
    cached: int
    """How many of them were not asked: the answer was known."""
    failed: int
    """How many it gave no answer for."""
    tokens_out: int | None = None
    """What it reported to have written, over what was asked now. Missing when it reported none."""
    cost_usd: float | None = None
    """What it reported to have cost, over what was asked now. Missing when it reported none."""


class BatchEntry(_Model):
    """A batch submitted to a provider API for rubric judging."""

    id: str
    provider: str
    """``anthropic`` or ``openai``."""
    judge: str
    """The name of the judge in ``mcph.yaml``."""
    model: str | None = None
    url: str | None = None
    status: str = "submitted"
    submitted_at: Timestamp | None = None
    asks_count: int = 0
    output_file_id: str | None = None


class Summary(_Model):
    traces: int
    failed_traces: int
    checks: Counts
    """The counts of every trace added up."""
    judges: list[JudgeSummaryEntry] | None = None
    """What each judge did, when a rubric was judged: its rubrics, how many were not asked, how many failed, and the cost."""


class RunReport(_Model):
    """The whole report."""

    schema_version: Literal[1] = SCHEMA_VERSION
    mcph_version: str
    created: Timestamp
    """When the report was made."""
    passed: bool
    """Every task passed in every cell that was run (its pass rate reached what is asked of it), and no
    check of a recorded trace failed."""
    cells: list[CellEntry] | None = None
    """The ways the tasks were run (the cells of the matrix), when mcph ran them."""
    outcomes: list[OutcomeEntry] | None = None
    """What the runs of each task in each cell came to, when mcph ran them."""
    batches: list[BatchEntry] | None = None
    """Pending or completed provider batches submitted for rubric judging."""
    summary: Summary
    results: list[TraceEntry]
    """One for each trace, in the order they were given."""


def build_run_report(
    results: Sequence[TraceResult],
    *,
    now: datetime | None = None,
    batches: Sequence[BatchEntry] | None = None,
) -> RunReport:
    """The report of what ``check_traces`` made of the traces, or what the runs of ``mcph eval`` made."""
    failed = sum(1 for result in results if result.failed)
    cells = list(dict.fromkeys(result.cell for result in results if result.cell is not None))
    total = Counts()
    for result in results:
        counts = _counts(result)
        total = Counts(
            passed=total.passed + counts.passed,
            failed=total.failed + counts.failed,
            skipped=total.skipped + counts.skipped,
            off=total.off + counts.off,
        )
    return RunReport(
        mcph_version=__version__,
        created=now or datetime.now(UTC),
        passed=not run_failed(results),
        cells=[_cell(cell) for cell in cells] or None,
        outcomes=[_outcome(outcome) for outcome in outcomes(results)] or None,
        batches=list(batches) if batches else None,
        summary=Summary(traces=len(results), failed_traces=failed, checks=total, judges=[_judge_summary(t) for t in judge_totals(results)] or None),
        results=[_entry(result) for result in results],
    )


def _counts(result: TraceResult) -> Counts:
    return Counts(
        passed=result.count(Verdict.PASS),
        failed=result.count(Verdict.FAIL),
        skipped=result.count(Verdict.SKIPPED),
        off=result.count(Verdict.OFF),
    )


def _entry(result: TraceResult) -> TraceEntry:
    return TraceEntry(
        trace=result.path,
        session_id=result.session_id,
        started=result.started,
        duration_ms=result.duration_ms,
        suite=result.suite,
        task=result.task,
        cell=result.cell.id if result.cell is not None else None,
        repeat=result.repetition.index if result.repetition is not None else None,
        passed=not result.failed,
        counts=_counts(result),
        settings=result.settings.model_dump(mode="json"),
        run=_run(result.run),
        checks=[_check(check) for check in result.checks],
    )


def _outcome(outcome: Outcome) -> OutcomeEntry:
    return OutcomeEntry(
        suite=outcome.suite,
        task=outcome.task,
        cell=outcome.cell,
        runs=outcome.runs,
        runs_passed=outcome.runs_passed,
        pass_rate=outcome.pass_rate,
        pass_k=outcome.pass_k,
        required=outcome.required,
        passed=outcome.passed,
        scores=[_score(score) for score in outcome.scores] or None,
    )


def _score(score: RubricScore) -> ScoreEntry:
    return ScoreEntry(rubric=score.rubric, scored=score.scored, mean=score.mean)


def _cell(cell: Cell) -> CellEntry:
    return CellEntry(suite=cell.suite, id=cell.id, runner=cell.runner, target=cell.target, model=cell.model)


def _run(run: RunRecord | None) -> RunEntry | None:
    if run is None:
        return None
    return RunEntry(
        prompt=run.prompt,
        command=list(run.command),
        exit_code=run.exit_code,
        timed_out=run.timed_out,
        duration_ms=run.duration_ms,
        answer=run.answer,
        problem=run.problem,
        stderr_tail=run.stderr_tail or None,
        agent=run.agent or None,
    )


def _check(check: CheckResult) -> CheckEntry:
    return CheckEntry(
        id=check.id,
        verdict=check.verdict,
        problems=list(check.problems) if check.verdict is Verdict.FAIL else None,
        reason=check.reason or None,
        score=check.score,
        threshold=check.threshold,
        criteria=[_criterion(criterion) for criterion in check.criteria] or None,
        rubric=None if check.rubric is None else RubricEntry(**asdict(check.rubric)),
        judge=None if check.judge is None else JudgeEntry(**asdict(check.judge)),
    )


def _judge_summary(total: JudgeTotal) -> JudgeSummaryEntry:
    return JudgeSummaryEntry(**asdict(total))


def _criterion(criterion: CriterionResult) -> CriterionEntry:
    return CriterionEntry(
        id=criterion.id,
        weight=criterion.weight,
        required=True if criterion.required else None,
        verdict=criterion.verdict,
        evidence=criterion.evidence or None,
        reason=criterion.reason or None,
    )


def format_run_report(report: RunReport) -> str:
    """The text of the file: JSON, indented, with a newline at the end. Fields that are null are left out."""
    return json.dumps(report.model_dump(mode="json", exclude_none=True), indent=2) + "\n"


def report_json_schema() -> dict[str, Any]:
    """The JSON Schema of the report."""
    return RunReport.model_json_schema()


def read_run_report(path: str | os.PathLike[str]) -> RunReport:
    """Read a report that ``mcph eval --report`` wrote.

    Raises :class:`EvalError` with a readable message when the file cannot be read, is not JSON, is not a
    run report, or is of a version of the format that this mcph does not read.
    """
    report_path = Path(path)
    try:
        text = report_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise EvalError(f"Run report not found: {report_path}") from None
    except UnicodeDecodeError:
        raise EvalError(f"{report_path} is not a run report of mcph eval: it is not text (UTF-8)") from None
    except OSError as exc:
        raise EvalError(f"Cannot read run report {report_path}: {exc.strerror or exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise EvalError(
            f"{report_path} is not a run report of mcph eval: it is not JSON ({exc.msg}, line {exc.lineno}, column {exc.colno})"
        ) from exc
    if not isinstance(data, dict) or "schema_version" not in data:
        raise EvalError(f"{report_path} is not a run report of mcph eval: it has no `schema_version` at its top level")
    if data["schema_version"] != SCHEMA_VERSION:
        raise EvalError(
            f"{report_path} is of version {data['schema_version']!r} of the run report, and this mcph reads version "
            f"{SCHEMA_VERSION}: use the mcph that wrote it, or an mcph that is as new"
        )
    try:
        return RunReport.model_validate(data)
    except ValidationError as exc:
        raise EvalError(_validation_detail(report_path, exc)) from exc


def report_results(report: RunReport) -> list[TraceResult]:
    """The results that a report was made of, as ``build_run_report`` took them: the opposite of it.

    That is what lets the text that ``mcph eval`` printed be printed again from the file. What a report does
    not hold is not there: the runner of a cell (its ``settings``). Raises :class:`EvalError` when a result
    names a cell, or a run of a task, that the report does not have.
    """
    cells = {(cell.suite, cell.id): Cell(cell.suite, cell.runner, cell.target, cell.model, cell.id) for cell in report.cells or []}
    outcomes_by_task = {(outcome.suite, outcome.task, outcome.cell): outcome for outcome in report.outcomes or []}
    return [_result(entry, cells, outcomes_by_task) for entry in report.results]


def _result(
    entry: TraceEntry,
    cells: dict[tuple[str, str], Cell],
    outcomes_by_task: dict[tuple[str | None, str | None, str | None], OutcomeEntry],
) -> TraceResult:
    cell = repetition = None
    if entry.cell is not None:
        cell = cells.get((entry.suite or "", entry.cell))
        if cell is None:
            raise EvalError(f"the report has a result in the cell {entry.cell!r} of the suite {entry.suite!r}, and no such cell in its `cells`")
    if entry.repeat is not None:
        outcome = outcomes_by_task.get((entry.suite, entry.task, entry.cell))
        if outcome is None:
            raise EvalError(f"the report has a run of the task {entry.task!r} in the cell {entry.cell!r}, and no outcome for it")
        repetition = Repetition(entry.repeat, outcome.runs, outcome.required)
    return TraceResult(
        path=entry.trace,
        session_id=entry.session_id,
        started=entry.started,
        duration_ms=entry.duration_ms,
        task=entry.task,
        settings=_settings(entry.settings),
        checks=tuple(_check_result(check) for check in entry.checks),
        run=_record(entry.run),
        suite=entry.suite,
        cell=cell,
        repetition=repetition,
    )


def _settings(data: dict[str, Any]) -> CheckSettings:
    """What the session checks ran with. A setting that this mcph does not know (a newer one wrote the report),
    or cannot read, is left out: the text of the results does not need them."""
    known = {name: value for name, value in data.items() if name in CheckSettings.model_fields}
    try:
        return CheckSettings.model_validate(known)
    except ValidationError:
        return CheckSettings()


def _check_result(check: CheckEntry) -> CheckResult:
    return CheckResult(
        check.id,
        check.verdict,
        problems=tuple(check.problems or ()),
        reason=check.reason or "",
        score=check.score,
        threshold=check.threshold,
        criteria=tuple(_criterion_result(criterion) for criterion in check.criteria or ()),
        rubric=None if check.rubric is None else RubricOrigin(**check.rubric.model_dump()),
        judge=None if check.judge is None else JudgeRecord(**check.judge.model_dump()),
    )


def _criterion_result(criterion: CriterionEntry) -> CriterionResult:
    return CriterionResult(
        criterion.id,
        criterion.weight,
        criterion.verdict,
        required=bool(criterion.required),
        evidence=criterion.evidence or "",
        reason=criterion.reason or "",
    )


def _record(run: RunEntry | None) -> RunRecord | None:
    if run is None:
        return None
    return RunRecord(
        prompt=run.prompt,
        command=tuple(run.command),
        exit_code=run.exit_code,
        timed_out=run.timed_out,
        duration_ms=run.duration_ms,
        answer=run.answer,
        problem=run.problem,
        stderr_tail=run.stderr_tail or "",
        agent=dict(run.agent or {}),
    )


def _validation_detail(path: Path, exc: ValidationError) -> str:
    lines = [f"Invalid run report {path}:"]
    errors = exc.errors()
    for error in errors[:_MAX_PROBLEMS]:
        where = ""
        for part in error["loc"]:
            where += f"[{part}]" if isinstance(part, int) else (f".{part}" if where else str(part))
        lines.append(f"  {where}: {error['msg']}" if where else f"  {error['msg']}")
    if len(errors) > _MAX_PROBLEMS:
        lines.append(f"  ... and {len(errors) - _MAX_PROBLEMS} more")
    return "\n".join(lines)
