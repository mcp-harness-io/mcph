"""Comparing two run reports: what passed in a cell before and does not pass now."""

import pytest
from result_builders import cell, failed, off, passed, record, report_of, result, runs, skipped

from mcph.eval import Change, EvalError, Repetition, Where, build_run_report, diff_reports

SUITE = "order-cancellation"
TASK = "cancel-after-shipping"
PROBLEM = "orders.cancel_order was not called"


def diff_of(before, now, **options):
    return diff_reports(report_of(*before), report_of(*now), **options)


def only(diff):
    (outcome,) = diff.compared
    return outcome


# --- what became of a task in a cell -----------------------------------------------------------------------------------------


def test_a_task_that_passed_and_does_not_pass_now_is_a_regression():
    outcome = only(diff_of([runs([True] * 5)], [runs([False, False, False, False, True])]))

    assert outcome.change is Change.REGRESSION
    assert (outcome.where, (outcome.base.runs_passed, outcome.base.runs), (outcome.head.runs_passed, outcome.head.runs)) == (
        Where(SUITE, TASK, "sonnet/orders"),
        (5, 5),
        (1, 5),
    )


def test_a_task_that_is_run_once_is_a_regression_when_it_passed_and_fails_now():
    assert only(diff_of([runs([True])], [runs([False])])).change is Change.REGRESSION


def test_what_a_suite_accepts_is_not_a_regression_but_a_change_of_the_pass_rate():
    outcome = only(diff_of([runs([True] * 5, required=0.8)], [runs([True, True, True, True, False], required=0.8)]))

    assert outcome.change is Change.MOVED
    assert outcome.checks == ()  # only a regression is explained


def test_a_task_that_did_not_pass_and_does_not_pass_now_is_not_a_regression_even_if_it_is_worse():
    outcome = only(diff_of([runs([True, True, True, False, False])], [runs([True, False, False, False, False])]))

    assert outcome.change is Change.MOVED


def test_a_task_that_did_not_pass_and_passes_now_is_an_improvement():
    assert only(diff_of([runs([False, False, True, False, False])], [runs([True] * 5)])).change is Change.IMPROVEMENT


def test_the_pass_rate_that_is_asked_of_the_head_decides_whether_it_passes():
    # 4 of 5 did not pass when every run had to pass, and passes where 0.8 is asked
    assert only(diff_of([runs([True] * 4 + [False])], [runs([True] * 4 + [False], required=0.8)])).change is Change.IMPROVEMENT
    assert only(diff_of([runs([True] * 4 + [False], required=0.8)], [runs([True] * 4 + [False])])).change is Change.REGRESSION


@pytest.mark.parametrize(("before", "now"), [([True, False], [True, False]), ([True] * 5, [True, True]), ([False, True, True], [True, True, False])])
def test_the_same_share_of_runs_that_passed_is_the_same_whatever_their_number(before, now):
    assert only(diff_of([runs(before, required=0.5)], [runs(now, required=0.5)])).change is Change.SAME


def test_every_task_in_every_cell_is_compared_with_its_own_and_the_order_is_the_one_of_the_base():
    diff = diff_of(
        [runs([True], runner="b"), runs([True], runner="a"), runs([True], task="other", runner="a")],
        [runs([False], runner="a"), runs([True], runner="b"), runs([True], task="other", runner="a")],
    )

    assert [(o.where.task, o.where.cell, o.change) for o in diff.compared] == [
        (TASK, "b/orders", Change.SAME),
        (TASK, "a/orders", Change.REGRESSION),
        ("other", "a/orders", Change.SAME),
    ]
    assert [o.where.cell for o in diff.regressions] == ["a/orders"]
    assert [o.where.task for o in diff.of(Change.SAME)] == [TASK, "other"]


def test_the_same_task_of_another_suite_is_another_task():
    diff = diff_of([runs([True]), runs([True], suite="returns")], [runs([True]), runs([False], suite="returns")])

    assert [(o.where.suite, o.change) for o in diff.compared] == [(SUITE, Change.SAME), ("returns", Change.REGRESSION)]


# --- what is only in one of the reports -----------------------------------------------------------------------------------------


def test_a_task_in_a_cell_that_only_one_report_has_is_listed_and_not_compared():
    diff = diff_of(
        [runs([True]), runs([True], task="removed"), runs([True], runner="old")],
        [runs([True]), runs([False], task="added"), runs([False], runner="new")],
    )

    assert [o.where for o in diff.compared] == [Where(SUITE, TASK, "sonnet/orders")]
    assert diff.only_base == (Where(SUITE, "removed", "sonnet/orders"), Where(SUITE, TASK, "old/orders"))
    assert diff.only_head == (Where(SUITE, "added", "sonnet/orders"), Where(SUITE, TASK, "new/orders"))
    assert diff.regressions == ()


# --- the cells that are chosen --------------------------------------------------------------------------------------------------


def test_a_cell_can_be_chosen_and_the_others_are_left_out_altogether():
    before = [runs([True], runner="a"), runs([True], runner="b"), runs([True], runner="c")]
    now = [runs([False], runner="a"), runs([False], runner="b"), runs([True], runner="c")]

    diff = diff_of(before, now, cells=["b/orders"])

    assert [o.where.cell for o in diff.compared] == ["b/orders"]
    assert diff.only_base == () and diff.only_head == ()


