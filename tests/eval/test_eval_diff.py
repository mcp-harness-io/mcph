"""Comparing two run reports: what passed in a cell before and does not pass now."""

import dataclasses

import pytest
from result_builders import (
    NOTES,
    OF_A_PACK,
    OF_THE_FILE,
    SONNET,
    cell,
    failed,
    judge_failed,
    judge_record,
    off,
    passed,
    record,
    report_of,
    result,
    runs,
    scored,
    scored_runs,
    skipped,
    unjudged,
)

from mcph.eval import (
    Change,
    CriterionVerdict,
    EvalError,
    Repetition,
    RubricOrigin,
    ScoreEntry,
    Verdict,
    Where,
    build_run_report,
    diff_reports,
)
from mcph.eval.diff import RubricWhere, ScoreChange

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


# --- the mean score of a rubric ---------------------------------------------------------------------------------------------------

NOT_MET = CriterionVerdict.NOT_MET
RUBRIC = "order-handling"
AT = RubricWhere(SUITE, TASK, "sonnet/orders", RUBRIC)


def scores_diff(before: list[dict | None], now: list[dict | None], **options):
    """The comparison of one task in one cell whose runs have these verdicts in the base and in the head."""
    return diff_of([scored_runs(before)], [scored_runs(now)], **options)


def only_score(diff):
    (change,) = diff.scores
    return change


def test_the_mean_score_of_a_rubric_is_compared_for_each_task_in_each_cell_with_the_change_and_how_many_runs_were_scored():
    # the scores of the runs of the head: 1.0 and 0.75 (a criterion that is not required is not met)
    diff = scores_diff([{}, {}], [{}, {"reads_before_writes": NOT_MET}])

    change = only_score(diff)

    assert change.at == AT
    assert (change.base, change.head) == (ScoreEntry(rubric=RUBRIC, scored=2, mean=1.0), ScoreEntry(rubric=RUBRIC, scored=2, mean=0.875))
    assert (change.base_runs, change.head_runs) == (2, 2)
    assert change.delta == -0.125 and change.changed is True and change.comparable is True and change.drop is False


def test_a_mean_that_is_the_same_is_compared_and_is_not_a_change():
    diff = scores_diff([{}, {"reads_before_writes": NOT_MET}], [{"reads_before_writes": NOT_MET}, {}])

    assert only_score(diff).delta == 0 and only_score(diff).changed is False
    assert diff.score_changes == ()


def test_a_mean_of_fewer_runs_is_a_change_even_when_the_mean_is_the_same():
    diff = scores_diff([{}, {}, {}], [{}, None, None])

    change = only_score(diff)
    assert (change.base.scored, change.head.scored, change.delta) == (3, 1, 0)
    assert change.changed is True and diff.score_changes == (change,)


def test_the_same_share_of_the_runs_that_were_scored_is_the_same_whatever_the_number_of_runs():
    diff = scores_diff([{}, None], [{}, {}, None, None])

    assert only_score(diff).changed is False and diff.score_changes == ()


@pytest.mark.parametrize(
    ("before", "now", "changed"),
    [
        (0.994, 0.996, False),  # 0.99 and 1.00 are different at two decimals, but half of the last one is the least that shows
        (0.994, 0.999, True),
        (0.5, 0.505, True),
        (0.505, 0.5, True),
        (0.5, 0.5049, False),
        (None, None, False),
        (0.5, None, True),
        (None, 0.5, True),
    ],
)
def test_a_mean_has_changed_when_it_has_changed_as_far_as_two_decimals_show_or_a_report_has_none(before, now, changed):
    def entry(mean):
        return ScoreEntry(rubric=RUBRIC, scored=0 if mean is None else 1, mean=mean)

    change = ScoreChange(AT, entry(before), entry(now), 1, 1)

    assert change.changed is changed
    assert change.delta is None if None in (before, now) else change.delta == pytest.approx(now - before)


