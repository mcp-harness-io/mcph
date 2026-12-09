"""Acquire an OAuth access token using the OAuth 2.1 client_credentials grant.

For automated and headless runs (CI, proxy, doctor, eval, client-test), mcph can
authenticate against enterprise authorization servers without opening a browser:

1. Look up the authorization server's metadata (RFC 8414 / RFC 9728) to find its token endpoint
   (or use the explicit ``token_endpoint`` if configured).
2. Authenticate with ``client_id`` and ``client_secret`` (RFC 6749 Section 4.4) using
   ``grant_type=client_credentials`` and the announced ``resource`` (RFC 8707).
3. Securely store the acquired token in mcph's :class:`~mcph.token_store.TokenStore`.
"""

from __future__ import annotations

import asyncio
import time
from base64 import b64encode
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import quote

import httpx2
from mcp.client.auth.utils import issuers_match
from mcp.shared.auth import OAuthToken
from mcp.shared.auth_utils import check_resource_allowed, resource_url_from_server_url
from pydantic import ValidationError

from mcph.auth_probe import AuthInfo, probe_auth
from mcph.config import (
    ClientCredentialsAuthConfig,
    HttpServerConfig,
    OAuthAuthConfig,
)
from mcph.environment import expand, reference_variables, variables
from mcph.oauth_audit import discover_metadata
from mcph.token_store import StoredToken, TokenStore

_MAX_DETAIL = 200


def get_client_credentials(
    server: HttpServerConfig, base_dir: Path | None = None
) -> tuple[str, str] | None:
    """Return ``(client_id, client_secret)`` if configured and present in the environment or files.

    For :class:`ClientCredentialsAuthConfig` missing variables raise an :class:`EnvError`.
    For dual-mode :class:`OAuthAuthConfig`, missing variables return ``None`` to allow falling
    back to the interactive browser flow.
    """
    auth = server.auth
    if not isinstance(auth, OAuthAuthConfig | ClientCredentialsAuthConfig):
        return None
    if auth.client_id is None or auth.client_secret is None:
        return None

    sources = reference_variables(server, base_dir or Path.cwd())
    secret_vars = variables(auth.client_secret)
    id_vars = variables(auth.client_id)

    if isinstance(auth, ClientCredentialsAuthConfig):
        client_id = expand(auth.client_id, sources, where="auth.client_id", files=server.env_file).strip()
        client_secret = expand(auth.client_secret, sources, where="auth.client_secret", files=server.env_file).strip()
        return (client_id, client_secret) if client_id and client_secret else None

    # Dual-mode OAuthAuthConfig: if referenced variables are not set or empty, return None
    if any(var not in sources or not sources[var].strip() for var in secret_vars):
        return None
    if any(var not in sources or not sources[var].strip() for var in id_vars):
        return None

    client_id = expand(auth.client_id, sources, where="auth.client_id", files=server.env_file).strip()
    client_secret = expand(auth.client_secret, sources, where="auth.client_secret", files=server.env_file).strip()
    return (client_id, client_secret) if client_id and client_secret else None


