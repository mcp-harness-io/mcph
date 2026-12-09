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

from mcph.environment import EnvError, check_references, variables
from mcph.eval.config import GATEWAY, EvalConfig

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
    """A server that is already running and speaks Streamable HTTP."""

    transport: Literal["http"]
    url: str
    auth: AuthConfig | None = None

    @model_validator(mode="after")
    def _env_file_is_for_a_bearer_token(self) -> HttpServerConfig:
        if self.env_file and not self._accepts_env_file():
            raise ValueError(
                "env_file holds the variables of a bearer token: use it with "
                "`auth: {type: bearer, token: ${NAME}}`, or remove it"
            )
        return self

    def _accepts_env_file(self) -> bool:
        if isinstance(self.auth, BearerAuthConfig | ClientCredentialsAuthConfig):
            return True
        if isinstance(self.auth, OAuthAuthConfig) and (self.auth.client_id or self.auth.client_secret):
            return True
        return False

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("must be an http:// or https:// URL")
        return value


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


class Config(_StrictModel):
    """The contents of ``mcph.yaml``."""

    version: Literal["1"] = CONFIG_VERSION
    servers: list[ServerConfig] = Field(min_length=1)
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
    def _eval_targets_are_servers(self) -> Config:
        names = [server.name for server in self.servers]
        for suite in self.eval.suites:
            for target in suite.target_names():
                if target != GATEWAY and target not in names:
                    raise ValueError(
                        f"eval.suites: the target {target!r} of the suite {suite.name!r} is not a server of this file "
                        f"(known: {', '.join(names)}, and {GATEWAY} for all of them)"
                    )
        return self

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

