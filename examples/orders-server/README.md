# orders-server

A `stdio` server with three tools: `get_order`, `list_orders` and `cancelOrder`. The last name is not `snake_case` on purpose, so that the rule `core.tool_name_snake_case` has something to say.

```bash
pip install mcph "mcp>=2"
cd examples/orders-server
mcph doctor run
```

```
Checking 1 server from /path/to/examples/orders-server/mcph.yaml

orders
  OK     started in 339 ms (orders-server, MCP 2026-07-28), 3 tools
  WARN   core.tool_name_snake_case: tool 'cancelOrder' is not snake_case (try 'cancel_order')

All servers OK, 1 warning.
```

Rename the tool to `cancel_order` and the warning goes away. Set the rule to `error` (see the documentation) and it fails the run.

## Recorded outputs

`outputs/` has what `mcph` printed for the pages of the documentation, as `record.sh` recorded it (the first line of each is the command; nothing calls a model). The pages show other settings of this project, and each is a file here that a command names with `-c`: `strict.yaml` and `rules.yaml` (a `doctor:` section), and four files that are wrong on purpose, `invalid-typo.yaml`, `invalid-many.yaml`, `invalid-unknown-rule.yaml` and `invalid-severity.yaml`, which `mcph doctor run` refuses with exit code `2`. The times (`started in 339 ms`) are what one run said on one day.
