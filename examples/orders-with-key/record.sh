#!/usr/bin/env bash
# Records the outputs that the page "Environment & Secrets" shows, into outputs/.
#
# Nothing here calls a model. Several outputs need a `.env` file of one kind or another: this script writes
# it, and removes it at the end (the repository has only `.env.example`, since a real `.env` stays out of Git).
# Run it from this folder, with `mcph` and `mcp>=2` installed and `python` on the PATH.
set -u
cd "$(dirname "$0")"
mkdir -p outputs
unset API_KEY LOG_LEVEL
trap 'rm -f .env' EXIT
rm -f .env

# session FILE COMMAND...: writes each command (a line of shell) as "$ COMMAND", then what it printed (standard
# output and error), to outputs/FILE. The commands share one subshell, so an `export` holds for the next one.
# The folder of the repository is written as /path/to, so that the outputs are the same on every machine.
session() {
    local file="$1"; shift
    (
        for command in "$@"; do
            echo "\$ $command"
            eval "$command" 2>&1
        done
    ) | sed "s|$(cd ../.. && pwd)|/path/to|g" > "outputs/$file"
}

session 1-exported-is-not-enough.txt "export API_KEY=abc123" "mcph -c no-env.yaml doctor run"
session 2-env.txt "API_KEY=abc123 mcph -c env.yaml doctor run"
session 3-env-not-set.txt "mcph -c env.yaml doctor run"

session 4-dotenv-missing.txt "mcph -c dotenv.yaml doctor run"

# a .env with the wrong key: the environment wins over the file
echo "API_KEY=wrong" > .env
session 5-precedence.txt "mcph -c precedence.yaml doctor run" "API_KEY=abc123 mcph -c precedence.yaml doctor run"
# a .env that does not have the variable either
echo "LOG_LEVEL=DEBUG" > .env
session 6-precedence-neither.txt "mcph -c precedence.yaml doctor run"
# a plain value in `env` wins over the file
echo "API_KEY=wrong" > .env
session 7-precedence-env.txt "mcph -c precedence-env.yaml doctor run"
rm -f .env
