"""The sandbox of ``preset: claude``: its command line, and the reading of what claude says it has."""

import json
import re
from pathlib import Path

import pytest

from mcph.eval import Runner
from mcph.eval.agent import AgentStopped, SandboxViolation
from mcph.eval.claude import ClaudeOutput, claude_command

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
