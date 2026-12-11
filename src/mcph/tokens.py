"""Token estimation and profiling utilities for MCP tool definitions and schemas."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

# Conservative BPE heuristic ratio (3.5 chars/token upper bound, 4.0 chars/token lower bound).
_CHARS_PER_TOKEN = 3.5


@dataclass(frozen=True)
class TextStats:
    """Detailed character, word, and token estimation statistics."""

    chars: int
    words: int
    tokens: int
    tokens_min: int
    tokens_max: int

    @property
    def token_range(self) -> str:
        return f"{self.tokens_min}-{self.tokens_max} tokens"


def compute_text_stats(text: str) -> TextStats:
    """Calculate character, word, and token estimates (with 3.5-4.0 char/token range) for a string."""
    chars = len(text)
    words = len(text.split()) if text else 0
    if not chars:
        return TextStats(chars=0, words=0, tokens=0, tokens_min=0, tokens_max=0)
    tok = estimate_tokens(text)
    t_min = max(1, round(chars / 4.0))
    t_max = max(1, round(chars / 3.5))
    return TextStats(
        chars=chars,
        words=words,
        tokens=tok,
        tokens_min=t_min,
        tokens_max=t_max,
    )


def estimate_tokens(text: str) -> int:
    """Estimate the token count of a string using a fast, deterministic BPE heuristic."""
    if not text:
        return 0
    return max(1, math.ceil(len(text) / _CHARS_PER_TOKEN))


def tool_definition_dict(
    name: str,
    description: str | None = None,
    input_schema: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the dictionary representing a tool definition as sent to LLM providers."""
    return {
        "name": name,
        "description": description or "",
        "parameters": input_schema or {"type": "object", "properties": {}},
    }


def serialize_tool_definition(
    name: str,
    description: str | None = None,
    input_schema: dict[str, Any] | None = None,
) -> str:
    """Serialize a tool definition to compact JSON for token counting."""
    data = tool_definition_dict(name, description, input_schema)
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False)


def estimate_tool_tokens(
    name: str,
    description: str | None = None,
    input_schema: dict[str, Any] | None = None,
) -> int:
    """Estimate the total token footprint of a single tool definition."""
    serialized = serialize_tool_definition(name, description, input_schema)
    return estimate_tokens(serialized)


def compute_tool_stats(
    name: str,
    description: str | None = None,
    input_schema: dict[str, Any] | None = None,
) -> TextStats:
    """Calculate character, word, and token estimates for a full tool definition."""
    serialized = serialize_tool_definition(name, description, input_schema)
    return compute_text_stats(serialized)


def estimate_schema_tokens(schema: dict[str, Any] | None) -> int:
    """Estimate the token footprint of a JSON Schema alone."""
    if not schema:
        return 0
    serialized = json.dumps(schema, separators=(",", ":"), ensure_ascii=False)
    return estimate_tokens(serialized)


def estimate_description_tokens(description: str | None) -> int:
    """Estimate the token footprint of a description string alone."""
    if not description:
        return 0
    return estimate_tokens(description)

