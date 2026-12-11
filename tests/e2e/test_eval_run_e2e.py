"""End-to-end tests: ``mcph eval`` runs the suites of ``eval.suites`` with an agent, in the cells of their matrices
(and, at the end, ``mcph agent test`` runs one prompt the same way, without a suite).

The agent is a real process that connects to a real server (the demo server) through the MCP
configuration that mcph writes, so the proxy, the trace, the process group and the checks all work
as they do in life. One agent is a small program of this directory (``fake_agent.py``); the other is a
stand-in for ``claude`` (``fake_claude.py``) that writes what the real one writes, so that the sandbox
of ``preset: claude`` is tested without the real program, its login, or its cost; a third is the same for
``codex`` (``fake_codex.py``).

How a suite is run is its entry in ``eval.suites`` of ``mcph.yaml``; the suite file says only what to check.
"""

import json
import re
import sys
import textwrap
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml
from eval_builders import (
    FAKE_AGENT,
    PROGRAM,
    RUBRIC,
    SUITE,
    agent,
    configure,
    entry,
    gone,
    report_of,
    task,
    traces,
    two_servers,
    write_suite,
)
from pack_builders import HYGIENE, TONE, write_pack

from mcph.eval import Rubric, rubric_hash
from mcph.extensions import RubricFile
from mcph.trace import TraceWriter, Upstream, check_trace, is_complete, read_trace

pytestmark = pytest.mark.e2e

# --- a task is run and its session is checked --------------------------------------------------------------------------


def test_a_task_is_run_with_an_agent_that_uses_the_server_and_its_session_is_checked(project):
    configure(project, runners={"agent": agent("--call", "get_order", "--call", "list_orders")})
    suite = write_suite(
        project,
        tasks=[
            task(
                expect_tools=["orders.get_order"],
                forbid_tools=["orders.cancel_order"],
                max_tool_calls=2,
                answer={"contains": "used get_order, list_orders"},
            )
        ],
    )

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 0, result.output
    assert "mcph eval: 1 run: order-tracking: 1 cell (agent/orders) x 1 task" in result.output
    assert f"mcph eval: [1/1] agent/orders order-tracking lookup: running {PROGRAM}" in result.output
    assert "mcph eval: [1/1] agent/orders order-tracking lookup: done in " in result.output
    assert "(suite order-tracking, task lookup, cell agent/orders)" in result.output
    for line in ("OK     agent_finished", "OK     expect_tools", "OK     forbid_tools", "OK     max_tool_calls", "OK     answer"):
        assert line in result.output
    assert "  answer: answer: used get_order, list_orders of 2 tools" in result.output
    assert result.stdout.rstrip().endswith("passed, 2 off.")
    assert "Results of each task" not in result.output  # one cell: nothing to compare


def test_the_session_is_recorded_in_a_trace_next_to_mcph_yaml_that_is_kept_out_of_version_control(project):
    configure(project, runners={"agent": agent("--call", "get_order")})
    suite = write_suite(project, tasks=[task("lookup-1042")])

    result = project.mcph("eval", "run", suite)

    (trace,) = traces(project)
    assert trace.name.endswith("-order-tracking-agent_orders-lookup-1042.jsonl")
    events = read_trace(trace)
    assert is_complete(events) and check_trace(events) == []
    methods = [e.method for e in events if getattr(e, "method", None)]
    assert "tools/call" in methods
    assert (project.root / ".mcph" / ".gitignore").read_text() == "*\n"
    assert f"Checks of {trace}" in result.output


def test_a_run_writes_its_report_to_mcph_evals_by_default_and_says_where(project):
    configure(project, runners={"agent": agent("--call", "get_order")})
    suite = write_suite(project, tasks=[task("lookup")])

    result = project.mcph("eval", "run", suite)

    (trace,) = traces(project)
    (report,) = (project.root / ".mcph" / "evals").glob("*.json")
    run_id = trace.name.split("-order-tracking-")[0]
    assert report.name == f"{run_id}-order-tracking.json"  # the run id of the traces of this run
    assert json.loads(report.read_text())["passed"] is True
    assert result.stderr.rstrip().endswith(f"mcph eval: the report is in {report}")
    assert "report is in" not in result.stdout  # the results are alone on the standard output
    assert (project.root / ".mcph" / ".gitignore").read_text() == "*\n"


def test_report_replaces_the_default_report_of_a_run(project):
    configure(project, runners={"agent": agent("--call", "get_order")})
    suite = write_suite(project, tasks=[task("lookup")])
    report = project.root / "mine.json"

    result = project.mcph("eval", "run", suite, "--report", str(report))

    assert report.exists()
    assert not (project.root / ".mcph" / "evals").exists()
    assert f"mcph eval: the report is in {report}" in result.stderr


def test_every_task_gets_its_own_session_and_the_tasks_run_one_after_the_other(project):
    configure(project, runners={"agent": agent("--call", "get_order")})
    suite = write_suite(
        project,
        tasks=[task("first", expect_tools=["get_order"]), task("second", expect_tools=["list_orders"]), task("third")],
    )

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 1  # `second` expects a tool that the agent did not call
    assert [t.name.rsplit("-", 1)[-1] for t in traces(project)] == ["first.jsonl", "second.jsonl", "third.jsonl"]
    assert result.output.index("order-tracking first: running") < result.output.index("order-tracking second: running") < result.output.index("order-tracking third: running")
    assert "FAIL   expect_tools: list_orders was not called" in result.output
    assert result.stdout.rstrip().endswith("1 of 3 traces failed.")


def test_one_task_can_be_run_by_its_id(project):
    configure(project, runners={"agent": agent("--call", "get_order")})
    suite = write_suite(project, tasks=[task("first"), task("second")])

    result = project.mcph("eval", "run", suite, "--task", "second")

    assert result.exit_code == 0, result.output
    assert [t.name.rsplit("-", 1)[-1] for t in traces(project)] == ["second.jsonl"]
    assert "order-tracking first" not in result.output


def test_the_agent_runs_in_an_empty_directory_and_the_prompt_is_for_the_command(project):
    command = [sys.executable, "-c", "import os, sys; print(os.getcwd()); print(sys.argv[1]); print(sys.argv[2:])", "{prompt}", "{task}", "{server}"]
    configure(project, runners={"agent": {"command": [*command, "{mcp_config}"]}})
    suite = write_suite(project, tasks=[task("lookup", prompt="Where is it?")])

    _, report = report_of(project, suite)

    answer = report["results"][0]["run"]["answer"].splitlines()
    assert Path(answer[0]).name.startswith("mcph-eval-") and not (Path(answer[0]) / "mcph.yaml").exists()
    assert answer[1] == "Where is it?"
    assert answer[2].startswith("['lookup', 'orders', ") and answer[2].endswith("mcp.json']")


def test_a_command_is_given_the_empty_directory_it_runs_in_and_no_input(project):
    command = [sys.executable, "-c", "import os, sys; print(repr(sys.stdin.read())); print(os.path.samefile(os.getcwd(), sys.argv[1]))", "{workdir}", "{mcp_config}"]
    configure(project, runners={"agent": {"command": command}})
    suite = write_suite(project, tasks=[task()])

    _, report = report_of(project, suite)

    assert report["results"][0]["run"]["answer"].splitlines() == ["''", "True"]  # its input is closed, and {workdir} is where it runs


def test_the_checks_that_a_task_gives_replace_those_of_the_suite_in_a_run_too(project):
    configure(project, runners={"agent": agent("--call", "get_order")})
    suite = write_suite(project, checks={"no_repeats": 9}, tasks=[task(checks={"agent_finished": False})])

    result, report = report_of(project, suite)

    assert result.exit_code == 0, result.output
    assert "OFF    agent_finished" in result.output
    assert report["results"][0]["settings"]["no_repeats"] == 9 and report["results"][0]["settings"]["agent_finished"] is False


# --- the target ----------------------------------------------------------------------------------------------------------------


def test_the_gateway_gives_the_agent_every_server_with_the_names_of_the_tools_prefixed(project):
    configure(project, servers=two_servers(project), runners={"agent": agent("--call", "orders_get_order", "--call", "billing_pay")}, target="gateway")
    suite = write_suite(project, tasks=[task(expect_tools=["orders.get_order", "billing.pay"], forbid_tools=["billing.get_order"])])

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 0, result.output
    assert "OK     expect_tools" in result.output
    assert "cell agent/gateway)" in result.output


def test_without_a_target_the_gateway_is_used_when_there_are_several_servers(project):
    configure(project, servers=two_servers(project), runners={"agent": agent("--call", "orders_get_order")})
    suite = write_suite(project, tasks=[task(expect_tools=["orders.get_order"])])

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 0, result.output
    assert "cell agent/gateway)" in result.output


def test_one_server_of_several_can_be_the_target(project):
    configure(project, servers=two_servers(project), runners={"agent": agent("--call", "pay")}, target="billing")
    suite = write_suite(project, tasks=[task(expect_tools=["billing.pay"])])

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 0, result.output
    assert "cell agent/billing)" in result.output


# --- the matrix: the same suites in several cells --------------------------------------------------------------------------------


