"""How an agent is run: a preset or a command, and what a runner may not say."""

import pytest
from pydantic import ValidationError

from mcph.eval import Runner


def problem_with(data: dict) -> str:
    with pytest.raises(ValidationError) as caught:
        Runner.model_validate(data)
    return str(caught.value)


def command(*words: str, **options) -> dict:
    return {"command": list(words), **options}


# --- the preset ------------------------------------------------------------------------------------------------------------------------


def test_the_claude_preset_has_the_limits_that_keep_a_run_from_getting_out_of_hand():
    runner = Runner.model_validate({"preset": "claude"})

    assert runner == Runner(preset="claude")
    assert (runner.timeout, runner.max_turns, runner.max_budget_usd, runner.model) == (120.0, 10, 1.0, None)
    assert runner.command is None


def test_the_options_of_the_claude_preset_are_read():
    runner = Runner.model_validate({"preset": "claude", "model": "haiku", "max_turns": 4, "max_budget_usd": 0.25, "timeout": 30})

    assert (runner.model, runner.max_turns, runner.max_budget_usd, runner.timeout) == ("haiku", 4, 0.25, 30.0)


def test_the_codex_preset_has_a_time_limit_and_nothing_else_to_set_but_the_model():
    runner = Runner.model_validate({"preset": "codex", "model": "gpt-x", "timeout": 30})

    assert runner == Runner(preset="codex", model="gpt-x", timeout=30)
    assert (runner.timeout, runner.model, runner.command) == (30.0, "gpt-x", None)
    assert Runner.model_validate({"preset": "codex"}).model is None


@pytest.mark.parametrize("option", [("max_turns", 3), ("max_budget_usd", 2)])
def test_the_limits_of_claude_are_not_for_the_codex_preset_that_has_none(option):
    message = problem_with({"preset": "codex", **dict([option])})

    assert f"{option[0]}: only for `preset: claude`; `codex exec` has no limit of turns or cost to set (`timeout` is the limit of a run)" in message


def test_the_limits_of_claude_that_are_not_for_the_codex_preset_are_all_listed():
    assert "max_budget_usd, max_turns: only for `preset: claude`" in problem_with({"preset": "codex", "max_turns": 3, "max_budget_usd": 2})


def test_the_replay_preset_is_supported_and_allows_trace():
    runner = Runner.model_validate({"preset": "replay", "trace": "traces/golden/"})

    assert runner == Runner(preset="replay", trace="traces/golden/")
    assert runner.takes_a_model is False
    assert runner.command is None


def test_the_replay_preset_forbids_claude_options():
    message = problem_with({"preset": "replay", "max_turns": 5})
    assert "max_turns: only for `preset: claude`" in message


@pytest.mark.parametrize("preset", ["gpt", "other", "claude-code", ""])
def test_a_preset_that_is_not_known_is_an_error(preset):
    assert "Input should be 'claude', 'codex' or 'replay'" in problem_with({"preset": preset})


def test_a_runner_needs_a_preset_or_a_command_and_not_both():
    for data in ({}, {"timeout": 5}, {"preset": "claude", "command": ["x", "{mcp_config}"]}):
        assert "give either a `preset` (claude, codex, or replay) or a `command`" in problem_with(data)


@pytest.mark.parametrize("given", [0, -1, "soon"])
def test_the_limits_of_a_run_are_numbers_above_zero(given):
    assert "timeout" in problem_with({"preset": "claude", "timeout": given})
    assert "max_budget_usd" in problem_with({"preset": "claude", "max_budget_usd": given})


@pytest.mark.parametrize("given", [0, -1, 1.5, "many"])
def test_the_turns_of_a_run_are_a_number_of_turns(given):
    assert "max_turns" in problem_with({"preset": "claude", "max_turns": given})


def test_a_model_is_not_empty():
    assert "model\n  String should have at least 1 character" in problem_with({"preset": "claude", "model": ""})


def test_a_runner_has_no_other_keys():
    assert "tools\n  Extra inputs are not permitted" in problem_with({"preset": "claude", "tools": "all"})


# --- a command ------------------------------------------------------------------------------------------------------------------------


def test_a_command_is_read_with_its_timeout():
    runner = Runner.model_validate(command("python", "agent.py", "{mcp_config}", "{prompt}", timeout=45))

    assert runner.command == ["python", "agent.py", "{mcp_config}", "{prompt}"] and runner.timeout == 45.0
    assert runner.preset is None


def test_a_command_has_to_say_where_the_configuration_goes_or_the_agent_could_not_reach_the_server():
    message = problem_with(command("python", "agent.py", "{prompt}"))

    assert "the `command` never uses {mcp_config}, so the agent could not reach the server" in message


def test_a_command_may_have_the_placeholder_inside_an_argument():
    assert Runner.model_validate(command("agent", "--config={mcp_config}")).command == ["agent", "--config={mcp_config}"]


@pytest.mark.parametrize("words", [[], ["", "{mcp_config}"]])
def test_a_command_starts_with_the_program_to_run(words):
    assert "a `command` starts with the program to run" in problem_with(command(*words))


