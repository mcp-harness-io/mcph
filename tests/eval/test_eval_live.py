"""The parts of running suites that need no process: the target, the placeholders, the plan, the trace."""

import asyncio
import json
import sys
import threading
import time
from pathlib import Path

import pytest
import yaml
from pack_builders import HYGIENE, TONE, write_pack
from result_builders import judge_record, scored

from mcph.config import Config, load_config
from mcph.eval import EvalError, Judge, Suite, Task, Verdict, rubric_hash
from mcph.eval import live
from mcph.eval.agent import Finished, TextOutput
from mcph.eval.claude import ClaudeOutput
from mcph.eval.codex import CodexOutput
from mcph.eval.judging import Chosen
from mcph.eval.live import Target, chosen_suites, fill, plan_run, target_of
from mcph.trace import TraceWriter, Upstream, analyze, check_trace, is_complete, read_trace

COMMAND = {"command": ["agent", "{mcp_config}"]}
FILE_KEYS = ("checks", "rubrics", "tasks")


def config_of(tmp_path, *names: str, judges: dict | None = None, judge: str | None = None, **suites: dict) -> Config:
    """``mcph.yaml`` with these servers (``orders`` when none), and the suites that are given by name: each is
    the settings of its entry in ``eval.suites``, and its ``checks`` and ``tasks`` are written to its suite file.
    ``judges`` and ``judge`` are the ones of ``eval``."""
    data: dict = {"servers": [{"name": name, "transport": "stdio", "command": "x"} for name in names or ("orders",)]}
    entries = []
    for name, fields in suites.items():
        (tmp_path / f"{name}.yaml").write_text(yaml.safe_dump({key: value for key, value in fields.items() if key in FILE_KEYS}))
        entries.append({"name": name, "path": f"{name}.yaml", **{key: value for key, value in fields.items() if key not in FILE_KEYS}})
    if entries:
        data["eval"] = {"suites": entries}
    if judges:
        data.setdefault("eval", {})["judges"] = judges
    if judge:
        data.setdefault("eval", {})["judge"] = judge
    path = tmp_path / "mcph.yaml"
    path.write_text(yaml.safe_dump(data))
    return load_config(path)


def tasks(*ids: str) -> list[dict]:
    return [task_with(task_id) for task_id in ids]


def task_with(task_id: str, **fields) -> dict:
    """A task as ``tasks`` makes it, with these keys of its own on top."""
    return {"id": task_id, "prompt": f"prompt of {task_id}", **fields}


def plan_of(config: Config, *names: str, **flags):
    return plan_run(config, chosen_suites(config, names), **flags)


@pytest.fixture
def agent_on_path(monkeypatch):
    """``agent`` and ``claude`` are programs that are there."""
    monkeypatch.setattr(live.shutil, "which", lambda name: f"/usr/bin/{name}")


# --- the target -------------------------------------------------------------------------------------------------------------------


def test_a_server_is_a_target_that_starts_its_proxy(tmp_path):
    target = target_of("orders", config_of(tmp_path, "orders"))

    assert target == Target("orders", ("proxy", "--target", "orders"), (Upstream(transport="stdio", name="orders"),), gateway=False)


def test_the_gateway_has_every_server_behind_it(tmp_path):
    target = target_of("gateway", config_of(tmp_path, "orders", "billing"))

    assert target.entry == "gateway" and target.gateway is True
    assert target.proxy_args == ("proxy", "--gateway")
    assert [u.name for u in target.upstreams] == ["orders", "billing"]


def test_the_gateway_can_be_the_target_with_one_server_too(tmp_path):
    target = target_of("gateway", config_of(tmp_path, "orders"))

    assert target.gateway is True and [u.name for u in target.upstreams] == ["orders"]


def test_one_server_of_several_can_be_the_target(tmp_path):
    target = target_of("billing", config_of(tmp_path, "orders", "billing"))

    assert (target.entry, target.proxy_args, target.gateway) == ("billing", ("proxy", "--target", "billing"), False)
    assert [u.name for u in target.upstreams] == ["billing"]


def test_a_target_has_the_transport_of_the_server_it_is_and_the_gateway_the_transports_of_all():
    config = Config.model_validate(
        {
            "servers": [
                {"name": "orders", "transport": "stdio", "command": "x"},
                {"name": "docs", "transport": "http", "url": "http://localhost:1/mcp"},
            ]
        }
    )

    assert target_of("docs", config).upstreams == (Upstream(transport="http", name="docs"),)
    assert target_of("orders", config).upstreams == (Upstream(transport="stdio", name="orders"),)
    assert target_of("gateway", config).upstreams == (
        Upstream(transport="stdio", name="orders"),
        Upstream(transport="http", name="docs"),
    )


def test_the_gateway_needs_its_extra_and_the_error_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(live, "server_part_problem", lambda: "install the gateway extra")

    with pytest.raises(EvalError, match="the target is the gateway, and install the gateway extra"):
        target_of("gateway", config_of(tmp_path, "orders"))


# --- the placeholders ---------------------------------------------------------------------------------------------------------------


VALUES = {"prompt": "Where is it?", "mcp_config": "/tmp/x/mcp.json", "server": "orders", "task": "lookup", "workdir": "/tmp/x", "model": "small"}


def test_the_placeholders_are_filled_in():
    assert fill("{prompt}", VALUES) == "Where is it?"
    assert fill("--mcp-config={mcp_config}", VALUES) == "--mcp-config=/tmp/x/mcp.json"
    assert fill("mcp__{server}", VALUES) == "mcp__orders"
    assert fill("{task}@{workdir}", VALUES) == "lookup@/tmp/x"
    assert fill("--model={model}", VALUES) == "--model=small"


def test_a_placeholder_that_is_used_twice_is_filled_in_twice():
    assert fill("{server}-{server}", VALUES) == "orders-orders"


def test_what_is_in_braces_and_is_not_a_placeholder_is_left_alone():
    assert fill('{"a": "{prompt}", "b": {}, "c": "{other}"}', VALUES) == '{"a": "Where is it?", "b": {}, "c": "{other}"}'


def test_the_text_that_is_put_in_is_not_looked_at_again():
    values = {**VALUES, "prompt": "{mcp_config}"}

    assert fill("{prompt}", values) == "{mcp_config}"


def test_an_empty_argument_stays_empty():
    assert fill("", VALUES) == ""


def test_the_placeholders_of_a_preset_are_filled_in_where_there_are_values_for_them():
    values = {**VALUES, "mcp_command": '"/venv/bin/python"', "mcp_args": '["-m", "mcph"]'}

    assert fill("mcp_servers.{server}.command={mcp_command}", values) == 'mcp_servers.orders.command="/venv/bin/python"'
    assert fill("args={mcp_args}", values) == 'args=["-m", "mcph"]'


def test_the_placeholders_of_a_preset_are_not_those_of_a_command_that_has_no_values_for_them():
    assert fill("{mcp_command}", VALUES) == "{mcp_command}"
    assert fill("{mcp_args} {server}", VALUES) == "{mcp_args} orders"


# --- which suites ---------------------------------------------------------------------------------------------------------------------


def test_every_suite_is_run_when_none_is_named(tmp_path):
    config = config_of(tmp_path, one={"runners": {"a": COMMAND}}, two={"runners": {"a": COMMAND}})

    assert [suite.name for suite in chosen_suites(config, [])] == ["one", "two"]


def test_the_suites_that_are_named_are_run_in_the_order_they_are_named_and_once(tmp_path):
    config = config_of(tmp_path, one={}, two={}, three={})

    assert [suite.name for suite in chosen_suites(config, ["three", "one", "three"])] == ["three", "one"]


def test_a_name_that_is_not_a_suite_is_an_error_that_lists_the_ones_there_are(tmp_path):
    config = config_of(tmp_path, one={}, two={})

    with pytest.raises(EvalError, match=r"no suite named 'three', 'four' in eval\.suites of mcph\.yaml \(known: one, two\)"):
        chosen_suites(config, ["one", "three", "four", "three"])


def test_without_suites_in_mcph_yaml_there_is_nothing_to_run_and_the_error_says_how_to_add_one(tmp_path):
    config = config_of(tmp_path)

    for names in ([], ["one"]):
        with pytest.raises(EvalError, match="there are no suites in mcph.yaml: add `eval:` with `suites:`.*or check a recorded trace with --trace FILE"):
            chosen_suites(config, names)


# --- what is to be run ----------------------------------------------------------------------------------------------------------------


def test_every_task_of_every_suite_is_run_in_every_cell_of_its_own_matrix_and_the_runs_of_a_cell_come_together(tmp_path, agent_on_path):
    config = config_of(
        tmp_path,
        one={"runners": {"a": COMMAND, "b": COMMAND}, "matrix": {"runner": ["a", "b"]}, "tasks": tasks("x", "y")},
        two={"runners": {"c": COMMAND}, "tasks": tasks("x")},
    )

    plan = plan_of(config)

    assert [(run.suite.name, run.cell.id, run.task.id) for run in plan.runs] == [
        ("one", "a/orders", "x"),
        ("one", "a/orders", "y"),
        ("one", "b/orders", "x"),
        ("one", "b/orders", "y"),
        ("two", "c/orders", "x"),
    ]
    assert all(run.cell.suite == run.suite.name for run in plan.runs)


