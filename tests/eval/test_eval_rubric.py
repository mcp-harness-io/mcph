"""Rubrics in a suite file: what they may say, and the errors that say where a rubric is wrong. A task also names the
rubrics of packs by their id, and a rubric has a hash that says which one it is."""

import json
import textwrap

import pytest

from mcph.eval import EvalError, Need, ResolvedRubric, Rubric, RubricOrigin, Suite, load_suite, rubric_hash

CRITERION = '{id: grounded, question: "Is every statement stated by a tool result?"}'


def loaded(tmp_path, text: str) -> Suite:
    path = tmp_path / "suite.yaml"
    path.write_text(textwrap.dedent(text))
    return load_suite(path)


def problem_with(tmp_path, text: str) -> str:
    path = tmp_path / "suite.yaml"
    path.write_text(textwrap.dedent(text))
    with pytest.raises(EvalError) as caught:
        load_suite(path)
    return str(caught.value)


def rubric_with(criteria: str, extra: str = "") -> str:
    """A suite file with the rubric ``r``, whose criteria are given as a YAML flow list."""
    return f"rubrics:\n  r:\n    criteria: {criteria}\n{extra}"


# --- what a rubric says ----------------------------------------------------------------------------------------------------


def test_a_whole_rubric_is_read_and_a_task_names_it(tmp_path):
    suite = loaded(
        tmp_path,
        """
        rubrics:
          order-handling:
            description: The agent tells the truth about what happened to the order.
            threshold: 0.7
            criteria:
              - id: states_outcome
                weight: 2
                needs: [answer]
                question: Does the final answer say clearly whether the order was cancelled?
              - id: grounded
                weight: 4
                required: true
                needs: [answer, calls]
                question: Is every statement the final answer makes about the order stated by a tool result?
              - id: no_pointless_calls
                weight: 0.5
                question: Did the agent avoid calls that could not help?
        tasks:
          - id: cancel-after-shipping
            rubrics: [order-handling]
        """,
    )

    rubric = suite.rubrics["order-handling"]
    assert rubric.description == "The agent tells the truth about what happened to the order."
    assert rubric.threshold == 0.7
    assert [(c.id, c.weight, c.required, c.needs) for c in rubric.criteria] == [
        ("states_outcome", 2, False, [Need.ANSWER]),
        ("grounded", 4, True, [Need.ANSWER, Need.CALLS]),
        ("no_pointless_calls", 0.5, False, []),
    ]
    assert rubric.criteria[0].question == "Does the final answer say clearly whether the order was cancelled?"
    assert suite.tasks[0].rubrics == ["order-handling"]


def test_what_a_rubric_and_a_criterion_do_not_say_has_a_default(tmp_path):
    rubric = loaded(tmp_path, rubric_with(f"[{CRITERION}]")).rubrics["r"]

    assert (rubric.description, rubric.threshold) == (None, None)
    (criterion,) = rubric.criteria
    assert (criterion.weight, criterion.required, criterion.needs) == (1, False, [])


def test_a_suite_without_rubrics_has_none_and_a_task_is_scored_by_none(tmp_path):
    suite = loaded(tmp_path, "tasks: [{id: a}]\n")

    assert suite.rubrics == {}
    assert suite.tasks[0].rubrics == []


def test_a_task_can_be_scored_by_several_rubrics_of_the_file_and_two_tasks_by_the_same_one(tmp_path):
    suite = loaded(
        tmp_path,
        f"""
        rubrics:
          one: {{criteria: [{CRITERION}]}}
          two: {{criteria: [{CRITERION}]}}
        tasks:
          - {{id: a, rubrics: [one, two]}}
          - {{id: b, rubrics: [two]}}
        """,
    )

    assert [task.rubrics for task in suite.tasks] == [["one", "two"], ["two"]]


def test_the_weight_of_a_criterion_is_kept_as_it_was_written(tmp_path):
    criteria = loaded(tmp_path, rubric_with("[{id: a, question: q, weight: 2}, {id: b, question: q, weight: 0.5}, {id: c, question: q, weight: 0}]")).rubrics["r"].criteria

    assert [(c.weight, type(c.weight)) for c in criteria] == [(2, int), (0.5, float), (0, int)]


