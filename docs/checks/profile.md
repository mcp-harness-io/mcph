# Token Profiling in Doctor

`mcph doctor run --profile` runs standard pre-flight diagnostic checks and outputs the estimated token footprint of every tool definition across all configured servers.

---

## Running the command

Pass `--profile` (or `-p`) to `mcph doctor run`:

```console
$ mcph doctor run --profile
Checking 2 servers from /path/to/mcph.yaml

orders
  OK     started in 85 ms (orders-server, MCP 2024-11-05), 3 tools
         tools token footprint: 940 tokens
           410 tokens (43.6%)  cancel_order
           310 tokens (33.0%)  list_orders
           220 tokens (23.4%)  get_order
  OK     core.tool_name_snake_case

billing
  OK     connected in 12 ms (MCP 2024-11-05), 2 tools
         tools token footprint: 650 tokens
           380 tokens (58.5%)  create_invoice
           270 tokens (41.5%)  get_invoice
  OK     core.tool_name_snake_case

All servers OK.
```

---

## Reading the output

Under each server report, the `--profile` flag displays:

1. **Total server tool footprint:**
   ```text
   tools token footprint: 940 tokens
   ```
   The cumulative token weight of all tool schemas and descriptions exposed by the server.

2. **Per-tool token ranking:**
   ```text
   410 tokens (43.6%)  cancel_order
   310 tokens (33.0%)  list_orders
   220 tokens (23.4%)  get_order
   ```
   Tools sorted in descending order by token weight, showing the exact token count and percentage share of the server's tool budget.

---

## When to use doctor profiling vs inspector

| Feature | `mcph doctor run --profile` | `mcph server inspect --profile` |
|---|---|---|
| **Primary Goal** | Automated pre-flight health checks & CI summaries | Interactive developer exploration & schema optimization |
| **Scope** | All servers in `mcph.yaml` | Single server (or `gateway`) |
| **Output Detail** | High-level token counts and percentage share per tool | Full parameter trees, docstrings, char/word stats, and 3.5–4.0 token ranges |
| **Rules Evaluated** | Yes (runs all pack rules under `extends`) | No (informational tool inspector) |
| **Exit Code** | Non-zero on rule errors or connection failures | Non-zero only on connection/config failure |

---

## Enforcing token budgets in CI

To fail or warn CI builds when tool schemas exceed token limits, configure a declarative rule in a pack using `assert.tool_tokens`:

```yaml title="packs/acme/rules/token_budget.yaml"
rules:
  - id: acme.tool_token_budget
    description: Server tool definitions must not exceed 4,000 tokens total and 1,000 tokens per tool.
    severity: warn
    assert:
      tool_tokens:
        max: 4000
        per_tool_max: 1000
```

When evaluated, `mcph doctor run` flags servers exceeding the thresholds:

```console
$ mcph doctor run
Checking 1 server from /path/to/mcph.yaml

orders
  OK     started in 85 ms (orders-server, MCP 2024-11-05), 3 tools
  WARN   acme.tool_token_budget: server tool definitions consume 5240 tokens (maximum 4000)

All servers OK, 1 warning.
```

Run with `--strict` in CI pipelines to turn warnings into build failures (exit code `1`).

---

## Next

- [Running Doctor](doctor.md): Core pre-flight checks, timeouts, and stderr diagnostics.
- [Tool Token Profiler](../inspect/profiler.md): Deep-dive token profiling and parameter tree optimization.
- [Rules](rules.md): Configuring rule severities and pack rules.
