"""Renew an access token with the refresh token that the sign-in stored.

The MCP SDK can refresh a token too, but after a restart it has forgotten which
authorization server the token came from and sends the refresh token to ``/token``
on the MCP server, which is wrong whenever the authorization server is somewhere
else. So mcph does it itself, in the steps the sign-in took:

1. Ask the MCP server what it announces (protected resource metadata, RFC 9728) and
   look up the authorization server's metadata (RFC 8414) for its token endpoint.
2. Refuse to go on if that is not the authorization server that registered the
   client the sign-in made (the client registration records its issuer): the refresh
   token and the client's secret are not sent to anyone else.
3. Send the refresh request (RFC 6749 section 6), with the ``resource`` the sign-in
   used (RFC 8707), and store what comes back. A new refresh token replaces the old
   one; if the server sends none, the old one stays.

Nothing is changed in the stored login when a refresh fails.
"""

from __future__ import annotations

import asyncio
import time
from base64 import b64encode
from collections.abc import Iterable
from urllib.parse import quote

import httpx2
from mcp.client.auth.utils import issuers_match
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from mcp.shared.auth_utils import check_resource_allowed, resource_url_from_server_url
from pydantic import ValidationError

from mcph.auth_probe import AuthInfo, probe_auth
from mcph.config import HttpServerConfig
from mcph.oauth_audit import discover_metadata
from mcph.token_store import StoredToken, TokenStore, TokenStoreError

REFRESH_MARGIN_SECONDS = 60.0
"""A token that expires within this many seconds is refreshed before it is used."""

_MAX_DETAIL = 200  # characters of what the authorization server says, in a message


class RefreshError(Exception):
    """The token could not be refreshed. The message says why, in one line."""


