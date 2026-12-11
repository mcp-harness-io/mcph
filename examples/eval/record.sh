#!/usr/bin/env bash
# Records the outputs that the pages of "Evals" show, into outputs/ and reports/.
#
# These are LIVE runs: a real session of `claude` (with `--model haiku`) and one of `codex` (with the
# small model `gpt-6-luna`), and a judge, `claude` with haiku. About ten runs, a few cents all in all, on
# your plan or your API credit. Run it from this folder, with `mcph[gateway]`, `mcp>=2`, `claude` and
# `codex` installed and signed in, and `python` on the PATH. The last commands read the files that the
# first ones wrote, and ask nothing of a model except the judge of step 5.
set -u
cd "$(dirname "$0")"
mkdir -p outputs reports traces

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

# 1. the suite `orders`, in the cell haiku/orders: 2 tasks x 2 repeats; the report is the BASE of the diff
record 1-eval-orders.txt mcph eval run orders --report reports/base.json
# the trace of one run is kept, so that the next steps can be repeated without an agent
trace=$(sed -n 's/^Checks of \(.*cancel-an-order-r1\.jsonl\) .*/\1/p' outputs/1-eval-orders.txt | head -1)
cp "$trace" traces/cancel-an-order.jsonl
chmod 644 traces/cancel-an-order.jsonl

# 2. the same task by two agents, a matrix of claude and codex
record 2-eval-compare.txt mcph eval run orders-compare --task where-is-my-order

# 3. the same suite after a "change": the server of broken-server.py cannot look an order up; the HEAD of the diff
record 3-eval-broken-server.txt mcph -c broken.yaml eval run orders --report reports/head.json

# 4. and 5. a recorded trace against the suite, with no judge and with the judge
record 4-eval-trace-no-judge.txt mcph eval run suites/orders.yaml --task cancel-an-order --trace traces/cancel-an-order.jsonl --no-judge
record 5-eval-trace-judged.txt mcph eval run suites/orders.yaml --task cancel-an-order --trace traces/cancel-an-order.jsonl

# 6. the report as a file
record 6-report-print.txt mcph report print reports/base.json

# 7. to 9. two reports compared
record 7-report-diff.txt mcph report diff reports/base.json reports/head.json
record 8-report-diff-fail.txt mcph report diff reports/base.json reports/head.json --fail-on-regression --score-drop 0.2
record 9-report-diff-markdown.txt mcph report diff reports/base.json reports/head.json --markdown

# The long outputs are shown in parts on the pages. The parts are cut from the same text, not from another
# run: the command line of the output, then the lines that are wanted.
# excerpt NEW FULL AWK-PROGRAM: the first line of FULL, then what the program prints of the others.
excerpt() {
    { head -1 "outputs/$2"; sed 1d "outputs/$2" | awk "$3"; } > "outputs/$1"
}
progress='/^mcph eval:/'                                              # what goes to the standard error
oneblock='/^Checks of/ {on=1} on {print} on && /checks (failed|passed)/ {exit}'   # the first run, written out
grids='/^Results of each task/ {on=1} on {print}'                    # from the grids to the end
compare='/^mcph eval: [0-9]+ runs/ {print} /^Results of each task/ {on=1} on {print}'

excerpt 1a-eval-orders-progress.txt 1-eval-orders.txt "$progress"
excerpt 1b-eval-orders-one-run.txt 1-eval-orders.txt "$oneblock"
excerpt 1c-eval-orders-grids.txt 1-eval-orders.txt "$grids"
excerpt 2a-eval-compare-grids.txt 2-eval-compare.txt "$compare"
excerpt 3a-eval-broken-server-grids.txt 3-eval-broken-server.txt "$grids"
excerpt 6a-report-print-one-run.txt 6-report-print.txt "$oneblock"
excerpt 6b-report-print-grids.txt 6-report-print.txt "$grids"
