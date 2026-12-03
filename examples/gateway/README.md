# gateway

Two small servers that `mcph proxy --gateway` serves as one: `orders` (`stdio`, started by `mcph`) and `billing` (`http`, which you start). **Both have a tool called `get_order`**, so you can see how the gateway keeps them apart (`orders_get_order`, `billing_get_order`) and what happens without that (`--no-namespace-tools`).

It needs the server part of FastMCP, which comes with the `gateway` extra:

```bash
pip install "mcph[gateway]" "mcp>=2"
cd examples/gateway
python billing.py &                    # http://127.0.0.1:8081/mcp; PORT=9000 changes the port
cd ../client
python client.py --call billing_pay '{"amount": 5}' -- mcph -c ../gateway/mcph.yaml proxy --gateway
```

```
mcph proxy: recording to /path/to/examples/gateway/.mcph/traces/20261203T145523Z-c64c04.jsonl
mcph proxy: starting the gateway for orders (stdio), billing (http)
mcph proxy: the gateway serves orders (2 tools), billing (2 tools)
connected to mcph
tools: orders_get_order, orders_list_orders, billing_get_order, billing_pay
billing_pay({"amount": 5}) -> paid 5
```

The trace is next to `mcph.yaml`. Read it with `mcph trace print examples/gateway/.mcph/traces/*.jsonl`.

## Recorded outputs

The outputs of the page "The Gateway" are in [`../client/outputs`](../client/outputs), recorded by [`../client/record.sh`](../client/record.sh), which starts `billing.py` itself.
