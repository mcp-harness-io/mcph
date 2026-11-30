"""Choosing how to proxy a server of mcph.yaml."""

import pytest

from mcph.config import BearerAuthConfig, HttpServerConfig, StdioServerConfig
from mcph.environment import process_environment
from mcph.mcp_client import ServerError
from mcph.proxy import configured
from mcph.proxy.configured import Plan, ProxyError, plan_for
from mcph.proxy.log import say
from mcph.proxy.recorder import Recorder
from mcph.proxy.upstream import HttpUpstream
from mcph.token_store import TokenStore
from mcph.trace import TraceWriter, Upstream, is_complete, read_trace


def stdio_server(**fields) -> StdioServerConfig:
    return StdioServerConfig(name="local", transport="stdio", command="uv", args=["run", "server.py"], **fields)


def http_server(**fields) -> HttpServerConfig:
    return HttpServerConfig(name="docs", transport="http", url="http://x/mcp", **fields)


@pytest.fixture
def trace(tmp_path):
    writer = TraceWriter(tmp_path / "trace.jsonl", proxy_mode="passthrough", upstream=Upstream(transport="stdio"))
    writer.start()
    return writer


# --- a stdio server ------------------------------------------------------------------------------------


def test_a_stdio_server_is_run_byte_for_byte_with_the_command_directory_and_environment_of_its_entry(
    tmp_path, trace, monkeypatch
):
    (tmp_path / ".env").write_text("FROM_FILE=file\n")
    entry = stdio_server(env={"LITERAL": "1"}, env_file=[".env"])
    ran = {}

    def fake_run_proxy(command, trace, **options):
        ran.update(command=command, trace=trace, **options)
        return 5

    monkeypatch.setattr(configured, "run_proxy", fake_run_proxy)

    plan = plan_for(entry, tmp_path)

    assert plan.proxy_mode == "passthrough" and plan.secrets == ()
    assert plan.upstream == Upstream(transport="stdio", name="local", command=["uv", "run", "server.py"])
    assert plan.start(trace) == 5
    assert ran["command"] == ["uv", "run", "server.py"]
    assert ran["trace"] is trace
    assert ran["cwd"] == tmp_path
    assert ran["env"] == process_environment(entry, tmp_path)
    assert ran["env"]["FROM_FILE"] == "file" and ran["env"]["LITERAL"] == "1"
    assert ran["log"] is say


def test_the_log_of_the_caller_is_used(tmp_path, trace, monkeypatch):
    ran = {}
    monkeypatch.setattr(configured, "run_proxy", lambda command, trace, **options: ran.update(options) or 0)
    logs: list[str] = []

    plan_for(stdio_server(), tmp_path, log=logs.append).start(trace)

    assert ran["log"] == logs.append


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"env_file": ["missing.env"]}, "does not exist"),
        ({"env": {"KEY": "${MCPH_TEST_NOT_SET}"}}, "environment variable MCPH_TEST_NOT_SET is not set"),
    ],
    ids=["missing file", "unset variable"],
)
def test_a_stdio_entry_that_cannot_be_started_is_a_proxy_error(tmp_path, monkeypatch, fields, message):
    monkeypatch.delenv("MCPH_TEST_NOT_SET", raising=False)

    with pytest.raises(ProxyError, match=message):
        plan_for(stdio_server(**fields), tmp_path)


# --- an http server --------------------------------------------------------------------------------------


@pytest.fixture
def http_upstream(monkeypatch):
    """Stand in for the connection to the server; records what it was asked for."""
    asked = {}

    def fake_open(server, store, *, timeout, log):
        asked.update(server=server, store=store, timeout=timeout, log=log)
        return HttpUpstream(client=None, secrets=("the-token",))  # type: ignore[arg-type]

    monkeypatch.setattr(configured, "open_http_upstream", fake_open)
    return asked


def test_an_http_server_is_relayed_and_its_secrets_are_for_the_trace(tmp_path, http_upstream):
    plan = plan_for(http_server(), tmp_path, store=TokenStore(tmp_path), timeout=9, log=say)

    assert isinstance(plan, Plan)
    assert plan.proxy_mode == "reserialized"
    assert plan.upstream == Upstream(transport="http", name="docs", url="http://x/mcp")
    assert plan.secrets == ("the-token",)
    assert http_upstream["timeout"] == 9 and http_upstream["server"].name == "docs"


def test_without_a_store_the_default_one_is_used(tmp_path, http_upstream):
    plan_for(http_server(), tmp_path)

    assert isinstance(http_upstream["store"], TokenStore)


def test_running_the_relay_records_it_and_ends_the_trace_without_an_exit_code(tmp_path, http_upstream, trace, monkeypatch):
    ran = {}

    def fake_run(upstream, url, recorder, *, log):
        ran.update(upstream=upstream, url=url, recorder=recorder)
        recorder.frame("client_to_server", '{"jsonrpc":"2.0","id":1,"method":"ping"}')
        return 4

    monkeypatch.setattr(configured.relay, "run", fake_run)

    code = plan_for(http_server(), tmp_path).start(trace)

    assert code == 4
    assert isinstance(ran["recorder"], Recorder) and ran["url"] == "http://x/mcp"
    events = read_trace(trace.path)
    assert is_complete(events)
    assert [e.method for e in events if hasattr(e, "method")] == ["ping"]  # the recorder was stopped: it is written
    assert events[-1].exit_code is None  # there is no server process


def test_the_trace_is_ended_even_when_the_relay_breaks(tmp_path, http_upstream, trace, monkeypatch):
    def broken(upstream, url, recorder, *, log):
        raise RuntimeError("bug")

    monkeypatch.setattr(configured.relay, "run", broken)

    with pytest.raises(RuntimeError, match="bug"):
        plan_for(http_server(), tmp_path).start(trace)

    assert is_complete(read_trace(trace.path))


def test_a_bearer_token_that_cannot_be_had_is_a_proxy_error(tmp_path, monkeypatch):
    monkeypatch.delenv("DOCS_TOKEN", raising=False)
    entry = http_server(auth=BearerAuthConfig(type="bearer", token="${DOCS_TOKEN}"))

    with pytest.raises(ProxyError, match="environment variable DOCS_TOKEN is not set"):
        plan_for(entry, tmp_path)


def test_a_connection_that_cannot_be_prepared_is_a_proxy_error_with_its_message(tmp_path, monkeypatch):
    def refuse(server, store, *, timeout, log):
        raise ServerError("the stored thing is unusable")

    monkeypatch.setattr(configured, "open_http_upstream", refuse)

    with pytest.raises(ProxyError, match="the stored thing is unusable"):
        plan_for(http_server(), tmp_path)
