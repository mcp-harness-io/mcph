import re

import pytest
from typer.testing import CliRunner

from mcph.cli import app
from mcph.trace import Message, check_trace, is_complete, read_trace
from proxy_servers import say, script

runner = CliRunner()
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def plain(text: str) -> str:
    return ANSI.sub("", text)


def traces_under(directory):
    return sorted(directory.rglob("*.jsonl"))


def test_the_command_after_the_dashes_is_run_and_what_it_says_reaches_stdout(tmp_path, capfd):
    server = say(tmp_path, "server", b'{"jsonrpc":"2.0","method":"notifications/hello"}\n')
    trace = tmp_path / "t.jsonl"

    result = runner.invoke(app, ["proxy", "--trace-out", str(trace), "--", *server])

    captured = capfd.readouterr()
    assert result.exit_code == 0
    assert captured.out == '{"jsonrpc":"2.0","method":"notifications/hello"}\n'  # nothing else
    assert f"mcph proxy: recording to {trace}" in plain(result.output) + captured.err
    events = read_trace(trace)
    assert check_trace(events) == [] and is_complete(events)
    [message] = [e for e in events if isinstance(e, Message)]
    assert (message.direction, message.method) == ("server_to_client", "notifications/hello")


def test_options_of_the_server_command_are_not_taken_for_options_of_mcph(tmp_path, capfd):
    server = script(tmp_path, "args", "import sys; print(sys.argv[1:])")

    result = runner.invoke(
        app, ["proxy", "--trace-out", str(tmp_path / "t.jsonl"), "--", *server, "--trace-out", "x", "--no-redact", "-v"]
    )

    assert result.exit_code == 0
    assert capfd.readouterr().out == "['--trace-out', 'x', '--no-redact', '-v']\n"


def test_the_exit_code_of_the_server_is_the_exit_code_of_the_command(tmp_path):
    server = say(tmp_path, "fails", b"", code=5)

    result = runner.invoke(app, ["proxy", "--trace-out", str(tmp_path / "t.jsonl"), "--", *server])

    assert result.exit_code == 5


def test_a_command_that_does_not_exist_exits_with_127(tmp_path):
    result = runner.invoke(
        app, ["proxy", "--trace-out", str(tmp_path / "t.jsonl"), "--", str(tmp_path / "nope")]
    )

    assert result.exit_code == 127
    assert "mcph proxy: cannot start" in plain(result.output)
    assert is_complete(read_trace(tmp_path / "t.jsonl"))


def test_without_a_command_it_says_what_to_give(tmp_path):
    result = runner.invoke(app, ["proxy"])

    assert result.exit_code == 2
    assert "give the server command after `--`" in plain(result.output)
    assert "mcph proxy -- uv run python src/server.py" in plain(result.output)


def test_a_trace_that_cannot_be_written_stops_everything_before_the_server_starts(tmp_path):
    marker = tmp_path / "server-started"
    server = script(tmp_path, "marker", f"open({str(marker)!r}, 'w').close()")
    existing = tmp_path / "t.jsonl"
    existing.write_text("precious\n")

    result = runner.invoke(app, ["proxy", "--trace-out", str(existing), "--", *server])

    assert result.exit_code == 1
    assert "already exists; a trace is never overwritten" in plain(result.output)
    assert existing.read_text() == "precious\n"
    assert not marker.exists()  # the server was never started


def test_secrets_are_hidden_in_the_trace_by_default(tmp_path, capfd):
    server = say(tmp_path, "server", b'{"jsonrpc":"2.0","id":1,"result":{"access_token":"tok-1234567890"}}\n')
    trace = tmp_path / "t.jsonl"

    runner.invoke(app, ["proxy", "--trace-out", str(trace), "--", *server])

    assert 'tok-1234567890' in capfd.readouterr().out  # the client still gets the real frame
    assert "tok-1234567890" not in trace.read_text()
    assert read_trace(trace)[0].redaction is True


def test_no_redact_leaves_the_secrets_and_the_header_says_so(tmp_path, capfd):
    server = say(tmp_path, "server", b'{"jsonrpc":"2.0","id":1,"result":{"access_token":"tok-1234567890"}}\n')
    trace = tmp_path / "t.jsonl"

    runner.invoke(app, ["proxy", "--trace-out", str(trace), "--no-redact", "--", *server])

    assert "tok-1234567890" in trace.read_text()
    assert read_trace(trace)[0].redaction is False


def test_the_trace_goes_to_the_current_directory_by_default(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["proxy", "--", *say(tmp_path, "server", b"")])

    assert result.exit_code == 0
    [trace] = traces_under(tmp_path / ".mcph")
    assert trace.parent == tmp_path / ".mcph" / "traces"
    assert re.fullmatch(r"\d{8}T\d{6}Z-[0-9a-f]{6}\.jsonl", trace.name)
    assert (tmp_path / ".mcph" / ".gitignore").read_text() == "*\n"


def test_the_trace_goes_next_to_the_config_file_when_there_is_one(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(tmp_path)  # not the directory of the config

    result = runner.invoke(
        app, ["-c", str(project / "mcph.yaml"), "proxy", "--", *say(tmp_path, "server", b"")]
    )

    assert result.exit_code == 0
    assert len(traces_under(project / ".mcph")) == 1
    assert not (tmp_path / ".mcph").exists()


def test_the_session_id_in_the_trace_is_the_one_in_its_name(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    runner.invoke(app, ["proxy", "--", *say(tmp_path, "server", b"")])

    [trace] = traces_under(tmp_path / ".mcph")
    assert read_trace(trace)[0].session_id == trace.stem


def test_proxy_is_in_the_help_and_no_longer_a_placeholder():
    result = runner.invoke(app, ["proxy", "--help"])

    assert result.exit_code == 0
    assert "coming in" not in plain(result.output)
    assert "--trace-out" in plain(result.output) and "--no-redact" in plain(result.output)


@pytest.mark.parametrize("option", ["--trace-out", "--no-redact"])
def test_each_option_is_documented(option):
    assert option in plain(runner.invoke(app, ["proxy", "--help"]).output)
