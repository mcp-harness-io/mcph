"""A cell: one way to run the suites, which is a runner, a model and a target.

A matrix (``eval.matrix`` in ``mcph.yaml``) makes several cells, and every suite is run once in each.
Without a matrix there is one cell.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from mcph.eval.runner import Runner


@dataclass(frozen=True)
class Cell:
    """The runner, the model and the target of a run."""

    runner: str
    """The name of the runner, in ``eval.runners``."""
    target: str
    """The server the agent gets, or ``gateway``."""
    model: str | None
    """The model the agent was asked to use: the one of the matrix, else the one of the runner, else none
    (the agent's own choice)."""
    id: str
    """``runner/target``, with the model between them when the matrix chose one: ``sonnet/orders``,
    ``claude/haiku/gateway``."""
    settings: Runner = field(compare=False, repr=False)
    """The runner as the mcph.yaml defines it."""

    @property
    def slug(self) -> str:
        """The id as part of a file name."""
        return re.sub(r"[^A-Za-z0-9._-]+", "_", self.id)
