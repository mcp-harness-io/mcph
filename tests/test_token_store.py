import asyncio
from pathlib import Path

import pytest
from fastmcp.client.auth.oauth import TokenStorageAdapter
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from mcph.config import HttpServerConfig, OAuthAuthConfig
from mcph.token_store import (
    STATE_DIR_ENV,
    StoredToken,
    TokenStore,
    TokenStoreError,
    format_duration,
    state_dir,
)


def server(
    name="docs", url="https://example.com/mcp", scopes=("api.read",)
) -> HttpServerConfig:
    auth = OAuthAuthConfig(type="oauth", scopes=list(scopes))
    return HttpServerConfig(name=name, transport="http", url=url, auth=auth)


def store_token(store: TokenStore, target: HttpServerConfig, **fields) -> None:
    """Write a token the way FastMCP's OAuth client does after a login."""
    adapter = TokenStorageAdapter(store.open(target), target.url.rstrip("/"))
    fields.setdefault("access_token", "abc123")
    asyncio.run(adapter.set_tokens(OAuthToken(token_type="Bearer", **fields)))


def client_information(**fields) -> OAuthClientInformationFull:
    """The client registration a sign-in stores next to the tokens."""
    return OAuthClientInformationFull(
        client_id="client-1", redirect_uris=["http://localhost:1/callback"], **fields
    )


def load(store: TokenStore, target: HttpServerConfig) -> StoredToken | None:
    return asyncio.run(store.load(target))


# --- where the files live ---------------------------------------------------------------


def test_the_state_directory_can_be_overridden(monkeypatch, tmp_path):
    monkeypatch.setenv(STATE_DIR_ENV, str(tmp_path / "custom"))

    assert state_dir() == tmp_path / "custom"


def test_the_default_state_directory_belongs_to_mcph_and_the_user(monkeypatch):
    monkeypatch.delenv(STATE_DIR_ENV)

    path = state_dir()

    assert path.name == "mcph"
    assert Path.home() in path.parents


def test_each_server_gets_its_own_stable_directory(tmp_path):
    store = TokenStore(tmp_path)

    first = store.directory(server())

    assert first == store.directory(server())
    assert first.parent == tmp_path / "oauth"
    assert first.name.startswith("docs-")


@pytest.mark.parametrize(
    "other",
    [
        server(name="other"),
        server(url="https://example.com/other"),
        server(scopes=("api.read", "api.write")),
        server(scopes=()),
    ],
    ids=["name", "url", "scopes", "no scopes"],
)
def test_a_changed_server_entry_never_reuses_an_old_token(tmp_path, other):
    store = TokenStore(tmp_path)

    assert store.directory(other) != store.directory(server())


def test_the_order_of_the_scopes_does_not_matter(tmp_path):
    store = TokenStore(tmp_path)

    one = store.directory(server(scopes=("a", "b")))
    two = store.directory(server(scopes=("b", "a")))

    assert one == two


# --- reading and writing ----------------------------------------------------------------


def test_nothing_stored_means_not_logged_in_and_nothing_is_created(tmp_path):
    store = TokenStore(tmp_path / "state")

    assert load(store, server()) is None
    assert not (tmp_path / "state").exists()


def test_a_stored_token_is_read_back_with_its_expiry(tmp_path):
    store = TokenStore(tmp_path)
    target = server()

    store_token(store, target, access_token="the-token", expires_in=900, scope="api.read")
    token = load(store, target)

    assert token.access_token == "the-token"
    assert token.scope == "api.read"
    assert 890 < token.seconds_left() <= 900
    assert not token.expired()


def test_other_servers_do_not_see_the_token(tmp_path):
    store = TokenStore(tmp_path)
    store_token(store, server(name="one"))

    assert load(store, server(name="two")) is None


def test_only_the_user_can_reach_the_files(tmp_path):
    store = TokenStore(tmp_path)
    target = server()
    store_token(store, target)

    paths = [tmp_path / "oauth", store.directory(target)]
    paths += [p for p in store.directory(target).rglob("*") if p.is_file()]

    assert len(paths) > 3
    assert all(p.stat().st_mode & 0o077 == 0 for p in paths), "readable by others"
    assert (tmp_path / "oauth").stat().st_mode & 0o777 == 0o700


def test_an_unreadable_token_is_reported_not_crashed_on(tmp_path):
    store = TokenStore(tmp_path)
    target = server()
    store_token(store, target)
    [token_file] = [
        p for p in store.directory(target).rglob("*_tokens-*.json") if p.is_file()
    ]
    token_file.write_text("this is not json")

    with pytest.raises(TokenStoreError, match="cannot read the stored token"):
        load(store, target)


def test_a_stored_refresh_token_is_reported_but_never_exposed(tmp_path):
    store = TokenStore(tmp_path)
    target = server()
    store_token(store, target, refresh_token="the-refresh-token", expires_in=900)

    token = load(store, target)

    assert token.refreshable is True
    assert "the-refresh-token" not in repr(token)


def test_a_login_without_a_refresh_token_is_not_refreshable(tmp_path):
    store = TokenStore(tmp_path)
    target = server()
    store_token(store, target, expires_in=900)

    assert load(store, target).refreshable is False


