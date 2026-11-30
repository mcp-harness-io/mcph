"""``mcph proxy --server NAME --transport http`` on the command line."""

import asyncio
import json
import re
import socket
import sys

import pytest
import yaml
from asgi_driver import Reply, call
from typer.testing import CliRunner

from mcph.cli import app
from mcph.proxy import configured, listener
from mcph.proxy.listener import Bound, Listen
from mcph.trace import Message, check_trace, is_complete, read_trace

runner = CliRunner()
ANSI = re.compile(r"\x1b\[[0-9;]*m")
TOKEN = "tok-1234567890-secret"
DEAD = "http://127.0.0.1:9/mcp"  # nothing listens on the discard port


def plain(text: str) -> str:
    return ANSI.sub("", text)


def write_config(directory, *servers: dict):
    path = directory / "mcph.yaml"
    path.write_text(yaml.safe_dump({"servers": list(servers)}))
    return path


def http_entry(**fields) -> dict:
    return {"name": "docs", "transport": "http", "url": DEAD, **fields}


def stdio_entry() -> dict:
    return {"name": "local", "transport": "stdio", "command": sys.executable, "args": ["server.py"]}


def invoke(config, *args: str):
    return runner.invoke(app, ["-c", str(config), "proxy", *args])


def only_trace(directory):
    [path] = sorted(directory.rglob("*.jsonl"))
    return read_trace(path)


@pytest.fixture
def serving(monkeypatch):
    """Replace the listener: it notes what it was given, and returns 7."""
    seen = {}

    def fake_serve(app, bound, *, begin_shutdown, close, log):
        seen.update(app=app, bound=bound)
        bound.sock.close()
        return 7

    monkeypatch.setattr(listener, "serve", fake_serve)
    return seen


# --- options that do not fit ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("options", "named"),
    [
        (["--host", "127.0.0.1"], "--host"),
        (["--port", "0"], "--port"),
        (["--path", "/x"], "--path"),
        (["--ready-file", "ready"], "--ready-file"),
        (["--allow-remote"], "--allow-remote"),
        (["--port", "0", "--host", "127.0.0.1", "--allow-remote"], "--host, --port, --allow-remote"),
    ],
)
def test_the_options_of_the_listener_need_the_http_transport(tmp_path, options, named):
    config = write_config(tmp_path, http_entry())

    result = invoke(config, "--server", "docs", *options)

    assert result.exit_code == 2
    assert f"Error: {named} only with --transport http" in plain(result.output)
    assert not (tmp_path / ".mcph").exists()


def test_the_stdio_transport_can_be_asked_for_by_name(tmp_path, serving, monkeypatch):
    monkeypatch.setattr(configured.relay, "run", lambda *args, **kwargs: 3)
    config = write_config(tmp_path, http_entry())

    result = invoke(config, "--server", "docs", "--transport", "stdio")

    assert result.exit_code == 3 and serving == {}


def test_an_unknown_transport_is_refused_by_name(tmp_path):
    config = write_config(tmp_path, http_entry())

    result = invoke(config, "--server", "docs", "--transport", "sse")

    assert result.exit_code == 2
    text = plain(result.output)
    assert "Invalid value for '--transport'" in text and "'stdio'" in text and "'http'" in text


def test_a_command_cannot_be_served_on_a_url(tmp_path):
    config = write_config(tmp_path, http_entry())

    result = invoke(config, "--transport", "http", "--", sys.executable, "server.py")

    assert result.exit_code == 2
    assert "--transport http serves a server of mcph.yaml: give --server NAME, not a command after `--`" in plain(
        result.output
    )
    assert not (tmp_path / ".mcph").exists()


def test_the_http_transport_without_a_server_says_what_to_give(tmp_path):
    config = write_config(tmp_path, http_entry())

    result = invoke(config, "--transport", "http")

    assert result.exit_code == 2
    assert "give the server command after `--`" in plain(result.output)


