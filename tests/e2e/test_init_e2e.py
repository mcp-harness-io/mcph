"""End-to-end tests: a config written by ``mcph init`` checks a real server."""

import re
import shlex
import sys

import pytest
from typer.testing import CliRunner

from mcph.cli import app

pytestmark = pytest.mark.e2e


def test_a_scaffolded_config_checks_a_real_server(project):
    command = f"{shlex.quote(sys.executable)} server.py"

    init = CliRunner().invoke(app, ["init", str(project.root), "--server-cmd", command])
    assert init.exit_code == 0, init.output

    result = project.doctor()  # runs mcph -c <project>/mcph.yaml doctor run
    assert result.exit_code == 0, result.output
    assert re.search(r"my-server\n +OK +started in \d+ ms .*, 2 tools", result.output)
    assert "  OK     core.tool_name_snake_case" in result.output.splitlines()
    assert "Warning: no rules" not in result.output  # the core pack is extended


def test_the_scaffolded_config_is_the_one_the_other_commands_read(project, core_pack):
    CliRunner().invoke(app, ["init", str(project.root)])

    result = project.mcph("pack", "list")

    assert result.exit_code == 0, result.output
    assert f"Packs (from {project.config_path})" in result.output
    assert f"core {core_pack.manifest.version} (builtin:core)" in result.output