def test_the_whole_login_is_there_for_a_refresh_and_hides_its_secrets_in_the_repr(tmp_path):
    store = TokenStore(tmp_path)
    target = server()
    store_token(store, target, refresh_token="the-refresh-token", access_token="the-access-token")
    adapter = TokenStorageAdapter(store.open(target), target.url.rstrip("/"))
    asyncio.run(adapter.set_client_info(client_information(client_secret="the-client-secret")))

    login = asyncio.run(store.load_login(target))

    assert login.tokens.refresh_token == "the-refresh-token"
    assert login.client.client_id == "client-1"
    shown = repr(login)
    assert not any(
        secret in shown for secret in ("the-refresh-token", "the-access-token", "the-client-secret")
    )


def test_a_login_without_a_client_registration_has_none(tmp_path):
    store = TokenStore(tmp_path)
    target = server()
    store_token(store, target)

    assert asyncio.run(store.load_login(target)).client is None


def test_no_login_means_nothing_to_load_and_nothing_is_created(tmp_path):
    store = TokenStore(tmp_path / "state")

    assert asyncio.run(store.load_login(server())) is None
    assert not (tmp_path / "state").exists()


def test_an_unreadable_login_is_reported_not_crashed_on(tmp_path):
    store = TokenStore(tmp_path)
    target = server()
    store_token(store, target)
    [token_file] = [p for p in store.directory(target).rglob("*_tokens-*.json") if p.is_file()]
    token_file.write_text("this is not json")

    with pytest.raises(TokenStoreError, match="cannot read the stored token"):
        asyncio.run(store.load_login(target))


def test_saving_new_tokens_replaces_the_tokens_and_keeps_the_client_registration(tmp_path):
    store = TokenStore(tmp_path)
    target = server()
    store_token(store, target, access_token="old", refresh_token="old-refresh", expires_in=10)
    adapter = TokenStorageAdapter(store.open(target), target.url.rstrip("/"))
    asyncio.run(adapter.set_client_info(client_information()))

    asyncio.run(
        store.save_tokens(
            target,
            OAuthToken(
                access_token="new", refresh_token="new-refresh", expires_in=900, token_type="Bearer"
            ),
        )
    )
    login = asyncio.run(store.load_login(target))

    assert (login.tokens.access_token, login.tokens.refresh_token) == ("new", "new-refresh")
    assert login.client.client_id == "client-1"
    assert 890 < load(store, target).seconds_left() <= 900


def test_a_token_without_an_expiry_does_not_inherit_the_one_of_its_predecessor(tmp_path):
    store = TokenStore(tmp_path)
    target = server()
    store_token(store, target, access_token="first", expires_in=-60)  # long expired
    assert load(store, target).expired()

    asyncio.run(store.save_tokens(target, OAuthToken(access_token="second", token_type="Bearer")))

    token = load(store, target)
    assert token.access_token == "second"
    assert token.expires_at is None and not token.expired()


def test_deleting_removes_the_token(tmp_path):
    store = TokenStore(tmp_path)
    target = server()
    store_token(store, target)

    assert store.delete(target) is True
    assert load(store, target) is None
    assert not store.directory(target).exists()


def test_deleting_what_is_not_there_says_so(tmp_path):
    assert TokenStore(tmp_path).delete(server()) is False


# --- describing a token -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("expires_at", "now", "within", "expected"),
    [
        (1100, 1000, 60, False),  # 100 s left, margin 60 s
        (1060, 1000, 60, True),  # exactly the margin
        (1030, 1000, 60, True),
        (990, 1000, 60, True),  # already expired
        (1000, 1000, 0, True),  # `expired` is the margin 0
        (None, 1000, 60, False),  # no expiry known: never
    ],
)
def test_a_token_can_tell_whether_it_expires_within_a_margin(expires_at, now, within, expected):
    assert StoredToken("t", expires_at=expires_at).expires_within(within, now) is expected


def test_a_token_never_shows_up_in_its_repr():
    assert "secret-value" not in repr(StoredToken("secret-value", expires_at=1.0))


@pytest.mark.parametrize(
    ("expires_at", "now", "expected"),
    [
        (1000 + 14 * 60, 1000, "expires in 14 min"),
        (1000 + 45, 1000, "expires in 45 s"),
        (1000 + 3 * 3600, 1000, "expires in 3 h"),
        (1000 - 3 * 60, 1000, "expired 3 min ago"),
        (1000 - 5, 1000, "expired 5 s ago"),
        (None, 1000, "has no known expiry"),
    ],
)
def test_describe(expires_at, now, expected):
    assert StoredToken("t", expires_at=expires_at).describe(now) == expected


def test_a_token_expires_exactly_when_its_time_is_up():
    token = StoredToken("t", expires_at=100.0)

    assert not token.expired(now=99.9)
    assert token.expired(now=100.0)
    assert not StoredToken("t").expired(now=1e12)  # no expiry known: never expired


def test_a_token_without_an_expiry_has_no_time_left():
    assert StoredToken("t").seconds_left() is None


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(0, "0 s"), (-5, "0 s"), (89, "89 s"), (90, "2 min"), (3599, "60 min"), (5400, "2 h")],
)
def test_format_duration(seconds, expected):
    assert format_duration(seconds) == expected
