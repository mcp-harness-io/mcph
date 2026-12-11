import json
import re
from pathlib import Path

from typer.testing import CliRunner

from mcph.cli import app

runner = CliRunner()

ANSI = re.compile(r"\x1b\[[0-9;]*m")  # Typer forces colors when it detects GitHub Actions
GOLDEN = Path(__file__).parent / "trace" / "golden"


def test_a_trace_is_shown(tmp_path):
    path = GOLDEN / "session_gateway.jsonl"

    result = runner.invoke(app, ["trace", "print", str(path)])

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[0] == f"Trace 20261130T101503Z-3f9a1c ({path})"
    assert '  seq 20  billing.pay {"amount":5}  (called as billing_pay)' in lines
    assert lines[-1] == "Problems: none"


def test_the_problems_of_a_trace_do_not_make_the_command_fail():
    result = runner.invoke(app, ["trace", "print", str(GOLDEN / "session_basic.jsonl")])

    assert result.exit_code == 0, result.output
    assert "  - 1 frame not JSON-RPC (seq 13)" in result.output


def test_a_trace_that_was_cut_short_is_shown_too():
    result = runner.invoke(app, ["trace", "print", str(GOLDEN / "session_cut_short.jsonl")])

    assert result.exit_code == 0, result.output
    assert "cut short, there is no session_end" in result.output


# A short relative path in these two: the error is in a box that wraps what is too long, and the path
# of a test directory is long.


def test_a_file_that_does_not_exist_is_a_usage_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["trace", "print", "missing.jsonl"])

    assert result.exit_code == 2
    assert "does not exist" in result.output


def test_a_directory_is_a_usage_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["trace", "print", "."])

    assert result.exit_code == 2
    assert "is a directory" in result.output


def test_a_file_that_is_not_a_trace_is_an_error_that_names_the_file_and_the_line(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text("not json\n")

    result = runner.invoke(app, ["trace", "print", str(path)])

    assert result.exit_code == 1
    assert result.output.startswith(f"Error: {path}:1: ")


def test_an_empty_file_is_an_error(tmp_path):
    path = tmp_path / "empty.jsonl"
    path.write_text("")

    result = runner.invoke(app, ["trace", "print", str(path)])

    assert result.exit_code == 1
    assert result.output == f"Error: {path}: the trace has no events\n"


def test_a_trace_without_its_first_event_is_an_error(tmp_path):
    lines = (GOLDEN / "session_basic.jsonl").read_text().splitlines()
    path = tmp_path / "headless.jsonl"
    path.write_text("\n".join(lines[1:]) + "\n")

    result = runner.invoke(app, ["trace", "print", str(path)])

    assert result.exit_code == 1
    assert result.output == f"Error: {path}: the trace does not start with session_start\n"


def test_a_trace_that_an_older_reader_could_not_read_is_refused(tmp_path):
    first = json.loads((GOLDEN / "session_basic.jsonl").read_text().splitlines()[0])
    first["schema_version"] = 2
    path = tmp_path / "future.jsonl"
    path.write_text(json.dumps(first) + "\n")

    result = runner.invoke(app, ["trace", "print", str(path)])

    assert result.exit_code == 1
    assert result.output.startswith(f"Error: {path}:1: ")


def test_the_trace_command_on_its_own_shows_its_commands():
    result = runner.invoke(app, ["trace"])

    assert result.exit_code in (0, 2)  # no_args_is_help: 0 before click 8.2, 2 since
    assert "print" in result.output
    assert "check" in result.output


def test_trace_check_valid_file_passes():
    path = GOLDEN / "session_gateway.jsonl"
    result = runner.invoke(app, ["trace", "check", str(path)])

    assert result.exit_code == 0, result.output
    assert f"✓ {path}" in result.output
    assert "valid: 23 messages in 240 ms" in result.output


def test_trace_check_multiple_files_all_pass():
    path1 = GOLDEN / "session_gateway.jsonl"
    path2 = GOLDEN / "session_discover.jsonl"
    result = runner.invoke(app, ["trace", "check", str(path1), str(path2)])

    assert result.exit_code == 0, result.output
    assert f"✓ {path1}" in result.output
    assert f"✓ {path2}" in result.output
    assert "All 2 traces passed." in result.output


def test_trace_check_failing_file_returns_exit_1():
    path = GOLDEN / "session_basic.jsonl"
    result = runner.invoke(app, ["trace", "check", str(path)])

    assert result.exit_code == 1, result.output
    assert f"✗ {path} (FAILED)" in result.output
    assert "- [protocol] frame is not valid JSON-RPC" in result.output


def test_trace_check_strict_mode_fails_on_tool_error():
    path = GOLDEN / "session_discover.jsonl"

    res_normal = runner.invoke(app, ["trace", "check", str(path)])
    assert res_normal.exit_code == 0

    res_strict = runner.invoke(app, ["trace", "check", "--strict", str(path)])
    assert res_strict.exit_code == 1
    assert "returned a tool error" in res_strict.output


def test_trace_check_format_json_passes():
    path = GOLDEN / "session_gateway.jsonl"
    result = runner.invoke(app, ["trace", "check", "--format", "json", str(path)])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["valid"] is True
    assert data["passed"] == 1
    assert data["failed"] == 0
    assert data["results"][0]["valid"] is True


def test_trace_check_format_json_fails():
    path = GOLDEN / "session_basic.jsonl"
    result = runner.invoke(app, ["trace", "check", "--format", "json", str(path)])

    assert result.exit_code == 1, result.output
    data = json.loads(result.output)
    assert data["valid"] is False
    assert data["passed"] == 0
    assert data["failed"] == 1
    assert len(data["results"][0]["diagnostics"]) > 0


def test_trace_check_missing_file_is_usage_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["trace", "check", "missing.jsonl"])

    assert result.exit_code == 2
    assert "does not exist" in result.output


def test_trace_check_directory_is_usage_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["trace", "check", "."])

    assert result.exit_code == 2
    assert "is a directory" in result.output


def test_trace_check_corrupted_file_fails_with_exit_1(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text("invalid json\n")
    result = runner.invoke(app, ["trace", "check", str(path)])

    assert result.exit_code == 1
    assert f"✗ {path} (FAILED)" in result.output
    assert "- [integrity]" in result.output



def test_show_is_not_a_command_of_trace_any_more_it_is_print():
    result = runner.invoke(app, ["trace", "show", str(GOLDEN / "session_basic.jsonl")])

    assert result.exit_code == 2
    assert "No such command 'show'" in " ".join(ANSI.sub("", result.output).replace("│", " ").split())
