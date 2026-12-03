"""The text of ``mcph eval``."""

from pathlib import Path

import pytest
from result_builders import NOTES, cell, failed, judge_record, off, passed, record, result, scored, skipped, unjudged

from mcph.eval import CheckResult, CriterionResult, CriterionVerdict, Need, Repetition, Verdict, format_prompt_result, format_results
from mcph.eval.score import EVIDENCE
from mcph.trace import analyze, read_trace

BASIC = Path(__file__).parents[1] / "trace" / "golden" / "session_basic.jsonl"


def test_a_check_is_a_line_with_its_verdict_and_the_ones_that_failed_or_were_skipped_say_why():
    text = format_results(
        [
            result(
                passed("expect_tools"),
                failed("max_tool_calls", "5 tool calls, at most 4 allowed"),
                skipped("answer", "a recorded trace has no answer"),
                off("latency_under"),
                task="order-status",
            )
        ]
    )

    assert text == (
        "Checks of trace.jsonl (task order-status)\n"
        "  OK     expect_tools\n"
        "  FAIL   max_tool_calls: 5 tool calls, at most 4 allowed\n"
        "  SKIP   answer: a recorded trace has no answer\n"
        "  OFF    latency_under\n"
        "\n"
        "1 of 2 checks failed, 1 skipped, 1 off."
    )


def test_a_check_that_found_several_problems_has_a_line_for_each():
    text = format_results([result(failed("forbid_tools", "seq 3  a {}: no", "seq 5  b {}: no"))])

    assert text.splitlines()[1:3] == ["  FAIL   forbid_tools: seq 3  a {}: no", "  FAIL   forbid_tools: seq 5  b {}: no"]


def test_a_long_list_of_problems_is_cut_and_says_how_many_are_left():
    problems = [f"problem {number}" for number in range(14)]

    lines = format_results([result(failed("no_tool_errors", *problems))]).splitlines()

    assert lines[1] == "  FAIL   no_tool_errors: problem 0"
    assert lines[10] == "  FAIL   no_tool_errors: problem 9"
    assert lines[11] == "  FAIL   no_tool_errors: and 4 more"
    assert lines[12] == ""


def test_exactly_the_most_problems_that_are_written_out_are_not_followed_by_a_count():
    problems = [f"problem {number}" for number in range(10)]

    text = format_results([result(failed("no_tool_errors", *problems))])

    assert "and" not in text.split("\n\n")[0].splitlines()[-1]
    assert len(text.split("\n\n")[0].splitlines()) == 11


def test_the_summary_says_how_many_checks_passed_when_none_failed():
    assert format_results([result(passed("a"), passed("b"), off("c"))]).endswith("\n\n2 checks passed, 1 off.")
    assert format_results([result(passed("a"))]).endswith("\n\n1 check passed.")
    assert format_results([result(passed("a"), skipped("b", "why"))]).endswith("\n\n1 check passed, 1 skipped.")


def test_the_summary_counts_the_checks_that_ran_when_one_failed():
    text = format_results([result(passed("a"), passed("b"), failed("c", "x"), skipped("d", "why"), off("e"))])

    assert text.endswith("\n\n1 of 3 checks failed, 1 skipped, 1 off.")


def test_a_single_check_that_failed_is_one_of_one():
    assert format_results([result(failed("a", "x"))]).endswith("\n\n1 of 1 check failed.")


def test_when_no_check_ran_the_summary_says_so():
    assert format_results([result(off("a"), skipped("b", "why"))]).endswith("\n\nNo check ran, 1 skipped, 1 off.")
    assert format_results([result()]).endswith("\n\nNo check ran.")


def test_a_trace_without_a_task_has_a_plain_title():
    assert format_results([result(passed("a"), path=".mcph/traces/x.jsonl")]).startswith("Checks of .mcph/traces/x.jsonl\n")


def test_several_traces_are_blocks_with_a_last_line_about_all_of_them():
    text = format_results(
        [
            result(passed("a"), path="one.jsonl"),
            result(failed("a", "x"), path="two.jsonl"),
            result(passed("a"), path="three.jsonl", task="t"),
        ]
    )

    assert text == (
        "Checks of one.jsonl\n"
        "  OK     a\n"
        "\n"
        "1 check passed.\n"
        "\n"
        "Checks of two.jsonl\n"
        "  FAIL   a: x\n"
        "\n"
        "1 of 1 check failed.\n"
        "\n"
        "Checks of three.jsonl (task t)\n"
        "  OK     a\n"
        "\n"
        "1 check passed.\n"
        "\n"
        "1 of 3 traces failed."
    )


def test_when_all_the_traces_passed_the_last_line_says_so():
    text = format_results([result(passed("a"), path="one.jsonl"), result(passed("a"), path="two.jsonl")])

    assert text.endswith("\n\nAll 2 traces passed.")


