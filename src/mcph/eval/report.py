"""The text of ``mcph eval``: a line for each check and each problem, and a summary, as in ``mcph doctor``."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from mcph.eval.checks import CheckResult, Verdict
from mcph.eval.record import RunRecord
from mcph.eval.run import TraceResult
from mcph.trace.text import clip, format_duration, plural

_LABELS = {Verdict.PASS: "OK", Verdict.FAIL: "FAIL", Verdict.SKIPPED: "SKIP", Verdict.OFF: "OFF"}

_MAX_PROBLEMS = 10
"""How many problems of one check are written out; the rest are counted."""


def format_results(results: Sequence[TraceResult]) -> str:
    """The text for the traces that were checked: one block each, a grid when the runs were made in
    several cells, and a last line when there are several traces."""
    text = "\n\n".join(_block(result) for result in results)
    if grid := _grid(results):
        text += "\n\n" + grid
    if len(results) > 1:
        failed = sum(1 for result in results if result.failed)
        text += "\n\n" + (
            f"{failed} of {plural(len(results), 'trace')} failed." if failed else f"All {len(results)} traces passed."
        )
    return text


def _title(result: TraceResult) -> str:
    if result.cell is not None:  # a run that mcph made
        details = [f"suite {result.suite}", f"task {result.task}", f"cell {result.cell.id}"]
    else:
        details = [f"task {result.task}"] if result.task else []
    return f"Checks of {result.path}" + (f" ({', '.join(details)})" if details else "")


def _grid(results: Sequence[TraceResult]) -> str | None:
    """Which task passed in which cell, side by side. Only when there are several cells to compare."""
    runs = [(result, result.cell) for result in results if result.cell is not None]
    cells = list(dict.fromkeys(cell.id for _, cell in runs))
    if len(cells) < 2:
        return None
    verdicts = {(result.suite, result.task, cell.id): "FAIL" if result.failed else "OK" for result, cell in runs}
    rows = list(dict.fromkeys((result.suite, result.task) for result, _ in runs))
    labels = [f"{suite} {task}" for suite, task in rows]
    width = max(len(label) for label in labels)
    widths = [max(len(cell), 4) for cell in cells]
    lines = ["Results of each task in each cell:", _row("", [(cell, w) for cell, w in zip(cells, widths, strict=True)], width)]
    for (suite, task), label in zip(rows, labels, strict=True):
        marks = [(verdicts[(suite, task, cell)], w) for cell, w in zip(cells, widths, strict=True)]
        lines.append(_row(label, marks, width))
    return "\n".join(lines)


def _row(label: str, columns: list[tuple[str, int]], width: int) -> str:
    return f"  {label:<{width}}  " + "  ".join(f"{text:<{size}}" for text, size in columns).rstrip()


def _block(result: TraceResult) -> str:
    lines = [_title(result), *_run_lines(result.run)]
    for check in result.checks:
        lines += _check_lines(check)
    return "\n".join([*lines, "", _summary(result)])


def _run_lines(run: RunRecord | None) -> list[str]:
    """For a trace that mcph made with an agent: how the run went, and what the agent answered."""
    if run is None:
        return []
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
    lines = [f"  {how}"]
    if run.answer:
        lines.append(f"  answer: {clip(run.answer, 200)}")
    return lines


def _check_lines(check: CheckResult) -> list[str]:
    if check.verdict is Verdict.FAIL:
        shown = check.problems[:_MAX_PROBLEMS]
        lines = [_line(Verdict.FAIL, f"{check.id}: {problem}") for problem in shown]
        if len(check.problems) > len(shown):
            lines.append(_line(Verdict.FAIL, f"{check.id}: and {len(check.problems) - len(shown)} more"))
        return lines
    if check.verdict is Verdict.SKIPPED:
        return [_line(Verdict.SKIPPED, f"{check.id}: {check.reason}")]
    return [_line(check.verdict, check.id)]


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
