"""Results of checks, built by hand, for the tests of what is written from them."""

from datetime import UTC, datetime

from mcph.eval import CheckResult, CheckSettings, Repetition, RunRecord, RunReport, Runner, TraceResult, Verdict, build_run_report
from mcph.eval.cell import Cell

STARTED = datetime(2026, 11, 30, 10, 15, 3, 422000, tzinfo=UTC)


def passed(check_id: str) -> CheckResult:
    return CheckResult(check_id, Verdict.PASS)


def failed(check_id: str, *problems: str) -> CheckResult:
    return CheckResult(check_id, Verdict.FAIL, problems=problems)


def skipped(check_id: str, reason: str) -> CheckResult:
    return CheckResult(check_id, Verdict.SKIPPED, reason=reason)


def off(check_id: str) -> CheckResult:
    return CheckResult(check_id, Verdict.OFF, reason="switched off in the suite")


def record(**fields) -> RunRecord:
    """How an agent was run, by default well: it exited with 0 and answered."""
    values = {
        "prompt": "Where is order 1042?",
        "command": ("agent", "{mcp_config}"),
        "exit_code": 0,
        "timed_out": False,
        "duration_ms": 1500.0,
        "answer": "It is in transit.",
        "problem": None,
    }
    return RunRecord(**{**values, **fields})


def cell(runner: str = "agent", target: str = "orders", model: str | None = None, suite: str = "s") -> Cell:
    """A cell of the matrix of a suite; the model is in its id the way a matrix puts it there."""
    parts = [runner, *([model] if model else []), target]
    return Cell(suite, runner, target, model, "/".join(parts), Runner(command=["agent", "{mcp_config}"]))


def result(
    *checks: CheckResult,
    path: str = "trace.jsonl",
    task: str | None = None,
    settings: CheckSettings | None = None,
    session_id: str = "20261130T101503Z-3f9a1c",
    started: datetime = STARTED,
    duration_ms: float = 240.0,
    run: RunRecord | None = None,
    suite: str | None = None,
    cell: Cell | None = None,
    repetition: Repetition | None = None,
) -> TraceResult:
    """What the checks made of a trace. A result that has a cell is a run of mcph: it is the only run of its
    task, unless ``repetition`` says another."""
    return TraceResult(
        path=path,
        session_id=session_id,
        started=started,
        duration_ms=duration_ms,
        task=task,
        settings=settings or CheckSettings(),
        checks=tuple(checks),
        run=run,
        suite=suite,
        cell=cell,
        repetition=repetition or (Repetition(1, 1, 1.0) if cell is not None else None),
    )


def runs(
    passes: list[bool],
    *,
    runner: str = "sonnet",
    model: str | None = None,
    task: str = "cancel-after-shipping",
    suite: str = "order-cancellation",
    required: float = 1.0,
    check: str = "expect_tools",
    problem: str = "orders.cancel_order was not called",
) -> list[TraceResult]:
    """The runs of a task in a cell, one for each of ``passes``, as ``mcph eval`` makes them: a run that does
    not pass has a failed check of the id ``check`` with two problems, the first being ``problem``."""
    return [
        result(
            passed("agent_finished"),
            passed(check) if ok else failed(check, problem, "and another"),
            suite=suite,
            task=task,
            run=record(),
            cell=cell(runner, model=model, suite=suite),
            repetition=Repetition(number, len(passes), required),
        )
        for number, ok in enumerate(passes, start=1)
    ]


def report_of(*groups: list[TraceResult], now: datetime | None = None, version: str | None = None) -> RunReport:
    """The report that ``mcph eval`` writes for these runs (a list each), made at ``now``, by mcph ``version``."""
    report = build_run_report([run for group in groups for run in group], now=now)
    if version is not None:
        report.mcph_version = version
    return report


def varied_results() -> list[TraceResult]:
    """Results that differ in everything the text of ``mcph eval`` shows: repeated runs that passed and failed
    in two cells, a run that was stopped (with its turns and cost), checks that are skipped and off, a check
    with more problems than are written out, a long answer, settings that are not the defaults, a suite with
    several cells (a model, the gateway), and recorded traces (with and without a task)."""
    stopped = record(timed_out=True, exit_code=None, answer=None, agent={"turns": 3, "cost_usd": 0.0421})
    settings = CheckSettings(latency_under=2000, no_repeats=5, allow_tool_errors=["orders.cancel_order"])
    return [
        *runs([True, False, True], runner="sonnet", required=0.6),
        *runs([True] * 5, runner="haiku"),
        *runs([True], suite="order-tracking", task="where-is-my-order", runner="haiku"),
        result(
            passed("expect_tools"),
            skipped("answer", "the agent gave no answer"),
            off("latency_under"),
            suite="order-tracking",
            task="slow",
            run=stopped,
            cell=cell("claude", model="haiku", target="gateway", suite="order-tracking"),
            settings=settings,
            path=".mcph/traces/20261202T090007Z-slow.jsonl",
        ),
        result(
            failed("no_tool_errors", *[f"seq {n}  orders.get_order {{}}: tool error" for n in range(14)]),
            suite="order-tracking",
            task="many-problems",
            run=record(answer="word " * 100, agent={"turns": 12, "cost_usd": 0.5}),
            cell=cell("agent", suite="order-tracking"),
        ),
        result(passed("a"), failed("forbid_tools", "seq 4  orders.cancel_order {}: this tool must not be called"), task="recorded", path="trace-1.jsonl"),
        result(passed("session_complete"), off("latency_under"), path="trace-2.jsonl"),
    ]
