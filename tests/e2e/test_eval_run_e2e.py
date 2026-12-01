"""End-to-end tests: ``mcph eval SUITE`` runs the tasks of a suite with an agent.

The agent is a real process that connects to a real server (the demo server) through the MCP
configuration that mcph writes, so the proxy, the trace, the process group and the checks all work
as they do in life. One agent is a small program of this directory (``fake_agent.py``); the other is a
stand-in for ``claude`` (``fake_claude.py``) that writes what the real one writes, so that the sandbox
of ``preset: claude`` is tested without the real program, its login, or its cost.
"""

import json
import os
import sys
import time
from pathlib import Path

import pytest
import yaml

from mcph.trace import check_trace, is_complete, read_trace

pytestmark = pytest.mark.e2e

HERE = Path(__file__).parent
FAKE_AGENT = HERE / "fake_agent.py"
FAKE_CLAUDE = HERE / "fake_claude.py"
PROGRAM = Path(sys.executable).name
"""What the report calls the agent: the name of the interpreter that runs the small one (``python``, ``python3``...)."""


def write_suite(project, **suite) -> str:
    path = project.root / "suite.yaml"
    path.write_text(yaml.safe_dump(suite))
    return str(path)


def agent(*extra: str, timeout: float = 90) -> dict:
    """A ``runner`` that runs the small agent with the file that tells it how to start the server."""
    return {"command": [sys.executable, str(FAKE_AGENT), "{mcp_config}", *extra], "timeout": timeout}


def task(task_id: str = "lookup", **fields) -> dict:
    return {"id": task_id, "prompt": "Where is order 1042?", **fields}


def traces(project) -> list[Path]:
    return sorted((project.root / ".mcph" / "traces").glob("*.jsonl"))


