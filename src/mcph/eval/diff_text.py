"""The text of ``mcph report diff``: plain, and as GitHub-flavored Markdown for a pull request comment."""

from __future__ import annotations

from collections.abc import Sequence

from mcph.eval.diff import Change, CheckChange, Diff, OutcomeDiff, ScoreChange
from mcph.eval.json_report import OutcomeEntry, RunReport, ScoreEntry
from mcph.eval.score import format_mean, format_threshold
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


def _summary(diff: Diff) -> list[str]:
    """The line that counts the tasks in cells, and when rubrics were scored the line that counts their mean scores."""
    counts = {change: len(diff.of(change)) for change in Change}
    lines = [
        f"Compared {plural(len(diff.compared), 'task')} in cells: {plural(counts[Change.REGRESSION], 'regression')}, "
        f"{plural(counts[Change.IMPROVEMENT], 'improvement')}, {plural(counts[Change.MOVED], 'other change')}, "
        f"{counts[Change.SAME]} unchanged."
    ]
    if diff.scores:
        comparable = [change for change in diff.scores if change.comparable]
        changed = sum(change.changed for change in comparable)
        text = f"Compared {plural(len(diff.scores), 'mean score')} of rubrics: {changed} changed, {len(comparable) - changed} unchanged"
        if unlike := len(diff.scores) - len(comparable):
            text += f", {unlike} not comparable"
        if diff.score_drop is not None:
            text += f"; {plural(len(diff.score_drops), 'score drop')} (a fall of {format_threshold(diff.score_drop)} or more)"
        lines.append(text + ".")
    return lines


def _made(report: RunReport) -> str:
    return f"mcph {report.mcph_version}, made {report.created.strftime('%Y-%m-%d %H:%M')} UTC"


def _how_often(outcome: OutcomeDiff, check: CheckChange) -> str:
    return f"failed in {check.failed_now} of {plural(outcome.head.runs, 'run')} ({check.failed_before} of {outcome.base.runs} before)"


def _problem(check: CheckChange) -> str:
    return clip(check.problem, _PROBLEM) if check.problem else ""


def _unmet(outcome: OutcomeDiff, check: CheckChange) -> list[str]:
    """For a rubric that failed: the criteria that were not met, and how often (``recovers_from_errors not met in 3 of 5 runs (0 of 5 before)``)."""
    return [
        f"{criterion.criterion} not met in {criterion.unmet_now} of {plural(outcome.head.runs, 'run')} ({criterion.unmet_before} of {outcome.base.runs} before)"
        for criterion in check.criteria
    ]


def _not_comparable(diff: Diff) -> list[tuple[list[str], str]]:
    """The rubrics whose scores of some task cannot be compared, with why: rubrics for which the reason is the same go together."""
    groups: dict[tuple[str, ...], list[str]] = {}
    for rubric, sentences in diff.not_comparable.items():
        groups.setdefault(sentences, []).append(rubric)
    return [(rubrics, "; ".join(sentences)) for sentences, rubrics in groups.items()]


