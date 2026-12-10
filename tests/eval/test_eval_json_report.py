"""The run report: what is in the JSON file, and that it reads back."""

import json
import runpy
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError
from result_builders import (
    NOTES,
    OF_A_PACK,
    OF_THE_FILE,
    ORDER_HANDLING,
    STARTED,
    cell,
    failed,
    judge_record,
    off,
    passed,
    record,
    result,
    runs,
    scored,
    skipped,
    unjudged,
    varied_results,
)

from mcph import __version__
from mcph.eval import (
    SCHEMA_VERSION,
    CheckResult,
    CheckSettings,
    CriterionVerdict,
    EvalError,
    Judgment,
    Need,
    Repetition,
    Rubric,
    RubricOrigin,
    RunReport,
    Verdict,
    build_run_report,
    check_traces,
    format_results,
    format_run_report,
    read_run_report,
    report_json_schema,
    report_results,
    score_rubric,
)
from mcph.eval.score import EVIDENCE

GOLDEN = Path(__file__).parents[1] / "trace" / "golden"
SCHEMA_FILE = Path(__file__).parents[2] / "schemas" / "run-report.schema.json"
NOW = datetime(2026, 12, 1, 15, 3, 31, 400000, tzinfo=UTC)


def written(*results, now=NOW) -> dict:
    """What the file says, read back as plain JSON."""
    return json.loads(format_run_report(build_run_report(list(results), now=now)))


# --- what the report says ---------------------------------------------------------------------------------------------------


def test_a_report_of_a_trace_that_failed():
    report = written(
        result(
            passed("expect_tools"),
            failed("forbid_tools", "seq 11  demo.refund_order {}: this tool must not be called", "seq 13  demo.refund_order {}: again"),
            skipped("answer", "a recorded trace has no answer"),
            off("latency_under"),
            task="order-status",
            suite="evals/orders",
            path=".mcph/traces/x.jsonl",
            settings=CheckSettings(no_repeats=5, latency_under=2000),
        ),
    )

    assert report == {
        "schema_version": 1,
        "mcph_version": __version__,
        "created": "2026-12-01T15:03:31.400Z",
        "passed": False,
        "summary": {
            "traces": 1,
            "failed_traces": 1,
            "checks": {"passed": 1, "failed": 1, "skipped": 1, "off": 1},
        },
        "results": [
            {
                "trace": ".mcph/traces/x.jsonl",
                "session_id": "20261130T101503Z-3f9a1c",
                "started": "2026-11-30T10:15:03.422Z",
                "duration_ms": 240.0,
                "suite": "evals/orders",
                "task": "order-status",
                "passed": False,
                "counts": {"passed": 1, "failed": 1, "skipped": 1, "off": 1},
                "settings": {
                    "no_tool_errors": True,
                    "allow_tool_errors": [],
                    "args_match_schema": True,
                    "no_unknown_tools": True,
                    "no_repeats": 5,
                    "latency_under": 2000.0,
                    "response_size_under": None,
                    "session_complete": True,
                    "valid_frames": True,
                    "agent_finished": True,
                },
                "checks": [
                    {"id": "expect_tools", "verdict": "pass"},
                    {
                        "id": "forbid_tools",
                        "verdict": "fail",
                        "problems": [
                            "seq 11  demo.refund_order {}: this tool must not be called",
                            "seq 13  demo.refund_order {}: again",
                        ],
                    },
                    {"id": "answer", "verdict": "skipped", "reason": "a recorded trace has no answer"},
                    {"id": "latency_under", "verdict": "off", "reason": "switched off in the suite"},
                ],
            }
        ],
    }


def test_the_version_of_the_format_and_of_mcph_are_in_the_report():
    report = written(result(passed("a")))

    assert report["schema_version"] == SCHEMA_VERSION == 1
    assert report["mcph_version"] == __version__


def test_what_is_null_is_left_out_but_a_limit_that_is_not_set_stays_in_the_settings():
    report = written(result(passed("a"), off("b")))

    assert "suite" not in report and "cells" not in report
    entry = report["results"][0]
    assert "task" not in entry and "suite" not in entry and "cell" not in entry
    assert entry["checks"] == [{"id": "a", "verdict": "pass"}, {"id": "b", "verdict": "off", "reason": "switched off in the suite"}]
    assert entry["settings"]["latency_under"] is None


def test_only_a_failed_check_has_problems_and_only_a_skipped_or_an_off_one_has_a_reason():
    checks = written(result(passed("a"), failed("b", "x"), skipped("c", "why"), off("d")))["results"][0]["checks"]

    assert [("problems" in c, "reason" in c) for c in checks] == [(False, False), (True, False), (False, True), (False, True)]


def test_a_report_of_traces_that_all_passed_has_passed():
    report = written(result(passed("a"), skipped("b", "why"), off("c")), result(passed("a"), path="two.jsonl"))

    assert report["passed"] is True
    assert report["summary"] == {"traces": 2, "failed_traces": 0, "checks": {"passed": 2, "failed": 0, "skipped": 1, "off": 1}}
    assert [entry["passed"] for entry in report["results"]] == [True, True]


def test_one_trace_that_failed_fails_the_report_and_the_counts_are_added_up():
    report = written(
        result(passed("a"), failed("b", "x"), path="one.jsonl"),
        result(passed("a"), passed("b"), skipped("c", "why"), path="two.jsonl"),
        result(failed("a", "x"), failed("b", "y"), off("c"), path="three.jsonl"),
    )

    assert report["passed"] is False
    assert report["summary"] == {"traces": 3, "failed_traces": 2, "checks": {"passed": 3, "failed": 3, "skipped": 1, "off": 1}}
    assert [(e["trace"], e["passed"]) for e in report["results"]] == [("one.jsonl", False), ("two.jsonl", True), ("three.jsonl", False)]
    assert [e["counts"]["failed"] for e in report["results"]] == [1, 0, 2]


def test_a_report_of_no_traces_has_passed_and_nothing_in_it():
    report = written()

    assert report["passed"] is True
    assert report["summary"] == {"traces": 0, "failed_traces": 0, "checks": {"passed": 0, "failed": 0, "skipped": 0, "off": 0}}
    assert report["results"] == []


