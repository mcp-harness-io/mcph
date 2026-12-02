"""The text of ``mcph report diff``: plain, and as GitHub-flavored Markdown for a pull request comment."""

from __future__ import annotations

from collections.abc import Sequence

from mcph.eval.diff import Change, CheckChange, Diff, OutcomeDiff, Where
from mcph.eval.json_report import OutcomeEntry, RunReport
from mcph.trace.text import clip, plural

_MAX_LISTED = 10
"""How many tasks of those that only one report has are written out; the rest are counted."""

_PROBLEM = 160
"""How many characters of the first problem of a check fit in a line."""

_SECTIONS = (
    (Change.REGRESSION, "Regressions", "passed in the base and do not pass in the head"),
    (Change.IMPROVEMENT, "Improvements", "did not pass in the base and pass in the head"),
    (Change.MOVED, "Other changes", "have another pass rate, and pass (or fail) as before"),
)
"""What each kind of change is called, and what the tasks in cells that it is about did."""


def _mark(outcome: OutcomeEntry) -> str:
    """``OK`` or ``FAIL`` for a task that was run once, else how many of its runs passed, and ``FAIL`` when that is too few."""
    if outcome.runs == 1:
        return "OK" if outcome.passed else "FAIL"
    return f"{outcome.runs_passed}/{outcome.runs}" + ("" if outcome.passed else " FAIL")


def _change(outcome: OutcomeDiff) -> str:
    return f"{_mark(outcome.base)} -> {_mark(outcome.head)}"


def _summary(diff: Diff) -> str:
    counts = {change: len(diff.of(change)) for change in Change}
    return (
        f"Compared {plural(len(diff.compared), 'task')} in cells: {plural(counts[Change.REGRESSION], 'regression')}, "
        f"{plural(counts[Change.IMPROVEMENT], 'improvement')}, {plural(counts[Change.MOVED], 'other change')}, "
        f"{counts[Change.SAME]} unchanged."
    )


def _made(report: RunReport) -> str:
    return f"mcph {report.mcph_version}, made {report.created.strftime('%Y-%m-%d %H:%M')} UTC"


def _how_often(outcome: OutcomeDiff, check: CheckChange) -> str:
    return f"failed in {check.failed_now} of {plural(outcome.head.runs, 'run')} ({check.failed_before} of {outcome.base.runs} before)"


def _problem(check: CheckChange) -> str:
    return clip(check.problem, _PROBLEM) if check.problem else ""


# --- plain text -------------------------------------------------------------------------------------------------------------


def format_diff(diff: Diff) -> str:
    """What changed between the two reports, in sections that are left out when they are empty, and a last line that counts."""
    blocks = [f"Base: {diff.base_name} ({_made(diff.base)})\nHead: {diff.head_name} ({_made(diff.head)})"]
    for change, title, meaning in _SECTIONS:
        outcomes = diff.of(change)
        if not outcomes:
            continue
        rows = _rows([(*outcome.where, _change(outcome)) for outcome in outcomes])
        lines = [f"{title} ({len(outcomes)}): tasks that {meaning}"]
        for outcome, row in zip(outcomes, rows, strict=True):
            lines.append(f"  {row}")
            for check in outcome.checks:
                lines.append(f"    {check.check} {_how_often(outcome, check)}" + (f": {_problem(check)}" if check.problem else ""))
        blocks.append("\n".join(lines))
    for title, wheres in (("Only in the base", diff.only_base), ("Only in the head", diff.only_head)):
        if wheres:
            blocks.append(_only(title, wheres))
    blocks.append(_summary(diff))
    return "\n\n".join(blocks)


def _rows(rows: Sequence[tuple[str, ...]]) -> list[str]:
    """The rows with their columns lined up, two spaces apart."""
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]))]
    return ["  ".join(text.ljust(width) for text, width in zip(row, widths, strict=True)).rstrip() for row in rows]


def _only(title: str, wheres: Sequence[Where]) -> str:
    shown = wheres[:_MAX_LISTED]
    lines = [f"{title} ({len(wheres)}), so not compared:"]
    lines += [f"  {row}" for row in _rows([tuple(where) for where in shown])]
    if len(wheres) > len(shown):
        lines.append(f"  ... and {len(wheres) - len(shown)} more")
    return "\n".join(lines)


# --- Markdown ---------------------------------------------------------------------------------------------------------------


def _cell(text: str) -> str:
    """Text for a cell of a table: a pipe would end the cell, and a line break the row."""
    return " ".join(text.replace("|", "\\|").split())


def _code(text: str) -> str:
    """Text as inline code (a backtick in it would end the code)."""
    return f"`{' '.join(text.replace('`', chr(39)).split())}`"


def format_diff_markdown(diff: Diff) -> str:
    """The same as ``format_diff``, as GitHub-flavored Markdown: a table for each kind of change, and what failed."""
    regressions = diff.regressions
    lines = [
        f"### mcph report diff: {plural(len(regressions), 'regression') if regressions else 'no regression'}",
        "",
        f"Base {_code(diff.base_name)} ({_made(diff.base)}), head {_code(diff.head_name)} ({_made(diff.head)}).",
        "",
        _summary(diff),
    ]
    for change, title, meaning in _SECTIONS:
        outcomes = diff.of(change)
        if not outcomes:
            continue
        lines += ["", f"#### {title} ({len(outcomes)})", "", f"Tasks in cells that {meaning}.", "", "| Suite | Task | Cell | Base | Head |", "|---|---|---|---|---|"]
        for outcome in outcomes:
            head = _mark(outcome.head)
            marked = f"**{head}**" if change is Change.REGRESSION else head
            lines.append(f"| {_cell(outcome.where.suite)} | {_cell(outcome.where.task)} | {_cell(outcome.where.cell)} | {_mark(outcome.base)} | {marked} |")
        details = [(outcome, check) for outcome in outcomes for check in outcome.checks]
        if details:
            lines.append("")
        for outcome, check in details:
            where = " / ".join(_code(part) for part in outcome.where)
            lines.append(f"- {where}: {_code(check.check)} {_how_often(outcome, check)}" + (f": {_code(_problem(check))}" if check.problem else ""))
    for title, wheres in (("Only in the base", diff.only_base), ("Only in the head", diff.only_head)):
        if wheres:
            lines += ["", f"#### {title} ({len(wheres)})", "", "These were not compared."]
            lines += ["", *(f"- {' / '.join(_code(part) for part in where)}" for where in wheres[:_MAX_LISTED])]
            if len(wheres) > _MAX_LISTED:
                lines.append(f"- ... and {len(wheres) - _MAX_LISTED} more")
    return "\n".join(lines)
