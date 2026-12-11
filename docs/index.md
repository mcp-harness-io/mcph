# mcph

**MCP Harness** (`mcph`) is a language-agnostic CLI toolkit for developing, testing, and auditing MCP servers—whether run locally (Python, TypeScript/Node.js, Go, Rust, Java, C#, or standalone binaries) or accessed via external HTTP endpoints.

Each stage works independently or together as a pipeline:

- **Inspect** (`mcph server inspect`) — explore tool schemas and measure token consumption.
- **Check** (`mcph doctor`) — validate handshakes, tool definitions, and organizational rules in CI.
- **Proxy** (`mcph proxy`) — record live client-server traffic or unify multiple servers behind one gateway.
- **Eval** (`mcph eval`) — run real agents against task suites and score regressions.

Shareable **packs** bundle `doctor` rules and `eval` rubrics so every team's servers meet the same quality bar, regardless of implementation language.

## What it does

| You want to | Use | What happens |
|---|---|---|
| Interactively inspect exposed tools, parameter schemas, and token footprints | [`mcph server inspect`](inspect/inspector.md) | Connects to a server, lists its tools, parses parameter details, and measures token weights. |
| Profile tool token consumption and schema bloat | [`mcph server inspect --profile`](inspect/profiler.md) | Ranks tools by token footprint, reporting character/word counts and token estimation ranges. |
| Find out whether a server starts, answers and follows the rules | [`mcph doctor run`](checks/doctor.md) | Starts a `stdio` server, or connects to an `http` one, completes the handshake, lists its tools and checks them against rules. |
| Profile tool token footprints during pre-flight checks | [`mcph doctor run --profile`](checks/profile.md) | Displays aggregate tool token footprints and per-tool token breakdowns during doctor checks. |
| See which rules `doctor` applies, and how serious each one is | [`mcph doctor rules`](checks/rules.md#choosing-the-rules) | Lists the rules of the packs you use with the severity each has now. It starts no server. |
| Sign in to a server that uses OAuth | [`mcph server login`](checks/auth.md#signing-in) | Signs in through the browser and keeps the token, so that the other commands can use it. |
| See what a client and a server say to each other | [`mcph proxy`](proxy/proxy.md) | Sits between the two and records every message to a trace. |
| Give a client one endpoint for all your servers | [`mcph proxy --target gateway`](proxy/gateway.md) | Serves every server of `mcph.yaml` behind one endpoint, with the server's name in front of each tool. |
| Read a recording | [`mcph trace print`](proxy/traces.md#reading-a-trace) | Prints a trace in plain words: the tools offered, every call, what went wrong. |
| See what an agent makes of a server | [`mcph agent test`](agents/client-test.md) | Runs one prompt with an agent (`claude`, `codex`, or from `agents:`) against your server and shows the answer and the calls. |
| Know whether an agent still does the job after a change | [`mcph eval run`](evals/running.md) | Runs tasks with an agent, as often as you say, checks each session and, if you ask for it, has a judge score it. |
| Compare two runs | [`mcph report diff`](evals/report-diff.md) | Says which tasks stopped passing, and which scores fell. |
| Add your own checks | [`mcph pack`](extending/packs.md) | Packs hold rules for `doctor` and rubrics for `eval`. |

## Install

`mcph` needs Python 3.12 or newer.

```bash
pip install mcph                # Python 3.12+
uvx mcph --help                 # or run it without installing
pip install 'mcph[gateway]'     # with the gateway (mcph proxy --gateway)
```

```console
$ mcph --version
mcph 0.8.0
```

## Quick start

`mcph` works with an MCP server written in any language. It either starts the server itself, from a command, or connects to one that is already running at a URL. `mcph.yaml` says which, for each server. There are two steps: describe your server, then check it.

### Describe your server

`mcph init` writes a starter `mcph.yaml`. Tell it how your server starts, whatever it is written in:

```console
--8<-- "examples/orders-server/outputs/1-init-node.txt"
```

It writes one `stdio` server, named `my-server`. Give it a name of your choice (`orders` below). The entry depends on how your server starts:

=== "Python"

    ```yaml
    servers:
      - name: orders
        transport: stdio
        command: python
        args: ["src/server.py"]
    ```

=== "Node.js"

    ```yaml
    servers:
      - name: orders
        transport: stdio
        command: node
        args: ["dist/server.js"]
    ```

=== "Java"

    ```yaml
    servers:
      - name: orders
        transport: stdio
        command: java
        args: ["-jar", "target/orders-server.jar"]
    ```

=== "Rust"

    ```yaml
    servers:
      - name: orders
        transport: stdio
        command: ./target/release/orders-server
    ```

=== "Running at a URL"

    A server that is already running, on your machine or somewhere else, needs no command. Write its Streamable HTTP endpoint:

    ```yaml
    servers:
      - name: orders
        transport: http
        url: https://orders.example.com/mcp
    ```

    If it wants a token, [Configuration & Auth](getting-started/configuration.md#authentication) shows how to give it one.

A `stdio` command runs from the directory that holds `mcph.yaml`. The entries above are what `mcph init --server-cmd` writes for these commands (the Node.js, Java and Rust ones were not run against a server of that language: `mcph` only starts the command).

Add `extends: [builtin:core]` above `servers`, as `mcph init` does. It lists the packs whose rules `doctor` checks, and `builtin:core` is the one that ships with `mcph`. Without a pack there is no rule.

### Check it

```console
$ mcph doctor run
```

`doctor` starts each `stdio` server (or connects to each `http` one), completes the MCP handshake, lists the tools and checks them against the rules. This is what it says about the example server, which has three tools:

```console
--8<-- "examples/orders-server/outputs/3-doctor-run.txt"
```

The server started and listed 3 tools (`OK`). The rule `core.tool_name_snake_case` found a tool name that is not `snake_case` (`WARN`). A warning does not fail the run: the exit code is `0`. To make the rule fail the run, set it to `error` in a `doctor` section:

```yaml title="mcph.yaml"
doctor:
  rules:
    core.tool_name_snake_case: error   # or warn, or off
```

(`strict.yaml` of the example is its `mcph.yaml` with this section, so the next command names it with `-c`.)

```console
--8<-- "examples/orders-server/outputs/4-doctor-run-strict.txt"
```

Now the exit code is `1`, which fails a CI job. `mcph doctor rules` lists every rule with its severity, without starting a server.

### Example server

[`examples/orders-server`](https://github.com/mcp-harness-io/mcph/tree/main/examples/orders-server) is the server used on these pages, with its `mcph.yaml`. It is written in Python with the [official Python SDK](https://github.com/modelcontextprotocol/python-sdk), because that is short to read. Its last tool is named `cancelOrder` on purpose.

```bash
pip install mcph "mcp>=2"
git clone https://github.com/mcp-harness-io/mcph
cd mcph/examples/orders-server
mcph doctor run
```

??? example "The example server and its `mcph.yaml`"

    ```python title="examples/orders-server/server.py"
    --8<-- "examples/orders-server/server.py"
    ```

    ```yaml title="examples/orders-server/mcph.yaml"
    --8<-- "examples/orders-server/mcph.yaml"
    ```

[`examples/`](https://github.com/mcp-harness-io/mcph/tree/main/examples) has two more, used by the pages on [Environment & Secrets](getting-started/environment.md) and [Configuration & Auth](getting-started/configuration.md).

!!! note "About the examples"
    The output on these pages was made by running `mcph` against the servers of `examples/`. The start times differ from machine to machine, and a path is written as `/path/to/`.

## Next steps

- **[Configuration & Auth](getting-started/configuration.md):** every key of `mcph.yaml`, the two kinds of server and how to authenticate to an `http` one.
- **[Environment & Secrets](getting-started/environment.md):** how the variables and secrets that a server needs get to it.
- **[CLI Reference](getting-started/cli.md):** every command and option, and the exit codes.
