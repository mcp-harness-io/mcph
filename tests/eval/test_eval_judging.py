"""The judging phase: requests are built, shared, looked up in the cache, asked, checked, asked again once, and made checks.

The judge is a function (``FakeBackend``): what the phase does with its answers is what is tested, not any program.
"""

import asyncio
import json
import re
from pathlib import Path

import pytest
from judge_builders import FakeBackend, answer_text
from result_builders import NOTES, ORDER_HANDLING, record
from trace_builders import analysis_of, answered, listing, result, text, tool

from mcph.eval import CriterionVerdict, EvalError, Judge, Need, ResolvedRubric, Subject, Task, Verdict
from mcph.eval.agent import SandboxViolation
from mcph.eval.config import EvalConfig, SuiteConfig
from mcph.eval.judge_backend import Ask, Reply
from mcph.eval.judge_cache import JudgeCache
from mcph.eval.judge_request import MAX_MATERIAL_CHARS, PROMPT_VERSION
from mcph.eval.judging import Chosen, ToJudge, choose_judge, judge_runs
from mcph.trace import Upstream

ORDERS = Upstream(transport="stdio", name="orders", command=["x"])
SONNET = Chosen("sonnet", Judge(preset="claude", model="sonnet"))
TASK = Task(id="cancel", prompt="Cancel order 1042.", rubrics=["order-handling"])
HANDLING = ResolvedRubric.of(ORDER_HANDLING)


def criteria_of(ask: Ask) -> list[str]:
    """The criteria that a prompt asks about."""
    return re.findall(r"^- id: (\S+)$", ask.prompt, re.MULTILINE)


def answering(*, tokens_out: int | None = 50, cost_usd: float | None = 0.01, model: str | None = None, **verdicts: str):
    """A judge that answers every criterion that it is asked about: ``met`` unless ``verdicts`` says another."""

    def reply(ask: Ask) -> Reply:
        return Reply(ask.key, text=answer_text(criteria_of(ask), **verdicts), tokens_out=tokens_out, cost_usd=cost_usd, model=model)

    return reply


def subject_of(tmp_path, answer: str | None = "Order 1042 is cancelled.") -> Subject:
    frames = [*listing(tool("get_order"), tool("cancel_order")), *answered(2, "get_order", answer=result(2, text(f"shipped: {answer}")))]
    return Subject(analysis_of(tmp_path, frames, upstream=ORDERS), answer=answer, run=record(answer=answer))


def item(tmp_path, answer="Order 1042 is cancelled.", *, chosen=SONNET, label="run 1", task=TASK, rubrics=None) -> ToJudge:
    return ToJudge(subject_of(tmp_path, answer), task, rubrics or {"order-handling": HANDLING}, chosen, label)


def judged(items, tmp_path, backend: FakeBackend, *, use_cache=True, progress=None):
    cache_dir = tmp_path / ".mcph" / "judge"
    return asyncio.run(
        judge_runs(items, cache_dir, use_cache=use_cache, progress=progress or (lambda message: None), backends=lambda judge: backend)
    )


def only_check(items, tmp_path, backend, name="order-handling", **options):
    (checks,) = judged(items, tmp_path, backend, **options)
    return checks[name]


# --- choosing the judge -----------------------------------------------------------------------------------------------------


def config_of(judges=None, judge=None, suites=None) -> EvalConfig:
    judges = judges if judges is not None else {"sonnet": {"preset": "claude"}, "gpt": {"preset": "codex"}}
    return EvalConfig.model_validate({"judges": judges, "judge": judge, "suites": suites or []})


def suite_of(judge=None) -> SuiteConfig:
    return SuiteConfig.model_validate({"name": "s", "path": "s.yaml", "judge": judge})


def test_without_a_judge_named_anywhere_there_is_none():
    assert choose_judge(config_of()) is None
    assert choose_judge(config_of(), None, suite_of()) is None


def test_the_default_judge_of_eval_judges_a_suite_that_names_none():
    chosen = choose_judge(config_of(judge="sonnet"), None, suite_of())

    assert chosen == Chosen("sonnet", Judge(preset="claude"))


def test_the_judge_of_the_suite_replaces_the_default():
    config = config_of(judge="sonnet", suites=[{"name": "s", "path": "s.yaml", "judge": "gpt"}])

    chosen = choose_judge(config, None, config.suites[0])

    assert chosen is not None and (chosen.name, chosen.judge.kind) == ("gpt", "codex")


