#!/usr/bin/env bash
# Records the outputs that the pages "Using Packs" and "Authoring Packs" show, into outputs/.
#
# Nothing here calls a model: the commands read the packs, start the example server, or check a
# recorded trace. Run it from this folder, with `mcph` and `mcp>=2` installed and `python` on the PATH.
set -u
cd "$(dirname "$0")"
mkdir -p outputs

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
    { echo "\$$shown"; "$@" 2>&1; } | sed "s|$(cd ../.. && pwd)|/path/to|g" > "outputs/$file"
}

TRACE=../client-test/traces/cancel-order.jsonl    # the recorded session of examples/client-test

record 1-pack-list.txt mcph pack list
record 2-doctor-rules.txt mcph doctor rules
record 3-doctor-run.txt mcph doctor run
record 4-pack-verify.txt mcph pack verify packs/acme
record 5-pack-verify-broken.txt mcph pack verify packs/broken
record 6-eval-without-judge.txt mcph eval run suites/hygiene.yaml --task cancel-order --trace "$TRACE" --no-judge
record 7-eval-needs-a-judge.txt mcph eval run suites/hygiene.yaml --task cancel-order --trace "$TRACE"
record 8-eval-a-rubric-no-pack-has.txt mcph eval run suites/typo.yaml --task cancel-order --trace "$TRACE" --no-judge
record 9-doctor-run-local.txt mcph -c local.yaml doctor run
