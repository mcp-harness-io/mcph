"""A cell: one way to run a suite, which is a runner, a model and a target.

The matrix of a suite (``matrix`` of an entry of ``eval.suites`` in ``mcph.yaml``) makes several cells, and
every task of the suite is run once in each. Without a matrix there is one cell.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from mcph.eval.runner import Runner


@dataclass(frozen=True)
class Cell:
    """The runner, the model and the target of a run."""

    suite: str
    """The name of the suite whose cell it is (its ``name`` in ``eval.suites``): suites have runners of their own."""
    runner: str
    """The name of the runner, in the ``runners`` of the suite."""
    target: str
    """The server the agent gets, or ``gateway``."""
    model: str | None
    """The model the agent was asked to use: the one of the matrix, else the one of the runner, else none
    (the agent's own choice)."""
    id: str
    """``runner/target``, with the model between them when the matrix chose one: ``sonnet/orders``,
    ``claude/haiku/gateway``. It is the name of the cell within its suite."""
    settings: Runner = field(compare=False, repr=False)
    """The runner as the mcph.yaml defines it."""

    @property
    def slug(self) -> str:
        """The id as part of a file name."""
        return re.sub(r"[^A-Za-z0-9._-]+", "_", self.id)
