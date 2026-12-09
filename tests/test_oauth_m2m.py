import asyncio
import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest

from mcph import mcp_client
from mcph.config import (
    ClientCredentialsAuthConfig,
    Config,
    HttpServerConfig,
    OAuthAuthConfig,
    load_config,
)
from mcph.environment import EnvError
from mcph.mcp_client import ServerError, read_stored_token
from mcph.oauth_m2m import get_client_credentials, obtain_token_with_client_credentials
from mcph.token_store import StoredToken, TokenStore

RESOURCE = "https://rs.test/mcp"
AUTH_SERVER = "https://as.test"
TOKEN_ENDPOINT = f"{AUTH_SERVER}/oauth/token"


def oauth_server(
    name: str = "billing",
    url: str = RESOURCE,
    client_id: str | None = "${BILLING_CLIENT_ID}",
    client_secret: str | None = "${BILLING_CLIENT_SECRET}",
    scopes: list[str] | None = None,
    token_endpoint: str | None = None,
    ignore_issuer_trailing_slash: bool = False,
    env_file: list[str] | None = None,
) -> HttpServerConfig:
    return HttpServerConfig(
        name=name,
        transport="http",
        url=url,
        env_file=env_file or [],
        auth=OAuthAuthConfig(
            type="oauth",
            client_id=client_id,
            client_secret=client_secret,
            scopes=scopes or [],
            token_endpoint=token_endpoint,
            ignore_issuer_trailing_slash=ignore_issuer_trailing_slash,
        ),
    )


def client_credentials_server(
    name: str = "billing",
    url: str = RESOURCE,
    client_id: str = "${BILLING_CLIENT_ID}",
    client_secret: str = "${BILLING_CLIENT_SECRET}",
    scopes: list[str] | None = None,
    token_endpoint: str | None = None,
    ignore_issuer_trailing_slash: bool = False,
    env_file: list[str] | None = None,
) -> HttpServerConfig:
    return HttpServerConfig(
        name=name,
        transport="http",
        url=url,
        env_file=env_file or [],
        auth=ClientCredentialsAuthConfig(
            type="client_credentials",
            client_id=client_id,
            client_secret=client_secret,
            scopes=scopes or [],
            token_endpoint=token_endpoint,
            ignore_issuer_trailing_slash=ignore_issuer_trailing_slash,
        ),
    )


def fake_auth_server(
    *,
    status_code: int = 200,
    response_body: dict | None = None,
    auth_methods: list[str] | None = None,
    metadata_issuer: str = AUTH_SERVER,
    announced_server: str = AUTH_SERVER,
    missing_token_endpoint: bool = False,
    missing_issuer: bool = False,
    no_metadata: bool = False,
    delay: float = 0.0,
):
    recorded_requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        recorded_requests.append(request)
        url = str(request.url)

        if url == RESOURCE:
            return httpx2.Response(
                401,
                headers={
                    "WWW-Authenticate": 'Bearer resource_metadata="https://rs.test/.well-known/oauth-protected-resource/mcp"'
                },
            )
        if url == "https://rs.test/.well-known/oauth-protected-resource/mcp":
            return httpx2.Response(
                200,
                json={
                    "resource": RESOURCE,
                    "authorization_servers": [announced_server],
                    "scopes_supported": ["billing.read", "billing.write"],
                },
            )
        if url.startswith(f"{AUTH_SERVER}/.well-known/oauth-authorization-server"):
            if no_metadata:
                return httpx2.Response(404)
            meta: dict = {}
            if not missing_issuer:
                meta["issuer"] = metadata_issuer
            if not missing_token_endpoint:
                meta["token_endpoint"] = TOKEN_ENDPOINT
            if auth_methods is not None:
                meta["token_endpoint_auth_methods_supported"] = auth_methods
            return httpx2.Response(200, json=meta)
        if url == TOKEN_ENDPOINT:
            if delay > 0:
                time.sleep(delay)
            if response_body is not None:
                return httpx2.Response(status_code, json=response_body)
            if status_code == 200:
                return httpx2.Response(
                    200,
                    json={
                        "access_token": "m2m-access-token-123",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                        "scope": "billing.read",
                    },
                )
            return httpx2.Response(status_code, json={"error": "invalid_client", "error_description": "Bad secret"})
        return httpx2.Response(404)

    return handler, recorded_requests


