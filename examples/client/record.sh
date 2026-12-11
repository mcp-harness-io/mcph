#!/usr/bin/env bash
# Records the outputs that the pages "Recording & Relays", "Authentication Through the Proxy" (the part with
# a client of no token), "The Gateway" and "Inspecting Traces" show, into outputs/, and keeps the traces
# that "Inspecting Traces" prints in traces/.
#
# Nothing here calls a model. The script starts the servers it needs (docs-server on 8080 with the token
# s3cret, billing of the gateway example on 8081) and the proxies that listen (9000, 9100), and stops them
# at the end. Run it from this folder, with `mcph[gateway]` and `mcp>=2` installed and `python` and `jq` on
# the PATH. The traces of the runs are written next to the mcph.yaml that each run names (a `.mcph` folder
# that Git ignores); the ones the traces page prints are copied here.
set -u
cd "$(dirname "$0")"
mkdir -p outputs traces
root=$(cd ../.. && pwd)
pids=()
trap 'kill "${pids[@]}" 2>/dev/null' EXIT

# session FILE COMMAND...: writes each command (a line of shell) as "$ COMMAND", then what it printed (standard
# output and error), to outputs/FILE. The folder of the repository is written as /path/to.
session() {
    local file="$1"; shift
    (
        for command in "$@"; do
            echo "\$ $command"
            eval "$command" 2>&1
        done
    ) | sed "s|$root|/path/to|g" > "outputs/$file"
}

wait_for_port() { for _ in $(seq 100); do (exec 3<>/dev/tcp/127.0.0.1/"$1") 2>/dev/null && return; sleep 0.2; done; echo "nothing on $1" >&2; }

# keep_trace FILE OUTPUT: copies the trace that the run in outputs/OUTPUT recorded ("mcph proxy: recording to ...")
keep_trace() {
    local path; path=$(sed -n 's|^mcph proxy: recording to /path/to/||p' "outputs/$2" | head -1)
    cp "$root/$path" "traces/$1" && chmod 644 "traces/$1"
}

# proxy_log FILE LOG LINES: the command that started a proxy (in the background) and the lines of its log
proxy_log() { { echo "\$ $3"; sed -n "$4" "$2"; } | sed "s|$root|/path/to|g" > "outputs/$1"; }

(cd ../docs-server && DOCS_TOKEN=s3cret exec python server.py >/dev/null 2>&1) &
pids+=($!); last=$!
wait_for_port 8080

# --- Recording & Relays ---
session 1-proxy-stdio.txt "python client.py --call get_order '{\"order_id\": \"1042\"}' -- mcph -c ../orders-server/mcph.yaml proxy --target orders"
session 2-proxy-token-not-set.txt "DOCS_TOKEN=s3cret python client.py --call search_docs '{\"query\": \"mcph\"}' -- mcph -c ../docs-server/mcph.yaml proxy --target docs"
session 3-proxy-env-file.txt "python client.py --call search_docs '{\"query\": \"mcph\"}' -- mcph -c ../docs-server/env-file.yaml proxy --target docs"
session 4-proxy-server-down.txt "python client.py --call search_docs '{\"query\": \"mcph\"}' -- mcph -c ../docs-server/down.yaml proxy --target docs"
keep_trace down.jsonl 4-proxy-server-down.txt
session 5-proxy-token-rejected.txt "python client.py --call search_docs '{\"query\": \"mcph\"}' -- mcph -c ../docs-server/wrong-token.yaml proxy --target docs"

# over HTTP
log=$(mktemp); trap 'kill "${pids[@]}" 2>/dev/null; rm -f "$log"' EXIT
proxy="mcph -c ../docs-server/env-file.yaml proxy --target docs --transport http --port 9000"
$proxy > "$log" 2>&1 &
pids+=($!); last=$!
wait_for_port 9000
proxy_log 6-proxy-http-start.txt "$log" "$proxy" '1,$p'
session 7-proxy-http-client.txt "python client.py --call search_docs '{\"query\": \"mcph\"}' --url http://127.0.0.1:9000/mcp"
session 8-proxy-http-refused.txt \
    "curl -s -o /dev/null -w \"%{http_code}\\n\" -H \"Host: evil.example\" -X POST http://127.0.0.1:9000/mcp" \
    "curl -s -o /dev/null -w \"%{http_code}\\n\" -H \"Origin: http://evil.example\" -X POST http://127.0.0.1:9000/mcp"
