"""What the runs of a task in a cell come to: the pass rate, pass^k, and whether the suite's rate is reached."""

import pytest
from result_builders import NOTES, cell, failed, passed, record, result, scored, unjudged

from mcph.eval import CheckResult, CriterionVerdict, Outcome, Repetition, RubricScore, Verdict, outcomes, run_failed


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


# --- the mean score of a rubric over the runs ----------------------------------------------------------------------------------------------------

NOT_MET = CriterionVerdict.NOT_MET


def run_of(index: int, of: int, *checks: CheckResult, task: str = "t", **cell_options):
    """One run of a task in a cell, made by mcph, with these checks (a rubric, usually)."""
    return result(
        passed("a"),
        *checks,
        suite="order-tracking",
        task=task,
        run=record(),
        cell=cell(suite="order-tracking", **cell_options),
        repetition=Repetition(index, of, 1.0),
    )


def scores_of(*per_run: list[CheckResult], **options) -> tuple[RubricScore, ...]:
    """The scores of the outcome of runs that have these checks, one list for each run."""
    (outcome,) = outcomes([run_of(number, len(per_run), *checks, **options) for number, checks in enumerate(per_run, start=1)])
    return outcome.scores


def test_an_outcome_has_the_mean_score_of_a_rubric_over_its_runs_and_how_many_were_scored():
    # the scores of the three runs: 1.0, 0.5 (a required criterion is not met: the run fails) and 0.75
    runs = [[scored()], [scored(grounded=NOT_MET)], [scored(reads_before_writes=NOT_MET)]]

    assert scores_of(*runs) == (RubricScore("order-handling", 3, pytest.approx(0.75)),)


def test_a_run_that_has_no_score_is_not_in_the_mean_and_is_not_counted_as_scored():
    judge_failed = CheckResult("rubric.order-handling", Verdict.SKIPPED, reason="the judge failed: it did not answer in time")

    (score,) = scores_of([scored()], [judge_failed], [scored(grounded=NOT_MET)])

    assert (score.scored, score.mean) == (2, pytest.approx(0.75))  # 1.0 and 0.5, not 0 for the run that has none


def test_a_rubric_that_no_run_scored_is_there_with_no_mean():
    judge_failed = CheckResult("rubric.order-handling", Verdict.SKIPPED, reason="the judge failed: x")

    assert scores_of([judge_failed], [judge_failed]) == (RubricScore("order-handling", 0, None),)


def test_a_run_with_a_score_and_no_verdict_is_scored_all_the_same():
    # a required criterion that could not be decided skips the rubric, but the criteria that were answered have a score
    undecided = scored(grounded=CriterionVerdict.CANNOT_TELL)
    assert undecided.verdict is Verdict.SKIPPED and undecided.score == 1.0

    assert scores_of([undecided]) == (RubricScore("order-handling", 1, 1.0),)


def test_a_rubric_that_every_run_left_off_is_not_listed():
    assert scores_of([unjudged("order-handling")], [unjudged("order-handling")]) == ()


def test_the_rubrics_of_a_task_come_in_the_order_the_runs_have_them_and_each_has_its_own_mean():
    notes = scored("notes", NOTES, polite=NOT_MET)  # 0.5: only `polite` is not met, of two criteria of weight 1

    first, second = scores_of([scored(), notes], [scored(grounded=NOT_MET), notes])

    assert first == RubricScore("order-handling", 2, pytest.approx(0.75))
    assert second == RubricScore("notes", 2, 0.5)


def test_a_task_that_names_no_rubric_has_no_scores():
    assert scores_of([passed("expect_tools")], [failed("expect_tools", "x")]) == ()


def test_the_scores_of_a_task_in_one_cell_are_not_those_of_another():
    results = [
        run_of(1, 1, scored(), runner="sonnet"),
        run_of(1, 1, scored(grounded=NOT_MET), runner="haiku"),
    ]

    sonnet, haiku = outcomes(results)

    assert (sonnet.cell, sonnet.scores[0].mean) == ("sonnet/orders", 1.0)
    assert (haiku.cell, haiku.scores[0].mean) == ("haiku/orders", 0.5)
