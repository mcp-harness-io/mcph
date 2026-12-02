"""``mcph report diff``: what it says, and the exit codes that a CI job fails on."""

import json
import re
from pathlib import Path

import pytest
from result_builders import passed, report_of, result, runs
from typer.testing import CliRunner

from mcph.cli import app
from mcph.eval import build_run_report, format_run_report

runner = CliRunner()

ANSI = re.compile(r"\x1b\[[0-9;]*m")  # Typer forces colors when it detects GitHub Actions


def report_file(tmp_path, name: str, *groups, **options) -> str:
    """A run report on disk, as ``mcph eval --report`` writes it, for the runs of these tasks (a list each)."""
    path = tmp_path / name
    path.write_text(format_run_report(report_of(*groups, **options)))
    return str(path)


def diff(*args: str):
    return runner.invoke(app, ["report", "diff", *args])


def two(tmp_path, before, now):
    return report_file(tmp_path, "base.json", *before), report_file(tmp_path, "head.json", *now)


REGRESSED = ([runs([True] * 5)], [runs([False, False, False, False, True])])
IMPROVED = ([runs([False])], [runs([True])])


# --- what it says -----------------------------------------------------------------------------------------------------------------


def test_it_says_what_changed_between_two_reports(tmp_path):
    base, head = two(tmp_path, *REGRESSED)

    out = diff(base, head)

    assert out.exit_code == 0, out.output
    assert f"Base: {base} (mcph " in out.output and f"Head: {head} (mcph " in out.output
    assert "Regressions (1): tasks that passed in the base and do not pass in the head" in out.output
    assert "  order-cancellation  cancel-after-shipping  sonnet/orders  5/5 -> 1/5 FAIL" in out.output
    assert "    expect_tools failed in 4 of 5 runs (0 of 5 before): orders.cancel_order was not called" in out.output
    assert out.output.rstrip().endswith("Compared 1 task in cells: 1 regression, 0 improvements, 0 other changes, 0 unchanged.")


def test_it_writes_markdown_when_asked(tmp_path):
    base, head = two(tmp_path, *REGRESSED)

    out = diff(base, head, "--markdown")

    assert out.exit_code == 0, out.output
    assert out.output.startswith("### mcph report diff: 1 regression\n")
    assert "| order-cancellation | cancel-after-shipping | sonnet/orders | 5/5 | **1/5 FAIL** |" in out.output
    assert "Base:" not in out.output  # the plain text is not there as well


def test_a_cell_can_be_chosen_and_the_option_may_be_repeated(tmp_path):
    before = [runs([True], runner="a"), runs([True], runner="b"), runs([True], runner="c")]
    now = [runs([False], runner="a"), runs([False], runner="b"), runs([True], runner="c")]
    base, head = two(tmp_path, before, now)

    one = diff(base, head, "--cell", "b/orders")
    several = diff(base, head, "--cell", "a/orders", "--cell", "c/orders")

    assert one.output.rstrip().endswith("Compared 1 task in cells: 1 regression, 0 improvements, 0 other changes, 0 unchanged.")
    assert "b/orders" in one.output and "a/orders" not in one.output
    assert several.output.rstrip().endswith("Compared 2 tasks in cells: 1 regression, 0 improvements, 0 other changes, 1 unchanged.")


# --- the exit code ----------------------------------------------------------------------------------------------------------------


def test_a_regression_does_not_fail_the_command_unless_it_is_asked_to(tmp_path):
    base, head = two(tmp_path, *REGRESSED)

    assert diff(base, head).exit_code == 0
    assert diff(base, head, "--markdown").exit_code == 0


def test_a_regression_fails_the_command_when_it_is_asked_to_and_the_text_is_written_all_the_same(tmp_path):
    base, head = two(tmp_path, *REGRESSED)

    plain = diff(base, head, "--fail-on-regression")
    markdown = diff(base, head, "--fail-on-regression", "--markdown")

    assert plain.exit_code == markdown.exit_code == 1
    assert "Regressions (1)" in plain.output and "#### Regressions (1)" in markdown.output


