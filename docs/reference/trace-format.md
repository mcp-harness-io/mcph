# Trace format

A **trace** is a recording of the MCP traffic that a proxy saw during one session: every JSON-RPC frame between a client and a server, in order, with timing. `mcph proxy` writes traces, and everything that analyses recorded traffic reads them, so the format is written down here and versioned.

The machine-readable form of this document is [trace-event.schema.json](https://github.com/mcp-harness-io/mcph/blob/main/schemas/trace-event.schema.json), the JSON Schema of one event. It is generated from the models in `mcph.trace.schema` (`python -m mcph.trace`, written to `schemas/trace-event.schema.json` of the repository), and a test fails if the file and the models disagree.

## File

- One file per session, by default `.mcph/traces/<session_id>.jsonl` (the session id is `YYYYMMDDTHHMMSSZ-xxxxxx`, for example `20261130T101503Z-3f9a1c`: sortable, and unique because of the random suffix). A proxy that serves clients by URL (`--transport http`) has one session for its whole run, whichever clients come and go.
- [JSON Lines](https://jsonlines.org/): UTF-8, one JSON object (an *event*) per line, lines separated by `\n`. Non-ASCII characters are written as `\uXXXX` escapes, so a line contains nothing but ASCII and a reader may split on `\n` alone.
- Every event is flushed as it is written. A session that was cut short (a crash, a kill) leaves a valid trace that has no `session_end`.
- The file is created readable only by its owner and is never overwritten. When it lives under a `.mcph` directory, that directory gets a `.gitignore` containing `*`: a trace holds tool arguments and results, which can be sensitive, and should not be committed by accident.

## Events

A session is one `session_start`, any number of `message` events, and (if it ended properly) one `session_end`. Fields whose value is null are left out of the line; a reader treats a missing field as null.

### Fields of every event

| Field | Type | Meaning |
|---|---|---|
| `type` | `session_start`, `message` or `session_end` | What the event is. |
| `schema_version` | integer | The version of this format, currently `1`. |
| `session_id` | string | The session the event belongs to. |
| `seq` | integer | 0 for `session_start`, then 1, 2, ... in the order the events were written. |
| `ts` | string | When it happened: UTC, `YYYY-MM-DDTHH:MM:SS.mmmZ`. |
| `elapsed_ms` | number | Milliseconds since the session started, from a clock that never goes back. Use it, not `ts`, for ordering and durations. |
| `proxy_mode` | `passthrough` or `reserialized` | How faithful the recording is. `passthrough`: the recorder forwarded the bytes untouched (for a `stdio` server the whole stream, for a proxy that serves a URL the body of every request and answer and the data of every event), so the trace is what client and server really exchanged. `reserialized`: the proxy parsed each message and wrote it again, so the bytes, the key order and the transport details are its own (towards an `http` server it speaks HTTP, whatever the client speaks), and a proxy that does more than relay, such as merging servers, shows the client its own version of them. Do not compare the sizes or the text of a frame with what a client logged. |

### `session_start`

| Field | Type | Meaning |
|---|---|---|
| `mcph_version` | string | The version of mcph that wrote the trace. |
| `upstream` | object | The server that is recorded: `transport` (`stdio` or `http`), and as they apply `name` (its name in `mcph.yaml`), `command` (the command line of a `stdio` server) and `url`. Missing for a proxy of several servers, which has `upstreams`. |
| `upstreams` | list of objects | For a proxy of several servers (`mcph proxy --gateway`): one object like `upstream` for each server, in the order of `mcph.yaml`. A trace has `upstream` or `upstreams`. |
| `namespace_tools` | boolean | For a gateway: whether the names of tools and prompts were prefixed with the name of the server (`orders_get_order`), so that a reader can tell which server a name the client used belongs to. |
| `redaction` | boolean | Whether secrets were hidden in this trace (see below). |

### `message`

One JSON-RPC frame, as the proxy saw it.

| Field | Type | Meaning |
|---|---|---|
| `direction` | `client_to_server` or `server_to_client` | Which way the frame went. MCP has requests in both directions (sampling, roots, elicitation), so this is not the same as request versus response. |
| `server` | string | Which upstream server the frame is to or from, when a proxy has several. In the trace of a gateway the frames between the gateway and a server have it, and the frames between the client and the gateway do not (see below). Missing when there is only one and it has no name. |
| `kind` | see below | What the frame is. |
| `method` | string | The method of a `request` or a `notification`. |
| `request_id` | integer or string | The JSON-RPC id of a `request`, `response` or `error`. Missing for notifications; an `error` may have no id (a parse error). |
| `payload` | any | The frame, parsed. For an `invalid` frame that is not JSON, the text of the line. |
| `size_bytes` | integer | The size of the frame as it was sent, without its newline, before redaction. |
| `latency_ms` | number | For a `response` or `error`: milliseconds since the request it answers (same server, opposite direction, same id). Missing if that request was not seen. |
| `redacted` | integer | How many values were hidden in `payload`. 0 when nothing was. |

Kinds:

| `kind` | The frame is |
|---|---|
| `request` | an object with a `method` and an `id` |
| `notification` | an object with a `method` and no `id` |
| `response` | an object with a `result` and an `id` |
| `error` | an object with an `error` and an `id` (which may be null) |
| `batch` | a JSON array (batching was dropped from the MCP specification, but older peers may still send it) |
| `invalid` | anything else: text that is not JSON, JSON that is not a JSON-RPC message, an `id` that is neither a string nor an integer |

A frame that is `invalid` is recorded as it is. A proxy that passes bytes on (`passthrough`) passes it on too, and never drops or alters traffic to keep a trace tidy. A proxy that parses messages (`reserialized`) cannot send it on: it answers the client with a JSON-RPC parse error, which is recorded as well.

A frame that the proxy makes itself, an error that says that the server cannot be reached or that the proxy is shutting down, is recorded like any other. Its text starts with `mcph proxy:`.

A proxy that serves several clients at once (`--transport http`) records all of them in the one trace, in the order it saw the frames. The format does not say which client a frame is from, and `latency_ms` pairs a response with a request by id, so two clients that use the same id at the same moment can be given each other's latency.

A gateway (`mcph proxy --gateway`) has two kinds of conversation in its one trace. The frames **without** a `server` are the conversation between the client and the gateway, which is a server of its own as far as the client can tell: the client's `initialize`, the merged list of tools with their prefixed names, its calls and the gateway's answers, recorded the way a proxy of one server records its client. The frames **with** a `server` are the conversation between the gateway and that server, which the gateway has as a client of its own, under the names that server knows. `direction` is seen from the client of each conversation: without a `server`, `client_to_server` is what the client says to the gateway; with one, it is what the gateway says to that server. Each conversation has its own session and its own request ids, so a response is paired with the request of the same conversation (the same `server`, or the client's side), which is what `latency_ms` is measured from. The two are interleaved in the order the gateway saw the frames: a call of the client comes before the calls that the gateway makes to the servers because of it, those before their answers, and the answers before the answer to the client. A reader that reads a proxy trace reads the client's side of a gateway trace the same way, by leaving out the frames that have a `server`.

Frames are recorded in the order the proxy read them, so a request comes before its response. A frame that could not be delivered because the other side had already gone is recorded all the same: it was sent.

### `session_end`

| Field | Type | Meaning |
|---|---|---|
| `exit_code` | integer | The exit code of the recorded server, if it is a process of the proxy and it exited (there is none for an `http` server). A server that a signal `N` ended is recorded as `128 + N`, as a shell shows it (`137` for SIGKILL, `143` for SIGTERM). A server that could not be started is `127` (the command was not found) or `126` (it cannot be run). |
| `messages` | integer | How many `message` events the trace has. |
| `duration_ms` | number | How long the session lasted. |

## Redaction

On by default (`--no-redact` turns it off, and `session_start.redaction` then says `false`). A hidden value is replaced by the string `"***"`, and `redacted` on the message says how many were replaced. These are hidden:

- the value of any object key named `authorization`, `proxy-authorization`, `access_token`, `refresh_token`, `id_token`, `client_secret`, `password`, `passwd`, `secret`, `api_key`, `token`, `cookie` or `set-cookie`, whatever the case, `-` or `_` (`Access-Token`, `accessToken` and `access_token` are the same key). The names must match in full: `maxTokens` and MCP's `progressToken` are not secrets. The whole value is replaced, even an object;
- a bearer token (`Bearer <token>`, in any case) and a JSON Web Token (`eyJ...` in three parts) wherever they appear in a string. To leave ordinary prose alone ("Use Bearer authentication"), a word after `Bearer` counts as a token only if it is at least 6 characters long and has a digit or one of `._~+/=-`, or if it is at least 20 characters long;
- any secret value that mcph itself knows, such as the token it sends to a server, wherever it appears in a string. A "secret" shorter than 6 characters is ignored, because replacing it would mangle ordinary text.

Redaction also covers the text of an `invalid` frame and the `upstream` of `session_start`. It cannot find a secret that does not look like one of the above, for example a password typed into a tool argument called `value`: treat a trace as sensitive.

## What is not recorded

Only JSON-RPC frames are. The server's stderr, HTTP headers and anything outside the protocol are not part of a trace. Frames are never truncated in this version; `size_bytes` is there so that a limit can be added later.

## Reading a trace

- Split the file on `\n`; skip empty lines.
- Ignore fields you do not know.
- Refuse a `schema_version` you do not know.
- A trace should start with `session_start`, have consecutive `seq` numbers and one `session_id`, and `elapsed_ms` should not decrease. A trace without `session_end` is incomplete but valid.
- To read what a client did, read the client's side: the frames without a `server`. Pair a request with its answer by the id, in the same conversation (same `server`, opposite `direction`).
- Who the client and the server are depends on the revision of the protocol. Until 2025-11-25 the client says it in `initialize` (`params.clientInfo`, and `protocolVersion`), and the server in the answer (`result.serverInfo`). The newer revision has no `initialize` (a client starts with `server/discover`, or with any request): the client puts `io.modelcontextprotocol/clientInfo` and `io.modelcontextprotocol/protocolVersion` in the `_meta` of its requests, and the server puts `io.modelcontextprotocol/serverInfo` in the `_meta` of its answers. A reader that wants to tell clients apart or to know which server it is reading should look in both places.

`mcph.trace` has a reader (`read_trace`) that reports the file and line of a bad event, and `check_trace` for the structure rules above.

### Which server and tool a call was for

A tool is written `server.tool`: the name of the server (as in `mcph.yaml`, letters, digits, `_` and `-`, so the first dot separates the two) and the tool's own name at that server. A reader finds it like this:

- In the trace of **one server** a call is for that server: `upstream.name`, if the trace has one (`mcph proxy --server NAME` records it, `mcph proxy -- COMMAND` does not), and the tool is the name the client used.
- In the trace of a **gateway** the client uses the names that the gateway gives. The tools that each server has are in its own conversation, in the answers to `tools/list` of the frames with that `server`. With `namespace_tools: true` the name is `<server>_<tool>`, so a reader makes the prefixed name of every tool of every server and looks the client's name up. A name that no server announced (a call to a tool that is not there) is traced by its prefix, taking the longest server name that fits. A name that two servers could own belongs to none of them: `a` with the tool `b_x` and `a_b` with the tool `x` are both `a_b_x`.
- With `namespace_tools: false` the names are the servers' own, and when two servers have the same tool the first server of `upstreams` is the one the gateway uses.

`mcph.trace.analyze` does all of this for a whole trace: the tools the client was offered, every tool call with its server, tool, arguments, answer and timing, how it ended (ok, a tool error with `isError`, a JSON-RPC error, or no answer), and the error answers and the requests without an answer that are not tool calls. `mcph trace print FILE` prints it.

## Versioning

`schema_version` is an integer, `1` to start. Adding an optional field, or a value to a list of kinds that readers are told to expect, does not change it, which is why readers ignore what they do not know. Removing or renaming a field, or changing its meaning, increases it, and a reader must refuse a version it does not know rather than guess.

## Example

```text title="a trace of four events, one JSON object per line"
{"type":"session_start","schema_version":1,"session_id":"20261130T101503Z-3f9a1c","seq":0,"ts":"2026-11-30T10:15:03.412Z","elapsed_ms":0.0,"proxy_mode":"passthrough","mcph_version":"0.3.0","upstream":{"transport":"stdio","command":["uv","run","python","src/server.py"]},"redaction":true}
{"type":"message","schema_version":1,"session_id":"20261130T101503Z-3f9a1c","seq":1,"ts":"2026-11-30T10:15:03.640Z","elapsed_ms":228.1,"proxy_mode":"passthrough","direction":"client_to_server","kind":"request","method":"tools/list","request_id":2,"payload":{"jsonrpc":"2.0","id":2,"method":"tools/list"},"size_bytes":46,"redacted":0}
{"type":"message","schema_version":1,"session_id":"20261130T101503Z-3f9a1c","seq":2,"ts":"2026-11-30T10:15:03.652Z","elapsed_ms":240.4,"proxy_mode":"passthrough","direction":"server_to_client","kind":"response","request_id":2,"payload":{"jsonrpc":"2.0","id":2,"result":{"tools":[]}},"size_bytes":46,"latency_ms":12.3,"redacted":0}
{"type":"session_end","schema_version":1,"session_id":"20261130T101503Z-3f9a1c","seq":3,"ts":"2026-11-30T10:15:09.001Z","elapsed_ms":5589.2,"proxy_mode":"passthrough","exit_code":0,"messages":2,"duration_ms":5589.2}
```

The golden files in `tests/trace/golden/` are complete sessions in this format that the tests write and read back byte for byte.
