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

echo "Recording 1-eval-gemini-direct.txt (Standard Direct API: \$0.0002)..."
record 1-eval-gemini-direct.txt uv run mcph eval run --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge gemini-direct --no-cache

echo "Recording 2-eval-gemini-batch.txt (50% Batch Discount: \$0.0001)..."
record 2-eval-gemini-batch.txt uv run mcph eval run --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge gemini-batch --no-cache

echo "Recording 3-eval-gemini-consensus.txt (3-sample Consensus: \$0.0003)..."
record 3-eval-gemini-consensus.txt uv run mcph eval run --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge gemini-consensus --no-cache

echo "Recording 4-eval-haiku-direct.txt (Direct Claude Haiku: \$0.0015)..."
record 4-eval-haiku-direct.txt uv run mcph eval run --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge haiku-direct --no-cache

echo "Recording 5-eval-ollama-judge.txt (Local Ollama: \$0.0000)..."
record 5-eval-ollama-judge.txt uv run mcph eval run --trace traces/cancel-an-order.jsonl --task cancel-an-order orders --judge ollama-judge --no-cache

echo "All outputs recorded successfully in outputs/"
