# Client Runners

A **runner** is the client that `mcph` starts to talk to your server: the program, how it is started, and how `mcph` reads what it says. `mcph client-test` and `mcph eval` use the same runners, so what you learn from one prompt here carries over to a suite of tasks there. There are two runners that ship with `mcph`, `claude` and `codex`, and a command of your own can be a third in a suite.

| | `claude` | `codex` |
|---|---|---|
| The client | Claude Code | OpenAI Codex |
| Started as | `claude -p`, the prompt on its standard input | `codex exec`, the prompt on its standard input |
| How it learns of your server | a client configuration file (`--mcp-config`) with one entry | the same entry, given as two `-c` overrides, because `codex` has no flag for a file |
| `--model` | `haiku`, `sonnet`, ... | a slug from `codex debug models` |
| Limits | `--timeout`, `--max-turns`, `--max-budget-usd` | `--timeout` only |
| The result says | turns and cost in dollars | tokens in and out |
| The sandbox | checked before it runs | watched while it runs, see [The Sandbox](#the-sandbox) |

Each needs its program on the `PATH`, signed in as you use it every day. `mcph` does not log in for them: a run is a session of your own client, with its own model, on your own plan or credit.

## Choosing one

```console
$ mcph client-test --prompt "..."                              # claude, the default
$ mcph client-test --runner codex --prompt "..."
$ mcph client-test --runner claude --model haiku --prompt "..."
```

`--max-turns` and `--max-budget-usd` are refused with `--runner codex`: `codex exec` has no such limit, so its only limit is `--timeout`. A model is whatever the client calls it. Without `--model` the client chooses its own.

The two do not behave the same with a server, which is the reason to try both. This is `codex` on the server of the previous page, asked where an order is:

```console
--8<-- "examples/client-test/outputs/4-codex.txt"
```

`codex` reports tokens where `claude` reports turns and cost, and it goes straight to the tools: the requests are `server/discover`, `tools/list` and `tools/call`. `claude` asks the server more at the start (`prompts/list`, `resources/list` and `subscriptions/listen` in the runs on [Testing with a Real Client](client-test.md)). Neither is wrong. A server that only works with one of them is something you want to know.

## The Sandbox

A client such as Claude Code or Codex has far more attached than the server you want to test. A plain `claude` or `codex` loads **the MCP servers that are configured for you** (a company's Jira server, say, with tools that create, edit and delete issues), its own tools (a shell, file tools, web access), plugins, hooks and your settings.

A test of your server has to run with **that server and nothing else**. Otherwise the client may answer from a tool you did not mean to test, and a client that can act would act on your files, your shell and your other servers, with your credentials, because a prompt told it to. So `mcph client-test` runs each client in a **sandbox**, and so does `mcph eval`, which uses the same two presets.

What the two presets keep out, and what they do not:

| | `claude` | `codex` |
|---|---|---|
| Your MCP servers | not loaded | not loaded |
| Shell and file tools | none | shell off, files cannot be written |
| Web access | none | web search off |
| Your settings, hooks, plugins, skills | none | none |
| Other agents | none | none |
| Questions to you | refused | read-only, nothing to ask |
| Where it runs | an empty temporary directory | an empty temporary directory |
| How `mcph` makes sure | it **asks the client first** what it has, and stops before anything runs | it **watches what the client does**, and stops it |

### Claude Code

`mcph` runs `claude -p` with:

- `--strict-mcp-config` and a configuration with the one server under test: no MCP server of yours is loaded.
- `--tools ""`: no built-in tool at all. Only the tools of the server under test may be used, without asking.
- `--restricted`, `--disable-slash-commands` and `--no-session-persistence`: none of your settings, skills or commands, and no session is saved.
- `--permission-prompts none`: nobody is there to answer, so whatever would ask is refused.
- `--max-turns` and `--max-budget-usd`: the limits of [the run](client-test.md#running-a-prompt).

`mcph` does not take the flags on trust. `claude` says first which MCP servers and tools it has, `mcph` reads that, and **stops the run at once, before the client does anything, with exit code `2`**, if there is anything but the server under test.

### Codex

`mcph` runs `codex exec` with:

- `--ignore-user-config` and `--ignore-rules`: your own MCP servers, plugins, hooks and execution rules are not loaded (the login stays, so the model is yours).
- `--sandbox read-only`: nothing can be written, and no shell command reaches the network.
- `--disable` for the shell (`shell_tool`, `unified_exec`), the connectors of a ChatGPT login (`apps`), `plugins`, `hooks`, `multi_agent`, and the image, computer and browser tools, and web search disabled.
- `--strict-config`: an option or a key that this `codex` does not know is an error, not something that is silently ignored.
- `--ephemeral`: no session files.

`codex` does not say which tools it has, so `mcph` cannot look first. It reads what the client **does**, and **stops the run at once, with exit code `2`**, if it runs a shell command, changes a file, searches the web, starts another agent, calls a tool of another MCP server, or does something `mcph` does not know (a newer `codex` may have a tool this version has never seen). The tool is reported when it starts, so it may already have run: the command line is what keeps it from doing harm, and the check is what tells you it happened. That is a weaker guarantee than the one for `claude`, and the comparison above is what to remember about it.

### When the sandbox is broken

A client that breaks the sandbox ends the run, **shows nothing** of the session, prints `Error: ...` that names what was found, and exits with `2`. A version of a client that does not know one of the flags makes the run fail, and one that writes another kind of output stops it: **a run never goes on without the check.**

### What it does not do

- **No way to loosen it.** There are no flags to let the client write files or run commands in a workspace, and no way to give it more than the server under test. The sandbox is what makes it safe to run a client that can act, against a server that can change things.
- **No client of your own here.** `client-test` knows `claude` and `codex`. A client that is a command of your own is a runner of a suite, where you say how it is run and the sandbox is yours to make.
- **It is not a security boundary against a hostile server.** The server under test runs as you, as every MCP server does, and what its tools return reaches the model. The sandbox keeps the client from doing more than your server lets it do, not your server from doing what it does.

## The same in a suite

`mcph eval` runs these runners too, for every task of a suite, in every cell of a matrix of runners, models and targets, as often as you say ([Evals](../evals/running.md)). The sandbox is the same, and so is what `mcph` records: the proxy records every run, and the same session checks hold it. A suite gives the runners names, and can add a runner that is a command of your own: any agent that can be started from a program and told where its server is. It runs without the sandbox of `mcph`, which is then yours to make. That is on [Eval Runners](../evals/runners.md).