# --- Credentials Resolution -------------------------------------------------------------------


def test_get_client_credentials_from_environment(monkeypatch):
    monkeypatch.setenv("BILLING_CLIENT_ID", "my-client-id")
    monkeypatch.setenv("BILLING_CLIENT_SECRET", "my-client-secret")
    server = oauth_server()

    creds = get_client_credentials(server)
    assert creds == ("my-client-id", "my-client-secret")


def test_get_client_credentials_from_env_file(tmp_path):
    env_file = tmp_path / "creds.env"
    env_file.write_text("BILLING_CLIENT_ID=file-id\nBILLING_CLIENT_SECRET=file-secret\n")

    server = oauth_server(env_file=["creds.env"])
    creds = get_client_credentials(server, base_dir=tmp_path)
    assert creds == ("file-id", "file-secret")


def test_dual_mode_oauth_returns_none_when_variables_not_set(monkeypatch):
    monkeypatch.delenv("BILLING_CLIENT_ID", raising=False)
    monkeypatch.delenv("BILLING_CLIENT_SECRET", raising=False)
    server = oauth_server()

    assert get_client_credentials(server) is None


def test_dual_mode_oauth_returns_none_when_client_secret_is_omitted():
    server = HttpServerConfig(
        name="billing",
        transport="http",
        url=RESOURCE,
        auth=OAuthAuthConfig(type="oauth"),
    )
    assert get_client_credentials(server) is None


def test_explicit_client_credentials_raises_when_variable_missing(monkeypatch):
    monkeypatch.delenv("BILLING_CLIENT_ID", raising=False)
    monkeypatch.delenv("BILLING_CLIENT_SECRET", raising=False)
    server = client_credentials_server()

    with pytest.raises(EnvError, match="environment variable BILLING_CLIENT_ID is not set"):
        get_client_credentials(server)


def test_get_client_credentials_returns_none_for_non_oauth_server():
    server = HttpServerConfig(
        name="plain",
        transport="http",
        url=RESOURCE,
    )
    assert get_client_credentials(server) is None


# --- Token Acquisition & M2M Flow -------------------------------------------------------------


def test_obtain_token_successful_m2m_exchange(tmp_path):
    handler, requests = fake_auth_server()
    transport = httpx2.MockTransport(handler)
    store = TokenStore(tmp_path)
    server = oauth_server(scopes=["billing.read", "billing.write"])

    token = asyncio.run(
        obtain_token_with_client_credentials(
            server,
            "my-client-id",
            "my-client-secret",
            timeout=10.0,
            store=store,
            transport=transport,
        )
    )

    assert token.access_token == "m2m-access-token-123"
    assert token.scope == "billing.read"
    assert token.seconds_left() > 3000

    token_req = next(r for r in requests if str(r.url) == TOKEN_ENDPOINT)
    assert token_req.method == "POST"
    data = parse_qs(token_req.content.decode())
    assert data["grant_type"] == ["client_credentials"]
    assert data["client_id"] == ["my-client-id"]
    assert data["client_secret"] == ["my-client-secret"]
    assert data["scope"] == ["billing.read billing.write"]
    assert data["resource"] == [RESOURCE]

    stored = asyncio.run(store.load(server))
    assert stored is not None
    assert stored.access_token == "m2m-access-token-123"


def test_obtain_token_with_explicit_token_endpoint(tmp_path):
    handler, requests = fake_auth_server()
    transport = httpx2.MockTransport(handler)
    store = TokenStore(tmp_path)
    server = oauth_server(token_endpoint=TOKEN_ENDPOINT)

    token = asyncio.run(
        obtain_token_with_client_credentials(
            server,
            "my-client-id",
            "my-client-secret",
            timeout=10.0,
            store=store,
            transport=transport,
        )
    )

    assert token.access_token == "m2m-access-token-123"


