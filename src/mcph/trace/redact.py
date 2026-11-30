"""Hiding secrets in what a trace records."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

REDACTED = "***"

# Compared with the key lowercased and stripped of '-' and '_': `Access-Token`,
# `access_token` and `accessToken` are all `accesstoken`. Exact names only: a key
# such as `maxTokens` or MCP's `progressToken` is not a secret.
SECRET_KEYS = frozenset(
    {
        "authorization",
        "proxyauthorization",
        "accesstoken",
        "refreshtoken",
        "idtoken",
        "clientsecret",
        "password",
        "passwd",
        "secret",
        "apikey",
        "token",
        "cookie",
        "setcookie",
    }
)

# A bearer token, and a JSON Web Token (three base64url parts) wherever it appears in text.
_BEARER = re.compile(r"(?i)\bBearer\s+([A-Za-z0-9._~+/=-]{6,})")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*")
_TOKEN_PUNCTUATION = frozenset("._~+/=-")

# A shorter "secret" would mangle ordinary text instead of protecting anything.
MIN_SECRET_LENGTH = 6


class Redactor:
    """Replaces secrets with ``***`` in JSON-like data and tells how many it replaced.

    A secret is the value of a key such as ``access_token`` or ``password``, a
    bearer token or JWT in a string, or one of the ``secrets`` that mcph knows (the
    token it sends to a server, for example). With ``enabled=False`` nothing is
    changed.
    """

    def __init__(self, secrets: Iterable[str] = (), *, enabled: bool = True) -> None:
        self.enabled = enabled
        # Longest first, so a secret that contains another one is replaced whole.
        self._secrets = sorted(
            {secret for secret in secrets if len(secret) >= MIN_SECRET_LENGTH},
            key=len,
            reverse=True,
        )

    def redact(self, value: Any) -> tuple[Any, int]:
        """A copy of ``value`` with the secrets replaced, and the number of replacements."""
        if not self.enabled:
            return value, 0
        return self._walk(value)

    def redact_text(self, text: str) -> tuple[str, int]:
        """The same for one string."""
        if not self.enabled:
            return text, 0
        count = 0
        for secret in self._secrets:
            count += text.count(secret)
            text = text.replace(secret, REDACTED)

        def hide_bearer(match: re.Match[str]) -> str:
            nonlocal count
            if not _looks_like_token(match.group(1)):
                return match.group(0)  # prose such as "Bearer authentication"
            count += 1
            return REDACTED

        text = _BEARER.sub(hide_bearer, text)
        text, found = _JWT.subn(REDACTED, text)
        return text, count + found

    def _walk(self, value: Any) -> tuple[Any, int]:
        if isinstance(value, dict):
            out: dict[Any, Any] = {}
            count = 0
            for key, item in value.items():
                if _is_secret_key(key) and item is not None:
                    out[key] = REDACTED
                    count += 1
                else:
                    out[key], found = self._walk(item)
                    count += found
            return out, count
        if isinstance(value, list):
            items = [self._walk(item) for item in value]
            return [item for item, _ in items], sum(found for _, found in items)
        if isinstance(value, str):
            return self.redact_text(value)
        return value, 0


def _looks_like_token(word: str) -> bool:
    """A word after ``Bearer`` is a token if it has a digit or punctuation, or is long."""
    return (
        len(word) >= 20
        or any(character.isdigit() for character in word)
        or any(character in _TOKEN_PUNCTUATION for character in word)
    )


def _is_secret_key(key: Any) -> bool:
    return isinstance(key, str) and key.lower().replace("-", "").replace("_", "") in SECRET_KEYS
