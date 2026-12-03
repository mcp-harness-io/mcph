"""Results of checks, built by hand, for the tests of what is written from them."""

from datetime import UTC, datetime

from mcph.eval import (
    CheckResult,
    CheckSettings,
    CriterionVerdict,
    JudgeRecord,
    Judgment,
    Need,
    Repetition,
    Rubric,
    RubricOrigin,
    RunRecord,
    RunReport,
    Runner,
    TraceResult,
    Verdict,
    build_run_report,
    rubric_hash,
    score_rubric,
)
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


ORDER_HANDLING = Rubric.model_validate(
    {
        "threshold": 0.7,
        "criteria": [
            {"id": "states_outcome", "weight": 2, "needs": ["answer"], "question": "Does the final answer say whether the order was cancelled?"},
            {"id": "grounded", "weight": 4, "required": True, "needs": ["answer"], "question": "Is every statement of the answer stated by a tool result?"},
            {"id": "reads_before_writes", "weight": 2, "question": "Did the agent look the order up before it tried to change it?"},
        ],
    }
)
"""A rubric with a threshold and a required criterion: weights 2, 4 and 2."""

NOTES = Rubric.model_validate(
    {"criteria": [{"id": "polite", "question": "Is the answer polite?"}, {"id": "short", "question": "Is the answer short?"}]}
)
"""A rubric that only measures: no threshold, nothing required."""

OF_THE_FILE = RubricOrigin(rubric_hash(ORDER_HANDLING))
"""Where a rubric of a suite file is from: no pack."""

OF_A_PACK = RubricOrigin(rubric_hash(NOTES), "acme", "1.2.0")
"""Where a rubric that the pack ``acme`` provides is from."""


def judge_record(
    name: str = "sonnet",
    *,
    kind: str = "claude",
    model: str | None = "claude-sonnet-5-5",
    samples: int = 1,
    tokens_out: int | None = 100,
    cost_usd: float | None = 0.01,
    cached: bool = False,
) -> JudgeRecord:
    """Who judged a rubric: by default the judge ``sonnet`` asked once, which wrote 100 tokens and cost a cent."""
    return JudgeRecord(name, kind, model, 1, samples, tokens_out, cost_usd, cached)


def scored(
    name: str = "order-handling",
    rubric: Rubric = ORDER_HANDLING,
    missing: dict[Need, str] | None = None,
    origin: RubricOrigin | None = None,
    judge: JudgeRecord | None = None,
    **verdicts: CriterionVerdict,
) -> CheckResult:
    """The check of ``rubric`` as a judge's verdicts make it: each criterion that is asked is met unless ``verdicts``
    says another, and its evidence is ``evidence for <id>``. ``origin`` says which rubric it is and ``judge`` who judged it."""
    missing = missing or {}
    judgments = {
        criterion.id: Judgment(verdicts.get(criterion.id, CriterionVerdict.MET), f"evidence for {criterion.id}")
        for criterion in rubric.criteria
        if not any(need in missing for need in criterion.needs)
    }
    return score_rubric(name, rubric, judgments, missing, origin, judge)


def unjudged(name: str, origin: RubricOrigin | None = None) -> CheckResult:
    """A rubric that ``--no-judge`` left off."""
    return CheckResult(f"rubric.{name}", Verdict.OFF, reason="not judged: --no-judge", rubric=origin)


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


SONNET = judge_record()
"""The judge ``sonnet``, as ``judge_record`` makes it."""


def judge_failed(name: str = "order-handling", origin: RubricOrigin | None = None, judge: JudgeRecord | None = None) -> CheckResult:
    """A rubric whose judge gave no answer: skipped, with the reason."""
    return CheckResult(f"rubric.{name}", Verdict.SKIPPED, reason="the judge failed: it did not answer in time", rubric=origin, judge=judge)


def scored_runs(
    per_run: list[dict | None],
    *,
    runner: str = "sonnet",
    task: str = "cancel-after-shipping",
    suite: str = "order-cancellation",
    rubric: str = "order-handling",
    judge: JudgeRecord | list[JudgeRecord | None] | None = SONNET,
    origin: RubricOrigin | list[RubricOrigin] = OF_THE_FILE,
    checks: tuple[CheckResult, ...] = (),
    required: float = 1.0,
) -> list[TraceResult]:
    """The runs of a task in a cell, each with a rubric (``order-handling``, the one of ``scored``): ``per_run`` has, for each
    run, the verdicts that are not ``met``, and a run whose dict is ``None`` has the rubric skipped, as if its judge had failed.
    ``judge`` and ``origin`` are those of every run, or a list with one for each (a judge that is ``None`` is not recorded)."""
    judges = judge if isinstance(judge, list) else [judge] * len(per_run)
    origins = origin if isinstance(origin, list) else [origin] * len(per_run)
    return [
        result(
            passed("agent_finished"),
            *checks,
            judge_failed(rubric, origins[number - 1], judges[number - 1])
            if verdicts is None
            else scored(rubric, origin=origins[number - 1], judge=judges[number - 1], **verdicts),
            suite=suite,
            task=task,
            run=record(),
            cell=cell(runner, suite=suite),
            repetition=Repetition(number, len(per_run), required),
        )
        for number, verdicts in enumerate(per_run, start=1)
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
    several cells (a model, the gateway), recorded traces (with and without a task), and rubrics: one that passed,
    one that failed, one that only measures, one with criteria that were left out, one that was skipped, and one
    that was left off."""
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
            scored(missing={Need.ANSWER: "the agent gave no answer"}),
            suite="order-tracking",
            task="slow",
            run=stopped,
            cell=cell("claude", model="haiku", target="gateway", suite="order-tracking"),
            settings=settings,
            path=".mcph/traces/20261202T090007Z-slow.jsonl",
        ),
        result(
            failed("no_tool_errors", *[f"seq {n}  orders.get_order {{}}: tool error" for n in range(14)]),
            scored(states_outcome=CriterionVerdict.CANNOT_TELL),
            suite="order-tracking",
            task="many-problems",
            run=record(answer="word " * 100, agent={"turns": 12, "cost_usd": 0.5}),
            cell=cell("agent", suite="order-tracking"),
        ),
        result(
            passed("a"),
            failed("forbid_tools", "seq 4  orders.cancel_order {}: this tool must not be called"),
            scored(grounded=CriterionVerdict.NOT_MET, reads_before_writes=CriterionVerdict.NOT_MET),
            task="recorded",
            path="trace-1.jsonl",
        ),
        result(
            passed("session_complete"),
            off("latency_under"),
            scored(),
            scored("notes", NOTES, polite=CriterionVerdict.NOT_MET),
            unjudged("tone"),
            path="trace-2.jsonl",
        ),
    ]
