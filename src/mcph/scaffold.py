"""The starter ``mcph.yaml`` that ``mcph init`` writes."""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path

import yaml
from pydantic import ValidationError

from mcph.config import DEFAULT_CONFIG_NAME, Config, ConfigError

DEFAULT_EXTENDS = ("builtin:core",)

# Words that may be written without quotes: no spaces, no leading indicator.
_PLAIN = re.compile(r"[A-Za-z0-9_./~][A-Za-z0-9_./~:@+-]*")


class Template(StrEnum):
    """Which starter config to write."""

    MINIMAL = "minimal"
    MULTI_SERVER = "multi-server"
    OAUTH = "oauth"

    @property
    def has_stdio_server(self) -> bool:
        return self is not Template.OAUTH


class ScaffoldError(Exception):
    """The starter config cannot be written as asked."""


_HEADER = """\
# mcph config. Check the servers below with:  mcph doctor run
# It holds no secrets: sign-in tokens are kept outside this file.

# The packs whose rules `mcph doctor run` checks the servers against.
# Without any pack there is no rule. builtin:core has the rules that ship with mcph.
extends:
{extends}

servers:
"""

_STDIO = """\
  - name: my-server
    transport: stdio              # mcph starts this server and talks to it over stdio
    # How to start it; mcph runs it from the directory of this file.
    command: {command}
    args: {args}
    # env:                        # extra environment variables for the server
    #   LOG_LEVEL: WARNING
"""

_HTTP_BEARER = """\
  - name: docs
    transport: http               # a server that is already running; mcph does not start it
    url: http://localhost:8080/mcp
    auth:                         # optional: send a bearer token
      type: bearer
      token_env: DOCS_TOKEN       # the name of an environment variable that holds the token
"""

_HTTP_OAUTH = """\
  - name: docs
    transport: http               # a server that is already running; mcph does not start it
    url: https://example.com/mcp
    auth:
      type: oauth                 # sign in through the browser with: mcph auth login docs
      # scopes: [api.read]
      # ignore_issuer_trailing_slash: true   # only if login stops with an issuer mismatch
"""

_DEFAULT_COMMAND = ("uv", "run", "python", "src/server.py")


def render_config(
    template: Template = Template.MINIMAL,
    *,
    extends: Sequence[str] = DEFAULT_EXTENDS,
    server_command: str | None = None,
) -> str:
    """The text of a starter ``mcph.yaml``.

    ``server_command`` is the command line that starts the ``stdio`` server, split
    like a shell would (the default starts ``src/server.py`` with ``uv``). Raises
    :class:`ScaffoldError` for input that would not make a valid config.
    """
    if server_command is not None and not template.has_stdio_server:
        raise ScaffoldError(
            f"--server-cmd needs a template with a stdio server, not {template.value!r}"
        )
    command, *args = _split(server_command) if server_command is not None else _DEFAULT_COMMAND

    text = _HEADER.format(extends="\n".join(f"  - {_scalar(source)}" for source in extends))
    if template.has_stdio_server:
        text += _STDIO.format(command=_scalar(command), args=json.dumps(args))
    if template is Template.MULTI_SERVER:
        text += "\n" + _HTTP_BEARER
    if template is Template.OAUTH:
        text += _HTTP_OAUTH
    _check(text)
    return text


def write_config(directory: Path, text: str, *, force: bool = False) -> Path:
    """Write ``mcph.yaml`` into ``directory`` (created if needed) and return its path.

    Raises :class:`ScaffoldError` if ``directory`` is a file, or ``mcph.yaml``
    exists and ``force`` is not set; nothing is written then.
    """
    if directory.exists() and not directory.is_dir():
        raise ScaffoldError(f"{directory} is not a directory")
    path = directory / DEFAULT_CONFIG_NAME
    if path.exists() and not force:
        raise ScaffoldError(
            f"{path} already exists; nothing was written (use --force to overwrite it)"
        )
    try:
        directory.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise ScaffoldError(f"cannot write {path}: {exc.strerror or exc}") from exc
    return path


def _split(command_line: str) -> list[str]:
    try:
        words = shlex.split(command_line)
    except ValueError as exc:
        raise ScaffoldError(f"cannot read --server-cmd {command_line!r}: {exc}") from exc
    if not words:
        raise ScaffoldError("--server-cmd must not be empty")
    return words


def _scalar(value: str) -> str:
    """A YAML scalar that reads back as ``value``: plain when that is safe, else quoted.

    Plain is not safe for ``yes``, ``off``, ``null`` or ``123``, which YAML reads as
    something other than a string.
    """
    if _PLAIN.fullmatch(value) and yaml.safe_load(value) == value:
        return value
    return json.dumps(value)


def _check(text: str) -> None:
    """Make sure the text is a valid config, so that init never writes one that is not."""
    try:
        Config.model_validate(yaml.safe_load(text))
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
        raise ScaffoldError(f"that would not be a valid config ({problems})") from exc
    except yaml.YAMLError as exc:  # pragma: no cover - the text is built from quoted parts
        raise ConfigError(f"the starter config is not valid YAML: {exc}") from exc
