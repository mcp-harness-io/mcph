import asyncio
import re
import time

import pytest
from fastmcp.client.auth.oauth import TokenStorageAdapter
from mcp.shared.auth import OAuthToken
from typer.testing import CliRunner

from mcph import cli
from mcph.cli import app
from mcph.config import load_config
from mcph.oauth_login import LoginError
from mcph.token_store import StoredToken, TokenStore, TokenStoreError

runner = CliRunner()

CONFIG = """\
servers:
  - name: docs
    transport: http
    url: http://localhost:8080/mcp
    auth: {type: oauth, scopes: [api.read]}
  - name: knowledge-base
    transport: http
    url: http://localhost:9090/mcp
    auth: {type: oauth}
  - name: plain
    transport: http
    url: http://localhost:7070/mcp
  - name: local
    transport: stdio
    command: uv
"""

ANSI = re.compile(r"\x1b\[[0-9;]*m")


@pytest.fixture
def config_path(tmp_path):
    path = tmp_path / "mcph.yaml"
    path.write_text(CONFIG)
    return path


@pytest.fixture
def run(config_path):
    def invoke(*args: str):
        return runner.invoke(app, ["-c", str(config_path), *args])

    return invoke


def server(config_path, name):
    return next(s for s in load_config(config_path).servers if s.name == name)


def store_token(config_path, name="docs", **fields) -> None:
    target = server(config_path, name)
    adapter = TokenStorageAdapter(TokenStore().open(target), target.url.rstrip("/"))
    fields.setdefault("access_token", "abc123")
    asyncio.run(adapter.set_tokens(OAuthToken(token_type="Bearer", **fields)))


# --- help ---------------------------------------------------------------------------------


def test_server_without_a_command_shows_its_commands():
    result = runner.invoke(app, ["server"])

    text = ANSI.sub("", result.output)
    assert result.exit_code == 2
    assert "Work with the servers of mcph.yaml" in text
    assert all(command in text for command in ("login", "status", "logout", "inspect"))


def test_auth_subgroup_is_removed():
    result = runner.invoke(app, ["server", "auth"])

    assert result.exit_code == 2
    assert "No such command 'auth'" in ANSI.sub("", result.output)


# --- status -------------------------------------------------------------------------------


def test_status_lists_the_oauth_servers_only(run):
    result = run("server", "status")

    assert result.exit_code == 0, result.output
    assert re.search(r"^docs +not logged in$", result.output, re.M)
    assert re.search(r"^knowledge-base +not logged in$", result.output, re.M)
    assert "plain" not in result.output and "local" not in result.output


def test_status_shows_who_is_logged_in_and_when_the_token_expires(run, config_path):
    store_token(config_path, expires_in=900)

    result = run("server", "status")

    assert re.search(
        r"^docs +logged in; the token expires in 1[45] min; no refresh token$",
        result.output,
        re.M,
    )
    assert re.search(r"^knowledge-base +not logged in$", result.output, re.M)
    assert "abc123" not in result.output


def test_status_says_when_a_refresh_token_is_stored_and_never_shows_it(run, config_path):
    store_token(config_path, expires_in=900, refresh_token="secret-refresh-token")

    result = run("server", "status")

    assert re.search(
        r"^docs +logged in; the token expires in 1[45] min; refresh token stored$",
        result.output,
        re.M,
    )
    assert "secret-refresh-token" not in result.output


def test_status_shows_an_expired_token(run, config_path):
    store_token(config_path, expires_in=1)
    time.sleep(1.2)

    result = run("server", "status")

    assert re.search(
        r"^docs +logged in; the token expired \d+ s ago; no refresh token$",
        result.output,
        re.M,
    )


def test_status_can_be_limited_to_one_server(run):
    result = run("server", "status", "docs")

    assert result.exit_code == 0, result.output
    assert "docs" in result.output and "knowledge-base" not in result.output


def test_status_reports_an_unreadable_token(run, config_path):
    store_token(config_path, expires_in=900)
    directory = TokenStore().directory(server(config_path, "docs"))
    [token_file] = [p for p in directory.rglob("*_tokens-*.json") if p.is_file()]
    token_file.write_text("garbage")

    result = run("server", "status", "docs")

    assert result.exit_code == 0, result.output
    assert re.search(r"^docs +unreadable: cannot read the stored token", result.output, re.M)


