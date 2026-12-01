"""Suite files: which checks to apply and with which limits, and the tasks to hold a trace against.

A suite is a YAML file; every key is optional::

    checks:                 # the session checks: on by default, switch one off or set its limit
      no_repeats: 5
      latency_under: 2000   # milliseconds
    runner:                 # how to run an agent (only to run tasks; a recorded trace needs none)
      preset: claude
    target: orders          # the server the agent gets (a server of mcph.yaml, or gateway)
    tasks:
      - id: order-status
        prompt: Where is order 1042?
        expect_tools: [orders.get_order]
        forbid_tools: [orders.cancel_order]
        max_tool_calls: 4

Unknown keys are errors, as in ``mcph.yaml``.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

DEFAULT_MAX_REPEATS = 3
"""How many times the same call may be made before ``no_repeats`` finds it a loop."""

_TASK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


class EvalError(Exception):
    """A suite or a trace could not be read, or the question asked of ``mcph eval`` does not make sense."""


class _Strict(BaseModel):
    # Unknown keys are errors, so that a typo does not silently switch a check off.
    model_config = ConfigDict(extra="forbid")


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
    expect_tools: list[ToolPattern] = Field(default_factory=list)
    """Each of these was called, in any order."""
    expect_sequence: list[ToolPattern] = Field(default_factory=list)
    """These were called in this order (other calls may come between them)."""
    forbid_tools: list[ToolPattern] = Field(default_factory=list)
    """None of these was called."""
    max_tool_calls: int | None = Field(default=None, ge=0)
    """At most this many calls; a call that failed, and a retry, count."""
    expect_args: list[ExpectedArgs] = Field(default_factory=list)
    answer: AnswerCheck | None = None
    checks: CheckSettings = Field(default_factory=CheckSettings)
    """Settings for this task only: what it gives replaces what the suite has."""

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not _TASK_ID.fullmatch(value):
            raise ValueError("must start with a letter or digit and have only letters, digits, '_', '-' and '.'")
        return value


PLACEHOLDERS = ("prompt", "mcp_config", "server", "task", "workdir")
"""What a ``command`` may have in its arguments, in braces, to be filled in for each task."""

_CLAUDE_OPTIONS = {"model", "max_turns", "max_budget_usd"}


class Runner(_Strict):
    """How an agent is run: a preset, or a command."""

    preset: Literal["claude"] | None = None
    """``claude``: ``claude -p`` in a sandbox, with only the server under test (see ``mcph.eval.claude``)."""
    command: list[str] | None = None
    """The program and its arguments. ``{prompt}``, ``{mcp_config}`` (the file that tells the agent how to
    start the server), ``{server}`` (the name of its entry), ``{task}`` and ``{workdir}`` are filled in."""
    timeout: float = Field(default=120.0, gt=0)
    """Seconds a task may take, from the start of the command to its end."""
    model: str | None = None
    """Only for ``preset: claude``: the model (``--model``)."""
    max_turns: int = Field(default=10, ge=1)
    """Only for ``preset: claude``: the turns the agent may take (``--max-turns``)."""
    max_budget_usd: float = Field(default=1.0, gt=0)
    """Only for ``preset: claude``: what a task may cost, in dollars (``--max-budget-usd``)."""

    @model_validator(mode="after")
    def _a_preset_or_a_command(self) -> Runner:
        if (self.preset is None) == (self.command is None):
            raise ValueError("give either a `preset` (claude) or a `command`")
        if self.command is None:
            return self
        if given := sorted(_CLAUDE_OPTIONS & self.model_fields_set):
            raise ValueError(f"{', '.join(given)}: only for `preset: claude`, not for a `command`")
        if not self.command or not self.command[0]:
            raise ValueError("a `command` starts with the program to run")
        if not any("{mcp_config}" in argument for argument in self.command):
            raise ValueError(
                "the `command` never uses {mcp_config}, so the agent could not reach the server: "
                "put the file where the agent wants its MCP configuration"
            )
        words = _words(self.command)
        if _runs_claude(words) and "--strict-mcp-config" not in words:
            raise ValueError(
                "this runs `claude` without --strict-mcp-config, so it would also load the MCP servers that "
                "are configured for you, and act on them: use `preset: claude`, which runs it in a sandbox "
                "with the server under test only, or add --strict-mcp-config (and see the README for the "
                "other flags a sandbox needs)"
            )
        return self


def _words(command: list[str]) -> list[str]:
    """The words of the command, those inside an argument that is a line for a shell included."""
    return [word for argument in command for word in argument.split()]


def _runs_claude(words: list[str]) -> bool:
    """Whether the words start the ``claude`` program: as the program, an argument of ``env`` or ``npx``, or in a line for a shell."""
    return any(Path(word).name in ("claude", "claude.exe") for word in words)


class Suite(_Strict):
    checks: CheckSettings = Field(default_factory=CheckSettings)
    runner: Runner | None = None
    target: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")] | None = None
    """The server of ``mcph.yaml`` that the agent gets, or ``gateway`` for all of them. Without it: the
    only server, or the gateway when there are several."""
    tasks: list[Task] = Field(default_factory=list)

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
        if task is None:
            return self.checks
        given = {name: getattr(task.checks, name) for name in task.checks.model_fields_set}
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
        lines.append(f"  {where}: {message}" if where else f"  {message}")
    return "\n".join(lines)


def _format_loc(loc: tuple[int | str, ...]) -> str:
    out = ""
    for part in loc:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += f".{part}" if out else str(part)
    return out
