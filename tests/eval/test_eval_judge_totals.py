"""What the judges did for a set of results, added up: how many rubrics, how many from the cache, how many failed, what it cost."""

import dataclasses

from result_builders import judge_record as record
from result_builders import passed, result, scored

from mcph.eval import CheckResult, JudgeRecord, JudgeTotal, Verdict, judge_totals


def judged(judge: JudgeRecord | None, name="order-handling") -> CheckResult:
    return scored(name, judge=judge)


def failed(judge: JudgeRecord, name="order-handling") -> CheckResult:
    return CheckResult(f"rubric.{name}", Verdict.SKIPPED, reason="the judge failed: x", judge=dataclasses.replace(judge, samples=0))


def test_results_without_a_judged_rubric_have_no_totals():
    assert judge_totals([]) == []
    assert judge_totals([result(passed("expect_tools")), result(judged(None))]) == []


def test_one_judge_that_judged_one_rubric_is_one_total_of_what_it_took():
    (total,) = judge_totals([result(passed("expect_tools"), judged(record()))])

    assert total == JudgeTotal("sonnet", rubrics=1, cached=0, failed=0, tokens_out=100, cost_usd=0.01)


def test_the_rubrics_of_all_the_results_are_added_up():
    results = [result(judged(record(tokens_out=100, cost_usd=0.01))), result(judged(record(tokens_out=50, cost_usd=0.02), "b"), judged(record(), "c"))]

    (total,) = judge_totals(results)

    assert (total.rubrics, total.tokens_out, total.cost_usd) == (3, 250, 0.04)


def test_a_rubric_answered_from_the_cache_is_counted_and_is_not_a_cost():
    results = [result(judged(record())), result(judged(record(tokens_out=None, cost_usd=None, cached=True)))]

    (total,) = judge_totals(results)

    assert (total.rubrics, total.cached, total.failed) == (2, 1, 0)
    assert (total.tokens_out, total.cost_usd) == (100, 0.01)


def test_a_rubric_that_the_judge_failed_is_counted_as_failed_and_not_as_cached():
    results = [result(judged(record())), result(failed(record(cached=False)))]

    (total,) = judge_totals(results)

    assert (total.rubrics, total.cached, total.failed) == (2, 0, 1)


def test_a_failed_judgment_is_not_cached_even_when_the_record_says_the_request_was_shared():
    (total,) = judge_totals([result(failed(record(cached=True)))])

    assert (total.rubrics, total.cached, total.failed) == (1, 0, 1)


def test_a_judge_that_never_said_what_it_used_has_none_and_not_zero():
    (total,) = judge_totals([result(judged(record(tokens_out=None, cost_usd=None)))])

    assert (total.tokens_out, total.cost_usd) == (None, None)


def test_what_one_judge_said_of_its_cost_and_another_run_of_it_did_not_is_the_total_of_what_was_said():
    results = [result(judged(record(tokens_out=None, cost_usd=None))), result(judged(record(tokens_out=30, cost_usd=0.5)))]

    (total,) = judge_totals(results)

    assert (total.tokens_out, total.cost_usd) == (30, 0.5)


def test_the_cost_is_rounded_to_the_millionth_of_a_dollar():
    results = [result(judged(record(cost_usd=0.1))), result(judged(record(cost_usd=0.2)))]

    (total,) = judge_totals(results)

    assert total.cost_usd == 0.3


def test_each_judge_has_a_total_in_the_order_in_which_they_first_come():
    results = [
        result(judged(record("gpt", kind="codex", cost_usd=None))),
        result(judged(record("sonnet"), "a"), judged(record("gpt", kind="codex", cost_usd=None), "b")),
        result(judged(record("mine", kind="command", tokens_out=None, cost_usd=None), "c")),
    ]

    totals = judge_totals(results)

    assert [(total.name, total.rubrics) for total in totals] == [("gpt", 2), ("sonnet", 1), ("mine", 1)]
    assert totals[0].cost_usd is None and totals[1].cost_usd == 0.01