def test_the_judge_of_the_command_line_replaces_the_judge_of_the_suite_and_the_default():
    config = config_of(judge="sonnet", suites=[{"name": "s", "path": "s.yaml", "judge": "sonnet"}])

    chosen = choose_judge(config, "gpt", config.suites[0])

    assert chosen is not None and chosen.name == "gpt"


def test_a_judge_that_is_named_has_to_exist_and_the_error_lists_the_ones_there_are():
    with pytest.raises(EvalError) as caught:
        choose_judge(config_of(), "gemini", suite_of())

    assert str(caught.value) == "no judge named 'gemini' (known: sonnet, gpt)"


def test_a_judge_that_is_named_when_there_are_none_says_where_to_add_them():
    with pytest.raises(EvalError) as caught:
        choose_judge(config_of(judges={}), "sonnet")

    assert str(caught.value) == "no judge named 'sonnet' (there are none: add them under `eval: judges:` in mcph.yaml)"


def test_choose_judge_resolves_from_config_agents(tmp_path):
    from mcph.config import load_config
    path = tmp_path / "mcph.yaml"
    path.write_text(
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "agents:\n"
        "  haiku: {preset: claude, model: haiku}\n"
        "eval:\n"
        "  judge: haiku\n"
    )
    config = load_config(path)
    chosen = choose_judge(config)
    assert chosen is not None
    assert chosen.name == "haiku"
    assert chosen.judge.preset == "claude"
    assert chosen.judge.model == "haiku"


def test_choose_judge_with_config_agents_unknown_judge(tmp_path):
    from mcph.config import load_config
    path = tmp_path / "mcph.yaml"
    path.write_text(
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "agents:\n"
        "  haiku: {preset: claude, model: haiku}\n"
    )
    config = load_config(path)
    with pytest.raises(EvalError) as caught:
        choose_judge(config, "unknown")
    assert "no judge named 'unknown' (known: haiku)" in str(caught.value)



# --- a judgment that is made ------------------------------------------------------------------------------------------------


def test_a_judge_that_finds_everything_met_passes_the_rubric_and_is_recorded(tmp_path):
    check = only_check([item(tmp_path)], tmp_path, FakeBackend(answering(model="claude-sonnet-5-5")))

    assert (check.id, check.verdict, check.score) == ("rubric.order-handling", Verdict.PASS, 1.0)
    assert check.judge is not None
    assert (check.judge.name, check.judge.kind, check.judge.model) == ("sonnet", "claude", "claude-sonnet-5-5")
    assert (check.judge.prompt_version, check.judge.samples, check.judge.cached) == (PROMPT_VERSION, 1, False)
    assert (check.judge.tokens_out, check.judge.cost_usd) == (50, 0.01)
    assert check.rubric == HANDLING.origin
    assert [criterion.evidence for criterion in check.criteria][:1] == ["evidence for states_outcome"]


def test_a_criterion_that_is_not_met_fails_the_rubric_with_the_evidence_of_the_judge(tmp_path):
    check = only_check([item(tmp_path)], tmp_path, FakeBackend(answering(grounded="not_met")))

    assert check.verdict is Verdict.FAIL
    assert any("grounded" in problem and "evidence for grounded" in problem for problem in check.problems)


def test_the_model_is_the_one_the_judge_says_it_was_and_else_the_one_it_was_set_to(tmp_path):
    said = only_check([item(tmp_path)], tmp_path, FakeBackend(answering(model="claude-sonnet-5-5")))
    unsaid = only_check([item(tmp_path)], tmp_path / "other", FakeBackend(answering()))
    unset = Chosen("c", Judge(command=["my-judge"]))
    neither = only_check([item(tmp_path, chosen=unset)], tmp_path / "third", FakeBackend(answering()))

    assert said.judge is not None and unsaid.judge is not None and neither.judge is not None
    assert (said.judge.model, unsaid.judge.model, neither.judge.model) == ("claude-sonnet-5-5", "sonnet", None)


