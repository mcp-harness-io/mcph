"""The text of ``mcph eval``: a line for each check and each problem, and a summary, as in ``mcph doctor``."""

from __future__ import annotations

import textwrap
from collections.abc import Sequence
from pathlib import Path

from mcph.eval.checks import CheckResult, CriterionVerdict, Verdict
from mcph.eval.judge_totals import JudgeTotal, judge_totals
from mcph.eval.outcome import Outcome, outcomes
from mcph.eval.record import RunRecord
from mcph.eval.run import TraceResult
from mcph.eval.score import EVIDENCE, format_mean, format_score
from mcph.trace import Analysis, format_analysis
from mcph.trace.text import clip, format_duration, plural

_LABELS = {Verdict.PASS: "OK", Verdict.FAIL: "FAIL", Verdict.SKIPPED: "SKIP", Verdict.OFF: "OFF"}

_MAX_PROBLEMS = 10
"""How many problems of one check are written out; the rest are counted."""


def format_results(results: Sequence[TraceResult]) -> str:
    """The text for the traces that were checked: one block each, a grid for each suite that was run in
    several cells or repeated, and a last line when there are several traces.

    A run that passed, of a task that is repeated, is not written out check by check: there are many.
    """
    text = "\n\n".join(_block(result) for result in results)
    for grid in _grids(results):
        text += "\n\n" + grid
    if totals := judge_totals(results):
        text += "\n\n" + "\n".join(_judged(total) for total in totals)
    if len(results) > 1:
        failed = sum(1 for result in results if result.failed)
        text += "\n\n" + (
            f"{failed} of {plural(len(results), 'trace')} failed." if failed else f"All {len(results)} traces passed."
        )
    return text


def _judged(total: JudgeTotal) -> str:
    """What a judge did, in a line: ``Judge sonnet: 12 rubrics judged (3 from the cache), $0.1134, 3,744 tokens out.``"""
    notes = []
    if total.cached:
        notes.append(f"{total.cached} from the cache")
    if total.failed:
        notes.append(f"{total.failed} failed")
    line = f"Judge {total.name}: {plural(total.rubrics, 'rubric')} judged" + (f" ({', '.join(notes)})" if notes else "")
    if total.cost_usd is not None:
        line += f", ${total.cost_usd:.4f}"
    if total.tokens_out is not None:
        line += f", {total.tokens_out:,} tokens out"
    return line + "."


def format_prompt_result(result: TraceResult, analysis: Analysis) -> str:
    """The text of ``mcph client-test``: how the run went, the whole answer, the session as ``mcph trace print``
    shows it, and the checks that failed or were skipped, with the count of those that ran."""
    assert result.run is not None, "a prompt is run by mcph"
    run = result.run
    how = _how_it_went(run)
    lines = [how[0].upper() + how[1:], "", "Answer:"]
    lines += textwrap.indent(run.answer, "  ").splitlines() if run.answer else ["  (the agent gave no answer)"]
    lines += ["", format_analysis(analysis, path=result.path), ""]
    shown = [line for check in result.checks if check.verdict in (Verdict.FAIL, Verdict.SKIPPED) for line in _check_lines(check)]
    if shown:
        lines += ["Checks that failed or were skipped:", *shown, ""]
    return "\n".join([*lines, _summary(result)])


def _title(result: TraceResult) -> str:
    if result.cell is not None:  # a run that mcph made
        details = [f"suite {result.suite}", f"task {result.task}", f"cell {result.cell.id}"]
        if result.repetition is not None and result.repetition.of > 1:
            details.append(f"run {result.repetition.index} of {result.repetition.of}")
    else:
        details = [f"task {result.task}"] if result.task else []
    return f"Checks of {result.path}" + (f" ({', '.join(details)})" if details else "")


def _grids(results: Sequence[TraceResult]) -> list[str]:
    """How each task did in each cell, side by side: one grid for each suite that was run in several cells,
    or whose tasks were run several times (then a task in a cell is ``passed/runs``). When the tasks name rubrics,
    a grid of their mean scores follows."""
    found = outcomes(results)
    grids = []
    for suite in dict.fromkeys(outcome.suite for outcome in found):
        mine = [outcome for outcome in found if outcome.suite == suite]
        cells = list(dict.fromkeys(outcome.cell for outcome in mine))
        if len(cells) < 2 and all(outcome.runs == 1 for outcome in mine):
            continue
        tasks = list(dict.fromkeys(outcome.task for outcome in mine))
        marks = {(outcome.task, outcome.cell): _mark(outcome) for outcome in mine}

        def mark(task: str, cell: str) -> str:
            return marks.get((task, cell), "-")  # `mcph eval` runs every task in every cell, but a report may come from elsewhere

        width = max(len(task) for task in tasks)
        widths = [max(len(cell), 4, *(len(mark(task, cell)) for task in tasks)) for cell in cells]
        lines = [f"Results of each task of {suite} in each cell:", _row("", [(cell, w) for cell, w in zip(cells, widths, strict=True)], width)]
        for task in tasks:
            lines.append(_row(task, [(mark(task, cell), w) for cell, w in zip(cells, widths, strict=True)], width))
        grids.append("\n".join(lines))
        if scores := _score_grid(suite, mine, cells, tasks):
            grids.append(scores)
    return grids


