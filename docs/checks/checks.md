# Diagnostic Checks

`mcph doctor run` evaluates all configured MCP servers against the rules defined by packs in `extends`.

---

## How it works

For each server in `mcph.yaml`, in order, `doctor`:

1. **Starts or connects:** Launches the `stdio` server process or connects to the `http` server (which must already be running).
2. **Completes MCP Handshake:** Notes the server name, version, and negotiated MCP protocol version.
3. **Queries Tools:** Calls `tools/list` to retrieve tool definitions (calling no tools).
4. **Evaluates Rules:** Runs the diagnostic rules provided by the packs listed under `extends` (see [Rules](rules.md)).
5. **Probes Authentication:** If an HTTP server rejects the connection, inspects the OAuth 2.1 challenge and protected resource metadata (see [Authentication & OAuth](auth.md)).

Each server gets `--timeout` seconds (default: 30s) to start and answer. A failure on one server does not block remaining servers from being checked.

---

## Reading the output

Here is the [`orders-server`](https://github.com/mcp-harness-io/mcph/tree/main/examples/orders-server) example output, which has three tools and one naming issue:

```console
--8<-- "examples/orders-server/outputs/3-doctor-run.txt"
```

The first line under the server displays startup transport, latency in milliseconds, server identity, protocol version, and total tool count. Subsequent lines report rule evaluations:

| Marker | Meaning |
|---|---|
| `OK` | The rule ran and found no violations. |
| `WARN` | The rule found a problem (does not fail the run unless `--strict` is enabled). |
| `ERROR` | The rule found a fatal issue, or the server could not be reached. Fails the run. |
| `OFF` | The rule is explicitly disabled in `mcph.yaml`. |
| `SKIP` | The rule could not run or was not applicable (skipped rules with the same reason share a line). |

The summary line reports overall health: `All servers OK`, warning counts if present, or `1 of 2 servers failed`.

---

## Exit codes

| Exit code | When |
|---|---|
| `0` | Every server is OK (warnings permitted). |
| `1` | A server failed, or, with `--strict`, warnings were reported. |
| `2` | `mcph.yaml` is invalid, missing, or an unknown option was supplied. |

Use `--strict` in CI pipelines so that any warning fails the build:

```bash
mcph doctor run --strict
```

---

## Timeouts and start failures

`--timeout SECONDS` limits how long each server may take to start and respond:

```console
--8<-- "examples/orders-server/outputs/5-doctor-run-timeout.txt"
```

When a `stdio` server fails to start or exits prematurely, `doctor` captures and displays its standard error tail to assist in debugging:

```console
orders
  ERROR  failed while starting uv: No such file or directory
         server stderr:
           error: command not found
```

---

## Next

- [Profile](profile.md): Measure and display tool token footprint breakdowns.
- [Rules](rules.md): Configuring rule severities in `mcph.yaml`.
- [Authentication & OAuth](auth.md): Auditing OAuth 2.1 metadata and token status.