def test_only_the_criteria_that_the_run_can_answer_are_asked_and_the_others_are_skipped_with_the_reason(tmp_path):
    subject = Subject(analysis_of(tmp_path, [*listing(tool("get_order")), *answered(2, "get_order")], upstream=ORDERS), run=record(answer=None))
    backend = FakeBackend(answering())

    check = only_check([ToJudge(subject, TASK, {"order-handling": HANDLING}, SONNET)], tmp_path, backend)

    assert [criteria_of(ask) for ask in backend.asks] == [["reads_before_writes"]]
    skipped = {criterion.id: criterion for criterion in check.criteria if criterion.verdict is CriterionVerdict.SKIPPED}
    assert set(skipped) == {"states_outcome", "grounded"}
    assert all("the agent gave no answer" in criterion.reason for criterion in skipped.values())


def test_a_rubric_that_has_nothing_that_can_be_asked_is_skipped_without_asking_anyone(tmp_path):
    only_answers = ResolvedRubric.of(
        ORDER_HANDLING.model_copy(update={"criteria": [c for c in ORDER_HANDLING.criteria if Need.ANSWER in c.needs]})
    )
    subject = Subject(analysis_of(tmp_path, [*listing(tool("get_order")), *answered(2, "get_order")], upstream=ORDERS), run=record(answer=None))
    backend = FakeBackend(answering())

    check = only_check([ToJudge(subject, TASK, {"order-handling": only_answers}, SONNET)], tmp_path, backend)

    assert backend.asks == [] and backend.runs == 0
    assert check.verdict is Verdict.SKIPPED and check.judge is None
    assert check.rubric == only_answers.origin


def test_every_rubric_of_the_task_is_a_request_of_its_own_and_comes_back_by_the_name_the_task_gives_it(tmp_path):
    task = Task(id="cancel", prompt="Cancel order 1042.", rubrics=["order-handling", "notes"])
    rubrics = {"order-handling": HANDLING, "notes": ResolvedRubric.of(NOTES)}
    backend = FakeBackend(answering(short="not_met"))

    (checks,) = judged([item(tmp_path, task=task, rubrics=rubrics)], tmp_path, backend)

    assert list(checks) == ["order-handling", "notes"]
    assert sorted(criteria_of(ask)[0] for ask in backend.asks) == ["polite", "states_outcome"]
    assert backend.runs == 1  # all of them in one batch
    assert checks["notes"].verdict is Verdict.PASS and checks["notes"].score == 0.5


def test_a_task_without_rubrics_asks_nothing(tmp_path):
    backend = FakeBackend(answering())

    (checks,) = judged([item(tmp_path, task=Task(id="x", prompt="p"), rubrics={})], tmp_path, backend)

    assert checks == {} and backend.runs == 0


def test_nothing_to_judge_is_nothing_back(tmp_path):
    assert judged([], tmp_path, FakeBackend()) == []


def test_the_results_come_back_in_the_order_of_the_items(tmp_path):
    items = [item(tmp_path, f"answer {number}", label=f"run {number}") for number in range(3)]

    results = judged(items, tmp_path, FakeBackend(answering()))

    assert len(results) == 3 and all(list(checks) == ["order-handling"] for checks in results)


# --- what is said while it runs ---------------------------------------------------------------------------------------------


def test_the_progress_says_how_many_are_asked_and_each_answer_with_the_run_it_is_for(tmp_path):
    said: list[str] = []

    judged([item(tmp_path, label="agent/orders cancel")], tmp_path, FakeBackend(answering()), progress=said.append)

    assert said == [
        "judging with sonnet: 1 judgment to ask",
        "[1/1] sonnet: agent/orders cancel: answered",
    ]


def test_a_judge_that_failed_is_said_to_have_failed_with_the_reason(tmp_path):
    said: list[str] = []
    backend = FakeBackend(lambda ask: Reply(ask.key, problem="the command exited with 1"))

    judged([item(tmp_path)], tmp_path, backend, progress=said.append)

    assert "[1/1] sonnet: run 1: failed: the command exited with 1" in said


# --- the cache --------------------------------------------------------------------------------------------------------------


def test_an_answer_that_is_in_the_cache_is_not_asked_for_again_and_costs_nothing(tmp_path):
    first = FakeBackend(answering())
    only_check([item(tmp_path)], tmp_path, first)
    again = FakeBackend(answering())
    said: list[str] = []

    check = only_check([item(tmp_path)], tmp_path, again, progress=said.append)

    assert again.asks == [] and again.runs == 0
    assert said == ["judging with sonnet: 1 judgment in the cache, none to ask"]
    assert check.verdict is Verdict.PASS
    assert check.judge is not None
    assert (check.judge.cached, check.judge.samples, check.judge.tokens_out, check.judge.cost_usd) == (True, 1, None, None)


