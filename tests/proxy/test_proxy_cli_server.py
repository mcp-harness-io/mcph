"""``mcph proxy --server NAME`` on the command line."""

import json
import os
import re
import sys

import pytest
import yaml
from typer.testing import CliRunner

from mcph.cli import app
from mcph.proxy import relay
from mcph.trace import Message, check_trace, is_complete, read_trace
from proxy_servers import script

runner = CliRunner()
ANSI = re.compile(r"\x1b\[[0-9;]*m")

TOKEN = "tok-1234567890-secret"


def plain(text: str) -> str:
    return ANSI.sub("", text)


def write_config(directory, *servers: dict):
    path = directory / "mcph.yaml"
    path.write_text(yaml.safe_dump({"servers": list(servers)}))
    return path


def stdio_entry(command: list[str], **fields) -> dict:
    return {"name": "local", "transport": "stdio", "command": command[0], "args": command[1:], **fields}


def http_entry(**fields) -> dict:
    return {"name": "docs", "transport": "http", "url": "http://localhost:8080/mcp", **fields}


def invoke(config, *args: str):
    return runner.invoke(app, ["-c", str(config), "proxy", *args])


def only_trace(directory):
    [path] = sorted(directory.rglob("*.jsonl"))
    return read_trace(path)


# --- what must be given -------------------------------------------------------------------------------------


def test_without_a_server_or_a_command_it_says_what_to_give(tmp_path):
    config = write_config(tmp_path, http_entry())

    result = invoke(config)

    assert result.exit_code == 2
    text = plain(result.output)
    assert "give the server command after `--`" in text
    assert "or a server of mcph.yaml with --server NAME" in text


def test_a_server_and_a_command_exclude_each_other(tmp_path):
    config = write_config(tmp_path, http_entry())

    result = invoke(config, "--server", "docs", "--", sys.executable, "x.py")

    assert result.exit_code == 2
    assert "either --server NAME or a command after `--`, not both" in plain(result.output)
    assert not (tmp_path / ".mcph").exists()


def test_an_unknown_server_is_reported_with_the_known_ones(tmp_path):
    config = write_config(tmp_path, http_entry(), stdio_entry(["uv"]))

    result = invoke(config, "--server", "nope")

    assert result.exit_code == 2
    assert "no server named 'nope'" in plain(result.output) and "(known: docs, local)" in plain(result.output)


def test_a_missing_config_is_reported(tmp_path):
    result = runner.invoke(app, ["-c", str(tmp_path / "none.yaml"), "proxy", "--server", "docs"])

    assert result.exit_code == 2
    assert "Config file not found" in plain(result.output)


# --- a stdio server ------------------------------------------------------------------------------------------


def test_a_stdio_server_runs_in_the_directory_of_the_config_with_the_environment_of_its_entry(
    tmp_path, capfd, monkeypatch
):
    monkeypatch.setenv("MCPH_TEST_SHELL", "must not reach the server")
    (tmp_path / ".env").write_text("FROM_FILE=file-value\n")
    server = script(
        tmp_path,
        "who",
        "import os\n"
        "print(os.environ.get('FROM_FILE'), os.environ.get('LITERAL'), "
        "os.environ.get('MCPH_TEST_SHELL'), os.path.realpath(os.getcwd()))",
    )
    config = write_config(tmp_path, stdio_entry(server, env_file=".env", env={"LITERAL": "1"}))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)  # where mcph runs does not matter

    result = invoke(config, "--server", "local")

    captured = capfd.readouterr()
    assert result.exit_code == 0
    assert captured.out == f"file-value 1 None {os.path.realpath(tmp_path)}\n"
    events = only_trace(tmp_path / ".mcph")
    start = events[0]
    assert (start.proxy_mode, start.upstream.transport, start.upstream.name) == ("passthrough", "stdio", "local")
    assert is_complete(events) and events[-1].exit_code == 0
    said = plain(result.output) + captured.err  # the proxy's own lines, and the server's stderr
    assert "mcph proxy: recording to " in said
    assert "mcph proxy: proxying the server local (stdio)" in said


def test_the_exit_code_of_a_stdio_server_is_the_exit_code_of_the_proxy(tmp_path):
    server = script(tmp_path, "fails", "import sys\nsys.exit(5)")
    config = write_config(tmp_path, stdio_entry(server))

    assert invoke(config, "--server", "local").exit_code == 5


