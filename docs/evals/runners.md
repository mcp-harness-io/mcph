# Eval Runners

A **runner** is how one agent is run: the program, how it is told where your server is, and how `mcph` reads what it says. **They are defined under `agents:` in `mcph.yaml` (see [Configuring Agents](../agents/configuring.md)) or locally in a suite**: the presets `claude` (Claude Code) and `codex` (OpenAI Codex), the way each is started, what its result says, and [the sandbox](../agents/sandbox.md) that keeps your own servers, shell and files out of the run. This page is about how suites reference runners and test matrices.

Suites can reference agents from the top-level `agents:` section or define suite-local `runners:`:

```yaml title="mcph.yaml"
agents:
  haiku: {preset: claude, model: haiku}
  luna: {preset: codex, model: gpt-6-luna}

eval:
  suites:
    - name: orders
      path: suites/orders.yaml
      target: orders
      runner: haiku
```

The names are yours. `haiku` and `luna` are two runners, and two runners of the same preset with different models are as good as two presets: that is how models are compared ([Repeats & Matrix](repeats.md#the-matrix)).

| Key | Meaning |
|---|---|
| `preset` | `claude`: `claude -p`, in the sandbox. `codex`: `codex exec`, in the sandbox as far as `codex` allows. `replay`: replay recorded `.jsonl` traces offline without starting server or agent subprocesses ([below](#offline-trace-replay)). |
| `command` | The program and its arguments, as a list: an agent of your own, [below](#a-command-of-your-own). |
| `trace` | For `preset: replay`: trace file, directory, or `{task}` path pattern containing recorded traces. |
| `model` | The model: `--model` for a preset, `{model}` in a command. A matrix may choose another. |
| `timeout` | Seconds that a task may take, from the start of the agent to its end (default `120`). The agent and everything it started are stopped when the time is up. |
| `max_turns`, `max_budget_usd` | Only for `preset: claude`: the turns the agent may take (default `10`) and what one run may cost in dollars (default `1`). `codex exec` has neither, so they are refused for `preset: codex`: its only limit is the `timeout`. |

Exactly one of `preset` and `command` is given. For `claude` and `codex`, the agent has to be installed and signed in on the machine that runs the eval.

Use small models while you write a suite. The model of `claude` is a name such as `haiku`, `sonnet` or `opus`, and a model of `codex` is a slug from `codex debug models` (the example uses `gpt-6-luna`, a fast and cheap one). They are what `--model` means in [The Sandbox & Presets](../agents/sandbox.md#choosing-one), and the cell shows them: `luna/orders` is the runner `luna` against the server `orders`.

## Offline trace replay

The `replay` preset evaluates existing recorded `.jsonl` traces offline against suite checks and rubrics without starting target server processes or spawning agent CLI subprocesses. This enables fast, token-free re-grading of historical or production sessions whenever rubrics, criteria weights, or assertion checks change:

```yaml title="mcph.yaml"
agents:
  golden:
    preset: replay
    trace: traces/golden/          # directory of traces (or traces/golden/{task}.jsonl)

eval:
  suites:
    - name: regression
      path: suites/orders.yaml
      agent: golden
```

When resolving trace files for a task `<task_id>`:
1. **Explicit task trace:** A task can specify `trace: path.jsonl` or `{task}` patterns.
2. **Directory resolution:** A directory path (e.g. `traces/golden/`) matches `<task_id>.jsonl`, prefix patterns like `<task_id>-*.jsonl`, or repetition indices like `<task_id>-r<n>.jsonl`.
3. **Deterministic evaluation & rubrics:** Runs all session and task checks (`expect_tools`, `expect_args`, pack checks) and scores rubrics with the configured judge (using `.mcph/judge/` cache where available).
4. **Reports & provenance:** Generated JSON reports and JUnit XML record `runner: replay` (or the agent name) and reference original trace paths in `trace`.

## A command of your own

A runner that is a `command` can be any agent that can be started from a program and told where its server is. It is the one thing a suite can do that `agent test` cannot:

```yaml
eval:
  suites:
    - name: orders
      path: suites/orders.yaml
      runners:
        my-agent:
          command: [python, agent.py, --model, "{model}", "{mcp_config}", "{prompt}"]
          model: small
          timeout: 300
```

The program and its arguments are given these for each run:

| Placeholder | Is |
|---|---|
| `{prompt}` | What the task asks the agent. |
| `{mcp_config}` | The file that tells the agent where its servers are: a standard `mcpServers` configuration with one entry that starts the server through `mcph proxy`, which every MCP client reads. |
| `{server}` | The name of that entry: the server, or `gateway`. |
| `{task}` | The id of the task. |
| `{workdir}` | The empty directory the command runs in. |
| `{model}` | The model of the cell. |

- A command that never uses `{mcp_config}` is refused: it could not reach the server. `model:` is only for a command that has `{model}`, and a command that has `{model}` needs a model, from the runner or the matrix, and is refused before anything runs without one.
- The command runs in an empty temporary directory, with your environment and its standard input closed. **What it prints is the answer.**
- The agent starts the proxy, and with it the server of `mcph.yaml`, so a `${VAR}` that the server needs reaches it only if the agent passes its environment on. Put such variables in the `env_file` of the server (see [Environment & Secrets](../getting-started/environment.md)), which the proxy reads itself.
- The session is recorded by the proxy as for any runner, so every check, rubric and report works the same. What a command does not report (model, cost, tokens) is not in the result.

**The sandbox is yours to make.** `mcph` can only keep out what it knows: for `claude` and `codex` it asks or watches, for another agent it cannot. See what the agent loads besides your server (its own MCP servers, tools that act on files and the shell) before you let it run tasks.

An agent that takes no `mcpServers` file, as `codex` does not, has a preset that gives the server another way. A command that starts `claude` without `--strict-mcp-config`, or `codex` without `--ignore-user-config`, is an error of `mcph.yaml`: they would load the MCP servers that are configured for you.
