"""Planning the run of one prompt (``mcph client-test``): the same sandbox and checks as a task of a suite, with no suite."""

import pytest
import yaml

from mcph.config import Config, load_config
from mcph.eval import EvalError
from mcph.eval import live
from mcph.eval.live import PRESETS, plan_prompt


def config_of(tmp_path, *names: str) -> Config:
    """``mcph.yaml`` with these servers (``orders`` when none), and no ``eval`` section at all."""
    servers = [{"name": name, "transport": "stdio", "command": "x"} for name in names or ("orders",)]
    path = tmp_path / "mcph.yaml"
    path.write_text(yaml.safe_dump({"servers": servers}))
    return load_config(path)


@pytest.fixture(autouse=True)
def agents_on_path(monkeypatch):
    """``claude`` and ``codex`` are programs that are there."""
    monkeypatch.setattr(live.shutil, "which", lambda name: f"/usr/bin/{name}")


def flag(command, name: str) -> str:
    """What follows ``name`` in the command."""
    return command[command.index(name) + 1]


def test_one_prompt_is_one_run_of_one_task_in_one_cell_without_a_suite_file(tmp_path):
    plan = plan_prompt(config_of(tmp_path), "Where is order 1042?")

    (run,) = plan.runs
    assert run.task.prompt == "Where is order 1042?" and run.task.id == "prompt"
    assert run.suite.name == "client-test" and run.suite.suite.tasks == [run.task]
    assert (run.cell.runner, run.cell.target, run.cell.model, run.cell.id) == ("claude", "orders", None, "claude/orders")
    assert (run.repetition.index, run.repetition.of, run.repetition.required) == (1, 1, 1.0)
    assert plan.targets.keys() == {"orders"}


def test_the_agent_is_the_sandboxed_claude_unless_another_preset_is_asked_for(tmp_path):
    claude = plan_prompt(config_of(tmp_path), "hi").runs[0]
    codex = plan_prompt(config_of(tmp_path), "hi", runner="codex").runs[0]

    assert claude.command[0] == "claude" and "--strict-mcp-config" in claude.command
    assert codex.command[0] == "codex" and "--ignore-user-config" in codex.command
    assert codex.cell.id == "codex/orders" and codex.cell.runner_settings.preset == "codex"
    assert PRESETS == ("claude", "codex")


def test_the_target_is_the_only_server_and_the_gateway_when_there_are_several(tmp_path):
    one = plan_prompt(config_of(tmp_path, "orders"), "hi")
    several = plan_prompt(config_of(tmp_path, "orders", "billing"), "hi")

    assert one.runs[0].cell.target == "orders" and not one.targets["orders"].gateway
    assert several.runs[0].cell.target == "gateway" and several.targets["gateway"].gateway


def test_a_server_of_several_or_the_gateway_can_be_asked_for(tmp_path):
    config = config_of(tmp_path, "orders", "billing")

    server = plan_prompt(config, "hi", target="billing")
    gateway = plan_prompt(config, "hi", target="gateway")

    assert server.runs[0].cell.id == "claude/billing" and server.targets["billing"].proxy_args == ("proxy", "--server", "billing")
    assert gateway.runs[0].cell.id == "claude/gateway" and gateway.targets["gateway"].proxy_args == ("proxy", "--gateway")


def test_a_target_that_is_not_a_server_is_an_error_that_lists_the_servers(tmp_path):
    with pytest.raises(EvalError, match=r"the target 'nope' is not a server of mcph.yaml \(known: orders, billing, and gateway"):
        plan_prompt(config_of(tmp_path, "orders", "billing"), "hi", target="nope")


def test_the_model_is_in_the_command_and_the_name_of_the_cell(tmp_path):
    for runner, program in (("claude", "claude"), ("codex", "codex")):
        run = plan_prompt(config_of(tmp_path), "hi", runner=runner, model="small").runs[0]

        assert run.cell.model == "small" and run.cell.id == f"{program}/small/orders"
        assert flag(run.command, "--model") == "small"


