"""The checks: what each finds, and when it cannot be answered."""

import pytest
from trace_builders import (
    analysis_of,
    answered,
    c2s,
    call,
    error,
    listing,
    request,
    result,
    s2c,
    servers_of,
    text,
    tool,
)
from trace_scenarios import S2C

from result_builders import NOTES, ORDER_HANDLING, record, scored

from mcph.eval import (
    SESSION_CHECKS,
    TASK_CHECKS,
    AnswerCheck,
    CheckSettings,
    EvalError,
    ExpectedArgs,
    ResolvedRubric,
    Subject,
    Task,
    Verdict,
    matches,
    run_checks,
)
from mcph.eval.checks import require_judge

ORDER_SCHEMA = {
    "type": "object",
    "properties": {"order_id": {"type": "integer"}, "note": {"type": "string"}},
    "required": ["order_id"],
}
FAILED = {"content": [{"type": "text", "text": "disk full"}], "isError": True}


def order_tools():
    return listing(tool("get_order", inputSchema=ORDER_SCHEMA), tool("cancel_order"), tool("pay"))


def subject_of(tmp_path, *frames, answer=None, run=None, **options) -> Subject:
    return Subject(analysis_of(tmp_path, list(frames), **options), answer=answer, run=run)


def calls(*specs):
    """Frames for calls ``(name, arguments)``, each answered with success; ids from 2 on."""
    frames = []
    for number, (name, arguments) in enumerate(specs, start=2):
        frames += answered(number, name, arguments=arguments)
    return frames


def verdicts(subject, settings=None, task=None):
    return {r.id: r for r in run_checks(subject, settings or CheckSettings(), task)}


def only(subject, check_id, settings=None, task=None):
    return verdicts(subject, settings, task)[check_id]


# --- matching a tool by its name --------------------------------------------------------------------------------------------


def make_call(tmp_path, name, server=None):
    upstream = None
    if server is not None:
        from mcph.trace import Upstream

        upstream = Upstream(transport="stdio", name=server, command=["x"])
    (made,) = analysis_of(tmp_path, answered(1, name), upstream=upstream).calls
    return made


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        ("orders.get_order", True),
        ("get_order", True),  # just the tool: on any server
        ("orders.*", True),
        ("*.get_order", True),
        ("*", True),
        ("get_*", True),
        ("get_orde?", True),
        ("billing.get_order", False),
        ("orders.get", False),
        ("order", False),
        ("orders_get_order", False),  # not the way a tool is written
        ("ORDERS.get_order", False),
    ],
)
def test_a_tool_is_named_by_its_server_and_name_or_by_its_name_alone(tmp_path, pattern, expected):
    assert matches(make_call(tmp_path, "get_order", server="orders"), pattern) is expected


def test_a_tool_of_a_server_without_a_name_is_just_its_name(tmp_path):
    made = make_call(tmp_path, "get_order")

    assert matches(made, "get_order") and matches(made, "get_*")
    assert not matches(made, "orders.get_order")


def test_a_tool_that_has_dots_in_its_own_name_can_be_named_by_it(tmp_path):
    made = make_call(tmp_path, "files.read")

    assert matches(made, "files.read")  # the tool alone, on a server without a name


# --- no_tool_errors ------------------------------------------------------------------------------------------------------------


def test_calls_that_all_worked_pass(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("get_order", {"order_id": 7}), ("pay", {})))

    assert only(subject, "no_tool_errors").verdict is Verdict.PASS


def test_a_session_without_calls_passes_the_checks_about_calls(tmp_path):
    subject = subject_of(tmp_path, *order_tools())

    found = verdicts(subject)

    for check_id in ("no_tool_errors", "args_match_schema", "no_unknown_tools", "no_repeats"):
        assert found[check_id].verdict is Verdict.PASS


def test_a_tool_error_is_a_problem_with_the_call_and_what_it_said(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *answered(2, "cancel_order", result(2, FAILED), {"order_id": 1}))

    found = only(subject, "no_tool_errors")

    assert found.verdict is Verdict.FAIL
    assert found.problems == ('seq 3  cancel_order {"order_id":1}: tool error: disk full',)


def test_a_protocol_error_and_a_call_without_an_answer_are_problems_too(tmp_path):
    subject = subject_of(
        tmp_path,
        *order_tools(),
        *answered(2, "pay", error(2, -32602, "Invalid params")),
        c2s(call(3, "pay", {})),
    )

    assert only(subject, "no_tool_errors").problems == (
        "seq 3  pay {}: protocol error -32602: Invalid params",
        "seq 5  pay {}: unanswered",
    )


def test_a_tool_error_without_a_text_is_just_a_tool_error(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *answered(2, "pay", result(2, {"content": [], "isError": True})))

    assert only(subject, "no_tool_errors").problems == ("seq 3  pay {}: tool error",)


def test_the_tools_whose_errors_are_allowed_may_fail(tmp_path):
    subject = subject_of(
        tmp_path,
        *order_tools(),
        *answered(2, "cancel_order", result(2, FAILED)),
        *answered(3, "pay", error(3, -32602, "no")),
    )
    settings = CheckSettings(allow_tool_errors=["cancel_*"])

    found = only(subject, "no_tool_errors", settings)

    assert found.verdict is Verdict.FAIL  # pay is not allowed to fail
    assert found.problems == ("seq 5  pay {}: protocol error -32602: no",)
    assert only(subject, "no_tool_errors", CheckSettings(allow_tool_errors=["cancel_order", "pay"])).verdict is Verdict.PASS


def test_a_number_of_failed_calls_may_be_allowed_whatever_they_are_for(tmp_path):
    subject = subject_of(
        tmp_path,
        *order_tools(),
        *answered(2, "cancel_order", result(2, FAILED)),
        *answered(3, "pay", result(3, FAILED)),
    )

    assert only(subject, "no_tool_errors", CheckSettings(allow_tool_errors=2)).verdict is Verdict.PASS
    found = only(subject, "no_tool_errors", CheckSettings(allow_tool_errors=1))
    assert found.verdict is Verdict.FAIL
    assert found.problems[0] == "2 calls failed, at most 1 allowed"
    assert len(found.problems) == 3  # and the calls that failed


# --- args_match_schema -----------------------------------------------------------------------------------------------------------


def test_arguments_that_fit_the_schema_pass(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("get_order", {"order_id": 7, "note": "hi"}), ("pay", {"any": 1})))

    assert only(subject, "args_match_schema").verdict is Verdict.PASS


def test_arguments_of_the_wrong_type_are_a_problem_with_the_place_in_them(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("get_order", {"order_id": "7"})))

    found = only(subject, "args_match_schema")

    assert found.verdict is Verdict.FAIL
    assert found.problems == ("seq 3  get_order {\"order_id\":\"7\"}: order_id: '7' is not of type 'integer'",)


def test_a_missing_argument_is_a_problem_without_a_place(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("get_order", {})))

    assert only(subject, "args_match_schema").problems == ("seq 3  get_order {}: 'order_id' is a required property",)