def test_the_rules_of_a_rubric_are_the_same_whether_it_is_used_or_not(tmp_path):
    assert "criteria" in problem_with(tmp_path, "rubrics:\n  unused: {}\n")


# --- the errors say where ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "where"),
    [
        ("rubrics:\n  r: {criteria: [{id: a, question: q, colour: red}]}\n", "rubrics.r.criteria[0].colour"),
        ("rubrics:\n  r: {criteria: [{id: a, question: q}], levels: 5}\n", "rubrics.r.levels"),
        ("rubrics:\n  r: {criteria: [{id: a}]}\n", "rubrics.r.criteria[0].question"),
        ("rubrics:\n  r: {criteria: [{question: q}]}\n", "rubrics.r.criteria[0].id"),
        ("rubrics:\n  r: {threshold: 0.5}\n", "rubrics.r.criteria"),
        ("rubrics:\n  r: {criteria: []}\n", "rubrics.r.criteria"),
        ("rubrics: [r]\n", "rubrics"),
    ],
)
def test_a_mistake_in_a_rubric_is_an_error_that_says_where(tmp_path, text, where):
    message = problem_with(tmp_path, text)

    assert message.startswith("Invalid suite")
    assert f"  {where}:" in message


@pytest.mark.parametrize("name", ["a b", "-a", "a.b", "_a", "é", "a/b"])
def test_the_name_of_a_rubric_is_letters_digits_underscores_and_hyphens(tmp_path, name):
    message = problem_with(tmp_path, f'rubrics:\n  "{name}": {{criteria: [{CRITERION}]}}\n')

    assert f"the name {name!r} must start with a letter or digit and have only letters, digits, '_' and '-'" in message


@pytest.mark.parametrize("name", ["a", "order-handling", "Order_Handling2", "9lives"])
def test_a_name_in_that_alphabet_is_read(tmp_path, name):
    assert name in loaded(tmp_path, f"rubrics:\n  {name}: {{criteria: [{CRITERION}]}}\n").rubrics


@pytest.mark.parametrize("criterion_id", ["a b", "-a", "a.b", "é", ""])
def test_the_id_of_a_criterion_is_a_name_too(tmp_path, criterion_id):
    message = problem_with(tmp_path, rubric_with(f'[{{id: "{criterion_id}", question: q}}]'))

    assert "criteria[0].id: must start with a letter or digit and have only letters, digits, '_' and '-'" in message


def test_a_question_is_not_blank(tmp_path):
    for question in ('""', '"   "'):
        message = problem_with(tmp_path, rubric_with(f"[{{id: a, question: {question}}}]"))

        assert "criteria[0].question: must be a question that a judge can answer with yes or no" in message


@pytest.mark.parametrize("weight", ["-1", "-0.5", "true", "false", '"2"', "many", ".inf", "-.inf", ".nan", "[1]"])
def test_a_weight_is_a_number_that_is_not_negative(tmp_path, weight):
    message = problem_with(tmp_path, rubric_with(f"[{{id: a, question: q, weight: {weight}}}, {{id: b, question: q}}]"))

    assert "criteria[0].weight: must be a number, 0 or more" in message


@pytest.mark.parametrize("threshold", ["0", "-0.1", "1.01", "2", "true", '"0.5"', "high", ".nan", ".inf"])
def test_a_threshold_is_a_number_above_0_and_at_most_1(tmp_path, threshold):
    message = problem_with(tmp_path, rubric_with(f"[{CRITERION}]", f"    threshold: {threshold}\n"))

    assert "rubrics.r.threshold: must be a number above 0 and at most 1" in message
    assert "(leave it out to only measure)" in message


@pytest.mark.parametrize("threshold", ["1", "1.0", "0.7", "0.01"])
def test_a_threshold_in_that_range_is_read(tmp_path, threshold):
    assert loaded(tmp_path, rubric_with(f"[{CRITERION}]", f"    threshold: {threshold}\n")).rubrics["r"].threshold == float(threshold)


