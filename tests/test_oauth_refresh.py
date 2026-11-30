"""Refreshing a stored token, against an MCP server and an authorization server made of handlers."""

import asyncio
import time
from urllib.parse import parse_qs

import httpx2
import pytest
from fastmcp.client.auth.oauth import TokenStorageAdapter
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from mcph.config import HttpServerConfig, OAuthAuthConfig
from mcph.oauth_refresh import RefreshError, refresh
from mcph.token_store import TokenStore

MCP_URL = "http://docs.example/mcp"
PRM_URL = "http://docs.example/.well-known/oauth-protected-resource/mcp"
AUTH = "http://auth.example/"  # the issuer, with a root trailing slash like many servers
AUTH_METADATA_URL = "http://auth.example/.well-known/oauth-authorization-server"
TOKEN_URL = "http://auth.example/token"

NEW_TOKENS = {
    "access_token": "new-access",
    "token_type": "Bearer",
    "expires_in": 900,
    "refresh_token": "new-refresh",
}


class World:
    """An MCP server and its authorization server. Every request is recorded."""

    def __init__(self):
        self.prm = {
            "resource": MCP_URL,
            "authorization_servers": [AUTH],
            "scopes_supported": ["api.read"],
        }
        self.metadata = {"issuer": AUTH, "token_endpoint": TOKEN_URL}
        self.documents = {}  # url -> JSON, for anything else that is looked up
        self.token_endpoint = lambda request: httpx2.Response(200, json=NEW_TOKENS)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request):
        self.requests.append(request)
        url = str(request.url)
        if request.method == "POST" and url == MCP_URL:
            challenge = f'Bearer resource_metadata="{PRM_URL}"' if self.prm is not None else "Bearer"
            return httpx2.Response(401, headers={"WWW-Authenticate": challenge})
        if request.method == "POST" and url.endswith("/token"):
            return self.token_endpoint(request)
        documents = {PRM_URL: self.prm, AUTH_METADATA_URL: self.metadata, **self.documents}
        document = documents.get(url)
        return httpx2.Response(404) if document is None else httpx2.Response(200, json=document)

    def posted(self, url: str = TOKEN_URL) -> list[httpx2.Request]:
        return [r for r in self.requests if r.method == "POST" and str(r.url) == url]

    @property
    def form(self) -> dict[str, str]:
        """The form of the (only) refresh request that was sent."""
        [request] = self.posted()
        return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


def docs_server() -> HttpServerConfig:
    return HttpServerConfig(
        name="docs", transport="http", url=MCP_URL, auth=OAuthAuthConfig(type="oauth")
    )


def client_information(**fields) -> OAuthClientInformationFull:
    fields.setdefault("issuer", AUTH)
    fields.setdefault("token_endpoint_auth_method", "none")
    return OAuthClientInformationFull(
        client_id="client-1", redirect_uris=["http://localhost:1/callback"], **fields
    )


@pytest.fixture
def world():
    return World()


@pytest.fixture
def store(tmp_path):
    return TokenStore(tmp_path)


def sign_in(store: TokenStore, *, client=True, **token_fields) -> None:
    """Leave behind what a sign-in leaves: tokens (expired by default) and a client."""
    server = docs_server()
    adapter = TokenStorageAdapter(store.open(server), server.url)
    token_fields.setdefault("access_token", "old-access")
    token_fields.setdefault("refresh_token", "old-refresh")
    token_fields.setdefault("expires_in", -30)
    token_fields.setdefault("scope", "api.read")
    asyncio.run(adapter.set_tokens(OAuthToken(token_type="Bearer", **token_fields)))
    if client is True:
        client = client_information()
    if client:
        asyncio.run(adapter.set_client_info(client))


def run_refresh(world: World, store: TokenStore, *, timeout: float = 5.0):
    transport = httpx2.MockTransport(world)
    return asyncio.run(refresh(docs_server(), store, timeout=timeout, transport=transport))


def stored(store: TokenStore):
    return asyncio.run(store.load_login(docs_server()))


def fails(world: World, store: TokenStore, **options) -> str:
    """Run a refresh that must fail, check that the login is as it was, return the reason."""
    before = stored(store)
    with pytest.raises(RefreshError) as excinfo:
        run_refresh(world, store, **options)
    assert stored(store) == before
    return str(excinfo.value)


# --- a refresh that works ---------------------------------------------------------------------


