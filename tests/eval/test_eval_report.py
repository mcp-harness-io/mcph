"""The text of ``mcph eval``."""

import pytest
from result_builders import cell, failed, off, passed, record, result, skipped

from mcph.eval import Repetition, format_results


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
