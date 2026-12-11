# Interactive Testing

`mcph agent test --prompt TEXT` asks **a real AI client**, `claude` (Claude Code) or `codex` (OpenAI Codex), or any named agent configured in `mcph.yaml`, one question, with **your server** as its only tool. Then it shows you what happened: what the client answered, which tools it was offered, which it called with what arguments, and whether the session was clean.

This is not a simulation. The client is the program you use every day, signed in as you use it, with its own model. It decides for itself which tool to call and how, and **that is what you want to see**: does it find the right tool, does it pass the right arguments, does it read your descriptions the way you meant them. A server that passes `mcph doctor run` can still confuse a client, and this is the way to find out before your users do.

Because an agent that can act is being run against a server that can change things, the client runs in a **sandbox**: in an empty directory, with no tool except the server under test, and not your own MCP servers. [The Sandbox & Presets](sandbox.md) says exactly what is kept out, and how `mcph` makes sure of it.

!!! note "It uses the real thing, so it costs something"
    Each run is a real session with the model of the client: it takes seconds, and uses your plan or your API credit. With `claude` the cost of the run is in the result (the runs on this page cost under a cent each, with `--model haiku`), and `--max-budget-usd` and `--max-turns` cap it.

## Running a prompt

All it needs is a `mcph.yaml` with the servers, and the client installed (`claude` or `codex`, on the `PATH`, and signed in) or an agent defined in `agents:`. The page uses [`examples/client-test`](https://github.com/mcp-harness-io/mcph/tree/main/examples/client-test), whose `mcph.yaml` has the server of the [quick start](../index.md#quick-start), `examples/orders-server`. **Every output on this page is a file of that folder**, recorded from a real run by `record.sh`, so you can read it there, and record it again:

```yaml title="examples/client-test/mcph.yaml"
--8<-- "examples/client-test/mcph.yaml"
```

```console
--8<-- "examples/client-test/outputs/1-cancel-order.txt"
```

The first line goes to the standard error before the run starts, and the result to the standard output when it is over, so `mcph agent test ... > result.txt` keeps the result.

| Option | What it does |
|---|---|
| `--prompt TEXT` | What to ask the client. **Required.** A prompt that starts with a dash is fine: it goes to the client on its standard input, not on its command line. |
| `--agent NAME` | The agent: a named agent from `agents:` in `mcph.yaml`, or a preset (`claude` or `codex`). Default is `claude`. |
| `--model NAME` | The model, as the client names it (`haiku`, `sonnet`, ...; for `codex` a slug from `codex debug models`). Without it the agent chooses its own or uses its configured model. |
| `--target NAME` | A server of `mcph.yaml`, or `gateway` for all of them. Without it: the only server, or the gateway when there are several. See [One server or all of them](#one-server-or-all-of-them). |
| `--timeout SECONDS` | How long the client may take (default `120`). When the time is up, the client and everything it started are stopped. |
| `--max-turns N` | Only for `claude`: the turns it may take (default `10`). |
| `--max-budget-usd X` | Only for `claude`: what the run may cost, in dollars (default `1`). |

`--max-turns` and `--max-budget-usd` are refused with `preset: codex` or custom command runners: `codex exec` has no such limit, so its only limit is `--timeout`. The `-c` of `mcph` can be passed anywhere (`mcph -c other/mcph.yaml agent test ...` or `mcph agent test -c other/mcph.yaml ...`). The client runs in a process group, so that `mcph` can stop it with everything it started: this is made for macOS and Linux (and WSL), and has not been tried on Windows.

### What `mcph` does for each run

1. It checks what it can **before it starts anything**: the options, the target against the servers of `mcph.yaml`, that the client's program is on the `PATH`, and, for the gateway, that `mcph[gateway]` is installed. A mistake there ends the command with exit code `2` and nothing has run.
2. It writes a client configuration with **one entry**, named after the target, that starts `mcph proxy --target orders` (see [Recording & Relays](../proxy/proxy.md)). The client starts the server itself, as any client does, and the proxy records the session.
3. It runs the client in an **empty temporary directory**, with the prompt on its standard input, in the sandbox. The directory is removed afterwards.
4. It reads the recorded trace, holds it against the session checks, and prints the result.

Ctrl-C, or the time running out, stops the client and everything it started, so no server is left behind.

## Reading the result

The result has four parts, in this order:

- **How the run went:** the client, how long it took, its exit code, and what it says about its own use: turns and cost for `claude`, tokens for `codex`.
- **The answer, in full.** When there is none, it says `(the agent gave no answer)`.
- **The session**, as `mcph trace print` shows it (see [Inspecting Traces](../proxy/traces.md)): who the client was, **the tools it was offered**, and **every call** with its arguments, how it ended, how long it took and the start of what the server returned. This is where you see what the client actually did with your server. The call above shows it found `cancelOrder` among the three tools and passed the order as a string.
- **The session checks**: only those that failed or were skipped are listed, with their reasons, and the last line counts the rest. `7 checks passed, 2 off` means the two checks that need a limit (`latency_under`, `response_size_under`) are off, which they are until a suite sets one.

A call ends in one of four ways: *ok*; *tool error* (the result says `isError`); *protocol error* (a JSON-RPC error, such as an unknown tool, or arguments the server refused); or *unanswered*.

### The session checks

| Check | It fails when | It is skipped when |
|---|---|---|
| `agent_finished` | the client did not exit with `0` in time, or `claude` or `codex` ended without an answer (the end of what it wrote to its standard error is shown) | |
| `no_tool_errors` | a call ended in a tool error, a protocol error, or without an answer | |
| `args_match_schema` | the arguments of a call do not fit the input schema of the tool, as the client had last been told about it | the client never listed the tools, or called none |
| `no_unknown_tools` | the client called a tool it had not been offered | the client never listed the tools |
| `no_repeats` | the same tool was called with the same arguments more than 3 times: a loop | |
| `session_complete` | the trace has no `session_end` (it was cut short), or its structure is not sound | |
| `valid_frames` | a frame is not JSON-RPC: a server that writes log lines to its standard output does this | |
| `latency_under`, `response_size_under` | **off**: they need a limit | |

What a prompt *should* do, which tools it must call and what the answer must say, is not a session check. A bare prompt has no expectation: see [From a prompt to a suite](#from-a-prompt-to-a-suite).

## When a run goes wrong

A run that ends badly is still a result, with exit code `1`. Here `claude` was given one turn for a task that needs two lookups:

```console
--8<-- "examples/client-test/outputs/2-max-turns.txt"
```

`agent_finished` is the check about the client itself, and says why: the reason the client gave (`max_turns`) and the end of what it wrote to its standard error (here a notice of Claude Code about its own model, which has nothing to do with the run). What the client managed to do before it stopped is still in the session above.

| What happened | What you see |
|---|---|
| The client never used the server | The session has no calls: `Tool calls: none`. That is **not a failure by itself**, and the exit code is `0` unless something else failed. Nothing in a bare prompt says the server had to be used. Look at the session part, or write the expectation into a suite |
| The time is up | `did not finish in time` in the first line, the client and its server are stopped, exit code `1` |
| The client breaks the [sandbox](sandbox.md) | The run is stopped at once, nothing is shown, `Error: ...` names what was found, exit code `2` |
| The client's program is not installed | `Error: the command 'claude' of the runner 'claude' was not found: is it installed, and on the PATH?`, exit code `2`, nothing was started |

The first row of that table is worth seeing. The same server, a prompt that does not need it:

```console
--8<-- "examples/client-test/outputs/3-no-server-needed.txt"
```

The client was offered the three tools and made no call, and all checks pass.

## One server or all of them

`--target` says what the client gets:

- **A server of `mcph.yaml`:** `--target orders`. The client gets that server alone, started fresh for the run through `mcph proxy --target orders`, with its `env`, `env_file` and `auth` from `mcph.yaml` (a `stdio` server or an `http` one, with a bearer token or the login of `mcph server login`).
- **The gateway:** `--target gateway`. The client gets **every server of `mcph.yaml` behind one endpoint** (see [The Gateway](../proxy/gateway.md); it needs `mcph[gateway]`), with the names of tools prefixed with the server. This is how to see what a client does when many tools of several servers are on offer at once: whether it picks the right one, and whether similar descriptions confuse it.
- **Without `--target`:** the only server when `mcph.yaml` has one, and the gateway when it has several.

A name that is neither a server nor `gateway` is an error that lists the servers.

This is the gateway of [`examples/gateway`](https://github.com/mcp-harness-io/mcph/tree/main/examples/gateway), whose two servers both have a tool `get_order` (start `python billing.py` in that folder first, see [The Gateway](../proxy/gateway.md)). The prompt needs both:

```console
--8<-- "examples/client-test/outputs/5-gateway-codex.txt"
```

The client told the two `get_order` tools apart by their prefixes, and called both. `mcph` shows the server and the tool (`orders.get_order`) and, next to it, the name the client used.

## The recorded session

`mcph agent test` uses [`mcph proxy`](../proxy/proxy.md) inside. The client does not talk to your server directly: its configuration starts `mcph proxy --target orders` (or `--target gateway`), and the proxy records what the two say. So the session in the result is **exactly the trace that the proxy writes** when you put it in front of a client yourself, and everything on [Inspecting Traces](../proxy/traces.md) holds for it: the format, the `passthrough` or `reserialized` recording, the redaction of secrets, and how to read the output of `mcph trace print`, which is the session part of the result above. A gateway run is a [gateway trace](../proxy/traces.md#a-gateways-trace), with its two conversations.

The proxy writes it to `.mcph/traces/<run>-agent-test-<client>_<target>-prompt.jsonl`, next to `mcph.yaml` (with the model between the client and the target when `--model` is given). The path is in the result. The directory is kept out of Git, and the file is readable by you alone: a trace holds the arguments of the calls and what the server returned.

Because it is an ordinary trace, `mcph trace print FILE` prints the session again without running anything, and a suite can hold it against the expectations of a task, as below.

## From a prompt to a suite

A prompt that taught you something is a task waiting to be written. Take the prompt, the tool the client called and what it answered, and write what should hold:

```yaml title="examples/client-test/suites/cancel.yaml"
--8<-- "examples/client-test/suites/cancel.yaml"
```

`mcph eval run` holds a recorded trace against it, without running a client again (`--trace`; the trace is the one of the first run on this page, kept in the example as `traces/cancel-order.jsonl`):

```console
--8<-- "examples/client-test/outputs/6-eval-the-trace.txt"
```

`answer` is skipped because a trace holds the traffic, not the client's final text. With the suite listed under `eval: suites:` in `mcph.yaml`, `mcph eval run` ([Running Evals](../evals/running.md)) runs the task with an agent, as often as you say and with different clients and models side by side, and checks it every time.

## Limits

- **One prompt, one client, one model, one target, one run.** A client does not do the same thing every time: to see how often it does the right thing, and to compare clients or models, write a suite.
- **No expectations and no score.** A bare prompt has nothing to check except the session.
- **No report file.** The result goes to the standard output and the trace to `.mcph/traces/`.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | The run ended and no check failed. |
| `1` | A check failed: the client ran out of turns, a call was a tool error, the arguments did not fit the schema, the client looped, the time was up. The result says which. |
| `2` | It could not run, or it was stopped: no `--prompt`; a `mcph.yaml` that cannot be read; an unknown runner or target; a limit that is not above 0, or one that does not fit the client (`--max-turns` with `codex`); a client that is not installed; the gateway without `mcph[gateway]`; or a client that broke the sandbox (then nothing is shown). The message is on the standard error, as `Error: ...`. |
