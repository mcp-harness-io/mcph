"""Tests for mcph.trace.check: trace validation and diagnostics."""

import json
from pathlib import Path

from trace_builders import (
    c2s,
    call,
    error,
    events_of,
    request,
    result,
    s2c,
    text,
    tool,
    write_trace,
)

from mcph.trace import (
    Analysis,
    TraceCheckResult,
    TraceDiagnostic,
    check_trace_events,
    check_trace_file,
    format_check_json,
    format_check_text,
    read_trace,
)

GOLDEN = Path(__file__).parent / "golden"


def test_clean_gateway_trace_passes():
    path = GOLDEN / "session_gateway.jsonl"
    res = check_trace_file(path)

    assert res.valid is True
    assert res.error is None
    assert len(res.diagnostics) == 0
    assert res.messages == 23


def test_trace_cut_short_fails_lifecycle():
    path = GOLDEN / "session_cut_short.jsonl"
    res = check_trace_file(path)

    assert res.valid is False
    assert any(d.category == "lifecycle" and "session was cut short" in d.message for d in res.diagnostics)


def test_trace_with_non_zero_exit_code_fails_lifecycle(tmp_path):
    events = events_of(tmp_path, [c2s(request(1, "initialize")), s2c(result(1, {}))])
    # Modify session_end to have exit_code = 1
    events[-1] = events[-1].model_copy(update={"exit_code": 1})
    res = check_trace_events(events)

    assert res.valid is False
    assert any(d.category == "lifecycle" and "exited with code 1" in d.message for d in res.diagnostics)


def test_trace_invalid_jsonrpc_frame_fails_protocol():
    path = GOLDEN / "session_basic.jsonl"
    res = check_trace_file(path)

    assert res.valid is False
    assert any(d.category == "protocol" and "not valid JSON-RPC" in d.message for d in res.diagnostics)
    assert any(d.category == "protocol" and "batch" in d.message for d in res.diagnostics)


def test_unanswered_request_fails_protocol(tmp_path):
    # Send a request without an answer
    events = events_of(tmp_path, [c2s(request(1, "custom/ping"))])
    res = check_trace_events(events)

    assert res.valid is False
    assert any(d.category == "protocol" and "custom/ping" in d.message and "never answered" in d.message for d in res.diagnostics)


def test_unanswered_tool_call_fails_protocol(tmp_path):
    events = events_of(
        tmp_path,
        [
            c2s(request(1, "tools/list")),
            s2c(result(1, {"tools": [tool("calc")]})),
            c2s(call(2, "calc", {"x": 1})),
        ],
    )
    res = check_trace_events(events)

    assert res.valid is False
    assert any(d.category == "protocol" and "calc" in d.message and "never answered" in d.message for d in res.diagnostics)


def test_error_reply_fails_error(tmp_path):
    events = events_of(
        tmp_path,
        [
            c2s(request(1, "initialize")),
            s2c(error(1, -32601, "Method not found")),
        ],
    )
    res = check_trace_events(events)

    assert res.valid is False
    assert any(d.category == "error" and "-32601 Method not found" in d.message for d in res.diagnostics)


def test_protocol_error_tool_call_fails_error(tmp_path):
    events = events_of(
        tmp_path,
        [
            c2s(request(1, "tools/list")),
            s2c(result(1, {"tools": [tool("calc")]})),
            c2s(call(2, "calc", {"x": 1})),
            s2c(error(2, -32602, "Invalid params")),
        ],
    )
    res = check_trace_events(events)

    assert res.valid is False
    assert any(d.category == "error" and "protocol error" in d.message for d in res.diagnostics)


def test_tool_error_passes_normal_fails_strict():
    path = GOLDEN / "session_discover.jsonl"

    normal_res = check_trace_file(path, strict=False)
    assert normal_res.valid is True
    assert len(normal_res.diagnostics) == 0

    strict_res = check_trace_file(path, strict=True)
    assert strict_res.valid is False
    assert any(d.category == "error" and d.strict_only and "no order 0" in d.message for d in strict_res.diagnostics)


def test_tool_arguments_schema_mismatch_fails_schema(tmp_path):
    schema = {
        "type": "object",
        "properties": {"count": {"type": "integer"}},
        "required": ["count"],
    }
    events = events_of(
        tmp_path,
        [
            c2s(request(1, "tools/list")),
            s2c(result(1, {"tools": [tool("order", inputSchema=schema)]})),
            c2s(call(2, "order", {"count": "not-an-int"})),
            s2c(result(2, text("ok"))),
        ],
    )
    res = check_trace_events(events)

    assert res.valid is False
    assert any(d.category == "schema" and "arguments do not match schema" in d.message for d in res.diagnostics)