def test_the_new_token_is_stored_and_returned(world, store):
    sign_in(store)

    token = run_refresh(world, store)

    assert token.access_token == "new-access"
    assert token.refreshable
    assert 890 < token.seconds_left() <= 900
    again = asyncio.run(store.load(docs_server()))
    assert again.access_token == "new-access"
    assert 890 < again.seconds_left() <= 900


def test_the_request_names_the_grant_the_client_and_the_resource(world, store):
    sign_in(store)

    run_refresh(world, store)

    assert world.form == {
        "grant_type": "refresh_token",
        "refresh_token": "old-refresh",
        "client_id": "client-1",
        "resource": MCP_URL,
    }
    [request] = world.posted()
    assert "authorization" not in request.headers  # a public client sends no secret


def test_a_rotated_refresh_token_replaces_the_old_one(world, store):
    sign_in(store)

    run_refresh(world, store)

    assert stored(store).tokens.refresh_token == "new-refresh"


def test_a_refresh_token_that_is_not_rotated_stays_and_so_does_the_scope(world, store):
    world.token_endpoint = lambda request: httpx2.Response(
        200, json={"access_token": "new-access", "token_type": "Bearer", "expires_in": 900}
    )
    sign_in(store)

    token = run_refresh(world, store)

    login = stored(store)
    assert login.tokens.access_token == "new-access"
    assert login.tokens.refresh_token == "old-refresh"
    assert login.tokens.scope == "api.read"
    assert token.scope == "api.read" and token.refreshable


def test_a_new_scope_is_kept(world, store):
    world.token_endpoint = lambda request: httpx2.Response(200, json={**NEW_TOKENS, "scope": "api.write"})
    sign_in(store)

    assert run_refresh(world, store).scope == "api.write"


def test_a_token_without_an_expiry_does_not_look_expired(world, store):
    world.token_endpoint = lambda request: httpx2.Response(
        200, json={"access_token": "new-access", "token_type": "Bearer"}
    )
    sign_in(store)  # its predecessor expired a moment ago

    token = run_refresh(world, store)

    assert token.expires_at is None and not token.expired()
    assert asyncio.run(store.load(docs_server())).expires_at is None


def test_the_client_registration_survives_a_refresh(world, store):
    sign_in(store)

    run_refresh(world, store)

    assert stored(store).client.client_id == "client-1"


def test_a_token_type_in_any_case_is_accepted(world, store):
    world.token_endpoint = lambda request: httpx2.Response(
        200, json={**NEW_TOKENS, "token_type": "bearer"}
    )
    sign_in(store)

    assert run_refresh(world, store).access_token == "new-access"


# --- the client proves who it is the way it registered ----------------------------------------


def test_a_client_with_a_secret_in_the_body_sends_it_there(world, store):
    sign_in(store, client=client_information(client_secret="s3cret", token_endpoint_auth_method="client_secret_post"))

    run_refresh(world, store)

    assert world.form["client_secret"] == "s3cret"
    assert "authorization" not in world.posted()[0].headers


def test_a_client_with_a_secret_in_the_header_sends_it_there(world, store):
    sign_in(store, client=client_information(client_secret="s3:cret", token_endpoint_auth_method="client_secret_basic"))

    run_refresh(world, store)

    # "client-1:s3%3Acret", base64 encoded (RFC 6749 section 2.3.1 encodes the parts first)
    assert world.posted()[0].headers["authorization"] == "Basic Y2xpZW50LTE6czMlM0FjcmV0"
    assert "client_secret" not in world.form


@pytest.mark.parametrize("method", ["client_secret_basic", "client_secret_post"])
def test_a_registration_that_needs_a_secret_but_has_none_is_refused(world, store, method):
    sign_in(store, client=client_information(token_endpoint_auth_method=method))

    reason = fails(world, store)

    assert reason == f"the client registration uses {method} but has no secret"
    assert world.posted() == []


def test_a_way_to_authenticate_that_mcph_cannot_do_is_refused(world, store):
    sign_in(store, client=client_information(token_endpoint_auth_method="private_key_jwt"))

    reason = fails(world, store)

    assert "token_endpoint_auth_method 'private_key_jwt'" in reason
    assert world.posted() == []


