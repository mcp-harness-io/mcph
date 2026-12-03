"""The text of ``mcph report diff``: plain, and as Markdown."""

from datetime import UTC, datetime

import pytest
from result_builders import (
    NOTES,
    OF_THE_FILE,
    SONNET,
    cell,
    judge_failed,
    judge_record,
    passed,
    record,
    report_of,
    result,
    runs,
    scored,
    scored_runs,
)

from mcph.eval import CriterionVerdict, RubricOrigin, diff_reports, format_diff, format_diff_markdown

BASE_MADE = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
HEAD_MADE = datetime(2026, 12, 2, 14, 5, tzinfo=UTC)
NOT_MET = CriterionVerdict.NOT_MET
HAIKU = judge_record("haiku", model="claude-haiku-4-5")


def diff_of(before: list, now: list, **options):
    """The comparison of the reports of two sets of runs, as ``mcph report diff base.json head.json`` has it."""
    return diff_reports(
        report_of(*before, now=BASE_MADE, version="0.4.0"),
        report_of(*now, now=HEAD_MADE, version="0.4.1"),
        base_name="base.json",
        head_name="head.json",
        **options,
    )


def everything():
    """Two regressions, an improvement, another change, one that is the same, and one task each report lacks."""
    before = [
        runs([True] * 5, runner="sonnet"),
        runs([True], suite="order-tracking", task="where-is-my-order", runner="haiku"),
        runs([False, False, True, False, False], runner="haiku"),
        runs([True] * 5, task="cancel-before-shipping", runner="sonnet", required=0.8),
        runs([True], task="same", runner="sonnet"),
        runs([True], task="removed", runner="sonnet"),
    ]
    now = [
        runs([False, False, False, False, True], runner="sonnet"),
        runs([False], suite="order-tracking", task="where-is-my-order", runner="haiku", problem="orders.get_order was not called"),
        runs([True] * 5, runner="haiku"),
        runs([True, True, True, True, False], task="cancel-before-shipping", runner="sonnet", required=0.8),
        runs([True], task="same", runner="sonnet"),
        runs([True], task="added", runner="sonnet"),
    ]
    return diff_of(before, now)


# --- plain text ---------------------------------------------------------------------------------------------------------------


def test_the_text_says_what_was_compared_then_each_kind_of_change_then_what_is_only_in_one_report_then_counts():
    assert format_diff(everything()) == (
        "Base: base.json (mcph 0.4.0, made 2026-12-01 09:30 UTC)\n"
        "Head: head.json (mcph 0.4.1, made 2026-12-02 14:05 UTC)\n"
        "\n"
        "Regressions (2): tasks that passed in the base and do not pass in the head\n"
        "  order-cancellation  cancel-after-shipping  sonnet/orders  5/5 -> 1/5 FAIL\n"
        "    expect_tools failed in 4 of 5 runs (0 of 5 before): orders.cancel_order was not called\n"
        "  order-tracking      where-is-my-order      haiku/orders   OK -> FAIL\n"
        "    expect_tools failed in 1 of 1 run (0 of 1 before): orders.get_order was not called\n"
        "\n"
        "Improvements (1): tasks that did not pass in the base and pass in the head\n"
        "  order-cancellation  cancel-after-shipping  haiku/orders  1/5 FAIL -> 5/5\n"
        "\n"
        "Other changes (1): tasks that have another pass rate, and pass (or fail) as before\n"
        "  order-cancellation  cancel-before-shipping  sonnet/orders  5/5 -> 4/5\n"
        "\n"
        "Only in the base (1), so not compared:\n"
        "  order-cancellation  removed  sonnet/orders\n"
        "\n"
        "Only in the head (1), so not compared:\n"
        "  order-cancellation  added  sonnet/orders\n"
        "\n"
        "Compared 5 tasks in cells: 2 regressions, 1 improvement, 1 other change, 1 unchanged."
    )


def test_a_section_that_is_empty_is_left_out_and_nothing_changed_is_said_in_the_counts():
    diff = diff_of([runs([True]), runs([True], task="other")], [runs([True]), runs([True], task="other")])

    assert format_diff(diff) == (
        "Base: base.json (mcph 0.4.0, made 2026-12-01 09:30 UTC)\n"
        "Head: head.json (mcph 0.4.1, made 2026-12-02 14:05 UTC)\n"
        "\n"
        "Compared 2 tasks in cells: 0 regressions, 0 improvements, 0 other changes, 2 unchanged."
    )