@pytest.mark.parametrize(
    ("before", "now"),
    [
        IMPROVED,
        ([runs([True])], [runs([True])]),
        ([runs([True] * 5, required=0.8)], [runs([True, True, True, True, False], required=0.8)]),  # what the suite accepts
        ([runs([False] * 5)], [runs([False, False, False, False, True])]),  # it did not pass before either
    ],
)
def test_without_a_regression_the_command_does_not_fail_when_it_is_asked_to(tmp_path, before, now):
    base, head = two(tmp_path, before, now)

    assert diff(base, head, "--fail-on-regression").exit_code == 0


def test_two_equal_reports_have_nothing_to_report_and_do_not_fail(tmp_path):
    base, head = two(tmp_path, [runs([True]), runs([False], task="other")], [runs([True]), runs([False], task="other")])

    out = diff(base, head, "--fail-on-regression")

    assert out.exit_code == 0
    assert out.output.rstrip().endswith("Compared 2 tasks in cells: 0 regressions, 0 improvements, 0 other changes, 2 unchanged.")


# --- what cannot be compared: exit code 2, and the reason ------------------------------------------------------------------------------


def test_a_file_that_is_not_there_ends_with_2(tmp_path):
    base, _ = two(tmp_path, *REGRESSED)

    out = diff(base, str(tmp_path / "missing.json"))

    assert out.exit_code == 2
    assert "does not exist" in " ".join(ANSI.sub("", out.output).replace("│", " ").split())  # the error is in a box, and wraps


def test_a_directory_is_not_a_report(tmp_path):
    base, _ = two(tmp_path, *REGRESSED)

    out = diff(base, str(tmp_path))

    assert out.exit_code == 2


def test_a_file_that_is_not_a_run_report_ends_with_2_and_says_what_is_wrong_with_it(tmp_path):
    base, _ = two(tmp_path, *REGRESSED)
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"hello": "world"}))

    out = diff(base, str(other))

    assert out.exit_code == 2
    assert out.output == f"Error: {other} is not a run report of mcph eval: it has no `schema_version` at its top level\n"


def test_a_report_of_a_version_that_this_mcph_does_not_read_ends_with_2(tmp_path):
    base, head = two(tmp_path, *REGRESSED)
    path = Path(head)
    data = json.loads(path.read_text())
    data["schema_version"] = 2
    path.write_text(json.dumps(data))

    out = diff(base, head)

    assert out.exit_code == 2
    assert f"Error: {head} is of version 2 of the run report, and this mcph reads version 1" in out.output


def test_a_report_of_recorded_traces_has_no_runs_to_compare_and_ends_with_2(tmp_path):
    base, _ = two(tmp_path, *REGRESSED)
    recorded = tmp_path / "recorded.json"
    recorded.write_text(format_run_report(build_run_report([result(passed("a"), suite="s", task="t")])))

    out = diff(base, str(recorded), "--fail-on-regression")

    assert out.exit_code == 2
    assert out.output == f"Error: {recorded} has no runs that mcph eval made, so there is nothing to compare (a report of recorded traces has none)\n"


def test_reports_that_have_no_task_in_a_cell_in_common_end_with_2_so_that_a_comparison_of_nothing_does_not_pass(tmp_path):
    base, head = two(tmp_path, [runs([True], task="a")], [runs([True], task="b")])

    out = diff(base, head, "--fail-on-regression")

    assert out.exit_code == 2
    assert out.output.startswith("Error: the two reports have no task in a cell in common")


def test_a_cell_that_neither_report_has_ends_with_2_and_lists_the_cells_there_are(tmp_path):
    base, head = two(tmp_path, *REGRESSED)

    out = diff(base, head, "--cell", "nope")

    assert out.exit_code == 2
    assert out.output == "Error: no cell 'nope' in either report (known: sonnet/orders)\n"


# --- the help ------------------------------------------------------------------------------------------------------------------------


def test_the_help_of_the_group_lists_diff_and_the_help_of_diff_has_its_options():
    group = ANSI.sub("", runner.invoke(app, ["report", "--help"]).output)
    command = ANSI.sub("", diff("--help").output)

    assert "diff" in group and "run reports" in group
    for option in ("--cell", "--fail-on-regression", "--markdown"):
        assert option in command
    assert "regression" in command and "Exits with 0" in command


def test_the_report_group_without_a_command_shows_its_help():
    out = runner.invoke(app, ["report"])

    assert "diff" in ANSI.sub("", out.output)
