"""``preset: codex``: its command line, and the reading of what codex does, which is all of its sandbox that mcph can check.

The fixtures have the shape of the output of ``codex exec --json`` (codex-cli 0.173.0), shortened.
"""

import json
import tomllib
from pathlib import Path

import pytest

from mcph.eval import Judge, Runner
from mcph.eval.agent import SandboxViolation
from mcph.eval.codex import (
    FEATURES_OFF,
    RESOURCE_TOOLS,
    CodexJudgeOutput,
    CodexOutput,
    codex_command,
    codex_judge_command,
    toml_value,
)
from mcph.eval.live import fill

FIXTURES = Path(__file__).parent / "fixtures"


def preset(**options) -> Runner:
    return Runner(preset="codex", **options)


def read(name: str, server: str = "orders") -> CodexOutput:
    output = CodexOutput(server)
    for line in (FIXTURES / name).read_bytes().splitlines():
        output.feed(line)
    return output


def event(kind: str, **fields) -> bytes:
    return json.dumps({"type": kind, **fields}).encode()


def item(kind: str, event_kind: str = "item.completed", **fields) -> bytes:
    return event(event_kind, item={"id": "item_0", "type": kind, **fields})


def call(server: str, tool: str, event_kind: str = "item.started") -> bytes:
    return item("mcp_tool_call", event_kind, server=server, tool=tool, arguments={})


def started(output: CodexOutput) -> CodexOutput:
    output.feed(event("thread.started", thread_id="t"))
    return output


# --- the command ------------------------------------------------------------------------------------------------------------


def test_the_command_runs_codex_with_nothing_but_the_server_under_test():
    assert codex_command(preset()) == [
        "codex",
        "exec",
        "--json",
        "--strict-config",
        "--ignore-user-config",
        "--ignore-rules",
        "--ephemeral",
        "--skip-git-repo-check",
        "--sandbox",
        "read-only",
        "--disable", "shell_tool",
        "--disable", "unified_exec",
        "--disable", "apps",
        "--disable", "plugins",
        "--disable", "hooks",
        "--disable", "multi_agent",
        "--disable", "view_image",
        "--disable", "image_generation",
        "--disable", "computer_use",
        "--disable", "browser_use",
        "-c", 'web_search="disabled"',
        "-c", "mcp_servers.{server}.command={mcp_command}",
        "-c", "mcp_servers.{server}.args={mcp_args}",
        "-c", 'mcp_servers.{server}.default_tools_approval_mode="approve"',
        "-",
    ]  # fmt: skip


def test_the_model_of_the_runner_or_of_the_cell_is_in_the_command_before_the_prompt_is_read_from_the_input():
    assert codex_command(preset(model="gpt-x"))[-3:] == ["--model", "gpt-x", "-"]
    assert codex_command(preset(model="gpt-x"), "gpt-y")[-3:] == ["--model", "gpt-y", "-"]


def test_no_model_is_asked_for_unless_the_preset_or_the_matrix_names_one():
    assert "--model" not in codex_command(preset())


def test_the_prompt_is_not_in_the_command_it_goes_in_on_the_standard_input():
    command = codex_command(preset())

    assert "{prompt}" not in command and command[-1] == "-"


def test_the_sandbox_has_every_flag_that_keeps_the_users_own_setup_out():
    command = codex_command(preset())

    for flag in ("--ignore-user-config", "--ignore-rules", "--ephemeral", "--strict-config"):
        assert flag in command
    assert command[command.index("--sandbox") + 1] == "read-only"
    assert "--dangerously-bypass-approvals-and-sandbox" not in command
    assert "workspace-write" not in command and "danger-full-access" not in command


def test_every_feature_that_gives_a_tool_is_switched_off():
    command = codex_command(preset())
    disabled = [command[number + 1] for number, word in enumerate(command) if word == "--disable"]

    assert disabled == list(FEATURES_OFF)
    assert {"shell_tool", "unified_exec", "apps", "plugins", "multi_agent"} <= set(disabled)  # the shell, the connectors, other agents