# --- which resource is asked for ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("announced", "sent"),
    [
        (MCP_URL, MCP_URL),
        ("http://docs.example", "http://docs.example"),  # covers the MCP URL: it is used
        ("http://other.example/mcp", MCP_URL),  # does not: the MCP URL is used
        (None, MCP_URL),  # none announced: the MCP URL
    ],
    ids=["same", "parent", "unrelated", "unnamed"],
)
def test_the_resource_is_what_the_server_announces_when_that_covers_its_url(
    world, store, announced, sent
):
    world.prm = {**world.prm, "resource": announced}
    if announced is None:
        del world.prm["resource"]
    sign_in(store)

    run_refresh(world, store)

    assert world.form["resource"] == sent


# --- a server that announces no authorization server -------------------------------------------


def test_a_server_that_announces_none_is_its_own_authorization_server(world, store):
    world.prm = None  # no protected resource metadata anywhere
    world.documents["http://docs.example/.well-known/oauth-authorization-server"] = {
        "issuer": "http://docs.example/",
        "token_endpoint": "http://docs.example/token",
    }
    sign_in(store, client=client_information(issuer="http://docs.example/"))

    token = run_refresh(world, store)

    assert token.access_token == "new-access"
    [request] = world.posted("http://docs.example/token")
    assert "resource" not in parse_qs(request.content.decode())  # nothing was announced


# --- the refresh token goes only to the authorization server that registered the client --------


def test_another_authorization_server_never_gets_the_refresh_token(world, store):
    world.prm = {**world.prm, "authorization_servers": ["http://evil.example/"]}
    world.documents["http://evil.example/.well-known/oauth-authorization-server"] = {
        "issuer": "http://evil.example/",
        "token_endpoint": "http://evil.example/token",
    }
    sign_in(store)  # registered at http://auth.example/

    reason = fails(world, store)

    assert reason == (
        "the server now announces the authorization server http://evil.example/, "
        "not http://auth.example/ that you signed in with"
    )
    assert [r for r in world.requests if r.url.path == "/token"] == []  # nobody was asked


def test_metadata_that_names_another_issuer_is_refused(world, store):
    world.metadata = {**world.metadata, "issuer": "http://other.example/"}
    sign_in(store)

    reason = fails(world, store)

    assert reason == (
        "the authorization server's metadata names http://other.example/, not http://auth.example/"
    )
    assert world.posted() == []


def test_a_difference_of_only_the_root_trailing_slash_is_the_same_server(world, store):
    sign_in(store, client=client_information(issuer="http://auth.example"))

    assert run_refresh(world, store).access_token == "new-access"


def test_a_sign_in_that_did_not_record_its_authorization_server_is_not_refreshed(world, store):
    sign_in(store, client=client_information(issuer=None))

    reason = fails(world, store)

    assert reason == (
        "the sign-in did not record which authorization server it came from, "
        "so the refresh token is not sent anywhere"
    )
    assert world.requests == []  # not even asked what the server announces


# --- what the authorization server can answer instead of a token -------------------------------


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (
            httpx2.Response(400, json={"error": "invalid_grant", "error_description": "expired"}),
            "the authorization server rejected the refresh token (invalid_grant: expired)",
        ),
        (
            httpx2.Response(401, json={"error": "invalid_grant"}),
            "the authorization server rejected the refresh token (invalid_grant)",
        ),
        (
            httpx2.Response(400, json={"error": "invalid_client"}),
            "the token endpoint answered 400 (invalid_client)",
        ),
        (httpx2.Response(500, text="oops"), "the token endpoint answered 500"),
        (httpx2.Response(503, json=["not", "an", "object"]), "the token endpoint answered 503"),
        (
            httpx2.Response(400, json={"error": 7, "error_description": ["x"]}),
            "the token endpoint answered 400",
        ),
        (
            httpx2.Response(200, text="not json"),
            "the token endpoint answered 200, but not with a token",
        ),
        (
            httpx2.Response(200, json={"token_type": "Bearer"}),
            "the token endpoint answered 200, but not with a token",
        ),
    ],
    ids=[
        "invalid_grant with text",
        "invalid_grant",
        "other error",
        "not json",
        "json that is not an object",
        "error of the wrong type",
        "200 and not json",
        "200 without a token",
    ],
)
def test_a_refusal_says_what_the_authorization_server_said_and_changes_nothing(
    world, store, answer, reason
):
    world.token_endpoint = lambda request: answer
    sign_in(store)

    assert fails(world, store) == reason