async def obtain_token_with_client_credentials(
    server: HttpServerConfig,
    client_id: str,
    client_secret: str,
    *,
    timeout: float,
    store: TokenStore,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> StoredToken:
    """Obtain a new access token via client_credentials grant, save it, and return it."""
    from mcph.mcp_client import ServerError

    secrets = [client_secret]
    auth = await probe_auth(server.url, timeout=timeout, transport=transport)

    endpoint: str | None = None
    metadata: dict | None = None

    if isinstance(server.auth, OAuthAuthConfig | ClientCredentialsAuthConfig) and server.auth.token_endpoint:
        endpoint = server.auth.token_endpoint
    else:
        announced = auth.authorization_servers[0] if auth and auth.authorization_servers else None
        discovery = await discover_metadata(
            announced, server.url, timeout=timeout, transport=transport
        )
        metadata = discovery.metadata
        if metadata is None:
            tried = "; ".join(discovery.tried) or "nothing"
            raise ServerError(
                f"cannot find the metadata of the authorization server (tried: {tried})",
                auth=auth,
            )
        endpoint = metadata.get("token_endpoint")
        issuer = metadata.get("issuer")
        if not isinstance(endpoint, str) or not endpoint:
            raise ServerError("the authorization server's metadata has no token_endpoint", auth=auth)
        if not isinstance(issuer, str) or not issuer:
            raise ServerError("the authorization server's metadata has no issuer", auth=auth)

        expected = announced or issuer
        ignore_slash = getattr(server.auth, "ignore_issuer_trailing_slash", False)
        if not issuers_match(issuer, expected):
            if not (ignore_slash and issuers_match(issuer.rstrip("/"), expected.rstrip("/"))):
                raise ServerError(
                    f"the authorization server's metadata names {issuer}, not {expected}",
                    auth=auth,
                )

    data: dict[str, str] = {
        "grant_type": "client_credentials",
        "client_id": client_id,
    }
    if server.auth and server.auth.scopes:
        data["scope"] = " ".join(server.auth.scopes)
    resource = _resource(server, auth)
    if resource:
        data["resource"] = resource

    headers = {"Accept": "application/json"}
    auth_methods = metadata.get("token_endpoint_auth_methods_supported") if metadata else None
    if (
        isinstance(auth_methods, list)
        and "client_secret_basic" not in auth_methods
        and "client_secret_post" in auth_methods
    ):
        data["client_secret"] = client_secret
    else:
        credentials = f"{quote(client_id, safe='')}:{quote(client_secret, safe='')}"
        headers["Authorization"] = f"Basic {b64encode(credentials.encode()).decode()}"

    try:
        async with asyncio.timeout(timeout):
            async with httpx2.AsyncClient(timeout=timeout, transport=transport) as http:
                try:
                    response = await http.post(endpoint, data=data, headers=headers)
                except httpx2.HTTPError as exc:
                    reason = _scrub(str(exc) or type(exc).__name__, secrets)
                    raise ServerError(
                        f"cannot reach the token endpoint {endpoint}: {reason}", auth=auth
                    ) from exc
    except TimeoutError:
        raise ServerError(f"timed out after {timeout:g} s waiting for the token endpoint", auth=auth) from None

    if response.status_code != 200:
        raise ServerError(_rejection(response, secrets), auth=auth)

    try:
        tokens = OAuthToken.model_validate_json(response.content)
    except ValidationError:
        raise ServerError("the token endpoint answered 200, but not with a token", auth=auth) from None

    secrets.append(tokens.access_token)
    try:
        await store.save_tokens(server, tokens)
    except Exception as exc:
        raise ServerError(f"the acquired token could not be stored: {exc}", auth=auth) from exc

    expires_at = None if tokens.expires_in is None else time.time() + int(tokens.expires_in)
    return StoredToken.from_tokens(tokens, expires_at)


def _resource(server: HttpServerConfig, auth: AuthInfo | None) -> str | None:
    if auth is None or auth.metadata_url is None:
        return None
    resource = resource_url_from_server_url(server.url)
    if auth.resource and check_resource_allowed(
        requested_resource=resource, configured_resource=auth.resource
    ):
        return auth.resource
    return resource


def _rejection(response: httpx2.Response, secrets: Iterable[str]) -> str:
    error = description = None
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        error = body.get("error") if isinstance(body.get("error"), str) else None
        said = body.get("error_description")
        description = said if isinstance(said, str) else None

    if error == "invalid_client":
        headline = "the authorization server rejected the client credentials"
    else:
        headline = f"the token endpoint answered {response.status_code}"
    detail = ": ".join(part for part in (error, description) if part)
    if not detail:
        return headline
    return f"{headline} ({_scrub(detail, secrets)[:_MAX_DETAIL]})"


def _scrub(text: str, secrets: Iterable[str]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text
