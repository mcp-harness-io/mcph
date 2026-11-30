"""The headers a relay stamps on the messages of a client, and what it keeps of the session."""

import json

import pytest
from mcp.shared.inbound import (
    MCP_METHOD_HEADER,
    MCP_NAME_HEADER,
    MCP_PROTOCOL_VERSION_HEADER,
    NAME_BEARING_METHODS,
    encode_header_value,
)
from mcp.shared.message import ClientMessageMetadata
from mcp_types import (
    PROTOCOL_VERSION_META_KEY,
    ErrorData,
    JSONRPCError,
    JSONRPCNotification,
    JSONRPCRequest,
    JSONRPCResponse,
    jsonrpc_message_adapter,
)

from mcph.proxy.relay import Session, stamp, text_of

NEWER = "2026-07-28"


def request(method="tools/list", params=None, request_id=1) -> JSONRPCRequest:
    return JSONRPCRequest(jsonrpc="2.0", id=request_id, method=method, params=params)


def headers_of(session_message) -> dict[str, str] | None:
    metadata = session_message.metadata
    assert isinstance(metadata, ClientMessageMetadata)
    return metadata.headers


# --- the newer protocol revision: every request says who it is ------------------------------------


def test_a_request_of_the_newer_revision_gets_its_version_and_method():
    message = request("tools/list", {"_meta": {PROTOCOL_VERSION_META_KEY: NEWER}})

    headers = headers_of(stamp(message, None))

    assert headers == {MCP_PROTOCOL_VERSION_HEADER: NEWER, MCP_METHOD_HEADER: "tools/list"}


@pytest.mark.parametrize(("method", "key"), sorted(NAME_BEARING_METHODS.items()))
def test_a_method_that_is_about_a_name_says_the_name_too(method, key):
    params = {"_meta": {PROTOCOL_VERSION_META_KEY: NEWER}, key: "get order/é"}

    headers = headers_of(stamp(request(method, params), None))

    assert headers[MCP_NAME_HEADER] == encode_header_value("get order/é")
    assert headers[MCP_METHOD_HEADER] == method


def test_a_name_that_is_not_text_is_left_out():
    method, key = next(iter(NAME_BEARING_METHODS.items()))
    params = {"_meta": {PROTOCOL_VERSION_META_KEY: NEWER}, key: 42}

    assert MCP_NAME_HEADER not in headers_of(stamp(request(method, params), None))


def test_a_notification_of_the_newer_revision_is_stamped_like_a_request():
    message = JSONRPCNotification(
        jsonrpc="2.0",
        method="notifications/cancelled",
        params={"_meta": {PROTOCOL_VERSION_META_KEY: NEWER}, "requestId": 3},
    )

    headers = headers_of(stamp(message, None))

    assert headers == {MCP_PROTOCOL_VERSION_HEADER: NEWER, MCP_METHOD_HEADER: "notifications/cancelled"}


@pytest.mark.parametrize("meta", [{PROTOCOL_VERSION_META_KEY: 7}, "not a dict", None, {}])
def test_a_version_that_is_not_text_does_not_make_a_request_newer(meta):
    params = {"_meta": meta} if meta is not None else {}

    assert headers_of(stamp(request(params=params), None)) is None


# --- the older revision: the version the server chose ---------------------------------------------


def test_after_the_handshake_a_request_carries_the_version_the_server_chose():
    headers = headers_of(stamp(request("tools/call", {"name": "x"}), "2025-06-18"))

    assert headers == {MCP_PROTOCOL_VERSION_HEADER: "2025-06-18"}


def test_before_the_handshake_there_is_no_version_to_carry():
    assert headers_of(stamp(request("tools/list"), None)) is None


def test_the_handshake_itself_carries_no_version():
    assert headers_of(stamp(request("initialize", {"protocolVersion": "2025-06-18"}), "2025-06-18")) is None


