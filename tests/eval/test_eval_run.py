"""Holding traces on disk against a suite."""

import json
from pathlib import Path

import pytest
from judge_builders import command_judge
from result_builders import passed as passed_check
from result_builders import result as result_of
from result_builders import scored
from trace_builders import answered, listing, tool, write_trace

from mcph.eval import (
    CheckResult,
    CheckSettings,
    EvalError,
    ResolvedRubric,
    Rubric,
    Suite,
    Task,
    Verdict,
    check_traces,
    fail_unscored,
    rubric_hash,
)
from mcph.eval.judging import Chosen

GOLDEN = Path(__file__).parents[1] / "trace" / "golden"
GATEWAY = GOLDEN / "session_gateway.jsonl"
BASIC = GOLDEN / "session_basic.jsonl"
CUT_SHORT = GOLDEN / "session_cut_short.jsonl"


def suite_of(**fields) -> Suite:
    return Suite(**fields)


# --- what comes out ------------------------------------------------------------------------------------------------------------


def test_a_trace_is_held_against_the_session_checks_when_there_is_no_suite():
    (checked,) = check_traces([GATEWAY])

    assert checked.path == str(GATEWAY)
    assert checked.session_id == "20261130T101503Z-3f9a1c"
    assert checked.task is None
    assert (checked.count(Verdict.PASS), checked.count(Verdict.OFF)) == (6, 2)
    assert checked.failed is False


def test_a_trace_with_a_failed_check_is_failed():
    (checked,) = check_traces([BASIC])

    assert checked.failed is True
    assert {c.id for c in checked.checks if c.verdict is Verdict.FAIL} == {
        "no_tool_errors",
        "no_unknown_tools",
        "valid_frames",
    }
    assert checked.count(Verdict.FAIL) == 3


def test_every_trace_gets_its_own_result_in_the_order_they_were_given():
    results = check_traces([CUT_SHORT, GATEWAY, BASIC])

    assert [r.path for r in results] == [str(CUT_SHORT), str(GATEWAY), str(BASIC)]
    assert [r.failed for r in results] == [True, False, True]


def test_no_traces_are_no_results():
    assert check_traces([]) == []


# --- the suite -----------------------------------------------------------------------------------------------------------------


def test_the_settings_of_the_suite_are_the_ones_the_checks_run_with():
    suite = suite_of(checks=CheckSettings(latency_under=35, no_unknown_tools=False))

    (checked,) = check_traces([BASIC], suite)

    by_id = {c.id: c for c in checked.checks}
    assert by_id["latency_under"].verdict is Verdict.FAIL  # the first call took 40 ms
    assert by_id["no_unknown_tools"].verdict is Verdict.OFF


def test_the_only_task_of_a_suite_is_the_one_the_trace_is_held_against():
    suite = suite_of(tasks=[Task(id="order", expect_tools=["get_order"], forbid_tools=["unknown_tool"])])

    (checked,) = check_traces([BASIC], suite)

    assert checked.task == "order"
    verdicts = {c.id: c.verdict for c in checked.checks}
    assert verdicts["expect_tools"] is Verdict.PASS
    assert verdicts["forbid_tools"] is Verdict.FAIL


def test_a_task_that_is_named_is_the_one():
    suite = suite_of(tasks=[Task(id="a", expect_tools=["nothing"]), Task(id="b", expect_tools=["get_order"])])

    (checked,) = check_traces([BASIC], suite, "b")

    assert checked.task == "b"
    assert next(c for c in checked.checks if c.id == "expect_tools").verdict is Verdict.PASS


def test_the_settings_of_the_task_are_on_top_of_the_ones_of_the_suite():
    suite = load_suite_text(
        """
        checks: {no_unknown_tools: false}
        tasks:
          - id: a
            checks: {no_tool_errors: false}
        """
    )

    (checked,) = check_traces([BASIC], suite)

    off = {c.id for c in checked.checks if c.verdict is Verdict.OFF}
    assert {"no_unknown_tools", "no_tool_errors"} <= off


