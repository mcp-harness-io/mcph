"""End-to-end tests: ``mcph eval`` judges the rubrics of the tasks.

The judge is a real process, as the agent is: a stand-in for ``claude`` and one for ``codex`` (``fake_claude.py`` and
``fake_codex.py`` have a mode in which they are judges, which they take from the flags that ``mcph`` gives them), and a small
program of the test as a ``command``. What is checked is what ``mcph`` does with them: how each is run, what it is
given, what is made of its answers, and what is kept for the next time.
"""

import json
import re
import sys
import time
from pathlib import Path

import pytest
from eval_builders import RUBRIC, agent, entry, report_of, task, traces, write_suite

from mcph.eval.judge_request import ANSWER_SCHEMA

pytestmark = pytest.mark.e2e

HANDLING = {
    "threshold": 0.7,
    "criteria": [
        {"id": "grounded", "weight": 4, "required": True, "question": "Is every statement of the answer stated by a tool result?"},
        {"id": "states_outcome", "weight": 2, "needs": ["answer"], "question": "Does the final answer say what was found?"},
    ],
}
SONNET = {"preset": "claude", "model": "sonnet"}
GPT = {"preset": "codex", "model": "gpt-x"}


def judged_suite(project, *, judges=None, judge="sonnet", runners=None, task_fields=None, **options) -> str:
    """``mcph.yaml`` with the demo server, a suite whose one task names the rubric ``order-handling``, and these judges; the
    name of the suite."""
    project.write_config(
        project.demo_server("orders"),
        suites=[entry(runners or {"agent": agent("--call", "get_order")}, **options)],
        judges=judges or {"sonnet": SONNET},
        judge=judge,
    )
    return write_suite(project, rubrics={"order-handling": HANDLING}, tasks=[task(rubrics=["order-handling"], **(task_fields or {}))])


def lines_of(path: Path) -> list[dict]:
    """What a stand-in logged, one entry for each time it was run."""
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


@pytest.fixture
def judge_log(tmp_path, monkeypatch):
    """Where the judges, stand-ins for ``claude`` and ``codex``, write how they were run."""
    log = tmp_path / "judge-log.jsonl"
    monkeypatch.setenv("FAKE_CLAUDE_JUDGE_LOG", str(log))
    monkeypatch.setenv("FAKE_CODEX_JUDGE_LOG", str(log))
    return log


# --- claude as the judge ------------------------------------------------------------------------------------------------------


def test_the_rubrics_of_a_run_are_judged_by_claude_in_the_sandbox_and_the_results_say_what_it_cost(project, fake_claude, judge_log):
    suite = judged_suite(project)

    result, report = report_of(project, suite)

    assert result.exit_code == 0, result.output
    assert "mcph eval: 1 run: order-tracking: 1 cell (agent/orders) x 1 task; then up to 1 judgment by sonnet (at most $0.50)" in result.output
    assert "mcph eval: judging with sonnet: 1 judgment to ask" in result.output
    assert "mcph eval: [1/1] sonnet: agent/orders order-tracking lookup: answered" in result.output
    assert "  OK     rubric.order-handling: 1.00" in result.output
    assert result.stdout.splitlines()[-1] == "Judge sonnet: 1 rubric judged, $0.0123, 40 tokens out."
    (check,) = [c for c in report["results"][0]["checks"] if c["id"] == "rubric.order-handling"]
    assert check["judge"] == {
        "name": "sonnet",
        "kind": "claude",
        "model": "fake-judge-model",
        "prompt_version": 1,
        "samples": 1,
        "tokens_out": 40,
        "cost_usd": 0.0123,
        "cached": False,
    }
    assert report["summary"]["judges"] == [{"name": "sonnet", "rubrics": 1, "cached": 0, "failed": 0, "tokens_out": 40, "cost_usd": 0.0123}]


