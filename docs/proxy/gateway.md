# The Gateway

`mcph proxy --gateway` serves **every server of `mcph.yaml` as one**. The client is configured once, and sees the tools of all your servers. It is for a client, or an agent run, that has to work with several servers at the same time, and it is the way to try what happens when it does: two servers that both have a tool called `get_order`, a list of tools that is twice as long, a server that is down.

```bash
pip install 'mcph[gateway]'
```

The gateway is built on the server part of [FastMCP](https://gofastmcp.com), which only the `gateway` extra installs. Without it the command stops and says so, and every other command works as before:

```console
$ mcph proxy --gateway
Error: --gateway needs FastMCP's server part, which cannot be loaded here: install the gateway extra with pip install 'mcph[gateway]' (or run mcph with uvx --from 'mcph[gateway]' mcph ...)
```

## Two servers as one

[`examples/gateway`](https://github.com/mcp-harness-io/mcph/tree/main/examples/gateway) has two small servers, `orders` and `billing`. **Both have a tool called `get_order`.** `orders` is a `stdio` server that `mcph` starts. `billing` is an `http` server that you start yourself, as you would a server that runs somewhere else:

```yaml title="examples/gateway/mcph.yaml"
extends:
  - builtin:core

servers:
  - name: orders
    transport: stdio
    command: python
    args: ["orders.py"]
  - name: billing
    transport: http
    url: http://127.0.0.1:8081/mcp
```

```bash
cd examples/gateway
python billing.py &              # http://127.0.0.1:8081/mcp; PORT=9000 changes the port
```

The demo client of [Recording & Relays](proxy.md) stands in for the real one (run from `examples/client`):

```console
--8<-- "examples/client/outputs/13-gateway.txt"
```

In a client's configuration it is the same `mcpServers` entry as for [a server of `mcph.yaml` over stdio](proxy.md#over-stdio), with `--target gateway` (or `--gateway`) where `--target NAME` was:

```json
{
  "mcpServers": {
    "everything": {
      "command": "uvx",
      "args": ["--from", "mcph[gateway]", "mcph", "-c", "/path/to/mcph.yaml", "proxy", "--target", "gateway"]
    }
  }
}
```

A client that connects by URL starts the gateway itself, and adds `--transport http` (with the same options as the [listener](proxy.md#over-http) of one server, and the same protection: loopback only):

```console
--8<-- "examples/client/outputs/14-gateway-http-start.txt"
```

`--gateway` (or `--target gateway`) is for the whole of `mcph.yaml`: it cannot be combined with a specific `--target` or a command after `--`.

## How it works

To the client the gateway is **an MCP server of its own**, called `mcph`, that has the tools of all the servers. To each server it is **a client**, which opens **one session for the whole run**, when it starts: a `stdio` server is one process, not a new one for every request. A server uses what `mcph.yaml` says about it, as with `--target`: its command, directory, environment (`env`, `env_file`) and `auth`.

- **Everything is started first.** All the sessions are opened at the start, in parallel. If one cannot be opened, the gateway stops and names that server, rather than serve fewer tools than the client expects:

    ```console
    --8<-- "examples/client/outputs/12-gateway-billing-down.txt"
    ```

    The gateway exits with `1`, and the trace of the attempt is kept. (The last line is the demo client's, as on the page before.)

- **A call goes to its server.** The gateway takes the name of the server off the tool and sends the call to that server, with the name the server knows. What comes back, the progress messages, the log messages and the server's own requests to the client (sampling, roots, elicitation) are passed on to the client.
- **It ends like the proxy of one server:** when the client closes its input, or on `SIGINT`, `SIGTERM` or `SIGHUP`, with the sessions of all the servers closed properly.

Because the gateway is a server of its own, not a pass-through, the trace says `reserialized`.

## Names of tools

The gateway puts **the name of the server in front of every tool and prompt**: `get_order` of `orders` is `orders_get_order`, and the one of `billing` is `billing_get_order`. The client sees four tools where there were two and two, and a call to a name without its prefix fails, because no server of that name has such a tool:

```console
--8<-- "examples/client/outputs/15-gateway-unknown-tool.txt"
```

That is what you want a client to work with. To see **what happens without prefixes**, which is what a client sees when it is configured with the servers one by one and two tools collide, use `--no-namespace-tools`:

```console
--8<-- "examples/client/outputs/16-gateway-no-prefix.txt"
```

The gateway says which tools are hidden, and **the first server of `mcph.yaml` wins**: the order of `servers` decides. The client sees three tools, and `billing`'s `get_order` is out of reach. `--namespace-tools` is the default and does not need to be given.

## The trace of a gateway

A gateway trace holds **two conversations**, in the order the gateway saw them. A frame **with** a `server` field is the gateway talking to that server, under the names that server knows. A frame **without** one is the client talking to the gateway, with the prefixed names. [Inspecting Traces](traces.md) shows how `mcph trace print` tells them apart: it shows the tool as `billing.pay`, and `(called as billing_pay)` for the name the client used.

A gateway serves the servers of one `mcph.yaml`, all of them: there is no way to leave one out except to take it out of the file, or to name another file with `-c`.
