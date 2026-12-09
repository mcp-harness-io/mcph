"""The relay's connection to an http server: its authentication, and its failures as answers."""

import asyncio
import time

import httpx2
import pytest
from fastmcp.client.auth.oauth import TokenStorageAdapter
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from mcph import mcp_client
from mcph.config import BearerAuthConfig, ClientCredentialsAuthConfig, HttpServerConfig, OAuthAuthConfig
from mcph.mcp_client import ServerError
from mcph.oauth_refresh import RefreshError
from mcph.proxy import upstream as upstream_module
from mcph.proxy.upstream import (
    ExplainingTransport,
    StoredTokenAuth,
    _origin,
    open_http_upstream,
)
from mcph.token_store import StoredToken, TokenStore

URL = "http://x/mcp"
LOGIN = "run `mcph server auth login docs`"


def oauth_server() -> HttpServerConfig:
    return HttpServerConfig(name="docs", transport="http", url=URL, auth=OAuthAuthConfig(type="oauth"))


def server_with(auth) -> HttpServerConfig:
    return HttpServerConfig(name="docs", transport="http", url=URL, auth=auth)


async def store_token_now(store: TokenStore, **fields) -> None:
    """Leave a login behind, as ``mcph server auth login`` does (for use while a loop is running)."""
    server = oauth_server()
    adapter = TokenStorageAdapter(store.open(server), server.url)
    fields.setdefault("access_token", "stored")
    fields.setdefault("expires_in", 900)
    await adapter.set_tokens(OAuthToken(token_type="Bearer", **fields))


def store_token(store: TokenStore, **fields) -> None:
    asyncio.run(store_token_now(store, **fields))


class Server:
    """A server that answers by a rule, and remembers the token of every request."""

    def __init__(self, rule=lambda request, seen: httpx2.Response(200, json={})):
        self.rule, self.tokens = rule, []

    def __call__(self, request: httpx2.Request):
        self.tokens.append(request.headers.get("authorization"))
        return self.rule(request, self.tokens)  # a rule may be async: the mock transport waits for it


def client_for(auth, server: Server) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(auth=auth, transport=httpx2.MockTransport(server))


def post(client: httpx2.AsyncClient):
    return client.post(URL, json={"jsonrpc": "2.0", "id": 1, "method": "ping"})


def auth_for(store: TokenStore, logs: list[str]) -> StoredTokenAuth:
    return StoredTokenAuth(oauth_server(), store, timeout=5, log=logs.append)


async def fake_refresh(server, store, *, timeout):
    """A refresh that works: it stores the new token and returns it."""
    await store.save_tokens(
        server, OAuthToken(access_token="renewed", refresh_token="next", expires_in=900, token_type="Bearer")
    )
    return StoredToken("renewed", time.time() + 900, refreshable=True)


# --- the stored token is sent ----------------------------------------------------------------------


def test_the_stored_token_is_sent_and_nothing_is_renewed_while_it_lasts(tmp_path, monkeypatch):
    store, logs = TokenStore(tmp_path), []
    store_token(store, access_token="stored", refresh_token="r")
    never = []
    monkeypatch.setattr(mcp_client, "refresh", lambda *a, **k: never.append(1))
    server = Server()

    async def go():
        async with client_for(auth_for(store, logs), server) as client:
            await post(client)
            await post(client)

    asyncio.run(go())

    assert server.tokens == ["Bearer stored", "Bearer stored"]
    assert never == [] and logs == []


def test_a_token_that_has_run_out_is_renewed_before_the_request_is_sent(tmp_path, monkeypatch):
    store, logs = TokenStore(tmp_path), []
    store_token(store, access_token="old", refresh_token="r", expires_in=-120)
    monkeypatch.setattr(mcp_client, "refresh", fake_refresh)
    server = Server()

    async def go():
        async with client_for(auth_for(store, logs), server) as client:
            await post(client)
            await post(client)  # the renewed token is in the store now: nothing more to do

    asyncio.run(go())

    assert server.tokens == ["Bearer renewed", "Bearer renewed"]


