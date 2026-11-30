"""The thread that writes the trace of a proxy."""

import pytest

from mcph.proxy.recorder import CLIENT_TO_SERVER, SERVER_TO_CLIENT, Recorder, end_trace
from mcph.trace import (
    Message,
    TraceError,
    TraceWriter,
    Upstream,
    check_trace,
    is_complete,
    read_trace,
)

REQUEST = '{"jsonrpc":"2.0","id":1,"method":"ping"}'
RESPONSE = '{"jsonrpc":"2.0","id":1,"result":{}}'


@pytest.fixture
def trace(tmp_path):
    writer = TraceWriter(
        tmp_path / "trace.jsonl",
        proxy_mode="reserialized",
        upstream=Upstream(transport="http", name="docs", url="http://x/mcp"),
    )
    writer.start()
    return writer


def recorded(trace: TraceWriter) -> list[Message]:
    return [event for event in read_trace(trace.path) if isinstance(event, Message)]


def record(trace, handover) -> list[str]:
    """Run ``handover(recorder)`` on a recorder, stop it, and return what it logged."""
    logs: list[str] = []
    recorder = Recorder(trace, logs.append)
    recorder.start()
    handover(recorder)
    recorder.stop()
    return logs


def test_whole_frames_are_written_in_the_order_they_were_handed_over(trace):
    def handover(recorder):
        recorder.frame(CLIENT_TO_SERVER, REQUEST)
        recorder.frame(SERVER_TO_CLIENT, RESPONSE.encode())  # bytes and text are both fine
        recorder.frame(CLIENT_TO_SERVER, '{"jsonrpc":"2.0","method":"notifications/initialized"}')

    assert record(trace, handover) == []

    request, response, notification = recorded(trace)
    assert (request.direction, request.kind, request.method) == ("client_to_server", "request", "ping")
    assert (response.direction, response.kind, response.request_id) == ("server_to_client", "response", 1)
    assert response.latency_ms is not None  # it is paired with the request that came first
    assert notification.kind == "notification"


def test_a_frame_is_tagged_with_the_server_it_is_of_and_each_server_pairs_its_own_ids(tmp_path):
    trace = TraceWriter(
        tmp_path / "gateway.jsonl",
        proxy_mode="reserialized",
        upstreams=[Upstream(transport="stdio", name="a"), Upstream(transport="stdio", name="b")],
    )
    trace.start()

    def handover(recorder):
        recorder.frame(CLIENT_TO_SERVER, REQUEST, server="a")
        recorder.frame(CLIENT_TO_SERVER, REQUEST, server="b")  # the same id: another server
        recorder.frame(SERVER_TO_CLIENT, RESPONSE, server="b")
        recorder.frame(SERVER_TO_CLIENT, RESPONSE, server="a")
        recorder.frame(CLIENT_TO_SERVER, REQUEST)  # a frame of no server in particular

    assert record(trace, handover) == []
    trace.end()

    messages = recorded(trace)
    assert [m.server for m in messages] == ["a", "b", "b", "a", None]
    assert [m.latency_ms is not None for m in messages if m.kind == "response"] == [True, True]


def test_chunks_are_cut_into_frames_and_a_frame_may_span_several(trace):
    def handover(recorder):
        recorder.chunk(CLIENT_TO_SERVER, (REQUEST + "\n" + REQUEST[:20]).encode())
        recorder.chunk(CLIENT_TO_SERVER, (REQUEST[20:] + "\n").encode())

    record(trace, handover)

    first, second = recorded(trace)
    assert first.payload == second.payload == {"jsonrpc": "2.0", "id": 1, "method": "ping"}


def test_a_last_frame_without_a_newline_is_written_when_the_recorder_stops(trace):
    record(trace, lambda recorder: recorder.chunk(SERVER_TO_CLIENT, RESPONSE.encode()))

    [message] = recorded(trace)
    assert message.kind == "response"


def test_the_two_directions_keep_the_order_of_the_calls(trace):
    def handover(recorder):
        for _ in range(20):
            recorder.chunk(CLIENT_TO_SERVER, b'{"jsonrpc":"2.0","method":"a"}\n')
            recorder.chunk(SERVER_TO_CLIENT, b'{"jsonrpc":"2.0","method":"b"}\n')

    record(trace, handover)

    methods = [m.method for m in recorded(trace)]
    assert methods == ["a", "b"] * 20
    assert check_trace(read_trace(trace.path)) == []


def test_a_trace_that_fails_is_reported_once_and_then_ignored(trace, monkeypatch):
    calls = []

    def broken(self, *args, **kwargs):
        calls.append(args)
        raise OSError("disk full")

    monkeypatch.setattr(TraceWriter, "message", broken)

    def handover(recorder):
        for _ in range(5):
            recorder.frame(CLIENT_TO_SERVER, REQUEST)

    logs = record(trace, handover)

    assert logs == ["mcph proxy: the trace stopped (OSError: disk full); forwarding goes on"]
    assert len(calls) == 1  # it is not tried again


def test_an_error_of_the_trace_itself_is_reported_with_its_own_message(trace, monkeypatch):
    def broken(self, *args, **kwargs):
        raise TraceError("the trace file went away")

    monkeypatch.setattr(TraceWriter, "message", broken)

    logs = record(trace, lambda recorder: recorder.frame(CLIENT_TO_SERVER, REQUEST))

    assert logs == ["mcph proxy: the trace stopped (the trace file went away); forwarding goes on"]


def test_ending_a_trace_writes_the_end_and_a_trace_that_cannot_be_ended_is_let_be(trace, monkeypatch):
    record(trace, lambda recorder: recorder.frame(CLIENT_TO_SERVER, REQUEST))
    end_trace(trace, 0)
    assert is_complete(read_trace(trace.path))

    def broken(self, **kwargs):
        raise TraceError("already failed")

    monkeypatch.setattr(TraceWriter, "end", broken)
    end_trace(trace, 1)  # does not raise: the trace has said what was wrong


def test_the_end_of_a_session_without_an_exit_code(trace):
    end_trace(trace, None)

    [*_, end] = read_trace(trace.path)
    assert end.exit_code is None
