#!/usr/bin/env bash
# Records the outputs that the pages show for this server, into outputs/: what `doctor` says about each way
# of getting the bearer token right or wrong, and the outputs of the proxy pages that use this server.
#
# Nothing here calls a model. The script starts the server itself (`DOCS_TOKEN=s3cret python server.py`, on
# port 8080) and stops it at the end. Run it from this folder, with `mcph` and `mcp>=2` installed and `python`
# on the PATH.
set -u
cd "$(dirname "$0")"
mkdir -p outputs
unset DOCS_TOKEN

record() {
    local file="$1"; shift
    local shown="" arg
    for arg in "$@"; do
        case "$arg" in
            *" "*|*"?"*) shown="$shown \"$arg\"" ;;
            *) shown="$shown $arg" ;;
        esac
    done
    { echo "\$$shown"; "$@" 2>&1; } | sed "s|$(cd ../.. && pwd)|/path/to|g" > "outputs/$file"
}

# session FILE COMMAND...: like record, for commands that are lines of shell (`DOCS_TOKEN=s3cret mcph ...`).
session() {
    local file="$1"; shift
    (
        for command in "$@"; do
            echo "\$ $command"
            eval "$command" 2>&1
        done
    ) | sed "s|$(cd ../.. && pwd)|/path/to|g" > "outputs/$file"
}

DOCS_TOKEN=s3cret python server.py >/dev/null 2>&1 &
server=$!
trap 'kill "$server" 2>/dev/null' EXIT
for _ in $(seq 100); do (exec 3<>/dev/tcp/127.0.0.1/8080) 2>/dev/null && break; sleep 0.2; done

session 1-doctor-token.txt "DOCS_TOKEN=s3cret mcph doctor run"
session 2-doctor-token-rejected.txt "DOCS_TOKEN=nope mcph doctor run"
record 3-doctor-without-auth.txt mcph -c without-auth.yaml doctor run
record 4-doctor-token-not-set.txt mcph doctor run
record 5-doctor-env-file.txt mcph -c env-file.yaml doctor run
session 6-doctor-rules-off.txt "DOCS_TOKEN=s3cret mcph -c rules-off.yaml doctor run"
