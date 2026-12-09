"""Choosing how to run a gateway over the servers of mcph.yaml."""

from functools import partial

import pytest
import yaml
from mcp import StdioServerParameters
from mcp.client.stdio import stdio_client

from mcph.config import load_config
from mcph.environment import process_environment
from mcph.mcp_client import ServerError
from mcph.proxy import configured, gateway
from mcph.proxy.configured import Plan, ProxyError, plan_for_gateway
from mcph.proxy.gateway import GatewayError
from mcph.proxy.listener import Bound, Listen, bind
from mcph.proxy.recorder import Recorder
from mcph.proxy.upstream import HttpUpstream
from mcph.token_store import TokenStore
from mcph.trace import TraceWriter, Upstream, is_complete, read_trace

ORDERS = Upstream(transport="stdio", name="orders", command=["uv", "run", "server.py"])
BILLING = Upstream(transport="http", name="billing", url="http://x/mcp")


def config_of(tmp_path, *servers: dict):
    path = tmp_path / "mcph.yaml"
    path.write_text(yaml.safe_dump({"servers": list(servers)}))
    return load_config(path)


def orders_entry(**fields) -> dict:
    return {"name": "orders", "transport": "stdio", "command": "uv", "args": ["run", "server.py"], **fields}


def billing_entry(**fields) -> dict:
    return {"name": "billing", "transport": "http", "url": "http://x/mcp", **fields}


@pytest.fixture
def config(tmp_path):
    return config_of(tmp_path, orders_entry(), billing_entry())


@pytest.fixture
def http_upstream(monkeypatch):
    """Stand in for the connection to an http server; records what it was asked for."""
    asked = []

    def fake_open(server, store, *, timeout, log, base_dir=None):
        asked.append({"server": server.name, "store": store, "timeout": timeout, "log": log, "base_dir": base_dir})
        return HttpUpstream(client=f"client of {server.name}", secrets=("the-token",))  # type: ignore[arg-type]

    monkeypatch.setattr(configured, "open_http_upstream", fake_open)
    return asked


@pytest.fixture
def trace(tmp_path):
    writer = TraceWriter(
        tmp_path / "trace.jsonl", proxy_mode="reserialized", upstreams=[ORDERS, BILLING], namespace_tools=True
    )
    writer.start()
    return writer


@pytest.fixture
def stdio_run(monkeypatch):
    """Replace the gateway on stdio: it notes what it was given, records one frame and returns 4."""
    ran = {}

    def fake_run(backends, recorder, **options):
        ran.update(backends=backends, recorder=recorder, **options)
        recorder.frame("client_to_server", '{"jsonrpc":"2.0","id":1,"method":"ping"}', server="orders")
        return 4

    monkeypatch.setattr(gateway, "run_stdio", fake_run)
    return ran


def free_listen(**fields) -> Listen:
    options = {"host": "127.0.0.1", "port": 0, "path": "/mcp", "ready_file": None, "allow_remote": False}
    return Listen(**{**options, **fields})


# --- what the plan says --------------------------------------------------------------------------------------


def test_the_plan_names_every_server_in_the_order_of_the_file_and_is_for_a_server_of_its_own(config, http_upstream):
    plan = plan_for_gateway(config)

    assert isinstance(plan, Plan)
    assert plan.upstream is None
    assert plan.upstreams == (ORDERS, BILLING)
    assert plan.proxy_mode == "reserialized"  # towards the client the gateway is a server of its own
    assert plan.namespace_tools is True
    assert plan.secrets == ("the-token",)  # what goes to the servers is hidden in the trace


def test_gateway_backend_with_command_backed_http_server(tmp_path, http_upstream):
    config = config_of(tmp_path, billing_entry(command="uv", args=["run", "server.py"]))
    plan = plan_for_gateway(config)

    assert plan.upstreams == (
        Upstream(transport="http", name="billing", url="http://x/mcp", command=["uv", "run", "server.py"]),
    )


def test_gateway_managed_http_backend_open_starts_and_stops_process(tmp_path, http_upstream, monkeypatch):
    import asyncio
    import contextlib

    started = []
    stopped = []

    class FakeProcess:
        def start(self):
            started.append(True)

        def stop(self):
            stopped.append(True)
            return 0

    monkeypatch.setattr("mcph.server_process.ServerProcess", lambda server, base_dir, timeout, log: FakeProcess())

    @contextlib.asynccontextmanager
    async def fake_http_streams(url, client):
        yield ("read_stream", "write_stream")

    monkeypatch.setattr(gateway, "http_streams", fake_http_streams)

    config = config_of(tmp_path, billing_entry(command="uv", args=["run", "server.py"]))
    backend = configured._backend(config.servers[0], tmp_path, TokenStore(tmp_path), 10.0, lambda msg: None)

    async def run_open():
        async with backend.open() as streams:
            assert streams == ("read_stream", "write_stream")
            assert len(started) == 1
            assert len(stopped) == 0

    asyncio.run(run_open())
    assert len(started) == 1
    assert len(stopped) == 1


