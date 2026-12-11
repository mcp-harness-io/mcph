"""``mcph report diff``: what it says, and the exit codes that a CI job fails on."""

import json
import re
from pathlib import Path

import pytest
from result_builders import SONNET, judge_record, passed, report_of, result, runs, scored_runs, varied_results
from typer.testing import CliRunner

from mcph.cli import app
from mcph.eval import CriterionVerdict, build_run_report, format_results, format_run_report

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


# --- the mean scores of rubrics ---------------------------------------------------------------------------------------------------------

STEADY = ([scored_runs([{}, {}])], [scored_runs([{}, {}])])
FALLEN = ([scored_runs([{}, {}])], [scored_runs([{}, {"reads_before_writes": CriterionVerdict.NOT_MET}])])
"""The mean score of a rubric stays at 1.00, and falls to 0.88 (the task still passes, as its rubric asks for 0.70)."""


def test_it_lists_the_means_of_the_rubrics_that_changed_with_or_without_a_score_drop(tmp_path):
    base, head = two(tmp_path, *FALLEN)

    plain = diff(base, head)
    asked = diff(base, head, "--score-drop", "0.1")
    markdown = diff(base, head, "--score-drop", "0.1", "--markdown")

    assert "  order-cancellation  cancel-after-shipping  sonnet/orders  order-handling  1.00 -> 0.88  -0.12\n" in plain.output
    assert "DROP" not in plain.output
    assert "  order-cancellation  cancel-after-shipping  sonnet/orders  order-handling  1.00 -> 0.88  -0.12 DROP\n" in asked.output
    assert asked.output.rstrip().endswith("Compared 1 mean score of rubrics: 1 changed, 0 unchanged; 1 score drop (a fall of 0.10 or more).")
    assert markdown.output.startswith("### mcph report diff: 1 score drop\n")
    assert "| order-cancellation | cancel-after-shipping | sonnet/orders | order-handling | 1.00 | **0.88** | -0.12 **DROP** |" in markdown.output
    assert plain.exit_code == asked.exit_code == markdown.exit_code == 0


def test_a_fall_of_a_mean_fails_the_command_only_with_a_score_drop_and_when_it_is_asked_to_fail_on_regression(tmp_path):
    base, head = two(tmp_path, *FALLEN)

    assert diff(base, head, "--fail-on-regression").exit_code == 0  # no --score-drop: the means are only shown
    assert diff(base, head, "--score-drop", "0.1").exit_code == 0  # no --fail-on-regression: the drop is only shown
    assert diff(base, head, "--score-drop", "0.2", "--fail-on-regression").exit_code == 0  # the mean fell by less
    plain = diff(base, head, "--score-drop", "0.1", "--fail-on-regression")
    markdown = diff(base, head, "--score-drop", "0.1", "--fail-on-regression", "--markdown")

    assert plain.exit_code == markdown.exit_code == 1
    assert "DROP" in plain.output and "**DROP**" in markdown.output  # what is written is the same


def test_a_mean_that_is_the_same_is_no_score_drop_and_a_rise_is_none(tmp_path):
    rise = ([scored_runs([{}, {"reads_before_writes": CriterionVerdict.NOT_MET}])], [scored_runs([{}, {}])])

    for before, now in (STEADY, rise):
        base, head = two(tmp_path, before, now)

        assert diff(base, head, "--score-drop", "0.01", "--fail-on-regression").exit_code == 0


@pytest.mark.parametrize("value", ["0", "-0.1", "1.5"])
def test_a_score_drop_that_is_not_more_than_0_and_at_most_1_ends_with_2(tmp_path, value):
    base, head = two(tmp_path, *STEADY)

    out = diff(base, head, f"--score-drop={value}")

    assert out.exit_code == 2
    assert out.output.startswith("Error: --score-drop is the fall of a mean score to flag, a share of the weight of the rubric: more than 0, and at most 1")


def test_a_score_drop_asked_of_reports_without_a_rubric_in_common_ends_with_2_so_that_nothing_compared_does_not_pass(tmp_path):
    base, head = two(tmp_path, *REGRESSED)

    out = diff(base, head, "--score-drop", "0.1", "--fail-on-regression")

    assert out.exit_code == 2
    assert out.output.startswith("Error: --score-drop compares the mean scores of rubrics, and the two reports have no rubric of a task in a cell in common")


