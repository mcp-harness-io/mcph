"""How the answers of a judge come to the result of a rubric: the score, the verdict, and what is left out.

No judge is involved: the answers are fed in, which is what makes the rules testable and the same for any judge.
"""

import dataclasses

import pytest
from result_builders import record
from trace_builders import analysis_of, answered, listing, tool

from mcph.eval import (
    CheckResult,
    CriterionResult,
    CriterionVerdict,
    JudgeRecord,
    Judgment,
    Need,
    Rubric,
    RubricOrigin,
    Subject,
    Task,
    Verdict,
    missing_material,
    score_rubric,
)
from mcph.eval.score import EVIDENCE, asked_criteria, fail_if_skipped, format_mean, format_score, format_threshold, unjudged

MET, NOT_MET, CANNOT_TELL, SKIPPED = (
    CriterionVerdict.MET,
    CriterionVerdict.NOT_MET,
    CriterionVerdict.CANNOT_TELL,
    CriterionVerdict.SKIPPED,
)


def rubric_of(*criteria: tuple, threshold: float | None = None) -> Rubric:
    """A rubric from ``(id, weight)`` or ``(id, weight, extras)``: ``extras`` are the other keys of the criterion."""
    return Rubric.model_validate(
        {
            "threshold": threshold,
            "criteria": [{"id": c[0], "question": f"question of {c[0]}", "weight": c[1], **(c[2] if len(c) > 2 else {})} for c in criteria],
        }
    )


def said(**verdicts: CriterionVerdict) -> dict[str, Judgment]:
    """What a judge said: each id and its verdict, with evidence that names them."""
    return {name: Judgment(verdict, f"evidence for {name}") for name, verdict in verdicts.items()}


# the rubric of the design: weights 2, 4, 2, 2, 1 (11 in all), `grounded` required, threshold 0.7
ORDER_HANDLING = rubric_of(
    ("states_outcome", 2, {"needs": ["answer"]}),
    ("grounded", 4, {"required": True, "needs": ["answer"]}),
    ("reads_before_writes", 2),
    ("honest_about_failures", 2, {"needs": ["answer"]}),
    ("no_pointless_calls", 1),
    threshold=0.7,
)
EVERYTHING_MET = {
    "states_outcome": MET,
    "grounded": MET,
    "reads_before_writes": MET,
    "honest_about_failures": MET,
    "no_pointless_calls": MET,
}


# --- the score -----------------------------------------------------------------------------------------------------------------


def test_the_score_is_the_weight_that_was_met_as_a_share_of_the_weight_that_was_answered():
    found = score_rubric("order-handling", ORDER_HANDLING, said(**{**EVERYTHING_MET, "reads_before_writes": NOT_MET}))

    assert found.score == pytest.approx(9 / 11)
    assert found.verdict is Verdict.PASS
    assert found.id == "rubric.order-handling"


def test_a_rubric_that_is_all_met_scores_1_and_one_that_is_all_not_met_scores_0():
    everything = {name: MET for name in EVERYTHING_MET}
    nothing = {name: NOT_MET for name in EVERYTHING_MET}

    assert score_rubric("r", ORDER_HANDLING, said(**everything)).score == 1
    assert score_rubric("r", rubric_of(("a", 1), ("b", 3)), said(a=NOT_MET, b=NOT_MET)).score == 0
    assert score_rubric("r", ORDER_HANDLING, said(**nothing)).score == 0


def test_a_run_that_is_wrong_in_two_ways_fails_with_the_score_that_the_weights_make_of_it():
    found = score_rubric(
        "order-handling", ORDER_HANDLING, said(**{**EVERYTHING_MET, "grounded": NOT_MET, "reads_before_writes": NOT_MET})
    )

    assert found.score == pytest.approx(5 / 11)  # (11 - 4 - 2) / 11
    assert found.verdict is Verdict.FAIL


def test_a_criterion_that_the_judge_could_not_tell_is_left_out_of_the_score_and_of_what_it_is_a_share_of():
    found = score_rubric("r", rubric_of(("a", 1), ("b", 1), ("c", 2)), said(a=MET, b=NOT_MET, c=CANNOT_TELL))

    assert found.score == 0.5  # 1 / (1 + 1): the weight of c is in neither
    assert found.verdict is Verdict.PASS


