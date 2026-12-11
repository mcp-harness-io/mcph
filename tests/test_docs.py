"""The pages of the documentation site must say what the code does.

The CLI reference lists every command and every option of the real command line, and the YAML
examples on the pages are real configurations: when a command or an option is added, or a key of
``mcph.yaml`` is renamed, these tests fail until the pages are brought up to date.
"""

import json
import re
import shlex
import textwrap
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import typer.main
import yaml
from typer.testing import CliRunner

from mcph.cli import app
from mcph.config import Config, load_config
from mcph.eval.suite import Suite
from mcph.extensions import PackManifest

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
EXAMPLES_DIR = ROOT / "examples"
CLI_PAGE = DOCS / "getting-started" / "cli.md"

# Pages of the site, found by their directory.
SITE_PAGES = sorted(
    [
        DOCS / "index.md",
        *(DOCS / "getting-started").glob("*.md"),
        *(DOCS / "inspect").glob("*.md"),
        *(DOCS / "checks").glob("*.md"),
        *(DOCS / "proxy").glob("*.md"),
        *(DOCS / "agents").glob("*.md"),
        *(DOCS / "evals").glob("*.md"),
        *(DOCS / "extending").glob("*.md"),
        *(DOCS / "reference").glob("*.md"),
    ]
)

# Options that every command has, or that only the program as a whole has.
GENERIC_OPTIONS = {"--help", "--install-completion", "--show-completion", "--config"}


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
    assert len(COMMANDS) >= 14


@pytest.mark.parametrize("path, command", COMMANDS, ids=[" ".join(path) for path, _ in COMMANDS])
def test_the_cli_page_documents_every_option_of_every_command(path: tuple[str, ...], command: Any):
    page = CLI_PAGE.read_text(encoding="utf-8")
    name = " ".join(("mcph", *path))
    assert f"[`{name}`](#" in page, f"the table of commands of {CLI_PAGE.name} lacks {name!r}"

    text = section(page, f"### `{name}`")
    for param in command.params:
        if param.param_type_name != "option" or getattr(param, "hidden", False):
            continue
        for flag in (*param.opts, *param.secondary_opts):
            if flag.startswith("--") and flag not in GENERIC_OPTIONS:
                # The whole flag: `--strict` is not in a page that only has `--stricter`.
                found = re.search(rf"(?<![\w-]){re.escape(flag)}(?![\w-])", text)
                assert found, f"{CLI_PAGE.name}: the section of `{name}` lacks {flag}"


def test_the_cli_page_documents_the_global_option():
    page = CLI_PAGE.read_text(encoding="utf-8")
    assert "`-c`, `--config PATH`" in page
    assert "`--version`" in page
    assert "`-h`, `--help`" in page


SNIPPET = re.compile(r'^--8<-- "(?P<path>[^"]+)"$', re.M)


def expand_snippets(text: str) -> str:
    """What the site makes of ``--8<-- "examples/..."``: the file, pasted in."""
    return SNIPPET.sub(lambda match: (ROOT / match.group("path")).read_text(encoding="utf-8"), text)


def yaml_blocks(page: Path) -> Iterator[tuple[str, str]]:
    """The fenced ``yaml`` blocks of a page (also those in a tab), with their title (``""`` without one)."""
    text = page.read_text(encoding="utf-8")
    fence = r"^(?P<indent> *)```yaml(?: title=\"(?P<title>[^\"]*)\")?\n(?P<body>.*?)^(?P=indent)```"
    for match in re.finditer(fence, text, re.S | re.M):
        yield match.group("title") or "", expand_snippets(textwrap.dedent(match.group("body")))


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
    if isinstance(data, dict) and "version" in data and "name" in data:
        PackManifest.model_validate(data)  # the manifest of a pack, not a mcph.yaml
        return
    if isinstance(data, dict) and not CONFIG_KEYS & data.keys() and data.keys() & {"tasks", "rubrics", "checks"}:
        Suite.model_validate(data)  # a suite file
        return
    if not isinstance(data, dict) or not CONFIG_KEYS & data.keys():
        return  # a piece of a file, such as the auth of a server
    # A piece of mcph.yaml that leaves out the servers (the eval section, the doctor section).
    data.setdefault("servers", [STUB_SERVER])
    Config.model_validate(data)