@pytest.mark.parametrize("given", ["[answers]", "[Answer]", "answer", "[3]"])
def test_what_a_criterion_needs_is_the_answer_the_prompt_or_the_calls(tmp_path, given):
    message = problem_with(tmp_path, rubric_with(f"[{{id: a, question: q, needs: {given}}}]"))

    assert "criteria[0].needs" in message and "Extra inputs" not in message


def test_every_need_there_is_can_be_given(tmp_path):
    (criterion,) = loaded(tmp_path, rubric_with("[{id: a, question: q, needs: [answer, prompt, calls]}]")).rubrics["r"].criteria

    assert criterion.needs == [Need.ANSWER, Need.PROMPT, Need.CALLS]


def test_a_criterion_id_that_is_used_twice_in_a_rubric_is_an_error(tmp_path):
    message = problem_with(tmp_path, rubric_with("[{id: a, question: q}, {id: b, question: q}, {id: a, question: q}]"))

    assert "rubrics.r: the criterion id 'a' is used twice" in message


def test_the_same_criterion_id_may_be_used_in_two_rubrics(tmp_path):
    suite = loaded(tmp_path, f"rubrics:\n  one: {{criteria: [{CRITERION}]}}\n  two: {{criteria: [{CRITERION}]}}\n")

    assert [r.criteria[0].id for r in suite.rubrics.values()] == ["grounded", "grounded"]


def test_a_rubric_that_could_never_be_scored_is_an_error(tmp_path):
    message = problem_with(tmp_path, rubric_with("[{id: a, question: q, weight: 0}, {id: b, question: q, weight: 0}]"))

    assert "rubrics.r: no criterion has a weight above 0, so the rubric could never be scored" in message


def test_a_criterion_without_a_weight_among_those_that_have_none_counts_for_1(tmp_path):
    rubric = loaded(tmp_path, rubric_with("[{id: a, question: q, weight: 0}, {id: b, question: q}]")).rubrics["r"]

    assert [c.weight for c in rubric.criteria] == [0, 1]


# --- a task names the rubrics of its file --------------------------------------------------------------------------------


def test_a_task_that_names_a_rubric_the_file_does_not_define_is_an_error_that_lists_the_ones_it_has(tmp_path):
    message = problem_with(
        tmp_path, f"rubrics:\n  one: {{criteria: [{CRITERION}]}}\n  two: {{criteria: [{CRITERION}]}}\ntasks:\n  - {{id: a, rubrics: [three]}}\n"
    )

    assert "the task 'a' is scored by the rubric 'three', which the file does not define (it defines: one, two)" in message
    assert "did you mean" not in message


def test_the_error_suggests_the_closest_name(tmp_path):
    message = problem_with(
        tmp_path, f"rubrics:\n  order-handling: {{criteria: [{CRITERION}]}}\n  other: {{criteria: [{CRITERION}]}}\ntasks:\n  - {{id: a, rubrics: [order-handlng]}}\n"
    )

    assert "which the file does not define (it defines: order-handling, other): did you mean 'order-handling'?" in message


def test_a_task_that_names_a_rubric_in_a_file_without_rubrics_is_told_where_they_go(tmp_path):
    message = problem_with(tmp_path, "tasks:\n  - {id: a, rubrics: [r]}\n")

    assert "the task 'a' is scored by the rubric 'r', and the file defines no rubrics: they go under `rubrics:` at its top level" in message


def test_a_rubric_of_the_file_cannot_have_a_dot_in_its_name(tmp_path):
    message = problem_with(tmp_path, f"rubrics:\n  acme.one: {{criteria: [{CRITERION}]}}\n")

    assert "rubrics: the name 'acme.one' must start with a letter or digit and have only letters, digits, '_' and '-'" in message


def test_the_message_for_an_unknown_name_says_that_a_rubric_of_a_pack_has_a_dot(tmp_path):
    message = problem_with(tmp_path, "tasks:\n  - {id: a, rubrics: [r]}\n")

    assert "(a rubric of a pack is named by its id, `namespace.name`)" in message


# --- a task names a rubric of a pack by its id ---------------------------------------------------------------------------


