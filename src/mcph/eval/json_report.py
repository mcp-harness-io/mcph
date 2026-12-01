"""The run report: the results of ``mcph eval`` as one JSON file that can be read back.

The format is described in ``docs/run-report.md``; these models are its source of truth, and
``docs/run-report.schema.json`` is generated from them (``python -m mcph.eval``).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, PlainSerializer

from mcph import __version__
from mcph.eval.checks import CheckResult, Verdict
from mcph.eval.run import TraceResult

SCHEMA_VERSION = 1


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


class CheckEntry(_Model):
    id: str
    verdict: Verdict
    problems: list[str] | None = None
    """For a failed check: every problem it found."""
    reason: str | None = None
    """For a skipped check why it could not be answered, and for one that is off that it is."""


class TraceEntry(_Model):
    """What the checks made of one trace."""

    trace: str
    """The path of the trace, as it was given."""
    session_id: str
    started: Timestamp
    """When the session of the trace started."""
    duration_ms: float
    """How long the session lasted."""
    task: str | None = None
    """The task whose expectations the trace was held against, if there was one."""
    passed: bool
    """No check failed."""
    counts: Counts
    settings: dict[str, Any]
    """What the session checks ran with (the settings of the suite, and what the task put on top)."""
    checks: list[CheckEntry]


class Summary(_Model):
    traces: int
    failed_traces: int
    checks: Counts
    """The counts of every trace added up."""


class RunReport(_Model):
    """The whole report."""

    schema_version: Literal[1] = SCHEMA_VERSION
    mcph_version: str
    created: Timestamp
    """When the report was made."""
    suite: str | None = None
    """The suite file that was used, as it was given."""
    passed: bool
    """No check of any trace failed."""
    summary: Summary
    results: list[TraceEntry]
    """One for each trace, in the order they were given."""


def build_run_report(results: Sequence[TraceResult], *, suite: str | None = None, now: datetime | None = None) -> RunReport:
    """The report of what ``check_traces`` made of the traces."""
    failed = sum(1 for result in results if result.failed)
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
        suite=suite,
        passed=failed == 0,
        summary=Summary(traces=len(results), failed_traces=failed, checks=total),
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
        task=result.task,
        passed=not result.failed,
        counts=_counts(result),
        settings=result.settings.model_dump(mode="json"),
        checks=[_check(check) for check in result.checks],
    )


def _check(check: CheckResult) -> CheckEntry:
    return CheckEntry(
        id=check.id,
        verdict=check.verdict,
        problems=list(check.problems) if check.verdict is Verdict.FAIL else None,
        reason=check.reason or None,
    )


def format_run_report(report: RunReport) -> str:
    """The text of the file: JSON, indented, with a newline at the end. Fields that are null are left out."""
    return json.dumps(report.model_dump(mode="json", exclude_none=True), indent=2) + "\n"


def report_json_schema() -> dict[str, Any]:
    """The JSON Schema of the report."""
    return RunReport.model_json_schema()