def test_several_cells_can_be_chosen_and_a_cell_named_twice_is_one():
    before = [runs([True], runner="a"), runs([True], runner="b"), runs([True], runner="c")]

    diff = diff_of(before, before, cells=["c/orders", "a/orders", "c/orders"])

    assert [o.where.cell for o in diff.compared] == ["a/orders", "c/orders"]  # in the order of the base


def test_a_cell_that_neither_report_has_is_an_error_that_lists_the_ones_there_are():
    with pytest.raises(EvalError, match=r"no cell 'nope', 'other' in either report \(known: a/orders, b/orders\)"):
        diff_of([runs([True], runner="a")], [runs([True], runner="b")], cells=["nope", "a/orders", "other"])


def test_a_cell_that_only_one_report_has_is_not_an_error_while_another_chosen_cell_is_in_both():
    diff = diff_of([runs([True], runner="a"), runs([True], runner="b")], [runs([True], runner="a")], cells=["a/orders", "b/orders"])

    assert [o.where.cell for o in diff.compared] == ["a/orders"]
    assert diff.only_base == (Where(SUITE, TASK, "b/orders"),)


# --- what cannot be compared ----------------------------------------------------------------------------------------------------


def test_a_report_without_runs_that_mcph_made_cannot_be_compared_and_the_error_says_which():
    recorded = build_run_report([result(passed("a"), suite="s", task="t")])

    with pytest.raises(EvalError, match=r"HEAD has no runs that mcph eval made"):
        diff_reports(report_of(runs([True])), recorded)
    with pytest.raises(EvalError, match=r"base.json has no runs that mcph eval made.*recorded traces"):
        diff_reports(recorded, report_of(runs([True])), base_name="base.json")


def test_two_reports_without_a_task_in_a_cell_in_common_cannot_be_compared():
    with pytest.raises(EvalError, match=r"the two reports have no task in a cell in common \(a task is told by its suite, its id and its cell\)"):
        diff_of([runs([True], task="a")], [runs([True], task="b")])


def test_the_cells_that_are_chosen_may_leave_nothing_in_common_and_the_error_says_so():
    before = [runs([True], runner="a"), runs([True], runner="b")]
    now = [runs([True], runner="a"), runs([True], runner="c")]

    with pytest.raises(EvalError, match=r"no task in a cell in common among the cells chosen"):
        diff_of(before, now, cells=["b/orders", "c/orders"])


# --- what explains a regression --------------------------------------------------------------------------------------------------


def test_the_checks_that_failed_in_the_runs_of_the_head_are_listed_with_how_often_they_failed_before():
    outcome = only(diff_of([runs([True, True, False, True, True], required=0.8)], [runs([False, False, True, False, True], required=0.8)]))

    (check,) = outcome.checks
    assert (check.check, check.failed_now, check.failed_before, check.problem) == ("expect_tools", 3, 1, PROBLEM)


def test_the_checks_come_in_the_order_they_first_failed_and_a_check_that_only_failed_before_is_not_listed():
    def run(number, *checks):
        return result(*checks, suite=SUITE, task=TASK, run=record(), cell=cell("sonnet", suite=SUITE), repetition=Repetition(number, 2, 0.5))

    before = [run(1, failed("answer", "was not there"), passed("agent_finished")), run(2, passed("answer"))]
    now = [
        run(1, passed("agent_finished"), failed("max_tool_calls", "5 tool calls, at most 4 allowed")),
        run(2, failed("answer", "x"), failed("max_tool_calls", "second problem")),
    ]

    (outcome,) = diff_reports(report_of(before), report_of(now)).compared

    assert [(c.check, c.failed_now, c.failed_before, c.problem) for c in outcome.checks] == [
        ("max_tool_calls", 2, 0, "5 tool calls, at most 4 allowed"),  # the first problem of the first run
        ("answer", 1, 1, "x"),
    ]


def test_a_check_that_failed_has_no_problem_to_show_when_the_report_has_none():
    report = report_of(runs([False]))
    report.results[0].checks[1].problems = None

    (outcome,) = diff_reports(report_of(runs([True])), report).compared

    assert [(c.check, c.problem) for c in outcome.checks] == [("expect_tools", None)]


def test_a_check_that_was_skipped_or_off_is_not_a_failure():
    def run(*checks):
        return result(*checks, suite=SUITE, task=TASK, run=record(), cell=cell("sonnet", suite=SUITE), repetition=Repetition(1, 1, 1.0))

    now = [run(skipped("answer", "no answer"), off("latency_under"), failed("expect_tools", PROBLEM))]

    (outcome,) = diff_reports(report_of(runs([True])), report_of(now)).compared

    assert [c.check for c in outcome.checks] == ["expect_tools"]


def test_the_runs_of_another_task_do_not_explain_a_regression():
    now = [runs([False]), runs([False], task="other", check="answer")]
    before = [runs([True]), runs([True], task="other")]

    outcomes = diff_of(before, now).compared

    assert [[c.check for c in o.checks] for o in outcomes] == [["expect_tools"], ["answer"]]
