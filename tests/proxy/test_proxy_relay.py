"""The relay between a client and a server, driven in-process with streams in memory."""

import asyncio
import math
import os
import signal
import time
from contextlib import asynccontextmanager
from functools import partial

import anyio
import pytest
from mcp.shared.inbound import MCP_PROTOCOL_VERSION_HEADER
from mcp.shared.message import ClientMessageMetadata, SessionMessage
from mcp_types import (
    INTERNAL_ERROR,
    PARSE_ERROR,
    PROTOCOL_VERSION_META_KEY,
    JSONRPCError,
    jsonrpc_message_adapter,
)

from mcph.proxy import relay as relay_module
from mcph.proxy.recorder import Recorder
from mcph.proxy.relay import Session, relay, run, serve
from mcph.proxy.stdio import NotJsonRpc
from mcph.trace import Message, TraceWriter, Upstream, check_trace, read_trace
from mcph.proxy.upstream import HttpUpstream


def parse(message: dict) -> SessionMessage:
    return SessionMessage(jsonrpc_message_adapter.validate_python(message, by_name=False))


class Side:
    """One end of the relay as the test sees it: what the peer says, and what the relay says to it."""

    def __init__(self) -> None:
        self._says, inbox = anyio.create_memory_object_stream[SessionMessage | Exception](math.inf)
        outbox, self._hears = anyio.create_memory_object_stream[SessionMessage](math.inf)
        self.streams = (inbox, outbox)
        self.left = False  # whether the connection to this side was left properly

    def say(self, message: dict | Exception) -> None:
        self._says.send_nowait(parse(message) if isinstance(message, dict) else message)

    def hangs_up(self) -> None:
        self._says.close()

    def heard(self) -> list[SessionMessage]:
        """Everything the relay has said to this side so far (it is removed as it is read)."""
        heard = []
        while True:
            try:
                heard.append(self._hears.receive_nowait())
            except anyio.WouldBlock:
                return heard


class Heard:
    """What the relay has said to a side, collected as it arrives."""

    def __init__(self, side: Side) -> None:
        self.side, self.messages = side, []

    def __call__(self) -> list[SessionMessage]:
        self.messages += self.side.heard()
        return self.messages


async def eventually(condition, seconds: float = 10):
    with anyio.fail_after(seconds):
        while not (result := condition()):
            await anyio.sleep(0.005)
    return result


@asynccontextmanager
async def connected(side: Side):
    try:
        yield side.streams
    finally:
        side.left = True


@pytest.fixture(autouse=True)
def short_grace(monkeypatch):
    """The grace for open requests is for real use: tests that hang up with one open must not wait for it."""
    monkeypatch.setattr(relay_module, "DRAIN_SECONDS", 0.05)


@pytest.fixture
def world(tmp_path):
    """A client, a server, a trace and its recorder, and what the relay logs."""

    class World:
        pass

    w = World()
    w.client, w.server, w.logs = Side(), Side(), []
    w.trace = TraceWriter(
        tmp_path / "trace.jsonl",
        proxy_mode="reserialized",
        upstream=Upstream(transport="http", name="docs", url="http://x/mcp"),
    )
    w.trace.start()
    w.recorder = Recorder(w.trace, w.logs.append)
    w.recorder.start()
    w.session = Session()

    def frames() -> list[Message]:
        w.recorder.stop()
        return [e for e in read_trace(w.trace.path) if isinstance(e, Message)]

    w.frames = frames
    return w


def run_relay(world, script) -> None:
    """Run the relay, and the ``script`` of the test beside it; the client hangs up at the end."""

    async def main() -> None:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(
                partial(
                    relay,
                    world.client.streams,
                    world.server.streams,
                    world.recorder,
                    world.session,
                    log=world.logs.append,
                )
            )
            await script()
            world.client.hangs_up()  # the relay ends when its client is gone

    asyncio.run(main())


LISTING = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": {PROTOCOL_VERSION_META_KEY: "2026-07-28"}}}
LISTED = {"jsonrpc": "2.0", "id": 1, "result": {"tools": []}}


# --- what is passed on -----------------------------------------------------------------------------


