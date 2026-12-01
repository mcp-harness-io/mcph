"""The parts of running a suite that need no process: the target, the placeholders, the plan, the trace."""

import json
import sys
from pathlib import Path

import pytest

from mcph.config import Config, load_config
from mcph.eval import EvalError, Runner, Suite, Task
from mcph.eval import live
from mcph.eval.live import Target, fill, plan_run, target_of
from mcph.trace import Upstream, analyze, check_trace, is_complete, read_trace


def config_of(tmp_path, *names: str) -> Config:
    servers = "".join(f"  - {{name: {name}, transport: stdio, command: x}}\n" for name in names)
    path = tmp_path / "mcph.yaml"
    path.write_text(f"servers:\n{servers}")
    return load_config(path)


def suite_of(**fields) -> Suite:
    return Suite.model_validate(fields)


COMMAND = {"command": ["agent", "{mcp_config}"]}


@pytest.fixture
def agent_on_path(monkeypatch):
    """``agent`` and ``claude`` are programs that are there."""
    monkeypatch.setattr(live.shutil, "which", lambda name: f"/usr/bin/{name}")


# --- the target -------------------------------------------------------------------------------------------------------------------


def test_the_only_server_is_the_target_when_the_suite_names_none(tmp_path):
    target = target_of(suite_of(), config_of(tmp_path, "orders"))

    assert target == Target("orders", ("proxy", "--server", "orders"), (Upstream(transport="stdio", name="orders"),), gateway=False)


def test_the_gateway_is_the_target_when_there_are_several_servers(tmp_path):
    target = target_of(suite_of(), config_of(tmp_path, "orders", "billing"))

    assert target.entry == "gateway" and target.gateway is True
    assert target.proxy_args == ("proxy", "--gateway")
    assert [u.name for u in target.upstreams] == ["orders", "billing"]


def test_the_gateway_can_be_asked_for_with_one_server_too(tmp_path):
    target = target_of(suite_of(target="gateway"), config_of(tmp_path, "orders"))

    assert target.gateway is True and [u.name for u in target.upstreams] == ["orders"]


def test_one_server_of_several_can_be_named(tmp_path):
    target = target_of(suite_of(target="billing"), config_of(tmp_path, "orders", "billing"))

    assert (target.entry, target.proxy_args, target.gateway) == ("billing", ("proxy", "--server", "billing"), False)
    assert [u.name for u in target.upstreams] == ["billing"]


def test_a_target_that_is_not_a_server_is_an_error_that_lists_the_servers(tmp_path):
    config = config_of(tmp_path, "orders", "billing")

    with pytest.raises(EvalError) as caught:
        target_of(suite_of(target="shipping"), config)

    assert str(caught.value) == (
        f"the target 'shipping' is not a server of {config.path} (known: orders, billing, and gateway for all of them)"
    )


def test_the_gateway_needs_its_extra_and_the_error_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(live, "server_part_problem", lambda: "install the gateway extra")

    with pytest.raises(EvalError, match="the target is the gateway, and install the gateway extra"):
        target_of(suite_of(target="gateway"), config_of(tmp_path, "orders"))


# --- the placeholders ---------------------------------------------------------------------------------------------------------------


VALUES = {"prompt": "Where is it?", "mcp_config": "/tmp/x/mcp.json", "server": "orders", "task": "lookup", "workdir": "/tmp/x"}


def test_the_placeholders_are_filled_in():
    assert fill("{prompt}", VALUES) == "Where is it?"
    assert fill("--mcp-config={mcp_config}", VALUES) == "--mcp-config=/tmp/x/mcp.json"
    assert fill("mcp__{server}", VALUES) == "mcp__orders"
    assert fill("{task}@{workdir}", VALUES) == "lookup@/tmp/x"


def test_a_placeholder_that_is_used_twice_is_filled_in_twice():
    assert fill("{server}-{server}", VALUES) == "orders-orders"


def test_what_is_in_braces_and_is_not_a_placeholder_is_left_alone():
    assert fill('{"a": "{prompt}", "b": {}, "c": "{other}"}', VALUES) == '{"a": "Where is it?", "b": {}, "c": "{other}"}'


