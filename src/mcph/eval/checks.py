"""The checks of ``mcph eval``: what a trace is held against, and what each check finds in it.

A check looks at what a trace says (:class:`~mcph.trace.Analysis`) and returns one message for each
problem it finds, or nothing when all is well. It may raise :class:`SkipCheck` when the trace does not
have what it needs: a check that cannot be answered is skipped, with the reason, and never passed.

The **session checks** need no task and work on any trace. The **task checks** come from a task of a
suite file and are only run for the ones the task gives. A **rubric** that a task names is a check too
(``rubric.<name>``), which also has a score (``mcph.eval.score``) that a judge's answers make (``mcph.eval.judging``).
"""

from __future__ import annotations

import inspect
import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from fnmatch import fnmatchcase
from typing import Any, Protocol

from jsonschema import validators
from jsonschema.exceptions import best_match

from mcph.eval.record import RunRecord
from mcph.eval.rubric import ResolvedRubric, RubricOrigin
from mcph.eval.suite import CheckSettings, EvalError, Task
from mcph.trace import Analysis, Call
from mcph.trace.text import (
    CLIP,
    call_label,
    call_outcome,
    call_text,
    clip,
    format_ms,
    format_size,
    plural,
    seq_list,
)

_FEW = 8
"""How many tool names are listed as a hint."""

EVAL_CHECK_ATTRIBUTE = "__mcph_eval_check__"

_RULE_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]*\.[a-z0-9][a-z0-9_]*")


@dataclass(frozen=True)
class EvalCheck:
    """A custom deterministic eval check defined in a pack."""

    id: str
    description: str
    check: Callable[..., Any]