def test_one_task_is_a_task_and_one_regression_is_a_regression():
    text = format_diff(diff_of([runs([True])], [runs([False])]))

    assert text.endswith("Compared 1 task in cells: 1 regression, 0 improvements, 0 other changes, 0 unchanged.")


def test_a_problem_that_is_long_is_cut_to_a_line():
    text = format_diff(diff_of([runs([True])], [runs([False], problem="word " * 100)]))

    (line,) = [line for line in text.splitlines() if line.startswith("    expect_tools")]
    assert line.endswith("…") and len(line) < 230


def test_a_check_that_failed_without_a_problem_is_listed_without_one():
    report = report_of(runs([False]))
    report.results[0].checks[1].problems = None
    text = format_diff(diff_reports(report_of(runs([True])), report))

    assert "    expect_tools failed in 1 of 1 run (0 of 1 before)\n" in text + "\n"


def test_the_tasks_that_only_one_report_has_are_listed_up_to_ten_and_the_rest_are_counted():
    now = [runs([True], task=f"task-{number:02}") for number in range(12)]
    diff = diff_of([runs([True], task="kept")], [*now, runs([True], task="kept")])

    text = format_diff(diff)

    assert "Only in the head (12), so not compared:" in text
    assert "  order-cancellation  task-09  sonnet/orders\n  ... and 2 more\n" in text + "\n"
    assert "task-10" not in text


# --- Markdown -----------------------------------------------------------------------------------------------------------------


def test_the_markdown_has_a_title_that_counts_the_regressions_a_table_for_each_kind_of_change_and_what_failed():
    assert format_diff_markdown(everything()) == (
        "### mcph report diff: 2 regressions\n"
        "\n"
        "Base `base.json` (mcph 0.4.0, made 2026-12-01 09:30 UTC), head `head.json` (mcph 0.4.1, made 2026-12-02 14:05 UTC).\n"
        "\n"
        "Compared 5 tasks in cells: 2 regressions, 1 improvement, 1 other change, 1 unchanged.\n"
        "\n"
        "#### Regressions (2)\n"
        "\n"
        "Tasks in cells that passed in the base and do not pass in the head.\n"
        "\n"
        "| Suite | Task | Cell | Base | Head |\n"
        "|---|---|---|---|---|\n"
        "| order-cancellation | cancel-after-shipping | sonnet/orders | 5/5 | **1/5 FAIL** |\n"
        "| order-tracking | where-is-my-order | haiku/orders | OK | **FAIL** |\n"
        "\n"
        "- `order-cancellation` / `cancel-after-shipping` / `sonnet/orders`: `expect_tools` failed in 4 of 5 runs (0 of 5 before): `orders.cancel_order was not called`\n"
        "- `order-tracking` / `where-is-my-order` / `haiku/orders`: `expect_tools` failed in 1 of 1 run (0 of 1 before): `orders.get_order was not called`\n"
        "\n"
        "#### Improvements (1)\n"
        "\n"
        "Tasks in cells that did not pass in the base and pass in the head.\n"
        "\n"
        "| Suite | Task | Cell | Base | Head |\n"
        "|---|---|---|---|---|\n"
        "| order-cancellation | cancel-after-shipping | haiku/orders | 1/5 FAIL | 5/5 |\n"
        "\n"
        "#### Other changes (1)\n"
        "\n"
        "Tasks in cells that have another pass rate, and pass (or fail) as before.\n"
        "\n"
        "| Suite | Task | Cell | Base | Head |\n"
        "|---|---|---|---|---|\n"
        "| order-cancellation | cancel-before-shipping | sonnet/orders | 5/5 | 4/5 |\n"
        "\n"
        "#### Only in the base (1)\n"
        "\n"
        "These were not compared.\n"
        "\n"
        "- `order-cancellation` / `removed` / `sonnet/orders`\n"
        "\n"
        "#### Only in the head (1)\n"
        "\n"
        "These were not compared.\n"
        "\n"
        "- `order-cancellation` / `added` / `sonnet/orders`"
    )


