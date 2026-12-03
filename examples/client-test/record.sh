#!/usr/bin/env bash
# Records the outputs that the pages of "Single-Prompt Testing" show, into outputs/.
#
# These are LIVE runs: each one is a real session of `claude` or `codex` with its model, which uses
# your plan or your API credit (about a cent each with `--model haiku`). Run it from this folder, with
# `mcph[gateway]`, `mcp>=2`, `claude` and `codex` installed and signed in, and `python` on the PATH.
set -u
cd "$(dirname "$0")"
mkdir -p outputs traces

# record FILE COMMAND...: writes "$ COMMAND" and what it printed (standard output and error) to outputs/FILE.
# The folder of the repository is written as /path/to, so that the outputs are the same on every machine.
record() {
    local file="$1"; shift
    local shown="" arg
    for arg in "$@"; do
        case "$arg" in
            *" "*|*"?"*) shown="$shown \"$arg\"" ;;
            *) shown="$shown $arg" ;;
        esac
    done
    { echo "\$$shown"; "$@" 2>&1; } | sed "s|$(cd ../.. && pwd)|/path/to|g" | tee "outputs/$file"
}

record 1-cancel-order.txt mcph client-test --model haiku --prompt "Cancel order 1043 and tell me what happened."
# the trace of that run is kept, so that step 6 can be repeated without a client
trace=$(sed -n 's/^Trace [^(]*(\(.*\))$/\1/p' outputs/1-cancel-order.txt | head -1)
cp "$trace" traces/cancel-order.jsonl

record 2-max-turns.txt mcph client-test --model haiku --max-turns 1 --prompt "Look up order 1042 and order 1044, then compare them."
record 3-no-server-needed.txt mcph client-test --model haiku --prompt "What is the capital of France?"
record 4-codex.txt mcph client-test --runner codex --prompt "Where is order 1042, and has it shipped?"

# the gateway needs billing, the http server of examples/gateway
(cd ../gateway && exec python billing.py >/dev/null 2>&1) &
billing=$!
sleep 3
record 5-gateway-codex.txt mcph -c ../gateway/mcph.yaml client-test --runner codex --prompt "Where is order 7, and what does its invoice say?"
kill "$billing"

record 6-eval-the-trace.txt mcph eval suites/cancel.yaml --task cancel-order --trace traces/cancel-order.jsonl