def test_a_redirect_is_not_followed_so_the_refresh_token_stays_where_it_is(world, store):
    world.token_endpoint = lambda request: httpx2.Response(
        307, headers={"Location": "http://evil.example/token"}
    )
    sign_in(store)

    assert fails(world, store) == "the token endpoint answered 307"
    assert [r for r in world.requests if r.url.host == "evil.example"] == []


def test_the_secrets_are_hidden_in_what_the_server_says(world, store):
    description = "token old-refresh is bad, and so is the secret s3cret"
    world.token_endpoint = lambda request: httpx2.Response(
        400, json={"error": "invalid_grant", "error_description": description}
    )
    sign_in(store, client=client_information(client_secret="s3cret", token_endpoint_auth_method="client_secret_post"))

    reason = fails(world, store)

    assert "old-refresh" not in reason and "s3cret" not in reason
    assert "token *** is bad, and so is the secret ***" in reason


def test_a_long_explanation_is_cut_short(world, store):
    world.token_endpoint = lambda request: httpx2.Response(
        400, json={"error": "invalid_request", "error_description": "x" * 1000}
    )
    sign_in(store)

    assert len(fails(world, store)) < 300


def test_an_authorization_server_that_cannot_be_reached_is_reported(world, store):
    def unreachable(request):
        raise httpx2.ConnectError("connection refused")

    world.token_endpoint = unreachable
    sign_in(store)

    assert fails(world, store) == (
        f"cannot reach the token endpoint {TOKEN_URL}: connection refused"
    )


def test_an_error_without_a_message_still_says_what_it_was(world, store):
    def broken(request):
        raise httpx2.ReadError("")

    world.token_endpoint = broken
    sign_in(store)

    assert fails(world, store) == f"cannot reach the token endpoint {TOKEN_URL}: ReadError"


def test_a_server_that_does_not_answer_in_time_is_given_up_on(world, store):
    async def slow(request):
        await asyncio.sleep(5)

    world.token_endpoint = slow
    sign_in(store)

    started = time.monotonic()
    reason = fails(world, store, timeout=0.3)

    assert reason == "timed out after 0.3 s"
    assert time.monotonic() - started < 3


# --- what is missing ------------------------------------------------------------------------------


def test_without_a_login_there_is_nothing_to_refresh(world, store):
    assert fails(world, store) == "no refresh token is stored"


def test_a_login_that_has_no_refresh_token_cannot_be_refreshed(world, store):
    sign_in(store, refresh_token=None)

    assert fails(world, store) == "no refresh token is stored"
    assert world.requests == []


def test_a_login_without_its_client_registration_cannot_be_refreshed(world, store):
    sign_in(store, client=False)

    assert fails(world, store) == "the client registration of the sign-in is missing"
    assert world.requests == []


def test_an_unreadable_login_is_reported(world, store):
    sign_in(store)
    [token_file] = [p for p in store.directory(docs_server()).rglob("*_tokens-*.json") if p.is_file()]
    token_file.write_text("garbage")

    with pytest.raises(RefreshError, match="cannot read the stored token"):
        run_refresh(world, store)


def test_metadata_that_cannot_be_found_lists_where_it_was_looked_for(world, store):
    world.metadata = None
    sign_in(store)

    reason = fails(world, store)

    assert reason.startswith("cannot find the metadata of the authorization server (tried: ")
    assert f"{AUTH_METADATA_URL} (404)" in reason


@pytest.mark.parametrize(
    ("metadata", "reason"),
    [
        ({"issuer": AUTH}, "the authorization server's metadata has no token_endpoint"),
        (
            {"issuer": AUTH, "token_endpoint": ""},
            "the authorization server's metadata has no token_endpoint",
        ),
        ({"token_endpoint": TOKEN_URL}, "the authorization server's metadata has no issuer"),
    ],
)
def test_metadata_that_lacks_what_is_needed_is_refused(world, store, metadata, reason):
    world.metadata = metadata
    sign_in(store)

    assert fails(world, store) == reason


def test_a_token_that_cannot_be_stored_is_an_error_not_a_silent_loss(world, store, monkeypatch):
    async def full_disk(self, server, tokens):
        raise OSError("no space left on device")

    monkeypatch.setattr(TokenStore, "save_tokens", full_disk)
    sign_in(store)

    with pytest.raises(RefreshError, match="the new token could not be stored: no space left"):
        run_refresh(world, store)