def test_the_suite_file_is_read_from_the_path_of_its_entry_relative_to_mcph_yaml(tmp_path, agent_on_path):
    config = config_of(tmp_path, one={"runners": {"a": COMMAND}, "tasks": tasks("x")})
    (tmp_path / "suites").mkdir()
    (tmp_path / "one.yaml").rename(tmp_path / "suites" / "tracking.yaml")
    config.eval.suites[0].path = "suites/tracking.yaml"

    (run,) = plan_of(config).runs

    assert run.suite.path == tmp_path / "suites" / "tracking.yaml" and run.suite.name == "one"


def test_the_path_of_a_suite_may_be_absolute(tmp_path, agent_on_path):
    config = config_of(tmp_path, one={"runners": {"a": COMMAND}, "tasks": tasks("x")})
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (tmp_path / "one.yaml").rename(elsewhere / "file.yaml")
    config.eval.suites[0].path = str(elsewhere / "file.yaml")

    assert plan_of(config).runs[0].suite.path == elsewhere / "file.yaml"


def test_a_suite_file_that_is_not_there_is_an_error_that_says_where_it_looked(tmp_path, agent_on_path):
    config = config_of(tmp_path, one={"runners": {"a": COMMAND}})
    (tmp_path / "one.yaml").unlink()

    with pytest.raises(EvalError, match=f"Suite file not found: {tmp_path / 'one.yaml'}"):
        plan_of(config)


def test_one_task_can_be_named_and_it_is_run_in_every_suite_that_has_it(tmp_path, agent_on_path):
    config = config_of(
        tmp_path,
        one={"runners": {"a": COMMAND}, "tasks": tasks("x", "y")},
        two={"runners": {"a": COMMAND}, "tasks": tasks("y")},
        three={"runners": {"a": COMMAND}, "tasks": tasks("x")},
    )

    plan = plan_of(config, task_id="y")

    assert [(run.suite.name, run.task.id) for run in plan.runs] == [("one", "y"), ("two", "y")]


def test_a_suite_that_has_not_the_task_that_is_named_is_left_out_and_its_runner_is_not_asked_for(tmp_path, monkeypatch):
    monkeypatch.setattr(live.shutil, "which", lambda name: None if name == "ghost-agent" else f"/usr/bin/{name}")
    config = config_of(
        tmp_path,
        one={"runners": {"a": COMMAND}, "tasks": tasks("x")},
        two={"runners": {"g": {"command": ["ghost-agent", "{mcp_config}"]}}, "tasks": tasks("y")},
    )

    plan = plan_of(config, task_id="x")

    assert [run.suite.name for run in plan.runs] == ["one"] and plan.describe().startswith("1 run: one: ")


def test_the_flags_apply_to_the_matrix_of_every_suite_that_is_run(tmp_path, agent_on_path):
    config = config_of(
        tmp_path,
        one={"runners": {"a": COMMAND, "b": COMMAND}, "matrix": {"runner": ["a", "b"]}, "tasks": tasks("x")},
        two={"runners": {"b": COMMAND, "c": COMMAND}, "matrix": {"runner": ["b", "c"]}, "tasks": tasks("x")},
    )

    plan = plan_of(config, runners=["b"])

    assert [(run.suite.name, run.cell.id) for run in plan.runs] == [("one", "b/orders"), ("two", "b/orders")]


def test_a_runner_that_a_suite_has_not_is_an_error_that_names_the_suite(tmp_path, agent_on_path):
    config = config_of(
        tmp_path,
        one={"runners": {"a": COMMAND}, "tasks": tasks("x")},
        two={"runners": {"b": COMMAND}, "tasks": tasks("x")},
    )

    with pytest.raises(EvalError, match=r"'a' is not a runner of the suite 'two' \(known: b\)"):
        plan_of(config, runners=["a"])


def test_a_task_is_run_as_many_times_as_the_suite_says_one_run_after_the_other_in_each_cell(tmp_path, agent_on_path):
    config = config_of(
        tmp_path,
        s={"runners": {"a": COMMAND, "b": COMMAND}, "matrix": {"runner": ["a", "b"]}, "repeat": 3, "pass_rate": 0.6, "tasks": tasks("x", "y")},
    )

    plan = plan_of(config)

    assert [(run.cell.id, run.task.id, run.repetition.index) for run in plan.runs] == [
        (cell, task, index) for cell in ("a/orders", "b/orders") for task in ("x", "y") for index in (1, 2, 3)
    ]
    assert {(run.repetition.of, run.repetition.required) for run in plan.runs} == {(3, 0.6)}


def test_a_task_is_run_once_without_repeat_and_has_to_pass_every_time(tmp_path, agent_on_path):
    config = config_of(tmp_path, s={"runners": {"a": COMMAND}, "tasks": tasks("x")})

    (run,) = plan_of(config).runs

    assert run.repetition == live.Repetition(1, 1, 1.0)


def test_the_repeats_of_the_command_line_replace_those_of_every_suite_that_is_run(tmp_path, agent_on_path):
    config = config_of(
        tmp_path,
        one={"runners": {"a": COMMAND}, "repeat": 4, "tasks": tasks("x")},
        two={"runners": {"a": COMMAND}, "tasks": tasks("x")},
    )

    plan = plan_of(config, repeat=2)

    assert [(run.suite.name, run.repetition.index, run.repetition.of) for run in plan.runs] == [
        ("one", 1, 2),
        ("one", 2, 2),
        ("two", 1, 2),
        ("two", 2, 2),
    ]


def test_every_suite_has_the_repeats_and_the_pass_rate_of_its_own(tmp_path, agent_on_path):
    config = config_of(
        tmp_path,
        one={"runners": {"a": COMMAND}, "repeat": 3, "pass_rate": 0.5, "tasks": tasks("x")},
        two={"runners": {"a": COMMAND}, "tasks": tasks("x")},
    )

    plan = plan_of(config)

    assert [(run.suite.name, run.repetition.of, run.repetition.required) for run in plan.runs] == [
        ("one", 3, 0.5),
        ("one", 3, 0.5),
        ("one", 3, 0.5),
        ("two", 1, 1.0),
    ]


def test_a_task_is_run_as_often_as_it_says_itself_and_the_others_as_often_as_the_suite_says(tmp_path, agent_on_path):
    config = config_of(
        tmp_path,
        s={
            "runners": {"a": COMMAND, "b": COMMAND},
            "matrix": {"runner": ["a", "b"]},
            "repeat": 3,
            "tasks": [task_with("x"), task_with("y", repeat=1), task_with("z", repeat=5)],
        },
    )

    plan = plan_of(config)

    one_cell = [("x", index, 3) for index in (1, 2, 3)] + [("y", 1, 1)] + [("z", index, 5) for index in (1, 2, 3, 4, 5)]
    assert [(run.cell.id, run.task.id, run.repetition.index, run.repetition.of) for run in plan.runs] == [
        (cell, *run) for cell in ("a/orders", "b/orders") for run in one_cell
    ]


def test_a_task_that_is_not_repeated_by_its_suite_can_ask_to_be(tmp_path, agent_on_path):
    config = config_of(tmp_path, s={"runners": {"a": COMMAND}, "tasks": [task_with("x"), task_with("y", repeat=2)]})

    assert [(run.task.id, run.repetition.of) for run in plan_of(config).runs] == [("x", 1), ("y", 2), ("y", 2)]


def test_a_task_asks_for_a_pass_rate_of_its_own_and_the_others_have_the_one_of_the_suite(tmp_path, agent_on_path):
    config = config_of(
        tmp_path,
        s={
            "runners": {"a": COMMAND},
            "repeat": 2,
            "pass_rate": 0.5,
            "tasks": [task_with("x", pass_rate=1), task_with("y", pass_rate=0.9), task_with("z")],
        },
    )

    plan = plan_of(config)

    # `x` asks for what is the default of a suite as well, and has it though its suite asks for less
    assert {run.task.id: run.repetition.required for run in plan.runs} == {"x": 1.0, "y": 0.9, "z": 0.5}


def test_the_repeats_of_the_command_line_replace_those_of_the_tasks_as_well(tmp_path, agent_on_path):
    config = config_of(
        tmp_path,
        s={"runners": {"a": COMMAND}, "repeat": 4, "tasks": [task_with("x", repeat=1), task_with("y", repeat=6), task_with("z")]},
    )

    plan = plan_of(config, repeat=2)

    assert [(run.task.id, run.repetition.of) for run in plan.runs] == [(task, 2) for task in "xxyyzz"]


def test_the_pass_rate_of_a_task_stays_when_the_repeats_are_chosen_on_the_command_line(tmp_path, agent_on_path):
    config = config_of(tmp_path, s={"runners": {"a": COMMAND}, "tasks": [task_with("x", pass_rate=0.5)]})

    assert {run.repetition.required for run in plan_of(config, repeat=2).runs} == {0.5}


