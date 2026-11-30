"""The reverse proxy, driven in-process: requests go in as ASGI calls, a fake server answers."""

import asyncio
import gzip
import json

import httpx2
import pytest
from asgi_driver import Chunks, FakeRecorder, Reply, call, eventually, finishes, scope_for, stream_response

from mcph.proxy import reverse as reverse_module
from mcph.proxy.reverse import ReverseProxy
from mcph.proxy.upstream import HttpUpstream

URL = "http://server.example/mcp"
REQUEST = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode()
ANSWER = {"jsonrpc": "2.0", "id": 1, "result": {"tools": []}}
MESSAGE_HEADERS = [("accept", "application/json, text/event-stream"), ("content-type", "application/json")]


def run(coroutine):
    return asyncio.run(coroutine)


class Server:
    """A fake server: answers by a rule (which may be async) and remembers every request."""

    def __init__(self, rule=None):
        self.rule = rule or (lambda request: httpx2.Response(200, json=ANSWER))
        self.requests: list[httpx2.Request] = []

    async def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        result = self.rule(request)
        return await result if asyncio.iscoroutine(result) else result


class Setup:
    def __init__(self, rule=None, *, authenticated: bool = False, path: str = "/mcp"):
        self.server = Server(rule)
        self.client = httpx2.AsyncClient(
            transport=httpx2.MockTransport(self.server), timeout=httpx2.Timeout(10.0, read=300.0)
        )
        self.recorder, self.logs = FakeRecorder(), []
        self.app = ReverseProxy(
            HttpUpstream(self.client, (), authenticated=authenticated),
            URL,
            self.recorder,
            path=path,
            log=self.logs.append,
        )

    async def post(self, body: bytes = REQUEST, headers=MESSAGE_HEADERS, **options) -> Reply:
        return await call(self.app, Reply(), headers=list(headers), body=body, **options)


# --- what is passed on -------------------------------------------------------------------------


def test_a_request_goes_to_the_url_of_the_entry_and_its_answer_comes_back_as_it_is():
    s = Setup()

    reply = run(s.post())

    [request] = s.server.requests
    assert (request.method, str(request.url)) == ("POST", URL)  # whatever path the client used
    assert request.content == REQUEST
    assert (reply.status, json.loads(reply.body), reply.finished) == (200, ANSWER, True)
    assert reply.header("content-type") == "application/json"
    assert reply.header("content-length") == str(len(reply.body))
    assert s.recorder.frames == [("client_to_server", REQUEST), ("server_to_client", reply.body)]
    assert s.logs == []


def test_a_request_body_that_comes_in_pieces_is_passed_on_whole():
    s = Setup()

    run(s.post(body=[REQUEST[:10], REQUEST[10:30], REQUEST[30:]]))  # type: ignore[arg-type]

    assert s.server.requests[0].content == REQUEST
    assert s.recorder.of("client_to_server") == [REQUEST]


def test_a_request_without_a_body_is_not_a_frame():
    s = Setup()

    run(s.post(body=b""))

    assert s.server.requests[0].content == b""
    assert s.recorder.of("client_to_server") == []


@pytest.mark.parametrize("method", ["GET", "DELETE"])
def test_a_get_and_a_delete_are_passed_on_without_a_body(method):
    s = Setup(lambda request: httpx2.Response(200, headers={"content-type": "text/plain"}, text="ok"))

    reply = run(call(s.app, Reply(), method, headers=MESSAGE_HEADERS))

    assert (s.server.requests[0].method, s.server.requests[0].content) == (method, b"")
    assert (reply.status, reply.body) == (200, b"ok")


