# Inspecting Traces

Whatever `mcph proxy` serves, it records: every message between the client and the server goes to a **trace**, a file with one JSON object per line. `mcph trace print` reads it back in plain words.

## Where a trace is

By default a trace is `.mcph/traces/<session>.jsonl`, in the directory of the `mcph.yaml` you name with `-c` (or in the current directory, without one). The session is the time and a random suffix, `20261203T145310Z-0c650d`, so the files sort by time and never collide. The proxy says where it is, as the first thing it prints:

```console
mcph proxy: recording to /path/to/examples/client/.mcph/traces/20261203T145310Z-0c650d.jsonl
```

- `--trace-out FILE` writes it elsewhere. It never overwrites a file.
- `.mcph/` gets a `.gitignore` that holds `*`, so a trace is not committed by accident. It holds the arguments and the results of every call, which can be sensitive.
- The file is readable by you alone, and every line is written to it as it happens: a session that is cut short (a crash, a kill) leaves a trace that can be read, without its closing line.

## What a trace holds

One session is a `session_start` line, one `message` line for every frame, and a `session_end` line. Here is a part of the trace of the demo client calling `get_order` (the other fields, and the other six messages, are left out where it says `...`):

```json title="the trace (shortened)"
{"type":"session_start","schema_version":1,"session_id":"20261203T145931Z-97b0cc","seq":0,"ts":"2026-12-03T14:59:31.576Z","elapsed_ms":0.0,"proxy_mode":"passthrough","mcph_version":"0.5.0","upstream":{"transport":"stdio","command":["python","../orders-server/server.py"]},"redaction":true}
{"type":"message", ... "seq":5, ... "direction":"client_to_server","kind":"request","method":"tools/call","request_id":3,"payload":{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"get_order","arguments":{"order_id":"1042"}, ...}},"size_bytes":358,"redacted":0}
{"type":"message", ... "seq":6, ... "direction":"server_to_client","kind":"response","request_id":3,"payload":{"jsonrpc":"2.0","id":3,"result":{"content":[{"text":"Order 1042: shipped","type":"text"}],"isError":false, ...}},"size_bytes":270,"latency_ms":0.826,"redacted":0}
{"type":"session_end","schema_version":1,"session_id":"20261203T145931Z-97b0cc","seq":9,"ts":"2026-12-03T14:59:31.985Z","elapsed_ms":409.033,"proxy_mode":"passthrough","exit_code":0,"messages":8,"duration_ms":409.033}
```