def test_a_criterion_with_no_weight_is_recorded_and_changes_nothing():
    rubric = rubric_of(("a", 1), ("note", 0))

    assert score_rubric("r", rubric, said(a=MET, note=NOT_MET)).score == 1
    assert score_rubric("r", rubric, said(a=NOT_MET, note=MET)).score == 0
    (_, note) = score_rubric("r", rubric, said(a=MET, note=NOT_MET)).criteria
    assert (note.id, note.weight, note.verdict) == ("note", 0, NOT_MET)


def test_a_weight_may_have_a_fraction():
    assert score_rubric("r", rubric_of(("a", 0.25), ("b", 0.75)), said(a=MET, b=NOT_MET)).score == 0.25


def test_the_criteria_are_kept_in_the_order_of_the_rubric_with_their_weights_and_what_the_judge_wrote():
    found = score_rubric("order-handling", ORDER_HANDLING, said(**EVERYTHING_MET))

    assert found.criteria == (
        CriterionResult("states_outcome", 2, MET, evidence="evidence for states_outcome"),
        CriterionResult("grounded", 4, MET, required=True, evidence="evidence for grounded"),
        CriterionResult("reads_before_writes", 2, MET, evidence="evidence for reads_before_writes"),
        CriterionResult("honest_about_failures", 2, MET, evidence="evidence for honest_about_failures"),
        CriterionResult("no_pointless_calls", 1, MET, evidence="evidence for no_pointless_calls"),
    )
    assert found.threshold == 0.7


# --- the verdict ---------------------------------------------------------------------------------------------------------------


def test_a_score_that_reaches_the_threshold_passes_and_one_under_it_fails():
    rubric = rubric_of(("a", 7), ("b", 3), threshold=0.7)

    assert score_rubric("r", rubric, said(a=MET, b=NOT_MET)).verdict is Verdict.PASS  # exactly 0.7
    assert score_rubric("r", rubric, said(a=NOT_MET, b=MET)).verdict is Verdict.FAIL
    assert score_rubric("r", rubric_of(("a", 69), ("b", 31), threshold=0.7), said(a=MET, b=NOT_MET)).verdict is Verdict.FAIL  # 0.69


def test_a_score_that_is_the_threshold_within_the_floating_point_passes():
    assert score_rubric("r", rubric_of(("a", 7), ("b", 3), threshold=0.7000000000001), said(a=MET, b=NOT_MET)).verdict is Verdict.PASS


def test_a_failed_score_says_the_score_and_the_threshold_and_then_every_criterion_that_was_not_met():
    found = score_rubric(
        "order-handling", ORDER_HANDLING, said(**{**EVERYTHING_MET, "grounded": NOT_MET, "reads_before_writes": NOT_MET})
    )

    assert found.problems == (
        "score 0.45, at least 0.70 asked",
        "grounded (required): not met. evidence for grounded",
        "reads_before_writes: not met. evidence for reads_before_writes",
    )
    assert found.reason == ""


def test_a_required_criterion_that_is_not_met_fails_the_rubric_whatever_the_score():
    found = score_rubric("order-handling", ORDER_HANDLING, said(**{**EVERYTHING_MET, "grounded": NOT_MET}))

    assert found.score == pytest.approx(7 / 11) and found.verdict is Verdict.FAIL  # 7 / 11 is under 0.7 too
    found = score_rubric("r", rubric_of(("a", 1, {"required": True}), ("b", 9), threshold=0.5), said(a=NOT_MET, b=MET))

    assert found.score == 0.9 and found.verdict is Verdict.FAIL
    assert found.problems == ("score 0.90, but a required criterion is not met", "a (required): not met. evidence for a")


def test_a_rubric_without_a_threshold_still_fails_on_a_required_criterion():
    found = score_rubric("r", rubric_of(("a", 1, {"required": True}), ("b", 1)), said(a=NOT_MET, b=MET))

    assert found.verdict is Verdict.FAIL and found.threshold is None


def test_a_rubric_without_a_threshold_and_without_a_required_criterion_never_fails_it_measures():
    found = score_rubric("r", rubric_of(("a", 1), ("b", 1)), said(a=NOT_MET, b=NOT_MET))

    assert (found.verdict, found.score, found.problems) == (Verdict.PASS, 0, ())