def test_the_headers_that_belong_to_the_protocol_go_on_and_those_of_one_hop_do_not():
    s = Setup()
    headers = [
        *MESSAGE_HEADERS,
        ("mcp-session-id", "s1"),
        ("mcp-protocol-version", "2025-06-18"),
        ("mcp-method", "tools/call"),
        ("mcp-param-region", "eu"),
        ("last-event-id", "7"),
        ("user-agent", "client/1.0"),
        ("connection", "keep-alive, x-secret-hop"),
        ("x-secret-hop", "1"),
        ("keep-alive", "timeout=5"),
        ("proxy-authorization", "Basic abc"),
        ("te", "trailers"),
        ("upgrade", "websocket"),
        ("cookie", "browser=yes"),
        ("origin", "http://localhost:3000"),
        ("accept-encoding", "gzip, br"),
        ("expect", "100-continue"),
        ("content-length", "999"),
    ]

    run(s.post(headers=headers))

    sent = s.server.requests[0].headers
    assert sent["mcp-session-id"] == "s1"
    assert sent["mcp-protocol-version"] == "2025-06-18"
    assert sent["mcp-method"] == "tools/call"
    assert sent["mcp-param-region"] == "eu"
    assert sent["last-event-id"] == "7"
    assert sent["user-agent"] == "client/1.0"
    assert sent["accept"] == "application/json, text/event-stream"
    assert sent["content-type"] == "application/json"
    assert sent["host"] == "server.example"  # the server's, not the proxy's
    assert sent["content-length"] == str(len(REQUEST))  # worked out again
    assert sent["accept-encoding"] == "identity"  # the proxy reads the answers
    for gone in (
        "x-secret-hop",
        "keep-alive",
        "proxy-authorization",
        "te",
        "upgrade",
        "cookie",
        "origin",
        "expect",
    ):
        assert gone not in sent, gone


def test_the_header_of_one_hop_that_connection_names_is_not_passed_on_either():
    s = Setup()

    run(s.post(headers=[*MESSAGE_HEADERS, ("connection", "X-Hop"), ("x-hop", "1"), ("x-other", "2")]))

    sent = s.server.requests[0].headers
    assert "x-hop" not in sent and sent["x-other"] == "2"


def test_the_authorization_of_a_client_goes_on_when_the_entry_has_no_auth():
    s = Setup(authenticated=False)

    run(s.post(headers=[*MESSAGE_HEADERS, ("authorization", "Bearer client-token")]))

    assert s.server.requests[0].headers["authorization"] == "Bearer client-token"


def test_the_authorization_of_a_client_is_dropped_when_the_entry_has_an_auth_of_its_own():
    s = Setup(authenticated=True)

    run(s.post(headers=[*MESSAGE_HEADERS, ("authorization", "Bearer client-token")]))

    assert "authorization" not in s.server.requests[0].headers  # the client of the entry adds its own


def test_the_headers_of_the_answer_that_belong_to_the_protocol_come_back_and_the_others_do_not():
    s = Setup(
        lambda request: httpx2.Response(
            200,
            json=ANSWER,
            headers={
                "mcp-session-id": "s1",
                "cache-control": "no-store",
                "x-custom": "1",
                "set-cookie": "a=b",
                "www-authenticate": 'Bearer realm="x"',
                "server": "nginx",
                "date": "Mon, 01 Jan 2026 00:00:00 GMT",
                "connection": "close",
                "keep-alive": "timeout=5",
            },
        )
    )

    reply = run(s.post())

    assert reply.header("mcp-session-id") == "s1"
    assert reply.header("cache-control") == "no-store"
    assert reply.header("x-custom") == "1"
    for gone in ("set-cookie", "www-authenticate", "server", "date", "connection", "keep-alive"):
        assert reply.header(gone) is None, gone


def test_an_answer_that_arrives_compressed_is_passed_on_plain():
    packed = gzip.compress(json.dumps(ANSWER).encode())
    s = Setup(
        lambda request: httpx2.Response(
            200, content=packed, headers={"content-type": "application/json", "content-encoding": "gzip"}
        )
    )

    reply = run(s.post())

    assert json.loads(reply.body) == ANSWER
    assert reply.header("content-encoding") is None
    assert reply.header("content-length") == str(len(reply.body))
    assert s.recorder.of("server_to_client") == [reply.body]


def test_an_answer_without_a_body_is_passed_on_and_is_not_a_frame():
    s = Setup(lambda request: httpx2.Response(202))

    reply = run(s.post())

    assert (reply.status, reply.body, reply.header("content-length")) == (202, b"", "0")
    assert s.recorder.of("server_to_client") == []


@pytest.mark.parametrize("status", [204, 304])
def test_an_answer_that_has_no_body_by_definition_has_no_length(status):
    s = Setup(lambda request: httpx2.Response(status))

    reply = run(s.post())

    assert (reply.status, reply.header("content-length")) == (status, None)