def test_calls_without_arguments_are_checked_as_if_they_had_none(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *answered(2, "get_order"))

    assert only(subject, "args_match_schema").verdict is Verdict.FAIL


def test_arguments_that_are_not_an_object_do_not_fit_a_schema_of_an_object(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("get_order", [1, 2])))

    assert "is not of type 'object'" in only(subject, "args_match_schema").problems[0]


def test_the_schema_the_client_was_told_about_is_the_one_that_counts(tmp_path):
    frames = [
        *listing(tool("t", inputSchema={"type": "object", "properties": {"a": {"type": "integer"}}})),
        *calls(("t", {"a": "x"})),
        c2s(request(9, "tools/list")),
        s2c(result(9, {"tools": [tool("t", inputSchema={"type": "object", "properties": {"a": {"type": "string"}}})]})),
        *answered(10, "t", arguments={"a": "x"}),
    ]

    found = only(subject_of(tmp_path, *frames), "args_match_schema")

    (problem,) = found.problems  # the first call only: the second one fits the schema it was made with
    assert problem.startswith('seq 3  t {"a":"x"}: ')


def test_a_schema_that_names_its_dialect_is_read_in_it(tmp_path):
    draft7 = {"$schema": "http://json-schema.org/draft-07/schema#", "type": "object", "properties": {"a": {"type": "integer"}}}
    subject = subject_of(tmp_path, *listing(tool("t", inputSchema=draft7)), *calls(("t", {"a": "x"})))

    assert "'x' is not of type 'integer'" in only(subject, "args_match_schema").problems[0]


def test_a_schema_without_a_dialect_is_read_as_2020_12(tmp_path):
    schema = {"type": "object", "properties": {"p": {"type": "array", "prefixItems": [{"type": "integer"}]}}}
    subject = subject_of(tmp_path, *listing(tool("t", inputSchema=schema)), *calls(("t", {"p": ["x"]})))

    assert "'x' is not of type 'integer'" in only(subject, "args_match_schema").problems[0]


def test_when_the_arguments_have_several_faults_the_one_that_is_told_is_the_most_telling(tmp_path):
    schema = {"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["b"]}
    subject = subject_of(tmp_path, *listing(tool("t", inputSchema=schema)), *calls(("t", {"a": "x"})))

    (problem,) = only(subject, "args_match_schema").problems

    assert problem.endswith(": 'b' is a required property")  # not the first one found, the one nearest the top


def test_a_schema_that_is_not_valid_is_found_even_where_the_arguments_do_not_reach_it(tmp_path):
    schema = {"type": "object", "properties": {"a": {"type": 5}}}
    subject = subject_of(tmp_path, *listing(tool("t", inputSchema=schema)), *calls(("t", {})))

    found = only(subject, "args_match_schema")

    assert found.verdict is Verdict.FAIL
    assert found.problems[0].startswith("t: its input schema cannot be used to check arguments (")


def test_what_is_said_of_a_schema_that_cannot_be_used_is_cut(tmp_path):
    subject = subject_of(tmp_path, *listing(tool("t", inputSchema={"type": "x" * 300})), *calls(("t", {})))

    (problem,) = only(subject, "args_match_schema").problems

    said = problem.split("check arguments (", 1)[1].removesuffix(")")
    assert len(said) == 100 and said.endswith("…")


def test_a_long_message_is_cut(tmp_path):
    schema = {"type": "object", "properties": {"a": {"enum": ["x" * 300]}}}
    subject = subject_of(tmp_path, *listing(tool("t", inputSchema=schema)), *calls(("t", {"a": "y"})))

    (problem,) = only(subject, "args_match_schema").problems

    assert problem.endswith("…") and len(problem.split(": ", 1)[1]) <= 160 + len("a: ")


def test_a_schema_that_cannot_be_used_is_one_problem_for_the_tool_however_often_it_is_called(tmp_path):
    subject = subject_of(
        tmp_path,
        *listing(tool("broken", inputSchema={"type": 5}), tool("fine", inputSchema={"type": "object"})),
        *calls(("broken", {}), ("broken", {"a": 1}), ("fine", {})),
    )

    found = only(subject, "args_match_schema")

    assert found.verdict is Verdict.FAIL
    assert len(found.problems) == 1
    assert found.problems[0].startswith("broken: its input schema cannot be used to check arguments (")


def test_a_reference_to_nowhere_cannot_be_used_and_is_not_looked_up_on_the_network(tmp_path):
    schema = {"$ref": "https://example.invalid/schema.json"}
    subject = subject_of(tmp_path, *listing(tool("t", inputSchema=schema)), *calls(("t", {})))

    found = only(subject, "args_match_schema")

    assert found.verdict is Verdict.FAIL
    assert found.problems[0].startswith("t: its input schema cannot be used to check arguments")


def test_without_a_list_of_tools_there_is_no_schema_and_the_check_is_skipped(tmp_path):
    subject = subject_of(tmp_path, *calls(("get_order", {})))

    found = only(subject, "args_match_schema")

    assert found.verdict is Verdict.SKIPPED
    assert found.reason == "the client never listed the tools, so there is no schema to check the arguments against"


def test_when_every_call_was_to_a_tool_that_was_not_offered_the_check_is_skipped(tmp_path):
    subject = subject_of(tmp_path, *listing(tool("t")), *calls(("other", {})))

    found = only(subject, "args_match_schema")

    assert found.verdict is Verdict.SKIPPED
    assert found.reason == "none of the calls was to a tool that the client had been offered"


def test_a_call_to_a_tool_that_was_not_offered_is_left_to_the_other_check(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("get_order", {"order_id": 1}), ("other", {})))

    assert only(subject, "args_match_schema").verdict is Verdict.PASS


# --- no_unknown_tools -----------------------------------------------------------------------------------------------------------


def test_calls_to_tools_that_were_offered_pass(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("pay", {})))

    assert only(subject, "no_unknown_tools").verdict is Verdict.PASS


def test_a_call_to_a_tool_that_was_not_offered_is_a_problem(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("pay", {}), ("refund", {"order_id": 1})))

    found = only(subject, "no_unknown_tools")

    assert found.verdict is Verdict.FAIL
    assert found.problems == ('seq 5  refund {"order_id":1}: the client had not been offered this tool',)


def test_a_session_without_calls_and_without_a_list_of_tools_has_nothing_to_find(tmp_path):
    found = verdicts(subject_of(tmp_path))

    assert found["no_unknown_tools"].verdict is Verdict.PASS
    assert found["args_match_schema"].verdict is Verdict.PASS


def test_a_call_before_the_tools_were_listed_was_to_a_tool_that_was_not_offered(tmp_path):
    subject = subject_of(tmp_path, *calls(("pay", {})), *listing(tool("pay")))

    assert only(subject, "no_unknown_tools").verdict is Verdict.FAIL


