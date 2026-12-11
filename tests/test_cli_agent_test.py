"""``mcph agent test``: one prompt, run with an agent against a server of mcph.yaml or the gateway."""

import re
from pathlib import Path

import pytest
from result_builders import cell, failed, passed, record, result
from typer.testing import CliRunner

from mcph import cli
from mcph.cli import app
from mcph.eval import EvalError, live

runner = CliRunner()

ANSI = re.compile(r"\x1b\[[0-9;]*m")
BASIC = str(Path(__file__).parent / "trace" / "golden" / "session_basic.jsonl")


def agent_test(*args: str, config: str | None = None):
    return runner.invoke(app, [*(["-c", config] if config else []), "agent", "test", *args])


@pytest.fixture
def config(tmp_path) -> str:
    """``mcph.yaml`` with one server, and no ``eval`` section: a prompt needs none."""
    path = tmp_path / "mcph.yaml"
    path.write_text("servers:\n  - {name: orders, transport: stdio, command: x}\n")
    return str(path)


@pytest.fixture(autouse=True)
def agents_on_path(monkeypatch):
    """``claude`` and ``codex`` are programs that are there."""
    monkeypatch.setattr(live.shutil, "which", lambda name: f"/usr/bin/{name}")


def ran(*checks, **run_fields):
    """What a run of the agent came to: a result whose trace is a real file."""
    run = record(command=("claude", "-p"), **run_fields)
    return result(*checks, path=BASIC, task="prompt", suite="agent-test", cell=cell("claude"), run=run)


def returns(monkeypatch, *results):
    """The run of the agent is replaced by these results; what is planned is real."""
    monkeypatch.setattr(cli, "run_plan", lambda config, plan, **options: list(results))


# --- what is asked ---------------------------------------------------------------------------------------------------------


def test_the_help_has_the_prompt_and_the_options_that_choose_the_agent_the_server_and_the_limits():
    result = agent_test("--help")

    text = ANSI.sub("", result.output)
    assert result.exit_code == 0
    for option in ("--prompt", "--agent", "--model", "--target", "--timeout", "--max-turns", "--max-budget-usd"):
        assert option in text
    assert "claude" in text and "codex" in text


def test_the_command_is_in_the_list_of_commands():
    assert "agent" in ANSI.sub("", runner.invoke(app, ["--help"]).output)