def test_there_are_yaml_examples_to_check():
    assert len(EXAMPLES) >= 10


EXAMPLE_FOLDERS = sorted(path for path in EXAMPLES_DIR.iterdir() if path.is_dir())


def test_there_are_examples():
    assert [path.name for path in EXAMPLE_FOLDERS] == [
        "acme-pack",
        "client",
        "client-test",
        "docs-server",
        "eval",
        "eval-batch",
        "gateway",
        "oauth-server",
        "orders-server",
        "orders-with-key",
    ]


def test_the_client_example_is_a_program_and_has_no_project():
    folder = EXAMPLES_DIR / "client"
    assert (folder / "client.py").is_file()
    assert (folder / "README.md").is_file()
    assert not (folder / "mcph.yaml").exists()


PROJECT_FOLDERS = [folder for folder in EXAMPLE_FOLDERS if folder.name != "client"]


@pytest.mark.parametrize("folder", PROJECT_FOLDERS, ids=lambda folder: folder.name)
def test_every_example_is_a_valid_project(folder: Path):
    config = load_config(folder / "mcph.yaml")
    assert config.extends[0] == "builtin:core"  # a project may add packs of its own after it
    for server in config.servers:
        if server.transport == "stdio":
            # The server is in the folder of mcph.yaml, where mcph runs it from.
            assert (folder / server.args[-1]).is_file()
    assert (folder / "README.md").is_file()


@pytest.mark.parametrize("folder", EXAMPLE_FOLDERS, ids=lambda folder: folder.name)
def test_every_example_is_on_a_page_and_in_the_examples_readme(folder: Path):
    pages = "\n".join(page.read_text(encoding="utf-8") for page in SITE_PAGES)
    assert f"examples/{folder.name}" in pages, f"no page of the site mentions examples/{folder.name}"
    assert f"[`{folder.name}/`]" in (EXAMPLES_DIR / "README.md").read_text(encoding="utf-8")


def test_every_snippet_of_a_page_is_a_file_of_examples():
    for page in SITE_PAGES:
        for match in SNIPPET.finditer(page.read_text(encoding="utf-8")):
            assert match.group("path").startswith("examples/"), f"{page.name}: {match.group('path')}"
            assert (ROOT / match.group("path")).is_file(), f"{page.name}: {match.group('path')} is not a file"


def test_the_excerpt_of_the_key_server_is_the_top_of_its_file():
    page = (DOCS / "getting-started" / "environment.md").read_text(encoding="utf-8")
    match = re.search(r'```python title="(?P<file>[^"]+) \(the top\)"\n(?P<code>.*?)\n# \.\.\.', page, re.S)
    assert match, "environment.md has no excerpt of the top of the key server"
    assert (ROOT / match.group("file")).read_text(encoding="utf-8").startswith(match.group("code"))


def json_blocks(page: Path) -> Iterator[str]:
    """The fenced ``json`` blocks of a page that are whole documents (a shortened one says so in its title)."""
    text = page.read_text(encoding="utf-8")
    fence = r"^(?P<indent> *)```json(?P<title> title=\"[^\"]*\")?\n(?P<body>.*?)^(?P=indent)```"
    for match in re.finditer(fence, text, re.S | re.M):
        if "shortened" not in (match.group("title") or ""):
            yield textwrap.dedent(match.group("body"))


JSON_EXAMPLES = [
    pytest.param(body, id=f"{page.relative_to(DOCS)}#{number}")
    for page in SITE_PAGES
    for number, body in enumerate(json_blocks(page), start=1)
]


@pytest.mark.parametrize("body", JSON_EXAMPLES)
def test_the_json_examples_are_valid(body: str):
    json.loads(body)  # the configuration of a client, as it is pasted in


def test_there_are_json_examples_to_check():
    assert len(JSON_EXAMPLES) >= 4


RECORDED = [
    "acme-pack", "client", "client-test", "docs-server", "eval", "oauth-server", "orders-server", "orders-with-key",
]  # fmt: skip
"""The examples whose outputs are recorded in their ``outputs/`` by their ``record.sh``."""


