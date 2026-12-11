# CLI Reference

Every command and option of `mcph`. `mcph --help` (or `mcph -h`), and `--help` after any command, print the same from the installed version.

```console
$ mcph --help
 Usage: mcph [OPTIONS] COMMAND [ARGS]...
 MCP Harness (0.8.0) — diagnostics, real-client proxy, and scored agent evals for MCP servers.
╭─ Options ────────────────────────────────────────────────────────────────────────────────────╮
│ --config              -c      <path>  Path to the mcph.yaml config file (default:            │
│                                       ./mcph.yaml).                                          │
│ --version                     <bool>  Show the version and exit.                             │
│ --install-completion          <bool>  Install completion for the current shell.              │
│ --show-completion             <bool>  Show completion for the current shell, to copy it or   │
│                                       customize the installation.                            │
│ --help                -h      <bool>  Show this message and exit.                            │
╰──────────────────────────────────────────────────────────────────────────────────────────────╯
╭─ Commands ───────────────────────────────────────────────────────────────────────────────────╮
│ init         Write a starter mcph.yaml into DIRECTORY.                                       │
│ doctor       Check the MCP servers in mcph.yaml.                                             │
│ pack         Inspect and check the packs that add rules and rubrics.                         │
│ server       Work with the servers of mcph.yaml.                                             │
│ proxy        Record the traffic between an MCP client and a server.                          │
│ trace        Look at the traces that `mcph proxy` records.                                   │
│ eval         Run eval suites or check traces against suite expectations.                     │
│ agent        Test and inspect AI agents against MCP servers.                                 │
│ report       Work with the run reports that `mcph eval` writes.                              │
╰──────────────────────────────────────────────────────────────────────────────────────────────╯
```

## All commands