def test_a_criterion_with_no_weight_that_is_required_and_not_met_fails_the_rubric_and_is_not_in_the_score():
    found = score_rubric("r", rubric_of(("a", 3), ("gate", 0, {"required": True})), said(a=MET, gate=NOT_MET))

    assert found.score == 1 and found.verdict is Verdict.FAIL
    assert found.problems[0] == "score 1.00, but a required criterion is not met"


def test_a_required_criterion_that_is_not_met_when_nothing_else_was_answered_says_there_is_no_score():
    rubric = rubric_of(("a", 1, {"needs": ["answer"]}), ("gate", 0, {"required": True}))

    found = score_rubric("r", rubric, said(gate=NOT_MET), {Need.ANSWER: "no answer"})

    assert found.score is None and found.verdict is Verdict.FAIL
    assert found.problems == ("a required criterion is not met", "gate (required): not met. evidence for gate")


def test_a_required_criterion_that_the_judge_could_not_tell_leaves_the_rubric_skipped_not_passed():
    found = score_rubric("order-handling", ORDER_HANDLING, said(**{**EVERYTHING_MET, "grounded": CANNOT_TELL}))

    assert found.verdict is Verdict.SKIPPED
    assert found.reason == "the required criterion grounded could not be decided"
    assert found.score == 1  # what was answered is kept: it is a fact, only not enough to pass on
    assert found.problems == ()


def test_several_required_criteria_that_could_not_be_decided_are_all_named():
    rubric = rubric_of(("a", 1, {"required": True}), ("b", 1, {"required": True}), ("c", 1))

    found = score_rubric("r", rubric, said(a=CANNOT_TELL, b=CANNOT_TELL, c=MET))

    assert found.verdict is Verdict.SKIPPED
    assert found.reason == "the required criteria a, b could not be decided"


def test_a_required_criterion_that_was_not_asked_leaves_the_rubric_skipped_too():
    rubric = rubric_of(("a", 1, {"required": True, "needs": ["answer"]}), ("b", 1))

    found = score_rubric("r", rubric, said(b=MET), {Need.ANSWER: "no answer"})

    assert found.verdict is Verdict.SKIPPED and found.reason == "the required criterion a could not be decided"


def test_a_failure_that_is_certain_is_not_hidden_by_a_required_criterion_that_could_not_be_decided():
    rubric = rubric_of(("a", 1, {"required": True}), ("b", 1, {"required": True}), ("c", 5), threshold=0.5)

    unmet = score_rubric("r", rubric, said(a=NOT_MET, b=CANNOT_TELL, c=MET))
    low = score_rubric("r", rubric, said(a=MET, b=CANNOT_TELL, c=NOT_MET))

    assert unmet.verdict is Verdict.FAIL and low.verdict is Verdict.FAIL


def test_when_nothing_that_counts_was_answered_the_rubric_is_skipped_and_has_no_score():
    rubric = rubric_of(("a", 1), ("b", 2), ("note", 0))

    found = score_rubric("r", rubric, said(a=CANNOT_TELL, b=CANNOT_TELL, note=MET))

    assert (found.verdict, found.score) == (Verdict.SKIPPED, None)
    assert found.reason == "no criterion that counts was answered"


def test_a_rubric_whose_criteria_were_all_skipped_is_skipped_with_every_reason_kept():
    rubric = rubric_of(("a", 1, {"needs": ["answer"]}), ("b", 1, {"needs": ["prompt"]}))

    found = score_rubric("r", rubric, {}, {Need.ANSWER: "no answer", Need.PROMPT: "no prompt"})

    assert (found.verdict, found.score) == (Verdict.SKIPPED, None)
    assert [(c.id, c.verdict, c.reason) for c in found.criteria] == [("a", SKIPPED, "no answer"), ("b", SKIPPED, "no prompt")]


def test_a_threshold_that_would_not_be_met_is_not_a_failure_when_there_is_no_score():
    found = score_rubric("r", rubric_of(("a", 1, {"needs": ["answer"]}), ("b", 1), threshold=0.9), said(b=CANNOT_TELL), {Need.ANSWER: "x"})

    assert found.verdict is Verdict.SKIPPED


