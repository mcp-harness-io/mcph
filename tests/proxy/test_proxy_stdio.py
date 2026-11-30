"""The client's end of the relay: descriptors as messages, with threads that never hold the process."""

import asyncio
import os
import select
import time

import pytest
from mcp.shared.message import SessionMessage
from mcp_types import JSONRPCResponse

from mcph.proxy import stdio as stdio_module
from mcph.proxy.stdio import ClientEnd, NotJsonRpc
from threads import wait_for_threads


@pytest.fixture
def pipes():
    """The two pipes between a client and the proxy: ``(client_writes, client_reads, proxy_in, proxy_out)``."""
    proxy_in, client_writes = os.pipe()
    client_reads, proxy_out = os.pipe()
    ends = {"client_writes": client_writes, "client_reads": client_reads, "proxy_in": proxy_in, "proxy_out": proxy_out}

    class Pipes:
        def close(self, name: str) -> None:
            fd = ends.pop(name, None)
            if fd is not None:
                os.close(fd)

        def write(self, data: bytes) -> None:
            os.write(client_writes, data)

        def read(self) -> bytes:
            return os.read(client_reads, 65536)

        fd_in, fd_out = proxy_in, proxy_out
        client_reads_fd = client_reads

    pipes = Pipes()
    yield pipes
    # The client's ends first: the reader sees the end of its input, the writer that nobody reads.
    pipes.close("client_writes")
    pipes.close("client_reads")
    # The threads use the proxy's ends by their number: closing them while a thread may still be about
    # to use one would hand the number to the next test, and the thread would read in its pipe.
    if wait_for_threads("mcph-client-"):
        pipes.close("proxy_in")
        pipes.close("proxy_out")


async def messages_until_the_end(end: ClientEnd, *, limit: int = 50) -> list:
    collected = []
    async with end as (messages, _):
        async for item in messages:
            collected.append(item)
            if len(collected) >= limit:
                break
    return collected


def run(coroutine, seconds: float = 10):
    async def bounded():
        async with asyncio.timeout(seconds):
            return await coroutine

    return asyncio.run(bounded())


# --- what the client writes -------------------------------------------------------------------------


