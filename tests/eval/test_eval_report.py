"""The text of ``mcph eval``."""

from mcph.eval import CheckResult, TraceResult, Verdict, format_results


def passed(check_id):
    return CheckResult(check_id, Verdict.PASS)


def failed(check_id, *problems):
    return CheckResult(check_id, Verdict.FAIL, problems=problems)


def skipped(check_id, reason):
    return CheckResult(check_id, Verdict.SKIPPED, reason=reason)


def off(check_id):
    return CheckResult(check_id, Verdict.OFF, reason="switched off in the suite")


def result(*checks, path="trace.jsonl", task=None) -> TraceResult:
    return TraceResult(path=path, session_id="20261130T101503Z-3f9a1c", task=task, checks=tuple(checks))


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
