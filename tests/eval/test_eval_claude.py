"""The sandbox of ``preset: claude``: its command line, and the reading of what claude says it has."""

import json
import re
from pathlib import Path

import pytest

from mcph.eval import Judge, Runner
from mcph.eval.agent import AgentStopped, SandboxViolation
from mcph.eval.claude import ClaudeJudgeOutput, ClaudeOutput, claude_command, claude_judge_command

FIXTURES = Path(__file__).parent / "fixtures"


def preset(**options) -> Runner:
    return Runner(preset="claude", **options)


def lines(name: str) -> list[bytes]:
    return (FIXTURES / name).read_bytes().splitlines()


def read(name: str, server: str = "orders") -> ClaudeOutput:
    output = ClaudeOutput(server)
    for line in lines(name):
        output.feed(line)
    return output


def init_event(**fields) -> bytes:
    event = {
        "type": "system",
        "subtype": "init",
        "claude_code_version": "2.1.323",
        "model": "m",
        "tools": ["mcp__orders__get_order"],
        "mcp_servers": [{"name": "orders", "status": "connected", "source": "dynamic"}],
    }
    return json.dumps({**event, **fields}).encode()


def result_event(**fields) -> bytes:
    event = {"type": "result", "subtype": "success", "is_error": False, "result": "ok", "num_turns": 1, "total_cost_usd": 0.001}
    return json.dumps({**event, **fields}).encode()


# --- the command ------------------------------------------------------------------------------------------------------------


def test_the_command_runs_claude_with_nothing_but_the_server_under_test():
    assert claude_command(preset()) == [
        "claude",
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--restricted",
        "--strict-mcp-config",
        "--mcp-config",
        "{mcp_config}",
        "--tools",
        "",
        "--allowedTools",
        "mcp__{server}",
        "--disable-slash-commands",
        "--permission-prompts",
        "none",
        "--no-session-persistence",
        "--max-turns",
        "10",
        "--max-budget-usd",
        "1",
    ]


def test_the_options_of_the_preset_are_in_the_command():
    command = claude_command(preset(model="haiku", max_turns=4, max_budget_usd=0.25))

    assert command[command.index("--max-turns") + 1] == "4"
    assert command[command.index("--max-budget-usd") + 1] == "0.25"
    assert command[-2:] == ["--model", "haiku"]


def test_no_model_is_asked_for_unless_the_preset_names_one():
    assert "--model" not in claude_command(preset())


def test_the_prompt_is_not_in_the_command_it_goes_in_on_the_standard_input():
    assert "{prompt}" not in claude_command(preset())


