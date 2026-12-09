#!/bin/bash
set -euo pipefail

# Record outputs of evaluation runs with LiteLLM proxy and local Ollama judges.
cd "$(dirname "$0")"

record() {
    local target="outputs/$1"
    shift
    echo "$ $*" > "$target"
    "$@" >> "$target" 2>&1 || true
}

echo "Recording 1-eval-gemini-batch-judge.txt..."
record 1-eval-gemini-batch-judge.txt uv run mcph eval --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge gemini-batch-judge --no-cache

echo "Recording 2-eval-gemini-consensus.txt..."
record 2-eval-gemini-consensus.txt uv run mcph eval --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge gemini-consensus --no-cache

echo "Recording 3-eval-haiku-litellm.txt..."
record 3-eval-haiku-litellm.txt uv run mcph eval --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge haiku-litellm --no-cache

echo "Recording 4-eval-ollama-judge.txt..."
record 4-eval-ollama-judge.txt uv run mcph eval --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge ollama-judge --no-cache

echo "All outputs recorded successfully in outputs/"