def test_the_report_is_made_now_when_no_time_is_given():
    before = datetime.now(UTC) - timedelta(seconds=1)

    report = build_run_report([result(passed("a"))])

    assert before <= report.created <= datetime.now(UTC) + timedelta(seconds=1)


def test_times_are_in_utc_with_milliseconds_whatever_zone_they_came_in():
    zone = timezone(timedelta(hours=2))
    report = written(
        result(passed("a"), started=datetime(2026, 11, 30, 12, 15, 3, 422999, tzinfo=zone)),
        now=datetime(2026, 12, 1, 17, 3, 31, 0, tzinfo=zone),
    )

    assert report["created"] == "2026-12-01T15:03:31.000Z"
    assert report["results"][0]["started"] == "2026-11-30T10:15:03.422Z"


# --- the text of the file ------------------------------------------------------------------------------------------------------


def test_the_file_is_indented_json_that_ends_with_a_newline():
    text = format_run_report(build_run_report([result(passed("a"))], now=NOW))

    assert text.endswith("}\n") and not text.endswith("\n\n")
    assert text.startswith('{\n  "schema_version": 1,\n  "mcph_version": ')
    assert json.loads(text)["results"][0]["checks"] == [{"id": "a", "verdict": "pass"}]


def test_the_file_has_nothing_but_ascii_even_when_a_problem_has_more():
    odd = "seq 3  zażółć ☃ {}: broken \U0001f600 and half a pair: \ud800"
    text = format_run_report(build_run_report([result(failed("a", odd))], now=NOW))

    assert text.isascii()
    assert json.loads(text)["results"][0]["checks"][0]["problems"] == [odd]


def test_a_problem_is_never_cut_in_the_report():
    long = "x" * 5000

    report = written(result(failed("a", long, *[f"problem {n}" for n in range(30)])))

    problems = report["results"][0]["checks"][0]["problems"]
    assert problems[0] == long and len(problems) == 31


# --- reading it back ----------------------------------------------------------------------------------------------------------------


def test_a_report_reads_back_into_the_report_it_was():
    built = build_run_report(
        [
            result(passed("a"), failed("b", "x", "y"), skipped("c", "why"), off("d"), task="t", settings=CheckSettings(latency_under=10)),
            result(passed("a"), path="two.jsonl"),
        ],
        now=NOW,
    )

    read = RunReport.model_validate_json(format_run_report(built))

    assert read == built
    assert read.results[0].checks[1].verdict is Verdict.FAIL
    assert read.created == NOW and read.results[0].started == STARTED
    assert read.results[0].settings["latency_under"] == 10.0


def test_the_report_of_real_traces_reads_back():
    results = check_traces([GOLDEN / "session_basic.jsonl", GOLDEN / "session_gateway.jsonl", GOLDEN / "session_cut_short.jsonl"])
    built = build_run_report(results, now=NOW)

    assert RunReport.model_validate_json(format_run_report(built)) == built
    assert [e.passed for e in built.results] == [False, True, False]
    assert built.results[1].session_id == "20261130T101503Z-3f9a1c"
    assert built.results[0].duration_ms == 150.0


def test_a_reader_ignores_what_it_does_not_know():
    data = written(result(passed("a"), failed("b", "x")))
    data["future"] = {"anything": 1}
    data["summary"]["extra"] = 1
    data["summary"]["checks"]["extra"] = 1
    data["results"][0]["extra"] = 1
    data["results"][0]["counts"]["extra"] = 1
    data["results"][0]["checks"][0]["extra"] = 1

    read = RunReport.model_validate(data)

    assert read.passed is True or read.passed is False
    assert [c.id for c in read.results[0].checks] == ["a", "b"]


def test_a_reader_refuses_a_version_it_does_not_know():
    data = written(result(passed("a")))
    data["schema_version"] = 2

    with pytest.raises(ValidationError, match="schema_version"):
        RunReport.model_validate(data)


def test_a_verdict_that_is_not_known_is_refused():
    data = written(result(passed("a")))
    data["results"][0]["checks"][0]["verdict"] = "maybe"

    with pytest.raises(ValidationError, match="verdict"):
        RunReport.model_validate(data)


# --- the JSON Schema ------------------------------------------------------------------------------------------------------------------


def test_the_command_that_regenerates_the_schema_prints_the_checked_in_file(capsys):
    runpy.run_module("mcph.eval", run_name="__main__")

    assert capsys.readouterr().out == SCHEMA_FILE.read_text()


def test_the_checked_in_json_schema_is_the_one_the_models_describe():
    assert json.loads(SCHEMA_FILE.read_text()) == report_json_schema(), (
        "schemas/run-report.schema.json is out of date: "
        "run `uv run python -m mcph.eval > schemas/run-report.schema.json`"
    )


def test_the_schema_says_what_the_format_document_says():
    schema = report_json_schema()

    assert schema["properties"]["schema_version"]["const"] == 1
    assert set(schema["required"]) == {"mcph_version", "created", "passed", "summary", "results"}
    verdicts = schema["$defs"]["Verdict"]["enum"]
    assert verdicts == ["pass", "fail", "skipped", "off"]


# --- a run of an agent ------------------------------------------------------------------------------------------------------------------


def test_a_recorded_trace_has_no_run_in_its_report():
    assert "run" not in written(result(passed("a")))["results"][0]


def test_the_report_of_a_run_says_how_the_agent_was_run_and_what_it_answered():
    run = record(
        command=("claude", "-p", "--mcp-config", "{mcp_config}"),
        answer="Order 1042 is in transit.",
        duration_ms=6400.5,
        agent={"agent": "claude", "version": "2.1.323", "mcp_servers": ["orders"], "tools": ["mcp__orders__get_order"], "turns": 3, "cost_usd": 0.0081},
    )

    entry = written(result(passed("agent_finished"), run=run))["results"][0]

    assert entry["run"] == {
        "prompt": "Where is order 1042?",
        "command": ["claude", "-p", "--mcp-config", "{mcp_config}"],
        "exit_code": 0,
        "timed_out": False,
        "duration_ms": 6400.5,
        "answer": "Order 1042 is in transit.",
        "agent": {"agent": "claude", "version": "2.1.323", "mcp_servers": ["orders"], "tools": ["mcp__orders__get_order"], "turns": 3, "cost_usd": 0.0081},
    }


