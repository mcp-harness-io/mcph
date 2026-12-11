"""Suite files: which checks to apply and with which limits, and the tasks to hold a trace against.

A suite is a YAML file; every key is optional::

    checks:                 # the session checks: on by default, switch one off or set its limit
      no_repeats: 5
      latency_under: 2000   # milliseconds
    tasks:
      - id: where-is-my-order
        prompt: Where is order 1042?
        expect_tools: [orders.get_order]
        forbid_tools: [orders.cancel_order]
        max_tool_calls: 4
        repeat: 5             # this task is run 5 times in each cell, and
        pass_rate: 0.8        # passes when 4 of the 5 runs do
        rubrics: [order-handling]   # scored by this rubric of the file, defined under ``rubrics:``

A rubric is a list of weighted yes/no criteria for a judge to answer (``mcph.eval.rubric``). A name with a dot, as in
``rubrics: [acme.session_hygiene]``, is the id of a rubric of a pack under ``extends`` in ``mcph.yaml`` instead.

How the tasks are run (which agent, which model, which server) is not part of a suite, so that the same
suite can be run in several ways: it is the entry of the suite in ``eval.suites`` of ``mcph.yaml``
(``mcph.eval.config``). A task says only how often it has to be run and how many of its runs have to
pass, because that depends on the task: the entry says it for every task that does not.

Unknown keys are errors, as in ``mcph.yaml``.
"""

from __future__ import annotations

import difflib
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from mcph import DOCS_URL
from mcph.eval.rubric import NAME as RUBRIC_NAME
from mcph.eval.rubric import (
    PACK_RUBRIC_ID,
    ResolvedRubric,
    Rubric,
    RubricOrigin,
    is_pack_rubric,
    merge_rubric,
    rubric_hash,
)

DEFAULT_MAX_REPEATS = 3
"""How many times the same call may be made before ``no_repeats`` finds it a loop."""

_TASK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


class EvalError(Exception):
    """A suite or a trace could not be read, or the question asked of ``mcph eval`` does not make sense."""


class _Strict(BaseModel):
    # Unknown keys are errors, so that a typo does not silently switch a check off.
    model_config = ConfigDict(extra="forbid")


def _is_session_check_name(name: str) -> bool:
    return name in CheckSettings.model_fields



ToolPattern = Annotated[str, Field(min_length=1)]
"""``server.tool`` or just ``tool``, with ``*`` and ``?`` (see :func:`mcph.eval.checks.matches`)."""


class CheckSettings(_Strict):
    """Which session checks run, and their limits. What is not mentioned keeps its default."""

    no_tool_errors: bool = True
    allow_tool_errors: list[ToolPattern] | int = Field(default_factory=list)
    """Calls that may fail without failing ``no_tool_errors``: the tools they are for, or how many."""
    args_match_schema: bool = True
    no_unknown_tools: bool = True
    no_repeats: int | None = DEFAULT_MAX_REPEATS
    """The most times that the same call may be made; ``false`` switches the check off."""
    latency_under: float | None = None
    """The longest an answer may take, in milliseconds; ``false`` (the default) switches the check off."""
    response_size_under: int | None = None
    """The largest an answer may be, in bytes; ``false`` (the default) switches the check off."""
    session_complete: bool = True
    valid_frames: bool = True
    agent_finished: bool = True
    """For a run of an agent (not for a recorded trace): the command exited with 0 within the time limit."""

    @field_validator("no_repeats", mode="before")
    @classmethod
    def _repeats(cls, value: Any) -> Any:
        if value is True:
            return DEFAULT_MAX_REPEATS
        value = None if value is False else value
        if value is not None and not (isinstance(value, int) and value >= 1):
            raise ValueError("must be a number of calls (1 or more), true or false")
        return value

    @field_validator("latency_under", "response_size_under", mode="before")
    @classmethod
    def _limit(cls, value: Any) -> Any:
        if value is False:
            return None
        if value is not None and (isinstance(value, bool) or not isinstance(value, int | float) or value <= 0):
            raise ValueError("must be a number above 0, or false")
        return value

    @field_validator("allow_tool_errors", mode="before")
    @classmethod
    def _allowed(cls, value: Any) -> Any:
        if isinstance(value, bool) or (isinstance(value, int) and value < 0):
            raise ValueError("must be a list of tools, or a number of calls (0 or more)")
        return value


