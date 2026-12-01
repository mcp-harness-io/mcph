import textwrap
from pathlib import Path

from typer.testing import CliRunner

from mcph.cli import app

runner = CliRunner()

GOLDEN = Path(__file__).parent / "trace" / "golden"
GATEWAY = str(GOLDEN / "session_gateway.jsonl")
BASIC = str(GOLDEN / "session_basic.jsonl")


def suite_file(tmp_path, text: str) -> str:
    path = tmp_path / "suite.yaml"
    path.write_text(textwrap.dedent(text))
    return str(path)


def eval_(*args: str):
    return runner.invoke(app, ["eval", *args])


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


def test_without_a_trace_it_says_what_it_needs_and_exits_with_2():
    result = eval_()

    assert result.exit_code == 2
    assert result.output == "Error: give the trace to check with --trace FILE (mcph eval checks recorded traces for now)\n"


def test_a_suite_without_a_trace_is_the_same_error(tmp_path):
    result = eval_(suite_file(tmp_path, "tasks: []\n"))

    assert result.exit_code == 2
    assert "give the trace to check with --trace FILE" in result.output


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


def test_a_suite_that_is_a_directory_is_a_usage_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    result = eval_(".", "--trace", GATEWAY)

    assert result.exit_code == 2
    assert "is a directory" in result.output