def test_the_title_says_there_is_no_regression_when_there_is_none():
    markdown = format_diff_markdown(diff_of([runs([False])], [runs([True])]))

    assert markdown.startswith("### mcph report diff: no regression\n")
    assert "#### Improvements (1)" in markdown and "#### Regressions" not in markdown


def test_one_regression_is_a_regression_in_the_title():
    assert format_diff_markdown(diff_of([runs([True])], [runs([False])])).startswith("### mcph report diff: 1 regression\n")


def test_what_would_break_a_table_or_the_code_is_made_harmless():
    before = [runs([True], runner="claude", model="a|b")]
    now = [runs([False], runner="claude", model="a|b", problem="called `rm`\nwith | a pipe")]

    markdown = format_diff_markdown(diff_of(before, now))

    assert "| order-cancellation | cancel-after-shipping | claude/a\\|b/orders | OK | **FAIL** |" in markdown
    assert "`called 'rm' with | a pipe`" in markdown  # in code a pipe is only a pipe, and a backtick would end it


def test_a_check_without_a_problem_has_none_in_the_markdown_either():
    report = report_of(runs([False]))
    report.results[0].checks[1].problems = None

    markdown = format_diff_markdown(diff_reports(report_of(runs([True])), report))

    assert markdown.splitlines()[-1].endswith("`expect_tools` failed in 1 of 1 run (0 of 1 before)")


def test_the_tasks_that_only_one_report_has_are_listed_up_to_ten_in_the_markdown_too():
    now = [runs([True], task=f"task-{number:02}") for number in range(12)]

    markdown = format_diff_markdown(diff_of([runs([True], task="kept")], [*now, runs([True], task="kept")]))

    assert "- `order-cancellation` / `task-09` / `sonnet/orders`\n- ... and 2 more" in markdown
    assert "task-10" not in markdown


# --- the mean scores of rubrics ----------------------------------------------------------------------------------------------------------


def drops():
    """A task whose required criterion was not met in one run of three (it fails, in a cell), and another cell whose mean fell
    without its task failing; ``--score-drop 0.1``."""
    return diff_of(
        [scored_runs([{}, {}, {}], runner="sonnet"), scored_runs([{}, {}], runner="haiku")],
        [scored_runs([{}, {}, {"grounded": NOT_MET}], runner="sonnet"), scored_runs([{"reads_before_writes": NOT_MET}] * 2, runner="haiku")],
        score_drop=0.1,
    )


def another_judge():
    """The same rubric, judged by ``sonnet`` in the base and by ``haiku`` in the head (and one run of the head fails the task)."""
    return diff_of(
        [scored_runs([{}, {}], judge=SONNET)],
        [scored_runs([{}, {"grounded": NOT_MET}], judge=HAIKU)],
    )


def two_of_the_runs_have_no_score():
    """The head was judged in one run of three: the judge failed in the other two."""
    return diff_of([scored_runs([{}, {}])], [scored_runs([{}, None, None])], require_scores=True)


def test_the_text_lists_the_means_that_changed_after_the_changes_of_pass_and_fail_and_marks_the_drops():
    assert format_diff(drops()) == (
        "Base: base.json (mcph 0.4.0, made 2026-12-01 09:30 UTC)\n"
        "Head: head.json (mcph 0.4.1, made 2026-12-02 14:05 UTC)\n"
        "\n"
        "Regressions (1): tasks that passed in the base and do not pass in the head\n"
        "  order-cancellation  cancel-after-shipping  sonnet/orders  3/3 -> 2/3 FAIL\n"
        "    rubric.order-handling failed in 1 of 3 runs (0 of 3 before): score 0.50, at least 0.70 asked\n"
        "      grounded not met in 1 of 3 runs (0 of 3 before)\n"
        "\n"
        "Score changes (2): mean score of a rubric in a task in a cell, where it or the share of the runs that were scored is not the same; "
        "DROP is a fall of 0.10 or more\n"
        "  order-cancellation  cancel-after-shipping  sonnet/orders  order-handling  1.00 -> 0.83  -0.17 DROP\n"
        "  order-cancellation  cancel-after-shipping  haiku/orders   order-handling  1.00 -> 0.75  -0.25 DROP\n"
        "\n"
        "Compared 2 tasks in cells: 1 regression, 0 improvements, 0 other changes, 1 unchanged.\n"
        "Compared 2 mean scores of rubrics: 2 changed, 0 unchanged; 2 score drops (a fall of 0.10 or more)."
    )


