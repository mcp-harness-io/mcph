import asyncio
import time
from types import SimpleNamespace

import pytest
from fastmcp import FastMCP
from fastmcp.client.auth.oauth import TokenStorageAdapter
from fastmcp.client.transports import FastMCPTransport
from mcp.shared.auth import OAuthToken
from mcp.types import ToolAnnotations as SdkToolAnnotations

from mcph import mcp_client
from mcph.auth_probe import AuthInfo
from mcph.config import (
    BearerAuthConfig,
    ClientCredentialsAuthConfig,
    HttpServerConfig,
    OAuthAuthConfig,
    StdioServerConfig,
)
from mcph.mcp_client import (
    ServerError,
    ToolAnnotations,
    ToolInfo,
    _auth_message,
    _read_token,
    _redact,
    _resolve_token,
    snapshot_http_server,
)
from mcph.oauth_refresh import RefreshError
from mcph.token_store import StoredToken, TokenStore


def http_server(
    variable: str | None = "DOCS_TOKEN", *, token: str | None = None, env_file: list[str] | None = None
) -> HttpServerConfig:
    """An http server whose bearer token is ``${variable}``, or ``token`` if that is given."""
    auth = None
    if variable or token:
        auth = BearerAuthConfig(type="bearer", token=token or f"${{{variable}}}")
    return HttpServerConfig(name="docs", transport="http", url="http://x/mcp", auth=auth, env_file=env_file or [])


# --- reading the token -------------------------------------------------------------------


def test_a_server_without_auth_has_no_token(monkeypatch):
    monkeypatch.setenv("DOCS_TOKEN", "ignored")

    assert _read_token(http_server(variable=None)) is None


def test_the_token_comes_from_the_named_environment_variable(monkeypatch):
    monkeypatch.setenv("DOCS_TOKEN", "abc.def-123")

    assert _read_token(http_server()) == "abc.def-123"


def test_whitespace_around_the_token_is_dropped(monkeypatch):
    monkeypatch.setenv("DOCS_TOKEN", "  abc123\n")

    assert _read_token(http_server()) == "abc123"