def test_the_status_and_the_json_body_of_an_error_come_back_and_the_body_is_a_frame():
    error = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "mcph proxy: cannot reach it"}}
    s = Setup(lambda request: httpx2.Response(503, json=error))

    reply = run(s.post())

    assert (reply.status, json.loads(reply.body)) == (503, error)
    assert s.recorder.of("server_to_client") == [reply.body]


def test_a_body_that_is_not_json_is_passed_on_and_is_not_a_frame():
    s = Setup(lambda request: httpx2.Response(502, text="<h1>Bad gateway</h1>", headers={"content-type": "text/html"}))

    reply = run(s.post())

    assert (reply.status, reply.body) == (502, b"<h1>Bad gateway</h1>")
    assert s.recorder.of("server_to_client") == []


def test_a_json_body_that_is_not_json_rpc_is_a_frame_all_the_same():
    """The trace says what went through; the reader says what it is (``invalid``)."""
    s = Setup(lambda request: httpx2.Response(400, json={"detail": "bad"}))

    reply = run(s.post())

    assert s.recorder.of("server_to_client") == [reply.body]


def test_a_json_type_with_a_suffix_counts_as_json():
    s = Setup(
        lambda request: httpx2.Response(
            400, content=b'{"title": "x"}', headers={"content-type": "application/problem+json; charset=utf-8"}
        )
    )

    run(s.post())

    assert s.recorder.of("server_to_client") == [b'{"title": "x"}']


# --- event streams -----------------------------------------------------------------------------------


PROGRESS = b'{"jsonrpc":"2.0","method":"notifications/progress","params":{"progress":1}}'
RESULT = b'{"jsonrpc":"2.0","id":1,"result":{}}'
EVENT = b"event: message\ndata: "


def error_event(chunk: bytes) -> dict:
    """The JSON-RPC error that a chunk carries as an event (and nothing but that)."""
    assert chunk.startswith(EVENT) and chunk.endswith(b"\n\n"), chunk
    return json.loads(chunk[len(EVENT) :])


def test_an_event_stream_is_passed_on_as_it_comes_and_each_message_is_recorded_before_its_bytes():
    chunks = Chunks()
    s = Setup(lambda request: stream_response(chunks))
    first = b"event: message\ndata: " + PROGRESS + b"\n\n"
    second = b"data: " + RESULT + b"\n\n"

    async def scenario() -> Reply:
        reply = Reply()
        task = asyncio.create_task(
            call(
                s.app,
                reply,
                headers=MESSAGE_HEADERS,
                body=REQUEST,
                on_chunk=lambda r: r.seen.append(len(s.recorder.frames)),
            )
        )
        await eventually(lambda: reply.status == 200)  # the status is out before any event
        await chunks.send(first)
        await eventually(lambda: len(reply.chunks) == 1)  # and so is each event, at once
        await chunks.send(second)
        await eventually(lambda: len(reply.chunks) == 2)
        assert not reply.finished
        chunks.end()
        await task
        return reply

    reply = run(scenario())

    assert reply.chunks == [first, second, b""]
    assert reply.header("content-length") is None
    assert reply.header("content-type") == "text/event-stream"
    assert s.recorder.frames == [
        ("client_to_server", REQUEST),
        ("server_to_client", PROGRESS.decode()),
        ("server_to_client", RESULT.decode()),
    ]
    # the request and the first message had been recorded when the first bytes went out, and so on
    assert reply.seen == [2, 3, 3]


def test_an_event_that_arrives_in_pieces_is_recorded_once_it_is_whole():
    chunks = Chunks()
    s = Setup(lambda request: stream_response(chunks))
    event = b"data: " + RESULT + b"\n\n"

    async def scenario() -> Reply:
        reply = Reply()
        task = asyncio.create_task(call(s.app, reply, headers=MESSAGE_HEADERS, body=REQUEST))
        await eventually(lambda: reply.status == 200)
        await chunks.send(event[:20])
        await eventually(lambda: len(reply.chunks) == 1)
        assert s.recorder.of("server_to_client") == []  # passed on, not yet a message
        await chunks.send(event[20:])
        await eventually(lambda: len(reply.chunks) == 2)
        chunks.end()
        await task
        return reply

    reply = run(scenario())

    assert reply.body == event
    assert s.recorder.of("server_to_client") == [RESULT.decode()]