def test_the_command_has_no_placeholder_but_the_three_that_the_server_is_given_in():
    words = " ".join(codex_command(preset()))

    for placeholder in ("{server}", "{mcp_command}", "{mcp_args}"):
        assert placeholder in words
    assert words.replace("{server}", "").replace("{mcp_command}", "").replace("{mcp_args}", "").count("{") == 0


@pytest.mark.parametrize(
    "value",
    ["python", "/opt/my tools/bin/python3.12", 'a "quoted" name', "back\\slash", "tab\there", "line\nbreak", "é😀", ""],
)
def test_a_string_is_a_toml_string_that_reads_back_the_same(value):
    assert tomllib.loads("key = " + toml_value(value)) == {"key": value}


def test_a_list_of_strings_is_a_toml_array_that_reads_back_the_same():
    arguments = ["-m", "mcph", "-c", "/my project/mcph.yaml", "proxy", "--server", "orders", "--trace-out", "/tmp/a b/t.jsonl"]

    assert tomllib.loads("key = " + toml_value(arguments)) == {"key": arguments}


def test_the_server_the_agent_is_given_is_what_the_overrides_say_once_they_are_filled_in():
    values = {
        "server": "orders",
        "mcp_command": toml_value("/venv/bin/python"),
        "mcp_args": toml_value(["-m", "mcph", "proxy", "--server", "orders"]),
    }

    overrides = [fill(word, values) for word in codex_command(preset())]
    keys = {}
    for number, word in enumerate(overrides):
        if word == "-c":
            key, _, value = overrides[number + 1].partition("=")
            keys[key] = tomllib.loads(f"v = {value}")["v"]

    assert keys == {
        "web_search": "disabled",
        "mcp_servers.orders.command": "/venv/bin/python",
        "mcp_servers.orders.args": ["-m", "mcph", "proxy", "--server", "orders"],
        "mcp_servers.orders.default_tools_approval_mode": "approve",
    }


# --- what codex does: a run that keeps to the server under test -------------------------------------------------------------


def test_a_run_that_keeps_to_the_server_under_test_is_accepted_and_ends_with_the_last_message_and_the_tokens():
    output = read("codex_sandboxed.jsonl")

    answer, problem, details = output.finish(0, killed=False)

    assert (answer, problem) == ("Order 1042 is in transit. Tracking number: T-1042-X.", None)
    assert details == {
        "agent": "codex",
        "tokens": {"input_tokens": 27354, "cached_input_tokens": 23808, "output_tokens": 141, "reasoning_output_tokens": 12},
    }


def test_what_is_not_an_event_is_left_alone():
    output = CodexOutput("orders")

    for line in (b"", b"a warning, not JSON", b"[1, 2]", b'"text"', b"42", b'{"type": "turn.started"}', b'{"no": "type"}'):
        output.feed(line)

    assert (output.started, output.completed, output.message, output.failure) == (False, False, None, None)


@pytest.mark.parametrize("kind", ["agent_message", "reasoning", "todo_list", "error"])
def test_the_model_talking_or_keeping_a_list_is_nothing_to_stop_for(kind):
    output = started(CodexOutput("orders"))

    output.feed(item(kind, text="x"))
    output.feed(item(kind, "item.started", text="x"))

    assert output.finish(1, killed=False)[:2] == (None, None)


@pytest.mark.parametrize("tool", RESOURCE_TOOLS)
def test_the_tools_that_codex_has_to_read_the_resources_of_its_servers_are_no_other_server(tool):
    output = started(CodexOutput("orders"))

    output.feed(call("codex", tool))
    output.feed(call("codex", tool, "item.completed"))  # (no exception)


def test_a_call_of_the_server_under_test_is_fine_in_every_state_of_the_item():
    output = started(CodexOutput("orders"))

    for kind in ("item.started", "item.updated", "item.completed"):
        output.feed(call("orders", "get_order", kind))


def test_the_gateway_is_the_server_when_it_is_the_target():
    output = started(CodexOutput("gateway"))

    output.feed(call("gateway", "orders_get_order"))
    with pytest.raises(SandboxViolation, match="the MCP server orders"):
        output.feed(call("orders", "get_order"))