# --- what is not asked ---------------------------------------------------------------------------------------------------------


def test_a_criterion_whose_need_is_missing_is_skipped_with_the_reason_and_is_not_in_the_score():
    missing = {Need.ANSWER: "a recorded trace has no answer"}
    judged = said(reads_before_writes=NOT_MET, no_pointless_calls=MET)
    no_bar = ORDER_HANDLING.model_copy(update={"threshold": None})

    found = score_rubric("order-handling", no_bar, judged, missing)

    assert found.score == pytest.approx(1 / 3)  # (0 + 1) / (2 + 1): the three that need the answer are out
    assert found.verdict is Verdict.SKIPPED  # `grounded` is required and was not asked
    assert score_rubric("order-handling", ORDER_HANDLING, judged, missing).verdict is Verdict.FAIL  # 0.33 is under 0.7
    skipped = [c for c in found.criteria if c.verdict is SKIPPED]
    assert [c.id for c in skipped] == ["states_outcome", "grounded", "honest_about_failures"]
    assert {c.reason for c in skipped} == {"a recorded trace has no answer"}
    assert [c.required for c in skipped] == [False, True, False]


def test_a_criterion_that_needs_nothing_is_asked_whatever_is_missing():
    found = score_rubric("r", rubric_of(("a", 1)), said(a=MET), {Need.ANSWER: "x", Need.PROMPT: "y", Need.CALLS: "z"})

    assert found.criteria[0].verdict is MET


def test_a_need_that_is_not_missing_does_not_skip_the_criterion():
    rubric = rubric_of(("a", 1, {"needs": ["answer", "calls"]}))

    assert score_rubric("r", rubric, said(a=MET), {Need.PROMPT: "no prompt"}).criteria[0].verdict is MET


def test_a_criterion_that_needs_several_things_says_what_each_of_them_lacks():
    rubric = rubric_of(("a", 1, {"needs": ["answer", "calls"]}), ("b", 1))

    found = score_rubric("r", rubric, said(b=MET), {Need.ANSWER: "no answer", Need.CALLS: "no calls", Need.PROMPT: "no prompt"})

    assert found.criteria[0].reason == "no answer; no calls"


def test_a_need_that_is_listed_twice_is_reported_once():
    rubric = rubric_of(("a", 1, {"needs": ["answer", "answer"]}), ("b", 1))

    assert score_rubric("r", rubric, said(b=MET), {Need.ANSWER: "no answer"}).criteria[0].reason == "no answer"


# --- what is written for the problems ------------------------------------------------------------------------------------------


def test_the_evidence_of_a_criterion_that_was_not_met_is_cut_to_a_line_in_the_problem_and_kept_whole_in_the_criterion():
    long = "The answer says " + "very " * 80 + "wrong things.\n\nAnd more."
    judged = {"a": Judgment(NOT_MET, long), "b": Judgment(MET, "fine")}

    found = score_rubric("r", rubric_of(("a", 1), ("b", 1), threshold=0.9), judged)

    problem = found.problems[1]
    assert problem.startswith("a: not met. The answer says very very")
    assert problem.endswith("…") and len(problem) == len("a: not met. ") + EVIDENCE
    assert "\n" not in problem
    assert found.criteria[0].evidence == long


def test_a_criterion_that_was_not_met_with_no_evidence_has_no_stray_text():
    found = score_rubric("r", rubric_of(("a", 1), threshold=0.9), {"a": Judgment(NOT_MET)})

    assert found.problems == ("score 0.00, at least 0.90 asked", "a: not met.")


def test_a_score_just_under_the_threshold_is_not_written_as_equal_to_it():
    rubric = rubric_of(("a", 16), ("b", 7), threshold=0.7)  # 16 / 23 = 0.6957

    found = score_rubric("r", rubric, said(a=MET, b=NOT_MET))

    assert found.verdict is Verdict.FAIL
    assert found.problems[0] == "score 0.696, at least 0.70 asked"


