# eval-batch

This example demonstrates how to evaluate MCP servers and score agent rubrics using **HTTP API judges** and **provider Batch APIs** (such as **LiteLLM proxy** endpoints and local **Ollama** models) instead of local CLI subprocesses.

It provides real-world evidence of the **50% cost savings** achieved when evaluating rubrics with Batch APIs compared to direct interactive APIs.

```bash
pip install mcph "mcp>=2"
cd examples/eval-batch

# 1. Direct API judging (Standard rate: $0.0002)
mcph eval --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge gemini-direct --no-cache

# 2. Batch API judging (50% token cost discount: $0.0001)
mcph eval --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge gemini-batch --no-cache

# 3. Multi-sample consensus voting (3x Batch: $0.0002)
mcph eval --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge gemini-consensus --no-cache

# 4. Direct Claude Haiku evaluation ($0.0015)
mcph eval --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge haiku-direct --no-cache

# 5. Local Ollama evaluation (zero API cost: $0.0000)
mcph eval --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge ollama-judge --no-cache
```

---

## Direct vs. Batch API Cost Comparison

Rubric evaluations execute single-turn prompts against captured session traces. Using provider Batch APIs (`batch: true` or `-batch` model modes) halves token pricing across all evaluations:

| Judge Mode | Model | Execution Mode | Cost per Judgment | Output File |
|---|---|---|---|---|
| **Direct API** | `gemini-3.7-flash` | Synchronous `/v1/chat/completions` | **$0.0002** | [`1-eval-gemini-direct.txt`](outputs/1-eval-gemini-direct.txt) |
| **Batch API (50% off)** | `gemini-3.7-flash-batch` | Asynchronous Batch API mode | **$0.0001** | [`2-eval-gemini-batch.txt`](outputs/2-eval-gemini-batch.txt) |
| **Consensus Voting (3x)** | `gemini-3.7-flash-batch` | 3 samples concurrent | **$0.0002** | [`3-eval-gemini-consensus.txt`](outputs/3-eval-gemini-consensus.txt) |
| **Direct API** | `claude-haiku-4-5` | Synchronous `/v1/chat/completions` | **$0.0015** | [`4-eval-haiku-direct.txt`](outputs/4-eval-haiku-direct.txt) |
| **Local Model** | `llama3.2:3b` (Ollama) | Local HTTP (`http://localhost:11434/v1`) | **$0.0000** | [`5-eval-ollama-judge.txt`](outputs/5-eval-ollama-judge.txt) |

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
  # 1. Gemini 3.7 Flash Direct API (standard interactive rate: $0.0002)
  gemini-direct:
    preset: openai
    url: http://localhost:4000/v1
    api_key: ${LITELLM_MASTER_KEY}
    model: gemini-3.7-flash

  # 2. Gemini 3.7 Flash Batch API (50% cost discount: $0.0001)
  gemini-batch:
    preset: openai
    url: http://localhost:4000/v1
    api_key: ${LITELLM_MASTER_KEY}
    model: gemini-3.7-flash-batch

  # 3. Gemini 3-sample consensus voting (3x batch: $0.0002)
  gemini-consensus:
    preset: openai
    url: http://localhost:4000/v1
    api_key: ${LITELLM_MASTER_KEY}
    model: gemini-3.7-flash-batch
    samples: 3
    concurrency: 3

  # 4. Claude Haiku Direct API ($0.0015)
  haiku-direct:
    preset: openai
    url: http://localhost:4000/v1
    api_key: ${LITELLM_MASTER_KEY}
    model: claude-haiku-4-5

  # 5. Local Ollama (zero API cost: $0.0000)
  ollama-judge:
    preset: ollama
    model: llama3.2:3b

eval:
  judge: gemini-batch
  suites:
    - name: orders
      path: suites/orders.yaml
      target: orders
```

---

## LiteLLM Proxy Configuration Reference

For proxying batch models through a local or enterprise LiteLLM gateway, configure `config.yaml` as follows:

```yaml title="litellm config.yaml"
model_list:
  - model_name: gemini-3.7-flash
    litellm_params:
      model: vertex_ai/gemini-3.7-flash
      vertex_project: os.environ/ANTHROPIC_VERTEX_PROJECT_ID
      vertex_location: global

  - model_name: gemini-3.7-flash-batch
    litellm_params:
      model: vertex_ai/gemini-3.7-flash
      vertex_project: os.environ/ANTHROPIC_VERTEX_PROJECT_ID
      vertex_location: global
      mode: batch

  - model_name: claude-haiku-4-5
    litellm_params:
      model: vertex_ai/claude-haiku-4-5
      vertex_project: os.environ/ANTHROPIC_VERTEX_PROJECT_ID
      vertex_location: global
```

---

## Recorded Outputs

All console outputs in `outputs/` are generated directly by [`record.sh`](record.sh):

* [`1-eval-gemini-direct.txt`](outputs/1-eval-gemini-direct.txt): Direct Gemini 3.7 Flash evaluation ($0.0002).
* [`2-eval-gemini-batch.txt`](outputs/2-eval-gemini-batch.txt): Gemini 3.7 Flash Batch evaluation (**$0.0001, 50% discount**).
* [`3-eval-gemini-consensus.txt`](outputs/3-eval-gemini-consensus.txt): 3-sample consensus voting ($0.0002).
* [`4-eval-haiku-direct.txt`](outputs/4-eval-haiku-direct.txt): Direct Claude Haiku evaluation ($0.0015).
* [`5-eval-ollama-judge.txt`](outputs/5-eval-ollama-judge.txt): Local Ollama evaluation with automatic retry recovery ($0.0000).
