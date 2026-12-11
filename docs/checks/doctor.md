# Running Doctor

`mcph doctor` is the automated diagnostic engine and CI gatekeeper for your MCP servers.

After exploring tools, parameter schemas, and token consumption with the [Inspector](../inspect/inspector.md), `doctor` verifies that your servers start properly, negotiate the MCP protocol cleanly, and adhere to the diagnostic rules of your organization.

---

## The developer workflow

```
┌─────────────────────────────────────────────────────────────────────────┐
│ 1. INSPECT & PROFILE (Interactive Development)                          │
│    mcph server inspect orders                                           │
│    mcph server inspect orders --profile                                 │
│    • Explore tools, parameters, descriptions, and token footprints.     │
└────────────────────────────────────┬────────────────────────────────────┘
                                     │
                                     ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ 2. DIAGNOSE & VALIDATE (Doctor Health Checks)                           │
│    mcph doctor run                                                      │
│    mcph doctor run --profile                                            │
│    • Validate startup, protocol version, and evaluate pack rules.       │
└────────────────────────────────────┬────────────────────────────────────┘
                                     │
                                     ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ 3. CONTINUOUS CI GATES (Headless Automation)                            │
│    mcph doctor run --strict                                             │
│    • Enforce quality rules and token budgets in automated pipelines.    │
└─────────────────────────────────────────────────────────────────────────┘
```

---

## Quick command summary

| Command | Purpose |
|---|---|
| `mcph doctor run` | Runs pre-flight connectivity, handshake, and pack diagnostic rules. |
| `mcph doctor run --profile` | Displays token footprint breakdowns for tools on each server. |
| `mcph doctor run --strict` | Treats warnings as errors (exit code `1`) for CI pipelines. |
| `mcph doctor rules` | Lists all loaded rules and their active severity settings. |

---

## Doctor topics

- **[Diagnostic Checks](checks.md):** Step-by-step check execution, reading output markers (`OK`, `WARN`, `ERROR`), handling timeouts, and troubleshooting stderr logs.
- **[Token Profiling](profile.md):** Auditing tool token footprints and enforcing token budgets during doctor runs.
- **[Rules](rules.md):** Configuring rule severities in `mcph.yaml` and authoring custom declarative rules.
- **[Authentication & OAuth](auth.md):** Verifying OAuth 2.1 protected resource metadata, PKCE support, and headless token acquisition.