def test_status_without_any_oauth_server_says_so(tmp_path):
    path = tmp_path / "plain.yaml"
    path.write_text("servers:\n  - {name: local, transport: stdio, command: uv}\n")

    result = runner.invoke(app, ["-c", str(path), "server", "status"])

    assert result.exit_code == 0, result.output
    assert "No server in the config uses `auth: {type: oauth}`." in result.output


# --- logout -------------------------------------------------------------------------------


def test_logout_deletes_the_token(run, config_path):
    store_token(config_path, expires_in=900)

    first = run("server", "logout", "docs")
    second = run("server", "logout", "docs")

    assert "Logged out of docs." in first.output
    assert "docs was not logged in." in second.output
    assert "docs  not logged in" in run("server", "status", "docs").output


# --- login --------------------------------------------------------------------------------


@pytest.fixture
def fake_sign_in(monkeypatch):
    """Replace the browser flow; records how it was called."""
    calls = []
    outcome = {"result": StoredToken("secret", expires_at=time.time() + 900)}

    async def sign_in(target, store, *, announce, timeout):
        calls.append({"server": target.name, "store": store, "timeout": timeout})
        announce("https://auth.example.com/authorize?state=xyz")
        result = outcome["result"]
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(cli, "sign_in", sign_in)
    return calls, outcome


def test_login_announces_the_url_and_reports_the_expiry(run, fake_sign_in):
    calls, _ = fake_sign_in

    result = run("server", "login", "docs")

    assert result.exit_code == 0, result.output
    assert "Signing in to docs (http://localhost:8080/mcp)" in result.output
    assert (
        "Opening your browser. If it does not open, visit:\n"
        "  https://auth.example.com/authorize?state=xyz"
    ) in result.output
    assert re.search(r"Logged in to docs; the token expires in 1[45] min\.", result.output)
    assert "secret" not in result.output
    assert [(c["server"], c["timeout"]) for c in calls] == [("docs", 300.0)]


def test_login_says_the_token_will_be_renewed_when_a_refresh_token_was_stored(run, fake_sign_in):
    _, outcome = fake_sign_in
    outcome["result"] = StoredToken("secret", expires_at=time.time() + 900, refreshable=True)

    result = run("server", "login", "docs")

    assert result.exit_code == 0, result.output
    assert "mcph renews it with the refresh token that the server issued." in result.output
    assert "no refresh token" not in result.output


def test_login_warns_when_the_server_issued_no_refresh_token(run, fake_sign_in):
    result = run("server", "login", "docs")

    assert result.exit_code == 0, result.output
    assert (
        "The server issued no refresh token, so you will have to log in again then."
    ) in result.output
    assert "renews" not in result.output


def test_login_passes_the_timeout_on(run, fake_sign_in):
    calls, _ = fake_sign_in

    result = run("server", "login", "docs", "--timeout", "45")

    assert result.exit_code == 0, result.output
    assert calls[0]["timeout"] == 45.0


def test_login_rejects_a_silly_timeout(run, fake_sign_in):
    result = run("server", "login", "docs", "--timeout", "0.2")

    assert result.exit_code == 2


@pytest.mark.parametrize(
    "error", [LoginError("the sign-in was refused"), TokenStoreError("disk is full")]
)
def test_a_failed_login_is_reported_and_fails_the_command(run, fake_sign_in, error):
    _, outcome = fake_sign_in
    outcome["result"] = error

    result = run("server", "login", "docs")

    assert result.exit_code == 1
    assert f"Error: {error}" in result.output
    assert "Logged in" not in result.output


# --- client credentials in CLI -------------------------------------------------------------


@pytest.fixture
def cc_config_path(tmp_path, monkeypatch):
    monkeypatch.setenv("M2M_ID", "service-client")
    monkeypatch.setenv("M2M_SECRET", "service-secret")
    path = tmp_path / "mcph.yaml"
    path.write_text(
        "servers:\n"
        "  - name: m2m-server\n"
        "    transport: http\n"
        "    url: http://localhost:8080/mcp\n"
        "    auth: {type: client_credentials, client_id: '${M2M_ID}', client_secret: '${M2M_SECRET}'}\n"
    )
    return path