@pytest.mark.parametrize("example", RECORDED)
def test_every_recorded_output_is_on_a_page(example: str):
    folder = EXAMPLES_DIR / example
    pages = "\n".join(page.read_text(encoding="utf-8") for page in SITE_PAGES)
    outputs = sorted((folder / "outputs").glob("*.txt"))
    assert outputs
    for output in outputs:
        assert f'--8<-- "examples/{example}/outputs/{output.name}"' in pages, f"{output.name} is not on a page"
        # The first line of a recorded output is the command that was run.
        assert output.read_text(encoding="utf-8").startswith("$ "), output.name
    assert (folder / "record.sh").is_file()


def test_the_client_test_example_keeps_the_trace_of_its_first_run():
    assert (EXAMPLES_DIR / "client-test" / "traces" / "cancel-order.jsonl").is_file()


# The outputs of acme-pack that need no server and no clock: made again here, they must be the recorded ones.
REPEATABLE = ["1-pack-list", "2-doctor-rules", "4-pack-verify", "5-pack-verify-broken", "6-eval-without-judge",
              "7-eval-needs-a-judge", "8-eval-a-rubric-no-pack-has"]  # fmt: skip


@pytest.mark.parametrize("name", REPEATABLE)
def test_the_recorded_outputs_of_the_acme_pack_example_are_what_mcph_says_now(name: str, monkeypatch):
    folder = EXAMPLES_DIR / "acme-pack"
    monkeypatch.chdir(folder)
    recorded = (folder / "outputs" / f"{name}.txt").read_text(encoding="utf-8")
    command, expected = recorded.split("\n", 1)
    assert command.startswith("$ mcph ")

    result = CliRunner().invoke(app, shlex.split(command.removeprefix("$ mcph ")))

    assert result.output.replace(str(ROOT), "/path/to") == expected


def test_the_recorded_trace_of_the_client_test_example_gives_the_recorded_checks(monkeypatch):
    # The last output of the page, made again: a recorded trace held against the suite needs no client.
    folder = EXAMPLES_DIR / "client-test"
    monkeypatch.chdir(folder)

    result = CliRunner().invoke(
        app, ["eval", "run", "suites/cancel.yaml", "--task", "cancel-order", "--trace", "traces/cancel-order.jsonl"]
    )

    recorded = (folder / "outputs" / "6-eval-the-trace.txt").read_text(encoding="utf-8")
    assert result.exit_code == 0, result.output
    assert recorded.split("\n", 1)[1] == result.output


def test_the_eval_example_keeps_the_trace_and_the_two_reports_of_its_runs():
    folder = EXAMPLES_DIR / "eval"
    assert (folder / "traces" / "cancel-an-order.jsonl").is_file()
    for name in ("base", "head"):
        assert (folder / "reports" / f"{name}.json").is_file()


def test_the_broken_project_of_the_eval_example_differs_from_the_good_one_only_in_its_server():
    folder = EXAMPLES_DIR / "eval"
    good, broken = (load_config(folder / name) for name in ("mcph.yaml", "broken.yaml"))
    assert good.servers[0].args == ["../orders-server/server.py"]
    assert broken.servers[0].args == ["broken-server.py"]
    assert (folder / "broken-server.py").is_file()
    assert (good.extends, good.eval) == (broken.extends, broken.eval)  # the same suites, runners and judge


@pytest.mark.parametrize("example", ["client", "eval", "oauth-server"])
def test_the_parts_of_the_outputs_are_cut_from_the_whole(example: str):
    # record.sh cuts the parts out of the recorded text of one run, so they must be lines of it, in order.
    outputs = EXAMPLES_DIR / example / "outputs"
    parts = [path for path in sorted(outputs.glob("*.txt")) if re.match(r"\d+[a-z]-", path.name)]
    assert parts
    for part in parts:
        number = part.name.split("-")[0].rstrip("abcdefghijklmnopqrstuvwxyz")
        (whole,) = outputs.glob(f"{number}-*.txt")
        part_lines = part.read_text(encoding="utf-8").splitlines()
        whole_lines = whole.read_text(encoding="utf-8").splitlines()
        assert part_lines[0] == whole_lines[0], part.name
        rest = iter(whole_lines)
        for line in part_lines[1:]:
            assert line in rest, f"{part.name}: {line!r} is not in {whole.name}, or not in order"


