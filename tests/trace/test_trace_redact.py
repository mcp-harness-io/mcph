import copy

import pytest

from mcph.trace import REDACTED, Redactor


def redact(value, *secrets, enabled=True):
    return Redactor(secrets, enabled=enabled).redact(value)


@pytest.mark.parametrize(
    "key",
    [
        "authorization",
        "Authorization",
        "AUTHORIZATION",
        "proxy-authorization",
        "access_token",
        "accessToken",
        "Access-Token",
        "refresh_token",
        "id_token",
        "client_secret",
        "clientSecret",
        "password",
        "passwd",
        "secret",
        "api_key",
        "apiKey",
        "API-KEY",
        "token",
        "cookie",
        "Set-Cookie",
    ],
)
def test_the_value_of_a_secret_key_is_replaced(key):
    assert redact({key: "value-123456"}) == ({key: REDACTED}, 1)


@pytest.mark.parametrize("key", ["maxTokens", "progressToken", "token_count", "tokens", "name", "authorized", "secrets", "keys"])
def test_a_key_that_only_looks_similar_is_left_alone(key):
    assert redact({key: "value-123456"}) == ({key: "value-123456"}, 0)


def test_the_whole_value_of_a_secret_key_is_replaced_even_an_object_or_a_list():
    data = {"token": {"value": "a", "scopes": ["x"]}, "secret": ["a", "b"], "password": 12345}

    assert redact(data) == ({"token": REDACTED, "secret": REDACTED, "password": REDACTED}, 3)


def test_a_secret_key_without_a_value_is_left_as_null():
    assert redact({"token": None}) == ({"token": None}, 0)


def test_keys_are_found_at_any_depth_in_objects_and_lists():
    data = {"params": {"arguments": [{"api_key": "k"}, {"nested": {"password": "p"}}]}}

    redacted, count = redact(data)

    assert redacted == {"params": {"arguments": [{"api_key": REDACTED}, {"nested": {"password": REDACTED}}]}}
    assert count == 2


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Bearer abc.def-123", REDACTED),
        ("bearer abc123", REDACTED),
        ("BEARER   abc123", REDACTED),
        ("header was Bearer abc123 and more", f"header was {REDACTED} and more"),
        ("Authorization: Bearer abc123==", f"Authorization: {REDACTED}"),
    ],
)
def test_a_bearer_token_in_text_is_replaced(text, expected):
    assert redact(text) == (expected, 1)


def test_a_json_web_token_in_text_is_replaced():
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abc-def_123"

    assert redact(f"here: {jwt}.") == (f"here: {REDACTED}.", 1)


@pytest.mark.parametrize(
    "prose",
    [
        "a bearer of news",
        "Bearer",
        "Bearer token",
        "Use Bearer authentication for this tool",
        "the Bearer responsibility",
        "Bearer-token auth",
        "bearer abcdef",  # too short and plain to tell from a word
    ],
)
def test_prose_that_mentions_bearer_is_left_alone(prose):
    assert redact(prose) == (prose, 0)


@pytest.mark.parametrize(
    "text",
    [
        "Bearer abc123",  # a digit
        "bearer a.b-c_d",  # punctuation
        "Bearer abcdefghijklmnopqrst",  # 20 letters: too long for a word
        "Bearer 123456",
    ],
)
def test_a_word_after_bearer_that_looks_like_a_token_is_replaced(text):
    assert redact(text) == (REDACTED, 1)


def test_prose_next_to_a_real_token_is_kept():
    assert redact("Use Bearer authentication, e.g. Bearer abc123 here") == (
        f"Use Bearer authentication, e.g. {REDACTED} here",
        1,
    )


def test_a_known_secret_is_replaced_wherever_it_appears_in_a_string():
    assert redact("a s3cr3t-value b s3cr3t-value", "s3cr3t-value") == (f"a {REDACTED} b {REDACTED}", 2)


def test_known_secrets_are_found_in_keys_values_and_lists_but_not_in_keys():
    data = {"s3cr3t-value": 1, "list": ["x s3cr3t-value y"], "n": {"t": "s3cr3t-value"}}

    redacted, count = redact(data, "s3cr3t-value")

    assert redacted == {"s3cr3t-value": 1, "list": [f"x {REDACTED} y"], "n": {"t": REDACTED}}
    assert count == 2


def test_a_secret_that_contains_another_is_replaced_whole():
    assert redact("tok-abcdef-long", "tok-abcdef", "tok-abcdef-long") == (REDACTED, 1)


def test_a_short_secret_is_ignored_so_that_it_does_not_mangle_the_text():
    assert redact("a cat sat", "cat", "") == ("a cat sat", 0)
    assert redact("abcdef is six", "abcdef") == (f"{REDACTED} is six", 1)


def test_other_values_pass_through_unchanged():
    data = {"n": 1, "f": 1.5, "b": True, "none": None, "list": [1, "two", None]}

    assert redact(data) == (data, 0)


def test_the_input_is_not_changed():
    data = {"a": {"token": "x"}, "list": ["Bearer abc123"]}
    before = copy.deepcopy(data)

    redact(data)

    assert data == before


def test_a_disabled_redactor_changes_nothing_and_counts_nothing():
    data = {"token": "x", "text": "Bearer abc123 s3cr3t-value"}

    assert redact(data, "s3cr3t-value", enabled=False) == (data, 0)
    assert Redactor(enabled=False).redact_text("Bearer abc123") == ("Bearer abc123", 0)
    assert Redactor(enabled=False).enabled is False


def test_keys_that_are_not_strings_are_left_alone():
    assert redact({1: "x", None: "y"}) == ({1: "x", None: "y"}, 0)


def test_the_count_adds_up_over_a_whole_frame():
    data = {"api_key": "k", "text": "Bearer abc123 and s3cr3t-value", "list": [{"password": "p"}]}

    assert redact(data, "s3cr3t-value")[1] == 4