def test_a_run_that_went_wrong_says_so_and_what_is_not_known_is_left_out():
    run = record(exit_code=None, timed_out=True, answer=None, problem="the command did not finish in 120 s and was stopped", stderr_tail="boom")

    entry = written(result(failed("agent_finished", "x"), run=run))["results"][0]["run"]

    assert entry == {
        "prompt": "Where is order 1042?",
        "command": ["agent", "{mcp_config}"],
        "timed_out": True,
        "duration_ms": 1500.0,
        "problem": "the command did not finish in 120 s and was stopped",
        "stderr_tail": "boom",
    }


def test_a_run_reads_back_into_the_run_it_was():
    built = build_run_report([result(passed("a"), run=record(agent={"turns": 2}), task="t")], now=NOW)

    read = RunReport.model_validate_json(format_run_report(built))

    assert read == built
    assert read.results[0].run is not None and read.results[0].run.agent == {"turns": 2}


def test_a_reader_ignores_what_it_does_not_know_of_a_run():
    data = written(result(passed("a"), run=record()))
    data["results"][0]["run"]["future"] = 1

    assert RunReport.model_validate(data).results[0].run is not None


def test_the_schema_has_the_run_of_a_trace():
    schema = report_json_schema()

    assert "run" in schema["$defs"]["TraceEntry"]["properties"]
    assert set(schema["$defs"]["RunEntry"]["required"]) == {"prompt", "command", "duration_ms"}


# --- the suite and the cell of a run -------------------------------------------------------------------------------------------------------


def test_a_run_says_which_suite_and_which_cell_it_was_and_the_report_lists_the_cells_once():
    one, two = cell("sonnet", suite="order-tracking"), cell("haiku", model="small", suite="order-tracking")

    report = written(
        result(passed("a"), suite="order-tracking", task="t1", run=record(), cell=one),
        result(passed("a"), suite="order-tracking", task="t2", run=record(), cell=one),
        result(failed("a", "x"), suite="order-tracking", task="t1", run=record(), cell=two),
    )

    assert report["cells"] == [
        {"suite": "order-tracking", "id": "sonnet/orders", "runner": "sonnet", "target": "orders"},
        {"suite": "order-tracking", "id": "haiku/small/orders", "runner": "haiku", "target": "orders", "model": "small"},
    ]
    assert [(e["suite"], e["task"], e["cell"]) for e in report["results"]] == [
        ("order-tracking", "t1", "sonnet/orders"),
        ("order-tracking", "t2", "sonnet/orders"),
        ("order-tracking", "t1", "haiku/small/orders"),
    ]


def test_suites_have_runners_of_their_own_so_the_same_cell_id_of_two_suites_is_two_cells():
    report = written(
        result(passed("a"), suite="order-tracking", task="t", run=record(), cell=cell("sonnet", suite="order-tracking")),
        result(passed("a"), suite="returns", task="t", run=record(), cell=cell("sonnet", suite="returns")),
    )

    assert [(c["suite"], c["id"]) for c in report["cells"]] == [("order-tracking", "sonnet/orders"), ("returns", "sonnet/orders")]


def test_a_recorded_trace_has_no_cell_and_the_report_has_no_cells():
    report = written(result(passed("a"), suite="evals/orders", task="t"))

    assert "cells" not in report and "cell" not in report["results"][0]
    assert report["results"][0]["suite"] == "evals/orders"


def test_the_cells_and_the_suite_of_a_run_read_back_into_what_they_were():
    built = build_run_report(
        [result(passed("a"), suite="s", task="t", run=record(), cell=cell("c", model="m", target="gateway", suite="s"))], now=NOW
    )

    read = RunReport.model_validate_json(format_run_report(built))

    assert read == built
    assert (read.cells[0].suite, read.cells[0].id, read.cells[0].model) == ("s", "c/m/gateway", "m")
    assert read.results[0].cell == "c/m/gateway"


def test_a_reader_ignores_what_it_does_not_know_of_a_cell():
    data = written(result(passed("a"), run=record(), cell=cell()))
    data["cells"][0]["future"] = 1

    assert RunReport.model_validate(data).cells[0].id == "agent/orders"


def test_the_schema_has_the_cells_and_the_suite_and_the_cell_of_a_trace():
    schema = report_json_schema()

    assert set(schema["$defs"]["CellEntry"]["required"]) == {"suite", "id", "runner", "target"}
    assert {"suite", "cell"} <= set(schema["$defs"]["TraceEntry"]["properties"])
    assert "cells" in schema["properties"] and "suite" not in schema["properties"]


# --- the runs of a task that is repeated -------------------------------------------------------------------------------------------------------------


def repeated(passes: list[bool], required: float = 1.0, task: str = "cancel-after-shipping", **cell_options):
    return [
        result(
            passed("a") if ok else failed("a", "x"),
            suite="order-cancellation",
            task=task,
            run=record(),
            cell=cell(suite="order-cancellation", **cell_options),
            repetition=Repetition(number, len(passes), required),
        )
        for number, ok in enumerate(passes, start=1)
    ]


def test_a_result_says_which_run_of_its_task_it_is_and_the_outcome_what_the_runs_came_to():
    report = written(*repeated([True, False, True, True, False], required=0.5, runner="sonnet"))

    assert [r["repeat"] for r in report["results"]] == [1, 2, 3, 4, 5]
    assert report["outcomes"] == [
        {
            "suite": "order-cancellation",
            "task": "cancel-after-shipping",
            "cell": "sonnet/orders",
            "runs": 5,
            "runs_passed": 3,
            "pass_rate": 0.6,
            "pass_k": False,
            "required": 0.5,
            "passed": True,
        }
    ]