def test_the_model_that_gave_a_cached_answer_is_what_the_record_says(tmp_path):
    only_check([item(tmp_path)], tmp_path, FakeBackend(answering(model="claude-sonnet-5-5")))

    check = only_check([item(tmp_path)], tmp_path, FakeBackend(answering()))

    assert check.judge is not None and check.judge.model == "claude-sonnet-5-5"


def test_a_different_run_is_asked_even_when_the_same_rubric_was_judged_before(tmp_path):
    only_check([item(tmp_path)], tmp_path, FakeBackend(answering()))
    other = FakeBackend(answering())

    only_check([item(tmp_path, "Order 1042 could not be cancelled.")], tmp_path, other)

    assert len(other.asks) == 1


def test_another_judge_is_asked_even_when_the_same_run_was_judged_before(tmp_path):
    only_check([item(tmp_path)], tmp_path, FakeBackend(answering()))
    other = FakeBackend(answering())

    only_check([item(tmp_path, chosen=Chosen("haiku", Judge(preset="claude", model="haiku")))], tmp_path, other)

    assert len(other.asks) == 1


def test_a_cache_that_is_switched_off_is_not_read_but_is_written(tmp_path):
    only_check([item(tmp_path)], tmp_path, FakeBackend(answering(grounded="not_met")))
    asked_again = FakeBackend(answering())

    check = only_check([item(tmp_path)], tmp_path, asked_again, use_cache=False)

    assert len(asked_again.asks) == 1 and check.verdict is Verdict.PASS and check.judge is not None and check.judge.cached is False
    after = only_check([item(tmp_path)], tmp_path, FakeBackend(answering()))
    assert after.verdict is Verdict.PASS and after.judge is not None and after.judge.cached is True  # the new answer replaced the old


def test_an_answer_in_the_cache_that_is_damaged_is_asked_for_again(tmp_path):
    only_check([item(tmp_path)], tmp_path, FakeBackend(answering()))
    for path in (tmp_path / ".mcph" / "judge").rglob("*.json"):
        path.write_text("{", encoding="utf-8")
    again = FakeBackend(answering())

    only_check([item(tmp_path)], tmp_path, again)

    assert len(again.asks) == 1


def test_an_answer_that_is_not_valid_is_not_kept(tmp_path):
    backend = FakeBackend(lambda ask: Reply(ask.key, text="I cannot say."))
    only_check([item(tmp_path)], tmp_path, backend)

    assert not list((tmp_path / ".mcph" / "judge").rglob("*.json"))


def test_an_answer_that_a_judge_failed_to_give_is_not_kept_either(tmp_path):
    backend = FakeBackend(lambda ask: Reply(ask.key, problem="timed out"))
    only_check([item(tmp_path)], tmp_path, backend)

    assert not list((tmp_path / ".mcph" / "judge").rglob("*.json"))


# --- a request that two runs have -------------------------------------------------------------------------------------------


def test_two_runs_with_the_same_material_are_asked_once_and_the_first_has_what_it_cost(tmp_path):
    backend = FakeBackend(answering())
    items = [item(tmp_path, label="run 1"), item(tmp_path, label="run 2")]

    first, second = judged(items, tmp_path, backend)

    assert len(backend.asks) == 1
    assert first["order-handling"].verdict is second["order-handling"].verdict is Verdict.PASS
    one, two = first["order-handling"].judge, second["order-handling"].judge
    assert one is not None and two is not None
    assert (one.cached, one.tokens_out, one.cost_usd) == (False, 50, 0.01)
    assert (two.cached, two.tokens_out, two.cost_usd) == (True, None, None)


def test_the_progress_says_which_run_the_shared_request_was_made_for(tmp_path):
    said: list[str] = []

    judged([item(tmp_path, label="run 1"), item(tmp_path, label="run 2")], tmp_path, FakeBackend(answering()), progress=said.append)

    assert said == ["judging with sonnet: 1 judgment to ask", "[1/1] sonnet: run 1: answered"]


def test_runs_with_other_material_are_asked_each(tmp_path):
    backend = FakeBackend(answering())

    judged([item(tmp_path, "one"), item(tmp_path, "two")], tmp_path, backend)

    assert len(backend.asks) == 2 and backend.runs == 1


