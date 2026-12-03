# eval

The example behind the pages on [evals](https://github.com/mcp-harness-io/mcph/blob/main/docs/evals/running.md): `mcph eval` runs the tasks of a suite with an agent (`claude`, `codex`) against the `orders` server, as often as you say, checks every session, has a judge answer a rubric, and writes a report that `mcph report print` and `mcph report diff` read.

```bash
pip install mcph "mcp>=2"                  # and `claude`, installed and signed in (`codex` for the second suite)
cd examples/eval
mcph eval orders
mcph report print reports/base.json
mcph report diff reports/base.json reports/head.json
```

| File | What it is |
|---|---|
| `mcph.yaml` | One server, `orders`, which is the server of [`../orders-server`](../orders-server). `eval:` has a judge (`claude` on `haiku`) and two suites that use the same file: `orders` (the agent `haiku`, every task twice) and `orders-compare` (`haiku` and `codex` on `gpt-6-luna`, side by side). |
| `suites/orders.yaml` | Two tasks, the checks of what they expect, and the rubric `order-handling`. |
| `broken-server.py`, `broken.yaml` | The same project with a fault: the server cannot look an order up. It is the "after" of `mcph report diff`, `mcph -c broken.yaml eval orders`. |
| `reports/` | The two reports that `mcph report diff` compares: `base.json` (the server as it is) and `head.json` (the broken one). |
| `traces/cancel-an-order.jsonl` | The recorded session of one run, so that a trace can be held against the suite without an agent: `mcph eval suites/orders.yaml --task cancel-an-order --trace traces/cancel-an-order.jsonl`. |
| `outputs/` | What `mcph` printed, as `record.sh` recorded it. The first line of each is the command. The long ones are also cut in parts (`1a`, `1b`, `1c`, ...) that the pages show. |
| `record.sh` | Records `outputs/`, `reports/` and `traces/` again, with **live runs**: about ten sessions of `claude` (`--model haiku`) and one of `codex` (`gpt-6-luna`), and the judge. They use your plan or credit: a few cents all in all. |

The outputs are what one run said on one day, with the versions of the clients that were installed: the times, costs and answers differ from run to run, and so do the verdicts of the judge. What a judge answered is kept in `.mcph/judge/`, so a second run of `record.sh` on the same machine asks it less (and says `from the cache`): delete that folder for a fresh start.