def test_scores_that_cannot_be_compared_have_a_warning_that_says_why_and_that_pass_and_fail_still_are_and_no_drop():
    assert format_diff(another_judge()) == (
        "Base: base.json (mcph 0.4.0, made 2026-12-01 09:30 UTC)\n"
        "Head: head.json (mcph 0.4.1, made 2026-12-02 14:05 UTC)\n"
        "\n"
        "Scores of order-handling are not comparable: the judge was sonnet (claude-sonnet-5-5) in the base and haiku (claude-haiku-4-5) in the head. "
        "Pass and fail are compared as usual.\n"
        "\n"
        "Regressions (1): tasks that passed in the base and do not pass in the head\n"
        "  order-cancellation  cancel-after-shipping  sonnet/orders  2/2 -> 1/2 FAIL\n"
        "    rubric.order-handling failed in 1 of 2 runs (0 of 2 before): score 0.50, at least 0.70 asked\n"
        "      grounded not met in 1 of 2 runs (0 of 2 before)\n"
        "\n"
        "Score changes (1): mean score of a rubric in a task in a cell, where it or the share of the runs that were scored is not the same\n"
        "  order-cancellation  cancel-after-shipping  sonnet/orders  order-handling  1.00 -> 0.75  (not comparable)\n"
        "\n"
        "Compared 1 task in cells: 1 regression, 0 improvements, 0 other changes, 0 unchanged.\n"
        "Compared 1 mean score of rubrics: 0 changed, 0 unchanged, 1 not comparable."
    )


def test_scores_that_cannot_be_compared_are_counted_apart_from_those_that_changed_and_those_that_did_not_and_are_listed_only_when_they_differ():
    cells = "abcd"
    base = [scored_runs([{}], runner=cell_name) for cell_name in cells]
    head = [
        scored_runs([{}], runner="a"),  # the same
        scored_runs([{"reads_before_writes": NOT_MET}], runner="b"),  # not the same, and comparable
        scored_runs([{}], runner="c", judge=HAIKU),  # another judge, and the mean is the same: nothing to list
        scored_runs([{"reads_before_writes": NOT_MET}], runner="d", judge=HAIKU),  # another judge, and another mean
    ]

    text = format_diff(diff_of(base, head))

    assert text.endswith("Compared 4 mean scores of rubrics: 1 changed, 1 unchanged, 2 not comparable.")
    assert "Score changes (2):" in text
    assert "  order-cancellation  cancel-after-shipping  b/orders  order-handling  1.00 -> 0.75  -0.25\n" in text
    assert "  order-cancellation  cancel-after-shipping  d/orders  order-handling  1.00 -> 0.75  (not comparable)\n" in text
    assert "c/orders" not in text.split("Score changes")[1]


def test_the_rubrics_of_the_head_that_have_no_score_are_listed_with_the_runs_and_why_and_the_mean_says_how_many_runs_it_is_of():
    assert format_diff(two_of_the_runs_have_no_score()) == (
        "Base: base.json (mcph 0.4.0, made 2026-12-01 09:30 UTC)\n"
        "Head: head.json (mcph 0.4.1, made 2026-12-02 14:05 UTC)\n"
        "\n"
        "Score changes (1): mean score of a rubric in a task in a cell, where it or the share of the runs that were scored is not the same\n"
        "  order-cancellation  cancel-after-shipping  sonnet/orders  order-handling  1.00 -> 1.00 (1/3)  +0.00\n"
        "\n"
        "Not scored in the head (1): rubrics that were skipped in some runs, which --require-scores does not allow\n"
        "  order-cancellation  cancel-after-shipping  sonnet/orders  order-handling  runs 2-3  the judge failed: it did not answer in time\n"
        "\n"
        "Compared 1 task in cells: 0 regressions, 0 improvements, 0 other changes, 1 unchanged.\n"
        "Compared 1 mean score of rubrics: 1 changed, 0 unchanged."
    )


