"""How a rubric is judged: a preset, or a command. One entry of the ``judges`` of ``eval:`` in ``mcph.yaml``.

::

    eval:
      judges:
        sonnet: {preset: claude, model: sonnet}   # `claude -p` with no tool at all (see mcph.eval.judge_backend)
        gpt: {preset: codex}                      # `codex exec`, read-only, with no tool
        ollama: {preset: ollama, model: llama3.2} # local Ollama (OpenAI-compatible HTTP)
        anthropic-batch:                          # Anthropic Message Batches (50% discount)
          preset: anthropic
          model: claude-3-5-sonnet-latest
          api_key: ${ANTHROPIC_API_KEY}
          batch: true
        mine:                                     # any program: the prompt on its standard input, a JSON object on its standard output
          command: [my-judge, --model, "{model}"]
          model: small
          samples: 3
      judge: sonnet                               # the judge of every suite that names none

A judge reads one run and answers, for each criterion of a rubric, ``met``, ``not_met`` or ``cannot_tell`` with its
evidence; mcph does the arithmetic (``mcph.eval.score``).
"""

from __future__ import annotations

from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

from mcph import DOCS_URL
from mcph.environment import EnvError, check_references, variables
from mcph.eval.runner import runs_claude, runs_codex, uses, words_of

JUDGE_PLACEHOLDERS = ("model",)
"""What the ``command`` of a judge may have in its arguments, in braces: the model of the judge."""

API_PRESETS = {"openai", "anthropic", "ollama"}
CLI_PRESETS = {"claude", "codex"}
PRESETS = CLI_PRESETS | API_PRESETS


class Judge(BaseModel):
    """How a rubric is judged: a preset, or a command."""

    # Unknown keys are errors, as in the rest of ``mcph.yaml``.
    model_config = ConfigDict(extra="forbid")

    preset: Literal["claude", "codex", "openai", "anthropic", "ollama"] | None = None
    """``claude`` / ``codex``: CLI tools in a sandbox. ``openai`` / ``anthropic`` / ``ollama``: direct HTTP or
    provider batch APIs."""
    command: list[str] | None = None
    """The program and its arguments: the prompt goes in on its standard input and the answer, a JSON object, is
    looked for in its standard output. ``{model}`` is filled in."""
    model: str | None = Field(default=None, min_length=1)
    """The model: ``--model`` for a preset, ``{model}`` in a command."""
    url: str | None = None
    """For API presets (openai, anthropic, ollama): custom base endpoint URL."""
    api_key: str | None = None
    """For API presets: environment variable reference holding the API key (e.g. ``${OPENAI_API_KEY}``)."""
    batch: bool = False
    """For API presets (openai, anthropic): whether to use the provider's asynchronous Batch API for 50% discount."""
    timeout: float = Field(default=120.0, gt=0)
    """Seconds one judgment may take."""
    samples: int = Field(default=1, ge=1)
    """How many times each judgment is asked: for each criterion the verdict that most answers gave, a tie is
    ``cannot_tell``."""
    concurrency: int = Field(default=4, ge=1)
    """How many judgments are asked at the same time."""
    max_budget_usd: float = Field(default=0.5, gt=0)
    """Only for ``preset: claude``: the most that one judgment may cost, in dollars (``--max-budget-usd``)."""
    max_result_chars: int = Field(default=2000, ge=1)
    """How many characters of the result of a tool the judge is given: more is cut, and it is said so."""

    @property
    def kind(self) -> str:
        """``claude``, ``codex``, ``openai``, ``anthropic``, ``ollama`` or ``command``."""
        return self.preset or "command"

    @property
    def takes_a_model(self) -> bool:
        """Whether a model can be chosen for it: a preset, or a command that has ``{model}``."""
        return self.preset is not None or uses(self.command, "{model}")

    @model_validator(mode="after")
    def _a_preset_or_a_command(self) -> Judge:
        if (self.preset is None) == (self.command is None):
            raise ValueError("give either a `preset` (claude, codex, openai, anthropic, or ollama) or a `command`")
        if self.command is not None:
            if self.url is not None or self.api_key is not None or self.batch:
                raise ValueError("url, api_key, and batch: only for API presets (openai, anthropic, ollama), not for a command")
            if self.preset != "claude" and "max_budget_usd" in self.model_fields_set:
                raise ValueError("max_budget_usd: only for `preset: claude`; `timeout` is the limit of a judgment for the others")
            if not self.command or not self.command[0]:
                raise ValueError("a `command` starts with the program to run")
            if self.model is not None and not uses(self.command, "{model}"):
                raise ValueError(
                    "model: the `command` never uses {model}, so the model could not reach the judge: "
                    "put {model} where the judge wants its model"
                )
            words = words_of(self.command)
            if runs_claude(words) and "--strict-mcp-config" not in words:
                raise ValueError(
                    "this runs `claude` without --strict-mcp-config, so it would also load the MCP servers that "
                    "are configured for you, and could act on them while it reads what the agent and its tools wrote: use "
                    "`preset: claude`, which runs it with no tool at all, or add --strict-mcp-config (and see "
                    f"{DOCS_URL}/evals/judges/#a-judge-has-no-tools for the other flags that keep a judge from having tools)"
                )
            if runs_codex(words) and "--ignore-user-config" not in words:
                raise ValueError(
                    "this runs `codex` without --ignore-user-config, so it would also load the MCP servers, plugins and hooks "
                    "that are configured for you, and act on them while it reads what the agent and its tools wrote: use "
                    "`preset: codex`, which runs it with no tool at all, or add --ignore-user-config (and see "
                    f"{DOCS_URL}/evals/judges/#a-judge-has-no-tools for the other flags that keep a judge from having tools)"
                )
            return self

        if self.preset in CLI_PRESETS:
            if self.url is not None or self.api_key is not None or self.batch:
                raise ValueError(f"url, api_key, and batch: only for API presets (openai, anthropic, ollama), not for `preset: {self.preset}`")
            if self.preset == "codex" and "max_budget_usd" in self.model_fields_set:
                raise ValueError("max_budget_usd: only for `preset: claude`; `timeout` is the limit of a judgment for the others")
            return self

        # API presets (openai, anthropic, ollama)
        if "max_budget_usd" in self.model_fields_set:
            raise ValueError(f"max_budget_usd: only for `preset: claude`; `timeout` is the limit of a judgment for `preset: {self.preset}`")
        if self.preset == "ollama" and self.batch:
            raise ValueError("preset: ollama does not support batch APIs; use `batch: false` or `preset: openai` with a batch-compatible endpoint")
        if self.url is not None:
            parts = urlsplit(self.url)
            if parts.scheme not in ("http", "https") or not parts.netloc:
                raise ValueError("must be an http:// or https:// URL")
        if self.api_key is not None:
            try:
                check_references(self.api_key, where="api_key")
            except EnvError as exc:
                raise ValueError(str(exc)) from None
            if not variables(self.api_key):
                raise ValueError(
                    "the api_key must come from an environment variable, for example "
                    "${OPENAI_API_KEY}; a secret written into mcph.yaml would end up in Git"
                )
        return self
