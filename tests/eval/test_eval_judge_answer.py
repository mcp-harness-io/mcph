"""What a judge answered: found in what it wrote, checked against what was asked, and made one when it was asked several times."""

import json

import pytest

from mcph.eval import CriterionVerdict, Judgment
from mcph.eval.judge_answer import AnswerError, last_json_object, parse_answer, vote

MET, NOT_MET, CANNOT_TELL = CriterionVerdict.MET, CriterionVerdict.NOT_MET, CriterionVerdict.CANNOT_TELL


def entry(identifier="a", verdict="met", evidence="because"):
    return {"id": identifier, "verdict": verdict, "evidence": evidence}


def answer(*entries) -> str:
    return json.dumps({"criteria": list(entries)})


def problem_with(text: str, asked=("a", "b")) -> str:
    with pytest.raises(AnswerError) as caught:
        parse_answer(text, asked)
    return str(caught.value)


# --- finding the object -----------------------------------------------------------------------------------------------------


def test_an_answer_that_is_the_object_alone_is_found():
    assert last_json_object('{"a": 1}') == {"a": 1}


def test_an_object_in_words_or_in_a_code_fence_is_found():
    assert last_json_object('Here it is:\n```json\n{"a": 1}\n```\nI hope it helps.') == {"a": 1}


def test_the_last_object_is_the_answer_when_there_are_several():
    assert last_json_object('{"a": 1} then {"b": 2}') == {"b": 2}


def test_an_object_inside_another_is_not_taken_for_the_last():
    assert last_json_object('{"a": {"b": 2}}') == {"a": {"b": 2}}


def test_a_brace_that_starts_nothing_is_stepped_over():
    assert last_json_object('{ not json {"a": 1}') == {"a": 1}


def test_an_object_in_a_list_is_found_and_the_list_is_not_an_object():
    assert last_json_object('[1, {"a": 1}]') == {"a": 1}
    with pytest.raises(AnswerError, match="has no JSON object"):
        last_json_object("[1, 2]")


def test_an_answer_that_has_no_object_says_so():
    with pytest.raises(AnswerError, match="the answer has no JSON object"):
        last_json_object("I cannot decide.")


def test_an_answer_that_is_empty_says_it_is_empty():
    for text in ("", "  \n"):
        with pytest.raises(AnswerError, match="the answer is empty"):
            last_json_object(text)


# --- checking it against what was asked -------------------------------------------------------------------------------------


def test_an_answer_with_an_entry_for_every_criterion_gives_a_judgment_for_each():
    judgments = parse_answer(answer(entry("a", "met", "yes"), entry("b", "not_met", "no")), ["a", "b"])

    assert judgments == {"a": Judgment(MET, "yes"), "b": Judgment(NOT_MET, "no")}


def test_the_entries_may_come_in_any_order_and_cannot_tell_is_a_verdict():
    judgments = parse_answer(answer(entry("b", "cannot_tell"), entry("a")), ["a", "b"])

    assert judgments["b"].verdict is CANNOT_TELL and judgments["a"].verdict is MET


def test_the_white_space_around_the_evidence_is_dropped_and_evidence_may_be_empty():
    judgments = parse_answer(answer(entry("a", evidence="  why \n"), entry("b", evidence="")), ["a", "b"])

    assert [judgments["a"].evidence, judgments["b"].evidence] == ["why", ""]


def test_an_answer_with_no_criteria_list_is_refused_and_the_message_says_what_the_key_is():
    assert "the answer has no `criteria` list: it must be an object with the key `criteria`" in problem_with('{"verdicts": []}')
    assert "no `criteria` list" in problem_with('{"criteria": "met"}')


def test_an_entry_that_is_not_an_object_is_refused():
    assert "entry 1 of `criteria` is not an object" in problem_with(json.dumps({"criteria": ["met", entry("a"), entry("b")]}))


def test_an_entry_without_an_id_that_is_text_is_refused():
    message = problem_with(json.dumps({"criteria": [{"verdict": "met", "evidence": "x"}, entry("a"), entry("b")]}))

    assert "entry 1 of `criteria` has no `id` that is a string" in message


def test_an_id_that_was_not_asked_is_refused_and_the_message_lists_the_ids_that_were():
    message = problem_with(answer(entry("a"), entry("b"), entry("c")))

    assert "'c' is not a criterion that was asked (they are: a, b)" in message


def test_a_criterion_that_is_answered_twice_is_refused():
    assert "the criterion 'a' is answered twice" in problem_with(answer(entry("a"), entry("a"), entry("b")))


@pytest.mark.parametrize("verdict", ["maybe", "MET", None, True, 1])
def test_a_verdict_that_is_not_met_not_met_or_cannot_tell_is_refused(verdict):
    message = problem_with(answer(entry("a", verdict), entry("b")))

    assert "the verdict of 'a' must be one of met, not_met, cannot_tell" in message