def test_claude_as_a_judge_is_given_the_sandbox_the_model_and_no_server_and_the_material_of_the_run_on_its_input(project, fake_claude, judge_log):
    suite = judged_suite(project)

    project.mcph("eval", "run", suite)

    (log,) = lines_of(judge_log)
    argv = log["argv"]
    for flag in ("-p", "--verbose", "--restricted", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
        assert flag in argv
    assert "--mcp-config" not in argv and argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--model") + 1] == "sonnet" and argv[argv.index("--max-budget-usd") + 1] == "0.5"
    assert json.loads(argv[argv.index("--json-schema") + 1]) == ANSWER_SCHEMA
    assert log["files"] == [] and not Path(log["cwd"]).exists()  # an empty directory, removed after
    prompt = log["prompt"]
    assert "- id: grounded\n  question: Is every statement of the answer stated by a tool result?" in prompt
    assert "[BEGIN TASK (" in prompt and "Where is order 1042?" in prompt
    assert "orders.get_order {}" in prompt and "used get_order of 2 tools" in prompt


def test_the_same_run_is_not_judged_again_and_no_cache_asks_the_judge_once_more(project, fake_claude, judge_log):
    suite = judged_suite(project)
    project.mcph("eval", "run", suite)

    again = project.mcph("eval", "run", suite)

    assert len(lines_of(judge_log)) == 1  # the run was the same: what the judge answered was kept
    assert "mcph eval: judging with sonnet: 1 judgment in the cache, none to ask" in again.output
    assert again.stdout.splitlines()[-1] == "Judge sonnet: 1 rubric judged (1 from the cache)."
    assert len(list((project.root / ".mcph" / "judge").rglob("*.json"))) == 1
    assert (project.root / ".mcph" / ".gitignore").read_text() == "*\n"

    forced = project.mcph("eval", "run", suite, "--no-cache")

    assert len(lines_of(judge_log)) == 2
    assert forced.stdout.splitlines()[-1] == "Judge sonnet: 1 rubric judged, $0.0123, 40 tokens out."


def test_a_run_that_differs_is_judged_again(project, fake_claude, judge_log):
    suite = judged_suite(project, runners={"agent": agent("--call", "get_order")})
    project.mcph("eval", "run", suite)
    judged_suite(project, runners={"agent": agent("--call", "get_order", "--call", "list_orders")})

    project.mcph("eval", "run", suite)

    assert len(lines_of(judge_log)) == 2


def test_runs_that_are_the_same_are_asked_once_and_the_others_are_said_to_come_from_the_cache(project, fake_claude, judge_log):
    suite = judged_suite(project, repeat=3)

    result = project.mcph("eval", "run", suite)

    assert len(lines_of(judge_log)) == 1
    assert "then up to 3 judgments by sonnet (at most $1.50)" in result.output  # at most; the same run is asked once
    assert "mcph eval: judging with sonnet: 1 judgment to ask" in result.output
    assert "\nJudge sonnet: 3 rubrics judged (2 from the cache), $0.0123, 40 tokens out.\n\nAll 3 traces passed." in result.output


def test_a_trace_that_was_recorded_is_judged_with_the_prompt_of_its_task_and_without_the_criteria_that_need_its_answer(project, fake_claude, judge_log):
    suite = judged_suite(project)
    project.mcph("eval", "run", suite, "--no-judge")
    (trace,) = traces(project)

    result = project.mcph("eval", "run", "--trace", str(trace), suite, "--task", "lookup")

    assert result.exit_code == 0, result.output
    (log,) = lines_of(judge_log)
    assert "- id: grounded" in log["prompt"] and "states_outcome" not in log["prompt"]
    assert "a recorded trace has no answer: the final text of the agent is not part of the traffic" in log["prompt"]
    skipped = [line for line in result.output.splitlines() if line.startswith("  SKIP   rubric.order-handling:")]
    assert skipped == [
        "  SKIP   rubric.order-handling: states_outcome: not asked, a recorded trace has no answer: "
        "the final text of the agent is not part of the traffic"
    ]
    assert "  OK     rubric.order-handling: 1.00" in result.output  # what was asked decides


def test_a_criterion_that_is_not_met_fails_the_rubric_and_the_run(project, fake_claude, judge_log, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_VERDICTS", "grounded=not_met")
    suite = judged_suite(project)

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 1
    assert "  FAIL   rubric.order-handling: score 0.33, at least 0.70 asked" in result.output  # 2 of the 6 that were weighed
    assert "  FAIL   rubric.order-handling: grounded (required): not met. evidence for grounded" in result.output


def test_an_answer_that_is_not_valid_is_asked_for_again_once_with_what_was_wrong_with_it(project, fake_claude, judge_log, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_JUDGE_MODE", "invalid-once")
    suite = judged_suite(project)

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 0, result.output
    first, second = lines_of(judge_log)
    assert "Your previous answer was not valid" not in first["prompt"]
    assert "Your previous answer was not valid: the answer is not what was asked: the criteria grounded, states_outcome are not answered." in second["prompt"]
    assert "mcph eval: judging with sonnet: asking again for 1 answer that was not valid" in result.output
    assert "  OK     rubric.order-handling: 1.00" in result.output
    assert result.stdout.splitlines()[-1] == "Judge sonnet: 1 rubric judged, $0.0246, 80 tokens out."  # both asks


def test_a_judge_that_never_gives_a_valid_answer_leaves_the_rubric_skipped_and_the_run_is_not_failed(project, fake_claude, judge_log, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_JUDGE_MODE", "invalid")
    suite = judged_suite(project)

    result, report = report_of(project, suite)

    assert result.exit_code == 0, result.output
    assert len(lines_of(judge_log)) == 2
    assert (
        "  SKIP   rubric.order-handling: the judge failed: the answer is not what was asked: "
        "the criteria grounded, states_outcome are not answered (asked twice)"
    ) in result.output
    assert result.stdout.splitlines()[-1] == "Judge sonnet: 1 rubric judged (1 failed), $0.0246, 80 tokens out."
    assert report["passed"] is True and report["summary"]["judges"][0]["failed"] == 1
    assert not list((project.root / ".mcph" / "judge").rglob("*.json"))  # a failure is not kept


def test_a_judge_that_crashes_leaves_the_rubric_skipped_with_what_it_wrote_to_its_standard_error(project, fake_claude, judge_log, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_JUDGE_MODE", "crash")
    suite = judged_suite(project)

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 0, result.output
    assert "  SKIP   rubric.order-handling: the judge failed: the command exited with 1 (the end of its standard error: claude: not logged in)" in result.output
    assert len(lines_of(judge_log)) == 1  # a judge that failed is not asked again


def test_a_judge_that_has_more_than_it_may_stops_the_whole_eval_before_it_acts(project, fake_claude, judge_log, monkeypatch, tmp_path):
    marker = tmp_path / "marker"
    monkeypatch.setenv("FAKE_CLAUDE_JUDGE_MODE", "leak")
    monkeypatch.setenv("FAKE_CLAUDE_PAUSE", "30")  # what it would do next is far off: it has to be stopped before
    monkeypatch.setenv("FAKE_CLAUDE_MARKER", str(marker))
    suite = judged_suite(project)

    started = time.monotonic()
    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 2
    assert "Error: claude, as a judge, has MCP servers jira (user) and 2 tools (Bash, mcp__jira__createIssue)" in result.output
    assert "no tool but StructuredOutput and no MCP server" in result.output
    assert time.monotonic() - started < 25 and not marker.exists()
    assert not list((project.root / ".mcph" / "judge").rglob("*.json"))


def test_no_judge_leaves_the_rubrics_off_and_asks_no_judge(project, fake_claude, judge_log):
    suite = judged_suite(project)

    result = project.mcph("eval", "run", suite, "--no-judge")

    assert result.exit_code == 0, result.output
    assert "  OFF    rubric.order-handling" in result.output.splitlines()
    assert lines_of(judge_log) == [] and "judgment" not in result.output and "Judge " not in result.output


def test_a_judge_that_is_not_installed_stops_the_eval_before_anything_is_run(project, judge_log):
    suite = judged_suite(project, judges={"mine": {"command": ["no-such-judge-anywhere"]}}, judge="mine")

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 2
    assert result.output.strip() == "Error: the command 'no-such-judge-anywhere' of the judge 'mine' was not found: is it installed, and on the PATH?"
    assert traces(project) == []


def test_the_judge_of_the_command_line_replaces_the_default(project, fake_claude, fake_codex, judge_log):
    suite = judged_suite(project, judges={"sonnet": SONNET, "gpt": GPT})

    result = project.mcph("eval", "run", suite, "--judge", "gpt")

    assert result.exit_code == 0, result.output
    assert "judging with gpt:" in result.output and result.stdout.splitlines()[-1] == "Judge gpt: 1 rubric judged, 60 tokens out."
    assert "--output-schema" in lines_of(judge_log)[0]["argv"]


def test_a_suite_may_name_its_own_judge(project, fake_claude, fake_codex, judge_log):
    project.write_config(
        project.demo_server("orders"),
        suites=[entry({"agent": agent("--call", "get_order")}, judge="gpt")],
        judges={"sonnet": SONNET, "gpt": GPT},
        judge="sonnet",
    )
    suite = write_suite(project, rubrics={"order-handling": HANDLING}, tasks=[task(rubrics=["order-handling"])])

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 0, result.output
    assert "judging with gpt:" in result.output


def test_a_judge_that_does_not_exist_is_an_error_that_lists_the_ones_that_do(project, fake_claude, judge_log):
    suite = judged_suite(project)

    result = project.mcph("eval", "run", suite, "--judge", "gemini")

    assert result.exit_code == 2 and result.output.strip() == "Error: no judge named 'gemini' (known: sonnet)"
    assert traces(project) == []


def test_the_agent_and_the_judge_may_both_be_claude_each_in_its_own_sandbox(project, fake_claude, judge_log, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_CALLS", "get_order")
    monkeypatch.setenv("FAKE_CLAUDE_ANSWER", "Order 1042 is in transit.")
    suite = judged_suite(project, runners={"claude": {"preset": "claude", "model": "haiku", "max_budget_usd": 0.25}})

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 0, result.output
    assert "the runs of claude cost at most $0.25; then up to 1 judgment by sonnet (at most $0.50)" in result.output
    agent_log = json.loads(fake_claude.read_text())
    assert "--mcp-config" in agent_log["argv"] and "--json-schema" not in agent_log["argv"]
    (log,) = lines_of(judge_log)
    assert "--mcp-config" not in log["argv"] and "Order 1042 is in transit." in log["prompt"]


def test_a_report_that_is_printed_again_has_the_lines_of_the_judges(project, fake_claude, judge_log):
    suite = judged_suite(project)
    report_of(project, suite)

    printed = project.mcph("report", "print", str(project.root / "report.json"))

    assert printed.exit_code == 0, printed.output
    assert printed.stdout.rstrip().splitlines()[-1] == "Judge sonnet: 1 rubric judged, $0.0123, 40 tokens out."


# --- the mean scores of rubrics: the grid, the report, and two reports compared ------------------------------------------------

GRID = (
    "Mean scores of each task of order-tracking in each cell:\n"
    "                          agent/orders\n"
    "  lookup  order-handling  0.67\n"
)
"""What a task that was run twice, whose rubric scored 0.67 (the judge found ``states_outcome`` not met) has as a grid."""


def kept_report(project, name: str, *args: str) -> str:
    """Run ``mcph eval`` and keep its report as ``name``: a run that fails has a report as well. Its path."""
    result, _ = report_of(project, *args)
    assert result.exit_code in (0, 1), result.output
    (project.root / "report.json").rename(project.root / name)
    return str(project.root / name)


def test_a_task_that_is_run_twice_has_a_grid_of_the_mean_score_of_its_rubric_and_the_report_has_the_mean(project, fake_claude, judge_log, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_VERDICTS", "states_outcome=not_met")  # 4 of the 6 that are weighed: 0.67
    suite = judged_suite(project, repeat=2)

    result, report = report_of(project, suite)

    assert result.exit_code == 1  # 0.67 is less than the 0.70 that the rubric asks for
    assert f"\n{GRID}\n" in result.output and result.output.index("Results of each task of") < result.output.index(GRID)
    (outcome,) = report["outcomes"]
    assert outcome["scores"] == [{"rubric": "order-handling", "scored": 2, "mean": pytest.approx(2 / 3)}]
    assert f"\n{GRID}\n" in project.mcph("report", "print", str(project.root / "report.json")).output


def test_with_require_scores_a_rubric_whose_judge_failed_is_a_failure_and_the_report_says_so(project, fake_claude, judge_log, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_JUDGE_MODE", "invalid")
    suite = judged_suite(project)

    result, report = report_of(project, suite, "--require-scores")

    assert result.exit_code == 1
    assert (
        "  FAIL   rubric.order-handling: skipped, which --require-scores does not allow: the judge failed: the answer is not what was asked: "
        "the criteria grounded, states_outcome are not answered (asked twice)\n"
    ) in result.output
    assert report["passed"] is False
    (check,) = [c for c in report["results"][0]["checks"] if c["id"] == "rubric.order-handling"]
    assert check["verdict"] == "fail" and check["problems"][0].startswith("skipped, which --require-scores does not allow: the judge failed")


def test_a_fall_of_the_mean_score_between_two_runs_is_a_score_drop_and_fails_the_comparison_when_that_is_asked(project, fake_claude, judge_log, monkeypatch):
    suite = judged_suite(project)
    base = kept_report(project, "base.json", suite)
    monkeypatch.setenv("FAKE_CLAUDE_VERDICTS", "states_outcome=not_met")
    head = kept_report(project, "head.json", suite, "--no-cache")

    shown = project.mcph("report", "diff", base, head, "--score-drop", "0.1")
    failed = project.mcph("report", "diff", base, head, "--score-drop", "0.1", "--fail-on-regression", "--markdown")

    assert shown.exit_code == 0, shown.output
    assert "Regressions (1): tasks that passed in the base and do not pass in the head\n  order-tracking  lookup  agent/orders  OK -> FAIL\n" in shown.output
    assert "      states_outcome not met in 1 of 1 run (0 of 1 before)\n" in shown.output
    assert "  order-tracking  lookup  agent/orders  order-handling  1.00 -> 0.67  -0.33 DROP\n" in shown.output
    assert shown.output.rstrip().endswith("Compared 1 mean score of rubrics: 1 changed, 0 unchanged; 1 score drop (a fall of 0.10 or more).")
    assert failed.exit_code == 1
    assert failed.output.startswith("### mcph report diff: 1 regression, 1 score drop\n")
    assert "| order-tracking | lookup | agent/orders | order-handling | 1.00 | **0.67** | -0.33 **DROP** |" in failed.output


def test_scores_that_another_judge_gave_cannot_be_compared_and_a_rubric_that_was_not_scored_fails_the_comparison_that_requires_scores(project, fake_claude, fake_codex, judge_log, monkeypatch):
    suite = judged_suite(project, judges={"sonnet": SONNET, "gpt": GPT})
    base = kept_report(project, "base.json", suite)
    by_gpt = kept_report(project, "gpt.json", suite, "--judge", "gpt")
    monkeypatch.setenv("FAKE_CLAUDE_JUDGE_MODE", "invalid")
    not_scored = kept_report(project, "not-scored.json", suite, "--no-cache")

    other = project.mcph("report", "diff", base, by_gpt, "--fail-on-regression")
    dropped = project.mcph("report", "diff", base, by_gpt, "--score-drop", "0.1")
    required = project.mcph("report", "diff", base, not_scored, "--require-scores")
    allowed = project.mcph("report", "diff", base, not_scored)

    assert other.exit_code == 0, other.output
    assert "Scores of order-handling are not comparable: the judge was sonnet (fake-judge-model) in the base and gpt (gpt-x) in the head. Pass and fail are compared as usual." in other.output
    assert other.output.rstrip().endswith("Compared 1 mean score of rubrics: 0 changed, 0 unchanged, 1 not comparable.")
    assert dropped.exit_code == 2
    assert dropped.output.strip() == (
        "Error: --score-drop compares the mean scores of rubrics, and the scores of the two reports cannot be compared: "
        "the judge was sonnet (fake-judge-model) in the base and gpt (gpt-x) in the head"
    )
    assert required.exit_code == 1
    assert "Not scored in the head (1): rubrics that were skipped in some runs, which --require-scores does not allow\n" in required.output
    assert "  order-tracking  lookup  agent/orders  order-handling  run 1  the judge failed: the answer is not what was asked:" in required.output
    assert allowed.exit_code == 0 and "Not scored" not in allowed.output


# --- the rubric of the core pack ----------------------------------------------------------------------------------------------

CORE_CRITERIA = [
    "fitting_tools",
    "no_wasted_calls",
    "arguments_grounded",
    "recovers_from_errors",
    "answer_matches_results",
    "details_supported",
    "task_addressed",
]


def ids_asked(prompt: str) -> list[str]:
    """The ids of the criteria that a judge was asked, in the order of its prompt."""
    return re.findall(r"^- id: (\S+)$", prompt, re.MULTILINE)


def core_suite(project) -> str:
    """The demo server, a judge, and a suite whose one task names the rubric of the core pack (``extends`` has it)."""
    project.write_config(
        project.demo_server("orders"),
        suites=[entry({"agent": agent("--call", "get_order")})],
        judges={"sonnet": SONNET},
        judge="sonnet",
    )
    return write_suite(project, tasks=[task(rubrics=["core.mcp_session"])])


def test_the_rubric_of_the_core_pack_is_judged_like_any_other_and_the_report_says_where_it_is_from(project, fake_claude, judge_log, core_pack):
    suite = core_suite(project)

    result, report = report_of(project, suite)

    assert result.exit_code == 0, result.output
    assert "  OK     rubric.core.mcp_session: 1.00" in result.output
    (log,) = lines_of(judge_log)
    assert ids_asked(log["prompt"]) == CORE_CRITERIA
    (check,) = [c for c in report["results"][0]["checks"] if c["id"] == "rubric.core.mcp_session"]
    assert check["rubric"]["pack"] == "core" and check["rubric"]["pack_version"] == core_pack.manifest.version


def test_a_trace_that_was_recorded_is_judged_by_the_rubric_of_the_core_pack_on_what_needs_no_answer(project, fake_claude, judge_log):
    suite = core_suite(project)
    project.mcph("eval", "run", suite, "--no-judge")
    (trace,) = traces(project)

    result = project.mcph("eval", "run", "--trace", str(trace), suite, "--task", "lookup")

    assert result.exit_code == 0, result.output
    (log,) = lines_of(judge_log)
    assert ids_asked(log["prompt"]) == ["fitting_tools", "no_wasted_calls", "arguments_grounded", "recovers_from_errors"]
    assert "  OK     rubric.core.mcp_session: 1.00" in result.output
    skipped = [line.split(":")[1].strip() for line in result.output.splitlines() if line.startswith("  SKIP   rubric.core.mcp_session:")]
    assert skipped == ["answer_matches_results", "details_supported", "task_addressed"]


# --- codex as the judge -------------------------------------------------------------------------------------------------------


def test_the_rubrics_of_a_run_are_judged_by_codex_with_the_schema_in_a_file_and_no_server(project, fake_codex, judge_log):
    suite = judged_suite(project, judges={"gpt": GPT}, judge="gpt")

    result, report = report_of(project, suite)

    assert result.exit_code == 0, result.output
    assert "then up to 1 judgment by gpt" in result.output and "(at most" not in result.output  # codex says no cost
    assert result.stdout.splitlines()[-1] == "Judge gpt: 1 rubric judged, 60 tokens out."
    (log,) = lines_of(judge_log)
    argv = log["argv"]
    assert argv[argv.index("--model") + 1] == "gpt-x" and argv[argv.index("--sandbox") + 1] == "read-only"
    assert not any(word.startswith("mcp_servers.") for word in argv)
    assert log["schema"] == ANSWER_SCHEMA and "- id: grounded" in log["prompt"]
    (check,) = [c for c in report["results"][0]["checks"] if c["id"] == "rubric.order-handling"]
    assert check["judge"] == {"name": "gpt", "kind": "codex", "model": "gpt-x", "prompt_version": 1, "samples": 1, "tokens_out": 60, "cached": False}


def test_a_codex_judge_that_runs_a_shell_command_stops_the_whole_eval_before_it_acts(project, fake_codex, judge_log, monkeypatch, tmp_path):
    marker = tmp_path / "marker"
    monkeypatch.setenv("FAKE_CODEX_JUDGE_MODE", "shell")
    monkeypatch.setenv("FAKE_CODEX_PAUSE", "30")
    monkeypatch.setenv("FAKE_CODEX_MARKER", str(marker))
    suite = judged_suite(project, judges={"gpt": GPT}, judge="gpt")

    started = time.monotonic()
    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 2
    assert "Error: codex, as a judge, ran a shell command" in result.output
    assert time.monotonic() - started < 25 and not marker.exists()


def test_a_codex_turn_that_fails_leaves_the_rubric_skipped_with_what_codex_said(project, fake_codex, judge_log, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_JUDGE_MODE", "fail")
    suite = judged_suite(project, judges={"gpt": GPT}, judge="gpt")

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 0, result.output
    assert (
        "  SKIP   rubric.order-handling: the judge failed: the command exited with 1: codex ended without an answer "
        "(the model is not supported when using Codex with a ChatGPT account)"
    ) in result.output


def test_a_codex_answer_that_is_not_valid_twice_is_a_judge_that_failed(project, fake_codex, judge_log, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_JUDGE_MODE", "invalid")
    suite = judged_suite(project, judges={"gpt": GPT}, judge="gpt")

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 0 and len(lines_of(judge_log)) == 2
    assert result.stdout.splitlines()[-1] == "Judge gpt: 1 rubric judged (1 failed), 120 tokens out."


# --- a command as the judge ---------------------------------------------------------------------------------------------------

COMMAND_JUDGE = """
import json, re, sys
prompt = sys.stdin.read()
with open(sys.argv[1], "a") as log:
    log.write(json.dumps({"argv": sys.argv[1:], "prompt": prompt}) + "\\n")
ids = re.findall(r"^- id: (\\S+)$", prompt, re.MULTILINE)
print("My verdicts:")
print(json.dumps({"criteria": [{"id": i, "evidence": "looked at it", "verdict": "met"} for i in ids]}))
"""


def test_a_command_is_given_the_prompt_and_the_model_and_its_last_json_object_is_the_answer(project, judge_log, tmp_path):
    script = tmp_path / "my_judge.py"
    script.write_text(COMMAND_JUDGE)
    judges = {"mine": {"command": [sys.executable, str(script), str(judge_log), "--model", "{model}"], "model": "small"}}
    suite = judged_suite(project, judges=judges, judge="mine")

    result = project.mcph("eval", "run", suite)

    assert result.exit_code == 0, result.output
    (log,) = lines_of(judge_log)
    assert log["argv"] == [str(judge_log), "--model", "small"] and "- id: grounded" in log["prompt"]
    assert result.stdout.splitlines()[-1] == "Judge mine: 1 rubric judged."  # a command says nothing of what it used


def test_a_command_that_runs_claude_without_strict_mcp_config_is_refused_in_mcph_yaml(project):
    project.write_config(
        project.demo_server("orders"),
        suites=[entry({"agent": agent()})],
        judges={"mine": {"command": ["claude", "-p"]}},
        judge="mine",
    )
    write_suite(project, rubrics={"r": RUBRIC}, tasks=[task(rubrics=["r"])])

    result = project.mcph("eval", "run", "order-tracking")

    assert result.exit_code == 2 and "runs `claude` without --strict-mcp-config" in result.output