def test_one_trace_has_no_last_line_about_all_of_them():
    text = format_results([result(passed("a"))])

    assert text.endswith("1 check passed.")
    assert "traces" not in text


# --- a run of an agent ------------------------------------------------------------------------------------------------------------------


def test_a_run_has_a_line_about_how_it_went_and_one_with_the_answer_before_the_checks():
    run = record(command=("/usr/bin/claude", "-p"), duration_ms=6400.0, answer="Order 1042 is in transit.", agent={"turns": 3, "cost_usd": 0.0081})

    text = format_results([result(passed("agent_finished"), failed("expect_tools", "x was not called"), run=run, task="lookup")])

    assert text == (
        "Checks of trace.jsonl (task lookup)\n"
        "  ran claude in 6.4 s, exit code 0, 3 turns, $0.0081\n"
        "  answer: Order 1042 is in transit.\n"
        "  OK     agent_finished\n"
        "  FAIL   expect_tools: x was not called\n"
        "\n"
        "1 of 2 checks failed."
    )


def test_a_recorded_trace_has_no_line_about_a_run():
    assert format_results([result(passed("a"))]).splitlines()[:2] == ["Checks of trace.jsonl", "  OK     a"]


@pytest.mark.parametrize(
    ("run_fields", "line"),
    [
        ({"duration_ms": 950.0}, "  ran agent in 950 ms, exit code 0"),
        ({"duration_ms": 12_000.0, "exit_code": 3}, "  ran agent in 12.0 s, exit code 3"),
        ({"duration_ms": 125_000.0}, "  ran agent in 2 min 5 s, exit code 0"),
        ({"duration_ms": 120_000.0, "exit_code": None, "timed_out": True}, "  ran agent in 2 min 0 s, did not finish in time"),
        ({"exit_code": None}, "  ran agent in 1.5 s, was stopped"),
        ({"agent": {"turns": 1}}, "  ran agent in 1.5 s, exit code 0, 1 turn"),
        ({"agent": {"cost_usd": 0.5}}, "  ran agent in 1.5 s, exit code 0, $0.5000"),
        ({"agent": {"turns": 0, "cost_usd": 0.0}}, "  ran agent in 1.5 s, exit code 0, 0 turns, $0.0000"),
        (
            {"agent": {"tokens": {"input_tokens": 27354, "cached_input_tokens": 23808, "output_tokens": 141, "reasoning_output_tokens": 12}}},
            "  ran agent in 1.5 s, exit code 0, 27,354 tokens in and 141 out",
        ),
        ({"agent": {"tokens": {"output_tokens": 9}}}, "  ran agent in 1.5 s, exit code 0, 0 tokens in and 9 out"),
        ({"agent": {"tokens": {}}}, "  ran agent in 1.5 s, exit code 0"),
        ({"agent": {"tokens": "many"}}, "  ran agent in 1.5 s, exit code 0"),
    ],
)
def test_how_a_run_went_is_told_in_a_line(run_fields, line):
    assert format_results([result(passed("a"), run=record(**run_fields))]).splitlines()[1] == line


def test_a_run_that_gave_no_answer_has_no_line_for_it():
    lines = format_results([result(passed("a"), run=record(answer=None))]).splitlines()

    assert not any("answer:" in line for line in lines)
    assert format_results([result(passed("a"), run=record(answer=""))]).count("answer:") == 0


def test_a_long_answer_is_cut_to_a_line():
    text = format_results([result(passed("a"), run=record(answer="word " * 100))])

    (line,) = [line for line in text.splitlines() if "answer:" in line]
    assert line.endswith("…") and len(line) < 220


# --- the runs of a matrix -------------------------------------------------------------------------------------------------------------------


def run_in(runner: str, task: str, *checks, suite: str = "order-tracking", repetition: Repetition | None = None, **fields):
    return result(
        *(checks or (passed("a"),)),
        suite=suite,
        task=task,
        run=record(),
        cell=cell(runner, suite=suite, **fields),
        path=f"{runner}-{task}.jsonl",
        repetition=repetition,
    )


def repeated(passes: list[bool], runner: str = "sonnet", task: str = "cancel-after-shipping", required: float = 1.0):
    """The runs of a task in a cell, once for each of ``passes``."""
    return [
        run_in(
            runner,
            task,
            passed("expect_tools") if ok else failed("expect_tools", "orders.cancel_order was not called"),
            suite="order-cancellation",
            repetition=Repetition(number, len(passes), required),
        )
        for number, ok in enumerate(passes, start=1)
    ]


def test_a_run_says_which_suite_which_task_and_which_cell_it_was_in_its_title():
    text = format_results([run_in("sonnet", "where-is-my-order")])

    assert text.splitlines()[0] == "Checks of sonnet-where-is-my-order.jsonl (suite order-tracking, task where-is-my-order, cell sonnet/orders)"