def test_requests_at_the_same_moment_renew_the_token_once(tmp_path, monkeypatch):
    """A rotated refresh token can be used once: the second request must find the new token."""
    store, logs, calls = TokenStore(tmp_path), [], []
    store_token(store, access_token="old", refresh_token="r", expires_in=-120)

    async def slow_refresh(server, store, *, timeout):
        calls.append(1)
        await asyncio.sleep(0.1)
        return await fake_refresh(server, store, timeout=timeout)

    monkeypatch.setattr(mcp_client, "refresh", slow_refresh)
    server = Server()

    async def go():
        async with client_for(auth_for(store, logs), server) as client:
            await asyncio.gather(*(post(client) for _ in range(4)))

    asyncio.run(go())

    assert len(calls) == 1
    assert server.tokens == ["Bearer renewed"] * 4


def test_a_new_login_is_used_at_once_while_the_proxy_runs(tmp_path):
    store, logs = TokenStore(tmp_path), []
    auth = auth_for(store, logs)
    server = Server()

    async def go():
        async with client_for(auth, server) as client:
            await post(client)  # not logged in
            problem = auth.problem
            await store_token_now(store, access_token="fresh-login")  # the user, in another terminal
            await post(client)
            return problem

    problem = asyncio.run(go())

    assert problem == f"not logged in ({LOGIN})"
    assert server.tokens == [None, "Bearer fresh-login"]
    assert auth.problem is None


def test_the_same_problem_is_said_once_however_often_the_client_asks(tmp_path):
    store, logs = TokenStore(tmp_path), []
    server = Server()

    async def go():
        async with client_for(auth_for(store, logs), server) as client:
            for _ in range(5):
                await post(client)

    asyncio.run(go())

    assert logs == [f"mcph proxy: not logged in ({LOGIN})"]


def test_an_expired_token_that_cannot_be_renewed_is_not_sent_and_says_why(tmp_path):
    store, logs = TokenStore(tmp_path), []
    store_token(store, access_token="old", expires_in=-120)  # and no refresh token
    auth = auth_for(store, logs)
    server = Server()

    async def go():
        async with client_for(auth, server) as client:
            await post(client)

    asyncio.run(go())

    assert server.tokens == [None]
    assert auth.problem.startswith("the stored token expired ") and auth.problem.endswith(f"ago ({LOGIN})")


# --- a refusal is tried again with a renewed token -----------------------------------------------------


def refuse_until(token: str):
    """A rule: 401 for every token but ``token``."""

    def rule(request, seen):
        ok = request.headers.get("authorization") == f"Bearer {token}"
        return httpx2.Response(200 if ok else 401, json={})

    return rule


def test_a_refused_token_that_was_renewed_elsewhere_in_the_meantime_is_replaced(tmp_path):
    store, logs = TokenStore(tmp_path), []
    store_token(store, access_token="old")

    async def rule(request, seen):
        if len(seen) == 1:  # another mcph renews the token while this request is on its way
            await store_token_now(store, access_token="elsewhere")
        return refuse_until("elsewhere")(request, seen)

    server = Server(rule)

    async def go():
        async with client_for(auth_for(store, logs), server) as client:
            return (await post(client)).status_code

    assert asyncio.run(go()) == 200
    assert server.tokens == ["Bearer old", "Bearer elsewhere"]


def test_a_refused_token_is_renewed_with_the_refresh_token_and_the_request_is_tried_again(tmp_path, monkeypatch):
    store, logs, calls = TokenStore(tmp_path), [], []
    store_token(store, access_token="revoked", refresh_token="r")  # valid for 15 minutes, but refused

    async def renewing(server, store, *, timeout):
        calls.append(1)
        return await fake_refresh(server, store, timeout=timeout)

    monkeypatch.setattr(upstream_module, "refresh", renewing)
    server = Server(refuse_until("renewed"))

    async def go():
        async with client_for(auth_for(store, logs), server) as client:
            return (await post(client)).status_code

    assert asyncio.run(go()) == 200
    assert server.tokens == ["Bearer revoked", "Bearer renewed"]
    assert calls == [1]


