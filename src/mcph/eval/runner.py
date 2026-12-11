"""How an agent is run: a preset, or a command. One entry of the ``runners`` of a suite in ``mcph.yaml``.

::

    eval:
      suites:
        - name: order-tracking
          path: suites/order-tracking.yaml
          runners:
            sonnet:                 # the `claude` preset: claude -p, in a sandbox (see mcph.eval.claude)
              preset: claude
              model: sonnet
            gpt:                    # the `codex` preset: codex exec, in a sandbox (see mcph.eval.codex)
              preset: codex
            my-agent:               # any command that can be told where its MCP servers are
              command: [my-agent, --model, "{model}", --mcp-config, "{mcp_config}", "{prompt}"]
              model: small
              timeout: 300
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from mcph import DOCS_URL

PLACEHOLDERS = ("prompt", "mcp_config", "server", "task", "workdir", "model")
"""What a ``command`` may have in its arguments, in braces, to be filled in for each task."""

_CLAUDE_OPTIONS = {"max_turns", "max_budget_usd"}


class Runner(BaseModel):
    """How an agent is run: a preset, or a command."""

    # Unknown keys are errors, as in the rest of ``mcph.yaml``.
    model_config = ConfigDict(extra="forbid")

    preset: Literal["claude", "codex", "replay"] | None = None
    """``claude``: ``claude -p`` in a sandbox, with only the server under test (see ``mcph.eval.claude``).
    ``codex``: ``codex exec``, in a sandbox as far as codex lets mcph make one (see ``mcph.eval.codex``).
    ``replay``: replay recorded traces offline without running server or agent subprocesses."""
    trace: str | None = None
    """The path or directory of recorded traces when replaying (default: .mcph/traces)."""
    command: list[str] | None = None
    """The program and its arguments. ``{prompt}``, ``{mcp_config}`` (the file that tells the agent how
    to start the server), ``{server}`` (the name of its entry), ``{task}``, ``{workdir}`` and ``{model}``
    are filled in."""
    timeout: float = Field(default=120.0, gt=0)
    """Seconds a task may take, from the start of the command to its end."""
    model: str | None = Field(default=None, min_length=1)
    """The model: ``--model`` for a preset, ``{model}`` in a command. A matrix may choose another."""
    max_turns: int = Field(default=10, ge=1)
    """Only for ``preset: claude``: the turns the agent may take (``--max-turns``)."""
    max_budget_usd: float = Field(default=1.0, gt=0)
    """Only for ``preset: claude``: what a task may cost, in dollars (``--max-budget-usd``)."""

    @property
    def takes_a_model(self) -> bool:
        """Whether a model can be chosen for it: a preset, or a command that has ``{model}``."""
        return self.preset in ("claude", "codex") or uses(self.command, "{model}")

    @model_validator(mode="after")
    def _a_preset_or_a_command(self) -> Runner:
        if (self.preset is None) == (self.command is None):
            raise ValueError("give either a `preset` (claude, codex, or replay) or a `command`")
        if self.command is None:
            if self.preset == "replay":
                if given := sorted(_CLAUDE_OPTIONS & self.model_fields_set):
                    raise ValueError(f"{', '.join(given)}: only for `preset: claude`")
                return self
            if self.preset == "codex" and (given := sorted(_CLAUDE_OPTIONS & self.model_fields_set)):
                raise ValueError(
                    f"{', '.join(given)}: only for `preset: claude`; `codex exec` has no limit of turns or cost to set "
                    "(`timeout` is the limit of a run)"
                )
            return self
        if given := sorted(_CLAUDE_OPTIONS & self.model_fields_set):
            raise ValueError(f"{', '.join(given)}: only for `preset: claude`, not for a `command`")
        if not self.command or not self.command[0]:
            raise ValueError("a `command` starts with the program to run")
        if not uses(self.command, "{mcp_config}"):
            raise ValueError(
                "the `command` never uses {mcp_config}, so the agent could not reach the server: "
                "put the file where the agent wants its MCP configuration"
            )
        if self.model is not None and not uses(self.command, "{model}"):
            raise ValueError(
                "model: the `command` never uses {model}, so the model could not reach the agent: "
                "put {model} where the agent wants its model"
            )
        words = words_of(self.command)
        if runs_claude(words) and "--strict-mcp-config" not in words:
            raise ValueError(
                "this runs `claude` without --strict-mcp-config, so it would also load the MCP servers that "
                "are configured for you, and act on them: use `preset: claude`, which runs it in a sandbox "
                "with the server under test only, or add --strict-mcp-config (and see "
                f"{DOCS_URL}/agents/sandbox/#the-sandbox for the other flags a sandbox needs)"
            )
        if runs_codex(words) and "--ignore-user-config" not in words:
            raise ValueError(
                "this runs `codex` without --ignore-user-config, so it would also load the MCP servers, plugins and hooks "
                "that are configured for you, and act on them: use `preset: codex`, which runs it with the server under "
                "test only, or add --ignore-user-config (and see "
                f"{DOCS_URL}/agents/sandbox/#the-sandbox for the other flags a sandbox needs)"
            )
        return self


def uses(command: list[str] | None, placeholder: str) -> bool:
    """Whether an argument of the command has the placeholder in it."""
    return any(placeholder in argument for argument in command or [])


def words_of(command: list[str]) -> list[str]:
    """The words of the command, those inside an argument that is a line for a shell included."""
    return [word for argument in command for word in argument.split()]


def runs_claude(words: list[str]) -> bool:
    """Whether the words start the ``claude`` program: as the program, an argument of ``env`` or ``npx``, or in a line for a shell."""
    return any(Path(word).name in ("claude", "claude.exe") for word in words)


def runs_codex(words: list[str]) -> bool:
    """Whether the words start the ``codex`` program, as ``runs_claude`` asks it of ``claude``."""
    return any(Path(word).name in ("codex", "codex.exe") for word in words)