def test_a_request_goes_to_the_server_stamped_and_the_answer_comes_back_after_it_in_the_trace(world):
    async def script():
        world.client.say(LISTING)
        at_server = await eventually(Heard(world.server))
        world.server.say(LISTED)
        at_client = await eventually(Heard(world.client))
        world.at = (at_server, at_client)

    run_relay(world, script)

    [at_server], [at_client] = world.at
    assert at_server.message.method == "tools/list" and at_server.message.id == 1
    assert isinstance(at_server.metadata, ClientMessageMetadata)  # the HTTP headers ride on it
    assert at_server.metadata.headers[MCP_PROTOCOL_VERSION_HEADER] == "2026-07-28"
    assert at_client.message.result == {"tools": []}
    request, response = world.frames()
    assert (request.direction, request.kind) == ("client_to_server", "request")
    assert (response.direction, response.kind, response.request_id) == ("server_to_client", "response", 1)
    assert response.latency_ms is not None
    assert world.session.pending == {}
    assert world.logs == []


class AnswersWhileBeingSent:
    """A server so fast that it answers before the relay is done handing the request over."""

    def __init__(self, side: Side) -> None:
        self.side = side

    async def send(self, item, /):
        self.side.say({"jsonrpc": "2.0", "id": item.message.id, "result": {}})
        await anyio.sleep(0.2)  # the answer is read, recorded and passed on meanwhile


def test_a_request_is_recorded_before_it_is_handed_over_so_a_fast_answer_cannot_overtake_it(world):
    world.server.streams = (world.server.streams[0], AnswersWhileBeingSent(world.server))
    at_client = Heard(world.client)

    async def script():
        world.client.say(LISTING)
        await eventually(at_client)

    run_relay(world, script)

    request, response = world.frames()
    assert (request.kind, response.kind) == ("request", "response")
    assert response.latency_ms is not None  # it was paired with its request