def test_obtain_token_with_client_secret_basic(tmp_path):
    handler, requests = fake_auth_server(auth_methods=["client_secret_basic"])
    transport = httpx2.MockTransport(handler)
    store = TokenStore(tmp_path)
    server = oauth_server()

    token = asyncio.run(
        obtain_token_with_client_credentials(
            server,
            "my-client-id",
            "my-client-secret",
            timeout=10.0,
            store=store,
            transport=transport,
        )
    )

    assert token.access_token == "m2m-access-token-123"
    token_req = next(r for r in requests if str(r.url) == TOKEN_ENDPOINT)
    assert token_req.headers["Authorization"].startswith("Basic ")
    data = parse_qs(token_req.content.decode())
    assert "client_secret" not in data


# --- Error Handling & Redaction ---------------------------------------------------------------


def test_obtain_token_fails_when_metadata_not_found(tmp_path):
    handler, _ = fake_auth_server(no_metadata=True)
    transport = httpx2.MockTransport(handler)
    store = TokenStore(tmp_path)
    server = oauth_server()

    with pytest.raises(ServerError, match="cannot find the metadata of the authorization server"):
        asyncio.run(
            obtain_token_with_client_credentials(
                server,
                "my-client-id",
                "my-client-secret",
                timeout=10.0,
                store=store,
                transport=transport,
            )
        )


def test_obtain_token_fails_when_token_endpoint_missing_in_metadata(tmp_path):
    handler, _ = fake_auth_server(missing_token_endpoint=True)
    transport = httpx2.MockTransport(handler)
    store = TokenStore(tmp_path)
    server = oauth_server()

    with pytest.raises(ServerError, match="the authorization server's metadata has no token_endpoint"):
        asyncio.run(
            obtain_token_with_client_credentials(
                server,
                "my-client-id",
                "my-client-secret",
                timeout=10.0,
                store=store,
                transport=transport,
            )
        )


def test_obtain_token_fails_when_issuer_missing_in_metadata(tmp_path):
    handler, _ = fake_auth_server(missing_issuer=True)
    transport = httpx2.MockTransport(handler)
    store = TokenStore(tmp_path)
    server = oauth_server()

    with pytest.raises(ServerError, match="the authorization server's metadata has no issuer"):
        asyncio.run(
            obtain_token_with_client_credentials(
                server,
                "my-client-id",
                "my-client-secret",
                timeout=10.0,
                store=store,
                transport=transport,
            )
        )


def test_obtain_token_fails_on_issuer_mismatch(tmp_path):
    handler, _ = fake_auth_server(metadata_issuer="https://evil.test")
    transport = httpx2.MockTransport(handler)
    store = TokenStore(tmp_path)
    server = oauth_server()

    with pytest.raises(ServerError, match="the authorization server's metadata names https://evil.test"):
        asyncio.run(
            obtain_token_with_client_credentials(
                server,
                "my-client-id",
                "my-client-secret",
                timeout=10.0,
                store=store,
                transport=transport,
            )
        )


def test_obtain_token_accepts_trailing_slash_with_option(tmp_path):
    handler, _ = fake_auth_server(announced_server="https://as.test/", metadata_issuer="https://as.test")
    transport = httpx2.MockTransport(handler)
    store = TokenStore(tmp_path)
    server = oauth_server(ignore_issuer_trailing_slash=True)

    token = asyncio.run(
        obtain_token_with_client_credentials(
            server,
            "my-client-id",
            "my-client-secret",
            timeout=10.0,
            store=store,
            transport=transport,
        )
    )
    assert token.access_token == "m2m-access-token-123"


