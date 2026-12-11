"""``mcph proxy --gateway`` on the command line."""

import json
import re
import sys

import pytest
import yaml
from typer.testing import CliRunner

from mcph.cli import app
from mcph.proxy import gateway, listener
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


def orders_entry(**fields) -> dict:
    return {"name": "orders", "transport": "stdio", "command": sys.executable, "args": ["server.py"], **fields}


def billing_entry(**fields) -> dict:
    return {"name": "billing", "transport": "http", "url": DEAD, **fields}


def invoke(config, *args: str):
    return runner.invoke(app, ["-c", str(config), "proxy", *args])


def only_trace(directory):
    [path] = sorted(directory.rglob("*.jsonl"))
    return read_trace(path)


@pytest.fixture
def running(monkeypatch):
    """Replace the gateway on stdio: it records one frame that holds the token, and returns 5."""
    seen = {}

    def fake_run(backends, recorder, **options):
        seen.update(backends=backends, **options)
        recorder.frame(
            "client_to_server",
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"note": TOKEN}}),
            server="billing",
        )
        return 5

    monkeypatch.setattr(gateway, "run_stdio", fake_run)
    monkeypatch.setenv("BILLING_TOKEN", TOKEN)
    return seen


@pytest.fixture
def config(tmp_path):
    return write_config(
        tmp_path, orders_entry(), billing_entry(auth={"type": "bearer", "token": "${BILLING_TOKEN}"})
    )


# --- options that do not fit --------------------------------------------------------------------------------


def test_a_server_and_the_gateway_exclude_each_other(tmp_path, config):
    result = invoke(config, "--gateway", "--target", "orders")

    assert result.exit_code == 2
    assert "--gateway serves every server of mcph.yaml: leave out --target and the command after `--`" in plain(
        result.output
    )
    assert not (tmp_path / ".mcph").exists()


def test_a_command_and_the_gateway_exclude_each_other(tmp_path, config):
    result = invoke(config, "--gateway", "--", sys.executable, "x.py")

    assert result.exit_code == 2
    assert "--gateway serves every server of mcph.yaml" in plain(result.output)
    assert not (tmp_path / ".mcph").exists()


@pytest.mark.parametrize("option", ["--namespace-tools", "--no-namespace-tools"])
def test_the_naming_of_tools_is_for_the_gateway_only(tmp_path, config, option):
    result = invoke(config, "--target", "orders", option)

    assert result.exit_code == 2
    assert "--namespace-tools and --no-namespace-tools only with --gateway" in plain(result.output)
    assert not (tmp_path / ".mcph").exists()


def test_the_options_of_the_listener_need_the_http_transport_for_the_gateway_too(tmp_path, config):
    result = invoke(config, "--gateway", "--port", "0")

    assert result.exit_code == 2
    assert "--port only with --transport http" in plain(result.output)


def test_nothing_to_proxy_says_the_gateway_is_a_way_too(tmp_path, config):
    result = invoke(config)

    assert result.exit_code == 2
    assert "or every server with --target gateway (or --gateway)" in plain(result.output)


def test_target_gateway_works_identically_to_gateway_flag(tmp_path, config, running):
    result = invoke(config, "--target", "gateway")

    assert result.exit_code == 5
    assert (tmp_path / ".mcph").exists()


def test_a_missing_config_is_reported(tmp_path):
    result = runner.invoke(app, ["-c", str(tmp_path / "none.yaml"), "proxy", "--gateway"])

    assert result.exit_code == 2
    assert "Config file not found" in plain(result.output)


def test_a_host_that_is_not_loopback_is_refused_for_the_gateway_too(tmp_path, config):
    result = invoke(config, "--gateway", "--transport", "http", "--host", "0.0.0.0")

    assert result.exit_code == 2
    assert "--allow-remote" in plain(result.output)
    assert not (tmp_path / ".mcph").exists()


# --- without the gateway extra -----------------------------------------------------------------------------------


