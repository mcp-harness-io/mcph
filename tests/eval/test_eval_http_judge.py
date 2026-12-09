"""Unit tests for mcph.eval.http_judge: OpenAI-compatible, Anthropic, and Ollama HTTP clients."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import httpx2
import pytest

from mcph.eval.http_judge import (
    BatchStatus,
    anthropic_batch_poll,
    anthropic_batch_results,
    anthropic_batch_submit,
    anthropic_direct_ask,
    calculate_cost,
    default_url_for,
    is_loopback_url,
    openai_batch_poll,
    openai_batch_results,
    openai_batch_submit,
    openai_direct_ask,
    resolve_api_key,
)
from mcph.eval.judge_backend import Ask


# --- Pricing and utilities ---------------------------------------------------------------------------------------------------


def test_calculate_cost_anthropic_and_openai():
    # Sonnet: $3 in / $15 out per 1M tokens
    cost_direct = calculate_cost("claude-3-5-sonnet", 1000, 500, batch=False)
    assert cost_direct == round((1000 * 3.0 + 500 * 15.0) / 1_000_000, 6)

    # Sonnet batch (50% discount)
    cost_batch = calculate_cost("claude-3-5-sonnet", 1000, 500, batch=True)
    assert cost_batch == round(cost_direct * 0.5, 6)

    # GPT-4o-mini
    cost_gpt = calculate_cost("gpt-4o-mini", 10000, 1000, batch=False)
    assert cost_gpt is not None and cost_gpt > 0

    # Unknown model (e.g. local Ollama llama3.2) returns None
    assert calculate_cost("llama3.2", 1000, 500) is None
    assert calculate_cost(None, 1000, 500) is None


def test_default_url_for():
    assert default_url_for("openai", None) == "https://api.openai.com/v1"
    assert default_url_for("anthropic", None) == "https://api.anthropic.com/v1"
    assert default_url_for("ollama", None) == "http://localhost:11434/v1"
    assert default_url_for("openai", "http://my-proxy:8000/v1/") == "http://my-proxy:8000/v1"


def test_resolve_api_key(monkeypatch):
    monkeypatch.setenv("TEST_KEY", "secret-123")
    assert resolve_api_key("openai", "${TEST_KEY}") == "secret-123"

    monkeypatch.setenv("OPENAI_API_KEY", "env-openai-key")
    assert resolve_api_key("openai", None) == "env-openai-key"

    monkeypatch.setenv("ANTHROPIC_API_KEY", "env-anthropic-key")
    assert resolve_api_key("anthropic", None) == "env-anthropic-key"

    assert resolve_api_key("ollama", None) == ""


def test_is_loopback_url():
    assert is_loopback_url("http://localhost:11434/v1")
    assert is_loopback_url("http://127.0.0.1:8000/v1")
    assert is_loopback_url("http://[::1]:11434")
    assert not is_loopback_url("https://api.openai.com/v1")
    assert not is_loopback_url("http://litellm.internal:4000/v1")


# --- OpenAI Direct & Batch Tests ---------------------------------------------------------------------------------------------


class MockTransport(httpx2.AsyncBaseTransport):
    """Mock HTTP transport returning configured responses."""

    def __init__(self, handler):
        self.handler = handler

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        return self.handler(request)


@pytest.mark.anyio
async def test_openai_direct_ask_success():
    answer_json = json.dumps({"criteria": [{"id": "c1", "verdict": "met", "evidence": "good"}]})

    def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path == "/v1/chat/completions"
        assert "Authorization" in request.headers
        data = {
            "choices": [{"message": {"content": answer_json}}],
            "model": "gpt-4o-mini",
            "usage": {"prompt_tokens": 100, "completion_tokens": 50},
        }
        return httpx2.Response(200, json=data, request=request)

    reply = await openai_direct_ask(
        Ask("k1", "judge this"),
        model="gpt-4o-mini",
        url="https://api.openai.com/v1",
        api_key="test-key",
        timeout=10.0,
        transport=MockTransport(handle),
    )

    assert reply.key == "k1"
    assert reply.text == answer_json
    assert reply.model == "gpt-4o-mini"
    assert reply.tokens_out == 50
    assert reply.cost_usd is not None
    assert reply.problem is None


@pytest.mark.anyio
async def test_openai_direct_ask_error_response():
    def handle(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(429, text="Rate limit exceeded", request=request)

    reply = await openai_direct_ask(
        Ask("k1", "judge this"),
        model="gpt-4o",
        url="https://api.openai.com/v1",
        api_key="test-key",
        timeout=10.0,
        transport=MockTransport(handle),
    )

    assert reply.problem is not None
    assert "429" in reply.problem


@pytest.mark.anyio
async def test_openai_batch_submit_and_poll_and_results():
    uploaded_files = {}

    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/v1/files":
            uploaded_files["file-abc"] = request.read()
            return httpx2.Response(200, json={"id": "file-abc"}, request=request)
        if request.url.path == "/v1/batches":
            body = json.loads(request.read())
            assert body["input_file_id"] == "file-abc"
            return httpx2.Response(200, json={"id": "batch-123", "status": "in_progress"}, request=request)
        if request.url.path == "/v1/batches/batch-123":
            return httpx2.Response(
                200,
                json={
                    "id": "batch-123",
                    "status": "completed",
                    "output_file_id": "file-out-123",
                    "request_counts": {"total": 1, "completed": 1, "failed": 0},
                },
                request=request,
            )
        if request.url.path == "/v1/files/file-out-123/content":
            answer_json = json.dumps({"criteria": [{"id": "c1", "verdict": "met", "evidence": "ok"}]})
            item = {
                "custom_id": "ask-1",
                "response": {
                    "status_code": 200,
                    "body": {
                        "choices": [{"message": {"content": answer_json}}],
                        "usage": {"prompt_tokens": 100, "completion_tokens": 40},
                    },
                },
            }
            return httpx2.Response(200, text=json.dumps(item) + "\n", request=request)
        return httpx2.Response(404, request=request)

    transport = MockTransport(handle)

    batch_id = await openai_batch_submit(
        [Ask("ask-1", "prompt 1")],
        model="gpt-4o-mini",
        url="https://api.openai.com/v1",
        api_key="key",
        timeout=10.0,
        transport=transport,
    )
    assert batch_id == "batch-123"

    status = await openai_batch_poll("batch-123", "https://api.openai.com/v1", "key", 10.0, transport=transport)
    assert status.is_done and status.is_successful
    assert status.total == 1 and status.completed == 1

    replies = await openai_batch_results("file-out-123", "gpt-4o-mini", "https://api.openai.com/v1", "key", 10.0, transport=transport)
    assert "ask-1" in replies
    assert replies["ask-1"].tokens_out == 40
    assert replies["ask-1"].cost_usd is not None


# --- Anthropic Direct & Batch Tests ------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_anthropic_direct_ask_tool_use():
    expected_criteria = [{"id": "fitting_tools", "verdict": "met", "evidence": "used correctly"}]

    def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path == "/v1/messages"
        assert request.headers.get("x-api-key") == "anthropic-key"
        data = {
            "model": "claude-3-5-sonnet-latest",
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_123",
                    "name": "record_judgments",
                    "input": {"criteria": expected_criteria},
                }
            ],
            "usage": {"input_tokens": 200, "output_tokens": 80},
        }
        return httpx2.Response(200, json=data, request=request)

    reply = await anthropic_direct_ask(
        Ask("k-anthropic", "judge prompt"),
        model="claude-3-5-sonnet-latest",
        url="https://api.anthropic.com/v1",
        api_key="anthropic-key",
        timeout=10.0,
        transport=MockTransport(handle),
    )

    assert reply.key == "k-anthropic"
    assert reply.tokens_out == 80
    assert reply.cost_usd is not None
    assert json.loads(reply.text) == {"criteria": expected_criteria}


@pytest.mark.anyio
async def test_anthropic_batch_submit_and_poll_and_results():
    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/v1/messages/batches" and request.method == "POST":
            return httpx2.Response(201, json={"id": "msgbatch_xyz"}, request=request)
        if request.url.path == "/v1/messages/batches/msgbatch_xyz":
            return httpx2.Response(
                200,
                json={
                    "id": "msgbatch_xyz",
                    "processing_status": "ended",
                    "request_counts": {"processing": 0, "succeeded": 2, "errored": 0, "canceled": 0, "expired": 0},
                },
                request=request,
            )
        if request.url.path == "/v1/messages/batches/msgbatch_xyz/results":
            item1 = {
                "custom_id": "ask-a",
                "result": {
                    "type": "succeeded",
                    "message": {
                        "model": "claude-3-5-haiku",
                        "content": [
                            {
                                "type": "tool_use",
                                "name": "record_judgments",
                                "input": {"criteria": [{"id": "c1", "verdict": "met", "evidence": "ok"}]},
                            }
                        ],
                        "usage": {"input_tokens": 100, "output_tokens": 30},
                    },
                },
            }
            item2 = {
                "custom_id": "ask-b",
                "result": {"type": "errored", "error": {"type": "invalid_request_error", "message": "bad prompt"}},
            }
            lines = [json.dumps(item1), json.dumps(item2)]
            return httpx2.Response(200, text="\n".join(lines) + "\n", request=request)
        return httpx2.Response(404, request=request)

    transport = MockTransport(handle)

    batch_id = await anthropic_batch_submit(
        [Ask("ask-a", "prompt a"), Ask("ask-b", "prompt b")],
        model="claude-3-5-haiku",
        url="https://api.anthropic.com/v1",
        api_key="ant-key",
        timeout=10.0,
        transport=transport,
    )
    assert batch_id == "msgbatch_xyz"

    status = await anthropic_batch_poll("msgbatch_xyz", "https://api.anthropic.com/v1", "ant-key", 10.0, transport=transport)
    assert status.is_done and status.is_successful
    assert status.total == 2 and status.completed == 2

    replies = await anthropic_batch_results("msgbatch_xyz", "claude-3-5-haiku", "https://api.anthropic.com/v1", "ant-key", 10.0, transport=transport)
    assert "ask-a" in replies
    assert replies["ask-a"].problem is None
    assert replies["ask-a"].tokens_out == 30
    assert replies["ask-a"].cost_usd is not None

    assert "ask-b" in replies
    assert replies["ask-b"].problem is not None
    assert "invalid_request_error" in replies["ask-b"].problem
