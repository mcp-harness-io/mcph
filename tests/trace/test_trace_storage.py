import re
from datetime import UTC, datetime, timedelta

import pytest

from mcph.trace import (
    Message,
    Redactor,
    SessionEnd,
    SessionStart,
    TraceError,
    TraceWriter,
    Upstream,
    check_trace,
    default_trace_path,
    is_complete,
    new_session_id,
    read_trace,
)
from trace_scenarios import C2S, S2C, Ticks, writer

REQUEST = '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
RESPONSE = '{"jsonrpc":"2.0","id":1,"result":{"tools":[]}}'


@pytest.fixture
def ticks():
    return Ticks()


@pytest.fixture
def path(tmp_path):
    return tmp_path / ".mcph" / "traces" / "session.jsonl"


# --- the session -----------------------------------------------------------------------------


def test_a_session_is_a_start_its_messages_and_an_end(path, ticks):
    with writer(path, ticks) as trace:
        trace.message(C2S, REQUEST)
        trace.message(S2C, RESPONSE)
        trace.end(exit_code=0)

    events = read_trace(path)

    assert [type(event) for event in events] == [SessionStart, Message, Message, SessionEnd]
    assert [event.seq for event in events] == [0, 1, 2, 3]
    assert check_trace(events) == [] and is_complete(events)
    start, first, second, end = events
    assert (start.proxy_mode, start.mcph_version, start.redaction) == ("passthrough", "0.0.0-test", True)
    assert start.upstream == Upstream(transport="stdio", command=["uv", "run", "python", "src/server.py"])
    assert (first.direction, first.kind, first.method, first.request_id) == (C2S, "request", "tools/list", 1)
    assert (second.direction, second.kind, second.latency_ms) == (S2C, "response", 10.0)
    assert (end.exit_code, end.messages) == (0, 2)


def test_every_event_carries_the_session_and_the_proxy_mode(path, ticks):
    with writer(path, ticks, proxy_mode="reserialized") as trace:
        trace.message(C2S, REQUEST)

    assert {(e.session_id, e.proxy_mode) for e in read_trace(path)} == {
        ("20261130T101503Z-3f9a1c", "reserialized")
    }


def test_time_moves_forward_in_the_events(path, ticks):
    with writer(path, ticks) as trace:
        trace.message(C2S, REQUEST)
        trace.message(S2C, RESPONSE)

    events = read_trace(path)

    assert [event.elapsed_ms for event in events] == [0.0, 10.0, 20.0, 30.0]
    assert events[-1].duration_ms == 30.0
    assert [event.ts.isoformat() for event in events][0] == "2026-11-30T10:15:03.422000+00:00"


def test_leaving_the_with_block_ends_the_session_without_an_exit_code(path, ticks):
    with writer(path, ticks) as trace:
        trace.message(C2S, REQUEST)

    end = read_trace(path)[-1]

    assert isinstance(end, SessionEnd) and end.exit_code is None and end.messages == 1


def test_a_session_ends_only_once(path, ticks):
    trace = writer(path, ticks)
    trace.start()
    trace.end(exit_code=3)
    trace.end(exit_code=4)

    events = read_trace(path)

    assert [type(e) for e in events] == [SessionStart, SessionEnd]
    assert events[-1].exit_code == 3


def test_ending_a_session_that_never_started_does_nothing(path, ticks):
    writer(path, ticks).end()

    assert not path.exists()


def test_every_event_is_on_disk_as_soon_as_it_is_written(path, ticks):
    trace = writer(path, ticks)
    trace.start()
    trace.message(C2S, REQUEST)

    # No end() and no close(): what a crash would leave behind.
    events = read_trace(path)
    trace.end()

    assert [type(e) for e in events] == [SessionStart, Message]
    assert not is_complete(events) and check_trace(events) == []


def test_the_default_redactor_hides_secrets_and_the_header_says_so(path, ticks):
    with writer(path, ticks) as trace:
        event = trace.message(C2S, '{"id":1,"method":"x","params":{"token":"abcdef"}}')

    assert event.payload["params"]["token"] == "***" and event.redacted == 1
    assert read_trace(path)[0].redaction is True