def test_messages_are_read_one_by_one_and_the_end_of_the_input_ends_them(pipes):
    pipes.write(b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n\n   \r\n{"jsonrpc":"2.0","id":2,"method":"ping"}\r\n')
    pipes.close("client_writes")

    items = run(messages_until_the_end(ClientEnd(pipes.fd_in, pipes.fd_out)))

    assert [item.message.id for item in items] == [1, 2]  # blank lines are not messages
    assert all(isinstance(item, SessionMessage) for item in items)


def test_a_message_that_arrives_in_pieces_is_read_whole(pipes):
    async def scenario():
        async with ClientEnd(pipes.fd_in, pipes.fd_out) as (messages, _):
            pipes.write(b'{"jsonrpc":"2.0","id":1,')
            await asyncio.sleep(0.05)
            pipes.write(b'"method":"ping"}\n')
            return await anext(messages)

    assert run(scenario()).message.method == "ping"


def test_a_last_line_without_a_newline_is_read_too(pipes):
    pipes.write(b'{"jsonrpc":"2.0","id":9,"method":"ping"}')
    pipes.close("client_writes")

    [item] = run(messages_until_the_end(ClientEnd(pipes.fd_in, pipes.fd_out)))

    assert item.message.id == 9


@pytest.mark.parametrize(
    ("line", "text"),
    [
        (b"this is not json", "this is not json"),
        (b'{"hello": "world"}', '{"hello": "world"}'),  # JSON, but not JSON-RPC
        (b'{"jsonrpc":"2.0","id":1,"method":"caf\xe9"}', '{"jsonrpc":"2.0","id":1,"method":"caf�"}'),  # bad UTF-8
    ],
    ids=["not JSON", "not JSON-RPC", "not UTF-8"],
)
def test_a_line_that_is_not_a_message_comes_with_its_text(pipes, line, text):
    pipes.write(line + b'\n{"jsonrpc":"2.0","id":2,"method":"ping"}\n')
    pipes.close("client_writes")

    bad, good = run(messages_until_the_end(ClientEnd(pipes.fd_in, pipes.fd_out)))

    assert isinstance(bad, NotJsonRpc) and bad.text == text
    assert text not in str(bad)  # what the error says (and a log shows) is its kind, never what it held
    assert good.message.id == 2  # and the lines after it are still read


def test_an_input_that_cannot_be_read_ends_the_messages_like_the_end_of_the_input(pipes, tmp_path):
    unreadable = os.open(tmp_path, os.O_RDONLY)  # reading a directory fails (not a closed number: it can be reused)
    try:
        assert run(messages_until_the_end(ClientEnd(unreadable, pipes.fd_out))) == []
    finally:
        wait_for_threads("mcph-client-")
        os.close(unreadable)


# --- what is said to the client ----------------------------------------------------------------------


def test_what_is_said_to_the_client_is_one_compact_line_per_message(pipes):
    async def scenario():
        async with ClientEnd(pipes.fd_in, pipes.fd_out) as (_, out):
            await out.send(SessionMessage(JSONRPCResponse(jsonrpc="2.0", id=1, result={"café": [1, 2]})))
            await out.send(SessionMessage(JSONRPCResponse(jsonrpc="2.0", id="b", result={})))
            await asyncio.sleep(0.2)  # the writer is a thread

    run(scenario())

    written = b""
    pipes.close("proxy_out")  # so that the read ends
    while chunk := pipes.read():
        written += chunk
    assert written == (
        '{"jsonrpc":"2.0","id":1,"result":{"café":[1,2]}}\n{"jsonrpc":"2.0","id":"b","result":{}}\n'
    ).encode()


def test_the_messages_end_when_the_client_stops_reading(pipes):
    async def scenario():
        async with ClientEnd(pipes.fd_in, pipes.fd_out) as (messages, out):
            pipes.close("client_reads")  # the client is gone
            await out.send(SessionMessage(JSONRPCResponse(jsonrpc="2.0", id=1, result={})))
            return [item async for item in messages]  # the input is still open: only this ends it

    assert run(scenario()) == []


# --- leaving ---------------------------------------------------------------------------------------------


def test_the_end_can_be_left_while_the_client_still_holds_its_input_open(pipes):
    """A reader that waits in a thread must not keep the process from ending."""

    async def scenario():
        async with ClientEnd(pipes.fd_in, pipes.fd_out):
            await asyncio.sleep(0.1)  # the reader is waiting for the client

    started = time.monotonic()
    run(scenario())  # returns although the client wrote nothing and closed nothing

    assert time.monotonic() - started < 5


def test_leaving_the_end_waits_until_what_is_queued_has_been_written(pipes, monkeypatch):
    """The writer is a daemon thread, which the process ends without finishing: the last answer would be lost."""
    real = stdio_module._write_all

    def slow(fd, data):
        time.sleep(0.3)
        real(fd, data)

    monkeypatch.setattr(stdio_module, "_write_all", slow)

    async def scenario():
        async with ClientEnd(pipes.fd_in, pipes.fd_out) as (_, out):
            await out.send(SessionMessage(JSONRPCResponse(jsonrpc="2.0", id=1, result={})))
        # left at once, with the answer not yet written

    run(scenario())

    ready, _, _ = select.select([pipes.client_reads_fd], [], [], 0)  # no waiting here: it is there or it is not
    assert ready and pipes.read() == b'{"jsonrpc":"2.0","id":1,"result":{}}\n'


def test_leaving_the_end_does_not_wait_for_a_client_that_does_not_read(pipes, monkeypatch):
    monkeypatch.setattr(stdio_module, "WRITE_DRAIN_SECONDS", 0.2)
    real = stdio_module._write_all
    monkeypatch.setattr(stdio_module, "_write_all", lambda fd, data: (time.sleep(1.5), real(fd, data)))

    async def scenario():
        async with ClientEnd(pipes.fd_in, pipes.fd_out) as (_, out):
            await out.send(SessionMessage(JSONRPCResponse(jsonrpc="2.0", id=1, result={})))

    started = time.monotonic()
    run(scenario())

    assert time.monotonic() - started < 1.2  # the bound, not the time that the write takes
    wait_for_threads("mcph-client-")  # the writer ends by itself


def test_a_thread_that_outlives_the_event_loop_ends_quietly(pipes):
    end = ClientEnd(pipes.fd_in, pipes.fd_out)

    async def enter() -> None:
        await end.__aenter__()

    asyncio.run(enter())  # the loop is closed when this returns
    end._post(b"too late")  # what the reader thread does when the client writes after that
    end._post(None)
    pipes.close("client_writes")
    asyncio.run(end.__aexit__(None, None, None))  # the context is left after all: the writer is told to end
