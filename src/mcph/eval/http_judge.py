"""HTTP and Batch API clients for rubric judges: OpenAI-compatible, Anthropic, and Ollama.

Judges configured with ``preset: openai``, ``preset: anthropic``, or ``preset: ollama`` communicate directly
with provider APIs over HTTP using ``httpx2``:

* **Direct HTTP mode** (``batch: false``): posts single-turn requests concurrently to ``/v1/chat/completions``
  (OpenAI/Ollama) or ``/v1/messages`` (Anthropic) using structured outputs (JSON schema / Tool Use).
* **Batch mode** (``batch: true``): submits the entire set of asks as a single batch to ``/v1/batches``
  (OpenAI/LiteLLM) or ``/v1/messages/batches`` (Anthropic), providing a 50% token cost discount and dedicated
  rate limits.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx2

from mcph.environment import EnvError, expand
from mcph.eval.judge import Judge
from mcph.eval.judge_backend import Ask, Reply
from mcph.eval.judge_request import ANSWER_SCHEMA

DEFAULT_OPENAI_URL = "https://api.openai.com/v1"
DEFAULT_ANTHROPIC_URL = "https://api.anthropic.com/v1"
DEFAULT_OLLAMA_URL = "http://localhost:11434/v1"

# Standard pricing rates per 1M tokens: (input_rate_usd, output_rate_usd)
_RATES_PER_MILLION: dict[str, tuple[float, float]] = {
    # Anthropic
    "claude-3-5-sonnet": (3.0, 15.0),
    "claude-3-5-sonnet-latest": (3.0, 15.0),
    "claude-3-7-sonnet": (3.0, 15.0),
    "claude-3-7-sonnet-latest": (3.0, 15.0),
    "claude-3-5-haiku": (0.80, 4.0),
    "claude-3-5-haiku-latest": (0.80, 4.0),
    "claude-haiku-4-5": (0.80, 4.0),
    "claude-haiku-4-5-batch": (0.80, 4.0),
    "claude-3-opus": (15.0, 75.0),
    "claude-3-opus-latest": (15.0, 75.0),
    "claude-3-haiku": (0.25, 1.25),
    "sonnet": (3.0, 15.0),
    "haiku": (0.80, 4.0),
    "opus": (15.0, 75.0),
    # Gemini
    "gemini-3.7-flash": (0.10, 0.40),
    "gemini-3.7-flash-batch": (0.10, 0.40),
    "gemini-3.8-flash": (0.10, 0.40),
    "gemini-flash": (0.10, 0.40),
    # OpenAI
    "gpt-4o": (2.50, 10.0),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4-turbo": (10.0, 30.0),
    "o1": (15.0, 60.0),
    "o1-mini": (3.0, 12.0),
    "o3-mini": (1.10, 4.40),
}


def calculate_cost(model: str | None, input_tokens: int, output_tokens: int, *, batch: bool = False) -> float | None:
    """Calculate token cost in USD with standard pricing and optional 50% batch discount."""
    if not model:
        return None
    clean_model = model.lower().split("/")[-1]
    is_batch = batch or "-batch" in clean_model or "_batch" in clean_model
    rate = None
    for key in sorted(_RATES_PER_MILLION, key=len, reverse=True):
        if key in clean_model or clean_model in key:
            rate = _RATES_PER_MILLION[key]
            break
    if rate is None:
        return None
    in_rate, out_rate = rate
    multiplier = 0.5 if is_batch else 1.0
    cost = (input_tokens * in_rate + output_tokens * out_rate) / 1_000_000 * multiplier
    return round(cost, 6)


def default_url_for(preset: str | None, configured_url: str | None) -> str:
    """The base URL for an API preset, stripping trailing slashes."""
    if configured_url is not None:
        return configured_url.rstrip("/")
    if preset == "openai":
        return DEFAULT_OPENAI_URL
    if preset == "anthropic":
        return DEFAULT_ANTHROPIC_URL
    if preset == "ollama":
        return DEFAULT_OLLAMA_URL
    return ""


def resolve_api_key(preset: str | None, configured_key: str | None) -> str:
    """Resolve API key from `${ENV_VAR}` reference or default environment variable."""
    if configured_key is not None:
        try:
            return expand(configured_key, os.environ, where="api_key")
        except EnvError:
            return ""
    if preset == "openai":
        return os.environ.get("OPENAI_API_KEY", "")
    if preset == "anthropic":
        return os.environ.get("ANTHROPIC_API_KEY", "")
    return ""


def is_loopback_url(url: str) -> bool:
    """Whether the given URL points to a local loopback interface."""
    host = (urlsplit(url).hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1", "0.0.0.0")


@dataclass(frozen=True)
class BatchStatus:
    """The status of a submitted provider batch."""

    id: str
    status: str
    total: int = 0
    completed: int = 0
    failed: int = 0
    output_file_id: str | None = None
    error_message: str | None = None

    @property
    def is_done(self) -> bool:
        return self.status in ("completed", "ended", "failed", "expired", "cancelled", "canceling")

    @property
    def is_successful(self) -> bool:
        return self.status in ("completed", "ended")


# =============================================================================
# OpenAI & Ollama Client Functions
# =============================================================================


async def openai_direct_ask(
    ask: Ask,
    model: str,
    url: str,
    api_key: str,
    timeout: float,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> Reply:
    """Send a single judgment request to an OpenAI-compatible /v1/chat/completions endpoint."""
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "model": model,
        "messages": [{"role": "user", "content": ask.prompt}],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "rubric_judgments",
                "strict": True,
                "schema": ANSWER_SCHEMA,
            },
        },
    }

    try:
        async with httpx2.AsyncClient(timeout=timeout, transport=transport) as client:
            response = await client.post(f"{url}/chat/completions", headers=headers, json=payload)
            if response.status_code != 200:
                return Reply(ask.key, problem=f"HTTP {response.status_code}: {response.text[:200]}")
            data = response.json()
    except (httpx2.HTTPError, TimeoutError, OSError, ValueError) as exc:
        return Reply(ask.key, problem=f"request failed: {exc}")

    choices = data.get("choices", [])
    if not choices:
        return Reply(ask.key, problem="no choices returned in response")

    content = choices[0].get("message", {}).get("content", "")
    usage = data.get("usage", {})
    prompt_tokens = usage.get("prompt_tokens", 0)
    completion_tokens = usage.get("completion_tokens", 0)
    cost = calculate_cost(model, prompt_tokens, completion_tokens, batch=False)

    return Reply(
        ask.key,
        text=content,
        model=data.get("model", model),
        tokens_out=completion_tokens if isinstance(completion_tokens, int) else None,
        cost_usd=cost,
    )


async def openai_batch_submit(
    asks: Sequence[Ask],
    model: str,
    url: str,
    api_key: str,
    timeout: float,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> str:
    """Submit a list of asks as a batch to an OpenAI-compatible /v1/batches endpoint."""
    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    lines = []
    for ask in asks:
        req = {
            "custom_id": ask.key,
            "method": "POST",
            "url": "/v1/chat/completions",
            "body": {
                "model": model,
                "messages": [{"role": "user", "content": ask.prompt}],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "rubric_judgments",
                        "strict": True,
                        "schema": ANSWER_SCHEMA,
                    },
                },
            },
        }
        lines.append(json.dumps(req))
    jsonl_bytes = ("\n".join(lines) + "\n").encode("utf-8")

    async with httpx2.AsyncClient(timeout=timeout, transport=transport) as client:
        # Step 1: Upload JSONL file to /v1/files
        files = {"file": ("batch.jsonl", jsonl_bytes, "application/jsonl")}
        file_resp = await client.post(f"{url}/files", headers=headers, files=files, data={"purpose": "batch"})
        if file_resp.status_code not in (200, 201):
            raise httpx2.HTTPError(f"File upload failed ({file_resp.status_code}): {file_resp.text[:200]}")
        file_id = file_resp.json()["id"]

        # Step 2: Create batch on /v1/batches
        batch_payload = {
            "input_file_id": file_id,
            "endpoint": "/v1/chat/completions",
            "completion_window": "24h",
        }
        batch_headers = {**headers, "Content-Type": "application/json"}
        batch_resp = await client.post(f"{url}/batches", headers=batch_headers, json=batch_payload)
        if batch_resp.status_code not in (200, 201):
            raise httpx2.HTTPError(f"Batch creation failed ({batch_resp.status_code}): {batch_resp.text[:200]}")
        return batch_resp.json()["id"]


async def openai_batch_poll(
    batch_id: str,
    url: str,
    api_key: str,
    timeout: float,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> BatchStatus:
    """Check the status of an OpenAI batch."""
    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    async with httpx2.AsyncClient(timeout=timeout, transport=transport) as client:
        response = await client.get(f"{url}/batches/{batch_id}", headers=headers)
        if response.status_code != 200:
            return BatchStatus(
                id=batch_id,
                status="failed",
                error_message=f"HTTP {response.status_code}: {response.text[:200]}",
            )
        data = response.json()

    counts = data.get("request_counts", {})
    return BatchStatus(
        id=batch_id,
        status=data.get("status", "unknown"),
        total=counts.get("total", 0),
        completed=counts.get("completed", 0),
        failed=counts.get("failed", 0),
        output_file_id=data.get("output_file_id"),
        error_message=str(data.get("errors")) if data.get("errors") else None,
    )


async def openai_batch_results(
    output_file_id: str,
    model: str,
    url: str,
    api_key: str,
    timeout: float,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> dict[str, Reply]:
    """Download and parse batch output from an OpenAI /v1/files/{file_id}/content endpoint."""
    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    async with httpx2.AsyncClient(timeout=timeout, transport=transport) as client:
        response = await client.get(f"{url}/files/{output_file_id}/content", headers=headers)
        if response.status_code != 200:
            raise httpx2.HTTPError(f"Results download failed ({response.status_code}): {response.text[:200]}")
        content = response.text

    replies: dict[str, Reply] = {}
    for line in content.splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
            key = item.get("custom_id", "")
            resp = item.get("response", {})
            status = resp.get("status_code", 0)
            if status != 200:
                replies[key] = Reply(key, problem=f"Batch item failed with status {status}")
                continue
            body = resp.get("body", {})
            choices = body.get("choices", [])
            text = choices[0].get("message", {}).get("content", "") if choices else ""
            usage = body.get("usage", {})
            prompt_tokens = usage.get("prompt_tokens", 0)
            completion_tokens = usage.get("completion_tokens", 0)
            cost = calculate_cost(model, prompt_tokens, completion_tokens, batch=True)
            replies[key] = Reply(
                key,
                text=text,
                model=body.get("model", model),
                tokens_out=completion_tokens if isinstance(completion_tokens, int) else None,
                cost_usd=cost,
            )
        except (ValueError, KeyError, IndexError) as exc:
            continue
    return replies


# =============================================================================
# Anthropic Client Functions
# =============================================================================


async def anthropic_direct_ask(
    ask: Ask,
    model: str,
    url: str,
    api_key: str,
    timeout: float,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> Reply:
    """Send a single judgment request to an Anthropic /v1/messages endpoint using tool use."""
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    payload = {
        "model": model,
        "max_tokens": 4096,
        "messages": [{"role": "user", "content": ask.prompt}],
        "tools": [
            {
                "name": "record_judgments",
                "description": "Record the rubric judgments for the criteria",
                "input_schema": ANSWER_SCHEMA,
            }
        ],
        "tool_choice": {"type": "tool", "name": "record_judgments"},
    }

    try:
        async with httpx2.AsyncClient(timeout=timeout, transport=transport) as client:
            response = await client.post(f"{url}/messages", headers=headers, json=payload)
            if response.status_code != 200:
                return Reply(ask.key, problem=f"HTTP {response.status_code}: {response.text[:200]}")
            data = response.json()
    except (httpx2.HTTPError, TimeoutError, OSError, ValueError) as exc:
        return Reply(ask.key, problem=f"request failed: {exc}")

    content_blocks = data.get("content", [])
    text = ""
    for block in content_blocks:
        if block.get("type") == "tool_use" and block.get("name") == "record_judgments":
            text = json.dumps(block.get("input", {}))
            break
        if block.get("type") == "text":
            text = block.get("text", "")

    usage = data.get("usage", {})
    input_tokens = usage.get("input_tokens", 0)
    output_tokens = usage.get("output_tokens", 0)
    cost = calculate_cost(model, input_tokens, output_tokens, batch=False)

    return Reply(
        ask.key,
        text=text,
        model=data.get("model", model),
        tokens_out=output_tokens if isinstance(output_tokens, int) else None,
        cost_usd=cost,
    )


async def anthropic_batch_submit(
    asks: Sequence[Ask],
    model: str,
    url: str,
    api_key: str,
    timeout: float,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> str:
    """Submit a batch of asks to an Anthropic /v1/messages/batches endpoint."""
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "anthropic-beta": "message-batches-2024-09-24",
        "content-type": "application/json",
    }
    requests = [
        {
            "custom_id": ask.key,
            "params": {
                "model": model,
                "max_tokens": 4096,
                "messages": [{"role": "user", "content": ask.prompt}],
                "tools": [
                    {
                        "name": "record_judgments",
                        "description": "Record the rubric judgments for the criteria",
                        "input_schema": ANSWER_SCHEMA,
                    }
                ],
                "tool_choice": {"type": "tool", "name": "record_judgments"},
            },
        }
        for ask in asks
    ]
    payload = {"requests": requests}

    async with httpx2.AsyncClient(timeout=timeout, transport=transport) as client:
        response = await client.post(f"{url}/messages/batches", headers=headers, json=payload)
        if response.status_code not in (200, 201):
            raise httpx2.HTTPError(f"Anthropic batch creation failed ({response.status_code}): {response.text[:200]}")
        return response.json()["id"]


async def anthropic_batch_poll(
    batch_id: str,
    url: str,
    api_key: str,
    timeout: float,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> BatchStatus:
    """Check the processing status of an Anthropic message batch."""
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "anthropic-beta": "message-batches-2024-09-24",
    }

    async with httpx2.AsyncClient(timeout=timeout, transport=transport) as client:
        response = await client.get(f"{url}/messages/batches/{batch_id}", headers=headers)
        if response.status_code != 200:
            return BatchStatus(
                id=batch_id,
                status="failed",
                error_message=f"HTTP {response.status_code}: {response.text[:200]}",
            )
        data = response.json()

    processing_status = data.get("processing_status", "unknown")
    counts = data.get("request_counts", {})
    processing = counts.get("processing", 0)
    succeeded = counts.get("succeeded", 0)
    errored = counts.get("errored", 0)
    canceled = counts.get("canceled", 0)
    expired = counts.get("expired", 0)
    total = processing + succeeded + errored + canceled + expired
    completed = succeeded + errored + canceled + expired
    failed = errored + canceled + expired

    return BatchStatus(
        id=batch_id,
        status="completed" if processing_status == "ended" else processing_status,
        total=total,
        completed=completed,
        failed=failed,
    )


async def anthropic_batch_results(
    batch_id: str,
    model: str,
    url: str,
    api_key: str,
    timeout: float,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> dict[str, Reply]:
    """Download and parse batch results from an Anthropic /v1/messages/batches/{batch_id}/results endpoint."""
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "anthropic-beta": "message-batches-2024-09-24",
    }

    async with httpx2.AsyncClient(timeout=timeout, transport=transport) as client:
        response = await client.get(f"{url}/messages/batches/{batch_id}/results", headers=headers)
        if response.status_code != 200:
            raise httpx2.HTTPError(f"Anthropic results download failed ({response.status_code}): {response.text[:200]}")
        content = response.text

    replies: dict[str, Reply] = {}
    for line in content.splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
            key = item.get("custom_id", "")
            result = item.get("result", {})
            res_type = result.get("type")
            if res_type != "succeeded":
                error_info = result.get("error", {})
                replies[key] = Reply(key, problem=f"Batch request {res_type}: {error_info}")
                continue
            message = result.get("message", {})
            content_blocks = message.get("content", [])
            text = ""
            for block in content_blocks:
                if block.get("type") == "tool_use" and block.get("name") == "record_judgments":
                    text = json.dumps(block.get("input", {}))
                    break
                if block.get("type") == "text":
                    text = block.get("text", "")
            usage = message.get("usage", {})
            input_tokens = usage.get("input_tokens", 0)
            output_tokens = usage.get("output_tokens", 0)
            cost = calculate_cost(model, input_tokens, output_tokens, batch=True)
            replies[key] = Reply(
                key,
                text=text,
                model=message.get("model", model),
                tokens_out=output_tokens if isinstance(output_tokens, int) else None,
                cost_usd=cost,
            )
        except (ValueError, KeyError, IndexError):
            continue
    return replies