def test_a_recorded_trace_has_no_suite_or_cell_in_its_title_even_when_it_was_held_against_a_suite():
    assert format_results([result(passed("a"), suite="order-tracking", task="t")]).splitlines()[0] == "Checks of trace.jsonl (task t)"


def test_runs_in_one_cell_have_no_grid_to_compare():
    text = format_results([run_in("sonnet", "t1"), run_in("sonnet", "t2")])

    assert "Results of each task" not in text


def test_runs_in_several_cells_are_compared_side_by_side_before_the_last_line():
    text = format_results(
        [
            run_in("sonnet", "where-is-my-order"),
            run_in("sonnet", "cancel-after-shipping", failed("a", "x")),
            run_in("haiku", "where-is-my-order", failed("a", "x")),
            run_in("haiku", "cancel-after-shipping"),
        ]
    )

    assert text.endswith(
        "Results of each task of order-tracking in each cell:\n"
        "                         sonnet/orders  haiku/orders\n"
        "  where-is-my-order      OK             FAIL\n"
        "  cancel-after-shipping  FAIL           OK\n"
        "\n"
        "2 of 4 traces failed."
    )


def test_every_suite_that_was_run_in_several_cells_has_a_grid_of_its_own_with_its_own_cells():
    text = format_results(
        [
            run_in("sonnet", "t1", suite="order-tracking"),
            run_in("haiku", "t1", failed("a", "x"), suite="order-tracking"),
            run_in("sonnet", "t2", suite="returns"),  # the only cell of its suite: nothing to compare
            run_in("sonnet", "t3", suite="invoicing", target="gateway"),
            run_in("agent", "t3", suite="invoicing", target="gateway"),
        ]
    )

    grids = [line for line in text.splitlines() if line.startswith("Results of each task of ")]
    assert grids == ["Results of each task of order-tracking in each cell:", "Results of each task of invoicing in each cell:"]
    assert "sonnet/gateway  agent/gateway" in text and "sonnet/orders  haiku/orders" in text


def test_the_grid_has_a_column_for_each_cell_as_wide_as_its_name_and_no_space_at_the_end_of_a_line():
    text = format_results([run_in("a", "t"), run_in("b", "t", model="the-long-name-of-a-model")])

    grid = text.split("Results of each task of order-tracking in each cell:\n")[1].split("\n\n")[0].splitlines()
    assert grid[0].split() == ["a/orders", "b/the-long-name-of-a-model/orders"]
    assert grid[1].split() == ["t", "OK", "OK"]
    assert all(line == line.rstrip() for line in grid)


def test_a_column_is_as_wide_as_the_longest_verdict_when_the_name_of_its_cell_is_shorter():
    text = format_results([run_in("a", "t", failed("a", "x"), target="x"), run_in("b", "t", failed("a", "x"), target="x")])

    grid = text.split("Results of each task of order-tracking in each cell:\n")[1].split("\n\n")[0]
    assert grid == "     a/x   b/x\n  t  FAIL  FAIL"


# --- the runs of a task that is repeated ----------------------------------------------------------------------------------------------------------


def test_the_title_of_a_run_of_a_repeated_task_says_which_of_its_runs_it_is_and_the_title_of_a_single_run_does_not():
    first, second = repeated([True, True])[:2]

    assert first.path in format_results([first]).splitlines()[0]
    assert format_results([second]).splitlines()[0].endswith("cell sonnet/orders, run 2 of 2)")
    assert ", run " not in format_results([run_in("sonnet", "t")]).splitlines()[0]


def test_a_run_that_passed_of_a_repeated_task_has_a_few_lines_and_one_that_failed_is_written_out_check_by_check():
    blocks = format_results(repeated([True, False])).split("\n\n")

    first, summary, second = blocks[0].splitlines(), blocks[1], blocks[2].splitlines()
    assert first[0].endswith("run 1 of 2)")
    assert first[1:] == ["  ran agent in 1.5 s, exit code 0", "  answer: It is in transit."]
    assert summary == "1 check passed."
    assert second[0].endswith("run 2 of 2)")
    assert "  FAIL   expect_tools: orders.cancel_order was not called" in second


def test_a_run_that_passed_of_a_task_that_is_run_once_is_written_out_in_full():
    text = format_results([run_in("sonnet", "t", passed("expect_tools"), passed("answer"))])

    assert "  OK     expect_tools" in text and "  OK     answer" in text