def test_without_a_prompt_there_is_nothing_to_run_and_it_is_an_error_before_anything_else_is_looked_at(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # there is no mcph.yaml either: the prompt is what is missed first

    result = agent_test()

    assert result.exit_code == 2
    assert "Error: --prompt is required: what to ask the agent" in result.output
    assert "Config file not found" not in result.output


def test_it_needs_mcph_yaml_to_know_the_servers(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    result = agent_test("--prompt", "hi")

    assert result.exit_code == 2
    assert "Config file not found" in result.output


def test_the_flags_are_what_is_planned(config, monkeypatch):
    planned = {}

    def plan_prompt(config, prompt, **options):
        planned.update(prompt=prompt, **options)
        raise EvalError("stop here")

    monkeypatch.setattr(cli, "plan_prompt", plan_prompt)

    agent_test(
        "--prompt", "Where is order 1042?", "--agent", "codex", "--model", "m", "--target", "gateway",
        "--timeout", "30.5", "--max-turns", "4", "--max-budget-usd", "0.25", config=config,
    )  # fmt: skip

    assert planned == {
        "prompt": "Where is order 1042?",
        "runner": "codex",
        "model": "m",
        "target": "gateway",
        "timeout": 30.5,
        "max_turns": 4,
        "max_budget_usd": 0.25,
    }


def test_deprecated_runner_flag_is_accepted_as_alias(config, monkeypatch):
    planned = {}

    def plan_prompt(config, prompt, **options):
        planned.update(prompt=prompt, **options)
        raise EvalError("stop here")

    monkeypatch.setattr(cli, "plan_prompt", plan_prompt)

    agent_test("--prompt", "hi", "--runner", "codex", config=config)

    assert planned["runner"] == "codex"


def test_without_flags_the_agent_is_claude_and_the_rest_is_up_to_the_preset(config, monkeypatch):
    planned = {}

    def plan_prompt(config, prompt, **options):
        planned.update(options)
        raise EvalError("stop here")

    monkeypatch.setattr(cli, "plan_prompt", plan_prompt)

    agent_test("--prompt", "hi", config=config)

    assert planned == {"runner": "claude", "model": None, "target": None, "timeout": None, "max_turns": None, "max_budget_usd": None}


# --- what is shown ---------------------------------------------------------------------------------------------------------


def test_the_announcement_goes_to_the_standard_error_and_the_result_to_the_standard_output(config, monkeypatch):
    echoed: list[tuple[str, bool]] = []
    monkeypatch.setattr(cli.typer, "echo", lambda message="", err=False, **options: echoed.append((str(message), err)))
    returns(monkeypatch, ran(passed("agent_finished")))

    result = agent_test("--prompt", "hi", "--model", "haiku", config=config)

    assert result.exit_code == 0
    (said,) = [message for message, err in echoed if err]
    assert said == "mcph agent test: running claude (haiku) against orders: at most 120 s, 10 turns, $1"
    (shown,) = [message for message, err in echoed if not err]
    assert shown.startswith("Ran claude in 1.5 s, exit code 0\n\nAnswer:\n  It is in transit.\n\nTrace ")
    assert shown.endswith("1 check passed.")


def test_the_announcement_says_the_limits_that_apply_to_the_agent(config, monkeypatch):
    echoed: list[str] = []
    monkeypatch.setattr(cli.typer, "echo", lambda message="", err=False, **options: echoed.append(str(message)) if err else None)
    returns(monkeypatch, ran(passed("agent_finished")))

    agent_test("--prompt", "hi", "--max-turns", "1", "--max-budget-usd", "0.5", "--timeout", "9", config=config)
    agent_test("--prompt", "hi", "--agent", "codex", "--timeout", "9", config=config)

    assert echoed == [
        "mcph agent test: running claude against orders: at most 9 s, 1 turn, $0.5",
        "mcph agent test: running codex against orders: at most 9 s",  # codex has no turns or cost to limit
    ]


def test_the_session_of_the_run_is_shown_as_mcph_trace_print_shows_it(config, monkeypatch):
    returns(monkeypatch, ran(passed("agent_finished")))

    output = agent_test("--prompt", "hi", config=config).output

    assert f"Trace 20261130T101503Z-3f9a1c ({BASIC})" in output
    assert "Tools offered to the client (1): get_order" in output
    assert "Tool calls (2: 1 ok, 1 protocol error):" in output


# --- the exit code ---------------------------------------------------------------------------------------------------------


def test_the_exit_code_is_0_when_no_check_failed(config, monkeypatch):
    returns(monkeypatch, ran(passed("agent_finished"), passed("no_tool_errors")))

    assert agent_test("--prompt", "hi", config=config).exit_code == 0


def test_the_exit_code_is_1_when_a_check_failed_and_the_result_says_which(config, monkeypatch):
    returns(monkeypatch, ran(passed("no_tool_errors"), failed("agent_finished", "the command exited with 3"), exit_code=3))

    result = agent_test("--prompt", "hi", config=config)

    assert result.exit_code == 1
    assert "  FAIL   agent_finished: the command exited with 3" in result.output
    assert result.output.rstrip().endswith("1 of 2 checks failed.")


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        (["--agent", "gemini"], "Error: 'gemini' is not an agent of mcph agent test (it runs claude or codex)"),
        (["--target", "nope"], "Error: the target 'nope' is not a server of mcph.yaml (known: orders, and gateway for all of them)"),
        (["--agent", "codex", "--max-turns", "3"], "Error: --max-turns: only for the runner claude"),
        (["--timeout", "0"], "Error: --timeout must be above 0"),
    ],
)
def test_what_cannot_be_planned_is_an_error_with_exit_code_2_and_nothing_is_run(config, monkeypatch, arguments, said):
    def never(*args, **options):
        raise AssertionError("the agent must not be run")

    monkeypatch.setattr(cli, "run_plan", never)

    result = agent_test("--prompt", "hi", *arguments, config=config)

    assert result.exit_code == 2
    assert said in result.output
    assert "Answer:" not in result.output


def test_an_agent_that_is_not_installed_is_an_error_with_exit_code_2(config, monkeypatch):
    monkeypatch.setattr(live.shutil, "which", lambda name: None)

    result = agent_test("--prompt", "hi", config=config)

    assert result.exit_code == 2
    assert "Error: the command 'claude' of the runner 'claude' was not found" in result.output


def test_a_run_that_breaks_the_sandbox_is_an_error_with_exit_code_2_and_shows_no_result(config, monkeypatch):
    def run_plan(config, plan, **options):
        raise EvalError("claude has MCP servers jira (user) that are not the server under test")

    monkeypatch.setattr(cli, "run_plan", run_plan)

    result = agent_test("--prompt", "hi", config=config)

    assert result.exit_code == 2
    assert "Error: claude has MCP servers jira (user)" in result.output
    assert "Answer:" not in result.output


def test_agent_test_resolves_agent_from_agents_section(tmp_path, monkeypatch):
    config_file = tmp_path / "mcph.yaml"
    config_file.write_text(
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "agents:\n"
        "  haiku: {preset: claude, model: haiku, max_budget_usd: 0.50, timeout: 60}\n"
        "  luna: {preset: codex, model: gpt-6-luna}\n"
    )
    echoed: list[tuple[str, bool]] = []
    monkeypatch.setattr(cli.typer, "echo", lambda message="", err=False, **options: echoed.append((str(message), err)))
    returns(monkeypatch, ran(passed("agent_finished")))

    result = agent_test("--prompt", "hi", "--agent", "haiku", config=str(config_file))
    assert result.exit_code == 0
    (said,) = [message for message, err in echoed if err]
    assert "mcph agent test: running haiku (haiku) against orders: at most 60 s, 10 turns, $0.5" in said


