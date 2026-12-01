# Evaluating a server: suites, runners and the matrix

`mcph eval` runs tasks against your MCP server with an agent and checks what happened: the session that the proxy recorded (every call, its arguments and its answer) and what the agent answered. Two kinds of files say what to do:

- **Suites** say *what to check*: tasks (a prompt, and what the session has to show) and the limits of the session checks. A suite does not say how its tasks are run.
- **The `eval:` section of `mcph.yaml`** says *how to run them*: where the suites are, which agents (**runners**) there are, which server the agent gets, and a **matrix** of runners, models and servers. The same suites can then be run with different agents, models or servers, and the results compared side by side.

Contents: [A project](#a-project) · [Running](#running) · [The suite file](#the-suite-file) · [The eval section of mcph.yaml](#the-eval-section-of-mcphyaml) · [Runners](#runners) · [What mcph does for each run](#what-mcph-does-for-each-run) · [Results](#results) · [Recorded traces](#recorded-traces)

## A project

```
my-mcp-server/
├── mcph.yaml               # the servers, and the eval section: where the suites are, how to run them
├── src/server.py
└── evals/                  # the suites (found by default)
    ├── orders/
    │   └── lookup.yaml
    └── refunds.yaml
```

`mcph.yaml`:

```yaml
servers:
  - name: orders
    transport: stdio
    command: uv
    args: ["run", "python", "src/server.py"]

eval:
  suites: evals                       # a directory (or files, or globs, or a list of them)
  target: orders                      # what the agent gets: a server of this file, or gateway
  runners:                            # the ways to run an agent, by name
    sonnet: {preset: claude, model: sonnet}
    haiku:  {preset: claude, model: haiku, max_turns: 6}
  matrix:                             # every suite is run once for each combination of these
    runner: [sonnet, haiku]
```

`evals/orders/lookup.yaml`:

```yaml
tasks:
  - id: order-status
    prompt: Where is order 1042, and has it shipped?
    expect_tools: [orders.get_order]
    forbid_tools: [orders.cancel_order]
    max_tool_calls: 4
    answer: {contains: in transit}
```

`evals/refunds.yaml`:

```yaml
checks:
  allow_tool_errors: [orders.cancel_order]   # the tool is meant to say no here
tasks:
  - id: cancel-shipped
    prompt: Cancel order 1042 and tell me what happened.
    expect_tools: [orders.cancel_order]
    answer: {contains: shipped}
```

`mcph eval` runs the two tasks once with `sonnet` and once with `haiku`, each time against the server `orders`, and prints how each run went and a grid of the results.

## Running

```console
$ mcph eval                                  # every suite of eval.suites (evals/ by default), in every cell of the matrix
$ mcph eval evals/orders                     # only these suites: files, or directories of them
$ mcph eval --task order-status              # only the tasks with this id
$ mcph eval --runner haiku                   # the runners of the matrix are replaced by these
$ mcph eval --model sonnet,opus              # so are the models
$ mcph eval --target orders,gateway          # and the targets
$ mcph eval --report .mcph/runs/today.json --junit report.xml
$ mcph eval order-status.yaml --trace FILE   # check a recorded trace instead of running anything
```

| Option | Meaning |
|---|---|
| `SUITE...` | Suite files, or directories of them (searched for `*.yaml` and `*.yml`). Without any: `eval: suites:` of `mcph.yaml`, or the directory `evals` next to it. |
| `--task ID` | Run only the tasks with this id (in every suite that has one). With `--trace`: the task whose expectations the trace is held against. |
| `--runner NAMES` | Runners of `eval: runners:` (a name, a comma-separated list, or the option repeated). Replaces the runners of the matrix. |
| `--model NAMES` | Models, for the runners that take one. Replaces the models of the matrix. |
| `--target NAMES` | Servers of `mcph.yaml`, or `gateway`. Replaces the targets of the matrix. |
| `--trace FILE` | A recorded trace to check, instead of running the tasks. Repeat it for several. See [Recorded traces](#recorded-traces). |
| `--report FILE`, `--junit FILE` | Also write the results as a JSON report ([run-report.md](run-report.md)) and as JUnit XML. |

`-c FILE` (before the command, as for the other commands) chooses the `mcph.yaml`.

**Exit codes:** `0` when no check failed (a skipped check is not a failure), `1` when one did, `2` when `mcph eval` could not run: a suite, a trace or `mcph.yaml` that cannot be read, an unknown task, runner or target, a runner that cannot work (its program is not on this machine, it wants a model that nothing gives it), an agent that breaks the sandbox, or a report that cannot be written (the results are printed first).

## The suite file

A YAML file with `checks:` for the session checks and `tasks:` for what a task expects. Every key is optional, and an unknown key is an error, as in `mcph.yaml`. How the tasks are run (`runner`, `target`, `matrix`) is not part of a suite: mcph refuses those keys and says where they belong.

```yaml
checks:                     # for every task of this file
  no_repeats: 5
  latency_under: 2000       # milliseconds
  allow_tool_errors: [orders.cancel_order]
tasks:
  - id: order-status
    prompt: Where is order 1042?
    expect_tools: [orders.get_order, orders.get_shipment]
    expect_sequence: [orders.get_order, orders.get_shipment]
    forbid_tools: [orders.cancel_order]
    max_tool_calls: 4
    expect_args:
      - tool: orders.get_order
        args: {order_id: 1042}
    answer:
      contains: in transit
    checks:                 # for this task only: what it gives replaces what the file has
      latency_under: false
```

A task has an `id` (letters, digits, `_`, `-` and `.`; unique in the file) and, to be run, a `prompt`: what the agent is asked. A recorded trace has no use for the prompt.

### A check ends in one of four ways

`OK`; `FAIL`, with a line for every problem (a call is named by its `seq` in the trace, so that `mcph trace show` finds it); `SKIP`, with the reason, when the trace does not have what the check needs (a check that cannot be answered is never passed); `OFF`, when the suite switched it off.

### The session checks

They need no task and work on any trace. They are on by default, except the two that need a limit. A suite changes them under `checks:` (and a task under its own `checks:`, which replaces what the file has for that task): `false` switches one off, a number sets its limit.

| Check | Default | It fails when | It is skipped when |
|---|---|---|---|
| `agent_finished` | on | Only for a run that mcph made (a recorded trace does not have it, and it comes first): the command did not exit with `0` within the time limit, or `claude` ended without an answer. Its end of the standard error is shown | |
| `no_tool_errors` | on | a call ended in a tool error (`isError`), in a protocol error (a JSON-RPC error), or without an answer. `allow_tool_errors: [tools]` lets calls to those tools fail; `allow_tool_errors: 2` lets two calls fail, whatever they are for | |
| `args_match_schema` | on | the arguments do not fit the input schema of the tool as the client had last been told about it (JSON Schema, 2020-12 unless the schema names another dialect). A schema that cannot be used is a problem of the tool | the client never listed the tools, or none of the calls was to a tool that it was offered |
| `no_unknown_tools` | on | a call to a tool that the client had not been offered | the client never listed the tools |
| `no_repeats` | on, 3 | the same tool was called with the same arguments more than that many times (retries of a failed call count) | |
| `latency_under` | off | an answer took longer than that many milliseconds | no call was answered |
| `response_size_under` | off | an answer was larger than that many bytes (in a `reserialized` trace that is mcph's own serialization of it) | no call was answered |
| `session_complete` | on | the trace has no `session_end` (it was cut short), or its structure is not sound | |
| `valid_frames` | on | a frame is not JSON-RPC: a server that writes log lines to its standard output does this | |

### The task checks

They are listed only when the task asks for them.

| Task check | It fails when |
|---|---|
| `expect_tools` | a listed tool was not called (any order) |
| `expect_sequence` | the listed tools were not called in that order (other calls may come between them) |
| `forbid_tools` | a listed tool was called, even if the call failed |
| `max_tool_calls` | there were more calls than that (failed calls and retries count) |
| `expect_args` | no call to the `tool` had these `args`. The call may have more arguments, and nested objects are matched the same way; a list has to be the same, and `true` is not `1` |
| `answer` | the final text of the agent is not `equals` (white space around it does not count), lacks a text of `contains` (a text or a list; any case), or does not match the regular expression `matches`. It is skipped when the agent gave no answer, and on a recorded trace |

### Tool references

A tool is written **`server.tool`**: the name of the server in `mcph.yaml`, a dot, and the tool's own name at that server (server names have no dot, so the first dot separates them). Or just `tool`, for that tool on any server. Both take `*` and `?`. Behind the gateway the agent sees prefixed names (`orders_get_order`), but a suite always says `orders.get_order`, so the same suite works for a server and for the gateway. A trace of a server that has no name (`mcph proxy -- COMMAND`) has only the tool. A check that no tool of the trace could satisfy says so: `get_ordre was not called (no tool of this trace is called like that; it has get_order, ...)`.

## The eval section of mcph.yaml

Every key is optional, and unknown keys are errors.

```yaml
eval:
  suites: evals                    # where the suites are
  target: orders                   # the server the agent gets, by default
  runners:                         # named ways to run an agent
    sonnet: {preset: claude, model: sonnet}
    my-agent:
      command: [my-agent, --model, "{model}", --mcp-config, "{mcp_config}", "{prompt}"]
      model: small
      timeout: 300
  runner: sonnet                   # the runner to use when nothing else says
  matrix:
    runner: [sonnet, my-agent]
    target: [orders, gateway]
    exclude: [{runner: my-agent, target: gateway}]
```

| Key | Meaning |
|---|---|
| `suites` | Where the suite files are: a directory, a file, a glob, or a list of them, relative to `mcph.yaml`. A directory is searched, below it too, for `*.yaml` and `*.yml` (not in hidden directories); a glob may use `**`; a file that is named outright is read whatever its suffix. A file that several of these find is read once; what a directory or a glob finds is sorted by path. A suite is named in the results by its path without the suffix, relative to the directory of `mcph.yaml`: `evals/orders/lookup`. Without `suites`: the directory `evals`, when it is there. |
| `target` | What the agent gets by default: a server of this file, or `gateway` (every server behind one endpoint; it needs the `gateway` extra, `mcph[gateway]`). Without it: the only server, or the gateway when there are several. A name that is not a server is an error of the file. |
| `runners` | The ways to run an agent, by name (letters, digits, `_` and `-`). See [Runners](#runners). |
| `runner` | The runner of a run that nothing else chose. Without it: the only runner. With several and none named, a run without a matrix or `--runner` is refused. |
| `matrix` | Optional. The axes of the runs, below. |

### The matrix

Without a `matrix` there is one **cell**: the default runner against the default target, and every task is run once in it. A matrix has several cells, and every task of every suite is run once in each:

| Key | Meaning |
|---|---|
| `runner` | Names of runners. Default: the default runner. |
| `model` | Models. They apply to the runners that take one: the `claude` preset, and a command that has `{model}`; any other runner is run once whatever the models are. Default: what the runner says. |
| `target` | Servers, or `gateway`. Default: the default target. |
| `exclude` | Combinations to leave out: a list of entries, each with some of `runner`, `model` and `target`. An entry matches the cells that have everything it names. |
| `include` | Cells to add after the combinations: entries with some of the same keys; what an entry does not name is the default. `exclude` does not take them out. |

- The cells are every combination of the axes, with the runner changing slowest and the target fastest; each is made once. The runs of a cell are made together, one cell after the other.
- **`--runner`, `--model` and `--target` replace the axis of the same name** (the others stay), so `mcph eval --runner haiku` runs the matrix with one runner, and with no matrix in the file the options make one. `exclude` and `include` always apply. A runner or a target that does not exist is refused before anything is run.
- A cell is called `runner/target`, or `runner/model/target` when the matrix chose a model other than the runner's own: `sonnet/orders`, `claude/haiku/gateway`. The results show the id, and the traces have it in their names.
- **A matrix multiplies the runs**: tasks × cells. Before the first run mcph says how many there are and, for runners that are the `claude` preset, the most they can cost (`max_budget_usd` of every run): `mcph eval: 6 runs: 3 cells (...) x 2 tasks; the runs of claude cost at most $6.00`. Use `--task`, `--runner` and the other options to run less.

```yaml
# Compare three models of claude, with the server alone:
eval:
  runners: {claude: {preset: claude}}
  matrix: {model: [haiku, sonnet, opus]}

# Compare two agents, and a server with the gateway:
eval:
  runners:
    claude: {preset: claude, model: sonnet}
    my-agent: {command: [my-agent, "{mcp_config}", "{prompt}"]}
  matrix:
    runner: [claude, my-agent]
    target: [orders, gateway]
```

## Runners

A runner is how one agent is run: a **preset** or a **command**, with a time limit.

| Key | Meaning |
|---|---|
| `preset` | `claude`: `claude -p`, in a sandbox (below). |
| `command` | The program and its arguments, as a list. For an agent of your own (below). |
| `timeout` | Seconds that a task may take, from the start of the command to its end. Default `120`. The command and everything it started are stopped when the time is up, or when mcph is interrupted. |
| `model` | The model: `--model` for the preset, `{model}` in a command. A matrix may choose another. |
| `max_turns`, `max_budget_usd` | Only for the preset: the turns the agent may take (default `10`) and what a task may cost (default `1`, in dollars). |

Exactly one of `preset` and `command` is given.

### `preset: claude` runs in a sandbox

An agent has more attached than the server that is evaluated. A plain `claude -p` loads **the MCP servers that are configured for you** (a company's Jira server, say, with tools that create, edit and delete issues), the built-in tools (Bash, Edit, Write, WebFetch), skills, plugins and your settings. An eval has to run with the server under test and nothing else, so the preset runs this, with the prompt on its standard input (where a prompt that starts with a dash is not taken for an option), in an empty directory:

```
claude -p --output-format stream-json --verbose \
  --restricted --strict-mcp-config --mcp-config <file mcph writes> \
  --tools "" --allowedTools mcp__<server> --disable-slash-commands \
  --permission-prompts none --no-session-persistence \
  --max-turns 10 --max-budget-usd 1  [--model <model>]
```

| Flag | What it keeps out |
|---|---|
| `--strict-mcp-config` with `--mcp-config` | every MCP server but the one mcph writes: **yours are not loaded** |
| `--tools ""` and `--restricted` | the built-in tools, so no Bash, no file tools, no WebFetch; and your settings, hooks and plugins |
| `--allowedTools mcp__<server>` | nothing: it lets the tools of the server under test be used without asking (the only thing the agent has) |
| `--disable-slash-commands` | skills and commands |
| `--permission-prompts none` | a question nobody is there to answer: what would ask is refused |
| `--no-session-persistence` | files in `~/.claude` (a run leaves none) |
| `--max-turns`, `--max-budget-usd` | a task that runs away: the cost of a task is capped |

`--safe-mode` is not used: it also switches off the server under test.

**mcph does not take the flags on trust.** `claude` writes, first of all, an event that lists the MCP servers and the tools it has. mcph reads it and **stops the run at once, before the agent does anything, with exit code `2`**, if there is an MCP server other than the one under test, a tool that is not of that server, or if the event cannot be read; a `claude` that ends well without having said what it had is refused too. The message names what was found (for example `claude has MCP servers jira (user) and 52 tools that are not of the server under test (Task, Bash, ...)`). The JSON report records what the agent had (`run.agent.mcp_servers` and `run.agent.tools`), with its version, model, turns and cost. The final event gives the answer; a run that ends without one (out of turns, over budget) fails `agent_finished`.

A `command:` that starts `claude` without `--strict-mcp-config` is an error of `mcph.yaml`. The preset was made with Claude Code 2.1.323; a version that does not know one of the flags makes the run fail (`agent_finished` shows its message), and one that writes another output stops it: it never runs without the check.

### A command of your own

```yaml
eval:
  runners:
    my-agent:
      command: [python, agent.py, --model, "{model}", "{mcp_config}", "{prompt}"]
      model: small
      timeout: 300
```

The program and its arguments, with these filled in for each run:

| Placeholder | Is |
|---|---|
| `{prompt}` | What the task asks the agent. |
| `{mcp_config}` | The file that tells the agent where its servers are: a standard `mcpServers` configuration with one entry that starts the server, which every MCP client reads. |
| `{server}` | The name of that entry: the server, or `gateway`. |
| `{task}` | The id of the task. |
| `{workdir}` | The empty directory the command runs in. |
| `{model}` | The model of the cell. |

- A command that never uses `{mcp_config}` is refused: it could not reach the server. `model:` is only for a command that has `{model}`; a command that has `{model}` needs a model, from the runner or the matrix, and is refused before anything is run without one.
- The command runs in an empty temporary directory, with your environment and its standard input closed. What it prints is the answer.
- mcph can only sandbox what it knows, so for another agent the sandbox is yours to make: see what the agent loads besides the server.
- The agent starts the proxy, and with it the server of `mcph.yaml`, so a `${VAR}` that the server's entry needs reaches the server only if the agent passes its environment on. Put such variables in the `env_file` of the server (see the README), which the proxy reads itself.

## What mcph does for each run

1. It writes an MCP client configuration with **one entry**, named after the target, that starts `python -m mcph -c <your mcph.yaml> proxy --server <target> --trace-out <file>` (or `--gateway`). So the agent starts a fresh target itself, and the proxy records the session.
2. It runs the command in an empty temporary directory, in a process group of its own, with the time limit. When the time is up, or on Ctrl-C, the whole group is stopped (asked to stop, then killed), so no server is left behind.
3. It waits for the proxy to end its trace (up to ten seconds), and writes an empty trace if the agent never connected. The traces are `.mcph/traces/<run>-<cell>-<suite>-<task>.jsonl`, next to `mcph.yaml` and out of version control; `mcph trace show FILE` reads one.
4. It holds the trace against the checks, with the answer for `answer`.

The runs are made one after the other.

## Results

```console
$ mcph eval
mcph eval: 4 runs: 2 cells (sonnet/orders, haiku/orders) x 2 tasks; the runs of claude cost at most $2.00
mcph eval: [1/4] sonnet/orders evals/orders/lookup order-status: running claude
mcph eval: [1/4] sonnet/orders evals/orders/lookup order-status: done in 4.5 s
mcph eval: [2/4] sonnet/orders evals/refunds cancel-shipped: running claude
mcph eval: [2/4] sonnet/orders evals/refunds cancel-shipped: done in 6.0 s
mcph eval: [3/4] haiku/orders evals/orders/lookup order-status: running claude
mcph eval: [3/4] haiku/orders evals/orders/lookup order-status: done in 4.2 s
mcph eval: [4/4] haiku/orders evals/refunds cancel-shipped: running claude
mcph eval: [4/4] haiku/orders evals/refunds cancel-shipped: done in 4.0 s
Checks of .mcph/traces/20261201T205810Z-6919a6-sonnet_orders-evals_orders_lookup-order-status.jsonl (suite evals/orders/lookup, task order-status, cell sonnet/orders)
  ran claude in 4.5 s, exit code 0, 2 turns, $0.0099
  answer: Order 1042 has shipped. Its status is **in transit**, and the tracking number is **T-1042-X**. The lookup only returns status and tracking number, so I can't see its current location. To find that, e…
  OK     agent_finished
  OK     expect_tools
  OK     forbid_tools
  OK     max_tool_calls
  OK     answer
  OK     no_tool_errors
  OK     args_match_schema
  OK     no_unknown_tools
  OK     no_repeats
  OFF    latency_under
  OFF    response_size_under
  OK     session_complete
  OK     valid_frames

11 checks passed, 2 off.

Checks of .mcph/traces/20261201T205810Z-6919a6-sonnet_orders-evals_refunds-cancel-shipped.jsonl (suite evals/refunds, task cancel-shipped, cell sonnet/orders)
  ran claude in 6.0 s, exit code 0, 2 turns, $0.0125
  answer: I didn't cancel order 1042, because it has already shipped. - **Status:** in transit - **Tracking number:** T-1042-X The cancel function only works on orders that haven't shipped, so I didn't try it.…
  OK     agent_finished
  FAIL   expect_tools: orders.cancel_order was not called
  OK     answer
  ...

1 of 9 checks failed, 2 off.

(the two runs of haiku follow, and then the grid)

Results of each task in each cell:
                                    sonnet/orders  haiku/orders
  evals/orders/lookup order-status  OK             OK
  evals/refunds cancel-shipped      FAIL           OK

1 of 4 traces failed.
```

That is a real run, on a small server with the tools `get_order` and `cancel_order`: `sonnet` looked the order up and, seeing that it had shipped, did not try to cancel it, while `haiku` tried (and was told no, which the suite allows). The grid shows how the models differ on the same tasks. Exit code `1`: a check failed.

- The progress lines go to the standard error; the results go to the standard output when all the runs are done. A run whose agent breaks the sandbox stops everything with exit code `2` and shows no results.
- For each run there is how it went (the program, how long, the exit code, turns and cost for `claude`) and the answer; the checks follow. The grid comes when there are several cells.
- `--report FILE` writes the JSON report ([run-report.md](run-report.md)): the cells, every run (prompt, command, answer, what the agent had) and every check. `--junit FILE` writes JUnit XML, a test suite for each run, with the suite, task, runner, model and target as properties. Both are written after the text; a file that exists is replaced; one under `.mcph/` gets that directory's `.gitignore`, because a report holds pieces of tool arguments and answers, as a trace does. A file that cannot be written ends the run with exit code `2`.

## Recorded traces

`mcph eval --trace FILE` holds a recorded [trace](trace-format.md) against the checks and runs nothing. The trace can be one of a real session, from any client, or one that a script recorded. With a suite file (exactly one) it uses the suite's limits and the task that `--task ID` names, or the only one the suite has; without one only the session checks run. The checks that need what a recording does not have are skipped: `answer` (the final text of the agent is not part of the traffic), and `agent_finished` is not listed. Several `--trace FILE` are checked against the same checks, and `--runner`, `--model` and `--target` are not allowed with `--trace`.

```console
$ mcph eval evals/orders/lookup.yaml --trace .mcph/traces/20261201T145830Z-c55da7.jsonl --task order-status
Checks of .mcph/traces/20261201T145830Z-c55da7.jsonl (task order-status)
  OK     expect_tools
  FAIL   forbid_tools: seq 11  demo.refund_order {"order_id":1042}: this tool must not be called
  FAIL   max_tool_calls: 4 tool calls, at most 3 allowed
  ...

4 of 10 checks failed, 2 off.
```
