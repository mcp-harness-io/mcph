# Running Doctor

`mcph doctor run` is the first thing to run against a server, and the command to put in CI. This page explains what it checks, how to read what it says, and how to choose which rules matter. A server that wants you to sign in has [its own page](auth.md).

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
$ mcph doctor run
Checking 1 server from /path/to/mcph.yaml

orders
  OK     started in 339 ms (orders-server, MCP 2026-07-28), 3 tools
  WARN   core.tool_name_snake_case: tool 'cancelOrder' is not snake_case (try 'cancel_order')

All servers OK, 1 warning.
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
$ mcph doctor run --timeout 0.1
Checking 1 server from /path/to/mcph.yaml

orders
  ERROR  timed out after 0.1 s while starting the server
  SKIP   core.tool_name_snake_case: mcph could not connect to the server

1 of 1 server failed.
```

The rules are skipped when there is no connection, so a failing server never hides behind a green rule. When a `stdio` server starts and then exits, `doctor` shows what it wrote to its standard error (see [Environment & Secrets](../getting-started/environment.md#minimal-environment)).

## Rules

The rules come from the packs under `extends`. `builtin:core` is the pack that ships with `mcph`; `mcph doctor rules` lists what it has, with the severity each rule has now, and starts no server:

```console
$ mcph doctor rules
Rules (settings from /path/to/mcph.yaml)

core (builtin:core)
  core.tool_name_snake_case  warn   Tool names are snake_case.
  oauth.metadata             error  The authorization server's metadata can be found and has an authorization and a token endpoint.
  oauth.issuer               error  The metadata's issuer is the authorization server the resource announced (a difference of only a trailing slash is a warning).
  oauth.pkce                 error  PKCE with S256 is advertised.
  oauth.registration         warn   Dynamic client registration is offered.
```

To change how serious a rule is, name it under `doctor.rules`, with `error`, `warn` or `off`:

```yaml title="mcph.yaml"
doctor:
  rules:
    core.tool_name_snake_case: error
    oauth.registration: off
```

An unquoted `off` is fine, even though YAML itself would read it as `false`, and the words may be written in any case. `mcph doctor rules` now shows the default next to a setting that changed:

```console
$ mcph doctor rules
Rules (settings from /path/to/mcph.yaml)

core (builtin:core)
  core.tool_name_snake_case  error (default: warn)  Tool names are snake_case.
  oauth.metadata             error                  The authorization server's metadata can be found and has an authorization and a token endpoint.
  oauth.issuer               error                  The metadata's issuer is the authorization server the resource announced (a difference of only a trailing slash is a warning).
  oauth.pkce                 error                  PKCE with S256 is advertised.
  oauth.registration         off (default: warn)    Dynamic client registration is offered.
```

A rule that is `error` fails the run, and one that is `off` is listed as `OFF` and does not run:

```console
$ mcph doctor run
Checking 1 server from /path/to/mcph.yaml

orders
  OK     started in 351 ms (orders-server, MCP 2026-07-28), 3 tools
  ERROR  core.tool_name_snake_case: tool 'cancelOrder' is not snake_case (try 'cancel_order')

1 of 1 server failed.
```

```console
$ mcph doctor run
Checking 1 server from /path/to/mcph.yaml

docs
  OK     connected in 28 ms (docs-server, MCP 2026-07-28), 1 tool
  OFF    core.tool_name_snake_case
  SKIP   oauth.metadata, oauth.issuer, oauth.pkce: not needed, the server accepted the connection
  OFF    oauth.registration

All servers OK.
```

(The second output is the [`docs-server`](https://github.com/mcp-harness-io/mcph/tree/main/examples/docs-server) example, with `core.tool_name_snake_case: off` and `oauth.registration: off`. The `oauth.*` rules only apply to an `http` server, and [Authentication & OAuth](auth.md#oauth-checks) says what they check.)

A rule id is checked against the loaded packs when the file is read, so a typo does not silently turn a rule off, and neither does a value that is not a severity:

```console
$ mcph doctor run
Error: Invalid config /path/to/mcph.yaml:
  doctor.rules: unknown rule 'oauth.registrations' (did you mean 'oauth.registration'?); known rules: core.tool_name_snake_case, oauth.metadata, oauth.issuer, oauth.pkce, oauth.registration
```

```console
$ mcph doctor run
Error: Invalid config /path/to/mcph.yaml:
  doctor.rules.core.tool_name_snake_case: Input should be 'error', 'warn' or 'off'
```

Both exit with `2`.

## Next

[Authentication & OAuth](auth.md): what `doctor` says when a server refuses `mcph`, the OAuth checks, and signing in with `mcph server auth login`.
