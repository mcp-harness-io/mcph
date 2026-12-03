import json
import runpy
from pathlib import Path

import pytest

from mcph.trace import Message, check_trace, event_json_schema, is_complete, read_trace
from trace_scenarios import SCENARIOS, Ticks, write_cut_short

GOLDEN = Path(__file__).parent / "golden"
SCHEMA_FILE = Path(__file__).parents[2] / "schemas" / "trace-event.schema.json"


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


def test_the_gateway_session_names_its_servers_and_tells_the_client_s_frames_from_the_servers_by_the_server():
    events = read_trace(GOLDEN / "session_gateway.jsonl")
    start = events[0]
    messages = [e for e in events if isinstance(e, Message)]

    assert start.upstream is None
    assert [(u.name, u.transport) for u in start.upstreams] == [("orders", "stdio"), ("billing", "http")]
    assert start.namespace_tools is True and start.proxy_mode == "reserialized"
    assert {m.server for m in messages} == {None, "orders", "billing"}
    # the frames without a server are the conversation of the client with the gateway
    client = [m for m in messages if m.server is None]
    assert [m.method for m in client if m.direction == "client_to_server" and m.method] == [
        "initialize",
        "notifications/initialized",
        "tools/list",
        "tools/call",
    ]
    merged = next(m for m in client if m.kind == "response" and m.request_id == 2)
    assert [tool["name"] for tool in merged.payload["result"]["tools"]] == ["orders_get_order", "billing_get_order", "billing_pay"]
    # and those with one are the conversation of the gateway with that server, which knows its own names
    call = next(m for m in messages if m.server == "billing" and m.method == "tools/call")
    assert call.payload["params"]["name"] == "pay"
    assert check_trace(events) == []


def test_every_conversation_of_a_gateway_has_its_own_ids_and_each_answer_is_paired_with_its_own_request():
    messages = [e for e in read_trace(GOLDEN / "session_gateway.jsonl") if isinstance(e, Message)]
    answers = [m for m in messages if m.kind == "response"]

    # the client and both servers use the ids 1, 2 and 3: the same id in three conversations
    assert {(m.server, m.request_id) for m in answers if m.request_id == 2} == {(None, 2), ("orders", 2), ("billing", 2)}
    for answer in answers:
        asked = [
            m
            for m in messages
            if m.kind == "request"
            and m.server == answer.server
            and m.request_id == answer.request_id
            and m.direction != answer.direction
            and m.seq < answer.seq
        ][-1]  # the last such request before the answer: the one of its own conversation
        assert answer.latency_ms == round(answer.elapsed_ms - asked.elapsed_ms, 3), (answer.server, answer.request_id)
    # the client's list waited for both servers' answers: it took longer than the answer of either server
    lists = {m.server: m.latency_ms for m in answers if m.request_id == 2}
    assert lists[None] > lists["orders"] and lists[None] > lists["billing"]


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
        "schemas/trace-event.schema.json is out of date: "
        "run `uv run python -m mcph.trace > schemas/trace-event.schema.json`"
    )
