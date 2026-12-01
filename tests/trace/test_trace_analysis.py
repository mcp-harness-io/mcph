"""What a trace says: the tools offered, the calls, and how they went."""

import json
from pathlib import Path

import pytest
from trace_builders import (
    analysis_of,
    answered,
    c2s,
    call,
    error,
    gateway,
    request,
    result,
    s2c,
    servers_of,
    text,
    tool,
)
from trace_scenarios import C2S, S2C

from mcph.trace import (
    Analysis,
    ErrorReply,
    OfferedTool,
    Peer,
    TraceError,
    Unanswered,
    Upstream,
    analyze,
    parse_event,
    read_trace,
    result_text,
)
from mcph.trace.analysis import NO_NAME

GOLDEN = Path(__file__).parent / "golden"

_CLIENT = "io.modelcontextprotocol/clientInfo"
_SERVER = "io.modelcontextprotocol/serverInfo"
_VERSION = "io.modelcontextprotocol/protocolVersion"

# --- the golden sessions -----------------------------------------------------------------------------------------


def golden(name: str) -> Analysis:
    return analyze(read_trace(GOLDEN / f"{name}.jsonl"))


def test_a_session_of_one_server_is_read_whole():
    analysis = golden("session_basic")

    assert analysis.session_id == "20261130T101503Z-3f9a1c"
    assert (analysis.mcph_version, analysis.proxy_mode) == ("0.0.0-test", "passthrough")
    assert analysis.complete and analysis.exit_code == 0
    assert (analysis.messages, analysis.duration_ms) == (14, 150.0)
    assert analysis.clients == (Peer("demo-client", "1.0"),)
    assert analysis.protocol_version == "2025-11-25"
    assert not analysis.gateway and analysis.namespace_tools is None
    assert [(s.upstream.transport, s.name, s.announced) for s in analysis.servers] == [
        ("stdio", None, Peer("orders", "1.2.3"))
    ]
    assert analysis.client_requests == {"initialize": 1, "tools/list": 1, "tools/call": 2}
    assert analysis.server_requests == {"sampling/createMessage": 1}
    assert analysis.frames == {None: 14}
    assert (analysis.errors, analysis.unanswered, analysis.structure) == ((), (), ())
    assert (analysis.invalid, analysis.batches) == ((13,), (14,))


def test_a_session_of_the_newer_protocol_has_no_initialize_and_says_who_is_who_in_the_meta():
    analysis = golden("session_discover")

    assert analysis.clients == (Peer("demo-client", "1.0"),)
    assert analysis.protocol_version == "2026-07-28"
    assert analysis.servers[0].announced == Peer("orders", "1.2.3")
    assert analysis.client_requests == {"server/discover": 1, "subscriptions/listen": 1, "tools/list": 1, "tools/call": 2}
    worked, failed = analysis.calls
    assert (worked.outcome, worked.text) == ("ok", "order 7: shipped")
    assert worked.definition is not None and worked.definition.description == "Look up an order."
    assert (failed.outcome, failed.text, failed.failed) == ("tool_error", "no order 0", True)
    assert (analysis.errors, analysis.unanswered, analysis.structure) == ((), (), ())


def test_the_tools_offered_are_the_ones_the_client_listed():
    (offered,) = golden("session_basic").tools

    assert offered == OfferedTool(
        name="get_order",
        server=None,
        tool="get_order",
        description=None,
        input_schema={
            "type": "object",
            "properties": {"order_id": {"type": "integer"}},
            "required": ["order_id"],
        },
    )
    assert offered.ref == "get_order"


def test_a_call_that_worked_has_its_arguments_answer_timing_and_sizes():
    first = golden("session_basic").calls[0]

    assert (first.seq, first.request_id, first.name) == (6, 2, "get_order")
    assert (first.server, first.tool, first.ref) == (None, "get_order", "get_order")
    assert first.arguments == {"order_id": 7}
    assert (first.outcome, first.failed) == ("ok", False)
    assert first.text == "Zażółć gęślą jaźń ☃"
    assert first.result == {"content": [{"type": "text", "text": "Zażółć gęślą jaźń ☃"}]}
    assert (first.started_ms, first.latency_ms) == (60.0, 40.0)
    assert (first.request_bytes, first.response_bytes) == (134, 103)
    assert first.definition is not None and first.definition.input_schema["required"] == ["order_id"]


