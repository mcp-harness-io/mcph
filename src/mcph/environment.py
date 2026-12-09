"""The environment of the servers of ``mcph.yaml``: ``${NAME}`` references and dotenv files.

The MCP SDK gives every ``stdio`` server a minimal environment (``HOME``, ``PATH`` and a few
other basics). ``mcph.yaml`` adds to it in two ways:

* ``env``: values, in which ``${NAME}`` takes the variable ``NAME`` from the
  environment mcph runs in (``API_KEY: ${API_KEY}``);
* ``env_file``: dotenv files whose variables are used as they are.

The precedence is the one of Docker Compose. A ``${NAME}`` (in an ``env`` value, or in the
token of an ``http`` server, which is the only other place for one) takes the variable from
the environment mcph runs in, and only if that does not have it from the ``env_file`` files of
the entry: the environment wins over the files. From lowest to highest precedence a ``stdio``
server gets: the minimal environment, the variables of the files (a later file wins over an
earlier one), then the ``env`` entries. The rest of mcph's own environment is not passed on, so
a run does not depend on whose shell it is, and no value is ever printed: messages name files
and variables only.

An ``http`` server has no process to give variables to: its ``env_file`` only holds what the
``${...}`` of its bearer token may refer to.
"""

from __future__ import annotations

import os
import re
from collections import ChainMap
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from dotenv import dotenv_values
from mcp.client.stdio import get_default_environment

if TYPE_CHECKING:
    from mcph.config import HttpServerConfig, StdioServerConfig

# `$$` is a literal `$`; `${NAME}` is a reference; a `${` that is not a well formed
# reference is a mistake (it would otherwise be passed on as it is, and go unnoticed).
_TOKEN = re.compile(r"\$\$|\$\{(?P<name>[A-Za-z_][A-Za-z0-9_]*)\}|\$\{")


class EnvError(Exception):
    """The environment of a server cannot be put together. The message says why."""


def check_references(value: str, *, where: str) -> None:
    """Raise :class:`EnvError` if ``value`` has a ``${`` that does not start a reference.

    This only looks at the syntax; whether the variables are set is for :func:`expand`.
    """
    for token in _TOKEN.finditer(value):
        if token.group(0) == "${":
            raise EnvError(
                f"{where} has a '${{' that is not a variable reference like ${{NAME}} "
                "(write '$${' for a literal one)"
            )


def variables(value: str) -> tuple[str, ...]:
    """The names of the variables ``value`` refers to, in order, each once."""
    names = (token.group("name") for token in _TOKEN.finditer(value))
    return tuple(dict.fromkeys(name for name in names if name is not None))


def expand(
    value: str, environ: Mapping[str, str], *, where: str, files: Sequence[str] = ()
) -> str:
    """Replace each ``${NAME}`` in ``value`` by that variable of ``environ``.

    ``$$`` becomes ``$``. ``where`` says what the value belongs to (``env.API_KEY``),
    for the messages, and ``files`` are the ``env_file`` files that ``environ`` also holds
    the variables of, which the message names for a variable that none of them has.
    Raises :class:`EnvError` for a variable that is not set.
    """
    check_references(value, where=where)

    def replace(token: re.Match[str]) -> str:
        name = token.group("name")
        if name is None:  # `$$`
            return "$"
        if name not in environ:
            looked = f", nor in {' or '.join(files)}" if files else ""
            raise EnvError(f"environment variable {name} is not set{looked} (needed by {where})")
        return environ[name]

    return _TOKEN.sub(replace, value)


def read_env_file(path: Path) -> dict[str, str]:
    """The variables of a dotenv file, as they are written in it.

    Nothing in the file is expanded (not even ``${HOME}``), and a line without a value
    is ignored. Raises :class:`EnvError` if the file is not there, is not a file or
    cannot be read.
    """
    if not path.exists():
        raise EnvError(f"env_file {path} does not exist")
    if not path.is_file():
        raise EnvError(f"env_file {path} is not a file")
    try:
        values = dotenv_values(path, interpolate=False, encoding="utf-8")
    except UnicodeDecodeError:
        raise EnvError(f"env_file {path} is not UTF-8 text") from None
    except OSError as exc:
        raise EnvError(f"cannot read env_file {path}: {exc.strerror or exc}") from exc
    return {name: value for name, value in values.items() if value is not None}


def file_variables(server: StdioServerConfig | HttpServerConfig, base_dir: Path) -> dict[str, str]:
    """The variables of the ``env_file`` files of an entry, a later file winning over an earlier one.

    Relative paths are relative to ``base_dir``, the directory of ``mcph.yaml``. Raises
    :class:`EnvError` for a file that cannot be read.
    """
    variables: dict[str, str] = {}
    for name in server.env_file:
        path = Path(name).expanduser()
        variables.update(read_env_file(path if path.is_absolute() else base_dir / path))
    return variables


def reference_variables(
    server: StdioServerConfig | HttpServerConfig,
    base_dir: Path,
    environ: Mapping[str, str] | None = None,
) -> Mapping[str, str]:
    """What the ``${NAME}`` of an entry may refer to: ``environ``, and behind it the files of the entry.

    ``environ`` is the environment of this process by default. As in Docker Compose, the
    environment wins over the files: a variable that is in both has the value of the environment.
    """
    environ = os.environ if environ is None else environ
    return ChainMap(environ, file_variables(server, base_dir)) if server.env_file else environ


def server_environment(
    server: StdioServerConfig | HttpServerConfig,
    base_dir: Path,
    environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """What ``mcph.yaml`` adds to the minimal environment of a server that mcph starts.

    The variables of the ``env_file`` files, and over them the ``env`` entries (as in Docker
    Compose, where ``environment`` wins over ``env_file``). A ``${NAME}`` in an ``env`` value
    takes the variable from ``environ`` (default: the environment of this process) and, if that
    does not have it, from the files. Relative ``env_file`` paths are relative to ``base_dir``,
    the directory of ``mcph.yaml``. Raises :class:`EnvError`.
    """
    from_files = file_variables(server, base_dir)
    sources = ChainMap(os.environ if environ is None else environ, from_files)
    result = dict(from_files)
    result.update(
        {
            key: expand(value, sources, where=f"env.{key}", files=server.env_file)
            for key, value in server.env.items()
        }
    )
    return result


def process_environment(
    server: StdioServerConfig | HttpServerConfig,
    base_dir: Path,
    environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """The whole environment of a server that mcph starts itself.

    That is the minimal environment the MCP SDK gives every server (``HOME``, ``PATH`` and
    a few more, from this process) with what :func:`server_environment` adds on top. It
    is what ``mcph doctor run`` starts a server with, and what ``mcph proxy --server``
    does too.
    """
    return {**get_default_environment(), **server_environment(server, base_dir, environ)}
