# One prompt with a real agent: mcph client-test

`mcph client-test --prompt TEXT` runs **one prompt** with a real agent (`claude` or `codex`) against a server of your `mcph.yaml`, or against the gateway of all of them, and shows what happened: what the agent answered, which tools it was offered, which it called and with what, and whether the session was clean.

Use it to see what an agent makes of your server **before there is a suite to run**: does it find the right tool, does it pass the right arguments, does it read your descriptions the way you meant them. When you know what a prompt should do, write it as a task of a suite and let [`mcph eval`](eval-suites.md) check it, every time, in every cell of a matrix.

It is `mcph eval` for a single task that is part of no suite: the same sandbox, the same fresh server for the run, the same recorded trace, the same session checks. There is no suite file and no `eval:` section to write: a `mcph.yaml` with `servers:` is enough.

Contents: [Running](#running) · [What mcph does for each run](#what-mcph-does-for-each-run) · [The result](#the-result) · [When something goes wrong](#when-something-goes-wrong) · [The agents and their sandbox](#the-agents-and-their-sandbox) · [The target: a server or the gateway](#the-target-a-server-or-the-gateway) · [The session is kept](#the-session-is-kept) · [The checks](#the-checks) · [Exit codes](#exit-codes) · [What it does not do](#what-it-does-not-do) · [From a prompt to a suite](#from-a-prompt-to-a-suite)

## Running

All it needs is a `mcph.yaml` with the servers, and the agent installed (`claude` or `codex`, on the `PATH`, and signed in as you use it every day):

```yaml
servers:
  - name: orders
    transport: stdio
    command: python
    args: ["src/server.py"]
```

```console
$ mcph client-test --prompt "Cancel order 1042 and tell me what happened."
$ mcph client-test --model haiku --prompt "Where is order 1042?"
$ mcph client-test --runner codex --target gateway --prompt "Where is order 1042?"
$ mcph -c other/mcph.yaml client-test --prompt "..."          # -c, before the command, chooses the mcph.yaml
```

| Option | Meaning |
|---|---|
| `--prompt TEXT` | What to ask the agent. Required. A prompt that starts with a dash is fine: it goes to the agent on its standard input, not on its command line. |
| `--runner claude\|codex` | The agent, each run in its [sandbox](#the-agents-and-their-sandbox). Default `claude`. |
| `--model NAME` | The model, as the agent names it (`haiku`, `sonnet`, ...; for `codex` the slug that `codex debug models` lists). Without it the agent chooses its own. |
| `--target NAME` | A server of `mcph.yaml`, or `gateway` for all of them. Without it: the only server, or the gateway when there are several. See [the target](#the-target-a-server-or-the-gateway). |
| `--timeout SECONDS` | How long the agent may take, from its start to its end. Default `120`. When the time is up the agent and everything it started are stopped. |
| `--max-turns N` | Only for `claude`: the turns it may take. Default `10`. |
| `--max-budget-usd X` | Only for `claude`: what the run may cost, in dollars. Default `1`. |

`--max-turns` and `--max-budget-usd` are refused for `--runner codex`: `codex exec` has no such limit, so its only limit is `--timeout`. A limit that is not above 0 is an error too.

The announcement (the agent, the model, the target and the limits) goes to the **standard error** before the run starts, and the result goes to the **standard output** when it is over, so `mcph client-test ... > result.txt` keeps the result.

```
mcph client-test: running claude (haiku) against orders: at most 120 s, 10 turns, $1
```

mcph is for macOS and Linux (or WSL) here: the agent runs in a process group, so that it can be stopped with everything it started. It has not been tried on Windows.

## What mcph does for each run

1. It checks everything it can **before it starts anything**: the options, the target against the servers of `mcph.yaml`, that the agent's program is on the `PATH`, and (for the gateway) that `mcph[gateway]` is installed. Any of these ends the command with exit code `2` and nothing has run.
2. It writes an MCP client configuration with **one entry**, named after the target, that starts `mcph proxy --server NAME` (or `--gateway`) with `--trace-out FILE`. The agent starts the server itself, as any client would, and the proxy records the session. (`codex` has no flag for such a file, so it gets the same entry as two `-c` overrides.)
3. It runs the agent in an **empty temporary directory**, in a process group of its own, with the prompt on its standard input, under the sandbox of the agent (below). The directory is removed afterwards.
4. It waits for the proxy to end its trace (up to ten seconds), and if the agent never connected to the server it writes an empty trace that says so.
5. It reads the trace, holds it against the session checks, and prints the result.

If you press Ctrl-C, or the time is up, the agent and everything it started are stopped, so no server is left behind.

## The result

This is a real run, with Claude Code, on a small server with the tools `get_order` and `cancel_order` (order 1042 has shipped), with the `mcph.yaml` above:

```console
$ mcph client-test --model haiku --prompt "Cancel order 1042 and tell me what happened."
mcph client-test: running claude (haiku) against orders: at most 120 s, 10 turns, $1
Ran claude in 5.7 s, exit code 0, 2 turns, $0.0110

Answer:
  Order 1042 cannot be cancelled because it has already shipped. The system prevents cancellation of orders that have already left the warehouse.

Trace 20261202T172810Z-4ce910 (.mcph/traces/20261202T172808Z-047e07-client-test-claude_haiku_orders-prompt.jsonl)
  recorded by mcph 0.4.0 (passthrough); complete: 14 messages in 3568 ms, exit code of the server 143
  server: orders  python src/server.py (stdio, calls itself orders 4.2.6)
  client: claude-code 2.1.323, MCP 2026-07-28

Tools offered to the client (2): get_order, cancel_order
Requests of the client: server/discover 2, subscriptions/listen 1, prompts/list 1, resources/list 1, tools/list 1, tools/call 1

Tool calls (1: 1 ok):
  seq 13  orders.cancel_order {"order_id":1042}
          ok, 7.3 ms, 333 B: cannot cancel: the order has shipped

Problems: none

7 checks passed, 2 off.
```

The result has these parts, in this order:

- **How the run went**: the program, how long it took, its exit code, and what it says about its own use (turns and cost for `claude`, tokens for `codex`). It also says when the agent did not finish in time, or was stopped.
- **The answer, in full.** `mcph eval` cuts an answer at 200 characters in its blocks; here it is the thing you came for, so it is written out, line by line. When there is none (the agent ran out of turns, say), it says `(the agent gave no answer)`.
- **The session**, as [`mcph trace print`](trace-format.md) shows a trace: how it was recorded and who the client was, **the tools the agent was offered**, **every tool call** (named `server.tool`, with its arguments, how it ended, how long it took and the start of what it returned) and what went wrong (error answers, requests that were never answered, frames that are not JSON-RPC). This is where you see what the agent actually did with your server.
- **The session checks**: only the ones that failed or were skipped are listed, with their reasons. The last line counts the rest (`7 checks passed, 2 off.`: the two that are off by default are the limits on latency and response size).

A call ends in one of four ways: *ok*; *tool error* (the result says `isError`); *protocol error* (a JSON-RPC error, such as an unknown tool or arguments the server refused); *unanswered*. A call to a tool that the agent had not been offered says so.

## When something goes wrong

A run that ends badly is still a result, with exit code `1`. This is a real run of `claude` that was given one turn for a task that needs two lookups (one line of Claude Code's own warning about its model, which it wrote to its standard error, is left out):

```console
$ mcph client-test --model haiku --max-turns 1 --prompt "Look up order 1042 and order 1044, then compare them."
mcph client-test: running claude (haiku) against orders: at most 120 s, 1 turn, $1
Ran claude in 5.4 s, exit code 1, 2 turns, $0.0058

Answer:
  (the agent gave no answer)

Trace 20261202T173700Z-1d02e5 (.mcph/traces/20261202T173657Z-309284-client-test-claude_haiku_orders-prompt.jsonl)
  recorded by mcph 0.4.0 (passthrough); complete: 16 messages in 2761 ms, exit code of the server 143
  server: orders  python src/server.py (stdio, calls itself orders 4.2.6)
  client: claude-code 2.1.323, MCP 2026-07-28

Tools offered to the client (2): get_order, cancel_order
Requests of the client: server/discover 2, subscriptions/listen 1, prompts/list 1, resources/list 1, tools/list 1, tools/call 2

Tool calls (2: 2 ok):
  seq 13  orders.get_order {"order_id":1042}
          ok, 3.0 ms, 309 B: {"status":"shipped","tracking":"T-1042-X"}
  seq 15  orders.get_order {"order_id":1044}
          ok, 2.3 ms, 267 B: {"status":"processing"}

Problems: none

Checks that failed or were skipped:
  FAIL   agent_finished: the command exited with 1: claude ended without an answer (max_turns)

1 of 7 checks failed, 2 off.
```

The `agent_finished` check is the one about the agent itself: it fails when the command exits with anything but `0`, or does not end in time, and says why (the reason the agent gave, and the end of what it wrote to its standard error). What the agent managed to do before it stopped is still in the session above it.

Other things that stop a run, and what you see:

| What happened | What you see |
|---|---|
| The agent never used the server (it answered without it, or could not start it) | the session is empty: `Tools offered to the client: none` and `Tool calls: none`. That is **not a failure by itself**: nothing in a bare prompt says the server had to be used, so the checks that need calls are skipped, and the exit code is `0` unless something else failed. Look at the session part of the result |
| The time is up | `did not finish in time` in the first line, the agent and its server are stopped, exit code `1` |
| The agent breaks the [sandbox](#the-agents-and-their-sandbox) | the run is stopped at once, **nothing is shown**, `Error: ...` names what was found, exit code `2` |
| The agent's program is not installed | `Error: the command 'claude' of the runner 'claude' was not found: is it installed, and on the PATH?`, exit code `2`, nothing was started |

## The agents and their sandbox

An agent has more attached than the server you are looking at. A plain `claude` or `codex` loads **the MCP servers that are configured for you** (a company's Jira server, say, with tools that create, edit and delete issues), its built-in tools (a shell, file tools, web access), plugins and your settings. A test of a server has to run with that server and **nothing else**, and `mcph client-test` runs the same two presets as `mcph eval`, which do that:

- **`claude`** runs `claude -p` with `--strict-mcp-config`, no built-in tools, no settings, hooks or plugins, no skills, and no questions (what would ask is refused), with the limits above. mcph does not take the flags on trust: `claude` says first which MCP servers and tools it has, mcph reads that, and **stops the run at once, before the agent does anything, with exit code `2`**, if there is anything but the server under test.
- **`codex`** runs `codex exec` without your configuration (`--ignore-user-config`, so your own MCP servers, plugins and hooks are not loaded), read-only, with the shell, web search and connectors switched off. `codex` does not say which tools it has, so mcph cannot look first: it reads what the agent does and **stops the run at once, with exit code `2`**, if it runs a shell command, changes a file, starts another agent or calls a tool of another MCP server. That is a weaker guarantee than the one for `claude`, and the reference says exactly what it does and does not keep out.

Both run in the empty temporary directory, so there are no files for the agent to read or change. Your own MCP servers are never part of a run.

The flags of each preset, what they keep out, and the versions of the agents they were made with are in [eval-suites.md](eval-suites.md#preset-claude-runs-in-a-sandbox) (for `claude`) and [eval-suites.md](eval-suites.md#preset-codex-runs-in-a-sandbox-as-far-as-codex-allows) (for `codex`). A version of an agent that does not know one of the flags makes the run fail, and one that writes another kind of output stops it: a run never goes on without the check.

## The target: a server or the gateway

`--target` says what the agent gets:

- **A server of `mcph.yaml`**: `--target orders`. The agent gets that server alone, started fresh for the run through `mcph proxy --server orders`, with its `env`, `env_file` and `auth` from `mcph.yaml` (a `stdio` server or an `http` one, with a bearer token or the OAuth login of [`mcph server auth login`](../README.md#oauth-login)). Its tools have the names the server gives them.
- **The gateway**: `--target gateway`. The agent gets **every server of `mcph.yaml` behind one endpoint** (`mcph proxy --gateway`, which needs `mcph[gateway]`), with the tool names prefixed with the server (`orders_get_order`, `billing_pay`). It is how to see what an agent does when many tools from several servers are on offer at once: whether it picks the right one, and whether similar descriptions confuse it.
- **Without `--target`**: the only server when `mcph.yaml` has one, and the gateway when it has several.

A name that is not a server and not `gateway` is an error that lists the servers.

This is a real run with `codex` against the gateway of a `mcph.yaml` that has the one server above (so the gateway has a single server; the session shows the prefixed names and the two conversations the gateway has, one with the client and one with each server):

```console
$ mcph client-test --runner codex --target gateway --prompt "Where is order 1042, and has it shipped?"
mcph client-test: running codex against gateway: at most 120 s
Ran codex in 10.2 s, exit code 0, 27,375 tokens in and 147 out

Answer:
  Order 1042 has shipped. Its tracking number is `T-1042-X`.

Trace 20261202T173658Z-e97efc (.mcph/traces/20261202T173657Z-5b4656-client-test-codex_gateway-prompt.jsonl)
  recorded by mcph 0.4.0 (reserialized); complete: 15 messages in 8375 ms
  gateway of 1 server, tool names prefixed with the server
    orders  python src/server.py (stdio, calls itself orders 4.2.6)
  client: codex-mcp-client 0.173.0, MCP 2026-07-28
  messages: 6 between the client and the gateway, 9 with orders

Tools offered to the client (2): orders_get_order, orders_cancel_order
Requests of the client: server/discover 1, tools/list 1, tools/call 1

Tool calls (1: 1 ok):
  seq 12  orders.get_order {"order_id":1042}  (called as orders_get_order)
          ok, 12 ms, 307 B: {"status":"shipped","tracking":"T-1042-X"}

Problems: none

7 checks passed, 2 off.
```

mcph works out the server and the tool (`orders.get_order`) from the tool lists in the trace, and shows the name the agent used next to it (`called as orders_get_order`). `codex` has no turns or cost to report, so the first line has its tokens.

## The session is kept

The proxy records the session of every run to `.mcph/traces/<run>-client-test-<agent>_<target>-prompt.jsonl` (with the model between the agent and the target when `--model` is given: `claude_haiku_orders`), next to `mcph.yaml`. The directory is kept out of Git (it gets a `.gitignore` of its own), and the file is private to you (`0600`): a trace holds the arguments of the calls and what the server returned, with the secrets that mcph knows of (tokens, `Authorization` headers) redacted. The path is in the result.

A trace is an ordinary [recorded trace](trace-format.md), so what you can do with any trace you can do with this one:

```console
$ mcph trace print .mcph/traces/20261202T172808Z-047e07-client-test-claude_haiku_orders-prompt.jsonl
$ mcph eval suites/order-cancellation.yaml --task cancel-after-shipping \
    --trace .mcph/traces/20261202T172808Z-047e07-client-test-claude_haiku_orders-prompt.jsonl
Checks of .mcph/traces/20261202T172808Z-047e07-client-test-claude_haiku_orders-prompt.jsonl (task cancel-after-shipping)
  OK     expect_tools
  SKIP   answer: a recorded trace has no answer: the final text of the agent is not part of the traffic
  OK     no_tool_errors
  OK     args_match_schema
  OK     no_unknown_tools
  OK     no_repeats
  OFF    latency_under
  OFF    response_size_under
  OK     session_complete
  OK     valid_frames

7 checks passed, 1 skipped, 2 off.
```

The first prints the session again, without running anything. The second holds the same session against the expectations of a task of a suite (the file of [From a prompt to a suite](#from-a-prompt-to-a-suite) below; the second command is a real run, and the `answer` check is skipped because a recorded trace has no answer, only the traffic). See [recorded traces](eval-suites.md#recorded-traces).

## The checks

The result is held against the **session checks** of `mcph eval` as they are without a suite, all with their defaults:

| Check | It fails when | It is skipped when |
|---|---|---|
| `agent_finished` | the agent's command did not exit with `0` within the time limit, or `claude` or `codex` ended without an answer (a failed `codex` turn says why); the end of its standard error is shown | |
| `no_tool_errors` | a call ended in a tool error (`isError`), in a protocol error (a JSON-RPC error), or without an answer | |
| `args_match_schema` | the arguments of a call do not fit the input schema of the tool, as the agent had last been told about it | the agent never listed the tools, or called none of them |
| `no_unknown_tools` | the agent called a tool it had not been offered | the agent never listed the tools |
| `no_repeats` | the same tool was called with the same arguments more than 3 times (retries of a failed call count): a loop | |
| `session_complete` | the trace has no `session_end` (it was cut short), or its structure is not sound | |
| `valid_frames` | a frame is not JSON-RPC: a server that writes log lines to its standard output does this | |
| `latency_under`, `response_size_under` | **off**: they need a limit, which a suite sets | |

A check ends in one of four ways: `OK`, `FAIL` (with every problem), `SKIP` (the trace does not have what the check needs; for instance `answer` when the agent gave none) or `OFF`. Only `FAIL` and `SKIP` are listed here, and the last line counts the rest.

What a task *expects* (`expect_tools`, `forbid_tools`, `max_tool_calls`, `expect_args`, `expect_sequence`, `answer`) and the limits for `latency_under` and the others live in a suite file, because they say what a *particular prompt* should do. A bare prompt has no expectation to check. See [the checks in eval-suites.md](eval-suites.md#the-suite-file).

## Exit codes

| Code | Meaning |
|---|---|
| `0` | The run ended and no check failed. |
| `1` | A check failed (the agent ran out of turns, a call was a tool error, the arguments did not fit the schema, the agent looped, the time was up, ...). The result says which. |
| `2` | It could not run, or it was stopped: no `--prompt`; a `mcph.yaml` that cannot be read; an unknown runner or target; a limit that is not above 0, or one that does not fit the agent (`--max-turns` with `codex`); an agent that is not installed or cannot be started; the gateway without `mcph[gateway]`; or an agent that broke the sandbox (then nothing is shown). The message is on the standard error, as `Error: ...`. |

## What it does not do

- **No way to loosen the sandbox.** No flags to let the agent write files or run commands in a workspace, and no way to give it more than the server under test. A client test is meant to show what the agent does with *your server*; the sandbox is what makes it safe to run an agent that can act, with your credentials, against a server that can change things.
- **No agent of your own.** The agents are the two presets, `claude` and `codex`. An agent that is a command (`command: [my-agent, ...]`) is a [runner of a suite](eval-suites.md#a-command-of-your-own), where you say how it is run; there the sandbox is yours to make.
- **No other protocol for the agent** (such as the Agent Client Protocol): the agent is started as a command, and told where its server is, as `mcph eval` does it.
- **No expectations and no judge.** A bare prompt has nothing to check except the session. A score from a model that reads the run is what the [rubrics and judges](eval-suites.md#judges) of a suite are for.
- **No repeats and no matrix.** One prompt, one agent, one model, one target, one run. An agent does not do the same thing every time: to see how often it does the right thing, and to compare agents, models or targets side by side, write a suite with `repeat` and a `matrix` (see [Repeats](eval-suites.md#repeats-pass-rate-and-passk) and [The matrix](eval-suites.md#the-matrix)).
- **No report file.** `mcph client-test` writes the result to the standard output and the trace to `.mcph/traces/`; the JSON report and the JUnit file are for `mcph eval --report` and `--junit`.

## From a prompt to a suite

A prompt that taught you something is a task waiting to be written. Take the prompt, the tools the agent called (the session above) and what it answered, and write what should hold:

```yaml
# suites/order-cancellation.yaml
tasks:
  - id: cancel-after-shipping
    prompt: Cancel order 1042 and tell me what happened.
    expect_tools: [orders.cancel_order]      # what the session above showed it should do
    answer: {contains: shipped}
    checks:
      allow_tool_errors: [orders.cancel_order]
```

Then add the suite to `eval.suites` in `mcph.yaml`, with the runners to try, and `mcph eval` runs it in every cell, as many times as you say, and checks it every time. [eval-suites.md](eval-suites.md) has the whole reference.