def test_a_variable_that_is_not_set_is_an_error_and_no_trace_is_made(tmp_path, monkeypatch):
    monkeypatch.delenv("MCPH_TEST_NOT_SET", raising=False)
    server = script(tmp_path, "never", "print('never runs')")
    config = write_config(tmp_path, stdio_entry(server, env={"KEY": "${MCPH_TEST_NOT_SET}"}))

    result = invoke(config, "--server", "local")

    assert result.exit_code == 1
    assert "Error: environment variable MCPH_TEST_NOT_SET is not set (needed by env.KEY)" in plain(result.output)
    assert not (tmp_path / ".mcph").exists()


# --- an http server ----------------------------------------------------------------------------------------------


@pytest.fixture
def relaying(monkeypatch):
    """Replace the relay: it records one frame that holds the token, and returns 5."""
    seen = {}

    def fake_run(upstream, url, recorder, *, log):
        seen.update(upstream=upstream, url=url)
        recorder.frame(
            "client_to_server",
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"note": TOKEN}}),
        )
        return 5

    monkeypatch.setattr(relay, "run", fake_run)
    monkeypatch.setenv("DOCS_TOKEN", TOKEN)
    return seen


def bearer_entry() -> dict:
    return http_entry(auth={"type": "bearer", "token": "${DOCS_TOKEN}"})


def test_an_http_server_is_relayed_and_the_trace_says_so(tmp_path, relaying):
    config = write_config(tmp_path, bearer_entry())

    result = invoke(config, "--server", "docs")

    assert result.exit_code == 5
    assert relaying["url"] == "http://localhost:8080/mcp"
    events = only_trace(tmp_path / ".mcph")
    start = events[0]
    assert (start.proxy_mode, start.upstream.transport, start.upstream.name, start.upstream.url) == (
        "reserialized",
        "http",
        "docs",
        "http://localhost:8080/mcp",
    )
    assert is_complete(events) and check_trace(events) == []
    assert events[-1].exit_code is None
    assert "mcph proxy: proxying the server docs (http)" in plain(result.output)


def test_the_token_that_goes_to_the_server_is_hidden_in_the_trace(tmp_path, relaying):
    config = write_config(tmp_path, bearer_entry())

    invoke(config, "--server", "docs")

    [path] = sorted((tmp_path / ".mcph").rglob("*.jsonl"))
    assert TOKEN not in path.read_text()
    [message] = [e for e in read_trace(path) if isinstance(e, Message)]
    assert message.redacted == 1


def test_with_no_redact_the_token_stays_in_the_trace(tmp_path, relaying):
    config = write_config(tmp_path, bearer_entry())

    invoke(config, "--server", "docs", "--no-redact")

    [path] = sorted((tmp_path / ".mcph").rglob("*.jsonl"))
    assert TOKEN in path.read_text()
    assert read_trace(path)[0].redaction is False


def test_the_trace_goes_where_it_is_told_to(tmp_path, relaying):
    config = write_config(tmp_path, bearer_entry())
    target = tmp_path / "mine" / "t.jsonl"

    invoke(config, "--server", "docs", "--trace-out", str(target))

    assert is_complete(read_trace(target))
    assert not (tmp_path / ".mcph" / "traces").exists()


def test_a_bearer_variable_that_is_not_set_is_an_error_and_no_trace_is_made(tmp_path, monkeypatch):
    monkeypatch.delenv("DOCS_TOKEN", raising=False)
    config = write_config(tmp_path, bearer_entry())

    result = invoke(config, "--server", "docs")

    assert result.exit_code == 1
    assert "Error: environment variable DOCS_TOKEN is not set (needed by auth.token)" in plain(result.output)
    assert not (tmp_path / ".mcph").exists()


def test_a_trace_that_cannot_be_written_stops_the_proxy_before_anything_runs(tmp_path, relaying):
    config = write_config(tmp_path, bearer_entry())
    existing = tmp_path / "t.jsonl"
    existing.write_text("precious\n")

    result = invoke(config, "--server", "docs", "--trace-out", str(existing))

    assert result.exit_code == 1
    assert "already exists; a trace is never overwritten" in plain(result.output)
    assert existing.read_text() == "precious\n"
    assert relaying == {}  # the relay never ran