def test_a_call_that_the_server_refused_is_a_protocol_error_to_a_tool_that_was_not_offered():
    refused = golden("session_basic").calls[1]

    assert (refused.name, refused.arguments) == ("unknown_tool", {})
    assert (refused.outcome, refused.failed) == ("protocol_error", True)
    assert refused.result == {"code": -32602, "message": "Unknown tool: unknown_tool"}
    assert refused.text == "Unknown tool: unknown_tool"
    assert refused.definition is None  # the client had listed the tools, and this was not among them


def test_the_conversations_of_a_gateway_are_told_apart_and_a_call_is_traced_to_its_server():
    analysis = golden("session_gateway")

    assert analysis.gateway and analysis.namespace_tools is True
    assert [(s.name, s.upstream.transport, s.announced) for s in analysis.servers] == [
        ("orders", "stdio", Peer("orders", "1.0")),
        ("billing", "http", Peer("billing", "1.0")),
    ]
    assert analysis.clients == (Peer("demo-client", "1.0"),)  # not the gateway: it is the servers' client
    assert analysis.frames == {None: 7, "orders": 7, "billing": 9}
    assert analysis.client_requests == {"initialize": 1, "tools/list": 1, "tools/call": 1}
    (paid,) = analysis.calls
    assert (paid.name, paid.server, paid.tool, paid.ref) == ("billing_pay", "billing", "pay", "billing.pay")
    assert paid.arguments == {"amount": 5} and paid.text == "paid 5"
    assert paid.latency_ms == 30.0  # the client's own conversation, not the gateway's call to the server
    assert paid.definition is not None and paid.definition.ref == "billing.pay"


def test_the_tools_a_gateway_offers_carry_the_server_and_the_name_at_that_server():
    analysis = golden("session_gateway")

    assert [(t.name, t.server, t.tool, t.ref) for t in analysis.tools] == [
        ("orders_get_order", "orders", "get_order", "orders.get_order"),
        ("billing_get_order", "billing", "get_order", "billing.get_order"),
        ("billing_pay", "billing", "pay", "billing.pay"),
    ]


def test_a_session_that_was_cut_short_is_not_complete_and_ends_where_it_stopped():
    analysis = golden("session_cut_short")

    assert not analysis.complete and analysis.exit_code is None
    assert (analysis.messages, analysis.duration_ms) == (2, 20.0)
    assert analysis.tools == () and analysis.calls == ()


def test_what_the_structure_check_finds_is_part_of_the_analysis():
    lines = (GOLDEN / "session_basic.jsonl").read_text().splitlines()
    end = json.loads(lines[-1])
    end["messages"] = 99
    events = [parse_event(line) for line in lines[:-1]] + [parse_event(json.dumps(end))]

    assert analyze(events).structure == ("session_end says 99 messages, the trace has 14",)


def test_a_response_without_the_latency_is_timed_from_the_request():
    lines = (GOLDEN / "session_gateway.jsonl").read_text().splitlines()
    events = []
    for line in lines:
        data = json.loads(line)
        data.pop("latency_ms", None)
        events.append(parse_event(json.dumps(data)))

    (paid,) = analyze(events).calls

    assert paid.latency_ms == 30.0  # the answer came 30 ms after the call, as the recorded latency said


# --- a trace that cannot be read -------------------------------------------------------------------------------------


def test_an_empty_trace_cannot_be_analysed():
    with pytest.raises(TraceError, match="no events"):
        analyze([])


def test_a_trace_that_does_not_start_with_session_start_cannot_be_analysed():
    events = read_trace(GOLDEN / "session_basic.jsonl")[1:]

    with pytest.raises(TraceError, match="does not start with session_start"):
        analyze(events)


# --- which server and tool a call was for ---------------------------------------------------------------------------------