def test_a_mean_that_a_head_without_a_scored_run_does_not_have_is_none_and_has_no_change_to_show():
    text = format_diff(diff_of([scored_runs([{}, {}])], [scored_runs([None, None])]))

    assert "  order-cancellation  cancel-after-shipping  sonnet/orders  order-handling  1.00 -> none (0/2)\n" in text + "\n"


def test_means_that_are_the_same_are_counted_and_not_listed_and_a_score_drop_that_nothing_reached_is_counted_too():
    diff = diff_of([scored_runs([{}, {}])], [scored_runs([{}, {}])], score_drop=0.2)

    assert format_diff(diff).endswith(
        "Compared 1 task in cells: 0 regressions, 0 improvements, 0 other changes, 1 unchanged.\n"
        "Compared 1 mean score of rubrics: 0 changed, 1 unchanged; 0 score drops (a fall of 0.20 or more)."
    )
    assert "Score changes" not in format_diff(diff)


def test_one_score_drop_is_a_score_drop_and_the_fall_that_it_asks_is_written_with_two_decimals():
    diff = diff_of([scored_runs([{}, {}])], [scored_runs([{}, {"reads_before_writes": NOT_MET}])], score_drop=0.125)

    assert format_diff(diff).endswith("Compared 1 mean score of rubrics: 1 changed, 0 unchanged; 1 score drop (a fall of 0.125 or more).")


def test_without_scores_the_counts_are_one_line_and_there_is_no_section_for_them():
    text = format_diff(diff_of([runs([True])], [runs([False])]))

    assert text.count("Compared ") == 1 and "Score changes" not in text and "Not scored" not in text


def two_rubrics(judge, notes_origin):
    """One run of a task in a cell with two rubrics, ``order-handling`` and ``notes``, both met in every criterion."""
    return [
        result(
            passed("agent_finished"),
            scored("order-handling", origin=OF_THE_FILE, judge=judge),
            scored("notes", rubric=NOTES, origin=notes_origin, judge=judge),
            suite="order-cancellation",
            task="cancel-after-shipping",
            run=record(),
            cell=cell("sonnet", suite="order-cancellation"),
        )
    ]


def test_each_rubric_that_cannot_be_compared_has_a_warning_of_its_own_with_the_packs_it_is_from_when_they_differ():
    before = two_rubrics(SONNET, RubricOrigin("a" * 64, "acme", "1.2.0"))
    now = two_rubrics(HAIKU, RubricOrigin("b" * 64, "acme", "1.3.0"))

    text = format_diff(diff_of([before], [now]))

    assert text.splitlines()[3:5] == [
        "Scores of order-handling are not comparable: the judge was sonnet (claude-sonnet-5-5) in the base and haiku (claude-haiku-4-5) in the head. "
        "Pass and fail are compared as usual.",
        "Scores of notes are not comparable: the judge was sonnet (claude-sonnet-5-5) in the base and haiku (claude-haiku-4-5) in the head; "
        "the rubric is not the same (acme 1.2.0 in the base, acme 1.3.0 in the head). Pass and fail are compared as usual.",
    ]


def test_rubrics_whose_scores_cannot_be_compared_for_the_same_reason_have_one_warning_between_them():
    one = diff_of([rubrics_run("one")], [rubrics_run("one", judge=HAIKU)])
    three = diff_of([rubrics_run("a", "b", "c")], [rubrics_run("a", "b", "c", judge=HAIKU)])
    why = "the judge was sonnet (claude-sonnet-5-5) in the base and haiku (claude-haiku-4-5) in the head. Pass and fail are compared as usual."

    assert f"\nScores of one are not comparable: {why}\n" in format_diff(one)
    assert f"\nScores of a, b and c are not comparable: {why}\n" in format_diff(three)
    assert format_diff(three).count("not comparable:") == 1