def test_a_task_that_is_repeated_has_a_grid_of_how_many_runs_passed_with_fail_where_it_is_too_few():
    text = format_results([*repeated([False, False, True, False, False]), *repeated([True] * 5, runner="haiku")])

    assert text.split("\n\n")[-2] == (
        "Results of each task of order-cancellation in each cell:\n"
        "                         sonnet/orders  haiku/orders\n"
        "  cancel-after-shipping  1/5 FAIL       5/5"
    )
    assert text.endswith("4 of 10 traces failed.")


def test_a_rate_that_is_what_the_suite_asks_for_is_not_a_fail_though_a_run_failed():
    text = format_results(repeated([True, True, False, True, True], runner="a", required=0.8))

    assert text.split("\n\n")[-2] == (
        "Results of each task of order-cancellation in each cell:\n"
        "                         a/orders\n"
        "  cancel-after-shipping  4/5"
    )
    assert text.endswith("1 of 5 traces failed.")  # the run that failed is still a failed trace


def test_tasks_of_one_suite_that_are_run_a_different_number_of_times_share_a_grid():
    text = format_results([*repeated([True] * 5), *repeated([True], task="cancel-before-shipping")])

    assert text.split("\n\n")[-2] == (
        "Results of each task of order-cancellation in each cell:\n"
        "                          sonnet/orders\n"
        "  cancel-after-shipping   5/5\n"
        "  cancel-before-shipping  OK"
    )


def test_a_suite_that_has_a_single_cell_has_a_grid_when_its_tasks_are_repeated():
    assert "Results of each task of order-cancellation in each cell:" in format_results(repeated([True, True]))
    assert "Results of each task" not in format_results(repeated([True]))  # one cell, one run: nothing to compare


def test_a_task_that_was_not_run_in_a_cell_has_a_dash_there_for_a_report_that_does_not_come_from_one_run():
    text = format_results([run_in("sonnet", "only-here", failed("a", "x")), run_in("haiku", "only-there")])

    assert text.split("\n\n")[-2] == (
        "Results of each task of order-tracking in each cell:\n"
        "              sonnet/orders  haiku/orders\n"
        "  only-here   FAIL           -\n"
        "  only-there  -              OK"
    )


def test_a_column_is_as_wide_as_the_longest_of_its_marks():
    text = format_results(repeated([False, False, False], runner="a/b"))

    grid = text.split("\n\n")[-2].splitlines()
    assert grid[2].split() == ["cancel-after-shipping", "0/3", "FAIL"]
    assert grid[1].strip() == "a/b/orders"


# --- one prompt, run by `mcph client-test` --------------------------------------------------------------------------------


def prompt_result(*checks, **run_fields):
    """The result of a prompt that mcph ran, and the analysis of the trace it left (the golden session)."""
    run = record(command=("/usr/bin/claude", "-p"), **run_fields)
    shown = result(*checks, path=str(BASIC), task="prompt", suite="client-test", cell=cell("claude"), run=run)
    return shown, analyze(read_trace(BASIC))


def test_a_prompt_has_how_the_run_went_the_answer_the_session_and_the_count_of_checks():
    text = format_prompt_result(*prompt_result(passed("agent_finished"), passed("no_tool_errors"), off("latency_under"), duration_ms=4100.0))

    how, answer, session = text.split("\n\n", 2)
    assert how == "Ran claude in 4.1 s, exit code 0"
    assert answer == "Answer:\n  It is in transit."
    assert session.startswith(f"Trace 20261130T101503Z-3f9a1c ({BASIC})\n")
    assert "Tool calls (2: 1 ok, 1 protocol error):" in session and "get_order" in session
    assert text.splitlines()[-1] == "2 checks passed, 1 off."
    assert "Checks that failed" not in text  # nothing to list: a check that passed or is off is not a line here


def test_the_whole_answer_is_shown_where_a_run_of_eval_cuts_it_at_200_characters():
    answer = "Order 1042 has shipped.\n\n" + "A long, careful explanation. " * 20 + "The end."

    text = format_prompt_result(*prompt_result(passed("agent_finished"), answer=answer))

    shown = text.split("Answer:\n")[1].split("\n\nTrace ")[0]
    assert shown == "  Order 1042 has shipped.\n\n  " + "A long, careful explanation. " * 20 + "The end."  # a blank line stays empty
    assert "…" not in text
    assert "…" in format_results([result(passed("a"), run=record(answer=answer), cell=cell())])  # `mcph eval` clips it


def test_the_lines_of_an_answer_are_indented_under_its_heading():
    text = format_prompt_result(*prompt_result(passed("agent_finished"), answer="first\nsecond"))

    assert "Answer:\n  first\n  second\n\nTrace " in text


@pytest.mark.parametrize("answer", [None, ""])
def test_an_agent_that_gave_no_answer_is_said_to_have_none(answer):
    text = format_prompt_result(*prompt_result(passed("agent_finished"), answer=answer))

    assert "Answer:\n  (the agent gave no answer)\n\nTrace " in text