@pytest.mark.parametrize("front", [[], ["--transport", "http", "--port", "0"]], ids=["stdio", "url"])
def test_without_the_gateway_extra_the_command_says_what_to_install_and_starts_nothing(
    tmp_path, config, running, monkeypatch, front
):
    monkeypatch.setitem(sys.modules, "fastmcp.server.providers.proxy", None)  # an install without the extra

    result = invoke(config, "--gateway", *front)

    assert result.exit_code == 2
    text = plain(result.output)
    assert "Error: --gateway needs FastMCP's server part, which cannot be loaded here" in text
    assert "pip install 'mcph[gateway]'" in text and "uvx --from 'mcph[gateway]' mcph ..." in text
    assert not (tmp_path / ".mcph").exists()  # no trace
    assert running == {}  # no server was started, no port was taken


def test_a_mistake_in_the_options_is_still_reported_first_without_the_extra(tmp_path, config, monkeypatch):
    monkeypatch.setitem(sys.modules, "fastmcp.server.providers.proxy", None)

    result = invoke(config, "--gateway", "--server", "orders")

    assert result.exit_code == 2
    assert "--gateway serves every server of mcph.yaml" in plain(result.output)
    assert "gateway extra" not in plain(result.output)


def test_the_help_says_that_the_gateway_needs_the_extra_in_the_description_and_in_the_option(tmp_path, config):
    result = invoke(config, "--help")

    everything = " ".join(plain(result.output).replace("│", " ").split())
    assert "It needs the gateway extra of mcph; without it the command says how to install it." in everything
    assert "behind one endpoint" in everything and "Needs the gateway extra of mcph." in everything


# --- an entry that cannot be used -----------------------------------------------------------------------------


def test_a_variable_that_is_not_set_is_an_error_naming_the_server_and_no_trace_is_made(tmp_path, monkeypatch):
    monkeypatch.delenv("MCPH_TEST_NOT_SET", raising=False)
    config = write_config(tmp_path, orders_entry(), orders_entry(name="other", env={"KEY": "${MCPH_TEST_NOT_SET}"}))

    result = invoke(config, "--gateway")

    assert result.exit_code == 1
    assert "Error: the server 'other': environment variable MCPH_TEST_NOT_SET is not set" in plain(result.output)
    assert not (tmp_path / ".mcph").exists()


def test_a_bearer_variable_that_is_not_set_is_an_error_naming_the_server(tmp_path, monkeypatch):
    monkeypatch.delenv("BILLING_TOKEN", raising=False)
    config = write_config(tmp_path, billing_entry(auth={"type": "bearer", "token": "${BILLING_TOKEN}"}))

    result = invoke(config, "--gateway")

    assert result.exit_code == 1
    assert "Error: the server 'billing': environment variable BILLING_TOKEN is not set" in plain(result.output)
    assert not (tmp_path / ".mcph").exists()


def test_a_trace_that_cannot_be_written_stops_the_gateway_before_any_server_is_started(tmp_path, config, running):
    existing = tmp_path / "t.jsonl"
    existing.write_text("precious\n")

    result = invoke(config, "--gateway", "--trace-out", str(existing))

    assert result.exit_code == 1
    assert "already exists; a trace is never overwritten" in plain(result.output)
    assert existing.read_text() == "precious\n"
    assert running == {}  # the gateway never ran


# --- running it --------------------------------------------------------------------------------------------------


def test_the_gateway_runs_every_server_and_its_exit_code_is_the_one_of_the_command(tmp_path, config, running):
    result = invoke(config, "--gateway")

    assert result.exit_code == 5
    assert [backend.name for backend in running["backends"]] == ["orders", "billing"]
    assert running["namespace_tools"] is True  # the names get the server's name in front, unless told otherwise
    said = plain(result.output)
    assert "mcph proxy: recording to " in said
    assert "mcph proxy: starting the gateway for orders (stdio), billing (http)" in said