def test_an_argument_may_be_empty_as_the_value_of_a_flag_may():
    assert Runner.model_validate(command("agent", "--tools", "", "{mcp_config}")).command == ["agent", "--tools", "", "{mcp_config}"]


@pytest.mark.parametrize("option", [("max_turns", 3), ("max_budget_usd", 2)])
def test_the_options_of_the_claude_preset_are_not_for_a_command(option):
    message = problem_with(command("agent", "{mcp_config}", **dict([option])))

    assert f"{option[0]}: only for `preset: claude`, not for a `command`" in message


def test_the_options_that_are_not_for_a_command_are_all_listed():
    message = problem_with(command("agent", "{mcp_config}", max_turns=3, max_budget_usd=2))

    assert "max_budget_usd, max_turns: only for `preset: claude`" in message


# --- the model ------------------------------------------------------------------------------------------------------------------------


def test_a_command_that_has_a_model_has_to_say_where_it_goes():
    message = problem_with(command("agent", "{mcp_config}", model="small"))

    assert "model: the `command` never uses {model}, so the model could not reach the agent" in message


def test_a_command_may_have_a_model_where_it_says_it_goes():
    runner = Runner.model_validate(command("agent", "--model", "{model}", "{mcp_config}", model="small"))

    assert runner.model == "small"


def test_a_model_can_be_chosen_for_the_preset_and_for_a_command_that_has_the_placeholder_and_for_no_other():
    assert Runner(preset="claude").takes_a_model is True
    assert Runner(preset="codex").takes_a_model is True
    assert Runner.model_validate(command("agent", "--model={model}", "{mcp_config}")).takes_a_model is True
    assert Runner.model_validate(command("agent", "{mcp_config}")).takes_a_model is False


# --- claude in a command -------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "words",
    [
        ["claude", "-p", "{prompt}", "--mcp-config", "{mcp_config}"],
        ["/usr/local/bin/claude", "-p", "--mcp-config", "{mcp_config}"],
        ["env", "claude", "-p", "--mcp-config", "{mcp_config}"],
        ["npx", "claude", "--mcp-config", "{mcp_config}"],
        ["bash", "-c", "claude -p x --mcp-config {mcp_config}"],
        ["claude.exe", "--mcp-config", "{mcp_config}"],
    ],
)
def test_a_command_that_runs_claude_without_strict_mcp_config_is_refused_whatever_way_it_starts_it(words):
    message = problem_with(command(*words))

    assert "runs `claude` without --strict-mcp-config" in message
    assert "would also load the MCP servers that are configured for you" in message
    assert "use `preset: claude`" in message


@pytest.mark.parametrize(
    "words",
    [
        ["claude", "-p", "--strict-mcp-config", "--mcp-config", "{mcp_config}"],
        ["bash", "-c", "claude -p --strict-mcp-config --mcp-config {mcp_config}"],
    ],
)
def test_a_command_that_runs_claude_with_strict_mcp_config_is_accepted(words):
    assert Runner.model_validate(command(*words)).command == words


@pytest.mark.parametrize("words", [["claude-agent", "{mcp_config}"], ["python", "claudette.py", "{mcp_config}"], ["my-claude", "{mcp_config}"]])
def test_a_program_that_only_has_claude_in_its_name_is_not_claude(words):
    assert Runner.model_validate(command(*words)).command == words


# --- codex in a command --------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "words",
    [
        ["codex", "exec", "--json", "-c", "x={mcp_config}"],
        ["/usr/local/bin/codex", "exec", "{mcp_config}"],
        ["env", "codex", "exec", "{mcp_config}"],
        ["npx", "codex", "exec", "{mcp_config}"],
        ["bash", "-c", "codex exec x {mcp_config}"],
        ["codex.exe", "exec", "{mcp_config}"],
    ],
)
def test_a_command_that_runs_codex_without_ignore_user_config_is_refused_whatever_way_it_starts_it(words):
    message = problem_with(command(*words))

    assert "runs `codex` without --ignore-user-config" in message
    assert "would also load the MCP servers, plugins and hooks that are configured for you" in message
    assert "use `preset: codex`" in message


@pytest.mark.parametrize(
    "words",
    [
        ["codex", "exec", "--ignore-user-config", "{mcp_config}"],
        ["bash", "-c", "codex exec --ignore-user-config {mcp_config}"],
    ],
)
def test_a_command_that_runs_codex_with_ignore_user_config_is_accepted(words):
    assert Runner.model_validate(command(*words)).command == words


@pytest.mark.parametrize("words", [["codex-agent", "{mcp_config}"], ["python", "codexify.py", "{mcp_config}"], ["my-codex", "{mcp_config}"]])
def test_a_program_that_only_has_codex_in_its_name_is_not_codex(words):
    assert Runner.model_validate(command(*words)).command == words


def test_a_command_that_runs_both_is_held_to_the_rule_of_each_of_them():
    claude_is_fine = "claude -p --strict-mcp-config x; codex exec {mcp_config}"
    codex_is_fine = "claude -p x; codex exec --ignore-user-config {mcp_config}"

    assert "runs `codex` without --ignore-user-config" in problem_with(command("bash", "-c", claude_is_fine))
    assert "runs `claude` without --strict-mcp-config" in problem_with(command("bash", "-c", codex_is_fine))