def test_the_changes_of_the_means_are_listed_in_the_order_of_the_base_and_the_ones_that_are_not_changes_are_left_out():
    diff = diff_of(
        [scored_runs([{}], runner="b"), scored_runs([{}], runner="a"), scored_runs([{}], runner="c")],
        [scored_runs([{"reads_before_writes": NOT_MET}], runner="a"), scored_runs([{}], runner="b"), scored_runs([{}], runner="c")],
    )

    assert [change.at.cell for change in diff.scores] == ["b/orders", "a/orders", "c/orders"]
    assert [change.at.cell for change in diff.score_changes] == ["a/orders"]


def test_the_scores_of_two_tasks_and_two_rubrics_in_one_cell_are_each_compared_with_their_own():
    notes = [scored("notes", rubric=NOTES, origin=OF_A_PACK, judge=judge_record())]
    both = lambda verdicts: result(  # noqa: E731
        passed("a"), scored(RUBRIC, origin=OF_THE_FILE, judge=judge_record(), **verdicts), *notes, suite=SUITE, task=TASK, run=record(), cell=cell("sonnet", suite=SUITE)
    )

    diff = diff_of([[both({})]], [[both({"reads_before_writes": NOT_MET})]])

    assert [(change.at.rubric, change.changed) for change in diff.scores] == [(RUBRIC, True), ("notes", False)]


def test_a_fall_of_the_mean_by_the_score_drop_or_more_is_a_score_drop_and_a_smaller_one_is_not():
    cases = [(0.1, True), (0.125, True), (0.13, False), (0.9, False)]  # the mean falls from 1.0 to 0.875: by 0.125

    for score_drop, flagged in cases:
        diff = scores_diff([{}, {}], [{}, {"reads_before_writes": NOT_MET}], score_drop=score_drop)

        assert only_score(diff).drop is flagged, score_drop
        assert len(diff.score_drops) == (1 if flagged else 0)
        assert diff.score_drop == score_drop


def test_a_rise_of_the_mean_is_never_a_score_drop_and_without_score_drop_nothing_is():
    rise = scores_diff([{"reads_before_writes": NOT_MET}], [{}], score_drop=0.1)
    fall = scores_diff([{}], [{"reads_before_writes": NOT_MET}])

    assert only_score(rise).drop is False and rise.score_drops == ()
    assert only_score(fall).drop is False and fall.score_drops == () and fall.score_drop is None


def test_a_score_drop_is_not_a_regression_because_the_task_still_passes_and_pass_and_fail_are_compared_as_before():
    diff = scores_diff([{}], [{"reads_before_writes": NOT_MET}], score_drop=0.1)

    assert only(diff).change is Change.SAME and diff.regressions == ()
    assert len(diff.score_drops) == 1


@pytest.mark.parametrize("score_drop", [0, -0.1, 1.5, 1.0001])
def test_a_score_drop_that_is_not_more_than_0_and_at_most_1_is_an_error(score_drop):
    with pytest.raises(EvalError, match="--score-drop is the fall of a mean score to flag, .*more than 0, and at most 1"):
        scores_diff([{}], [{}], score_drop=score_drop)


def test_a_score_drop_of_1_is_the_fall_of_the_whole_score_and_is_allowed():
    diff = scores_diff([{}], [{"grounded": NOT_MET, "reads_before_writes": NOT_MET, "states_outcome": NOT_MET}], score_drop=1)

    assert only_score(diff).drop is True


# --- a rubric that only one report has, and a mean that a report lacks ----------------------------------------------------------------------


def test_a_rubric_that_only_one_report_has_a_score_for_is_listed_and_not_compared():
    only_in_base = [result(passed("a"), scored("old", origin=OF_THE_FILE, judge=judge_record()), suite=SUITE, task=TASK, run=record(), cell=cell("sonnet", suite=SUITE))]
    only_in_head = [result(passed("a"), scored("new", origin=OF_THE_FILE, judge=judge_record()), suite=SUITE, task=TASK, run=record(), cell=cell("sonnet", suite=SUITE))]

    diff = diff_of([only_in_base], [only_in_head])

    assert diff.scores == ()
    assert diff.scores_only_base == (RubricWhere(SUITE, TASK, "sonnet/orders", "old"),)
    assert diff.scores_only_head == (RubricWhere(SUITE, TASK, "sonnet/orders", "new"),)
    assert diff.scores_only_base[0].where == Where(SUITE, TASK, "sonnet/orders")


