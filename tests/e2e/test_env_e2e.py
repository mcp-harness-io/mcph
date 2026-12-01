"""End-to-end tests: the environment of a stdio server, from ``env``, ``${NAME}`` and ``env_file``.

The demo server takes its tool names (``E2E_TOOLS``) and its version (``E2E_VERSION``) from its
environment, and doctor reports both, so the report shows which values the server got.
"""

import re
import sys

import pytest

pytestmark = pytest.mark.e2e


def entry(**fields) -> dict:
    """A ``servers`` entry for the demo server, with the given keys (``env``, ``env_file``)."""
    return {
        "name": "demo",
        "transport": "stdio",
        "command": sys.executable,
        "args": ["server.py"],
        **fields,
    }


def test_the_variables_of_a_dotenv_file_reach_the_server(project):
    (project.root / ".env").write_text("E2E_TOOLS=fromFile,second_tool\nE2E_VERSION=4.5.6\n")
    project.write_config(entry(env_file=".env"))

    result = project.doctor()

    assert result.exit_code == 0, result.output
    assert re.search(r"started in \d+ ms \(e2e-server 4\.5\.6, MCP \S+\), 2 tools", result.output)
    assert "tool 'fromFile' is not snake_case" in result.output


def test_a_reference_takes_a_variable_from_the_environment_mcph_runs_in(project, monkeypatch):
    monkeypatch.setenv("MCPH_E2E_TOOLS", "viaShell")
    project.write_config(entry(env={"E2E_TOOLS": "${MCPH_E2E_TOOLS}"}))

    result = project.doctor()

    assert result.exit_code == 0, result.output
    assert re.search(r"MCP \S+\), 1 tool\b", result.output)
    assert "tool 'viaShell' is not snake_case" in result.output


def test_an_env_entry_wins_over_the_same_variable_in_the_file(project):
    (project.root / ".env").write_text("E2E_TOOLS=fromFile\nE2E_VERSION=1.1.1\n")
    project.write_config(
        entry(env_file=".env", env={"E2E_TOOLS": "fromEnv", "E2E_VERSION": "7.7.7"})
    )

    result = project.doctor()

    assert result.exit_code == 0, result.output
    assert "tool 'fromEnv' is not snake_case" in result.output
    assert "fromFile" not in result.output
    assert "e2e-server 7.7.7" in result.output


def test_a_variable_that_only_the_file_has_is_still_passed_on(project):
    (project.root / ".env").write_text("E2E_TOOLS=fromFile\n")
    project.write_config(entry(env_file=".env", env={"E2E_VERSION": "7.7.7"}))

    result = project.doctor()

    assert result.exit_code == 0, result.output
    assert "tool 'fromFile' is not snake_case" in result.output
    assert "e2e-server 7.7.7" in result.output


def test_a_reference_that_only_the_file_can_satisfy_is_taken_from_the_file(project, monkeypatch):
    monkeypatch.delenv("MCPH_E2E_TOOL", raising=False)
    (project.root / ".env").write_text("MCPH_E2E_TOOL=fromReference\n")
    project.write_config(entry(env_file=".env", env={"E2E_TOOLS": "${MCPH_E2E_TOOL}"}))

    result = project.doctor()

    assert result.exit_code == 0, result.output
    assert "tool 'fromReference' is not snake_case" in result.output


def test_the_environment_wins_over_the_file_for_a_reference(project, monkeypatch):
    """As the shell wins over ``.env`` in Docker Compose: a stale file does not beat what you exported."""
    monkeypatch.setenv("MCPH_E2E_TOOL", "fromShell")
    (project.root / ".env").write_text("MCPH_E2E_TOOL=fromStaleFile\n")
    project.write_config(entry(env_file=".env", env={"E2E_TOOLS": "${MCPH_E2E_TOOL}"}))

    result = project.doctor()

    assert result.exit_code == 0, result.output
    assert "tool 'fromShell' is not snake_case" in result.output
    assert "fromStaleFile" not in result.output


