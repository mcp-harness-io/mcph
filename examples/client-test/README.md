# client-test

The example behind the pages on [testing with a real client](https://github.com/mcp-harness-io/mcph/blob/main/docs/testing/client-test.md): `mcph client-test` asks a real client, `claude` (Claude Code) or `codex`, one question, with the `orders` server as its only tool, in a sandbox.

```bash
pip install mcph "mcp>=2"                  # and `claude` or `codex`, installed and signed in
cd examples/client-test
mcph client-test --model haiku --prompt "Cancel order 1043 and tell me what happened."
```

| File | What it is |
|---|---|
| `mcph.yaml` | One server, `orders`, which is the server of [`../orders-server`](../orders-server). |
| `suites/cancel.yaml` | The task you would write after the first run: what the session showed should hold. |
| `outputs/` | What `mcph` printed in each run on the pages, as recorded by `record.sh`: `1-cancel-order.txt` (claude), `2-max-turns.txt` (a run that ends badly), `3-no-server-needed.txt` (a prompt that does not use the server), `4-codex.txt`, `5-gateway-codex.txt` (the gateway of [`../gateway`](../gateway)) and `6-eval-the-trace.txt` (a recorded trace held against the suite, without a client). The first line of each is the command. |
| `traces/cancel-order.jsonl` | The recorded session of the first run, so that the last step needs no client: `mcph eval suites/cancel.yaml --task cancel-order --trace traces/cancel-order.jsonl`. |
| `record.sh` | Records `outputs/` again, with **live runs**: each is a real session of the client with its model, which uses your plan or credit (about a cent each with `--model haiku`). |

The outputs are what one run said on one day, with the versions of the clients that were installed (Claude Code 2.1.323, Codex 0.173.0): the times, costs and answers differ from run to run, and an agent may call other tools, or the same tools in another order.