def test_a_disabled_redactor_leaves_the_secrets_and_the_header_says_so(path, ticks):
    with writer(path, ticks, redactor=Redactor(enabled=False)) as trace:
        event = trace.message(C2S, '{"id":1,"method":"x","params":{"token":"abcdef"}}')

    assert event.payload["params"]["token"] == "abcdef" and event.redacted == 0
    assert read_trace(path)[0].redaction is False


def test_a_trace_needs_a_server_or_several(path):
    with pytest.raises(ValueError, match="upstream, or upstreams"):
        TraceWriter(path, proxy_mode="reserialized")
    with pytest.raises(ValueError, match="upstream, or upstreams"):
        TraceWriter(path, proxy_mode="reserialized", upstreams=[])


def test_a_gateway_names_its_servers_instead_of_one_and_says_whether_names_were_prefixed(path, ticks):
    servers = [Upstream(transport="stdio", name="a", command=["x"]), Upstream(transport="http", name="b", url="http://x/mcp")]

    with writer(path, ticks, upstreams=servers, namespace_tools=False, proxy_mode="reserialized"):
        pass

    start = read_trace(path)[0]
    assert start.upstream is None and start.upstreams == servers and start.namespace_tools is False
    line = path.read_text().splitlines()[0]
    assert '"upstream":' not in line.replace('"upstreams":', "")  # no single server in the header


def test_a_single_server_has_no_upstreams_and_no_namespace_flag(path, ticks):
    with writer(path, ticks):
        pass

    line = path.read_text().splitlines()[0]
    assert '"upstreams"' not in line and '"namespace_tools"' not in line


def test_every_server_of_a_gateway_is_redacted_too(path, ticks):
    servers = [
        Upstream(transport="http", url="https://example.com/mcp?key=s3cr3t-value", name="docs"),
        Upstream(transport="stdio", name="local", command=["server", "--token", "s3cr3t-value"]),
    ]

    with writer(path, ticks, upstreams=servers, redactor=Redactor(["s3cr3t-value"])):
        pass

    start = read_trace(path)[0]
    assert start.upstreams[0].url == "https://example.com/mcp?key=***"
    assert start.upstreams[1].command == ["server", "--token", "***"]
    assert "s3cr3t-value" not in path.read_text()


def test_the_upstream_is_redacted_too(path, ticks):
    upstream = Upstream(transport="http", url="https://example.com/mcp?key=s3cr3t-value", name="docs")

    with writer(path, ticks, upstream=upstream, redactor=Redactor(["s3cr3t-value"])):
        pass

    assert read_trace(path)[0].upstream.url == "https://example.com/mcp?key=***"


# --- the frames ------------------------------------------------------------------------------


def test_the_size_is_that_of_the_frame_as_sent_before_redaction(path, ticks):
    frame = '{"id":1,"method":"x","params":{"token":"a-very-long-secret-value-indeed"}}'

    with writer(path, ticks) as trace:
        event = trace.message(C2S, frame)

    assert event.size_bytes == len(frame.encode()) and "a-very-long" not in str(event.payload)


def test_the_size_counts_bytes_not_characters(path, ticks):
    with writer(path, ticks) as trace:
        text = trace.message(S2C, '{"id":1,"result":"zażółć ☃"}')
        raw = trace.message(S2C, '{"id":2,"result":"zażółć ☃"}'.encode())

    assert text.size_bytes == raw.size_bytes == len('{"id":1,"result":"zażółć ☃"}'.encode())
    assert text.size_bytes > len('{"id":1,"result":"zażółć ☃"}')


def test_bytes_that_are_not_utf_8_are_recorded_as_an_invalid_frame(path, ticks):
    with writer(path, ticks) as trace:
        event = trace.message(S2C, b"\xff\xfe broken")

    assert event.kind == "invalid" and event.size_bytes == 9
    assert "broken" in event.payload and "�" in event.payload


def test_the_trace_file_is_plain_ascii_with_one_event_per_line(path, ticks):
    with writer(path, ticks) as trace:
        trace.message(S2C, '{"id":1,"result":"zażółć ☃   line separator"}')

    raw = path.read_bytes()
    raw.decode("ascii")  # raises if anything is not ASCII
    lines = raw.split(b"\n")
    assert lines[-1] == b"" and len(lines) == 4  # start, message, end, and the empty rest
    assert read_trace(path)[1].payload["result"].startswith("zażółć ☃")


