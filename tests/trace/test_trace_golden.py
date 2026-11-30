import json
import runpy
from pathlib import Path

import pytest

from mcph.trace import Message, check_trace, event_json_schema, is_complete, read_trace
from trace_scenarios import SCENARIOS, Ticks, write_cut_short

GOLDEN = Path(__file__).parent / "golden"
SCHEMA_FILE = Path(__file__).parents[2] / "docs" / "trace-event.schema.json"


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_the_writer_reproduces_a_golden_file_byte_for_byte(name, tmp_path):
    path = tmp_path / "trace.jsonl"

    SCENARIOS[name](path, Ticks())

    assert path.read_bytes() == (GOLDEN / f"{name}.jsonl").read_bytes()


def test_the_writer_reproduces_the_golden_file_of_a_cut_short_session(tmp_path):
    path = tmp_path / "trace.jsonl"

    trace = write_cut_short(path, Ticks())
    try:
        assert path.read_bytes() == (GOLDEN / "session_cut_short.jsonl").read_bytes()
    finally:
        trace.end()


@pytest.mark.parametrize("name", [*sorted(SCENARIOS), "session_cut_short"])
def test_every_golden_file_reads_back_into_a_sound_trace(name):
    events = read_trace(GOLDEN / f"{name}.jsonl")

    assert check_trace(events) == []
    assert is_complete(events) is (name != "session_cut_short")


def test_the_basic_session_has_every_kind_of_frame():
    events = read_trace(GOLDEN / "session_basic.jsonl")

    kinds = {event.kind for event in events if isinstance(event, Message)}
    directions = {event.direction for event in events if isinstance(event, Message)}

    assert kinds == {"request", "response", "error", "notification", "batch", "invalid"}
    assert directions == {"client_to_server", "server_to_client"}


def test_the_basic_session_pairs_requests_and_responses_with_their_latency():
    messages = [e for e in read_trace(GOLDEN / "session_basic.jsonl") if isinstance(e, Message)]

    latencies = {m.request_id: m.latency_ms for m in messages if m.kind in ("response", "error")}

    assert all(value is not None for value in latencies.values())
    assert set(latencies) == {0, 1, "srv-1", 2, 3}


def test_the_redacted_session_hides_secrets_and_counts_them():
    messages = [e for e in read_trace(GOLDEN / "session_redacted.jsonl") if isinstance(e, Message)]

    assert [m.redacted for m in messages] == [3, 3, 1, 0]
    text = (GOLDEN / "session_redacted.jsonl").read_text()
    for secret in ("s3cr3t-value-123", "abc.def.ghi", "k-1234567890", "x-token-value", "qqq123", "eyJhbGci"):
        assert secret not in text
    assert "keep-me" in text  # progressToken is not a secret


def test_the_unredacted_session_keeps_everything_and_says_so():
    events = read_trace(GOLDEN / "session_unredacted.jsonl")

    assert events[0].redaction is False
    assert "k-1234567890" in (GOLDEN / "session_unredacted.jsonl").read_text()


def test_the_command_that_regenerates_the_schema_prints_the_checked_in_file(capsys):
    runpy.run_module("mcph.trace", run_name="__main__")

    assert capsys.readouterr().out == SCHEMA_FILE.read_text()


def test_the_checked_in_json_schema_is_the_one_the_models_describe():
    assert json.loads(SCHEMA_FILE.read_text()) == event_json_schema(), (
        "docs/trace-event.schema.json is out of date: "
        "run `uv run python -m mcph.trace > docs/trace-event.schema.json`"
    )