proxy_log 9-proxy-http-log.txt "$log" "$proxy" '4,$p'
kill "$last"; wait "$last" 2>/dev/null

# without mcph.yaml
session 10-proxy-no-config.txt "python client.py --call get_order '{\"order_id\": \"1042\"}' --call cancelOrder '{\"order_id\": \"1043\"}' -- mcph proxy -- python ../orders-server/server.py"
keep_trace orders.jsonl 10-proxy-no-config.txt
{ sed -n 1p outputs/10-proxy-no-config.txt; sed -n 2p outputs/10-proxy-no-config.txt; } > outputs/10a-proxy-no-config-first-line.txt
{
    echo '$ mcph proxy -- /nonexistent/cmd'
    mcph proxy -- /nonexistent/cmd < /dev/null 2>&1
    code=$?
    echo '$ echo $?'
    echo "$code"
} | sed "s|$root|/path/to|g" > outputs/11-proxy-no-command.txt

# --- The Gateway --- (billing is not running yet)
session 12-gateway-billing-down.txt "python client.py -- mcph -c ../gateway/mcph.yaml proxy --gateway"
(cd ../gateway && exec python billing.py >/dev/null 2>&1) &
pids+=($!); last=$!
wait_for_port 8081
session 13-gateway.txt "python client.py --call billing_pay '{\"amount\": 5}' -- mcph -c ../gateway/mcph.yaml proxy --gateway"
keep_trace gateway.jsonl 13-gateway.txt
gateway="mcph -c ../gateway/mcph.yaml proxy --gateway --transport http --port 9100"
$gateway > "$log" 2>&1 &
pids+=($!); last=$!
wait_for_port 9100
proxy_log 14-gateway-http-start.txt "$log" "$gateway" '1,$p'
kill "$last"; wait "$last" 2>/dev/null
session 15-gateway-unknown-tool.txt "python client.py --call get_order '{\"order_id\": \"7\"}' -- mcph -c ../gateway/mcph.yaml proxy --gateway"
session 16-gateway-no-prefix.txt "python client.py --call get_order '{\"order_id\": \"7\"}' -- mcph -c ../gateway/mcph.yaml proxy --gateway --no-namespace-tools"

# --- Inspecting Traces ---
session 17-trace-redacted.txt \
    "python client.py --call get_order '{\"order_id\": \"1042\", \"api_key\": \"abc123\"}' -- mcph proxy --trace-out traces/redacted.jsonl -- python ../orders-server/server.py > /dev/null" \
    "grep -o '\"arguments\":{[^}]*}' traces/redacted.jsonl"
rm traces/redacted.jsonl
session 18-trace-not-redacted.txt \
    "python client.py --call get_order '{\"order_id\": \"1042\", \"api_key\": \"abc123\"}' -- mcph proxy --no-redact --trace-out traces/not-redacted.jsonl -- python ../orders-server/server.py > /dev/null" \
    "grep -o '\"arguments\":{[^}]*}' traces/not-redacted.jsonl"
rm traces/not-redacted.jsonl
python client.py --call get_order '{"order_id": "1042"}' --call get_order '{}' --call nope '{}' \
    -- mcph proxy --trace-out traces/errors.jsonl -- python ../orders-server/server.py > /dev/null 2>&1
chmod 644 traces/errors.jsonl

session 19-trace-print.txt "mcph trace print traces/orders.jsonl"
session 20-trace-print-errors.txt "mcph trace print traces/errors.jsonl"
session 21-trace-print-down.txt "mcph trace print traces/down.jsonl"
session 22-trace-print-junk.txt "mcph trace print traces/junk.jsonl"
session 23-trace-print-gateway.txt "mcph trace print traces/gateway.jsonl"
session 24-trace-jq.txt "jq -c 'select(.method == \"tools/call\") | [.seq, .payload.params.name]' traces/orders.jsonl"
