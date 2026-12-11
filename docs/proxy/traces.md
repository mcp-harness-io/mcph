# Inspecting Traces

Whatever `mcph proxy` serves, it records: every message between the client and the server goes to a **trace**, a file with one JSON object per line. `mcph trace print` reads it back in plain words.

## Where a trace is

By default a trace is `.mcph/traces/<session>.jsonl`, in the directory of the `mcph.yaml` you name with `-c` (or in the current directory, without one). The session is the time and a random suffix, `20261203T145310Z-0c650d`, so the files sort by time and never collide. The proxy says where it is, as the first thing it prints:

```console
--8<-- "examples/client/outputs/10a-proxy-no-config-first-line.txt"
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

Each `message` has the direction (MCP has requests both ways, so it is not the same as request or response), what the frame is (`request`, `notification`, `response`, `error`, or `invalid` for something that is not JSON-RPC), the frame itself in `payload`, and, for an answer, the `latency_ms` since its request. The exact fields are in the [trace format](../reference/trace-format.md), with a JSON Schema, so that you can write a reader of your own.

Two fields tell you how far to trust the recording:

- `proxy_mode` is `passthrough` when the proxy passed the bytes on untouched (a `stdio` server, and any server over HTTP), so the trace is what the two really exchanged. It is `reserialized` when the proxy read each message and wrote it again (an `http` server reached over stdio, and the gateway), so the bytes and the order of keys are the proxy's own. Do not compare the size of a frame with what a client logged.
- `redaction` says whether secrets were hidden, as below.

### Secrets

Secrets are hidden by default. The value of a key such as `authorization`, `api_key`, `token`, `password` or `cookie` is replaced by `"***"`, a bearer token or a JSON Web Token in any text too, and so is any secret that `mcph` itself knows, such as the token it sends to a server. `redacted` on a line counts what was hidden. With the demo client calling `get_order` with an `api_key` argument:

```console
--8<-- "examples/client/outputs/17-trace-redacted.txt"
```

`--no-redact` keeps the values, and `session_start` then says `"redaction": false`:

```console
--8<-- "examples/client/outputs/18-trace-not-redacted.txt"
```

Redaction finds what looks like a secret. It cannot find a password typed into an argument called `value`, so treat a trace as sensitive.

## Reading a trace

The traces that this page prints are kept in [`examples/client/traces`](https://github.com/mcp-harness-io/mcph/tree/main/examples/client/traces), so you can print them yourself: they are the traces of the runs on [Recording & Relays](proxy.md) and [The Gateway](gateway.md), copied there by `record.sh`.

```console
--8<-- "examples/client/outputs/19-trace-print.txt"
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
--8<-- "examples/client/outputs/20-trace-print-errors.txt"
```

The last line is `mcph`'s: the tool is not in the list that the server gave. That is what a client that guesses a name, or has an old list, looks like. This server answered with a tool error. Another would answer with a protocol error, and the trace says which.

Under `Problems` come the things that are not a call: **an error answer** to another request, **a request that was never answered**, and **a frame that is not JSON-RPC**. With the address of the `docs` server of the previous page changed to a port where nothing listens, the relay answered the client's requests with an error that says why, and the trace says it as well:

```console
--8<-- "examples/client/outputs/21-trace-print-down.txt"
```

`mcph trace print` exits with `0` when it could read the trace, whatever the problems it lists. It exits with `1` when it could not, and says where:

```console
--8<-- "examples/client/outputs/22-trace-print-junk.txt"
```

### A gateway's trace

A trace of [the gateway](gateway.md) holds two conversations: the client with the gateway, and the gateway with each server. `trace print` reads the client's side as it does the trace of one server, and says which tool of which server each call was for, in the form `server.tool`, with the name the client used next to it:

```console
--8<-- "examples/client/outputs/23-trace-print-gateway.txt"
```

Its `messages:` line counts the frames of each conversation. In the file, the frames **with** a `server` field are the gateway talking to that server, under the names the server knows (`pay`), and the frames **without** one are the client talking to the gateway (`billing_pay`). Leave out the ones with a `server` and you have what the client saw.

## Validating traces

In automated test workflows and CI pipelines, you can validate recorded traces deterministically with `mcph trace check`:

```bash
mcph trace check .mcph/traces/*.jsonl
```

`mcph trace check` validates:
- **Schema & Integrity:** JSON Lines validity matching `schemas/trace-event.schema.json`, monotonic `seq` counters, and monotonic timestamps.
- **Session Lifecycle:** Clean session start (`session_start`) and termination (`session_end`), and exit code `0` on wrapped processes.
- **Protocol Consistency:** Pairing of all JSON-RPC requests with responses, no dangling requests, and tool arguments matching advertised JSON schemas.
- **Error & Health:** Detects protocol errors, server crashes, and unredacted secrets.

```console
$ mcph trace check .mcph/traces/orders.jsonl
✓ .mcph/traces/orders.jsonl (valid: 8 messages in 381 ms)
```

### Options

- `--strict`: Fails (exit `1`) if any tool call returned `isError: true` or any request timed out.
- `--format json`: Emits machine-readable JSON summary for CI reports.

Exit codes:
- `0`: All traces passed validation.
- `1`: One or more traces failed validation or are corrupted.
- `2`: Bad arguments or file not found.

## Reading it with other tools

The trace is JSON Lines, so `jq` and a few lines of code are enough. For example, the line and the name of every tool call:

```console
--8<-- "examples/client/outputs/24-trace-jq.txt"
```

In Python, `mcph.trace` has `read_trace`, which reports the file and line of a bad event, and `analyze`, which is what `trace print` shows.
