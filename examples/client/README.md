# client

A small MCP client for trying `mcph proxy` and the gateway without a real client such as Claude Desktop or Cursor. It connects to a server (a command it starts, or a URL), lists the tools, and calls the ones you name:

```bash
pip install mcph "mcp>=2"
cd examples/client
python client.py --call get_order '{"order_id": "1042"}' -- python ../orders-server/server.py
python client.py --call search_docs '{"query": "mcph"}' --url http://127.0.0.1:8081/mcp
```

```
connected to orders-server
tools: get_order, list_orders, cancelOrder
get_order({"order_id": "1042"}) -> Order 1042: shipped
```

Put `mcph proxy --` in front of the command, or point `--url` at a proxy, and what the client says to the server is recorded:

```bash
python client.py --call get_order '{"order_id": "1042"}' -- mcph proxy -- python ../orders-server/server.py
mcph trace print .mcph/traces/*.jsonl
```

`--call` can be repeated. A tool that fails is printed with `ERROR`, and a server that cannot be reached with one line. Note that a client that starts `mcph` as a process gives it a minimal environment, like Claude Desktop or Cursor do: your shell's variables do not reach it.

## Recorded outputs

`outputs/` has what the pages "Recording & Relays", "Authentication Through the Proxy", "The Gateway" and "Inspecting Traces" show, as `record.sh` recorded it. The script starts the servers it needs ([`../docs-server`](../docs-server) on 8080, `billing.py` of [`../gateway`](../gateway) on 8081) and the proxies that listen, and calls no model. `traces/` keeps the traces that "Inspecting Traces" prints, so `mcph trace print traces/orders.jsonl` works without running anything: `orders.jsonl` (the demo client and `orders-server`, with no `mcph.yaml`), `errors.jsonl` (calls that fail), `down.jsonl` (a server that is down), `gateway.jsonl` (the [gateway](../gateway)) and `junk.jsonl` (not a trace at all).