def test_the_last_message_is_the_answer_and_an_earlier_one_is_not():
    output = started(CodexOutput("orders"))
    output.feed(item("agent_message", text="first"))
    output.feed(item("agent_message", text="second"))
    output.feed(event("turn.completed", usage={}))

    assert output.finish(0, killed=False)[:2] == ("second", None)


def test_a_message_that_is_not_text_is_an_empty_answer():
    output = started(CodexOutput("orders"))
    output.feed(item("agent_message", text=None))
    output.feed(event("turn.completed"))

    assert output.finish(0, killed=False)[:2] == ("", None)


def test_a_turn_that_completes_without_a_message_has_an_empty_answer():
    output = started(CodexOutput("orders"))
    output.feed(event("turn.completed", usage={"input_tokens": 5, "output_tokens": 1}))

    answer, problem, details = output.finish(0, killed=False)

    assert (answer, problem) == ("", None)
    assert details["tokens"] == {"input_tokens": 5, "output_tokens": 1}


def test_the_tokens_of_every_turn_are_added_up_and_what_is_not_a_count_is_left_out():
    output = started(CodexOutput("orders"))
    output.feed(event("turn.completed", usage={"input_tokens": 5, "output_tokens": 1, "cached_input_tokens": "many", "reasoning_output_tokens": True}))
    output.feed(event("turn.completed", usage={"input_tokens": 7, "output_tokens": 2}))
    output.feed(event("turn.completed", usage=[1, 2]))

    assert output.finish(0, killed=False)[2]["tokens"] == {"input_tokens": 12, "output_tokens": 3}


def test_a_turn_that_says_nothing_of_its_usage_has_no_tokens():
    output = started(CodexOutput("orders"))
    output.feed(event("turn.completed"))

    assert output.finish(0, killed=False)[2] == {"agent": "codex"}


# --- what codex does: a run that would not be in a sandbox ------------------------------------------------------------------


def test_a_shell_command_stops_the_run_when_it_starts_and_the_message_says_which():
    output = CodexOutput("orders")

    with pytest.raises(SandboxViolation) as caught:
        for line in (FIXTURES / "codex_shell.jsonl").read_bytes().splitlines():
            output.feed(line)

    message = str(caught.value)
    assert "codex ran a shell command (/bin/zsh -lc 'ls /')" in message
    assert "a run has to have the server under test, orders, and nothing else" in message
    assert "The run was stopped." in message
    assert output.message == "I'll run the command."  # nothing after it was read


def test_a_call_of_the_connectors_server_that_comes_with_a_login_stops_the_run_and_names_the_tool_and_the_server():
    with pytest.raises(SandboxViolation) as caught:
        read("codex_apps.jsonl")

    assert "codex called plugin_management.search_plugins of the MCP server codex_apps" in str(caught.value)


@pytest.mark.parametrize(
    ("kind", "said"),
    [
        ("file_change", "changed files"),
        ("web_search", "searched the web"),
        ("collab_tool_call", "started another agent"),
    ],
)
def test_changing_files_searching_the_web_and_starting_another_agent_stop_the_run(kind, said):
    with pytest.raises(SandboxViolation, match=f"codex {said}: a run has to have the server under test"):
        started(CodexOutput("orders")).feed(item(kind, "item.started"))


def test_a_command_is_shown_as_far_as_it_is_short_and_a_command_that_is_not_text_is_not_shown():
    with pytest.raises(SandboxViolation) as long:
        CodexOutput("orders").feed(item("command_execution", command="x" * 200))
    with pytest.raises(SandboxViolation) as odd:
        CodexOutput("orders").feed(item("command_execution", command=["ls"]))

    assert "x" * 79 + "…" in str(long.value) and "x" * 80 not in str(long.value)
    assert str(odd.value).startswith("codex ran a shell command: a run")


def test_another_tool_of_codex_itself_is_not_one_of_the_tools_that_read_resources():
    with pytest.raises(SandboxViolation, match="codex called shell of the MCP server codex"):
        CodexOutput("orders").feed(call("codex", "shell"))