def _score_grid(suite: str, mine: Sequence[Outcome], cells: Sequence[str], tasks: Sequence[str]) -> str | None:
    """The mean score of each rubric of each task in each cell, side by side, or ``None`` when no task of the suite names a rubric.

    A mean over some of the runs, because the judge gave no score for the others, is followed by how many: ``0.84 (4/5)``."""
    found = {(outcome.task, outcome.cell): outcome for outcome in mine}
    rows = [(task, rubric) for task in tasks for rubric in dict.fromkeys(s.rubric for o in mine if o.task == task for s in o.scores)]
    if not rows:
        return None

    def mean(task: str, rubric: str, cell: str) -> str:
        outcome = found.get((task, cell))
        if outcome is None:
            return "-"  # the task was not run in this cell
        score = next((s for s in outcome.scores if s.rubric == rubric), None)
        return "-" if score is None else format_mean(score.mean, score.scored, outcome.runs)  # None: the task does not name this rubric

    task_width = max(len(task) for task, _ in rows)
    rubric_width = max(len(rubric) for _, rubric in rows)
    widths = [max(len(cell), 4, *(len(mean(task, rubric, cell)) for task, rubric in rows)) for cell in cells]

    def line(task: str, rubric: str, texts: Sequence[str]) -> str:
        return f"  {task:<{task_width}}  {rubric:<{rubric_width}}  " + "  ".join(f"{text:<{w}}" for text, w in zip(texts, widths, strict=True)).rstrip()

    lines = [f"Mean scores of each task of {suite} in each cell:", line("", "", cells)]
    lines += [line(task, rubric, [mean(task, rubric, cell) for cell in cells]) for task, rubric in rows]
    return "\n".join(lines)


def _mark(outcome: Outcome) -> str:
    """``OK`` or ``FAIL`` for a task that was run once, else how many of the runs passed, and ``FAIL`` when that is too few."""
    if outcome.runs == 1:
        return "OK" if outcome.passed else "FAIL"
    return f"{outcome.runs_passed}/{outcome.runs}" + ("" if outcome.passed else " FAIL")


def _row(label: str, columns: list[tuple[str, int]], width: int) -> str:
    return f"  {label:<{width}}  " + "  ".join(f"{text:<{size}}" for text, size in columns).rstrip()


def _block(result: TraceResult) -> str:
    lines = [_title(result), *_run_lines(result.run)]
    if not (result.repetition is not None and result.repetition.of > 1 and not result.failed):
        for check in result.checks:
            lines += _check_lines(check)
    return "\n".join([*lines, "", _summary(result)])


def _run_lines(run: RunRecord | None) -> list[str]:
    """For a trace that mcph made with an agent: how the run went, and what the agent answered."""
    if run is None:
        return []
    lines = [f"  {_how_it_went(run)}"]
    if run.answer:
        lines.append(f"  answer: {clip(run.answer, 200)}")
    return lines


def _how_it_went(run: RunRecord) -> str:
    how = f"ran {Path(run.command[0]).name} in {format_duration(run.duration_ms)}"
    if run.timed_out:
        how += ", did not finish in time"
    elif run.exit_code is None:
        how += ", was stopped"
    else:
        how += f", exit code {run.exit_code}"
    if (turns := run.agent.get("turns")) is not None:
        how += f", {plural(turns, 'turn')}"
    if (cost := run.agent.get("cost_usd")) is not None:
        how += f", ${cost:.4f}"
    tokens = run.agent.get("tokens")
    if isinstance(tokens, dict) and tokens:  # what codex says it used, in place of turns and cost
        how += f", {tokens.get('input_tokens', 0):,} tokens in and {tokens.get('output_tokens', 0):,} out"
    return how


def _check_lines(check: CheckResult) -> list[str]:
    """The lines of one check; for a rubric, then one for each criterion that was not answered."""
    return [*_verdict_lines(check), *_unanswered_lines(check)]


def _verdict_lines(check: CheckResult) -> list[str]:
    if check.verdict is Verdict.FAIL:
        shown = check.problems[:_MAX_PROBLEMS]
        lines = [_line(Verdict.FAIL, f"{check.id}: {problem}") for problem in shown]
        if len(check.problems) > len(shown):
            lines.append(_line(Verdict.FAIL, f"{check.id}: and {len(check.problems) - len(shown)} more"))
        return lines
    if check.verdict is Verdict.SKIPPED:
        return [_line(Verdict.SKIPPED, f"{check.id}: {check.reason}")]
    if check.verdict is Verdict.PASS and check.score is not None:  # a rubric: its score, and that it gates nothing
        gated = check.threshold is not None or any(criterion.required for criterion in check.criteria)
        return [_line(Verdict.PASS, f"{check.id}: {format_score(check.score)}" + ("" if gated else " (not gated)"))]
    return [_line(check.verdict, check.id)]


def _unanswered_lines(check: CheckResult) -> list[str]:
    """The criteria of a rubric that were left out of its score: mcph did not ask, or the judge could not tell."""
    lines = []
    for criterion in check.criteria:
        name = f"{criterion.id} (required)" if criterion.required else criterion.id
        if criterion.verdict is CriterionVerdict.SKIPPED:
            lines.append(_line(Verdict.SKIPPED, f"{check.id}: {name}: not asked, {criterion.reason}"))
        elif criterion.verdict is CriterionVerdict.CANNOT_TELL:
            evidence = clip(criterion.evidence, EVIDENCE)
            lines.append(_line(Verdict.SKIPPED, f"{check.id}: {name}: cannot tell." + (f" {evidence}" if evidence else "")))
    return lines


def _line(verdict: Verdict, text: str) -> str:
    return f"  {_LABELS[verdict]:<5}  {text}"


def _summary(result: TraceResult) -> str:
    failed = result.count(Verdict.FAIL)
    ran = failed + result.count(Verdict.PASS)
    if failed:
        text = f"{failed} of {plural(ran, 'check')} failed"
    elif ran:
        text = f"{plural(ran, 'check')} passed"
    else:
        text = "No check ran"
    for verdict, word in ((Verdict.SKIPPED, "skipped"), (Verdict.OFF, "off")):
        if count := result.count(verdict):
            text += f", {count} {word}"
    return text + "."