def broken_stream(*events: bytes) -> tuple[Setup, Reply]:
    """Serve a stream that says ``events``, and then breaks; the request has the id 1."""
    chunks = Chunks()
    s = Setup(lambda request: stream_response(chunks))

    async def scenario() -> Reply:
        reply = Reply()
        task = asyncio.create_task(call(s.app, reply, headers=MESSAGE_HEADERS, body=REQUEST))
        await eventually(lambda: reply.status == 200)
        for event in events:
            await chunks.send(b"data: " + event + b"\n\n")
            await eventually(lambda: len(reply.chunks) == events.index(event) + 1)
        chunks.fail(httpx2.ReadError("connection reset"))
        await task
        return reply

    return s, run(scenario())


BROKE = "the connection to the server broke while it was answering (ReadError: connection reset)"


def test_a_connection_to_the_server_that_breaks_while_a_request_waits_answers_the_request_with_that():
    s, reply = broken_stream(PROGRESS)

    assert reply.finished
    assert error_event(reply.chunks[-1]) == {
        "jsonrpc": "2.0",
        "id": 1,
        "error": {"code": -32603, "message": f"mcph proxy: {BROKE}"},
    }
    sent = s.recorder.of("server_to_client")
    assert sent[0] == PROGRESS.decode()
    assert sent[1] == reply.chunks[-1][len(EVENT) : -2]  # the answer is recorded as it went out
    assert s.logs == [f"mcph proxy: {BROKE}"]


def test_a_connection_to_the_server_that_breaks_after_the_answer_just_ends_the_stream():
    s, reply = broken_stream(PROGRESS, RESULT)

    assert reply.finished and reply.chunks[-1] == b""
    assert s.recorder.of("server_to_client") == [PROGRESS.decode(), RESULT.decode()]
    assert s.logs == [f"mcph proxy: {BROKE}"]


def test_a_stream_that_the_server_ends_without_an_answer_is_left_as_it_is_for_the_client_to_resume():
    chunks = Chunks()
    s = Setup(lambda request: stream_response(chunks))

    async def scenario() -> Reply:
        reply = Reply()
        task = asyncio.create_task(call(s.app, reply, headers=MESSAGE_HEADERS, body=REQUEST))
        await eventually(lambda: reply.status == 200)
        await chunks.send(b"id: 0\ndata: \n\n")  # the event that primes a stream, and then the server closes it
        chunks.end()
        await task
        return reply

    reply = run(scenario())

    assert reply.finished and reply.chunks[-1] == b""  # no error of ours: the server meant it
    assert s.recorder.of("server_to_client") == []
    assert s.logs == []


def test_an_event_stream_that_a_client_opens_has_no_time_limit_but_a_request_has_the_clients():
    s = Setup(lambda request: httpx2.Response(200, text="", headers={"content-type": "text/plain"}))

    run(call(s.app, Reply(), "GET", headers=MESSAGE_HEADERS))
    run(s.post())

    get, post = (request.extensions["timeout"] for request in s.server.requests)
    assert get["read"] is None and get["connect"] == 10.0
    assert post["read"] == 300.0


# --- a client that goes away ---------------------------------------------------------------------------


def test_a_request_is_not_kept_going_when_the_client_has_gone_away():
    cancelled = []

    async def never(request):
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    s = Setup(never)

    async def scenario() -> Reply:
        disconnect = asyncio.Event()
        reply = Reply()
        task = asyncio.create_task(call(s.app, reply, headers=MESSAGE_HEADERS, body=REQUEST, disconnect=disconnect))
        await eventually(lambda: s.server.requests)
        disconnect.set()
        await finishes(task)
        return reply

    reply = run(scenario())

    assert cancelled == [True]
    assert reply.status is None  # nobody to answer
    assert s.logs == []