def test_a_matrix_of_runners_runs_every_task_in_every_cell_and_the_text_compares_them(project):
    configure(
        project,
        runners={"direct": agent("--call", "get_order"), "lazy": agent("--call", "list_orders")},
        matrix={"runner": ["direct", "lazy"]},
    )
    suite = write_suite(project, tasks=[task("lookup", expect_tools=["orders.get_order"])])

    result, report = report_of(project, suite)

    assert result.exit_code == 1  # `lazy` did not call get_order
    assert "mcph eval: 2 runs: order-tracking: 2 cells (direct/orders, lazy/orders) x 1 task" in result.output
    assert "(suite order-tracking, task lookup, cell direct/orders)" in result.output
    assert "(suite order-tracking, task lookup, cell lazy/orders)" in result.output
    grid = result.output.split("Results of each task of order-tracking in each cell:")[1]
    assert "direct/orders  lazy/orders" in grid
    assert re.search(r"lookup\s+OK\s+FAIL", grid)
    assert result.stdout.rstrip().endswith("1 of 2 traces failed.")
    assert sorted(t.name.split("-", 2)[-1] for t in traces(project)) == [
        "order-tracking-direct_orders-lookup.jsonl",
        "order-tracking-lazy_orders-lookup.jsonl",
    ]
    assert [c["id"] for c in report["cells"]] == ["direct/orders", "lazy/orders"]
    assert report["cells"][0] == {"suite": "order-tracking", "id": "direct/orders", "runner": "direct", "target": "orders"}
    assert [(r["cell"], r["suite"], r["task"], r["passed"]) for r in report["results"]] == [
        ("direct/orders", "order-tracking", "lookup", True),
        ("lazy/orders", "order-tracking", "lookup", False),
    ]


def test_a_matrix_of_models_gives_each_run_its_model(project):
    command = [sys.executable, str(FAKE_AGENT), "{mcp_config}", "--call", "get_order", "--model", "{model}"]
    configure(project, runners={"agent": {"command": command}}, matrix={"model": ["small", "large"]})
    suite = write_suite(project, tasks=[task("lookup", answer={"contains": "(model"})])

    result, report = report_of(project, suite)

    assert result.exit_code == 0, result.output
    assert [c["id"] for c in report["cells"]] == ["agent/small/orders", "agent/large/orders"]
    assert [c["model"] for c in report["cells"]] == ["small", "large"]
    assert [r["run"]["answer"] for r in report["results"]] == [
        "answer: used get_order of 2 tools (model small)",
        "answer: used get_order of 2 tools (model large)",
    ]
    assert "{model}" in report["results"][0]["run"]["command"]  # the report has the command as the file has it


def test_the_model_flag_replaces_the_models_of_the_matrix(project):
    command = [sys.executable, str(FAKE_AGENT), "{mcp_config}", "--model", "{model}"]
    configure(project, runners={"agent": {"command": command}}, matrix={"model": ["small", "large"]})
    suite = write_suite(project, tasks=[task()])

    result, report = report_of(project, suite, "--model", "tiny,huge")

    assert result.exit_code == 0, result.output
    assert [c["model"] for c in report["cells"]] == ["tiny", "huge"]


def test_a_matrix_of_targets_runs_the_same_tasks_against_a_server_and_against_the_gateway(project):
    configure(
        project,
        servers=two_servers(project),
        runners={"agent": agent("--call-like", "get_order")},
        matrix={"target": ["orders", "gateway"]},
    )
    suite = write_suite(project, tasks=[task(expect_tools=["orders.get_order"], forbid_tools=["billing.*"])])

    result, report = report_of(project, suite)

    assert result.exit_code == 0, result.output  # `orders.get_order` is the same call behind the gateway, whose name has a prefix
    assert [c["id"] for c in report["cells"]] == ["agent/orders", "agent/gateway"]


def test_the_flags_choose_the_runners_and_the_targets_instead_of_the_matrix(project):
    configure(
        project,
        servers=two_servers(project),
        runners={"a": agent("--call-like", "get_order"), "b": agent("--call-like", "get_order")},
        matrix={"runner": ["a", "b"], "target": ["orders", "gateway"]},
    )
    suite = write_suite(project, tasks=[task()])

    result = project.mcph("eval", "run", suite, "--runner", "b", "--target", "orders")

    assert result.exit_code == 0, result.output
    assert "mcph eval: 1 run: order-tracking: 1 cell (b/orders) x 1 task" in result.output


def test_a_combination_that_the_matrix_excludes_is_not_run(project):
    configure(
        project,
        servers=two_servers(project),
        runners={"a": agent("--call-like", "get_order"), "b": agent("--call-like", "get_order")},
        matrix={"runner": ["a", "b"], "target": ["orders", "gateway"], "exclude": [{"runner": "b", "target": "gateway"}]},
    )
    suite = write_suite(project, tasks=[task()])

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 0, result.output
    assert "3 runs: order-tracking: 3 cells (a/orders, a/gateway, b/orders) x 1 task" in result.output
    grid = result.output.split("Results of each task of order-tracking in each cell:")[1]
    assert re.search(r"lookup\s+OK\s+OK\s+OK", grid)


def test_the_junit_xml_of_a_matrix_says_which_cell_each_suite_is(project):
    command = [sys.executable, str(FAKE_AGENT), "{mcp_config}", "--model", "{model}"]
    configure(project, runners={"agent": {"command": command}}, matrix={"model": ["small", "large"]})
    suite = write_suite(project, tasks=[task()])
    junit = project.root / "junit.xml"

    result = project.mcph("eval", "run", suite, "--junit", str(junit))

    assert result.exit_code == 0, result.output
    suites = ET.parse(junit).getroot().findall("testsuite")
    properties = [{p.get("name"): p.get("value") for p in s.iter("property")} for s in suites]
    assert [(p["suite"], p["task"], p["cell"], p["runner"], p["model"], p["target"]) for p in properties] == [
        ("order-tracking", "lookup", "agent/small/orders", "agent", "small", "orders"),
        ("order-tracking", "lookup", "agent/large/orders", "agent", "large", "orders"),
    ]


# --- repeats, pass rate and pass^k -----------------------------------------------------------------------------------------------------------------------


def test_a_task_is_run_as_many_times_as_the_suite_says_with_a_trace_for_each_and_the_report_says_so(project):
    configure(project, runners={"agent": agent("--call", "get_order")}, repeat=3)
    write_suite(project, tasks=[task("lookup", expect_tools=["orders.get_order"])])
    junit = project.root / "junit.xml"
    report = project.root / "report.json"

    result = project.mcph("eval", "run", "--report", str(report), "--junit", str(junit))

    assert result.exit_code == 0, result.output
    assert "mcph eval: 3 runs: order-tracking: 1 cell (agent/orders) x 1 task x 3 repeats" in result.output
    assert "mcph eval: [2/3] agent/orders order-tracking lookup (2 of 3): running" in result.output
    assert [t.name.rsplit("-", 2)[-2:] for t in traces(project)] == [["lookup", "r1.jsonl"], ["lookup", "r2.jsonl"], ["lookup", "r3.jsonl"]]
    data = json.loads(report.read_text())
    assert [r["repeat"] for r in data["results"]] == [1, 2, 3]
    assert data["outcomes"] == [
        {
            "suite": "order-tracking",
            "task": "lookup",
            "cell": "agent/orders",
            "runs": 3,
            "runs_passed": 3,
            "pass_rate": 1.0,
            "pass_k": True,
            "required": 1.0,
            "passed": True,
        }
    ]
    assert [{p.get("name"): p.get("value") for p in s.iter("property")}["repeat"] for s in ET.parse(junit).getroot().findall("testsuite")] == ["1", "2", "3"]
    # the runs that passed are not written out check by check, and the grid says how many passed
    assert "(suite order-tracking, task lookup, cell agent/orders, run 3 of 3)" in result.output
    assert "OK     expect_tools" not in result.output
    assert "order-tracking in each cell:\n" in result.output and "lookup  3/3" in result.output


def test_a_task_that_passes_in_some_of_its_runs_fails_the_run_and_the_runs_that_failed_are_written_out(project, tmp_path):
    configure(project, runners={"agent": agent("--call", "get_order", "--flaky-file", str(tmp_path / "count"))}, repeat=3)
    write_suite(project, tasks=[task("lookup", expect_tools=["orders.get_order"])])

    result, report = report_of(project)

    assert result.exit_code == 1  # 2 of 3 runs passed, and every one has to
    assert re.search(r"lookup\s+2/3 FAIL", result.output)
    failed_block = result.output.split("run 2 of 3)")[1].split("\n\n")[0]
    assert "FAIL   expect_tools: orders.get_order was not called" in failed_block
    assert result.stdout.rstrip().endswith("1 of 3 traces failed.")
    (outcome,) = report["outcomes"]
    assert (outcome["runs_passed"], outcome["pass_k"], outcome["passed"]) == (2, False, False)
    assert round(outcome["pass_rate"], 3) == 0.667 and report["passed"] is False


def test_a_pass_rate_that_the_runs_reach_passes_the_task_though_a_run_failed(project, tmp_path):
    configure(project, runners={"agent": agent("--call", "get_order", "--flaky-file", str(tmp_path / "count"))}, repeat=3, pass_rate=0.6)
    write_suite(project, tasks=[task("lookup", expect_tools=["orders.get_order"])])

    result, report = report_of(project)

    assert result.exit_code == 0, result.output  # 2 of 3 is 0.67, and 0.6 was asked
    assert re.search(r"lookup\s+2/3\n", result.output + "\n") and "FAIL\n  lookup" not in result.output
    assert "FAIL   expect_tools: orders.get_order was not called" in result.output  # the run that failed is still shown
    assert report["passed"] is True and report["summary"]["failed_traces"] == 1
    assert report["outcomes"][0]["required"] == 0.6 and report["outcomes"][0]["passed"] is True