def test_the_calls_to_a_server_that_has_a_name_are_for_that_server(tmp_path):
    upstream = Upstream(transport="stdio", name="orders", command=["orders"])

    analysis = analysis_of(tmp_path, answered(1, "get_order", arguments={}), upstream=upstream)

    (made,) = analysis.calls
    assert (made.server, made.tool, made.ref) == ("orders", "get_order", "orders.get_order")
    assert analysis.servers[0].name == "orders"


def test_the_answer_to_initialize_of_a_lone_server_with_a_name_is_the_answer_of_that_server(tmp_path):
    upstream = Upstream(transport="stdio", name="orders", command=["orders"])
    frames = [
        c2s(request(1, "initialize", {"clientInfo": {"name": "client"}})),
        s2c(result(1, {"serverInfo": {"name": "orders-server", "version": "2"}})),
    ]

    analysis = analysis_of(tmp_path, frames, upstream=upstream)

    assert analysis.servers[0].announced == Peer("orders-server", "2")


def test_the_calls_to_a_server_without_a_name_have_no_server(tmp_path):
    (made,) = analysis_of(tmp_path, answered(1, "get_order")).calls

    assert (made.server, made.tool, made.ref) == (None, "get_order", "get_order")


def test_a_gateway_that_prefixes_names_traces_each_name_to_the_server_that_announced_it(tmp_path):
    analysis = gateway(
        tmp_path,
        announced={"orders": ["get_order"], "billing": ["get_order", "pay"]},
        listed=["orders_get_order", "billing_get_order", "billing_pay"],
        calls=[*answered(2, "billing_get_order"), *answered(3, "orders_get_order")],
    )

    assert [c.ref for c in analysis.calls] == ["billing.get_order", "orders.get_order"]


def test_a_gateway_without_prefixes_gives_a_name_to_the_first_server_that_has_the_tool(tmp_path):
    analysis = gateway(
        tmp_path,
        announced={"orders": ["get_order"], "billing": ["get_order", "pay"]},
        listed=["get_order", "pay"],
        namespace_tools=False,
        calls=[*answered(2, "get_order"), *answered(3, "pay"), *answered(4, "nothing")],
    )

    assert [(c.server, c.tool) for c in analysis.calls] == [
        ("orders", "get_order"),  # both have it, and the first server of mcph.yaml wins
        ("billing", "pay"),
        (None, "nothing"),  # no server announced it
    ]
    assert [(t.name, t.ref) for t in analysis.tools] == [("get_order", "orders.get_order"), ("pay", "billing.pay")]


def test_without_prefixes_a_name_that_no_server_announced_is_not_traced_by_a_prefix_it_happens_to_have(tmp_path):
    analysis = gateway(
        tmp_path,
        announced={"orders": ["get_order"]},
        listed=["get_order"],
        namespace_tools=False,
        calls=answered(2, "orders_refund"),
    )

    assert (analysis.calls[0].server, analysis.calls[0].tool) == (None, "orders_refund")


def test_a_prefixed_name_that_two_servers_could_own_belongs_to_none_of_them(tmp_path):
    # `a` has b_x and `a_b` has x: the gateway shows both as a_b_x
    analysis = gateway(
        tmp_path,
        announced={"a": ["b_x"], "a_b": ["x"]},
        listed=["a_b_x"],
        calls=answered(2, "a_b_x"),
    )

    (made,) = analysis.calls
    assert (made.server, made.tool, made.ref) == (None, "a_b_x", "a_b_x")
    assert (analysis.tools[0].server, analysis.tools[0].tool) == (None, "a_b_x")


def test_a_call_to_a_prefixed_tool_that_no_server_announced_goes_by_the_prefix(tmp_path):
    analysis = gateway(
        tmp_path,
        announced={"a": ["one"], "a_b": ["two"]},
        listed=["a_one", "a_b_two"],
        calls=[
            *answered(2, "a_b_nothing"),  # the longest server name that fits is the one
            *answered(3, "a_nothing"),
            *answered(4, "zzz"),  # no server of that name
            *answered(5, "a_"),  # a prefix and no tool
        ],
    )

    assert [(c.server, c.tool) for c in analysis.calls] == [
        ("a_b", "nothing"),
        ("a", "nothing"),
        (None, "zzz"),
        (None, "a_"),
    ]
    assert all(c.definition is None for c in analysis.calls)  # not one of them was offered