def test_scores_that_cannot_be_compared_are_said_so_and_a_score_drop_asked_of_them_ends_with_2(tmp_path):
    haiku = judge_record("haiku", model="claude-haiku-4-5")
    base, head = two(tmp_path, [scored_runs([{}, {}], judge=SONNET)], [scored_runs([{}, {"reads_before_writes": CriterionVerdict.NOT_MET}], judge=haiku)])

    plain = diff(base, head, "--fail-on-regression")
    asked = diff(base, head, "--score-drop", "0.1")

    assert plain.exit_code == 0
    assert "Scores of order-handling are not comparable: the judge was sonnet (claude-sonnet-5-5) in the base and haiku (claude-haiku-4-5) in the head." in plain.output
    assert "(not comparable)" in plain.output and "DROP" not in plain.output
    assert asked.exit_code == 2
    assert asked.output.startswith("Error: --score-drop compares the mean scores of rubrics, and the scores of the two reports cannot be compared: the judge was sonnet")


def test_a_rubric_of_the_head_that_was_skipped_fails_the_command_that_requires_scores_without_asking_for_a_regression(tmp_path):
    base, head = two(tmp_path, [scored_runs([{}, {}])], [scored_runs([{}, None])])

    out = diff(base, head, "--require-scores")
    markdown = diff(base, head, "--require-scores", "--markdown")

    assert out.exit_code == markdown.exit_code == 1
    assert "Not scored in the head (1): rubrics that were skipped in some runs, which --require-scores does not allow" in out.output
    assert "run 2  the judge failed: it did not answer in time" in out.output
    assert markdown.output.startswith("### mcph report diff: 1 rubric not scored\n")
    assert diff(base, head).exit_code == 0  # without --require-scores a skipped rubric is only a mean of fewer runs
    assert "Not scored" not in diff(base, head).output


def test_a_head_in_which_every_rubric_was_scored_passes_the_command_that_requires_scores(tmp_path):
    base, head = two(tmp_path, *STEADY)

    out = diff(base, head, "--require-scores", "--score-drop", "0.1", "--fail-on-regression")

    assert out.exit_code == 0
    assert "Not scored" not in out.output


def test_a_rubric_of_the_base_that_was_skipped_is_no_matter_when_scores_are_required_of_the_head(tmp_path):
    base, head = two(tmp_path, [scored_runs([{}, None])], [scored_runs([{}, {}])])

    assert diff(base, head, "--require-scores").exit_code == 0


# --- mcph report judge -------------------------------------------------------------------------------------------------------


def test_report_judge_with_no_batches_fails_with_exit_code_2(tmp_path):
    report_path = tmp_path / "report.json"
    report_path.write_text(format_run_report(report_of(runs([True]))), encoding="utf-8")

    out = runner.invoke(app, ["report", "judge", str(report_path)])

    assert out.exit_code == 2
    assert "has no submitted batches to judge" in out.output


def test_report_judge_collects_results_and_updates_report(tmp_path, monkeypatch):
    from datetime import UTC, datetime
    from mcph.eval.json_report import BatchEntry, build_run_report
    from mcph.eval import TraceResult, CheckResult, Verdict
    from mcph.eval.suite import CheckSettings

    batch_report_path = tmp_path / "batch-report.json"
    batch_entry = BatchEntry(
        id="msgbatch_test123",
        provider="anthropic",
        judge="sonnet-batch",
        model="claude-3-5-sonnet",
        status="submitted",
        asks_count=1,
    )
    result = TraceResult(
        path=str(tmp_path / "trace.jsonl"),
        session_id="s1",
        started=datetime.now(UTC),
        duration_ms=100.0,
        task="cancel",
        settings=CheckSettings(),
        checks=(CheckResult("session_complete", Verdict.PASS),),
    )
    report = build_run_report([result], batches=[batch_entry])
    batch_report_path.write_text(format_run_report(report), encoding="utf-8")

    async def mock_collect(rep, cache_dir, timeout=3600.0, progress=lambda msg: None):
        updated_batch = BatchEntry(
            id=batch_entry.id,
            provider=batch_entry.provider,
            judge=batch_entry.judge,
            model=batch_entry.model,
            status="completed",
            asks_count=batch_entry.asks_count,
        )
        return build_run_report([result], batches=[updated_batch])

    monkeypatch.setattr("mcph.cli.collect_batch_report", mock_collect)

    out = runner.invoke(app, ["report", "judge", str(batch_report_path)])

    assert out.exit_code == 0
    assert "updated report written to" in out.output
    # Check that file was updated on disk
    updated_disk = json.loads(batch_report_path.read_text(encoding="utf-8"))
    assert updated_disk["batches"][0]["status"] == "completed"



