"""The connection of the relay to an ``http`` server: its authentication, and its errors as answers.

The relay uses the SDK's own Streamable HTTP transport, which takes a ready ``httpx2``
client. This module builds that client for a server of ``mcph.yaml``, in two parts:

* the **authentication** of the entry: nothing, a bearer token (``token: ${NAME}``), or
  the OAuth token that ``mcph server auth login`` stored, kept fresh for as long as the proxy
  lives (:class:`StoredTokenAuth`);
* a **transport** that makes sure every request is answered
  (:class:`ExplainingTransport`). When a server cannot be reached the SDK transport lets
  the error escape and nobody answers the request, so the client waits until its own
  timeout. When a server refuses a request (401, 403) the client only sees "Server
  returned an error response". Both become a JSON-RPC error that says what is wrong and
  what to do, in the sentences ``mcph doctor run`` uses, and the same goes to stderr.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx2
from fastmcp.client.auth import BearerAuth

from mcph.auth_probe import refusal_info
from mcph.config import BearerAuthConfig, ClientCredentialsAuthConfig, HttpServerConfig, OAuthAuthConfig
from mcph.mcp_client import ServerError, _auth_message, _read_token, read_stored_token
from mcph.oauth_m2m import get_client_credentials, obtain_token_with_client_credentials
from mcph.oauth_refresh import RefreshError, refresh
from mcph.proxy.asgi import request_id
from mcph.proxy.log import say
from mcph.token_store import TokenStore, TokenStoreError

JSONRPC_SERVER_ERROR = -32000
READ_TIMEOUT_SECONDS = 300.0
"""How long a server may take to answer a request (the SDK's own default for MCP)."""


class StoredTokenAuth(httpx2.Auth):
    """Sends the token that ``mcph server auth login`` stored, and keeps it fresh while the proxy runs.

    The store is read for every request, so a login in another terminal, or a refresh by
    another mcph, is used at once, and the token is renewed with the same code that
    ``mcph doctor run`` uses (one request at a time, so a rotated refresh token is never
    used twice). A request that the server answers with 401 gets one more try with a
    renewed token: the token may have been revoked, or the clocks may differ.

    When there is no usable token, ``problem`` says why in one line, and the request is
    sent without one, so that the server's refusal is explained rather than hidden.
    """

    def __init__(
        self,
        server: HttpServerConfig,
        store: TokenStore,
        *,
        timeout: float,
        log: Callable[[str], None] = say,
        base_dir: Path | None = None,
    ) -> None:
        self._server = server
        self._store = store
        self._timeout = timeout
        self._log = log
        self._base_dir = base_dir
        self._lock = asyncio.Lock()
        self._reported: str | None = None
        self.problem: str | None = None

    async def async_auth_flow(
        self, request: httpx2.Request
    ) -> AsyncGenerator[httpx2.Request, httpx2.Response]:
        async with self._lock:
            token = await self._current()
        if token is not None:
            request.headers["Authorization"] = f"Bearer {token}"
        response = yield request
        if response.status_code == 401 and token is not None:
            async with self._lock:
                renewed = await self._renewed_after_a_refusal(token)
            if renewed is not None:
                request.headers["Authorization"] = f"Bearer {renewed}"
                yield request

    async def _current(self) -> str | None:
        try:
            token = await read_stored_token(
                self._server, self._store, self._timeout, base_dir=self._base_dir
            )
        except ServerError as exc:
            self._fail(exc.message)
            return None
        self.problem = None
        return token

    async def _renewed_after_a_refusal(self, rejected: str) -> str | None:
        """A token to try instead of ``rejected``, which the server did not accept."""
        creds = get_client_credentials(self._server, self._base_dir)
        if creds is not None:
            try:
                return (
                    await obtain_token_with_client_credentials(
                        self._server, creds[0], creds[1], timeout=self._timeout, store=self._store
                    )
                ).access_token
            except ServerError as exc:
                self._fail(
                    f"the server rejected the token and acquiring a new one failed: {exc.message}"
                )
                return None

        try:
            stored = await self._store.load(self._server)
        except TokenStoreError:
            return None
        if stored is None:
            return None
        if stored.access_token != rejected:  # renewed in the meantime, here or by another mcph
            return stored.access_token
        if not stored.refreshable:
            return None
        try:
            return (await refresh(self._server, self._store, timeout=self._timeout)).access_token
        except RefreshError as exc:
            self._fail(
                f"the server rejected the stored token and refreshing it failed: {exc} "
                f"(run `mcph server auth login {self._server.name}`)"
            )
            return None

    def _fail(self, message: str) -> None:
        self.problem = message
        if message != self._reported:  # a client that keeps asking must not flood stderr
            self._reported = message
            self._log(f"mcph proxy: {message}")


class ExplainingTransport(httpx2.AsyncBaseTransport):
    """Makes every request to the server get an answer that the SDK transport delivers.

    A request that cannot be sent becomes a ``503`` and a refusal (``401`` or ``403``)
    keeps its status, both with a JSON-RPC error as the body: the SDK transport hands
    such an error to the client as the answer to that very request, and goes on working
    (a server that is down for a moment is reached again by the next request).
    """

    def __init__(
        self,
        inner: httpx2.AsyncBaseTransport,
        explain_refusal: Callable[[httpx2.Response], str],
        log: Callable[[str], None] = say,
    ) -> None:
        self._inner = inner
        self._explain_refusal = explain_refusal
        self._log = log
        self._last: str | None = None

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        try:
            response = await self._inner.handle_async_request(request)
        except httpx2.TransportError as exc:
            reason = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
            return self._answer(request, 503, f"cannot reach {_origin(request.url)}: {reason}")
        if response.status_code not in (401, 403):
            return response
        await response.aread()
        await response.aclose()
        text = self._explain_refusal(response)
        said = refusal_info(response).error_description
        if said:
            text += f"; the server says: {said}"
        return self._answer(request, response.status_code, text)

    async def aclose(self) -> None:
        await self._inner.aclose()

    def _answer(self, request: httpx2.Request, status: int, text: str) -> httpx2.Response:
        message = f"mcph proxy: {text}"
        if message != self._last:  # the same failure again and again is said once
            self._last = message
            self._log(message)
        body = {
            "jsonrpc": "2.0",
            "id": _request_id(request),  # the SDK transport puts it in itself; a client of the listener does not
            "error": {"code": JSONRPC_SERVER_ERROR, "message": message},
        }
        return httpx2.Response(status, json=body, request=request)


def _request_id(request: httpx2.Request) -> int | str | None:
    """The JSON-RPC id of the message that a request carries, if it carries one."""
    try:
        return request_id(request.content)
    except httpx2.RequestNotRead:
        return None


def _origin(url: httpx2.URL) -> str:
    parts = urlsplit(str(url))
    return f"{parts.scheme}://{parts.netloc.rpartition('@')[2]}"  # never a password


@dataclass(frozen=True)
class HttpUpstream:
    """An ``http`` server of ``mcph.yaml`` as the relay connects to it."""

    client: httpx2.AsyncClient
    """The client for the SDK's Streamable HTTP transport: authentication and answers included."""
    secrets: tuple[str, ...]
    """The tokens that go to the server, which a trace must not show."""
    authenticated: bool = False
    """Whether the entry has an ``auth``: mcph then sends its own token, whatever a client sends."""


def open_http_upstream(
    server: HttpServerConfig,
    store: TokenStore,
    *,
    timeout: float,
    log: Callable[[str], None] = say,
    base_dir: Path | None = None,
) -> HttpUpstream:
    """Prepare the connection to an ``http`` server of ``mcph.yaml``.

    Called before the relay's event loop exists (the stored login is read in a short one
    of its own). ``base_dir`` is the directory of ``mcph.yaml``, which the ``env_file`` of
    the server is relative to.

    Raises :class:`~mcph.mcp_client.ServerError` if its bearer token cannot be had (the
    variable is set neither in the environment nor in the ``env_file``, or does not hold a
    usable token): that cannot change while the proxy runs. A login that is missing or has expired can, so it is not checked here:
    the first request that needs it is answered with what to do.
    """
    auth: httpx2.Auth | None = None
    stored_auth: StoredTokenAuth | None = None
    secrets: list[str] = []
    if isinstance(server.auth, BearerAuthConfig):
        token = _read_token(server, base_dir)
        assert token is not None
        auth = BearerAuth(token)
        secrets.append(token)
    elif isinstance(server.auth, OAuthAuthConfig | ClientCredentialsAuthConfig):
        stored_auth = auth = StoredTokenAuth(
            server, store, timeout=timeout, log=log, base_dir=base_dir
        )
        secrets += asyncio.run(_stored_secrets(server, store, base_dir))

    def explain(response: httpx2.Response) -> str:
        if stored_auth is not None and stored_auth.problem:
            return stored_auth.problem
        return _auth_message(server, refusal_info(response))

    transport = ExplainingTransport(httpx2.AsyncHTTPTransport(), explain, log)
    client = httpx2.AsyncClient(
        auth=auth,
        transport=transport,
        timeout=httpx2.Timeout(timeout, read=READ_TIMEOUT_SECONDS),
    )
    return HttpUpstream(client, tuple(secrets), authenticated=auth is not None)


async def _stored_secrets(
    server: HttpServerConfig, store: TokenStore, base_dir: Path | None = None
) -> list[str]:
    """The tokens of a stored login, to be hidden in the trace."""
    secrets: list[str] = []
    try:
        login = await store.load_login(server)
    except TokenStoreError:
        login = None
    if login is not None:
        secrets.extend([login.tokens.access_token, login.tokens.refresh_token or ""])
        if login.client is not None and login.client.client_secret:
            secrets.append(login.client.client_secret)
    creds = get_client_credentials(server, base_dir)
    if creds is not None:
        secrets.append(creds[1])
    return [secret for secret in dict.fromkeys(secrets) if secret]