def test_the_command_of_a_run_has_its_placeholders_still_in_it(tmp_path, agent_on_path):
    config = config_of(tmp_path, s={"runners": {"a": COMMAND}, "tasks": tasks("x")})

    assert plan_of(config).runs[0].command == ("agent", "{mcp_config}")


def test_the_command_of_the_claude_preset_is_the_sandboxed_one_with_the_model_of_the_cell(tmp_path, agent_on_path):
    config = config_of(tmp_path, s={"runners": {"c": {"preset": "claude", "model": "haiku"}}, "tasks": tasks("x")})

    command = plan_of(config, models=["opus"]).runs[0].command

    assert command[:2] == ("claude", "-p") and "--strict-mcp-config" in command and "--restricted" in command
    assert command[command.index("--model") + 1] == "opus"


def test_the_command_of_the_codex_preset_is_the_one_that_keeps_the_users_setup_out_with_the_model_of_the_cell(tmp_path, agent_on_path):
    config = config_of(tmp_path, s={"runners": {"c": {"preset": "codex", "model": "gpt-x"}}, "tasks": tasks("x")})

    command = plan_of(config, models=["gpt-y"]).runs[0].command

    assert command[:2] == ("codex", "exec") and "--ignore-user-config" in command and command[-1] == "-"
    assert command[command.index("--model") + 1] == "gpt-y"
    assert "mcp_servers.{server}.command={mcp_command}" in command  # the placeholders are still in it


def test_a_task_that_no_suite_has_cannot_be_run_and_the_error_lists_the_tasks(tmp_path, agent_on_path):
    config = config_of(tmp_path, s={"runners": {"a": COMMAND}, "tasks": tasks("b", "a")})

    with pytest.raises(EvalError, match=r"s has no task 'c' \(known: a, b\)"):
        plan_of(config, task_id="c")


def test_the_tasks_that_are_known_are_listed_in_order(tmp_path, agent_on_path):
    config = config_of(tmp_path, s={"runners": {"a": COMMAND}, "tasks": tasks("pear", "fig", "apple", "plum", "cherry", "banana")})

    with pytest.raises(EvalError, match=r"\(known: apple, banana, cherry, fig, pear, plum\)"):
        plan_of(config, task_id="kiwi")


def test_suites_without_tasks_have_nothing_to_run_and_the_error_names_them(tmp_path, agent_on_path):
    config = config_of(tmp_path, one={"runners": {"a": COMMAND}}, two={"runners": {"a": COMMAND}})

    with pytest.raises(EvalError, match="one, two have no tasks to run"):
        plan_of(config)
    with pytest.raises(EvalError, match="^one has no tasks to run"):
        plan_of(config, "one")


def test_a_task_that_is_named_in_suites_without_tasks_is_an_error_that_says_so(tmp_path, agent_on_path):
    config = config_of(tmp_path, s={"runners": {"a": COMMAND}})

    with pytest.raises(EvalError, match=r"s has no task 'a' \(known: none\)"):
        plan_of(config, task_id="a")


def test_every_task_has_to_have_a_prompt_and_the_ones_that_have_none_are_named_with_their_suite(tmp_path, agent_on_path):
    config = config_of(
        tmp_path,
        one={"runners": {"a": COMMAND}, "tasks": [*tasks("a"), {"id": "b"}]},
        two={"runners": {"a": COMMAND}, "tasks": [{"id": "c"}]},
    )

    with pytest.raises(EvalError, match="the task one:b, two:c has no `prompt`"):
        plan_of(config)


def test_a_task_that_is_named_has_to_have_a_prompt_but_the_others_need_not(tmp_path, agent_on_path):
    config = config_of(tmp_path, s={"runners": {"a": COMMAND}, "tasks": [*tasks("a"), {"id": "b"}]})

    assert [run.task.id for run in plan_of(config, task_id="a").runs] == ["a"]
    with pytest.raises(EvalError, match="task s:b has no `prompt`"):
        plan_of(config, task_id="b")


def test_a_command_that_is_not_there_is_an_error_that_names_it_and_its_runner(tmp_path, monkeypatch):
    monkeypatch.setattr(live.shutil, "which", lambda name: None)
    config = config_of(tmp_path, s={"runners": {"a": COMMAND}, "tasks": tasks("x")})

    with pytest.raises(EvalError, match="the command 'agent' of the runner 'a' was not found: is it installed, and on the PATH"):
        plan_of(config)


def test_the_preset_needs_claude_on_the_path(tmp_path, monkeypatch):
    monkeypatch.setattr(live.shutil, "which", lambda name: None)
    config = config_of(tmp_path, s={"runners": {"c": {"preset": "claude"}}, "tasks": tasks("x")})

    with pytest.raises(EvalError, match="the command 'claude' of the runner 'c' was not found"):
        plan_of(config)


def test_the_preset_needs_codex_on_the_path(tmp_path, monkeypatch):
    monkeypatch.setattr(live.shutil, "which", lambda name: None)
    config = config_of(tmp_path, s={"runners": {"g": {"preset": "codex"}}, "tasks": tasks("x")})

    with pytest.raises(EvalError, match="the command 'codex' of the runner 'g' was not found"):
        plan_of(config)


def test_a_command_that_wants_a_model_that_nothing_gives_is_an_error_that_says_what_to_do(tmp_path, agent_on_path):
    runner = {"command": ["agent", "--model", "{model}", "{mcp_config}"]}
    config = config_of(tmp_path, s={"runners": {"a": runner}, "tasks": tasks("x")})

    with pytest.raises(EvalError, match=r"the runner 'a' has \{model\} in its command, and no model is set for a/orders: give the runner a `model:`, or choose models with --model"):
        plan_of(config)


def test_a_command_that_wants_a_model_is_fine_when_the_runner_or_the_matrix_gives_one(tmp_path, agent_on_path):
    runner = {"command": ["agent", "--model", "{model}", "{mcp_config}"]}
    own = config_of(tmp_path, s={"runners": {"a": {**runner, "model": "m"}}, "tasks": tasks("x")})
    chosen = config_of(tmp_path, s={"runners": {"a": runner}, "tasks": tasks("x")})

    assert plan_of(own).runs[0].cell.model == "m"
    assert plan_of(chosen, models=["n"]).runs[0].cell.model == "n"


def test_the_target_of_every_cell_is_made_ready_once_whatever_suite_it_is_of(tmp_path, agent_on_path):
    config = config_of(
        tmp_path,
        "orders",
        "billing",
        one={"runners": {"a": COMMAND}, "matrix": {"target": ["orders", "billing"]}, "tasks": tasks("x")},
        two={"runners": {"a": COMMAND}, "target": "billing", "tasks": tasks("x")},
    )

    plan = plan_of(config)

    assert list(plan.targets) == ["orders", "billing"]
    assert plan.targets["billing"].entry == "billing"


def test_a_target_that_cannot_be_had_stops_the_plan_before_anything_is_run(tmp_path, agent_on_path, monkeypatch):
    monkeypatch.setattr(live, "server_part_problem", lambda: "install the gateway extra")
    config = config_of(tmp_path, s={"runners": {"a": COMMAND}, "target": "gateway", "tasks": tasks("x")})

    with pytest.raises(EvalError, match="the target is the gateway, and install the gateway extra"):
        plan_of(config)


def test_what_is_about_to_happen_is_said_in_one_line_with_a_part_for_each_suite(tmp_path, agent_on_path):
    config = config_of(
        tmp_path,
        one={"runners": {"a": COMMAND, "b": COMMAND}, "matrix": {"runner": ["a", "b"]}, "tasks": tasks("x", "y")},
        two={"runners": {"c": COMMAND}, "tasks": tasks("x")},
    )

    assert plan_of(config).describe() == "5 runs: one: 2 cells (a/orders, b/orders) x 2 tasks; two: 1 cell (c/orders) x 1 task"


def test_the_repeats_are_said_in_the_description_when_there_are_any_and_every_run_counts(tmp_path, agent_on_path):
    config = config_of(
        tmp_path,
        one={"runners": {"a": COMMAND, "b": COMMAND}, "matrix": {"runner": ["a", "b"]}, "repeat": 3, "tasks": tasks("x", "y")},
        two={"runners": {"c": COMMAND}, "tasks": tasks("x")},
    )

    assert plan_of(config).describe() == "13 runs: one: 2 cells (a/orders, b/orders) x 2 tasks x 3 repeats; two: 1 cell (c/orders) x 1 task"


@pytest.mark.parametrize(
    ("repeats", "said"),
    [((1, 5), " x 1 to 5 repeats"), ((2, 5), " x 2 to 5 repeats"), ((3, 3), " x 3 repeats"), ((1, 1), "")],
)
def test_tasks_that_are_repeated_unlike_are_said_to_have_the_fewest_to_the_most_repeats(tmp_path, agent_on_path, repeats, said):
    tasks_of_s = [task_with("x", repeat=repeats[0]), task_with("y", repeat=repeats[1])]
    config = config_of(tmp_path, s={"runners": {"a": COMMAND}, "tasks": tasks_of_s})

    assert plan_of(config).describe() == f"{sum(repeats)} runs: s: 1 cell (a/orders) x 2 tasks{said}"