def test_a_stream_is_closed_at_the_server_when_the_client_has_gone_away():
    chunks = Chunks()
    s = Setup(lambda request: stream_response(chunks))

    async def scenario() -> tuple[Reply, bool]:
        disconnect = asyncio.Event()
        reply = Reply()
        task = asyncio.create_task(
            call(s.app, reply, "GET", headers=MESSAGE_HEADERS, disconnect=disconnect)
        )
        await eventually(lambda: reply.status == 200)
        await chunks.send(b"data: " + PROGRESS + b"\n\n")
        await eventually(lambda: len(reply.chunks) == 1)
        disconnect.set()
        await finishes(task)
        return reply, chunks.closed

    reply, closed = run(scenario())

    assert closed
    assert not reply.finished  # nothing more was sent to a client that is not there
    assert s.recorder.of("server_to_client") == [PROGRESS.decode()]  # what had been said is recorded


def test_a_client_that_goes_away_while_it_is_still_sending_is_ignored():
    s = Setup()
    sent = []

    async def gone():
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    run(s.app(scope_for(), gone, send))

    assert sent == [] and s.server.requests == []


# --- the end ---------------------------------------------------------------------------------------------------


def test_the_shutdown_ends_a_stream_that_a_client_keeps_open_and_lets_the_client_see_the_end():
    chunks = Chunks()
    s = Setup(lambda request: stream_response(chunks))

    async def scenario() -> tuple[Reply, bool]:
        reply = Reply()
        task = asyncio.create_task(call(s.app, reply, "GET", headers=MESSAGE_HEADERS))
        await eventually(lambda: reply.status == 200)
        s.app.begin_shutdown()
        await finishes(task)
        return reply, chunks.closed

    reply, closed = run(scenario())

    assert reply.finished and reply.chunks == [b""]  # a clean end: the client can reconnect, or give up
    assert closed


def test_the_shutdown_before_the_server_has_answered_a_stream_says_so():
    async def silent(request):
        await asyncio.sleep(60)

    s = Setup(silent)

    async def scenario() -> Reply:
        reply = Reply()
        task = asyncio.create_task(call(s.app, reply, "GET", headers=MESSAGE_HEADERS))
        await eventually(lambda: s.server.requests)
        s.app.begin_shutdown()
        await finishes(task)
        return reply

    reply = run(scenario())

    assert reply.status == 503 and "shutting down" in json.loads(reply.body)["error"]["message"]


def test_a_request_that_the_listener_gives_up_on_is_answered_and_the_cancellation_stops_there():
    """When the grace period of a shutdown is over, uvicorn cancels what is still running."""

    async def never(request):
        await asyncio.sleep(60)

    s = Setup(never)

    async def scenario() -> Reply:
        reply = Reply()
        task = asyncio.create_task(call(s.app, reply, headers=MESSAGE_HEADERS, body=REQUEST))
        await eventually(lambda: s.server.requests)
        task.cancel()
        return await finishes(task)  # it ends as an answered request, not as a cancelled one

    reply = run(scenario())

    assert reply.status == 503 and reply.finished
    body = json.loads(reply.body)
    assert body["id"] == 1 and body["error"]["message"] == "mcph proxy: the proxy is shutting down"
    assert s.logs == []


def cut_stream(body: bytes, *events: bytes) -> tuple[Setup, Reply, Chunks]:
    """Serve a stream that says ``events``, and let the listener give up on the request."""
    chunks = Chunks()
    s = Setup(lambda request: stream_response(chunks))

    async def scenario() -> Reply:
        reply = Reply()
        task = asyncio.create_task(call(s.app, reply, headers=MESSAGE_HEADERS, body=body))
        await eventually(lambda: reply.status == 200)
        for number, event in enumerate(events, start=1):
            await chunks.send(b"data: " + event + b"\n\n")
            await eventually(lambda: len(reply.chunks) == number)
        task.cancel()
        return await finishes(task)

    return s, run(scenario()), chunks


def test_a_stream_that_the_listener_gives_up_on_while_its_request_waits_answers_the_request():
    s, reply, chunks = cut_stream(REQUEST, PROGRESS)

    assert reply.finished and chunks.closed
    assert error_event(reply.chunks[-1]) == {
        "jsonrpc": "2.0",
        "id": 1,
        "error": {"code": -32603, "message": "mcph proxy: the proxy is shutting down"},
    }
    assert s.recorder.of("server_to_client")[-1] == reply.chunks[-1][len(EVENT) : -2]