def test_a_rubric_that_the_head_left_off_has_no_score_in_the_head_and_is_listed_as_only_in_the_base():
    left_off = [result(passed("a"), unjudged(RUBRIC), suite=SUITE, task=TASK, run=record(), cell=cell("sonnet", suite=SUITE))]

    diff = diff_of([scored_runs([{}])], [left_off])

    assert diff.scores == () and diff.scores_only_base == (AT,) and diff.scores_only_head == ()


def test_a_report_in_which_no_run_was_scored_has_no_mean_and_the_other_has_one():
    diff = scores_diff([{}, {}], [None, None])

    change = only_score(diff)
    assert (change.head.scored, change.head.mean, change.delta, change.changed, change.drop) == (0, None, None, True, False)
    assert change.head_runs == 2


def test_two_reports_in_which_no_run_was_scored_have_no_change():
    diff = scores_diff([None], [None])

    assert only_score(diff).changed is False and diff.score_changes == ()


def test_reports_without_a_rubric_have_no_scores_and_read_no_runs_for_them():
    diff = diff_of([runs([True])], [runs([False])])

    assert (diff.scores, diff.scores_only_base, diff.scores_only_head, diff.score_changes, diff.not_comparable) == ((), (), (), (), {})


# --- scores that cannot be compared ---------------------------------------------------------------------------------------------------------------------


def judged_by(judge, *, origin=OF_THE_FILE, base_judge=None, base_origin=OF_THE_FILE, **options):
    """One task in one cell: the base's rubric was judged by ``base_judge`` (sonnet), the head's by ``judge``."""
    return diff_of(
        [scored_runs([{}, {}], judge=base_judge or judge_record(), origin=base_origin)],
        [scored_runs([{}, {"grounded": NOT_MET}], judge=judge, origin=origin)],
        **options,
    )


def test_scores_that_another_judge_made_cannot_be_compared_and_the_sentence_names_the_judges_and_their_models():
    diff = judged_by(judge_record("haiku", model="claude-haiku-4-5"))

    change = only_score(diff)
    assert change.comparable is False and change.drop is False
    assert change.differences == ("the judge was sonnet (claude-sonnet-5-5) in the base and haiku (claude-haiku-4-5) in the head",)
    assert diff.not_comparable == {RUBRIC: change.differences}
    assert change.delta == -0.25 and change.changed is True  # the means (1.0 and 0.75) are there to be shown
    assert only(diff).change is Change.REGRESSION  # and pass and fail are compared as usual


def test_the_same_judge_with_another_model_is_another_judge_for_the_scores_it_gives():
    diff = judged_by(judge_record(model="claude-sonnet-6"))

    assert only_score(diff).differences == ("the judge was sonnet (claude-sonnet-5-5) in the base and sonnet (claude-sonnet-6) in the head",)


def test_a_judge_that_does_not_say_its_model_is_told_by_its_kind():
    diff = judged_by(judge_record("cheap", kind="command", model=None))

    assert only_score(diff).differences == ("the judge was sonnet (claude-sonnet-5-5) in the base and cheap (command) in the head",)


def test_a_judge_that_has_another_name_and_is_the_same_kind_and_model_gives_scores_that_can_be_compared():
    diff = judged_by(judge_record("renamed"))

    assert only_score(diff).comparable is True and diff.not_comparable == {}


def test_scores_made_with_another_version_of_the_judge_prompt_cannot_be_compared():
    diff = judged_by(dataclasses.replace(judge_record(), prompt_version=2))

    assert only_score(diff).differences == ("the version of the judge prompt was 1 in the base and 2 in the head",)