def test_the_checks_that_failed_or_were_skipped_are_listed_with_their_reasons_and_the_others_are_only_counted():
    text = format_prompt_result(
        *prompt_result(
            passed("no_tool_errors"),
            failed("agent_finished", "the command exited with 1: claude ended without an answer (max_turns)"),
            skipped("answer", "the agent gave no answer"),
            off("latency_under"),
            exit_code=1,
        )
    )

    assert text.endswith(
        "Checks that failed or were skipped:\n"
        "  FAIL   agent_finished: the command exited with 1: claude ended without an answer (max_turns)\n"
        "  SKIP   answer: the agent gave no answer\n"
        "\n"
        "1 of 2 checks failed, 1 skipped, 1 off."
    )
    assert text.startswith("Ran claude in 1.5 s, exit code 1\n")
    assert "OK" not in text and "OFF" not in text


def test_how_it_went_says_when_the_agent_was_stopped_and_what_it_cost():
    timed_out = format_prompt_result(*prompt_result(passed("a"), timed_out=True, exit_code=None))
    stopped = format_prompt_result(*prompt_result(passed("a"), exit_code=None))
    paid = format_prompt_result(*prompt_result(passed("a"), agent={"turns": 3, "cost_usd": 0.0123}))
    tokens = format_prompt_result(*prompt_result(passed("a"), agent={"tokens": {"input_tokens": 1200, "output_tokens": 30}}))

    assert timed_out.startswith("Ran claude in 1.5 s, did not finish in time\n")
    assert stopped.startswith("Ran claude in 1.5 s, was stopped\n")
    assert paid.startswith("Ran claude in 1.5 s, exit code 0, 3 turns, $0.0123\n")
    assert tokens.startswith("Ran claude in 1.5 s, exit code 0, 1,200 tokens in and 30 out\n")


def test_the_name_of_the_program_keeps_its_case():
    shown, analysis = prompt_result(passed("a"))
    run = record(command=("/opt/My-Agent",))

    text = format_prompt_result(result(passed("a"), path=shown.path, run=run, cell=cell("claude")), analysis)

    assert text.startswith("Ran My-Agent in ")


# --- rubrics ----------------------------------------------------------------------------------------------------------------------

MET, NOT_MET, CANNOT_TELL = CriterionVerdict.MET, CriterionVerdict.NOT_MET, CriterionVerdict.CANNOT_TELL


def lines_of(*checks: CheckResult) -> list[str]:
    """The lines of the checks of a trace, without its title, and the summary."""
    return format_results([result(*checks)]).split("\n\n")[0].splitlines()[1:]


def test_a_rubric_that_passed_has_its_score_in_its_line():
    assert lines_of(scored(reads_before_writes=NOT_MET)) == ["  OK     rubric.order-handling: 0.75"]  # (2 + 4) / 8


def test_a_rubric_that_failed_has_a_line_for_the_score_and_one_for_each_criterion_that_was_not_met():
    lines = lines_of(scored(grounded=NOT_MET, reads_before_writes=NOT_MET))

    assert lines == [
        "  FAIL   rubric.order-handling: score 0.25, at least 0.70 asked",
        "  FAIL   rubric.order-handling: grounded (required): not met. evidence for grounded",
        "  FAIL   rubric.order-handling: reads_before_writes: not met. evidence for reads_before_writes",
    ]


def test_a_rubric_that_failed_only_on_a_required_criterion_says_so_with_its_score():
    rubric = NOTES.model_copy(update={"threshold": 0.4})
    required = rubric.model_copy(update={"criteria": [rubric.criteria[0].model_copy(update={"required": True}), rubric.criteria[1]]})

    assert lines_of(scored("notes", required, polite=NOT_MET)) == [
        "  FAIL   rubric.notes: score 0.50, but a required criterion is not met",
        "  FAIL   rubric.notes: polite (required): not met. evidence for polite",
    ]


def test_a_rubric_that_only_measures_says_that_it_gates_nothing_and_one_that_gates_does_not():
    assert lines_of(scored("notes", NOTES, polite=NOT_MET)) == ["  OK     rubric.notes: 0.50 (not gated)"]
    assert lines_of(scored("notes", NOTES.model_copy(update={"threshold": 0.4}), polite=NOT_MET)) == ["  OK     rubric.notes: 0.50"]
    assert lines_of(scored()) == ["  OK     rubric.order-handling: 1.00"]  # a threshold and a required criterion


def test_a_rubric_with_only_a_required_criterion_gates_too():
    rubric = NOTES.model_copy(update={"criteria": [NOTES.criteria[0].model_copy(update={"required": True}), NOTES.criteria[1]]})

    assert lines_of(scored("notes", rubric)) == ["  OK     rubric.notes: 1.00"]