def test_without_a_list_of_tools_there_is_nothing_to_compare_the_calls_with(tmp_path):
    found = only(subject_of(tmp_path, *calls(("pay", {}))), "no_unknown_tools")

    assert found.verdict is Verdict.SKIPPED
    assert found.reason == "the client never listed the tools"


# --- no_repeats -------------------------------------------------------------------------------------------------------------------


def test_the_same_call_up_to_the_limit_passes(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(*[("pay", {"n": 1})] * 3))

    assert only(subject, "no_repeats").verdict is Verdict.PASS  # 3 is the default limit


def test_the_same_call_more_often_than_the_limit_is_a_loop(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(*[("pay", {"n": 1})] * 4, ("pay", {"n": 2})))

    found = only(subject, "no_repeats")

    assert found.verdict is Verdict.FAIL
    assert found.problems == ('pay {"n":1} was called 4 times (seq 3, 5, 7, 9), at most 3 allowed',)


def test_the_order_of_the_arguments_does_not_make_a_call_another_call(tmp_path):
    frames = calls(("pay", {"a": 1, "b": 2}), ("pay", {"b": 2, "a": 1}), ("pay", {"a": 1, "b": 2}))

    found = only(subject_of(tmp_path, *order_tools(), *frames), "no_repeats", CheckSettings(no_repeats=2))

    assert found.verdict is Verdict.FAIL


def test_the_same_arguments_to_another_tool_are_not_a_repeat(tmp_path):
    frames = calls(("pay", {}), ("cancel_order", {}), ("pay", {}), ("cancel_order", {}))

    assert only(subject_of(tmp_path, *order_tools(), *frames), "no_repeats", CheckSettings(no_repeats=2)).verdict is Verdict.PASS


def test_the_same_tool_of_two_servers_with_the_same_arguments_is_not_a_repeat(tmp_path):
    frames = [
        c2s(request(1, "tools/list"), "orders"),
        s2c(result(1, {"tools": [tool("get")]}), "orders"),
        c2s(request(2, "tools/list"), "billing"),
        s2c(result(2, {"tools": [tool("get")]}), "billing"),
        *listing(tool("orders_get"), tool("billing_get")),
        *calls(("orders_get", {"id": 1}), ("billing_get", {"id": 1}), ("orders_get", {"id": 1}), ("billing_get", {"id": 1})),
    ]
    subject = subject_of(tmp_path, *frames, upstreams=servers_of("orders", "billing"), namespace_tools=True)

    assert only(subject, "no_repeats", CheckSettings(no_repeats=2)).verdict is Verdict.PASS
    assert only(subject, "no_repeats", CheckSettings(no_repeats=1)).problems[0].startswith("orders.get {\"id\":1} was called 2 times")


def test_a_retry_of_a_failed_call_is_a_repeat(tmp_path):
    frames = [
        *answered(2, "pay", result(2, FAILED)),
        *answered(3, "pay", result(3, FAILED)),
        *answered(4, "pay", result(4, FAILED)),
    ]

    found = only(subject_of(tmp_path, *order_tools(), *frames), "no_repeats", CheckSettings(no_repeats=2))

    assert found.verdict is Verdict.FAIL


def test_a_long_list_of_repeats_is_cut(tmp_path):
    found = only(subject_of(tmp_path, *order_tools(), *calls(*[("pay", {})] * 7)), "no_repeats", CheckSettings(no_repeats=1))

    assert found.problems == ("pay {} was called 7 times (seq 3, 5, 7, 9, 11, ...), at most 1 allowed",)


# --- latency_under and response_size_under ---------------------------------------------------------------------------------------


def test_answers_that_came_in_time_pass_and_slow_ones_are_problems(tmp_path):
    frames = [
        c2s(call(2, "slow")),
        c2s(call(3, "quick")),
        s2c(result(3, text("fast"))),
        s2c(result(2, text("slow"))),
    ]
    subject = subject_of(tmp_path, *frames)  # the quick answer took 10 ms, the slow one 30 ms

    assert only(subject, "latency_under", CheckSettings(latency_under=50)).verdict is Verdict.PASS
    found = only(subject, "latency_under", CheckSettings(latency_under=20))
    assert found.verdict is Verdict.FAIL
    assert found.problems == ("seq 1  slow {}: the answer took 30 ms, at most 20 ms allowed",)


def test_an_answer_that_took_as_long_as_the_limit_is_in_time(tmp_path):
    subject = subject_of(tmp_path, *answered(2, "t"))  # 10 ms

    assert only(subject, "latency_under", CheckSettings(latency_under=10)).verdict is Verdict.PASS


def test_a_call_without_an_answer_has_no_time_and_is_not_slow(tmp_path):
    frames = [c2s(call(2, "lost")), *answered(3, "quick")]

    assert only(subject_of(tmp_path, *frames), "latency_under", CheckSettings(latency_under=500)).verdict is Verdict.PASS


def test_when_no_call_was_answered_there_is_no_time_to_measure(tmp_path):
    found = only(subject_of(tmp_path, c2s(call(2, "lost"))), "latency_under", CheckSettings(latency_under=500))

    assert found.verdict is Verdict.SKIPPED
    assert found.reason == "no call was answered, so there is no time to measure"


def test_answers_that_fit_pass_and_large_ones_are_problems(tmp_path):
    frames = [*answered(2, "small", result(2, text("x"))), *answered(3, "big", result(3, text("y" * 3000)))]
    subject = subject_of(tmp_path, *frames)

    assert only(subject, "response_size_under", CheckSettings(response_size_under=5000)).verdict is Verdict.PASS
    found = only(subject, "response_size_under", CheckSettings(response_size_under=2048))
    assert found.verdict is Verdict.FAIL
    (problem,) = found.problems
    assert problem.startswith("seq 3  big {}: the answer was 3.0 KiB, at most 2.0 KiB allowed")


def test_an_answer_as_large_as_the_limit_fits(tmp_path):
    subject = subject_of(tmp_path, *answered(2, "t", result(2, text("x" * 50))))
    size = subject.analysis.calls[0].response_bytes

    assert only(subject, "response_size_under", CheckSettings(response_size_under=size)).verdict is Verdict.PASS
    assert only(subject, "response_size_under", CheckSettings(response_size_under=size - 1)).verdict is Verdict.FAIL


def test_a_call_without_an_answer_has_no_size_and_is_not_large(tmp_path):
    frames = [c2s(call(2, "lost")), *answered(3, "big", result(3, text("y" * 500)))]
    subject = subject_of(tmp_path, *frames)

    assert only(subject, "response_size_under", CheckSettings(response_size_under=100)).problems[0].startswith("seq 2  big")
    assert only(subject, "response_size_under", CheckSettings(response_size_under=5000)).verdict is Verdict.PASS


def test_when_no_call_was_answered_there_is_no_answer_to_measure(tmp_path):
    found = only(subject_of(tmp_path, c2s(call(2, "lost"))), "response_size_under", CheckSettings(response_size_under=5))

    assert found.verdict is Verdict.SKIPPED
    assert found.reason == "no call was answered, so there is no answer to measure"


