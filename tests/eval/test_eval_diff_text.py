"""The text of ``mcph report diff``: plain, and as Markdown."""

from datetime import UTC, datetime

from result_builders import report_of, runs

from mcph.eval import diff_reports, format_diff, format_diff_markdown

BASE_MADE = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
HEAD_MADE = datetime(2026, 12, 2, 14, 5, tzinfo=UTC)


def diff_of(before: list, now: list):
    """The comparison of the reports of two sets of runs, as ``mcph report diff base.json head.json`` has it."""
    return diff_reports(
        report_of(*before, now=BASE_MADE, version="0.4.0"),
        report_of(*now, now=HEAD_MADE, version="0.4.1"),
        base_name="base.json",
        head_name="head.json",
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