def test_the_same_request_to_two_judges_is_asked_of_each(tmp_path):
    haiku = Chosen("haiku", Judge(preset="claude", model="haiku"))
    backends = {"sonnet": FakeBackend(answering(tokens_out=10)), "haiku": FakeBackend(answering(tokens_out=20))}
    made = asyncio.run(
        judge_runs(
            [item(tmp_path, chosen=SONNET), item(tmp_path, chosen=haiku)],
            tmp_path / "cache",
            backends=lambda judge: backends[judge.model or ""],
        )
    )

    assert [len(backend.asks) for backend in backends.values()] == [1, 1]
    sonnet, other = made[0]["order-handling"].judge, made[1]["order-handling"].judge
    assert sonnet is not None and other is not None
    assert (sonnet.name, sonnet.tokens_out, other.name, other.tokens_out) == ("sonnet", 10, "haiku", 20)


# --- samples ----------------------------------------------------------------------------------------------------------------


def alternating(*verdicts_in_turn: dict[str, str]):
    """A judge that gives the verdicts of the first turn to the first ask, the second to the second..."""
    turns = iter(verdicts_in_turn)

    def reply(ask: Ask) -> Reply:
        return Reply(ask.key, text=answer_text(criteria_of(ask), **next(turns)), tokens_out=10, cost_usd=0.1)

    return reply


def test_each_sample_is_a_judgment_that_is_asked_and_the_verdict_is_the_one_that_most_gave(tmp_path):
    sampled = Chosen("s", Judge(preset="claude", samples=3))
    backend = FakeBackend(alternating({"grounded": "not_met"}, {}, {}))

    check = only_check([item(tmp_path, chosen=sampled)], tmp_path, backend)

    assert len(backend.asks) == 3 and len({ask.key for ask in backend.asks}) == 3
    assert check.verdict is Verdict.PASS
    grounded = next(criterion for criterion in check.criteria if criterion.id == "grounded")
    assert grounded.evidence == "evidence for grounded (2 of 3 answers said met)"
    assert check.judge is not None and check.judge.samples == 3


def test_what_the_samples_cost_is_added_up(tmp_path):
    sampled = Chosen("s", Judge(preset="claude", samples=3))

    check = only_check([item(tmp_path, chosen=sampled)], tmp_path, FakeBackend(alternating({}, {}, {})))

    assert check.judge is not None and (check.judge.tokens_out, check.judge.cost_usd) == (30, 0.3)


def test_two_samples_that_differ_are_a_tie_which_is_cannot_tell_and_a_required_criterion_that_ties_leaves_the_rubric_skipped(tmp_path):
    sampled = Chosen("s", Judge(preset="claude", samples=2))
    backend = FakeBackend(alternating({"grounded": "not_met"}, {}))

    check = only_check([item(tmp_path, chosen=sampled)], tmp_path, backend)

    grounded = next(criterion for criterion in check.criteria if criterion.id == "grounded")
    assert grounded.verdict is CriterionVerdict.CANNOT_TELL and "The answers differ: 1 not met, 1 met." in grounded.evidence
    assert check.verdict is Verdict.SKIPPED


def test_only_the_samples_that_are_not_in_the_cache_are_asked(tmp_path):
    only_check([item(tmp_path)], tmp_path, FakeBackend(answering()))  # sample 0 of a judge that has the same program and model
    more = Chosen("sonnet", Judge(preset="claude", model="sonnet", samples=3))
    backend = FakeBackend(answering())
    said: list[str] = []

    check = only_check([item(tmp_path, chosen=more)], tmp_path, backend, progress=said.append)

    assert len(backend.asks) == 2
    assert said[0] == "judging with sonnet: 2 judgments to ask, 1 in the cache"
    assert check.judge is not None and (check.judge.samples, check.judge.cached) == (3, False)


def test_a_sample_that_failed_is_left_out_and_the_others_are_the_judgment(tmp_path):
    sampled = Chosen("s", Judge(preset="claude", samples=3))
    turns = iter([None, "ok", "ok"])

    def reply(ask: Ask) -> Reply:
        if next(turns) is None:
            return Reply(ask.key, problem="timed out")
        return Reply(ask.key, text=answer_text(criteria_of(ask)), tokens_out=10)

    check = only_check([item(tmp_path, chosen=sampled)], tmp_path, FakeBackend(reply))

    assert check.verdict is Verdict.PASS and check.judge is not None and check.judge.samples == 2