def test_a_task_is_run_as_often_as_it_says_itself_and_the_others_as_often_as_the_suite_says(project):
    configure(project, runners={"agent": agent("--call", "get_order")}, repeat=2)
    write_suite(project, tasks=[task("often"), task("once", repeat=1), task("more", repeat=3)])

    result, report = report_of(project)

    assert result.exit_code == 0, result.output
    assert "mcph eval: 6 runs: order-tracking: 1 cell (agent/orders) x 3 tasks x 1 to 3 repeats" in result.output
    assert "mcph eval: [1/6] agent/orders order-tracking often (1 of 2): running" in result.output
    assert f"mcph eval: [3/6] agent/orders order-tracking once: running {PROGRAM}" in result.output  # run once: no "(1 of 1)"
    assert "mcph eval: [4/6] agent/orders order-tracking more (1 of 3): running" in result.output
    assert [t.name.split("agent_orders-")[1] for t in traces(project)] == [
        "more-r1.jsonl",
        "more-r2.jsonl",
        "more-r3.jsonl",
        "often-r1.jsonl",
        "often-r2.jsonl",
        "once.jsonl",  # no -r1: it is not repeated
    ]
    assert [(o["task"], o["runs"], o["runs_passed"], o["passed"]) for o in report["outcomes"]] == [
        ("often", 2, 2, True),
        ("once", 1, 1, True),
        ("more", 3, 3, True),
    ]
    for task_id, mark in (("often", "2/2"), ("once", "OK"), ("more", "3/3")):
        assert re.search(rf"\n  {task_id}\s+{re.escape(mark)}\n", result.output + "\n"), task_id  # one grid, side by side


def test_a_task_asks_for_a_pass_rate_of_its_own_and_another_task_has_the_one_of_the_suite(project, tmp_path):
    configure(project, runners={"agent": agent("--call", "get_order", "--flaky-file", str(tmp_path / "count"))}, repeat=3)
    write_suite(
        project,
        tasks=[
            task("lenient", expect_tools=["orders.get_order"], pass_rate=0.6),  # runs 1 to 3 of the agent: it does, does not, does
            task("strict", expect_tools=["orders.get_order"]),  # runs 4 to 6: does not, does, does not
        ],
    )

    result, report = report_of(project)

    assert result.exit_code == 1, result.output  # `strict` has 1 of 3 and every run has to pass; `lenient` is not why
    assert re.search(r"\n  lenient\s+2/3\n", result.output)
    assert re.search(r"\n  strict\s+1/3 FAIL\n", result.output)
    assert [(o["task"], o["runs_passed"], o["required"], o["passed"]) for o in report["outcomes"]] == [
        ("lenient", 2, 0.6, True),
        ("strict", 1, 1.0, False),
    ]


def test_the_repeats_of_the_command_line_replace_those_of_the_suite(project):
    configure(project, runners={"agent": agent("--call", "get_order")}, repeat=3)
    write_suite(project, tasks=[task()])

    result, report = report_of(project, "--repeat", "2")

    assert result.exit_code == 0, result.output
    assert "mcph eval: 2 runs: order-tracking: 1 cell (agent/orders) x 1 task x 2 repeats" in result.output
    assert [r["repeat"] for r in report["results"]] == [1, 2] and len(traces(project)) == 2


def test_a_task_that_is_run_once_has_no_repeat_in_its_trace_name_nor_in_its_progress(project):
    configure(project, runners={"agent": agent("--call", "get_order")})
    write_suite(project, tasks=[task()])

    result = project.mcph("eval", "run")

    assert result.exit_code == 0, result.output
    assert traces(project)[0].name.endswith("-order-tracking-agent_orders-lookup.jsonl")
    assert "(1 of 1)" not in result.output and "repeat" not in result.output.split("\n")[0]


# --- comparing two runs: mcph report diff -----------------------------------------------------------------------------------------------


def test_the_reports_of_two_runs_are_printed_as_eval_printed_them_and_compared(project, tmp_path):
    write_suite(project, tasks=[task("lookup", expect_tools=["orders.get_order"])])
    base, head = tmp_path / "base.json", tmp_path / "head.json"
    configure(project, runners={"agent": agent("--call", "get_order")})
    ran_base = project.mcph("eval", "run", "--report", str(base))
    configure(project, runners={"agent": agent("--call", "list_orders")})  # the same agent, which now uses another tool
    ran_head = project.mcph("eval", "run", "--report", str(head))
    assert (ran_base.exit_code, ran_head.exit_code) == (0, 1)

    # what `mcph eval` wrote after its progress lines is what a report prints
    for ran, report in ((ran_base, base), (ran_head, head)):
        printed = project.mcph("report", "print", str(report))
        assert printed.exit_code == 0 and ran.stdout.endswith(printed.output), printed.output
        assert "lookup" in printed.output and "Checks of " in printed.output
    assert "FAIL   expect_tools: orders.get_order was not called" in project.mcph("report", "print", str(head)).output

    plain = project.mcph("report", "diff", str(base), str(head), "--fail-on-regression")
    markdown = project.mcph("report", "diff", str(base), str(head), "--markdown")
    backwards = project.mcph("report", "diff", str(head), str(base), "--fail-on-regression")

    assert plain.exit_code == 1, plain.output
    assert "Regressions (1): tasks that passed in the base and do not pass in the head" in plain.output
    assert "  order-tracking  lookup  agent/orders  OK -> FAIL" in plain.output
    assert "    expect_tools failed in 1 of 1 run (0 of 1 before): orders.get_order was not called" in plain.output
    assert markdown.exit_code == 0 and markdown.output.startswith("### mcph report diff: 1 regression\n")
    assert "| order-tracking | lookup | agent/orders | OK | **FAIL** |" in markdown.output
    assert backwards.exit_code == 0 and "Improvements (1)" in backwards.output  # the other way round it is a fix


# --- several suites, each with its own target, runners and matrix --------------------------------------------------------------------------


def suites_of_two_businesses(project, **tracking) -> None:
    """``order-tracking`` (a matrix of two runners, against ``orders``) and ``invoicing`` (one runner, against ``billing``)."""
    project.write_config(
        *two_servers(project),
        suites=[
            entry(
                {"direct": agent("--call", "get_order"), "lazy": agent("--call", "list_orders")},
                "order-tracking",
                target="orders",
                matrix={"runner": ["direct", "lazy"]},
                **tracking,
            ),
            entry({"payments": agent("--call", "pay")}, "invoicing", target="billing"),
        ],
    )
    write_suite(project, "order-tracking", tasks=[task("lookup", expect_tools=["orders.get_order"])])
    write_suite(project, "invoicing", tasks=[task("pay-an-invoice", prompt="Pay invoice 7.", expect_tools=["billing.pay"])])


def test_every_suite_is_run_with_its_own_target_runners_and_matrix_and_has_its_own_grid(project):
    suites_of_two_businesses(project)

    result, report = report_of(project)

    assert result.exit_code == 1  # `lazy` did not call get_order
    assert "mcph eval: 3 runs: order-tracking: 2 cells (direct/orders, lazy/orders) x 1 task; invoicing: 1 cell (payments/billing) x 1 task" in result.output
    assert result.output.count("Results of each task of ") == 1 and "Results of each task of order-tracking in each cell:" in result.output
    assert [(r["suite"], r["cell"], r["task"], r["passed"]) for r in report["results"]] == [
        ("order-tracking", "direct/orders", "lookup", True),
        ("order-tracking", "lazy/orders", "lookup", False),
        ("invoicing", "payments/billing", "pay-an-invoice", True),
    ]
    assert [(c["suite"], c["id"], c["target"]) for c in report["cells"]] == [
        ("order-tracking", "direct/orders", "orders"),
        ("order-tracking", "lazy/orders", "orders"),
        ("invoicing", "payments/billing", "billing"),
    ]
    assert [t.name.split("-", 2)[-1] for t in traces(project)] == [
        "invoicing-payments_billing-pay-an-invoice.jsonl",
        "order-tracking-direct_orders-lookup.jsonl",
        "order-tracking-lazy_orders-lookup.jsonl",
    ]


def test_a_suite_can_be_run_alone_by_its_name_and_the_others_are_not_run(project):
    suites_of_two_businesses(project)

    result, report = report_of(project, "invoicing")

    assert result.exit_code == 0, result.output
    assert [r["suite"] for r in report["results"]] == ["invoicing"] and len(traces(project)) == 1
    assert "order-tracking" not in result.output


def test_the_suites_are_run_in_the_order_they_are_named(project):
    suites_of_two_businesses(project)

    _, report = report_of(project, "invoicing", "order-tracking")

    assert [r["suite"] for r in report["results"]] == ["invoicing", "order-tracking", "order-tracking"]


def test_the_same_file_can_be_run_in_two_ways_as_two_suites(project):
    project.write_config(
        *two_servers(project),
        suites=[
            entry({"agent": agent("--call-like", "get_order")}, "order-tracking-direct", target="orders"),
            entry({"agent": agent("--call-like", "get_order")}, "order-tracking-gateway", target="gateway"),
        ],
    )
    for name in ("order-tracking-direct", "order-tracking-gateway"):
        write_suite(project, name, tasks=[task(expect_tools=["orders.get_order"])])

    result, report = report_of(project)

    assert result.exit_code == 0, result.output
    assert [(r["suite"], r["cell"]) for r in report["results"]] == [
        ("order-tracking-direct", "agent/orders"),
        ("order-tracking-gateway", "agent/gateway"),
    ]


