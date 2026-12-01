"""The tap between a client session and a server: everything is seen before it is passed on."""

import asyncio
import math

import anyio
from mcp.shared.message import SessionMessage
from mcp_types import JSONRPCRequest, JSONRPCResponse

from mcph.proxy.tap import tap


def request(identifier: int) -> SessionMessage:
    return SessionMessage(JSONRPCRequest(jsonrpc="2.0", id=identifier, method="ping"))


def response(identifier: int) -> SessionMessage:
    return SessionMessage(JSONRPCResponse(jsonrpc="2.0", id=identifier, result={}))


class Server:
    """The server's side of the two streams: it says things, and hears what it is told."""

    def __init__(self) -> None:
        self.says, self.read = anyio.create_memory_object_stream[SessionMessage | Exception](math.inf)
        self.write, self.hears = anyio.create_memory_object_stream[SessionMessage](math.inf)


class Input:
    """Stands in for the input of a server: notes in ``order`` what it is handed, and when it is closed."""

    def __init__(self, order: list) -> None:
        self.order = order

    async def __aenter__(self) -> "Input":
        return self

    async def __aexit__(self, *exc) -> None:
        self.order.append("closed")

    async def send(self, item: SessionMessage) -> None:
        self.order.append(("passed on", item.message.id))


def run(scenario):
    return asyncio.run(asyncio.wait_for(scenario(), 10))


def test_what_the_server_says_is_seen_before_the_session_gets_it():
    server, order = Server(), []

    async def scenario():
        async with tap(
            server.read,
            server.write,
            on_read=lambda item: order.append(("seen", item.message.id)),
            on_write=lambda item: None,
        ) as (session_read, _):
            server.says.send_nowait(response(1))
            server.says.send_nowait(response(2))
            await anyio.wait_all_tasks_blocked()  # the tap has the first one and waits for the session to take it
            for _ in range(2):
                order.append(("got", (await session_read.receive()).message.id))

    run(scenario)

    assert order == [("seen", 1), ("got", 1), ("seen", 2), ("got", 2)]


def test_what_the_session_says_is_seen_before_the_server_hears_it():
    server, order = Server(), []  # a server that says nothing

    async def scenario():
        async with tap(
            server.read,
            Input(order),
            on_read=lambda item: None,
            on_write=lambda item: order.append(("seen", item.message.id)),
        ) as (_, session_write):
            await session_write.send(request(1))
            await session_write.send(request(2))
            await session_write.aclose()
            await anyio.wait_all_tasks_blocked()

    run(scenario)

    assert order == [("seen", 1), ("passed on", 1), ("seen", 2), ("passed on", 2), "closed"]


def test_something_in_the_stream_that_is_not_a_message_is_seen_and_passed_on():
    server, seen = Server(), []

    async def scenario():
        async with tap(server.read, server.write, on_read=seen.append, on_write=lambda item: None) as (
            session_read,
            _,
        ):
            server.says.send_nowait(ValueError("a line that did not parse"))
            return await session_read.receive()

    got = run(scenario)

    assert isinstance(got, ValueError) and seen == [got]


def test_a_server_that_ends_its_side_while_the_session_talks_is_reported_and_the_session_sees_the_end():
    server, ended = Server(), []

    async def scenario():
        async with tap(
            server.read,
            server.write,
            on_read=lambda item: None,
            on_write=lambda item: None,
            on_end=lambda: ended.append(1),
        ) as (session_read, _):
            server.says.close()  # the process exited
            return [item async for item in session_read]

    assert run(scenario) == []
    assert ended == [1]


def test_a_server_that_ends_its_side_after_the_session_has_finished_is_not_reported():
    server, ended = Server(), []

    async def scenario():
        async with tap(
            server.read,
            server.write,
            on_read=lambda item: None,
            on_write=lambda item: None,
            on_end=lambda: ended.append(1),
        ) as (_, session_write):
            await session_write.aclose()  # the session is finishing
            await anyio.wait_all_tasks_blocked()
            server.says.close()  # and the server is told to stop, which it does
            await anyio.wait_all_tasks_blocked()

    run(scenario)

    assert ended == []


def test_a_server_that_speaks_after_the_session_stopped_reading_is_recorded_and_is_not_a_connection_that_ended():
    """A session that is shutting down closes its reading side before its writing side is seen to be closed."""
    server, seen, ended = Server(), [], []

    async def scenario():
        async with tap(
            server.read,
            server.write,
            on_read=seen.append,
            on_write=lambda item: None,
            on_end=lambda: ended.append(1),
        ) as (session_read, _):
            await session_read.aclose()  # the session has stopped reading: it is finishing
            server.says.send_nowait(response(1))  # and the server says something all the same
            server.says.send_nowait(response(2))
            await anyio.wait_all_tasks_blocked()
            server.says.close()  # then it ends, which it is told to do
            await anyio.wait_all_tasks_blocked()

    run(scenario)

    assert [item.message.id for item in seen] == [1, 2]  # both were recorded, though nobody could be given them
    assert ended == []


def test_leaving_the_tap_does_not_report_the_end_either():
    server, ended = Server(), []

    async def scenario():
        async with tap(
            server.read,
            server.write,
            on_read=lambda item: None,
            on_write=lambda item: None,
            on_end=lambda: ended.append(1),
        ):
            pass  # left at once, with the server still open

    run(scenario)

    assert ended == []


def test_when_the_session_is_done_the_input_of_the_server_is_closed_as_the_session_would_have():
    server = Server()

    async def scenario():
        async with tap(server.read, server.write, on_read=lambda item: None, on_write=lambda item: None) as (
            _,
            session_write,
        ):
            await session_write.send(request(1))
            await session_write.aclose()
            return [item async for item in server.hears]  # ends because the tap closed its end

    [heard] = run(scenario)

    assert heard.message.id == 1


def test_the_end_of_the_server_needs_no_callback():
    server = Server()

    async def scenario():
        async with tap(server.read, server.write, on_read=lambda item: None, on_write=lambda item: None) as (
            session_read,
            _,
        ):
            server.says.close()
            return [item async for item in session_read]

    assert run(scenario) == []