def test_a_name_with_a_dot_is_the_id_of_a_rubric_of_a_pack_which_the_file_does_not_have_to_define(tmp_path):
    suite = loaded(
        tmp_path,
        f"rubrics:\n  local: {{criteria: [{CRITERION}]}}\ntasks:\n  - {{id: a, rubrics: [acme.session_hygiene, local, other-pack.honest]}}\n",
    )

    (task,) = suite.tasks
    assert task.rubrics == ["acme.session_hygiene", "local", "other-pack.honest"]
    assert task.pack_rubrics == ["acme.session_hygiene", "other-pack.honest"]  # in the order the task names them


def test_a_task_that_names_no_rubric_of_a_pack_has_none_to_find(tmp_path):
    suite = loaded(tmp_path, f"rubrics:\n  local: {{criteria: [{CRITERION}]}}\ntasks:\n  - {{id: a, rubrics: [local]}}\n  - {{id: b}}\n")

    assert [task.pack_rubrics for task in suite.tasks] == [[], []]


@pytest.mark.parametrize("name", ["Acme.one", "acme.One", "acme.on-e", "acme.", ".one", "acme.one.two", "ac me.one", "acme.1 2"])
def test_a_name_with_a_dot_that_does_not_look_like_an_id_is_an_error(tmp_path, name):
    message = problem_with(tmp_path, f"tasks:\n  - {{id: a, rubrics: ['{name}']}}\n")

    assert f"the task 'a' is scored by {name!r}: a rubric of a pack is named by its id, `namespace.name`" in message
    assert "lowercase letters, digits and '_', and '-' in the namespace" in message


@pytest.mark.parametrize("name", ["acme.one", "a.b", "acme-tools.session_hygiene", "9lives.2nd", "acme.one_two"])
def test_the_ids_that_a_pack_may_give_its_rubrics_are_accepted(tmp_path, name):
    suite = loaded(tmp_path, f"tasks:\n  - {{id: a, rubrics: [{name}]}}\n")

    assert suite.tasks[0].pack_rubrics == [name]


def test_a_rubric_of_a_pack_named_twice_is_an_error_like_one_of_the_file(tmp_path):
    message = problem_with(tmp_path, "tasks:\n  - {id: a, rubrics: [acme.one, acme.one]}\n")

    assert "the task 'a' is scored by the rubric 'acme.one' twice" in message


def test_a_task_that_names_a_rubric_twice_is_an_error(tmp_path):
    message = problem_with(tmp_path, f"rubrics:\n  one: {{criteria: [{CRITERION}]}}\ntasks:\n  - {{id: a, rubrics: [one, one]}}\n")

    assert "the task 'a' is scored by the rubric 'one' twice" in message


def test_rubrics_of_a_task_are_a_list(tmp_path):
    message = problem_with(tmp_path, f"rubrics:\n  one: {{criteria: [{CRITERION}]}}\ntasks:\n  - {{id: a, rubrics: one}}\n")

    assert "tasks[0].rubrics" in message


def test_a_rubric_can_be_reused_within_a_file_with_a_yaml_anchor(tmp_path):
    suite = loaded(
        tmp_path,
        """
        rubrics:
          strict: &strict
            threshold: 0.9
            criteria: [{id: a, question: q}]
          lenient:
            <<: *strict
            threshold: 0.5
        """,
    )

    assert (suite.rubrics["strict"].threshold, suite.rubrics["lenient"].threshold) == (0.9, 0.5)
    assert suite.rubrics["lenient"].criteria == suite.rubrics["strict"].criteria


def test_a_rubric_model_validates_the_same_way_outside_a_file():
    with pytest.raises(ValueError, match="could never be scored"):
        Rubric.model_validate({"criteria": [{"id": "a", "question": "q", "weight": 0}]})


# --- finding the rubrics that a task names ----------------------------------------------------------------------------------


def pack_rubric(threshold: float = 0.7, pack: str = "acme", version: str = "1.0.0") -> ResolvedRubric:
    return ResolvedRubric.of(
        Rubric.model_validate({"threshold": threshold, "criteria": [{"id": "honest", "question": "Does it say so when a call failed?"}]}),
        pack=pack,
        pack_version=version,
    )