def _and(names: Sequence[str]) -> str:
    """``a``, ``a and b``, ``a, b and c``."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _warnings(diff: Diff) -> list[str]:
    """For each rubric whose scores of some task cannot be compared: that, and why, and that pass and fail still are."""
    return [f"Scores of {_and(rubrics)} are not comparable: {why}. Pass and fail are compared as usual." for rubrics, why in _not_comparable(diff)]


def _mean(entry: ScoreEntry, runs: int) -> str:
    return format_mean(entry.mean, entry.scored, runs)


def _movement(change: ScoreChange) -> str:
    """How a mean score moved, as far as it can be told: ``-0.63 DROP``, ``+0.07``, or that the scores cannot be compared."""
    if change.differences:
        return "(not comparable)"
    parts = [f"{change.delta:+.2f}"] if change.delta is not None else []
    if change.drop:
        parts.append("DROP")
    return " ".join(parts)


def _score_meaning(diff: Diff) -> str:
    text = "mean score of a rubric in a task in a cell, where it or the share of the runs that were scored is not the same"
    if diff.score_drop is not None:
        text += f"; DROP is a fall of {format_threshold(diff.score_drop)} or more"
    return text


def _runs_label(repeats: Sequence[int | None]) -> str:
    """Which runs, as far as the report says: ``run 2``, ``runs 1-3``, ``runs 1, 3-5``; nothing when it says no number."""
    numbers = sorted({number for number in repeats if number is not None})
    if not numbers:
        return ""
    spans, first, last = [], numbers[0], numbers[0]
    for number in numbers[1:]:
        if number != last + 1:
            spans.append(f"{first}-{last}" if first != last else str(first))
            first = number
        last = number
    spans.append(f"{first}-{last}" if first != last else str(first))
    return f"{'run' if len(numbers) == 1 else 'runs'} {', '.join(spans)}"


# --- plain text -------------------------------------------------------------------------------------------------------------


def format_diff(diff: Diff) -> str:
    """What changed between the two reports, in sections that are left out when they are empty, and a last line that counts."""
    blocks = [f"Base: {diff.base_name} ({_made(diff.base)})\nHead: {diff.head_name} ({_made(diff.head)})"]
    if warnings := _warnings(diff):
        blocks.append("\n".join(warnings))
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
                lines += [f"      {line}" for line in _unmet(outcome, check)]
        blocks.append("\n".join(lines))
    if changes := diff.score_changes:
        rows = _rows([(*change.at, f"{_mean(change.base, change.base_runs)} -> {_mean(change.head, change.head_runs)}", _movement(change)) for change in changes])
        blocks.append("\n".join([f"Score changes ({len(changes)}): {_score_meaning(diff)}", *(f"  {row}" for row in rows)]))
    if diff.unscored:
        shown = diff.unscored[:_MAX_LISTED]
        rows = _rows([(*item.at, _runs_label(item.repeats), clip(item.reason, _PROBLEM)) for item in shown])
        lines = [f"Not scored in the head ({len(diff.unscored)}): rubrics that were skipped in some runs, which --require-scores does not allow"]
        lines += [f"  {row}" for row in rows]
        if len(diff.unscored) > len(shown):
            lines.append(f"  ... and {len(diff.unscored) - len(shown)} more")
        blocks.append("\n".join(lines))
    for title, wheres in (("Only in the base", diff.only_base), ("Only in the head", diff.only_head)):
        if wheres:
            blocks.append(_only(title, wheres))
    for title, rubrics in (("Scores only in the base", diff.scores_only_base), ("Scores only in the head", diff.scores_only_head)):
        if rubrics:
            blocks.append(_only(title, rubrics))
    blocks.append("\n".join(_summary(diff)))
    return "\n\n".join(blocks)


def _rows(rows: Sequence[tuple[str, ...]]) -> list[str]:
    """The rows with their columns lined up, two spaces apart."""
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]))]
    return ["  ".join(text.ljust(width) for text, width in zip(row, widths, strict=True)).rstrip() for row in rows]


def _only(title: str, wheres: Sequence[tuple[str, ...]]) -> str:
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


def _headline(diff: Diff) -> str:
    """What the title of the Markdown says: how many regressions, score drops and rubrics that were not scored, or that there is no regression."""
    parts = []
    if diff.regressions:
        parts.append(plural(len(diff.regressions), "regression"))
    if diff.score_drops:
        parts.append(plural(len(diff.score_drops), "score drop"))
    if diff.unscored:
        parts.append(f"{plural(len(diff.unscored), 'rubric')} not scored")
    return ", ".join(parts) or "no regression"


def format_diff_markdown(diff: Diff) -> str:
    """The same as ``format_diff``, as GitHub-flavored Markdown: a table for each kind of change, and what failed."""
    lines = [
        f"### mcph report diff: {_headline(diff)}",
        "",
        f"Base {_code(diff.base_name)} ({_made(diff.base)}), head {_code(diff.head_name)} ({_made(diff.head)}).",
    ]
    for rubrics, why in _not_comparable(diff):
        lines += ["", f"> **Scores of {_and([_code(rubric) for rubric in rubrics])} are not comparable:** {why}. Pass and fail are compared as usual."]
    for line in _summary(diff):
        lines += ["", line]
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
            lines += [f"  - {_code(criterion.criterion)} not met in {criterion.unmet_now} of {plural(outcome.head.runs, 'run')} ({criterion.unmet_before} of {outcome.base.runs} before)" for criterion in check.criteria]
    if changes := diff.score_changes:
        lines += ["", f"#### Score changes ({len(changes)})", "", f"{_score_meaning(diff)[0].upper()}{_score_meaning(diff)[1:]}.", ""]
        lines += ["| Suite | Task | Cell | Rubric | Base | Head | Change |", "|---|---|---|---|---|---|---|"]
        for change in changes:
            head = _mean(change.head, change.head_runs)
            movement = _movement(change)
            if change.drop:
                head, movement = f"**{head}**", movement.replace("DROP", "**DROP**")
            lines.append(f"| {' | '.join(_cell(part) for part in change.at)} | {_mean(change.base, change.base_runs)} | {head} | {movement} |")
    if diff.unscored:
        lines += ["", f"#### Not scored in the head ({len(diff.unscored)})", "", "Rubrics that were skipped in some runs, which `--require-scores` does not allow.", ""]
        for item in diff.unscored[:_MAX_LISTED]:
            runs = _runs_label(item.repeats)
            where = " / ".join([*(_code(part) for part in item.at[:3]), _code(item.at.rubric), *([runs] if runs else [])])
            lines.append(f"- {where}: {_code(clip(item.reason, _PROBLEM))}")
        if len(diff.unscored) > _MAX_LISTED:
            lines.append(f"- ... and {len(diff.unscored) - _MAX_LISTED} more")
    for title, wheres in (("Only in the base", diff.only_base), ("Only in the head", diff.only_head)):
        if wheres:
            lines += ["", f"#### {title} ({len(wheres)})", "", "These were not compared."]
            lines += ["", *(f"- {' / '.join(_code(part) for part in where)}" for where in wheres[:_MAX_LISTED])]
            if len(wheres) > _MAX_LISTED:
                lines.append(f"- ... and {len(wheres) - _MAX_LISTED} more")
    for title, rubrics in (("Scores only in the base", diff.scores_only_base), ("Scores only in the head", diff.scores_only_head)):
        if rubrics:
            lines += ["", f"#### {title} ({len(rubrics)})", "", "These were not compared."]
            lines += ["", *(f"- {' / '.join(_code(part) for part in rubric)}" for rubric in rubrics[:_MAX_LISTED])]
            if len(rubrics) > _MAX_LISTED:
                lines.append(f"- ... and {len(rubrics) - _MAX_LISTED} more")
    return "\n".join(lines)
