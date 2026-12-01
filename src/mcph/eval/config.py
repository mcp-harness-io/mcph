"""The ``eval:`` section of ``mcph.yaml``: where the suites are, how an agent is run, and the matrix.

::

    eval:
      suites: evals                 # a directory, a file, a glob, or a list of them
      target: orders                # what the agent gets: a server of this file, or `gateway`
      runners:                      # named ways to run an agent (see mcph.eval.runner)
        sonnet: {preset: claude, model: sonnet}
        haiku:  {preset: claude, model: haiku}
      runner: sonnet                # the default runner
      matrix:                       # run every suite for each combination of these
        runner: [sonnet, haiku]
        target: [orders, gateway]
        exclude: [{runner: haiku, target: gateway}]

Every key is optional. Without a ``matrix`` there is one run of each task, with the default runner and
the default target.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from itertools import product
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from mcph.eval.cell import Cell
from mcph.eval.runner import Runner
from mcph.eval.suite import EvalError

GATEWAY = "gateway"
"""The target that is every server of ``mcph.yaml`` behind one endpoint."""

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_NAME_RULE = "must start with a letter or digit and have only letters, digits, '_' and '-'"

Target = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CellSpec(_Strict):
    """Some of what makes a cell: an entry of ``exclude`` or ``include``."""

    runner: str | None = None
    model: str | None = Field(default=None, min_length=1)
    target: Target | None = None

    @model_validator(mode="after")
    def _says_something(self) -> CellSpec:
        if not self.model_fields_set:
            raise ValueError("give at least one of runner, model and target")
        return self


class Matrix(_Strict):
    """The axes: every suite is run for each combination, except what ``exclude`` leaves out."""

    runner: list[str] = Field(default_factory=list)
    """Names of runners (default: the default runner)."""
    model: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list)
    """Models, for the runners that take one (default: what the runner says)."""
    target: list[Target] = Field(default_factory=list)
    """Servers, or ``gateway`` (default: the default target)."""
    exclude: list[CellSpec] = Field(default_factory=list)
    """Combinations to leave out: an entry matches the cells that have everything it names."""
    include: list[CellSpec] = Field(default_factory=list)
    """Cells to add to the combinations (what an entry does not name is the default)."""

    @field_validator("runner", "model", "target")
    @classmethod
    def _no_value_twice(cls, values: list[str]) -> list[str]:
        for value in values:
            if values.count(value) > 1:
                raise ValueError(f"{value!r} is listed twice")
        return values


class EvalConfig(_Strict):
    """Settings of ``mcph eval``."""

    suites: list[str] = Field(default_factory=list)
    """Where the suite files are: directories (searched for ``*.yaml``), files, or globs, relative to
    ``mcph.yaml``. Without it: ``evals``, when that directory is there."""
    target: Target | None = None
    """What the agent gets by default: a server, or ``gateway``. Without it: the only server, or the
    gateway when there are several."""
    runners: dict[str, Runner] = Field(default_factory=dict)
    runner: str | None = None
    """The runner to use when neither a matrix nor ``--runner`` says. Without it: the only runner."""
    matrix: Matrix | None = None

    @field_validator("suites", mode="before")
    @classmethod
    def _one_or_several(cls, value: Any) -> Any:
        return [value] if isinstance(value, str) else value

    @field_validator("suites")
    @classmethod
    def _not_empty(cls, values: list[str]) -> list[str]:
        if any(not value.strip() for value in values):
            raise ValueError("a path of suites must not be empty")
        return values

    @field_validator("runners")
    @classmethod
    def _runner_names(cls, runners: dict[str, Runner]) -> dict[str, Runner]:
        for name in runners:
            if not _NAME.fullmatch(name):
                raise ValueError(f"the runner name {name!r} {_NAME_RULE}")
        return runners

    @model_validator(mode="after")
    def _names_of_runners_are_runners(self) -> EvalConfig:
        named: list[tuple[str, str | None]] = [("eval.runner", self.runner)]
        if self.matrix is not None:
            named += [("eval.matrix.runner", name) for name in self.matrix.runner]
            for kind in ("exclude", "include"):
                for number, spec in enumerate(getattr(self.matrix, kind)):
                    named.append((f"eval.matrix.{kind}[{number}].runner", spec.runner))
        for where, name in named:
            if name is None:
                continue
            if name not in self.runners:
                known = ", ".join(self.runners) or "none are defined"
                raise ValueError(f"{where}: {name!r} is not a runner of eval.runners (known: {known})")
        return self

    # --- what to run -------------------------------------------------------------------------------------

    def target_names(self) -> list[str]:
        """Every target this section names: for the file to check them against its servers."""
        names = [self.target] if self.target else []
        if self.matrix is not None:
            names += self.matrix.target
            names += [spec.target for spec in [*self.matrix.exclude, *self.matrix.include] if spec.target]
        return names

    def default_runner(self) -> str:
        """The runner of a run that nothing else chose. Raises :class:`EvalError` if there is none."""
        if self.runner:
            return self.runner
        if len(self.runners) == 1:
            return next(iter(self.runners))
        if not self.runners:
            raise EvalError(
                "there is no runner to run an agent with: add `eval: runners:` to mcph.yaml, "
                "for example `runners: {claude: {preset: claude}}`"
            )
        raise EvalError(
            "there are several runners and none is the default: name one in `eval: runner:`, "
            "choose with --runner, or define a `matrix`"
        )

    def plan_cells(
        self,
        servers: Sequence[str],
        *,
        runners: Sequence[str] = (),
        models: Sequence[str] = (),
        targets: Sequence[str] = (),
    ) -> list[Cell]:
        """The cells to run: the combinations of the matrix, then its ``include``, without duplicates.

        ``runners``, ``models`` and ``targets`` (the command line) replace the axes of the same name.
        ``servers`` are the names of the servers of ``mcph.yaml``. Raises :class:`EvalError` when a
        name is not a runner or a target, or there is no runner to start with.
        """
        matrix = self.matrix or Matrix()
        default_target = self.target or (servers[0] if len(servers) == 1 else GATEWAY)
        runner_axis = list(runners) or matrix.runner or [self.default_runner()]
        model_axis: list[str | None] = list(models) or list(matrix.model) or [None]
        target_axis = list(targets) or matrix.target or [default_target]
        for name in runner_axis:
            if name not in self.runners:
                known = ", ".join(self.runners) or "none are defined"
                raise EvalError(f"{name!r} is not a runner of eval.runners in mcph.yaml (known: {known})")
        for name in target_axis:
            _check_target(name, servers)

        cells: dict[str, Cell] = {}
        grid = [self._cell(r, m, t) for r, m, t in product(runner_axis, model_axis, target_axis)]
        for cell in grid:
            if not any(_matches(spec, cell) for spec in matrix.exclude):
                cells.setdefault(cell.id, cell)
        for spec in matrix.include:
            runner = spec.runner or self.default_runner()
            cell = self._cell(runner, spec.model, spec.target or default_target)
            cells.setdefault(cell.id, cell)
        if not cells:
            raise EvalError("the matrix leaves no cell to run: `exclude` takes out every combination")
        return list(cells.values())

    def _cell(self, runner: str, model: str | None, target: str) -> Cell:
        settings = self.runners[runner]
        chosen = model if settings.takes_a_model and model != settings.model else None  # a model it cannot take is no axis
        parts = [runner, *([chosen] if chosen else []), target]
        return Cell(runner, target, chosen or settings.model, "/".join(parts), settings)


def _check_target(name: str, servers: Sequence[str]) -> None:
    if name != GATEWAY and name not in servers:
        raise EvalError(
            f"the target {name!r} is not a server of mcph.yaml (known: {', '.join(servers)}, "
            f"and {GATEWAY} for all of them)"
        )


def _matches(spec: CellSpec, cell: Cell) -> bool:
    return all(
        getattr(cell, key) == value for key in ("runner", "model", "target") if (value := getattr(spec, key)) is not None
    )
