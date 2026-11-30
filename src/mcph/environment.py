"""The environment a ``stdio`` server is started with.

The MCP SDK gives every server a minimal environment (``HOME``, ``PATH`` and a few
other basics). ``mcph.yaml`` adds to it in two ways:

* ``env``: values, in which ``${NAME}`` takes the variable ``NAME`` from the
  environment mcph runs in (``API_KEY: ${API_KEY}``);
* ``env_file``: dotenv files whose variables are used as they are.

From lowest to highest precedence a server gets: the minimal environment, the
``env`` entries, then the variables of the files (a later file wins over an earlier
one). The rest of mcph's own environment is not passed on, so a run does not depend
on whose shell it is, and no value is ever printed: messages name files and
variables only.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from dotenv import dotenv_values
from mcp.client.stdio import get_default_environment

if TYPE_CHECKING:
    from mcph.config import StdioServerConfig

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


def expand(value: str, environ: Mapping[str, str], *, where: str) -> str:
    """Replace each ``${NAME}`` in ``value`` by that variable of ``environ``.

    ``$$`` becomes ``$``. ``where`` says what the value belongs to (``env.API_KEY``),
    for the messages. Raises :class:`EnvError` for a variable that is not set.
    """
    check_references(value, where=where)

    def replace(token: re.Match[str]) -> str:
        name = token.group("name")
        if name is None:  # `$$`
            return "$"
        if name not in environ:
            raise EnvError(f"environment variable {name} is not set (needed by {where})")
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


def server_environment(
    server: StdioServerConfig,
    base_dir: Path,
    environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """What ``mcph.yaml`` adds to the minimal environment of a ``stdio`` server.

    Relative ``env_file`` paths are relative to ``base_dir``, the directory of
    ``mcph.yaml``. ``${NAME}`` references are looked up in ``environ`` (default: the
    environment of this process). An ``env`` entry that a file overrides is not
    evaluated, so an unset variable in it is no error when the file has that variable.
    Raises :class:`EnvError`.
    """
    environ = os.environ if environ is None else environ
    from_files: dict[str, str] = {}
    for name in server.env_file:
        path = Path(name).expanduser()
        from_files.update(read_env_file(path if path.is_absolute() else base_dir / path))

    result = {
        key: expand(value, environ, where=f"env.{key}")
        for key, value in server.env.items()
        if key not in from_files
    }
    result.update(from_files)
    return result


def process_environment(
    server: StdioServerConfig,
    base_dir: Path,
    environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """The whole environment of a ``stdio`` server that mcph starts itself.

    That is the minimal environment the MCP SDK gives every server (``HOME``, ``PATH`` and
    a few more, from this process) with what :func:`server_environment` adds on top. It
    is what ``mcph doctor run`` starts a server with, and what ``mcph proxy --server``
    does too.
    """
    return {**get_default_environment(), **server_environment(server, base_dir, environ)}
