# Tool Token Profiler

In MCP, tool definitions (tool names, descriptions, input schemas, parameter docstrings, and enums) are injected into the agent's context window on **every single interaction turn**.

Overly verbose schemas or large multi-server setups can consume **5,000–25,000+ tokens** of static schema overhead before user conversation begins. The **Profiler** helps developers measure, rank, and optimize tool schema footprints to reduce latency, lower API costs, and prevent agent tool hallucination.

---

## Running the profiler

Pass `--profile` (or `-p`) to `mcph server inspect`:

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

3. get_order     — 220 tokens (23.4%) [███]
   ├─ stats:        832 chars, 92 words, est: 208-238 tokens
   ├─ description:  40 tokens
   └─ input_schema: 180 tokens
```

---

## Reading the profiler breakdown

### Summary statistics
- **`Stats:`** Total character count, word count, and token range estimation across all tool definitions.
- **Token Estimation Range:** BPE heuristic estimates calculate a conservative range between `chars / 4.0` (lower bound) and `chars / 3.5` (upper bound).

### Tool ranking & visual distribution
Each tool is ranked by its relative token weight:
- **Rank & Share:** Sorted in descending order with percentage share of the server's total tool budget (e.g. `43.6%`).
- **Visual Bar:** Proportional distribution indicator `[█████]`.
- **Sub-Component Attribution:**
  - `stats`: Raw characters, words, and estimated token range for the tool definition.
  - `description`: Tokens consumed by the human-readable explanation string.
  - `input_schema`: Tokens consumed by parameter definitions, property types, enums, and parameter docstrings.

---

## Pre-flight profiling with `mcph doctor`

You can also profile tool token footprints during pre-flight checks by passing `--profile` to `mcph doctor run`:

```console
$ mcph doctor run --profile
Checking 1 server from /path/to/mcph.yaml

orders
  OK     started in 85 ms (orders-server, MCP 2024-11-05), 3 tools
         tools token footprint: 940 tokens
           410 tokens (43.6%)  cancel_order
           310 tokens (33.0%)  list_orders
           220 tokens (23.4%)  get_order

All servers OK.
```

---

## Enforcing token budgets with pack rules

Packs can enforce token budgets declaratively using the `tool_tokens` assertion in `rules/*.yaml`:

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

When a server exceeds the configured budget, `mcph doctor run` flags it with a clear warning:

```console
$ mcph doctor run
orders
  OK     started in 85 ms (orders-server, MCP 2024-11-05), 3 tools
  WARN   acme.tool_token_budget: server tool definitions consume 5240 tokens (maximum 4000)
```

---

## Schema optimization best practices

1. **Avoid deeply nested parameter objects:** Prefer flat structures where possible. Deep nesting (`$defs`, recursive objects) adds structural JSON tokens.
2. **Prune redundant parameter descriptions:** If a parameter is named `order_id` with `type: string`, an exhaustive description like `"The unique identifier string representing the customer order ID in the database"` wastes ~15 tokens per turn. Keep docstrings concise.
3. **Use compact enums:** Where enums have dozens of static values, consider whether a smaller set or category group is sufficient.
4. **Use Gateway tool prefixing carefully:** Gateway prefixing (`orders_get_order`) adds small overhead across all tool calls; keep server names concise.

---

## Next

- [Inspector](inspector.md): Interactive schema inspection and tool parameter details.
- [Running Doctor](../checks/doctor.md): Pre-flight verification and CI gates.
- [Pack Rules](../extending/rules.md): Writing custom Python and declarative YAML rules.
