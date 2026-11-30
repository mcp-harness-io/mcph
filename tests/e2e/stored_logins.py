"""Helpers for the end-to-end tests that tamper with the login of a server in the token store."""

import asyncio

from fastmcp.client.auth.oauth import TokenStorageAdapter

from mcph.config import load_config
from mcph.token_store import TokenStore


def server_of(project):
    """The first server of the project's ``mcph.yaml``."""
    return load_config(project.config_path).servers[0]


def replace_tokens(project, **changes) -> None:
    """Change fields of the stored token (``access_token``, ``refresh_token``, ``expires_in``)."""
    server = server_of(project)
    adapter = TokenStorageAdapter(TokenStore().open(server), server.url.rstrip("/"))
    tokens = asyncio.run(adapter.get_tokens())
    asyncio.run(adapter.set_tokens(tokens.model_copy(update=changes)))


def expire_stored_token(project, *, seconds_ago: float = 120) -> None:
    """Make the stored token expire ``seconds_ago`` ago (negative: in that long), as if time had passed."""
    replace_tokens(project, expires_in=-seconds_ago)


def stored_login(project):
    """What the sign-in left in the token store: the tokens and the client registration."""
    return asyncio.run(TokenStore().load_login(server_of(project)))
