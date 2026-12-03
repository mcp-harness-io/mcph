# mcph

**MCP Harness** checks an MCP server the way a real client sees it. It tells you what is wrong with a server, records what a client and a server say to each other, and runs an agent against the server to see whether it can do its job.

!!! warning "Early development"
    The commands and `mcph.yaml` may still change between 0.x releases.

## What it does

| You want to | Use | What happens |
|---|---|---|
| Find out whether a server starts, answers and follows the rules | `mcph doctor run` | Starts a `stdio` server, or connects to an `http` one, completes the handshake, lists its tools and checks them against rules. |
| Sign in to a server that uses OAuth | `mcph server auth login` | Signs in through the browser and keeps the token, so that the other commands can use it. |
| See what a client and a server say to each other | `mcph proxy` | Sits between the two and records every message to a trace. |
| Give a client one endpoint for all your servers | `mcph proxy --gateway` | Serves every server of `mcph.yaml` behind one endpoint, with the server's name in front of each tool. |
| Read a recording | `mcph trace print` | Prints a trace in plain words: the tools offered, every call, what went wrong. |
| See what an agent makes of a server | `mcph client-test` | Runs one prompt with an agent (`claude` or `codex`) against your server and shows the answer and the calls. |
| Know whether an agent still does the job after a change | `mcph eval` | Runs tasks with an agent, as often as you say, checks each session and, if you ask for it, has a judge score it. |
| Compare two runs | `mcph report diff` | Says which tasks stopped passing, and which scores fell. |
| Add your own checks | `mcph pack` | Packs hold rules for `doctor` and rubrics for `eval`. |

## Install

mcph needs Python 3.12 or newer.

```bash
pip install mcph                # Python 3.12+
uvx mcph --help                 # or run it without installing
pip install 'mcph[gateway]'     # with the gateway (mcph proxy --gateway)
```

```console
$ mcph version
mcph 0.5.0
```

## Quick start

The example needs a server. If you do not have one, this is a small one built with the [official Python SDK](https://github.com/modelcontextprotocol/python-sdk) (`pip install mcp`). Save it as `src/server.py`. Its last tool is named `cancelOrder` on purpose: the first rule of mcph will have something to say about it.

```python title="src/server.py"
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("orders-server")


@mcp.tool()
def get_order(order_id: str) -> str:
    """Look up an order by its id."""
    return f"Order {order_id}: shipped"


@mcp.tool()
def list_orders(customer: str) -> list[str]:
    """List the orders of a customer."""
    return ["1042", "1043"]


@mcp.tool()
def cancelOrder(order_id: str) -> str:
    """Cancel an order."""
    return f"Order {order_id}: cancelled"


if __name__ == "__main__":
    mcp.run()
```

`mcph init` writes a starter `mcph.yaml` that says how to start it:

```console
$ mcph init --server-cmd "python src/server.py"
Created /path/to/mcph.yaml
Edit the server entries, then run `mcph doctor run`.
```

Open the file and give the server a name of your choice (`orders` here):

```yaml title="mcph.yaml"
extends:
  - builtin:core

servers:
  - name: orders
    transport: stdio
    command: python
    args: ["src/server.py"]
```

`extends` lists the packs whose rules `doctor` checks, and `builtin:core` is the one that ships with mcph. Without a pack there is no rule. Now check the server:

```console
$ mcph doctor run
Checking 1 server from /path/to/mcph.yaml

orders
  OK     started in 328 ms (orders-server, MCP 2026-07-28), 3 tools
  WARN   core.tool_name_snake_case: tool 'cancelOrder' is not snake_case (try 'cancel_order')

All servers OK, 1 warning.
```

The server started and listed 3 tools (`OK`). The rule `core.tool_name_snake_case` found a tool name that is not `snake_case` (`WARN`). A warning does not fail the run: the exit code is `0`. To make the rule fail the run, set it to `error` in a `doctor` section:

```yaml title="mcph.yaml"
doctor:
  rules:
    core.tool_name_snake_case: error   # or warn, or off
```

```console
$ mcph doctor run
Checking 1 server from /path/to/mcph.yaml

orders
  OK     started in 336 ms (orders-server, MCP 2026-07-28), 3 tools
  ERROR  core.tool_name_snake_case: tool 'cancelOrder' is not snake_case (try 'cancel_order')

1 of 1 server failed.
```

Now the exit code is `1`, which fails a CI job. `mcph doctor rules` lists every rule with its severity, without starting a server.

!!! note "About the examples"
    The output on these pages was made by running mcph 0.5.0 against the servers shown. The start times differ from machine to machine, and a path is written as `/path/to/`.

## Where to go next

- **[Configuration & Auth](getting-started/configuration.md):** every key of `mcph.yaml`, the two kinds of server and how to authenticate to an `http` one.
- **[Environment & Secrets](getting-started/environment.md):** how the variables and secrets that a server needs get to it.
- **[CLI Reference](getting-started/cli.md):** every command and option, and the exit codes.