Each `message` has the direction (MCP has requests both ways, so it is not the same as request or response), what the frame is (`request`, `notification`, `response`, `error`, or `invalid` for something that is not JSON-RPC), the frame itself in `payload`, and, for an answer, the `latency_ms` since its request. The exact fields are in the [trace format](https://github.com/mcp-harness-io/mcph/blob/main/docs/trace-format.md), with a JSON Schema, so that you can write a reader of your own.

Two fields tell you how far to trust the recording:

- `proxy_mode` is `passthrough` when the proxy passed the bytes on untouched (a `stdio` server, and any server over HTTP), so the trace is what the two really exchanged. It is `reserialized` when the proxy read each message and wrote it again (an `http` server reached over stdio, and the gateway), so the bytes and the order of keys are the proxy's own. Do not compare the size of a frame with what a client logged.
- `redaction` says whether secrets were hidden, as below.

### Secrets

Secrets are hidden by default. The value of a key such as `authorization`, `api_key`, `token`, `password` or `cookie` is replaced by `"***"`, a bearer token or a JSON Web Token in any text too, and so is any secret that `mcph` itself knows, such as the token it sends to a server. `redacted` on a line counts what was hidden. With the demo client calling `get_order` with an `api_key` argument:

```console
$ grep -o '"arguments":{[^}]*}' .mcph/traces/*.jsonl
"arguments":{"order_id":"1042","api_key":"***"}
```

`--no-redact` keeps the values, and `session_start` then says `"redaction": false`:

```console
"arguments":{"order_id":"1042","api_key":"abc123"}
```

Redaction finds what looks like a secret. It cannot find a password typed into an argument called `value`, so treat a trace as sensitive.

## Reading a trace

```console
$ mcph trace print .mcph/traces/20261203T145931Z-97b0cc.jsonl
Trace 20261203T145931Z-97b0cc (.mcph/traces/20261203T145931Z-97b0cc.jsonl)
  recorded by mcph 0.5.0 (passthrough); complete: 8 messages in 409 ms, exit code of the server 0
  server: python ../orders-server/server.py (stdio, calls itself orders-server)
  client: demo-client 1.0, MCP 2026-07-28

Tools offered to the client (3): get_order, list_orders, cancelOrder
Requests of the client: server/discover 1, tools/list 1, tools/call 2

Tool calls (2: 2 ok):
  seq 5  get_order {"order_id":"1042"}
         ok, 0.8 ms, 270 B: Order 1042: shipped
  seq 7  cancelOrder {"order_id":"1043"}
         ok, 0.8 ms, 274 B: Order 1043: cancelled

Problems: none
```

It says, in this order:

1. **The session:** how it ended, how many messages and how long, and the exit code of the server if `mcph` started it.
2. **The two sides:** the server, with the name it gave itself, and the client, with the protocol revision they agreed on. (The older revisions say it in `initialize`, the newer in the `_meta` of every request. `mcph` looks in both.)
3. **The tools the client was offered**, and what kinds of requests it made.
4. **Every tool call**, with its arguments, how it ended, how long it took, how big the answer was and the start of its text. `seq` is the number of the frame in the trace, so you can find it with `grep` or `jq`.
5. **The problems**, if any.

### What went wrong

A call can end `ok`, in a `tool error` (the server answered, with `isError`), in a `protocol error` (a JSON-RPC error, with its code), or `unanswered`. Three calls, of which the second has no `order_id` and the third names a tool that does not exist:

```console
Tool calls (3: 1 ok, 2 tool error):
  seq 5  get_order {"order_id":"1042"}
         ok, 0.8 ms, 270 B: Order 1042: shipped
  seq 7  get_order {}
         tool error, 4.8 ms, 424 B: Error executing tool get_order: 1 validation error for get_orderArguments order_id Field required […
  seq 9  nope {}
         tool error, 1.0 ms, 215 B: Unknown tool: nope
         (the client had not been offered this tool)
```

The last line is `mcph`'s: the tool is not in the list that the server gave. That is what a client that guesses a name, or has an old list, looks like. This server answered with a tool error. Another would answer with a protocol error, and the trace says which.

Under `Problems` come the things that are not a call: **an error answer** to another request, **a request that was never answered**, and **a frame that is not JSON-RPC**. With the address of the `docs` server of the previous page changed to a port where nothing listens, the relay answered the client's requests with an error that says why, and the trace says it as well:

```console
$ mcph trace print .mcph/traces/20261203T145344Z-c8e83d.jsonl
Trace 20261203T145344Z-c8e83d (.mcph/traces/20261203T145344Z-c8e83d.jsonl)
  recorded by mcph 0.5.0 (reserialized); complete: 4 messages in 13 ms
  server: docs  http://localhost:8099/mcp (http)
  client: demo-client 1.0, MCP 2026-07-28

Tools offered to the client: none
Requests of the client: server/discover 1, initialize 1

Tool calls: none

Problems:
  - server/discover was answered with an error (seq 2): -32000 mcph proxy: cannot reach http://localhost:8099: ConnectError: All connection attempts failed
  - initialize was answered with an error (seq 4): -32000 mcph proxy: cannot reach http://localhost:8099: ConnectError: All connection attempts failed
```

`mcph trace print` exits with `0` when it could read the trace, whatever the problems it lists. It exits with `1` when it could not, and says where:

```console
$ mcph trace print junk.jsonl
Error: junk.jsonl:1: Invalid JSON: expected ident at line 1 column 2
```

### A gateway's trace

A trace of [the gateway](gateway.md) holds two conversations: the client with the gateway, and the gateway with each server. `trace print` reads the client's side as it does the trace of one server, and says which tool of which server each call was for, in the form `server.tool`, with the name the client used next to it:

```console
$ mcph trace print .mcph/traces/20261203T145523Z-c64c04.jsonl
Trace 20261203T145523Z-c64c04 (.mcph/traces/20261203T145523Z-c64c04.jsonl)
  recorded by mcph 0.5.0 (reserialized); complete: 22 messages in 458 ms
  gateway of 2 servers, tool names prefixed with the server
    orders   python orders.py (stdio, calls itself orders)
    billing  http://127.0.0.1:8081/mcp (http, calls itself billing)
  client: demo-client 1.0, MCP 2026-07-28
  messages: 6 between the client and the gateway, 7 with orders, 9 with billing

Tools offered to the client (4): orders_get_order, orders_list_orders, billing_get_order,
  billing_pay
Requests of the client: server/discover 1, tools/list 1, tools/call 1

Tool calls (1: 1 ok):
  seq 19  billing.pay {"amount":5}  (called as billing_pay)
          ok, 4.3 ms, 240 B: paid 5
```

Its `messages:` line counts the frames of each conversation. In the file, the frames **with** a `server` field are the gateway talking to that server, under the names the server knows (`pay`), and the frames **without** one are the client talking to the gateway (`billing_pay`). Leave out the ones with a `server` and you have what the client saw.

## Reading it with other tools

The trace is JSON Lines, so `jq` and a few lines of code are enough. For example, the line and the name of every tool call:

```console
$ jq -c 'select(.method == "tools/call") | [.seq, .payload.params.name]' .mcph/traces/*.jsonl
[5,"get_order"]
[7,"cancelOrder"]
```

In Python, `mcph.trace` has `read_trace`, which reports the file and line of a bad event, and `analyze`, which is what `trace print` shows.
