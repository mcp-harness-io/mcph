"""The little of ASGI that the listener uses."""

import asyncio
import json

import pytest

from mcph.proxy.asgi import Out, error_body, refuse, request_id


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (b'{"jsonrpc": "2.0", "id": 7, "method": "ping"}', 7),
        (b'{"jsonrpc": "2.0", "id": "abc", "method": "tools/list"}', "abc"),
        (b'{"jsonrpc": "2.0", "id": 0, "method": "ping"}', 0),
        (b'{"jsonrpc": "2.0", "method": "notifications/initialized"}', None),  # nobody answers a notification
        (b'{"jsonrpc": "2.0", "id": 7, "result": {}}', None),  # a response is the answer to a request of the other side
        (b'{"jsonrpc": "2.0", "id": 7, "error": {"code": 1, "message": "x"}}', None),
        (b'{"jsonrpc": "2.0", "id": null, "method": "ping"}', None),
        (b'{"jsonrpc": "2.0", "id": true, "method": "ping"}', None),
        (b'{"jsonrpc": "2.0", "id": 1.5, "method": "ping"}', None),
        (b'{"jsonrpc": "2.0", "id": 1, "method": 5}', None),
        (b'[{"jsonrpc": "2.0", "id": 1, "method": "ping"}]', None),
        (b'"text"', None),
        (b"not json", None),
        (b"\xff\xfe", None),
        (b"", None),
    ],
)
def test_the_id_of_a_request(body, expected):
    assert request_id(body) == expected


def test_an_error_says_who_is_speaking_and_carries_the_id_if_there_is_one():
    assert json.loads(error_body(-32603, "it broke", 9)) == {
        "jsonrpc": "2.0",
        "id": 9,
        "error": {"code": -32603, "message": "mcph proxy: it broke"},
    }
    assert json.loads(error_body(-32603, "it broke"))["id"] is None


def answer(**options) -> tuple[list[dict], Out]:
    sent: list[dict] = []

    async def send(message):
        sent.append(message)

    out = Out(send)
    asyncio.run(refuse(out, 403, -32600, "no", **options))
    return sent, out


def test_a_refusal_is_a_json_rpc_error_that_says_who_is_speaking():
    sent, out = answer()

    start, body = sent
    assert start["status"] == 403
    headers = dict(start["headers"])
    assert headers[b"content-type"] == b"application/json"
    assert headers[b"content-length"] == str(len(body["body"])).encode()
    assert json.loads(body["body"]) == {
        "jsonrpc": "2.0",
        "id": None,
        "error": {"code": -32600, "message": "mcph proxy: no"},
    }
    assert (out.started, out.finished) == (True, True)


def test_a_refusal_carries_the_id_of_the_request_and_the_headers_it_is_given():
    sent, _ = answer(request_id=7, headers=[("allow", "GET")])

    assert json.loads(sent[1]["body"])["id"] == 7
    assert (b"allow", b"GET") in sent[0]["headers"]


def test_the_way_out_knows_how_far_the_answer_has_got():
    sent = []

    async def scenario():
        async def send(message):
            sent.append(message)

        out = Out(send)
        states = [(out.started, out.finished)]
        await out.start(200, [("content-type", "text/plain")])
        states.append((out.started, out.finished))
        await out.body(b"a", more=True)
        states.append((out.started, out.finished))
        await out.body()
        states.append((out.started, out.finished))
        return states

    assert asyncio.run(scenario()) == [(False, False), (True, False), (True, False), (True, True)]
    assert [message.get("more_body") for message in sent[1:]] == [True, False]
