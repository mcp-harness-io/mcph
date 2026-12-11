import json
import re
import textwrap
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
import yaml
from judge_builders import command_judge, python_judge
from pack_builders import HYGIENE, TONE, write_pack
from result_builders import cell, failed, passed, record, result
from typer.testing import CliRunner

from mcph.cli import app
from mcph.eval import Judge, Repetition, Rubric, rubric_hash

runner = CliRunner()

ANSI = re.compile(r"\x1b\[[0-9;]*m")
GOLDEN = Path(__file__).parent / "trace" / "golden"
GATEWAY = str(GOLDEN / "session_gateway.jsonl")
BASIC = str(GOLDEN / "session_basic.jsonl")


def suite_file(tmp_path, text: str) -> str:
    path = tmp_path / "suite.yaml"
    path.write_text(textwrap.dedent(text))
    return str(path)


def eval_(*args: str, config: str | None = None):
    return runner.invoke(app, [*(["-c", config] if config else []), "eval", "run", *args])


def config_file(tmp_path, text: str = "") -> str:
    """``mcph.yaml`` with a server, and what else ``text`` says (the ``eval``, say)."""
    path = tmp_path / "mcph.yaml"
    path.write_text("servers:\n  - {name: orders, transport: stdio, command: x}\n" + text)
    return str(path)


def suites_file(tmp_path, suite_text: str = "tasks: [{id: a}, {id: b}]\n", entry: str = "") -> str:
    """``mcph.yaml`` with a suite called order-tracking, whose file is suite.yaml, and its entry as given."""
    suite_file(tmp_path, suite_text)
    return config_file(tmp_path, f"eval:\n  suites:\n    - {{name: order-tracking, path: suite.yaml{entry}}}\n")


# --- checking ----------------------------------------------------------------------------------------------------------------


def test_a_trace_that_passes_exits_with_0():
    result = eval_("--trace", GATEWAY)

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[0] == f"Checks of {GATEWAY}"
    assert "  OK     no_tool_errors" in lines
    assert "  OFF    latency_under" in lines
    assert lines[-1] == "6 checks passed, 2 off."


def test_a_trace_with_a_check_that_fails_exits_with_1_and_says_what_is_wrong():
    result = eval_("--trace", BASIC)

    assert result.exit_code == 1
    assert "  FAIL   no_unknown_tools: seq 11  unknown_tool {}: the client had not been offered this tool" in result.output
    assert result.stdout.splitlines()[-1] == "3 of 6 checks failed, 2 off."


def test_several_traces_are_checked_and_one_that_fails_fails_the_run():
    result = eval_("--trace", GATEWAY, "--trace", BASIC)

    assert result.exit_code == 1
    assert f"Checks of {GATEWAY}" in result.output and f"Checks of {BASIC}" in result.output
    assert result.stdout.splitlines()[-1] == "1 of 2 traces failed."


def test_the_settings_and_the_task_of_a_suite_apply(tmp_path):
    suite = suite_file(
        tmp_path,
        """
        checks:
          allow_tool_errors: [unknown_tool]
          no_unknown_tools: false
          valid_frames: false
        tasks:
          - id: order
            expect_tools: [get_order]
            max_tool_calls: 2
            expect_args:
              - tool: get_order
                args: {order_id: 7}
            answer: {contains: shipped}
        """,
    )

    result = eval_(suite, "--trace", BASIC)

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[0] == f"Checks of {BASIC} (task order)"
    assert [line for line in lines if "answer" in line] == [
        "  SKIP   answer: a recorded trace has no answer: the final text of the agent is not part of the traffic"
    ]
    assert lines[-1] == "7 checks passed, 1 skipped, 4 off."


def test_a_check_of_a_task_that_fails_is_a_failure(tmp_path):
    suite = suite_file(tmp_path, "tasks: [{id: order, forbid_tools: [get_order]}]\n")

    result = eval_(suite, "--trace", BASIC)

    assert result.exit_code == 1
    assert '  FAIL   forbid_tools: seq 6  get_order {"order_id":7}: this tool must not be called' in result.output


def test_the_task_is_named_when_the_suite_has_several(tmp_path):
    suite = suite_file(
        tmp_path,
        "tasks: [{id: a, expect_tools: [nothing]}, {id: b, expect_tools: [get_order]}]\n",
    )

    named = eval_(suite, "--trace", GATEWAY, "--task", "b")

    assert f"Checks of {GATEWAY} (task b)" in named.output
    assert "  FAIL   expect_tools: get_order was not called" in named.output  # the gateway session has billing_pay


# --- what stops it -----------------------------------------------------------------------------------------------------------


def test_without_a_suite_or_a_trace_it_runs_what_mcph_yaml_says_and_that_needs_the_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    result = eval_()

    assert result.exit_code == 2
    assert result.output.startswith("Error: Config file not found: ")


def test_without_suites_in_mcph_yaml_there_is_nothing_to_run_and_it_says_how_to_add_one(tmp_path):
    result = eval_(config=config_file(tmp_path))

    assert result.exit_code == 2
    assert result.output.startswith("Error: there are no suites in mcph.yaml: add `eval:` with `suites:`")
    assert "or check a recorded trace with --trace FILE" in result.output


def test_a_suite_that_is_not_in_mcph_yaml_is_named_in_the_error_with_the_ones_that_are(tmp_path):
    result = eval_("invoicing", config=suites_file(tmp_path))

    assert result.exit_code == 2
    assert result.output == "Error: no suite named 'invoicing' in eval.suites of mcph.yaml (known: order-tracking)\n"


def test_a_suite_without_a_runner_cannot_run_anything_and_says_how_to_add_one(tmp_path):
    result = eval_(config=suites_file(tmp_path, "tasks: [{id: a, prompt: hi}]\n"))

    assert result.exit_code == 2
    assert result.output.startswith("Error: the suite 'order-tracking' has no runner to run an agent with: add `agents:` or `runners:` to it in mcph.yaml")


def test_the_choice_of_runners_models_targets_and_repeats_is_only_for_running_tasks():
    result = eval_("--trace", GATEWAY, "--agent", "a", "--model", "m", "--target", "orders", "--repeat", "3")

    assert result.exit_code == 2
    assert result.output == "Error: --agent, --model, --target, --repeat: only for running the tasks, not for checking a trace\n"


@pytest.mark.parametrize("given", ["0", "-2", "many"])
def test_a_number_of_repeats_is_a_number_from_1(tmp_path, given):
    result = eval_("--repeat", given, config=suites_file(tmp_path))

    assert result.exit_code == 2
    assert "--repeat" in ANSI.sub("", result.output)


def test_a_trace_is_held_against_one_suite(tmp_path):
    first = suite_file(tmp_path, "tasks: [{id: a}]\n")
    second = tmp_path / "second.yaml"
    second.write_text("tasks: [{id: b}]\n")

    result = eval_(first, str(second), "--trace", GATEWAY)

    assert result.exit_code == 2
    assert result.output == "Error: a trace is held against one suite: give one name or one file\n"