def test_a_task_that_does_not_repeat_itself_next_to_ones_that_do_it_for_the_suite_is_said_the_same_way(tmp_path, agent_on_path):
    config = config_of(
        tmp_path,
        s={"runners": {"a": COMMAND, "b": COMMAND}, "matrix": {"runner": ["a", "b"]}, "repeat": 3, "tasks": [task_with("x"), task_with("y", repeat=1)]},
    )

    assert plan_of(config).describe() == "8 runs: s: 2 cells (a/orders, b/orders) x 2 tasks x 1 to 3 repeats"


def test_a_task_that_is_repeated_once_is_not_said_to_repeat(tmp_path, agent_on_path):
    config = config_of(tmp_path, s={"runners": {"a": COMMAND}, "repeat": 1, "tasks": tasks("x")})

    assert "repeat" not in plan_of(config).describe()


def test_the_cost_that_is_said_before_the_runs_counts_the_repeats(tmp_path, agent_on_path):
    config = config_of(tmp_path, s={"runners": {"c": {"preset": "claude", "max_budget_usd": 0.5}}, "repeat": 4, "tasks": tasks("x", "y")})

    assert plan_of(config).describe().endswith("; the runs of claude cost at most $4.00")  # 8 runs of 0.5


def test_the_cost_that_is_said_before_the_runs_counts_the_runs_of_each_task(tmp_path, agent_on_path):
    runner = {"c": {"preset": "claude", "max_budget_usd": 0.5}}
    config = config_of(tmp_path, s={"runners": runner, "tasks": [task_with("x", repeat=1), task_with("y", repeat=3)]})

    assert plan_of(config).describe().endswith("; the runs of claude cost at most $2.00")  # 4 runs of 0.5


def test_one_run_is_one_run_and_the_description_is_not_plural(tmp_path, agent_on_path):
    config = config_of(tmp_path, s={"runners": {"a": COMMAND}, "tasks": tasks("x")})

    assert plan_of(config).describe() == "1 run: s: 1 cell (a/orders) x 1 task"


def test_the_runs_of_codex_have_no_cost_limit_to_say_and_only_those_of_claude_are_counted(tmp_path, agent_on_path):
    runners = {"g": {"preset": "codex"}, "c": {"preset": "claude", "max_budget_usd": 0.5}}
    only_codex = config_of(tmp_path, s={"runners": {"g": runners["g"]}, "tasks": tasks("x")})
    both = config_of(tmp_path, s={"runners": runners, "matrix": {"runner": ["g", "c"]}, "tasks": tasks("x")})

    assert "cost" not in plan_of(only_codex).describe()
    assert plan_of(both).describe().endswith("; the runs of claude cost at most $0.50")


def test_the_most_that_the_runs_of_claude_can_cost_is_said_before_they_are_run(tmp_path, agent_on_path):
    runners = {"c": {"preset": "claude", "max_budget_usd": 0.5}, "a": COMMAND, "d": {"preset": "claude", "max_budget_usd": 2}}
    config = config_of(tmp_path, s={"runners": runners, "matrix": {"runner": ["c", "a", "d"]}, "tasks": tasks("x", "y")})

    assert plan_of(config).describe().endswith("; the runs of claude cost at most $5.00")  # (0.5 + 2) for each of 2 tasks; the command has no limit


# --- the configuration for the agent -------------------------------------------------------------------------------------------------


def test_the_agent_is_told_to_start_the_proxy_of_the_target_with_the_python_that_runs_mcph(tmp_path):
    config = config_of(tmp_path, "orders")
    target = target_of("orders", config)
    file = tmp_path / "mcp.json"
    trace = tmp_path / "t.jsonl"

    live._write_mcp_config(file, target, config, trace)

    assert json.loads(file.read_text()) == {
        "mcpServers": {
            "orders": {
                "command": sys.executable,
                "args": ["-m", "mcph", "-c", str(config.path), "proxy", "--target", "orders", "--trace-out", str(trace)],
            }
        }
    }


def test_the_entry_for_the_gateway_is_called_gateway_and_starts_the_gateway(tmp_path):
    config = config_of(tmp_path, "orders", "billing")
    file = tmp_path / "mcp.json"

    live._write_mcp_config(file, target_of("gateway", config), config, tmp_path / "t.jsonl")

    (entry,) = json.loads(file.read_text())["mcpServers"].items()
    assert entry[0] == "gateway" and entry[1]["args"][-4:-1] == ["proxy", "--gateway", "--trace-out"]


def test_a_config_that_is_not_from_a_file_is_not_named_to_the_proxy(tmp_path):
    config = Config.model_validate({"servers": [{"name": "orders", "transport": "stdio", "command": "x"}]})
    file = tmp_path / "mcp.json"

    live._write_mcp_config(file, target_of("orders", config), config, tmp_path / "t.jsonl")

    args = json.loads(file.read_text())["mcpServers"]["orders"]["args"]
    assert "-c" not in args and args[:3] == ["-m", "mcph", "proxy"]


# --- the trace --------------------------------------------------------------------------------------------------------------------------


def lines(*events: dict) -> str:
    return "".join(json.dumps(event) + "\n" for event in events)