@pytest.mark.parametrize("evidence", [None, 3, ["x"]])
def test_evidence_that_is_not_text_is_refused(evidence):
    assert "the evidence of 'a' must be a string" in problem_with(answer(entry("a", evidence=evidence), entry("b")))


def test_a_criterion_that_has_no_entry_is_said_to_be_missing():
    assert "the criterion b is not answered" in problem_with(answer(entry("a")))


def test_several_criteria_that_have_no_entry_are_all_named():
    assert "the criteria a, b are not answered" in problem_with(answer())


def test_a_criterion_whose_entry_is_bad_is_not_also_said_to_be_missing():
    message = problem_with(answer(entry("a", "maybe"), entry("b")))

    assert "not answered" not in message


def test_every_problem_is_said_at_once_so_that_one_more_ask_can_mend_them_all():
    message = problem_with(answer(entry("a", "maybe"), entry("c")))

    assert message.startswith("the answer is not what was asked: ")
    assert "the verdict of 'a'" in message and "'c' is not a criterion" in message and "the criterion b is not answered" in message


def test_only_the_first_four_problems_are_listed_and_the_rest_are_counted():
    asked = ["a"]
    entries = [entry(f"x{n}") for n in range(6)]
    message = problem_with(answer(*entries), asked)

    assert message.count("is not a criterion that was asked") == 4
    assert message.endswith("; and 3 more")


def test_an_answer_that_is_not_json_at_all_says_so():
    assert "the answer has no JSON object" in problem_with("all of them are met")


# --- one judgment from several answers --------------------------------------------------------------------------------------


def said(**verdicts: CriterionVerdict) -> dict[str, Judgment]:
    return {name: Judgment(verdict, f"{verdict.value} for {name}") for name, verdict in verdicts.items()}


def test_one_answer_is_the_judgment():
    only = said(a=MET, b=NOT_MET)

    assert vote([only]) == only


def test_one_answer_is_copied_and_not_shared():
    only = said(a=MET)

    assert vote([only]) is not only


def test_answers_that_agree_are_the_judgment_and_say_nothing_of_a_vote():
    assert vote([said(a=MET), said(a=MET), said(a=MET)]) == said(a=MET)


def test_the_verdict_that_most_answers_gave_wins_and_the_evidence_says_how_many_did():
    voted = vote([said(a=NOT_MET), said(a=MET), said(a=MET)])

    assert voted["a"] == Judgment(MET, "met for a (2 of 3 answers said met)")


def test_the_evidence_is_the_first_of_the_answers_that_gave_the_winning_verdict():
    first, second, third = said(a=NOT_MET), said(a=MET), said(a=MET)
    second["a"] = Judgment(MET, "second")
    third["a"] = Judgment(MET, "third")

    assert vote([first, second, third])["a"].evidence == "second (2 of 3 answers said met)"


def test_a_winning_verdict_with_no_evidence_is_only_the_count():
    empty = {"a": Judgment(MET, "")}

    assert vote([empty, empty, said(a=NOT_MET)])["a"].evidence == "(2 of 3 answers said met)"


def test_cannot_tell_wins_when_most_answers_said_it():
    voted = vote([said(a=CANNOT_TELL), said(a=CANNOT_TELL), said(a=MET)])

    assert voted["a"].verdict is CANNOT_TELL


def test_two_answers_that_differ_are_a_tie_and_a_tie_is_cannot_tell_with_the_split_said():
    voted = vote([said(a=MET), said(a=NOT_MET)])

    assert voted["a"] == Judgment(CANNOT_TELL, "The answers differ: 1 met, 1 not met.")


def test_three_answers_that_all_differ_are_a_tie_too():
    voted = vote([said(a=MET), said(a=NOT_MET), said(a=CANNOT_TELL)])

    assert voted["a"] == Judgment(CANNOT_TELL, "The answers differ: 1 met, 1 not met, 1 cannot tell.")


def test_two_against_two_is_a_tie_and_a_smaller_third_is_part_of_the_split():
    voted = vote([said(a=MET), said(a=MET), said(a=NOT_MET), said(a=NOT_MET), said(a=CANNOT_TELL)])

    assert voted["a"] == Judgment(CANNOT_TELL, "The answers differ: 2 met, 2 not met, 1 cannot tell.")


def test_each_criterion_is_decided_on_its_own():
    voted = vote([said(a=MET, b=NOT_MET), said(a=MET, b=MET), said(a=NOT_MET, b=MET)])

    assert [voted["a"].verdict, voted["b"].verdict] == [MET, MET]
    assert voted["a"].evidence.endswith("(2 of 3 answers said met)")