def test_a_task_without_a_suite_is_an_error():
    result = eval_("--trace", GATEWAY, "--task", "x")

    assert result.exit_code == 2
    assert result.output == "Error: --task names a task of a suite: give the suite\n"


def test_a_suite_that_is_not_valid_is_an_error_that_says_where(tmp_path):
    suite = suite_file(tmp_path, "tasks: [{id: a, expect_tool: [x]}]\n")

    result = eval_(suite, "--trace", GATEWAY)

    assert result.exit_code == 2
    assert result.output.startswith(f"Error: Invalid suite {suite}:\n  tasks[0].expect_tool: Extra inputs are not permitted")


def test_a_task_that_is_not_in_the_suite_is_an_error(tmp_path):
    suite = suite_file(tmp_path, "tasks: [{id: a}]\n")

    result = eval_(suite, "--trace", GATEWAY, "--task", "b")

    assert result.exit_code == 2
    assert result.output == "Error: the suite has no task 'b' (known: a)\n"


def test_several_tasks_and_none_named_is_an_error(tmp_path):
    suite = suite_file(tmp_path, "tasks: [{id: a}, {id: b}]\n")

    result = eval_(suite, "--trace", GATEWAY)

    assert result.exit_code == 2
    assert "name the one the trace is for with --task (known: a, b)" in result.output


def test_a_trace_that_cannot_be_read_is_an_error_that_names_it(tmp_path):
    bad = tmp_path / "bad.jsonl"
    bad.write_text("not json\n")

    result = eval_("--trace", GATEWAY, "--trace", str(bad))

    assert result.exit_code == 2
    assert result.output.startswith(f"Error: {bad}:1: ")
    assert "Checks of" not in result.output  # nothing is checked when one cannot be read


def test_an_empty_trace_is_an_error(tmp_path):
    empty = tmp_path / "empty.jsonl"
    empty.write_text("")

    result = eval_("--trace", str(empty))

    assert result.exit_code == 2
    assert result.output == f"Error: {empty}: the trace has no events\n"


# A short relative path in these: the error is in a box that wraps what is too long.


def test_a_trace_that_does_not_exist_is_a_usage_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    result = eval_("--trace", "missing.jsonl")

    assert result.exit_code == 2
    assert "does not exist" in result.output