def test_login_acquires_token_with_client_credentials(cc_config_path, monkeypatch):
    from mcph.mcp_client import ServerError

    called = []

    async def fake_obtain(server, client_id, client_secret, *, timeout, store, announce=lambda endpoint: None):
        announce("http://localhost:8080/oauth/token")
        called.append((server.name, client_id, client_secret, timeout))
        return StoredToken("cc-token-value", expires_at=time.time() + 900)

    monkeypatch.setattr(cli, "obtain_token_with_client_credentials", fake_obtain)

    result = runner.invoke(app, ["-c", str(cc_config_path), "server", "login", "m2m-server"])

    assert result.exit_code == 0, result.output
    assert "Acquiring token for m2m-server (http://localhost:8080/mcp) from http://localhost:8080/oauth/token using client_credentials grant" in result.output
    assert re.search(r"Logged in to m2m-server; the token expires in 1[45] min \(client_credentials grant\)\.", result.output)
    assert called == [("m2m-server", "service-client", "service-secret", 300.0)]


def test_login_client_credentials_failure_reports_error(cc_config_path, monkeypatch):
    from mcph.mcp_client import ServerError

    async def fake_obtain(server, client_id, client_secret, *, timeout, store, **kwargs):
        raise ServerError("the token endpoint answered 401")

    monkeypatch.setattr(cli, "obtain_token_with_client_credentials", fake_obtain)

    result = runner.invoke(app, ["-c", str(cc_config_path), "server", "login", "m2m-server"])

    assert result.exit_code == 1
    assert "Error: the token endpoint answered 401" in result.output


def test_status_with_client_credentials(cc_config_path, tmp_path):
    store_token(cc_config_path, "m2m-server", expires_in=900)

    result = runner.invoke(app, ["-c", str(cc_config_path), "server", "status"])

    assert result.exit_code == 0, result.output
    assert re.search(
        r"^m2m-server +logged in; the token expires in 1[45] min; client_credentials grant$",
        result.output,
        re.M,
    )


# --- inspect --------------------------------------------------------------------------------


def test_server_inspect_single_server(run, monkeypatch):
    from mcph.mcp_client import ServerSnapshot, ToolAnnotations, ToolInfo

    async def fake_snapshot(target, cwd, timeout):
        return ServerSnapshot(
            server_name="docs-server",
            server_version="1.0.0",
            protocol_version="2024-11-05",
            startup_seconds=0.05,
            tools=(
                ToolInfo(
                    name="search_docs",
                    description="Search documentation",
                    input_schema={
                        "type": "object",
                        "properties": {"query": {"type": "string", "description": "Search term"}},
                        "required": ["query"],
                    },
                    annotations=ToolAnnotations(read_only_hint=True),
                ),
            ),
            transport="http",
        )

    monkeypatch.setattr(cli, "snapshot_server", fake_snapshot)

    result = run("server", "inspect", "docs")

    assert result.exit_code == 0, result.output
    assert "Server:   docs (http)" in result.output
    assert "Identity: docs-server 1.0.0" in result.output
    assert "Tools:    1 tools," in result.output
    assert "## search_docs" in result.output
    assert "[read-only]" in result.output
    assert "### Parameters (" in result.output
    assert "query (string, required): Search term" in result.output
    assert "### Tool Description (" in result.output
    assert "Search documentation" in result.output


def test_server_inspect_profile(run, monkeypatch):
    from mcph.mcp_client import ServerSnapshot, ToolInfo

    async def fake_snapshot(target, cwd, timeout):
        return ServerSnapshot(
            server_name="docs-server",
            server_version="1.0.0",
            protocol_version="2024-11-05",
            startup_seconds=0.05,
            tools=(
                ToolInfo(
                    name="search_docs",
                    description="Search documentation",
                    input_schema={"type": "object", "properties": {"query": {"type": "string"}}},
                ),
            ),
            transport="http",
        )

    monkeypatch.setattr(cli, "snapshot_server", fake_snapshot)

    result = run("server", "inspect", "docs", "--profile")

    assert result.exit_code == 0, result.output
    assert "Token Profile:" in result.output
    assert "search_docs" in result.output
    assert "description:" in result.output
    assert "input_schema:" in result.output


