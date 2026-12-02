"""What the runs of a task in a cell come to: the pass rate, pass^k, and whether the suite's rate is reached."""

import pytest
from result_builders import cell, failed, passed, record, result

from mcph.eval import Outcome, Repetition, outcomes, run_failed


def run(ok: bool, index: int, of: int, *, required: float = 1.0, suite: str = "order-tracking", task: str = "t", **cell_options):
    """One run of a task in a cell, made by mcph."""
    return result(
        passed("a") if ok else failed("a", "x"),
        suite=suite,
        task=task,
        run=record(),
        cell=cell(suite=suite, **cell_options),
        repetition=Repetition(index, of, required),
    )


def runs_of(passes: list[bool], **options):
    return [run(ok, number, len(passes), **options) for number, ok in enumerate(passes, start=1)]


# --- the outcome of a task in a cell -------------------------------------------------------------------------------------------------------------


def test_the_runs_of_a_task_in_a_cell_are_counted_and_the_pass_rate_is_the_share_that_passed():
    (outcome,) = outcomes(runs_of([True, False, True, True, False]))

    assert (outcome.suite, outcome.task, outcome.cell) == ("order-tracking", "t", "agent/orders")
    assert (outcome.runs, outcome.runs_passed, outcome.pass_rate) == (5, 3, 0.6)


def test_pass_k_is_that_every_run_passed_and_not_that_most_did():
    every = outcomes(runs_of([True, True, True]))[0]
    most = outcomes(runs_of([True, True, False]))[0]
    none = outcomes(runs_of([False, False]))[0]

    assert (every.pass_k, most.pass_k, none.pass_k) == (True, False, False)


def test_a_task_passes_in_a_cell_when_the_pass_rate_reaches_what_the_suite_asks_for():
    cases = [
        ([True, True, True], 1.0, True),
        ([True, True, False], 1.0, False),  # by default every run has to pass
        ([True, True, False], 0.6, True),  # 2 of 3 is 0.67
        ([True, False, False], 0.6, False),  # 1 of 3 is 0.33
        ([False], 1.0, False),
        ([True], 1.0, True),
    ]

    for passes, required, expected in cases:
        (outcome,) = outcomes(runs_of(passes, required=required))
        assert outcome.passed is expected, (passes, required)


@pytest.mark.parametrize(("runs_passed", "runs", "required"), [(4, 5, 0.8), (3, 5, 0.6), (7, 10, 0.7), (1, 3, 1 / 3)])
def test_a_rate_that_is_exactly_what_is_asked_for_is_reached_whatever_the_floating_point_makes_of_it(runs_passed, runs, required):
    passes = [True] * runs_passed + [False] * (runs - runs_passed)

    assert outcomes(runs_of(passes, required=required))[0].passed is True


def test_the_pass_rate_that_a_suite_asks_for_is_the_one_of_its_results():
    (outcome,) = outcomes(runs_of([True, False], required=0.5))

    assert outcome.required == 0.5


def test_the_tasks_of_one_suite_may_ask_for_other_pass_rates_and_each_outcome_has_its_own():
    results = [*runs_of([True, False], task="easy", required=1.0), *runs_of([True, False], task="hard", required=0.5)]

    easy, hard = outcomes(results)

    assert (easy.task, easy.required, easy.passed) == ("easy", 1.0, False)
    assert (hard.task, hard.required, hard.passed) == ("hard", 0.5, True)
    assert run_failed(results) is True  # `easy` does not pass
    assert run_failed(runs_of([True, False], task="hard", required=0.5)) is False


def test_the_tasks_of_one_suite_may_be_run_a_different_number_of_times():
    results = [*runs_of([True] * 5, task="often"), *runs_of([True], task="once")]

    assert [(o.task, o.runs, o.runs_passed, o.pass_k) for o in outcomes(results)] == [("often", 5, 5, True), ("once", 1, 1, True)]


def test_a_task_in_each_cell_is_an_outcome_of_its_own_and_so_is_a_task_in_each_suite():
    results = [
        *runs_of([True, True], runner="a"),
        *runs_of([True, False], runner="b"),
        *runs_of([False, False], suite="invoicing"),
        *runs_of([True, True], task="other"),
    ]

    found = outcomes(results)

    assert [(o.suite, o.task, o.cell, o.runs_passed) for o in found] == [
        ("order-tracking", "t", "a/orders", 2),
        ("order-tracking", "t", "b/orders", 1),
        ("invoicing", "t", "agent/orders", 0),
        ("order-tracking", "other", "agent/orders", 2),
    ]


def test_the_outcomes_come_in_the_order_the_tasks_were_first_run_even_when_the_runs_are_not_together():
    results = [run(True, 1, 2, task="a"), run(True, 1, 2, task="b"), run(False, 2, 2, task="a"), run(True, 2, 2, task="b")]

    assert [(o.task, o.runs_passed) for o in outcomes(results)] == [("a", 1), ("b", 2)]


def test_a_recorded_trace_has_no_outcome():
    assert outcomes([result(passed("a"), suite="evals/orders", task="t"), result(failed("a", "x"))]) == []


def test_an_outcome_is_what_it_says_without_the_results():
    outcome = Outcome("s", "t", "c", runs=4, runs_passed=3, required=0.75)

    assert (outcome.pass_rate, outcome.pass_k, outcome.passed) == (0.75, False, True)


# --- whether the results fail the run --------------------------------------------------------------------------------------------------------------


def test_the_run_fails_when_a_task_does_not_pass_in_a_cell_and_not_for_a_run_that_failed_when_the_rate_is_reached():
    assert run_failed(runs_of([True, True, True])) is False
    assert run_failed(runs_of([True, False, True])) is True
    assert run_failed(runs_of([True, False, True], required=0.6)) is False


def test_the_run_fails_when_one_of_many_tasks_or_cells_does_not_pass():
    results = [*runs_of([True, True], runner="a"), *runs_of([True, False], runner="b")]

    assert run_failed(results) is True


def test_the_run_fails_when_a_recorded_trace_has_a_failed_check_and_not_otherwise():
    assert run_failed([result(passed("a")), result(failed("a", "x"))]) is True
    assert run_failed([result(passed("a")), result(passed("b"))]) is False


def test_a_recorded_trace_with_a_failed_check_fails_the_run_next_to_tasks_that_all_passed():
    assert run_failed([*runs_of([True, True]), result(failed("a", "x"))]) is True


def test_no_results_do_not_fail_the_run():
    assert run_failed([]) is False