def test_unoffered_tool_call_fails_schema(tmp_path):
    events = events_of(
        tmp_path,
        [
            c2s(request(1, "tools/list")),
            s2c(result(1, {"tools": [tool("offered_tool")]})),
            c2s(call(2, "secret_tool", {})),
            s2c(result(2, text("ok"))),
        ],
    )
    res = check_trace_events(events)

    assert res.valid is False
    assert any(d.category == "schema" and "had not been offered" in d.message for d in res.diagnostics)


def test_unredacted_secret_fails_security(tmp_path):
    # Construct an event with unredacted bearer token in payload
    events = events_of(
        tmp_path,
        [
            c2s(request(1, "initialize", {"token": "my-secret-token-123456"})),
            s2c(result(1, {})),
        ],
    )
    res = check_trace_events(events)

    assert res.valid is False
    assert any(d.category == "security" and "unredacted secret" in d.message for d in res.diagnostics)


def test_corrupted_file_returns_integrity_error(tmp_path):
    bad = tmp_path / "corrupted.jsonl"
    bad.write_text("not json at all\n")

    res = check_trace_file(bad)
    assert res.valid is False
    assert res.error is not None
    assert any(d.category == "integrity" in d.category for d in res.diagnostics)


def test_headless_trace_file_returns_integrity_error(tmp_path):
    lines = (GOLDEN / "session_basic.jsonl").read_text().splitlines()
    path = tmp_path / "headless.jsonl"
    path.write_text("\n".join(lines[1:]) + "\n")

    res = check_trace_file(path)
    assert res.valid is False
    assert res.error is not None
    assert any(d.category == "integrity" and "session_start" in d.message for d in res.diagnostics)


def test_structural_defect_in_events_fails_integrity(tmp_path):
    events = events_of(tmp_path, [c2s(request(1, "initialize")), s2c(result(1, {}))])
    # Break seq order: set event 1 seq to 99
    events[1] = events[1].model_copy(update={"seq": 99})
    res = check_trace_events(events)

    assert res.valid is False
    assert any(d.category == "integrity" and "structure" in d.message for d in res.diagnostics)


def test_invalid_input_schema_produces_schema_diagnostic(tmp_path):
    # Tool input schema with invalid type
    schema = {"type": 12345}
    events = events_of(
        tmp_path,
        [
            c2s(request(1, "tools/list")),
            s2c(result(1, {"tools": [tool("bad_schema_tool", inputSchema=schema)]})),
            c2s(call(2, "bad_schema_tool", {"x": 1})),
            s2c(result(2, text("ok"))),
        ],
    )
    res = check_trace_events(events)

    assert res.valid is False
    assert any(d.category == "schema" and "invalid tool input schema" in d.message for d in res.diagnostics)


def test_analysis_diagnostics_method_works():
    path = GOLDEN / "session_gateway.jsonl"
    events = read_trace(path)
    analysis = Analysis.__new__(Analysis)  # Or analyze(events)
    from mcph.trace import analyze

    analysis = analyze(events)
    diags = analysis.diagnostics()
    assert diags == ()


def test_format_check_text_single_and_multi():
    res1 = TraceCheckResult(
        path=Path("good.jsonl"),
        session_id="session-1",
        valid=True,
        diagnostics=(),
        messages=10,
        duration_ms=120.0,
    )
    res2 = TraceCheckResult(
        path=Path("bad.jsonl"),
        session_id="session-2",
        valid=False,
        diagnostics=(TraceDiagnostic(message="bad frame", category="protocol", seq=1),),
        messages=5,
        duration_ms=50.0,
    )

    single_good = format_check_text([res1])
    assert "✓ good.jsonl (valid: 10 messages in 120 ms)" in single_good

    single_bad = format_check_text([res2])
    assert "✗ bad.jsonl (FAILED)" in single_bad
    assert "  - [protocol] bad frame" in single_bad

    multi = format_check_text([res1, res2])
    assert "✓ good.jsonl" in multi
    assert "✗ bad.jsonl" in multi
    assert "1 of 2 traces failed." in multi

    multi_all_good = format_check_text([res1, res1])
    assert "All 2 traces passed." in multi_all_good


def test_format_check_json():
    res = TraceCheckResult(
        path=Path("good.jsonl"),
        session_id="session-1",
        valid=True,
        diagnostics=(),
        messages=10,
        duration_ms=120.0,
    )
    out = json.loads(format_check_json([res]))
    assert out["valid"] is True
    assert out["files_checked"] == 1
    assert out["passed"] == 1
    assert out["failed"] == 0
    assert out["results"][0]["path"] == "good.jsonl"