def test_a_criterion_that_was_left_out_of_the_score_is_a_skip_line_with_the_reason_or_the_evidence():
    found = scored(states_outcome=CANNOT_TELL, grounded=CANNOT_TELL, missing={Need.PROMPT: "no prompt"})

    assert lines_of(found) == [
        "  SKIP   rubric.order-handling: the required criterion grounded could not be decided",
        "  SKIP   rubric.order-handling: states_outcome: cannot tell. evidence for states_outcome",
        "  SKIP   rubric.order-handling: grounded (required): cannot tell. evidence for grounded",
    ]


def test_a_criterion_that_was_not_asked_says_so_and_why():
    found = scored(missing={Need.ANSWER: "a recorded trace has no answer"})

    assert lines_of(found) == [
        "  SKIP   rubric.order-handling: the required criterion grounded could not be decided",
        "  SKIP   rubric.order-handling: states_outcome: not asked, a recorded trace has no answer",
        "  SKIP   rubric.order-handling: grounded (required): not asked, a recorded trace has no answer",
    ]


def test_criteria_left_out_of_a_rubric_that_passed_or_failed_are_listed_after_its_lines():
    passing = scored("notes", NOTES, polite=CANNOT_TELL)
    failing = scored(grounded=NOT_MET, states_outcome=CANNOT_TELL)

    assert lines_of(passing) == ["  OK     rubric.notes: 1.00 (not gated)", "  SKIP   rubric.notes: polite: cannot tell. evidence for polite"]
    assert lines_of(failing) == [
        "  FAIL   rubric.order-handling: score 0.33, at least 0.70 asked",
        "  FAIL   rubric.order-handling: grounded (required): not met. evidence for grounded",
        "  SKIP   rubric.order-handling: states_outcome: cannot tell. evidence for states_outcome",
    ]


def test_a_criterion_that_the_judge_could_not_tell_and_gave_no_evidence_for_has_no_stray_text():
    found = CheckResult(
        "rubric.r", Verdict.PASS, score=1.0, criteria=(CriterionResult("a", 1, MET), CriterionResult("b", 1, CANNOT_TELL))
    )

    assert lines_of(found)[1] == "  SKIP   rubric.r: b: cannot tell."


def test_a_rubric_that_nothing_could_answer_says_so_in_one_line_and_has_a_line_for_each_criterion():
    found = scored("notes", NOTES.model_copy(update={"criteria": [c.model_copy(update={"needs": [Need.ANSWER]}) for c in NOTES.criteria]}), missing={Need.ANSWER: "no answer"})

    assert lines_of(found) == [
        "  SKIP   rubric.notes: no criterion that counts was answered",
        "  SKIP   rubric.notes: polite: not asked, no answer",
        "  SKIP   rubric.notes: short: not asked, no answer",
    ]


def test_a_rubric_that_was_left_off_is_a_line_with_off():
    assert lines_of(unjudged("order-handling")) == ["  OFF    rubric.order-handling"]


def test_the_evidence_of_a_criterion_that_could_not_be_told_is_cut_to_a_line():
    long = "The answer " + "really " * 60 + "is wrong.\n\nMore."
    found = CheckResult(
        "rubric.r",
        Verdict.PASS,
        score=1.0,
        criteria=(CriterionResult("a", 1, MET), CriterionResult("b", 1, CANNOT_TELL, evidence=long)),
    )

    line = lines_of(found)[1]

    prefix = "  SKIP   rubric.r: b: cannot tell. "
    assert line.startswith(prefix + "The answer really really") and line.endswith("…")
    assert len(line) == len(prefix) + EVIDENCE and "\n" not in line


def test_the_summary_counts_a_rubric_as_one_check_whatever_its_lines():
    text = format_results([result(passed("a"), scored(grounded=NOT_MET, reads_before_writes=NOT_MET), unjudged("tone"))])

    assert text.endswith("1 of 2 checks failed, 1 off.")
    assert format_results([result(passed("a"), scored(), scored("notes", NOTES))]).endswith("3 checks passed.")
    assert format_results([result(scored(missing={Need.ANSWER: "x"}))]).endswith("No check ran, 1 skipped.")


# --- the judges: a line for each, after the checks ------------------------------------------------------------------------------


def with_a_judge(*judges, **fields):
    return result(passed("a"), *[scored(f"r{number}", judge=judge) for number, judge in enumerate(judges)], **fields)


def test_a_judge_that_judged_a_rubric_has_a_line_with_what_it_cost_after_the_checks():
    text = format_results([with_a_judge(judge_record())])

    assert text.endswith("\n\nJudge sonnet: 1 rubric judged, $0.0100, 100 tokens out.")


def test_the_cost_has_four_decimals_and_the_tokens_have_a_separator_for_thousands():
    text = format_results([with_a_judge(judge_record(cost_usd=0.11339, tokens_out=3744))])

    assert text.endswith("Judge sonnet: 1 rubric judged, $0.1134, 3,744 tokens out.")