def test_after_the_handshake_of_the_older_revision_requests_carry_the_version_the_server_chose(world):
    at_server = Heard(world.server)

    async def script():
        world.client.say({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}})
        await eventually(at_server)
        world.server.say({"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-06-18"}})
        await eventually(Heard(world.client))
        world.client.say({"jsonrpc": "2.0", "method": "notifications/initialized"})
        world.client.say({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        await eventually(lambda: len(at_server()) == 3)

    run_relay(world, script)

    initialize, initialized, listing = at_server()
    assert initialize.metadata.headers is None  # the handshake itself carries no version
    assert initialized.metadata.headers == {MCP_PROTOCOL_VERSION_HEADER: "2025-06-18"}
    assert listing.metadata.headers == {MCP_PROTOCOL_VERSION_HEADER: "2025-06-18"}


def test_a_request_of_the_server_goes_to_the_client_and_the_answer_goes_back(world):
    async def script():
        world.server.say({"jsonrpc": "2.0", "id": 7, "method": "sampling/createMessage", "params": {}})
        [asked] = await eventually(Heard(world.client))
        world.asked = asked
        world.client.say({"jsonrpc": "2.0", "id": 7, "result": {"role": "assistant"}})
        await eventually(Heard(world.server))

    run_relay(world, script)

    assert world.asked.message.method == "sampling/createMessage"
    request, answer = world.frames()
    assert (request.direction, request.kind) == ("server_to_client", "request")
    assert (answer.direction, answer.kind) == ("client_to_server", "response")
    assert world.session.pending == {}  # a request of the server is not one of the client's


def test_after_the_client_hangs_up_the_server_is_given_a_moment_to_answer_what_is_open(world, monkeypatch):
    """``echo request | mcph proxy --server docs`` must get its answer."""
    monkeypatch.setattr(relay_module, "DRAIN_SECONDS", 5)
    at_client = Heard(world.client)

    async def script():
        world.client.say(LISTING)
        world.client.hangs_up()  # at once: the request has not been answered
        await anyio.sleep(0.2)
        world.server.say(LISTED)
        await eventually(at_client)

    async def main() -> None:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(
                partial(
                    relay, world.client.streams, world.server.streams, world.recorder, world.session, log=world.logs.append
                )
            )
            await script()

    asyncio.run(main())

    [answer] = at_client()
    assert answer.message.result == {"tools": []}
    assert world.session.pending == {}


def test_the_relay_does_not_wait_for_ever_for_a_request_that_is_never_answered(world, monkeypatch):
    monkeypatch.setattr(relay_module, "DRAIN_SECONDS", 0.3)
    started = time.monotonic()

    async def script():
        world.client.say(LISTING)
        await eventually(Heard(world.server))

    run_relay(world, script)  # the client hangs up; nobody answers

    assert time.monotonic() - started < 5
    assert set(world.session.pending) == {1}


def test_with_nothing_open_the_relay_ends_at_once_when_the_client_hangs_up(world):
    started = time.monotonic()

    async def script():
        world.client.say({"jsonrpc": "2.0", "method": "notifications/initialized"})
        await eventually(Heard(world.server))

    run_relay(world, script)

    assert time.monotonic() - started < 2  # the grace is only for requests that are open


# --- what is not a message ------------------------------------------------------------------------------


def test_something_that_is_not_json_rpc_is_recorded_refused_and_not_passed_on(world):
    async def script():
        world.client.say(NotJsonRpc("{broken", ValueError("no")))
        world.at = await eventually(Heard(world.client))
        await anyio.sleep(0.05)

    run_relay(world, script)

    [refusal] = world.at
    assert isinstance(refusal.message, JSONRPCError)
    assert refusal.message.id is None and refusal.message.error.code == PARSE_ERROR
    assert refusal.message.error.message.startswith("mcph proxy: ")
    assert world.server.heard() == []  # nothing for the server
    bad, answer = world.frames()
    assert (bad.direction, bad.kind, bad.payload) == ("client_to_server", "invalid", "{broken")
    assert (answer.direction, answer.kind) == ("server_to_client", "error")
    assert world.logs == ["mcph proxy: the client sent something that is not JSON-RPC (NotJsonRpc)"]


def test_an_error_that_carries_no_text_is_recorded_with_a_note(world):
    async def script():
        world.client.say(RuntimeError("the transport lost the line"))
        await eventually(Heard(world.client))

    run_relay(world, script)

    bad, _ = world.frames()
    assert (bad.kind, bad.payload) == ("invalid", "(not a JSON-RPC message)")


def test_an_error_of_the_connection_to_the_server_is_logged_and_the_relay_goes_on(world):
    async def script():
        world.server.say(RuntimeError("blip"))
        world.server.say(LISTED)
        await eventually(Heard(world.client))

    run_relay(world, script)

    assert world.logs == ["mcph proxy: the connection to the server reports RuntimeError: blip"]
    assert [m.kind for m in world.frames()] == ["response"]


def test_a_message_of_the_server_for_the_client_is_passed_on_untouched(world):
    notification = {"jsonrpc": "2.0", "method": "notifications/progress", "params": {"progress": 0.5, "token": "t"}}

    async def script():
        world.server.say(notification)
        world.at = await eventually(Heard(world.client))

    run_relay(world, script)

    [heard] = world.at
    assert heard.message.model_dump(by_alias=True, exclude_unset=True) == notification
    assert check_trace(read_trace(world.trace.path)) == []


# --- the ends of a session ----------------------------------------------------------------------------------


def serve_with(world, script, *, server=None) -> int:
    """Serve the fake client and the fake server (or the connection ``server``) beside ``script``."""

    async def main() -> int:
        async with anyio.create_task_group() as tasks:
            result: list[int] = []

            async def serving() -> None:
                result.append(
                    await serve(
                        partial(connected, world.client),
                        server or partial(connected, world.server),
                        world.recorder,
                        log=world.logs.append,
                    )
                )

            tasks.start_soon(serving)
            await script()
        return result[0]

    return asyncio.run(main())


def test_serving_ends_with_zero_when_the_client_leaves_and_the_server_is_left_properly(world):
    async def script():
        world.client.say(LISTING)
        await eventually(Heard(world.server))
        world.client.hangs_up()

    assert serve_with(world, script) == 0
    assert world.server.left and world.client.left
    assert world.logs == []


def test_a_signal_ends_serving_with_128_plus_the_signal_and_the_server_is_left_properly(world, monkeypatch):
    monkeypatch.setattr(relay_module, "_SIGNALS", [signal.SIGUSR1])

    async def script():
        await anyio.sleep(0.2)  # the relay is up
        os.kill(os.getpid(), signal.SIGUSR1)
        await anyio.sleep(0.5)

    assert serve_with(world, script) == 128 + signal.SIGUSR1
    assert world.server.left  # the session at the server is ended, not dropped


class FailingSend:
    async def send(self, item, /):
        raise OSError("boom")


def test_when_the_relay_breaks_the_waiting_requests_are_answered_and_the_code_is_one(world):
    server_streams = (world.server.streams[0], FailingSend())

    @asynccontextmanager
    async def server_connection():
        try:
            yield server_streams
        finally:
            world.server.left = True

    async def script():
        world.client.say(LISTING)  # the relay cannot send it on: it breaks
        world.at = await eventually(Heard(world.client))

    assert serve_with(world, script, server=server_connection) == 1

    [answer] = world.at
    assert isinstance(answer.message, JSONRPCError) and answer.message.id == 1
    assert answer.message.error.code == INTERNAL_ERROR
    assert answer.message.error.message == "mcph proxy: the relay stopped: OSError: boom"
    assert world.logs == ["mcph proxy: the relay stopped (OSError: boom)"]
    assert world.server.left
    request, error = world.frames()
    assert (request.kind, error.kind, error.request_id) == ("request", "error", 1)


def test_when_the_relay_breaks_and_the_client_is_gone_too_serving_still_ends(world):
    server_streams = (world.server.streams[0], FailingSend())
    client_streams = (world.client.streams[0], FailingSend())

    @asynccontextmanager
    async def server_connection():
        yield server_streams

    @asynccontextmanager
    async def client_connection():
        yield client_streams

    async def main() -> int:
        world.client.say(LISTING)
        return await serve(client_connection, server_connection, world.recorder, log=world.logs.append)

    assert asyncio.run(main()) == 1
    assert world.logs == ["mcph proxy: the relay stopped (OSError: boom)"]


def test_a_connection_to_the_server_that_cannot_be_made_is_a_failure_not_a_crash(world):
    @asynccontextmanager
    async def server_connection():
        raise RuntimeError("no route")
        yield  # pragma: no cover

    async def main() -> int:
        return await serve(
            partial(connected, world.client), server_connection, world.recorder, log=world.logs.append
        )

    assert asyncio.run(main()) == 1
    assert world.logs == ["mcph proxy: the relay stopped (RuntimeError: no route)"]


def test_an_error_without_a_message_is_described_by_its_type(world):
    @asynccontextmanager
    async def server_connection():
        raise KeyError()
        yield  # pragma: no cover

    async def main() -> int:
        return await serve(partial(connected, world.client), server_connection, world.recorder, log=world.logs.append)

    asyncio.run(main())
    assert world.logs == ["mcph proxy: the relay stopped (KeyError)"]


def test_the_cause_inside_a_group_of_errors_is_what_is_reported(world):
    @asynccontextmanager
    async def server_connection():
        raise ExceptionGroup("unhandled errors in a TaskGroup", [ConnectionError("reset")])
        yield  # pragma: no cover

    async def main() -> int:
        return await serve(partial(connected, world.client), server_connection, world.recorder, log=world.logs.append)

    asyncio.run(main())
    assert world.logs == ["mcph proxy: the relay stopped (ConnectionError: reset)"]


# --- the wiring of the real thing --------------------------------------------------------------------------


def test_run_serves_the_standard_streams_and_the_server_at_the_url_and_closes_the_client(world, monkeypatch):
    closed = []

    class FakeClient:
        async def aclose(self):
            closed.append(True)

    captured = {}

    async def fake_serve(connect_client, connect_server, recorder, *, log):
        captured.update(client=connect_client, server=connect_server, recorder=recorder)
        return 7

    monkeypatch.setattr(relay_module, "serve", fake_serve)
    upstream = HttpUpstream(client=FakeClient(), secrets=())  # type: ignore[arg-type]

    code = run(upstream, "http://x/mcp", world.recorder, log=world.logs.append)

    assert code == 7
    assert captured["client"] is relay_module.ClientEnd
    assert captured["server"].func is relay_module.streamable_http_client
    assert captured["server"].args == ("http://x/mcp",)
    assert captured["server"].keywords == {"http_client": upstream.client}
    assert captured["recorder"] is world.recorder
    assert closed == [True]