def load_suite_text(text: str) -> Suite:
    import textwrap

    import yaml

    return Suite.model_validate(yaml.safe_load(textwrap.dedent(text)))


def test_a_suite_with_several_tasks_needs_the_one_to_be_named():
    suite = suite_of(tasks=[Task(id="a"), Task(id="b")])

    with pytest.raises(EvalError, match="name the one the trace is for with --task"):
        check_traces([BASIC], suite)


def test_a_task_that_is_not_in_the_suite_is_an_error():
    with pytest.raises(EvalError, match="no task 'x'"):
        check_traces([BASIC], suite_of(tasks=[Task(id="a")]), "x")


def test_a_task_that_is_named_without_a_suite_is_an_error_too():
    with pytest.raises(EvalError, match="no task 'x'"):
        check_traces([BASIC], None, "x")


# --- traces that cannot be read -----------------------------------------------------------------------------------------------------


def test_a_trace_that_is_not_there_is_an_error_that_names_it(tmp_path):
    missing = tmp_path / "missing.jsonl"

    with pytest.raises(EvalError) as caught:
        check_traces([missing])

    assert str(caught.value).startswith(f"cannot read {missing}")


def test_a_line_that_is_not_an_event_is_an_error_that_names_the_file_and_the_line(tmp_path):
    bad = tmp_path / "bad.jsonl"
    bad.write_text("not json\n")

    with pytest.raises(EvalError) as caught:
        check_traces([bad])

    assert str(caught.value).startswith(f"{bad}:1: ")


def test_an_empty_trace_is_an_error_that_names_it(tmp_path):
    empty = tmp_path / "empty.jsonl"
    empty.write_text("")

    with pytest.raises(EvalError) as caught:
        check_traces([empty])

    assert str(caught.value) == f"{empty}: the trace has no events"


def test_a_trace_without_its_first_event_is_an_error_that_names_it(tmp_path):
    headless = tmp_path / "headless.jsonl"
    headless.write_text("\n".join(BASIC.read_text().splitlines()[1:]) + "\n")

    with pytest.raises(EvalError) as caught:
        check_traces([headless])

    assert str(caught.value) == f"{headless}: the trace does not start with session_start"


def test_one_trace_that_cannot_be_read_stops_the_whole_run(tmp_path):
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{}\n")

    with pytest.raises(EvalError):
        check_traces([GATEWAY, bad])


def test_a_trace_of_a_version_that_is_not_known_is_refused(tmp_path):
    first = json.loads(BASIC.read_text().splitlines()[0])
    first["schema_version"] = 2
    future = tmp_path / "future.jsonl"
    future.write_text(json.dumps(first) + "\n")

    with pytest.raises(EvalError, match="schema_version"):
        check_traces([future])


# --- traces that were written for the test -------------------------------------------------------------------------------------------


def test_a_trace_written_by_the_trace_writer_is_checked_like_any_other(tmp_path):
    path = write_trace(tmp_path, [*listing(tool("pay")), *answered(2, "pay")])

    (checked,) = check_traces([path])

    assert checked.failed is False
    assert checked.count(Verdict.PASS) == 6


# --- rubrics -------------------------------------------------------------------------------------------------------------------


RUBRIC = Rubric.model_validate({"criteria": [{"id": "grounded", "question": "Is every statement stated by a tool result?"}]})


def suite_with_rubrics() -> Suite:
    return suite_of(rubrics={"r": RUBRIC}, tasks=[Task(id="scored", rubrics=["r"]), Task(id="plain")])


def test_a_task_that_names_a_rubric_is_refused_before_a_trace_is_read(tmp_path):
    missing = tmp_path / "no-such-trace.jsonl"

    with pytest.raises(EvalError, match=r"rubrics need a judge to answer them, and none is chosen: s:scored \(r\)\. Add one under `eval:`"):
        check_traces([missing], suite_with_rubrics(), "scored", suite_name="s")