def test_the_rubrics_of_all_the_results_are_counted_and_what_came_from_the_cache_and_what_failed_is_said():
    results = [
        with_a_judge(judge_record(), judge_record(cached=True, tokens_out=None, cost_usd=None)),
        result(unjudged("order-handling", None)),
        with_a_judge(judge_record(samples=0)),
    ]

    text = format_results(results)

    # a rubric that was left off has no judge, and a judge that failed does not fail the trace
    assert text.endswith("\n\nJudge sonnet: 3 rubrics judged (1 from the cache, 1 failed), $0.0200, 200 tokens out.\n\nAll 3 traces passed.")


def test_only_what_was_from_the_cache_is_a_note_when_nothing_failed():
    text = format_results([with_a_judge(judge_record(cached=True, tokens_out=None, cost_usd=None))])

    assert text.endswith("Judge sonnet: 1 rubric judged (1 from the cache).")


def test_a_judge_that_does_not_say_what_it_used_has_a_line_without_it():
    text = format_results([with_a_judge(judge_record("mine", kind="command", tokens_out=None, cost_usd=None))])

    assert text.endswith("Judge mine: 1 rubric judged.")


def test_a_judge_that_said_its_tokens_and_not_its_cost_has_only_the_tokens():
    text = format_results([with_a_judge(judge_record("gpt", kind="codex", cost_usd=None))])

    assert text.endswith("Judge gpt: 1 rubric judged, 100 tokens out.")


def test_each_judge_has_its_own_line_in_the_order_they_come():
    text = format_results([with_a_judge(judge_record("gpt", cost_usd=None), judge_record("sonnet"))])

    assert text.endswith("\n\nJudge gpt: 1 rubric judged, 100 tokens out.\nJudge sonnet: 1 rubric judged, $0.0100, 100 tokens out.")


def test_the_lines_of_the_judges_come_before_the_line_about_all_the_traces():
    text = format_results([with_a_judge(judge_record()), with_a_judge(judge_record(), path="b.jsonl")])

    assert text.endswith("Judge sonnet: 2 rubrics judged, $0.0200, 200 tokens out.\n\nAll 2 traces passed.")


def test_the_lines_of_the_judges_come_after_the_grids():
    results = [
        *(
            result(passed("a"), scored(judge=judge_record()), suite="s", task="t", run=record(), cell=cell(runner, suite="s"))
            for runner in ("sonnet", "haiku")
        )
    ]

    text = format_results(results)

    assert text.index("Results of each task") < text.index("Judge sonnet")


def test_results_without_a_judged_rubric_have_no_line_for_a_judge():
    assert "Judge" not in format_results([result(passed("a"), scored(), unjudged("tone"))])


# --- the mean score of each rubric, in a grid of its own ---------------------------------------------------------------------------------


NOT_MET = CriterionVerdict.NOT_MET


def run_scored(runner: str, task: str, *rubrics, index: int = 1, of: int = 1, suite: str = "order-tracking"):
    """One run of a task in a cell that has these rubrics, as checks, after one that passed."""
    return run_in(runner, task, passed("a"), *rubrics, suite=suite, repetition=Repetition(index, of, 1.0))


def grid_of(text: str, suite: str = "order-tracking") -> list[str]:
    """The lines of the grid of mean scores of a suite."""
    return text.split(f"Mean scores of each task of {suite} in each cell:\n")[1].split("\n\n")[0].splitlines()


def test_a_suite_that_was_run_in_several_cells_has_a_grid_of_the_mean_score_of_each_rubric_of_each_task_after_the_one_of_the_results():
    text = format_results(
        [
            run_scored("sonnet", "where-is-my-order", scored()),
            run_scored("sonnet", "cancel-after-shipping", scored(grounded=NOT_MET)),
            run_scored("haiku", "where-is-my-order", scored(reads_before_writes=NOT_MET)),
            run_scored("haiku", "cancel-after-shipping", scored()),
        ]
    )

    assert text.endswith(
        "Results of each task of order-tracking in each cell:\n"
        "                         sonnet/orders  haiku/orders\n"
        "  where-is-my-order      OK             OK\n"
        "  cancel-after-shipping  FAIL           OK\n"
        "\n"
        "Mean scores of each task of order-tracking in each cell:\n"
        "                                         sonnet/orders  haiku/orders\n"
        "  where-is-my-order      order-handling  1.00           0.75\n"
        "  cancel-after-shipping  order-handling  0.50           1.00\n"
        "\n"
        "1 of 4 traces failed."
    )