def test_the_text_that_is_put_in_is_not_looked_at_again():
    values = {**VALUES, "prompt": "{mcp_config}"}

    assert fill("{prompt}", values) == "{mcp_config}"


def test_an_empty_argument_stays_empty():
    assert fill("", VALUES) == ""


# --- what is to be run ----------------------------------------------------------------------------------------------------------------


def test_every_task_is_run_unless_one_is_named(agent_on_path):
    suite = suite_of(runner=COMMAND, tasks=[{"id": "a", "prompt": "x"}, {"id": "b", "prompt": "y"}])

    assert [t.id for t in plan_run(suite).tasks] == ["a", "b"]
    assert [t.id for t in plan_run(suite, "b").tasks] == ["b"]


def test_the_command_of_the_plan_has_its_placeholders_still_in_it(agent_on_path):
    plan = plan_run(suite_of(runner=COMMAND, tasks=[{"id": "a", "prompt": "x"}]))

    assert plan.command == ("agent", "{mcp_config}")


def test_the_command_of_the_claude_preset_is_the_sandboxed_one(agent_on_path):
    plan = plan_run(suite_of(runner={"preset": "claude"}, tasks=[{"id": "a", "prompt": "x"}]))

    assert plan.command[:2] == ("claude", "-p") and "--strict-mcp-config" in plan.command and "--restricted" in plan.command


def test_a_suite_without_a_runner_cannot_be_run(agent_on_path):
    with pytest.raises(EvalError, match="the suite has no `runner`.*or check a recorded trace with --trace FILE"):
        plan_run(suite_of(tasks=[{"id": "a", "prompt": "x"}]))


def test_a_suite_without_tasks_has_nothing_to_run(agent_on_path):
    with pytest.raises(EvalError, match="the suite has no tasks to run"):
        plan_run(suite_of(runner=COMMAND))


def test_a_task_that_is_not_in_the_suite_cannot_be_run(agent_on_path):
    with pytest.raises(EvalError, match="no task 'c'"):
        plan_run(suite_of(runner=COMMAND, tasks=[{"id": "a", "prompt": "x"}]), "c")


def test_every_task_has_to_have_a_prompt_and_the_ones_that_have_none_are_named(agent_on_path):
    suite = suite_of(runner=COMMAND, tasks=[{"id": "a", "prompt": "x"}, {"id": "b"}, {"id": "c"}])

    with pytest.raises(EvalError, match="the task b, c has no `prompt`"):
        plan_run(suite)


def test_a_task_that_is_named_has_to_have_a_prompt_but_the_others_need_not(agent_on_path):
    suite = suite_of(runner=COMMAND, tasks=[{"id": "a", "prompt": "x"}, {"id": "b"}])

    assert [t.id for t in plan_run(suite, "a").tasks] == ["a"]
    with pytest.raises(EvalError, match="task b has no `prompt`"):
        plan_run(suite, "b")


def test_a_command_that_is_not_there_is_an_error_that_names_it(monkeypatch):
    monkeypatch.setattr(live.shutil, "which", lambda name: None)

    with pytest.raises(EvalError, match="the command 'agent' was not found: is it installed, and on the PATH"):
        plan_run(suite_of(runner=COMMAND, tasks=[{"id": "a", "prompt": "x"}]))


def test_the_preset_needs_claude_on_the_path(monkeypatch):
    monkeypatch.setattr(live.shutil, "which", lambda name: None)

    with pytest.raises(EvalError, match="the command 'claude' was not found"):
        plan_run(suite_of(runner={"preset": "claude"}, tasks=[{"id": "a", "prompt": "x"}]))


# --- the configuration for the agent -------------------------------------------------------------------------------------------------