def test_the_tasks_of_a_suite_have_each_the_runs_and_the_pass_rate_that_were_asked_for_it():
    report = written(
        *repeated([True, False, True, True, True], required=0.8),
        *repeated([True], required=1.0, task="cancel-before-shipping"),
    )

    assert [(o["task"], o["runs"], o["runs_passed"], o["required"], o["passed"]) for o in report["outcomes"]] == [
        ("cancel-after-shipping", 5, 4, 0.8, True),
        ("cancel-before-shipping", 1, 1, 1.0, True),
    ]
    assert [(r["task"], r["repeat"]) for r in report["results"]] == [("cancel-after-shipping", n) for n in range(1, 6)] + [("cancel-before-shipping", 1)]


def test_every_task_in_every_cell_has_an_outcome():
    report = written(*repeated([True, True], runner="a"), *repeated([True, False], runner="b"))

    assert [(o["cell"], o["runs_passed"], o["pass_k"], o["passed"]) for o in report["outcomes"]] == [
        ("a/orders", 2, True, True),
        ("b/orders", 1, False, False),
    ]


def test_the_report_has_passed_when_every_task_passed_in_every_cell_even_if_a_run_failed_when_the_rate_asked_for_is_reached():
    relaxed = written(*repeated([True, False, True], required=0.6))
    strict = written(*repeated([True, False, True], required=1.0))

    assert relaxed["passed"] is True and relaxed["summary"]["failed_traces"] == 1
    assert strict["passed"] is False and strict["summary"]["failed_traces"] == 1


def test_a_recorded_trace_has_no_repeat_and_no_outcomes_and_a_failed_check_of_it_fails_the_report():
    report = written(result(failed("a", "x"), suite="evals/orders", task="t"))

    assert "outcomes" not in report and "repeat" not in report["results"][0]
    assert report["passed"] is False


def test_a_run_that_is_not_repeated_has_repeat_1_and_an_outcome_of_one_run():
    report = written(result(passed("a"), suite="s", task="t", run=record(), cell=cell(suite="s")))

    assert report["results"][0]["repeat"] == 1
    assert (report["outcomes"][0]["runs"], report["outcomes"][0]["pass_rate"], report["outcomes"][0]["required"]) == (1, 1.0, 1.0)


def test_the_outcomes_read_back_into_what_they_were():
    built = build_run_report(repeated([True, False, True], required=0.6, runner="sonnet"), now=NOW)

    read = RunReport.model_validate_json(format_run_report(built))

    assert read == built
    assert (read.outcomes[0].runs, read.outcomes[0].pass_rate, read.outcomes[0].passed) == (3, pytest.approx(2 / 3), True)
    assert read.results[2].repeat == 3


def test_a_reader_ignores_what_it_does_not_know_of_an_outcome():
    data = written(*repeated([True]))
    data["outcomes"][0]["future"] = 1

    assert RunReport.model_validate(data).outcomes[0].runs == 1


def test_the_schema_has_the_outcomes_and_the_repeat_of_a_result():
    schema = report_json_schema()

    assert set(schema["$defs"]["OutcomeEntry"]["required"]) == {
        "suite", "task", "cell", "runs", "runs_passed", "pass_rate", "pass_k", "required", "passed",
    }
    assert "repeat" in schema["$defs"]["TraceEntry"]["properties"] and "outcomes" in schema["properties"]


# --- reading a report back from a file --------------------------------------------------------------------------------------


def test_a_report_that_was_written_is_read_back_from_its_file(tmp_path):
    built = build_run_report(repeated([True, False, True]), now=NOW)
    path = tmp_path / "report.json"
    path.write_text(format_run_report(built))

    assert read_run_report(path) == built
    assert read_run_report(str(path)) == built  # a path as text too


def test_a_report_that_is_not_there_is_an_error_that_says_so(tmp_path):
    with pytest.raises(EvalError, match=r"Run report not found: .*missing\.json"):
        read_run_report(tmp_path / "missing.json")


def test_a_path_that_cannot_be_read_is_an_error(tmp_path):
    with pytest.raises(EvalError, match=r"Cannot read run report"):
        read_run_report(tmp_path)  # a directory


def test_a_file_that_is_not_text_is_an_error(tmp_path):
    path = tmp_path / "report.json"
    path.write_bytes(b"\xff\xfe\x00 not utf-8 \xc3\x28")

    with pytest.raises(EvalError, match=r"report\.json is not a run report of mcph eval: it is not text \(UTF-8\)"):
        read_run_report(path)


def test_a_file_that_is_not_json_says_where(tmp_path):
    path = tmp_path / "report.json"
    path.write_text('{"schema_version": 1,\n "mcph_version": }\n')

    with pytest.raises(EvalError, match=r"report\.json is not a run report of mcph eval: it is not JSON \(.*, line 2, column 18\)"):
        read_run_report(path)


@pytest.mark.parametrize("text", ["[]", '"a string"', "42", "{}", '{"mcph_version": "0.4.0"}'])
def test_json_that_has_no_schema_version_is_not_a_run_report(tmp_path, text):
    path = tmp_path / "report.json"
    path.write_text(text)

    with pytest.raises(EvalError, match=r"is not a run report of mcph eval: it has no `schema_version` at its top level"):
        read_run_report(path)


@pytest.mark.parametrize("version", [2, 0, "1", None])
def test_a_report_of_another_version_of_the_format_is_refused_and_the_error_says_which(tmp_path, version):
    data = written(*repeated([True]))
    data["schema_version"] = version
    path = tmp_path / "report.json"
    path.write_text(json.dumps(data))

    with pytest.raises(EvalError, match=rf"is of version {version!r} of the run report, and this mcph reads version 1"):
        read_run_report(path)


def test_a_report_that_lacks_what_a_report_has_is_an_error_that_says_where(tmp_path):
    data = written(*repeated([True]))
    del data["summary"]
    data["results"][0]["counts"] = "many"
    path = tmp_path / "report.json"
    path.write_text(json.dumps(data))

    with pytest.raises(EvalError) as caught:
        read_run_report(path)

    message = str(caught.value)
    assert message.startswith(f"Invalid run report {path}:\n")
    assert "  summary: Field required" in message
    assert "  results[0].counts: Input should be a valid dictionary" in message


