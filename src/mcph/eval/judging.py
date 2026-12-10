"""Judging the rubrics of the runs: a phase of its own, after the runs, that turns the answers of a judge into checks.

``mcph eval`` makes every run first. Then, for each run whose task names rubrics, a request is built for each rubric
(``mcph.eval.judge_request``), and all of them are judged together, so that

* a request that is the same as another (the same run twice, or the same rubric on the same material) is asked once;
* an answer that is in the cache (``mcph.eval.judge_cache``) is not asked at all;
* the rest are asked of the judge, ``concurrency`` at a time (``mcph.eval.judge_backend``), as many times as its
  ``samples`` say;
* an answer that is not valid (``mcph.eval.judge_answer``) is asked for once more, with what was wrong with it, and a
  judge that fails again, or times out, or exits with an error, leaves the rubric skipped with the reason: a judge that
  cannot judge is no regression of the server;
* what is left are the judgments, and ``mcph.eval.score`` makes the check of each rubric of them.

A judge that has more tools than it may stops it all (:class:`~mcph.eval.agent.SandboxViolation`).
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from mcph.eval.checks import CheckResult, CriterionVerdict, JudgeRecord, Subject
from mcph.eval.config import EvalConfig, SuiteConfig
from mcph.eval.http_judge import (
    anthropic_batch_submit,
    default_url_for,
    openai_batch_submit,
    resolve_api_key,
)
from mcph.eval.judge import Judge
if TYPE_CHECKING:
    from mcph.config import Config
    from mcph.eval.json_report import BatchEntry, RunReport
from mcph.eval.judge_answer import AnswerError, parse_answer, vote
from mcph.eval.judge_backend import Ask, Backend, Reply, backend_for
from mcph.eval.judge_cache import JudgeCache, Kept, cache_key
from mcph.eval.judge_request import PROMPT_VERSION, Request, RequestError, build_request
from mcph.eval.rubric import Need, ResolvedRubric
from mcph.eval.score import Judgment, missing_material, score_rubric, unjudged
from mcph.eval.suite import EvalError, Task
from mcph.trace.text import plural

_AGAIN = "\n\nYour previous answer was not valid: {error}.\nAnswer again, with the JSON object only.\n"
"""What is added to the prompt when a judge is asked again."""


@dataclass(frozen=True)
class Chosen:
    """The judge that a suite is judged by: its name in ``eval: judges:``, and how it is set."""

    name: str
    judge: Judge


def choose_judge(config: Config | EvalConfig, option: str | None = None, suite: SuiteConfig | None = None) -> Chosen | None:
    """The judge for ``suite``: the one the command line names, else the one the suite names, else the default of ``eval``.

    ``None`` when none of them is set. Raises :class:`EvalError` when the one that is named is not among ``judges``.
    """
    eval_config = config.eval if hasattr(config, "eval") else config
    name = option or (suite.judge if suite is not None else None) or eval_config.judge
    if name is None:
        return None
    available = config.judges() if hasattr(config, "judges") and callable(config.judges) else eval_config.judges
    if name not in available:
        where = "`agents:` or `eval: judges:`" if hasattr(config, "agents") else "`eval: judges:`"
        known = f"(known: {', '.join(available)})" if available else f"(there are none: add them under {where} in mcph.yaml)"
        raise EvalError(f"no judge named {name!r} {known}")
    return Chosen(name, available[name])


@dataclass(frozen=True)
class ToJudge:
    """One run (or one recorded trace) whose rubrics are to be judged, and who judges them."""

    subject: Subject
    task: Task
    rubrics: Mapping[str, ResolvedRubric]
    """The rubrics that the task names, found, by the name the task gives each."""
    judge: Chosen
    label: str = ""
    """Which run it is, for the progress."""


@dataclass
class _Pending:
    """One request to one judge, which every run that has it shares."""

    request: Request
    chosen: Chosen
    label: str
    answers: dict[int, Kept] = field(default_factory=dict)
    """By sample: the answers that there are, from the cache or asked."""
    problems: dict[int, str] = field(default_factory=dict)
    """By sample: why there is no answer."""
    asked: bool = False
    """Whether any answer had to be asked for."""
    tokens_out: int | None = None
    cost_usd: float | None = None
    claimed: bool = False
    """Whether the first run that has the request took what it cost."""


async def judge_runs(
    items: Sequence[ToJudge],
    cache_dir: Path,
    *,
    use_cache: bool = True,
    progress: Callable[[str], None] = lambda message: None,
    backends: Callable[[Judge], Backend] = backend_for,
) -> list[dict[str, CheckResult]]:
    """For each of ``items``, the check of each rubric of its task, by the name the task gives it.

    The answers are kept in ``cache_dir`` and looked up there unless ``use_cache`` is false (they are kept either way).
    ``progress`` is told what is being done, and ``backends`` gives the backend that runs a judge. Raises
    :class:`~mcph.eval.agent.SandboxViolation` when a judge breaks its sandbox; nothing is returned then.
    """
    cache = JudgeCache(cache_dir)
    results: list[dict[str, CheckResult]] = [{} for _ in items]
    pendings: dict[tuple[str, str], _Pending] = {}
    slots: list[tuple[int, str, ResolvedRubric, dict[Need, str], _Pending]] = []
    for index, item in enumerate(items):
        missing = missing_material(item.subject, item.task)
        for name in item.task.rubrics:
            resolved = item.rubrics[name]
            try:
                request = build_request(
                    item.subject, item.task, resolved.rubric, missing, max_result_chars=item.judge.judge.max_result_chars
                )
            except RequestError as exc:
                results[index][name] = unjudged(name, str(exc), resolved.origin, _record(item.judge, 0, None, None, cached=False), resolved.rubric)
                continue
            if request is None:  # nothing that this run has can be asked: every criterion is skipped
                results[index][name] = score_rubric(name, resolved.rubric, {}, missing, resolved.origin)
                continue
            pending = pendings.setdefault((item.judge.name, request.digest), _Pending(request, item.judge, item.label))
            slots.append((index, name, resolved, missing, pending))

    by_judge: dict[str, list[_Pending]] = defaultdict(list)
    for pending in pendings.values():
        by_judge[pending.chosen.name].append(pending)
    for group in by_judge.values():
        await _ask_group(group, cache, use_cache, progress, backends)

    for index, name, resolved, missing, pending in slots:
        results[index][name] = _result(name, resolved, missing, pending)
    return results


async def _ask_group(
    group: list[_Pending],
    cache: JudgeCache,
    use_cache: bool,
    progress: Callable[[str], None],
    backends: Callable[[Judge], Backend],
) -> None:
    """Get the answers to the requests that one judge is to answer: from the cache, or by asking."""
    chosen = group[0].chosen
    judge = chosen.judge
    owners: dict[str, tuple[_Pending, int]] = {}
    asks: list[Ask] = []
    kept = 0
    for pending in group:
        for sample in range(judge.samples):
            key = cache_key(pending.request.digest, judge, sample)
            found = cache.get(key, pending.request.criteria) if use_cache else None
            if found is not None:
                pending.answers[sample] = found
                kept += 1
                continue
            pending.asked = True
            owners[key] = (pending, sample)
            asks.append(Ask(key, pending.request.prompt))
    if not asks:
        progress(f"judging with {chosen.name}: {plural(kept, 'judgment')} in the cache, none to ask")
        return
    progress(f"judging with {chosen.name}: {plural(len(asks), 'judgment')} to ask" + (f", {kept} in the cache" if kept else ""))
    backend = backends(judge)
    retries = await _ask_all(asks, owners, backend, cache, progress, chosen.name, again=False)
    if retries:
        progress(f"judging with {chosen.name}: asking again for {plural(len(retries), 'answer')} that {'was' if len(retries) == 1 else 'were'} not valid")
        await _ask_all(retries, owners, backend, cache, progress, chosen.name, again=True)


async def _ask_all(
    asks: list[Ask],
    owners: dict[str, tuple[_Pending, int]],
    backend: Backend,
    cache: JudgeCache,
    progress: Callable[[str], None],
    judge_name: str,
    *,
    again: bool,
) -> list[Ask]:
    """Ask, and take the answers: what is valid is kept, and the asks to be repeated (an answer that was not valid, the first
    time) are returned."""
    total, count = len(asks), 0

    def done(ask: Ask, reply: Reply) -> None:
        nonlocal count
        count += 1
        pending, _ = owners[ask.key]
        how = "answered" if reply.problem is None else f"failed: {reply.problem}"
        progress(f"[{count}/{total}] {judge_name}: {pending.label}: {how}")

    replies = await backend.run(asks, done)
    retries: list[Ask] = []
    for ask, reply in zip(asks, replies, strict=True):
        pending, sample = owners[ask.key]
        _count(pending, reply)
        if reply.problem is not None:
            pending.problems[sample] = reply.problem
            continue
        try:
            judgments = parse_answer(reply.text or "", pending.request.criteria)
        except AnswerError as exc:
            if again:
                pending.problems[sample] = f"{exc} (asked twice)"
            else:
                retries.append(Ask(ask.key, pending.request.prompt + _AGAIN.format(error=exc)))
            continue
        answer = Kept(judgments, reply.model)
        pending.answers[sample] = answer
        cache.put(ask.key, answer)
    return retries


def _count(pending: _Pending, reply: Reply) -> None:
    """Add what a reply cost to what the request has cost so far (``None`` while no reply has said)."""
    if reply.tokens_out is not None:
        pending.tokens_out = (pending.tokens_out or 0) + reply.tokens_out
    if reply.cost_usd is not None:
        pending.cost_usd = (pending.cost_usd or 0.0) + reply.cost_usd


def _result(name: str, resolved: ResolvedRubric, missing: Mapping[Need, str], pending: _Pending) -> CheckResult:
    """The check of a rubric, from what became of its request. What the request cost is the first run's; for the others
    that have it, nothing was asked."""
    first = not pending.claimed
    pending.claimed = True
    tokens_out, cost_usd = (pending.tokens_out, pending.cost_usd) if first else (None, None)
    answers = [pending.answers[sample] for sample in sorted(pending.answers)]
    cached = not (first and pending.asked)
    if not answers:
        reason = next(iter(pending.problems.values()), "no answer")
        record = _record(pending.chosen, 0, tokens_out, cost_usd, cached=False)
        return unjudged(name, f"the judge failed: {reason}", resolved.origin, record, resolved.rubric)
    model = next((kept.model for kept in answers if kept.model), pending.chosen.judge.model)
    record = _record(pending.chosen, len(answers), tokens_out, cost_usd, cached=cached, model=model)
    return score_rubric(name, resolved.rubric, vote([kept.judgments for kept in answers]), missing, resolved.origin, record)


async def submit_batch_runs(
    items: Sequence[ToJudge],
    cache_dir: Path,
    *,
    use_cache: bool = True,
    progress: Callable[[str], None] = lambda message: None,
) -> tuple[list[dict[str, CheckResult]], list[BatchEntry]]:
    """Submit uncached rubric judgments as provider batches and return partial check results and batch entries."""
    cache = JudgeCache(cache_dir)
    results: list[dict[str, CheckResult]] = [{} for _ in items]
    pendings: dict[tuple[str, str], _Pending] = {}
    slots: list[tuple[int, str, ResolvedRubric, dict[Need, str], _Pending]] = []
    for index, item in enumerate(items):
        missing = missing_material(item.subject, item.task)
        for name in item.task.rubrics:
            resolved = item.rubrics[name]
            try:
                request = build_request(
                    item.subject, item.task, resolved.rubric, missing, max_result_chars=item.judge.judge.max_result_chars
                )
            except RequestError as exc:
                results[index][name] = unjudged(name, str(exc), resolved.origin, _record(item.judge, 0, None, None, cached=False), resolved.rubric)
                continue
            if request is None:
                results[index][name] = score_rubric(name, resolved.rubric, {}, missing, resolved.origin)
                continue
            pending = pendings.setdefault((item.judge.name, request.digest), _Pending(request, item.judge, item.label))
            slots.append((index, name, resolved, missing, pending))

    by_judge: dict[str, list[_Pending]] = defaultdict(list)
    for pending in pendings.values():
        by_judge[pending.chosen.name].append(pending)

    from mcph.eval.json_report import BatchEntry

    batches: list[BatchEntry] = []
    for group in by_judge.values():
        chosen = group[0].chosen
        judge = chosen.judge
        if judge.preset not in ("openai", "anthropic"):
            raise EvalError(
                f"--batch-submit requires a provider batch judge (preset: openai or anthropic), "
                f"but judge {chosen.name!r} uses {judge.kind}"
            )
        owners: dict[str, tuple[_Pending, int]] = {}
        asks: list[Ask] = []
        kept = 0
        for pending in group:
            for sample in range(judge.samples):
                key = cache_key(pending.request.digest, judge, sample)
                found = cache.get(key, pending.request.criteria) if use_cache else None
                if found is not None:
                    pending.answers[sample] = found
                    kept += 1
                    continue
                pending.asked = True
                owners[key] = (pending, sample)
                asks.append(Ask(key, pending.request.prompt))
        if not asks:
            progress(f"judging with {chosen.name}: {plural(kept, 'judgment')} in the cache, none to submit")
            continue
        model = judge.model or ""
        url = default_url_for(judge.preset, judge.url)
        api_key = resolve_api_key(judge.preset, judge.api_key)
        if judge.preset == "anthropic":
            batch_id = await anthropic_batch_submit(asks, model, url, api_key, judge.timeout)
        else:
            batch_id = await openai_batch_submit(asks, model, url, api_key, judge.timeout)
        progress(f"submitted {plural(len(asks), 'judgment')} to {chosen.name} ({judge.preset}) in batch {batch_id}")
        batches.append(
            BatchEntry(
                id=batch_id,
                provider=judge.preset,
                judge=chosen.name,
                model=model,
                url=url,
                status="submitted",
                submitted_at=datetime.now(UTC),
                asks_count=len(asks),
            )
        )
        for ask in asks:
            pending, sample = owners[ask.key]
            pending.problems[sample] = f"submitted in batch {batch_id}"

    for index, name, resolved, missing, pending in slots:
        results[index][name] = _result(name, resolved, missing, pending)
    return results, batches


def _record(
    chosen: Chosen,
    samples: int,
    tokens_out: int | None,
    cost_usd: float | None,
    *,
    cached: bool,
    model: str | None = None,
) -> JudgeRecord:
    cost = None if cost_usd is None else round(cost_usd, 6)
    return JudgeRecord(chosen.name, chosen.judge.kind, model or chosen.judge.model, PROMPT_VERSION, samples, tokens_out, cost, cached)


def _parse_criteria_json(text: str) -> dict[str, Judgment] | None:
    try:
        from mcph.eval.judge_answer import last_json_object

        data = last_json_object(text)
        entries = data.get("criteria")
        if not isinstance(entries, list):
            return None
        judgments: dict[str, Judgment] = {}
        for entry in entries:
            if isinstance(entry, dict) and "id" in entry and "verdict" in entry:
                try:
                    verdict = CriterionVerdict(entry["verdict"])
                    judgments[str(entry["id"])] = Judgment(verdict, str(entry.get("evidence", "")))
                except ValueError:
                    pass
        return judgments if judgments else None
    except Exception:
        return None


async def collect_batch_report(
    report: RunReport,
    cache_dir: Path,
    *,
    timeout: float = 3600.0,
    progress: Callable[[str], None] = lambda message: None,
) -> RunReport:
    """Poll provider Batch APIs for pending batches, download results, populate cache, and update the report."""
    if not report.batches:
        raise EvalError("report has no submitted batches to judge")

    from mcph.eval.http_judge import (
        anthropic_batch_poll,
        anthropic_batch_results,
        openai_batch_poll,
        openai_batch_results,
    )
    from mcph.eval.json_report import BatchEntry, build_run_report, report_results
    from mcph.eval.rubric import Criterion, Rubric
    from mcph.trace import analyze, read_trace
    from mcph.eval.checks import Verdict, rubric_name
    from dataclasses import replace

    cache = JudgeCache(cache_dir)
    updated_batches: list[BatchEntry] = []
    all_replies: dict[str, Reply] = {}

    for batch in report.batches:
        if batch.status == "completed":
            updated_batches.append(batch)
            continue

        model = batch.model or ""
        url = default_url_for(batch.provider, batch.url)
        api_key = resolve_api_key(batch.provider, None)
        interval = 2.0
        elapsed = 0.0

        progress(f"polling batch {batch.id} ({batch.provider})...")
        while elapsed < timeout:
            if batch.provider == "anthropic":
                status = await anthropic_batch_poll(batch.id, url, api_key, timeout)
            else:
                status = await openai_batch_poll(batch.id, url, api_key, timeout)

            if status.is_done:
                if not status.is_successful:
                    raise EvalError(f"batch {batch.id} ({batch.provider}) failed: {status.error_message or status.status}")
                # Download results
                progress(f"batch {batch.id} completed: downloading results...")
                if batch.provider == "anthropic":
                    replies = await anthropic_batch_results(batch.id, model, url, api_key, timeout)
                else:
                    if not status.output_file_id:
                        raise EvalError(f"batch {batch.id} completed but no output_file_id was returned")
                    replies = await openai_batch_results(status.output_file_id, model, url, api_key, timeout)

                all_replies.update(replies)

                # Store answers in JudgeCache
                for key, reply in replies.items():
                    if reply.text:
                        raw = _parse_criteria_json(reply.text)
                        if raw is not None:
                            cache.put(key, Kept(raw, reply.model))

                updated_batches.append(
                    BatchEntry(
                        id=batch.id,
                        provider=batch.provider,
                        judge=batch.judge,
                        model=batch.model,
                        url=batch.url,
                        status="completed",
                        submitted_at=batch.submitted_at,
                        asks_count=batch.asks_count,
                        output_file_id=status.output_file_id,
                    )
                )
                break

            progress(f"batch {batch.id} in progress ({status.completed}/{status.total} completed, elapsed {elapsed:.0f}s)...")
            await asyncio.sleep(interval)
            elapsed += interval
            interval = min(interval * 1.5, 30.0)
        else:
            raise EvalError(f"batch {batch.id} ({batch.provider}) timed out after {timeout}s")

    raw_results = report_results(report)
    rescored_results = []

    for result in raw_results:
        trace_path = Path(result.path)
        subject = None
        if trace_path.exists():
            try:
                subject = Subject(analyze(read_trace(trace_path)), run=result.run)
            except Exception:
                subject = None

        new_checks: list[CheckResult] = []
        for check in result.checks:
            rname = rubric_name(check.id)
            if rname is None or check.rubric is None or check.judge is None or check.verdict is not Verdict.SKIPPED:
                new_checks.append(check)
                continue

            criteria_entries = check.criteria or []
            criteria_objs = [
                Criterion(id=c.id, question=f"Is {c.id} met?", weight=c.weight, required=bool(c.required))
                for c in criteria_entries
            ]
            rubric_obj = Rubric(threshold=check.threshold, criteria=criteria_objs)
            asked_ids = [c.id for c in criteria_objs]

            judge_obj = Judge(
                preset=check.judge.kind if check.judge.kind in ("openai", "anthropic", "ollama", "claude", "codex") else None,
                model=check.judge.model,
                samples=max(check.judge.samples, 1),
            )

            answers: list[Kept] = []
            tokens_out: int | None = None
            cost_usd: float | None = None

            if subject is not None and result.task is not None:
                task_obj = Task(id=result.task)
                missing = missing_material(subject, task_obj)
                try:
                    req = build_request(subject, task_obj, rubric_obj, missing)
                    if req is not None:
                        for s in range(max(check.judge.samples, 1)):
                            k = cache_key(req.digest, judge_obj, s)
                            found = cache.get(k, asked_ids)
                            if found is not None:
                                answers.append(found)
                                if k in all_replies:
                                    rep = all_replies[k]
                                    if rep.tokens_out:
                                        tokens_out = (tokens_out or 0) + rep.tokens_out
                                    if rep.cost_usd:
                                        cost_usd = (cost_usd or 0.0) + rep.cost_usd
                except Exception:
                    pass

            if not answers and all_replies:
                for k, rep in all_replies.items():
                    if rep.text:
                        raw = _parse_criteria_json(rep.text)
                        if raw is not None and any(cid in raw for cid in asked_ids):
                            answers.append(Kept(raw, rep.model))
                            if rep.tokens_out:
                                tokens_out = (tokens_out or 0) + rep.tokens_out
                            if rep.cost_usd:
                                cost_usd = (cost_usd or 0.0) + rep.cost_usd

            if answers:
                model_used = next((a.model for a in answers if a.model), check.judge.model)
                rec = JudgeRecord(
                    name=check.judge.name,
                    kind=check.judge.kind,
                    model=model_used,
                    prompt_version=check.judge.prompt_version,
                    samples=len(answers),
                    tokens_out=tokens_out,
                    cost_usd=round(cost_usd, 6) if cost_usd is not None else None,
                    cached=False,
                )
                scored_check = score_rubric(
                    rname,
                    rubric_obj,
                    vote([a.judgments for a in answers]),
                    {},
                    check.rubric,
                    rec,
                )
                new_checks.append(scored_check)
            else:
                new_checks.append(check)

        rescored_results.append(replace(result, checks=tuple(new_checks)))

    return build_run_report(
        rescored_results,
        now=report.created,
        batches=updated_batches,
    )