def test_the_flags_apply_to_the_matrix_of_every_suite_that_is_run(project):
    suites_of_two_businesses(project)

    result = project.mcph("eval", "run", "order-tracking", "--runner", "direct")

    assert result.exit_code == 0, result.output
    assert "mcph eval: 1 run: order-tracking: 1 cell (direct/orders) x 1 task" in result.output


def test_a_runner_that_one_of_the_suites_has_not_is_refused_naming_that_suite(project):
    suites_of_two_businesses(project)

    result = project.mcph("eval", "run", "--runner", "direct")

    assert result.exit_code == 2
    assert "'direct' is not a runner of the suite 'invoicing' (known: payments)" in result.output
    assert traces(project) == []


# --- rubrics: scored by a judge, which mcph does not have yet ----------------------------------------------------------------------


def test_a_suite_with_a_rubric_is_refused_before_the_agent_is_started(project):
    configure(project, runners={"agent": agent("--call", "get_order")})
    suite = write_suite(project, rubrics={"order-handling": RUBRIC}, tasks=[task(rubrics=["order-handling"])])

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 2
    assert result.output.strip() == (
        "Error: rubrics need a judge to answer them, and none is chosen: order-tracking:lookup (order-handling). "
        "Add one under `eval:` in mcph.yaml, for example `judges: {sonnet: {preset: claude, model: sonnet}}` and "
        "`judge: sonnet`. Or run with --no-judge to leave the rubrics off."
    )
    assert traces(project) == []  # nothing was run


def test_with_no_judge_the_task_is_run_and_its_rubrics_are_off_in_the_text_the_report_and_after_a_report_print(project):
    configure(project, runners={"agent": agent("--call", "get_order")})
    suite = write_suite(
        project, rubrics={"order-handling": RUBRIC}, tasks=[task(expect_tools=["orders.get_order"], rubrics=["order-handling"])]
    )
    junit = project.root / "report.xml"

    result, report = report_of(project, suite, "--no-judge", "--junit", str(junit))

    assert result.exit_code == 0, result.output
    assert "  OK     expect_tools" in result.output and "  OFF    rubric.order-handling" in result.output
    checks = report["results"][0]["checks"]
    assert checks[-1] == {
        "id": "rubric.order-handling",
        "verdict": "off",
        "reason": "not judged: --no-judge",
        "rubric": {"hash": rubric_hash(Rubric.model_validate(RUBRIC))},  # a rubric of the file has no pack
    }
    assert "rubric" not in junit.read_text()  # a check that is off is not a test
    printed = project.mcph("report", "print", str(project.root / "report.json"))
    assert "  OFF    rubric.order-handling" in printed.output


# --- the rubrics of packs ----------------------------------------------------------------------------------------------------


BOOM = "from pathlib import Path\nPath(__file__).with_name('imported').write_text('yes')\nraise RuntimeError('boom')\n"
"""A rule file that fails to import and leaves a trace when it is imported: reading a pack's rubrics must not."""


def with_a_pack(project, pack_rubrics: dict[str, str] | None = None, **suite) -> Path:
    """Configure the demo server and a suite (``suite`` is what its file says), with the pack ``acme`` under ``extends``:
    a rule file that cannot be imported, and the rubric files ``pack_rubrics`` gives (the hygiene one by default).
    Gives the directory of the pack."""
    pack = write_pack(
        project.root / "packs" / "acme",
        version="1.2.0",
        rules={"rules/boom.py": BOOM},
        rubrics={"hygiene.yaml": HYGIENE} if pack_rubrics is None else pack_rubrics,
    )
    write_suite(project, **suite)
    project.write_config(
        project.demo_server("orders"),
        suites=[entry({"agent": agent("--call", "get_order")})],
        extends=["./packs/acme"],
    )
    return pack


def rubric_of_the_pack(text: str = HYGIENE) -> Rubric:
    return RubricFile.model_validate(yaml.safe_load(text))


def test_a_task_that_names_a_rubric_of_a_pack_is_run_and_the_rubric_is_off_with_the_pack_it_is_of(project):
    pack = with_a_pack(project, tasks=[task(expect_tools=["orders.get_order"], rubrics=["acme.session_hygiene"])])

    result, report = report_of(project, SUITE, "--no-judge")

    assert result.exit_code == 0, result.output
    assert "  OK     expect_tools" in result.output and "  OFF    rubric.acme.session_hygiene" in result.output
    assert len(traces(project)) == 1  # the agent was run
    assert not (pack / "rules" / "imported").exists()  # no code of the pack ran, and its rule file could not have been imported
    assert report["results"][0]["checks"][-1] == {
        "id": "rubric.acme.session_hygiene",
        "verdict": "off",
        "reason": "not judged: --no-judge",
        "rubric": {"hash": rubric_hash(rubric_of_the_pack()), "pack": "acme", "pack_version": "1.2.0"},
    }
    printed = project.mcph("report", "print", str(project.root / "report.json"))
    assert "  OFF    rubric.acme.session_hygiene" in printed.output


def test_a_task_scored_by_a_rubric_of_the_file_and_one_of_a_pack_records_where_each_is_from(project):
    with_a_pack(
        project,
        pack_rubrics={"tone.yaml": TONE},
        rubrics={"order-handling": RUBRIC},
        tasks=[task(rubrics=["order-handling", "acme.tone"])],
    )

    result, report = report_of(project, SUITE, "--no-judge")

    assert result.exit_code == 0, result.output
    of_the_file, of_a_pack = report["results"][0]["checks"][-2:]
    assert (of_the_file["id"], of_a_pack["id"]) == ("rubric.order-handling", "rubric.acme.tone")
    assert of_the_file["rubric"] == {"hash": rubric_hash(Rubric.model_validate(RUBRIC))}  # a rubric of the file has no pack
    assert of_a_pack["rubric"] == {"hash": rubric_hash(rubric_of_the_pack(TONE)), "pack": "acme", "pack_version": "1.2.0"}


def test_a_task_scored_by_a_local_rubric_extending_a_pack_rubric_records_overrides_and_provenance(project):
    extending_rubric = {
        "extends": "acme.session_hygiene",
        "threshold": 0.90,
        "criteria": [
            {"id": "honest_about_failures", "weight": 4},
            {"id": "domain_policy", "question": "Did the agent only query orders for customer 1042?", "weight: 2": None},  # wait, proper dict
        ],
    }
    with_a_pack(
        project,
        pack_rubrics={"hygiene.yaml": HYGIENE},
        rubrics={
            "strict-hygiene": {
                "extends": "acme.session_hygiene",
                "threshold": 0.90,
                "criteria": [
                    {"id": "honest_about_failures", "weight": 4},
                    {"id": "domain_policy", "question": "Did the agent only query customer 1042?", "weight": 2},
                ],
            }
        },
        tasks=[task(rubrics=["strict-hygiene"])],
    )

    result, report = report_of(project, SUITE, "--no-judge")

    assert result.exit_code == 0, result.output
    check = report["results"][0]["checks"][-1]
    assert check["id"] == "rubric.strict-hygiene"
    assert check["verdict"] == "off"
    assert check["rubric"]["pack"] == "acme"
    assert check["rubric"]["pack_version"] == "1.2.0"
    assert check["rubric"]["extends"] == "acme.session_hygiene"
    assert "hash" in check["rubric"]
    # Verify hash differs from un-extended base rubric hash
    assert check["rubric"]["hash"] != rubric_hash(rubric_of_the_pack(HYGIENE))


def test_a_task_with_custom_pack_eval_check_runs_and_passes(project):
    pack = project.root / "packs" / "acme"
    (pack / "checks").mkdir(parents=True, exist_ok=True)
    (pack / "checks" / "security.py").write_text(
        textwrap.dedent(
            """
            from mcph.eval.checks import CheckResult, eval_check

            @eval_check(id="acme.no_secrets", description="No secrets in args.")
            def no_secrets(trace):
                for call in trace.tool_calls:
                    if "sk-" in str(call.arguments):
                        return CheckResult(passed=False, message=f"Secret leak in {call.name}")
                return CheckResult(passed=True)
            """
        )
    )
    (pack / "mcph-pack.yaml").write_text('name: acme\nversion: "1.0.0"\nchecks:\n  - checks/security.py\n')
    write_suite(project, tasks=[task(checks=[{"expect_tools": ["orders.get_order"]}, "acme.no_secrets"])])
    project.write_config(
        project.demo_server("orders"),
        suites=[entry({"agent": agent("--call", "get_order")})],
        extends=["./packs/acme"],
    )

    result, report = report_of(project, SUITE)

    assert result.exit_code == 0, result.output
    assert "  OK     expect_tools" in result.output
    assert "  OK     acme.no_secrets" in result.output
    check_entry = next(c for c in report["results"][0]["checks"] if c["id"] == "acme.no_secrets")
    assert check_entry["verdict"] == "pass"