# --- when a frame was seen -------------------------------------------------------------------


def test_the_clocks_can_be_read_at_any_time(path, ticks):
    trace = writer(path, ticks)

    wall, mono = trace.observe()

    assert wall == datetime(2026, 11, 30, 10, 15, 3, 422000, tzinfo=UTC) and mono == 100.01


def test_a_frame_is_stamped_with_the_time_it_was_seen_not_the_time_it_is_written(path, ticks):
    with writer(path, ticks) as trace:
        seen = trace.observe()
        for _ in range(50):  # a lot of time goes by before the frame is written
            trace.observe()
        event = trace.message(C2S, REQUEST, observed=seen)

    assert event.elapsed_ms == 10.0
    assert event.ts == datetime(2026, 11, 30, 10, 15, 3, 432000, tzinfo=UTC)


def test_a_frame_seen_before_the_one_written_earlier_is_not_stamped_before_it(path, ticks):
    with writer(path, ticks) as trace:
        early = trace.observe()
        late = trace.observe()
        first = trace.message(C2S, REQUEST, observed=late)
        second = trace.message(S2C, RESPONSE, observed=early)

    assert second.elapsed_ms == first.elapsed_ms and second.ts == first.ts
    assert second.latency_ms == 0.0
    assert check_trace(read_trace(path)) == []


# --- latency ---------------------------------------------------------------------------------


def test_a_response_has_the_time_since_its_request(path, ticks):
    with writer(path, ticks) as trace:
        request = trace.message(C2S, REQUEST)
        trace.message(S2C, '{"jsonrpc":"2.0","method":"notifications/progress"}')
        response = trace.message(S2C, RESPONSE)

    assert request.latency_ms is None
    assert response.latency_ms == 20.0


def test_an_error_has_a_latency_too(path, ticks):
    with writer(path, ticks) as trace:
        trace.message(C2S, REQUEST)
        error = trace.message(S2C, '{"jsonrpc":"2.0","id":1,"error":{"code":1,"message":"m"}}')

    assert error.kind == "error" and error.latency_ms == 10.0


def test_a_request_from_the_server_is_answered_by_the_client(path, ticks):
    with writer(path, ticks) as trace:
        trace.message(S2C, '{"jsonrpc":"2.0","id":"s1","method":"sampling/createMessage"}')
        answer = trace.message(C2S, '{"jsonrpc":"2.0","id":"s1","result":{}}')

    assert answer.latency_ms == 10.0


def test_the_same_id_in_the_two_directions_is_not_mixed_up(path, ticks):
    with writer(path, ticks) as trace:
        trace.message(C2S, '{"jsonrpc":"2.0","id":1,"method":"tools/call"}')
        trace.message(S2C, '{"jsonrpc":"2.0","id":1,"method":"sampling/createMessage"}')
        server_request_answered = trace.message(C2S, '{"jsonrpc":"2.0","id":1,"result":{}}')
        client_request_answered = trace.message(S2C, '{"jsonrpc":"2.0","id":1,"result":{}}')

    assert server_request_answered.latency_ms == 10.0
    assert client_request_answered.latency_ms == 30.0


def test_a_response_without_a_request_has_no_latency(path, ticks):
    with writer(path, ticks) as trace:
        response = trace.message(S2C, RESPONSE)

    assert response.latency_ms is None


def test_a_request_is_answered_only_once(path, ticks):
    with writer(path, ticks) as trace:
        trace.message(C2S, REQUEST)
        first = trace.message(S2C, RESPONSE)
        second = trace.message(S2C, RESPONSE)

    assert first.latency_ms == 10.0 and second.latency_ms is None


def test_ids_of_different_servers_are_kept_apart(path, ticks):
    with writer(path, ticks) as trace:
        trace.message(C2S, REQUEST, server="a")
        trace.message(C2S, REQUEST, server="b")
        from_b = trace.message(S2C, RESPONSE, server="b")
        from_a = trace.message(S2C, RESPONSE, server="a")

    assert (from_b.latency_ms, from_a.latency_ms) == (10.0, 30.0)
    assert (from_a.server, from_b.server) == ("a", "b")