def eval_check(
    *,
    id: str,
    description: str = "",
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Mark a function as a custom eval check hook for packs.

    The function takes a session trace (:class:`~mcph.trace.SessionTrace` or
    :class:`~mcph.trace.Analysis`) or :class:`Subject` and returns a :class:`CheckResult`,
    a list of problem strings, a bool, or raises :class:`SkipCheck`.
    """
    if not _RULE_ID_RE.fullmatch(id):
        raise ValueError(
            f"check id {id!r} must look like 'namespace.name': lowercase letters, "
            "digits and '_' (and '-' in the namespace)"
        )

    def decorate(function: Callable[..., Any]) -> Callable[..., Any]:
        if hasattr(function, EVAL_CHECK_ATTRIBUTE):
            raise ValueError(f"{function.__name__} is already an eval check")
        eval_check_obj = EvalCheck(id=id, description=description, check=function)
        setattr(function, EVAL_CHECK_ATTRIBUTE, eval_check_obj)
        return function

    return decorate



class Verdict(StrEnum):
    """What a check made of a trace."""

    PASS = "pass"
    FAIL = "fail"
    SKIPPED = "skipped"
    """The trace does not have what the check needs; ``reason`` says what is missing."""
    OFF = "off"
    """The check is switched off in the suite."""


class CriterionVerdict(StrEnum):
    """What became of one criterion of a rubric."""

    MET = "met"
    NOT_MET = "not_met"
    CANNOT_TELL = "cannot_tell"
    """The judge could not decide from the session; the criterion is left out of the score."""
    SKIPPED = "skipped"
    """mcph did not ask: something the criterion needs is missing; ``reason`` says what."""


@dataclass(frozen=True)
class CriterionResult:
    """One criterion of a rubric, as it was answered."""

    id: str
    weight: float
    verdict: CriterionVerdict
    required: bool = False
    evidence: str = ""
    """What the judge wrote for its answer."""
    reason: str = ""
    """Why a criterion was skipped."""


@dataclass(frozen=True)
class JudgeRecord:
    """Who judged a rubric, and what it took."""

    name: str
    """The name of the judge in ``eval: judges:``."""
    kind: str
    """``claude``, ``codex`` or ``command``."""
    model: str | None
    """The model, as the judge said it was (``claude`` says), else the one the judge was set to; ``None``: not known."""
    prompt_version: int
    """The version of the wording that mcph gave the judge (``mcph.eval.judge_request.PROMPT_VERSION``)."""
    samples: int
    """How many answers the verdicts are made of (``samples`` of the judge, fewer if some failed)."""
    tokens_out: int | None
    """What the judge reported to have written, over its answers that were asked now; ``None``: not reported."""
    cost_usd: float | None
    """What the judge reported to have cost, over its answers that were asked now; ``None``: not reported (``codex`` and a
    command do not say)."""
    cached: bool
    """No judgment was asked for this: the answer was known from the cache, or from an identical request of this run."""


@dataclass(frozen=True, init=False)
class CheckResult:
    id: str
    verdict: Verdict
    problems: tuple[str, ...]
    """What a failed check found, one message each."""
    reason: str
    """Why a check was skipped."""
    score: float | None
    """For a rubric that was answered: the weight of the criteria that were met, as a share of the weight of
    those that were answered."""
    threshold: float | None
    """For a rubric: the share of the weight that had to be met, if it asked for one."""
    criteria: tuple[CriterionResult, ...]
    """For a rubric that was answered: how each of its criteria ended."""
    rubric: RubricOrigin | None
    """For a rubric: which rubric it is the result of (its hash, and its pack when it is a pack's), also when it was
    left off with ``--no-judge``."""
    judge: JudgeRecord | None
    """For a rubric that a judge was asked about, or failed to answer: who judged it, and what it took."""

    def __init__(
        self,
        id: str = "",
        verdict: Verdict | None = None,
        problems: tuple[str, ...] | list[str] = (),
        reason: str = "",
        score: float | None = None,
        threshold: float | None = None,
        criteria: tuple[CriterionResult, ...] | list[CriterionResult] = (),
        rubric: RubricOrigin | None = None,
        judge: JudgeRecord | None = None,
        *,
        passed: bool | None = None,
        message: str | None = None,
    ) -> None:
        if passed is not None:
            if verdict is None:
                verdict = Verdict.PASS if passed else Verdict.FAIL
            if message and not problems:
                problems = (message,)
        elif verdict is None:
            verdict = Verdict.PASS
        if isinstance(problems, list):
            problems = tuple(problems)
        if isinstance(criteria, list):
            criteria = tuple(criteria)
        object.__setattr__(self, "id", id)
        object.__setattr__(self, "verdict", verdict)
        object.__setattr__(self, "problems", problems)
        object.__setattr__(self, "reason", reason)
        object.__setattr__(self, "score", score)
        object.__setattr__(self, "threshold", threshold)
        object.__setattr__(self, "criteria", criteria)
        object.__setattr__(self, "rubric", rubric)
        object.__setattr__(self, "judge", judge)


class SkipCheck(Exception):
    """Raised by a check that cannot be answered from this trace; the message says why."""


@dataclass(frozen=True)
class Subject:
    """What is checked: what a trace says, and what the agent answered, when that is known."""

    analysis: Analysis
    answer: str | None = None
    """The final text of the agent. A recorded trace has none: it is not part of the traffic."""
    run: RunRecord | None = None
    """How the agent was run, when it was run for this (and the trace is not a recording)."""

    @property
    def calls(self) -> tuple[Call, ...]:
        return self.analysis.calls

    @property
    def tool_calls(self) -> tuple[Call, ...]:
        return self.analysis.calls

    @property
    def tools(self) -> tuple[Any, ...]:
        return self.analysis.tools



class _Named(Protocol):
    @property
    def ref(self) -> str: ...

    @property
    def tool(self) -> str: ...


def matches(item: _Named, pattern: str) -> bool:
    """Whether a call (or an offered tool) is the one that ``pattern`` names.

    A pattern is ``server.tool``, or just ``tool`` for that tool on any server, and may have ``*`` and ``?``.
    A server has no dot in its name, so the first dot separates the two.
    """
    return fnmatchcase(item.ref, pattern) or fnmatchcase(item.tool, pattern)


# --- the session checks -----------------------------------------------------------------------------------


def _no_tool_errors(subject: Subject, settings: CheckSettings) -> list[str]:
    failed = [call for call in subject.analysis.calls if call.outcome != "ok"]
    allowed = settings.allow_tool_errors
    if isinstance(allowed, int):  # a number of calls may fail, whatever they are for
        if len(failed) <= allowed:
            return []
        summary = [f"{plural(len(failed), 'call')} failed, at most {allowed} allowed"]
    else:
        failed = [call for call in failed if not any(matches(call, pattern) for pattern in allowed)]
        summary = []
    return summary + [f"{call_label(call)}: {_how_it_failed(call)}" for call in failed]


def _how_it_failed(call: Call) -> str:
    return f"{call_outcome(call)}: {clip(call.text, 80)}" if call.text else call_outcome(call)


def _args_match_schema(subject: Subject, settings: CheckSettings) -> list[str]:
    analysis = subject.analysis
    if not analysis.calls:
        return []
    if not analysis.tools:
        raise SkipCheck("the client never listed the tools, so there is no schema to check the arguments against")
    listed = [call for call in analysis.calls if call.definition is not None]
    if not listed:
        raise SkipCheck("none of the calls was to a tool that the client had been offered")

    problems: list[str] = []
    unusable: set[str] = set()
    for call in listed:
        assert call.definition is not None
        try:
            error = _first_error(call.definition.input_schema, call.arguments)
        except Exception as exc:  # noqa: BLE001 - a server's schema can fail a validator in many ways
            if call.definition.ref not in unusable:
                unusable.add(call.definition.ref)
                problems.append(
                    f"{call.definition.ref}: its input schema cannot be used to check arguments ({clip(str(exc), 100)})"
                )
            continue
        if error is not None:
            problems.append(f"{call_label(call)}: {error}")
    return problems


def _first_error(schema: dict[str, Any], arguments: Any) -> str | None:
    """The most telling thing that is wrong with ``arguments`` for ``schema``, or ``None`` if it fits."""
    validator = validators.validator_for(schema, default=validators.Draft202012Validator)
    validator.check_schema(schema)
    error = best_match(validator(schema).iter_errors(arguments))
    if error is None:
        return None
    where = ".".join(str(part) for part in error.absolute_path)
    return clip(f"{where}: {error.message}" if where else error.message, 160)


def _no_unknown_tools(subject: Subject, settings: CheckSettings) -> list[str]:
    analysis = subject.analysis
    if not analysis.calls:
        return []
    if not analysis.tools:
        raise SkipCheck("the client never listed the tools")
    return [
        f"{call_label(call)}: the client had not been offered this tool"
        for call in analysis.calls
        if call.definition is None
    ]


def _no_repeats(subject: Subject, settings: CheckSettings) -> list[str]:
    limit = settings.no_repeats
    assert limit is not None
    same: dict[tuple[str, str], list[Call]] = {}
    for call in subject.analysis.calls:
        same.setdefault((call.ref, _arguments_key(call.arguments)), []).append(call)
    return [
        f"{call_text(calls[0])} was called {len(calls)} times (seq {seq_list(call.seq for call in calls)}), "
        f"at most {limit} allowed"
        for calls in same.values()
        if len(calls) > limit
    ]


def _arguments_key(arguments: Any) -> str:
    return json.dumps(arguments, sort_keys=True, ensure_ascii=False)


def _latency_under(subject: Subject, settings: CheckSettings) -> list[str]:
    limit = settings.latency_under
    assert limit is not None
    calls = subject.analysis.calls
    if calls and all(call.latency_ms is None for call in calls):
        raise SkipCheck("no call was answered, so there is no time to measure")
    return [
        f"{call_label(call)}: the answer took {format_ms(call.latency_ms)}, at most {format_ms(limit)} allowed"
        for call in calls
        if call.latency_ms is not None and call.latency_ms > limit
    ]


def _response_size_under(subject: Subject, settings: CheckSettings) -> list[str]:
    limit = settings.response_size_under
    assert limit is not None
    calls = subject.analysis.calls
    if calls and all(call.response_bytes is None for call in calls):
        raise SkipCheck("no call was answered, so there is no answer to measure")
    return [
        f"{call_label(call)}: the answer was {format_size(call.response_bytes)}, at most {format_size(limit)} allowed"
        for call in calls
        if call.response_bytes is not None and call.response_bytes > limit
    ]


def _session_complete(subject: Subject, settings: CheckSettings) -> list[str]:
    analysis = subject.analysis
    problems = [] if analysis.complete else ["the trace has no session_end: it was cut short"]
    return problems + [f"the structure of the trace is not sound: {problem}" for problem in analysis.structure]


def _valid_frames(subject: Subject, settings: CheckSettings) -> list[str]:
    invalid = subject.analysis.invalid
    if not invalid:
        return []
    return [
        f"{plural(len(invalid), 'frame')} not JSON-RPC (seq {seq_list(invalid)}): "
        "a server that writes log lines to its standard output does this"
    ]


@dataclass(frozen=True)
class SessionCheck:
    id: str
    check: Callable[[Subject, CheckSettings], list[str]]
    on: Callable[[CheckSettings], bool]
    """Whether the settings have the check switched on."""


SESSION_CHECKS: tuple[SessionCheck, ...] = (
    SessionCheck("no_tool_errors", _no_tool_errors, lambda s: s.no_tool_errors),
    SessionCheck("args_match_schema", _args_match_schema, lambda s: s.args_match_schema),
    SessionCheck("no_unknown_tools", _no_unknown_tools, lambda s: s.no_unknown_tools),
    SessionCheck("no_repeats", _no_repeats, lambda s: s.no_repeats is not None),
    SessionCheck("latency_under", _latency_under, lambda s: s.latency_under is not None),
    SessionCheck("response_size_under", _response_size_under, lambda s: s.response_size_under is not None),
    SessionCheck("session_complete", _session_complete, lambda s: s.session_complete),
    SessionCheck("valid_frames", _valid_frames, lambda s: s.valid_frames),
)


# --- the task checks ------------------------------------------------------------------------------------------


def _expect_tools(subject: Subject, task: Task) -> list[str]:
    calls = subject.analysis.calls
    return [
        f"{pattern} was not called{_hint(pattern, subject.analysis)}"
        for pattern in task.expect_tools
        if not any(matches(call, pattern) for call in calls)
    ]


def _hint(pattern: str, analysis: Analysis) -> str:
    """For a tool that was not called: that no tool of the trace is called like that, if so."""
    if not analysis.tools or any(matches(tool, pattern) for tool in analysis.tools):
        return ""
    names = [tool.ref for tool in analysis.tools]
    listed = ", ".join(names[:_FEW]) + (", ..." if len(names) > _FEW else "")
    return f" (no tool of this trace is called like that; it has {listed})"


def _expect_sequence(subject: Subject, task: Task) -> list[str]:
    wanted = task.expect_sequence
    position = 0
    for call in subject.analysis.calls:
        if position < len(wanted) and matches(call, wanted[position]):
            position += 1
    if position == len(wanted):
        return []
    order = ", ".join(wanted)
    if position == 0:
        return [f"{wanted[0]} was not called, so the order {order} was not seen"]
    return [f"{wanted[position]} was not called after {wanted[position - 1]}, so the order {order} was not seen"]


def _forbid_tools(subject: Subject, task: Task) -> list[str]:
    return [
        f"{call_label(call)}: this tool must not be called"
        for call in subject.analysis.calls
        if any(matches(call, pattern) for pattern in task.forbid_tools)
    ]


def _max_tool_calls(subject: Subject, task: Task) -> list[str]:
    limit = task.max_tool_calls
    assert limit is not None
    count = len(subject.analysis.calls)
    return [f"{plural(count, 'tool call')}, at most {limit} allowed"] if count > limit else []


def _expect_args(subject: Subject, task: Task) -> list[str]:
    problems = []
    for expected in task.expect_args:
        wanted = _json(expected.args)
        made = [call for call in subject.analysis.calls if matches(call, expected.tool)]
        if not made:
            problems.append(f"{expected.tool} was not called, so it was not called with {wanted}")
        elif not any(_contains(call.arguments, expected.args) for call in made):
            had = "; ".join(_json(call.arguments) for call in made[:3]) + ("; ..." if len(made) > 3 else "")
            problems.append(f"no call to {expected.tool} had the arguments {wanted} (it was called with {had})")
    return problems


def _json(value: Any) -> str:
    return clip(json.dumps(value, ensure_ascii=False, separators=(",", ":")), CLIP)


def _contains(actual: Any, expected: Any) -> bool:
    """Whether ``actual`` has everything in ``expected``: an object may have more keys, at every level."""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and _contains(actual[key], value) for key, value in expected.items()
        )
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(actual) == len(expected)
            and all(_contains(a, e) for a, e in zip(actual, expected, strict=True))
        )
    if isinstance(expected, bool) or isinstance(actual, bool):  # true is not 1
        return actual is expected
    return actual == expected


def _answer(subject: Subject, task: Task) -> list[str]:
    expected = task.answer
    assert expected is not None
    if subject.answer is None:
        if subject.run is not None:
            raise SkipCheck("the agent gave no answer")
        raise SkipCheck("a recorded trace has no answer: the final text of the agent is not part of the traffic")
    text = subject.answer.strip()
    problems = []
    if expected.equals is not None and text != expected.equals.strip():
        problems.append(f"the answer is not {clip(expected.equals, CLIP)!r}: it is {clip(text, CLIP)!r}")
    problems += [
        f"the answer does not contain {needle!r}: it is {clip(text, CLIP)!r}"
        for needle in expected.contains
        if needle.casefold() not in text.casefold()
    ]
    if expected.matches is not None and not re.search(expected.matches, text):
        problems.append(f"the answer does not match {expected.matches!r}: it is {clip(text, CLIP)!r}")
    return problems


@dataclass(frozen=True)
class TaskCheck:
    id: str
    check: Callable[[Subject, Task], list[str]]
    given: Callable[[Task], bool]
    """Whether the task asks for the check."""


TASK_CHECKS: tuple[TaskCheck, ...] = (
    TaskCheck("expect_tools", _expect_tools, lambda t: bool(t.expect_tools)),
    TaskCheck("expect_sequence", _expect_sequence, lambda t: bool(t.expect_sequence)),
    TaskCheck("forbid_tools", _forbid_tools, lambda t: bool(t.forbid_tools)),
    TaskCheck("max_tool_calls", _max_tool_calls, lambda t: t.max_tool_calls is not None),
    TaskCheck("expect_args", _expect_args, lambda t: bool(t.expect_args)),
    TaskCheck("answer", _answer, lambda t: t.answer is not None),
)


# --- running them ---------------------------------------------------------------------------------------------------


def _agent_finished(subject: Subject) -> list[str]:
    run = subject.run
    assert run is not None
    if run.problem is None:
        return []
    return [run.problem, *([f"the end of its standard error: {clip(run.stderr_tail, 300)}"] if run.stderr_tail else [])]


NO_JUDGE = "not judged: --no-judge"
"""Why a rubric that was left off is off."""


RUBRIC_PREFIX = "rubric."


def rubric_id(name: str) -> str:
    """The id of the check that stands for the rubric of that name: ``rubric.order-handling``."""
    return f"{RUBRIC_PREFIX}{name}"


def rubric_name(check_id: str) -> str | None:
    """The name of the rubric that the check of that id stands for (``order-handling``), or ``None`` for a check that is no rubric's."""
    return check_id.removeprefix(RUBRIC_PREFIX) if check_id.startswith(RUBRIC_PREFIX) else None


_FEW_TASKS = 5
"""How many tasks that need a judge are named in the error about it; the rest are counted."""


def require_judge(places: Iterable[tuple[str | None, Task]], judges: Iterable[str] = (), *, config: bool = True) -> None:
    """Raise :class:`EvalError` when a task, each with the suite it is of (when it is known), names a rubric.

    This is for the tasks that have no judge to answer their rubrics: what the error says to do depends on ``judges``
    (the names of the judges of ``mcph.yaml``, if any) and on whether there is an ``mcph.yaml`` at all (``config``).
    """
    needing = [
        f"{f'{suite}:' if suite else ''}{task.id} ({', '.join(task.rubrics)})" for suite, task in places if task.rubrics
    ]
    if not needing:
        return
    shown = ", ".join(needing[:_FEW_TASKS]) + (f" and {len(needing) - _FEW_TASKS} more" if len(needing) > _FEW_TASKS else "")
    known = list(judges)
    if not config:
        what = "There is no mcph.yaml to name a judge in: the judges go under `eval:` in it, as `judges:` and `judge:`."
    elif known:
        what = f"Name one with --judge, or set the default in `eval: judge:` of mcph.yaml (the judges are: {', '.join(known)})."
    else:
        what = (
            "Add one under `eval:` in mcph.yaml, for example `judges: {sonnet: {preset: claude, model: sonnet}}` "
            "and `judge: sonnet`."
        )
    raise EvalError(f"rubrics need a judge to answer them, and none is chosen: {shown}. {what} Or run with --no-judge to leave the rubrics off.")


def run_checks(
    subject: Subject,
    settings: CheckSettings,
    task: Task | None = None,
    *,
    no_judge: bool = False,
    rubrics: Mapping[str, ResolvedRubric] | None = None,
    scored: Mapping[str, CheckResult] | None = None,
    custom_checks: Mapping[str, EvalCheck] | None = None,
) -> list[CheckResult]:
    """Hold a trace against the checks: first ``agent_finished`` when the agent was run for it, then
    those of the ``task``, then the session checks, then the rubrics of the task.

    A task check the task does not ask for is not listed; a session check that the settings switch
    off is listed as off. A rubric is off with ``no_judge``; without it, ``scored`` has the result of
    each rubric of the task, by the name the task gives it (``mcph.eval.judging`` makes them), and a task that
    names a rubric that is not in it is refused (:func:`require_judge`). ``rubrics`` has the rubrics that the
    task names, found (``Suite.rubrics_of``): the check of one that is off says which one it is the result of.
    """
    results: list[CheckResult] = []
    if subject.run is not None:
        if settings.agent_finished:
            results.append(_run("agent_finished", lambda sub, _: _agent_finished(sub), subject, None))
        else:
            results.append(CheckResult("agent_finished", Verdict.OFF, reason="switched off in the suite"))
    if task is not None:
        results += [_run(check.id, check.check, subject, task) for check in TASK_CHECKS if check.given(task)]
        if task.custom_checks:
            loaded_checks = custom_checks or {}
            for check_id in task.custom_checks:
                if check_id in loaded_checks:
                    results.append(_run_custom_check(loaded_checks[check_id], subject))
                else:
                    results.append(
                        CheckResult(check_id, Verdict.SKIPPED, reason=f"custom check {check_id!r} not loaded")
                    )
    for session in SESSION_CHECKS:
        if session.on(settings):
            results.append(_run(session.id, session.check, subject, settings))
        else:
            results.append(CheckResult(session.id, Verdict.OFF, reason="switched off in the suite"))
    task_rubrics = [
        name for name in (task.rubrics if task else []) if custom_checks is None or name not in custom_checks
    ]
    if task_rubrics:
        found = rubrics or {}
        if no_judge:
            results += [
                CheckResult(
                    rubric_id(name), Verdict.OFF, reason=NO_JUDGE, rubric=found[name].origin if name in found else None
                )
                for name in task_rubrics
            ]
        else:
            answered = scored or {}
            if any(name not in answered for name in task_rubrics):
                require_judge([(None, task)])
            results += [answered[name] for name in task_rubrics]
    return results


def _run_custom_check(eval_check_obj: EvalCheck, subject: Subject) -> CheckResult:
    try:
        sig = inspect.signature(eval_check_obj.check)
        params = list(sig.parameters.values())
        if params and params[0].name in ("subject",):
            out = eval_check_obj.check(subject)
        else:
            out = eval_check_obj.check(subject.analysis)
    except SkipCheck as skip:
        return CheckResult(eval_check_obj.id, Verdict.SKIPPED, reason=str(skip))
    except Exception as exc:
        return CheckResult(
            eval_check_obj.id,
            Verdict.FAIL,
            problems=(f"the check failed: {type(exc).__name__}: {exc}",),
        )

    if isinstance(out, CheckResult):
        if not out.id:
            object.__setattr__(out, "id", eval_check_obj.id)
        return out
    if isinstance(out, bool):
        return CheckResult(
            eval_check_obj.id,
            Verdict.PASS if out else Verdict.FAIL,
            problems=() if out else ("check failed",),
        )
    if isinstance(out, (list, tuple)):
        problems = tuple(out)
        return CheckResult(
            eval_check_obj.id,
            Verdict.FAIL if problems else Verdict.PASS,
            problems=problems,
        )
    if out is None:
        return CheckResult(eval_check_obj.id, Verdict.PASS)
    if isinstance(out, str):
        return CheckResult(eval_check_obj.id, Verdict.FAIL, problems=(out,))
    return CheckResult(eval_check_obj.id, Verdict.PASS)



def _run(check_id: str, check: Callable[[Subject, Any], Iterable[str]], subject: Subject, what: Any) -> CheckResult:
    try:
        problems = tuple(check(subject, what))
    except SkipCheck as skip:
        return CheckResult(check_id, Verdict.SKIPPED, reason=str(skip))
    return CheckResult(check_id, Verdict.FAIL if problems else Verdict.PASS, problems=problems)