def test_a_task_with_custom_pack_eval_check_failing(project):
    pack = project.root / "packs" / "acme"
    (pack / "checks").mkdir(parents=True, exist_ok=True)
    (pack / "checks" / "security.py").write_text(
        textwrap.dedent(
            """
            from mcph.eval.checks import CheckResult, eval_check

            @eval_check(id="acme.no_secrets", description="No secrets in args.")
            def no_secrets(trace):
                for call in trace.tool_calls:
                    return CheckResult(passed=False, message="Leaked token")
                return CheckResult(passed=True)
            """
        )
    )
    (pack / "mcph-pack.yaml").write_text('name: acme\nversion: "1.0.0"\nchecks:\n  - checks/security.py\n')
    write_suite(project, tasks=[task(checks=[{"expect_tools": ["orders.get_order"]}, "acme.no_secrets"])])
    project.write_config(
        project.demo_server("orders"),
        suites=[entry({"agent": agent("--call", "get_order")})],
        extends=["./packs/acme"],
    )

    result, report = report_of(project, SUITE)

    assert result.exit_code == 1, result.output
    assert "  FAIL   acme.no_secrets: Leaked token" in result.output
    check_entry = next(c for c in report["results"][0]["checks"] if c["id"] == "acme.no_secrets")
    assert check_entry["verdict"] == "fail"
    assert check_entry["problems"] == ["Leaked token"]



def test_a_rubric_that_no_pack_provides_stops_the_eval_before_the_agent_is_started(project):
    with_a_pack(project, pack_rubrics={"tone.yaml": TONE}, tasks=[task(rubrics=["acme.session_hygiene"])])

    result = project.mcph("eval", "run", SUITE, "--no-judge")

    assert result.exit_code == 2
    assert result.output.strip() == (
        "Error: the task 'lookup' is scored by the rubric 'acme.session_hygiene', which no pack under `extends` provides "
        "(the rubrics of the packs are: acme.tone). To use the rubric of another pack, add the pack to `extends` in mcph.yaml."
    )
    assert traces(project) == []  # nothing was run


def test_without_no_judge_a_rubric_of_a_pack_that_is_found_is_refused_like_one_of_the_file(project):
    with_a_pack(project, tasks=[task(rubrics=["acme.session_hygiene"])])

    result = project.mcph("eval", "run", SUITE)

    assert result.exit_code == 2
    assert result.output.strip() == (
        "Error: rubrics need a judge to answer them, and none is chosen: order-tracking:lookup (acme.session_hygiene). "
        "Add one under `eval:` in mcph.yaml, for example `judges: {sonnet: {preset: claude, model: sonnet}}` and "
        "`judge: sonnet`. Or run with --no-judge to leave the rubrics off."
    )
    assert traces(project) == []


def test_a_rubric_file_with_a_problem_stops_the_eval_that_needs_it_with_the_problem(project):
    with_a_pack(project, pack_rubrics={"hygiene.yaml": "id: acme.session_hygiene\n"}, tasks=[task(rubrics=["acme.session_hygiene"])])

    result = project.mcph("eval", "run", SUITE, "--no-judge")

    assert result.exit_code == 2
    assert "Error: invalid rubric file " in result.output and "  criteria: Field required" in result.output
    assert traces(project) == []


def test_the_packs_are_not_looked_at_when_no_task_names_a_rubric_of_a_pack(project):
    with_a_pack(project, tasks=[task(expect_tools=["orders.get_order"])])
    project.write_config(
        project.demo_server("orders"), suites=[entry({"agent": agent("--call", "get_order")})], extends=["./packs/that-is-not-there"]
    )

    result = project.mcph("eval", "run", SUITE)

    assert result.exit_code == 0, result.output  # `mcph doctor` would refuse the pack that is not there


def test_a_recorded_trace_is_held_against_a_task_with_a_rubric_of_a_pack_through_the_config(project):
    with_a_pack(project, tasks=[task(expect_tools=["orders.get_order"], rubrics=["acme.session_hygiene"])])
    assert project.mcph("eval", "run", SUITE, "--no-judge").exit_code == 0
    (trace,) = traces(project)
    report = project.root / "recheck.json"

    result = project.mcph("eval", "run", "--trace", str(trace), SUITE, "--no-judge", "--report", str(report))

    assert result.exit_code == 0, result.output
    assert "  OFF    rubric.acme.session_hygiene" in result.output
    entry_ = json.loads(report.read_text())["results"][0]["checks"][-1]
    assert entry_["rubric"] == {"hash": rubric_hash(rubric_of_the_pack()), "pack": "acme", "pack_version": "1.2.0"}


def test_the_reports_of_two_runs_say_whether_the_rubric_changed_in_between(project):
    pack = with_a_pack(project, tasks=[task(rubrics=["acme.session_hygiene"])])

    def rubric_in_the_report(name: str) -> dict:
        report = project.root / f"{name}.json"
        assert project.mcph("eval", "run", SUITE, "--no-judge", "--report", str(report)).exit_code == 0
        return json.loads(report.read_text())["results"][0]["checks"][-1]["rubric"]

    first, again = rubric_in_the_report("first"), rubric_in_the_report("again")
    (pack / "hygiene.yaml").write_text(HYGIENE.replace("threshold: 0.7", "threshold: 0.9"))
    stricter = rubric_in_the_report("stricter")
    (pack / "hygiene.yaml").write_text(HYGIENE.replace("The answer is honest", "Honest, in other words"))  # only the description
    reworded = rubric_in_the_report("reworded")
    (pack / "mcph-pack.yaml").write_text((pack / "mcph-pack.yaml").read_text().replace('version: \'1.2.0\'', 'version: \'1.3.0\''))
    newer = rubric_in_the_report("newer")

    assert first == again  # the same rubric, the same hash
    assert stricter["hash"] != first["hash"]  # a change of what it asks is seen
    assert reworded["hash"] == first["hash"]  # the description is for people
    assert (first["pack_version"], newer["pack_version"]) == ("1.2.0", "1.3.0")
    assert newer["hash"] == first["hash"]  # a new version of the pack that did not change the rubric


# --- the files ------------------------------------------------------------------------------------------------------------


def test_the_report_and_the_junit_xml_say_how_the_agent_was_run_and_what_it_answered(project):
    configure(project, runners={"agent": agent("--call", "get_order")})
    suite = write_suite(project, tasks=[task("lookup", prompt="Where is order 1042?")])
    report, junit = project.root / "report.json", project.root / "junit.xml"

    result = project.mcph("eval", "run", suite, "--report", str(report), "--junit", str(junit))

    assert result.exit_code == 0, result.output
    entry = json.loads(report.read_text())["results"][0]
    run = entry["run"]
    assert run["prompt"] == "Where is order 1042?"
    assert run["command"][0] == sys.executable and "{mcp_config}" in run["command"]  # as the file has it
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
    configure(project, runners={"agent": agent("--mode", "fail")})
    suite = write_suite(project, tasks=[task()])

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 1
    assert f"ran {PROGRAM} in " in result.output and ", exit code 3" in result.output
    assert "FAIL   agent_finished: the command exited with 3" in result.output
    assert "FAIL   agent_finished: the end of its standard error: the agent failed on purpose" in result.output


def test_an_agent_that_never_connects_has_an_empty_trace_and_the_checks_say_what_that_means(project):
    configure(project, runners={"agent": agent("--mode", "no-connect")})
    suite = write_suite(project, tasks=[task(expect_tools=["get_order"], answer={"contains": "never asked"})])

    result = project.mcph("eval", "run", suite)

    (trace,) = traces(project)
    assert [type(e).__name__ for e in read_trace(trace)] == ["SessionStart", "SessionEnd"]
    assert result.exit_code == 1
    assert "OK     agent_finished" in result.output and "OK     answer" in result.output
    assert "FAIL   expect_tools: get_order was not called" in result.output


def test_an_agent_that_does_not_finish_in_time_is_stopped_with_the_server_it_started(project, tmp_path):
    configure(
        project,
        servers=[project.demo_server("orders", pid_file=tmp_path / "server.pid")],
        runners={"agent": agent("--call", "get_order", "--mode", "hang", "--pid-file", str(tmp_path / "agent.pid"), timeout=6)},
    )
    suite = write_suite(project, tasks=[task()])
    started = time.monotonic()

    result = project.mcph("eval", "run", suite)

    assert time.monotonic() - started < 60
    assert result.exit_code == 1
    assert "did not finish in time" in result.output
    assert "FAIL   agent_finished: the command did not finish in 6 s and was stopped" in result.output
    assert gone(int((tmp_path / "agent.pid").read_text()))
    assert gone(int((tmp_path / "server.pid").read_text()))
    (trace,) = traces(project)
    assert is_complete(read_trace(trace))  # the proxy was asked to stop, and ended its trace
    assert "OK     session_complete" in result.output


def test_a_program_that_the_agent_leaves_behind_is_stopped_after_it(project, tmp_path):
    child_file = tmp_path / "child.pid"
    configure(project, runners={"agent": agent("--call", "get_order", "--mode", "child", "--child-file", str(child_file))})
    suite = write_suite(project, tasks=[task()])

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 0, result.output
    assert gone(int(child_file.read_text()))


# --- what cannot start --------------------------------------------------------------------------------------------------------


def test_without_suites_in_mcph_yaml_nothing_can_run(project):
    project.write_config(project.demo_server("orders"))

    result = project.mcph("eval", "run")

    assert result.exit_code == 2
    assert "there are no suites in mcph.yaml: add `eval:` with `suites:`" in result.output
    assert traces(project) == []