def test_scores_of_a_rubric_that_changed_cannot_be_compared_and_the_packs_that_it_came_from_are_said_when_they_differ():
    before = RubricOrigin("a" * 64, "core", "1.1.0")
    after = RubricOrigin("b" * 64, "core", "1.2.0")

    diff = judged_by(judge_record(), origin=after, base_origin=before)

    assert only_score(diff).differences == ("the rubric is not the same (core 1.1.0 in the base, core 1.2.0 in the head)",)


def test_a_rubric_of_a_suite_file_that_changed_is_not_the_same_and_no_pack_is_named():
    diff = judged_by(judge_record(), origin=RubricOrigin("c" * 64))

    assert only_score(diff).differences == ("the rubric is not the same",)


def test_a_rubric_that_changed_while_the_pack_stayed_the_same_says_no_pack():
    pack = RubricOrigin("a" * 64, "core", "1.1.0")

    diff = judged_by(judge_record(), origin=dataclasses.replace(pack, hash="b" * 64), base_origin=pack)

    assert only_score(diff).differences == ("the rubric is not the same",)


def test_scores_of_an_extended_rubric_are_compared_when_hash_matches():
    extended = RubricOrigin("a" * 64, pack="core", pack_version="1.1.0", extends="core.mcp_session")

    diff = judged_by(judge_record(), origin=extended, base_origin=extended)

    assert only_score(diff).comparable is True
    assert only_score(diff).differences == ()


def test_everything_that_is_not_the_same_is_said_in_the_order_judge_prompt_rubric():
    diff = judged_by(dataclasses.replace(judge_record("haiku", model="claude-haiku-4-5"), prompt_version=2), origin=OF_A_PACK)

    assert only_score(diff).differences == (
        "the judge was sonnet (claude-sonnet-5-5) in the base and haiku (claude-haiku-4-5) in the head",
        "the version of the judge prompt was 1 in the base and 2 in the head",
        "the rubric is not the same",
    )


def test_a_report_that_does_not_say_who_judged_is_not_the_same_as_one_that_does():
    diff = diff_of([scored_runs([{}], judge=None)], [scored_runs([{}])])

    assert only_score(diff).differences == (
        "the judge was a judge (not known) in the base and sonnet (claude-sonnet-5-5) in the head",
        "the version of the judge prompt was not known in the base and 1 in the head",
    )


def test_scores_that_were_made_in_different_ways_that_say_nothing_more_still_cannot_be_compared():
    codex = judge_record("gpt", kind="codex", model="gpt-x")
    one, other = RubricOrigin("a" * 64), RubricOrigin("b" * 64)
    # the judges, the versions of the prompt and the rubrics are the same in both reports, but not the way they go together:
    # in the base sonnet used version 1 for the rubric `one` and gpt version 2 for `other`, and in the head it is the other way round
    base = scored_runs([{}, {}], judge=[SONNET, dataclasses.replace(codex, prompt_version=2)], origin=[one, other])
    head = scored_runs([{}, {}], judge=[dataclasses.replace(SONNET, prompt_version=2), codex], origin=[other, one])

    diff = diff_of([base], [head])

    assert only_score(diff).differences == ("the scores were not made the same way",)


def test_a_rubric_that_was_judged_by_two_judges_in_one_report_says_both():
    codex = judge_record("gpt", kind="codex", model=None)

    diff = diff_of([scored_runs([{}, {}], judge=[SONNET, codex])], [scored_runs([{}, {}])])

    assert only_score(diff).differences == ("the judge was sonnet (claude-sonnet-5-5) and gpt (codex) in the base and sonnet (claude-sonnet-5-5) in the head",)


def test_one_that_has_no_score_in_a_report_has_nothing_to_compare_and_is_comparable():
    diff = diff_of([scored_runs([{}])], [scored_runs([None], judge=judge_record("haiku", model="claude-haiku-4-5"))])

    assert only_score(diff).comparable is True  # the head has no score, so no judge made one