# --- the help ------------------------------------------------------------------------------------------------------------------------


def test_the_help_of_the_group_lists_diff_and_the_help_of_diff_has_its_options():
    group = ANSI.sub("", runner.invoke(app, ["report", "--help"]).output)
    command = ANSI.sub("", diff("--help").output)

    assert "diff" in group and "print" in group and "run reports" in group
    for option in ("--cell", "--fail-on-regression", "--markdown", "--score-drop", "--require-scores"):
        assert option in command
    assert "regression" in command and "Exits with 0" in command


def test_the_report_group_without_a_command_shows_its_help():
    out = runner.invoke(app, ["report"])

    assert "diff" in ANSI.sub("", out.output) and "print" in ANSI.sub("", out.output)


# --- mcph report print ---------------------------------------------------------------------------------------------------------------


def printed(*args: str):
    return runner.invoke(app, ["report", "print", *args])


def results_file(tmp_path, results, name: str = "report.json") -> str:
    path = tmp_path / name
    path.write_text(format_run_report(build_run_report(results)))
    return str(path)


def test_it_prints_the_text_that_mcph_eval_printed(tmp_path):
    results = varied_results()

    out = printed(results_file(tmp_path, results))

    assert out.exit_code == 0, out.output
    assert out.output == format_results(results) + "\n"  # the text of `mcph eval`, which is echoed with a newline


def test_it_prints_the_report_of_recorded_traces_as_mcph_eval_printed_them(tmp_path):
    results = [result(passed("expect_tools"), task="t", path="trace-1.jsonl"), result(passed("session_complete"), path="trace-2.jsonl")]

    out = printed(results_file(tmp_path, results))

    assert out.exit_code == 0
    assert out.output == format_results(results) + "\n"
    assert out.output.startswith("Checks of trace-1.jsonl (task t)\n")


def test_it_does_not_judge_what_it_prints_so_a_run_that_failed_is_exit_code_0(tmp_path):
    results = runs([False, False])

    out = printed(results_file(tmp_path, results))

    assert out.exit_code == 0
    assert "FAIL   expect_tools: orders.cancel_order was not called" in out.output
    assert out.output.rstrip().endswith("2 of 2 traces failed.")


def test_a_report_without_results_prints_nothing(tmp_path):
    out = printed(results_file(tmp_path, []))

    assert out.exit_code == 0 and out.output == "\n"


def test_a_file_that_is_not_a_run_report_ends_with_2_when_it_is_printed_too(tmp_path):
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"hello": "world"}))

    out = printed(str(other))

    assert out.exit_code == 2
    assert out.output == f"Error: {other} is not a run report of mcph eval: it has no `schema_version` at its top level\n"


def test_a_report_of_a_version_that_this_mcph_does_not_read_is_not_printed(tmp_path):
    path = Path(results_file(tmp_path, runs([True])))
    data = json.loads(path.read_text())
    data["schema_version"] = 2
    path.write_text(json.dumps(data))

    out = printed(str(path))

    assert out.exit_code == 2
    assert f"Error: {path} is of version 2 of the run report, and this mcph reads version 1" in out.output


def test_a_report_whose_results_do_not_fit_its_cells_ends_with_2(tmp_path):
    path = Path(results_file(tmp_path, runs([True])))
    data = json.loads(path.read_text())
    data["cells"] = []
    path.write_text(json.dumps(data))

    out = printed(str(path))

    assert out.exit_code == 2
    assert out.output == "Error: the report has a result in the cell 'sonnet/orders' of the suite 'order-cancellation', and no such cell in its `cells`\n"


def test_a_file_that_is_not_there_or_is_a_directory_is_refused_before_it_is_read(tmp_path):
    missing = printed(str(tmp_path / "missing.json"))
    directory = printed(str(tmp_path))

    assert missing.exit_code == directory.exit_code == 2
    assert "does not exist" in " ".join(ANSI.sub("", missing.output).replace("│", " ").split())


def test_the_help_of_print_says_what_it_prints_and_when_it_fails():
    command = " ".join(ANSI.sub("", printed("--help").output).replace("│", " ").split())

    assert "Print a run report as `mcph eval run` printed it" in command
    assert "Exits with 0 when the report could be read, whatever it says" in command