# The outputs of the eval example that need no agent and no judge: made again here, they must be the recorded ones.
EVAL_REPEATABLE = [
    ("4-eval-trace-no-judge", 0),
    ("6-report-print", 0),
    ("7-report-diff", 0),
    ("8-report-diff-fail", 1),
    ("9-report-diff-markdown", 0),
]


@pytest.mark.parametrize("name, exit_code", EVAL_REPEATABLE)
def test_the_recorded_outputs_of_the_eval_example_are_what_mcph_says_now(name: str, exit_code: int, monkeypatch):
    folder = EXAMPLES_DIR / "eval"
    monkeypatch.chdir(folder)
    recorded = (folder / "outputs" / f"{name}.txt").read_text(encoding="utf-8")
    command, expected = recorded.split("\n", 1)
    assert command.startswith("$ mcph ")

    result = CliRunner().invoke(app, shlex.split(command.removeprefix("$ mcph ")))

    assert result.exit_code == exit_code, result.output
    assert result.output == expected


def test_the_recorded_runs_of_the_eval_example_say_how_the_reports_were_made():
    folder = EXAMPLES_DIR / "eval"
    base, head = (
        json.loads((folder / "reports" / f"{name}.json").read_text(encoding="utf-8")) for name in ("base", "head")
    )
    assert base["passed"] is True
    assert head["passed"] is False
    assert str(ROOT) not in json.dumps([base, head])  # nothing of this machine


# More outputs that need no server, no agent and no clock: made again here, they must be the recorded ones.
# (example, output, exit code)
REPEATABLE_OUTPUTS = [
    ("orders-server", "6-doctor-rules", 0),
    ("orders-server", "7-doctor-rules-set", 0),
    ("orders-server", "9-pack-list", 0),
    ("orders-server", "10-config-typo", 2),
    ("orders-server", "11-config-many", 2),
    ("orders-server", "12-config-unknown-rule", 2),
    ("orders-server", "13-config-bad-severity", 2),
    ("orders-with-key", "3-env-not-set", 1),
    ("orders-with-key", "4-dotenv-missing", 1),
    ("docs-server", "4-doctor-token-not-set", 1),
    ("client", "19-trace-print", 0),
    ("client", "20-trace-print-errors", 0),
    ("client", "21-trace-print-down", 0),
    ("client", "22-trace-print-junk", 1),
    ("client", "23-trace-print-gateway", 0),
]


@pytest.mark.parametrize(
    "example, name, exit_code", REPEATABLE_OUTPUTS, ids=[f"{example}/{name}" for example, name, _ in REPEATABLE_OUTPUTS]
)
def test_the_recorded_outputs_are_what_mcph_says_now(example: str, name: str, exit_code: int, monkeypatch):
    folder = EXAMPLES_DIR / example
    monkeypatch.chdir(folder)
    for variable in ("API_KEY", "DOCS_TOKEN"):
        monkeypatch.delenv(variable, raising=False)
    assert not (folder / ".env").exists()
    recorded = (folder / "outputs" / f"{name}.txt").read_text(encoding="utf-8")
    command, expected = recorded.split("\n", 1)
    assert command.startswith("$ mcph ")

    result = CliRunner().invoke(app, shlex.split(command.removeprefix("$ mcph ")))

    assert result.exit_code == exit_code, result.output
    assert result.output.replace(str(ROOT), "/path/to") == expected


def test_the_recorded_traces_of_the_client_example_are_the_ones_the_pages_print():
    traces = EXAMPLES_DIR / "client" / "traces"
    assert sorted(path.name for path in traces.glob("*.jsonl")) == [
        "down.jsonl", "errors.jsonl", "gateway.jsonl", "junk.jsonl", "orders.jsonl",
    ]  # fmt: skip
    for path in traces.glob("*.jsonl"):
        assert str(ROOT) not in path.read_text(encoding="utf-8"), path.name  # nothing of this machine