def test_not_comparable_groups_the_sentences_of_each_rubric_without_repeating_one():
    haiku = judge_record("haiku", model="claude-haiku-4-5")
    diff = diff_of(
        [scored_runs([{}], runner="a"), scored_runs([{}], runner="b"), scored_runs([{}], runner="c")],
        [scored_runs([{}], runner="a", judge=haiku), scored_runs([{}], runner="b", judge=haiku), scored_runs([{}], runner="c")],
    )

    assert [change.comparable for change in diff.scores] == [False, False, True]
    assert diff.not_comparable == {RUBRIC: ("the judge was sonnet (claude-sonnet-5-5) in the base and haiku (claude-haiku-4-5) in the head",)}


def test_with_a_score_drop_scores_that_cannot_be_compared_are_an_error_that_says_why():
    with pytest.raises(EvalError) as error:
        judged_by(judge_record("haiku", model="claude-haiku-4-5"), score_drop=0.1)

    assert str(error.value) == (
        "--score-drop compares the mean scores of rubrics, and the scores of the two reports cannot be compared: "
        "the judge was sonnet (claude-sonnet-5-5) in the base and haiku (claude-haiku-4-5) in the head"
    )


def test_with_a_score_drop_the_scores_that_can_be_compared_are_enough_and_the_others_are_not_flagged():
    haiku = judge_record("haiku", model="claude-haiku-4-5")
    diff = diff_of(
        [scored_runs([{}], runner="a"), scored_runs([{}], runner="b")],
        [scored_runs([{"grounded": NOT_MET}], runner="a", judge=haiku), scored_runs([{"grounded": NOT_MET}], runner="b")],
        score_drop=0.1,
    )

    assert [(change.at.cell, change.comparable, change.drop) for change in diff.scores] == [("a/orders", False, False), ("b/orders", True, True)]


def test_with_a_score_drop_reports_with_no_rubric_in_common_are_an_error_and_so_are_reports_with_no_rubric_at_all():
    with pytest.raises(EvalError, match=r"the two reports have no rubric of a task in a cell in common \(a score is told by its suite, task, cell and rubric\)"):
        diff_of([runs([True])], [runs([True])], score_drop=0.1)
    with pytest.raises(EvalError, match="have no rubric of a task in a cell in common"):
        diff_of([scored_runs([{}])], [[result(passed("a"), scored("other"), suite=SUITE, task=TASK, run=record(), cell=cell("sonnet", suite=SUITE))]], score_drop=0.1)


def test_with_a_score_drop_a_rubric_that_no_run_was_scored_for_is_an_error_because_there_is_no_mean_to_compare():
    with pytest.raises(EvalError, match="no run of a rubric that both reports have was scored, so there is no mean to compare"):
        scores_diff([{}], [None], score_drop=0.1)
    with pytest.raises(EvalError, match="no run of a rubric that both reports have was scored"):
        scores_diff([None], [None], score_drop=0.1)


# --- the rubrics of the head that were skipped ---------------------------------------------------------------------------------------------


def test_the_rubrics_of_the_head_that_were_skipped_are_listed_when_scores_are_required_with_the_runs_and_the_reason():
    diff = scores_diff([{}, {}, {}, {}], [None, {}, None, None], require_scores=True)

    assert [(item.at, item.repeats, item.reason) for item in diff.unscored] == [(AT, (1, 3, 4), "the judge failed: it did not answer in time")]


def test_runs_that_were_skipped_for_another_reason_are_listed_apart_and_a_rubric_in_another_cell_is_another():
    def skipped_for(reason: str, number: int, runner: str = "sonnet"):
        check = dataclasses.replace(judge_failed(RUBRIC, OF_THE_FILE, judge_record()), reason=reason)
        return result(passed("agent_finished"), check, suite=SUITE, task=TASK, run=record(), cell=cell(runner, suite=SUITE), repetition=Repetition(number, 3, 1.0))

    head = [skipped_for("slow", 1), skipped_for("no answer", 2), skipped_for("slow", 3), skipped_for("slow", 1, "haiku")]

    diff = diff_of([scored_runs([{}, {}, {}]), scored_runs([{}], runner="haiku")], [head], require_scores=True)

    assert [(item.at.cell, item.repeats, item.reason) for item in diff.unscored] == [
        ("sonnet/orders", (1, 3), "slow"),
        ("sonnet/orders", (2,), "no answer"),
        ("haiku/orders", (1,), "slow"),
    ]


