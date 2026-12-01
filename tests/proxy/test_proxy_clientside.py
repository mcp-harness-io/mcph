"""The client's side of the gateway over a URL: the frames of the conversation, recorded before they pass."""

import asyncio
import json

import pytest
from asgi_driver import FakeRecorder, Reply, call, scope_for

from mcph.proxy import clientside as clientside_module
from mcph.proxy.asgi import Out
from mcph.proxy.clientside import ClientSide
from mcph.proxy.recorder import CLIENT_TO_SERVER, SERVER_TO_CLIENT

def run(coroutine, seconds: float = 10):
    """Run a coroutine for at most ``seconds``: an application that waits for a body that never comes fails the test."""
    return asyncio.run(asyncio.wait_for(coroutine, seconds))


PATH = "/mcp"
PING = b'{"jsonrpc":"2.0","id":1,"method":"ping"}'
PONG = b'{"jsonrpc":"2.0","id":1,"result":{}}'


def serving(*parts: bytes, media: str = "application/json", status: int = 200, header: str = "content-type"):
    """An application that reads its request and answers with ``parts``, one chunk each."""

    async def app(scope, receive, send):
        while (await receive()).get("more_body"):
            pass
        out = Out(send)
        await out.start(status, [(header, media)])
        for index, part in enumerate(parts):
            await out.body(part, more=index < len(parts) - 1)

    return app


async def ask(app, recorder, *, method="POST", path=PATH, body=PING, **options) -> tuple[Reply, list[list]]:
    """Make a request; returns the answer, and what had been recorded of the answer when each chunk arrived."""
    at_each_chunk: list[list] = []
    reply = await call(
        ClientSide(app, recorder, path=PATH),
        Reply(),
        method,
        path,
        body=body,
        on_chunk=lambda _: at_each_chunk.append(recorder.of(SERVER_TO_CLIENT)),
        **options,
    )
    return reply, at_each_chunk


# --- what the client says -------------------------------------------------------------------------------


def test_a_request_is_recorded_before_the_application_gets_it_and_the_application_gets_it_whole():
    recorder, seen = FakeRecorder(), {}

    async def app(scope, receive, send):
        seen["recorded_before_it_was_read"] = list(recorder.frames)
        message = await receive()
        seen["body"], seen["more"] = message["body"], message["more_body"]
        out = Out(send)
        await out.start(202, [])
        await out.body()

    reply, _ = run(ask(app, recorder, body=[PING[:10], PING[10:]]))

    assert recorder.frames == [(CLIENT_TO_SERVER, PING)]  # the whole body, whichever way it came
    assert seen["recorded_before_it_was_read"] == [(CLIENT_TO_SERVER, PING)]
    assert (seen["body"], seen["more"]) == (PING, False)  # and it is replayed in one piece
    assert reply.status == 202


def test_a_batch_is_recorded_as_one_frame_like_any_other_body():
    batch = b'[{"jsonrpc":"2.0","id":1,"method":"ping"},{"jsonrpc":"2.0","method":"notifications/cancelled"}]'
    recorder = FakeRecorder()

    run(ask(serving(), recorder, body=batch))

    assert recorder.of(CLIENT_TO_SERVER) == [batch]


def test_after_the_body_the_application_still_hears_the_client_go():
    recorder, heard = FakeRecorder(), {}

    async def app(scope, receive, send):
        await receive()  # the body
        heard["next"] = (await receive())["type"]  # what the client does after it
        out = Out(send)
        await out.start(200, [])
        await out.body()

    async def scenario():
        gone = asyncio.Event()
        task = asyncio.create_task(ask(app, recorder, disconnect=gone))
        await asyncio.sleep(0.05)
        gone.set()
        await task

    run(scenario())

    assert heard["next"] == "http.disconnect"


@pytest.mark.parametrize("method", ["GET", "DELETE"])
def test_only_a_post_carries_frames_a_body_of_another_method_is_neither_recorded_nor_changed(method):
    recorder, seen = FakeRecorder(), {}

    async def app(scope, receive, send):
        seen["first"] = await receive()
        out = Out(send)
        await out.start(200, [])
        await out.body()

    reply, _ = run(ask(app, recorder, method=method, body=PING))

    assert recorder.frames == []
    assert seen["first"] == {"type": "http.request", "body": PING, "more_body": False}  # the request as it came
    assert reply.status == 200


def test_a_post_without_a_body_is_passed_on_and_there_is_nothing_to_record():
    recorder = FakeRecorder()

    reply, _ = run(ask(serving(b"{}"), recorder, body=b""))

    assert reply.status == 200 and recorder.of(CLIENT_TO_SERVER) == []


def test_a_client_that_leaves_before_it_has_said_it_all_is_not_recorded_or_answered():
    recorder, calls, sent = FakeRecorder(), [], []

    async def app(scope, receive, send):
        calls.append(scope)

    async def receive():
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    run(ClientSide(app, recorder, path=PATH)(scope_for("POST"), receive, send))

    assert calls == [] and sent == [] and recorder.frames == []


def test_a_request_that_is_too_large_is_refused_not_passed_on_and_not_recorded(monkeypatch):
    monkeypatch.setattr(clientside_module, "MAX_BODY_BYTES", 10)
    recorder, calls = FakeRecorder(), []

    async def app(scope, receive, send):
        calls.append(scope)

    reply = run(call(ClientSide(app, recorder, path=PATH), Reply(), body=[b"x" * 6, b"x" * 6]))

    assert reply.status == 413 and calls == [] and recorder.frames == []
    error = json.loads(reply.body)["error"]
    assert error["message"] == "mcph proxy: the request is larger than 10 bytes"