def test_a_suite_file_that_does_not_exist_is_an_error_when_there_is_no_mcph_yaml_to_look_for_a_name_in(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    result = eval_("missing.yaml", "--trace", GATEWAY)

    assert result.exit_code == 2
    assert result.output == "Error: Suite file not found: missing.yaml\n"


def test_a_trace_can_be_held_against_a_suite_of_mcph_yaml_by_its_name(tmp_path):
    config = suites_file(tmp_path, "tasks: [{id: order, expect_tools: [get_order]}]\n")

    result = eval_("order-tracking", "--trace", BASIC, config=config)

    assert result.exit_code == 1
    assert result.output.startswith(f"Checks of {BASIC} (task order)\n  OK     expect_tools")


def test_a_directory_is_not_a_suite_file_so_its_name_may_be_the_name_of_a_suite(tmp_path, monkeypatch):
    config = suites_file(tmp_path, "tasks: [{id: order, expect_tools: [get_order]}]\n")
    (tmp_path / "order-tracking").mkdir()
    monkeypatch.chdir(tmp_path)

    result = eval_("order-tracking", "--trace", BASIC, config=config)

    assert result.exit_code == 1
    assert result.output.startswith(f"Checks of {BASIC} (task order)")


def test_the_suite_of_a_name_is_in_the_report_by_its_name_and_a_file_by_the_path_as_it_was_given(tmp_path):
    config = suites_file(tmp_path)
    by_name, by_file = tmp_path / "by-name.json", tmp_path / "by-file.json"

    eval_("order-tracking", "--task", "a", "--trace", BASIC, "--report", str(by_name), config=config)
    eval_(str(tmp_path / "suite.yaml"), "--task", "a", "--trace", BASIC, "--report", str(by_file))

    assert json.loads(by_name.read_text())["results"][0]["suite"] == "order-tracking"
    assert json.loads(by_file.read_text())["results"][0]["suite"] == str(tmp_path / "suite.yaml")


def test_a_name_that_is_not_a_suite_and_not_a_file_is_an_error_that_lists_the_suites(tmp_path):
    result = eval_("invoicing", "--trace", BASIC, config=suites_file(tmp_path))

    assert result.exit_code == 2
    assert result.output == "Error: 'invoicing' is not a suite file, and not the name of a suite in eval.suites of mcph.yaml (known: order-tracking)\n"


def test_a_name_that_is_not_a_suite_in_a_file_without_suites_says_that_none_are_known(tmp_path):
    result = eval_("invoicing", "--trace", BASIC, config=config_file(tmp_path))

    assert result.exit_code == 2
    assert "(known: none)" in result.output


# --- the files ---------------------------------------------------------------------------------------------------------------


def test_the_results_can_be_written_as_a_json_report(tmp_path):
    report = tmp_path / "report.json"

    result = eval_("--trace", BASIC, "--report", str(report))

    assert result.exit_code == 1  # the report does not change the exit code
    assert "FAIL   no_unknown_tools" in result.output  # the text is printed all the same
    data = json.loads(report.read_text())
    assert data["schema_version"] == 1
    assert data["passed"] is False and "suite" not in data
    assert data["summary"] == {"traces": 1, "failed_traces": 1, "checks": {"passed": 3, "failed": 3, "skipped": 0, "off": 2}}
    (entry,) = data["results"]
    assert entry["trace"] == BASIC and entry["session_id"] == "20261130T101503Z-3f9a1c"
    assert [c["id"] for c in entry["checks"] if c["verdict"] == "fail"] == ["no_tool_errors", "no_unknown_tools", "valid_frames"]


def test_the_suite_and_the_task_are_in_the_report(tmp_path):
    suite = suite_file(tmp_path, "checks: {latency_under: 35}\ntasks: [{id: order, expect_tools: [get_order]}]\n")
    report = tmp_path / "report.json"

    eval_(suite, "--trace", BASIC, "--report", str(report))

    data = json.loads(report.read_text())
    assert data["results"][0]["suite"] == suite and "suite" not in data
    assert data["results"][0]["task"] == "order"
    assert data["results"][0]["settings"]["latency_under"] == 35.0
    assert [c["id"] for c in data["results"][0]["checks"]][0] == "expect_tools"


def test_the_report_has_every_trace_that_was_checked(tmp_path):
    report = tmp_path / "report.json"

    eval_("--trace", GATEWAY, "--trace", BASIC, "--report", str(report))

    data = json.loads(report.read_text())
    assert [entry["trace"] for entry in data["results"]] == [GATEWAY, BASIC]
    assert data["summary"]["traces"] == 2 and data["summary"]["failed_traces"] == 1
    assert data["passed"] is False


def test_the_results_can_be_written_as_junit_xml(tmp_path):
    junit = tmp_path / "junit.xml"

    result = eval_("--trace", GATEWAY, "--trace", BASIC, "--junit", str(junit))

    assert result.exit_code == 1
    root = ET.fromstring(junit.read_text())
    assert (root.get("tests"), root.get("failures")) == ("12", "3")
    assert [suite.get("name") for suite in root.findall("testsuite")] == [GATEWAY, BASIC]


def test_both_files_can_be_asked_for_and_the_directories_are_made(tmp_path):
    report, junit = tmp_path / "out" / "a" / "report.json", tmp_path / "out" / "b" / "junit.xml"

    result = eval_("--trace", GATEWAY, "--report", str(report), "--junit", str(junit))

    assert result.exit_code == 0, result.output
    assert json.loads(report.read_text())["passed"] is True
    assert ET.fromstring(junit.read_text()).get("failures") == "0"


def test_a_report_under_a_mcph_directory_is_kept_out_of_version_control(tmp_path):
    report = tmp_path / ".mcph" / "runs" / "today.json"

    eval_("--trace", GATEWAY, "--report", str(report))

    assert report.exists()
    assert (tmp_path / ".mcph" / ".gitignore").read_text() == "*\n"


def test_no_file_is_written_when_none_is_asked_for(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    eval_("--trace", GATEWAY)

    assert list(tmp_path.iterdir()) == []


def test_a_report_that_cannot_be_written_is_an_error_after_the_results(tmp_path):
    result = eval_("--trace", GATEWAY, "--report", str(tmp_path))  # a directory

    assert result.exit_code == 2
    assert f"Checks of {GATEWAY}" in result.output and "6 checks passed, 2 off." in result.output
    assert f"Error: cannot write {tmp_path}: " in result.output


def test_a_junit_file_that_cannot_be_written_is_the_same_error_even_when_checks_failed(tmp_path):
    result = eval_("--trace", BASIC, "--junit", str(tmp_path))

    assert result.exit_code == 2  # could not finish: it is not the 1 of a check that failed
    assert "3 of 6 checks failed" in result.output
    assert f"Error: cannot write {tmp_path}: " in result.output


def test_the_report_is_not_written_when_the_run_could_not_start(tmp_path):
    report = tmp_path / "report.json"
    suite = suite_file(tmp_path, "tasks: [{id: a, nope: 1}]\n")

    result = eval_(suite, "--trace", GATEWAY, "--report", str(report))

    assert result.exit_code == 2
    assert not report.exists()


def test_the_help_has_the_options_for_the_files():
    result = eval_("--help")

    output = ANSI.sub("", result.output)  # Typer forces colors when it detects GitHub Actions
    assert result.exit_code == 0
    assert "--report" in output and "--junit" in output


def test_what_an_option_that_may_be_repeated_and_listed_says_is_one_list_of_names():
    from mcph.cli import _names

    assert _names(None) == [] and _names([]) == []
    assert _names(["a"]) == ["a"]
    assert _names(["a,b", " c ", "d, e,"]) == ["a", "b", "c", "d", "e"]
    assert _names([",", " "]) == []


def test_the_plan_and_the_progress_go_to_the_standard_error_and_the_results_to_the_standard_output(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from mcph import cli

    config = suites_file(tmp_path, "tasks: [{id: t, prompt: hi}]\n")
    echoed: list[tuple[str, bool]] = []
    monkeypatch.setattr(cli.typer, "echo", lambda message="", err=False, **options: echoed.append((str(message), err)))
    monkeypatch.setattr(cli, "plan_run", lambda *args, **options: SimpleNamespace(describe=lambda: "2 runs: so many", runs=(), run_id="20261203T000000Z-abcdef"))

    def run_plan(config, plan, progress):
        progress("[1/2] a/orders s t: running agent")
        return []

    monkeypatch.setattr(cli, "run_plan", run_plan)

    result = eval_(config=config)

    assert result.exit_code == 0
    assert ("mcph eval: 2 runs: so many", True) in echoed
    assert ("mcph eval: [1/2] a/orders s t: running agent", True) in echoed
    assert not [message for message, err in echoed if not err and message.startswith("mcph eval:")]


def test_the_suites_that_are_named_and_what_the_flags_say_are_what_is_planned(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from mcph import cli

    config = suites_file(tmp_path, "tasks: [{id: t, prompt: hi}]\n")
    planned = {}

    def plan_run(config, suites, **options):
        planned.update(suites=[suite.name for suite in suites], **options)
        return SimpleNamespace(describe=lambda: "no runs", runs=(), run_id="20261203T000000Z-abcdef")

    monkeypatch.setattr(cli, "plan_run", plan_run)
    monkeypatch.setattr(cli, "run_plan", lambda config, plan, progress: [])

    result = eval_("order-tracking", "--agent", "a,b", "--agent", "c", "--model", "m", "--target", "orders", "--repeat", "4", "--task", "t", config=config)

    assert result.exit_code == 0
    assert planned == {
        "suites": ["order-tracking"],
        "runners": ["a", "b", "c"],
        "models": ["m"],
        "targets": ["orders"],
        "repeat": 4,
        "task_id": "t",
        "no_judge": False,
        "judge": None,
        "use_cache": True,
        "batch": False,
        "batch_submit": False,
    }

    # Deprecated --runner flag works identically
    planned.clear()
    res_runner = eval_("order-tracking", "--runner", "x,y", config=config)
    assert res_runner.exit_code == 0
    assert planned["runners"] == ["x", "y"]


def results_of(passes: list[bool], required: float):
    """The results of one task run in one cell once for each of ``passes``, as mcph makes them."""
    runs = len(passes)
    return [
        result(passed("a") if ok else failed("a", "x"), suite="order-tracking", task="t", run=record(), cell=cell(suite="order-tracking"), repetition=Repetition(n, runs, required))
        for n, ok in enumerate(passes, start=1)
    ]


@pytest.mark.parametrize(
    ("passes", "required", "exit_code"),
    [
        ([True, True, True], 1.0, 0),
        ([True, False, True], 1.0, 1),  # a run failed, and every one has to pass
        ([True, False, True], 0.6, 0),  # 2 of 3 is a pass rate of 0.67, which is what was asked
        ([True, False, False], 0.6, 1),
        ([False], 1.0, 1),
    ],
)
def test_the_exit_code_is_1_when_a_task_does_not_reach_the_pass_rate_its_suite_asks_for_in_a_cell(tmp_path, monkeypatch, passes, required, exit_code):
    from types import SimpleNamespace

    from mcph import cli

    monkeypatch.setattr(cli, "plan_run", lambda *args, **options: SimpleNamespace(describe=lambda: "some runs", runs=(), run_id="20261203T000000Z-abcdef"))
    monkeypatch.setattr(cli, "run_plan", lambda config, plan, progress: results_of(passes, required))

    result = eval_(config=suites_file(tmp_path, "tasks: [{id: t, prompt: hi}]\n"))

    assert result.exit_code == exit_code


# --- rubrics --------------------------------------------------------------------------------------------------------------------

RUBRIC_SUITE = """
rubrics:
  order-handling:
    threshold: 0.7
    criteria:
      - {id: grounded, weight: 4, required: true, question: "Is every statement stated by a tool result?"}
tasks:
  - {id: scored, prompt: hi, rubrics: [order-handling]}
  - {id: plain, prompt: hi}
"""


def test_the_help_has_the_option_that_leaves_rubrics_off():
    output = " ".join(re.sub(r"[│╭╮╰╯─]", " ", ANSI.sub("", eval_("--help").output)).split())  # the box and the wrapping taken out

    assert "--no-judge" in output and "Leave the rubrics of the tasks off" in output


def test_a_trace_held_against_a_task_with_a_rubric_is_refused_without_no_judge(tmp_path):
    suite = suite_file(tmp_path, RUBRIC_SUITE)

    result = eval_("--trace", GATEWAY, suite, "--task", "scored")

    assert result.exit_code == 2
    assert result.output == (
        f"Error: rubrics need a judge to answer them, and none is chosen: {suite}:scored (order-handling). "
        "There is no mcph.yaml to name a judge in: the judges go under `eval:` in it, as `judges:` and `judge:`. "
        "Or run with --no-judge to leave the rubrics off.\n"
    )


def test_with_no_judge_a_trace_is_held_against_the_task_and_its_rubrics_are_off(tmp_path):
    suite = suite_file(tmp_path, RUBRIC_SUITE)

    result = eval_("--trace", GATEWAY, suite, "--task", "scored", "--no-judge")

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert "  OFF    rubric.order-handling" in lines
    assert lines[-1] == "6 checks passed, 3 off."


def test_a_task_of_the_suite_that_names_no_rubric_needs_no_judge_and_the_flag_changes_nothing_for_it(tmp_path):
    suite = suite_file(tmp_path, RUBRIC_SUITE)

    plain = eval_("--trace", GATEWAY, suite, "--task", "plain")
    flagged = eval_("--trace", GATEWAY, suite, "--task", "plain", "--no-judge")

    assert plain.exit_code == 0 and flagged.output == plain.output
    assert "rubric" not in plain.output


def test_the_flag_changes_nothing_for_a_trace_held_against_no_suite():
    assert eval_("--trace", GATEWAY, "--no-judge").output == eval_("--trace", GATEWAY).output


def test_running_a_suite_with_a_rubric_is_refused_before_anything_starts_and_the_error_says_what_to_do(tmp_path):
    config = suites_file(tmp_path, RUBRIC_SUITE, entry=', runners: {a: {command: [agent, "{mcp_config}"]}}')

    result = eval_(config=config)

    assert result.exit_code == 2
    assert result.output == (
        "Error: rubrics need a judge to answer them, and none is chosen: order-tracking:scored (order-handling). "
        "Add one under `eval:` in mcph.yaml, for example `judges: {sonnet: {preset: claude, model: sonnet}}` and "
        "`judge: sonnet`. Or run with --no-judge to leave the rubrics off.\n"
    )


def test_the_choice_of_a_task_without_a_rubric_runs_without_the_flag(tmp_path, monkeypatch):
    from mcph import cli
    from mcph.eval import live

    config = suites_file(tmp_path, RUBRIC_SUITE, entry=', runners: {a: {command: [agent, "{mcp_config}"]}}')
    monkeypatch.setattr(live.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(cli, "run_plan", lambda config, plan, progress: [])

    result = eval_("--task", "plain", config=config)

    assert result.exit_code == 0, result.output


def test_the_flag_is_given_to_the_plan(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from mcph import cli

    config = suites_file(tmp_path, "tasks: [{id: t, prompt: hi}]\n")
    planned = {}

    def plan_run(config, suites, **options):
        planned.update(options)
        return SimpleNamespace(describe=lambda: "no runs", runs=(), run_id="20261203T000000Z-abcdef")

    monkeypatch.setattr(cli, "plan_run", plan_run)
    monkeypatch.setattr(cli, "run_plan", lambda config, plan, progress: [])

    assert eval_("--no-judge", config=config).exit_code == 0
    assert planned["no_judge"] is True



# --- the rubrics of packs --------------------------------------------------------------------------------------------------------

PACK_SUITE = """
rubrics:
  order-handling:
    criteria:
      - {id: grounded, question: "Is every statement stated by a tool result?"}
tasks:
  - {id: scored, prompt: hi, rubrics: [acme.session_hygiene]}
  - {id: both, prompt: hi, rubrics: [order-handling, acme.session_hygiene]}
  - {id: of-the-file, prompt: hi, rubrics: [order-handling]}
  - {id: plain, prompt: hi}
"""


def with_a_pack(tmp_path, rubrics=None, extends="  - ./packs/acme\n") -> str:
    """``mcph.yaml`` next to a pack ``acme`` (version 1.0.0) that has the given rubric files, and the suite file."""
    write_pack(tmp_path / "packs" / "acme", rubrics={"hygiene.yaml": HYGIENE} if rubrics is None else rubrics)
    suite_file(tmp_path, PACK_SUITE)
    return config_file(tmp_path, f"extends:\n{extends}")


def test_the_help_says_that_a_task_may_name_the_rubrics_of_a_pack():
    output = " ".join(ANSI.sub("", eval_("--help").output).split())

    assert "(by their id, with a dot) of a pack under `extends`" in output
    assert "no code of a pack runs" in output


def test_with_no_judge_the_rubric_of_a_pack_that_a_task_names_is_off_and_the_report_says_which_rubric_and_which_pack(tmp_path):
    config = with_a_pack(tmp_path)
    report = tmp_path / "report.json"

    result = eval_("--trace", GATEWAY, str(tmp_path / "suite.yaml"), "--task", "both", "--no-judge", "--report", str(report), config=config)

    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert "  OFF    rubric.order-handling" in lines and "  OFF    rubric.acme.session_hygiene" in lines
    assert lines[-1] == "6 checks passed, 4 off."
    of_the_file, of_a_pack = json.loads(report.read_text())["results"][0]["checks"][-2:]
    suite_rubric = Rubric.model_validate({"criteria": [{"id": "grounded", "question": "Is every statement stated by a tool result?"}]})
    assert of_the_file["rubric"] == {"hash": rubric_hash(suite_rubric)}
    assert of_a_pack["rubric"]["pack"] == "acme" and of_a_pack["rubric"]["pack_version"] == "1.0.0"
    assert len(of_a_pack["rubric"]["hash"]) == 64 and of_a_pack["rubric"]["hash"] != of_the_file["rubric"]["hash"]


def test_the_packs_are_those_of_the_mcph_yaml_in_the_current_directory_when_none_is_given(tmp_path, monkeypatch):
    with_a_pack(tmp_path)
    monkeypatch.chdir(tmp_path)

    result = eval_("--trace", GATEWAY, "suite.yaml", "--task", "scored", "--no-judge")

    assert result.exit_code == 0, result.output
    assert "  OFF    rubric.acme.session_hygiene" in result.output.splitlines()


def test_a_suite_named_in_mcph_yaml_finds_the_rubrics_of_the_packs_of_the_same_file(tmp_path):
    write_pack(tmp_path / "packs" / "acme", rubrics={"hygiene.yaml": HYGIENE})
    suite_file(tmp_path, PACK_SUITE)
    config = config_file(tmp_path, "extends:\n  - ./packs/acme\neval:\n  suites:\n    - {name: order-tracking, path: suite.yaml}\n")

    result = eval_("--trace", GATEWAY, "order-tracking", "--task", "scored", "--no-judge", config=config)

    assert result.exit_code == 0, result.output
    assert "  OFF    rubric.acme.session_hygiene" in result.output.splitlines()


def test_a_rubric_of_a_pack_that_is_found_still_needs_a_judge_unless_no_judge_leaves_it_off(tmp_path):
    config = with_a_pack(tmp_path)
    suite = str(tmp_path / "suite.yaml")

    result = eval_("--trace", GATEWAY, suite, "--task", "scored", config=config)

    assert result.exit_code == 2
    assert result.output == (
        f"Error: rubrics need a judge to answer them, and none is chosen: {suite}:scored (acme.session_hygiene). "
        "Add one under `eval:` in mcph.yaml, for example `judges: {sonnet: {preset: claude, model: sonnet}}` and "
        "`judge: sonnet`. Or run with --no-judge to leave the rubrics off.\n"
    )


def test_a_rubric_that_no_pack_provides_is_an_error_that_lists_the_ones_there_are_and_says_what_to_do(tmp_path):
    config = with_a_pack(tmp_path, rubrics={"tone.yaml": TONE})

    result = eval_("--trace", GATEWAY, str(tmp_path / "suite.yaml"), "--task", "scored", "--no-judge", config=config)

    assert result.exit_code == 2
    assert result.output == (
        "Error: the task 'scored' is scored by the rubric 'acme.session_hygiene', which no pack under `extends` provides "
        "(the rubrics of the packs are: acme.tone). To use the rubric of another pack, add the pack to `extends` in mcph.yaml.\n"
    )


def test_the_error_suggests_the_closest_id_when_the_name_is_nearly_right(tmp_path):
    config = with_a_pack(tmp_path, rubrics={"hygiene.yaml": HYGIENE.replace("session_hygiene", "session_hygine")})

    result = eval_("--trace", GATEWAY, str(tmp_path / "suite.yaml"), "--task", "scored", "--no-judge", config=config)

    assert result.exit_code == 2
    assert "did you mean 'acme.session_hygine'?" in result.output


def test_without_a_mcph_yaml_there_is_no_pack_to_name_a_rubric_in(tmp_path, monkeypatch):
    suite_file(tmp_path, PACK_SUITE)
    monkeypatch.chdir(tmp_path)  # no mcph.yaml here, and none is given

    result = eval_("--trace", GATEWAY, "suite.yaml", "--task", "scored", "--no-judge")

    assert result.exit_code == 2
    assert result.output == (
        "Error: the task 'scored' is scored by the rubric 'acme.session_hygiene', which is of a pack, and there is no "
        "mcph.yaml to name packs in: they go under `extends` in it\n"
    )


def test_a_pack_with_a_rubric_file_that_cannot_be_read_is_an_error_when_a_task_names_a_rubric_of_a_pack(tmp_path):
    config = with_a_pack(tmp_path, rubrics={"hygiene.yaml": "id: ["})

    result = eval_("--trace", GATEWAY, str(tmp_path / "suite.yaml"), "--task", "scored", "--no-judge", config=config)

    assert result.exit_code == 2
    assert result.output.startswith("Error: invalid YAML in ") and "hygiene.yaml" in result.output


def test_a_pack_that_is_not_there_is_an_error_when_a_task_names_a_rubric_of_a_pack(tmp_path):
    config = with_a_pack(tmp_path, extends="  - ./packs/missing\n")

    result = eval_("--trace", GATEWAY, str(tmp_path / "suite.yaml"), "--task", "scored", "--no-judge", config=config)

    assert result.exit_code == 2
    assert result.output.startswith("Error: pack directory not found: ")


def test_mcph_yaml_is_not_read_for_a_task_that_names_no_rubric_of_a_pack(tmp_path):
    suite = suite_file(tmp_path, PACK_SUITE)
    broken = tmp_path / "broken.yaml"
    broken.write_text("servers: [")  # not even YAML

    for task in ("plain", "of-the-file"):  # a rubric of the file needs no pack
        result = eval_("--trace", GATEWAY, suite, "--task", task, "--no-judge", config=str(broken))
        assert result.exit_code == 0, result.output


def test_a_broken_mcph_yaml_is_an_error_for_a_task_that_names_a_rubric_of_a_pack(tmp_path):
    suite = suite_file(tmp_path, PACK_SUITE)
    broken = tmp_path / "broken.yaml"
    broken.write_text("servers: [")

    result = eval_("--trace", GATEWAY, suite, "--task", "scored", "--no-judge", config=str(broken))

    assert result.exit_code == 2
    assert result.output.startswith("Error: ")


def test_the_mcph_yaml_is_not_read_when_a_trace_is_held_against_no_suite(tmp_path):
    broken = tmp_path / "broken.yaml"
    broken.write_text("servers: [")

    assert eval_("--trace", GATEWAY, "--no-judge", config=str(broken)).exit_code == 0


def test_a_name_with_a_dot_that_is_no_id_is_refused_when_the_suite_is_read(tmp_path):
    suite = suite_file(tmp_path, "tasks:\n  - {id: a, rubrics: [Acme.One]}\n")

    result = eval_("--trace", GATEWAY, suite, "--task", "a", "--no-judge")

    assert result.exit_code == 2
    assert "a rubric of a pack is named by its id, `namespace.name`" in result.output


# --- the judges --------------------------------------------------------------------------------------------------------------------


def judged_config(tmp_path, judges: dict[str, Judge] | None = None, *, judge: str | None = "mine", entry: dict | None = None) -> tuple[str, str]:
    """``mcph.yaml`` with the suite ``order-tracking`` (RUBRIC_SUITE, in suite.yaml) and these judges (``mine``, a program that
    finds everything met, by default), ``judge`` the default one and ``entry`` more of what the suite says. It gives the
    file, and the name of the suite."""
    suite_file(tmp_path, RUBRIC_SUITE)
    section: dict = {
        "judges": {
            name: one.model_dump(exclude_defaults=True, exclude_none=True) for name, one in (judges or {"mine": command_judge()}).items()
        },
        "suites": [{"name": "order-tracking", "path": "suite.yaml", **(entry or {})}],
    }
    if judge:
        section["judge"] = judge
    path = tmp_path / "mcph.yaml"
    path.write_text(yaml.safe_dump({"servers": [{"name": "orders", "transport": "stdio", "command": "x"}], "eval": section}))
    return str(path), "order-tracking"


def judged(tmp_path, *args: str, **options):
    """``mcph eval --trace <the golden trace> order-tracking --task scored`` with the config of ``judged_config``."""
    config, suite = judged_config(tmp_path, **options)
    return eval_("--trace", GATEWAY, suite, "--task", "scored", *args, config=config)


def asked_in(path: Path) -> int:
    return len(path.read_text().splitlines()) if path.exists() else 0


def test_the_help_has_the_options_for_the_judge_and_the_cache():
    output = " ".join(re.sub(r"[│╭╮╰╯─]", " ", ANSI.sub("", eval_("--help").output)).split())  # the box and the wrapping taken out

    assert "--judge" in output and "judge of `eval: judges:` in mcph.yaml" in output
    assert "--no-cache" in output and "Ask the judge again" in output
    assert "Leave the rubrics of the tasks off" in output and "no judge is asked" in output
    assert "--require-scores" in output and "Fail a rubric that was skipped" in output


def test_a_judge_and_no_judge_together_are_an_error():
    result = eval_("--trace", GATEWAY, "--judge", "mine", "--no-judge")

    assert result.exit_code == 2
    assert result.output == "Error: --judge and --no-judge cannot be used together: --no-judge asks no judge\n"


def test_require_scores_and_no_judge_together_are_an_error():
    result = eval_("--trace", GATEWAY, "--require-scores", "--no-judge")

    assert result.exit_code == 2
    assert result.output == "Error: --require-scores and --no-judge cannot be used together: --no-judge leaves the rubrics off, so none is scored\n"


def test_the_judge_and_the_cache_are_given_to_the_plan(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from mcph import cli

    config = suites_file(tmp_path, "tasks: [{id: t, prompt: hi}]\n")
    planned = {}

    def plan_run(config, suites, **options):
        planned.update(options)
        return SimpleNamespace(describe=lambda: "no runs", runs=(), run_id="20261203T000000Z-abcdef")

    monkeypatch.setattr(cli, "plan_run", plan_run)
    monkeypatch.setattr(cli, "run_plan", lambda config, plan, progress: [])

    assert eval_("--judge", "gpt", "--no-cache", config=config).exit_code == 0
    assert (planned["judge"], planned["use_cache"], planned["no_judge"]) == ("gpt", False, False)


def test_a_trace_is_judged_by_the_default_judge_of_mcph_yaml_and_the_results_say_what_it_did(tmp_path):
    result = judged(tmp_path)

    assert result.exit_code == 0, result.output
    assert "mcph eval: judging with mine: 1 judgment to ask" in result.output
    assert f"mcph eval: [1/1] mine: {GATEWAY}: answered" in result.output
    assert "  OK     rubric.order-handling: 1.00" in result.output
    assert result.stdout.splitlines()[-1] == "Judge mine: 1 rubric judged."


def test_the_answers_are_kept_next_to_mcph_yaml_and_the_same_trace_is_not_judged_twice(tmp_path):
    counted = tmp_path / "counted"
    judges = {"mine": command_judge(count_in=str(counted))}
    judged(tmp_path, judges=judges)

    again = judged(tmp_path, judges=judges)

    assert asked_in(counted) == 1
    assert "mcph eval: judging with mine: 1 judgment in the cache, none to ask" in again.output
    assert again.stdout.splitlines()[-1] == "Judge mine: 1 rubric judged (1 from the cache)."
    assert len(list((tmp_path / ".mcph" / "judge").rglob("*.json"))) == 1
    assert (tmp_path / ".mcph" / ".gitignore").read_text() == "*\n"


def test_no_cache_asks_the_judge_again_and_keeps_the_new_answer(tmp_path):
    counted = tmp_path / "counted"
    judges = {"mine": command_judge(count_in=str(counted))}
    judged(tmp_path, judges=judges)

    again = judged(tmp_path, "--no-cache", judges=judges)

    assert asked_in(counted) == 2
    assert "judging with mine: 1 judgment to ask" in again.output and "in the cache" not in again.output
    assert judged(tmp_path, judges=judges).stdout.splitlines()[-1] == "Judge mine: 1 rubric judged (1 from the cache)."
    assert asked_in(counted) == 2


def test_the_judge_of_the_command_line_replaces_the_default(tmp_path):
    judges = {"mine": command_judge(), "strict": command_judge({"grounded": "not_met"})}

    result = judged(tmp_path, "--judge", "strict", judges=judges)

    assert result.exit_code == 1
    assert "judging with strict:" in result.output and "  FAIL   rubric.order-handling: score 0.00, at least 0.70 asked" in result.output
    assert result.stdout.splitlines()[-1] == "Judge strict: 1 rubric judged."


def test_a_suite_of_mcph_yaml_may_name_its_own_judge(tmp_path):
    judges = {"mine": command_judge(), "strict": command_judge({"grounded": "not_met"})}

    result = judged(tmp_path, judges=judges, entry={"judge": "strict"})

    assert result.exit_code == 1 and "judging with strict:" in result.output


def test_a_suite_file_is_judged_by_the_default_judge_of_mcph_yaml(tmp_path):
    config, _ = judged_config(tmp_path)

    result = eval_("--trace", GATEWAY, str(tmp_path / "suite.yaml"), "--task", "scored", config=config)

    assert result.exit_code == 0, result.output
    assert "judging with mine:" in result.output


def test_a_rubric_that_fails_fails_the_trace_and_the_exit_code_is_1(tmp_path):
    result = judged(tmp_path, judges={"mine": command_judge({"grounded": "not_met"})})

    assert result.exit_code == 1
    assert "  FAIL   rubric.order-handling: grounded (required): not met. evidence for grounded" in result.output


def test_a_judge_that_fails_leaves_the_rubric_skipped_with_the_reason_and_does_not_fail_the_trace(tmp_path):
    result = judged(tmp_path, judges={"mine": python_judge("import sys; print('no key', file=sys.stderr); sys.exit(1)")})

    assert result.exit_code == 0, result.output
    assert (
        "  SKIP   rubric.order-handling: the judge failed: the command exited with 1 (the end of its standard error: no key)"
        in result.output
    )
    assert result.stdout.splitlines()[-1] == "Judge mine: 1 rubric judged (1 failed)."


def test_with_require_scores_a_rubric_that_was_skipped_is_a_failure_in_the_text_the_report_and_the_junit_file(tmp_path):
    report, junit = tmp_path / "report.json", tmp_path / "junit.xml"
    failing = {"mine": python_judge("import sys; print('no key', file=sys.stderr); sys.exit(1)")}
    reason = "skipped, which --require-scores does not allow: the judge failed: the command exited with 1 (the end of its standard error: no key)"

    result = judged(tmp_path, "--require-scores", "--report", str(report), "--junit", str(junit), judges=failing)

    assert result.exit_code == 1
    assert f"  FAIL   rubric.order-handling: {reason}\n" in result.output
    assert "1 of 7 checks failed, 2 off." in result.output
    assert result.stdout.splitlines()[-1] == "Judge mine: 1 rubric judged (1 failed)."  # that the judge failed is as true as it was
    (check,) = [c for c in json.loads(report.read_text())["results"][0]["checks"] if c["id"] == "rubric.order-handling"]
    assert (check["verdict"], check["problems"]) == ("fail", [reason]) and "reason" not in check
    assert f'<failure message="{reason}" type="CheckFailed">' in junit.read_text()


def test_with_require_scores_a_rubric_that_was_scored_is_as_it_was(tmp_path):
    plain = judged(tmp_path, "--no-cache")

    required = judged(tmp_path, "--require-scores", "--no-cache")

    assert required.exit_code == plain.exit_code == 0
    assert required.output == plain.output


def test_without_require_scores_a_rubric_that_was_skipped_is_left_out_of_the_failures(tmp_path):
    result = judged(tmp_path, judges={"mine": python_judge("import sys; sys.exit(1)")})

    assert result.exit_code == 0 and "  SKIP   rubric.order-handling: the judge failed" in result.output


def test_a_judge_that_is_not_one_of_the_judges_is_an_error_that_lists_them(tmp_path):
    result = judged(tmp_path, "--judge", "gemini")

    assert result.exit_code == 2
    assert result.output == "Error: no judge named 'gemini' (known: mine)\n"


def test_a_rubric_with_no_default_judge_is_refused_and_the_error_lists_the_judges(tmp_path):
    result = judged(tmp_path, judge=None)

    assert result.exit_code == 2
    assert result.output == (
        "Error: rubrics need a judge to answer them, and none is chosen: order-tracking:scored (order-handling). "
        "Name one with --judge, or set the default in `eval: judge:` of mcph.yaml (the judges are: mine). "
        "Or run with --no-judge to leave the rubrics off.\n"
    )


def test_a_rubric_with_a_judge_named_on_the_command_line_needs_no_default(tmp_path):
    result = judged(tmp_path, "--judge", "mine", judge=None)

    assert result.exit_code == 0, result.output


def test_a_rubric_when_mcph_yaml_has_no_judges_is_refused_with_how_to_add_one(tmp_path):
    suite_file(tmp_path, RUBRIC_SUITE)
    config = config_file(tmp_path, "eval:\n  suites:\n    - {name: order-tracking, path: suite.yaml}\n")

    result = eval_("--trace", GATEWAY, "order-tracking", "--task", "scored", config=config)

    assert result.exit_code == 2
    assert "Add one under `eval:` in mcph.yaml, for example `judges: {sonnet: {preset: claude, model: sonnet}}`" in result.output


def test_the_program_of_the_judge_has_to_be_there(tmp_path):
    result = judged(tmp_path, judges={"mine": Judge(command=["no-such-judge-anywhere"])})

    assert result.exit_code == 2
    assert result.output == "Error: the command 'no-such-judge-anywhere' of the judge 'mine' was not found: is it installed, and on the PATH?\n"


def test_a_rubric_that_no_pack_provides_is_said_before_the_judge_is_looked_for(tmp_path):
    config, _ = judged_config(tmp_path, judges={"mine": Judge(command=["no-such-judge-anywhere"])})
    suite_file(tmp_path, "tasks: [{id: scored, prompt: hi, rubrics: [acme.unknown]}]\n")

    result = eval_("--trace", GATEWAY, "order-tracking", "--task", "scored", config=config)

    assert result.exit_code == 2 and "which no pack under `extends` provides" in result.output


def test_no_judge_asks_nothing_though_a_judge_is_configured(tmp_path):
    counted = tmp_path / "counted"

    result = judged(tmp_path, "--no-judge", judges={"mine": command_judge(count_in=str(counted))})

    assert result.exit_code == 0 and "  OFF    rubric.order-handling" in result.output
    assert asked_in(counted) == 0 and "Judge " not in result.output


def test_a_task_that_names_no_rubric_asks_nothing(tmp_path):
    counted = tmp_path / "counted"
    config, suite = judged_config(tmp_path, judges={"mine": command_judge(count_in=str(counted))})

    result = eval_("--trace", GATEWAY, suite, "--task", "plain", config=config)

    assert result.exit_code == 0, result.output
    assert asked_in(counted) == 0 and "Judge " not in result.output


def test_a_judge_that_is_named_has_to_exist_even_when_nothing_needs_it(tmp_path):
    config, suite = judged_config(tmp_path)

    result = eval_("--trace", GATEWAY, suite, "--task", "plain", "--judge", "gemini", config=config)

    assert result.exit_code == 2 and result.output == "Error: no judge named 'gemini' (known: mine)\n"


def test_a_judge_that_is_named_and_exists_is_fine_when_nothing_needs_it(tmp_path):
    config, suite = judged_config(tmp_path)

    assert eval_("--trace", GATEWAY, suite, "--task", "plain", "--judge", "mine", config=config).exit_code == 0


# --- trace directories and replay runner -------------------------------------------------------------------------------


def test_eval_trace_accepts_directory(tmp_path):
    from mcph.trace import TraceWriter, Upstream

    traces_dir = tmp_path / "traces"
    traces_dir.mkdir()
    t1 = traces_dir / "t1.jsonl"
    with TraceWriter(t1, proxy_mode="reserialized", upstream=Upstream(transport="stdio", name="orders"), session_id="sess-t1") as w:
        w.message("client_to_server", '{"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}')
        w.end()

    result = eval_("--trace", str(traces_dir))

    assert result.exit_code == 0, result.output
    assert f"Checks of {t1}" in result.output
    assert "6 checks passed, 2 off." in result.output


def test_eval_trace_directory_matches_multiple_suite_tasks(tmp_path):
    from mcph.trace import TraceWriter, Upstream

    traces_dir = tmp_path / "traces"
    traces_dir.mkdir()
    t1 = traces_dir / "cancel-order.jsonl"
    with TraceWriter(t1, proxy_mode="reserialized", upstream=Upstream(transport="stdio", name="orders"), session_id="sess-cancel") as w:
        w.message("client_to_server", '{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "cancel_order", "arguments": {}}}')
        w.message("server_to_client", '{"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "ok"}]}}')
        w.end()
    t2 = traces_dir / "track-order.jsonl"
    with TraceWriter(t2, proxy_mode="reserialized", upstream=Upstream(transport="stdio", name="orders"), session_id="sess-track") as w:
        w.message("client_to_server", '{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "track_order", "arguments": {}}}')
        w.message("server_to_client", '{"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "ok"}]}}')
        w.end()

    suite = suite_file(
        tmp_path,
        """
        tasks:
          - id: cancel-order
            expect_tools: [cancel_order]
          - id: track-order
            expect_tools: [track_order]
        """,
    )

    result = eval_(suite, "--trace", str(traces_dir))

    assert result.exit_code == 0, result.output
    assert "task cancel-order" in result.output
    assert "task track-order" in result.output
    assert "All 2 traces passed." in result.output


def test_eval_run_suite_with_replay_runner_and_trace_directory(tmp_path):
    from mcph.trace import TraceWriter, Upstream

    traces_dir = tmp_path / "traces"
    traces_dir.mkdir()
    t1 = traces_dir / "cancel.jsonl"
    with TraceWriter(t1, proxy_mode="reserialized", upstream=Upstream(transport="stdio", name="orders"), session_id="sess-replay") as w:
        w.message("client_to_server", '{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "cancel_order", "arguments": {}}}')
        w.message("server_to_client", '{"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "ok"}]}}')
        w.end()

    suite_path = tmp_path / "suite.yaml"
    suite_path.write_text("tasks:\n  - {id: cancel, expect_tools: [cancel_order]}\n")

    cfg_text = (
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "eval:\n"
        "  suites:\n"
        "    - name: replay-suite\n"
        "      path: suite.yaml\n"
        "      runner: replay\n"
        "      trace: traces/\n"
        "      runners:\n"
        "        replay: {preset: replay}\n"
    )
    cfg_path = tmp_path / "mcph.yaml"
    cfg_path.write_text(cfg_text)

    result = eval_("replay-suite", config=str(cfg_path))

    assert result.exit_code == 0, result.output
    assert "replay-suite cancel" in result.output
    assert "OK     expect_tools" in result.output


def test_eval_run_suite_with_replay_runner_generates_json_and_junit_reports(tmp_path):
    from mcph.trace import TraceWriter, Upstream

    traces_dir = tmp_path / "golden"
    traces_dir.mkdir()
    t1 = traces_dir / "my-task.jsonl"
    with TraceWriter(t1, proxy_mode="reserialized", upstream=Upstream(transport="stdio", name="orders"), session_id="sess-rep") as w:
        w.message("client_to_server", '{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "do_task", "arguments": {}}}')
        w.message("server_to_client", '{"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "ok"}]}}')
        w.end()

    suite_path = tmp_path / "suite.yaml"
    suite_path.write_text("tasks:\n  - {id: my-task, expect_tools: [do_task]}\n")

    cfg_text = (
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "agents:\n"
        "  golden:\n"
        "    preset: replay\n"
        "    trace: golden/\n"
        "eval:\n"
        "  suites:\n"
        "    - name: regression\n"
        "      path: suite.yaml\n"
        "      agent: golden\n"
    )
    cfg_path = tmp_path / "mcph.yaml"
    cfg_path.write_text(cfg_text)

    report_file = tmp_path / "report.json"
    junit_file = tmp_path / "junit.xml"

    result = eval_("regression", "--report", str(report_file), "--junit", str(junit_file), config=str(cfg_path))

    assert result.exit_code == 0, result.output
    report_data = json.loads(report_file.read_text())
    assert report_data["passed"] is True
    assert report_data["cells"][0]["runner"] == "golden"
    assert report_data["results"][0]["run"]["agent"]["preset"] == "replay"
    assert report_data["results"][0]["trace"] == str(t1)

    junit_text = junit_file.read_text()
    assert 'name="expect_tools"' in junit_text


def test_a_judge_that_is_named_needs_an_mcph_yaml_to_be_found_in(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    result = eval_("--trace", GATEWAY, "--judge", "mine")

    assert result.exit_code == 2 and result.output == "Error: --judge names a judge of mcph.yaml, and there is no mcph.yaml\n"


def test_the_report_says_who_judged_the_rubric_and_what_the_judges_did(tmp_path):
    report = tmp_path / "report.json"

    result = judged(tmp_path, "--report", str(report))

    assert result.exit_code == 0, result.output
    data = json.loads(report.read_text())
    (check,) = [c for c in data["results"][0]["checks"] if c["id"] == "rubric.order-handling"]
    assert check["judge"] == {"name": "mine", "kind": "command", "prompt_version": 1, "samples": 1, "cached": False}
    assert data["summary"]["judges"] == [{"name": "mine", "rubrics": 1, "cached": 0, "failed": 0}]


def test_the_samples_of_the_judge_are_asked_and_the_answers_that_differ_are_not_a_verdict(tmp_path):
    counted = tmp_path / "counted"
    flip = tmp_path / "flip"
    code = f"""
        import json, os, re, sys
        prompt = sys.stdin.read()
        with open({str(counted)!r}, "a") as file:
            file.write("asked\\n")
        try:  # creating the file is what makes the first of the asks the first
            os.close(os.open({str(flip)!r}, os.O_CREAT | os.O_EXCL))
            first = True
        except FileExistsError:
            first = False
        ids = re.findall(r"^- id: (\\S+)$", prompt, re.MULTILINE)
        print(json.dumps({{"criteria": [{{"id": i, "evidence": "e", "verdict": "met" if first else "not_met"}} for i in ids]}}))
    """
    judges = {"mine": python_judge(code, samples=2, concurrency=1)}  # one after the other: the first ask is the first sample

    result = judged(tmp_path, judges=judges)

    assert asked_in(counted) == 2
    assert "judging with mine: 2 judgments to ask" in result.output
    assert "The answers differ: 1 met, 1 not met." in result.output
    assert result.exit_code == 0 and "  SKIP   rubric.order-handling:" in result.output  # a required criterion that cannot be decided


# --- Provider Batch APIs CLI options ------------------------------------------------------------------------------------------


def test_eval_batch_submit_and_no_judge_conflict(tmp_path):
    config = suites_file(tmp_path, "tasks: [{id: t, prompt: hi}]\n")
    result = eval_("--batch-submit", "--no-judge", config=config)
    assert result.exit_code == 2
    assert "--batch-submit and --no-judge cannot be used together" in result.output


def test_eval_batch_submit_and_trace_conflict(tmp_path):
    config = suites_file(tmp_path, "tasks: [{id: t, prompt: hi}]\n")
    result = eval_("--batch-submit", "--trace", GATEWAY, config=config)
    assert result.exit_code == 2
    assert "--batch-submit: only for running the tasks" in result.output


def test_eval_batch_submit_prints_message_and_exits_0(tmp_path, monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from mcph import cli
    from mcph.eval.json_report import BatchEntry
    from mcph.eval import TraceResult, CheckResult, Verdict
    from mcph.eval.suite import CheckSettings

    config = suites_file(tmp_path, "tasks: [{id: t, prompt: hi}]\n")
    batch_entry = BatchEntry(
        id="msgbatch_123",
        provider="anthropic",
        judge="sonnet-batch",
        model="claude-3-5-sonnet",
        status="submitted",
        asks_count=5,
    )
    plan_obj = SimpleNamespace(
        describe=lambda: "1 run planned",
        runs=(),
        run_id="20261209T000000Z-batch",
        submitted_batches=[batch_entry],
    )

    monkeypatch.setattr(cli, "plan_run", lambda config, suites, **options: plan_obj)
    monkeypatch.setattr(
        cli,
        "run_plan",
        lambda config, plan, progress: [
            TraceResult(
                path="trace.jsonl",
                session_id="s1",
                started=datetime.now(UTC),
                duration_ms=10.0,
                task="t",
                settings=CheckSettings(),
                checks=(CheckResult("session_complete", Verdict.PASS),),
            )
        ],
    )

    report_path = tmp_path / "report.json"
    result = eval_("--batch-submit", "--report", str(report_path), config=config)

    assert result.exit_code == 0
    assert "batch msgbatch_123 submitted (5 judgments via anthropic)" in result.output
    assert "mcph report judge" in result.output