| Command | What it does |
|---|---|
| [`mcph init`](#mcph-init) | Writes a starter `mcph.yaml`. |
| [`mcph doctor run`](#mcph-doctor-run) | Checks the servers of `mcph.yaml` against the rules. |
| [`mcph doctor rules`](#mcph-doctor-rules) | Lists the rules and their severity. |
| [`mcph pack list`](#mcph-pack-list) | Lists the packs and what they define. |
| [`mcph pack verify`](#mcph-pack-verify) | Checks a pack directory. |
| [`mcph server login`](#mcph-server-login) | Signs in to an OAuth server through the browser. |
| [`mcph server status`](#mcph-server-status) | Shows who is signed in. |
| [`mcph server logout`](#mcph-server-logout) | Deletes the stored token of a server. |
| [`mcph server inspect`](#mcph-server-inspect) | Inspects a server, its tools, parameter schemas, and estimated token footprint. |
| [`mcph proxy`](#mcph-proxy) | Records the traffic between a client and a server, or serves every server behind one endpoint. |
| [`mcph trace print`](#mcph-trace-print) | Prints a recorded trace in plain words. |
| [`mcph trace check`](#mcph-trace-check) | Validates recorded traces for schema, protocol, lifecycle, and integrity rules. |
| [`mcph eval run`](#mcph-eval-run) | Runs tasks with an agent and checks the sessions, or checks recorded traces. |
| [`mcph agent test`](#mcph-agent-test) | Runs one prompt with an agent against a server. |
| [`mcph report print`](#mcph-report-print) | Prints a run report. |
| [`mcph report diff`](#mcph-report-diff) | Compares two run reports. |
| [`mcph report judge`](#mcph-report-judge) | Collects pending batch judgments and finalizes a report. |

## Global options

| Option | What it does |
|---|---|
| `-c`, `--config PATH` | The config file (default: `./mcph.yaml`). It can be passed anywhere on the command line: `mcph -c other.yaml eval run` or `mcph eval run -c other.yaml`. `mcph init` writes `DIRECTORY/mcph.yaml` and ignores it. |
| `--version` | Shows the version and exits. |
| `--install-completion` | Installs completion for the current shell. |
| `--show-completion` | Shows the completion script, to copy it or customize the installation. |
| `-h`, `--help` | Shows the help of the command and exits. |

`doctor`, `pack`, `server`, `trace`, `eval`, `agent` and `report` are groups of commands. On their own they are an error, with exit code `2`, so a script that calls one by mistake fails instead of passing without checking anything.

## Exit codes

The same three numbers mean the same thing in most commands: `0` is success, `1` is a finding (a check failed, a server failed), `2` is that the command could not run (a bad config, a file that cannot be read, an unknown name, a bad option). Each command below says exactly when.

---

### `mcph init`

```
mcph init [OPTIONS] [DIRECTORY]
```

Writes a starter `mcph.yaml` into `DIRECTORY` (default: the current directory, created if needed). It extends `builtin:core` unless `--extend` says otherwise, and never overwrites an existing file unless you pass `--force`. Exits with `1` if nothing was written. See [Configuration & Auth](configuration.md#mcph-init).

| Option | What it does |
|---|---|
| `--template minimal\|multi-server\|oauth` | Which starter to write (default: `minimal`). |
| `--extend SOURCE` | A pack whose rules to use: a directory, or `builtin:<name>`. Repeat for several. Replaces the default `builtin:core`. |
| `--server-cmd TEXT` | The command that starts the `stdio` server, such as `"uv run python src/server.py"`. |
| `--force` | Overwrites an existing `mcph.yaml`. |

### `mcph doctor run`

```
mcph doctor run [OPTIONS]
```

Starts each `stdio` server and connects to each `http` server (which must already be running), completes the handshake, lists the tools, and checks what each server exposes against the rules of the packs under `extends`. Without a pack there is no rule. See the [quick start](../index.md#quick-start).

| Option | What it does |
|---|---|
| `--timeout SECONDS` | How long each server may take to start and answer, at least `0.1` (default: `30`). |
| `--strict` | Also fails on warnings (exit `1`), for CI. |
| `-p`, `--profile` | Shows estimated token budget breakdown for tools on each server. |

Each rule is listed under its server: `OK` ran and found nothing, `WARN` or `ERROR` found a problem, `OFF` is switched off in `mcph.yaml`, `SKIP` could not run or was not needed (skipped rules with the same reason share a line).

| Exit code | When |
|---|---|
| `0` | Every server is OK (warnings allowed). |
| `1` | A server failed, or, with `--strict`, there are warnings. |
| `2` | `mcph.yaml` is invalid or missing. |

### `mcph doctor rules`

```
mcph doctor rules
```

Lists the rules of the packs under `extends` with their severity: the default, or what `doctor.rules` in `mcph.yaml` made of it (the default is shown next to a changed one). It starts no server. Without a `mcph.yaml` in the current directory no pack is loaded, so there is no rule.

```console
--8<-- "examples/orders-server/outputs/6-doctor-rules.txt"
```

### `mcph server login`

```
mcph server login [OPTIONS] SERVER
```

Signs in to an OAuth server (`auth: {type: oauth}`) through the browser and stores its token in a file that only you can read. `mcph doctor run` uses it. If the server issues a refresh token, `mcph` keeps it too and renews the token with it when it expires; otherwise run this again then.

| Argument or option | What it does |
|---|---|
| `SERVER` | The name of the server in `mcph.yaml`. Required. |
| `--timeout SECONDS` | How long to wait for the sign-in in the browser to finish, at least `1` (default: `300`). |

Exits with `1` if the sign-in fails, and with `2` for a server that is unknown or does not use OAuth.

### `mcph server status`

```
mcph server status [SERVER]
```

Shows which OAuth servers are signed in, when each token expires and whether a refresh token is kept. `SERVER` limits it to one (default: every OAuth server). Without an OAuth server it says so and exits with `0`; an unknown name exits with `2`.

### `mcph server logout`

```
mcph server logout SERVER
```

Deletes the stored token of an OAuth server. `SERVER` is required.

### `mcph server inspect`

```
mcph server inspect [OPTIONS] SERVER
```

Inspects an MCP server (or `gateway` for all servers), connecting to it, listing its exposed tools, their parameter schemas, annotations, and estimated token footprint.

| Argument or option | What it does |
|---|---|
| `SERVER` | The name of the server in `mcph.yaml` (or `gateway`). Required. |
| `-p`, `--profile` | Shows estimated token weight breakdown for tools and schemas. |
| `--json` | Outputs server inspection details and schemas as JSON. |
| `--schema` | Outputs only the input JSON schemas of the tools. |
| `--timeout SECONDS` | Seconds to wait for the server to start and answer, at least `0.1` (default: `30`). |

Exits with `0` on success, `1` if the server fails to start or respond, and `2` if `mcph.yaml` is invalid or `SERVER` is unknown.

### `mcph pack list`

```
mcph pack list
```

Lists the packs under `extends` with the rules and rubrics each one defines. Without a `mcph.yaml` in the current directory no pack is loaded.

```console
--8<-- "examples/orders-server/outputs/9-pack-list.txt"
```

### `mcph pack verify`

```
mcph pack verify [PATH]
```

Checks a pack: its manifest, its rule files and the rules they define, and its rubric files. `PATH` is the directory of the pack, the one with `mcph-pack.yaml` (default: `.`). It lists every problem. **It imports the rule files, so it runs the Python of the pack**; the rubric files are only read. Exits with `1` if the pack has problems, and with `2` if `PATH` is not a directory.

### `mcph proxy`

```
mcph proxy [OPTIONS] [-- COMMAND...]
```

Records the traffic between an MCP client and a server into one trace, and runs until `SIGINT` or `SIGTERM`. Give the server as a command after `--` (a `stdio` server, passed on byte for byte), or name a server of `mcph.yaml` with `--target`, or serve every server at once with `--target gateway` (or `--gateway`).

```console
$ mcph proxy -- uv run python src/server.py
$ mcph -c /path/to/mcph.yaml proxy --target docs
$ mcph proxy --target docs --transport http --port 8081
$ mcph -c mcph.yaml proxy --target gateway
```

| Option | What it does |
|---|---|
| `-- COMMAND...` | The command that starts the `stdio` server. |
| `--target NAME` | A server of `mcph.yaml` to proxy, or `gateway` for all of them, instead of a command: a `stdio` server runs with its environment, an `http` server is reached with its `auth`. |
| `--gateway` | Serves every server of `mcph.yaml` behind one endpoint (alias for `--target gateway`). The names of tools and prompts get the name of their server in front (`orders_get_order`). Needs the `gateway` extra: `pip install 'mcph[gateway]'`. |
| `--namespace-tools` / `--no-namespace-tools` | With `--gateway` or `--target gateway`: put the server's name in front of tools and prompts (the default), or leave the names as the servers have them, so that collisions can be tried: the first server of `mcph.yaml` wins. |
| `--transport stdio\|http` | How the client reaches the proxy: on the standard input and output (`stdio`, the default), or by URL over Streamable HTTP (`http`, for a server of `mcph.yaml` with `transport: http`, or for the gateway). |
| `--host HOST` | With `--transport http`: the address to listen on (default: `127.0.0.1`). Only a loopback address, unless `--allow-remote` is given. |
| `--port N` | With `--transport http`: the port (default: `8080`). `0` picks a free one; the URL is printed, and written to `--ready-file`. |
| `--path PATH` | With `--transport http`: the URL path of the endpoint (default: `/mcp`). |
| `--ready-file FILE` | With `--transport http`: a file that gets the URL once the proxy accepts connections, for a program that starts the proxy and has to wait for it. |
| `--allow-remote` | With `--transport http`: allows a `--host` that is not a loopback address. The proxy sends your login of the server, so anyone who can reach it can use it. |
| `--trace-out FILE` | Where to write the trace (default: `.mcph/traces/<session>.jsonl` next to `mcph.yaml`, or in the current directory). |
| `--no-redact` | Does not hide secrets in the trace. |

With `stdio`, only the server's output goes to the standard output. A `stdio` server's standard error is the proxy's, signals are passed on to it, and the proxy exits with its exit code.

### `mcph trace print`

```
mcph trace print FILE
```

Prints what a trace says, in plain words: the session (how it ended, the servers, the client), the tools the client was offered, every tool call with its arguments, how it ended and how long it took, and what went wrong (error answers, requests that were never answered, frames that are not JSON-RPC). A tool is named `server.tool`; behind a gateway the name the client used is shown next to it. `FILE` is a trace that `mcph proxy` wrote, a `.jsonl` file.

Exits with `0` when the trace could be read (the problems it lists do not change that), and with `1` when it could not. A file that does not exist exits with `2`.

### `mcph trace check`

```
mcph trace check [OPTIONS] FILES...
```

Validates one or more trace files for schema conformance, JSON-RPC protocol pairing, session lifecycle, tool argument schemas, and integrity rules.

| Option | What it does |
|---|---|
| `FILES...` | One or more trace files (`.jsonl`) to validate. **Required.** |
| `--strict` | Fails (exit `1`) if any tool call returned an error (`isError: true`) or request timed out. |
| `--format FORMAT` | Output format: `text` (default) or `json`. |

| Exit code | When |
|---|---|
| `0` | All traces passed validation. |
| `1` | At least one trace failed validation or was corrupted. |
| `2` | Bad options, missing file, or a directory was given. |

### `mcph agent test`

```
mcph agent test --prompt TEXT [OPTIONS]
```

Runs one prompt with an agent against a server of `mcph.yaml`, or the gateway. It is `mcph eval run` for one task that is part of no suite: the agent runs in a sandbox, in an empty directory, with the server under test and nothing else, not your own MCP servers. It starts `mcph proxy` itself, so the session is recorded to `.mcph/traces/`, and shows the answer in full, the tools it was offered and the calls it made, and the session checks that failed. The progress goes to the standard error, the result to the standard output.

| Option | What it does |
|---|---|
| `--prompt TEXT` | What to ask the agent. **Required.** |
| `--agent NAME` | The agent: a named agent from `agents:` in `mcph.yaml`, or a preset (`claude` or `codex`, default: `claude`). |
| `--model NAME` | The model, as the agent names it (default: the agent's own choice). |
| `--target NAME` | The server of `mcph.yaml` to give the agent, or `gateway` for all of them (default: the only server, or the gateway when there are several). |
| `--timeout SECONDS` | How long the agent may take (default: `120`). |
| `--max-turns N` | Only for `claude`: the turns it may take (default: `10`). |
| `--max-budget-usd X` | Only for `claude`: what the run may cost, in dollars (default: `1`). |

| Exit code | When |
|---|---|
| `0` | No check failed. |
| `1` | A check failed. |
| `2` | It could not run: no `--prompt`, a `mcph.yaml` that cannot be read, an unknown agent or target, an agent that is not installed or cannot be started, one that breaks the sandbox, or a limit that does not fit the agent. |

### `mcph eval run`

```
mcph eval run [OPTIONS] [SUITE...]
```

Runs the tasks of the suites that `eval.suites` of `mcph.yaml` names (all of them when none is named) with an agent, one after the other, in every cell of the matrix of agents, models and targets that each suite defines, as many times as the suite or the task says, and checks each session. With `--trace` it checks recorded traces instead of running anything. A task may name rubrics, which a judge answers and `mcph` scores. Says what failed. See [Running Evals](../evals/running.md).

| Option | What it does |
|---|---|
| `SUITE...` | The suites to run: their names in `eval.suites` (default: all). With `--trace`, the suite whose checks the trace is held against: a name, or a suite file. |
| `--trace FILE` | A recorded trace to check, instead of running the tasks. Repeat it for several. |
| `--task ID` | The task to run, or whose expectations a trace is held against (a trace needs it when the suite has several). |
| `--agent NAMES` | Run with these agents of the suites: a name, or a comma-separated list. Replaces the agents of the matrix. |
| `--model NAMES` | Run with these models, for the agents that take one. Replaces the models of the matrix. |
| `--target NAMES` | Run against these servers of `mcph.yaml`, or `gateway` for all of them. Replaces the targets of the matrix. |
| `--repeat N` | Run every task this many times in each cell, whatever `repeat` the tasks and the suites have. |
| `--judge NAME` | Judge the rubrics with this judge of `eval: judges:`, instead of the one the suite names or the default `eval: judge:`. |
| `--no-judge` | Leaves the rubrics off: they are listed as `OFF`, do not count, and no judge is asked. |
| `--no-cache` | Asks the judge again, whatever it answered before, and keeps the new answers (in `.mcph/judge/`). |
| `--require-scores` | Fails a rubric that was skipped (the judge failed, or nothing could be scored) instead of leaving it out. |
| `--batch` | Use provider Batch APIs for rubric judging (50% token discount). |
| `--batch-submit` | Submits uncached rubric judgments to provider Batch APIs, writes a partial report, and exits without waiting. |
| `--report FILE` | Writes the results as a JSON report to this file, instead of to `.mcph/evals/<run>-<suites>.json`, where a run of the tasks writes it by default. With `--trace` nothing is written unless this is given. |
| `--junit FILE` | Also writes the results as JUnit XML, for the test reports of CI. |

A check says `OK`, `FAIL` (with every problem), `SKIP` (the trace does not have what the check needs) or `OFF` (the suite switched it off).

| Exit code | When |
|---|---|
| `0` | No check failed (every task passed in every cell, if it was run). |
| `1` | A check failed. |
| `2` | It could not run: a suite, a trace or `mcph.yaml` that cannot be read, an unknown suite, task, agent, judge or target, a rubric with no judge, an agent or a judge that cannot be started, one that breaks the sandbox, or a file for `--report` or `--junit` that cannot be written (the results are printed first). |

### `mcph report print`

```
mcph report print FILE
```

Prints a run report (the file of `mcph eval run --report`) as `mcph eval run` printed it: a block for each run, the grid of how each task did in each cell, and the count of the traces that failed. The same text, made by the same code. The progress that `mcph eval run` writes to the standard error while it runs is not in a report, and is not printed. See [Printing Reports](../evals/report-print.md).

Exits with `0` when the report could be read, whatever it says (it shows the results, it does not judge them), and with `2` when it could not: a file that is not a run report, or is of a version this `mcph` does not read.

### `mcph report diff`

```
mcph report diff [OPTIONS] BASE HEAD
```

Compares two run reports and says which tasks stopped passing. A **regression** is a task that passed in a cell in `BASE` and does not pass in `HEAD`; a task passes when its pass rate reaches what its suite asks for. Improvements and other changes are listed too, and for a regression the checks that failed. The mean score of each rubric of each task in each cell is compared as well, unless the two reports were not made the same way (another judge, another version of the judge prompt, a rubric that changed), which is said.

| Argument or option | What it does |
|---|---|
| `BASE` | The run report to compare with, from before the change. |
| `HEAD` | The run report of the change. |
| `--cell ID` | Compares only the cells with this id, such as `sonnet/orders`. Repeat for several. |
| `--fail-on-regression` | Exits with `1` when a task that passed in a cell does not pass now (and with `--score-drop`: when a mean score fell that much). |
| `--score-drop X` | Counts a fall of the mean score of a rubric by this much or more (a share of its weight, such as `0.1`) as a regression, though the task still passes. |
| `--require-scores` | Exits with `1` when a rubric in a run of `HEAD` was skipped and so has no score. |
| `--markdown` | Writes GitHub-flavored Markdown, for a pull request comment or `$GITHUB_STEP_SUMMARY`. |

| Exit code | When |
|---|---|
| `0` | The reports could be compared (with `--fail-on-regression`: and there is no regression, nor a score drop). |
| `1` | `--fail-on-regression` is given and there is a regression, or `--require-scores` is given and a rubric of `HEAD` has no score. |
| `2` | They could not be compared: a file that is not a run report or is of a version this `mcph` does not read, a report without runs that `mcph` made, a `--cell` that neither report has, no task in a cell that both have, or a `--score-drop` that is not between `0` and `1` or has no mean score to compare. |

### `mcph report judge`

```
mcph report judge [OPTIONS] FILE
```

Collects pending batch rubric judgments and finalizes the report. Polls provider Batch APIs for batches recorded in the report (submitted via `mcph eval run --batch-submit`), downloads completed verdicts, populates the judge cache, scores the rubrics, and updates the report file.

| Option | What it does |
|---|---|
| `--timeout SECONDS` | How long to wait (in seconds) for pending batches to finish (default: `3600`). |

| Exit code | When |
|---|---|
| `0` | Batch results were collected and all checks passed. |
| `1` | A check failed after scoring rubrics. |