def test_an_error_with_a_null_id_has_no_latency(path, ticks):
    with writer(path, ticks) as trace:
        error = trace.message(S2C, '{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"parse"}}')

    assert error.kind == "error" and error.request_id is None and error.latency_ms is None


# --- the file --------------------------------------------------------------------------------


def test_the_file_is_readable_only_by_its_owner(path, ticks):
    with writer(path, ticks):
        pass

    assert path.stat().st_mode & 0o777 == 0o600


def test_an_existing_trace_is_never_overwritten(path, ticks):
    path.parent.mkdir(parents=True)
    path.write_text("precious\n")

    with pytest.raises(TraceError) as excinfo:
        writer(path, ticks).start()

    assert str(excinfo.value) == f"{path} already exists; a trace is never overwritten"
    assert path.read_text() == "precious\n"


def test_a_directory_that_cannot_be_created_is_reported(tmp_path, ticks):
    blocker = tmp_path / "blocker"
    blocker.write_text("x")  # a file where the directory should be

    with pytest.raises(TraceError, match="cannot create .*blocker: "):
        writer(blocker / "session.jsonl", ticks).start()


def test_a_file_that_cannot_be_created_is_reported(tmp_path, ticks):
    folder = tmp_path / "locked"
    folder.mkdir()
    folder.chmod(0o500)  # no right to create files in it
    try:
        with pytest.raises(TraceError, match="cannot create .*session.jsonl: "):
            writer(folder / "session.jsonl", ticks).start()
    finally:
        folder.chmod(0o700)


def test_a_failure_to_write_is_reported_as_a_trace_error(path, ticks):
    trace = writer(path, ticks)
    trace.start()

    class Full:
        def write(self, text):
            raise OSError(28, "No space left on device")

        def flush(self):  # pragma: no cover - never reached
            pass

        def close(self):
            pass

    trace._file.close()
    trace._file = Full()

    with pytest.raises(TraceError, match="cannot write .*No space left on device"):
        trace.message(C2S, REQUEST)


def test_the_mcph_directory_gets_a_gitignore_that_ignores_everything(path, ticks):
    with writer(path, ticks):
        pass

    assert (path.parent.parent / ".gitignore").read_text() == "*\n"


def test_an_existing_gitignore_is_left_alone(path, ticks):
    (path.parent.parent).mkdir(parents=True)
    (path.parent.parent / ".gitignore").write_text("mine\n")

    with writer(path, ticks):
        pass

    assert (path.parent.parent / ".gitignore").read_text() == "mine\n"


def test_a_trace_outside_a_mcph_directory_leaves_no_gitignore(tmp_path, ticks):
    target = tmp_path / "elsewhere" / "session.jsonl"

    with writer(target, ticks):
        pass

    assert not list(tmp_path.rglob(".gitignore"))


# --- ids and paths ---------------------------------------------------------------------------


def test_a_session_id_is_sortable_and_unique():
    ids = {new_session_id() for _ in range(50)}

    assert len(ids) == 50
    assert all(re.fullmatch(r"\d{8}T\d{6}Z-[0-9a-f]{6}", session_id) for session_id in ids)


def test_a_session_id_starts_with_the_time_in_utc():
    assert new_session_id(datetime(2026, 12, 1, 9, 5, 7, tzinfo=UTC)).startswith("20261201T090507Z-")


def test_a_writer_makes_up_a_session_id_from_its_clock(path, ticks):
    trace = TraceWriter(
        path,
        proxy_mode="passthrough",
        upstream=Upstream(transport="stdio"),
        clock=ticks.now,
        monotonic=ticks.monotonic,
    )

    assert trace.session_id.startswith("20261130T101503Z-")


def test_the_real_clocks_are_used_by_default(path):
    before = datetime.now(UTC)

    with TraceWriter(path, proxy_mode="passthrough", upstream=Upstream(transport="stdio")) as trace:
        trace.message(C2S, REQUEST)

    events = read_trace(path)
    assert all(before <= event.ts.replace(microsecond=0) + timedelta(seconds=1) for event in events)
    assert all(event.ts <= datetime.now(UTC) for event in events)
    assert events[0].elapsed_ms == 0.0 and 0 <= events[1].elapsed_ms <= events[2].elapsed_ms
    assert trace.session_id.startswith(f"{before:%Y%m%d}")


