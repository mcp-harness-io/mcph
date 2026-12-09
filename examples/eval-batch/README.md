# eval-batch

This example demonstrates how to evaluate MCP servers and score agent rubrics using **HTTP API judges** and **provider Batch APIs** (such as **LiteLLM proxy** endpoints and local **Ollama** models) instead of local CLI subprocesses.

```bash
pip install mcph "mcp>=2"
cd examples/eval-batch

# 1. Run eval trace against Gemini 3.7 Flash via LiteLLM proxy
mcph eval --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge gemini-batch-judge --no-cache

# 2. Run eval trace with 3-sample consensus voting (samples: 3, concurrency: 3)
mcph eval --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge gemini-consensus --no-cache

# 3. Run eval trace with Claude Haiku via LiteLLM proxy
mcph eval --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge haiku-litellm --no-cache

# 4. Run eval trace against local Ollama (no API key needed)
mcph eval --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge ollama-judge --no-cache
```

---

## Configuration (`mcph.yaml`)

```yaml
# yaml-language-server: $schema=https://mcp-harness-io.github.io/mcph/latest/schemas/mcph.schema.json
extends:
  - builtin:core

servers:
  - name: orders
    transport: stdio
    command: python
    args: ["../orders-server/server.py"]

agents:
  # LiteLLM Proxy Judges
  gemini-batch-judge:
    preset: openai
    url: http://localhost:4000/v1
    api_key: ${LITELLM_MASTER_KEY}
    model: gemini-3.7-flash-batch

  gemini-consensus:
    preset: openai
    url: http://localhost:4000/v1
    api_key: ${LITELLM_MASTER_KEY}
    model: gemini-3.7-flash-batch
    samples: 3
    concurrency: 3

  haiku-litellm:
    preset: openai
    url: http://localhost:4000/v1
    api_key: ${LITELLM_MASTER_KEY}
    model: claude-haiku-4-5

  # Local Ollama Judge (no API key required)
  ollama-judge:
    preset: ollama
    model: llama3.2:3b

eval:
  judge: gemini-batch-judge
  suites:
    - name: orders
      path: suites/orders.yaml
      target: orders
```

---

## Files

| File | Description |
|---|---|
| `mcph.yaml` | The MCP Harness configuration defining the `orders` server and HTTP API judges. |
| `suites/orders.yaml` | Evaluation suite defining tasks and the `order-handling` rubric. |
| `traces/cancel-an-order.jsonl` | Captured session trace used for offline rubric evaluation. |
| `outputs/` | Real console outputs recorded from live evaluation runs. |
| `record.sh` | Shell script that re-runs and records all outputs in `outputs/`. |
