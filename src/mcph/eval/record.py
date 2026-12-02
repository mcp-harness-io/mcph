"""What is known of a run of an agent: how it went, and what it said."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class RunRecord:
    """One run of the command that is the agent."""

    prompt: str
    command: tuple[str, ...]
    """The command as it was run: its arguments with the placeholders filled in."""
    exit_code: int | None
    """What the command exited with; ``None`` when it was stopped before it did."""
    timed_out: bool
    duration_ms: float
    answer: str | None
    """What the agent answered: what the command printed, or what the agent said it was. ``None``: nothing."""
    problem: str | None
    """Why the run did not end well, as a sentence, or ``None`` when it did."""
    stderr_tail: str = ""
    """The end of what the command wrote to its standard error."""
    agent: dict[str, Any] = field(default_factory=dict)
    """What the agent reported about itself (for ``claude``: its version, model, turns, cost and tools; for ``codex``: its tokens)."""