def test_a_trace_that_ends_with_session_end_has_ended(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_text(lines({"type": "session_start"}, {"type": "message"}, {"type": "session_end"}))

    assert live._ended(path) is True


@pytest.mark.parametrize(
    "text",
    ["", "\n\n", lines({"type": "session_start"}), lines({"type": "session_end"}, {"type": "message"}), "not json\n", "[1]\n", '"session_end"\n'],
)
def test_a_trace_that_does_not_end_with_session_end_has_not_ended(tmp_path, text):
    path = tmp_path / "t.jsonl"
    path.write_text(text)

    assert live._ended(path) is False


def test_a_trace_that_is_not_there_has_not_ended(tmp_path):
    assert live._ended(tmp_path / "missing.jsonl") is False


def test_the_end_of_a_long_trace_is_found_without_reading_all_of_it(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_text(lines({"type": "session_start"}, *[{"type": "message", "payload": "x" * 500}] * 100, {"type": "session_end"}))

    assert live._ended(path) is True


def test_the_wait_for_a_trace_ends_when_it_has_ended_and_not_later(tmp_path, monkeypatch):
    import asyncio
    import time

    monkeypatch.setattr(live, "TRACE_PATIENCE", 30.0)
    path = tmp_path / "t.jsonl"
    path.write_text(lines({"type": "session_start"}, {"type": "session_end"}))
    started = time.monotonic()

    asyncio.run(live._wait_for_trace(path))

    assert time.monotonic() - started < 5


def test_the_wait_for_a_trace_gives_up_after_the_patience_it_has(tmp_path, monkeypatch):
    import asyncio
    import time

    monkeypatch.setattr(live, "TRACE_PATIENCE", 0.3)
    started = time.monotonic()

    asyncio.run(live._wait_for_trace(tmp_path / "never.jsonl"))

    assert 0.25 < time.monotonic() - started < 5


def test_when_the_agent_never_connected_an_empty_trace_says_which_server_there_was(tmp_path):
    path = tmp_path / "t.jsonl"
    target = target_of("orders", config_of(tmp_path, "orders"))

    live._ensure_trace(path, target)

    events = read_trace(path)
    assert is_complete(events) and check_trace(events) == []
    analysis = analyze(events)
    assert (analysis.messages, analysis.calls) == (0, ())
    assert [s.name for s in analysis.servers] == ["orders"] and not analysis.gateway


def test_the_empty_trace_of_a_gateway_names_all_its_servers(tmp_path):
    path = tmp_path / "t.jsonl"
    target = target_of("gateway", config_of(tmp_path, "orders", "billing"))

    live._ensure_trace(path, target)

    analysis = analyze(read_trace(path))
    assert analysis.gateway and analysis.namespace_tools is True
    assert [s.name for s in analysis.servers] == ["orders", "billing"]


@pytest.mark.parametrize("text", ["", "not json\n", lines({"type": "message", "seq": 1})])
def test_a_file_that_is_not_a_trace_is_replaced_by_the_empty_one(tmp_path, text):
    path = tmp_path / "t.jsonl"
    path.write_text(text)

    live._ensure_trace(path, target_of("orders", config_of(tmp_path, "orders")))

    assert is_complete(read_trace(path))


def test_a_file_that_is_readable_but_does_not_begin_with_session_start_is_replaced_by_the_empty_trace(tmp_path):
    path = tmp_path / "t.jsonl"
    target = target_of("orders", config_of(tmp_path, "orders"))
    live._ensure_trace(path, target)
    path.write_text(path.read_text().splitlines()[-1] + "\n")  # only the session_end is left
    assert [type(event).__name__ for event in read_trace(path)] == ["SessionEnd"]

    live._ensure_trace(path, target)

    assert [type(event).__name__ for event in read_trace(path)] == ["SessionStart", "SessionEnd"]


def test_a_trace_that_the_proxy_wrote_is_left_as_it_is(tmp_path):
    path = tmp_path / "t.jsonl"
    live._ensure_trace(path, target_of("orders", config_of(tmp_path, "orders")))
    before = path.read_bytes()

    live._ensure_trace(path, target_of("orders", config_of(tmp_path, "orders")))

    assert path.read_bytes() == before


def test_a_trace_that_was_cut_short_is_left_as_it_is_too(tmp_path):
    path = tmp_path / "t.jsonl"
    session = {"type": "session_start", "schema_version": 1, "session_id": "s", "seq": 0, "ts": "2026-12-01T10:00:00.000Z",
               "elapsed_ms": 0.0, "proxy_mode": "passthrough", "mcph_version": "0", "upstream": {"transport": "stdio"}, "redaction": True}
    path.write_text(lines(session))

    live._ensure_trace(path, target_of("orders", config_of(tmp_path, "orders")))

    assert path.read_text() == lines(session)


# --- how the path of a trace is shown ---------------------------------------------------------------------------------------------------


def test_a_path_below_the_current_directory_is_shown_relative_to_it(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    assert live._shown(tmp_path / ".mcph" / "traces" / "x.jsonl") == str(Path(".mcph/traces/x.jsonl"))


def test_a_path_elsewhere_is_shown_whole(tmp_path, monkeypatch):
    (tmp_path / "here").mkdir()
    monkeypatch.chdir(tmp_path / "here")

    assert live._shown(tmp_path / "there" / "x.jsonl") == str(tmp_path / "there" / "x.jsonl")


# --- the settings of a run ---------------------------------------------------------------------------------------------------------------


def test_the_settings_of_the_task_apply_to_a_run_as_they_do_to_a_trace():
    suite = Suite.model_validate({"checks": {"agent_finished": False}, "tasks": [{"id": "a", "prompt": "x", "checks": {"agent_finished": True}}]})

    assert suite.settings_for(suite.tasks[0]).agent_finished is True
    assert suite.checks.agent_finished is False


def test_the_result_of_a_run_knows_which_of_the_runs_of_its_task_it_is(tmp_path, monkeypatch):
    Stub(monkeypatch)
    config = config_of(tmp_path, s={"runners": {"a": COMMAND}, "repeat": 3, "pass_rate": 0.7, "tasks": tasks("t")})
    monkeypatch.setattr(live.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(live, "TRACE_PATIENCE", 0.2)
    plan = plan_of(config)

    made = asyncio.run(live._run_task(config, plan.runs[1], plan.targets["orders"], tmp_path / "traces" / "t.jsonl"))

    assert live._checked(made, plan.no_judge, {}).repetition == live.Repetition(2, 3, 0.7)


def test_a_plan_has_the_tasks_as_they_were_in_the_suite(tmp_path, agent_on_path):
    config = config_of(tmp_path, s={"runners": {"a": COMMAND}, "tasks": [{"id": "a", "prompt": "x", "max_tool_calls": 3}]})

    (run,) = plan_of(config).runs

    assert run.task == Task(id="a", prompt="x", max_tool_calls=3)


# --- the rubrics of the tasks -----------------------------------------------------------------------------------------------------------


RUBRIC = {"criteria": [{"id": "grounded", "question": "Is every statement stated by a tool result?"}]}


def test_a_task_that_names_a_rubric_is_refused_before_anything_else_is_looked_at(tmp_path):
    # no `agent` on the path: the refusal comes before the runners are looked at
    config = config_of(
        tmp_path,
        one={"runners": {"a": COMMAND}, "rubrics": {"r": RUBRIC}, "tasks": [task_with("a", rubrics=["r"]), task_with("b")]},
        two={"runners": {"a": COMMAND}, "rubrics": {"q": RUBRIC}, "tasks": [task_with("c", rubrics=["q"])]},
    )

    with pytest.raises(EvalError) as caught:
        plan_of(config)

    assert str(caught.value) == (
        "rubrics need a judge to answer them, and none is chosen: one:a (r), two:c (q). Add one under `eval:` in mcph.yaml, "
        "for example `judges: {sonnet: {preset: claude, model: sonnet}}` and `judge: sonnet`. "
        "Or run with --no-judge to leave the rubrics off."
    )


def test_only_the_tasks_that_are_run_need_a_judge(tmp_path, agent_on_path):
    config = config_of(tmp_path, s={"runners": {"a": COMMAND}, "rubrics": {"r": RUBRIC}, "tasks": [task_with("a", rubrics=["r"]), task_with("b")]})

    assert [run.task.id for run in plan_of(config, task_id="b").runs] == ["b"]
    with pytest.raises(EvalError, match=r"none is chosen: s:a \(r\)"):
        plan_of(config, task_id="a")


def test_with_no_judge_the_plan_is_made_and_says_so(tmp_path, agent_on_path):
    config = config_of(tmp_path, s={"runners": {"a": COMMAND}, "rubrics": {"r": RUBRIC}, "tasks": [task_with("a", rubrics=["r"])]})

    plan = plan_of(config, no_judge=True)

    assert plan.no_judge is True and [run.task.rubrics for run in plan.runs] == [["r"]]
    assert plan_of(config_of(tmp_path, s={"runners": {"a": COMMAND}, "tasks": tasks("x")})).no_judge is False


def test_the_rubrics_of_a_run_are_listed_as_off_when_there_is_no_judge(tmp_path, monkeypatch):
    Stub(monkeypatch)
    config = config_of(tmp_path, s={"runners": {"a": COMMAND}, "rubrics": {"r": RUBRIC}, "tasks": [task_with("t", rubrics=["r"])]})
    monkeypatch.setattr(live.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(live, "TRACE_PATIENCE", 0.2)
    plan = plan_of(config, no_judge=True)

    (result,) = live.run_plan(config, plan)

    last = result.checks[-1]
    assert (last.id, last.verdict, last.reason) == ("rubric.r", Verdict.OFF, "not judged: --no-judge")


def extended(tmp_path, *sources: str, **suites: dict) -> Config:
    """``config_of`` for a config that extends these packs too (a relative one is taken from the directory of mcph.yaml)."""
    config = config_of(tmp_path, **suites)
    data = yaml.safe_load(config.path.read_text())
    data["extends"] = list(sources)
    config.path.write_text(yaml.safe_dump(data))
    return load_config(config.path)


def hygiene_suite(**fields) -> dict:
    """A suite with one task that names a rubric of the file and one of the pack ``acme``, and one that names none."""
    return {
        "runners": {"a": COMMAND},
        "rubrics": {"r": RUBRIC},
        "tasks": [task_with("scored", rubrics=["r", "acme.session_hygiene"]), task_with("plain")],
        **fields,
    }


def test_the_rubrics_of_a_pack_that_a_task_names_are_found_when_the_plan_is_made(tmp_path, agent_on_path):
    write_pack(tmp_path / "packs" / "acme", version="1.2.0", rubrics={"hygiene.yaml": HYGIENE, "tone.yaml": TONE})
    config = extended(tmp_path, "./packs/acme", s=hygiene_suite())

    plan = plan_of(config, no_judge=True)

    scored, plain = plan.runs
    assert list(scored.rubrics) == ["r", "acme.session_hygiene"]  # what the task names, and no more
    assert scored.rubrics["r"].origin.pack is None and scored.rubrics["r"].origin.hash == rubric_hash(scored.rubrics["r"].rubric)
    hygiene = scored.rubrics["acme.session_hygiene"]
    assert (hygiene.origin.pack, hygiene.origin.pack_version) == ("acme", "1.2.0")
    assert hygiene.rubric.threshold == 0.7 and hygiene.origin.hash == rubric_hash(hygiene.rubric)
    assert plain.rubrics == {}


def test_every_run_of_a_task_has_the_rubrics_of_the_task(tmp_path, agent_on_path):
    write_pack(tmp_path / "packs" / "acme", rubrics={"hygiene.yaml": HYGIENE})
    config = extended(tmp_path, "./packs/acme", s=hygiene_suite())

    runs = [run for run in plan_of(config, no_judge=True, repeat=3, task_id="scored").runs]

    assert len(runs) == 3
    assert all(list(run.rubrics) == ["r", "acme.session_hygiene"] for run in runs)
    assert runs[0].rubrics == runs[1].rubrics == runs[2].rubrics


def test_each_suite_finds_the_rubrics_in_the_packs_of_the_config_and_its_own_file(tmp_path, agent_on_path):
    write_pack(tmp_path / "packs" / "acme", rubrics={"hygiene.yaml": HYGIENE})
    write_pack(tmp_path / "packs" / "other", name="other", rubrics={"tone.yaml": TONE.replace("acme.tone", "other.tone")})
    config = extended(
        tmp_path,
        "./packs/acme",
        "./packs/other",
        one={"runners": {"a": COMMAND}, "tasks": [task_with("a", rubrics=["acme.session_hygiene"])]},
        two={"runners": {"a": COMMAND}, "rubrics": {"r": RUBRIC}, "tasks": [task_with("b", rubrics=["other.tone", "r"])]},
    )

    one, two = plan_of(config, no_judge=True).runs

    assert [list(run.rubrics) for run in (one, two)] == [["acme.session_hygiene"], ["other.tone", "r"]]
    assert two.rubrics["other.tone"].origin.pack == "other" and two.rubrics["r"].origin.pack is None


def test_a_rubric_of_a_pack_that_no_pack_provides_is_an_error_that_comes_before_the_runners_are_looked_at(tmp_path):
    # no `agent` on the path: the plan stops at the rubric, before it asks for the program of the runner
    write_pack(tmp_path / "packs" / "acme", rubrics={"tone.yaml": TONE})
    config = extended(tmp_path, "./packs/acme", s=hygiene_suite())

    with pytest.raises(EvalError) as caught:
        plan_of(config, no_judge=True)

    assert str(caught.value) == (
        "the task 'scored' is scored by the rubric 'acme.session_hygiene', which no pack under `extends` provides "
        "(the rubrics of the packs are: acme.tone). To use the rubric of another pack, add the pack to `extends` in mcph.yaml."
    )


def test_the_rubric_that_is_not_found_is_told_before_the_need_for_a_judge(tmp_path):
    config = extended(tmp_path, s=hygiene_suite())  # no pack, and no --no-judge either

    with pytest.raises(EvalError, match=r"which no pack under `extends` provides \(no pack has a rubric\)"):
        plan_of(config)


def test_a_rubric_of_a_pack_that_is_found_still_needs_a_judge(tmp_path):
    write_pack(tmp_path / "packs" / "acme", rubrics={"hygiene.yaml": HYGIENE})
    config = extended(tmp_path, "./packs/acme", s=hygiene_suite())

    with pytest.raises(EvalError, match=r"none is chosen: s:scored \(r, acme.session_hygiene\)\. Add one under"):
        plan_of(config)


def test_the_packs_are_read_only_for_a_task_that_is_run(tmp_path, agent_on_path):
    config = extended(tmp_path, "./packs/that-is-not-there", s=hygiene_suite())  # reading it would be an error

    assert [run.task.id for run in plan_of(config, task_id="plain").runs] == ["plain"]
    with pytest.raises(EvalError, match="pack directory not found"):
        plan_of(config, task_id="scored", no_judge=True)


def test_a_config_whose_packs_no_task_names_a_rubric_of_is_planned_as_before(tmp_path, agent_on_path):
    config = extended(tmp_path, "./packs/that-is-not-there", s={"runners": {"a": COMMAND}, "tasks": tasks("x")})

    (run,) = plan_of(config).runs

    assert run.rubrics == {}


def test_the_rubrics_of_a_pack_are_listed_as_off_with_the_pack_they_are_of_when_there_is_no_judge(tmp_path, monkeypatch):
    Stub(monkeypatch)
    write_pack(tmp_path / "packs" / "acme", version="1.2.0", rubrics={"hygiene.yaml": HYGIENE})
    config = extended(tmp_path, "./packs/acme", s=hygiene_suite())
    monkeypatch.setattr(live.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(live, "TRACE_PATIENCE", 0.2)
    plan = plan_of(config, no_judge=True, task_id="scored")

    (result,) = live.run_plan(config, plan)

    of_the_file, of_a_pack = result.checks[-2:]
    assert [(c.id, c.verdict) for c in (of_the_file, of_a_pack)] == [("rubric.r", Verdict.OFF), ("rubric.acme.session_hygiene", Verdict.OFF)]
    assert of_the_file.rubric.pack is None and of_the_file.rubric.hash == rubric_hash(plan.runs[0].rubrics["r"].rubric)
    assert (of_a_pack.rubric.pack, of_a_pack.rubric.pack_version) == ("acme", "1.2.0")


# --- one run, with the agent stubbed ----------------------------------------------------------------------------------------------------


class Stub:
    """Stands in for the command of the agent: what it is called with is kept, and it answers."""

    def __init__(self, monkeypatch, *, answer: str | None = "an answer", during=None):
        self.calls: list[dict] = []
        self.answer, self.during = answer, during
        monkeypatch.setattr(live, "run_command", self)

    async def __call__(self, argv, *, cwd, env, timeout, output, stdin_text=None):
        self.calls.append(
            {
                "argv": list(argv),
                "cwd": Path(cwd),
                "listing": sorted(path.name for path in Path(cwd).iterdir()),
                "timeout": timeout,
                "output": output,
                "stdin_text": stdin_text,
            }
        )
        if self.during is not None:
            self.during()
        return Finished(exit_code=0, timed_out=False, duration_ms=5.0, answer=self.answer, problem=None, stderr_tail="", agent={})


def one_run(tmp_path, monkeypatch, runner: dict, task: dict | None = None, patience: float | None = 0.2, **suite_fields):
    """The run of one task with a runner, up to what the stub does: the plan, then ``_run_task``, then the checks.

    The stub makes no trace, so the wait for the proxy would take all of its patience: ``patience`` is
    shorter here, except where a test is about the wait (``None`` keeps the value of the module).
    """
    monkeypatch.setattr(live.shutil, "which", lambda name: f"/usr/bin/{name}")
    if patience is not None:
        monkeypatch.setattr(live, "TRACE_PATIENCE", patience)
    config = config_of(tmp_path, s={"runners": {"a": runner}, "tasks": [task or {"id": "t", "prompt": "Where is it?"}], **suite_fields})
    plan = plan_of(config)
    trace = tmp_path / "traces" / "t.jsonl"
    return lambda: live._checked(asyncio.run(live._run_task(config, plan.runs[0], plan.targets["orders"], trace)), plan.no_judge, {})


def test_the_command_is_filled_in_and_run_in_an_empty_directory_that_has_only_the_configuration(tmp_path, monkeypatch):
    stub = Stub(monkeypatch)
    command = ["agent", "{mcp_config}", "{workdir}", "{task}", "{server}", "{prompt}", "{model}"]
    run = one_run(tmp_path, monkeypatch, {"command": command, "model": "small", "timeout": 7}, task={"id": "t", "prompt": "Where is it?"})

    run()

    (call,) = stub.calls
    cwd = call["cwd"]
    assert call["argv"] == ["agent", str(cwd / "mcp.json"), str(cwd), "t", "orders", "Where is it?", "small"]
    assert call["listing"] == ["mcp.json"] and call["timeout"] == 7.0
    assert not cwd.exists()  # removed after


def test_a_command_gets_no_input_and_its_output_is_the_answer(tmp_path, monkeypatch):
    stub = Stub(monkeypatch)

    one_run(tmp_path, monkeypatch, {"command": ["agent", "{mcp_config}"]})()

    assert stub.calls[0]["stdin_text"] is None and type(stub.calls[0]["output"]) is TextOutput


def test_claude_is_given_the_prompt_on_its_input_and_its_output_is_read_as_what_claude_writes(tmp_path, monkeypatch):
    stub = Stub(monkeypatch)

    one_run(tmp_path, monkeypatch, {"preset": "claude"})()

    call = stub.calls[0]
    assert call["stdin_text"] == "Where is it?" and type(call["output"]) is ClaudeOutput
    assert call["output"].server == "orders"
    assert "Where is it?" not in call["argv"]


def test_codex_is_given_the_prompt_on_its_input_and_the_server_under_test_in_the_overrides_and_its_output_is_read_as_what_codex_writes(
    tmp_path, monkeypatch
):
    stub = Stub(monkeypatch)

    one_run(tmp_path, monkeypatch, {"preset": "codex", "model": "gpt-x"})()

    call = stub.calls[0]
    argv = call["argv"]
    assert call["stdin_text"] == "Where is it?" and type(call["output"]) is CodexOutput
    assert call["output"].server == "orders"
    assert "Where is it?" not in argv and argv[-3:] == ["--model", "gpt-x", "-"]
    overrides = dict(word.partition("=")[::2] for number, word in enumerate(argv) if number and argv[number - 1] == "-c")
    assert json.loads(overrides["mcp_servers.orders.command"]) == sys.executable
    arguments = json.loads(overrides["mcp_servers.orders.args"])
    assert arguments[:3] == ["-m", "mcph", "-c"] and arguments[3].endswith("mcph.yaml")
    assert arguments[4:7] == ["proxy", "--target", "orders"]
    assert arguments[-2] == "--trace-out" and arguments[-1].endswith("t.jsonl")
    assert not any("{" in word for word in argv)  # every placeholder was filled


def test_codex_gets_the_configuration_file_too_though_it_has_no_flag_for_it(tmp_path, monkeypatch):
    stub = Stub(monkeypatch)

    one_run(tmp_path, monkeypatch, {"preset": "codex"})()

    assert stub.calls[0]["listing"] == ["mcp.json"]


def test_a_command_of_a_user_that_has_the_name_of_a_preset_placeholder_keeps_it(tmp_path, monkeypatch):
    stub = Stub(monkeypatch)

    one_run(tmp_path, monkeypatch, {"command": ["agent", "{mcp_config}", "{mcp_command}"]})()

    assert stub.calls[0]["argv"][-1] == "{mcp_command}"


def test_the_result_says_which_suite_which_cell_and_what_the_agent_answered(tmp_path, monkeypatch):
    Stub(monkeypatch, answer="It is in transit.")

    result = one_run(tmp_path, monkeypatch, {"command": ["agent", "{mcp_config}"]}, task={"id": "t", "prompt": "x", "answer": {"contains": "transit"}})()

    assert (result.suite, result.task, result.cell.id) == ("s", "t", "a/orders")
    assert result.run.answer == "It is in transit." and result.run.command == ("agent", "{mcp_config}")
    assert {check.id: check.verdict.value for check in result.checks}["answer"] == "pass"


def test_the_checks_of_the_task_apply_to_a_run_and_not_only_those_of_the_suite(tmp_path, monkeypatch):
    Stub(monkeypatch)
    task = {"id": "t", "prompt": "x", "checks": {"agent_finished": False}}

    result = one_run(tmp_path, monkeypatch, {"command": ["agent", "{mcp_config}"]}, task=task)()

    assert {check.id: check.verdict.value for check in result.checks}["agent_finished"] == "off"


def test_the_trace_that_the_proxy_ends_after_the_agent_is_gone_is_waited_for(tmp_path, monkeypatch):
    trace = tmp_path / "traces" / "t.jsonl"

    def the_proxy_ends_its_trace_later():
        def write():
            time.sleep(0.4)
            with TraceWriter(trace, proxy_mode="reserialized", upstream=Upstream(transport="stdio", name="orders"), session_id="20261201T100000Z-aaaaaa"):
                pass

        threading.Thread(target=write).start()

    Stub(monkeypatch, during=the_proxy_ends_its_trace_later)

    result = one_run(tmp_path, monkeypatch, {"command": ["agent", "{mcp_config}"]}, patience=None)()

    assert result.session_id == "20261201T100000Z-aaaaaa"  # the trace of the proxy, not the empty one that is made when there is none


# --- the judges of a plan ----------------------------------------------------------------------------------------------------------------

JUDGES = {"sonnet": {"preset": "claude", "model": "sonnet"}, "gpt": {"preset": "codex"}, "mine": {"command": ["my-judge"]}}


def scored_suite(*rubric_counts: int, **fields) -> dict:
    """A suite whose tasks name that many rubrics each (and a task that names none, last)."""
    names = {f"r{number}": RUBRIC for number in range(max(rubric_counts, default=0))}
    task_list = [task_with(f"t{index}", rubrics=list(names)[:count]) for index, count in enumerate(rubric_counts)]
    return {"runners": {"a": COMMAND}, "rubrics": names, "tasks": task_list, **fields}


def test_a_suite_whose_tasks_name_rubrics_has_the_default_judge_in_the_plan(tmp_path, agent_on_path):
    config = config_of(tmp_path, judges=JUDGES, judge="sonnet", s=scored_suite(1))

    plan = plan_of(config)

    assert plan.judges == {"s": Chosen("sonnet", Judge(preset="claude", model="sonnet"))}
    assert plan.use_cache is True


def test_a_suite_that_names_its_own_judge_is_judged_by_it(tmp_path, agent_on_path):
    config = config_of(tmp_path, judges=JUDGES, judge="sonnet", one=scored_suite(1, judge="gpt"), two=scored_suite(1))

    plan = plan_of(config)

    assert {suite: chosen.name for suite, chosen in plan.judges.items()} == {"one": "gpt", "two": "sonnet"}


def test_the_judge_of_the_command_line_replaces_the_one_of_every_suite(tmp_path, agent_on_path):
    config = config_of(tmp_path, judges=JUDGES, judge="sonnet", one=scored_suite(1, judge="gpt"), two=scored_suite(1))

    plan = plan_of(config, judge="mine")

    assert {suite: chosen.name for suite, chosen in plan.judges.items()} == {"one": "mine", "two": "mine"}


def test_a_suite_that_has_no_rubrics_to_judge_has_no_judge_in_the_plan(tmp_path, agent_on_path):
    config = config_of(tmp_path, judges=JUDGES, judge="sonnet", one=scored_suite(1), two=scored_suite(0))

    assert list(plan_of(config).judges) == ["one"]


def test_the_cache_is_not_to_be_used_when_the_plan_says_so(tmp_path, agent_on_path):
    config = config_of(tmp_path, judges=JUDGES, judge="sonnet", s=scored_suite(1))

    assert plan_of(config, use_cache=False).use_cache is False


def test_a_judge_that_the_command_line_names_has_to_be_one_of_the_judges_even_when_no_task_needs_one(tmp_path, agent_on_path):
    config = config_of(tmp_path, judges=JUDGES, s=scored_suite(0))

    with pytest.raises(EvalError, match=r"no judge named 'gemini' \(known: gpt, mine, sonnet\)"):  # the file is written with sorted keys
        plan_of(config, judge="gemini")


def test_a_judge_that_the_command_line_names_when_there_are_none_says_where_to_add_them(tmp_path, agent_on_path):
    config = config_of(tmp_path, s=scored_suite(1))

    with pytest.raises(EvalError, match=r"no judge named 'sonnet' \(there are none: add them under `agents:` or `eval: judges:` in mcph\.yaml\)"):
        plan_of(config, judge="sonnet")


def test_tasks_that_name_rubrics_in_a_suite_without_a_judge_are_refused_with_the_judges_there_are(tmp_path, agent_on_path):
    config = config_of(tmp_path, judges=JUDGES, one=scored_suite(1), two=scored_suite(1, judge="gpt"), three=scored_suite(2))

    with pytest.raises(EvalError) as caught:
        plan_of(config)

    assert str(caught.value) == (
        "rubrics need a judge to answer them, and none is chosen: one:t0 (r0), three:t0 (r0, r1). "
        "Name one with --judge, or set the default in `eval: judge:` of mcph.yaml (the judges are: gpt, mine, sonnet). "
        "Or run with --no-judge to leave the rubrics off."
    )


def test_no_judge_needs_no_judge_and_the_plan_has_none(tmp_path, agent_on_path):
    config = config_of(tmp_path, judges=JUDGES, judge="sonnet", s=scored_suite(1))

    assert plan_of(config, no_judge=True).judges == {}
    assert plan_of(config_of(tmp_path, s=scored_suite(1)), no_judge=True).judges == {}


# --- replay runner in live eval ---------------------------------------------------------------------------------------


def test_a_suite_with_replay_runner_needs_no_target_servers(tmp_path):
    config = config_of(
        tmp_path,
        "orders",
        s={"runners": {"replay": {"preset": "replay", "trace": "traces/"}}, "tasks": [{"id": "t1"}]},
    )
    plan = plan_of(config)

    assert plan.targets == {}
    assert len(plan.runs) == 1
    assert plan.runs[0].command == ("replay",)


def test_a_plan_with_replay_runner_executes_offline_trace(tmp_path):
    traces_dir = tmp_path / "traces"
    traces_dir.mkdir()
    trace_path = traces_dir / "t1.jsonl"
    with TraceWriter(trace_path, proxy_mode="reserialized", upstream=Upstream(transport="stdio", name="orders"), session_id="20261211T120000Z-rep001") as writer:
        writer.message("client_to_server", '{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_order", "arguments": {"id": 1}}}')
        writer.message("server_to_client", '{"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "shipped"}]}}')
        writer.end()

    config = config_of(
        tmp_path,
        "orders",
        s={"runners": {"replay": {"preset": "replay", "trace": "traces/"}}, "tasks": [{"id": "t1", "expect_tools": ["get_order"]}]},
    )
    plan = plan_of(config)
    results = live.run_plan(config, plan)

    assert len(results) == 1
    result = results[0]
    assert result.session_id == "20261211T120000Z-rep001"
    assert result.run is not None
    assert result.run.agent == {"preset": "replay", "trace": str(trace_path)}
    assert result.cell.runner == "replay"
    assert not result.failed


def test_plan_prompt_rejects_replay_preset(tmp_path):
    config = config_of(tmp_path, "orders")

    with pytest.raises(EvalError, match=r"preset: replay cannot be used with agent test"):
        live.plan_prompt(config, "test prompt", agent="replay")



def test_the_program_of_a_judge_has_to_be_there_and_the_error_names_the_judge(tmp_path, monkeypatch):
    monkeypatch.setattr(live.shutil, "which", lambda name: None if name == "claude" else f"/usr/bin/{name}")
    config = config_of(tmp_path, judges=JUDGES, judge="sonnet", s=scored_suite(1))

    with pytest.raises(EvalError, match="the command 'claude' of the judge 'sonnet' was not found"):
        plan_of(config)


def test_the_program_of_a_judge_that_no_suite_uses_is_not_looked_for(tmp_path, monkeypatch):
    monkeypatch.setattr(live.shutil, "which", lambda name: None if name in ("claude", "codex", "my-judge") else f"/usr/bin/{name}")
    config = config_of(tmp_path, judges=JUDGES, judge="sonnet", s=scored_suite(0))

    assert plan_of(config).judges == {}


def test_the_program_of_a_judge_that_two_suites_share_is_looked_for_once(tmp_path, monkeypatch):
    looked_for = []
    monkeypatch.setattr(live.shutil, "which", lambda name: looked_for.append(name) or f"/usr/bin/{name}")
    config = config_of(tmp_path, judges=JUDGES, judge="sonnet", one=scored_suite(1), two=scored_suite(1))

    plan_of(config)

    assert looked_for.count("claude") == 1


def test_a_judge_that_needs_a_model_it_has_not_is_an_error_before_anything_runs(tmp_path, agent_on_path):
    judges = {"mine": {"command": ["my-judge", "{model}"]}}
    config = config_of(tmp_path, judges=judges, judge="mine", s=scored_suite(1))

    with pytest.raises(EvalError, match="the judge 'mine' has {model} in its command, and no model is set"):
        plan_of(config)


# --- what the plan says it will cost ---------------------------------------------------------------------------------------------------


def test_the_judgments_are_said_with_the_most_that_a_claude_judge_can_cost(tmp_path, agent_on_path):
    config = config_of(tmp_path, judges=JUDGES, judge="sonnet", s=scored_suite(2, repeat=3))

    # 3 runs of a task that names 2 rubrics: a judgment each; at most $0.50 each
    assert plan_of(config).describe() == "3 runs: s: 1 cell (a/orders) x 1 task x 3 repeats; then up to 6 judgments by sonnet (at most $3.00)"


def test_the_samples_of_a_judge_are_judgments_too(tmp_path, agent_on_path):
    judges = {"sonnet": {"preset": "claude", "samples": 3, "max_budget_usd": 0.1}}
    config = config_of(tmp_path, judges=judges, judge="sonnet", s=scored_suite(1))

    assert plan_of(config).describe().endswith("; then up to 3 judgments by sonnet (at most $0.30)")


def test_one_judgment_is_not_plural(tmp_path, agent_on_path):
    config = config_of(tmp_path, judges=JUDGES, judge="sonnet", s=scored_suite(1))

    assert plan_of(config).describe().endswith("; then up to 1 judgment by sonnet (at most $0.50)")


@pytest.mark.parametrize("judge", ["gpt", "mine"])
def test_a_judge_that_is_not_claude_has_no_limit_of_cost_to_say(tmp_path, agent_on_path, judge):
    config = config_of(tmp_path, judges=JUDGES, judge=judge, s=scored_suite(1))

    assert plan_of(config).describe().endswith(f"; then up to 1 judgment by {judge}")


def test_each_judge_that_is_to_be_asked_has_a_part_of_its_own_after_the_cost_of_the_runs(tmp_path, agent_on_path):
    runner = {"c": {"preset": "claude", "max_budget_usd": 1}}
    config = config_of(
        tmp_path,
        judges=JUDGES,
        judge="sonnet",
        one=scored_suite(2, judge="gpt", runners=runner),
        two=scored_suite(1, runners=runner),
    )

    assert plan_of(config).describe() == (
        "2 runs: one: 1 cell (c/orders) x 1 task; two: 1 cell (c/orders) x 1 task; the runs of claude cost at most $2.00"
        "; then up to 2 judgments by gpt; then up to 1 judgment by sonnet (at most $0.50)"
    )


def test_two_suites_that_share_a_judge_are_added_up_in_one_part(tmp_path, agent_on_path):
    config = config_of(tmp_path, judges=JUDGES, judge="sonnet", one=scored_suite(2), two=scored_suite(1))

    assert plan_of(config).describe().endswith("; then up to 3 judgments by sonnet (at most $1.50)")


def test_a_plan_without_a_judge_says_nothing_of_judgments(tmp_path, agent_on_path):
    config = config_of(tmp_path, judges=JUDGES, judge="sonnet", s=scored_suite(1))

    assert "judgment" not in plan_of(config, no_judge=True).describe()
    assert "judgment" not in plan_of(config_of(tmp_path, s=scored_suite(0))).describe()


def test_only_the_tasks_that_name_rubrics_count_for_the_judgments(tmp_path, agent_on_path):
    config = config_of(tmp_path, judges=JUDGES, judge="sonnet", s=scored_suite(1, 0, 2))

    assert plan_of(config).describe().endswith("; then up to 3 judgments by sonnet (at most $1.50)")


# --- the judging after the runs --------------------------------------------------------------------------------------------------------


class Judging:
    """Stands in for the judging phase: what it was given is kept, and each rubric of each run is scored."""

    def __init__(self, monkeypatch, *, say: str | None = None):
        self.calls: list[dict] = []
        self.say = say
        monkeypatch.setattr(live, "judge_runs", self)

    async def __call__(self, items, cache_dir, *, use_cache, progress):
        self.calls.append({"items": list(items), "cache_dir": cache_dir, "use_cache": use_cache})
        if self.say:
            progress(self.say)
        return [{name: scored(name, judge=judge_record()) for name in item.task.rubrics} for item in items]


def judged_plan(tmp_path, monkeypatch, *, suite: dict | None = None, **flags):
    Stub(monkeypatch)
    monkeypatch.setattr(live.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(live, "TRACE_PATIENCE", 0.2)
    config = config_of(tmp_path, judges=JUDGES, judge="sonnet", s=suite or scored_suite(2, 0))
    return config, plan_of(config, **flags)


def test_the_runs_are_judged_after_all_of_them_were_made_and_the_rubrics_are_the_last_checks_of_each(tmp_path, monkeypatch):
    judging = Judging(monkeypatch)
    config, plan = judged_plan(tmp_path, monkeypatch)

    results = live.run_plan(config, plan)

    assert len(judging.calls) == 1  # one phase for every run
    assert [result.task for result in results] == ["t0", "t1"]
    assert [c.id for c in results[0].checks][-2:] == ["rubric.r0", "rubric.r1"]
    assert not any(c.id.startswith("rubric.") for c in results[1].checks)  # a task that names none has none
    assert results[0].checks[-1].judge is not None and results[0].checks[-1].judge.name == "sonnet"


def test_only_the_runs_of_tasks_that_name_rubrics_are_given_to_the_judge_with_what_they_name_and_who_judges(tmp_path, monkeypatch):
    judging = Judging(monkeypatch)
    config, plan = judged_plan(tmp_path, monkeypatch)

    live.run_plan(config, plan)

    (call,) = judging.calls
    (item,) = call["items"]
    assert item.task.id == "t0" and list(item.rubrics) == ["r0", "r1"]
    assert (item.judge.name, item.judge.judge.preset) == ("sonnet", "claude")
    assert item.label == "a/orders s t0"
    assert item.subject.answer == "an answer" and item.subject.run is not None


def test_the_label_of_a_run_that_is_repeated_says_which_of_its_repeats_it_is(tmp_path, monkeypatch):
    judging = Judging(monkeypatch)
    config, plan = judged_plan(tmp_path, monkeypatch, suite=scored_suite(1, repeat=2))

    live.run_plan(config, plan)

    assert [item.label for item in judging.calls[0]["items"]] == ["a/orders s t0 (1 of 2)", "a/orders s t0 (2 of 2)"]


def test_the_answers_are_kept_next_to_mcph_yaml_and_the_cache_is_used_unless_the_plan_says_not(tmp_path, monkeypatch):
    judging = Judging(monkeypatch)
    config, plan = judged_plan(tmp_path, monkeypatch)
    live.run_plan(config, plan)
    config, again = judged_plan(tmp_path, monkeypatch, use_cache=False)
    live.run_plan(config, again)

    assert [call["cache_dir"] for call in judging.calls] == [tmp_path / ".mcph" / "judge"] * 2
    assert [call["use_cache"] for call in judging.calls] == [True, False]


def test_what_the_judging_says_is_told_as_progress(tmp_path, monkeypatch):
    Judging(monkeypatch, say="judging with sonnet: 1 judgment to ask")
    config, plan = judged_plan(tmp_path, monkeypatch)
    said: list[str] = []

    live.run_plan(config, plan, progress=said.append)

    assert said[-1] == "judging with sonnet: 1 judgment to ask"
    assert any(line.endswith("t1: done in 0.0 s") for line in said)  # the runs were told first


def test_no_judge_leaves_the_runs_unjudged_and_the_rubrics_off(tmp_path, monkeypatch):
    judging = Judging(monkeypatch)
    config, plan = judged_plan(tmp_path, monkeypatch, no_judge=True)

    results = live.run_plan(config, plan)

    assert judging.calls == []
    assert [(c.id, c.verdict) for c in results[0].checks[-2:]] == [("rubric.r0", Verdict.OFF), ("rubric.r1", Verdict.OFF)]


def test_nothing_is_judged_when_no_task_names_a_rubric(tmp_path, monkeypatch):
    judging = Judging(monkeypatch)
    config, plan = judged_plan(tmp_path, monkeypatch, suite=scored_suite(0, 0))

    live.run_plan(config, plan)

    assert judging.calls == []
