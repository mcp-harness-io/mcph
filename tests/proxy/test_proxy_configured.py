"""Choosing how to proxy a server of mcph.yaml."""

import pytest

from mcph.config import BearerAuthConfig, HttpServerConfig, StdioServerConfig
from mcph.environment import process_environment
from mcph.mcp_client import ServerError
from mcph.proxy import configured
from mcph.proxy.configured import Plan, ProxyError, plan_for
from mcph.proxy.listener import Bound, Listen, bind
from mcph.proxy.log import say
from mcph.proxy.recorder import Recorder
from mcph.proxy.reverse import ReverseProxy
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

    def fake_open(server, store, *, timeout, log, base_dir=None):
        asked.update(server=server, store=store, timeout=timeout, log=log, base_dir=base_dir)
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


def test_the_connection_is_prepared_with_the_directory_of_the_config_for_the_env_file_of_the_server(
    tmp_path, http_upstream
):
    plan_for(http_server(), tmp_path)

    assert http_upstream["base_dir"] == tmp_path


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
    def refuse(server, store, *, timeout, log, base_dir=None):
        raise ServerError("the stored thing is unusable")

    monkeypatch.setattr(configured, "open_http_upstream", refuse)

    with pytest.raises(ProxyError, match="the stored thing is unusable"):
        plan_for(http_server(), tmp_path)


def test_command_backed_http_server_plan_includes_command(tmp_path, http_upstream):
    server = http_server(command="uv", args=["run", "server.py"])
    plan = plan_for(server, tmp_path)

    assert plan.upstream == Upstream(
        transport="http", name="docs", url="http://x/mcp", command=["uv", "run", "server.py"]
    )


def test_command_backed_http_server_starts_and_stops_process_and_records_exit_code(
    tmp_path, http_upstream, trace, monkeypatch
):
    started = []
    stopped = []

    class FakeProcess:
        def start(self):
            started.append(True)

        def stop(self):
            stopped.append(True)
            return 0

        def poll(self):
            return 0

    monkeypatch.setattr("mcph.server_process.ServerProcess", lambda server, base_dir, timeout, log: FakeProcess())
    monkeypatch.setattr(configured.relay, "run", lambda upstream, url, recorder, *, log: 0)

    server = http_server(command="uv", args=["run", "server.py"])
    code = plan_for(server, tmp_path).start(trace)

    assert code == 0
    assert len(started) == 1
    assert len(stopped) == 1
    events = read_trace(trace.path)
    assert events[-1].exit_code == 0


def test_command_backed_http_server_startup_failure_logs_and_returns_one(
    tmp_path, http_upstream, trace, monkeypatch
):
    class FailingProcess:
        def start(self):
            raise ServerError("server process crashed", stderr_tail="error: missing module")

    monkeypatch.setattr("mcph.server_process.ServerProcess", lambda server, base_dir, timeout, log: FailingProcess())

    logs = []
    server = http_server(command="uv", args=["run", "server.py"])
    code = plan_for(server, tmp_path, log=logs.append).start(trace)

    assert code == 1
    assert "mcph proxy: server process crashed" in logs
    assert "error: missing module" in logs
    events = read_trace(trace.path)
    assert events[-1].exit_code is None


def test_command_backed_http_server_with_listener_starts_and_stops_process(
    tmp_path, http_upstream, trace, monkeypatch
):
    started = []
    stopped = []

    class FakeProcess:
        def start(self):
            started.append(True)

        def stop(self):
            stopped.append(True)
            return 0

        def poll(self):
            return 0

    monkeypatch.setattr("mcph.server_process.ServerProcess", lambda server, base_dir, timeout, log: FakeProcess())
    monkeypatch.setattr(
        configured.listener,
        "serve",
        lambda app, bound, begin_shutdown, close, log: 0,
    )

    server = http_server(command="uv", args=["run", "server.py"])
    plan = plan_for(server, tmp_path, listen=free_listen())
    assert plan.upstream == Upstream(
        transport="http", name="docs", url="http://x/mcp", command=["uv", "run", "server.py"]
    )

    code = plan.start(trace)
    assert code == 0
    assert len(started) == 1
    assert len(stopped) == 1
    events = read_trace(trace.path)
    assert events[-1].exit_code == 0