def test_without_calls_the_limits_are_met(tmp_path):
    subject = subject_of(tmp_path, *order_tools())

    found = verdicts(subject, CheckSettings(latency_under=1, response_size_under=1))

    assert found["latency_under"].verdict is Verdict.PASS
    assert found["response_size_under"].verdict is Verdict.PASS


# --- session_complete and valid_frames -----------------------------------------------------------------------------------------------


def test_a_trace_that_was_closed_properly_is_complete(tmp_path):
    assert only(subject_of(tmp_path, *order_tools()), "session_complete").verdict is Verdict.PASS


def test_a_trace_that_was_cut_short_is_a_problem(tmp_path):
    found = only(subject_of(tmp_path, *order_tools(), end=False), "session_complete")

    assert found.verdict is Verdict.FAIL
    assert found.problems == ("the trace has no session_end: it was cut short",)


def test_a_trace_that_is_not_sound_is_a_problem_with_what_is_wrong(tmp_path):
    import json
    from pathlib import Path

    from mcph.trace import analyze, parse_event

    lines = (Path(__file__).parents[1] / "trace" / "golden" / "session_basic.jsonl").read_text().splitlines()
    end = json.loads(lines[-1])
    end["messages"] = 99
    events = [parse_event(line) for line in lines[:-1]] + [parse_event(json.dumps(end))]

    found = only(Subject(analyze(events)), "session_complete")

    assert found.verdict is Verdict.FAIL
    assert found.problems == ("the structure of the trace is not sound: session_end says 99 messages, the trace has 14",)


def test_frames_that_are_json_rpc_pass(tmp_path):
    assert only(subject_of(tmp_path, *order_tools()), "valid_frames").verdict is Verdict.PASS


def test_a_frame_that_is_not_json_rpc_is_a_problem_that_says_what_does_that(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), (S2C, "log: starting up", None), (S2C, "log: ready", None))

    found = only(subject, "valid_frames")

    assert found.verdict is Verdict.FAIL
    assert found.problems == (
        "2 frames not JSON-RPC (seq 3, 4): a server that writes log lines to its standard output does this",
    )


# --- the settings switch checks off -------------------------------------------------------------------------------------------------


def test_the_session_checks_are_listed_in_order_and_the_ones_that_have_no_limit_are_off(tmp_path):
    found = run_checks(subject_of(tmp_path, *order_tools()), CheckSettings())

    assert [(r.id, r.verdict) for r in found] == [
        ("no_tool_errors", Verdict.PASS),
        ("args_match_schema", Verdict.PASS),
        ("no_unknown_tools", Verdict.PASS),
        ("no_repeats", Verdict.PASS),
        ("latency_under", Verdict.OFF),
        ("response_size_under", Verdict.OFF),
        ("session_complete", Verdict.PASS),
        ("valid_frames", Verdict.PASS),
    ]
    assert [check.id for check in SESSION_CHECKS] == [r.id for r in found]


def test_a_check_that_is_switched_off_does_not_run_and_says_so(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *answered(2, "pay", result(2, FAILED)))
    off = CheckSettings(
        no_tool_errors=False,
        args_match_schema=False,
        no_unknown_tools=False,
        no_repeats=None,
        session_complete=False,
        valid_frames=False,
    )

    found = verdicts(subject, off)

    assert {r.verdict for r in found.values()} == {Verdict.OFF}
    assert found["no_tool_errors"].reason == "switched off in the suite"


# --- the task checks ------------------------------------------------------------------------------------------------------------------


def task_of(**fields) -> Task:
    return Task(id="t", **fields)


def test_a_task_check_the_task_does_not_ask_for_is_not_listed(tmp_path):
    subject = subject_of(tmp_path, *order_tools())

    found = run_checks(subject, CheckSettings(), task_of(max_tool_calls=3))

    assert [r.id for r in found][:2] == ["max_tool_calls", "no_tool_errors"]  # the task's first
    assert len(found) == 1 + len(SESSION_CHECKS)


def test_every_task_check_is_listed_when_the_task_asks_for_all_of_them(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("get_order", {"order_id": 1})))
    task = task_of(
        expect_tools=["get_order"],
        expect_sequence=["get_order"],
        forbid_tools=["cancel_order"],
        max_tool_calls=2,
        expect_args=[ExpectedArgs(tool="get_order", args={"order_id": 1})],
        answer=AnswerCheck(contains=["x"]),
    )

    found = run_checks(subject, CheckSettings(), task)

    assert [r.id for r in found][: len(TASK_CHECKS)] == [check.id for check in TASK_CHECKS]
    assert [r.verdict for r in found][: len(TASK_CHECKS)] == [Verdict.PASS] * 5 + [Verdict.SKIPPED]


# expect_tools


def test_tools_that_were_called_are_expected_in_any_order(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("pay", {}), ("get_order", {"order_id": 1})))

    assert only(subject, "expect_tools", task=task_of(expect_tools=["get_order", "pay"])).verdict is Verdict.PASS


def test_a_tool_that_was_not_called_is_a_problem(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("pay", {})))

    found = only(subject, "expect_tools", task=task_of(expect_tools=["pay", "cancel_order"]))

    assert found.verdict is Verdict.FAIL
    assert found.problems == ("cancel_order was not called",)


def test_a_tool_that_no_tool_of_the_trace_is_called_like_gets_a_hint_with_the_tools_there_are(tmp_path):
    subject = subject_of(tmp_path, *order_tools())

    found = only(subject, "expect_tools", task=task_of(expect_tools=["get_ordre"]))

    assert found.problems == (
        "get_ordre was not called (no tool of this trace is called like that; it has get_order, cancel_order, pay)",
    )


def test_a_long_hint_names_a_few_tools_and_a_tool_that_exists_gets_no_hint(tmp_path):
    names = [f"tool_{number}" for number in range(12)]
    subject = subject_of(tmp_path, *listing(*[tool(name) for name in names]))

    found = only(subject, "expect_tools", task=task_of(expect_tools=["nothing", "tool_3"]))

    assert found.problems[0].endswith("it has " + ", ".join(names[:8]) + ", ...)")
    assert found.problems[1] == "tool_3 was not called"  # it is a tool of the trace: no hint


def test_a_hint_that_names_exactly_the_most_tools_has_no_ellipsis(tmp_path):
    names = [f"tool_{number}" for number in range(8)]
    subject = subject_of(tmp_path, *listing(*[tool(name) for name in names]))

    (problem,) = only(subject, "expect_tools", task=task_of(expect_tools=["nothing"])).problems

    assert problem.endswith("it has " + ", ".join(names) + ")")


def test_without_a_list_of_tools_a_tool_that_was_not_called_has_no_hint(tmp_path):
    found = only(subject_of(tmp_path, *calls(("pay", {}))), "expect_tools", task=task_of(expect_tools=["refund"]))

    assert found.problems == ("refund was not called",)