def test_a_stream_that_the_listener_gives_up_on_after_the_answer_just_ends():
    s, reply, chunks = cut_stream(REQUEST, PROGRESS, RESULT)

    assert reply.finished and reply.chunks[-1] == b"" and chunks.closed
    assert s.recorder.of("server_to_client") == [PROGRESS.decode(), RESULT.decode()]


def test_a_request_of_the_server_with_the_same_id_is_not_the_answer():
    """The two sides number their requests on their own: id 1 of the server is not id 1 of the client."""
    ask = b'{"jsonrpc":"2.0","id":1,"method":"elicitation/create","params":{}}'

    s, reply, _ = cut_stream(REQUEST, ask)

    assert error_event(reply.chunks[-1])["id"] == 1  # the client's request 1 is still waiting


def test_an_event_that_is_not_json_is_recorded_and_is_not_an_answer():
    s, reply, _ = cut_stream(REQUEST, b"this is not json")

    assert s.recorder.of("server_to_client")[0] == "this is not json"  # the trace says what went through
    assert error_event(reply.chunks[-1])["id"] == 1  # and the request is still waiting


@pytest.mark.parametrize(
    "body",
    [
        b'{"jsonrpc":"2.0","method":"notifications/initialized"}',
        b'{"jsonrpc":"2.0","id":3,"result":{"action":"accept"}}',
    ],
    ids=["a notification", "a response of the client"],
)
def test_a_message_that_expects_no_answer_gets_none_when_its_stream_is_cut(body):
    s, reply, _ = cut_stream(body, PROGRESS)

    assert reply.finished and reply.chunks[-1] == b""
    assert s.recorder.of("server_to_client") == [PROGRESS.decode()]


def test_a_request_that_the_listener_gives_up_on_while_it_is_still_being_sent_is_answered():
    s = Setup()

    async def scenario() -> Reply:
        reply = Reply()
        never = asyncio.Event()  # the client sends the first part of the body and then nothing

        async def receive():
            if not never.is_set():
                never.set()
                return {"type": "http.request", "body": b"{", "more_body": True}
            await asyncio.sleep(60)

        async def send(message):
            if message["type"] == "http.response.start":
                reply.status = message["status"]
            else:
                reply.chunks.append(message["body"])

        task = asyncio.create_task(s.app(scope_for(), receive, send))
        await eventually(never.is_set)
        await asyncio.sleep(0.05)
        task.cancel()
        await finishes(task)
        return reply

    reply = run(scenario())

    assert reply.status == 503 and s.server.requests == []


def test_the_shutdown_lets_a_request_that_is_in_progress_finish():
    release = None

    async def slow(request):
        await release.wait()
        return httpx2.Response(200, json=ANSWER)

    s = Setup(slow)

    async def scenario() -> Reply:
        nonlocal release
        release = asyncio.Event()
        reply = Reply()
        task = asyncio.create_task(call(s.app, reply, headers=MESSAGE_HEADERS, body=REQUEST))
        await eventually(lambda: s.server.requests)
        s.app.begin_shutdown()
        release.set()
        await finishes(task)
        return reply

    reply = run(scenario())

    assert (reply.status, json.loads(reply.body)) == (200, ANSWER)


def test_a_request_after_the_shutdown_has_begun_is_refused():
    s = Setup()
    s.app.begin_shutdown()

    reply = run(s.post())

    assert reply.status == 503
    error = json.loads(reply.body)["error"]
    assert error["message"] == "mcph proxy: the proxy is shutting down"
    assert s.server.requests == []


# --- what is refused ------------------------------------------------------------------------------------------------


def test_a_request_for_another_path_is_not_found():
    s = Setup()

    reply = run(call(s.app, Reply(), path="/other", headers=MESSAGE_HEADERS, body=REQUEST))

    assert reply.status == 404
    message = json.loads(reply.body)["error"]["message"]
    assert message == "mcph proxy: there is nothing at /other: the MCP endpoint is /mcp"
    assert s.server.requests == [] and s.recorder.frames == []