def test_only_the_first_problems_of_a_report_that_is_wrong_in_many_places_are_written_out(tmp_path):
    data = written(*repeated([True, True, True]))
    for entry in data["results"]:
        del entry["counts"]
        del entry["checks"]
    path = tmp_path / "report.json"
    path.write_text(json.dumps(data))

    with pytest.raises(EvalError) as caught:
        read_run_report(path)

    lines = str(caught.value).splitlines()
    assert len(lines) == 1 + 5 + 1  # the title, five problems, and the count of the rest
    assert lines[-1] == "  ... and 1 more"


def test_what_a_later_version_adds_to_a_report_is_ignored_when_it_is_read_from_a_file(tmp_path):
    data = written(*repeated([True]))
    data["future"] = {"a": 1}
    data["results"][0]["future"] = 1
    path = tmp_path / "report.json"
    path.write_text(json.dumps(data))

    assert read_run_report(path).outcomes[0].runs == 1


# --- the results that a report was made of ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "results",
    [varied_results(), runs([True, False]), runs([False] * 3, runner="a") + runs([True], runner="b"), [result(passed("a"), path="t.jsonl")], []],
    ids=["everything", "two runs", "two cells", "a recorded trace", "nothing"],
)
def test_the_text_of_a_report_is_the_text_that_its_results_gave(results):
    report = build_run_report(results, now=NOW)

    assert format_results(report_results(report)) == format_results(results)


def test_the_text_is_the_same_when_the_report_has_been_through_its_file(tmp_path):
    results = varied_results()
    path = tmp_path / "report.json"
    path.write_text(format_run_report(build_run_report(results, now=NOW)))

    assert format_results(report_results(read_run_report(path))) == format_results(results)


def test_the_results_of_a_report_make_the_same_report_again():
    report = build_run_report(varied_results(), now=NOW)

    assert build_run_report(report_results(report), now=NOW) == report


def test_the_results_of_a_report_that_has_no_settings_of_a_cell_keep_the_cell_otherwise():
    report = build_run_report(runs([True], runner="sonnet", model="haiku"), now=NOW)

    (read,) = report_results(report)

    assert (read.cell.suite, read.cell.runner, read.cell.target, read.cell.model, read.cell.id) == (
        "order-cancellation", "sonnet", "orders", "haiku", "sonnet/haiku/orders",
    )
    assert read.cell.settings is None
    assert read.repetition == Repetition(1, 1, 1.0)


def test_a_run_that_a_report_has_without_its_repeat_is_a_run_without_a_place_among_its_repeats():
    data = written(*runs([True, True]))
    for entry in data["results"]:
        del entry["repeat"]

    assert [r.repetition for r in report_results(RunReport.model_validate(data))] == [None, None]


def test_a_setting_that_this_mcph_does_not_know_is_left_out_and_one_that_it_cannot_read_gives_the_default():
    data = written(*runs([True]))
    data["results"][0]["settings"]["a_check_of_the_future"] = 7

    assert report_results(RunReport.model_validate(data))[0].settings == CheckSettings()

    data["results"][0]["settings"]["no_repeats"] = "many"

    assert report_results(RunReport.model_validate(data))[0].settings == CheckSettings()


def test_a_result_in_a_cell_that_the_report_does_not_list_is_an_error():
    data = written(*runs([True]))
    data["cells"] = []

    with pytest.raises(EvalError, match=r"a result in the cell 'sonnet/orders' of the suite 'order-cancellation', and no such cell in its `cells`"):
        report_results(RunReport.model_validate(data))


def test_a_run_that_the_report_has_no_outcome_for_is_an_error():
    data = written(*runs([True]))
    data["outcomes"] = []

    with pytest.raises(EvalError, match=r"a run of the task 'cancel-after-shipping' in the cell 'sonnet/orders', and no outcome for it"):
        report_results(RunReport.model_validate(data))


# --- rubrics --------------------------------------------------------------------------------------------------------------------------

NOT_MET, CANNOT_TELL = CriterionVerdict.NOT_MET, CriterionVerdict.CANNOT_TELL


def checks_of(*checks):
    return written(result(*checks))["results"][0]["checks"]


def test_a_rubric_that_failed_has_its_score_its_threshold_the_problems_and_every_criterion():
    (entry,) = checks_of(scored(grounded=NOT_MET, reads_before_writes=NOT_MET))

    assert entry == {
        "id": "rubric.order-handling",
        "verdict": "fail",
        "problems": [
            "score 0.25, at least 0.70 asked",
            "grounded (required): not met. evidence for grounded",
            "reads_before_writes: not met. evidence for reads_before_writes",
        ],
        "score": 0.25,
        "threshold": 0.7,
        "criteria": [
            {"id": "states_outcome", "weight": 2, "verdict": "met", "evidence": "evidence for states_outcome"},
            {"id": "grounded", "weight": 4, "required": True, "verdict": "not_met", "evidence": "evidence for grounded"},
            {"id": "reads_before_writes", "weight": 2, "verdict": "not_met", "evidence": "evidence for reads_before_writes"},
        ],
    }


def test_a_rubric_that_passed_has_a_score_and_criteria_and_no_problems():
    (entry,) = checks_of(scored())

    assert entry["verdict"] == "pass" and entry["score"] == 1.0
    assert "problems" not in entry and "reason" not in entry
    assert [c["verdict"] for c in entry["criteria"]] == ["met", "met", "met"]


def test_the_problems_in_the_report_have_the_evidence_cut_to_a_line_and_the_criteria_have_all_of_it():
    long = "wrong " * 100
    judgments = {c.id: Judgment(NOT_MET if c.id == "grounded" else CriterionVerdict.MET, long) for c in ORDER_HANDLING.criteria}

    (entry,) = checks_of(score_rubric("order-handling", ORDER_HANDLING, judgments))

    assert [c["evidence"] for c in entry["criteria"]] == [long, long, long]
    assert len(entry["problems"][1]) == len("grounded (required): not met. ") + EVIDENCE


