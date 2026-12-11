"""The ``eval:`` section of ``mcph.yaml``: everything about ``mcph eval``. For now that is its suites, and
for each one how it is run.

``suites`` is a list, as ``servers`` is, and every suite has its own target, runners and matrix::

    eval:
      suites:
        - name: order-tracking                  # unique: letters, digits, _ and -
          path: suites/order-tracking.yaml      # the suite file: its checks and tasks, relative to this file
          target: orders                        # what the agent gets: a server of this file, or `gateway`
          runners:                              # named ways to run an agent (see mcph.eval.runner)
            sonnet: {preset: claude, model: sonnet}
            haiku: {preset: claude, model: haiku}
          runner: sonnet                        # the default runner
          matrix:                               # every task is run once for each combination of these
            runner: [sonnet, haiku]
            target: [orders, gateway]
            exclude: [{runner: haiku, target: gateway}]
          repeat: 5                             # every task is run 5 times in each cell
          pass_rate: 0.8                        # and passes when 4 of the 5 runs do (default: all of them)

Only ``name`` and ``path`` are needed. Without a ``matrix`` there is one cell, the default runner against
the default target, and without ``repeat`` one run of each task in it. A task of the suite file may have
a ``repeat`` and a ``pass_rate`` of its own, which replace these for that task (``mcph.eval.suite``).

``eval`` is an object, and not the list itself, to leave room beside ``suites`` for what concerns ``mcph
eval`` as a whole. That is how the rubrics of the tasks are judged: ``judges`` names the ways (see
``mcph.eval.judge``), ``judge`` is the default one, and a suite may name its own::

    eval:
      judges:
        sonnet: {preset: claude, model: sonnet}
        gpt: {preset: codex}
      judge: sonnet                               # the judge of every suite that names none
      suites:
        - name: order-tracking
          path: suites/order-tracking.yaml
          judge: gpt                              # this suite's own judge
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from itertools import product
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from mcph.eval.cell import Cell
from mcph.eval.judge import Judge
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

    @model_validator(mode="before")
    @classmethod
    def _normalize_agent(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if "agent" in data and "runner" not in data:
                data["runner"] = data.pop("agent")
        return data

    @model_validator(mode="after")
    def _says_something(self) -> CellSpec:
        if not self.model_fields_set:
            raise ValueError("give at least one of runner, model and target")
        return self


class Matrix(_Strict):
    """The axes: every task is run for each combination, except what ``exclude`` leaves out."""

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

    @model_validator(mode="before")
    @classmethod
    def _normalize_agent(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if "agent" in data and "runner" not in data:
                val = data.pop("agent")
                data["runner"] = [val] if isinstance(val, str) else list(val)
            if "agents" in data and "runner" not in data:
                val = data.pop("agents")
                data["runner"] = [val] if isinstance(val, str) else list(val)
        return data

    @field_validator("runner", "model", "target")
    @classmethod
    def _no_value_twice(cls, values: list[str]) -> list[str]:
        for value in values:
            if values.count(value) > 1:
                raise ValueError(f"{value!r} is listed twice")
        return values


class SuiteConfig(_Strict):
    """One suite of ``eval: suites:``: its file, and how it is run."""

    name: str
    path: str
    """The suite file, with its checks and tasks: relative to ``mcph.yaml``."""
    target: Target | None = None
    """What the agent gets by default: a server, or ``gateway``. Without it: the only server, or the
    gateway when there are several."""
    runners: dict[str, Runner] = Field(default_factory=dict)
    runner: str | None = None
    """The runner to use when neither a matrix nor ``--runner`` says. Without it: the only runner."""
    matrix: Matrix | None = None
    repeat: int = Field(default=1, ge=1)
    """How many times every task is run in each cell: an agent does not do the same thing every time.
    A task may need another number: it says so itself."""
    pass_rate: float = Field(default=1.0, gt=0, le=1)
    """The share of the runs of a task in a cell that has to pass: by default every one of them. A task may
    ask for another share."""
    judge: str | None = None
    """The judge of the rubrics of this suite: a name in ``eval: judges:``. Without it, the default judge
    (``eval: judge``)."""
    trace: str | None = None
    """The path or directory of recorded traces when replaying (default: .mcph/traces)."""

    @model_validator(mode="before")
    @classmethod
    def _normalize_agent_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if "agent" in data and "runner" not in data:
                data["runner"] = data.pop("agent")
            if "agents" in data and "runners" not in data:
                data["runners"] = data.pop("agents")
        return data

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        if not _NAME.fullmatch(value):
            raise ValueError(f"the name {_NAME_RULE}")
        return value

    @field_validator("path")
    @classmethod
    def _check_path(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("the path of the suite file must not be empty")
        return value

    @field_validator("runners")
    @classmethod
    def _runner_names(cls, runners: dict[str, Runner]) -> dict[str, Runner]:
        for name in runners:
            if not _NAME.fullmatch(name):
                raise ValueError(f"the runner name {name!r} {_NAME_RULE}")
        return runners

    # --- what to run -------------------------------------------------------------------------------------

    def target_names(self) -> list[str]:
        """Every target this suite names: for the file to check them against its servers."""
        names = [self.target] if self.target else []
        if self.matrix is not None:
            names += self.matrix.target
            names += [spec.target for spec in [*self.matrix.exclude, *self.matrix.include] if spec.target]
        return names

    def default_runner(self, available_runners: Mapping[str, Runner] | None = None) -> str:
        """The runner of a run that nothing else chose. Raises :class:`EvalError` if there is none."""
        runners = self.runners if available_runners is None else available_runners
        if self.runner:
            return self.runner
        if len(runners) == 1:
            return next(iter(runners))
        if not runners:
            raise EvalError(
                f"the suite {self.name!r} has no runner to run an agent with: add `agents:` or `runners:` to it in mcph.yaml, "
                "for example `agents: {claude: {preset: claude}}`"
            )
        raise EvalError(
            f"the suite {self.name!r} has several runners and none is the default: name one in `runner:`, "
            "choose with --runner, or define a `matrix`"
        )

    def plan_cells(
        self,
        servers: Sequence[str],
        *,
        runners: Sequence[str] = (),
        models: Sequence[str] = (),
        targets: Sequence[str] = (),
        available_runners: Mapping[str, Runner] | None = None,
    ) -> list[Cell]:
        """The cells to run: the combinations of the matrix, then its ``include``, without duplicates.

        ``runners``, ``models`` and ``targets`` (the command line) replace the axes of the same name.
        ``servers`` are the names of the servers of ``mcph.yaml``. Raises :class:`EvalError` when a
        name is not a runner or a target, or there is no runner to start with.
        """
        all_runners = self.runners if available_runners is None else dict(available_runners)
        matrix = self.matrix or Matrix()
        default_target = self.target or (servers[0] if len(servers) == 1 else GATEWAY)
        runner_axis = list(runners) or matrix.runner or [self.default_runner(all_runners)]
        model_axis: list[str | None] = list(models) or list(matrix.model) or [None]
        target_axis = list(targets) or matrix.target or [default_target]
        for name in runner_axis:
            if name not in all_runners:
                known = ", ".join(all_runners) or "none are defined"
                raise EvalError(f"{name!r} is not a runner of the suite {self.name!r} (known: {known})")
        for name in target_axis:
            _check_target(name, servers)

        cells: dict[str, Cell] = {}
        grid = [self._cell(r, m, t, all_runners) for r, m, t in product(runner_axis, model_axis, target_axis)]
        for cell in grid:
            if not any(_matches(spec, cell) for spec in matrix.exclude):
                cells.setdefault(cell.id, cell)
        for spec in matrix.include:
            runner = spec.runner or self.default_runner(all_runners)
            cell = self._cell(runner, spec.model, spec.target or default_target, all_runners)
            cells.setdefault(cell.id, cell)
        if not cells:
            raise EvalError(f"the matrix of the suite {self.name!r} leaves no cell to run: `exclude` takes out every combination")
        return list(cells.values())

    def _cell(self, runner: str, model: str | None, target: str, runners_map: Mapping[str, Runner] | None = None) -> Cell:
        runners = self.runners if runners_map is None else runners_map
        settings = runners[runner]
        chosen = model if settings.takes_a_model and model != settings.model else None  # a model it cannot take is no axis
        parts = [runner, *([chosen] if chosen else []), target]
        return Cell(self.name, runner, target, chosen or settings.model, "/".join(parts), settings)


class EvalConfig(_Strict):
    """The ``eval:`` section of ``mcph.yaml``. Without it, or with no ``suites``, there is nothing to run."""

    suites: list[SuiteConfig] = Field(default_factory=list)
    """The suites of ``mcph eval``, each with its file and how an agent is run for it."""
    judges: dict[str, Judge] = Field(default_factory=dict)
    """The ways to judge the rubrics of the tasks, by name (see ``mcph.eval.judge``)."""
    judge: str | None = None
    """The judge of every suite that names none: one of ``judges``. A rubric that has no judge is an error."""

    @field_validator("suites")
    @classmethod
    def _names_are_unique(cls, suites: list[SuiteConfig]) -> list[SuiteConfig]:
        seen: set[str] = set()
        for suite in suites:
            if suite.name in seen:
                raise ValueError(f"duplicate suite name {suite.name!r}")
            seen.add(suite.name)
        return suites

    @field_validator("judges")
    @classmethod
    def _judge_names(cls, judges: dict[str, Judge]) -> dict[str, Judge]:
        for name in judges:
            if not _NAME.fullmatch(name):
                raise ValueError(f"the judge name {name!r} {_NAME_RULE}")
        return judges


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