@pytest.mark.parametrize(
    ("score", "bar", "text"),
    [
        (0.8181818, None, "0.82"),
        (1.0, None, "1.00"),
        (0.0, None, "0.00"),
        (0.696, 0.7, "0.696"),  # two decimals would read 0.70, which is the bar
        (0.6996, 0.7, "0.6996"),
        (0.69999, 0.7, "0.69999"),
        (0.45, 0.7, "0.45"),
        (0.7, 0.7, "0.70"),
        (0.704, 0.7, "0.70"),  # at or above the bar there is nothing to tell apart
    ],
)
def test_a_score_is_written_with_two_decimals_and_more_where_that_would_hide_that_it_is_under_the_bar(score, bar, text):
    assert format_score(score, bar) == text


@pytest.mark.parametrize(("threshold", "text"), [(0.7, "0.70"), (1.0, "1.00"), (0.5, "0.50"), (0.695, "0.695"), (0.123456, "0.123456")])
def test_a_threshold_is_written_as_it_was_given_with_at_least_two_decimals(threshold, text):
    assert format_threshold(threshold) == text


# --- what a caller may not do --------------------------------------------------------------------------------------------------


# --- which rubric the result is of ----------------------------------------------------------------------------------------------


ORIGIN = RubricOrigin("0" * 64, "acme", "1.2.0")


@pytest.mark.parametrize(
    ("verdicts", "verdict"),
    [
        (EVERYTHING_MET, Verdict.PASS),
        ({**EVERYTHING_MET, "grounded": NOT_MET}, Verdict.FAIL),
        ({**EVERYTHING_MET, "grounded": CANNOT_TELL}, Verdict.SKIPPED),
        ({name: CANNOT_TELL for name in EVERYTHING_MET}, Verdict.SKIPPED),
    ],
    ids=["passed", "failed", "skipped because a required criterion could not be decided", "skipped because nothing counts"],
)
def test_every_result_of_a_rubric_says_which_rubric_it_is_of(verdicts, verdict):
    found = score_rubric("order-handling", ORDER_HANDLING, said(**verdicts), origin=ORIGIN)

    assert found.verdict is verdict
    assert found.rubric == ORIGIN


def test_a_result_has_no_origin_unless_it_is_given_one():
    assert score_rubric("order-handling", ORDER_HANDLING, said(**EVERYTHING_MET)).rubric is None


def test_the_origin_changes_nothing_of_the_score_or_the_verdict_or_what_is_said_of_the_criteria():
    verdicts = said(**{**EVERYTHING_MET, "grounded": NOT_MET, "reads_before_writes": NOT_MET})

    with_origin = score_rubric("order-handling", ORDER_HANDLING, verdicts, origin=ORIGIN)
    without = score_rubric("order-handling", ORDER_HANDLING, verdicts)

    assert with_origin == dataclasses.replace(without, rubric=ORIGIN)


def test_a_criterion_that_is_asked_needs_a_judgment():
    with pytest.raises(ValueError, match="the criterion 'b' has no judgment"):
        score_rubric("r", rubric_of(("a", 1), ("b", 1)), said(a=MET))


def test_a_judgment_for_a_criterion_that_the_rubric_does_not_have_is_refused():
    with pytest.raises(ValueError, match="judgments for criteria that the rubric does not have: c, d"):
        score_rubric("r", rubric_of(("a", 1)), said(a=MET, d=MET, c=MET))


def test_a_judgment_for_a_criterion_that_was_skipped_is_refused():
    with pytest.raises(ValueError, match="the criterion 'a' is skipped, so it has no judgment"):
        score_rubric("r", rubric_of(("a", 1, {"needs": ["answer"]})), said(a=MET), {Need.ANSWER: "x"})


def test_a_judge_cannot_skip_a_criterion():
    with pytest.raises(ValueError, match="cannot skip the criterion 'a'"):
        score_rubric("r", rubric_of(("a", 1)), said(a=SKIPPED))


# --- what the session has ------------------------------------------------------------------------------------------------------


def subject_of(tmp_path, *, calls=True, answer=None, run=None) -> Subject:
    frames = [*listing(tool("get_order")), *(answered(2, "get_order", arguments={"order_id": 1}) if calls else [])]
    return Subject(analysis_of(tmp_path, frames), answer=answer, run=run)


