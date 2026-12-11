"""Replaying recorded traces offline without running server or agent subprocesses: ``preset: replay``."""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path

from mcph.eval.checks import Subject
from mcph.eval.config import SuiteConfig
from mcph.eval.record import RunRecord
from mcph.eval.runner import Runner
from mcph.eval.suite import EvalError, Task
from mcph.trace import TraceError, analyze, read_trace


def resolve_trace_path(
    task: Task,
    runner: Runner | None,
    suite_entry: SuiteConfig | None,
    base_dir: Path,
    *,
    repetition: int = 1,
) -> Path:
    """Find the trace file for a task during replay evaluation.

    Checks ``task.trace``, then ``runner.trace``, then ``suite_entry.trace``, falling back to
    ``.mcph/traces``. Handles exact file paths, ``{task}`` placeholders, and directory matching.
    Raises :class:`EvalError` when no matching trace file is found.
    """
    spec = task.trace or (runner.trace if runner else None) or (suite_entry.trace if suite_entry else None)

    if spec is not None and "{task}" in spec:
        formatted = spec.format(task=task.id)
        p = Path(formatted)
        target = p if p.is_absolute() else base_dir / p
        if target.is_file():
            return target
        if target.is_dir():
            return _find_in_directory(target, task.id, repetition, spec)
        raise EvalError(f"no trace file found for task {task.id!r}: {target}")

    if spec is not None:
        p = Path(spec)
        target = p if p.is_absolute() else base_dir / p
        if target.is_file():
            return target
        if target.is_dir() or spec.endswith(("/", "\\")):
            if not target.is_dir():
                raise EvalError(f"trace directory not found: {target}")
            return _find_in_directory(target, task.id, repetition, spec)
        if target.suffix == ".jsonl":
            raise EvalError(f"trace file not found: {target}")

    default_dir = base_dir / ".mcph" / "traces"
    if default_dir.is_dir():
        try:
            return _find_in_directory(default_dir, task.id, repetition, ".mcph/traces")
        except EvalError:
            pass

    searched = spec if spec is not None else str(default_dir)
    raise EvalError(f"no trace file found for task {task.id!r} (searched in {searched})")


def _find_in_directory(directory: Path, task_id: str, repetition: int, spec_label: str) -> Path:
    """Find a matching .jsonl trace file inside a directory for a given task ID and repetition."""
    exact = directory / f"{task_id}.jsonl"

    rep_candidates = [
        directory / f"{task_id}-r{repetition}.jsonl",
        directory / f"{task_id}_{repetition}.jsonl",
        directory / f"{task_id}-{repetition}.jsonl",
    ]
    for candidate in rep_candidates:
        if candidate.is_file():
            return candidate

    prefix_matches: list[Path] = []
    for pattern in (f"{task_id}-*.jsonl", f"{task_id}_*.jsonl", f"{task_id}.*.jsonl"):
        for path in directory.glob(pattern):
            if path.is_file() and path not in prefix_matches:
                prefix_matches.append(path)
    prefix_matches.sort()

    if prefix_matches:
        if 1 <= repetition <= len(prefix_matches):
            return prefix_matches[repetition - 1]
        return prefix_matches[0]

    if exact.is_file():
        return exact

    sub_matches: list[Path] = []
    for path in directory.glob(f"*{task_id}*.jsonl"):
        if path.is_file() and path not in sub_matches:
            sub_matches.append(path)
    sub_matches.sort()

    if sub_matches:
        if 1 <= repetition <= len(sub_matches):
            return sub_matches[repetition - 1]
        return sub_matches[0]

    raise EvalError(f"no trace file found for task {task_id!r} in {directory}")


def replay_task(task: Task, trace_path: Path) -> tuple[Subject, str]:
    """Read and analyze a trace file for replay evaluation without running processes."""
    try:
        events = read_trace(trace_path)
        analysis = analyze(events)
    except TraceError as exc:
        message = str(exc)
        raise EvalError(message if str(trace_path) in message else f"{trace_path}: {message}") from exc

    record = RunRecord(
        prompt=task.prompt or "",
        command=("replay", str(trace_path)),
        exit_code=0,
        timed_out=False,
        duration_ms=analysis.duration_ms,
        answer=None,
        problem=None,
        agent={"preset": "replay", "trace": str(trace_path)},
    )
    subject = Subject(analysis=analysis, answer=None, run=record)
    return subject, str(trace_path)


def expand_trace_paths(paths: Sequence[Path]) -> list[Path]:
    """Expand any directories in trace paths into their contained .jsonl files."""
    expanded: list[Path] = []
    for path in paths:
        if path.is_dir():
            jsonl_files = sorted(p for p in path.glob("*.jsonl") if p.is_file())
            if not jsonl_files:
                raise EvalError(f"no .jsonl trace files found in directory {path}")
            expanded.extend(jsonl_files)
        else:
            expanded.append(path)
    return expanded