def test_a_refused_token_with_client_credentials_is_reacquired_and_retried(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCS_ID", "doc-id")
    monkeypatch.setenv("DOCS_SECRET", "doc-secret")
    server_cfg = HttpServerConfig(
        name="docs",
        transport="http",
        url=URL,
        auth=ClientCredentialsAuthConfig(
            type="client_credentials",
            client_id="${DOCS_ID}",
            client_secret="${DOCS_SECRET}",
        ),
    )
    store, logs = TokenStore(tmp_path), []
    store_token(store, access_token="revoked")
    calls = []

    async def fake_obtain(server, client_id, client_secret, *, timeout, store):
        calls.append(1)
        return StoredToken("reacquired-token", expires_at=time.time() + 900)

    monkeypatch.setattr(upstream_module, "obtain_token_with_client_credentials", fake_obtain)
    server = Server(refuse_until("reacquired-token"))

    async def go():
        async with client_for(StoredTokenAuth(server_cfg, store, timeout=7, log=logs.append), server) as client:
            return (await post(client)).status_code

    assert asyncio.run(go()) == 200
    assert server.tokens == ["Bearer revoked", "Bearer reacquired-token"]
    assert calls == [1]


def test_a_refusal_when_client_credentials_acquisition_fails_reports_problem(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCS_ID", "doc-id")
    monkeypatch.setenv("DOCS_SECRET", "doc-secret")
    server_cfg = HttpServerConfig(
        name="docs",
        transport="http",
        url=URL,
        auth=ClientCredentialsAuthConfig(
            type="client_credentials",
            client_id="${DOCS_ID}",
            client_secret="${DOCS_SECRET}",
        ),
    )
    store, logs = TokenStore(tmp_path), []
    store_token(store, access_token="revoked")

    async def failing(server, client_id, client_secret, *, timeout, store):
        raise ServerError("token endpoint rejected credentials")

    monkeypatch.setattr(upstream_module, "obtain_token_with_client_credentials", failing)
    server = Server(refuse_until("never"))
    auth = StoredTokenAuth(server_cfg, store, timeout=7, log=logs.append)

    async def go():
        async with client_for(auth, server) as client:
            return (await post(client)).status_code

    assert asyncio.run(go()) == 401
    assert server.tokens == ["Bearer revoked"]
    expected = "the server rejected the token and acquiring a new one failed: token endpoint rejected credentials"
    assert auth.problem == expected and logs == [f"mcph proxy: {expected}"]


def test_a_refused_token_that_cannot_be_renewed_is_not_tried_again(tmp_path):
    store, logs = TokenStore(tmp_path), []
    store_token(store, access_token="revoked")  # no refresh token
    server = Server(refuse_until("never"))

    async def go():
        async with client_for(auth_for(store, logs), server) as client:
            return (await post(client)).status_code

    assert asyncio.run(go()) == 401
    assert server.tokens == ["Bearer revoked"]  # one request, no retry


def test_a_refresh_that_fails_after_a_refusal_is_said_and_the_refusal_stands(tmp_path, monkeypatch):
    store, logs = TokenStore(tmp_path), []
    store_token(store, access_token="revoked", refresh_token="r")

    async def failing(server, store, *, timeout):
        raise RefreshError("the authorization server rejected the refresh token (invalid_grant)")

    monkeypatch.setattr(upstream_module, "refresh", failing)
    server = Server(refuse_until("never"))
    auth = auth_for(store, logs)

    async def go():
        async with client_for(auth, server) as client:
            return (await post(client)).status_code

    assert asyncio.run(go()) == 401
    assert server.tokens == ["Bearer revoked"]
    expected = (
        "the server rejected the stored token and refreshing it failed: the authorization server "
        f"rejected the refresh token (invalid_grant) ({LOGIN})"
    )
    assert auth.problem == expected and logs == [f"mcph proxy: {expected}"]


def test_a_refusal_when_the_store_cannot_be_read_is_not_tried_again(tmp_path):
    store, logs = TokenStore(tmp_path), []
    store_token(store, access_token="revoked", refresh_token="r")
    server_config = oauth_server()

    def rule(request, seen):
        [file] = [p for p in store.directory(server_config).rglob("*_tokens-*.json") if p.is_file()]
        file.write_text("garbage")  # the files are damaged while the request is on its way
        return httpx2.Response(401, json={})

    server = Server(rule)

    async def go():
        async with client_for(auth_for(store, logs), server) as client:
            return (await post(client)).status_code

    assert asyncio.run(go()) == 401
    assert len(server.tokens) == 1


def test_a_refusal_when_the_user_has_logged_out_in_the_meantime_is_not_tried_again(tmp_path):
    store, logs = TokenStore(tmp_path), []
    store_token(store, access_token="revoked", refresh_token="r")

    def rule(request, seen):
        store.delete(oauth_server())
        return httpx2.Response(401, json={})

    server = Server(rule)

    async def go():
        async with client_for(auth_for(store, logs), server) as client:
            return (await post(client)).status_code

    assert asyncio.run(go()) == 401
    assert len(server.tokens) == 1


@pytest.mark.parametrize("status", [400, 403, 500])
def test_only_a_401_is_tried_again(tmp_path, status):
    store, logs = TokenStore(tmp_path), []
    store_token(store, refresh_token="r")
    server = Server(lambda request, seen: httpx2.Response(status, json={}))

    async def go():
        async with client_for(auth_for(store, logs), server) as client:
            return (await post(client)).status_code

    assert asyncio.run(go()) == status
    assert len(server.tokens) == 1


def test_a_refusal_of_a_request_that_carried_no_token_is_not_tried_again(tmp_path):
    store, logs = TokenStore(tmp_path), []  # not logged in
    server = Server(lambda request, seen: httpx2.Response(401, json={}))

    async def go():
        async with client_for(auth_for(store, logs), server) as client:
            return (await post(client)).status_code

    assert asyncio.run(go()) == 401
    assert server.tokens == [None]


# --- failures become answers ------------------------------------------------------------------------------


class Inner(httpx2.AsyncBaseTransport):
    def __init__(self, behave):
        self.behave, self.closed = behave, False

    async def handle_async_request(self, request):
        return self.behave(request)

    async def aclose(self):
        self.closed = True


def explaining(behave, explain=lambda response: "the explanation", logs=None):
    inner = Inner(behave)
    transport = ExplainingTransport(inner, explain, (logs if logs is not None else []).append)
    return inner, transport, httpx2.AsyncClient(transport=transport)


def answer_of(response: httpx2.Response) -> dict:
    return response.json()


def test_a_response_that_is_no_refusal_is_passed_on_as_it_is():
    _, _, client = explaining(lambda request: httpx2.Response(200, json={"ok": True}))

    response = asyncio.run(post(client))

    assert (response.status_code, response.json()) == (200, {"ok": True})


def raising(error):
    def behave(request):
        raise error

    return behave


def test_a_server_that_cannot_be_reached_is_answered_with_a_json_rpc_error():
    logs: list[str] = []
    _, _, client = explaining(raising(httpx2.ConnectError("Connection refused")), logs=logs)

    response = asyncio.run(client.post("http://localhost:8080/mcp", json={}))

    message = "mcph proxy: cannot reach http://localhost:8080: ConnectError: Connection refused"
    assert response.status_code == 503
    assert answer_of(response) == {"jsonrpc": "2.0", "id": None, "error": {"code": -32000, "message": message}}
    assert logs == [message]


def test_an_error_without_a_message_is_described_by_its_type():
    _, _, client = explaining(raising(httpx2.ReadTimeout("")))

    response = asyncio.run(post(client))

    assert answer_of(response)["error"]["message"].endswith(": ReadTimeout")


def test_the_same_failure_over_and_over_is_said_once_and_a_new_one_is_said_again():
    logs: list[str] = []
    errors = [httpx2.ConnectError("a"), httpx2.ConnectError("a"), httpx2.ConnectError("b")]
    _, _, client = explaining(lambda request: (_ for _ in ()).throw(errors.pop(0)), logs=logs)

    async def go():
        for _ in range(3):
            await post(client)

    asyncio.run(go())

    assert [log.rsplit(": ", 1)[1] for log in logs] == ["a", "b"]


def test_a_password_in_the_url_is_never_shown():
    _, _, client = explaining(raising(httpx2.ConnectError("no")))

    response = asyncio.run(client.post("http://user:hunter2@host:9/mcp", json={}))

    message = answer_of(response)["error"]["message"]
    assert "hunter2" not in message and "http://host:9" in message


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b'{"jsonrpc": "2.0", "id": 7, "method": "tools/list"}', 7),
        (b'{"jsonrpc": "2.0", "id": "abc", "method": "tools/list"}', "abc"),
        (b'{"jsonrpc": "2.0", "method": "notifications/initialized"}', None),
        (b'[{"jsonrpc": "2.0", "id": 1, "method": "ping"}]', None),
        (b"not json", None),
        (b"", None),
    ],
)
def test_the_answer_to_a_request_carries_its_id_so_that_a_client_of_the_listener_can_match_it(content, expected):
    _, _, client = explaining(raising(httpx2.ConnectError("no")))

    response = asyncio.run(client.post("http://x/mcp", content=content))

    assert answer_of(response)["id"] == expected