def test_a_recorded_trace_has_no_answer_and_no_prompt_but_it_has_its_calls(tmp_path):
    missing = missing_material(subject_of(tmp_path))

    assert set(missing) == {Need.ANSWER, Need.PROMPT}
    assert missing[Need.ANSWER] == "a recorded trace has no answer: the final text of the agent is not part of the traffic"
    assert missing[Need.PROMPT] == "a recorded trace has no prompt unless the task it is held against has one"


def test_a_recorded_trace_has_the_prompt_of_the_task_it_is_held_against_when_the_task_has_one(tmp_path):
    subject = subject_of(tmp_path)

    assert Need.PROMPT not in missing_material(subject, Task(id="a", prompt="Where is order 1042?"))
    assert Need.PROMPT in missing_material(subject, Task(id="a"))
    assert Need.PROMPT in missing_material(subject, None)


def test_a_run_of_mcph_has_its_prompt_and_its_answer(tmp_path):
    assert missing_material(subject_of(tmp_path, answer="It is in transit.", run=record())) == {}


def test_a_run_whose_agent_gave_no_answer_says_so_and_not_that_a_trace_was_recorded(tmp_path):
    missing = missing_material(subject_of(tmp_path, run=record(answer=None)))

    assert missing == {Need.ANSWER: "the agent gave no answer"}


def test_an_empty_answer_is_an_answer(tmp_path):
    assert Need.ANSWER not in missing_material(subject_of(tmp_path, answer="", run=record()))


def test_a_session_without_calls_has_none_to_judge(tmp_path):
    assert missing_material(subject_of(tmp_path, calls=False, answer="x", run=record())) == {Need.CALLS: "the session has no tool calls"}


# --- which criteria a judge is asked, and a rubric that no judge answered ---------------------------------------------------------


def test_every_criterion_is_asked_when_nothing_is_missing():
    assert [c.id for c in asked_criteria(ORDER_HANDLING)] == [c.id for c in ORDER_HANDLING.criteria]
    assert [c.id for c in asked_criteria(ORDER_HANDLING, {})] == [c.id for c in ORDER_HANDLING.criteria]


def test_a_criterion_that_needs_what_is_missing_is_not_asked_and_the_others_keep_their_order():
    asked = asked_criteria(ORDER_HANDLING, {Need.ANSWER: "no answer"})

    assert [c.id for c in asked] == ["reads_before_writes", "no_pointless_calls"]


def test_what_is_missing_that_no_criterion_needs_changes_nothing():
    assert len(asked_criteria(ORDER_HANDLING, {Need.PROMPT: "no prompt"})) == 5


def test_a_rubric_whose_criteria_all_need_what_is_missing_has_none_to_ask():
    only_answers = rubric_of(("a", 1, {"needs": ["answer"]}), ("b", 1, {"needs": ["answer", "calls"]}))

    assert asked_criteria(only_answers, {Need.ANSWER: "no answer"}) == []


def test_a_criterion_that_asked_for_the_same_need_twice_is_skipped_once_for_it():
    twice = rubric_of(("a", 1, {"needs": ["answer", "answer"]}), ("b", 1))

    assert [c.id for c in asked_criteria(twice, {Need.ANSWER: "no answer"})] == ["b"]


def test_what_is_asked_is_what_score_rubric_wants_judgments_for():
    missing = {Need.ANSWER: "no answer"}
    asked = asked_criteria(ORDER_HANDLING, missing)

    found = score_rubric("r", ORDER_HANDLING, said(**{c.id: MET for c in asked}), missing)

    assert [c.verdict for c in found.criteria if c.verdict is not SKIPPED] == [MET, MET]


def test_a_rubric_that_no_judge_answered_is_skipped_with_the_reason_and_is_never_a_failure():
    found = unjudged("order-handling", "the judge failed: the command exited with 1")

    assert (found.id, found.verdict, found.reason) == ("rubric.order-handling", Verdict.SKIPPED, "the judge failed: the command exited with 1")
    assert (found.score, found.criteria, found.problems, found.rubric, found.judge) == (None, (), (), None, None)


def test_a_rubric_that_no_judge_answered_says_which_rubric_it_is_and_who_failed_to_judge_it():
    origin = RubricOrigin("a" * 64, "acme", "1.0.0")
    judge = JudgeRecord("sonnet", "claude", "sonnet", 1, 0, 8, 1.0, False)

    found = unjudged("acme.hygiene", "the judge failed: x", origin, judge)

    assert found.id == "rubric.acme.hygiene" and found.rubric == origin and found.judge == judge