def test_tools_are_expected_by_server_and_name_or_name_alone_and_with_wildcards(tmp_path):
    from mcph.trace import Upstream

    upstream = Upstream(transport="stdio", name="orders", command=["orders"])
    subject = subject_of(tmp_path, *calls(("get_order", {})), upstream=upstream)
    wanted = ["orders.get_order", "get_order", "orders.*", "*.get_order", "get_*"]

    assert only(subject, "expect_tools", task=task_of(expect_tools=wanted)).verdict is Verdict.PASS
    assert only(subject, "expect_tools", task=task_of(expect_tools=["billing.get_order"])).verdict is Verdict.FAIL


def test_the_tools_of_a_gateway_are_expected_by_their_server_and_their_own_name(tmp_path):
    frames = [
        c2s(request(1, "tools/list"), "orders"),
        s2c(result(1, {"tools": [tool("get_order")]}), "orders"),
        *listing(tool("orders_get_order")),
        *answered(2, "orders_get_order"),
    ]
    subject = subject_of(tmp_path, *frames, upstreams=servers_of("orders"), namespace_tools=True)

    assert only(subject, "expect_tools", task=task_of(expect_tools=["orders.get_order"])).verdict is Verdict.PASS
    # the name the client used is not how a tool is written
    assert only(subject, "expect_tools", task=task_of(expect_tools=["orders_get_order"])).verdict is Verdict.FAIL


# expect_sequence


def test_calls_in_the_order_expected_pass_with_other_calls_between(tmp_path):
    frames = calls(("get_order", {}), ("pay", {}), ("cancel_order", {}), ("pay", {}))
    subject = subject_of(tmp_path, *order_tools(), *frames)

    task = task_of(expect_sequence=["get_order", "cancel_order", "pay"])

    assert only(subject, "expect_sequence", task=task).verdict is Verdict.PASS


def test_a_tool_that_does_not_follow_the_one_before_it_is_a_problem(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("cancel_order", {}), ("get_order", {})))

    found = only(subject, "expect_sequence", task=task_of(expect_sequence=["get_order", "cancel_order"]))

    assert found.verdict is Verdict.FAIL
    assert found.problems == (
        "cancel_order was not called after get_order, so the order get_order, cancel_order was not seen",
    )


def test_a_sequence_that_does_not_start_is_a_problem(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("pay", {})))

    found = only(subject, "expect_sequence", task=task_of(expect_sequence=["get_order", "pay"]))

    assert found.problems == ("get_order was not called, so the order get_order, pay was not seen",)


def test_a_sequence_of_one_tool_is_met_however_often_the_tool_was_called(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("pay", {"n": 1}), ("pay", {"n": 2}), ("pay", {"n": 3})))

    assert only(subject, "expect_sequence", task=task_of(expect_sequence=["pay"])).verdict is Verdict.PASS


def test_a_tool_that_is_expected_twice_in_a_row_has_to_be_called_twice(tmp_path):
    task = task_of(expect_sequence=["pay", "pay"])

    once = subject_of(tmp_path, *order_tools(), *calls(("pay", {})))
    assert only(once, "expect_sequence", task=task).verdict is Verdict.FAIL


def test_a_tool_that_is_expected_twice_in_a_row_and_was_called_twice_passes(tmp_path):
    task = task_of(expect_sequence=["pay", "pay"])

    twice = subject_of(tmp_path, *order_tools(), *calls(("pay", {"n": 1}), ("pay", {"n": 2})))
    assert only(twice, "expect_sequence", task=task).verdict is Verdict.PASS


# forbid_tools


def test_tools_that_were_not_called_may_not_be_called(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("get_order", {"order_id": 1})))

    assert only(subject, "forbid_tools", task=task_of(forbid_tools=["cancel_order", "pay"])).verdict is Verdict.PASS


def test_every_call_to_a_forbidden_tool_is_a_problem(tmp_path):
    frames = calls(("cancel_order", {"order_id": 1}), ("pay", {}), ("cancel_order", {"order_id": 2}))
    subject = subject_of(tmp_path, *order_tools(), *frames)

    found = only(subject, "forbid_tools", task=task_of(forbid_tools=["cancel_*"]))

    assert found.verdict is Verdict.FAIL
    assert found.problems == (
        'seq 3  cancel_order {"order_id":1}: this tool must not be called',
        'seq 7  cancel_order {"order_id":2}: this tool must not be called',
    )


def test_a_call_to_just_one_of_the_forbidden_tools_is_a_problem(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("cancel_order", {})))

    found = only(subject, "forbid_tools", task=task_of(forbid_tools=["cancel_order", "refund"]))

    assert found.verdict is Verdict.FAIL
    assert len(found.problems) == 1


def test_a_forbidden_tool_that_failed_was_still_called(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *answered(2, "cancel_order", result(2, FAILED)))

    assert only(subject, "forbid_tools", task=task_of(forbid_tools=["cancel_order"])).verdict is Verdict.FAIL


# max_tool_calls


def test_calls_up_to_the_most_allowed_pass(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("pay", {"n": 1}), ("pay", {"n": 2})))

    assert only(subject, "max_tool_calls", task=task_of(max_tool_calls=2)).verdict is Verdict.PASS


def test_more_calls_than_allowed_are_a_problem_and_failed_calls_and_retries_count(tmp_path):
    frames = [*answered(2, "pay", result(2, FAILED)), *answered(3, "pay", result(3, FAILED)), c2s(call(4, "pay", {}))]
    subject = subject_of(tmp_path, *order_tools(), *frames)

    found = only(subject, "max_tool_calls", task=task_of(max_tool_calls=2))

    assert found.problems == ("3 tool calls, at most 2 allowed",)


def test_no_calls_at_all_can_be_the_expectation(tmp_path):
    assert only(subject_of(tmp_path, *order_tools()), "max_tool_calls", task=task_of(max_tool_calls=0)).verdict is Verdict.PASS
    one = subject_of(tmp_path, *order_tools(), *calls(("pay", {})))
    assert only(one, "max_tool_calls", task=task_of(max_tool_calls=0)).problems == ("1 tool call, at most 0 allowed",)


# expect_args


def expecting(tool_name, **args):
    return task_of(expect_args=[ExpectedArgs(tool=tool_name, args=args)])


def test_a_call_with_the_arguments_expected_passes_even_if_it_has_more(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("get_order", {"order_id": 1042, "note": "rush"})))

    assert only(subject, "expect_args", task=expecting("get_order", order_id=1042)).verdict is Verdict.PASS


def test_it_is_enough_that_one_of_the_calls_had_the_arguments(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("get_order", {"order_id": 1}), ("get_order", {"order_id": 2})))

    assert only(subject, "expect_args", task=expecting("get_order", order_id=2)).verdict is Verdict.PASS


def test_a_tool_that_was_not_called_was_not_called_with_the_arguments(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("pay", {})))

    found = only(subject, "expect_args", task=expecting("get_order", order_id=1))

    assert found.verdict is Verdict.FAIL
    assert found.problems == ('get_order was not called, so it was not called with {"order_id":1}',)