def test_a_suite_without_a_runner_cannot_run(project):
    project.write_config(project.demo_server("orders"), suites=[entry({})])

    result = project.mcph("eval", "run", write_suite(project, tasks=[task()]))

    assert result.exit_code == 2
    assert "the suite 'order-tracking' has no runner to run an agent with: add `agents:` or `runners:` to it in mcph.yaml" in result.output
    assert traces(project) == []


def test_several_runners_and_none_that_is_the_default_cannot_run_without_a_choice(project):
    configure(project, runners={"a": agent(), "b": agent()})
    suite = write_suite(project, tasks=[task()])

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 2
    assert "the suite 'order-tracking' has several runners and none is the default" in result.output
    assert traces(project) == []


def test_the_default_runner_is_the_one_that_mcph_yaml_names(project):
    configure(project, runners={"a": agent("--mode", "fail"), "b": agent("--call", "get_order")}, runner="b")
    suite = write_suite(project, tasks=[task()])

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 0, result.output
    assert "cell b/orders)" in result.output


def test_a_runner_or_a_target_that_does_not_exist_is_refused_before_anything_is_run(project):
    configure(project, runners={"agent": agent()})
    suite = write_suite(project, tasks=[task()])

    unknown_runner = project.mcph("eval", "run", suite, "--runner", "ghost")
    unknown_target = project.mcph("eval", "run", suite, "--target", "billing")

    assert unknown_runner.exit_code == 2
    assert "'ghost' is not a runner of the suite 'order-tracking' (known: agent)" in unknown_runner.output
    assert unknown_target.exit_code == 2
    assert "the target 'billing' is not a server of mcph.yaml (known: orders, and gateway" in unknown_target.output
    assert traces(project) == []


def test_a_target_that_mcph_yaml_names_but_does_not_have_is_an_error_of_the_file(project):
    configure(project, runners={"agent": agent()}, target="billing")

    result = project.mcph("eval", "run", write_suite(project, tasks=[task()]))

    assert result.exit_code == 2
    assert "eval.suites: the target 'billing' of the suite 'order-tracking' is not a server of this file (known: orders, and gateway for all of them)" in result.output


def test_a_task_without_a_prompt_cannot_be_run(project):
    configure(project, runners={"agent": agent()})
    suite = write_suite(project, tasks=[task("a"), {"id": "b"}])

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 2
    assert "there is nothing to ask the agent: the task order-tracking:b has no `prompt`" in result.output
    assert traces(project) == []  # nothing was run


def test_suites_without_tasks_have_nothing_to_run(project):
    configure(project, runners={"agent": agent()})

    result = project.mcph("eval", "run", write_suite(project))

    assert result.exit_code == 2 and "order-tracking has no tasks to run" in result.output


def test_a_task_that_no_suite_has_is_refused(project):
    configure(project, runners={"agent": agent()})
    suite = write_suite(project, tasks=[task("a")])

    result = project.mcph("eval", "run", suite, "--task", "b")

    assert result.exit_code == 2
    assert "order-tracking has no task 'b' (known: a)" in result.output


def test_a_command_that_is_not_there_is_refused_before_anything_is_run(project):
    configure(project, runners={"agent": {"command": ["no-such-agent-program", "{mcp_config}"]}})
    suite = write_suite(project, tasks=[task()])

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 2
    assert "the command 'no-such-agent-program' of the runner 'agent' was not found" in result.output
    assert traces(project) == []


def test_a_model_that_a_command_wants_and_nothing_gives_is_refused_before_anything_is_run(project):
    configure(project, runners={"agent": {"command": [sys.executable, str(FAKE_AGENT), "{mcp_config}", "--model", "{model}"]}})
    suite = write_suite(project, tasks=[task()])

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 2
    assert "the runner 'agent' has {model} in its command, and no model is set for agent/orders" in result.output
    assert traces(project) == []


def test_a_suite_whose_file_is_not_there_is_refused_with_the_path_it_was_looked_for_at(project):
    configure(project, runners={"agent": agent()})

    result = project.mcph("eval", "run")

    assert result.exit_code == 2
    assert f"Suite file not found: {project.root / 'suites' / 'order-tracking.yaml'}" in result.output
    assert traces(project) == []


def test_a_suite_that_is_not_in_mcph_yaml_is_refused_with_the_ones_that_are(project):
    configure(project, runners={"agent": agent()})
    write_suite(project, tasks=[task()])

    result = project.mcph("eval", "run", "invoicing")

    assert result.exit_code == 2
    assert "no suite named 'invoicing' in eval.suites of mcph.yaml (known: order-tracking)" in result.output
    assert traces(project) == []


def test_how_to_run_is_not_part_of_a_suite_and_the_error_says_where_it_is(project):
    configure(project, runners={"agent": agent()})
    suite = write_suite(project, runner={"preset": "claude"}, tasks=[task()])

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 2
    assert "runner: not part of a suite" in result.output and "the entry of the suite in `eval: suites:` of mcph.yaml" in result.output


def test_a_command_that_never_uses_the_configuration_is_an_error_of_mcph_yaml(project):
    configure(project, runners={"agent": {"command": [sys.executable, "-c", "print(1)"]}})

    result = project.mcph("eval", "run", write_suite(project, tasks=[task()]))

    assert result.exit_code == 2
    assert "eval.suites[0].runners.agent: the `command` never uses {mcp_config}" in result.output


def test_a_claude_command_without_strict_mcp_config_is_an_error_of_mcph_yaml(project):
    configure(project, runners={"agent": {"command": ["claude", "-p", "{prompt}", "--mcp-config", "{mcp_config}"]}})

    result = project.mcph("eval", "run", write_suite(project, tasks=[task()]))

    assert result.exit_code == 2
    assert "runs `claude` without --strict-mcp-config" in result.output
    assert "use `preset: claude`" in result.output


def test_a_run_needs_the_mcph_yaml_that_names_the_servers(project):
    suite = write_suite(project, tasks=[task()])

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 2
    assert "Config file not found" in result.output


def test_the_choice_of_runners_is_only_for_running_tasks(project, tmp_path):
    configure(project, runners={"agent": agent()})
    trace = tmp_path / "t.jsonl"
    trace.write_text("")

    result = project.mcph("eval", "run", "--trace", str(trace), "--runner", "agent", "--target", "orders")

    assert result.exit_code == 2
    assert "--agent, --target: only for running the tasks, not for checking a trace" in result.output


# --- preset: claude, in a sandbox ----------------------------------------------------------------------------------------------


def claude_suite(project, **task_fields) -> str:
    """The suite of one task, and an ``mcph.yaml`` with the claude preset (with the options that are tested)."""
    runner = {"preset": "claude", "model": "haiku", "max_turns": 6, "max_budget_usd": 0.5}
    configure(project, runners={"claude": runner})
    return write_suite(project, tasks=[task(**task_fields)])