def test_a_request_that_was_sent_as_a_stream_has_no_id_to_read():
    async def body():
        yield b'{"jsonrpc": "2.0", "id": 7, "method": "ping"}'

    _, _, client = explaining(raising(httpx2.ConnectError("no")))

    response = asyncio.run(client.post("http://x/mcp", content=body()))

    assert response.status_code == 503 and answer_of(response)["id"] is None


def test_a_refusal_keeps_its_status_and_gets_the_explanation():
    seen = []

    def explain(response):
        seen.append(response.headers["www-authenticate"])
        return "the server rejected the stored token (HTTP 401); run `mcph server auth login docs` again"

    logs: list[str] = []
    refusal = httpx2.Response(401, headers={"WWW-Authenticate": 'Bearer error="invalid_token"'}, json={"error": "x"})
    inner, _, client = explaining(lambda request: refusal, explain, logs)

    response = asyncio.run(post(client))

    message = "mcph proxy: the server rejected the stored token (HTTP 401); run `mcph server auth login docs` again"
    assert response.status_code == 401
    assert answer_of(response)["error"] == {"code": -32000, "message": message}
    assert seen == ['Bearer error="invalid_token"'] and logs == [message]


def test_what_the_server_says_about_a_refusal_is_added():
    challenge = 'Bearer error="invalid_token", error_description="The token expired"'
    refusal = httpx2.Response(401, headers={"WWW-Authenticate": challenge})
    _, _, client = explaining(lambda request: refusal, lambda response: "refused")

    response = asyncio.run(post(client))

    assert answer_of(response)["error"]["message"] == "mcph proxy: refused; the server says: The token expired"