def test_a_stdio_server_cannot_be_served_on_a_url_and_the_message_says_what_to_do_instead(tmp_path):
    config = write_config(tmp_path, stdio_entry())

    result = invoke(config, "--server", "local", "--transport", "http", "--port", "0")

    assert result.exit_code == 2
    text = plain(result.output).replace("\n", " ")
    assert "--transport http serves a server with `transport: http`, and 'local' is a stdio server" in text
    assert "leave out --transport http" in text
    assert not (tmp_path / ".mcph").exists()


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (["--port", "70000"], "--port 70000 is not a port number"),
        (["--path", "mcp"], "--path 'mcp' is not a URL path"),
        (["--host", "0.0.0.0"], "--host 0.0.0.0 is not a loopback address"),
        (["--host", "example.com"], "--host example.com is not a loopback address"),
    ],
)
def test_options_that_cannot_work_are_refused_before_anything_starts(tmp_path, options, message):
    config = write_config(tmp_path, http_entry())

    result = invoke(config, "--server", "docs", "--transport", "http", *options)

    assert result.exit_code == 2
    assert f"Error: {message}" in plain(result.output).replace("\n", " ")
    assert not (tmp_path / ".mcph").exists()


def test_the_refusal_of_a_remote_host_names_the_flag(tmp_path):
    config = write_config(tmp_path, http_entry())

    result = invoke(config, "--server", "docs", "--transport", "http", "--host", "0.0.0.0")

    assert "Give --allow-remote if that is what you want" in plain(result.output).replace("\n", " ")


def test_a_remote_host_is_served_when_it_is_asked_for_in_so_many_words(tmp_path, serving):
    config = write_config(tmp_path, http_entry())

    result = invoke(config, "--server", "docs", "--transport", "http", "--host", "0.0.0.0", "--port", "0", "--allow-remote")

    assert result.exit_code == 7
    assert serving["bound"].listen.host == "0.0.0.0" and serving["bound"].listen.allow_remote


def test_a_ready_file_in_a_directory_that_does_not_exist_is_refused(tmp_path):
    config = write_config(tmp_path, http_entry())

    result = invoke(config, "--server", "docs", "--transport", "http", "--ready-file", str(tmp_path / "no" / "ready"))

    assert result.exit_code == 2
    assert "does not exist" in plain(result.output).replace("\n", " ")


# --- a server of mcph.yaml on a URL ------------------------------------------------------------------------


def test_the_defaults_are_loopback_port_8080_and_the_path_mcp(tmp_path, monkeypatch):
    taken = {}

    def fake_bind(listen):
        taken["listen"] = listen
        return Bound(sock=socket.socket(), listen=listen, port=listen.port)

    monkeypatch.setattr(listener, "bind", fake_bind)
    monkeypatch.setattr(listener, "serve", lambda app, bound, **options: bound.sock.close() or 0)
    config = write_config(tmp_path, http_entry())

    result = invoke(config, "--server", "docs", "--transport", "http")

    assert result.exit_code == 0
    assert taken["listen"] == Listen("127.0.0.1", 8080, "/mcp", None, False)


def test_an_http_server_is_served_and_the_trace_says_the_bytes_went_through(tmp_path, serving):
    config = write_config(tmp_path, http_entry())
    ready = tmp_path / "ready"

    result = invoke(
        config, "--server", "docs", "--transport", "http", "--port", "0", "--path", "/tools/mcp", "--ready-file", str(ready)
    )

    assert result.exit_code == 7  # the exit code of the listener
    bound = serving["bound"]
    assert bound.listen == Listen("127.0.0.1", 0, "/tools/mcp", ready, False)
    assert serving["app"]._url == DEAD and serving["app"]._path == "/tools/mcp"
    events = only_trace(tmp_path / ".mcph")
    start = events[0]
    assert (start.proxy_mode, start.upstream.transport, start.upstream.name, start.upstream.url) == (
        "passthrough",
        "http",
        "docs",
        DEAD,
    )
    assert is_complete(events) and check_trace(events) == [] and events[-1].exit_code is None
    text = plain(result.output)
    assert "mcph proxy: recording to " in text and "mcph proxy: proxying the server docs (http)" in text