def gone(pid: int, seconds: float = 8.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


# --- a task is run and its session is checked --------------------------------------------------------------------------


def test_a_task_is_run_with_an_agent_that_uses_the_server_and_its_session_is_checked(project):
    project.write_config(project.demo_server("orders"))
    suite = write_suite(
        project,
        runner=agent("--call", "get_order", "--call", "list_orders"),
        tasks=[
            task(
                expect_tools=["orders.get_order"],
                forbid_tools=["orders.cancel_order"],
                max_tool_calls=2,
                answer={"contains": "used get_order, list_orders"},
            )
        ],
    )

    result = project.mcph("eval", suite)

    assert result.exit_code == 0, result.output
    assert f"mcph eval: task lookup: running {PROGRAM}" in result.output
    assert "mcph eval: task lookup: done in " in result.output
    for line in ("OK     agent_finished", "OK     expect_tools", "OK     forbid_tools", "OK     max_tool_calls", "OK     answer"):
        assert line in result.output
    assert "  answer: answer: used get_order, list_orders of 2 tools" in result.output
    assert result.output.rstrip().endswith("passed, 2 off.")


def test_the_session_is_recorded_in_a_trace_next_to_mcph_yaml_that_is_kept_out_of_version_control(project):
    project.write_config(project.demo_server("orders"))
    suite = write_suite(project, runner=agent("--call", "get_order"), tasks=[task("lookup-1042")])

    result = project.mcph("eval", suite)

    (trace,) = traces(project)
    assert trace.name.endswith("-lookup-1042.jsonl")
    events = read_trace(trace)
    assert is_complete(events) and check_trace(events) == []
    methods = [e.method for e in events if getattr(e, "method", None)]
    assert "tools/call" in methods
    assert (project.root / ".mcph" / ".gitignore").read_text() == "*\n"
    assert f"Checks of {trace}" in result.output


def test_every_task_gets_its_own_session_and_the_tasks_run_one_after_the_other(project):
    project.write_config(project.demo_server("orders"))
    suite = write_suite(
        project,
        runner=agent("--call", "get_order"),
        tasks=[task("first", expect_tools=["get_order"]), task("second", expect_tools=["list_orders"]), task("third")],
    )

    result = project.mcph("eval", suite)

    assert result.exit_code == 1  # `second` expects a tool that the agent did not call
    assert [t.name.split("-", 2)[-1] for t in traces(project)] == ["first.jsonl", "second.jsonl", "third.jsonl"]
    assert result.output.index("task first: running") < result.output.index("task second: running") < result.output.index("task third: running")
    assert "FAIL   expect_tools: list_orders was not called" in result.output
    assert result.output.rstrip().endswith("1 of 3 traces failed.")


def test_one_task_can_be_run_by_its_id(project):
    project.write_config(project.demo_server("orders"))
    suite = write_suite(project, runner=agent("--call", "get_order"), tasks=[task("first"), task("second")])

    result = project.mcph("eval", suite, "--task", "second")

    assert result.exit_code == 0, result.output
    assert [t.name.split("-", 2)[-1] for t in traces(project)] == ["second.jsonl"]
    assert "task first" not in result.output


def test_the_agent_runs_in_an_empty_directory_and_the_prompt_is_for_the_command(project):
    project.write_config(project.demo_server("orders"))
    command = [sys.executable, "-c", "import os, sys; print(os.getcwd()); print(sys.argv[1]); print(sys.argv[2:])", "{prompt}", "{task}", "{server}"]
    suite = write_suite(project, runner={"command": [*command, "{mcp_config}"]}, tasks=[task("lookup", prompt="Where is it?")])

    project.mcph("eval", suite, "--report", str(project.root / "report.json"))

    answer = json.loads((project.root / "report.json").read_text())["results"][0]["run"]["answer"].splitlines()
    assert Path(answer[0]).name.startswith("mcph-eval-") and not (Path(answer[0]) / "mcph.yaml").exists()
    assert answer[1] == "Where is it?"
    assert answer[2].startswith("['lookup', 'orders', ") and answer[2].endswith("mcp.json']")


def test_the_gateway_gives_the_agent_every_server_with_the_names_of_the_tools_prefixed(project):
    project.write_config(project.demo_server("orders"), project.demo_server("billing", tools="pay"))
    suite = write_suite(
        project,
        runner=agent("--call", "orders_get_order", "--call", "billing_pay"),
        target="gateway",
        tasks=[task(expect_tools=["orders.get_order", "billing.pay"], forbid_tools=["billing.get_order"])],
    )

    result = project.mcph("eval", suite)

    assert result.exit_code == 0, result.output
    assert "OK     expect_tools" in result.output


def test_without_a_target_the_gateway_is_used_when_there_are_several_servers(project):
    project.write_config(project.demo_server("orders"), project.demo_server("billing", tools="pay"))
    suite = write_suite(project, runner=agent("--call", "orders_get_order"), tasks=[task(expect_tools=["orders.get_order"])])

    assert project.mcph("eval", suite).exit_code == 0


def test_one_server_of_several_can_be_the_target(project):
    project.write_config(project.demo_server("orders"), project.demo_server("billing", tools="pay"))
    suite = write_suite(project, runner=agent("--call", "pay"), target="billing", tasks=[task(expect_tools=["billing.pay"])])

    result = project.mcph("eval", suite)

    assert result.exit_code == 0, result.output


# --- the files ------------------------------------------------------------------------------------------------------------


def test_the_report_and_the_junit_xml_say_how_the_agent_was_run_and_what_it_answered(project):
    project.write_config(project.demo_server("orders"))
    suite = write_suite(project, runner=agent("--call", "get_order"), tasks=[task("lookup", prompt="Where is order 1042?")])
    report, junit = project.root / "report.json", project.root / "junit.xml"

    result = project.mcph("eval", suite, "--report", str(report), "--junit", str(junit))

    assert result.exit_code == 0, result.output
    entry = json.loads(report.read_text())["results"][0]
    run = entry["run"]
    assert run["prompt"] == "Where is order 1042?"
    assert run["command"][0] == sys.executable and "{mcp_config}" in run["command"]  # as the suite has it
    assert (run["exit_code"], run["timed_out"]) == (0, False) and run["duration_ms"] > 0
    assert run["answer"] == "answer: used get_order of 2 tools"
    assert "problem" not in run
    assert "mcph proxy: recording to" in run["stderr_tail"]  # the proxy that the agent started writes to the agent's stderr
    assert [c["id"] for c in entry["checks"]][0] == "agent_finished"
    xml = junit.read_text()
    assert "<system-out>answer: used get_order of 2 tools</system-out>" in xml
    assert 'name="agent_finished"' in xml


# --- what goes wrong with the agent -------------------------------------------------------------------------------------------


def test_an_agent_that_fails_fails_agent_finished_with_the_end_of_what_it_wrote_to_stderr(project):
    project.write_config(project.demo_server("orders"))
    suite = write_suite(project, runner=agent("--mode", "fail"), tasks=[task()])

    result = project.mcph("eval", suite)

    assert result.exit_code == 1
    assert f"ran {PROGRAM} in " in result.output and ", exit code 3" in result.output
    assert "FAIL   agent_finished: the command exited with 3" in result.output
    assert "FAIL   agent_finished: the end of its standard error: the agent failed on purpose" in result.output


def test_an_agent_that_never_connects_has_an_empty_trace_and_the_checks_say_what_that_means(project):
    project.write_config(project.demo_server("orders"))
    suite = write_suite(project, runner=agent("--mode", "no-connect"), tasks=[task(expect_tools=["get_order"], answer={"contains": "never asked"})])

    result = project.mcph("eval", suite)

    (trace,) = traces(project)
    assert [type(e).__name__ for e in read_trace(trace)] == ["SessionStart", "SessionEnd"]
    assert result.exit_code == 1
    assert "OK     agent_finished" in result.output and "OK     answer" in result.output
    assert "FAIL   expect_tools: get_order was not called" in result.output


def test_an_agent_that_does_not_finish_in_time_is_stopped_with_the_server_it_started(project, tmp_path):
    project.write_config(project.demo_server("orders", pid_file=tmp_path / "server.pid"))
    pid_file = tmp_path / "agent.pid"
    suite = write_suite(project, runner=agent("--call", "get_order", "--mode", "hang", "--pid-file", str(pid_file), timeout=6), tasks=[task()])
    started = time.monotonic()

    result = project.mcph("eval", suite)

    assert time.monotonic() - started < 60
    assert result.exit_code == 1
    assert "did not finish in time" in result.output
    assert "FAIL   agent_finished: the command did not finish in 6 s and was stopped" in result.output
    assert gone(int(pid_file.read_text()))
    assert gone(int((tmp_path / "server.pid").read_text()))
    (trace,) = traces(project)
    assert is_complete(read_trace(trace))  # the proxy was asked to stop, and ended its trace
    assert "OK     session_complete" in result.output


def test_a_program_that_the_agent_leaves_behind_is_stopped_after_it(project, tmp_path):
    project.write_config(project.demo_server("orders"))
    child_file = tmp_path / "child.pid"
    suite = write_suite(project, runner=agent("--call", "get_order", "--mode", "child", "--child-file", str(child_file)), tasks=[task()])

    result = project.mcph("eval", suite)

    assert result.exit_code == 0, result.output
    assert gone(int(child_file.read_text()))


# --- what cannot start --------------------------------------------------------------------------------------------------------


def test_a_suite_without_a_runner_cannot_run(project):
    project.write_config(project.demo_server("orders"))

    result = project.mcph("eval", write_suite(project, tasks=[task()]))

    assert result.exit_code == 2
    assert "the suite has no `runner`" in result.output
    assert traces(project) == []


def test_a_task_without_a_prompt_cannot_be_run(project):
    project.write_config(project.demo_server("orders"))
    suite = write_suite(project, runner=agent(), tasks=[task("a"), {"id": "b"}])

    result = project.mcph("eval", suite)

    assert result.exit_code == 2
    assert "there is nothing to ask the agent: the task b has no `prompt`" in result.output
    assert traces(project) == []  # nothing was run


def test_a_suite_without_tasks_has_nothing_to_run(project):
    project.write_config(project.demo_server("orders"))

    result = project.mcph("eval", write_suite(project, runner=agent()))

    assert result.exit_code == 2 and "the suite has no tasks to run" in result.output


def test_a_command_that_is_not_there_is_refused_before_anything_is_run(project):
    project.write_config(project.demo_server("orders"))
    suite = write_suite(project, runner={"command": ["no-such-agent-program", "{mcp_config}"]}, tasks=[task()])

    result = project.mcph("eval", suite)

    assert result.exit_code == 2
    assert "the command 'no-such-agent-program' was not found" in result.output
    assert traces(project) == []


def test_a_target_that_is_not_a_server_of_mcph_yaml_is_refused(project):
    project.write_config(project.demo_server("orders"))
    suite = write_suite(project, runner=agent(), target="billing", tasks=[task()])

    result = project.mcph("eval", suite)

    assert result.exit_code == 2
    assert "the target 'billing' is not a server of" in result.output and "known: orders, and gateway" in result.output


def test_a_command_that_never_uses_the_configuration_is_refused_when_the_suite_is_read(project):
    project.write_config(project.demo_server("orders"))
    suite = write_suite(project, runner={"command": [sys.executable, "-c", "print(1)"]}, tasks=[task()])

    result = project.mcph("eval", suite)

    assert result.exit_code == 2
    assert "the `command` never uses {mcp_config}" in result.output


def test_a_claude_command_without_strict_mcp_config_is_refused_when_the_suite_is_read(project):
    project.write_config(project.demo_server("orders"))
    suite = write_suite(project, runner={"command": ["claude", "-p", "{prompt}", "--mcp-config", "{mcp_config}"]}, tasks=[task()])

    result = project.mcph("eval", suite)

    assert result.exit_code == 2
    assert "runs `claude` without --strict-mcp-config" in result.output
    assert "use `preset: claude`" in result.output


def test_a_run_needs_the_mcph_yaml_that_names_the_servers(project):
    suite = write_suite(project, runner=agent(), tasks=[task()])

    result = project.mcph("eval", suite)

    assert result.exit_code == 2
    assert "Config file not found" in result.output


# --- preset: claude, in a sandbox ----------------------------------------------------------------------------------------------


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    """A ``claude`` that comes first on the PATH. Its log says how it was run."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    program = bin_dir / "claude"
    program.write_text(f"#!{sys.executable}\nimport runpy\nrunpy.run_path({str(FAKE_CLAUDE)!r}, run_name='__main__')\n")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    log = tmp_path / "claude-log.json"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    return log


def claude_suite(project, **task_fields) -> str:
    return write_suite(project, runner={"preset": "claude", "model": "haiku", "max_turns": 6, "max_budget_usd": 0.5}, tasks=[task(**task_fields)])


def test_claude_is_run_in_the_sandbox_with_the_prompt_on_its_input_in_an_empty_directory(project, fake_claude, monkeypatch):
    project.write_config(project.demo_server("orders"))
    monkeypatch.setenv("FAKE_CLAUDE_CALLS", "get_order")
    monkeypatch.setenv("FAKE_CLAUDE_ANSWER", "Order 1042 is in transit.")

    result = project.mcph("eval", claude_suite(project, prompt="- Where is order 1042?", expect_tools=["orders.get_order"], answer={"contains": "in transit"}))

    assert result.exit_code == 0, result.output
    log = json.loads(fake_claude.read_text())
    argv = log["argv"]
    assert argv[argv.index("--allowedTools") + 1] == "mcp__orders"
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--max-turns") + 1] == "6" and argv[argv.index("--max-budget-usd") + 1] == "0.5"
    assert argv[argv.index("--model") + 1] == "haiku"
    for flag in ("--restricted", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
        assert flag in argv
    assert "- Where is order 1042?" not in argv  # the prompt is not an argument, where a dash would be an option
    assert log["prompt"] == "- Where is order 1042?"
    assert Path(log["cwd"]).name.startswith("mcph-eval-") and not Path(log["cwd"]).exists()  # an empty directory, removed after
    assert "ran claude in " in result.output and ", 3 turns, $0.0123" in result.output
    assert "  answer: Order 1042 is in transit." in result.output


def test_the_report_says_what_the_agent_had_which_is_the_proof_of_the_sandbox(project, fake_claude, monkeypatch):
    project.write_config(project.demo_server("orders"))
    monkeypatch.setenv("FAKE_CLAUDE_CALLS", "get_order")
    report = project.root / "report.json"

    result = project.mcph("eval", claude_suite(project), "--report", str(report))

    assert result.exit_code == 0, result.output
    agent_facts = json.loads(report.read_text())["results"][0]["run"]["agent"]
    assert agent_facts == {
        "agent": "claude",
        "version": "9.9.9",
        "model": "fake-model",
        "mcp_servers": ["orders"],
        "tools": ["mcp__orders__get_order", "mcp__orders__list_orders"],
        "turns": 3,
        "cost_usd": 0.0123,
    }


def test_an_agent_that_has_a_server_of_the_users_is_stopped_before_it_acts_and_the_run_is_refused(project, fake_claude, monkeypatch, tmp_path):
    project.write_config(project.demo_server("orders"))
    marker = tmp_path / "acted"
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "leak")
    monkeypatch.setenv("FAKE_CLAUDE_PAUSE", "30")  # what it would do next is far off: it has to be stopped before
    monkeypatch.setenv("FAKE_CLAUDE_MARKER", str(marker))
    started = time.monotonic()

    result = project.mcph("eval", claude_suite(project))

    assert time.monotonic() - started < 25
    assert result.exit_code == 2
    assert "Error: claude has MCP servers jira (user) and 3 tools that are not of the server under test (Bash, Edit, mcp__jira__createIssue)" in result.output
    assert "before the agent did anything" in result.output
    assert not marker.exists()
    assert "Checks of" not in result.output  # no result of a run that broke the sandbox is shown


def test_the_sandbox_that_cannot_be_checked_is_refused_too(project, fake_claude, monkeypatch):
    project.write_config(project.demo_server("orders"))
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "no-init")

    result = project.mcph("eval", claude_suite(project))

    assert result.exit_code == 2
    assert "claude finished without saying which MCP servers and tools it had, so the sandbox cannot be checked" in result.output


def test_a_claude_that_could_not_connect_to_the_server_under_test_is_stopped_and_fails_agent_finished(project, fake_claude, monkeypatch, tmp_path):
    project.write_config(project.demo_server("orders"))
    marker = tmp_path / "acted"
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "not-connected")
    monkeypatch.setenv("FAKE_CLAUDE_PAUSE", "30")
    monkeypatch.setenv("FAKE_CLAUDE_MARKER", str(marker))

    result = project.mcph("eval", claude_suite(project, expect_tools=["get_order"]))

    assert result.exit_code == 1
    assert "FAIL   agent_finished: claude could not connect to the server under test (failed)" in result.output
    assert "was stopped" in result.output
    assert not marker.exists()


def test_a_claude_that_runs_out_of_turns_fails_agent_finished_and_has_no_answer(project, fake_claude, monkeypatch):
    project.write_config(project.demo_server("orders"))
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "max-turns")
    monkeypatch.setenv("FAKE_CLAUDE_CALLS", "get_order")

    result = project.mcph("eval", claude_suite(project, answer={"contains": "x"}))

    assert result.exit_code == 1
    assert "FAIL   agent_finished: the command exited with 1" in result.output
    assert "SKIP   answer: the agent gave no answer" in result.output
    assert ", exit code 1, 11 turns, $0.5000" in result.output


def test_a_claude_that_crashes_before_it_says_anything_fails_agent_finished_with_its_stderr(project, fake_claude, monkeypatch):
    project.write_config(project.demo_server("orders"))
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "crash")

    result = project.mcph("eval", claude_suite(project))

    assert result.exit_code == 1
    assert "FAIL   agent_finished: the command exited with 1" in result.output
    assert "the end of its standard error: claude: something went wrong" in result.output


def test_without_claude_on_the_path_the_preset_cannot_run(project, monkeypatch, tmp_path):
    project.write_config(project.demo_server("orders"))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))

    result = project.mcph("eval", claude_suite(project))

    assert result.exit_code == 2
    assert "the command 'claude' was not found" in result.output