def test_the_sandbox_has_every_flag_that_keeps_the_users_own_setup_out():
    command = claude_command(preset())

    for flag in ("--restricted", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
        assert flag in command
    assert command[command.index("--tools") + 1] == ""  # no built-in tool at all
    assert command[command.index("--permission-prompts") + 1] == "none"
    assert "--safe-mode" not in command  # it would switch off the server under test, too
    assert "--dangerously-skip-permissions" not in command


# --- what claude says it has: a run in the sandbox --------------------------------------------------------------------------


def test_a_run_in_the_sandbox_is_accepted_and_ends_with_the_answer_and_what_the_agent_had():
    output = read("claude_sandboxed.jsonl")

    answer, problem, details = output.finish(0, killed=False)

    assert (answer, problem) == ("Order 1042 is in transit.", None)
    assert details == {
        "agent": "claude",
        "version": "2.1.323",
        "model": "claude-haiku-4-5@20251001",
        "mcp_servers": ["orders"],
        "tools": ["mcp__orders__get_order", "mcp__orders__list_orders"],
        "turns": 3,
        "cost_usd": 0.0081,
    }


def test_what_is_not_an_event_is_left_alone():
    output = ClaudeOutput("orders")

    for line in (b"", b"a warning, not JSON", b"[1, 2]", b'"text"', b"42", b'{"type": "assistant"}'):
        output.feed(line)

    assert output.init is None and output.result is None


# --- what claude says it has: a run that would not be in a sandbox ---------------------------------------------------------


def test_another_mcp_server_stops_the_run_and_the_message_names_it_and_where_it_comes_from():
    with pytest.raises(SandboxViolation) as caught:
        read("claude_leak.jsonl")

    message = str(caught.value)
    assert "MCP servers jira (user)" in message
    assert "orders" in message and "before the agent did anything" in message


def test_tools_that_are_not_of_the_server_under_test_stop_the_run_and_are_listed():
    with pytest.raises(SandboxViolation) as caught:
        read("claude_leak.jsonl")

    message = str(caught.value)
    assert "9 tools that are not of the server under test" in message  # everything but mcp__orders__get_order
    assert "Task, Bash, Edit" in message and "..." in message  # the first of them, and that there are more


def test_one_tool_of_another_server_is_enough():
    output = ClaudeOutput("orders")

    with pytest.raises(SandboxViolation, match=r"1 tools that are not of the server under test \(mcp__jira__deleteIssue\)"):
        output.feed(init_event(tools=["mcp__orders__get_order", "mcp__jira__deleteIssue"]))


def test_a_built_in_tool_is_enough():
    output = ClaudeOutput("orders")

    with pytest.raises(SandboxViolation, match=r"\(Bash\)"):
        output.feed(init_event(tools=["Bash", "mcp__orders__get_order"]))


def test_a_server_that_only_has_the_name_of_the_server_under_as_a_prefix_is_not_it():
    output = ClaudeOutput("orders")

    with pytest.raises(SandboxViolation, match="orders-extra"):
        output.feed(init_event(tools=["mcp__orders-extra__x"], mcp_servers=[{"name": "orders-extra", "status": "connected"}]))


def test_a_tool_of_a_server_whose_name_starts_like_the_one_under_test_is_a_stranger():
    output = ClaudeOutput("orders")

    with pytest.raises(SandboxViolation, match=r"1 tools that are not of the server under test \(mcp__orders-extra__refund\)"):
        output.feed(init_event(tools=["mcp__orders__get_order", "mcp__orders-extra__refund"]))  # no server but orders is listed


def test_at_most_eight_of_the_tools_that_are_not_of_the_server_are_named():
    names = [f"t{number}" for number in range(9)]

    with pytest.raises(SandboxViolation) as eight:
        ClaudeOutput("orders").feed(init_event(tools=["mcp__orders__a", *names[:8]]))
    with pytest.raises(SandboxViolation) as nine:
        ClaudeOutput("orders").feed(init_event(tools=["mcp__orders__a", *names]))

    assert "8 tools that are not of the server under test (t0, t1, t2, t3, t4, t5, t6, t7)" in str(eight.value)
    assert "9 tools that are not of the server under test (t0, t1, t2, t3, t4, t5, t6, t7, ...)" in str(nine.value)
    assert "t8" not in str(nine.value)


def test_an_entry_whose_name_is_not_text_is_a_stranger_and_is_shown_as_it_is():
    entries = [{"name": "orders", "status": "connected"}, {"name": 42, "source": "user"}]

    with pytest.raises(SandboxViolation, match=re.escape("{'name': 42, 'source': 'user'} (user)")):
        ClaudeOutput("orders").feed(init_event(mcp_servers=entries))


def test_a_server_that_is_listed_without_a_source_is_still_named():
    output = ClaudeOutput("orders")

    with pytest.raises(SandboxViolation, match="MCP servers other:"):
        output.feed(init_event(mcp_servers=[{"name": "other", "status": "connected"}, {"name": "orders", "status": "connected"}]))


def test_an_entry_that_is_not_an_object_is_shown_as_it_is():
    output = ClaudeOutput("orders")

    with pytest.raises(SandboxViolation, match="MCP servers weird"):
        output.feed(init_event(mcp_servers=["weird", {"name": "orders", "status": "connected"}]))


@pytest.mark.parametrize("missing", ["tools", "mcp_servers"])
def test_an_event_that_does_not_say_what_claude_has_is_refused_because_nothing_can_be_checked(missing):
    event = json.loads(init_event())
    del event[missing]

    with pytest.raises(SandboxViolation, match="cannot be checked"):
        ClaudeOutput("orders").feed(json.dumps(event).encode())


@pytest.mark.parametrize("fields", [{"tools": "mcp__orders__x"}, {"mcp_servers": {"name": "orders"}}, {"tools": None}])
def test_an_event_whose_lists_are_not_lists_is_refused_too(fields):
    with pytest.raises(SandboxViolation, match="cannot be checked"):
        ClaudeOutput("orders").feed(init_event(**fields))


def test_every_init_event_is_checked_not_only_the_first():
    output = ClaudeOutput("orders")
    output.feed(init_event())

    with pytest.raises(SandboxViolation, match="jira"):
        output.feed(init_event(mcp_servers=[{"name": "jira"}, {"name": "orders", "status": "connected"}]))


def test_the_last_result_is_the_one_that_counts():
    output = ClaudeOutput("orders")
    output.feed(init_event())
    output.feed(result_event(result="first", num_turns=1))
    output.feed(result_event(result="second", num_turns=2))

    answer, problem, details = output.finish(0, killed=False)

    assert (answer, problem, details["turns"]) == ("second", None, 2)


def test_a_result_that_is_not_a_success_is_no_answer_though_it_does_not_say_it_is_an_error():
    output = ClaudeOutput("orders")
    output.feed(init_event())
    output.feed(result_event(subtype="error_during_execution", is_error=False, result="partial"))

    assert output.finish(0, killed=False)[:2] == (None, "claude ended without an answer (error_during_execution)")


def test_the_first_event_is_the_one_the_details_come_from():
    output = ClaudeOutput("orders")
    output.feed(init_event(model="first"))
    output.feed(init_event(model="second"))

    assert output.finish(0, killed=False)[2]["model"] == "first"


# --- the server under test has to be there ------------------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["failed", "pending", "needs-auth"])
def test_a_server_under_test_that_did_not_connect_stops_the_run_without_being_a_leak(status):
    output = ClaudeOutput("orders")

    with pytest.raises(AgentStopped, match=rf"could not connect to the server under test \({status}\)"):
        output.feed(init_event(mcp_servers=[{"name": "orders", "status": status}], tools=[]))


def test_a_server_under_test_that_is_not_there_at_all_stops_the_run():
    output = ClaudeOutput("orders")

    with pytest.raises(AgentStopped, match=r"it is not there"):
        output.feed(init_event(mcp_servers=[], tools=[]))


def test_a_server_that_is_listed_without_a_status_did_not_connect():
    output = ClaudeOutput("orders")

    with pytest.raises(AgentStopped, match=r"it is not there"):
        output.feed(init_event(mcp_servers=[{"name": "orders"}]))


# --- how a run ended ------------------------------------------------------------------------------------------------------------


def test_a_run_that_ran_out_of_turns_has_no_answer_and_says_why():
    answer, problem, details = read("claude_max_turns.jsonl").finish(1, killed=False)

    assert answer is None
    assert problem == "claude ended without an answer (max_turns)"
    assert (details["turns"], details["cost_usd"]) == (2, 0.0072)


def test_a_result_that_says_it_is_an_error_is_not_an_answer_even_with_a_text():
    output = ClaudeOutput("orders")
    output.feed(init_event())
    output.feed(json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": "partial"}).encode())

    answer, problem, _ = output.finish(0, killed=False)

    assert answer is None and problem == "claude ended without an answer (an error)"


def test_the_reason_falls_back_to_the_kind_of_result():
    output = ClaudeOutput("orders")
    output.feed(init_event())
    output.feed(json.dumps({"type": "result", "subtype": "error_max_budget_usd", "is_error": True}).encode())

    assert output.finish(1, killed=False)[1] == "claude ended without an answer (error_max_budget_usd)"


def test_a_result_that_is_not_text_is_an_empty_answer():
    output = ClaudeOutput("orders")
    output.feed(init_event())
    output.feed(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": None}).encode())

    assert output.finish(0, killed=False)[:2] == ("", None)


def test_a_run_that_said_what_it_has_but_ended_without_a_result_has_no_answer_and_nothing_to_say_against_it():
    output = ClaudeOutput("orders")
    output.feed(init_event())

    answer, problem, details = output.finish(0, killed=False)

    assert (answer, problem) == (None, None)
    assert details["agent"] == "claude" and "turns" not in details


def test_a_run_that_said_nothing_and_ended_well_could_have_run_with_anything_and_is_refused():
    with pytest.raises(SandboxViolation, match="finished without saying which MCP servers and tools it had"):
        ClaudeOutput("orders").finish(0, killed=False)


def test_a_run_that_said_nothing_and_failed_never_got_going_and_is_not_a_leak():
    assert ClaudeOutput("orders").finish(1, killed=False) == (None, None, {})
    assert ClaudeOutput("orders").finish(2, killed=False) == (None, None, {})


def test_a_run_that_said_nothing_and_was_stopped_by_mcph_is_not_a_leak_either():
    assert ClaudeOutput("orders").finish(None, killed=True) == (None, None, {})
    assert ClaudeOutput("orders").finish(0, killed=True) == (None, None, {})


# --- a judge: the same sandbox, with no server and the one tool of the answer ------------------------------------------------


def judge_init(**fields) -> bytes:
    return init_event(**{"tools": ["StructuredOutput"], "mcp_servers": [], **fields})


def judged(*events: bytes) -> ClaudeJudgeOutput:
    output = ClaudeJudgeOutput()
    for line in events:
        output.feed(line)
    return output


def test_the_command_of_a_judge_has_the_sandbox_and_the_schema_and_no_mcp_config():
    schema = {"type": "object", "properties": {"a": {"type": "string"}}}

    command = claude_judge_command(Judge(preset="claude"), schema)

    assert command == [
        "claude",
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--json-schema",
        json.dumps(schema),
        "--restricted",
        "--strict-mcp-config",
        "--tools",
        "",
        "--disable-slash-commands",
        "--permission-prompts",
        "none",
        "--no-session-persistence",
        "--max-turns",
        "3",
        "--max-budget-usd",
        "0.5",
    ]
    assert "--mcp-config" not in command and "--allowedTools" not in command


def test_the_judge_may_have_a_model_and_a_budget_of_its_own():
    command = claude_judge_command(Judge(preset="claude", model="haiku", max_budget_usd=0.05), {})

    assert command[command.index("--max-budget-usd") + 1] == "0.05"
    assert command[-2:] == ["--model", "haiku"]


def test_a_judge_that_has_only_the_tool_of_the_answer_is_accepted_and_its_answer_is_the_structured_output():
    answer = {"criteria": [{"id": "a", "evidence": "x", "verdict": "met"}]}
    output = judged(judge_init(), result_event(result="", structured_output=answer, usage={"output_tokens": 77}))

    text, problem, details = output.finish(0, killed=False)

    assert (json.loads(text or ""), problem) == (answer, None)
    assert details["tokens_out"] == 77 and details["cost_usd"] == 0.001
    assert details["model"] == "m" and details["tools"] == ["StructuredOutput"]


def test_a_judge_that_gave_no_structured_output_has_the_text_of_its_result_as_its_answer():
    output = judged(judge_init(), result_event(result='{"criteria": []}'))

    assert output.finish(0, killed=False)[0] == '{"criteria": []}'


def test_a_structured_output_that_is_not_an_object_is_left_to_the_text_of_the_result():
    output = judged(judge_init(), result_event(result="the text", structured_output=["a"]))

    assert output.finish(0, killed=False)[0] == "the text"


@pytest.mark.parametrize("usage", [None, "many", {}, {"output_tokens": "77"}, {"output_tokens": True}, {"output_tokens": None}])
def test_tokens_that_claude_does_not_report_as_a_number_are_not_reported(usage):
    output = judged(judge_init(), result_event(result="x", usage=usage))

    assert "tokens_out" not in output.finish(0, killed=False)[2]


def test_a_judge_that_ended_without_a_result_has_no_answer_and_nothing_else_to_say():
    answer, problem, details = judged(judge_init()).finish(0, killed=False)

    assert (answer, problem) == (None, None) and "tokens_out" not in details


def test_a_judge_that_did_not_finish_well_has_that_as_its_problem_and_no_answer_from_the_structured_output():
    output = judged(
        judge_init(), result_event(subtype="error_max_turns", is_error=True, terminal_reason="max_turns", structured_output={"criteria": []})
    )

    answer, problem, details = output.finish(1, killed=False)

    assert answer is None and problem == "claude ended without an answer (max_turns)"
    assert details["cost_usd"] == 0.001


def test_a_judge_that_said_nothing_and_ended_well_is_refused_like_an_agent_that_does():
    with pytest.raises(SandboxViolation, match="finished without saying which MCP servers and tools it had"):
        ClaudeJudgeOutput().finish(0, killed=False)


@pytest.mark.parametrize(
    ("fields", "named"),
    [
        ({"tools": ["StructuredOutput", "Bash"]}, "1 tools (Bash)"),
        ({"tools": ["Read", "Edit", "StructuredOutput"]}, "2 tools (Read, Edit)"),
        ({"tools": ["mcp__orders__get_order"]}, "1 tools (mcp__orders__get_order)"),
        ({"mcp_servers": [{"name": "jira", "source": "user"}]}, "MCP servers jira (user)"),
        ({"mcp_servers": [{"name": "orders", "status": "connected"}]}, "MCP servers orders"),
        ({"mcp_servers": ["odd"]}, "MCP servers odd"),
    ],
)
def test_a_judge_with_a_tool_that_is_not_the_answer_or_with_any_server_is_stopped_and_the_message_says_which(fields, named):
    with pytest.raises(SandboxViolation) as caught:
        judged(judge_init(**fields))

    message = str(caught.value)
    assert f"claude, as a judge, has {named}" in message
    assert "no tool but StructuredOutput and no MCP server" in message
    assert "stopped before the judge did anything" in message


def test_a_judge_that_has_both_a_server_and_tools_has_both_named():
    with pytest.raises(SandboxViolation, match=r"has MCP servers jira \(user\) and 1 tools \(Bash\)"):
        judged(judge_init(tools=["Bash"], mcp_servers=[{"name": "jira", "source": "user"}]))


def test_at_most_eight_of_the_tools_of_a_judge_are_named():
    tools = [f"Tool{number}" for number in range(12)]

    with pytest.raises(SandboxViolation) as caught:
        judged(judge_init(tools=tools))

    assert "12 tools (Tool0, Tool1, Tool2, Tool3, Tool4, Tool5, Tool6, Tool7, ...)" in str(caught.value)


def test_a_judge_whose_first_event_does_not_say_what_it_has_is_refused_because_nothing_can_be_checked():
    with pytest.raises(SandboxViolation, match="the sandbox of the judge cannot be checked"):
        judged(init_event(mcp_servers="none", tools=["StructuredOutput"]))
    with pytest.raises(SandboxViolation, match="the sandbox of the judge cannot be checked"):
        judged(init_event(mcp_servers=[], tools=None))


def test_every_init_event_of_a_judge_is_checked():
    output = judged(judge_init())

    with pytest.raises(SandboxViolation):
        output.feed(judge_init(tools=["Bash"]))
