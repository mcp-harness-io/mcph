"""Validating recorded traces: integrity, lifecycle, protocol, schema, and security checks."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import validators
from jsonschema.exceptions import best_match

from mcph.trace.analysis import Analysis, Call, TraceDiagnostic, analyze
from mcph.trace.redact import Redactor
from mcph.trace.schema import Message, SessionEnd, SessionStart
from mcph.trace.storage import TraceError, read_trace
from mcph.trace.text import CLIP, call_label, clip, format_duration, plural


@dataclass(frozen=True, slots=True)
class TraceCheckResult:
    """The outcome of checking one trace file."""

    path: Path | None
    session_id: str | None
    valid: bool
    diagnostics: tuple[TraceDiagnostic, ...]
    messages: int = 0
    duration_ms: float = 0.0
    error: str | None = None


def _first_schema_error(schema: dict[str, Any], arguments: Any) -> str | None:
    """The most telling thing that is wrong with ``arguments`` for ``schema``, or ``None`` if it fits."""
    validator = validators.validator_for(schema, default=validators.Draft202012Validator)
    validator.check_schema(schema)
    error = best_match(validator(schema).iter_errors(arguments))
    if error is None:
        return None
    where = ".".join(str(part) for part in error.absolute_path)
    return clip(f"{where}: {error.message}" if where else error.message, 160)


def check_analysis_diagnostics(
    analysis: Analysis,
    *,
    strict: bool = False,
    events: Sequence[SessionStart | Message | SessionEnd] | None = None,
) -> tuple[TraceDiagnostic, ...]:
    """Find all validation problems in an analysis."""
    diagnostics: list[TraceDiagnostic] = []

    # 1. Structure / integrity
    for problem in analysis.structure:
        diagnostics.append(TraceDiagnostic(message=f"structure: {problem}", category="integrity"))

    # 2. Lifecycle
    if not analysis.complete:
        diagnostics.append(
            TraceDiagnostic(message="session was cut short (missing session_end)", category="lifecycle")
        )
    if analysis.exit_code is not None and analysis.exit_code != 0:
        diagnostics.append(
            TraceDiagnostic(
                message=f"server process exited with code {analysis.exit_code}",
                category="lifecycle",
            )
        )

    # 3. Protocol consistency & pairing
    for seq in analysis.invalid:
        diagnostics.append(
            TraceDiagnostic(message=f"frame is not valid JSON-RPC (seq {seq})", category="protocol", seq=seq)
        )
    for seq in analysis.batches:
        diagnostics.append(
            TraceDiagnostic(
                message=f"frame is a JSON-RPC batch (seq {seq}): batching is not part of the MCP specification",
                category="protocol",
                seq=seq,
            )
        )
    for waiting in analysis.unanswered:
        where = f" ({waiting.server})" if waiting.server else ""
        diagnostics.append(
            TraceDiagnostic(
                message=f"request {waiting.method}{where} was never answered (seq {waiting.seq})",
                category="protocol",
                seq=waiting.seq,
            )
        )
    for call in analysis.calls:
        if call.outcome == "unanswered":
            diagnostics.append(
                TraceDiagnostic(
                    message=f"tool call {call_label(call)} was never answered",
                    category="protocol",
                    seq=call.seq,
                )
            )

    # 4. Protocol & Tool Errors
    for reply in analysis.errors:
        where = f" ({reply.server})" if reply.server else ""
        detail = " ".join(str(part) for part in (reply.code, reply.message) if part not in (None, ""))
        message = f"request {reply.method}{where} was answered with an error (seq {reply.seq})" + (
            f": {detail}" if detail else ""
        )
        diagnostics.append(TraceDiagnostic(message=message, category="error", seq=reply.seq))

    for call in analysis.calls:
        if call.outcome == "protocol_error":
            diagnostics.append(
                TraceDiagnostic(
                    message=f"tool call {call_label(call)} failed with protocol error: {call.text or 'error'}",
                    category="error",
                    seq=call.seq,
                )
            )
        elif call.outcome == "tool_error" and strict:
            diagnostics.append(
                TraceDiagnostic(
                    message=f"tool call {call_label(call)} returned a tool error: {clip(call.text, CLIP)}",
                    category="error",
                    seq=call.seq,
                    strict_only=True,
                )
            )

    # 5. Schema validation for tool arguments
    for call in analysis.calls:
        if call.definition is not None and call.definition.input_schema:
            try:
                schema_err = _first_schema_error(call.definition.input_schema, call.arguments)
            except Exception as exc:  # noqa: BLE001
                schema_err = f"invalid tool input schema: {exc}"
            if schema_err:
                diagnostics.append(
                    TraceDiagnostic(
                        message=f"tool call {call_label(call)} arguments do not match schema: {schema_err}",
                        category="schema",
                        seq=call.seq,
                    )
                )
        elif analysis.tools and call.definition is None:
            diagnostics.append(
                TraceDiagnostic(
                    message=f"tool call {call_label(call)}: the client had not been offered this tool",
                    category="schema",
                    seq=call.seq,
                )
            )

    # 6. Security (unredacted secrets)
    if events is not None:
        redactor = Redactor(enabled=True)
        for event in events:
            if isinstance(event, Message) and event.payload is not None:
                _, unredacted = redactor.redact(event.payload)
                if unredacted > 0:
                    diagnostics.append(
                        TraceDiagnostic(
                            message=f"frame contains {plural(unredacted, 'unredacted secret')} (seq {event.seq})",
                            category="security",
                            seq=event.seq,
                        )
                    )

    return tuple(diagnostics)


def check_trace_events(
    events: Sequence[SessionStart | Message | SessionEnd],
    *,
    path: Path | None = None,
    strict: bool = False,
) -> TraceCheckResult:
    """Validate a sequence of trace events."""
    analysis = analyze(events)
    diagnostics = check_analysis_diagnostics(analysis, strict=strict, events=events)
    valid = len(diagnostics) == 0
    return TraceCheckResult(
        path=path,
        session_id=analysis.session_id,
        valid=valid,
        diagnostics=diagnostics,
        messages=analysis.messages,
        duration_ms=analysis.duration_ms,
    )


def check_trace_file(path: Path, *, strict: bool = False) -> TraceCheckResult:
    """Read and validate a trace file by path."""
    try:
        events = read_trace(path)
    except TraceError as exc:
        diag = TraceDiagnostic(message=str(exc), category="integrity")
        return TraceCheckResult(
            path=path,
            session_id=None,
            valid=False,
            diagnostics=(diag,),
            error=str(exc),
        )

    try:
        return check_trace_events(events, path=path, strict=strict)
    except TraceError as exc:
        diag = TraceDiagnostic(message=f"{path}: {exc}", category="integrity")
        return TraceCheckResult(
            path=path,
            session_id=None,
            valid=False,
            diagnostics=(diag,),
            error=str(exc),
        )


def format_check_text(results: Sequence[TraceCheckResult]) -> str:
    """Format validation results for terminal display."""
    lines: list[str] = []
    for r in results:
        path_str = str(r.path) if r.path is not None else (r.session_id or "trace")
        if r.valid:
            lines.append(f"✓ {path_str} (valid: {plural(r.messages, 'message')} in {format_duration(r.duration_ms)})")
        else:
            lines.append(f"✗ {path_str} (FAILED)")
            for d in r.diagnostics:
                lines.append(f"  - [{d.category}] {d.message}")
    if len(results) > 1:
        failed = sum(1 for r in results if not r.valid)
        summary = (
            f"{failed} of {plural(len(results), 'trace')} failed."
            if failed
            else f"All {len(results)} traces passed."
        )
        lines.append("")
        lines.append(summary)
    return "\n".join(lines)


def format_check_json(results: Sequence[TraceCheckResult]) -> str:
    """Format validation results as structured JSON."""
    total = len(results)
    passed = sum(1 for r in results if r.valid)
    failed = total - passed
    payload = {
        "valid": failed == 0,
        "files_checked": total,
        "passed": passed,
        "failed": failed,
        "results": [
            {
                "path": str(r.path) if r.path is not None else None,
                "session_id": r.session_id,
                "valid": r.valid,
                "messages": r.messages,
                "duration_ms": r.duration_ms,
                "error": r.error,
                "diagnostics": [
                    {
                        "category": d.category,
                        "message": d.message,
                        "seq": d.seq,
                        "strict_only": d.strict_only,
                    }
                    for d in r.diagnostics
                ],
            }
            for r in results
        ],
    }
    return json.dumps(payload, indent=2)
