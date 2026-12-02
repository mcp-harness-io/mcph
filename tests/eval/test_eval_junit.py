"""The JUnit XML: what a CI system reads."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

from result_builders import NOTES, cell, failed, off, passed, record, result, scored, skipped, unjudged

from mcph.eval import CriterionVerdict, Need, Repetition, check_traces, format_junit

GOLDEN = Path(__file__).parents[1] / "trace" / "golden"


def parsed(*results) -> ET.Element:
    """The XML that is made, parsed: the tests only look at a file that a parser accepts."""
    return ET.fromstring(format_junit(list(results)))


def only_suite(*checks, **options) -> ET.Element:
    (suite,) = parsed(result(*checks, **options)).findall("testsuite")
    return suite


def cases(suite: ET.Element) -> dict[str, ET.Element]:
    return {case.get("name"): case for case in suite.findall("testcase")}


# --- the shape -------------------------------------------------------------------------------------------------------------------


def test_the_file_is_an_xml_declaration_and_testsuites_with_a_newline_at_the_end():
    text = format_junit([result(passed("a"))])

    assert text.startswith('<?xml version="1.0" encoding="UTF-8"?>\n<testsuites ')
    assert text.endswith("</testsuites>\n")


def test_a_trace_is_a_test_suite_and_a_check_is_a_test_case():
    root = parsed(result(passed("a"), failed("b", "x"), skipped("c", "why"), off("d"), path=".mcph/traces/x.jsonl"))

    assert root.tag == "testsuites" and root.get("name") == "mcph eval"
    (suite,) = root.findall("testsuite")
    assert suite.get("name") == ".mcph/traces/x.jsonl"
    assert [case.get("name") for case in suite.findall("testcase")] == ["a", "b", "c"]  # the check that is off is not a test


def test_the_counts_are_those_of_the_cases_that_are_listed():
    suite = only_suite(passed("a"), failed("b", "x"), failed("c", "y"), skipped("d", "why"), off("e"), off("f"))

    assert {key: suite.get(key) for key in ("tests", "failures", "errors", "skipped")} == {
        "tests": "4",
        "failures": "2",
        "errors": "0",
        "skipped": "1",
    }


def test_the_counts_of_the_root_are_those_of_all_the_suites_added_up():
    root = parsed(
        result(passed("a"), failed("b", "x"), path="one.jsonl", duration_ms=1500.0),
        result(passed("a"), skipped("b", "why"), off("c"), path="two.jsonl", duration_ms=500.0),
    )

    assert {key: root.get(key) for key in ("tests", "failures", "errors", "skipped", "time")} == {
        "tests": "4",
        "failures": "1",
        "errors": "0",
        "skipped": "1",
        "time": "2.000",
    }
    assert [suite.get("name") for suite in root.findall("testsuite")] == ["one.jsonl", "two.jsonl"]


def test_no_traces_are_an_empty_set_of_suites():
    root = parsed()

    assert root.tag == "testsuites"
    assert {key: root.get(key) for key in ("tests", "failures", "errors", "skipped", "time")} == {
        "tests": "0",
        "failures": "0",
        "errors": "0",
        "skipped": "0",
        "time": "0.000",
    }
    assert root.findall("testsuite") == []


# --- the session ----------------------------------------------------------------------------------------------------------------------


def test_a_suite_has_when_the_session_started_and_how_long_it_lasted():
    suite = only_suite(passed("a"), duration_ms=1234.5)

    assert suite.get("time") == "1.234" or suite.get("time") == "1.235"  # 1234.5 ms, to the millisecond
    assert suite.get("timestamp") == "2026-11-30T10:15:03Z"


def test_the_time_the_session_started_is_in_utc():
    zone = timezone(timedelta(hours=-5))
    suite = only_suite(passed("a"), started=datetime(2026, 11, 30, 5, 15, 3, tzinfo=zone))

    assert suite.get("timestamp") == "2026-11-30T10:15:03Z"


def test_the_session_and_the_task_are_properties_of_the_suite():
    suite = only_suite(passed("a"), task="order-status", session_id="20261130T101503Z-abc123")

    properties = {p.get("name"): p.get("value") for p in suite.find("properties")}
    assert properties == {"session_id": "20261130T101503Z-abc123", "task": "order-status"}


def test_without_a_task_there_is_no_task_property_and_the_class_is_session():
    suite = only_suite(passed("a"))

    assert {p.get("name") for p in suite.find("properties")} == {"session_id"}
    assert [case.get("classname") for case in suite.findall("testcase")] == ["session"]


def test_with_a_task_the_class_of_the_cases_is_the_task():
    suite = only_suite(passed("a"), failed("b", "x"), task="order-status")

    assert {case.get("classname") for case in suite.findall("testcase")} == {"order-status"}


# --- the verdicts ------------------------------------------------------------------------------------------------------------------------


def test_a_check_that_passed_is_a_case_with_nothing_in_it():
    (case,) = only_suite(passed("expect_tools")).findall("testcase")

    assert (case.get("name"), case.get("time")) == ("expect_tools", "0")
    assert list(case) == []


def test_a_check_that_failed_has_a_failure_with_the_first_problem_and_all_of_them():
    problems = ["seq 3  a {}: no", "seq 5  b {}: no", "seq 7  c {}: no"]

    failure = cases(only_suite(failed("forbid_tools", *problems)))["forbid_tools"].find("failure")

    assert failure is not None
    assert failure.get("type") == "CheckFailed"
    assert failure.get("message") == "seq 3  a {}: no (and 2 more)"
    assert failure.text == "\n".join(problems)


def test_a_check_with_one_problem_has_that_problem_as_the_message():
    failure = cases(only_suite(failed("a", "only one")))["a"].find("failure")

    assert failure is not None and failure.get("message") == "only one" and failure.text == "only one"


def test_a_check_that_was_skipped_says_why():
    case = cases(only_suite(skipped("answer", "a recorded trace has no answer")))["answer"]

    skip = case.find("skipped")
    assert skip is not None and skip.get("message") == "a recorded trace has no answer"
    assert case.find("failure") is None


# --- text that XML cannot hold ---------------------------------------------------------------------------------------------------


def test_the_characters_of_markup_come_back_as_they_were_written():
    problem = "seq 3  a {\"q\":\"<b>&amp;</b>\"}: it's 'odd' > 1 & < 2"

    suite = only_suite(failed("a", problem), task="x<y&z")

    failure = cases(suite)["a"].find("failure")
    assert failure is not None and failure.text == problem and failure.get("message") == problem
    assert suite.find("properties/property[@name='task']").get("value") == "x<y&z"
    assert cases(suite)["a"].get("classname") == "x<y&z"


def test_a_line_break_in_an_attribute_survives():
    failure = cases(only_suite(failed("a", "first\nsecond")))["a"].find("failure")

    assert failure is not None and failure.get("message") == "first\nsecond"


def test_characters_that_xml_cannot_hold_are_replaced_so_that_the_file_still_parses():
    ugly = "bell \x07, nul \x00, escape \x1b[31m, half a pair \ud800, not a character ￾, kept: \t tab, zażółć ☃ \U0001f600"
    tidy = "bell �, nul �, escape �[31m, half a pair �, not a character �, kept: \t tab, zażółć ☃ \U0001f600"

    suite = only_suite(
        failed("a", ugly),
        skipped("b", ugly),
        path="trace \x00.jsonl",
        task="task\x1b",
        session_id="id\x07",
    )

    failure = cases(suite)["a"].find("failure")
    assert failure is not None and failure.text == tidy and failure.get("message") == tidy
    skip = cases(suite)["b"].find("skipped")
    assert skip is not None and skip.get("message") == tidy
    assert suite.get("name") == "trace �.jsonl"
    assert {p.get("name"): p.get("value") for p in suite.find("properties")} == {"session_id": "id�", "task": "task�"}
    assert {case.get("classname") for case in suite.findall("testcase")} == {"task�"}


def test_the_characters_at_the_edges_of_what_xml_can_hold_are_kept_and_the_ones_just_outside_are_not():
    kept = "\x20\ud7ff\ue000\ufffd\U00010000\U0010ffff"
    replaced = "\x1f\ud800\udfff\ufffe\uffff"

    failure = cases(only_suite(failed("a", f"[{kept}] [{replaced}]")))["a"].find("failure")

    assert failure is not None
    assert failure.text == f"[{kept}] [" + "\ufffd" * len(replaced) + "]"


def test_a_carriage_return_is_kept_and_a_line_break_is_what_a_parser_makes_of_it():
    failure = cases(only_suite(failed("a", "one\rtwo")))["a"].find("failure")

    assert failure is not None
    assert failure.get("message") == "one\rtwo"  # an attribute keeps it
    assert failure.text == "one\ntwo"  # the text of an element is normalized by every XML parser


def test_the_file_is_indented_so_that_a_person_can_read_it():
    text = format_junit([result(passed("a"))])

    assert "\n  <testsuite " in text and "\n    <properties>" in text and "\n    <testcase " in text


def test_the_text_of_the_file_is_utf_8_that_can_be_written_out():
    text = format_junit([result(failed("a", "ż ☃ \ud800"))])

    assert text.encode("utf-8").decode("utf-8") == text


# --- real traces -------------------------------------------------------------------------------------------------------------------------


def test_real_traces_are_suites_with_the_failures_that_the_checks_found():
    results = check_traces([GOLDEN / "session_basic.jsonl", GOLDEN / "session_gateway.jsonl", GOLDEN / "session_cut_short.jsonl"])

    root = parsed(*results)

    basic, gateway, cut_short = root.findall("testsuite")
    assert (basic.get("tests"), basic.get("failures")) == ("6", "3")
    assert (gateway.get("tests"), gateway.get("failures")) == ("6", "0")
    assert (cut_short.get("tests"), cut_short.get("failures")) == ("6", "1")
    failing = [name for name, case in cases(basic).items() if case.find("failure") is not None]
    assert failing == ["no_tool_errors", "no_unknown_tools", "valid_frames"]
    assert basic.get("timestamp") == "2026-11-30T10:15:03Z" and basic.get("time") == "0.150"
    assert root.get("failures") == "4"


# --- a run of an agent ------------------------------------------------------------------------------------------------------------------


def test_the_answer_of_the_agent_is_the_output_of_the_suite_and_comes_after_the_cases():
    suite = only_suite(passed("a"), run=record(answer="Order 1042 is in transit."))

    assert [child.tag for child in suite] == ["properties", "testcase", "system-out"]
    assert suite.find("system-out").text == "Order 1042 is in transit."


def test_the_end_of_the_standard_error_of_the_agent_is_the_error_output_of_the_suite():
    suite = only_suite(failed("a", "x"), run=record(answer="An answer.", stderr_tail="Traceback\nValueError: boom"))

    assert [child.tag for child in suite] == ["properties", "testcase", "system-out", "system-err"]
    assert suite.find("system-err").text == "Traceback\nValueError: boom"


def test_an_agent_that_did_not_answer_and_wrote_nothing_has_no_output_to_show():
    suite = only_suite(passed("a"), run=record(answer=None))

    assert [child.tag for child in suite] == ["properties", "testcase"]
    assert [child.tag for child in only_suite(passed("a"), run=record(answer=""))] == ["properties", "testcase"]


def test_a_recorded_trace_has_no_output():
    assert [child.tag for child in only_suite(passed("a"))] == ["properties", "testcase"]


def test_the_output_of_an_agent_that_xml_cannot_hold_is_made_safe_too():
    suite = only_suite(passed("a"), run=record(answer="escape \x1b[0m, nul \x00", stderr_tail="half \ud800"))

    assert suite.find("system-out").text == "escape �[0m, nul �"
    assert suite.find("system-err").text == "half �"


def test_agent_finished_is_a_case_like_the_others():
    suite = only_suite(failed("agent_finished", "the command exited with 3"), passed("expect_tools"), run=record())

    assert cases(suite)["agent_finished"].find("failure") is not None


# --- the suite and the cell of a run ----------------------------------------------------------------------------------------------------------------


def properties_of(suite: ET.Element) -> dict[str, str]:
    return {p.get("name"): p.get("value") for p in suite.find("properties")}


def test_the_suite_the_cell_and_what_it_is_made_of_are_properties_of_a_run():
    suite = only_suite(passed("a"), suite="evals/orders", task="t", run=record(), cell=cell("haiku", "gateway", model="small"))

    assert properties_of(suite) == {
        "session_id": "20261130T101503Z-3f9a1c",
        "suite": "evals/orders",
        "task": "t",
        "repeat": "1",
        "cell": "haiku/small/gateway",
        "runner": "haiku",
        "model": "small",
        "target": "gateway",
    }


def test_a_cell_without_a_model_has_no_model_property():
    suite = only_suite(passed("a"), suite="s", run=record(), cell=cell())

    assert set(properties_of(suite)) == {"session_id", "suite", "repeat", "cell", "runner", "target"}


def test_a_recorded_trace_that_was_held_against_a_suite_has_only_the_suite_as_a_property():
    assert set(properties_of(only_suite(passed("a"), suite="evals/orders"))) == {"session_id", "suite"}


def test_what_is_not_xml_in_the_names_of_a_suite_and_a_cell_is_replaced():
    suite = only_suite(passed("a"), suite="evals/or\x00ders", run=record(), cell=cell("r\x1bun", model="m\x00"))

    properties = properties_of(suite)
    assert properties["suite"] == "evals/or\ufffdders" and properties["runner"] == "r\ufffdun" and properties["model"] == "m\ufffd"
    assert properties["cell"] == "r\ufffdun/m\ufffd/orders"


def test_the_number_of_the_run_of_a_repeated_task_is_a_property_of_its_suite():
    third = only_suite(passed("a"), suite="s", run=record(), cell=cell(), repetition=Repetition(3, 5, 1.0))

    assert properties_of(third)["repeat"] == "3"


def test_a_recorded_trace_has_no_repeat_property():
    assert "repeat" not in properties_of(only_suite(passed("a"), suite="evals/orders"))


# --- rubrics -----------------------------------------------------------------------------------------------------------------------


def score_of(case: ET.Element) -> str | None:
    properties = case.find("properties")
    if properties is None:
        return None
    return {p.get("name"): p.get("value") for p in properties.findall("property")}["score"]


def test_a_rubric_that_passed_is_a_case_with_its_score_as_a_property():
    suite = only_suite(passed("a"), scored(reads_before_writes=CriterionVerdict.NOT_MET), task="t")

    case = cases(suite)["rubric.order-handling"]
    assert case.get("classname") == "t"
    assert score_of(case) == "0.7500"  # (2 + 4) / 8
    assert case.find("failure") is None and case.find("skipped") is None
    assert suite.get("tests") == "2" and suite.get("failures") == "0"


def test_a_rubric_that_failed_has_the_score_and_the_criteria_that_were_not_met_as_its_failure():
    suite = only_suite(scored(grounded=CriterionVerdict.NOT_MET, reads_before_writes=CriterionVerdict.NOT_MET))

    case = cases(suite)["rubric.order-handling"]
    assert score_of(case) == "0.2500"
    failure = case.find("failure")
    assert failure.get("type") == "CheckFailed"
    assert failure.get("message") == "score 0.25, at least 0.70 asked (and 2 more)"
    assert failure.text.splitlines() == [
        "score 0.25, at least 0.70 asked",
        "grounded (required): not met. evidence for grounded",
        "reads_before_writes: not met. evidence for reads_before_writes",
    ]
    assert suite.get("failures") == "1"


def test_a_rubric_that_was_skipped_says_why_and_still_has_the_score_it_could_make():
    suite = only_suite(scored(missing={Need.ANSWER: "a recorded trace has no answer"}))

    case = cases(suite)["rubric.order-handling"]
    assert case.find("skipped").get("message") == "the required criterion grounded could not be decided"
    assert score_of(case) == "1.0000"
    assert suite.get("skipped") == "1"


def test_a_rubric_that_nothing_answered_is_skipped_and_has_no_score():
    rubric = NOTES.model_copy(update={"criteria": [c.model_copy(update={"needs": [Need.ANSWER]}) for c in NOTES.criteria]})

    case = cases(only_suite(scored("notes", rubric, missing={Need.ANSWER: "no answer"})))["rubric.notes"]

    assert case.find("skipped") is not None and case.find("properties") is None


def test_a_rubric_that_was_left_off_is_not_a_test_like_any_check_that_is_off():
    suite = only_suite(passed("a"), unjudged("order-handling"))

    assert list(cases(suite)) == ["a"] and suite.get("tests") == "1"


def test_a_check_that_is_no_rubric_has_no_properties():
    assert all(case.find("properties") is None for case in only_suite(passed("a"), failed("b", "x"), skipped("c", "why")).findall("testcase"))


def test_a_rubric_makes_the_file_that_a_parser_accepts():
    text = format_junit([result(scored(), scored("notes", NOTES), unjudged("tone"))])

    assert ET.fromstring(text).find("testsuite").get("tests") == "2"