def test_a_rubric_that_only_measures_has_no_threshold_and_a_criterion_that_counts_nothing_is_still_there():
    (entry,) = checks_of(scored("notes", NOTES, polite=NOT_MET))

    assert "threshold" not in entry
    assert entry["score"] == 0.5 and [c["weight"] for c in entry["criteria"]] == [1, 1]


def test_only_a_required_criterion_says_so_and_a_weight_keeps_the_form_it_was_written_in():
    rubric = Rubric.model_validate(
        {"criteria": [{"id": "a", "question": "q", "weight": 2}, {"id": "b", "question": "q", "weight": 0.5, "required": True}]}
    )

    (entry,) = checks_of(scored("r", rubric))

    assert entry["criteria"] == [
        {"id": "a", "weight": 2, "verdict": "met", "evidence": "evidence for a"},
        {"id": "b", "weight": 0.5, "required": True, "verdict": "met", "evidence": "evidence for b"},
    ]
    assert '"weight": 2,' in format_run_report(build_run_report([result(scored("r", rubric))], now=NOW))  # not 2.0


def test_a_criterion_that_was_not_asked_has_the_reason_and_one_that_the_judge_could_not_tell_has_the_evidence():
    (entry,) = checks_of(scored(states_outcome=CANNOT_TELL, missing={Need.PROMPT: "no prompt"}))

    assert entry["verdict"] == "pass" and entry["score"] == 1.0
    assert entry["criteria"][0] == {"id": "states_outcome", "weight": 2, "verdict": "cannot_tell", "evidence": "evidence for states_outcome"}

    (entry,) = checks_of(scored(missing={Need.ANSWER: "the agent gave no answer"}))

    assert entry["verdict"] == "skipped" and entry["reason"] == "the required criterion grounded could not be decided"
    assert entry["criteria"][0] == {"id": "states_outcome", "weight": 2, "verdict": "skipped", "reason": "the agent gave no answer"}
    assert entry["criteria"][1]["required"] is True and "evidence" not in entry["criteria"][1]


def test_a_rubric_that_nothing_answered_has_no_score_in_the_report():
    rubric = NOTES.model_copy(update={"criteria": [c.model_copy(update={"needs": [Need.ANSWER]}) for c in NOTES.criteria]})

    (entry,) = checks_of(scored("notes", rubric, missing={Need.ANSWER: "no answer"}))

    assert entry["verdict"] == "skipped" and "score" not in entry
    assert [c["verdict"] for c in entry["criteria"]] == ["skipped", "skipped"]


def test_a_rubric_that_was_left_off_has_only_the_reason():
    assert checks_of(unjudged("order-handling")) == [{"id": "rubric.order-handling", "verdict": "off", "reason": "not judged: --no-judge"}]


def test_a_check_that_is_no_rubric_has_no_score_threshold_or_criteria():
    (entry,) = checks_of(passed("a"))

    assert not {"score", "threshold", "criteria"} & set(entry)


def test_a_rubric_counts_as_one_check_in_the_counts():
    report = written(result(passed("a"), scored(grounded=NOT_MET), scored("notes", NOTES), unjudged("tone"), skipped("s", "why")))

    assert report["results"][0]["counts"] == {"passed": 2, "failed": 1, "skipped": 1, "off": 1}
    assert report["results"][0]["passed"] is False


def test_a_rubric_reads_back_into_the_result_it_was():
    checks = (
        scored(grounded=NOT_MET, reads_before_writes=NOT_MET),
        scored(states_outcome=CANNOT_TELL),
        scored(missing={Need.ANSWER: "a recorded trace has no answer"}),
        scored("notes", NOTES, polite=NOT_MET),
        unjudged("tone"),
    )
    built = build_run_report([result(*checks)], now=NOW)

    read = RunReport.model_validate_json(format_run_report(built))

    assert read == built
    (back,) = report_results(read)
    assert back.checks == checks


def test_a_reader_ignores_what_it_does_not_know_of_a_rubric():
    data = written(result(scored(grounded=NOT_MET)))
    data["results"][0]["checks"][0]["extra"] = 1
    data["results"][0]["checks"][0]["criteria"][0]["extra"] = 1

    read = RunReport.model_validate(data)

    assert read.results[0].checks[0].criteria[0].id == "states_outcome"


def test_a_verdict_of_a_criterion_that_is_not_known_is_refused():
    data = written(result(scored()))
    data["results"][0]["checks"][0]["criteria"][0]["verdict"] = "maybe"

    with pytest.raises(ValidationError, match="verdict"):
        RunReport.model_validate(data)


def test_a_report_of_an_older_mcph_that_has_no_rubrics_reads_as_before():
    data = written(result(passed("a"), failed("b", "x")))

    read = RunReport.model_validate(data)

    assert [(c.score, c.threshold, c.criteria, c.rubric) for c in read.results[0].checks] == [(None, None, None, None)] * 2
    assert report_results(read)[0].checks[1].problems == ("x",)


def test_the_schema_has_the_score_the_threshold_and_the_criteria_of_a_check():
    schema = report_json_schema()

    assert {"score", "threshold", "criteria"} <= set(schema["$defs"]["CheckEntry"]["properties"])
    assert set(schema["$defs"]["CheckEntry"]["required"]) == {"id", "verdict"}
    assert set(schema["$defs"]["CriterionEntry"]["required"]) == {"id", "weight", "verdict"}
    assert schema["$defs"]["CriterionVerdict"]["enum"] == ["met", "not_met", "cannot_tell", "skipped"]


# --- which rubric a check is the result of -----------------------------------------------------------------------------------------


def test_a_rubric_of_a_suite_file_has_the_hash_of_what_it_asks_and_no_pack():
    (entry,) = checks_of(scored(origin=OF_THE_FILE))

    assert entry["rubric"] == {"hash": OF_THE_FILE.hash}
    assert len(OF_THE_FILE.hash) == 64 and int(OF_THE_FILE.hash, 16) >= 0  # a sha256 in hex