def test_a_403_is_a_refusal_too():
    _, _, client = explaining(lambda request: httpx2.Response(403), lambda response: "forbidden")

    response = asyncio.run(post(client))

    assert response.status_code == 403
    assert answer_of(response)["error"]["message"] == "mcph proxy: forbidden"


def test_closing_the_transport_closes_the_one_it_wraps():
    inner, transport, _ = explaining(lambda request: httpx2.Response(200))

    asyncio.run(transport.aclose())

    assert inner.closed


@pytest.mark.parametrize(
    ("url", "origin"),
    [
        ("http://host/mcp", "http://host"),
        ("https://host:8443/a/b?token=x", "https://host:8443"),
        ("http://user:pw@host:1/mcp", "http://host:1"),
    ],
)
def test_the_origin_of_a_url_leaves_out_the_path_the_query_and_the_password(url, origin):
    assert _origin(httpx2.URL(url)) == origin


# --- preparing the connection ----------------------------------------------------------------------------


@pytest.fixture
def mock_transport(monkeypatch):
    """Let the connection that is prepared talk to a mock instead of the network."""
    server = Server(lambda request, seen: httpx2.Response(200, json={"ok": True}))
    monkeypatch.setattr(upstream_module.httpx2, "AsyncHTTPTransport", lambda: httpx2.MockTransport(server))
    return server