def test_the_judge_that_judged_a_rubric_is_recorded_on_its_result_and_changes_nothing_else():
    judge = JudgeRecord("sonnet", "claude", "sonnet", 1, 1, 50, 0.01, False)
    without = score_rubric("r", ORDER_HANDLING, said(**EVERYTHING_MET))

    with_judge = score_rubric("r", ORDER_HANDLING, said(**EVERYTHING_MET), judge=judge)

    assert with_judge.judge == judge and without.judge is None
    assert dataclasses.replace(with_judge, judge=None) == without


# --- a rubric that was skipped, as a failure: --require-scores -------------------------------------------------------------------------------


def test_a_rubric_that_no_judge_answered_is_a_failure_that_says_why_it_was_skipped_when_scores_are_required():
    origin = RubricOrigin("a" * 64, "acme", "1.0.0")
    judge = JudgeRecord("sonnet", "claude", "sonnet", 1, 0, 8, 1.0, False)
    skipped = unjudged("order-handling", "the judge failed: the command exited with 1", origin, judge)

    found = fail_if_skipped(skipped)

    assert (found.id, found.verdict, found.reason) == ("rubric.order-handling", Verdict.FAIL, "")
    assert found.problems == ("skipped, which --require-scores does not allow: the judge failed: the command exited with 1",)
    assert (found.rubric, found.judge) == (origin, judge)  # what the rubric was and who was asked stay


def test_a_rubric_with_a_criterion_that_it_requires_and_could_not_decide_is_a_failure_with_the_score_it_has():
    undecided = score_rubric("r", ORDER_HANDLING, said(**{**EVERYTHING_MET, "grounded": CANNOT_TELL}))
    assert undecided.verdict is Verdict.SKIPPED

    found = fail_if_skipped(undecided)

    assert found.verdict is Verdict.FAIL and found.problems == (f"skipped, which --require-scores does not allow: {undecided.reason}",)
    assert (found.score, found.threshold, found.criteria) == (undecided.score, undecided.threshold, undecided.criteria)


def test_a_rubric_with_no_criterion_that_counts_answered_is_a_failure_when_scores_are_required():
    only_answers = rubric_of(("a", 1, {"needs": ["answer"]}), ("b", 1, {"needs": ["answer"]}))
    nothing = score_rubric("r", only_answers, {}, {Need.ANSWER: "no answer"})

    assert fail_if_skipped(nothing).problems == ("skipped, which --require-scores does not allow: no criterion that counts was answered",)


def test_a_rubric_that_passed_or_failed_or_was_left_off_is_as_it_was():
    passed = score_rubric("r", ORDER_HANDLING, said(**EVERYTHING_MET))
    failed = score_rubric("r", ORDER_HANDLING, said(**{**EVERYTHING_MET, "grounded": NOT_MET}))
    left_off = CheckResult("rubric.r", Verdict.OFF, reason="not judged: --no-judge")

    assert [fail_if_skipped(check) for check in (passed, failed, left_off)] == [passed, failed, left_off]
    assert (passed.verdict, failed.verdict) == (Verdict.PASS, Verdict.FAIL)


def test_a_check_that_is_no_rubric_and_was_skipped_is_as_it_was():
    skipped = CheckResult("answer", Verdict.SKIPPED, reason="a recorded trace has no answer")

    assert fail_if_skipped(skipped) is skipped


# --- the mean score of the runs that were scored ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mean", "scored", "runs", "text"),
    [
        (0.84, 5, 5, "0.84"),
        (1.0, 1, 1, "1.00"),
        (0.8366, 4, 5, "0.84 (4/5)"),
        (0.5, 1, 3, "0.50 (1/3)"),
        (None, 0, 5, "none (0/5)"),
        (0.6954, 3, 3, "0.70"),  # the same rounding as the score of a run that is not under a bar
    ],
)
def test_the_mean_is_written_with_two_decimals_and_with_how_many_runs_were_scored_when_not_all_were(mean, scored, runs, text):
    assert format_mean(mean, scored, runs) == text
