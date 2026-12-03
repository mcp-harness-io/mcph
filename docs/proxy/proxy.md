# Recording & Relays

`mcph proxy` sits between an MCP client and a server and records everything the two say to each other. The client does not need to know the proxy is there.

**`mcph.yaml` says which server it is.** Name a server of the file, and the proxy does the rest:

```console
$ mcph proxy --server orders
```

Whether that server is a `stdio` one that `mcph` starts, or an `http` one that runs somewhere, how it gets its environment and how it signs in are all in its entry of `mcph.yaml` (see [Configuration & Auth](../getting-started/configuration.md)), not in the command. The command only decides **how the client reaches the proxy**: over **stdio** (the default), where the client starts `mcph proxy` as a process, or over **HTTP** (`--transport http`), where the client connects to a URL.

| The client reaches the proxy | The server of `mcph.yaml` is | The proxy | The trace says |
|---|---|---|---|
| over stdio (default) | `stdio` | passes the bytes on | `passthrough` |
| over stdio (default) | `http` | relays the messages | `reserialized` |
| over HTTP (`--transport http`) | `http` | passes the requests and answers on | `passthrough` |
| over HTTP (`--transport http`) | `stdio` | not supported | |

To serve every server of `mcph.yaml` as one, see [The Gateway](gateway.md). What the proxy records, and how to read it, is on [Inspecting Traces](traces.md). Without a `mcph.yaml` the proxy can also run a command you give it, see [Without `mcph.yaml`](#without-mcphyaml).

This page uses a small client, [`examples/client`](https://github.com/mcp-harness-io/mcph/tree/main/examples/client), so that there is traffic to record. It connects to a server, lists the tools and calls the ones you name. It stands in for Claude Desktop, Cursor or VS Code, which start a server as a process, or connect to it by URL.

## The server in `mcph.yaml`

The global `-c` goes before the command (the default is `./mcph.yaml`). The two kinds of server, as the proxy uses them:

**A `stdio` server** is run with the `command` and `args` of its entry, in the directory of `mcph.yaml`, and with the environment the entry gives it: the minimal one plus `env_file` and `env`, as `mcph doctor run` starts it (see [Environment & Secrets](../getting-started/environment.md)). A client that has none of your shell's variables still gets them from `mcph.yaml` and your `.env`.

**An `http` server** is reached over Streamable HTTP with the `auth` of its entry. With no `auth`, nothing is sent. With `type: bearer`, the token comes from the environment *of the proxy* or, if that does not have it, from the `env_file` of the entry. With `type: oauth`, run `mcph server auth login NAME` first: the proxy sends the stored token and renews it with its refresh token whenever it has expired, also in the middle of a session, and a login made in another terminal is used at once. See [Authentication Through the Proxy](auth.md) for how the client needs none of it, and [Authentication & OAuth](../checks/auth.md) for the sign-in itself.

The two servers of the examples:

- `orders`, a `stdio` server, in [`examples/orders-server`](https://github.com/mcp-harness-io/mcph/tree/main/examples/orders-server).
- `docs`, an `http` server with a bearer token, in [`examples/docs-server`](https://github.com/mcp-harness-io/mcph/tree/main/examples/docs-server). Start it with `DOCS_TOKEN=s3cret python server.py` in its folder.

## Over stdio

This is how most clients start a server: a process, with the protocol on its standard input and output. The proxy speaks MCP on its standard input and output as the server does, so whatever started the server starts the proxy instead.

=== "Shell"

    With the demo client, and the `orders` server (run from `examples/client`):

    ```console
    $ python client.py --call get_order '{"order_id": "1042"}' \
        -- mcph -c ../orders-server/mcph.yaml proxy --server orders
    mcph proxy: recording to /path/to/examples/orders-server/.mcph/traces/20261203T153703Z-3a4041.jsonl
    mcph proxy: proxying the server orders (stdio)
    connected to orders-server
    tools: get_order, list_orders, cancelOrder
    get_order({"order_id": "1042"}) -> Order 1042: shipped
    ```

    The first two lines are the proxy's, and the rest is the client's. The proxy says where the trace is on its standard error, which is also what a client shows in its server log. The trace is written next to the `mcph.yaml` you name, not where the client runs.

=== "mcp.json"

    A client such as Claude Desktop, Cursor or VS Code starts the server from its own configuration, so it starts `mcph` with the same arguments. This is the `mcpServers` format of `.mcp.json`, Cursor and Claude Desktop:

    ```json
    {
      "mcpServers": {
        "orders": {
          "command": "uvx",
          "args": ["mcph", "-c", "/path/to/mcph.yaml", "proxy", "--server", "orders"]
        }
      }
    }
    ```

[Inspecting Traces](traces.md) shows what the trace says.

### A server that is a process

The traffic of a `stdio` server goes through **byte for byte**, in both directions: the proxy changes nothing that the client or the server says. Around that:

- The server's standard error is the proxy's standard error. Anything the server logs shows up as it always did.
- Signals (Ctrl-C, terminate, hangup) are passed on to the server. When the client closes its input, the server's input is closed too.
- The proxy exits with the server's exit code: `128 + N` if signal `N` ended it, `127` if the command was not found, and `126` if it cannot be run.

### A server that is somewhere else

Towards an `http` server the proxy is a **relay**, not a pass-through:

- There is one session at the server for the whole session of the client, and the messages go through as they are, including the server's own requests to the client (sampling, roots, elicitation).
- The messages are parsed and sent on again, so the HTTP details are the proxy's, and the trace says `reserialized`.
- It ends when the client closes its input, after the server has answered what is still open (at most five seconds), and the session at the server is ended properly. A `SIGINT`, `SIGTERM` or `SIGHUP` ends it at once, with exit code `0` or `128 + N`.

**Not supported:** the older HTTP+SSE transport (a server with a separate `/sse` endpoint), which MCP has deprecated in favour of Streamable HTTP, and tool parameters that the newer protocol revision copies into HTTP headers.

### The token a client does not have

A client that starts `mcph` as a process gives it a minimal environment, so your shell's `DOCS_TOKEN` does not arrive. The proxy stops before it starts anything, and says which variable is missing:

```console
$ DOCS_TOKEN=s3cret python client.py --call search_docs '{"query": "mcph"}' \
    -- mcph -c ../docs-server/mcph.yaml proxy --server docs
Error: environment variable DOCS_TOKEN is not set (needed by auth.token)
could not talk to the server: Connection closed
```

(The last line is the demo client's: its server closed the connection.) Give the entry an `env_file` with the variable, and the client needs nothing in its own `env` setting:

```yaml title="mcph.yaml"
servers:
  - name: docs
    transport: http
    url: http://localhost:8080/mcp
    env_file: .env
    auth:
      type: bearer
      token: ${DOCS_TOKEN}
```

```ini title=".env"
DOCS_TOKEN=s3cret
```

```console
$ python client.py --call search_docs '{"query": "mcph"}' \
    -- mcph -c ../docs-server/mcph.yaml proxy --server docs
mcph proxy: recording to /path/to/examples/docs-server/.mcph/traces/20261203T145331Z-0cb100.jsonl
mcph proxy: proxying the server docs (http)
connected to docs-server
tools: search_docs
search_docs({"query": "mcph"}) -> 3 results for mcph
```

### A server that is down, or refuses

The proxy does not wait on a server of `mcph.yaml`. A server that is down, or that refuses a request, is **answered**: the client gets an error that says why and what to do, and the same text goes to the proxy's standard error. With the address of the entry changed to a port where nothing listens:

```console
$ python client.py --call search_docs '{"query": "mcph"}' \
    -- mcph -c ../docs-server/down.yaml proxy --server docs
mcph proxy: recording to /path/to/examples/docs-server/.mcph/traces/20261203T145344Z-c8e83d.jsonl
mcph proxy: proxying the server docs (http)
mcph proxy: cannot reach http://localhost:8099: ConnectError: All connection attempts failed
could not talk to the server: mcph proxy: cannot reach http://localhost:8099: ConnectError: All connection attempts failed
```

and with a token that the server rejects:

```console
mcph proxy: the server rejected the token in $DOCS_TOKEN (HTTP 401)
could not talk to the server: mcph proxy: the server rejected the token in $DOCS_TOKEN (HTTP 401)
```

An OAuth server that you have not signed in to says `mcph proxy: not logged in (run `mcph server auth login docs`)` the same way. These answers are in the trace too, as frames that start with `mcph proxy:`.

## Over HTTP

A client that connects by URL, instead of starting a process, needs `--transport http`. You start the proxy yourself, and it listens on a local address. The server it serves is a server of `mcph.yaml` that is an `http` one: `mcph.yaml` decides the server, as before, and only the side of the client changes.

```console
$ mcph -c ../docs-server/mcph.yaml proxy --server docs --transport http --port 9000
mcph proxy: recording to /path/to/examples/docs-server/.mcph/traces/20261203T145346Z-9ad50f.jsonl
mcph proxy: proxying the server docs (http)
mcph proxy: listening on http://127.0.0.1:9000/mcp
```

Then give the client that URL:

=== "Shell"

    The demo client takes it with `--url`, from another terminal:

    ```console
    $ python client.py --call search_docs '{"query": "mcph"}' --url http://127.0.0.1:9000/mcp
    connected to docs-server
    tools: search_docs
    search_docs({"query": "mcph"}) -> 3 results for mcph
    ```

=== "MCP Inspector"

    A tool that connects to a server by URL, such as the [MCP Inspector](https://github.com/modelcontextprotocol/inspector) or [MCPJam](https://github.com/MCPJam/inspector), works the same way. Start it, choose the **Streamable HTTP** transport and give it the URL of the proxy:

    ```bash
    npx @modelcontextprotocol/inspector     # then: Streamable HTTP, http://127.0.0.1:9000/mcp
    ```

    The Inspector does not need the token of the server: the proxy sends the `auth` of the entry, so the Inspector connects as if the server had no login. Everything you do in it, listing tools, calling one, is in the trace of the proxy, and `mcph trace print` shows it afterwards.

=== "mcp.json"

    For VS Code that is `.vscode/mcp.json`:

    ```json
    {
      "servers": {
        "docs": {
          "type": "http",
          "url": "http://127.0.0.1:9000/mcp"
        }
      }
    }
    ```

| Option | What it does |
|---|---|
| `--host HOST` | The address to listen on (default `127.0.0.1`). Only a loopback address, unless `--allow-remote` is given. |
| `--port N` | The port (default `8080`). `0` picks a free one; the URL is printed once the proxy accepts connections. A port that is taken stops the proxy at once, before a trace exists. |
| `--path PATH` | The URL path of the endpoint (default `/mcp`). |
| `--ready-file FILE` | A file that gets the URL once the proxy accepts connections, for a program that starts the proxy and has to wait for it. It is written whole, an old one is removed at the start, and it is removed again at the end. |
| `--allow-remote` | Allows a `--host` that is not a loopback address. |

**It is the server, as far as the client can tell.** A request goes to the URL of the entry as it is, and the answer (one JSON body, or an event stream) comes back as it is. `mcph` does not interpret the protocol, so both generations of Streamable HTTP (with or without the `initialize` handshake and a session id), streamed progress, the server's own requests to the client and resuming a stream with `Last-Event-ID` work as they do without the proxy. The trace says `passthrough`.

**`mcph` signs in for the client.** The `auth` of the entry (the stored OAuth token, renewed as it expires, or `token: ${NAME}`) replaces any `Authorization` header of the client, which therefore needs no login of its own. An entry without `auth` leaves the client's own header alone. A server that is down or refuses a request is answered with its HTTP status and an error that says why. Cookies and `Origin` of the client are not sent on, and `Set-Cookie` and `WWW-Authenticate` of the server are not sent back, so that a client does not start a sign-in of its own at the real server.

### Only you can reach it

The proxy uses your login of the server, so anyone who can reach it can use it. It listens on a loopback address and refuses any other `--host` unless you give `--allow-remote`. On loopback, a request whose `Host` or `Origin` is not a loopback name, which is what a web page does that has pointed its own name at `127.0.0.1`, is refused:

```console
$ curl -s -o /dev/null -w "%{http_code}\n" -H "Host: evil.example" -X POST http://127.0.0.1:9000/mcp
421
$ curl -s -o /dev/null -w "%{http_code}\n" -H "Origin: http://evil.example" -X POST http://127.0.0.1:9000/mcp
403
```

and the proxy says so:

```console
mcph proxy: refused a request for the host 'evil.example': only a loopback host name is answered
mcph proxy: refused a request from the origin 'http://evil.example': only a loopback origin is answered
```

### Ending it

`SIGINT`, `SIGTERM` or `SIGHUP` end it, with exit code `0`. It stops accepting connections, ends the event streams that clients keep open, lets requests in progress finish for up to five seconds (one that is still running then is answered with an error that says the proxy is shutting down), ends the sessions that the server opened, and ends the trace. A second signal does not wait.

**The trace is one for the whole run**, whichever clients come and go. The format has no field for which client a frame belongs to, so when several clients use the proxy at the same time their frames are interleaved, and a response's `latency_ms` can pair wrongly if two of them use the same request id at the same moment.

**Not supported:** a `stdio` server over HTTP (a client that connects by URL needs an `http` server in `mcph.yaml`), TLS, and CORS for web pages that call the proxy.

## Without `mcph.yaml`

To record a server that `mcph.yaml` does not describe, give the proxy its command after `--`. It is a `stdio` server, reached over stdio, and passed on byte for byte as above. There is no entry, so the server gets **the environment of the proxy** unchanged, and the client's own `env` setting is how it gets its variables.

=== "Shell"

    ```console
    $ python client.py --call get_order '{"order_id": "1042"}' --call cancelOrder '{"order_id": "1043"}' \
        -- mcph proxy -- python ../orders-server/server.py
    mcph proxy: recording to /path/to/examples/client/.mcph/traces/20261203T145310Z-0c650d.jsonl
    connected to orders-server
    tools: get_order, list_orders, cancelOrder
    get_order({"order_id": "1042"}) -> Order 1042: shipped
    cancelOrder({"order_id": "1043"}) -> Order 1043: cancelled
    ```

    The trace is in `.mcph/traces/` of the current directory.

=== "mcp.json"

    ```json
    {
      "mcpServers": {
        "orders": {
          "command": "uvx",
          "args": ["mcph", "proxy", "--", "python", "src/server.py"]
        }
      }
    }
    ```

A command that cannot be run is answered with the exit code of a shell:

```console
$ mcph proxy -- /nonexistent/cmd
mcph proxy: recording to .mcph/traces/20261203T145306Z-1a2b3c.jsonl
mcph proxy: cannot start '/nonexistent/cmd': No such file or directory
$ echo $?
127
```

A trace is never overwritten. `--trace-out` onto a file that exists stops with `Error: ... already exists; a trace is never overwritten` (exit `1`), and `mcph proxy` with no server at all says what to give (exit `2`).
