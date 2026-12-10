"""Rendering what ``mcph pack list`` and ``mcph pack verify`` find out."""

from __future__ import annotations

import textwrap
from collections.abc import Iterable
from pathlib import Path

from mcph.extensions.loading import ADD_A_PACK
from mcph.extensions.registry import LoadedPack, PackReport
from mcph.extensions.rubrics import PackRubric


def format_packs(
    packs: Iterable[LoadedPack], *, config_path: Path | None, rubrics: Iterable[PackRubric] = ()
) -> str:
    """Render the loaded packs: name, version, source, description, rule ids and the ids of their rubrics.

    ``config_path`` is the config the packs were named in, or ``None`` if there is
    none. ``rubrics`` are the rubrics of the packs, each listed under its pack.
    """
    packs = list(packs)
    rubrics = list(rubrics)
    if config_path is not None:
        source = f"from {config_path}"
    else:
        source = "no mcph.yaml in the current directory"
    lines = [f"Packs ({source})"]
    for pack in packs:
        manifest = pack.manifest
        lines.extend(["", f"{manifest.name} {manifest.version} ({pack.source})"])
        if manifest.description:
            lines.append(f"  {manifest.description}")
        lines.extend(f"  {rule.id}" for rule in pack.rules)
        lines.extend(f"  check {check.id}" for check in pack.checks)
        own = [rubric for rubric in rubrics if rubric.pack == manifest.name]
        lines.extend(f"  rubric {rubric.id}" for rubric in own)
        if not pack.rules and not own and not pack.checks:
            lines.append("  (no rules)")
    if not packs:
        lines.extend(["", f"No packs are loaded: {ADD_A_PACK}."])
    return "\n".join(lines)


def format_verification(report: PackReport, *, path: str) -> str:
    """Render what checking the pack at ``path`` found: its problems, or its rules, rubrics and checks."""
    if report.problems:
        lines = [f"{path}: {_plural(len(report.problems), 'problem')}"]
        lines.extend(textwrap.indent(problem, "  ") for problem in report.problems)
        return "\n".join(lines)

    pack = report.pack
    assert pack is not None  # a pack without problems has a manifest
    manifest = pack.manifest
    counts_parts = [_plural(len(pack.rules), "rule")]
    if report.rubrics:
        counts_parts.append(_plural(len(report.rubrics), "rubric"))
    if pack.checks:
        counts_parts.append(_plural(len(pack.checks), "check"))
    counts = ", ".join(counts_parts)
    lines = [f"{manifest.name} {manifest.version}: valid, {counts}"]
    width = max((len(rule.id) for rule in pack.rules), default=0)
    lines.extend(
        f"  {rule.id:<{width}}  {rule.severity.value:<5}  {rule.description}"
        for rule in pack.rules
    )
    width = max((len(check.id) for check in pack.checks), default=0)
    for check in pack.checks:
        line = f"  check {check.id:<{width}}"
        lines.append(f"{line}  {check.description}" if check.description else line)
    width = max((len(rubric.id) for rubric in report.rubrics), default=0)
    for rubric in report.rubrics:
        line = f"  rubric {rubric.id:<{width}}  {_describe(rubric)}"
        lines.append(f"{line}  {rubric.rubric.description}" if rubric.rubric.description else line)
    return "\n".join(lines)


def _describe(rubric: PackRubric) -> str:
    """What a rubric asks, in a few words: its criteria, and the share of the weight that has to be met."""
    count = len(rubric.rubric.criteria)
    threshold = rubric.rubric.threshold
    return (
        f"{count} criterion" if count == 1 else f"{count} criteria"
    ) + (f", threshold {threshold:g}" if threshold is not None else ", no threshold")


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"