def test_the_reason_that_a_rubric_has_no_score_is_cut_to_a_line_as_the_first_problem_of_a_check_is():
    report = report_of(scored_runs([None]))
    report.results[0].checks[-1].reason = "the judge failed: " + "word " * 100

    text = format_diff(diff_reports(report_of(scored_runs([{}])), report, require_scores=True))

    (line,) = [line for line in text.splitlines() if "  run 1  the judge failed: word" in line]
    assert line.endswith("…") and len(line) < 260


def twelve_rubrics_have_no_score():
    """One run whose twelve rubrics were all skipped, where the base had them all scored."""
    names = [f"rubric-{number:02}" for number in range(12)]
    skipped_run = result(
        passed("agent_finished"),
        *(judge_failed(name, OF_THE_FILE, SONNET) for name in names),
        suite="order-cancellation",
        task="cancel-after-shipping",
        run=record(),
        cell=cell("sonnet", suite="order-cancellation"),
    )
    return diff_of([rubrics_run(*names)], [[skipped_run]], require_scores=True)


def test_the_rubrics_of_the_head_that_have_no_score_are_listed_up_to_ten_and_the_rest_are_counted():
    text = format_diff(twelve_rubrics_have_no_score())

    assert "Not scored in the head (12): rubrics that were skipped in some runs, which --require-scores does not allow\n" in text
    assert "sonnet/orders  rubric-09  run 1  the judge failed: it did not answer in time\n  ... and 2 more\n" in text + "\n"
    assert "rubric-10" not in text.split("Not scored in the head")[1]  # (they are in the table of the means above it)


def test_the_runs_of_a_rubric_that_has_no_score_are_written_as_the_runs_that_follow_each_other_and_the_others():
    heads = {
        "run 2": [{}, None, {}],
        "runs 1-2": [None, None, {}],
        "runs 1, 3-5": [None, {}, None, None, None],
        "runs 1-3, 5, 7-8": [None, None, None, {}, None, {}, None, None],
    }
    for label, head in heads.items():
        text = format_diff(diff_of([scored_runs([{}] * len(head))], [scored_runs(head)], require_scores=True))

        assert f"  order-handling  {label}  the judge failed: it did not answer in time\n" in text + "\n", label


def test_a_rubric_of_a_run_that_has_no_number_is_listed_without_one():
    report = report_of(scored_runs([None]))
    report.results[0].repeat = None

    text = format_diff(diff_reports(report_of(scored_runs([{}])), report, require_scores=True))

    assert "  order-cancellation  cancel-after-shipping  sonnet/orders  order-handling    the judge failed: it did not answer in time\n" in text + "\n"


def rubrics_run(*names: str, judge=SONNET):
    """One run of a task in a cell, with a rubric of each name that every criterion of is met, judged by ``judge``."""
    return [
        result(
            passed("agent_finished"),
            *(scored(name, origin=OF_THE_FILE, judge=judge) for name in names),
            suite="order-cancellation",
            task="cancel-after-shipping",
            run=record(),
            cell=cell("sonnet", suite="order-cancellation"),
        )
    ]


def test_the_rubrics_that_only_one_report_has_a_score_for_are_listed_after_the_tasks_that_only_one_has():
    diff = diff_of([rubrics_run("kept", "old"), runs([True], task="removed")], [rubrics_run("kept", "new"), runs([True], task="added")])

    assert format_diff(diff).split("\n\n")[1:] == [
        "Only in the base (1), so not compared:\n  order-cancellation  removed  sonnet/orders",
        "Only in the head (1), so not compared:\n  order-cancellation  added  sonnet/orders",
        "Scores only in the base (1), so not compared:\n  order-cancellation  cancel-after-shipping  sonnet/orders  old",
        "Scores only in the head (1), so not compared:\n  order-cancellation  cancel-after-shipping  sonnet/orders  new",
        "Compared 1 task in cells: 0 regressions, 0 improvements, 0 other changes, 1 unchanged.\n"
        "Compared 1 mean score of rubrics: 0 changed, 1 unchanged.",
    ]


def test_the_rubrics_that_only_one_report_has_are_listed_up_to_ten_and_the_rest_are_counted():
    diff = diff_of([rubrics_run("kept")], [rubrics_run("kept", *[f"new-{number:02}" for number in range(12)])])

    text = format_diff(diff)

    assert "Scores only in the head (12), so not compared:\n" in text
    assert "sonnet/orders  new-09\n  ... and 2 more\n" in text + "\n"
    assert "new-10" not in text


