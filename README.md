# mcph

[![PyPI](https://img.shields.io/pypi/v/mcph)](https://pypi.org/project/mcph/)
[![Python versions](https://img.shields.io/pypi/pyversions/mcph)](https://pypi.org/project/mcph/)
[![Coverage](https://raw.githubusercontent.com/mcp-harness-io/mcph/python-coverage-comment-action-data/badge.svg)](https://github.com/mcp-harness-io/mcph/tree/python-coverage-comment-action-data)
[![Documentation](https://img.shields.io/badge/docs-latest-blue.svg)](https://mcp-harness-io.github.io/mcph/latest/)

Inspect tool schemas and token footprints, run pre-flight diagnostics, watch a real client, and measure whether an agent succeeds.

**MCP Harness** (`mcph`) is a **language-agnostic** command-line toolkit for developers who build MCP servers (in Python, TypeScript / Node.js, Go, Rust, Java, C#, or standalone binaries).

- **Inspect & Profile (`mcph server inspect`):** Interactively inspect exposed tools, parameter schemas, docstrings, and analyze token consumption footprints before connecting agents.
- **Diagnose & Lint (`mcph doctor`):** Verify startup, MCP protocol negotiation, tool schema validity, and OAuth 2.1 metadata against lint rules.
- **Record & Gateway (`mcph proxy`):** Capture raw client-server traffic into `.jsonl` traces or serve multiple servers behind a single unified gateway.
- **Test & Evaluate (`mcph agent test` & `mcph eval`):** Test single prompts in a secure sandbox or run multi-turn scored eval matrices across LLMs with automated LLM-as-a-judge scoring.

Packs carry the diagnostic rules and evaluation rubrics of your organization, ensuring all servers meet the same quality bar regardless of implementation language.

> **Early development:** Commands and `mcph.yaml` may still change between 0.x releases.

## Install

```bash
pip install mcph                # Python 3.12+
uvx mcph --help                 # or run directly without installing
pip install 'mcph[gateway]'     # with multi-server gateway support
```

## Quick start

### 1. Initialize
`mcph` works with MCP servers implemented in **any language**. Generate a starter `mcph.yaml` for your server:

```bash
mcph init --server-cmd "uv run python src/server.py"
mcph init --template multi-server   # or --template oauth
```

`mcph.yaml` describes your `stdio` (Python, Node.js, Rust, Go, Java, Docker/binary) and `http` servers:

```yaml
# yaml-language-server: $schema=https://mcp-harness-io.github.io/mcph/latest/schemas/mcph.schema.json
extends:
  - builtin:core               # rules and default rubrics

servers:
  - name: orders
    transport: stdio
    command: uv
    args: ["run", "python", "src/server.py"]
    env_file: .env             # dotenv file for secrets
    env:
      API_KEY: ${API_KEY}      # passed from environment
  - name: search
    transport: stdio
    command: node              # any custom command: Node.js, Rust, Go, binary
    args: ["dist/server.js"]
  - name: docs
    transport: http            # Streamable HTTP server (remote or command-backed local)
    url: http://localhost:8080/mcp
    auth:
      type: bearer
      token: ${DOCS_TOKEN}
```

*Docs:* [Configuration & Auth](https://mcp-harness-io.github.io/mcph/latest/getting-started/configuration/) · [Environment & Secrets](https://mcp-harness-io.github.io/mcph/latest/getting-started/environment/) · *Examples:* [`examples/orders-server`](https://github.com/mcp-harness-io/mcph/tree/main/examples/orders-server), [`examples/orders-with-key`](https://github.com/mcp-harness-io/mcph/tree/main/examples/orders-with-key), [`examples/docs-server`](https://github.com/mcp-harness-io/mcph/tree/main/examples/docs-server)

### 2. Inspect & Profile Token Footprints
In MCP, tool schemas and descriptions are injected into the context window on **every single interaction turn**. Inspect tools, parameters, and analyze token consumption before connecting models:

```console
$ mcph server inspect orders
Server:   orders (stdio)
Identity: orders-server 1.0.0
Protocol: MCP 2024-11-05
Startup:  85 ms
Tools:    3 tools, 940 estimated tokens

## get_order (220 tokens) [read-only]
### Parameters (180 tokens)
  - order_id (string, required): The unique UUID of the order.
### Tool Description (40 tokens)
Fetch order details by order_id.

## list_orders (310 tokens) [read-only]
### Parameters (260 tokens)
  - customer_id (string, optional): Filter by customer ID.
  - status (enum: pending, shipped, cancelled, optional)
  - limit (integer, optional, default: 20)
### Tool Description (50 tokens)
Search orders with filtering and pagination.
```

Profile tool schema weight rankings to identify bloated docstrings or deeply nested schemas:

```console
$ mcph server inspect orders --profile
Server:   orders (stdio)
Startup:  85 ms
Tools:    3 tools, 940 estimated tokens
Stats:    3572 chars, 412 words, est: 893-1021 tokens

Token Profile:

1. cancel_order  — 410 tokens (43.6%) [█████]
   ├─ stats:        1560 chars, 180 words, est: 390-446 tokens
   ├─ description:  50 tokens
   └─ input_schema: 360 tokens

2. list_orders   — 310 tokens (33.0%) [████]
   ├─ stats:        1180 chars, 140 words, est: 295-337 tokens
   ├─ description:  50 tokens
   └─ input_schema: 260 tokens
```

*Docs:* [Inspector](https://mcp-harness-io.github.io/mcph/latest/inspect/inspector/) · [Tool Token Profiler](https://mcp-harness-io.github.io/mcph/latest/inspect/profiler/)

### 3. Diagnose with Doctor
Run automated pre-flight checks to verify startup, MCP handshake, tool naming conventions, and OAuth 2.1 metadata:

```console
$ mcph doctor run
Checking 1 server from /path/to/mcph.yaml

orders
  OK     started in 85 ms (orders-server, MCP 2024-11-05), 3 tools
  WARN   core.tool_name_snake_case: tool 'cancelOrder' is not snake_case (try 'cancel_order')

All servers OK, 1 warning.
```

Pass `--profile` to include tool token footprints in doctor runs: `mcph doctor run --profile`.

*Docs:* [Running Doctor](https://mcp-harness-io.github.io/mcph/latest/checks/doctor/) · [Configuring Rules](https://mcp-harness-io.github.io/mcph/latest/checks/rules/) · [OAuth & Auth Checks](https://mcp-harness-io.github.io/mcph/latest/checks/auth/) · *Examples:* [`examples/orders-server`](https://github.com/mcp-harness-io/mcph/tree/main/examples/orders-server), [`examples/oauth-server`](https://github.com/mcp-harness-io/mcph/tree/main/examples/oauth-server)

### 4. Test with a real agent
Ask an agent to use your server in a safe sandbox — no suite configuration needed:

```console
$ mcph agent test --agent claude --prompt "Where is order 1042?"
mcph agent test: running claude against orders: at most 120 s, 10 turns, $1
Ran claude in 3.8 s, exit code 0, 2 turns, $0.0068

Answer:
  Order 1042 has shipped.

Tools offered to the client (3): get_order, list_orders, cancelOrder

Tool calls (1: 1 ok):
  seq 13  orders.get_order {"order_id":"1042"}
          ok, 1.5 ms, 274 B: Order 1042: shipped

Problems: none

7 checks passed, 2 off.
```

*(You can also use `--agent codex`.)*

*Docs:* [Interactive Testing](https://mcp-harness-io.github.io/mcph/latest/agents/client-test/) · [The Sandbox & Presets](https://mcp-harness-io.github.io/mcph/latest/agents/sandbox/) · *Example:* [`examples/client-test`](https://github.com/mcp-harness-io/mcph/tree/main/examples/client-test)

### 5. Record traffic & gateway
Place `mcph proxy` between your MCP client (Cursor, Claude Desktop, VS Code) and server to record `.jsonl` traces, or serve multiple servers behind one gateway:

```bash
# In client configuration (stdio proxy):
mcph proxy -- uv run python src/server.py
mcph proxy --target gateway    # serve all servers in mcph.yaml behind one endpoint (needs mcph[gateway])
```

Inspect recorded traces and get session insights:

```console
$ mcph trace print .mcph/traces/orders.jsonl
Trace 20261203T184059Z-26cea3 (.mcph/traces/orders.jsonl)
  recorded by mcph 0.6.0; complete: 8 messages in 381 ms
  server: python src/server.py (stdio, 3 tools)
  client: demo-client 1.0, MCP 2026-07-28

Tools offered to the client (3): get_order, list_orders, cancelOrder
Requests of the client: server/discover 1, tools/list 1, tools/call 2

Tool calls (2: 2 ok):
  seq 5  orders.get_order {"order_id":"1042"}
         ok, 0.9 ms, 270 B: Order 1042: shipped
  seq 7  orders.cancelOrder {"order_id":"1043"}
         ok, 0.8 ms, 274 B: Order 1043: cancelled

Problems: none
```

*Docs:* [Proxy & Relays](https://mcp-harness-io.github.io/mcph/latest/proxy/proxy/) · [The Gateway](https://mcp-harness-io.github.io/mcph/latest/proxy/gateway/) · [Inspecting Traces](https://mcp-harness-io.github.io/mcph/latest/proxy/traces/) · [Trace Format](https://mcp-harness-io.github.io/mcph/latest/reference/trace-format/) · *Examples:* [`examples/client`](https://github.com/mcp-harness-io/mcph/tree/main/examples/client), [`examples/gateway`](https://github.com/mcp-harness-io/mcph/tree/main/examples/gateway)

### 6. Continuous evals in CI
Run multi-turn test suites against your server across models and repeated trials:

```console
$ mcph eval run
mcph eval: 4 runs: orders: 1 cell (haiku/orders) x 2 tasks x 2 repeats

Results of each task of orders in each cell:
                     haiku/orders
  where-is-my-order  1/2
  cancel-an-order    2/2

Mean scores of each task of orders in each cell:
                                     haiku/orders
  where-is-my-order  order-handling  0.75
  cancel-an-order    order-handling  0.75

Judge haiku: 4 rubrics judged, $0.0356, 4,097 tokens out.
1 of 4 traces failed.
```

Gate CI on regressions by comparing run reports:

```bash
mcph report diff .mcph/evals/base.json .mcph/evals/head.json --fail-on-regression
```

*Docs:* [Running Evals](https://mcp-harness-io.github.io/mcph/latest/evals/running/) · [Suite Files](https://mcp-harness-io.github.io/mcph/latest/evals/suites/) · [LLM Judges](https://mcp-harness-io.github.io/mcph/latest/evals/judges/) · [Comparing Reports](https://mcp-harness-io.github.io/mcph/latest/evals/report-diff/) · *Example:* [`examples/eval`](https://github.com/mcp-harness-io/mcph/tree/main/examples/eval)
1 of 4 traces failed.
```

Gate CI on regressions by comparing run reports:

```bash
mcph report diff .mcph/evals/base.json .mcph/evals/head.json --fail-on-regression
```

*Docs:* [Running Evals](https://mcp-harness-io.github.io/mcph/latest/evals/running/) · [Suite Files](https://mcp-harness-io.github.io/mcph/latest/evals/suites/) · [Comparing Reports & CI](https://mcp-harness-io.github.io/mcph/latest/evals/report-diff/) · *Example:* [`examples/eval`](https://github.com/mcp-harness-io/mcph/tree/main/examples/eval)

## Key features & documentation

Full guides, architecture details, and verified examples are on the **[Documentation Site](https://mcp-harness-io.github.io/mcph/latest/)**.

- **[Server Diagnostics (`mcph doctor`)](https://mcp-harness-io.github.io/mcph/latest/checks/doctor/)**  
  Pre-flight checks for `stdio` and Streamable HTTP servers. Validates handshake latency, tool schemas, RFC 9728 protected resource metadata, and OAuth 2.1 authorization servers (including automated `client_credentials` M2M).  
  *Docs:* [Server Checks](https://mcp-harness-io.github.io/mcph/latest/checks/doctor/) · [OAuth & Auth](https://mcp-harness-io.github.io/mcph/latest/checks/auth/) · *Examples:* [`examples/orders-server`](https://github.com/mcp-harness-io/mcph/tree/main/examples/orders-server), [`examples/oauth-server`](https://github.com/mcp-harness-io/mcph/tree/main/examples/oauth-server)

- **[Traffic Recorder & Gateway (`mcph proxy`)](https://mcp-harness-io.github.io/mcph/latest/proxy/proxy/)**  
  Transparent proxy for debugging real client-server conversations. Records `.jsonl` session traces with automatic secret redaction. Combine multiple backend servers under a single endpoint with [`mcph proxy --target gateway`](https://mcp-harness-io.github.io/mcph/latest/proxy/gateway/).  
  *Docs:* [Proxy & Relays](https://mcp-harness-io.github.io/mcph/latest/proxy/proxy/) · [The Gateway](https://mcp-harness-io.github.io/mcph/latest/proxy/gateway/) · [Trace Format](https://mcp-harness-io.github.io/mcph/latest/reference/trace-format/) · *Examples:* [`examples/client`](https://github.com/mcp-harness-io/mcph/tree/main/examples/client), [`examples/gateway`](https://github.com/mcp-harness-io/mcph/tree/main/examples/gateway)

- **[Single-Prompt & Matrix Evals (`mcph eval run`, `mcph agent test`)](https://mcp-harness-io.github.io/mcph/latest/evals/running/)**  
  Execute tasks with sandboxed Claude or Codex runners. Run matrix sweeps across models and targets, measure pass^k with repeats, and enforce session-level tool constraints.  
  *Docs:* [Running Evals](https://mcp-harness-io.github.io/mcph/latest/evals/running/) · [Suite Files](https://mcp-harness-io.github.io/mcph/latest/evals/suites/) · [Interactive Testing](https://mcp-harness-io.github.io/mcph/latest/agents/client-test/) · *Examples:* [`examples/client-test`](https://github.com/mcp-harness-io/mcph/tree/main/examples/client-test), [`examples/eval`](https://github.com/mcp-harness-io/mcph/tree/main/examples/eval)

- **[Rubrics & LLM Judges](https://mcp-harness-io.github.io/mcph/latest/evals/rubrics/)**  
  Score qualitative agent behavior with weighted binary criteria. Customize standard pack rubrics with suite-level `extends:` (threshold overrides, adjusted weights, or appended domain criteria). Evaluate honesty, tool efficiency, and failure recovery with cached LLM judges, direct HTTP APIs, local Ollama models, and provider Batch APIs (50% discount).  
  *Docs:* [Rubrics](https://mcp-harness-io.github.io/mcph/latest/evals/rubrics/) · [Judges](https://mcp-harness-io.github.io/mcph/latest/evals/judges/) · *Examples:* [`examples/eval`](https://github.com/mcp-harness-io/mcph/tree/main/examples/eval), [`examples/eval-batch`](https://github.com/mcp-harness-io/mcph/tree/main/examples/eval-batch)

- **[Harness Packs](https://mcp-harness-io.github.io/mcph/latest/extending/packs/)**  
  Package and distribute custom diagnostic rules (in Python or declarative YAML), evaluation rubrics, and custom eval check hooks across your team or organization using `extends` (local folders, `builtin:core`, or Git repositories). Find official and community packs in the [mcph-packs repository](https://github.com/mcp-harness-io/mcph-packs).  
  *Docs:* [Using Packs](https://mcp-harness-io.github.io/mcph/latest/extending/packs/) · [Authoring Packs](https://mcp-harness-io.github.io/mcph/latest/extending/authoring/) · *Example:* [`examples/acme-pack`](https://github.com/mcp-harness-io/mcph/tree/main/examples/acme-pack)


- **[CLI Reference](https://mcp-harness-io.github.io/mcph/latest/getting-started/cli/)**  
  Complete reference for all CLI commands, options, and exit codes.  
  *Docs:* [CLI Reference](https://mcp-harness-io.github.io/mcph/latest/getting-started/cli/)

## Links

- **Documentation:** https://mcp-harness-io.github.io/mcph/latest/
- **Community Packs:** https://github.com/mcp-harness-io/mcph-packs
- **JSON Schemas:** https://mcp-harness-io.github.io/mcph/latest/schemas/mcph.schema.json
- **Examples:** https://github.com/mcp-harness-io/mcph/tree/main/examples
- **Changelog & Releases:** https://github.com/mcp-harness-io/mcph/releases
- **GitHub Repository:** https://github.com/mcp-harness-io/mcph