def test_without_require_scores_nothing_is_listed_as_unscored():
    assert scores_diff([{}], [None]).unscored == ()


def test_a_rubric_that_is_skipped_in_the_base_and_not_in_the_head_is_not_listed():
    assert scores_diff([None], [{}], require_scores=True).unscored == ()


def test_only_the_cells_that_are_compared_have_their_skipped_rubrics_listed():
    diff = diff_of(
        [scored_runs([{}], runner="a"), scored_runs([{}], runner="b")],
        [scored_runs([None], runner="a"), scored_runs([None], runner="b")],
        cells=["b/orders"],
        require_scores=True,
    )

    assert [item.at.cell for item in diff.unscored] == ["b/orders"]


def test_a_rubric_that_failed_because_scores_were_required_is_a_failure_of_the_head_and_not_one_that_has_no_score():
    skipped_then_failed = [
        result(
            passed("agent_finished"),
            dataclasses.replace(judge_failed(RUBRIC, OF_THE_FILE, judge_record()), verdict=Verdict.FAIL, problems=("skipped, which --require-scores does not allow: x",), reason=""),
            suite=SUITE,
            task=TASK,
            run=record(),
            cell=cell("sonnet", suite=SUITE),
        )
    ]

    diff = diff_of([scored_runs([{}])], [skipped_then_failed], require_scores=True)

    assert diff.unscored == () and only(diff).change is Change.REGRESSION


def test_a_check_that_is_skipped_and_is_no_rubric_is_not_an_unscored_rubric():
    head = [result(passed("agent_finished"), skipped("answer", "no answer"), suite=SUITE, task=TASK, run=record(), cell=cell("sonnet", suite=SUITE))]

    assert diff_of([runs([True])], [head], require_scores=True).unscored == ()


# --- what explains a regression, for a rubric ------------------------------------------------------------------------------------------------


def test_for_a_rubric_that_failed_the_criteria_that_were_not_met_are_listed_with_how_often_in_the_head_and_in_the_base():
    before = scored_runs([{}, {"reads_before_writes": NOT_MET}, {}])
    now = scored_runs([{"grounded": NOT_MET}, {"grounded": NOT_MET, "reads_before_writes": NOT_MET}, {}])

    diff = diff_of([before], [now])

    (check,) = only(diff).checks
    assert check.check == f"rubric.{RUBRIC}" and check.failed_now == 2 and check.failed_before == 0
    assert [(c.criterion, c.unmet_now, c.unmet_before) for c in check.criteria] == [("grounded", 2, 0), ("reads_before_writes", 1, 1)]


def test_a_criterion_that_was_met_in_every_run_of_the_head_is_not_listed():
    diff = diff_of([scored_runs([{}])], [scored_runs([{"grounded": NOT_MET}])])

    assert [c.criterion for c in only(diff).checks[0].criteria] == ["grounded"]


def test_a_recorded_trace_in_a_report_is_no_run_and_its_scores_are_not_those_of_a_task():
    trace = lambda judge: result(passed("a"), scored(RUBRIC, origin=OF_THE_FILE, judge=judge), path="trace.jsonl")  # noqa: E731

    diff = diff_of([scored_runs([{}]), [trace(judge_record())]], [scored_runs([{}]), [trace(judge_record("haiku", model="claude-haiku-4-5"))]])

    assert [(change.at, change.differences) for change in diff.scores] == [(AT, ())]


def test_a_check_that_is_no_rubric_has_no_criteria_to_list():
    diff = diff_of([runs([True])], [runs([False])])

    assert only(diff).checks[0].criteria == ()


def test_the_criteria_of_a_rubric_that_has_none_in_the_report_are_none():
    broken = [result(failed(f"rubric.{RUBRIC}", "score 0.5, at least 0.70 asked"), suite=SUITE, task=TASK, run=record(), cell=cell("sonnet", suite=SUITE))]

    diff = diff_of([scored_runs([{}])], [broken])

    assert only(diff).checks[0].criteria == ()