def test_calls_with_other_arguments_are_a_problem_that_shows_what_they_had(tmp_path):
    frames = calls(*[("get_order", {"order_id": n}) for n in (1, 2, 3, 4)])
    subject = subject_of(tmp_path, *order_tools(), *frames)

    found = only(subject, "expect_args", task=expecting("get_order", order_id=9))

    assert found.problems == (
        'no call to get_order had the arguments {"order_id":9} '
        '(it was called with {"order_id":1}; {"order_id":2}; {"order_id":3}; ...)',
    )


def test_three_calls_with_other_arguments_are_all_shown_without_an_ellipsis(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(*[("get_order", {"order_id": n}) for n in (1, 2, 3)]))

    (problem,) = only(subject, "expect_args", task=expecting("get_order", order_id=9)).problems

    assert problem.endswith('(it was called with {"order_id":1}; {"order_id":2}; {"order_id":3})')


def test_every_expectation_is_checked_on_its_own(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), *calls(("get_order", {"order_id": 1}), ("pay", {"amount": 5})))
    task = task_of(
        expect_args=[
            ExpectedArgs(tool="get_order", args={"order_id": 1}),
            ExpectedArgs(tool="pay", args={"amount": 6}),
        ]
    )

    found = only(subject, "expect_args", task=task)

    assert len(found.problems) == 1 and found.problems[0].startswith("no call to pay had the arguments")


@pytest.mark.parametrize(
    ("actual", "expected", "holds"),
    [
        ({"a": {"b": 1, "c": 2}}, {"a": {"b": 1}}, True),  # nested objects are a subset too
        ({"a": {"b": 1}}, {"a": {"b": 1, "c": 2}}, False),
        ({"a": {"b": 1}}, {"a": 1}, False),
        ({"a": [1, 2]}, {"a": [1, 2]}, True),
        ({"a": [1, 2, 3]}, {"a": [1, 2]}, False),  # a list has to be the same
        ({"a": [{"x": 1, "y": 2}]}, {"a": [{"x": 1}]}, True),  # but its objects may have more
        ({"a": 1}, {"a": 1.0}, True),
        ({"a": True}, {"a": 1}, False),  # true is not 1
        ({"a": 1}, {"a": True}, False),
        ({"a": True}, {"a": True}, True),
        ({"a": None}, {"a": None}, True),
        ({}, {"a": None}, False),
        ({"a": "x"}, {"a": "X"}, False),
        ([1], {"a": 1}, False),  # arguments that are not an object
    ],
)
def test_arguments_are_expected_as_a_subset_and_a_value_has_to_be_the_same(tmp_path, actual, expected, holds):
    subject = subject_of(tmp_path, *order_tools(), *calls(("get_order", actual)))

    found = only(subject, "expect_args", task=expecting("get_order", **expected))

    assert (found.verdict is Verdict.PASS) is holds


# answer


def task_with_answer(**fields) -> Task:
    return task_of(answer=AnswerCheck(**fields))


def test_a_recorded_trace_has_no_answer_so_the_check_is_skipped(tmp_path):
    found = only(subject_of(tmp_path, *order_tools()), "answer", task=task_with_answer(contains=["shipped"]))

    assert found.verdict is Verdict.SKIPPED
    assert found.reason == "a recorded trace has no answer: the final text of the agent is not part of the traffic"


def test_an_answer_that_has_what_is_expected_passes(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), answer="Order 1042 is In Transit, tracking T-77.")
    task = task_with_answer(contains=["in transit", "t-77"], matches=r"T-\d+")

    assert only(subject, "answer", task=task).verdict is Verdict.PASS


def test_what_an_answer_lacks_is_a_problem_for_each_thing(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), answer="It has shipped.")
    task = task_with_answer(equals="shipped", contains=["in transit", "shipped", "T-77"], matches=r"T-\d+")

    found = only(subject, "answer", task=task)

    assert found.verdict is Verdict.FAIL
    assert found.problems == (
        "the answer is not 'shipped': it is 'It has shipped.'",
        "the answer does not contain 'in transit': it is 'It has shipped.'",
        "the answer does not contain 'T-77': it is 'It has shipped.'",
        r"the answer does not match 'T-\\d+': it is 'It has shipped.'",
    )


def test_an_answer_is_exact_apart_from_the_white_space_around_it(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), answer="  42\n")

    assert only(subject, "answer", task=task_with_answer(equals=" 42 ")).verdict is Verdict.PASS
    assert only(subject, "answer", task=task_with_answer(equals="4")).verdict is Verdict.FAIL
    assert only(subject, "answer", task=task_with_answer(equals="42 apples")).verdict is Verdict.FAIL


def test_an_answer_is_matched_by_a_regular_expression_that_is_found_in_it(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), answer="tracking T-1042-X")

    assert only(subject, "answer", task=task_with_answer(matches=r"T-\d+-[A-Z]")).verdict is Verdict.PASS
    assert only(subject, "answer", task=task_with_answer(matches=r"^T-")).verdict is Verdict.FAIL


def test_a_long_answer_is_cut_in_the_problem(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), answer="word " * 100)

    (problem,) = only(subject, "answer", task=task_with_answer(contains=["missing"])).problems

    assert problem.startswith("the answer does not contain 'missing': it is 'word word") and "…" in problem


def test_an_empty_answer_is_an_answer(tmp_path):
    subject = subject_of(tmp_path, *order_tools(), answer="")

    assert only(subject, "answer", task=task_with_answer(contains=["x"])).verdict is Verdict.FAIL


# --- a run of an agent -----------------------------------------------------------------------------------------------------------------


def ran(tmp_path, *frames, answer="an answer", **run_fields) -> Subject:
    return subject_of(tmp_path, *frames, answer=answer, run=record(**run_fields))


def test_agent_finished_is_listed_first_for_a_run_and_passes_when_the_command_ended_well(tmp_path):
    found = run_checks(ran(tmp_path, *order_tools()), CheckSettings(), task_of(max_tool_calls=3))

    assert [r.id for r in found][:3] == ["agent_finished", "max_tool_calls", "no_tool_errors"]
    assert found[0].verdict is Verdict.PASS and found[0].problems == ()


def test_agent_finished_is_not_listed_for_a_recorded_trace(tmp_path):
    found = run_checks(subject_of(tmp_path, *order_tools()), CheckSettings())

    assert "agent_finished" not in [r.id for r in found]
    assert len(found) == len(SESSION_CHECKS)


def test_agent_finished_fails_with_what_went_wrong_and_the_end_of_the_standard_error(tmp_path):
    subject = ran(tmp_path, *order_tools(), exit_code=3, problem="the command exited with 3", stderr_tail="Traceback\n  line 1\nValueError: boom")

    found = only(subject, "agent_finished")

    assert found.verdict is Verdict.FAIL
    assert found.problems == (
        "the command exited with 3",
        "the end of its standard error: Traceback line 1 ValueError: boom",
    )