def test_server_inspect_json(run, monkeypatch):
    from mcph.mcp_client import ServerSnapshot, ToolInfo

    async def fake_snapshot(target, cwd, timeout):
        return ServerSnapshot(
            server_name="docs-server",
            server_version="1.0.0",
            protocol_version="2024-11-05",
            startup_seconds=0.05,
            tools=(
                ToolInfo(
                    name="search_docs",
                    description="Search documentation",
                    input_schema={"type": "object"},
                ),
            ),
            transport="http",
        )

    monkeypatch.setattr(cli, "snapshot_server", fake_snapshot)

    result = run("server", "inspect", "docs", "--json")

    assert result.exit_code == 0, result.output
    assert '"server": "docs"' in result.output
    assert '"tools_count": 1' in result.output


def test_server_inspect_schema(run, monkeypatch):
    from mcph.mcp_client import ServerSnapshot, ToolInfo

    async def fake_snapshot(target, cwd, timeout):
        return ServerSnapshot(
            server_name="docs-server",
            server_version="1.0.0",
            protocol_version="2024-11-05",
            startup_seconds=0.05,
            tools=(
                ToolInfo(
                    name="search_docs",
                    description="Search documentation",
                    input_schema={"type": "object", "properties": {"q": {"type": "string"}}},
                ),
            ),
            transport="http",
        )

    monkeypatch.setattr(cli, "snapshot_server", fake_snapshot)

    result = run("server", "inspect", "docs", "--schema")

    assert result.exit_code == 0, result.output
    assert '"search_docs": {' in result.output
    assert '"properties": {' in result.output


def test_server_inspect_gateway(run, monkeypatch):
    from mcph.mcp_client import ServerSnapshot, ToolInfo

    async def fake_snapshot(target, cwd, timeout):
        return ServerSnapshot(
            server_name=target.name,
            server_version="1.0.0",
            protocol_version="2024-11-05",
            startup_seconds=0.02,
            tools=(
                ToolInfo(
                    name="action",
                    description=f"Action on {target.name}",
                    input_schema={"type": "object"},
                ),
            ),
            transport=target.transport,
        )

    monkeypatch.setattr(cli, "snapshot_server", fake_snapshot)

    result = run("server", "inspect", "gateway")

    assert result.exit_code == 0, result.output
    assert "Server:   gateway (gateway)" in result.output
    assert "docs_action" in result.output
    assert "knowledge-base_action" in result.output


def test_server_inspect_unknown_server(run):
    result = run("server", "inspect", "nonexistent")

    assert result.exit_code == 2
    assert "Error: no server named 'nonexistent'" in result.output


def test_server_inspect_connection_failure(run, monkeypatch):
    from mcph.mcp_client import ServerError

    async def fake_snapshot(target, cwd, timeout):
        raise ServerError("connection refused on port 8080", stderr_tail="bind: address already in use")

    monkeypatch.setattr(cli, "snapshot_server", fake_snapshot)

    result = run("server", "inspect", "docs")

    assert result.exit_code == 1
    assert "Error: connection refused on port 8080" in result.output
    assert "bind: address already in use" in result.output



# --- picking the server -------------------------------------------------------------------


@pytest.mark.parametrize("command", ["login", "logout", "status"])
def test_an_unknown_server_is_reported_with_the_known_ones(run, command):
    result = run("server", command, "nope")

    assert result.exit_code == 2
    assert "no server named 'nope'" in result.output
    assert "(known: docs, knowledge-base, plain, local)" in result.output


@pytest.mark.parametrize("name", ["plain", "local"])
@pytest.mark.parametrize("command", ["login", "logout", "status"])
def test_a_server_without_oauth_login_is_refused(run, command, name):
    result = run("server", command, name)

    assert result.exit_code == 2
    assert f"server {name!r} does not use OAuth login" in result.output
    assert "transport: http" in result.output


@pytest.mark.parametrize("command", ["login", "logout", "status"])
def test_a_missing_config_is_reported(tmp_path, command):
    args = ["-c", str(tmp_path / "nope.yaml"), "server", command]
    result = runner.invoke(app, args if command == "status" else [*args, "docs"])

    assert result.exit_code == 2
    assert "Config file not found" in result.output