def test_an_env_entry_is_evaluated_even_when_the_file_has_that_variable(project, monkeypatch):
    monkeypatch.delenv("MCPH_E2E_NOT_SET", raising=False)
    (project.root / ".env").write_text("E2E_TOOLS=from_file\n")
    project.write_config(entry(env_file=".env", env={"E2E_TOOLS": "${MCPH_E2E_NOT_SET}"}))

    result = project.doctor()

    assert result.exit_code == 1, result.output
    assert "environment variable MCPH_E2E_NOT_SET is not set, nor in .env (needed by env.E2E_TOOLS)" in result.output


def test_a_later_file_wins_over_an_earlier_one(project):
    (project.root / "base.env").write_text("E2E_TOOLS=fromBase\nE2E_VERSION=1.1.1\n")
    (project.root / "local.env").write_text("E2E_TOOLS=fromLocal\n")
    project.write_config(entry(env_file=["base.env", "local.env"]))

    result = project.doctor()

    assert result.exit_code == 0, result.output
    assert "tool 'fromLocal' is not snake_case" in result.output
    assert "fromBase" not in result.output
    assert "e2e-server 1.1.1" in result.output


def test_the_path_of_the_file_is_relative_to_the_config_not_to_where_mcph_runs(project):
    (project.root / "config").mkdir()
    (project.root / "config" / "orders.env").write_text("E2E_VERSION=3.3.3\n")
    project.write_config(entry(env_file="config/orders.env"))  # mcph runs from another directory

    result = project.doctor()

    assert result.exit_code == 0, result.output
    assert "e2e-server 3.3.3" in result.output


def test_the_variables_of_the_shell_still_do_not_reach_the_server(project, monkeypatch):
    monkeypatch.setenv("E2E_TOOLS", "leakedFromTheShell")
    project.write_config(entry())

    result = project.doctor()

    assert result.exit_code == 0, result.output
    assert "leakedFromTheShell" not in result.output
    assert re.search(r"MCP \S+\), 2 tools", result.output)  # the demo server's own default


def test_an_unset_variable_is_reported_by_name_and_the_server_is_not_started(
    project, monkeypatch, tmp_path
):
    monkeypatch.delenv("MCPH_E2E_UNSET", raising=False)
    pid_file = tmp_path / "server.pid"
    project.write_config(
        entry(env={"E2E_PID_FILE": str(pid_file), "E2E_TOOLS": "${MCPH_E2E_UNSET}"})
    )

    result = project.doctor()

    assert result.exit_code == 1, result.output
    assert (
        "ERROR  environment variable MCPH_E2E_UNSET is not set (needed by env.E2E_TOOLS)"
    ) in result.output
    assert not pid_file.exists()  # the server never ran


def test_a_missing_file_is_reported_by_its_path_for_that_server_only(project):
    project.write_config(
        entry(name="broken", env_file="missing.env"),
        project.demo_server("healthy"),
    )

    result = project.doctor()

    assert result.exit_code == 1, result.output
    assert f"ERROR  env_file {project.root / 'missing.env'} does not exist" in result.output
    assert re.search(r"healthy\n +OK +started in", result.output)  # the other server is checked


def test_commands_that_start_no_server_work_without_the_file(project):
    project.write_config(entry(env_file="missing.env"))

    result = project.mcph("doctor", "rules")

    assert result.exit_code == 0, result.output
    assert "core.tool_name_snake_case" in result.output


def test_a_malformed_reference_is_a_config_error(project):
    project.write_config(entry(env={"E2E_TOOLS": "${"}))

    result = project.doctor()

    assert result.exit_code == 2, result.output
    assert "servers[0].env: the value of E2E_TOOLS has a '${' that is not a variable reference" in (
        result.output
    )


def test_no_value_is_ever_printed(project, tmp_path):
    secret = "very-secret-value-12345"
    (project.root / ".env").write_text(f"API_KEY={secret}\n")
    healthy = entry(env_file=".env")
    failing = entry(name="failing", env_file=".env", env={"E2E_FAIL_ON_START": "1"})
    project.write_config(healthy, failing)

    result = project.doctor()

    assert result.exit_code == 1, result.output
    assert "boom: the demo server refuses to start" in result.output  # it did start, and failed
    assert secret not in result.output