def test_the_mean_over_the_runs_of_a_repeated_task_is_in_the_grid_and_says_how_many_were_scored_when_not_all_were():
    judge_failed = CheckResult("rubric.order-handling", Verdict.SKIPPED, reason="the judge failed: x")
    runs = [
        run_scored("sonnet", "t", scored(), index=1, of=3),
        run_scored("sonnet", "t", scored(grounded=NOT_MET), index=2, of=3),
        run_scored("sonnet", "t", judge_failed, index=3, of=3),
        run_scored("haiku", "t", scored(), index=1, of=3),
        run_scored("haiku", "t", scored(), index=2, of=3),
        run_scored("haiku", "t", scored(), index=3, of=3),
    ]

    assert grid_of(format_results(runs)) == [
        "                     sonnet/orders  haiku/orders",
        "  t  order-handling  0.75 (2/3)     1.00",
    ]


def test_a_rubric_that_no_run_of_a_cell_scored_has_none_in_the_grid_and_how_many_runs_there_were():
    judge_failed = CheckResult("rubric.order-handling", Verdict.SKIPPED, reason="the judge failed: x")
    runs = [run_scored("sonnet", "t", judge_failed, index=n, of=2) for n in (1, 2)] + [run_scored("haiku", "t", scored(), index=n, of=2) for n in (1, 2)]

    assert grid_of(format_results(runs))[1].split() == ["t", "order-handling", "none", "(0/2)", "1.00"]


def test_each_rubric_of_a_task_has_a_row_and_a_task_that_does_not_name_it_has_a_dash_and_one_without_rubrics_has_no_row():
    notes = scored("notes", NOTES, polite=NOT_MET)
    text = format_results(
        [
            run_scored("sonnet", "both", scored(), notes),
            run_scored("haiku", "both", scored(), notes),
            run_scored("sonnet", "one", notes),
            run_scored("haiku", "one", notes),
            run_scored("sonnet", "none"),
            run_scored("haiku", "none"),
        ]
    )

    rows = [line.split() for line in grid_of(text)[1:]]
    assert rows == [["both", "order-handling", "1.00", "1.00"], ["both", "notes", "0.50", "0.50"], ["one", "notes", "0.50", "0.50"]]


def test_a_task_that_names_a_rubric_in_one_cell_only_has_a_dash_in_the_other_cells():
    text = format_results([run_scored("sonnet", "t", scored()), run_in("haiku", "t", passed("a"))])

    assert grid_of(text)[1].split() == ["t", "order-handling", "1.00", "-"]


def test_the_columns_of_the_grid_of_scores_line_up_whatever_the_names_and_there_is_no_space_at_the_end_of_a_line():
    text = format_results(
        [
            run_scored("agent-with-a-long-name", "short", scored()),
            run_scored("b", "a-much-longer-task-name", scored("notes", NOTES, polite=NOT_MET)),
            run_scored("agent-with-a-long-name", "a-much-longer-task-name", scored("notes", NOTES, polite=NOT_MET)),
            run_scored("b", "short", scored()),
        ]
    )

    grid = grid_of(text)
    first, second = grid[0].index("agent-with-a-long-name/orders"), grid[0].index("b/orders")
    assert all(line == line.rstrip() for line in grid)
    assert [(line[first : first + 4], line[second : second + 4]) for line in grid[1:]] == [("1.00", "1.00"), ("0.50", "0.50")]
    assert grid[1].index("order-handling") == grid[2].index("notes") == len("  a-much-longer-task-name  ")  # the task and the rubric columns are as wide as their widest


def test_runs_in_one_cell_have_no_grid_of_scores_and_the_score_of_a_run_is_on_its_own_line():
    text = format_results([run_scored("sonnet", "t", scored())])

    assert "Mean scores of each task" not in text
    assert "  OK     rubric.order-handling: 1.00" in text


def test_runs_that_left_their_rubrics_off_have_no_grid_of_scores():
    text = format_results([run_scored("sonnet", "t", unjudged("order-handling")), run_scored("haiku", "t", unjudged("order-handling"))])

    assert "Results of each task" in text and "Mean scores of each task" not in text


def test_every_suite_that_is_shown_has_its_grid_of_scores_right_after_its_own_grid_of_results():
    text = format_results(
        [
            run_scored("sonnet", "a", scored(), suite="order-tracking"),
            run_scored("haiku", "a", scored(), suite="order-tracking"),
            run_scored("sonnet", "b", scored(), suite="invoicing"),
            run_scored("haiku", "b", scored(), suite="invoicing"),
        ]
    )

    titles = [line for line in text.splitlines() if line.startswith(("Results of", "Mean scores of"))]
    assert titles == [
        "Results of each task of order-tracking in each cell:",
        "Mean scores of each task of order-tracking in each cell:",
        "Results of each task of invoicing in each cell:",
        "Mean scores of each task of invoicing in each cell:",
    ]