def test_the_trace_goes_where_it_is_told_to(tmp_path, serving):
    config = write_config(tmp_path, http_entry())
    target = tmp_path / "mine" / "t.jsonl"

    invoke(config, "--server", "docs", "--transport", "http", "--port", "0", "--trace-out", str(target))

    assert is_complete(read_trace(target))
    assert not (tmp_path / ".mcph" / "traces").exists()


def test_what_goes_through_is_recorded_and_the_token_that_goes_to_the_server_is_hidden(tmp_path, monkeypatch):
    """The whole way: the command, the plan, the proxy, the recorder and the trace file."""
    monkeypatch.setenv("DOCS_TOKEN", TOKEN)
    request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"note": TOKEN}}).encode()

    def fake_serve(app, bound, *, begin_shutdown, close, log):
        bound.sock.close()
        headers = [("content-type", "application/json"), ("accept", "application/json, text/event-stream")]
        reply = asyncio.run(call(app, Reply(), headers=headers, body=request))  # the server is not there
        assert reply.status == 503
        return 0

    monkeypatch.setattr(listener, "serve", fake_serve)
    config = write_config(tmp_path, http_entry(auth={"type": "bearer", "token": "${DOCS_TOKEN}"}))

    result = invoke(config, "--server", "docs", "--transport", "http", "--port", "0")

    assert result.exit_code == 0
    [path] = sorted((tmp_path / ".mcph").rglob("*.jsonl"))
    assert TOKEN not in path.read_text()
    frames = [e for e in read_trace(path) if isinstance(e, Message)]
    assert [(m.direction, m.kind) for m in frames] == [("client_to_server", "request"), ("server_to_client", "error")]
    assert frames[0].redacted == 1 and frames[1].request_id == 1
    assert "cannot reach http://127.0.0.1:9" in frames[1].payload["error"]["message"]


def test_a_port_that_is_taken_is_an_error_and_no_trace_is_made(tmp_path):
    config = write_config(tmp_path, http_entry())
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()

        result = invoke(config, "--server", "docs", "--transport", "http", "--port", str(busy.getsockname()[1]))

    assert result.exit_code == 1
    text = plain(result.output).replace("\n", " ")
    assert "Error: cannot listen on 127.0.0.1:" in text and "Address already in use (--port 0 picks a free port)" in text
    assert not (tmp_path / ".mcph").exists()


def test_a_bearer_variable_that_is_not_set_is_an_error_and_nothing_is_taken_or_traced(tmp_path, monkeypatch, serving):
    monkeypatch.delenv("DOCS_TOKEN", raising=False)
    config = write_config(tmp_path, http_entry(auth={"type": "bearer", "token": "${DOCS_TOKEN}"}))

    result = invoke(config, "--server", "docs", "--transport", "http", "--port", "0")

    assert result.exit_code == 1
    assert "Error: environment variable DOCS_TOKEN is not set (needed by auth.token)" in plain(result.output)
    assert not (tmp_path / ".mcph").exists() and serving == {}


def test_a_trace_that_cannot_be_written_stops_the_proxy_before_it_listens(tmp_path, serving):
    config = write_config(tmp_path, http_entry())
    existing = tmp_path / "t.jsonl"
    existing.write_text("precious\n")

    result = invoke(config, "--server", "docs", "--transport", "http", "--port", "0", "--trace-out", str(existing))

    assert result.exit_code == 1
    assert "already exists; a trace is never overwritten" in plain(result.output)
    assert existing.read_text() == "precious\n"
    assert serving == {}  # the listener never ran
