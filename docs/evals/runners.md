# Eval Runners

A **runner** is how one agent is run: the program, how it is told where your server is, and how `mcph` reads what it says. **They are the runners of [`mcph client-test`](../testing/runners.md), and nothing about them changes in a suite**: the presets `claude` (Claude Code) and `codex` (OpenAI Codex), the way each is started, what its result says, and [the sandbox](../testing/runners.md#the-sandbox) that keeps your own servers, shell and files out of the run. This page is about what a suite adds: runners that have names, and a command of your own as a runner.

A suite names its runners under its entry in `eval: suites:`, each with a name that the matrix, `--runner` and the results use (letters, digits, `_` and `-`):

```yaml title="runners: of examples/eval/mcph.yaml (cut)"
      runners:
        haiku: {preset: claude, model: haiku}
        luna: {preset: codex, model: gpt-6-luna}
```

The names are yours. `haiku` and `luna` are two runners, and two runners of the same preset with different models are as good as two presets: that is how models are compared ([Repeats & Matrix](repeats.md#the-matrix)).

| Key | Meaning |
|---|---|
| `preset` | `claude`: `claude -p`, in the sandbox. `codex`: `codex exec`, in the sandbox as far as `codex` allows. |
| `command` | The program and its arguments, as a list: an agent of your own, [below](#a-command-of-your-own). |
| `model` | The model: `--model` for a preset, `{model}` in a command. A matrix may choose another. |
| `timeout` | Seconds that a task may take, from the start of the agent to its end (default `120`). The agent and everything it started are stopped when the time is up. |
| `max_turns`, `max_budget_usd` | Only for `preset: claude`: the turns the agent may take (default `10`) and what one run may cost in dollars (default `1`). `codex exec` has neither, so they are refused for `preset: codex`: its only limit is the `timeout`. |

Exactly one of `preset` and `command` is given. The agent has to be installed and signed in on the machine that runs the eval, as for `client-test`.

Use small models while you write a suite. The model of `claude` is a name such as `haiku`, `sonnet` or `opus`, and a model of `codex` is a slug from `codex debug models` (the example uses `gpt-6-luna`, a fast and cheap one). They are what `--model` means in [Client Runners](../testing/runners.md#choosing-one), and the cell shows them: `luna/orders` is the runner `luna` against the server `orders`.

## A command of your own

A runner that is a `command` can be any agent that can be started from a program and told where its server is. It is the one thing a suite can do that `client-test` cannot:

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