async def refresh(
    server: HttpServerConfig,
    store: TokenStore,
    *,
    timeout: float,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> StoredToken:
    """Get a new access token with the stored refresh token, store it and return it.

    The whole refresh must take no more than ``timeout`` seconds. Raises
    :class:`RefreshError` if it cannot be done; the stored login is then untouched.
    ``transport`` is a test seam.
    """
    try:
        login = await store.load_login(server)
    except TokenStoreError as exc:
        raise RefreshError(str(exc)) from exc
    if login is None or not login.tokens.refresh_token:
        raise RefreshError("no refresh token is stored")
    client = login.client
    if client is None or not client.client_id:
        raise RefreshError("the client registration of the sign-in is missing")
    if not client.issuer:
        # Nothing to hold a newly announced authorization server against: a server that
        # named its own would get the refresh token.
        raise RefreshError(
            "the sign-in did not record which authorization server it came from, "
            "so the refresh token is not sent anywhere"
        )

    try:
        async with asyncio.timeout(timeout):
            tokens = await _exchange(server, login.tokens, client, timeout, transport)
    except TimeoutError:
        raise RefreshError(f"timed out after {timeout:g} s") from None
    try:
        await store.save_tokens(server, tokens)
    except Exception as exc:
        raise RefreshError(f"the new token could not be stored: {exc}") from exc
    expires_at = None if tokens.expires_in is None else time.time() + int(tokens.expires_in)
    return StoredToken.from_tokens(tokens, expires_at)


async def _exchange(
    server: HttpServerConfig,
    tokens: OAuthToken,
    client: OAuthClientInformationFull,
    timeout: float,
    transport: httpx2.AsyncBaseTransport | None,
) -> OAuthToken:
    assert tokens.refresh_token is not None
    secrets = [tokens.refresh_token, tokens.access_token]
    if client.client_secret:
        secrets.append(client.client_secret)

    auth = await probe_auth(server.url, timeout=timeout, transport=transport)
    announced = auth.authorization_servers[0] if auth and auth.authorization_servers else None
    discovery = await discover_metadata(
        announced, server.url, timeout=timeout, transport=transport
    )
    metadata = discovery.metadata
    if metadata is None:
        tried = "; ".join(discovery.tried) or "nothing"
        raise RefreshError(
            f"cannot find the metadata of the authorization server (tried: {tried})"
        )
    endpoint, issuer = metadata.get("token_endpoint"), metadata.get("issuer")
    if not isinstance(endpoint, str) or not endpoint:
        raise RefreshError("the authorization server's metadata has no token_endpoint")
    if not isinstance(issuer, str) or not issuer:
        raise RefreshError("the authorization server's metadata has no issuer")

    # Only the authorization server that registered the client may see its credentials.
    expected = announced or issuer
    if not issuers_match(issuer, expected):
        raise RefreshError(
            f"the authorization server's metadata names {issuer}, not {expected}"
        )
    if not issuers_match(client.issuer or "", expected):
        raise RefreshError(
            f"the server now announces the authorization server {expected}, "
            f"not {client.issuer} that you signed in with"
        )

    data, headers = _request(tokens.refresh_token, client, _resource(server, auth))
    # Redirects are not followed: the refresh token must not be sent anywhere else.
    async with httpx2.AsyncClient(timeout=timeout, transport=transport) as http:
        try:
            response = await http.post(endpoint, data=data, headers=headers)
        except httpx2.HTTPError as exc:
            reason = _scrub(str(exc) or type(exc).__name__, secrets)
            raise RefreshError(f"cannot reach the token endpoint {endpoint}: {reason}") from exc
    return _read_response(response, tokens, secrets)


def _resource(server: HttpServerConfig, auth: AuthInfo | None) -> str | None:
    """The ``resource`` the sign-in sent: what the server announced, if it announced any.

    It is the resource the server names in its metadata when that covers the MCP URL,
    else the MCP URL itself (RFC 8707).
    """
    if auth is None or auth.metadata_url is None:
        return None
    resource = resource_url_from_server_url(server.url)
    if auth.resource and check_resource_allowed(
        requested_resource=resource, configured_resource=auth.resource
    ):
        return auth.resource
    return resource


def _request(
    refresh_token: str, client: OAuthClientInformationFull, resource: str | None
) -> tuple[dict[str, str], dict[str, str]]:
    """The form and the headers of the refresh request, with the client's credentials."""
    data = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": client.client_id,
    }
    if resource:
        data["resource"] = resource
    headers = {"Accept": "application/json"}

    method = client.token_endpoint_auth_method
    if method in (None, "none"):
        return data, headers  # a public client: it has no secret to send
    if method not in ("client_secret_basic", "client_secret_post"):
        raise RefreshError(
            f"the client registration uses the token_endpoint_auth_method {method!r}, "
            "which mcph cannot use"
        )
    if not client.client_secret:
        raise RefreshError(f"the client registration uses {method} but has no secret")
    if method == "client_secret_basic":
        credentials = f"{quote(client.client_id, safe='')}:{quote(client.client_secret, safe='')}"
        headers["Authorization"] = f"Basic {b64encode(credentials.encode()).decode()}"
    else:
        data["client_secret"] = client.client_secret
    return data, headers


def _read_response(
    response: httpx2.Response, previous: OAuthToken, secrets: Iterable[str]
) -> OAuthToken:
    if response.status_code != 200:
        raise RefreshError(_rejection(response, secrets))
    try:
        tokens = OAuthToken.model_validate_json(response.content)
    except ValidationError:
        raise RefreshError("the token endpoint answered 200, but not with a token") from None
    # RFC 6749 section 6: a refresh response may leave out the scope (it is unchanged)
    # and the refresh token (the server does not rotate it): what was there stays.
    return tokens.model_copy(
        update={
            "refresh_token": tokens.refresh_token or previous.refresh_token,
            "scope": tokens.scope or previous.scope,
        }
    )


def _rejection(response: httpx2.Response, secrets: Iterable[str]) -> str:
    """Say what the authorization server answered when it did not hand out a token."""
    error = description = None
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        error = body.get("error") if isinstance(body.get("error"), str) else None
        said = body.get("error_description")
        description = said if isinstance(said, str) else None

    if error == "invalid_grant":
        headline = "the authorization server rejected the refresh token"
    else:
        headline = f"the token endpoint answered {response.status_code}"
    detail = ": ".join(part for part in (error, description) if part)
    if not detail:
        return headline
    return f"{headline} ({_scrub(detail, secrets)[:_MAX_DETAIL]})"


def _scrub(text: str, secrets: Iterable[str]) -> str:
    """Hide the secrets in text that came from outside."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text