def test_the_path_is_the_one_that_was_asked_for():
    s = Setup(path="/tools/mcp")

    ok = run(call(s.app, Reply(), path="/tools/mcp", headers=MESSAGE_HEADERS, body=REQUEST))
    nothing = run(call(s.app, Reply(), path="/mcp", headers=MESSAGE_HEADERS, body=REQUEST))

    assert (ok.status, nothing.status) == (200, 404)
    assert str(s.server.requests[0].url) == URL  # the server's own path is its own


def test_a_method_that_the_endpoint_does_not_have_is_refused_and_the_ones_it_has_are_listed():
    s = Setup()

    reply = run(call(s.app, Reply(), "PUT", headers=MESSAGE_HEADERS, body=REQUEST))

    assert reply.status == 405 and reply.header("allow") == "DELETE, GET, POST"
    assert s.server.requests == []


def test_a_request_that_is_too_large_is_refused_before_it_is_read_to_the_end(monkeypatch):
    monkeypatch.setattr(reverse_module, "MAX_BODY_BYTES", 10)
    s = Setup()

    reply = run(s.post(body=[b"12345", b"678901", b"more"]))  # type: ignore[arg-type]

    assert reply.status == 413
    assert "larger than 10 bytes" in json.loads(reply.body)["error"]["message"]
    assert s.server.requests == [] and s.recorder.frames == []


def test_a_server_that_cannot_be_reached_by_the_client_at_all_is_a_502():
    def refuse(request):
        raise httpx2.ConnectError("refused")

    s = Setup(refuse)

    reply = run(s.post())

    assert reply.status == 502
    body = json.loads(reply.body)
    assert body["id"] == 1  # the answer to that request
    assert body["error"]["message"] == "mcph proxy: the request could not be passed on: ConnectError: refused"
    assert s.logs == ["mcph proxy: a request could not be passed on (ConnectError: refused)"]
    assert s.recorder.of("server_to_client") == []  # the server said nothing


def test_something_that_is_not_an_http_request_is_left_alone():
    s = Setup()

    async def scenario():
        async def receive():
            raise AssertionError("not read")

        async def send(message):
            raise AssertionError("not answered")

        await s.app({"type": "lifespan"}, receive, send)

    run(scenario())

    assert s.server.requests == []


def test_a_failure_of_the_proxy_itself_is_answered_and_logged_and_does_not_end_the_listener():
    s = Setup()

    def broken(direction, frame):
        raise RuntimeError("the disk is gone")

    s.recorder.frame = broken  # type: ignore[method-assign]

    reply = run(s.post())

    assert reply.status == 500
    body = json.loads(reply.body)
    assert body["id"] == 1
    assert body["error"]["message"] == "mcph proxy: the request failed: RuntimeError: the disk is gone"
    assert s.logs == ["mcph proxy: a request failed (RuntimeError: the disk is gone)"]


def test_a_failure_after_the_answer_has_begun_does_not_start_a_second_answer():
    chunks = Chunks()
    s = Setup(lambda request: stream_response(chunks))
    calls = []

    def fails_on_the_second_frame(direction, frame):
        calls.append(frame)
        if len(calls) == 2:
            raise RuntimeError("late")

    s.recorder.frame = fails_on_the_second_frame  # type: ignore[method-assign]

    async def scenario() -> Reply:
        reply = Reply()
        task = asyncio.create_task(call(s.app, reply, headers=MESSAGE_HEADERS, body=REQUEST))
        await eventually(lambda: reply.status == 200)
        await chunks.send(b"data: " + PROGRESS + b"\n\n")
        await finishes(task)
        return reply

    reply = run(scenario())

    assert reply.status == 200 and not reply.finished  # the answer had begun: nothing else can be said
    assert s.logs == ["mcph proxy: a request failed (RuntimeError: late)"]


# --- the sessions that the server opens ---------------------------------------------------------------------


def opening(session: str = "s1", status: int = 200):
    return lambda request: httpx2.Response(status, json=ANSWER, headers={"mcp-session-id": session})