# --- an answer that is not valid --------------------------------------------------------------------------------------------


def wrong_then_right(wrong: str = "I think they are all met."):
    def reply(ask: Ask) -> Reply:
        if "Your previous answer was not valid" in ask.prompt:
            return Reply(ask.key, text=answer_text(criteria_of(ask)), tokens_out=7, cost_usd=0.5)
        return Reply(ask.key, text=wrong, tokens_out=3, cost_usd=0.25)

    return reply


def test_an_answer_that_is_not_valid_is_asked_for_again_once_with_what_was_wrong_with_it(tmp_path):
    backend = FakeBackend(wrong_then_right())
    said: list[str] = []

    check = only_check([item(tmp_path)], tmp_path, backend, progress=said.append)

    first, second = backend.asks
    assert backend.runs == 2 and first.key == second.key
    assert second.prompt == first.prompt + (
        "\n\nYour previous answer was not valid: the answer has no JSON object.\nAnswer again, with the JSON object only.\n"
    )
    assert check.verdict is Verdict.PASS
    assert "judging with sonnet: asking again for 1 answer that was not valid" in said


def test_what_the_two_asks_cost_is_added_up(tmp_path):
    check = only_check([item(tmp_path)], tmp_path, FakeBackend(wrong_then_right()))

    assert check.judge is not None and (check.judge.tokens_out, check.judge.cost_usd) == (10, 0.75)


def test_the_answer_that_came_the_second_time_is_kept(tmp_path):
    only_check([item(tmp_path)], tmp_path, FakeBackend(wrong_then_right()))
    again = FakeBackend(answering())

    only_check([item(tmp_path)], tmp_path, again)

    assert again.asks == []


def test_several_answers_that_are_not_valid_are_asked_for_in_one_batch_and_the_progress_says_they_were_not(tmp_path):
    backend = FakeBackend(wrong_then_right())
    said: list[str] = []

    judged([item(tmp_path, "one"), item(tmp_path, "two")], tmp_path, backend, progress=said.append)

    assert backend.runs == 2
    assert "judging with sonnet: asking again for 2 answers that were not valid" in said


def test_an_answer_that_is_not_valid_twice_leaves_the_rubric_skipped_with_the_reason_and_what_it_cost(tmp_path):
    backend = FakeBackend(lambda ask: Reply(ask.key, text="not sure", tokens_out=4, cost_usd=0.5))

    check = only_check([item(tmp_path)], tmp_path, backend)

    assert backend.runs == 2 and len(backend.asks) == 2
    assert check.verdict is Verdict.SKIPPED
    assert check.reason == "the judge failed: the answer has no JSON object (asked twice)"
    assert check.judge is not None
    assert (check.judge.samples, check.judge.cached, check.judge.tokens_out, check.judge.cost_usd) == (0, False, 8, 1.0)
    assert check.rubric == HANDLING.origin


def test_an_answer_that_misses_a_criterion_is_asked_for_again_and_the_message_names_it(tmp_path):
    def reply(ask: Ask) -> Reply:
        if "not valid" in ask.prompt:
            return Reply(ask.key, text=answer_text(criteria_of(ask)))
        return Reply(ask.key, text=answer_text(criteria_of(ask)[:-1]))

    backend = FakeBackend(reply)

    only_check([item(tmp_path)], tmp_path, backend)

    assert "the criterion reads_before_writes is not answered" in backend.asks[1].prompt


def test_a_judge_that_fails_is_not_asked_again_it_has_no_answer_to_mend(tmp_path):
    backend = FakeBackend(lambda ask: Reply(ask.key, problem="the command did not finish in 120 s and was stopped"))

    check = only_check([item(tmp_path)], tmp_path, backend)

    assert backend.runs == 1
    assert check.verdict is Verdict.SKIPPED
    assert check.reason == "the judge failed: the command did not finish in 120 s and was stopped"
    assert check.judge is not None and check.judge.samples == 0


def test_a_reply_that_has_no_text_and_no_problem_is_an_empty_answer(tmp_path):
    backend = FakeBackend(lambda ask: Reply(ask.key))

    check = only_check([item(tmp_path)], tmp_path, backend)

    assert check.reason == "the judge failed: the answer is empty (asked twice)"