def test_command_backed_http_server_with_listener_startup_failure_logs_and_returns_one(
    tmp_path, http_upstream, trace, monkeypatch
):
    class FailingProcess:
        def start(self):
            raise ServerError("listener process crashed", stderr_tail="error: port taken")

    monkeypatch.setattr("mcph.server_process.ServerProcess", lambda server, base_dir, timeout, log: FailingProcess())

    logs = []
    server = http_server(command="uv", args=["run", "server.py"])
    code = plan_for(server, tmp_path, listen=free_listen(), log=logs.append).start(trace)

    assert code == 1
    assert "mcph proxy: listener process crashed" in logs
    assert "error: port taken" in logs
    events = read_trace(trace.path)
    assert events[-1].exit_code is None


# --- an http server on a URL ------------------------------------------------------------------------------


def free_listen(**fields) -> Listen:
    options = {"host": "127.0.0.1", "port": 0, "path": "/mcp", "ready_file": None, "allow_remote": False}
    return Listen(**{**options, **fields})


def test_a_stdio_server_cannot_be_served_on_a_url(tmp_path):
    with pytest.raises(ProxyError, match="'local' is a stdio server, and only a server with `transport: http`"):
        plan_for(stdio_server(), tmp_path, listen=free_listen())


def test_an_http_server_on_a_url_is_recorded_as_the_bytes_that_went_through(tmp_path, http_upstream):
    plan = plan_for(http_server(), tmp_path, listen=free_listen())

    assert plan.proxy_mode == "passthrough"
    assert plan.upstream == Upstream(transport="http", name="docs", url="http://x/mcp")
    assert plan.secrets == ("the-token",)


def test_the_port_is_taken_when_the_plan_is_made_so_that_a_mistake_costs_no_trace(tmp_path, http_upstream):
    taken = bind(free_listen())
    taken.sock.listen()
    try:
        with pytest.raises(ProxyError, match="Address already in use"):
            plan_for(http_server(), tmp_path, listen=free_listen(port=taken.port))
    finally:
        taken.sock.close()


def test_serving_gives_the_listener_the_proxy_the_port_and_the_ways_to_end(tmp_path, http_upstream, trace, monkeypatch):
    served = {}

    def fake_serve(app, bound, *, begin_shutdown, close, log):
        served.update(app=app, bound=bound, begin_shutdown=begin_shutdown, close=close, log=log)
        app._recorder.frame("client_to_server", '{"jsonrpc":"2.0","id":1,"method":"ping"}')
        bound.sock.close()
        return 0

    monkeypatch.setattr(configured.listener, "serve", fake_serve)
    logs: list[str] = []

    code = plan_for(http_server(), tmp_path, listen=free_listen(path="/tools/mcp"), log=logs.append).start(trace)

    assert code == 0
    app = served["app"]
    assert isinstance(app, ReverseProxy) and isinstance(app._recorder, Recorder)
    assert app._path == "/tools/mcp" and app._url == "http://x/mcp"
    assert isinstance(served["bound"], Bound) and served["bound"].port != 0
    assert served["begin_shutdown"] == app.begin_shutdown and served["close"] == app.close
    assert served["log"] == logs.append
    events = read_trace(trace.path)
    assert is_complete(events) and events[-1].exit_code is None  # there is no server process
    assert [e.method for e in events if hasattr(e, "method")] == ["ping"]  # the recorder was stopped: it is written


def test_the_trace_is_ended_even_when_the_listener_breaks(tmp_path, http_upstream, trace, monkeypatch):
    def broken(app, bound, **options):
        bound.sock.close()
        raise RuntimeError("bug")

    monkeypatch.setattr(configured.listener, "serve", broken)

    with pytest.raises(RuntimeError, match="bug"):
        plan_for(http_server(), tmp_path, listen=free_listen()).start(trace)

    assert is_complete(read_trace(trace.path))