def test_the_sessions_that_the_server_opened_are_ended_when_the_proxy_closes():
    s = Setup(opening())

    async def scenario():
        await s.post()  # initialize: the server opens a session
        s.server.rule = lambda request: httpx2.Response(202)
        await s.post(
            headers=[
                *MESSAGE_HEADERS,
                ("mcp-session-id", "s1"),
                ("mcp-protocol-version", "2025-06-18"),
                ("authorization", "Bearer client-token"),
            ]
        )
        s.server.rule = lambda request: httpx2.Response(200)
        await s.app.close()

    run(scenario())

    ending = s.server.requests[-1]
    assert ending.method == "DELETE" and str(ending.url) == URL
    assert ending.headers["mcp-session-id"] == "s1"
    assert ending.headers["mcp-protocol-version"] == "2025-06-18"  # what the later requests said
    assert ending.headers["authorization"] == "Bearer client-token"  # the entry has no auth of its own
    assert ending.headers["accept-encoding"] == "identity"
    assert s.client.is_closed
    assert s.logs == []


def test_a_session_is_ended_with_the_auth_of_the_entry_and_not_the_clients():
    s = Setup(opening(), authenticated=True)

    async def scenario():
        await s.post(headers=[*MESSAGE_HEADERS, ("authorization", "Bearer client-token")])
        await s.app.close()

    run(scenario())

    assert "authorization" not in s.server.requests[-1].headers


def test_a_session_that_the_client_ended_is_not_ended_again():
    s = Setup(opening())

    async def scenario():
        await s.post()
        s.server.rule = lambda request: httpx2.Response(200)
        await call(s.app, Reply(), "DELETE", headers=[*MESSAGE_HEADERS, ("mcp-session-id", "s1")])
        await s.app.close()

    run(scenario())

    assert [request.method for request in s.server.requests] == ["POST", "DELETE"]


def test_a_session_that_the_client_failed_to_end_is_still_ended():
    s = Setup(opening())

    async def scenario():
        await s.post()
        s.server.rule = lambda request: httpx2.Response(500)
        await call(s.app, Reply(), "DELETE", headers=[*MESSAGE_HEADERS, ("mcp-session-id", "s1")])
        s.server.rule = lambda request: httpx2.Response(200)
        await s.app.close()

    run(scenario())

    assert [request.method for request in s.server.requests] == ["POST", "DELETE", "DELETE"]


def test_a_session_that_the_server_has_forgotten_is_not_ended():
    s = Setup(opening())

    async def scenario():
        await s.post()
        s.server.rule = lambda request: httpx2.Response(404, json={"error": "no such session"})
        await s.post(headers=[*MESSAGE_HEADERS, ("mcp-session-id", "s1")])
        await s.app.close()

    run(scenario())

    assert [request.method for request in s.server.requests] == ["POST", "POST"]


def test_a_session_id_in_an_answer_that_failed_is_not_a_session():
    s = Setup(opening(status=400))

    async def scenario():
        await s.post()
        await s.app.close()

    run(scenario())

    assert [request.method for request in s.server.requests] == ["POST"]


def test_a_session_id_in_an_answer_to_a_get_is_not_a_new_session():
    s = Setup(lambda request: httpx2.Response(200, text="", headers={"mcp-session-id": "x", "content-type": "text/plain"}))

    async def scenario():
        await call(s.app, Reply(), "GET", headers=MESSAGE_HEADERS)
        await s.app.close()

    run(scenario())

    assert [request.method for request in s.server.requests] == ["GET"]


def test_many_sessions_are_ended_and_one_that_cannot_be_is_said_and_does_not_stop_the_others():
    counter = iter(["s1", "s2", "s3"])

    def rule(request):
        if request.method == "DELETE":
            if request.headers["mcp-session-id"] == "s2":
                raise httpx2.ConnectError("refused")
            return httpx2.Response(200)
        return httpx2.Response(200, json=ANSWER, headers={"mcp-session-id": next(counter)})

    s = Setup(rule)

    async def scenario():
        for _ in range(3):
            await s.post()
        await s.app.close()

    run(scenario())

    ended = sorted(r.headers["mcp-session-id"] for r in s.server.requests if r.method == "DELETE")
    assert ended == ["s1", "s2", "s3"]
    assert s.logs == ["mcph proxy: a session could not be ended at the server (ConnectError: refused)"]
    assert s.client.is_closed


def test_closing_without_sessions_just_closes_the_client():
    s = Setup()

    run(s.app.close())

    assert s.client.is_closed and s.server.requests == []