def prepare(server, store, **options):
    return open_http_upstream(
        server, store, timeout=7, log=options.pop("log", lambda message: None), base_dir=options.pop("base_dir", None)
    )


def test_a_server_without_auth_is_reached_without_a_token(tmp_path, mock_transport):
    upstream = prepare(server_with(None), TokenStore(tmp_path))

    asyncio.run(post(upstream.client))

    assert mock_transport.tokens == [None]
    assert upstream.secrets == ()
    assert upstream.client.timeout == httpx2.Timeout(7, read=300)


@pytest.mark.parametrize(
    ("auth", "authenticated"),
    [
        (None, False),
        (BearerAuthConfig(type="bearer", token="${DOCS_TOKEN}"), True),
        (OAuthAuthConfig(type="oauth"), True),
        (ClientCredentialsAuthConfig(type="client_credentials", client_id="${DOCS_ID}", client_secret="${DOCS_SECRET}"), True),
    ],
    ids=["none", "bearer", "oauth", "client_credentials"],
)
def test_the_connection_says_whether_the_entry_has_an_auth_of_its_own(
    tmp_path, mock_transport, monkeypatch, auth, authenticated
):
    monkeypatch.setenv("DOCS_TOKEN", "abc.def-123")
    monkeypatch.setenv("DOCS_ID", "id-123")
    monkeypatch.setenv("DOCS_SECRET", "secret-456")

    upstream = prepare(server_with(auth), TokenStore(tmp_path))

    assert upstream.authenticated is authenticated


def test_a_bearer_token_comes_from_the_variable_and_is_a_secret_of_the_trace(tmp_path, mock_transport, monkeypatch):
    monkeypatch.setenv("DOCS_TOKEN", "abc.def-123")
    server = server_with(BearerAuthConfig(type="bearer", token="${DOCS_TOKEN}"))

    upstream = prepare(server, TokenStore(tmp_path))
    asyncio.run(post(upstream.client))

    assert mock_transport.tokens == ["Bearer abc.def-123"]
    assert upstream.secrets == ("abc.def-123",)


def test_a_bearer_token_may_come_from_the_env_file_of_the_server_in_the_directory_of_the_config(
    tmp_path, mock_transport, monkeypatch
):
    project = tmp_path / "project"
    project.mkdir()
    (project / ".env").write_text("DOCS_TOKEN=from-file\n")
    monkeypatch.delenv("DOCS_TOKEN", raising=False)
    monkeypatch.chdir(tmp_path)  # not where the config is
    server = HttpServerConfig(
        name="docs", transport="http", url=URL, auth=BearerAuthConfig(type="bearer", token="${DOCS_TOKEN}"), env_file=[".env"]
    )

    upstream = prepare(server, TokenStore(tmp_path / "state"), base_dir=project)
    asyncio.run(post(upstream.client))

    assert mock_transport.tokens == ["Bearer from-file"]
    assert upstream.secrets == ("from-file",)  # a secret of the trace, wherever it came from


def test_a_bearer_token_that_cannot_be_had_is_an_error_before_anything_starts(tmp_path, monkeypatch):
    monkeypatch.delenv("DOCS_TOKEN", raising=False)
    server = server_with(BearerAuthConfig(type="bearer", token="${DOCS_TOKEN}"))

    with pytest.raises(ServerError, match="environment variable DOCS_TOKEN is not set"):
        prepare(server, TokenStore(tmp_path))