def test_a_cost_that_is_said_only_by_one_of_the_asks_is_the_cost(tmp_path):
    def reply(ask: Ask) -> Reply:
        if "not valid" in ask.prompt:
            return Reply(ask.key, text=answer_text(criteria_of(ask)))
        return Reply(ask.key, text="no", tokens_out=5)

    check = only_check([item(tmp_path)], tmp_path, FakeBackend(reply))

    assert check.judge is not None and (check.judge.tokens_out, check.judge.cost_usd) == (5, None)


def test_a_judge_that_says_nothing_of_its_cost_has_none_recorded(tmp_path):
    check = only_check([item(tmp_path)], tmp_path, FakeBackend(answering(tokens_out=None, cost_usd=None)))

    assert check.judge is not None and (check.judge.tokens_out, check.judge.cost_usd) == (None, None)


def test_costs_are_added_with_the_error_of_floating_point_rounded_away(tmp_path):
    sampled = Chosen("s", Judge(preset="claude", samples=3))
    costs = iter([0.1, 0.2, 0.3])

    def reply(ask: Ask) -> Reply:
        return Reply(ask.key, text=answer_text(criteria_of(ask)), cost_usd=next(costs))

    check = only_check([item(tmp_path, chosen=sampled)], tmp_path, FakeBackend(reply))

    assert check.judge is not None and check.judge.cost_usd == 0.6


# --- a run that is too large ------------------------------------------------------------------------------------------------


def test_a_run_that_is_too_large_is_skipped_with_the_reason_and_the_judge_is_never_started(tmp_path):
    huge = [*listing(tool("get_order")), *answered(2, "get_order", answer=result(2, text("x" * (MAX_MATERIAL_CHARS + 1))))]
    subject = Subject(analysis_of(tmp_path, huge, upstream=ORDERS), answer="done", run=record())
    big_limit = Chosen("big", Judge(preset="claude", max_result_chars=MAX_MATERIAL_CHARS * 2))
    started: list[Judge] = []

    def backends(judge: Judge):
        started.append(judge)
        return FakeBackend()

    (checks,) = asyncio.run(
        judge_runs([ToJudge(subject, TASK, {"order-handling": HANDLING}, big_limit)], tmp_path / "cache", backends=backends)
    )

    check = checks["order-handling"]
    assert started == []
    assert check.verdict is Verdict.SKIPPED and check.reason.startswith("the run is too large to judge")
    assert check.judge is not None and (check.judge.samples, check.judge.cached) == (0, False)
    assert check.judge.name == "big" and check.judge.kind == "claude"


def test_the_other_runs_are_judged_when_one_is_too_large(tmp_path):
    huge = [*listing(tool("get_order")), *answered(2, "get_order", answer=result(2, text("x" * (MAX_MATERIAL_CHARS + 1))))]
    big = Subject(analysis_of(tmp_path, huge, upstream=ORDERS), answer="done", run=record())
    big_limit = Chosen("big", Judge(preset="claude", max_result_chars=MAX_MATERIAL_CHARS * 2))
    backend = FakeBackend(answering())

    first, second = judged(
        [ToJudge(big, TASK, {"order-handling": HANDLING}, big_limit), item(tmp_path, chosen=big_limit)], tmp_path, backend
    )

    assert first["order-handling"].verdict is Verdict.SKIPPED and second["order-handling"].verdict is Verdict.PASS


# --- a judge that breaks its sandbox ----------------------------------------------------------------------------------------


def test_a_judge_that_breaks_its_sandbox_stops_the_whole_phase_and_nothing_is_kept(tmp_path):
    def reply(ask: Ask) -> Reply:
        raise SandboxViolation("claude, as a judge, has 1 tools (Bash)")

    with pytest.raises(SandboxViolation, match="as a judge"):
        judged([item(tmp_path)], tmp_path, FakeBackend(reply))

    assert not list((tmp_path / ".mcph" / "judge").rglob("*.json"))


# --- the cache directory ----------------------------------------------------------------------------------------------------


def test_the_answers_are_kept_where_the_caller_says_and_nowhere_else(tmp_path):
    cache_dir = tmp_path / "somewhere" / ".mcph" / "judge"

    asyncio.run(judge_runs([item(tmp_path)], cache_dir, backends=lambda judge: FakeBackend(answering())))

    assert len(list(cache_dir.rglob("*.json"))) == 1
    assert JudgeCache(cache_dir).directory == Path(cache_dir)
    assert not (tmp_path / ".mcph" / "judge").exists()