def test_a_server_of_a_gateway_that_has_no_name_takes_no_part_in_the_names(tmp_path):
    upstreams = [Upstream(transport="stdio", command=["anonymous"]), *servers_of("b")]
    frames = [*answered(1, "b_tool"), *answered(2, "tool")]

    analysis = analysis_of(tmp_path, frames, upstreams=upstreams, namespace_tools=True)

    assert [(c.server, c.tool) for c in analysis.calls] == [("b", "tool"), (None, "tool")]
    assert [s.name for s in analysis.servers] == [None, "b"]


def test_a_gateway_trace_that_does_not_say_whether_names_are_prefixed_has_them_as_the_servers_do(tmp_path):
    analysis = gateway(
        tmp_path,
        announced={"orders": ["get_order"]},
        listed=["get_order"],
        namespace_tools=None,
        calls=answered(2, "get_order"),
    )

    assert analysis.namespace_tools is None
    assert analysis.calls[0].ref == "orders.get_order"


# --- the tools the client was offered --------------------------------------------------------------------------------------


def test_a_list_in_pages_is_one_list_and_a_call_between_the_pages_does_not_have_the_tools_of_the_next(tmp_path):
    frames = [
        c2s(request(1, "tools/list")),
        s2c(result(1, {"tools": [tool("a"), tool("b")], "nextCursor": "c1"})),
        *answered(2, "c", error(2, -32602, "Unknown tool")),
        c2s(request(3, "tools/list", {"cursor": "c1"})),
        s2c(result(3, {"tools": [tool("c")]})),
        *answered(4, "c"),
    ]

    analysis = analysis_of(tmp_path, frames)

    assert [t.name for t in analysis.tools] == ["a", "b", "c"]
    assert [call.definition is not None for call in analysis.calls] == [False, True]


def test_a_new_list_replaces_the_old_one_and_a_call_has_the_tool_as_it_was_when_it_was_made(tmp_path):
    def schema(name):
        return {"type": "object", "properties": {name: {}}}

    frames = [
        c2s(request(1, "tools/list")),
        s2c(result(1, {"tools": [tool("t", inputSchema=schema("v")), tool("gone")]})),
        *answered(2, "t", arguments={"v": 1}),
        c2s(request(3, "tools/list")),
        s2c(result(3, {"tools": [tool("t", inputSchema=schema("w"))]})),
        *answered(4, "t", arguments={"w": 1}),
        *answered(5, "gone", error(5, -32602, "Unknown tool"), arguments={}),
    ]

    analysis = analysis_of(tmp_path, frames)

    assert [t.name for t in analysis.tools] == ["t"]
    first, second, third = analysis.calls
    assert first.definition is not None and first.definition.input_schema == schema("v")
    assert second.definition is not None and second.definition.input_schema == schema("w")
    assert third.definition is None


def test_a_list_that_a_server_asks_of_the_client_is_not_the_list_the_client_was_given(tmp_path):
    frames = [s2c(request("s-1", "tools/list")), c2s(result("s-1", {"tools": [tool("client_tool")]}))]

    assert analysis_of(tmp_path, frames).tools == ()


def test_a_client_that_never_lists_the_tools_has_calls_without_a_definition(tmp_path):
    analysis = analysis_of(tmp_path, answered(1, "t"))

    assert analysis.tools == ()
    assert analysis.calls[0].definition is None