def test_the_token_may_come_from_the_env_file_of_the_server_when_the_environment_does_not_have_it(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("DOCS_TOKEN", raising=False)
    (tmp_path / ".env").write_text("DOCS_TOKEN=from-file\n")

    assert _read_token(http_server(env_file=[".env"]), tmp_path) == "from-file"


def test_the_environment_wins_over_the_env_file_for_the_token(tmp_path, monkeypatch):
    """As the shell wins over ``.env`` for ``${...}`` in Docker Compose: a stale file cannot hide a new token."""
    monkeypatch.setenv("DOCS_TOKEN", "from-the-shell")
    (tmp_path / ".env").write_text("DOCS_TOKEN=stale\n")

    assert _read_token(http_server(env_file=[".env"]), tmp_path) == "from-the-shell"


def test_a_token_can_be_put_together_from_the_environment_and_the_env_file(tmp_path, monkeypatch):
    monkeypatch.setenv("TOKEN_PREFIX", "pre")
    monkeypatch.delenv("TOKEN_SECRET", raising=False)
    (tmp_path / ".env").write_text("TOKEN_SECRET=sec\nTOKEN_PREFIX=ignored\n")

    server = http_server(token="${TOKEN_PREFIX}-${TOKEN_SECRET}", env_file=[".env"])

    assert _read_token(server, tmp_path) == "pre-sec"


def test_the_env_file_of_a_server_is_relative_to_the_directory_of_the_config_not_to_where_mcph_runs(
    tmp_path, monkeypatch
):
    project = tmp_path / "project"
    project.mkdir()
    (project / ".env").write_text("DOCS_TOKEN=here\n")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.delenv("DOCS_TOKEN", raising=False)

    assert _read_token(http_server(env_file=[".env"]), project) == "here"


def test_without_a_directory_the_env_file_is_relative_to_the_current_one(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("DOCS_TOKEN=cwd\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DOCS_TOKEN", raising=False)

    assert _read_token(http_server(env_file=[".env"])) == "cwd"


def test_a_token_that_is_nowhere_says_which_files_were_looked_in(tmp_path, monkeypatch):
    monkeypatch.delenv("DOCS_TOKEN", raising=False)
    (tmp_path / ".env").write_text("OTHER=1\n")

    with pytest.raises(ServerError) as excinfo:
        _read_token(http_server(env_file=[".env"]), tmp_path)

    assert excinfo.value.message == (
        "environment variable DOCS_TOKEN is not set, nor in .env (needed by auth.token)"
    )


def test_a_missing_env_file_is_a_server_error_with_its_full_path(tmp_path):
    with pytest.raises(ServerError) as excinfo:
        _read_token(http_server(env_file=["missing.env"]), tmp_path)

    assert excinfo.value.message == f"env_file {tmp_path / 'missing.env'} does not exist"


def test_an_env_file_is_not_read_when_the_server_has_no_bearer_token(tmp_path):
    # (the config refuses the combination; a server that has no token never reads a file)
    assert _read_token(http_server(variable=None), tmp_path) is None


def test_a_missing_variable_is_reported_by_name(monkeypatch):
    monkeypatch.delenv("DOCS_TOKEN", raising=False)

    with pytest.raises(ServerError) as excinfo:
        _read_token(http_server())

    assert excinfo.value.message == (
        "environment variable DOCS_TOKEN is not set (needed by auth.token)"
    )


@pytest.mark.parametrize("value", ["", "   ", "\n"])
def test_an_empty_variable_is_reported(monkeypatch, value):
    monkeypatch.setenv("DOCS_TOKEN", value)

    with pytest.raises(ServerError) as excinfo:
        _read_token(http_server())

    assert excinfo.value.message == "auth.token is empty ($DOCS_TOKEN is empty)"


@pytest.mark.parametrize("value", ["two words", "line1\nline2", "tab\tsep", "caf\u00e9"])
def test_a_token_that_cannot_go_into_a_header_is_rejected_without_echoing_it(
    monkeypatch, value
):
    monkeypatch.setenv("DOCS_TOKEN", value)

    with pytest.raises(ServerError) as excinfo:
        _read_token(http_server())

    assert "does not hold a usable bearer token" in str(excinfo.value)
    assert "check $DOCS_TOKEN" in str(excinfo.value)
    assert value not in str(excinfo.value)


def test_a_token_can_be_put_together_from_several_variables_and_text(monkeypatch):
    monkeypatch.setenv("TOKEN_PREFIX", "pre")
    monkeypatch.setenv("TOKEN_SECRET", "sec")
    server = http_server(token="${TOKEN_PREFIX}-${TOKEN_SECRET}")

    assert _read_token(server) == "pre-sec"


def test_a_token_made_of_several_variables_names_them_all(monkeypatch):
    server = http_server(token="${TOKEN_PREFIX}${TOKEN_SECRET}")
    monkeypatch.setenv("TOKEN_PREFIX", "")
    monkeypatch.setenv("TOKEN_SECRET", " ")

    with pytest.raises(ServerError) as empty:
        _read_token(server)
    monkeypatch.setenv("TOKEN_SECRET", "two words")
    with pytest.raises(ServerError) as unusable:
        _read_token(server)

    assert empty.value.message == "auth.token is empty ($TOKEN_PREFIX, $TOKEN_SECRET are empty)"
    assert "check $TOKEN_PREFIX, $TOKEN_SECRET" in unusable.value.message
    assert _auth_message(server, AuthInfo(challenge=None)) == (
        "the server rejected the token in $TOKEN_PREFIX, $TOKEN_SECRET (HTTP 401)"
    )


def test_a_dollar_pair_in_the_token_is_a_literal_dollar(monkeypatch):
    monkeypatch.setenv("TOKEN_SECRET", "sec")

    assert _read_token(http_server(token="a$$b${TOKEN_SECRET}")) == "a$bsec"


# --- explaining a refusal ------------------------------------------------------------------


def test_without_auth_the_message_says_to_add_auth():
    message = _auth_message(http_server(variable=None), AuthInfo(challenge=None))

    assert message == (
        "authentication required: the server answered 401 "
        "(add `auth` to this server in mcph.yaml)"
    )


def test_a_refused_token_names_the_variable_not_the_value():
    message = _auth_message(http_server(), AuthInfo(challenge=None, error="invalid_token"))

    assert message == "the server rejected the token in $DOCS_TOKEN (HTTP 401)"


def test_a_missing_scope_has_its_own_message():
    auth = AuthInfo(challenge=None, status=403, error="insufficient_scope")

    assert _auth_message(http_server(), auth) == (
        "the token in $DOCS_TOKEN lacks a scope the server requires"
    )


# --- redaction -------------------------------------------------------------------------------


def test_secrets_are_hidden_in_library_error_text():
    text = "Illegal header value b'Bearer s3cr3t' while using s3cr3t"

    assert _redact(text, ["s3cr3t"]) == "Illegal header value b'Bearer ***' while using ***"


def test_text_without_secrets_is_left_alone():
    assert _redact("Not Found", ["s3cr3t"]) == "Not Found"
    assert _redact("Not Found", []) == "Not Found"


# --- OAuth: the token that `mcph server auth login` stored ---------------------------------------


def oauth_server() -> HttpServerConfig:
    return HttpServerConfig(
        name="docs",
        transport="http",
        url="http://x/mcp",
        auth=OAuthAuthConfig(type="oauth"),
    )


def store_token(store: TokenStore, **fields) -> None:
    server = oauth_server()
    adapter = TokenStorageAdapter(store.open(server), server.url)
    fields.setdefault("access_token", "stored-token")
    asyncio.run(adapter.set_tokens(OAuthToken(token_type="Bearer", **fields)))


def resolve(server: HttpServerConfig, store: TokenStore) -> str | None:
    return asyncio.run(_resolve_token(server, store))


def test_the_stored_token_is_used(tmp_path):
    store = TokenStore(tmp_path)
    store_token(store, expires_in=900)

    assert resolve(oauth_server(), store) == "stored-token"


def test_a_token_without_a_known_expiry_is_used(tmp_path):
    store = TokenStore(tmp_path)
    store_token(store)  # no expires_in

    assert resolve(oauth_server(), store) == "stored-token"


def test_without_a_login_the_message_says_which_command_to_run(tmp_path):
    with pytest.raises(ServerError) as excinfo:
        resolve(oauth_server(), TokenStore(tmp_path))

    assert excinfo.value.message == "not logged in (run `mcph server auth login docs`)"


def test_an_expired_token_says_how_long_ago_and_what_to_do(tmp_path):
    store = TokenStore(tmp_path)
    store_token(store, expires_in=1)
    asyncio.run(asyncio.sleep(1.2))

    with pytest.raises(ServerError) as excinfo:
        resolve(oauth_server(), store)

    message = excinfo.value.message
    assert message.startswith("the stored token expired ")
    assert message.endswith(" ago (run `mcph server auth login docs`)")
    assert "stored-token" not in message


# --- OAuth: a token that has expired is refreshed, if the login left a refresh token ----------


@pytest.fixture
def refreshing(monkeypatch):
    """Replace the refresh; records its calls. ``outcome`` is the token, or the error to raise."""
    calls = []
    outcome = {"result": StoredToken("refreshed-token", expires_at=time.time() + 900, refreshable=True)}

    async def fake_refresh(server, store, *, timeout):
        calls.append({"server": server.name, "timeout": timeout})
        if isinstance(outcome["result"], Exception):
            raise outcome["result"]
        return outcome["result"]

    monkeypatch.setattr(mcp_client, "refresh", fake_refresh)
    return calls, outcome


def resolve_with_timeout(store: TokenStore, timeout: float = 7) -> str | None:
    return asyncio.run(_resolve_token(oauth_server(), store, timeout))


def test_an_expired_token_is_refreshed_and_the_new_one_is_used(tmp_path, refreshing):
    calls, _ = refreshing
    store = TokenStore(tmp_path)
    store_token(store, expires_in=-120, refresh_token="the-refresh-token")

    assert resolve_with_timeout(store) == "refreshed-token"
    assert calls == [{"server": "docs", "timeout": 7}]


def test_a_token_that_is_about_to_expire_is_refreshed_too(tmp_path, refreshing):
    calls, _ = refreshing
    store = TokenStore(tmp_path)
    store_token(store, expires_in=30, refresh_token="the-refresh-token")

    assert resolve_with_timeout(store) == "refreshed-token"
    assert len(calls) == 1


def test_a_token_with_time_left_is_used_as_it_is(tmp_path, refreshing):
    calls, _ = refreshing
    store = TokenStore(tmp_path)
    store_token(store, expires_in=900, refresh_token="the-refresh-token")

    assert resolve_with_timeout(store) == "stored-token"
    assert calls == []


def test_a_token_without_a_known_expiry_is_never_refreshed(tmp_path, refreshing):
    calls, _ = refreshing
    store = TokenStore(tmp_path)
    store_token(store, refresh_token="the-refresh-token")  # no expires_in

    assert resolve_with_timeout(store) == "stored-token"
    assert calls == []


def test_an_expired_token_without_a_refresh_token_is_not_refreshed(tmp_path, refreshing):
    calls, _ = refreshing
    store = TokenStore(tmp_path)
    store_token(store, expires_in=-120)

    with pytest.raises(ServerError) as excinfo:
        resolve_with_timeout(store)

    assert excinfo.value.message.startswith("the stored token expired ")
    assert excinfo.value.message.endswith(" ago (run `mcph server auth login docs`)")
    assert calls == []


def test_when_the_refresh_fails_an_expired_token_says_why_and_asks_for_a_login(tmp_path, refreshing):
    _, outcome = refreshing
    outcome["result"] = RefreshError("the authorization server rejected the refresh token (invalid_grant)")
    store = TokenStore(tmp_path)
    store_token(store, expires_in=-120, refresh_token="the-refresh-token")

    with pytest.raises(ServerError) as excinfo:
        resolve_with_timeout(store)

    message = excinfo.value.message
    assert message.startswith("the stored token expired ")
    assert message.endswith(
        " ago and refreshing it failed: the authorization server rejected the refresh token "
        "(invalid_grant) (run `mcph server auth login docs`)"
    )
    assert "stored-token" not in message and "the-refresh-token" not in message


def test_when_the_refresh_fails_a_token_that_has_not_expired_yet_is_still_used(tmp_path, refreshing):
    _, outcome = refreshing
    outcome["result"] = RefreshError("cannot reach the token endpoint")
    store = TokenStore(tmp_path)
    store_token(store, expires_in=30, refresh_token="the-refresh-token")

    assert resolve_with_timeout(store) == "stored-token"


def test_an_expired_login_that_cannot_be_refreshed_asks_the_server_too(tmp_path, monkeypatch, refreshing):
    _, outcome = refreshing
    outcome["result"] = RefreshError("no luck")
    store = TokenStore(tmp_path)
    store_token(store, expires_in=-120, refresh_token="the-refresh-token")
    calls = asked_server(monkeypatch, AuthInfo(challenge=None))

    with pytest.raises(ServerError) as excinfo:
        asyncio.run(snapshot_http_server(oauth_server(), timeout=7, store=store))

    assert "refreshing it failed: no luck" in excinfo.value.message
    assert excinfo.value.auth is not None and len(calls) == 1


def test_an_unreadable_token_says_to_log_in_again(tmp_path):
    store = TokenStore(tmp_path)
    store_token(store, expires_in=900)
    [token_file] = [
        p for p in store.directory(oauth_server()).rglob("*_tokens-*.json") if p.is_file()
    ]
    token_file.write_text("garbage")

    with pytest.raises(ServerError, match=r"cannot read the stored token .*\(run `mcph server auth login docs`\)"):
        resolve(oauth_server(), store)


def test_servers_without_oauth_do_not_touch_the_store(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCS_TOKEN", "from-env")

    assert resolve(http_server(), TokenStore(tmp_path)) == "from-env"
    assert resolve(http_server(variable=None), TokenStore(tmp_path)) is None
    assert not (tmp_path / "oauth").exists()


def test_a_rejected_stored_token_says_to_log_in_again():
    message = _auth_message(oauth_server(), AuthInfo(challenge=None, error="invalid_token"))

    assert message == (
        "the server rejected the stored token (HTTP 401); "
        "run `mcph server auth login docs` again"
    )


def test_a_stored_token_without_the_needed_scope_says_to_add_it():
    auth = AuthInfo(challenge=None, status=403, error="insufficient_scope")

    assert _auth_message(oauth_server(), auth) == (
        "the stored token lacks a scope the server requires "
        "(add it to `scopes`, then run `mcph server auth login docs` again)"
    )


# --- a server we cannot log in to yet asks the server what it needs ----------------------------


def asked_server(monkeypatch, answer: AuthInfo | None) -> list[dict]:
    calls = []

    async def fake_probe(url, *, timeout, token=None):
        calls.append({"url": url, "timeout": timeout, "token": token})
        return answer

    monkeypatch.setattr(mcp_client, "probe_auth", fake_probe)
    return calls


def test_client_credentials_server_without_a_login_asks_the_server_what_it_needs(tmp_path, monkeypatch):
    cc_server = HttpServerConfig(
        name="cc-srv",
        transport="http",
        url="http://x/mcp",
        auth=ClientCredentialsAuthConfig(
            type="client_credentials",
            client_id="${MISSING_ID}",
            client_secret="${MISSING_SECRET}",
        ),
    )
    answer = AuthInfo(challenge='Bearer realm="x"', authorization_servers=("https://as/",))
    calls = asked_server(monkeypatch, answer)

    with pytest.raises(ServerError) as excinfo:
        asyncio.run(snapshot_http_server(cc_server, timeout=7, store=TokenStore(tmp_path)))

    assert excinfo.value.auth is not None and len(calls) == 1


def test_without_a_login_the_server_is_asked_what_it_needs(tmp_path, monkeypatch):
    answer = AuthInfo(challenge='Bearer realm="x"', authorization_servers=("https://as/",))
    calls = asked_server(monkeypatch, answer)

    with pytest.raises(ServerError) as excinfo:
        asyncio.run(snapshot_http_server(oauth_server(), timeout=7, store=TokenStore(tmp_path)))

    assert excinfo.value.message == "not logged in (run `mcph server auth login docs`)"
    assert excinfo.value.auth is answer
    assert calls == [{"url": "http://x/mcp", "timeout": 7, "token": None}]  # no credentials


def test_a_server_that_does_not_need_auth_adds_nothing(tmp_path, monkeypatch):
    asked_server(monkeypatch, None)

    with pytest.raises(ServerError) as excinfo:
        asyncio.run(snapshot_http_server(oauth_server(), timeout=7, store=TokenStore(tmp_path)))

    assert excinfo.value.auth is None


def test_an_expired_login_asks_too(tmp_path, monkeypatch):
    store = TokenStore(tmp_path)
    store_token(store, expires_in=1)
    asyncio.run(asyncio.sleep(1.2))
    calls = asked_server(monkeypatch, AuthInfo(challenge=None))

    with pytest.raises(ServerError) as excinfo:
        asyncio.run(snapshot_http_server(oauth_server(), timeout=7, store=store))

    assert excinfo.value.message.startswith("the stored token expired")
    assert excinfo.value.auth is not None and len(calls) == 1


def test_a_missing_bearer_token_variable_does_not_ask(monkeypatch):
    monkeypatch.delenv("DOCS_TOKEN", raising=False)
    calls = asked_server(monkeypatch, AuthInfo(challenge=None))

    with pytest.raises(ServerError, match="is not set") as excinfo:
        asyncio.run(snapshot_http_server(http_server(), timeout=7))

    assert excinfo.value.auth is None
    assert calls == []


def test_snapshot_http_server_with_command_starts_and_stops_process(tmp_path, monkeypatch):
    started = []
    stopped = []

    class FakeProcess:
        def start(self):
            started.append(True)

        def stop(self):
            stopped.append(True)
            return 0

    monkeypatch.setattr("mcph.server_process.ServerProcess", lambda server, base_dir, timeout, log: FakeProcess())

    async def fake_snapshot(transport, *, kind, connecting, timeout, secrets=()):
        assert len(started) == 1
        assert len(stopped) == 0
        return mcp_client.ServerSnapshot("server", "1.0", "2024-11-05", 0.1, ())

    monkeypatch.setattr(mcp_client, "_snapshot", fake_snapshot)

    server = HttpServerConfig(
        name="local-http",
        transport="http",
        url="http://127.0.0.1:8080/mcp",
        command="python",
        args=["server.py"],
    )

    snapshot = asyncio.run(snapshot_http_server(server, base_dir=tmp_path))
    assert snapshot.server_name == "server"
    assert len(started) == 1
    assert len(stopped) == 1



# --- what is known about each tool ---------------------------------------------------------


def snapshot_of(server: FastMCP):
    """The snapshot mcph takes of an in-memory server."""
    return asyncio.run(
        mcp_client._snapshot(
            FastMCPTransport(server), kind="stdio", connecting="connecting", timeout=10
        )
    )


def tool_of(server: FastMCP, name: str) -> ToolInfo:
    return next(tool for tool in snapshot_of(server).tools if tool.name == name)


@pytest.fixture
def server() -> FastMCP:
    return FastMCP("demo")


def test_a_tool_carries_everything_the_server_says_about_it(server):
    @server.tool(
        title="Get an order",
        annotations=SdkToolAnnotations(
            title="Order getter",
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        ),
    )
    def get_order(order_id: int, verbose: bool = False) -> dict:
        """Fetch an order."""
        return {"id": order_id}

    tool = tool_of(server, "get_order")

    assert (tool.name, tool.title, tool.description) == ("get_order", "Get an order", "Fetch an order.")
    assert tool.input_schema["type"] == "object"
    assert tool.input_schema["properties"]["order_id"] == {"type": "integer"}
    assert tool.input_schema["properties"]["verbose"]["type"] == "boolean"
    assert tool.input_schema["required"] == ["order_id"]
    assert tool.output_schema is not None and tool.output_schema["type"] == "object"
    assert tool.annotations == ToolAnnotations(
        title="Order getter",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )


def test_a_tool_without_annotations_has_annotations_that_say_nothing(server):
    @server.tool()
    def plain() -> str:
        return "x"

    assert tool_of(server, "plain").annotations == ToolAnnotations()


def test_a_hint_the_server_left_out_is_none_and_not_false(server):
    @server.tool(annotations=SdkToolAnnotations(readOnlyHint=True))
    def lookup() -> str:
        return "x"

    annotations = tool_of(server, "lookup").annotations

    assert annotations.read_only_hint is True
    assert annotations.destructive_hint is None
    assert annotations.idempotent_hint is None
    assert annotations.open_world_hint is None
    assert annotations.title is None


def test_a_tool_without_a_description_or_an_output_schema_has_none(server):
    @server.tool(output_schema=None)
    def bare(name: str) -> str:
        return name

    tool = tool_of(server, "bare")

    assert tool.description is None
    assert tool.output_schema is None
    assert tool.input_schema["properties"] == {"name": {"type": "string"}}


def test_a_schema_is_kept_as_the_server_sent_it_including_unions_and_nesting(server):
    @server.tool()
    def search(query: str | int, filters: dict[str, list[str]] | None = None) -> str:
        return "x"

    properties = tool_of(server, "search").input_schema["properties"]

    assert {"type": "string"} in properties["query"]["anyOf"]
    assert {"type": "integer"} in properties["query"]["anyOf"]
    assert any(option.get("type") == "object" for option in properties["filters"]["anyOf"])


def test_every_tool_of_the_server_is_listed_in_order(server):
    for name in ("first", "second", "third"):
        server.tool(name=name)(lambda: "x")

    assert [tool.name for tool in snapshot_of(server).tools] == ["first", "second", "third"]


def test_a_tool_can_still_be_made_from_its_name_alone():
    tool = ToolInfo("get_order")

    assert tool == ToolInfo("get_order", None, None, {}, None, ToolAnnotations())
    assert tool.input_schema == {} and tool.output_schema is None


def test_tools_do_not_share_their_default_schema():
    first, second = ToolInfo("a"), ToolInfo("b")

    first.input_schema["x"] = 1

    assert second.input_schema == {}


def test_missing_parts_of_a_tool_from_the_client_become_the_neutral_values():
    sdk_tool = SimpleNamespace(
        name="t",
        description=None,
        title=None,
        input_schema=None,
        output_schema=None,
        annotations=None,
    )

    assert mcp_client._tool_info(sdk_tool) == ToolInfo("t")


# --- the environment of a stdio server -----------------------------------------------------


def stdio_server(**fields) -> StdioServerConfig:
    return StdioServerConfig(name="orders", transport="stdio", command="uv", **fields)


@pytest.fixture
def started(monkeypatch):
    """Stand in for starting a server; records how its transport was made."""
    made: dict = {}

    class FakeTransport:
        def __init__(self, **kwargs):
            made.update(kwargs)

    async def fake_snapshot(transport, **kwargs):
        made["started"] = True
        return "a snapshot"

    monkeypatch.setattr(mcp_client, "StdioTransport", FakeTransport)
    monkeypatch.setattr(mcp_client, "_snapshot", fake_snapshot)
    return made


def start(server: StdioServerConfig, directory) -> object:
    return asyncio.run(mcp_client.snapshot_stdio_server(server, cwd=directory, timeout=5))


def test_a_server_gets_the_variables_of_its_files_and_env(tmp_path, monkeypatch, started):
    (tmp_path / ".env").write_text("FROM_FILE=file\nSHARED=file\n")
    monkeypatch.setenv("MCPH_TEST_SECRET", "from the shell")
    server = stdio_server(
        env={"LITERAL": "1", "SHARED": "env", "REFERENCE": "${MCPH_TEST_SECRET}"},
        env_file=[".env"],
    )

    assert start(server, tmp_path) == "a snapshot"

    assert started["env"] == {
        "LITERAL": "1",
        "REFERENCE": "from the shell",
        "FROM_FILE": "file",
        "SHARED": "env",  # the env entry wins over the same variable in the file
    }
    assert started["cwd"] == str(tmp_path)


def test_a_server_with_nothing_configured_gets_the_default_environment(tmp_path, started):
    start(stdio_server(), tmp_path)

    assert started["env"] is None  # the SDK's minimal environment, as before


def test_a_missing_file_is_a_server_error_and_nothing_is_started(tmp_path, started):
    with pytest.raises(ServerError) as excinfo:
        start(stdio_server(env_file=["missing.env"]), tmp_path)

    assert excinfo.value.message == f"env_file {tmp_path / 'missing.env'} does not exist"
    assert "started" not in started


def test_an_unset_variable_is_a_server_error_and_nothing_is_started(tmp_path, monkeypatch, started):
    monkeypatch.delenv("MCPH_TEST_UNSET", raising=False)

    with pytest.raises(ServerError) as excinfo:
        start(stdio_server(env={"API_KEY": "${MCPH_TEST_UNSET}"}), tmp_path)

    assert excinfo.value.message == (
        "environment variable MCPH_TEST_UNSET is not set (needed by env.API_KEY)"
    )
    assert "started" not in started
