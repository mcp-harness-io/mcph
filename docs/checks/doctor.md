# Running Doctor

`mcph doctor run` is the first thing to run against a server, and the command to put in CI. This page explains what it checks and how to read what it says. The rules it applies are on [Rules](rules.md), and a server that wants you to sign in has [its own page](auth.md).

## How it works

For each server of `mcph.yaml`, in order, it:

1. starts the server (`stdio`), or connects to it (`http`, which must already be running);
2. completes the MCP handshake, and notes the server's name, its version and the protocol version it speaks;
3. lists the server's tools. It calls no tool;
4. checks what it found against the rules of the packs under `extends`;
5. if the server asks for authentication, explains why it refused and looks at the OAuth setup it announces (see [Authentication & OAuth](auth.md)).

Each server gets `--timeout` seconds (default 30) to start and answer, and a server that fails does not stop the others.

## Reading the output

This is the [`orders-server`](https://github.com/mcp-harness-io/mcph/tree/main/examples/orders-server) example, which has three tools and one badly named:

```console
--8<-- "examples/orders-server/outputs/3-doctor-run.txt"
```

The first line under the server says whether it started (`stdio`) or connected (`http`), how long that took, what the server calls itself and the protocol version, and how many tools it has. The lines after it are the rules, one line for each finding:

| Marker | Meaning |
|---|---|
| `OK` | The rule ran and found nothing. |
| `WARN` | The rule found a problem that does not fail the run. |
| `ERROR` | The rule found a problem, or the server could not be reached. This fails the run. |
| `OFF` | The rule is switched off in `mcph.yaml`. |
| `SKIP` | The rule could not run, or was not needed. Skipped rules that have the same reason share one line. |

The last line sums up: `All servers OK`, with the count of warnings if there are any, or `1 of 2 servers failed`.

### Exit codes

| Exit code | When |
|---|---|
| `0` | Every server is OK. Warnings are allowed. |
| `1` | A server failed. With `--strict`, warnings fail the run too. |
| `2` | `mcph.yaml` is invalid or missing, so nothing was checked. |

`--strict` is for CI: a job that should also fail on a warning runs `mcph doctor run --strict`.

### Timeouts and start failures

`--timeout SECONDS` limits how long each server may take to start and answer:

```console
--8<-- "examples/orders-server/outputs/5-doctor-run-timeout.txt"
```

The rules are skipped when there is no connection, so a failing server never hides behind a green rule. When a `stdio` server starts and then exits, `doctor` shows what it wrote to its standard error (see [Environment & Secrets](../getting-started/environment.md#minimal-environment)).

### Tool token profiling and inspection

To see the estimated token footprint of tool definitions on each server, pass `--profile` (or `-p`):

```console
$ mcph doctor run --profile
```

For interactive schema inspection, tool parameter details, and schema export, use `mcph server inspect`:

```console
$ mcph server inspect orders
$ mcph server inspect orders --profile
$ mcph server inspect orders --json
$ mcph server inspect gateway
```

## Next

[Rules](rules.md): what a rule is, the rules of the core pack, and how to change how serious a rule is or turn it off.

[Authentication & OAuth](auth.md): what `doctor` says when a server refuses `mcph`, the OAuth checks, and signing in with `mcph server login`.