def test_names_are_prefixed_unless_it_is_asked_not_to(config, http_upstream):
    assert plan_for_gateway(config, namespace_tools=False).namespace_tools is False


def test_the_secrets_of_every_http_server_are_for_the_trace(tmp_path, monkeypatch):
    config = config_of(tmp_path, billing_entry(), billing_entry(name="docs"))
    monkeypatch.setattr(
        configured,
        "open_http_upstream",
        lambda server, store, *, timeout, log, base_dir=None: HttpUpstream(client=None, secrets=(f"token-of-{server.name}",)),  # type: ignore[arg-type]
    )

    assert plan_for_gateway(config).secrets == ("token-of-billing", "token-of-docs")


def test_the_connection_to_an_http_server_is_prepared_with_the_store_the_timeout_and_the_log_of_the_caller(
    tmp_path, config, http_upstream
):
    store, logs = TokenStore(tmp_path), []

    plan_for_gateway(config, store=store, timeout=9, log=logs.append)

    [asked] = http_upstream  # only the http server needs a connection prepared
    assert asked["server"] == "billing" and asked["store"] is store
    assert asked["base_dir"] == config.base_dir  # for the env_file of the server
    assert asked["timeout"] == 9 and asked["log"] == logs.append


def test_without_a_store_the_default_one_is_used(config, http_upstream):
    plan_for_gateway(config)

    assert isinstance(http_upstream[0]["store"], TokenStore)


# --- running it on stdio -------------------------------------------------------------------------------------


def test_running_on_stdio_gives_the_gateway_a_way_to_reach_each_server(tmp_path, config, http_upstream, trace, stdio_run):
    logs = []

    code = plan_for_gateway(config, timeout=7, log=logs.append, namespace_tools=False).start(trace)

    assert code == 4
    orders, billing = stdio_run["backends"]
    assert (orders.name, orders.upstream, orders.secrets) == ("orders", ORDERS, ())
    assert (billing.name, billing.upstream, billing.secrets) == ("billing", BILLING, ("the-token",))
    assert isinstance(stdio_run["recorder"], Recorder)
    assert stdio_run["namespace_tools"] is False and stdio_run["timeout"] == 7 and stdio_run["log"] == logs.append
    assert logs == []


def test_a_stdio_server_runs_with_the_command_directory_and_environment_of_its_entry(tmp_path, http_upstream, trace, stdio_run):
    (tmp_path / ".env").write_text("FROM_FILE=file\n")
    entry = orders_entry(env={"LITERAL": "1"}, env_file=[".env"])
    config = config_of(tmp_path, entry)

    plan_for_gateway(config).start(trace)

    [orders] = stdio_run["backends"]
    assert isinstance(orders.open, partial) and orders.open.func is stdio_client
    [parameters] = orders.open.args
    assert isinstance(parameters, StdioServerParameters)
    assert (parameters.command, parameters.args) == ("uv", ["run", "server.py"])
    assert parameters.cwd == tmp_path  # a server runs where mcph.yaml is, not where mcph is
    assert parameters.env == process_environment(config.servers[0], tmp_path)
    assert parameters.env["FROM_FILE"] == "file" and parameters.env["LITERAL"] == "1"


def test_an_http_server_is_reached_with_its_url_and_the_client_that_has_its_auth(config, http_upstream, trace, stdio_run):
    plan_for_gateway(config).start(trace)

    _, billing = stdio_run["backends"]
    assert billing.open.func is gateway.http_streams
    assert billing.open.args == ("http://x/mcp", "client of billing")


def test_the_recorder_is_stopped_and_the_trace_ended_without_an_exit_code(config, http_upstream, trace, stdio_run):
    plan_for_gateway(config).start(trace)

    events = read_trace(trace.path)
    assert is_complete(events)
    [message] = [e for e in events if hasattr(e, "method")]  # the recorder was stopped: its frames are written
    assert (message.method, message.server) == ("ping", "orders")
    assert events[-1].exit_code is None  # the gateway has no server process of its own


def test_a_server_that_cannot_be_reached_ends_the_gateway_with_the_error_and_exit_code_one(
    config, http_upstream, trace, monkeypatch
):
    def unreachable(backends, recorder, **options):
        raise GatewayError("the server 'orders': cannot start 'uv': No such file or directory")

    monkeypatch.setattr(gateway, "run_stdio", unreachable)
    logs = []

    code = plan_for_gateway(config, log=logs.append).start(trace)

    assert code == 1
    assert logs == ["Error: the server 'orders': cannot start 'uv': No such file or directory"]
    assert is_complete(read_trace(trace.path))