# --- the mean scores of rubrics, in Markdown ----------------------------------------------------------------------------------------------------


def test_the_markdown_has_a_table_of_the_means_that_changed_with_the_drops_in_bold_and_a_line_of_counts_for_them():
    assert format_diff_markdown(drops()) == (
        "### mcph report diff: 1 regression, 2 score drops\n"
        "\n"
        "Base `base.json` (mcph 0.4.0, made 2026-12-01 09:30 UTC), head `head.json` (mcph 0.4.1, made 2026-12-02 14:05 UTC).\n"
        "\n"
        "Compared 2 tasks in cells: 1 regression, 0 improvements, 0 other changes, 1 unchanged.\n"
        "\n"
        "Compared 2 mean scores of rubrics: 2 changed, 0 unchanged; 2 score drops (a fall of 0.10 or more).\n"
        "\n"
        "#### Regressions (1)\n"
        "\n"
        "Tasks in cells that passed in the base and do not pass in the head.\n"
        "\n"
        "| Suite | Task | Cell | Base | Head |\n"
        "|---|---|---|---|---|\n"
        "| order-cancellation | cancel-after-shipping | sonnet/orders | 3/3 | **2/3 FAIL** |\n"
        "\n"
        "- `order-cancellation` / `cancel-after-shipping` / `sonnet/orders`: `rubric.order-handling` failed in 1 of 3 runs (0 of 3 before): "
        "`score 0.50, at least 0.70 asked`\n"
        "  - `grounded` not met in 1 of 3 runs (0 of 3 before)\n"
        "\n"
        "#### Score changes (2)\n"
        "\n"
        "Mean score of a rubric in a task in a cell, where it or the share of the runs that were scored is not the same; "
        "DROP is a fall of 0.10 or more.\n"
        "\n"
        "| Suite | Task | Cell | Rubric | Base | Head | Change |\n"
        "|---|---|---|---|---|---|---|\n"
        "| order-cancellation | cancel-after-shipping | sonnet/orders | order-handling | 1.00 | **0.83** | -0.17 **DROP** |\n"
        "| order-cancellation | cancel-after-shipping | haiku/orders | order-handling | 1.00 | **0.75** | -0.25 **DROP** |"
    )


def test_the_markdown_says_in_a_quote_that_scores_cannot_be_compared_and_shows_them_without_a_drop():
    markdown = format_diff_markdown(another_judge())

    assert markdown.splitlines()[2:5] == [
        "Base `base.json` (mcph 0.4.0, made 2026-12-01 09:30 UTC), head `head.json` (mcph 0.4.1, made 2026-12-02 14:05 UTC).",
        "",
        "> **Scores of `order-handling` are not comparable:** the judge was sonnet (claude-sonnet-5-5) in the base and haiku (claude-haiku-4-5) "
        "in the head. Pass and fail are compared as usual.",
    ]
    assert "\nCompared 1 mean score of rubrics: 0 changed, 0 unchanged, 1 not comparable.\n" in markdown
    assert markdown.endswith("| order-cancellation | cancel-after-shipping | sonnet/orders | order-handling | 1.00 | 0.75 | (not comparable) |")


def test_the_markdown_lists_the_rubrics_that_have_no_score_and_the_title_counts_them():
    assert format_diff_markdown(two_of_the_runs_have_no_score()) == (
        "### mcph report diff: 1 rubric not scored\n"
        "\n"
        "Base `base.json` (mcph 0.4.0, made 2026-12-01 09:30 UTC), head `head.json` (mcph 0.4.1, made 2026-12-02 14:05 UTC).\n"
        "\n"
        "Compared 1 task in cells: 0 regressions, 0 improvements, 0 other changes, 1 unchanged.\n"
        "\n"
        "Compared 1 mean score of rubrics: 1 changed, 0 unchanged.\n"
        "\n"
        "#### Score changes (1)\n"
        "\n"
        "Mean score of a rubric in a task in a cell, where it or the share of the runs that were scored is not the same.\n"
        "\n"
        "| Suite | Task | Cell | Rubric | Base | Head | Change |\n"
        "|---|---|---|---|---|---|---|\n"
        "| order-cancellation | cancel-after-shipping | sonnet/orders | order-handling | 1.00 | 1.00 (1/3) | +0.00 |\n"
        "\n"
        "#### Not scored in the head (1)\n"
        "\n"
        "Rubrics that were skipped in some runs, which `--require-scores` does not allow.\n"
        "\n"
        "- `order-cancellation` / `cancel-after-shipping` / `sonnet/orders` / `order-handling` / runs 2-3: `the judge failed: it did not answer in time`"
    )