def test_obtain_token_scrubs_secrets_on_invalid_client(tmp_path):
    secret = "super-secret-12345"
    handler, _ = fake_auth_server(
        status_code=401,
        response_body={"error": "invalid_client", "error_description": f"Client secret {secret} invalid"},
    )
    transport = httpx2.MockTransport(handler)
    store = TokenStore(tmp_path)
    server = oauth_server()

    with pytest.raises(ServerError) as exc_info:
        asyncio.run(
            obtain_token_with_client_credentials(
                server,
                "my-client-id",
                secret,
                timeout=10.0,
                store=store,
                transport=transport,
            )
        )

    msg = exc_info.value.message
    assert secret not in msg
    assert "***" in msg
    assert "the authorization server at https://as.test/oauth/token rejected the client credentials" in msg


def test_obtain_token_scrubs_secrets_on_network_error(tmp_path):
    secret = "secret-network-token"

    class FailingTransport(httpx2.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
            if str(request.url) == TOKEN_ENDPOINT:
                raise httpx2.ConnectError(f"connection failed to {TOKEN_ENDPOINT} with {secret}")
            # Delegate to standard fake handler
            h, _ = fake_auth_server()
            return h(request)

    store = TokenStore(tmp_path)
    server = oauth_server()

    with pytest.raises(ServerError) as exc_info:
        asyncio.run(
            obtain_token_with_client_credentials(
                server,
                "my-client-id",
                secret,
                timeout=10.0,
                store=store,
                transport=FailingTransport(),
            )
        )

    msg = exc_info.value.message
    assert secret not in msg
    assert "***" in msg


def test_obtain_token_fails_on_non_json_response(tmp_path):
    def bad_response_handler(request: httpx2.Request) -> httpx2.Response:
        if str(request.url) == TOKEN_ENDPOINT:
            return httpx2.Response(200, content=b"not json")
        h, _ = fake_auth_server()
        return h(request)

    store = TokenStore(tmp_path)
    server = oauth_server()

    with pytest.raises(ServerError, match=r"the token endpoint https://as.test/oauth/token answered 200, but not with a token"):
        asyncio.run(
            obtain_token_with_client_credentials(
                server,
                "my-client-id",
                "my-secret",
                timeout=10.0,
                store=store,
                transport=httpx2.MockTransport(bad_response_handler),
            )
        )


def test_obtain_token_fails_on_timeout(tmp_path):
    class SlowTransport(httpx2.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
            if str(request.url) == TOKEN_ENDPOINT:
                await asyncio.sleep(0.1)
                return httpx2.Response(200, json={"access_token": "tok", "token_type": "Bearer"})
            h, _ = fake_auth_server()
            return h(request)

    store = TokenStore(tmp_path)
    server = oauth_server()

    with pytest.raises(ServerError, match="timed out after 0.01 s waiting for the token endpoint"):
        asyncio.run(
            obtain_token_with_client_credentials(
                server,
                "my-client-id",
                "my-secret",
                timeout=0.01,
                store=store,
                transport=SlowTransport(),
            )
        )


# --- read_stored_token Integration ------------------------------------------------------------


def test_read_stored_token_acquires_headless_token_when_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("BILLING_CLIENT_ID", "m2m-id")
    monkeypatch.setenv("BILLING_CLIENT_SECRET", "m2m-secret")

    handler, _ = fake_auth_server()
    store = TokenStore(tmp_path)
    server = oauth_server()

    # Pre-populate token store with nothing
    assert asyncio.run(store.load(server)) is None

    # Obtain token directly
    token_str = asyncio.run(
        obtain_token_with_client_credentials(
            server, "m2m-id", "m2m-secret", timeout=10.0, store=store, transport=httpx2.MockTransport(handler)
        )
    )

    # Now read_stored_token should return the valid cached token without contacting server
    cached = asyncio.run(read_stored_token(server, store, timeout=10.0))
    assert cached == "m2m-access-token-123"


def test_read_stored_token_fetches_via_obtain_when_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("BILLING_CLIENT_ID", "m2m-id")
    monkeypatch.setenv("BILLING_CLIENT_SECRET", "m2m-secret")

    store = TokenStore(tmp_path)
    server = oauth_server()

    async def fake_obtain(*_args, **_kwargs):
        return StoredToken("acquired-on-read", expires_at=time.time() + 900)

    monkeypatch.setattr(mcp_client, "obtain_token_with_client_credentials", fake_obtain)

    token = asyncio.run(read_stored_token(server, store, timeout=10.0))
    assert token == "acquired-on-read"


def test_get_client_credentials_empty_id_or_secret_returns_none(monkeypatch):
    monkeypatch.setenv("BILLING_CLIENT_ID", "   ")
    monkeypatch.setenv("BILLING_CLIENT_SECRET", "secret")
    assert get_client_credentials(oauth_server()) is None

    monkeypatch.setenv("BILLING_CLIENT_ID", "id")
    monkeypatch.setenv("BILLING_CLIENT_SECRET", "   ")
    assert get_client_credentials(oauth_server()) is None


def test_obtain_token_storage_error_raises_server_error(tmp_path, monkeypatch):
    handler, _ = fake_auth_server()
    store = TokenStore(tmp_path)
    server = oauth_server()

    async def bad_save(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(store, "save_tokens", bad_save)

    with pytest.raises(ServerError, match="the acquired token could not be stored: disk full"):
        asyncio.run(
            obtain_token_with_client_credentials(
                server, "id", "secret", timeout=10.0, store=store, transport=httpx2.MockTransport(handler)
            )
        )


def test_rejection_message_variations(tmp_path):
    # 500 without error body
    handler, _ = fake_auth_server(status_code=500, response_body={})
    store = TokenStore(tmp_path)
    server = oauth_server()

    with pytest.raises(ServerError, match=r"the token endpoint https://as.test/oauth/token answered 500"):
        asyncio.run(
            obtain_token_with_client_credentials(
                server, "id", "secret", timeout=10.0, store=store, transport=httpx2.MockTransport(handler)
            )
        )

    # 400 with string non-dict json
    def non_dict_handler(request):
        if str(request.url) == TOKEN_ENDPOINT:
            return httpx2.Response(400, json=["error_list"])
        h, _ = fake_auth_server()
        return h(request)

    with pytest.raises(ServerError, match=r"the token endpoint https://as.test/oauth/token answered 400"):
        asyncio.run(
            obtain_token_with_client_credentials(
                server, "id", "secret", timeout=10.0, store=store, transport=httpx2.MockTransport(non_dict_handler)
            )
        )

    # 500 with HTML non-JSON body
    def html_handler(request):
        if str(request.url) == TOKEN_ENDPOINT:
            return httpx2.Response(500, content=b"<html>Server Error</html>")
        h, _ = fake_auth_server()
        return h(request)

    with pytest.raises(ServerError, match=r"the token endpoint https://as.test/oauth/token answered 500"):
        asyncio.run(
            obtain_token_with_client_credentials(
                server, "id", "secret", timeout=10.0, store=store, transport=httpx2.MockTransport(html_handler)
            )
        )


def test_stored_secrets_with_m2m_token(tmp_path):
    from mcp.shared.auth import OAuthToken
    from mcph.proxy.upstream import _stored_secrets

    store = TokenStore(tmp_path)
    server = oauth_server()
    # Save token without client info
    token = OAuthToken(access_token="m2m-stored-token", token_type="Bearer", expires_in=900)
    asyncio.run(store.save_tokens(server, token))

    secrets = asyncio.run(_stored_secrets(server, store))
    assert "m2m-stored-token" in secrets


def test_resource_determination():
    from mcph.auth_probe import AuthInfo
    from mcph.oauth_m2m import _resource

    srv = oauth_server()
    assert _resource(srv, None) is None
    assert _resource(srv, AuthInfo(challenge=None, metadata_url=None)) is None

    auth_with_resource = AuthInfo(
        challenge=None,
        metadata_url="https://rs.test/.well-known/oauth-protected-resource",
        resource=RESOURCE,
    )
    assert _resource(srv, auth_with_resource) == RESOURCE

    auth_without_resource = AuthInfo(
        challenge=None,
        metadata_url="https://rs.test/.well-known/oauth-protected-resource",
        resource=None,
    )
    assert _resource(srv, auth_without_resource) == RESOURCE


