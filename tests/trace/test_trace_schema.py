import json
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from mcph.trace import (
    SCHEMA_VERSION,
    Message,
    SessionEnd,
    SessionStart,
    Upstream,
    event_json_schema,
    parse_event,
)

COMMON = {
    "schema_version": 1,
    "session_id": "20261130T101503Z-3f9a1c",
    "seq": 0,
    "ts": "2026-11-30T10:15:03.412Z",
    "elapsed_ms": 0.0,
    "proxy_mode": "passthrough",
}
START = {
    **COMMON,
    "type": "session_start",
    "mcph_version": "0.3.0",
    "upstream": {"transport": "stdio", "command": ["uv", "run"]},
    "redaction": True,
}
MESSAGE = {
    **COMMON,
    "seq": 1,
    "type": "message",
    "direction": "client_to_server",
    "kind": "request",
    "method": "tools/list",
    "request_id": 1,
    "payload": {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    "size_bytes": 46,
}
END = {**COMMON, "seq": 2, "type": "session_end", "messages": 1, "duration_ms": 12.5}


def test_the_version_of_the_format_is_one():
    assert SCHEMA_VERSION == 1


def test_each_kind_of_event_is_read_into_its_model():
    assert isinstance(parse_event(json.dumps(START)), SessionStart)
    assert isinstance(parse_event(json.dumps(MESSAGE)), Message)
    assert isinstance(parse_event(json.dumps(END)), SessionEnd)


def test_a_line_can_be_read_from_bytes():
    assert isinstance(parse_event(json.dumps(MESSAGE).encode()), Message)


def test_fields_that_are_left_out_are_none_or_their_default():
    message = parse_event(json.dumps(MESSAGE))

    assert message.server is None and message.latency_ms is None
    assert message.redacted == 0
    assert parse_event(json.dumps(END)).exit_code is None
    assert parse_event(json.dumps(START)).upstream.url is None


def test_fields_a_reader_does_not_know_are_ignored():
    event = parse_event(json.dumps({**MESSAGE, "something_new": [1, 2, 3]}))

    assert isinstance(event, Message) and not hasattr(event, "something_new")


def test_a_version_this_reader_does_not_know_is_refused():
    with pytest.raises(ValidationError, match="schema_version"):
        parse_event(json.dumps({**MESSAGE, "schema_version": 2}))


@pytest.mark.parametrize(
    "change",
    [
        {"type": "session_resume"},
        {"seq": -1},
        {"elapsed_ms": -0.5},
        {"proxy_mode": "partial"},
        {"direction": "sideways"},
        {"kind": "banana"},
        {"size_bytes": -1},
        {"redacted": -1},
        {"ts": "yesterday"},
    ],
)
def test_a_bad_value_is_refused(change):
    with pytest.raises(ValidationError):
        parse_event(json.dumps({**MESSAGE, **change}))


@pytest.mark.parametrize("missing", ["session_id", "seq", "ts", "elapsed_ms", "proxy_mode", "kind", "direction", "size_bytes"])
def test_a_missing_required_field_is_refused(missing):
    data = {key: value for key, value in MESSAGE.items() if key != missing}

    with pytest.raises(ValidationError):
        parse_event(json.dumps(data))


def test_the_payload_may_be_any_json():
    for payload in ({"a": 1}, [1, 2], "text", 42, None, True):
        event = parse_event(json.dumps({**MESSAGE, "payload": payload}))
        assert event.payload == payload


def test_the_request_id_is_an_integer_or_a_string():
    assert parse_event(json.dumps({**MESSAGE, "request_id": "abc"})).request_id == "abc"
    assert parse_event(json.dumps({**MESSAGE, "request_id": 7})).request_id == 7


def test_a_timestamp_is_written_as_utc_with_milliseconds_and_a_z():
    start = SessionStart(
        session_id="s",
        seq=0,
        ts=datetime(2026, 11, 30, 11, 15, 3, 412987, tzinfo=timezone(timedelta(hours=1))),
        elapsed_ms=0,
        proxy_mode="passthrough",
        mcph_version="x",
        upstream=Upstream(transport="stdio"),
        redaction=True,
    )

    assert json.loads(start.model_dump_json())["ts"] == "2026-11-30T10:15:03.412Z"
    assert parse_event(start.model_dump_json()).ts == datetime(2026, 11, 30, 10, 15, 3, 412000, tzinfo=UTC)


def test_the_json_schema_describes_all_three_events():
    schema = event_json_schema()

    assert set(schema["$defs"]) == {"Message", "SessionEnd", "SessionStart", "Upstream"}
    assert schema["discriminator"]["propertyName"] == "type"


def test_a_header_without_any_server_is_refused():
    without = {key: value for key, value in START.items() if key != "upstream"}

    with pytest.raises(ValidationError, match="upstream, or upstreams"):
        parse_event(json.dumps(without))
    with pytest.raises(ValidationError, match="upstream, or upstreams"):
        parse_event(json.dumps({**without, "upstreams": []}))


def test_a_header_of_a_gateway_has_upstreams_in_place_of_upstream():
    without = {key: value for key, value in START.items() if key != "upstream"}
    servers = [{"transport": "stdio", "name": "a"}, {"transport": "http", "name": "b", "url": "http://x/mcp"}]

    start = parse_event(json.dumps({**without, "upstreams": servers, "namespace_tools": True}))

    assert start.upstream is None and [u.name for u in start.upstreams] == ["a", "b"]
    assert start.namespace_tools is True


def test_the_header_of_a_single_server_is_still_valid_and_has_neither_new_field():
    start = parse_event(json.dumps(START))

    assert start.upstreams is None and start.namespace_tools is None