def test_a_rubric_of_a_pack_has_its_hash_and_the_name_and_the_version_of_the_pack():
    (entry,) = checks_of(scored("notes", NOTES, origin=OF_A_PACK))

    assert entry["rubric"] == {"hash": OF_A_PACK.hash, "pack": "acme", "pack_version": "1.2.0"}


def test_a_rubric_that_was_left_off_has_the_hash_too_so_that_the_reports_of_the_same_run_can_be_compared():
    assert checks_of(unjudged("notes", OF_A_PACK), unjudged("order-handling", OF_THE_FILE)) == [
        {
            "id": "rubric.notes",
            "verdict": "off",
            "reason": "not judged: --no-judge",
            "rubric": {"hash": OF_A_PACK.hash, "pack": "acme", "pack_version": "1.2.0"},
        },
        {"id": "rubric.order-handling", "verdict": "off", "reason": "not judged: --no-judge", "rubric": {"hash": OF_THE_FILE.hash}},
    ]


def test_a_check_with_no_origin_has_no_rubric_entry():
    entries = checks_of(passed("a"), scored(), unjudged("tone"))

    assert all("rubric" not in entry for entry in entries)


def test_the_origin_of_a_rubric_reads_back_into_the_result_it_was():
    checks = (
        scored(origin=OF_THE_FILE, grounded=NOT_MET),
        scored("notes", NOTES, origin=OF_A_PACK),
        unjudged("tone", OF_A_PACK),
        unjudged("other", OF_THE_FILE),
        unjudged("without"),
    )
    built = build_run_report([result(*checks)], now=NOW)

    read = RunReport.model_validate_json(format_run_report(built))

    assert read == built
    (back,) = report_results(read)
    assert back.checks == checks
    assert [c.rubric for c in back.checks] == [OF_THE_FILE, OF_A_PACK, OF_A_PACK, OF_THE_FILE, None]


def test_a_reader_ignores_what_it_does_not_know_of_the_origin_of_a_rubric():
    data = written(result(unjudged("tone", OF_A_PACK)))
    data["results"][0]["checks"][0]["rubric"]["extra"] = 1

    read = RunReport.model_validate(data)

    assert read.results[0].checks[0].rubric.pack == "acme"


def test_the_origin_of_a_rubric_needs_a_hash():
    data = written(result(unjudged("tone", OF_A_PACK)))
    del data["results"][0]["checks"][0]["rubric"]["hash"]

    with pytest.raises(ValidationError, match="hash"):
        RunReport.model_validate(data)


def test_the_schema_has_the_origin_of_a_rubric_and_the_version_of_the_format_is_the_same():
    schema = report_json_schema()

    assert "rubric" in schema["$defs"]["CheckEntry"]["properties"]
    assert set(schema["$defs"]["CheckEntry"]["required"]) == {"id", "verdict"}  # an older report is still a report
    assert set(schema["$defs"]["RubricEntry"]["properties"]) == {"hash", "pack", "pack_version", "extends"}
    assert schema["$defs"]["RubricEntry"]["required"] == ["hash"]
    assert SCHEMA_VERSION == 1 and written(result(passed("a")))["schema_version"] == 1


def test_the_origin_of_a_rubric_with_extends_is_recorded():
    origin = RubricOrigin("a" * 64, pack="core", pack_version="1.1.0", extends="core.mcp_session")
    (entry,) = checks_of(scored(origin=origin))

    assert entry["rubric"] == {
        "hash": "a" * 64,
        "pack": "core",
        "pack_version": "1.1.0",
        "extends": "core.mcp_session",
    }


def test_the_text_of_a_rubric_is_the_same_with_and_without_its_origin():
    plain = format_results([result(scored(), unjudged("tone"))])
    with_origin = format_results([result(scored(origin=OF_THE_FILE), unjudged("tone", OF_A_PACK))])

    assert with_origin == plain



# --- who judged a rubric, and what the judges took ---------------------------------------------------------------------------------


def test_a_rubric_that_was_judged_says_who_judged_it_and_what_it_took():
    (entry,) = checks_of(scored(judge=judge_record(samples=3, tokens_out=450, cost_usd=0.0345)))

    assert entry["judge"] == {
        "name": "sonnet",
        "kind": "claude",
        "model": "claude-sonnet-5-5",
        "prompt_version": 1,
        "samples": 3,
        "tokens_out": 450,
        "cost_usd": 0.0345,
        "cached": False,
    }


def test_what_the_judge_did_not_say_is_left_out_of_its_entry():
    (entry,) = checks_of(scored(judge=judge_record("mine", kind="command", model=None, tokens_out=None, cost_usd=None, cached=True)))

    assert entry["judge"] == {"name": "mine", "kind": "command", "prompt_version": 1, "samples": 1, "cached": True}


def test_a_rubric_that_the_judge_failed_to_answer_has_the_reason_and_the_judge_with_no_samples():
    failed_judging = CheckResult(
        "rubric.order-handling", Verdict.SKIPPED, reason="the judge failed: the answer is empty (asked twice)", judge=judge_record(samples=0)
    )

    (entry,) = checks_of(failed_judging)

    assert entry["verdict"] == "skipped" and entry["reason"] == "the judge failed: the answer is empty (asked twice)"
    assert entry["judge"]["samples"] == 0 and "score" not in entry


def test_a_rubric_that_no_judge_was_asked_about_has_no_judge_entry():
    assert all("judge" not in entry for entry in checks_of(scored(), unjudged("tone"), passed("a")))


def test_the_summary_has_what_each_judge_did_added_up_and_nothing_when_no_judge_was_asked():
    (judge_a, judge_b) = written(
        result(scored(judge=judge_record(cost_usd=0.02)), scored("b", judge=judge_record(cached=True, tokens_out=None, cost_usd=None))),
        result(scored("c", judge=judge_record("gpt", kind="codex", cost_usd=None)), scored("d", judge=judge_record("gpt", samples=0))),
    )["summary"]["judges"]

    assert judge_a == {"name": "sonnet", "rubrics": 2, "cached": 1, "failed": 0, "tokens_out": 100, "cost_usd": 0.02}
    assert judge_b == {"name": "gpt", "rubrics": 2, "cached": 0, "failed": 1, "tokens_out": 200, "cost_usd": 0.01}  # what was said
    assert "judges" not in written(result(scored(), unjudged("tone")))["summary"]
    assert "judges" not in written()["summary"]