def test_the_default_place_of_a_trace(tmp_path):
    assert default_trace_path(tmp_path, "abc") == tmp_path / ".mcph" / "traces" / "abc.jsonl"


# --- reading ---------------------------------------------------------------------------------


def test_blank_lines_in_a_trace_are_skipped(path, ticks):
    with writer(path, ticks):
        pass
    path.write_text("\n" + path.read_text() + "\n\n")

    assert len(read_trace(path)) == 2


def test_a_bad_event_is_reported_with_its_file_and_line(path, ticks):
    with writer(path, ticks) as trace:
        trace.message(C2S, REQUEST)
    lines = path.read_text().splitlines()
    lines[1] = lines[1].replace('"seq":1', '"seq":-1')
    path.write_text("\n".join(lines) + "\n")

    with pytest.raises(TraceError) as excinfo:
        read_trace(path)

    assert str(excinfo.value).startswith(f"{path}:2: seq: ")


def test_a_line_that_is_not_json_is_reported_with_its_line(path):
    path.parent.mkdir(parents=True)
    path.write_text("not json at all\n")

    with pytest.raises(TraceError, match=r":1: "):
        read_trace(path)


def test_an_unknown_kind_of_event_is_reported(path):
    path.parent.mkdir(parents=True)
    path.write_text('{"type":"session_resume","schema_version":1}\n')

    with pytest.raises(TraceError, match=r":1: "):
        read_trace(path)


def test_a_file_that_cannot_be_read_is_reported(tmp_path):
    with pytest.raises(TraceError, match="cannot read .*missing.jsonl"):
        read_trace(tmp_path / "missing.jsonl")


# --- checking the structure ------------------------------------------------------------------


def events_of(path, ticks, *frames):
    with writer(path, ticks) as trace:
        for direction, frame in frames:
            trace.message(direction, frame)
    return read_trace(path)


def test_a_sound_trace_has_no_problems(path, ticks):
    assert check_trace(events_of(path, ticks, (C2S, REQUEST), (S2C, RESPONSE))) == []


def test_an_empty_trace_is_a_problem():
    assert check_trace([]) == ["the trace has no events"]


def test_a_trace_must_start_with_session_start(path, ticks):
    events = events_of(path, ticks, (C2S, REQUEST))

    assert "the first event is not session_start" in check_trace(events[1:])


def test_a_gap_in_the_sequence_is_a_problem(path, ticks):
    events = events_of(path, ticks, (C2S, REQUEST), (S2C, RESPONSE))

    problems = check_trace([events[0], events[2], events[3]])

    assert "event 1 has seq 2, expected 1" in problems


def test_events_of_two_sessions_are_a_problem(path, ticks):
    events = events_of(path, ticks, (C2S, REQUEST))
    events[1] = events[1].model_copy(update={"session_id": "other"})

    assert "event 1 belongs to session other, not 20261130T101503Z-3f9a1c" in check_trace(events)


def test_time_going_back_is_a_problem(path, ticks):
    events = events_of(path, ticks, (C2S, REQUEST), (S2C, RESPONSE))
    events[2] = events[2].model_copy(update={"elapsed_ms": 1.0})

    assert "event 2 is earlier than the one before it" in check_trace(events)


def test_a_second_start_is_a_problem(path, ticks):
    events = events_of(path, ticks, (C2S, REQUEST))
    events.insert(1, events[0].model_copy(update={"seq": 1}))

    assert "event 1 is a second session_start" in check_trace(events)


def test_an_end_that_is_not_last_is_a_problem(path, ticks):
    events = events_of(path, ticks, (C2S, REQUEST))
    events.append(events[1].model_copy(update={"seq": 3}))

    assert "session_end is event 2, not the last" in check_trace(events)


def test_an_end_that_miscounts_the_messages_is_a_problem(path, ticks):
    events = events_of(path, ticks, (C2S, REQUEST))
    events[-1] = events[-1].model_copy(update={"messages": 5})

    assert "session_end says 5 messages, the trace has 1" in check_trace(events)


def test_a_trace_is_complete_only_with_its_end(path, ticks):
    events = events_of(path, ticks, (C2S, REQUEST))

    assert is_complete(events)
    assert not is_complete(events[:-1])
    assert not is_complete([])
