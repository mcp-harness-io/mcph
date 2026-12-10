# acme-pack

The example behind the pages on [using](https://github.com/mcp-harness-io/mcph/blob/main/docs/extending/packs.md) and [authoring](https://github.com/mcp-harness-io/mcph/blob/main/docs/extending/authoring.md) packs: a project whose `mcph.yaml` extends `builtin:core` with a pack of its own, `acme`.

```bash
pip install mcph "mcp>=2"
cd examples/acme-pack
mcph pack list
mcph doctor run
mcph pack verify packs/acme
```

| File | What it is |
|---|---|
| `mcph.yaml` | Two servers: `orders` (the `stdio` server of [`../orders-server`](../orders-server)) and `partner` (an `http` server that is not there), and the two packs under `extends`. |
| `local.yaml` | The same, with `partner` on `localhost`, where a rule that skips itself says so. Use it with `mcph -c local.yaml doctor run`. |
| `packs/acme/` | The pack: its manifest, nine rules (`rules/`, both Python and declarative YAML) and a rubric (`rubrics/`). |
| `packs/broken/` | A pack with two mistakes, for `mcph pack verify packs/broken`. |
| `suites/hygiene.yaml` | A task that names the rubric of the pack. `suites/typo.yaml` names one that does not exist. |
| `outputs/` | What `mcph` printed, as `record.sh` recorded it. The first line of each is the command. |
| `record.sh` | Records `outputs/` again. It calls no model: it reads the packs, starts the example server, and checks the trace that [`../client-test`](../client-test) recorded. |

The outputs are what one run said on one day: the times of a start differ, and so does the message of a connection error, which is the resolver's of the machine.