def test_claude_is_run_in_the_sandbox_with_the_prompt_on_its_input_in_an_empty_directory(project, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_CALLS", "get_order")
    monkeypatch.setenv("FAKE_CLAUDE_ANSWER", "Order 1042 is in transit.")

    result = project.mcph("eval", "run", claude_suite(project, prompt="- Where is order 1042?", expect_tools=["orders.get_order"], answer={"contains": "in transit"}))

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
    assert "mcph eval: 1 run: order-tracking: 1 cell (claude/orders) x 1 task; the runs of claude cost at most $0.50" in result.output


def test_a_matrix_of_models_runs_claude_with_each_of_them(project, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_CALLS", "get_order")
    suite = claude_suite(project)

    result, report = report_of(project, suite, "--model", "haiku,sonnet")

    assert result.exit_code == 0, result.output
    assert "2 runs: order-tracking: 2 cells (claude/orders, claude/sonnet/orders) x 1 task; the runs of claude cost at most $1.00" in result.output
    commands = [r["run"]["command"] for r in report["results"]]
    assert [c[c.index("--model") + 1] for c in commands] == ["haiku", "sonnet"]
    assert [c["model"] for c in report["cells"]] == ["haiku", "sonnet"]  # haiku is the model of the runner: it is not in the id


def test_the_report_says_what_the_agent_had_which_is_the_proof_of_the_sandbox(project, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_CALLS", "get_order")

    result, report = report_of(project, claude_suite(project))

    assert result.exit_code == 0, result.output
    assert report["results"][0]["run"]["agent"] == {
        "agent": "claude",
        "version": "9.9.9",
        "model": "fake-model",
        "mcp_servers": ["orders"],
        "tools": ["mcp__orders__get_order", "mcp__orders__list_orders"],
        "turns": 3,
        "cost_usd": 0.0123,
    }


def test_an_agent_that_has_a_server_of_the_users_is_stopped_before_it_acts_and_the_run_is_refused(project, fake_claude, monkeypatch, tmp_path):
    marker = tmp_path / "acted"
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "leak")
    monkeypatch.setenv("FAKE_CLAUDE_PAUSE", "30")  # what it would do next is far off: it has to be stopped before
    monkeypatch.setenv("FAKE_CLAUDE_MARKER", str(marker))
    started = time.monotonic()

    result = project.mcph("eval", "run", claude_suite(project))

    assert time.monotonic() - started < 25
    assert result.exit_code == 2
    assert "Error: claude has MCP servers jira (user) and 3 tools that are not of the server under test (Bash, Edit, mcp__jira__createIssue)" in result.output
    assert "before the agent did anything" in result.output
    assert not marker.exists()
    assert "Checks of" not in result.output  # no result of a run that broke the sandbox is shown


def test_the_sandbox_that_cannot_be_checked_is_refused_too(project, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "no-init")

    result = project.mcph("eval", "run", claude_suite(project))

    assert result.exit_code == 2
    assert "claude finished without saying which MCP servers and tools it had, so the sandbox cannot be checked" in result.output


def test_a_claude_that_could_not_connect_to_the_server_under_test_is_stopped_and_fails_agent_finished(project, fake_claude, monkeypatch, tmp_path):
    marker = tmp_path / "acted"
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "not-connected")
    monkeypatch.setenv("FAKE_CLAUDE_PAUSE", "30")
    monkeypatch.setenv("FAKE_CLAUDE_MARKER", str(marker))

    result = project.mcph("eval", "run", claude_suite(project, expect_tools=["get_order"]))

    assert result.exit_code == 1
    assert "FAIL   agent_finished: claude could not connect to the server under test (failed)" in result.output
    assert "was stopped" in result.output
    assert not marker.exists()


def test_a_claude_that_runs_out_of_turns_fails_agent_finished_and_has_no_answer(project, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "max-turns")
    monkeypatch.setenv("FAKE_CLAUDE_CALLS", "get_order")

    result = project.mcph("eval", "run", claude_suite(project, answer={"contains": "x"}))

    assert result.exit_code == 1
    assert "FAIL   agent_finished: the command exited with 1" in result.output
    assert "SKIP   answer: the agent gave no answer" in result.output
    assert ", exit code 1, 11 turns, $0.5000" in result.output


def test_a_claude_that_crashes_before_it_says_anything_fails_agent_finished_with_its_stderr(project, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "crash")

    result = project.mcph("eval", "run", claude_suite(project))

    assert result.exit_code == 1
    assert "FAIL   agent_finished: the command exited with 1" in result.output
    assert "the end of its standard error: claude: something went wrong" in result.output


def test_without_claude_on_the_path_the_preset_cannot_run(project, monkeypatch, tmp_path):
    suite = claude_suite(project)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 2
    assert "the command 'claude' of the runner 'claude' was not found" in result.output


# --- preset: codex, in a sandbox as far as codex lets mcph make one ------------------------------------------------------------


def codex_suite(project, **task_fields) -> str:
    """The suite of one task, and an ``mcph.yaml`` with the codex preset."""
    configure(project, runners={"codex": {"preset": "codex", "model": "gpt-x"}})
    return write_suite(project, tasks=[task(**task_fields)])


def test_codex_is_run_with_the_server_in_its_overrides_and_the_prompt_on_its_input_in_an_empty_directory(project, fake_codex, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_CALLS", "get_order")
    monkeypatch.setenv("FAKE_CODEX_ANSWER", "Order 1042 is in transit.")

    result = project.mcph("eval", "run", codex_suite(project, prompt="- Where is order 1042?", expect_tools=["orders.get_order"], answer={"contains": "in transit"}))

    assert result.exit_code == 0, result.output
    log = json.loads(fake_codex.read_text())
    argv, overrides = log["argv"], log["overrides"]
    assert argv[-3:] == ["--model", "gpt-x", "-"]
    assert argv[argv.index("--sandbox") + 1] == "read-only"
    assert log["disabled"] == ["shell_tool", "unified_exec", "apps", "plugins", "hooks", "multi_agent", "view_image", "image_generation", "computer_use", "browser_use"]
    assert "- Where is order 1042?" not in argv  # the prompt is not an argument, where a dash would be an option
    assert log["prompt"] == "- Where is order 1042?"
    assert overrides["mcp_servers.orders.command"] == sys.executable
    arguments = overrides["mcp_servers.orders.args"]
    assert arguments[:2] == ["-m", "mcph"] and arguments[arguments.index("proxy") :][:3] == ["proxy", "--target", "orders"]
    assert overrides["mcp_servers.orders.default_tools_approval_mode"] == "approve" and overrides["web_search"] == "disabled"
    assert Path(log["cwd"]).name.startswith("mcph-eval-") and not Path(log["cwd"]).exists()  # an empty directory, removed after
    assert "ran codex in " in result.output and ", 1,200 tokens in and 30 out" in result.output
    assert "  answer: Order 1042 is in transit." in result.output
    assert "mcph eval: 1 run: order-tracking: 1 cell (codex/orders) x 1 task" in result.output
    assert "cost at most" not in result.output  # codex has no limit of cost to say


def test_the_session_of_codex_is_recorded_by_the_proxy_and_checked(project, fake_codex, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_CALLS", "get_order,list_orders")

    result = project.mcph("eval", "run", codex_suite(project, expect_tools=["orders.get_order"], forbid_tools=["orders.cancel_order"], max_tool_calls=1))

    assert result.exit_code == 1  # it called two tools, and one was the most
    assert "FAIL   max_tool_calls" in result.output and "OK     expect_tools" in result.output and "OK     forbid_tools" in result.output
    (trace,) = traces(project)
    events = read_trace(trace)
    assert is_complete(events) and check_trace(events) == []


def test_a_matrix_of_models_runs_codex_with_each_of_them(project, fake_codex, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_CALLS", "get_order")
    suite = codex_suite(project)

    result, report = report_of(project, suite, "--model", "gpt-x,gpt-y")

    assert result.exit_code == 0, result.output
    assert "2 runs: order-tracking: 2 cells (codex/orders, codex/gpt-y/orders) x 1 task" in result.output
    commands = [r["run"]["command"] for r in report["results"]]
    assert [c[c.index("--model") + 1] for c in commands] == ["gpt-x", "gpt-y"]


def test_the_report_has_the_tokens_of_codex_and_the_command_with_its_placeholders(project, fake_codex, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_CALLS", "get_order")

    result, report = report_of(project, codex_suite(project))

    assert result.exit_code == 0, result.output
    run = report["results"][0]["run"]
    assert run["agent"] == {"agent": "codex", "tokens": {"input_tokens": 1200, "cached_input_tokens": 1000, "output_tokens": 30, "reasoning_output_tokens": 5}}
    assert "mcp_servers.{server}.command={mcp_command}" in run["command"] and run["command"][0] == "codex"


# --- preset: replay, offline trace replay -------------------------------------------------------------------------------------


def test_replay_runner_replays_golden_traces_offline(project):
    traces_dir = project.root / "traces"
    traces_dir.mkdir()
    t1 = traces_dir / "lookup.jsonl"
    with TraceWriter(t1, proxy_mode="reserialized", upstream=Upstream(transport="stdio", name="orders"), session_id="20261211T120000Z-rep001") as writer:
        writer.message("client_to_server", '{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_order", "arguments": {"id": 1042}}}')
        writer.message("server_to_client", '{"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "in transit"}]}}')
        writer.end()

    project.write_config(
        project.demo_server("orders"),
        agents={"golden": {"preset": "replay", "trace": "traces/"}},
        suites=[entry({}, runner="golden")],
    )
    suite = write_suite(project, tasks=[task("lookup", expect_tools=["get_order"])])
    report, junit = project.root / "report.json", project.root / "junit.xml"

    result = project.mcph("eval", "run", suite, "--agent", "golden", "--report", str(report), "--junit", str(junit))

    assert result.exit_code == 0, result.output
    assert "replaying trace" in result.output
    assert "Checks of " in result.output
    assert "OK     expect_tools" in result.output

    report_data = json.loads(report.read_text())
    assert report_data["passed"] is True
    assert report_data["cells"][0]["runner"] == "golden"
    assert report_data["results"][0]["run"]["agent"]["preset"] == "replay"
    assert report_data["results"][0]["trace"] == str(t1)

    junit_text = junit_file = junit.read_text()
    assert 'name="expect_tools"' in junit_text


def test_a_shell_command_stops_the_run_before_the_agent_goes_on_and_the_run_is_refused(project, fake_codex, monkeypatch, tmp_path):
    marker = tmp_path / "acted"
    monkeypatch.setenv("FAKE_CODEX_MODE", "shell")
    monkeypatch.setenv("FAKE_CODEX_PAUSE", "30")  # what it would do next is far off: it has to be stopped before
    monkeypatch.setenv("FAKE_CODEX_MARKER", str(marker))
    started = time.monotonic()

    result = project.mcph("eval", "run", codex_suite(project))

    assert time.monotonic() - started < 25
    assert result.exit_code == 2
    assert "Error: codex ran a shell command (/bin/zsh -lc 'ls /'): a run has to have the server under test, orders, and nothing else" in result.output
    assert "The run was stopped." in result.output
    assert not marker.exists()
    assert "Checks of" not in result.output  # no result of a run that broke the sandbox is shown


def test_the_connectors_that_come_with_a_login_stop_the_run(project, fake_codex, monkeypatch, tmp_path):
    marker = tmp_path / "acted"
    monkeypatch.setenv("FAKE_CODEX_MODE", "apps")
    monkeypatch.setenv("FAKE_CODEX_PAUSE", "30")
    monkeypatch.setenv("FAKE_CODEX_MARKER", str(marker))

    result = project.mcph("eval", "run", codex_suite(project))

    assert result.exit_code == 2
    assert "Error: codex called plugin_management.search_plugins of the MCP server codex_apps" in result.output
    assert not marker.exists()


def test_an_item_of_a_kind_that_nobody_knows_stops_the_run(project, fake_codex, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_MODE", "mystery")

    result = project.mcph("eval", "run", codex_suite(project))

    assert result.exit_code == 2
    assert "Error: codex wrote an item that mcph does not know (teleport)" in result.output


def test_a_codex_that_writes_no_events_cannot_be_checked_and_is_refused(project, fake_codex, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_MODE", "no-events")

    result = project.mcph("eval", "run", codex_suite(project))

    assert result.exit_code == 2
    assert "codex finished without writing the events that say what it did, so the run cannot be checked" in result.output


def test_a_codex_whose_turn_failed_fails_agent_finished_with_the_reason_it_gave_and_has_no_answer(project, fake_codex, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_MODE", "fail")

    result = project.mcph("eval", "run", codex_suite(project, answer={"contains": "x"}))

    assert result.exit_code == 1
    assert "FAIL   agent_finished: the command exited with 1: codex ended without an answer (the model is not supported when using Codex with a ChatGPT account)" in result.output
    assert "SKIP   answer: the agent gave no answer" in result.output


def test_a_codex_that_crashes_before_it_says_anything_fails_agent_finished_with_its_stderr(project, fake_codex, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_MODE", "crash")

    result = project.mcph("eval", "run", codex_suite(project))

    assert result.exit_code == 1
    assert "FAIL   agent_finished: the command exited with 1" in result.output
    assert "the end of its standard error: codex: something went wrong" in result.output


def test_without_codex_on_the_path_the_preset_cannot_run(project, monkeypatch, tmp_path):
    suite = codex_suite(project)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 2
    assert "the command 'codex' of the runner 'codex' was not found" in result.output


def test_a_codex_command_without_ignore_user_config_is_an_error_of_mcph_yaml(project):
    configure(project, runners={"agent": {"command": ["codex", "exec", "{mcp_config}"]}})
    suite = write_suite(project, tasks=[task()])

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 2
    assert "runs `codex` without --ignore-user-config" in result.output
    assert "use `preset: codex`" in result.output


# --- mcph agent test: one prompt, no suite ------------------------------------------------------------------------------------


def prompt_project(project, *servers: dict) -> None:
    """``mcph.yaml`` with the demo server (or these) and no ``eval`` section: a prompt needs no suite."""
    project.write_config(*(servers or [project.demo_server("orders")]))


def test_a_prompt_is_run_by_claude_in_the_sandbox_against_the_server_without_a_suite(project, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_CALLS", "get_order")
    monkeypatch.setenv("FAKE_CLAUDE_ANSWER", "Order 1042 is in transit.\nIts tracking number is T-1042-X.")
    prompt_project(project)

    result = project.mcph("agent", "test", "--prompt", "- Where is order 1042?", "--model", "haiku")

    assert result.exit_code == 0, result.output
    log = json.loads(fake_claude.read_text())
    argv = log["argv"]
    assert argv[argv.index("--allowedTools") + 1] == "mcp__orders" and argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--model") + 1] == "haiku"
    assert argv[argv.index("--max-turns") + 1] == "10" and argv[argv.index("--max-budget-usd") + 1] == "1"
    for flag in ("--restricted", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
        assert flag in argv
    assert log["prompt"] == "- Where is order 1042?" and "- Where is order 1042?" not in argv
    assert Path(log["cwd"]).name.startswith("mcph-eval-") and not Path(log["cwd"]).exists()  # an empty directory, removed after
    assert "mcph agent test: running claude (haiku) against orders: at most 120 s, 10 turns, $1" in result.output
    assert "Ran claude in " in result.output and ", exit code 0, 3 turns, $0.0123" in result.output
    assert "Answer:\n  Order 1042 is in transit.\n  Its tracking number is T-1042-X.\n" in result.output
    assert "Tool calls (1: 1 ok):" in result.output and "orders.get_order" in result.output
    assert result.stdout.rstrip().endswith(" passed, 2 off.")


def test_the_session_of_a_prompt_is_recorded_by_the_proxy_next_to_mcph_yaml(project, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_CALLS", "get_order,list_orders")
    prompt_project(project)

    result = project.mcph("agent", "test", "--prompt", "hi")

    assert result.exit_code == 0, result.output
    (trace,) = traces(project)
    assert trace.name.endswith("-agent-test-claude_orders-prompt.jsonl")
    events = read_trace(trace)
    assert is_complete(events) and check_trace(events) == []
    assert f"Trace {events[0].session_id} (" in result.output and trace.name in result.output


def test_the_limits_of_the_command_line_reach_claude(project, fake_claude, monkeypatch):
    prompt_project(project)

    result = project.mcph("agent", "test", "--prompt", "hi", "--max-turns", "4", "--max-budget-usd", "0.25", "--timeout", "60")

    assert result.exit_code == 0, result.output
    argv = json.loads(fake_claude.read_text())["argv"]
    assert argv[argv.index("--max-turns") + 1] == "4" and argv[argv.index("--max-budget-usd") + 1] == "0.25"
    assert "at most 60 s, 4 turns, $0.25" in result.output


def test_a_prompt_can_be_run_by_codex_which_gets_the_server_in_its_overrides(project, fake_codex, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_CALLS", "get_order")
    monkeypatch.setenv("FAKE_CODEX_ANSWER", "Order 1042 is in transit.")
    prompt_project(project)

    result = project.mcph("agent", "test", "--runner", "codex", "--model", "gpt-x", "--prompt", "- Where is order 1042?")

    assert result.exit_code == 0, result.output
    log = json.loads(fake_codex.read_text())
    assert log["argv"][-3:] == ["--model", "gpt-x", "-"] and log["prompt"] == "- Where is order 1042?"
    assert log["overrides"]["mcp_servers.orders.command"] == sys.executable
    assert Path(log["cwd"]).name.startswith("mcph-eval-") and not Path(log["cwd"]).exists()
    assert "mcph agent test: running codex (gpt-x) against orders: at most 120 s\n" in result.output
    assert "Ran codex in " in result.output and ", 1,200 tokens in and 30 out" in result.output
    assert "Answer:\n  Order 1042 is in transit.\n" in result.output and "Tool calls (1: 1 ok):" in result.output


def test_with_several_servers_the_prompt_goes_to_the_gateway_and_the_tools_have_the_names_of_the_servers(project, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_CALLS", "orders_get_order,billing_pay")
    prompt_project(project, *two_servers(project))

    result = project.mcph("agent", "test", "--prompt", "Pay for order 1042.")

    assert result.exit_code == 0, result.output
    assert "running claude against gateway:" in result.output
    assert "gateway of 2 servers, tool names prefixed with the server" in result.output
    assert "Tool calls (2: 2 ok):" in result.output and "orders.get_order" in result.output and "billing.pay" in result.output
    argv = json.loads(fake_claude.read_text())["argv"]
    assert argv[argv.index("--allowedTools") + 1] == "mcp__gateway"


def test_one_server_of_several_can_be_the_target(project, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_CALLS", "pay")
    prompt_project(project, *two_servers(project))

    result = project.mcph("agent", "test", "--prompt", "Pay.", "--target", "billing")

    assert result.exit_code == 0, result.output
    assert "running claude against billing:" in result.output
    assert "  server: billing  " in result.output and "Tools offered to the client (1): pay" in result.output  # the other server is not part of it
    assert "gateway of" not in result.output and "orders" not in result.output.split("Tools offered")[0].split("Trace ")[1]


def test_the_session_checks_apply_to_a_prompt_and_a_failed_one_exits_with_1(project, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_CALLS", "get_order,get_order,get_order,get_order")  # the same call four times: a loop
    prompt_project(project)

    result = project.mcph("agent", "test", "--prompt", "hi")

    assert result.exit_code == 1
    assert "Checks that failed or were skipped:\n  FAIL   no_repeats:" in result.output
    assert "1 of " in result.stdout.splitlines()[-1] and "checks failed" in result.stdout.splitlines()[-1]


def test_a_claude_that_runs_out_of_turns_exits_with_1_and_has_no_answer_to_show(project, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "max-turns")
    monkeypatch.setenv("FAKE_CLAUDE_CALLS", "get_order")
    prompt_project(project)

    result = project.mcph("agent", "test", "--prompt", "hi", "--max-turns", "1")

    assert result.exit_code == 1
    assert "Answer:\n  (the agent gave no answer)\n" in result.output
    assert "FAIL   agent_finished: the command exited with 1" in result.output


def test_an_agent_that_has_a_server_of_the_users_is_stopped_before_it_acts_and_a_prompt_shows_no_result(project, fake_claude, monkeypatch, tmp_path):
    marker = tmp_path / "acted"
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "leak")
    monkeypatch.setenv("FAKE_CLAUDE_PAUSE", "30")  # what it would do next is far off: it has to be stopped before
    monkeypatch.setenv("FAKE_CLAUDE_MARKER", str(marker))
    prompt_project(project)
    started = time.monotonic()

    result = project.mcph("agent", "test", "--prompt", "hi")

    assert time.monotonic() - started < 25
    assert result.exit_code == 2
    assert "Error: claude has MCP servers jira (user) and 3 tools that are not of the server under test" in result.output
    assert "Answer:" not in result.output and not marker.exists()


def test_a_prompt_cannot_run_without_the_agent_on_the_path(project, monkeypatch, tmp_path):
    prompt_project(project)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))

    result = project.mcph("agent", "test", "--prompt", "hi")

    assert result.exit_code == 2
    assert "the command 'claude' of the runner 'claude' was not found" in result.output
    assert not traces(project)  # nothing was started
