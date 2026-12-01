import json
import re
import textwrap
from pathlib import Path
from xml.etree import ElementTree as ET

from typer.testing import CliRunner

from mcph.cli import app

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
    return runner.invoke(app, [*(["-c", config] if config else []), "eval", *args])


def config_file(tmp_path, text: str = "") -> str:
    path = tmp_path / "mcph.yaml"
    path.write_text("servers:\n  - {name: orders, transport: stdio, command: x}\n" + text)
    return str(path)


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
    assert result.output.splitlines()[-1] == "3 of 6 checks failed, 2 off."


def test_several_traces_are_checked_and_one_that_fails_fails_the_run():
    result = eval_("--trace", GATEWAY, "--trace", BASIC)

    assert result.exit_code == 1
    assert f"Checks of {GATEWAY}" in result.output and f"Checks of {BASIC}" in result.output
    assert result.output.splitlines()[-1] == "1 of 2 traces failed."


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


def test_without_a_suite_or_a_trace_there_is_nothing_to_run_when_mcph_yaml_says_nothing_either(tmp_path):
    result = eval_(config=config_file(tmp_path))

    assert result.exit_code == 2
    assert result.output.startswith("Error: there are no suites to run: give suite files or a directory of them")


def test_without_a_runner_in_mcph_yaml_a_suite_cannot_run_anything_and_says_how_to_add_one(tmp_path):
    result = eval_(suite_file(tmp_path, "tasks: [{id: a, prompt: hi}]\n"), config=config_file(tmp_path))

    assert result.exit_code == 2
    assert result.output.startswith("Error: there is no runner to run an agent with: add `eval: runners:` to mcph.yaml")


def test_the_choice_of_runners_models_and_targets_is_only_for_running_tasks():
    result = eval_("--trace", GATEWAY, "--runner", "a", "--model", "m", "--target", "orders")

    assert result.exit_code == 2
    assert result.output == "Error: --runner, --model, --target: only for running the tasks, not for checking a trace\n"


def test_a_trace_is_held_against_one_suite_file(tmp_path):
    first = suite_file(tmp_path, "tasks: [{id: a}]\n")
    second = tmp_path / "second.yaml"
    second.write_text("tasks: [{id: b}]\n")

    several = eval_(first, str(second), "--trace", GATEWAY)
    directory = eval_(str(tmp_path), "--trace", GATEWAY)

    for result in (several, directory):
        assert result.exit_code == 2
        assert result.output == "Error: a trace is held against one suite file: give one file\n"


def test_a_task_without_a_suite_is_an_error():
    result = eval_("--trace", GATEWAY, "--task", "x")

    assert result.exit_code == 2
    assert result.output == "Error: --task names a task of a suite file: give the suite\n"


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


def test_a_suite_that_does_not_exist_is_a_usage_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    result = eval_("missing.yaml", "--trace", GATEWAY)

    assert result.exit_code == 2
    assert "does not exist" in result.output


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

    config = config_file(tmp_path, "eval: {runners: {a: {command: [agent, '{mcp_config}']}}}\n")
    suite = suite_file(tmp_path, "tasks: [{id: t, prompt: hi}]\n")
    echoed: list[tuple[str, bool]] = []
    monkeypatch.setattr(cli.typer, "echo", lambda message="", err=False, **options: echoed.append((str(message), err)))
    monkeypatch.setattr(cli, "plan_run", lambda *args: SimpleNamespace(describe=lambda: "2 runs: so many"))

    def run_plan(config, plan, progress):
        progress("[1/2] a/orders s t: running agent")
        return []

    monkeypatch.setattr(cli, "run_plan", run_plan)

    result = eval_(suite, config=config)

    assert result.exit_code == 0
    assert ("mcph eval: 2 runs: so many", True) in echoed
    assert ("mcph eval: [1/2] a/orders s t: running agent", True) in echoed
    assert not [message for message, err in echoed if not err and message.startswith("mcph eval:")]
