import pytest

from mcph.trace import classify


@pytest.mark.parametrize(
    ("frame", "kind", "method", "request_id"),
    [
        ('{"jsonrpc":"2.0","id":1,"method":"tools/list"}', "request", "tools/list", 1),
        ('{"jsonrpc":"2.0","id":"abc","method":"ping"}', "request", "ping", "abc"),
        ('{"jsonrpc":"2.0","id":0,"method":"initialize"}', "request", "initialize", 0),
        ('{"jsonrpc":"2.0","method":"notifications/initialized"}', "notification", "notifications/initialized", None),
        ('{"jsonrpc":"2.0","id":1,"result":{}}', "response", None, 1),
        ('{"jsonrpc":"2.0","id":"x","result":null}', "response", None, "x"),
        ('{"jsonrpc":"2.0","id":3,"error":{"code":-32601,"message":"no"}}', "error", None, 3),
        ('{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"parse"}}', "error", None, None),
        ('[{"jsonrpc":"2.0","id":1,"method":"ping"}]', "batch", None, None),
        ("[]", "batch", None, None),
    ],
)
def test_the_kinds_of_a_json_rpc_frame(frame, kind, method, request_id):
    result = classify(frame)

    assert (result.kind, result.method, result.request_id) == (kind, method, request_id)


@pytest.mark.parametrize(
    "frame",
    [
        "starting up...",
        "",
        "   ",
        '{"jsonrpc":"2.0","id":1,"method":"x"',  # cut off
        "42",
        '"a string"',
        "null",
        "true",
        "{}",
        '{"jsonrpc":"2.0"}',
        '{"id":1}',
        '{"jsonrpc":"2.0","id":1,"method":"x","result":{}}',  # a request that has a result
        '{"jsonrpc":"2.0","id":1,"result":{},"error":{"code":1,"message":"m"}}',
        '{"jsonrpc":"2.0","result":{}}',  # a response without an id
        '{"jsonrpc":"2.0","error":{"code":1,"message":"m"}}',
        '{"jsonrpc":"2.0","id":true,"method":"x"}',
        '{"jsonrpc":"2.0","id":1.5,"method":"x"}',
        '{"jsonrpc":"2.0","id":[1],"method":"x"}',
        '{"jsonrpc":"2.0","id":1,"method":5}',
    ],
)
def test_anything_else_is_invalid_and_never_raises(frame):
    assert classify(frame).kind == "invalid"


def test_the_payload_is_the_parsed_frame_or_for_garbage_its_text():
    assert classify('{"id":1,"result":{"a":[1,2]}}').payload == {"id": 1, "result": {"a": [1, 2]}}
    assert classify("not json").payload == "not json"
    assert classify("42").payload == 42
    assert classify('[{"id":1}]').payload == [{"id": 1}]


def test_a_json_rpc_version_is_not_required():
    assert classify('{"id":1,"method":"ping"}').kind == "request"
