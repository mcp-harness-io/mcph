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
    settings: Runner | None = field(default=None, compare=False, repr=False)
    """The runner as the mcph.yaml defines it. A cell that was read back from a report does not have it:
    a report does not hold it, and a cell that is to be run always does (see ``runner_settings``)."""

    @property
    def runner_settings(self) -> Runner:
        """The runner of a cell that is to be run. Raises ``ValueError`` for one that was read from a report."""
        if self.settings is None:
            raise ValueError(f"the cell {self.id} was read from a report, which does not say how to run it")
        return self.settings

    @property
    def slug(self) -> str:
        """The id as part of a file name."""
        return re.sub(r"[^A-Za-z0-9._-]+", "_", self.id)