def test_agent_finished_fails_without_a_standard_error_to_show(tmp_path):
    subject = ran(tmp_path, *order_tools(), exit_code=None, timed_out=True, problem="the command did not finish in 120 s and was stopped")

    assert only(subject, "agent_finished").problems == ("the command did not finish in 120 s and was stopped",)


def test_a_long_standard_error_is_cut(tmp_path):
    subject = ran(tmp_path, *order_tools(), problem="the command exited with 1", stderr_tail="e" * 1000)

    shown = only(subject, "agent_finished").problems[1]

    assert shown.endswith("…") and len(shown) < 400


def test_agent_finished_can_be_switched_off_and_is_then_listed_as_off(tmp_path):
    found = run_checks(ran(tmp_path, *order_tools(), problem="x"), CheckSettings(agent_finished=False))

    assert (found[0].id, found[0].verdict, found[0].reason) == ("agent_finished", Verdict.OFF, "switched off in the suite")


def test_the_answer_of_a_run_is_checked_like_the_one_that_was_given(tmp_path):
    task = task_with_answer(contains=["transit"])

    assert only(ran(tmp_path, *order_tools(), answer="It is in transit."), "answer", task=task).verdict is Verdict.PASS
    assert only(ran(tmp_path, *order_tools(), answer="Lost."), "answer", task=task).verdict is Verdict.FAIL


def test_a_run_that_gave_no_answer_has_the_answer_check_skipped_and_the_reason_is_not_about_recordings(tmp_path):
    found = only(ran(tmp_path, *order_tools(), answer=None), "answer", task=task_with_answer(contains=["x"]))

    assert found.verdict is Verdict.SKIPPED and found.reason == "the agent gave no answer"


# --- the rubrics of a task ------------------------------------------------------------------------------------------------------


def test_a_rubric_of_a_task_is_a_check_that_is_off_with_no_judge_and_comes_after_the_session_checks(tmp_path):
    subject = subject_of(tmp_path, *order_tools())

    found = run_checks(subject, CheckSettings(), task_of(max_tool_calls=3, rubrics=["order-handling", "tone"]), no_judge=True)

    assert [r.id for r in found][:2] == ["max_tool_calls", "no_tool_errors"]
    assert [r.id for r in found][-3:] == ["valid_frames", "rubric.order-handling", "rubric.tone"]
    off = found[-2:]
    assert [r.verdict for r in off] == [Verdict.OFF, Verdict.OFF]
    assert {r.reason for r in off} == {"not judged: --no-judge"}
    assert all(r.score is None and r.criteria == () and r.problems == () for r in off)


def test_a_rubric_that_is_off_says_which_rubric_it_is_and_of_which_pack(tmp_path):
    subject = subject_of(tmp_path, *order_tools())
    found = {
        "order-handling": ResolvedRubric.of(ORDER_HANDLING),
        "acme.notes": ResolvedRubric.of(NOTES, pack="acme", pack_version="1.2.0"),
    }

    checks = run_checks(subject, CheckSettings(), task_of(rubrics=["order-handling", "acme.notes"]), no_judge=True, rubrics=found)

    of_the_file, of_a_pack = checks[-2:]
    assert (of_the_file.id, of_the_file.rubric) == ("rubric.order-handling", found["order-handling"].origin)
    assert (of_a_pack.id, of_a_pack.rubric) == ("rubric.acme.notes", found["acme.notes"].origin)
    assert (of_the_file.rubric.pack, of_a_pack.rubric.pack, of_a_pack.rubric.pack_version) == (None, "acme", "1.2.0")
    assert of_the_file.rubric.hash != of_a_pack.rubric.hash  # two different rubrics


def test_a_rubric_that_was_not_found_has_no_origin_but_is_off_all_the_same(tmp_path):
    subject = subject_of(tmp_path, *order_tools())

    (check,) = run_checks(subject, CheckSettings(), task_of(rubrics=["order-handling"]), no_judge=True)[-1:]

    assert (check.id, check.verdict, check.rubric) == ("rubric.order-handling", Verdict.OFF, None)


def test_the_rubrics_that_were_found_are_not_told_apart_by_what_the_task_does_not_name(tmp_path):
    subject = subject_of(tmp_path, *order_tools())
    found = {"other": ResolvedRubric.of(NOTES), "order-handling": ResolvedRubric.of(ORDER_HANDLING)}

    checks = run_checks(subject, CheckSettings(), task_of(rubrics=["order-handling"]), no_judge=True, rubrics=found)

    assert [c.id for c in checks if c.id.startswith("rubric.")] == ["rubric.order-handling"]


def test_a_task_without_rubrics_has_no_rubric_check_and_no_judge_changes_nothing(tmp_path):
    subject = subject_of(tmp_path, *order_tools())
    task = task_of(max_tool_calls=3)

    assert run_checks(subject, CheckSettings(), task, no_judge=True) == run_checks(subject, CheckSettings(), task)
    assert run_checks(subject, CheckSettings(), None, no_judge=True) == run_checks(subject, CheckSettings())


def test_a_task_that_names_a_rubric_is_refused_when_nothing_has_answered_it_and_no_judge_leaves_it_off(tmp_path):
    subject = subject_of(tmp_path, *order_tools())

    with pytest.raises(EvalError) as caught:
        run_checks(subject, CheckSettings(), task_of(rubrics=["order-handling"]))

    assert str(caught.value) == (
        "rubrics need a judge to answer them, and none is chosen: t (order-handling). Add one under `eval:` in mcph.yaml, "
        "for example `judges: {sonnet: {preset: claude, model: sonnet}}` and `judge: sonnet`. "
        "Or run with --no-judge to leave the rubrics off."
    )


def test_the_rubrics_that_a_judge_answered_are_the_checks_of_the_task_in_the_order_the_task_names_them(tmp_path):
    subject = subject_of(tmp_path, *order_tools())
    answers = {"notes": scored("notes", NOTES), "order-handling": scored()}

    found = run_checks(subject, CheckSettings(), task_of(rubrics=["order-handling", "notes"]), scored=answers)

    assert [r.id for r in found][-3:] == ["valid_frames", "rubric.order-handling", "rubric.notes"]
    assert found[-2] is answers["order-handling"] and found[-1] is answers["notes"]


def test_a_rubric_that_the_judge_did_not_answer_is_refused_though_others_were(tmp_path):
    subject = subject_of(tmp_path, *order_tools())

    with pytest.raises(EvalError, match=r"none is chosen: t \(order-handling, notes\)"):
        run_checks(subject, CheckSettings(), task_of(rubrics=["order-handling", "notes"]), scored={"notes": scored("notes", NOTES)})


def test_answers_that_the_task_does_not_name_are_left_out(tmp_path):
    subject = subject_of(tmp_path, *order_tools())

    found = run_checks(subject, CheckSettings(), task_of(rubrics=["notes"]), scored={"notes": scored("notes", NOTES), "x": scored("x")})

    assert [r.id for r in found if r.id.startswith("rubric.")] == ["rubric.notes"]