def test_what_a_list_says_about_a_tool_is_kept_and_what_is_not_a_tool_is_left_out(tmp_path):
    listed = [5, {"description": "no name"}, {"name": 7}, tool("kept", description="Gets it", title="T")]
    odd = {"name": "odd", "description": 3, "inputSchema": 7}
    frames = [c2s(request(1, "tools/list")), s2c(result(1, {"tools": [*listed, odd]}))]

    analysis = analysis_of(tmp_path, frames)

    assert [(t.name, t.description, t.input_schema) for t in analysis.tools] == [
        ("kept", "Gets it", {"type": "object"}),
        ("odd", None, {}),
    ]


@pytest.mark.parametrize("answer", [result(1, {"tools": "nope"}), result(1, []), error(1, -32603, "broken")])
def test_a_list_that_cannot_be_read_offers_nothing(tmp_path, answer):
    analysis = analysis_of(tmp_path, [c2s(request(1, "tools/list")), s2c(answer)])

    assert analysis.tools == ()


def test_a_list_that_failed_leaves_what_the_client_had_and_is_a_problem_of_its_own(tmp_path):
    frames = [
        c2s(request(1, "tools/list")),
        s2c(result(1, {"tools": [tool("a")]})),
        c2s(request(2, "tools/list")),
        s2c(error(2, -32603, "broken")),
    ]

    analysis = analysis_of(tmp_path, frames)

    assert [t.name for t in analysis.tools] == ["a"]
    assert analysis.errors == (ErrorReply(seq=4, server=None, method="tools/list", code=-32603, message="broken"),)


# --- how a call ends ----------------------------------------------------------------------------------------------------------


def test_a_result_that_says_it_is_an_error_is_a_tool_error(tmp_path):
    answer = result(1, {"content": [{"type": "text", "text": "disk full"}], "isError": True})

    (made,) = analysis_of(tmp_path, answered(1, "t", answer)).calls

    assert (made.outcome, made.failed, made.text) == ("tool_error", True, "disk full")
    assert made.result["isError"] is True


def test_a_result_that_says_it_is_not_an_error_is_ok(tmp_path):
    answer = result(1, {"content": [{"type": "text", "text": "fine"}], "isError": False})

    (made,) = analysis_of(tmp_path, answered(1, "t", answer)).calls

    assert (made.outcome, made.failed) == ("ok", False)


def test_a_result_that_is_not_an_object_is_kept_as_it_came(tmp_path):
    (made,) = analysis_of(tmp_path, answered(1, "t", result(1, "plain"))).calls

    assert (made.outcome, made.result, made.text) == ("ok", "plain", "")


def test_a_call_without_an_answer_is_unanswered_and_has_nothing_of_one(tmp_path):
    analysis = analysis_of(tmp_path, [c2s(call(1, "t", {}))])

    (made,) = analysis.calls
    assert (made.outcome, made.failed) == ("unanswered", False)
    assert (made.result, made.text, made.latency_ms, made.response_bytes) == (None, "", None, None)
    assert analysis.unanswered == ()  # it is told as a call


def test_an_error_that_is_not_an_object_has_no_code_and_no_message(tmp_path):
    answer = {"jsonrpc": "2.0", "id": 1, "error": "boom"}

    (made,) = analysis_of(tmp_path, answered(1, "t", answer)).calls

    assert (made.outcome, made.result, made.text) == ("protocol_error", "boom", "")


def test_the_text_of_an_error_is_its_message_when_it_is_one(tmp_path):
    answer = error(1, -32602, 5)

    (made,) = analysis_of(tmp_path, answered(1, "t", answer)).calls

    assert (made.outcome, made.text) == ("protocol_error", "")