def test_the_suite_name_is_left_out_of_the_refusal_when_there_is_none():
    with pytest.raises(EvalError, match=r"none is chosen: scored \(r\)\. Add one under"):
        check_traces([BASIC], suite_with_rubrics(), "scored")


def test_a_task_without_rubrics_of_a_suite_that_has_them_needs_no_judge():
    (checked,) = check_traces([BASIC], suite_with_rubrics(), "plain")

    assert not any(c.id.startswith("rubric.") for c in checked.checks)


def test_with_no_judge_the_rubrics_of_the_task_are_listed_as_off_and_do_not_fail_the_trace():
    (checked,) = check_traces([GATEWAY], suite_with_rubrics(), "scored", no_judge=True)

    last = checked.checks[-1]
    assert (last.id, last.verdict, last.reason) == ("rubric.r", Verdict.OFF, "not judged: --no-judge")
    assert checked.failed is False and checked.count(Verdict.OFF) == 3


def test_no_judge_changes_nothing_for_a_trace_held_against_no_task_or_a_suite_without_rubrics():
    assert check_traces([GATEWAY], no_judge=True) == check_traces([GATEWAY])
    assert check_traces([GATEWAY], suite_of(tasks=[Task(id="a")]), no_judge=True) == check_traces([GATEWAY], suite_of(tasks=[Task(id="a")]))


# --- the rubrics of the packs ---------------------------------------------------------------------------------------------------


def suite_with_a_pack_rubric() -> Suite:
    return suite_of(rubrics={"r": RUBRIC}, tasks=[Task(id="scored", rubrics=["r", "acme.honest"]), Task(id="plain")])


def packs() -> dict[str, ResolvedRubric]:
    return {"acme.honest": ResolvedRubric.of(RUBRIC, pack="acme", pack_version="1.2.0")}


def test_with_no_judge_the_rubrics_of_the_task_say_which_rubric_they_are_and_of_which_pack():
    (checked,) = check_traces([GATEWAY], suite_with_a_pack_rubric(), "scored", no_judge=True, pack_rubrics=packs())

    of_the_file, of_a_pack = checked.checks[-2:]
    assert (of_the_file.id, of_the_file.verdict) == ("rubric.r", Verdict.OFF)
    assert (of_the_file.rubric.hash, of_the_file.rubric.pack) == (rubric_hash(RUBRIC), None)
    assert (of_a_pack.id, of_a_pack.verdict) == ("rubric.acme.honest", Verdict.OFF)
    assert (of_a_pack.rubric.hash, of_a_pack.rubric.pack, of_a_pack.rubric.pack_version) == (rubric_hash(RUBRIC), "acme", "1.2.0")
    assert checked.failed is False


def test_a_rubric_of_a_pack_that_no_pack_provides_is_an_error_before_a_trace_is_read(tmp_path):
    missing = tmp_path / "no-such-trace.jsonl"

    with pytest.raises(EvalError, match="the task 'scored' is scored by the rubric 'acme.honest', which no pack under `extends` provides"):
        check_traces([missing], suite_with_a_pack_rubric(), "scored", no_judge=True, pack_rubrics={})


def test_the_rubric_that_is_not_found_is_told_before_the_need_for_a_judge():
    with pytest.raises(EvalError, match="which no pack under `extends` provides"):
        check_traces([GATEWAY], suite_with_a_pack_rubric(), "scored", pack_rubrics=None)  # no --no-judge either


def test_a_rubric_of_a_pack_that_is_found_still_needs_a_judge_to_answer_it(tmp_path):
    missing = tmp_path / "no-such-trace.jsonl"

    with pytest.raises(EvalError, match=r"rubrics need a judge to answer them, and none is chosen: s:scored \(r, acme.honest\)\. Add one under"):
        check_traces([missing], suite_with_a_pack_rubric(), "scored", suite_name="s", pack_rubrics=packs())