def test_the_markdown_lists_no_more_than_ten_rubrics_that_have_no_score():
    markdown = format_diff_markdown(twelve_rubrics_have_no_score())

    assert "#### Not scored in the head (12)" in markdown
    assert "/ `rubric-09` / run 1: `the judge failed: it did not answer in time`\n- ... and 2 more" in markdown
    assert "rubric-10" not in markdown.split("#### Not scored in the head")[1]


def test_the_markdown_lists_a_rubric_of_a_run_that_has_no_number_without_one():
    report = report_of(scored_runs([None]))
    report.results[0].repeat = None

    markdown = format_diff_markdown(diff_reports(report_of(scored_runs([{}])), report, require_scores=True))

    assert markdown.endswith("- `order-cancellation` / `cancel-after-shipping` / `sonnet/orders` / `order-handling`: `the judge failed: it did not answer in time`")


def test_the_markdown_lists_the_rubrics_that_only_one_report_has_a_score_for_up_to_ten_each():
    diff = diff_of([rubrics_run("kept", "old")], [rubrics_run("kept", *[f"new-{number:02}" for number in range(12)])])
    markdown = format_diff_markdown(diff)

    assert "#### Scores only in the base (1)\n\nThese were not compared.\n\n- `order-cancellation` / `cancel-after-shipping` / `sonnet/orders` / `old`\n" in markdown + "\n"
    assert "#### Scores only in the head (12)" in markdown
    assert "/ `new-09`\n- ... and 2 more" in markdown
    assert "new-10" not in markdown


def test_the_markdown_has_one_quote_for_rubrics_whose_scores_cannot_be_compared_for_the_same_reason():
    markdown = format_diff_markdown(diff_of([rubrics_run("a", "b", "c")], [rubrics_run("a", "b", "c", judge=HAIKU)]))

    assert markdown.count("not comparable:**") == 1
    assert "\n> **Scores of `a`, `b` and `c` are not comparable:** the judge was sonnet (claude-sonnet-5-5) in the base and haiku" in markdown


def test_the_markdown_cuts_the_reason_that_a_rubric_has_no_score_to_a_line_too():
    report = report_of(scored_runs([None]))
    report.results[0].checks[-1].reason = "the judge failed: " + "word " * 100

    markdown = format_diff_markdown(diff_reports(report_of(scored_runs([{}])), report, require_scores=True))

    assert markdown.splitlines()[-1].endswith("…`") and len(markdown.splitlines()[-1]) < 300


TITLES = {
    "no regression": ([scored_runs([{}])], [scored_runs([{}])], {"score_drop": 0.1}),
    "1 score drop": ([scored_runs([{}])], [scored_runs([{"reads_before_writes": NOT_MET}])], {"score_drop": 0.1}),
    "1 rubric not scored": ([scored_runs([{}])], [scored_runs([None])], {"require_scores": True}),
    "1 regression, 1 score drop, 1 rubric not scored": (
        [scored_runs([{}]), scored_runs([{}], runner="haiku")],
        [scored_runs([{"grounded": NOT_MET}]), scored_runs([None], runner="haiku")],
        {"score_drop": 0.1, "require_scores": True},
    ),
}
"""What the title says in some situations: the runs of the base, those of the head, and the options of the comparison."""


@pytest.mark.parametrize("title", TITLES)
def test_the_title_counts_the_regressions_the_score_drops_and_the_rubrics_that_have_no_score_in_that_order(title):
    before, now, options = TITLES[title]

    assert format_diff_markdown(diff_of(before, now, **options)).splitlines()[0] == f"### mcph report diff: {title}"