def test_the_trace_is_ended_even_when_the_gateway_breaks(config, http_upstream, trace, monkeypatch):
    def broken(backends, recorder, **options):
        raise RuntimeError("bug")

    monkeypatch.setattr(gateway, "run_stdio", broken)

    with pytest.raises(RuntimeError, match="bug"):
        plan_for_gateway(config).start(trace)

    assert is_complete(read_trace(trace.path))


def test_the_trace_is_ended_when_gateway_finishes_with_a_signal(config, http_upstream, trace, monkeypatch):
    def signaled(backends, recorder, **options):
        recorder.frame("client_to_server", '{"jsonrpc":"2.0","id":1,"method":"ping"}', server="orders")
        return 128 + 15  # SIGTERM exit code

    monkeypatch.setattr(gateway, "run_stdio", signaled)

    code = plan_for_gateway(config).start(trace)

    assert code == 143
    events = read_trace(trace.path)
    assert is_complete(events)


# --- running it on a URL ----------------------------------------------------------------------------------


def test_on_a_url_the_port_is_taken_when_the_plan_is_made_so_that_a_mistake_costs_no_trace(config, http_upstream):
    taken = bind(free_listen())
    taken.sock.listen()
    try:
        with pytest.raises(ProxyError, match="Address already in use"):
            plan_for_gateway(config, listen=free_listen(port=taken.port))
    finally:
        taken.sock.close()


def test_on_a_url_the_gateway_gets_the_port_and_the_servers(tmp_path, config, http_upstream, trace, monkeypatch):
    served = {}

    def fake_run(backends, recorder, bound, **options):
        served.update(backends=backends, recorder=recorder, bound=bound, **options)
        recorder.frame("client_to_server", '{"jsonrpc":"2.0","id":1,"method":"ping"}', server="billing")
        bound.sock.close()
        return 0

    monkeypatch.setattr(gateway, "run_http", fake_run)
    logs = []

    plan = plan_for_gateway(
        config, listen=free_listen(path="/gateway"), timeout=5, log=logs.append, namespace_tools=False
    )
    code = plan.start(trace)

    assert code == 0 and plan.upstreams == (ORDERS, BILLING) and plan.proxy_mode == "reserialized"
    assert [backend.name for backend in served["backends"]] == ["orders", "billing"]
    assert isinstance(served["bound"], Bound) and served["bound"].port != 0
    assert served["bound"].listen.path == "/gateway"
    assert served["namespace_tools"] is False and served["timeout"] == 5 and served["log"] == logs.append
    events = read_trace(trace.path)
    assert is_complete(events) and events[-1].exit_code is None
    assert [e.method for e in events if hasattr(e, "method")] == ["ping"]


def test_on_a_url_a_server_that_cannot_be_reached_ends_the_gateway_with_exit_code_one(
    config, http_upstream, trace, monkeypatch
):
    def unreachable(backends, recorder, bound, **options):
        bound.sock.close()
        raise GatewayError("the server 'billing': cannot reach http://x")

    monkeypatch.setattr(gateway, "run_http", unreachable)
    logs = []

    code = plan_for_gateway(config, listen=free_listen(), log=logs.append).start(trace)

    assert code == 1 and logs == ["Error: the server 'billing': cannot reach http://x"]
    assert is_complete(read_trace(trace.path))


# --- an entry that cannot be used ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("entries", "message"),
    [
        (
            [orders_entry(env_file=["missing.env"])],
            r"^the server 'orders': .*missing\.env.* does not exist",
        ),
        (
            [orders_entry(), orders_entry(name="other", env={"KEY": "${MCPH_TEST_NOT_SET}"})],
            r"^the server 'other': environment variable MCPH_TEST_NOT_SET is not set",
        ),
        (
            [billing_entry(auth={"type": "bearer", "token": "${MCPH_TEST_NOT_SET}"})],
            r"^the server 'billing': environment variable MCPH_TEST_NOT_SET is not set \(needed by auth\.token\)",
        ),
    ],
    ids=["missing env file", "unset variable of the second server", "unset bearer variable"],
)
def test_an_entry_that_cannot_be_used_is_a_proxy_error_that_names_the_server(tmp_path, monkeypatch, entries, message):
    monkeypatch.delenv("MCPH_TEST_NOT_SET", raising=False)

    with pytest.raises(ProxyError, match=message):
        plan_for_gateway(config_of(tmp_path, *entries))


def test_a_connection_that_cannot_be_prepared_is_a_proxy_error_with_its_message_and_the_server(config, monkeypatch):
    def refuse(server, store, *, timeout, log, base_dir=None):
        raise ServerError("the stored thing is unusable")

    monkeypatch.setattr(configured, "open_http_upstream", refuse)

    with pytest.raises(ProxyError, match="^the server 'billing': the stored thing is unusable$"):
        plan_for_gateway(config)