def test_the_agent_is_told_to_start_the_proxy_of_the_target_with_the_python_that_runs_mcph(tmp_path):
    config = config_of(tmp_path, "orders")
    target = target_of(suite_of(), config)
    file = tmp_path / "mcp.json"
    trace = tmp_path / "t.jsonl"

    live._write_mcp_config(file, target, config, trace)

    assert json.loads(file.read_text()) == {
        "mcpServers": {
            "orders": {
                "command": sys.executable,
                "args": ["-m", "mcph", "-c", str(config.path), "proxy", "--server", "orders", "--trace-out", str(trace)],
            }
        }
    }


def test_the_entry_for_the_gateway_is_called_gateway_and_starts_the_gateway(tmp_path):
    config = config_of(tmp_path, "orders", "billing")
    file = tmp_path / "mcp.json"

    live._write_mcp_config(file, target_of(suite_of(), config), config, tmp_path / "t.jsonl")

    (entry,) = json.loads(file.read_text())["mcpServers"].items()
    assert entry[0] == "gateway" and entry[1]["args"][-4:-1] == ["proxy", "--gateway", "--trace-out"]


def test_a_config_that_is_not_from_a_file_is_not_named_to_the_proxy(tmp_path):
    config = Config.model_validate({"servers": [{"name": "orders", "transport": "stdio", "command": "x"}]})
    file = tmp_path / "mcp.json"

    live._write_mcp_config(file, target_of(suite_of(), config), config, tmp_path / "t.jsonl")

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
    target = target_of(suite_of(), config_of(tmp_path, "orders"))

    live._ensure_trace(path, target)

    events = read_trace(path)
    assert is_complete(events) and check_trace(events) == []
    analysis = analyze(events)
    assert (analysis.messages, analysis.calls) == (0, ())
    assert [s.name for s in analysis.servers] == ["orders"] and not analysis.gateway


def test_the_empty_trace_of_a_gateway_names_all_its_servers(tmp_path):
    path = tmp_path / "t.jsonl"
    target = target_of(suite_of(), config_of(tmp_path, "orders", "billing"))

    live._ensure_trace(path, target)

    analysis = analyze(read_trace(path))
    assert analysis.gateway and analysis.namespace_tools is True
    assert [s.name for s in analysis.servers] == ["orders", "billing"]


@pytest.mark.parametrize("text", ["", "not json\n", lines({"type": "message", "seq": 1})])
def test_a_file_that_is_not_a_trace_is_replaced_by_the_empty_one(tmp_path, text):
    path = tmp_path / "t.jsonl"
    path.write_text(text)

    live._ensure_trace(path, target_of(suite_of(), config_of(tmp_path, "orders")))

    assert is_complete(read_trace(path))


def test_a_trace_that_the_proxy_wrote_is_left_as_it_is(tmp_path):
    path = tmp_path / "t.jsonl"
    live._ensure_trace(path, target_of(suite_of(), config_of(tmp_path, "orders")))
    before = path.read_bytes()

    live._ensure_trace(path, target_of(suite_of(), config_of(tmp_path, "orders")))

    assert path.read_bytes() == before


def test_a_trace_that_was_cut_short_is_left_as_it_is_too(tmp_path):
    path = tmp_path / "t.jsonl"
    session = {"type": "session_start", "schema_version": 1, "session_id": "s", "seq": 0, "ts": "2026-12-01T10:00:00.000Z",
               "elapsed_ms": 0.0, "proxy_mode": "passthrough", "mcph_version": "0", "upstream": {"transport": "stdio"}, "redaction": True}
    path.write_text(lines(session))

    live._ensure_trace(path, target_of(suite_of(), config_of(tmp_path, "orders")))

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
    suite = suite_of(runner=COMMAND, checks={"agent_finished": False}, tasks=[{"id": "a", "prompt": "x", "checks": {"agent_finished": True}}])

    assert suite.settings_for(suite.tasks[0]).agent_finished is True
    assert suite.checks.agent_finished is False


def test_a_plan_has_the_tasks_as_they_were_in_the_suite(agent_on_path):
    task = Task(id="a", prompt="x")

    assert plan_run(Suite(runner=Runner(command=["agent", "{mcp_config}"]), tasks=[task])).tasks == (task,)
