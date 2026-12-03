"""The pages of the documentation site must say what the code does.

The CLI reference lists every command and every option of the real command line, and the YAML
examples on the pages are real configurations: when a command or an option is added, or a key of
``mcph.yaml`` is renamed, these tests fail until the pages are brought up to date.
"""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import typer.main
import yaml

from mcph.cli import app
from mcph.config import Config

DOCS = Path(__file__).resolve().parent.parent / "docs"
CLI_PAGE = DOCS / "getting-started" / "cli.md"

# Pages of the site that are written for it, found by their directory or name. The reference pages
# that predate the site are not checked here.
SITE_PAGES = sorted([DOCS / "index.md", *(DOCS / "getting-started").glob("*.md")])

# Options that every command has, or that only the program as a whole has.
GENERIC_OPTIONS = {"--help", "--install-completion", "--show-completion"}


def leaf_commands(group: Any, path: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], Any]]:
    """Every command that does something, with its path: ``("doctor", "run")``.

    Typer carries its own copy of click, so a group is told by its ``commands``, not by its class.
    """
    if hasattr(group, "commands"):
        for name, command in group.commands.items():
            yield from leaf_commands(command, (*path, name))
    else:
        yield path, group


COMMANDS = list(leaf_commands(typer.main.get_command(app)))


def section(page: str, heading: str) -> str:
    """The text under ``heading`` (an exact line), up to the next heading of its level or above."""
    match = re.search(rf"^{re.escape(heading)}\n(.*?)(?=^#{{1,3}} |\Z)", page, re.S | re.M)
    assert match, f"{CLI_PAGE.name} has no section {heading!r}"
    return match.group(1)


def test_there_are_commands_to_check():
    assert len(COMMANDS) >= 15


@pytest.mark.parametrize("path, command", COMMANDS, ids=[" ".join(path) for path, _ in COMMANDS])
def test_the_cli_page_documents_every_option_of_every_command(path: tuple[str, ...], command: Any):
    page = CLI_PAGE.read_text(encoding="utf-8")
    name = " ".join(("mcph", *path))
    assert f"[`{name}`](#" in page, f"the table of commands of {CLI_PAGE.name} lacks {name!r}"

    text = section(page, f"### `{name}`")
    for param in command.params:
        if param.param_type_name != "option":
            continue
        for flag in (*param.opts, *param.secondary_opts):
            if flag.startswith("--") and flag not in GENERIC_OPTIONS:
                # The whole flag: `--strict` is not in a page that only has `--stricter`.
                found = re.search(rf"(?<![\w-]){re.escape(flag)}(?![\w-])", text)
                assert found, f"{CLI_PAGE.name}: the section of `{name}` lacks {flag}"


def test_the_cli_page_documents_the_global_option():
    assert "`-c`, `--config PATH`" in CLI_PAGE.read_text(encoding="utf-8")


def yaml_blocks(page: Path) -> Iterator[tuple[str, str]]:
    """The fenced ``yaml`` blocks of a page, with their title (``""`` without one)."""
    text = page.read_text(encoding="utf-8")
    for match in re.finditer(r"^```yaml(?: title=\"(?P<title>[^\"]*)\")?\n(?P<body>.*?)^```", text, re.S | re.M):
        yield match.group("title") or "", match.group("body")


CONFIG_KEYS = set(Config.model_fields)
STUB_SERVER = {"name": "orders", "transport": "stdio", "command": "python"}

EXAMPLES = [
    pytest.param(body, id=f"{page.relative_to(DOCS)}#{number}")
    for page in SITE_PAGES
    for number, (title, body) in enumerate(yaml_blocks(page), start=1)
    # An example that is meant to be wrong says so in its title.
    if "invalid" not in title
]


@pytest.mark.parametrize("body", EXAMPLES)
def test_the_yaml_examples_are_valid(body: str):
    data = yaml.safe_load(body)  # every example is YAML, whole or in part
    if not isinstance(data, dict) or not CONFIG_KEYS & data.keys():
        return  # a piece of a file, such as the auth of a server
    # A piece of mcph.yaml that leaves out the servers (the eval section, the doctor section).
    data.setdefault("servers", [STUB_SERVER])
    Config.model_validate(data)


def test_there_are_yaml_examples_to_check():
    assert len(EXAMPLES) >= 10