def test_agent_test_agent_with_model_override(tmp_path, monkeypatch):
    config_file = tmp_path / "mcph.yaml"
    config_file.write_text(
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "agents:\n"
        "  haiku: {preset: claude, model: haiku}\n"
    )
    echoed: list[tuple[str, bool]] = []
    monkeypatch.setattr(cli.typer, "echo", lambda message="", err=False, **options: echoed.append((str(message), err)))
    returns(monkeypatch, ran(passed("agent_finished")))

    result = agent_test("--prompt", "hi", "--agent", "haiku", "--model", "sonnet", config=str(config_file))
    assert result.exit_code == 0
    (said,) = [message for message, err in echoed if err]
    assert "mcph agent test: running haiku (sonnet) against orders:" in said


def test_agent_test_agent_and_runner_conflict(config):
    result = agent_test("--prompt", "hi", "--agent", "haiku", "--runner", "luna", config=config)
    assert result.exit_code == 2
    assert "Error: --agent and --runner cannot specify different agents" in result.output


def test_agent_test_unknown_agent_lists_known_agents(tmp_path):
    config_file = tmp_path / "mcph.yaml"
    config_file.write_text(
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "agents:\n"
        "  haiku: {preset: claude, model: haiku}\n"
    )
    result = agent_test("--prompt", "hi", "--agent", "unknown", config=str(config_file))
    assert result.exit_code == 2
    assert "Error: 'unknown' is not an agent of mcph.yaml (known: haiku, and presets claude, codex)" in result.output


def test_agent_test_with_custom_command_agent(tmp_path, monkeypatch):
    config_file = tmp_path / "mcph.yaml"
    config_file.write_text(
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "agents:\n"
        "  custom: {command: [python, agent.py, '{mcp_config}', '{prompt}'], timeout: 45}\n"
    )
    echoed: list[tuple[str, bool]] = []
    monkeypatch.setattr(cli.typer, "echo", lambda message="", err=False, **options: echoed.append((str(message), err)))
    returns(monkeypatch, ran(passed("agent_finished")))

    result = agent_test("--prompt", "hi", "--agent", "custom", config=str(config_file))
    assert result.exit_code == 0
    (said,) = [message for message, err in echoed if err]
    assert "mcph agent test: running custom against orders: at most 45 s" in said


def test_agent_test_with_judge_only_agent_fails(tmp_path):
    config_file = tmp_path / "mcph.yaml"
    config_file.write_text(
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "agents:\n"
        "  judge_only: {command: [judge, --model, '{model}']}\n"
    )
    result = agent_test("--prompt", "hi", "--agent", "judge_only", config=str(config_file))
    assert result.exit_code == 2
    assert "Error: agent 'judge_only' cannot be used as a runner: the `command` never uses {mcp_config}" in result.output


def test_agent_test_limits_on_non_claude_agent(tmp_path):
    config_file = tmp_path / "mcph.yaml"
    config_file.write_text(
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "agents:\n"
        "  luna: {preset: codex, model: gpt-6-luna}\n"
        "  custom: {command: [agent, '{mcp_config}', '{prompt}']}\n"
    )
    # codex agent with max_turns
    res = agent_test("--prompt", "hi", "--agent", "luna", "--max-turns", "5", config=str(config_file))
    assert res.exit_code == 2
    assert "Error: --max-turns: only for the runner claude" in res.output

    # codex agent with max_budget_usd
    res = agent_test("--prompt", "hi", "--agent", "luna", "--max-budget-usd", "0.5", config=str(config_file))
    assert res.exit_code == 2
    assert "Error: --max-budget-usd: only for the runner claude" in res.output

    # command agent with max_turns
    res = agent_test("--prompt", "hi", "--agent", "custom", "--max-turns", "5", config=str(config_file))
    assert res.exit_code == 2
    assert "Error: --max-turns: only for the runner claude" in res.output

    # command agent with max_budget_usd
    res = agent_test("--prompt", "hi", "--agent", "custom", "--max-budget-usd", "0.5", config=str(config_file))
    assert res.exit_code == 2
    assert "Error: --max-budget-usd: only for the runner claude" in res.output


def test_agent_test_timeout_override_on_defined_agent(tmp_path, monkeypatch):
    config_file = tmp_path / "mcph.yaml"
    config_file.write_text(
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "agents:\n"
        "  haiku: {preset: claude, model: haiku, timeout: 120}\n"
    )
    echoed: list[tuple[str, bool]] = []
    monkeypatch.setattr(cli.typer, "echo", lambda message="", err=False, **options: echoed.append((str(message), err)))
    returns(monkeypatch, ran(passed("agent_finished")))

    result = agent_test("--prompt", "hi", "--agent", "haiku", "--timeout", "50", "--max-turns", "5", "--max-budget-usd", "0.25", config=str(config_file))
    assert result.exit_code == 0
    (said,) = [message for message, err in echoed if err]
    assert "mcph agent test: running haiku (haiku) against orders: at most 50 s, 5 turns, $0.25" in said