def test_the_packs_are_not_asked_about_by_a_task_that_names_no_rubric_of_one():
    (checked,) = check_traces([GATEWAY], suite_with_a_pack_rubric(), "plain", pack_rubrics={})

    assert checked.failed is False and not any(c.id.startswith("rubric.") for c in checked.checks)


# --- the rubrics, judged -----------------------------------------------------------------------------------------------------


def chosen(verdicts: dict[str, str] | None = None, **options) -> Chosen:
    return Chosen("mine", command_judge(verdicts, **options))


def the_rubric(checked):
    (found,) = [c for c in checked.checks if c.id == "rubric.r"]
    return found


def test_a_judge_answers_the_rubrics_of_the_task_and_they_are_checks_after_the_others(tmp_path):
    (checked,) = check_traces([GATEWAY], suite_with_rubrics(), "scored", judge=chosen(), cache_dir=tmp_path / "judge")

    found = the_rubric(checked)
    assert checked.checks[-1] is found
    assert (found.verdict, found.score) == (Verdict.PASS, 1.0)
    assert found.judge is not None and (found.judge.name, found.judge.kind, found.judge.cached) == ("mine", "command", False)
    assert found.rubric is not None and found.rubric.hash == rubric_hash(RUBRIC)
    assert checked.failed is False


def test_a_required_criterion_that_the_judge_does_not_find_met_fails_the_trace(tmp_path):
    required = Rubric.model_validate({"criteria": [{"id": "grounded", "required": True, "question": "Is it grounded?"}]})
    suite = suite_of(rubrics={"r": required}, tasks=[Task(id="scored", rubrics=["r"])])

    (checked,) = check_traces([GATEWAY], suite, "scored", judge=chosen({"grounded": "not_met"}), cache_dir=tmp_path / "judge")

    assert the_rubric(checked).verdict is Verdict.FAIL and checked.failed is True


def test_a_rubric_that_only_measures_does_not_fail_the_trace_whatever_the_judge_finds(tmp_path):
    (checked,) = check_traces([GATEWAY], suite_with_rubrics(), "scored", judge=chosen({"grounded": "not_met"}), cache_dir=tmp_path / "judge")

    assert the_rubric(checked).verdict is Verdict.PASS and the_rubric(checked).score == 0.0 and checked.failed is False


def test_every_trace_is_judged_and_the_progress_is_told_with_the_trace_it_is_for(tmp_path):
    said: list[str] = []

    results = check_traces(
        [GATEWAY, BASIC], suite_with_rubrics(), "scored", judge=chosen(), cache_dir=tmp_path / "judge", progress=said.append
    )

    assert [the_rubric(result).verdict for result in results] == [Verdict.PASS, Verdict.PASS]
    assert said[0] == "judging with mine: 2 judgments to ask"
    assert any(f"mine: {GATEWAY}: answered" in line for line in said) and any(f"mine: {BASIC}: answered" in line for line in said)


def test_the_answers_are_kept_and_the_same_trace_is_not_judged_again(tmp_path):
    counted = tmp_path / "asked"
    judge = chosen(count_in=str(counted))
    check_traces([GATEWAY], suite_with_rubrics(), "scored", judge=judge, cache_dir=tmp_path / "judge")

    (again,) = check_traces([GATEWAY], suite_with_rubrics(), "scored", judge=judge, cache_dir=tmp_path / "judge")

    assert counted.read_text() == "asked\n"
    assert the_rubric(again).judge is not None and the_rubric(again).judge.cached is True


def test_a_cache_that_is_not_to_be_used_is_not_read_and_the_judge_is_asked_again(tmp_path):
    counted = tmp_path / "asked"
    judge = chosen(count_in=str(counted))
    for use_cache in (True, False):
        check_traces([GATEWAY], suite_with_rubrics(), "scored", judge=judge, cache_dir=tmp_path / "judge", use_cache=use_cache)

    assert counted.read_text() == "asked\nasked\n"