# --- Batch submit and collect tests ------------------------------------------------------------------------------------------


def test_submit_batch_runs_creates_batch_entry_and_unjudged_results(tmp_path, monkeypatch):
    from mcph.eval.judging import submit_batch_runs

    async def mock_submit(asks, model, url, api_key, timeout, transport=None):
        return "msgbatch_abc123"

    monkeypatch.setattr("mcph.eval.judging.anthropic_batch_submit", mock_submit)

    anthropic_judge = Chosen("ant", Judge(preset="anthropic", model="claude-3-5-sonnet", api_key="${ANTHROPIC_KEY}"))
    monkeypatch.setenv("ANTHROPIC_KEY", "secret")

    to_judge = item(tmp_path, chosen=anthropic_judge)
    results, batches = asyncio.run(submit_batch_runs([to_judge], tmp_path / "cache"))

    assert len(batches) == 1
    assert batches[0].id == "msgbatch_abc123"
    assert batches[0].provider == "anthropic"
    assert batches[0].asks_count == 1

    check = results[0]["order-handling"]
    assert check.verdict is Verdict.SKIPPED
    assert "submitted in batch msgbatch_abc123" in (check.reason or "")


def test_submit_batch_runs_refuses_non_batch_judges(tmp_path):
    from mcph.eval.judging import submit_batch_runs

    cli_judge = Chosen("cli", Judge(preset="claude"))
    with pytest.raises(EvalError) as exc:
        asyncio.run(submit_batch_runs([item(tmp_path, chosen=cli_judge)], tmp_path / "cache"))
    assert "--batch-submit requires a provider batch judge" in str(exc.value)


def test_collect_batch_report_polls_and_rescores(tmp_path, monkeypatch):
    from mcph.eval.judging import collect_batch_report, submit_batch_runs
    from mcph.eval.json_report import build_run_report
    from mcph.eval.http_judge import BatchStatus
    from mcph.eval.run import check_subject
    from mcph.eval.suite import CheckSettings

    async def mock_poll(batch_id, url, api_key, timeout, transport=None):
        return BatchStatus(id=batch_id, status="ended", total=1, completed=1)

    async def mock_results(batch_id, model, url, api_key, timeout, transport=None):
        answer = answer_text(["states_outcome", "grounded", "reads_before_writes"])
        return {
            list(asks_submitted.keys())[0]: Reply(list(asks_submitted.keys())[0], text=answer, model=model, tokens_out=50, cost_usd=0.001)
        }

    asks_submitted = {}
    async def track_submit(asks, model, url, api_key, timeout, transport=None):
        for ask in asks:
            asks_submitted[ask.key] = ask
        return "msgbatch_abc123"

    monkeypatch.setattr("mcph.eval.judging.anthropic_batch_submit", track_submit)
    monkeypatch.setattr("mcph.eval.http_judge.anthropic_batch_poll", mock_poll)
    monkeypatch.setattr("mcph.eval.http_judge.anthropic_batch_results", mock_results)
    monkeypatch.setenv("ANTHROPIC_KEY", "secret")

    anthropic_judge = Chosen("ant", Judge(preset="anthropic", model="claude-3-5-sonnet", api_key="${ANTHROPIC_KEY}"))
    to_judge = item(tmp_path, chosen=anthropic_judge)

    # 1. Submit batch
    cache_dir = tmp_path / "cache"
    partial_checks, batches = asyncio.run(submit_batch_runs([to_judge], cache_dir))

    # Build report
    trace_res = check_subject(
        str(tmp_path / "trace.jsonl"),
        to_judge.subject,
        CheckSettings(),
        TASK,
        suite="orders",
        rubrics=to_judge.rubrics,
        scored=partial_checks[0],
    )
    report = build_run_report([trace_res], batches=batches)
    assert report.batches is not None and report.batches[0].status == "submitted"

    # 2. Collect batch
    updated_report = asyncio.run(collect_batch_report(report, cache_dir, timeout=10.0))
    assert updated_report.batches is not None and updated_report.batches[0].status == "completed"
    check = updated_report.results[0].checks[-1]
    assert check.id == "rubric.order-handling"
    assert check.verdict is Verdict.PASS