# --- what the application answers: one JSON body ---------------------------------------------------------


def test_a_json_answer_is_recorded_before_it_is_passed_on():
    recorder = FakeRecorder()

    reply, at_each_chunk = run(ask(serving(PONG), recorder))

    assert reply.body == PONG
    assert recorder.of(SERVER_TO_CLIENT) == [PONG]
    assert at_each_chunk == [[PONG]]  # it was recorded when the chunk got to the client, not after


def test_an_answer_in_several_chunks_is_recorded_whole_before_its_last_chunk():
    recorder = FakeRecorder()

    reply, at_each_chunk = run(ask(serving(PONG[:12], PONG[12:20], PONG[20:]), recorder))

    assert reply.body == PONG
    assert recorder.of(SERVER_TO_CLIENT) == [PONG]
    assert at_each_chunk == [[], [], [PONG]]


@pytest.mark.parametrize(
    ("media", "recorded"),
    [
        ("application/json", True),
        ("application/json; charset=utf-8", True),
        ("Application/JSON", True),
        ("application/problem+json", True),
        ("text/plain", False),
        ("text/html; charset=utf-8", False),
        ("", False),
    ],
)
def test_only_json_and_event_streams_are_answers_in_the_trace(media, recorded):
    recorder = FakeRecorder()

    run(ask(serving(b'{"error":"x"}', media=media), recorder))

    assert recorder.of(SERVER_TO_CLIENT) == ([b'{"error":"x"}'] if recorded else [])


def test_an_answer_without_a_content_type_is_not_recorded_and_header_names_are_not_case_sensitive():
    recorder = FakeRecorder()

    async def without_a_content_type(scope, receive, send):
        await receive()
        out = Out(send)
        await out.start(200, [("x-other", "json")])
        await out.body(PONG)

    run(ask(without_a_content_type, recorder))
    run(ask(serving(PONG, header="Content-Type"), recorder))

    assert recorder.of(SERVER_TO_CLIENT) == [PONG]  # only the second one


def test_an_empty_answer_has_nothing_to_record():
    recorder = FakeRecorder()

    reply, _ = run(ask(serving(b"", status=202), recorder))

    assert reply.status == 202 and recorder.of(SERVER_TO_CLIENT) == []


def test_an_answer_that_is_an_error_status_with_a_json_body_is_recorded_too():
    recorder = FakeRecorder()
    error = b'{"jsonrpc":"2.0","id":null,"error":{"code":-32600,"message":"Bad Request: Missing session ID"}}'

    reply, _ = run(ask(serving(error, status=400), recorder))

    assert reply.status == 400 and recorder.of(SERVER_TO_CLIENT) == [error]


# --- what the application answers: an event stream ---------------------------------------------------------


def event(data: str) -> bytes:
    return f"event: message\ndata: {data}\n\n".encode()


def test_every_event_of_a_stream_is_recorded_before_the_bytes_that_complete_it_are_passed_on():
    recorder = FakeRecorder()
    first, second = b'{"jsonrpc":"2.0","method":"notifications/progress"}', PONG
    chunks = [event(first.decode()) + b"event: message\ndata: " + second[:10], second[10:] + b"\n\n"]

    reply, at_each_chunk = run(ask(serving(*chunks, media="text/event-stream"), recorder))

    assert reply.body == b"".join(chunks)  # what the client gets is what the application sent
    assert recorder.of(SERVER_TO_CLIENT) == [first.decode(), second.decode()]
    assert at_each_chunk == [[first.decode()], [first.decode(), second.decode()]]


def test_what_is_not_a_message_in_a_stream_is_not_recorded():
    recorder = FakeRecorder()
    chunk = b": keep-alive\n\nid: 7\ndata:\n\nevent: ping\ndata: not a message\n\n" + event(PONG.decode())

    run(ask(serving(chunk, media="text/event-stream; charset=utf-8"), recorder))

    assert recorder.of(SERVER_TO_CLIENT) == [PONG.decode()]


def test_a_stream_that_the_client_opens_with_a_get_is_recorded_without_a_request():
    recorder = FakeRecorder()
    progress = '{"jsonrpc":"2.0","method":"notifications/message","params":{"data":"hello"}}'

    reply, _ = run(
        ask(serving(event(progress), media="text/event-stream"), recorder, method="GET", body=b"")
    )

    assert reply.status == 200
    assert recorder.frames == [(SERVER_TO_CLIENT, progress)]


# --- what is left alone --------------------------------------------------------------------------------------


def test_a_request_for_another_path_is_passed_on_untouched_and_not_recorded():
    recorder, seen = FakeRecorder(), {}

    async def app(scope, receive, send):
        seen["body"] = (await receive())["body"]
        out = Out(send)
        await out.start(200, [("content-type", "application/json")])
        await out.body(PONG)

    reply, _ = run(ask(app, recorder, path="/health"))

    assert seen["body"] == PING and reply.body == PONG
    assert recorder.frames == []


def test_what_is_not_an_http_request_goes_straight_to_the_application():
    recorder, seen = FakeRecorder(), []

    async def app(scope, receive, send):
        seen.append(scope["type"])

    run(ClientSide(app, recorder, path=PATH)({"type": "lifespan"}, None, None))

    assert seen == ["lifespan"] and recorder.frames == []


def test_an_application_that_fails_fails_as_it_would_have_and_what_was_recorded_stays():
    recorder = FakeRecorder()

    async def app(scope, receive, send):
        raise RuntimeError("the application broke")

    with pytest.raises(RuntimeError, match="the application broke"):
        run(ask(app, recorder))

    assert recorder.of(CLIENT_TO_SERVER) == [PING]