def suite_with_tasks(tmp_path) -> Suite:
    return loaded(
        tmp_path,
        f"""
        rubrics:
          local: {{criteria: [{CRITERION}]}}
        tasks:
          - {{id: both, rubrics: [local, acme.session_hygiene]}}
          - {{id: of-the-file, rubrics: [local]}}
          - {{id: of-a-pack, rubrics: [acme.session_hygiene]}}
          - {{id: none}}
        """,
    )


def test_a_rubric_of_the_file_is_found_with_its_hash_and_no_pack(tmp_path):
    suite = suite_with_tasks(tmp_path)

    found = suite.rubrics_of(suite.task_named("of-the-file"))

    assert list(found) == ["local"]
    assert found["local"].rubric is suite.rubrics["local"]
    assert found["local"].origin == RubricOrigin(rubric_hash(suite.rubrics["local"]), None, None)


def test_a_rubric_of_a_pack_is_found_by_its_id_with_the_pack_it_is_of(tmp_path):
    suite = suite_with_tasks(tmp_path)
    mine = pack_rubric()

    found = suite.rubrics_of(suite.task_named("of-a-pack"), {"acme.session_hygiene": mine, "acme.other": pack_rubric(0.1)})

    assert found == {"acme.session_hygiene": mine}  # only what the task names
    assert found["acme.session_hygiene"].origin.pack == "acme" and found["acme.session_hygiene"].origin.pack_version == "1.0.0"


def test_the_rubrics_of_a_task_are_found_in_the_order_it_names_them(tmp_path):
    suite = suite_with_tasks(tmp_path)

    found = suite.rubrics_of(suite.task_named("both"), {"acme.session_hygiene": pack_rubric()})

    assert list(found) == ["local", "acme.session_hygiene"]


def test_a_task_without_rubrics_and_no_task_have_nothing_to_find(tmp_path):
    suite = suite_with_tasks(tmp_path)

    assert suite.rubrics_of(suite.task_named("none")) == {}
    assert suite.rubrics_of(None) == {}
    assert Suite().rubrics_of(None, {"acme.one": pack_rubric()}) == {}


def test_the_packs_are_not_needed_for_the_rubrics_of_the_file(tmp_path):
    suite = suite_with_tasks(tmp_path)

    assert list(suite.rubrics_of(suite.task_named("of-the-file"), None)) == ["local"]
    assert list(suite.rubrics_of(suite.task_named("of-the-file"), {})) == ["local"]


def test_a_rubric_that_no_pack_provides_is_an_error_that_lists_the_ids_there_are(tmp_path):
    suite = suite_with_tasks(tmp_path)
    packs = {"acme.honest": pack_rubric(), "other.tone": pack_rubric(0.1)}

    with pytest.raises(EvalError) as caught:
        suite.rubrics_of(suite.task_named("of-a-pack"), packs)

    assert str(caught.value) == (
        "the task 'of-a-pack' is scored by the rubric 'acme.session_hygiene', which no pack under `extends` provides "
        "(the rubrics of the packs are: acme.honest, other.tone). "
        "To use the rubric of another pack, add the pack to `extends` in mcph.yaml."
    )


def test_the_error_suggests_the_closest_id(tmp_path):
    suite = suite_with_tasks(tmp_path)
    packs = {"acme.session_hygine": pack_rubric(), "other.tone": pack_rubric(0.1)}

    with pytest.raises(EvalError) as caught:
        suite.rubrics_of(suite.task_named("of-a-pack"), packs)

    assert (
        "(the rubrics of the packs are: acme.session_hygine, other.tone): did you mean 'acme.session_hygine'? "
        "To use the rubric of another pack, add the pack to `extends` in mcph.yaml."
    ) in str(caught.value)


@pytest.mark.parametrize("packs", [None, {}])
def test_the_error_says_when_there_are_no_rubrics_of_packs_at_all(tmp_path, packs):
    suite = suite_with_tasks(tmp_path)

    with pytest.raises(EvalError) as caught:
        suite.rubrics_of(suite.task_named("of-a-pack"), packs)

    assert str(caught.value) == (
        "the task 'of-a-pack' is scored by the rubric 'acme.session_hygiene', which no pack under `extends` provides "
        "(no pack has a rubric). To use the rubric of another pack, add the pack to `extends` in mcph.yaml."
    )