def test_without_a_directory_for_the_cache_the_answers_are_kept_under_the_current_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    check_traces([GATEWAY], suite_with_rubrics(), "scored", judge=chosen())

    assert list((tmp_path / ".mcph" / "judge").rglob("*.json"))


def test_no_judge_asks_nothing_though_there_is_one(tmp_path):
    counted = tmp_path / "asked"

    (checked,) = check_traces([GATEWAY], suite_with_rubrics(), "scored", no_judge=True, judge=chosen(count_in=str(counted)))

    assert the_rubric(checked).verdict is Verdict.OFF and not counted.exists()


def test_a_task_without_rubrics_asks_nothing_though_there_is_a_judge(tmp_path):
    counted = tmp_path / "asked"

    check_traces([GATEWAY], suite_with_rubrics(), "plain", judge=chosen(count_in=str(counted)), cache_dir=tmp_path / "judge")

    assert not counted.exists()


def test_a_trace_that_cannot_be_read_stops_it_before_the_judge_is_asked(tmp_path):
    counted = tmp_path / "asked"

    with pytest.raises(EvalError, match="cannot read"):
        check_traces(
            [GATEWAY, tmp_path / "no-such-trace.jsonl"],
            suite_with_rubrics(),
            "scored",
            judge=chosen(count_in=str(counted)),
            cache_dir=tmp_path / "judge",
        )

    assert not counted.exists()


def test_a_recorded_trace_has_no_answer_so_the_criteria_that_need_one_are_skipped_and_the_others_are_judged(tmp_path):
    rubric = Rubric.model_validate(
        {
            "criteria": [
                {"id": "grounded", "question": "Is every statement stated by a tool result?"},
                {"id": "states_outcome", "needs": ["answer"], "question": "Does the answer say what happened?"},
            ]
        }
    )
    suite = suite_of(rubrics={"r": rubric}, tasks=[Task(id="scored", rubrics=["r"])])

    (checked,) = check_traces([GATEWAY], suite, "scored", judge=chosen(), cache_dir=tmp_path / "judge")

    found = the_rubric(checked)
    verdicts = {criterion.id: criterion.verdict.value for criterion in found.criteria}
    assert verdicts == {"grounded": "met", "states_outcome": "skipped"}
    assert "a recorded trace has no answer" in found.criteria[1].reason
    assert found.verdict is Verdict.PASS


# --- --require-scores: a rubric that was skipped is a failure ---------------------------------------------------------------------


def test_every_rubric_that_was_skipped_is_made_a_failure_and_everything_else_is_left_as_it_was():
    judge_failed = CheckResult("rubric.order-handling", Verdict.SKIPPED, reason="the judge failed: it did not answer in time")
    fine = result_of(passed_check("a"), scored(), path="fine.jsonl")
    unjudged = result_of(passed_check("a"), judge_failed, CheckResult("answer", Verdict.SKIPPED, reason="no answer"), path="unjudged.jsonl")

    kept, made = fail_unscored([fine, unjudged])

    assert kept == fine and kept.failed is False
    assert made.failed is True and made.path == "unjudged.jsonl"
    assert [(c.id, c.verdict) for c in made.checks] == [("a", Verdict.PASS), ("rubric.order-handling", Verdict.FAIL), ("answer", Verdict.SKIPPED)]
    assert made.checks[1].problems == ("skipped, which --require-scores does not allow: the judge failed: it did not answer in time",)


def test_results_with_nothing_skipped_come_back_the_same_and_the_results_given_are_not_changed():
    judge_failed = CheckResult("rubric.order-handling", Verdict.SKIPPED, reason="x")
    given = [result_of(passed_check("a"), judge_failed)]

    fail_unscored(given)

    assert given[0].checks[1].verdict is Verdict.SKIPPED
    assert fail_unscored([]) == []
