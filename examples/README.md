# Examples

Small servers and the `mcph.yaml` that goes with each, to try `mcph` on. They are the ones the [documentation](https://mcp-harness-io.github.io/mcph/) uses, and the tests run `mcph` against them, so what the pages show is what these do. The outputs that the pages show are recorded here, in the `outputs/` of each folder, by the `record.sh` next to them.

| Folder | What it is | Shows |
|---|---|---|
| [`orders-server/`](orders-server) | A `stdio` server with three tools, one of them badly named. | The [quick start](https://mcp-harness-io.github.io/mcph/): `mcph doctor run` and a rule that warns. |
| [`orders-with-key/`](orders-with-key) | The same server, which cannot start without an `API_KEY`. | Giving a server its secrets: `${NAME}` and `env_file`. |
| [`docs-server/`](docs-server) | An `http` (Streamable HTTP) server that wants a bearer token. | `auth: {type: bearer}`, and what `doctor` says when the token is missing or wrong. |
| [`oauth-server/`](oauth-server) | An `http` server protected by OAuth, with its own authorization server in memory. | `auth: {type: oauth}`: signing in, the OAuth checks of `doctor`, and a server that announces its issuer wrongly. |
| [`gateway/`](gateway) | Two servers, `orders` (`stdio`) and `billing` (`http`), that both have a `get_order` tool. | `mcph proxy --target gateway`: one endpoint for both, the names with the server in front, and the trace of both conversations. |
| [`acme-pack/`](acme-pack) | The `orders` server and an unreachable `http` one, checked with a pack of the project's own: five rules and a rubric. | `extends` with a pack of your own, `mcph pack list` and `verify`, rules for one kind of server, and a rubric of a pack in a suite. Its outputs are recorded here, with the script that records them. |
| [`client-test/`](client-test) | The `orders` server, with a suite and the recorded outputs of the pages. | `mcph agent test`: one prompt with a real client (`claude`, `codex`) in a sandbox; its outputs are recorded here, with the script that records them. |
| [`eval/`](eval) | The `orders` server, with a suite, a rubric, a judge and two reports. | `mcph eval run`: tasks run by an agent, repeats, a matrix of agents, rubrics and judges, and `mcph report print` and `diff`; its outputs and reports are recorded here, with the script that records them. |
| [`eval-batch/`](eval-batch) | The `orders` server with HTTP API judges (LiteLLM proxy, local Ollama models, and consensus sampling). | `mcph eval run`: direct HTTP and batch API rubric judging with LiteLLM proxy and Ollama models without CLI subprocesses; outputs recorded by script. |
| [`client/`](client) | A small MCP client (a script). | Something to put in front of `mcph proxy`, so that there is traffic to record. |

`mcph` works with a server in any language. These happen to be written in Python, with the [official Python SDK](https://github.com/modelcontextprotocol/python-sdk) (the OAuth one with FastMCP), because that is easy to read and to run.

## Run one

You need `mcph` and the SDK (`docs-server` also uses `uvicorn` and `starlette`, which the SDK installs; `oauth-server` needs the server part of FastMCP, which comes with `pip install "mcph[gateway]"`):

```bash
pip install mcph "mcp>=2"
```

Then, in the folder of an example (the config starts its server with `python server.py`, from the folder of the config):

```bash
cd examples/orders-server
mcph doctor run
```

Each folder has a README with the exact commands and what to expect.