def test_a_client_credentials_server_has_its_secret_and_token_as_trace_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCS_ID", "id-123")
    monkeypatch.setenv("DOCS_SECRET", "the-secret-value")
    store = TokenStore(tmp_path)
    server = HttpServerConfig(
        name="docs",
        transport="http",
        url=URL,
        auth=ClientCredentialsAuthConfig(
            type="client_credentials",
            client_id="${DOCS_ID}",
            client_secret="${DOCS_SECRET}",
        ),
    )
    asyncio.run(store.save_tokens(server, OAuthToken(access_token="stored-cc-token", token_type="Bearer", expires_in=900)))

    upstream = prepare(server, store)

    assert upstream.secrets == ("stored-cc-token", "the-secret-value")


def test_an_oauth_server_is_reached_with_the_stored_token_and_its_tokens_are_secrets(tmp_path, mock_transport):
    store = TokenStore(tmp_path)
    store_token(store, access_token="the-access-token", refresh_token="the-refresh-token")
    adapter = TokenStorageAdapter(store.open(oauth_server()), URL)
    asyncio.run(
        adapter.set_client_info(
            OAuthClientInformationFull(
                client_id="c",
                client_secret="the-client-secret",
                redirect_uris=["http://localhost:1/callback"],
                token_endpoint_auth_method="client_secret_post",
            )
        )
    )

    upstream = prepare(oauth_server(), store)
    asyncio.run(post(upstream.client))

    assert mock_transport.tokens == ["Bearer the-access-token"]
    assert upstream.secrets == ("the-access-token", "the-refresh-token", "the-client-secret")


def test_an_oauth_server_without_a_login_has_no_secrets_yet(tmp_path, mock_transport):
    upstream = prepare(oauth_server(), TokenStore(tmp_path))

    asyncio.run(post(upstream.client))

    assert upstream.secrets == () and mock_transport.tokens == [None]


def test_a_login_without_a_refresh_token_or_client_secret_has_only_the_access_token(tmp_path, mock_transport):
    store = TokenStore(tmp_path)
    store_token(store, access_token="just-this")

    assert prepare(oauth_server(), store).secrets == ("just-this",)


def test_a_store_that_cannot_be_read_has_no_secrets_and_is_no_error(tmp_path, mock_transport):
    store = TokenStore(tmp_path)
    store_token(store)
    [file] = [p for p in store.directory(oauth_server()).rglob("*_tokens-*.json") if p.is_file()]
    file.write_text("garbage")

    assert prepare(oauth_server(), store).secrets == ()


# --- what a client is told when the server refuses it -------------------------------------------------------


def refused_message(server, store, mock) -> str:
    mock.rule = lambda request, seen: httpx2.Response(401, json={})
    upstream = prepare(server, store)
    response = asyncio.run(post(upstream.client))
    assert response.status_code == 401
    return answer_of(response)["error"]["message"]


def test_a_refused_bearer_token_is_explained_by_its_variable(tmp_path, mock_transport, monkeypatch):
    monkeypatch.setenv("DOCS_TOKEN", "nope-nope")
    server = server_with(BearerAuthConfig(type="bearer", token="${DOCS_TOKEN}"))

    message = refused_message(server, TokenStore(tmp_path), mock_transport)

    assert message == "mcph proxy: the server rejected the token in $DOCS_TOKEN (HTTP 401)"


def test_a_server_that_wants_auth_when_none_is_configured_says_to_add_it(tmp_path, mock_transport):
    message = refused_message(server_with(None), TokenStore(tmp_path), mock_transport)

    assert message == (
        "mcph proxy: authentication required: the server answered 401 (add `auth` to this server in mcph.yaml)"
    )


def test_an_oauth_login_that_is_missing_is_explained_as_that(tmp_path, mock_transport):
    message = refused_message(oauth_server(), TokenStore(tmp_path), mock_transport)

    assert message == f"mcph proxy: not logged in ({LOGIN})"


def test_a_token_the_server_refuses_for_no_reason_of_ours_says_to_log_in_again(tmp_path, mock_transport):
    store = TokenStore(tmp_path)
    store_token(store, access_token="refused")  # fine as far as mcph can tell, and not refreshable

    message = refused_message(oauth_server(), store, mock_transport)

    assert message == (
        "mcph proxy: the server rejected the stored token (HTTP 401); run `mcph server auth login docs` again"
    )