def test_a_judge_reads_back_into_the_record_it_was():
    checks = (
        scored(judge=judge_record(samples=3)),
        scored("b", judge=judge_record("mine", kind="command", model=None, tokens_out=None, cost_usd=None, cached=True)),
        CheckResult("rubric.c", Verdict.SKIPPED, reason="the judge failed: x", judge=judge_record(samples=0)),
    )
    built = build_run_report([result(*checks)], now=NOW)

    read = RunReport.model_validate_json(format_run_report(built))

    assert read == built
    (back,) = report_results(read)
    assert back.checks == checks


def test_the_text_of_a_report_has_the_lines_of_the_judges_after_it_was_read_back():
    results = [result(passed("a"), scored(judge=judge_record(cost_usd=0.1134, tokens_out=3744)))]

    text = format_results(report_results(build_run_report(results, now=NOW)))

    assert text.endswith("Judge sonnet: 1 rubric judged, $0.1134, 3,744 tokens out.")


def test_a_reader_ignores_what_it_does_not_know_of_a_judge():
    data = written(result(scored(judge=judge_record())))
    data["results"][0]["checks"][0]["judge"]["future"] = 1
    data["summary"]["judges"][0]["future"] = 1

    read = RunReport.model_validate(data)

    assert read.results[0].checks[0].judge.name == "sonnet" and read.summary.judges[0].rubrics == 1


def test_a_report_of_an_older_mcph_that_has_no_judges_reads_as_before():
    data = written(result(scored()))

    read = RunReport.model_validate(data)

    assert read.results[0].checks[0].judge is None and read.summary.judges is None
    assert report_results(read)[0].checks[0].judge is None


def test_the_schema_has_the_judge_of_a_check_and_the_judges_of_the_summary():
    schema = report_json_schema()

    assert "judge" in schema["$defs"]["CheckEntry"]["properties"] and "judges" in schema["$defs"]["Summary"]["properties"]
    assert set(schema["$defs"]["JudgeEntry"]["required"]) == {"name", "kind", "prompt_version", "samples", "cached"}
    assert set(schema["$defs"]["JudgeSummaryEntry"]["required"]) == {"name", "rubrics", "cached", "failed"}


# --- the mean score of a rubric in an outcome ----------------------------------------------------------------------------------------


def scored_runs(*per_run: list[CheckResult], **cell_options):
    """The runs of one task in one cell, each with these checks."""
    return [
        result(
            passed("a"),
            *checks,
            suite="order-cancellation",
            task="cancel-after-shipping",
            run=record(),
            cell=cell(suite="order-cancellation", **cell_options),
            repetition=Repetition(number, len(per_run), 1.0),
        )
        for number, checks in enumerate(per_run, start=1)
    ]


def test_an_outcome_says_the_mean_score_of_each_rubric_and_how_many_runs_were_scored():
    judge_failed = CheckResult("rubric.order-handling", Verdict.SKIPPED, reason="the judge failed: x")
    runs = scored_runs([scored(), scored("notes", NOTES)], [scored(grounded=NOT_MET), scored("notes", NOTES)], [judge_failed, scored("notes", NOTES)])

    (outcome,) = written(*runs)["outcomes"]

    assert outcome["scores"] == [
        {"rubric": "order-handling", "scored": 2, "mean": 0.75},
        {"rubric": "notes", "scored": 3, "mean": 1.0},
    ]


def test_the_mean_of_a_rubric_that_no_run_scored_is_left_out_and_the_count_says_why():
    judge_failed = CheckResult("rubric.order-handling", Verdict.SKIPPED, reason="the judge failed: x")

    (outcome,) = written(*scored_runs([judge_failed], [judge_failed]))["outcomes"]

    assert outcome["scores"] == [{"rubric": "order-handling", "scored": 0}]


def test_an_outcome_of_a_task_without_rubrics_and_one_whose_rubrics_were_left_off_have_no_scores():
    plain = written(*repeated([True, True]))
    left_off = written(*scored_runs([unjudged("order-handling")], [unjudged("order-handling")]))

    assert "scores" not in plain["outcomes"][0]
    assert "scores" not in left_off["outcomes"][0]


def test_the_mean_scores_read_back_into_what_they_were_and_the_text_of_the_grid_is_the_same():
    results = scored_runs([scored()], [scored(grounded=NOT_MET)])
    built = build_run_report(results, now=NOW)

    read = RunReport.model_validate_json(format_run_report(built))

    assert read == built
    assert (read.outcomes[0].scores[0].rubric, read.outcomes[0].scores[0].scored, read.outcomes[0].scores[0].mean) == ("order-handling", 2, 0.75)
    assert format_results(report_results(read)) == format_results(results)
    assert "Mean scores of each task of order-cancellation in each cell:" in format_results(results)


def test_a_reader_ignores_what_it_does_not_know_of_a_score():
    data = written(*scored_runs([scored()]))
    data["outcomes"][0]["scores"][0]["future"] = 1

    assert RunReport.model_validate(data).outcomes[0].scores[0].mean == 1.0


def test_a_report_of_an_older_mcph_that_has_no_scores_in_its_outcomes_reads_as_before():
    data = written(*repeated([True]))

    read = RunReport.model_validate(data)

    assert read.outcomes[0].scores is None


def test_the_schema_has_the_scores_of_an_outcome():
    schema = report_json_schema()

    assert "scores" in schema["$defs"]["OutcomeEntry"]["properties"]
    assert set(schema["$defs"]["ScoreEntry"]["required"]) == {"rubric", "scored"}
    assert "mean" in schema["$defs"]["ScoreEntry"]["properties"]