def test_the_trace_names_the_servers_and_says_the_gateway_is_a_server_of_its_own(tmp_path, config, running):
    invoke(config, "--gateway")

    events = only_trace(tmp_path / ".mcph")
    start = events[0]
    assert start.proxy_mode == "reserialized"
    assert start.upstream is None
    assert [(u.name, u.transport) for u in start.upstreams] == [("orders", "stdio"), ("billing", "http")]
    assert start.upstreams[0].command == [sys.executable, "server.py"] and start.upstreams[1].url == DEAD
    assert start.namespace_tools is True
    assert is_complete(events) and check_trace(events) == []
    [message] = [e for e in events if isinstance(e, Message)]
    assert message.server == "billing"


def test_names_without_prefixes_are_asked_for_with_no_namespace_tools_and_the_trace_says_so(tmp_path, config, running):
    invoke(config, "--gateway", "--no-namespace-tools")

    assert running["namespace_tools"] is False
    assert only_trace(tmp_path / ".mcph")[0].namespace_tools is False


def test_the_token_that_goes_to_a_server_is_hidden_in_the_trace(tmp_path, config, running):
    invoke(config, "--gateway")

    [path] = sorted((tmp_path / ".mcph").rglob("*.jsonl"))
    assert TOKEN not in path.read_text()
    [message] = [e for e in read_trace(path) if isinstance(e, Message)]
    assert message.redacted == 1


def test_with_no_redact_the_token_stays_in_the_trace(tmp_path, config, running):
    invoke(config, "--gateway", "--no-redact")

    [path] = sorted((tmp_path / ".mcph").rglob("*.jsonl"))
    assert TOKEN in path.read_text()
    assert read_trace(path)[0].redaction is False


def test_the_trace_goes_where_it_is_told_to(tmp_path, config, running):
    target = tmp_path / "mine" / "t.jsonl"

    invoke(config, "--gateway", "--trace-out", str(target))

    assert is_complete(read_trace(target))
    assert not (tmp_path / ".mcph" / "traces").exists()


def test_a_server_that_cannot_be_reached_ends_the_command_with_one_and_a_complete_trace(tmp_path, config, monkeypatch):
    def unreachable(backends, recorder, **options):
        raise gateway.GatewayError("the server 'orders': cannot start 'x': No such file or directory")

    monkeypatch.setattr(gateway, "run_stdio", unreachable)
    monkeypatch.setenv("BILLING_TOKEN", TOKEN)

    result = invoke(config, "--gateway")

    assert result.exit_code == 1
    assert "Error: the server 'orders': cannot start 'x': No such file or directory" in plain(result.output)
    assert is_complete(only_trace(tmp_path / ".mcph"))


# --- on a URL ---------------------------------------------------------------------------------------------------


@pytest.fixture
def serving(monkeypatch):
    """Replace the gateway on a URL: it notes what it was given and returns 7."""
    seen = {}

    def fake_run(backends, recorder, bound, **options):
        seen.update(backends=backends, bound=bound, **options)
        bound.sock.close()
        return 7

    monkeypatch.setattr(gateway, "run_http", fake_run)
    monkeypatch.setenv("BILLING_TOKEN", TOKEN)
    return seen


def test_the_gateway_is_served_on_the_url_that_was_asked_for(tmp_path, config, serving):
    result = invoke(config, "--gateway", "--transport", "http", "--port", "0", "--path", "/gateway")

    assert result.exit_code == 7
    assert serving["bound"].listen.path == "/gateway" and serving["bound"].port != 0
    assert [backend.name for backend in serving["backends"]] == ["orders", "billing"]
    assert serving["namespace_tools"] is True
    assert only_trace(tmp_path / ".mcph")[0].upstream is None


def test_a_port_that_is_taken_is_an_error_and_no_trace_is_made(tmp_path, config, serving):
    taken = listener.bind(listener.listen_options(host="127.0.0.1", port=0))
    taken.sock.listen()
    try:
        result = invoke(config, "--gateway", "--transport", "http", "--port", str(taken.port))
    finally:
        taken.sock.close()

    assert result.exit_code == 1
    assert "Address already in use" in plain(result.output)
    assert not (tmp_path / ".mcph").exists()