def test_a_server_that_only_has_the_name_of_the_server_under_test_as_a_prefix_is_another_one():
    with pytest.raises(SandboxViolation, match="the MCP server orders-extra"):
        CodexOutput("orders").feed(call("orders-extra", "refund"))


def test_a_call_without_a_server_or_a_tool_is_still_a_stranger():
    with pytest.raises(SandboxViolation, match="codex called a tool of an MCP server that has no name"):
        CodexOutput("orders").feed(item("mcp_tool_call"))


@pytest.mark.parametrize("event_kind", ["item.started", "item.updated", "item.completed"])
def test_every_state_of_an_item_is_checked_not_only_the_one_that_has_ended(event_kind):
    with pytest.raises(SandboxViolation, match="ran a shell command"):
        CodexOutput("orders").feed(item("command_execution", event_kind, command="ls"))


def test_an_item_of_a_kind_that_mcph_does_not_know_stops_the_run_because_it_could_be_anything():
    with pytest.raises(SandboxViolation, match=r"codex wrote an item that mcph does not know \(teleport\)"):
        CodexOutput("orders").feed(item("teleport"))


@pytest.mark.parametrize("not_an_item", [None, "command_execution", ["x"], 42, {}, {"type": 7}, {"type": ["command_execution"]}, {"type": {"a": 1}}])
def test_an_item_that_cannot_be_read_stops_the_run_too(not_an_item):
    with pytest.raises(SandboxViolation, match="codex wrote an item that mcph does not know"):
        CodexOutput("orders").feed(event("item.started", item=not_an_item))


def test_an_item_without_a_type_is_said_to_have_none():
    with pytest.raises(SandboxViolation, match=r"does not know \(it has no type\)"):
        CodexOutput("orders").feed(event("item.started", item={"id": "x"}))


# --- how a run ended ------------------------------------------------------------------------------------------------------------


def test_a_turn_that_failed_has_no_answer_and_says_why():
    answer, problem, details = read("codex_failed.jsonl").finish(1, killed=False)

    assert answer is None
    assert problem == "codex ended without an answer (The 'no-such-model-xyz' model is not supported when using Codex with a ChatGPT account.)"
    assert details == {"agent": "codex"}


@pytest.mark.parametrize("error", [None, {}, {"message": ""}, {"message": "  "}, {"message": 7}, "boom"])
def test_a_failed_turn_without_a_message_is_an_error(error):
    output = started(CodexOutput("orders"))
    output.feed(event("turn.failed", error=error))

    assert output.finish(1, killed=False)[1] == "codex ended without an answer (an error)"


def test_the_message_of_a_failed_turn_is_clipped_and_kept_to_a_line():
    output = started(CodexOutput("orders"))
    output.feed(event("turn.failed", error={"message": "line one\nline two " + "x" * 400}))

    problem = output.finish(1, killed=False)[1]

    assert problem.startswith("codex ended without an answer (line one line two xxx") and problem.endswith("…)")
    assert "\n" not in problem and len(problem) < 360


def test_a_failure_wins_over_a_message_that_came_before_it():
    output = started(CodexOutput("orders"))
    output.feed(item("agent_message", text="I'll try."))
    output.feed(event("turn.failed", error={"message": "the connection was lost"}))

    assert output.finish(1, killed=False)[:2] == (None, "codex ended without an answer (the connection was lost)")


def test_a_run_that_began_but_ended_without_a_turn_has_no_answer_and_nothing_to_say_against_it():
    output = started(CodexOutput("orders"))
    output.feed(item("agent_message", text="I'll try."))

    answer, problem, details = output.finish(0, killed=False)

    assert (answer, problem) == (None, None)
    assert details == {"agent": "codex"}


def test_a_run_that_said_nothing_and_ended_well_could_have_done_anything_and_is_refused():
    with pytest.raises(SandboxViolation, match="finished without writing the events that say what it did"):
        CodexOutput("orders").finish(0, killed=False)


def test_a_run_that_said_nothing_and_failed_never_got_going_and_is_not_a_leak():
    assert CodexOutput("orders").finish(1, killed=False) == (None, None, {})
    assert CodexOutput("orders").finish(2, killed=False) == (None, None, {})