def test_a_call_that_is_malformed_is_kept_with_what_can_be_told_of_it(tmp_path):
    frames = [
        c2s({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": 5}),
        s2c(error(1, -32602, "bad")),
        c2s({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": 7, "arguments": [1]}}),
        s2c(error(2, -32602, "bad")),
        c2s(call(3, "t")),
        s2c(result(3, text("x"))),
        c2s({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "t", "arguments": None}}),
        s2c(result(4, text("x"))),
    ]

    first, second, third, fourth = analysis_of(tmp_path, frames).calls

    assert (first.name, first.arguments) == (NO_NAME, {})
    assert (second.name, second.arguments) == (NO_NAME, [1])
    assert third.arguments == {} and fourth.arguments == {}  # none, or null: none


def test_the_calls_come_in_the_order_they_were_made_and_each_has_its_own_answer(tmp_path):
    frames = [
        c2s(call(1, "slow")),
        c2s(call(2, "fast")),
        s2c(result(2, text("fast answer"))),
        s2c(result(1, text("slow answer"))),
    ]

    slow, fast = analysis_of(tmp_path, frames).calls

    assert (slow.name, slow.text, slow.latency_ms) == ("slow", "slow answer", 30.0)
    assert (fast.name, fast.text, fast.latency_ms) == ("fast", "fast answer", 10.0)


# --- what else went wrong ---------------------------------------------------------------------------------------------------------


def test_an_error_answer_to_a_request_that_is_not_a_call_is_told_with_its_code(tmp_path):
    frames = [
        c2s(request(1, "resources/read", {"uri": "file:///missing"})),
        s2c(error(1, -32002, "Resource not found")),
        c2s(request(2, "ping")),
        s2c({"jsonrpc": "2.0", "id": 2, "error": "boom"}),
        c2s(request(3, "initialize", {})),
        s2c(error(3, -32600, "No")),
    ]

    analysis = analysis_of(tmp_path, frames)

    assert analysis.errors == (
        ErrorReply(seq=2, server=None, method="resources/read", code=-32002, message="Resource not found"),
        ErrorReply(seq=4, server=None, method="ping", code=None, message=""),
        ErrorReply(seq=6, server=None, method="initialize", code=-32600, message="No"),
    )
    assert analysis.clients == () and analysis.protocol_version is None


def test_a_request_that_was_never_answered_is_told_with_the_server_it_was_for(tmp_path):
    frames = [c2s(request(1, "tools/list")), c2s(request(2, "ping"), "orders"), *answered(3, "t")]

    analysis = analysis_of(tmp_path, frames, upstreams=servers_of("orders"), namespace_tools=True)

    assert analysis.unanswered == (
        Unanswered(seq=1, server=None, method="tools/list"),
        Unanswered(seq=2, server="orders", method="ping"),
    )


def test_a_request_that_opens_a_stream_of_notifications_is_not_one_that_nobody_answered(tmp_path):
    frames = [
        c2s(request("listen:0", "subscriptions/listen", {"notifications": {"toolsListChanged": True}})),
        s2c({"jsonrpc": "2.0", "method": "notifications/subscriptions/acknowledged", "params": {}}),
        c2s(request(1, "ping")),
    ]

    analysis = analysis_of(tmp_path, frames)

    assert analysis.client_requests == {"subscriptions/listen": 1, "ping": 1}
    assert analysis.unanswered == (Unanswered(seq=3, server=None, method="ping"),)


def test_an_answer_to_a_request_that_the_trace_never_saw_is_ignored(tmp_path):
    frames = [s2c(result(9, {})), s2c(error(10, -32603, "late"))]

    analysis = analysis_of(tmp_path, frames)

    assert (analysis.errors, analysis.unanswered, analysis.calls) == ((), (), ())
    assert analysis.frames == {None: 2}


def test_the_call_of_a_gateway_to_a_server_is_the_call_of_the_client_and_is_told_once(tmp_path):
    frames = [
        c2s(call(1, "orders_get_order", {})),
        c2s(call(1, "get_order", {}), "orders"),
        s2c(error(1, -32602, "bad arguments"), "orders"),
        s2c(error(1, -32602, "bad arguments")),
        c2s(call(2, "get_order", {}), "orders"),  # asked, and never answered
    ]

    analysis = analysis_of(tmp_path, frames, upstreams=servers_of("orders"), namespace_tools=True)

    (made,) = analysis.calls
    assert (made.ref, made.outcome, made.text) == ("orders.get_order", "protocol_error", "bad arguments")
    assert (analysis.errors, analysis.unanswered) == ((), ())
    assert analysis.frames == {None: 2, "orders": 3}


def test_a_request_of_a_server_to_the_client_is_counted_and_an_error_answer_to_it_is_told(tmp_path):
    frames = [
        s2c(request("s-1", "sampling/createMessage", {})),
        c2s(error("s-1", -1, "declined")),
        s2c(request("s-2", "roots/list")),
        c2s(result("s-2", {"roots": []})),
    ]

    analysis = analysis_of(tmp_path, frames)

    assert analysis.server_requests == {"sampling/createMessage": 1, "roots/list": 1}
    assert analysis.client_requests == {}
    assert analysis.errors == (
        ErrorReply(seq=2, server=None, method="sampling/createMessage", code=-1, message="declined"),
    )


def test_a_server_that_asks_the_client_to_call_a_tool_is_counted_and_not_taken_for_a_call(tmp_path):
    frames = [s2c(call("s-1", "t", {})), c2s(result("s-1", text("x")))]

    analysis = analysis_of(tmp_path, frames)

    assert analysis.calls == ()
    assert analysis.server_requests == {"tools/call": 1}


def test_frames_that_are_not_json_rpc_and_batches_are_listed_by_their_seq(tmp_path):
    frames = [
        (S2C, "log line on stdout", None),
        (C2S, json.dumps([request(1, "ping")]), None),
        c2s(request(2, "ping")),
        (S2C, json.dumps([result(2, {})]), None),
    ]

    analysis = analysis_of(tmp_path, frames)

    assert (analysis.invalid, analysis.batches) == ((1,), (2, 4))
    assert analysis.unanswered == (Unanswered(seq=3, server=None, method="ping"),)  # a batch is not read
    assert analysis.frames == {None: 4}


# --- who the peers are ---------------------------------------------------------------------------------------------------------------


def test_every_client_that_says_hello_is_listed_once_and_the_first_answer_gives_the_protocol(tmp_path):
    def hello(id, name, version="1"):
        return request(id, "initialize", {"clientInfo": {"name": name, "version": version}})

    frames = [
        c2s(hello(1, "alpha")),
        s2c(result(1, {"protocolVersion": "2025-06-18", "serverInfo": {"name": "srv", "version": "9"}})),
        c2s(hello(2, "beta", "2")),
        s2c(result(2, {"protocolVersion": "2025-11-25", "serverInfo": {"name": "other", "version": "1"}})),
        c2s(hello(3, "alpha")),
        s2c(result(3, {"protocolVersion": "2025-11-25"})),
    ]

    analysis = analysis_of(tmp_path, frames)

    assert analysis.clients == (Peer("alpha", "1"), Peer("beta", "2"))
    assert analysis.protocol_version == "2025-06-18"
    assert analysis.servers[0].announced == Peer("srv", "9")  # the first answer that said who the server is


def test_the_protocol_of_a_gateway_trace_is_the_one_the_client_was_answered_with(tmp_path):
    frames = [
        c2s(request(1, "initialize", {}), "orders"),
        s2c(result(1, {"protocolVersion": "2025-03-26"}), "orders"),
        c2s(request(1, "initialize", {})),
        s2c(result(1, {"protocolVersion": "2025-11-25"})),
    ]

    analysis = analysis_of(tmp_path, frames, upstreams=servers_of("orders"), namespace_tools=True)

    assert analysis.protocol_version == "2025-11-25"


@pytest.mark.parametrize(
    ("params", "peer"),
    [
        ({}, None),
        ({"clientInfo": "nobody"}, None),
        ({"clientInfo": {"version": "1"}}, None),
        ({"clientInfo": {"name": "x", "version": 3}}, Peer("x")),
    ],
)
def test_a_client_is_listed_only_as_far_as_it_said_who_it_is(tmp_path, params, peer):
    frames = [c2s(request(1, "initialize", params)), s2c(result(1, {"protocolVersion": 5, "serverInfo": 1}))]

    analysis = analysis_of(tmp_path, frames)

    assert analysis.clients == (() if peer is None else (peer,))
    assert analysis.protocol_version is None
    assert analysis.servers[0].announced is None


def test_the_meta_of_a_request_says_who_the_client_is_whatever_the_method(tmp_path):
    def meta(name, version="speaks"):
        return {"_meta": {_CLIENT: {"name": name}, _VERSION: version}}

    frames = [
        c2s(request(1, "ping", meta("first", "2026-07-28"))),
        s2c(result(1, {})),
        c2s(request(2, "tools/list", meta("second", "2025-11-25"))),
        s2c(result(2, {"tools": []})),
        c2s(request(3, "tools/list", meta("first"))),  # again: listed once
        s2c(result(3, {"tools": []})),
    ]

    analysis = analysis_of(tmp_path, frames)

    assert analysis.clients == (Peer("first"), Peer("second"))
    assert analysis.protocol_version == "2026-07-28"  # the first request says it


@pytest.mark.parametrize(
    "meta",
    [5, {}, {_CLIENT: "nobody", _VERSION: 3}, {_CLIENT: {"version": "1"}}],
)
def test_a_meta_that_does_not_say_who_the_client_is_leaves_it_unknown(tmp_path, meta):
    frames = [c2s(request(1, "ping", {"_meta": meta})), s2c(result(1, {}))]

    analysis = analysis_of(tmp_path, frames)

    assert analysis.clients == () and analysis.protocol_version is None


def test_an_initialize_answer_gives_the_protocol_before_the_requests_do(tmp_path):
    frames = [
        c2s(request(1, "initialize", {})),
        s2c(result(1, {"protocolVersion": "2025-11-25"})),
        c2s(request(2, "ping", {"_meta": {_VERSION: "2026-07-28"}})),
        s2c(result(2, {})),
    ]

    assert analysis_of(tmp_path, frames).protocol_version == "2025-11-25"


def test_a_server_of_a_gateway_is_known_by_its_own_answers_and_not_by_the_ones_of_the_gateway(tmp_path):
    served = {"_meta": {_SERVER: {"name": "the-gateway", "version": "9"}}}
    theirs = {"_meta": {_SERVER: {"name": "orders-server", "version": "1"}}}
    frames = [
        c2s(request(1, "ping"), "orders"),
        s2c(result(1, theirs), "orders"),
        c2s(request(1, "ping")),
        s2c(result(1, served)),
    ]

    analysis = analysis_of(tmp_path, frames, upstreams=servers_of("orders", "billing"), namespace_tools=True)

    assert [(s.name, s.announced) for s in analysis.servers] == [
        ("orders", Peer("orders-server", "1")),
        ("billing", None),
    ]


@pytest.mark.parametrize("meta", [5, {}, {_SERVER: "nobody"}, {_SERVER: {"version": "1"}}])
def test_a_meta_that_does_not_say_who_the_server_is_leaves_it_unknown(tmp_path, meta):
    frames = [c2s(request(1, "ping")), s2c(result(1, {"_meta": meta}))]

    assert analysis_of(tmp_path, frames).servers[0].announced is None


def test_what_initialize_says_of_the_server_is_preferred_to_the_meta_of_the_same_answer(tmp_path):
    answer = {"serverInfo": {"name": "from-initialize"}, "_meta": {_SERVER: {"name": "from-meta"}}}
    frames = [c2s(request(1, "initialize", {})), s2c(result(1, answer))]

    assert analysis_of(tmp_path, frames).servers[0].announced == Peer("from-initialize")


def test_a_peer_is_written_with_its_version_when_it_has_one():
    assert str(Peer("alpha", "1.2")) == "alpha 1.2"
    assert str(Peer("alpha")) == "alpha"


# --- small things --------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (text("a"), "a"),
        ({"content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}, "a\nb"),
        ({"content": [{"type": "image", "data": "x"}, {"type": "text", "text": "kept"}]}, "kept"),
        ({"content": [{"type": "text", "text": 5}, "no", 7]}, ""),
        ({"content": "not a list"}, ""),
        ({"structuredContent": {"a": 1}}, ""),
        ("plain", ""),
        (None, ""),
    ],
)
def test_the_text_of_a_result_is_its_text_parts_one_to_a_line(value, expected):
    assert result_text(value) == expected
