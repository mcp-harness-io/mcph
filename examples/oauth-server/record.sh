#!/usr/bin/env bash
# Records the outputs that the pages "Authentication & OAuth" and "Authentication Through the Proxy" show for
# this server, into outputs/.
#
# Nothing here calls a model. The script starts the server of this folder itself (port 8080, and again with
# ISSUER_WITHOUT_SLASH=1), signs in with `approve.sh` in place of a browser, keeps the login in a scratch
# directory (MCPH_STATE_DIR), and stops everything at the end. Run it from this folder, with
# `mcph[gateway]` installed and `python` on the PATH. The URL of the sign-in page is shortened in the outputs
# (its client id, state and code challenge are random).
set -u
cd "$(dirname "$0")"
mkdir -p outputs
export MCPH_STATE_DIR; MCPH_STATE_DIR=$(mktemp -d)
export BROWSER="$PWD/approve.sh %s"
server=""
trap 'stop_server; rm -rf "$MCPH_STATE_DIR"' EXIT

# session FILE COMMAND...: writes each command (a line of shell) as "$ COMMAND", then what it printed (standard
# output and error), to outputs/FILE. The folder of the repository is written as /path/to.
session() {
    local file="$1"; shift
    (
        for command in "$@"; do
            echo "\$ $command"
            eval "$command" 2>&1
        done
    ) | sed -e "s|$(cd ../.. && pwd)|/path/to|g" \
            -e 's|client_id=[^&]*&redirect_uri=[^&]*&.*&scope=|client_id=...\&redirect_uri=...\&scope=|' \
        > "outputs/$file"
}

start_server() {
    env "$@" python server.py >/dev/null 2>&1 &
    server=$!
    for _ in $(seq 100); do (exec 3<>/dev/tcp/127.0.0.1/8080) 2>/dev/null && return; sleep 0.2; done
    echo "the server did not start" >&2
}
stop_server() {
    [ -n "$server" ] && kill "$server" 2>/dev/null && wait "$server" 2>/dev/null
    server=""
}

start_server A=1

session 1-doctor-before-login.txt "mcph doctor run"
session 2-login.txt "mcph server auth login docs"
session 3-status-doctor.txt "mcph server auth status" "mcph doctor run"
session 4-logout.txt "mcph server auth logout docs" "mcph server auth logout docs" "mcph server auth status"

# --- the proxy in front of the server: a client that has no token (page "Authentication Through the Proxy") ---
# The demo client is `../client/client.py`. The proxy runs in the background; its standard error is what it
# would show in its own terminal, and the parts of it that a page shows are cut from the log.
log=$(mktemp)
proxy_pid=""
trap 'stop_server; [ -n "$proxy_pid" ] && kill "$proxy_pid" 2>/dev/null; rm -rf "$MCPH_STATE_DIR" "$log"' EXIT
mcph proxy --server docs --transport http --port 9000 > "$log" 2>&1 &
proxy_pid=$!
for _ in $(seq 100); do (exec 3<>/dev/tcp/127.0.0.1/9000) 2>/dev/null && break; sleep 0.2; done
logged=0   # the lines of the log that an output has shown already

# proxy_log FILE: the command that started the proxy, and what it has written to its standard error since the last one
proxy_log() {
    { echo '$ mcph proxy --server docs --transport http --port 9000'; sed -n "$((logged + 1)),\$p" "$log"; } \
        | sed "s|$(cd ../.. && pwd)|/path/to|g" > "outputs/$1"
    logged=$(wc -l < "$log")
}
client="python ../client/client.py --call search_docs '{\"query\": \"mcph\"}' --url http://127.0.0.1:9000/mcp"

# the client asks, and nobody has logged in: it is answered with what to do
eval "$client" >/dev/null 2>&1
proxy_log 10-proxy-not-logged-in.txt
head -4 outputs/10-proxy-not-logged-in.txt > outputs/10a-proxy-start.txt   # the part that a page shows on its own

mcph server auth login docs >/dev/null 2>&1       # in another terminal; the proxy keeps running
session 11-proxy-client.txt \
    "python ../client/client.py --call get_page '{\"page\": \"x\"}' --url http://127.0.0.1:8080/mcp" "$client"

# the token expires: the proxy renews it, and the client does not notice
session 12-proxy-renewal.txt "python tamper.py expire" "mcph server auth status" "$client" "mcph server auth status"

# the token expires and there is no refresh token: the client is told what to do
session 13-proxy-no-refresh.txt "python tamper.py expire --no-refresh-token" "mcph server auth status" "$client"
proxy_log 14-proxy-no-refresh-log.txt

# the user signs in again, in another terminal, and the proxy goes on
session 15-proxy-login-again.txt "mcph server auth login docs" "$client"
kill "$proxy_pid"; wait "$proxy_pid" 2>/dev/null; proxy_pid=""
mcph server auth logout docs >/dev/null 2>&1

# the token expires, and the server issued a refresh token: mcph renews it
mcph server auth login docs >/dev/null 2>&1
session 5-refresh.txt "mcph server auth status" "python tamper.py expire" "mcph server auth status" \
    "mcph doctor run" "mcph server auth status"

# the token expires, and there is no refresh token to renew it with
mcph server auth login docs >/dev/null 2>&1
session 6-no-refresh.txt "python tamper.py expire --no-refresh-token" "mcph server auth status" "mcph doctor run"
mcph server auth logout docs >/dev/null 2>&1

# a server that announces its issuer with a trailing slash that its own metadata does not have
stop_server
start_server ISSUER_WITHOUT_SLASH=1
session 7-issuer-doctor.txt "mcph doctor run"
session 8-issuer-login-fails.txt "mcph server auth login docs"
session 9-issuer-login-ok.txt "mcph -c slash.yaml server auth login docs"