def test_a_run_that_said_nothing_and_was_stopped_by_mcph_is_not_a_leak_either():
    assert CodexOutput("orders").finish(None, killed=True) == (None, None, {})
    assert CodexOutput("orders").finish(0, killed=True) == (None, None, {})


# --- a judge: the sandbox of a run, with no server, and the shape of its answer in a file ------------------------------------


def judged(*lines: bytes) -> CodexJudgeOutput:
    output = CodexJudgeOutput()
    for line in lines:
        output.feed(line)
    return output


def test_the_command_of_a_judge_has_the_sandbox_of_a_run_no_server_and_the_schema_to_be_filled_in():
    command = codex_judge_command(Judge(preset="codex"))

    assert command[:2] == ["codex", "exec"] and command[-3:] == ["--output-schema", "{schema}", "-"]
    for flag in ("--json", "--strict-config", "--ignore-user-config", "--ignore-rules", "--ephemeral", "--skip-git-repo-check"):
        assert flag in command
    assert command[command.index("--sandbox") + 1] == "read-only"
    assert [command[number + 1] for number, word in enumerate(command) if word == "--disable"] == list(FEATURES_OFF)
    assert 'web_search="disabled"' in command
    assert not any("mcp_servers" in word for word in command)
    assert "--model" not in command


def test_the_judge_may_have_a_model_and_it_is_before_the_prompt_on_the_input():
    command = codex_judge_command(Judge(preset="codex", model="gpt-x"))

    assert command[-4:] == ["{schema}", "--model", "gpt-x", "-"]


def test_the_sandbox_of_a_judge_is_the_one_of_a_run_of_codex():
    run = codex_command(preset())
    judge = codex_judge_command(Judge(preset="codex"))

    last = 'web_search="disabled"'  # the last word of the sandbox: what follows it is the server of the run
    assert judge[: judge.index("--output-schema")] == run[: run.index(last) + 1]


def test_a_judge_that_only_thinks_and_answers_is_accepted_and_the_last_message_is_its_answer():
    output = judged(
        event("thread.started", thread_id="t"),
        item("reasoning", text="hmm"),
        item("todo_list", items=[]),
        item("error", message="a warning"),
        item("agent_message", text='{"criteria": []}'),
        event("turn.completed", usage={"output_tokens": 30}),
    )

    answer, problem, details = output.finish(0, killed=False)

    assert (answer, problem) == ('{"criteria": []}', None)
    assert details == {"agent": "codex", "tokens": {"output_tokens": 30}}


@pytest.mark.parametrize(
    ("line", "what"),
    [
        (item("command_execution", command="ls /"), "ran a shell command"),
        (item("file_change"), "changed files"),
        (item("web_search"), "searched the web"),
        (item("collab_tool_call"), "started another agent"),
        (call("orders", "get_order"), "called a tool of an MCP server"),
        (call("codex_apps", "plugin_management.search_plugins"), "called a tool of an MCP server"),
        (item("teleport"), "wrote an item that mcph does not know (teleport)"),
        (event("item.started", item={"id": "i"}), "wrote an item that mcph does not know (it has no type)"),
        (event("item.started", item={"id": "i", "type": 3}), "wrote an item that mcph does not know (it has no type)"),
        (event("item.started", item="text"), "wrote an item that mcph does not know (it has no type)"),
    ],
)
def test_a_judge_that_does_anything_but_think_and_answer_is_stopped_and_the_message_says_what_it_did(line, what):
    with pytest.raises(SandboxViolation) as caught:
        judged(event("thread.started", thread_id="t"), line)

    message = str(caught.value)
    assert f"codex, as a judge, {what}: " in message
    assert "has to have no tool at all" in message and message.endswith("The judgment was stopped.")


def test_a_call_of_the_server_that_a_run_has_is_no_exception_for_a_judge_it_has_none():
    with pytest.raises(SandboxViolation, match="called a tool of an MCP server"):
        judged(call("", "list_mcp_resources"))