def test_without_a_model_the_agent_chooses_its_own(tmp_path):
    run = plan_prompt(config_of(tmp_path), "hi").runs[0]

    assert run.cell.model is None and "--model" not in run.command


def test_the_limits_replace_those_of_the_preset(tmp_path):
    run = plan_prompt(config_of(tmp_path), "hi", timeout=30, max_turns=4, max_budget_usd=0.25).runs[0]

    settings = run.cell.runner_settings
    assert (settings.timeout, settings.max_turns, settings.max_budget_usd) == (30, 4, 0.25)
    assert flag(run.command, "--max-turns") == "4" and flag(run.command, "--max-budget-usd") == "0.25"


def test_without_limits_the_preset_has_its_own(tmp_path):
    settings = plan_prompt(config_of(tmp_path), "hi").runs[0].cell.runner_settings

    assert (settings.timeout, settings.max_turns, settings.max_budget_usd) == (120, 10, 1.0)


def test_the_time_limit_is_a_limit_of_codex_too(tmp_path):
    settings = plan_prompt(config_of(tmp_path), "hi", runner="codex", timeout=45).runs[0].cell.runner_settings

    assert settings.timeout == 45


@pytest.mark.parametrize(
    ("limits", "said"),
    [
        ({"max_turns": 3}, "--max-turns: only for the runner claude"),
        ({"max_budget_usd": 2.0}, "--max-budget-usd: only for the runner claude"),
        ({"max_turns": 3, "max_budget_usd": 2.0}, "--max-turns, --max-budget-usd: only for the runner claude"),
    ],
)
def test_the_limits_of_claude_are_refused_for_codex_which_has_none(tmp_path, limits, said):
    with pytest.raises(EvalError, match=f"{said}; `codex exec` has no limit of turns or cost"):
        plan_prompt(config_of(tmp_path), "hi", runner="codex", **limits)


@pytest.mark.parametrize(
    ("limits", "said"),
    [
        ({"timeout": 0}, "--timeout must be above 0"),
        ({"timeout": -1.5}, "--timeout must be above 0"),
        ({"max_turns": 0}, "--max-turns must be above 0"),
        ({"max_budget_usd": 0}, "--max-budget-usd must be above 0"),
    ],
)
def test_a_limit_must_be_above_zero(tmp_path, limits, said):
    with pytest.raises(EvalError, match=said):
        plan_prompt(config_of(tmp_path), "hi", **limits)


@pytest.mark.parametrize("prompt", ["", "   ", "\n\t"])
def test_there_is_nothing_to_ask_without_a_prompt(tmp_path, prompt):
    with pytest.raises(EvalError, match="there is nothing to ask the agent: the prompt is empty"):
        plan_prompt(config_of(tmp_path), prompt)


def test_only_the_presets_can_be_run_because_they_are_the_ones_that_have_a_sandbox(tmp_path):
    with pytest.raises(EvalError, match="'gemini' is not a runner of mcph client-test \\(it runs claude or codex\\)"):
        plan_prompt(config_of(tmp_path), "hi", runner="gemini")


def test_an_agent_that_is_not_installed_is_an_error_before_anything_is_started(tmp_path, monkeypatch):
    monkeypatch.setattr(live.shutil, "which", lambda name: None)

    with pytest.raises(EvalError, match="the command 'claude' of the runner 'claude' was not found"):
        plan_prompt(config_of(tmp_path), "hi")


def test_the_gateway_needs_the_server_part_of_fastmcp_and_says_so_when_it_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(live, "server_part_problem", lambda: "the server part of FastMCP is not installed")

    with pytest.raises(EvalError, match="the target is the gateway, and the server part of FastMCP is not installed"):
        plan_prompt(config_of(tmp_path, "orders", "billing"), "hi")