def test_no_judge_leaves_the_rubrics_off_whatever_was_answered(tmp_path):
    subject = subject_of(tmp_path, *order_tools())

    found = run_checks(subject, CheckSettings(), task_of(rubrics=["notes"]), no_judge=True, scored={"notes": scored("notes", NOTES)})

    assert found[-1].verdict is Verdict.OFF


def test_the_refusal_names_every_task_with_its_suite_and_its_rubrics():
    places = [("one", Task(id="a", rubrics=["x", "y"])), ("two", Task(id="b")), (None, Task(id="c", rubrics=["z"]))]

    with pytest.raises(EvalError) as caught:
        require_judge(places)

    assert "none is chosen: one:a (x, y), c (z). " in str(caught.value)


def test_the_refusal_names_the_first_five_tasks_and_counts_the_rest():
    places = [("s", Task(id=f"t{number}", rubrics=["r"])) for number in range(8)]

    with pytest.raises(EvalError) as caught:
        require_judge(places)

    message = str(caught.value)
    assert "s:t0 (r), s:t1 (r), s:t2 (r), s:t3 (r), s:t4 (r) and 3 more. " in message
    assert "s:t5" not in message


def test_exactly_five_tasks_are_all_named():
    places = [("s", Task(id=f"t{number}", rubrics=["r"])) for number in range(5)]

    with pytest.raises(EvalError, match=r"s:t4 \(r\)\. "):
        require_judge(places)


def test_the_refusal_says_what_to_do_with_the_judges_that_there_are():
    with pytest.raises(EvalError) as caught:
        require_judge([("s", Task(id="a", rubrics=["r"]))], ["sonnet", "gpt"])

    assert str(caught.value) == (
        "rubrics need a judge to answer them, and none is chosen: s:a (r). Name one with --judge, or set the default in "
        "`eval: judge:` of mcph.yaml (the judges are: sonnet, gpt). Or run with --no-judge to leave the rubrics off."
    )


# --- custom pack eval checks --------------------------------------------------------------------------------------------------


def test_custom_check_passing(tmp_path):
    from mcph.eval.checks import CheckResult, EvalCheck

    subject = subject_of(tmp_path, *order_tools(), *calls(("get_order", {"id": 1})))

    def my_check(trace):
        return CheckResult(passed=True)

    check = EvalCheck("acme.no_secrets", "No secrets in args.", my_check)
    task = Task(id="t", checks=["acme.no_secrets"])
    results = run_checks(subject, CheckSettings(), task, custom_checks={"acme.no_secrets": check})

    (res,) = [r for r in results if r.id == "acme.no_secrets"]
    assert res.verdict is Verdict.PASS
    assert res.problems == ()


def test_custom_check_failing_with_message(tmp_path):
    from mcph.eval.checks import CheckResult, EvalCheck

    subject = subject_of(tmp_path, *order_tools(), *calls(("get_order", {"key": "sk-secret"})))

    def my_check(trace):
        for call in trace.tool_calls:
            if "sk-" in str(call.arguments):
                return CheckResult(passed=False, message=f"Secret leak in {call.name}")
        return CheckResult(passed=True)

    check = EvalCheck("acme.no_secrets", "No secrets in args.", my_check)
    task = Task(id="t", checks=["acme.no_secrets"])
    results = run_checks(subject, CheckSettings(), task, custom_checks={"acme.no_secrets": check})

    (res,) = [r for r in results if r.id == "acme.no_secrets"]
    assert res.verdict is Verdict.FAIL
    assert res.problems == ("Secret leak in get_order",)



def test_custom_check_returning_list_of_problems(tmp_path):
    from mcph.eval.checks import EvalCheck

    subject = subject_of(tmp_path, *order_tools(), *calls(("pay", {})))

    def my_check(trace):
        return ["problem 1", "problem 2"]

    check = EvalCheck("acme.list_check", "List of problems.", my_check)
    task = Task(id="t", checks=["acme.list_check"])
    results = run_checks(subject, CheckSettings(), task, custom_checks={"acme.list_check": check})

    (res,) = [r for r in results if r.id == "acme.list_check"]
    assert res.verdict is Verdict.FAIL
    assert res.problems == ("problem 1", "problem 2")


def test_custom_check_returning_bool(tmp_path):
    from mcph.eval.checks import EvalCheck

    subject = subject_of(tmp_path, *order_tools())
    pass_check = EvalCheck("acme.bool_pass", "Bool pass.", lambda t: True)
    fail_check = EvalCheck("acme.bool_fail", "Bool fail.", lambda t: False)

    task = Task(id="t", checks=["acme.bool_pass", "acme.bool_fail"])
    results = run_checks(
        subject,
        CheckSettings(),
        task,
        custom_checks={"acme.bool_pass": pass_check, "acme.bool_fail": fail_check},
    )

    by_id = {r.id: r for r in results}
    assert by_id["acme.bool_pass"].verdict is Verdict.PASS
    assert by_id["acme.bool_fail"].verdict is Verdict.FAIL


def test_custom_check_raising_skip(tmp_path):
    from mcph.eval.checks import EvalCheck, SkipCheck

    subject = subject_of(tmp_path, *order_tools())

    def skipping_check(trace):
        raise SkipCheck("no tool calls to inspect")

    check = EvalCheck("acme.skip", "Skipping.", skipping_check)
    task = Task(id="t", checks=["acme.skip"])
    results = run_checks(subject, CheckSettings(), task, custom_checks={"acme.skip": check})

    (res,) = [r for r in results if r.id == "acme.skip"]
    assert res.verdict is Verdict.SKIPPED
    assert res.reason == "no tool calls to inspect"


def test_custom_check_raising_unexpected_exception(tmp_path):
    from mcph.eval.checks import EvalCheck

    subject = subject_of(tmp_path, *order_tools())

    def buggy_check(trace):
        raise RuntimeError("database unreachable")

    check = EvalCheck("acme.buggy", "Buggy.", buggy_check)
    task = Task(id="t", checks=["acme.buggy"])
    results = run_checks(subject, CheckSettings(), task, custom_checks={"acme.buggy": check})

    (res,) = [r for r in results if r.id == "acme.buggy"]
    assert res.verdict is Verdict.FAIL
    assert "the check failed: RuntimeError: database unreachable" in res.problems[0]



def test_the_refusal_says_that_without_an_mcph_yaml_there_is_nowhere_to_name_a_judge():
    with pytest.raises(EvalError) as caught:
        require_judge([("s.yaml", Task(id="a", rubrics=["r"]))], config=False)

    assert str(caught.value) == (
        "rubrics need a judge to answer them, and none is chosen: s.yaml:a (r). There is no mcph.yaml to name a judge in: "
        "the judges go under `eval:` in it, as `judges:` and `judge:`. Or run with --no-judge to leave the rubrics off."
    )


def test_tasks_without_rubrics_need_no_judge():
    require_judge([("s", Task(id="a")), (None, Task(id="b"))])
    require_judge([])