class AnswerCheck(_Strict):
    """What the final text of the agent has to be. Everything that is given has to hold."""

    equals: str | None = None
    """The answer is exactly this (white space around it does not count)."""
    contains: list[str] = Field(default_factory=list)
    """The answer has this text, or all of these texts, in any case."""
    matches: str | None = None
    """A regular expression that has to be found in the answer (``re.search``)."""

    @field_validator("contains", mode="before")
    @classmethod
    def _one_or_several(cls, value: Any) -> Any:
        return [value] if isinstance(value, str) else value

    @field_validator("matches")
    @classmethod
    def _regex(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                re.compile(value)
            except re.error as exc:
                raise ValueError(f"is not a regular expression: {exc}") from exc
        return value

    @model_validator(mode="after")
    def _expects_something(self) -> AnswerCheck:
        if self.equals is None and not self.contains and self.matches is None:
            raise ValueError("give at least one of equals, contains and matches")
        return self


class ExpectedArgs(_Strict):
    """A call to ``tool`` that has these arguments."""

    tool: ToolPattern
    args: dict[str, Any] = Field(min_length=1)
    """The arguments the call has to contain (a subset: nested objects are matched the same way)."""


class Task(_Strict):
    """What a trace has to show for one task."""

    id: str
    prompt: str | None = Field(default=None, min_length=1)
    """What the agent is asked. Needed to run the task; a recorded trace has no use for it."""
    checks: list[Any] = Field(default_factory=list)
    """Checks held against this task: built-in checks, rubrics, custom pack checks, and session overrides."""
    repeat: int | None = Field(default=None, ge=1)
    """How many times this task is run in each cell, when it needs other than what the entry of its suite in
    ``eval.suites`` says. Without it: as many as the entry says (``--repeat`` replaces both)."""
    pass_rate: float | None = Field(default=None, gt=0, le=1)
    """The share of its runs in a cell that has to pass, when that is other than what the entry of its suite
    says (by default every run)."""
    trace: str | None = Field(default=None, min_length=1)
    """The path or directory of recorded traces when replaying this task."""

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not _TASK_ID.fullmatch(value):
            raise ValueError("must start with a letter or digit and have only letters, digits, '_', '-' and '.'")
        return value

    @model_validator(mode="before")
    @classmethod
    def _normalize_checks(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        data = dict(data)
        checks = data.get("checks")
        if checks is None:
            raw_checks: list[Any] = []
        elif isinstance(checks, list):
            raw_checks = list(checks)
        elif isinstance(checks, dict):
            raw_checks = [checks]
        elif isinstance(checks, CheckSettings):
            raw_checks = [{k: getattr(checks, k) for k in checks.model_fields_set}]
        else:
            raw_checks = [checks]

        legacy_fields = [
            "expect_tools",
            "expect_sequence",
            "forbid_tools",
            "max_tool_calls",
            "expect_args",
            "answer",
            "rubrics",
        ]
        for name in legacy_fields:
            if name in data:
                val = data.pop(name)
                if val is not None:
                    raw_checks.append({name: val})
        data["checks"] = raw_checks
        return data

    @field_validator("checks")
    @classmethod
    def _validate_checks(cls, value: list[Any]) -> list[Any]:
        validated = []
        errors = []
        for idx, item in enumerate(value):
            if isinstance(item, str):
                if not item.strip():
                    errors.append(f"checks[{idx}]: check name must not be empty")
                else:
                    validated.append(item.strip())
            elif isinstance(item, dict):
                norm_dict = {}
                for k, v in item.items():
                    if k in ("expect_tools", "expect_sequence", "forbid_tools"):
                        tools = [v] if isinstance(v, str) else list(v)
                        for t_idx, t in enumerate(tools):
                            if not isinstance(t, str) or not t:
                                errors.append(f"{k}[{t_idx}]: String should have at least 1 character")
                        norm_dict[k] = tools
                    elif k == "max_tool_calls":
                        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                            errors.append("max_tool_calls: Input should be greater than or equal to 0")
                        norm_dict[k] = v
                    elif k == "expect_args":
                        items_list = [v] if isinstance(v, dict) else (list(v) if isinstance(v, (list, tuple)) else [v])
                        parsed_args = []
                        for arg_idx, a in enumerate(items_list):
                            if isinstance(a, dict):
                                try:
                                    parsed_args.append(ExpectedArgs.model_validate(a))
                                except ValidationError as exc:
                                    err = exc.errors()[0]
                                    loc_str = _format_loc(err["loc"])
                                    msg = err["msg"].removeprefix("Value error, ")
                                    where = f"expect_args[{arg_idx}].{loc_str}" if loc_str else f"expect_args[{arg_idx}]"
                                    errors.append(f"{where}: {msg}")
                            else:
                                parsed_args.append(a)
                        norm_dict[k] = parsed_args
                    elif k == "answer":
                        if isinstance(v, dict):
                            try:
                                norm_dict[k] = AnswerCheck.model_validate(v)
                            except ValidationError as exc:
                                err = exc.errors()[0]
                                loc_str = _format_loc(err["loc"])
                                msg = err["msg"].removeprefix("Value error, ")
                                where = f"answer.{loc_str}" if loc_str else "answer"
                                errors.append(f"{where}: {msg}")
                        elif isinstance(v, str):
                            norm_dict[k] = AnswerCheck(contains=[v])
                        elif isinstance(v, AnswerCheck):
                            norm_dict[k] = v
                        else:
                            errors.append("answer: must be a mapping or AnswerCheck")
                    elif k == "rubrics":
                        if not isinstance(v, list):
                            errors.append("rubrics: Input should be a valid list")
                        else:
                            for r in v:
                                if not isinstance(r, str) or not r:
                                    errors.append("rubrics: must contain non-empty rubric names")
                            norm_dict["rubrics"] = v
                    elif k == "rubric":
                        if not isinstance(v, str) or not v:
                            errors.append("rubric: must be a non-empty string")
                        else:
                            norm_dict["rubrics"] = [v]

                    elif k in CheckSettings.model_fields:
                        try:
                            CheckSettings.model_validate({k: v})
                        except ValidationError as exc:
                            err = exc.errors()[0]
                            msg = err["msg"].removeprefix("Value error, ")
                            errors.append(f"checks.{k}: {msg}")
                        norm_dict[k] = v
                    elif is_pack_rubric(k):
                        norm_dict[k] = v
                    else:
                        errors.append(f"checks.{k}: Extra inputs are not permitted")
                validated.append(norm_dict)
            elif isinstance(item, (ExpectedArgs, AnswerCheck)):
                validated.append(item)
            else:
                errors.append(f"invalid check specification: {item!r}")
        if errors:
            raise ValueError("\n".join(errors))
        return validated



    @property
    def expect_tools(self) -> list[ToolPattern]:
        tools: list[ToolPattern] = []
        for item in self.checks:
            if isinstance(item, dict) and "expect_tools" in item:
                val = item["expect_tools"]
                tools.extend([val] if isinstance(val, str) else val)
        return tools

    @property
    def expect_sequence(self) -> list[ToolPattern]:
        tools: list[ToolPattern] = []
        for item in self.checks:
            if isinstance(item, dict) and "expect_sequence" in item:
                val = item["expect_sequence"]
                tools.extend([val] if isinstance(val, str) else val)
        return tools

    @property
    def forbid_tools(self) -> list[ToolPattern]:
        tools: list[ToolPattern] = []
        for item in self.checks:
            if isinstance(item, dict) and "forbid_tools" in item:
                val = item["forbid_tools"]
                tools.extend([val] if isinstance(val, str) else val)
        return tools

    @property
    def max_tool_calls(self) -> int | None:
        for item in self.checks:
            if isinstance(item, dict) and "max_tool_calls" in item:
                return item["max_tool_calls"]
        return None

    @property
    def expect_args(self) -> list[ExpectedArgs]:
        args: list[ExpectedArgs] = []
        for item in self.checks:
            if isinstance(item, dict) and "expect_args" in item:
                val = item["expect_args"]
                args.extend(val if isinstance(val, list) else [val])
            elif isinstance(item, ExpectedArgs):
                args.append(item)
        return args

    @property
    def answer(self) -> AnswerCheck | None:
        for item in self.checks:
            if isinstance(item, dict) and "answer" in item:
                return item["answer"]
            elif isinstance(item, AnswerCheck):
                return item
        return None

    @property
    def explicit_rubrics(self) -> list[str]:
        """The ids/names of rubrics explicitly marked via rubric:/rubrics:/rubric."""
        names: list[str] = []
        for item in self.checks:
            if isinstance(item, dict) and "rubrics" in item:
                val = item["rubrics"]
                names.extend([val] if isinstance(val, str) else val)
            elif isinstance(item, dict) and "rubric" in item:
                val = item["rubric"]
                names.extend([val] if isinstance(val, str) else val)
            elif isinstance(item, str) and item.startswith("rubric."):
                names.append(item.removeprefix("rubric."))
        return names

    @property
    def rubrics(self) -> list[str]:
        names: list[str] = []
        for item in self.checks:
            if isinstance(item, dict) and "rubrics" in item:
                val = item["rubrics"]
                names.extend([val] if isinstance(val, str) else val)
            elif isinstance(item, dict) and "rubric" in item:
                val = item["rubric"]
                names.extend([val] if isinstance(val, str) else val)
            elif isinstance(item, str):
                if item.startswith("rubric."):
                    names.append(item.removeprefix("rubric."))
                elif is_pack_rubric(item) or not _is_session_check_name(item):
                    names.append(item)
        return names

    @property
    def pack_rubrics(self) -> list[str]:
        """The ids, among ``rubrics``, of rubrics of packs: what the packs have to provide for this task."""
        return [name for name in self.rubrics if is_pack_rubric(name)]

    @property
    def custom_checks(self) -> list[str]:
        """The ids of custom pack eval checks asked by this task."""
        names: list[str] = []
        for item in self.checks:
            if isinstance(item, str):
                if is_pack_rubric(item) and not item.startswith("rubric."):
                    names.append(item)
            elif isinstance(item, dict):
                for k in item:
                    if is_pack_rubric(k) and k not in ("rubrics", "rubric"):
                        names.append(k)
        return names

    @property
    def session_settings(self) -> dict[str, Any]:
        settings = {}
        for item in self.checks:
            if isinstance(item, dict):
                for k, v in item.items():
                    if k in CheckSettings.model_fields:
                        settings[k] = v
        return settings



class Suite(_Strict):
    checks: CheckSettings = Field(default_factory=CheckSettings)
    rubrics: dict[str, Rubric] = Field(default_factory=dict)
    """What a good run looks like, by name; the tasks that name one are scored by it."""
    tasks: list[Task] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _how_to_run_is_not_here(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if misplaced := [key for key in ("runner", "runners", "target", "matrix") if key in data]:
                raise ValueError(
                    f"{', '.join(misplaced)}: not part of a suite, which says what to check: how the tasks "
                    f"are run is in the entry of the suite in `eval: suites:` of mcph.yaml (see {DOCS_URL}/evals/repeats/)"
                )
            if misplaced := [key for key in ("repeat", "pass_rate") if key in data]:
                raise ValueError(
                    f"{', '.join(misplaced)}: not a key of the suite as a whole: a task has it for itself, and the "
                    "entry of the suite in `eval: suites:` of mcph.yaml "
                    f"has it for every task (see {DOCS_URL}/evals/repeats/#repeats-and-the-pass-rate)"
                )
        return data

    @field_validator("rubrics")
    @classmethod
    def _rubric_names(cls, value: dict[str, Rubric]) -> dict[str, Rubric]:
        for name in value:
            if not RUBRIC_NAME.fullmatch(name):
                raise ValueError(
                    f"the name {name!r} must start with a letter or digit and have only letters, digits, '_' and '-'"
                )
        return value

    @model_validator(mode="after")
    def _tasks_name_rubrics_they_can_have(self) -> Suite:
        """A name without a dot is a rubric of this file; one with a dot has to be the id of a rubric of a pack, which
        is found when the packs are known (:meth:`rubrics_of`), not when the file is read."""
        for task in self.tasks:
            seen_rubrics: set[str] = set()
            for index, name in enumerate(task.rubrics):
                if name in task.rubrics[:index]:
                    raise ValueError(f"the task {task.id!r} is scored by the rubric {name!r} twice")
                if is_pack_rubric(name):
                    if not PACK_RUBRIC_ID.fullmatch(name):
                        raise ValueError(
                            f"the task {task.id!r} is scored by {name!r}: a rubric of a pack is named by its id, "
                            "`namespace.name` (lowercase letters, digits and '_', and '-' in the namespace), and the "
                            "rubrics of this file have no dot"
                        )
                elif name not in self.rubrics and not _is_session_check_name(name):
                    raise ValueError(_unknown_rubric(task.id, name, list(self.rubrics)))

        # Validate local rubric extends targets
        for name, rubric in self.rubrics.items():
            if rubric.extends is not None and not is_pack_rubric(rubric.extends):
                if rubric.extends not in self.rubrics:
                    raise ValueError(_unknown_rubric(name, rubric.extends, list(self.rubrics), extending_rubric=name))
                visited = [name]
                curr = rubric
                while curr.extends is not None and not is_pack_rubric(curr.extends):
                    target = curr.extends
                    if target in visited:
                        cycle = " -> ".join([*visited, target])
                        raise ValueError(f"circular rubric extends in {name!r}: {cycle}")
                    if target not in self.rubrics:
                        raise ValueError(_unknown_rubric(name, target, list(self.rubrics), extending_rubric=name))
                    visited.append(target)
                    curr = self.rubrics[target]
        return self

    @model_validator(mode="after")
    def _ids_are_unique(self) -> Suite:
        seen: set[str] = set()
        for task in self.tasks:
            if task.id in seen:
                raise ValueError(f"the task id {task.id!r} is used twice")
            seen.add(task.id)
        return self

    def settings_for(self, task: Task | None) -> CheckSettings:
        """The settings of the suite, with what ``task`` gives under its own ``checks`` on top."""
        if task is None or not task.session_settings:
            return self.checks
        given_settings = CheckSettings.model_validate(task.session_settings)
        given = {name: getattr(given_settings, name) for name in task.session_settings}
        return self.checks.model_copy(update=given)



    def task_named(self, task_id: str | None) -> Task | None:
        """The task to hold a trace against: the one named, or the only one the suite has.

        ``None`` when the suite has no task and none is named. Raises :class:`EvalError` when the name
        is not a task of the suite, or the suite has several and none is named.
        """
        if task_id is not None:
            for task in self.tasks:
                if task.id == task_id:
                    return task
            known = ", ".join(task.id for task in self.tasks) or "it has none"
            raise EvalError(f"the suite has no task {task_id!r} (known: {known})")
        if len(self.tasks) > 1:
            raise EvalError(
                "the suite has several tasks, so name the one the trace is for with --task "
                f"(known: {', '.join(task.id for task in self.tasks)})"
            )
        return self.tasks[0] if self.tasks else None

    def pack_rubrics_for(self, tasks: Iterable[Task] | Task | None = None) -> list[str]:
        """The ids of pack rubrics needed by the given tasks (or all tasks in the suite),
        including pack rubrics referenced transitively via `extends`."""
        if tasks is None:
            tasks_list = self.tasks
        elif isinstance(tasks, Task):
            tasks_list = [tasks]
        else:
            tasks_list = list(tasks)

        needed: list[str] = []
        for task in tasks_list:
            for name in task.rubrics:
                self._collect_pack_rubrics(name, needed)
        return needed

    def _collect_pack_rubrics(self, name: str, needed: list[str], visited: set[str] | None = None) -> None:
        if visited is None:
            visited = set()
        if name in visited:
            return
        visited.add(name)
        if is_pack_rubric(name):
            if name not in needed:
                needed.append(name)
            return
        if name in self.rubrics:
            rubric = self.rubrics[name]
            if rubric.extends is not None:
                self._collect_pack_rubrics(rubric.extends, needed, visited)

    def rubrics_of(
        self, task: Task | None, pack_rubrics: Mapping[str, ResolvedRubric] | None = None
    ) -> dict[str, ResolvedRubric]:
        """The rubrics that ``task`` names, each found, by the name the task gives it.

        A name without a dot is a rubric of this file (which may extend another rubric). A name with a dot is the
        id of a rubric of a pack, taken from ``pack_rubrics``: the rubrics of the packs under ``extends``, by id
        (``mcph.eval.packs``). Raises :class:`EvalError` for an id that none of them has or an invalid override.
        """
        if task is None:
            return {}
        found: dict[str, ResolvedRubric] = {}
        for name in task.rubrics:
            if is_pack_rubric(name):
                if pack_rubrics is not None and name in pack_rubrics:
                    found[name] = pack_rubrics[name]
                elif name in task.explicit_rubrics:
                    raise EvalError(_unknown_pack_rubric(task.id, name, list(pack_rubrics or ())))
            elif name in self.rubrics:
                found[name] = self._resolve_rubric(task.id, name, pack_rubrics)
            elif name in task.explicit_rubrics:
                raise EvalError(_unknown_rubric(task.id, name, list(self.rubrics)))
        return found


    def _resolve_rubric(
        self,
        task_id: str,
        name: str,
        pack_rubrics: Mapping[str, ResolvedRubric] | None,
        resolving: set[str] | None = None,
    ) -> ResolvedRubric:
        if is_pack_rubric(name):
            if pack_rubrics is not None and name in pack_rubrics:
                return pack_rubrics[name]
            raise EvalError(_unknown_pack_rubric(task_id, name, list(pack_rubrics or ())))

        if name not in self.rubrics:
            raise EvalError(_unknown_rubric(task_id, name, list(self.rubrics)))

        rubric = self.rubrics[name]
        if rubric.extends is None:
            return ResolvedRubric.of(rubric)

        if resolving is None:
            resolving = set()
        if name in resolving:
            raise EvalError(f"the task {task_id!r} has circular rubric extends in {name!r}")
        resolving.add(name)

        base_name = rubric.extends
        if is_pack_rubric(base_name):
            if pack_rubrics is None or base_name not in pack_rubrics:
                raise EvalError(
                    _unknown_pack_rubric(task_id, base_name, list(pack_rubrics or ()), extending_rubric=name)
                )
            base_resolved = pack_rubrics[base_name]
        else:
            if base_name not in self.rubrics:
                raise EvalError(
                    _unknown_rubric(task_id, base_name, list(self.rubrics), extending_rubric=name)
                )
            base_resolved = self._resolve_rubric(task_id, base_name, pack_rubrics, resolving)

        try:
            merged = merge_rubric(rubric, base_resolved.rubric, rubric_name=name)
        except ValueError as exc:
            raise EvalError(str(exc)) from exc

        origin = RubricOrigin(
            hash=rubric_hash(merged),
            pack=base_resolved.origin.pack,
            pack_version=base_resolved.origin.pack_version,
            extends=rubric.extends,
        )
        return ResolvedRubric(merged, origin)


def _unknown_rubric(task_id: str, name: str, known: list[str], extending_rubric: str | None = None) -> str:
    if extending_rubric:
        if not known:
            return (
                f"the task {task_id!r} is scored by the rubric {extending_rubric!r}, which extends {name!r}, "
                "and the file defines no rubrics: they go under `rubrics:` at its top level (a rubric of a pack is named by its id, `namespace.name`)"
            )
        message = f"the task {task_id!r} is scored by the rubric {extending_rubric!r}, which extends {name!r}, which the file does not define (it defines: {', '.join(known)})"
    else:
        if not known:
            return (
                f"the task {task_id!r} is scored by the rubric {name!r}, and the file defines no rubrics: "
                "they go under `rubrics:` at its top level (a rubric of a pack is named by its id, `namespace.name`)"
            )
        message = f"the task {task_id!r} is scored by the rubric {name!r}, which the file does not define (it defines: {', '.join(known)})"
    if closest := difflib.get_close_matches(name, known, n=1):
        message += f": did you mean {closest[0]!r}?"
    return message


def _unknown_pack_rubric(task_id: str, name: str, known: list[str], extending_rubric: str | None = None) -> str:
    if extending_rubric:
        message = f"the task {task_id!r} is scored by the rubric {extending_rubric!r}, which extends {name!r}, which no pack under `extends` provides"
    else:
        message = f"the task {task_id!r} is scored by the rubric {name!r}, which no pack under `extends` provides"
    message += f" (the rubrics of the packs are: {', '.join(known)})" if known else " (no pack has a rubric)"
    closest = difflib.get_close_matches(name, known, n=1)
    message += f": did you mean {closest[0]!r}?" if closest else "."
    return message + " To use the rubric of another pack, add the pack to `extends` in mcph.yaml."


def load_suite(path: str | os.PathLike[str]) -> Suite:
    """Read and validate a suite file. Raises :class:`EvalError` with a readable message on any problem."""
    suite_path = Path(path)
    try:
        text = suite_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise EvalError(f"Suite file not found: {suite_path}") from None
    except OSError as exc:
        raise EvalError(f"Cannot read suite file {suite_path}: {exc.strerror or exc}") from exc

    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise EvalError(f"Invalid YAML in {suite_path}: {_yaml_detail(exc)}") from exc

    if data is None:  # an empty file is a suite with the defaults
        data = {}
    if not isinstance(data, dict):
        raise EvalError(
            f"Invalid suite {suite_path}: the top level must be a mapping (with `checks` and `tasks`), "
            f"not a {type(data).__name__}"
        )
    try:
        return Suite.model_validate(data)
    except ValidationError as exc:
        raise EvalError(_validation_detail(suite_path, exc)) from exc


@dataclass(frozen=True)
class SuiteFile:
    """A suite that was read from its file."""

    name: str
    """What the results call it: the ``name`` of its entry in ``eval.suites`` of ``mcph.yaml``."""
    path: Path
    suite: Suite


def _yaml_detail(exc: yaml.YAMLError) -> str:
    problem = getattr(exc, "problem", None) or str(exc)
    mark = getattr(exc, "problem_mark", None)
    if mark is None:
        return problem
    return f"{problem} (line {mark.line + 1}, column {mark.column + 1})"


def _validation_detail(path: Path, exc: ValidationError) -> str:
    lines = [f"Invalid suite {path}:"]
    for error in exc.errors():
        where = _format_loc(error["loc"])
        message = error["msg"].removeprefix("Value error, ")
        for single_msg in message.split("\n"):
            curr_where = where
            if ": " in single_msg:
                prefix, rest = single_msg.split(": ", 1)
                if curr_where.endswith(".checks"):
                    curr_where = curr_where.removesuffix(".checks") + "." + prefix
                elif not curr_where:
                    curr_where = prefix
                single_msg = rest
            lines.append(f"  {curr_where}: {single_msg}" if curr_where else f"  {single_msg}")
    return "\n".join(lines)




def _format_loc(loc: tuple[int | str, ...]) -> str:
    out = ""
    for part in loc:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += f".{part}" if out else str(part)
    return out
