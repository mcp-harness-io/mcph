"""Loading and validation of ``mcph.yaml``.

The config file declares the MCP servers a project works with: ``stdio``
servers that mcph starts itself, and ``http`` servers that are already running.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    ValidationError,
    field_validator,
    model_validator,
)

from mcph import DOCS_URL
from mcph.environment import EnvError, check_references, variables
from mcph.eval.config import GATEWAY, EvalConfig, SuiteConfig
from mcph.eval.judge import Judge
from mcph.eval.runner import Runner, runs_claude, runs_codex, uses, words_of

DEFAULT_CONFIG_NAME = "mcph.yaml"
CONFIG_VERSION = "1"

_SERVER_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_SCOPE_RE = re.compile(r"[\x21-\x7e]+")  # visible ASCII, no spaces (RFC 6749)
_TRANSPORTS = ("stdio", "http")
_AUTH_TYPES = ("bearer", "oauth", "client_credentials")


class ConfigError(Exception):
    """The config file is missing, unreadable or invalid."""


class _StrictModel(BaseModel):
    # Reject unknown keys so typos (and options that are not supported yet)
    # fail loudly instead of being silently ignored.
    model_config = ConfigDict(extra="forbid")


class _ServerBase(_StrictModel):
    name: str
    primary: bool = False

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        if not _SERVER_NAME_RE.fullmatch(value):
            raise ValueError(
                "must start with a letter or digit and contain only letters, "
                "digits, '_' and '-'"
            )
        return value


class _WithEnvFile(_ServerBase):
    """What a ``stdio`` and an ``http`` server have in common: dotenv files for their variables."""

    env_file: list[str] = Field(default_factory=list)
    """Dotenv files, relative to ``mcph.yaml``. A ``stdio`` server gets their variables; for an
    ``http`` server they are the variables that the ``${...}`` of its bearer token may use. A
    ``${NAME}`` takes the environment mcph runs in first, and the files after it (as in Docker
    Compose); a later file wins over an earlier one."""

    @field_validator("env_file", mode="before")
    @classmethod
    def _one_env_file(cls, value: object) -> object:
        # `env_file: .env` is a list of one file.
        return [value] if isinstance(value, str) else value

    @field_validator("env_file")
    @classmethod
    def _check_env_file(cls, files: list[str]) -> list[str]:
        seen: set[str] = set()
        for name in files:
            if not name.strip():
                raise ValueError("a file name must not be empty")
            if name in seen:
                raise ValueError(f"{name!r} is listed twice")
            seen.add(name)
        return files


class StdioServerConfig(_WithEnvFile):
    """A server that mcph starts as a subprocess and talks to over stdio."""

    transport: Literal["stdio"]
    command: str = Field(min_length=1)
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    """Variables for the server, which win over those of ``env_file``. A value may hold
    ``${NAME}``, which takes that variable from the environment mcph runs in and, if that
    does not have it, from the files (see :mod:`mcph.environment`)."""

    @field_validator("env")
    @classmethod
    def _check_env(cls, env: dict[str, str]) -> dict[str, str]:
        for key, value in env.items():
            try:
                check_references(value, where=f"the value of {key}")
            except EnvError as exc:
                raise ValueError(str(exc)) from None
        return env


class BearerAuthConfig(_StrictModel):
    """Send a bearer token that mcph takes from environment variables.

    The token itself never goes into ``mcph.yaml``: ``token`` is a reference such as
    ``${DOCS_TOKEN}``, written like the references in ``env`` values.
    """

    type: Literal["bearer"]
    token: str

    @model_validator(mode="before")
    @classmethod
    def _token_env_is_gone(cls, data: object) -> object:
        if isinstance(data, dict) and "token_env" in data:
            name = data["token_env"]
            if not (isinstance(name, str) and _ENV_NAME_RE.fullmatch(name)):
                name = "NAME"
            raise ValueError(
                f"`token_env` was replaced by `token`: write `token: ${{{name}}}` instead"
            )
        return data

    @field_validator("token")
    @classmethod
    def _check_token(cls, value: str) -> str:
        try:
            check_references(value, where="the token")
        except EnvError as exc:
            raise ValueError(str(exc)) from None
        if not variables(value):
            raise ValueError(
                "the token must come from an environment variable, for example "
                "${DOCS_TOKEN}; a token written into mcph.yaml would end up in Git"
            )
        return value


class OAuthAuthConfig(_StrictModel):
    """Sign in through the browser with ``mcph server auth login`` or headlessly with client credentials."""

    type: Literal["oauth"] = "oauth"
    client_id: str | None = None
    client_secret: str | None = None
    token_endpoint: str | None = None
    scopes: list[str] = Field(default_factory=list)
    ignore_issuer_trailing_slash: bool = False
    """Accept a server whose metadata announces its authorization server as
    ``https://host/`` while that server's own metadata says ``https://host``.

    The standard (RFC 8414) wants the two to be identical, so this is off by
    default; it tolerates that one difference and nothing else."""

    @field_validator("client_id")
    @classmethod
    def _check_client_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            check_references(value, where="client_id")
        except EnvError as exc:
            raise ValueError(str(exc)) from None
        return value

    @field_validator("client_secret")
    @classmethod
    def _check_client_secret(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            check_references(value, where="client_secret")
        except EnvError as exc:
            raise ValueError(str(exc)) from None
        if not variables(value):
            raise ValueError(
                "the client_secret must come from an environment variable, for example "
                "${CLIENT_SECRET}; a secret written into mcph.yaml would end up in Git"
            )
        return value

    @field_validator("token_endpoint")
    @classmethod
    def _check_token_endpoint(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("must be an http:// or https:// URL")
        return value

    @field_validator("scopes")
    @classmethod
    def _check_scopes(cls, scopes: list[str]) -> list[str]:
        for scope in scopes:
            if not _SCOPE_RE.fullmatch(scope):
                raise ValueError(
                    f"each scope must be a non-empty word without spaces, got {scope!r}"
                )
        return scopes

    @model_validator(mode="after")
    def _check_client_credentials(self) -> OAuthAuthConfig:
        if self.client_secret is not None and self.client_id is None:
            raise ValueError("client_id is required when client_secret is provided")
        return self


class ClientCredentialsAuthConfig(_StrictModel):
    """Sign in headlessly with OAuth 2.1 client_credentials grant."""

    type: Literal["client_credentials"] = "client_credentials"
    client_id: str
    client_secret: str
    token_endpoint: str | None = None
    scopes: list[str] = Field(default_factory=list)
    ignore_issuer_trailing_slash: bool = False

    @field_validator("client_id")
    @classmethod
    def _check_client_id(cls, value: str) -> str:
        try:
            check_references(value, where="client_id")
        except EnvError as exc:
            raise ValueError(str(exc)) from None
        return value

    @field_validator("client_secret")
    @classmethod
    def _check_client_secret(cls, value: str) -> str:
        try:
            check_references(value, where="client_secret")
        except EnvError as exc:
            raise ValueError(str(exc)) from None
        if not variables(value):
            raise ValueError(
                "the client_secret must come from an environment variable, for example "
                "${CLIENT_SECRET}; a secret written into mcph.yaml would end up in Git"
            )
        return value

    @field_validator("token_endpoint")
    @classmethod
    def _check_token_endpoint(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("must be an http:// or https:// URL")
        return value

    @field_validator("scopes")
    @classmethod
    def _check_scopes(cls, scopes: list[str]) -> list[str]:
        for scope in scopes:
            if not _SCOPE_RE.fullmatch(scope):
                raise ValueError(
                    f"each scope must be a non-empty word without spaces, got {scope!r}"
                )
        return scopes


AuthConfig = Annotated[
    BearerAuthConfig | OAuthAuthConfig | ClientCredentialsAuthConfig,
    Field(discriminator="type"),
]


class HttpServerConfig(_WithEnvFile):
    """A server that speaks Streamable HTTP: an external server, or a local server that
    mcph starts as a subprocess and stops when finished."""

    transport: Literal["http"]
    url: str
    auth: AuthConfig | None = None
    command: str | None = Field(default=None, min_length=1)
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    """Variables for the server process (when ``command`` is set), which win over those
    of ``env_file``. A value may hold ``${NAME}`` (see :mod:`mcph.environment`)."""

    @field_validator("env")
    @classmethod
    def _check_env(cls, env: dict[str, str]) -> dict[str, str]:
        for key, value in env.items():
            try:
                check_references(value, where=f"the value of {key}")
            except EnvError as exc:
                raise ValueError(str(exc)) from None
        return env

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("must be an http:// or https:// URL")
        return value

    @model_validator(mode="after")
    def _check_http_server(self) -> HttpServerConfig:
        if self.command is None:
            if self.args:
                raise ValueError("args is only for a server with `command`")
            if self.env:
                raise ValueError("env is only for a server with `command`")
            if self.env_file and not self._accepts_env_file():
                raise ValueError(
                    "env_file holds the variables of a bearer token: use it with "
                    "`auth: {type: bearer, token: ${NAME}}`, or remove it"
                )
        return self

    def _accepts_env_file(self) -> bool:
        if self.command is not None:
            return True
        if isinstance(self.auth, BearerAuthConfig | ClientCredentialsAuthConfig):
            return True
        if isinstance(self.auth, OAuthAuthConfig) and (self.auth.client_id or self.auth.client_secret):
            return True
        return False


ServerConfig = Annotated[
    StdioServerConfig | HttpServerConfig, Field(discriminator="transport")
]


RuleSetting = Literal["error", "warn", "off"]


class DoctorConfig(_StrictModel):
    """Settings of ``mcph doctor``."""

    rules: dict[str, RuleSetting] = Field(default_factory=dict)
    """How serious each rule is: ``error``, ``warn`` or ``off``.

    Rules that are not listed keep their default severity. The ids are checked
    against the rules of the loaded packs, not when the file is read (see
    :func:`mcph.extensions.load_extensions`)."""

    @field_validator("rules", mode="before")
    @classmethod
    def _normalize_settings(cls, rules: object) -> object:
        if not isinstance(rules, dict):
            return rules  # validation reports it
        return {rule_id: _normalize_setting(value) for rule_id, value in rules.items()}


def _normalize_setting(value: object) -> object:
    # YAML reads an unquoted ``off`` as false; severities may be written in any case.
    if value is False:
        return "off"
    return value.lower() if isinstance(value, str) else value


_CLAUDE_AGENT_OPTIONS = {"max_turns", "max_budget_usd"}
_API_PRESETS = {"openai", "anthropic", "ollama"}
_CLI_PRESETS = {"claude", "codex"}


class AgentConfig(_StrictModel):
    """An agent definition that can be used as an eval runner, judge, or in agent test."""

    preset: Literal["claude", "codex", "openai", "anthropic", "ollama", "replay"] | None = None
    command: list[str] | None = None
    model: str | None = Field(default=None, min_length=1)
    url: str | None = None
    api_key: str | None = None
    batch: bool = False
    timeout: float = Field(default=120.0, gt=0)
    max_turns: int = Field(default=10, ge=1)
    max_budget_usd: float | None = Field(default=None, gt=0)
    samples: int = Field(default=1, ge=1)
    concurrency: int = Field(default=4, ge=1)
    max_result_chars: int = Field(default=2000, ge=1)
    trace: str | None = None

    @property
    def takes_a_model(self) -> bool:
        """Whether a model can be chosen for it: a preset, or a command that has ``{model}``."""
        return (self.preset is not None and self.preset not in ("replay",)) or uses(self.command, "{model}")

    @model_validator(mode="after")
    def _check_agent(self) -> AgentConfig:
        if (self.preset is None) == (self.command is None):
            raise ValueError("give either a `preset` (claude, codex, openai, anthropic, ollama, or replay) or a `command`")
        if self.command is not None:
            if self.trace is not None:
                raise ValueError("trace: only for `preset: replay`, not for a command")
            if self.url is not None or self.api_key is not None or self.batch:
                raise ValueError("url, api_key, and batch: only for API presets (openai, anthropic, ollama), not for a command")
            if "max_turns" in self.model_fields_set:
                raise ValueError("max_turns: only for `preset: claude`, not for a `command`")
            if "max_budget_usd" in self.model_fields_set:
                raise ValueError("max_budget_usd: only for `preset: claude`, not for a `command`")
            if not self.command or not self.command[0]:
                raise ValueError("a `command` starts with the program to run")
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

        if self.preset == "replay":
            if self.url is not None or self.api_key is not None or self.batch:
                raise ValueError(f"url, api_key, and batch: only for API presets (openai, anthropic, ollama), not for `preset: {self.preset}`")
            if "max_turns" in self.model_fields_set or "max_budget_usd" in self.model_fields_set:
                given = sorted(_CLAUDE_AGENT_OPTIONS & self.model_fields_set)
                raise ValueError(f"{', '.join(given)}: only for `preset: claude`, not for `preset: {self.preset}`")
            return self

        if self.preset in _CLI_PRESETS:
            if self.trace is not None:
                raise ValueError(f"trace: only for `preset: replay`, not for `preset: {self.preset}`")
            if self.url is not None or self.api_key is not None or self.batch:
                raise ValueError(f"url, api_key, and batch: only for API presets (openai, anthropic, ollama), not for `preset: {self.preset}`")
            if self.preset == "codex":
                if "max_turns" in self.model_fields_set or "max_budget_usd" in self.model_fields_set:
                    given = sorted(_CLAUDE_AGENT_OPTIONS & self.model_fields_set)
                    raise ValueError(
                        f"{', '.join(given)}: only for `preset: claude`; `codex exec` has no limit of turns or cost to set "
                        "(`timeout` is the limit of a run)"
                    )
            return self

        # API presets (openai, anthropic, ollama)
        if self.trace is not None:
            raise ValueError(f"trace: only for `preset: replay`, not for `preset: {self.preset}`")
        if "max_turns" in self.model_fields_set or "max_budget_usd" in self.model_fields_set:
            given = sorted(_CLAUDE_AGENT_OPTIONS & self.model_fields_set)
            raise ValueError(f"{', '.join(given)}: only for `preset: claude`, not for `preset: {self.preset}`")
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

    def as_runner(self) -> Runner:
        """Convert this agent definition to a Runner for eval suites or agent test."""
        if self.preset in _API_PRESETS:
            raise ValueError(
                f"preset: {self.preset} cannot be used as an eval runner: runners execute interactive tool loops "
                "(use claude, codex, replay, or a command)"
            )
        if self.command is not None and not uses(self.command, "{mcp_config}"):
            raise ValueError(
                "the `command` never uses {mcp_config}, so the agent could not reach the server: "
                "put the file where the agent wants its MCP configuration"
            )
        data: dict[str, Any] = {
            "preset": self.preset,
            "command": self.command,
            "model": self.model,
            "timeout": self.timeout,
        }
        if self.preset == "replay":
            data["trace"] = self.trace
        elif self.preset == "claude":
            data["max_turns"] = self.max_turns
            if self.max_budget_usd is not None:
                data["max_budget_usd"] = self.max_budget_usd
        return Runner.model_validate(data)

    def as_judge(self) -> Judge:
        """Convert this agent definition to a Judge for rubrics."""
        if self.preset == "replay":
            raise ValueError("preset: replay cannot be used as a judge: judges evaluate rubrics (use claude, codex, openai, anthropic, ollama, or a command)")
        if self.command is not None:
            for placeholder in ("{mcp_config}", "{server}", "{task}", "{workdir}"):
                if uses(self.command, placeholder):
                    raise ValueError(f"a judge `command` cannot use {placeholder}: a judge has no MCP tools or workspace")
        data: dict[str, Any] = {
            "preset": self.preset,
            "command": self.command,
            "model": self.model,
            "timeout": self.timeout,
            "samples": self.samples,
            "concurrency": self.concurrency,
            "max_result_chars": self.max_result_chars,
        }
        if self.url is not None:
            data["url"] = self.url
        if self.api_key is not None:
            data["api_key"] = self.api_key
        if self.batch:
            data["batch"] = self.batch
        if self.preset == "claude" and self.max_budget_usd is not None:
            data["max_budget_usd"] = self.max_budget_usd
        return Judge.model_validate(data)


class Config(_StrictModel):
    """The contents of ``mcph.yaml``."""

    version: Literal["1"] = CONFIG_VERSION
    servers: list[ServerConfig] = Field(min_length=1)
    agents: dict[str, AgentConfig] = Field(default_factory=dict)
    """Named agents that can be shared across eval runners, rubric judges, and agent test."""
    extends: list[str] = Field(default_factory=list)
    """The packs whose rules doctor uses: directories, or ``builtin:<name>``.

    Without any pack there is no rule."""
    doctor: DoctorConfig = Field(default_factory=DoctorConfig)
    eval: EvalConfig = Field(default_factory=EvalConfig)
    """Everything about ``mcph eval``: for now its ``suites``, each with its file and how an agent is run for it
    (see ``mcph.eval.config``)."""

    _path: Path | None = PrivateAttr(default=None)

    @field_validator("version", mode="before")
    @classmethod
    def _coerce_version(cls, value: object) -> object:
        # YAML reads an unquoted ``version: 1`` as an int.
        if isinstance(value, int) and not isinstance(value, bool):
            return str(value)
        return value

    @field_validator("agents", mode="before")
    @classmethod
    def _normalize_agents(cls, value: object) -> object:
        if not isinstance(value, list):
            return value
        result: dict[str, Any] = {}
        for item in value:
            if not isinstance(item, dict):
                raise ValueError("each agent in the list must be a mapping (e.g. `haiku: {...}` or `- name: haiku`)")
            if "name" in item:
                name = item["name"]
                rest = {k: v for k, v in item.items() if k != "name"}
            elif len(item) == 1:
                name = next(iter(item))
                rest = item[name]
            else:
                raise ValueError("each agent in the list must be a single-key mapping (e.g. `haiku: {...}`) or include `name:`")
            if not isinstance(name, str):
                raise ValueError("an agent name must be a string")
            if name in result:
                raise ValueError(f"duplicate agent name {name!r}")
            result[name] = rest
        return result

    @field_validator("agents")
    @classmethod
    def _check_agent_names(cls, agents: dict[str, AgentConfig]) -> dict[str, AgentConfig]:
        for name in agents:
            if not _SERVER_NAME_RE.fullmatch(name):
                raise ValueError(
                    f"the agent name {name!r} must start with a letter or digit and have only letters, "
                    "digits, '_' and '-'"
                )
        return agents

    @field_validator("extends")
    @classmethod
    def _check_extends(cls, sources: list[str]) -> list[str]:
        seen: set[str] = set()
        for source in sources:
            if not source.strip():
                raise ValueError("a pack source must not be empty")
            if source in seen:
                raise ValueError(f"{source!r} is listed twice")
            seen.add(source)
        return sources

    @model_validator(mode="after")
    def _eval_references_are_valid(self) -> Config:
        names = [server.name for server in self.servers]
        for i, suite in enumerate(self.eval.suites):
            for target in suite.target_names():
                if target != GATEWAY and target not in names:
                    raise ValueError(
                        f"eval.suites: the target {target!r} of the suite {suite.name!r} is not a server of this file "
                        f"(known: {', '.join(names)}, and {GATEWAY} for all of them)"
                    )

            # Check runner references
            known_runners = {**self.agents, **suite.runners}
            named_runners: list[tuple[str, str | None]] = [("runner", suite.runner)]
            if suite.matrix is not None:
                named_runners += [("matrix.runner", r) for r in suite.matrix.runner]
                for kind in ("exclude", "include"):
                    for number, spec in enumerate(getattr(suite.matrix, kind)):
                        named_runners.append((f"matrix.{kind}[{number}].runner", spec.runner))
            for where, runner_name in named_runners:
                if runner_name is None:
                    continue
                if runner_name not in known_runners:
                    known = ", ".join(known_runners) or "none are defined"
                    raise ValueError(f"eval.suites[{i}]: {where}: {runner_name!r} is not a runner of this suite (known: {known})")
                if runner_name in self.agents and runner_name not in suite.runners:
                    try:
                        self.agents[runner_name].as_runner()
                    except ValueError as exc:
                        raise ValueError(f"eval.suites[{i}].runners.{runner_name}: {exc}") from None

        # Check judge references
        known_judges = {**self.agents, **self.eval.judges}
        named_judges: list[tuple[str, str | None]] = [("judge", self.eval.judge)]
        named_judges += [(f"the suite {suite.name!r}: judge", suite.judge) for suite in self.eval.suites]
        for where, judge_name in named_judges:
            if judge_name is None:
                continue
            if judge_name not in known_judges:
                known = f"(known: {', '.join(known_judges)})" if known_judges else "(there are none: add them under `agents:` or `eval.judges:` in mcph.yaml)"
                raise ValueError(f"{where}: {judge_name!r} is not one of the `judges` {known}")
            if judge_name in self.agents and judge_name not in self.eval.judges:
                try:
                    self.agents[judge_name].as_judge()
                except ValueError as exc:
                    raise ValueError(f"{where}: judge {judge_name!r}: {exc}") from None

        return self

    def runners_of(self, suite: SuiteConfig) -> dict[str, Runner]:
        """All available runners for a suite: top-level agents merged with suite-local runners."""
        runners: dict[str, Runner] = {}
        for name, agent in self.agents.items():
            try:
                runners[name] = agent.as_runner()
            except ValueError:
                pass
        runners.update(suite.runners)
        return runners

    def judges(self) -> dict[str, Judge]:
        """All available judges: top-level agents merged with eval.judges."""
        judges: dict[str, Judge] = {}
        for name, agent in self.agents.items():
            try:
                judges[name] = agent.as_judge()
            except ValueError:
                pass
        judges.update(self.eval.judges)
        return judges

    @field_validator("servers")
    @classmethod
    def _check_servers(cls, servers: list[ServerConfig]) -> list[ServerConfig]:
        seen: set[str] = set()
        for server in servers:
            if server.name in seen:
                raise ValueError(f"duplicate server name {server.name!r}")
            seen.add(server.name)
        primaries = [server.name for server in servers if server.primary]
        if len(primaries) > 1:
            raise ValueError(
                "only one server may set 'primary: true', found: "
                + ", ".join(primaries)
            )
        return servers

    @property
    def path(self) -> Path | None:
        """Absolute path of the config file, or ``None`` if built in code."""
        return self._path

    @property
    def base_dir(self) -> Path:
        """Directory containing the config file; server commands run from here.

        Falls back to the current directory for a config built in code.
        """
        return self._path.parent if self._path is not None else Path.cwd()

    @property
    def primary_server(self) -> ServerConfig:
        """The server marked ``primary: true``, or the first one."""
        return next((s for s in self.servers if s.primary), self.servers[0])


def default_config_path() -> Path:
    """Where the config file is looked for when none is given: ``./mcph.yaml``."""
    return Path.cwd() / DEFAULT_CONFIG_NAME


def load_config(path: str | os.PathLike[str] | None = None) -> Config:
    """Read and validate a config file.

    ``path`` defaults to ``mcph.yaml`` in the current working directory.
    Raises :class:`ConfigError` with a readable message on any problem.
    """
    config_path = Path(path) if path is not None else default_config_path()
    try:
        text = config_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ConfigError(f"Config file not found: {config_path}") from None
    except OSError as exc:
        raise ConfigError(
            f"Cannot read config file {config_path}: {exc.strerror or exc}"
        ) from exc

    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"Invalid YAML in {config_path}: {_yaml_detail(exc)}") from exc

    if data is None:  # empty file: let validation report what is missing
        data = {}
    if not isinstance(data, dict):
        raise ConfigError(
            f"Invalid config {config_path}: the top level must be a mapping "
            f"(with a 'servers' list), not a {type(data).__name__}"
        )

    try:
        config = Config.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(_validation_detail(config_path, exc)) from exc

    config._path = Path(os.path.abspath(config_path))
    return config


def _yaml_detail(exc: yaml.YAMLError) -> str:
    problem = getattr(exc, "problem", None) or str(exc)
    mark = getattr(exc, "problem_mark", None)
    if mark is None:
        return problem
    return f"{problem} (line {mark.line + 1}, column {mark.column + 1})"


def _validation_detail(path: Path, exc: ValidationError) -> str:
    lines = [f"Invalid config {path}:"]
    for error in exc.errors():
        loc = _without_union_tag(error["loc"])
        message = error["msg"].removeprefix("Value error, ")
        if error["type"] in ("union_tag_not_found", "union_tag_invalid"):
            # The union's discriminator is the transport, or the auth type.
            if loc[-1:] == ("auth",):
                key, choices = "type", _AUTH_TYPES
            else:
                key, choices = "transport", _TRANSPORTS
            loc = (*loc, key)
            if error["type"] == "union_tag_not_found":
                message = f"Field required ({' or '.join(choices)})"
            else:
                message = "Input should be " + " or ".join(repr(c) for c in choices)
                if key == "transport" and _is_sse(error.get("ctx", {}).get("tag")):
                    message += (
                        ". 'http' is Streamable HTTP; the old HTTP+SSE transport"
                        " is not supported"
                    )
        where = _format_loc(loc)
        lines.append(f"  {where}: {message}" if where else f"  {message}")
    return "\n".join(lines)


def _is_sse(value: object) -> bool:
    return isinstance(value, str) and value.strip().lower() == "sse"


def _without_union_tag(loc: tuple[int | str, ...]) -> tuple[int | str, ...]:
    # For errors inside a server entry (or its ``auth``) pydantic inserts the
    # matched variant ("stdio", "http", "bearer", "oauth"); that is not a key in
    # the YAML.
    if not (len(loc) > 2 and loc[0] == "servers" and isinstance(loc[1], int)):
        return loc
    if loc[2] in _TRANSPORTS:
        loc = loc[:2] + loc[3:]
    if len(loc) > 3 and loc[2] == "auth" and loc[3] in _AUTH_TYPES:
        loc = loc[:3] + loc[4:]
    return loc


def _format_loc(loc: tuple[int | str, ...]) -> str:
    out = ""
    for part in loc:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += f".{part}" if out else str(part)
    return out


def config_json_schema() -> dict[str, Any]:
    """The JSON Schema of ``mcph.yaml``."""
    return Config.model_json_schema()