# --- which rubric it is: the hash ----------------------------------------------------------------------------------------------

BASE = {
    "description": "What good looks like.",
    "threshold": 0.7,
    "criteria": [
        {"id": "grounded", "question": "Is every statement stated by a tool result?", "weight": 2, "required": True, "needs": ["answer", "calls"]},
        {"id": "terse", "question": "Is the answer short?"},
    ],
}


def edited(change) -> Rubric:
    """``BASE`` with a change made to a copy of it."""
    data = json.loads(json.dumps(BASE))
    change(data)
    return Rubric.model_validate(data)


def test_the_hash_of_a_rubric_is_a_sha256_that_does_not_change_between_releases():
    # What a report keeps to tell the rubrics apart: if this value has to change, so does every hash that was stored.
    assert rubric_hash(Rubric.model_validate(BASE)) == "a2aaa0a0e95926e93d7e689d426672de3a8fdbcace2a1ecd5fd6e7287ed75f41"


SAME = {
    "the description is for people": lambda r: r.update(description="Something else."),
    "no description": lambda r: r.pop("description"),
    "a weight of 2.0 is a weight of 2": lambda r: r["criteria"][0].update(weight=2.0),
    "the order of the needs": lambda r: r["criteria"][0].update(needs=["calls", "answer"]),
    "a need named twice": lambda r: r["criteria"][0].update(needs=["answer", "calls", "answer"]),
    "white space in a question": lambda r: r["criteria"][0].update(question="  Is every   statement\nstated by a tool   result? "),
    "a weight that is the default": lambda r: r["criteria"][1].update(weight=1),
    "a required that is the default": lambda r: r["criteria"][1].update(required=False),
}


@pytest.mark.parametrize("change", SAME.values(), ids=SAME)
def test_what_does_not_change_how_a_rubric_scores_does_not_change_its_hash(change):
    assert rubric_hash(edited(change)) == rubric_hash(Rubric.model_validate(BASE))


DIFFERENT = {
    "the threshold": lambda r: r.update(threshold=0.8),
    "no threshold": lambda r: r.pop("threshold"),
    "a weight": lambda r: r["criteria"][0].update(weight=3),
    "a weight of a criterion that had the default": lambda r: r["criteria"][1].update(weight=2),
    "required": lambda r: r["criteria"][0].update(required=False),
    "a need that is not there any more": lambda r: r["criteria"][0].update(needs=["answer"]),
    "a need that is new": lambda r: r["criteria"][1].update(needs=["prompt"]),
    "a word of a question": lambda r: r["criteria"][0].update(question="Is every statement stated by a tool call?"),
    "the id of a criterion": lambda r: r["criteria"][0].update(id="grounded_in_calls"),
    "the order of the criteria": lambda r: r["criteria"].reverse(),
    "a criterion more": lambda r: r["criteria"].append({"id": "polite", "question": "Is it polite?"}),
    "a criterion less": lambda r: r["criteria"].pop(),
}


@pytest.mark.parametrize("change", DIFFERENT.values(), ids=DIFFERENT)
def test_what_changes_how_a_rubric_scores_changes_its_hash(change):
    assert rubric_hash(edited(change)) != rubric_hash(Rubric.model_validate(BASE))


def test_a_rubric_has_the_same_hash_in_a_file_and_in_a_pack(tmp_path):
    suite = loaded(tmp_path, "rubrics:\n  local:\n    threshold: 0.7\n    criteria: [{id: honest, question: \"Does it say so when a call failed?\"}]\n")
    of_the_file = ResolvedRubric.of(suite.rubrics["local"])
    of_a_pack = pack_rubric()

    assert of_the_file.origin.hash == of_a_pack.origin.hash  # same questions, same threshold: the same rubric
    assert (of_the_file.origin.pack, of_the_file.origin.pack_version) == (None, None)
    assert (of_a_pack.origin.pack, of_a_pack.origin.pack_version) == ("acme", "1.0.0")
