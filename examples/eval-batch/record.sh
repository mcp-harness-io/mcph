#!/bin/bash
set -euo pipefail

# Record outputs of evaluation runs comparing Direct vs. Batch API judging.
cd "$(dirname "$0")"

record() {
    local target="outputs/$1"
    shift
    echo "$ $*" > "$target"
    "$@" >> "$target" 2>&1 || true
}

echo "Recording 1-eval-haiku-direct.txt..."
record 1-eval-haiku-direct.txt uv run mcph eval --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge haiku-direct --no-cache

echo "Recording 2-eval-haiku-batch.txt (50% token cost discount)..."
record 2-eval-haiku-batch.txt uv run mcph eval --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge haiku-batch --no-cache

echo "Recording 3-eval-gemini-direct.txt..."
record 3-eval-gemini-direct.txt uv run mcph eval --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge gemini-direct --no-cache

echo "Recording 4-eval-gemini-batch.txt (50% token cost discount)..."
record 4-eval-gemini-batch.txt uv run mcph eval --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge gemini-batch --no-cache

echo "Recording 5-eval-gemini-consensus.txt (3-sample consensus)..."
record 5-eval-gemini-consensus.txt uv run mcph eval --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge gemini-consensus --no-cache

echo "Recording 6-eval-ollama-judge.txt (local Ollama)..."
record 6-eval-ollama-judge.txt uv run mcph eval --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge ollama-judge --no-cache

echo "All outputs recorded successfully in outputs/"
