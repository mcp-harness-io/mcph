"""The text of ``mcph eval``: a line for each check and each problem, and a summary, as in ``mcph doctor``."""

from __future__ import annotations

from collections.abc import Sequence

from mcph.eval.checks import CheckResult, Verdict
from mcph.eval.run import TraceResult
from mcph.trace.text import plural

_LABELS = {Verdict.PASS: "OK", Verdict.FAIL: "FAIL", Verdict.SKIPPED: "SKIP", Verdict.OFF: "OFF"}

_MAX_PROBLEMS = 10
"""How many problems of one check are written out; the rest are counted."""


def format_results(results: Sequence[TraceResult]) -> str:
    """The text for the traces that were checked: one block each, and a last line when there are several."""
    blocks = [_block(result) for result in results]
    lines = "\n\n".join(blocks)
    if len(results) > 1:
        failed = sum(1 for result in results if result.failed)
        lines += "\n\n" + (
            f"{failed} of {plural(len(results), 'trace')} failed." if failed else f"All {len(results)} traces passed."
        )
    return lines


def _block(result: TraceResult) -> str:
    title = f"Checks of {result.path}" + (f" (task {result.task})" if result.task else "")
    lines = [title]
    for check in result.checks:
        lines += _check_lines(check)
    return "\n".join([*lines, "", _summary(result)])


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