def test_a_notification_of_the_older_revision_carries_the_version_too():
    message = JSONRPCNotification(jsonrpc="2.0", method="notifications/initialized")

    assert headers_of(stamp(message, "2025-11-25")) == {MCP_PROTOCOL_VERSION_HEADER: "2025-11-25"}


# --- what is not stamped ----------------------------------------------------------------------------


def test_the_answers_of_the_client_to_the_server_need_no_stamp():
    answer = JSONRPCResponse(jsonrpc="2.0", id=5, result={})
    refusal = JSONRPCError(jsonrpc="2.0", id=5, error=ErrorData(code=-32601, message="no"))

    assert stamp(answer, "2025-06-18").metadata is None
    assert stamp(refusal, "2025-06-18").metadata is None


def test_the_message_itself_is_never_changed():
    message = request("tools/call", {"_meta": {PROTOCOL_VERSION_META_KEY: NEWER}, "name": "x"})

    assert stamp(message, "2025-06-18").message is message


# --- the text of a message ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        '{ "jsonrpc": "2.0", "id": 1, "method": "ping" }',
        '{"jsonrpc":"2.0","id":"a","result":{"x":[1, 2]}}',
        '{"jsonrpc":"2.0","method":"notifications/progress","params":{"progress":0.5}}',
    ],
)
def test_a_message_is_written_the_way_the_sdk_writes_it_to_a_client(line):
    message = jsonrpc_message_adapter.validate_json(line, by_name=False)  # as the SDK reads it

    # compact, in the order it came, and nothing added that was not there
    assert text_of(message) == json.dumps(json.loads(line), separators=(",", ":"))


# --- the session ---------------------------------------------------------------------------------------


def test_the_session_knows_which_requests_have_not_been_answered():
    session = Session()
    session.sent(request("tools/list", request_id=1))
    session.sent(request("tools/call", request_id=2))
    session.sent(JSONRPCNotification(jsonrpc="2.0", method="notifications/initialized"))  # needs no answer

    session.answered(JSONRPCResponse(jsonrpc="2.0", id=1, result={}))

    assert session.pending == {2: "tools/call"}
    session.answered(JSONRPCError(jsonrpc="2.0", id=2, error=ErrorData(code=-1, message="x")))
    assert session.pending == {}


def test_answers_to_nothing_that_was_asked_are_ignored():
    session = Session()

    session.answered(JSONRPCResponse(jsonrpc="2.0", id=99, result={}))  # nobody asked
    session.answered(JSONRPCError(jsonrpc="2.0", id=None, error=ErrorData(code=-32700, message="x")))
    session.answered(request("sampling/createMessage", request_id=1))  # a request of the server

    assert session.pending == {} and session.protocol_version is None


def test_the_session_learns_the_version_from_the_answer_to_initialize():
    session = Session()
    session.sent(request("initialize", {"protocolVersion": "2025-11-25"}, request_id=1))

    session.answered(JSONRPCResponse(jsonrpc="2.0", id=1, result={"protocolVersion": "2025-06-18"}))

    assert session.protocol_version == "2025-06-18"


@pytest.mark.parametrize(
    "answer",
    [
        JSONRPCResponse(jsonrpc="2.0", id=1, result={}),
        JSONRPCResponse(jsonrpc="2.0", id=1, result={"protocolVersion": 7}),
        JSONRPCError(jsonrpc="2.0", id=1, error=ErrorData(code=-1, message="no")),
    ],
    ids=["no version", "not a version", "an error"],
)
def test_an_answer_to_initialize_without_a_version_teaches_nothing(answer):
    session = Session()
    session.sent(request("initialize", request_id=1))

    session.answered(answer)

    assert session.protocol_version is None and session.pending == {}


def test_only_the_answer_to_initialize_teaches_the_version():
    session = Session()
    session.sent(request("tools/list", request_id=1))

    session.answered(JSONRPCResponse(jsonrpc="2.0", id=1, result={"protocolVersion": "2099-01-01"}))

    assert session.protocol_version is None
