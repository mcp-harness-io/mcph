# Configuration & Auth

Everything `mcph` knows about your project is in one file, `mcph.yaml`: the servers, the packs whose rules are used, and the settings of `doctor` and `eval`. It holds no secrets: a token or a key is always a reference to an [environment variable](environment.md).

## The file

`mcph` reads `./mcph.yaml`, in the directory you run it from. `-c` (`--config`) names another file. It goes **before** the command:

```console
$ mcph -c other.yaml doctor run
```

`stdio` servers run from the directory that holds the file, wherever you run `mcph` from. `mcph.yaml` is checked as a whole before anything runs, and a key that `mcph` does not know is an error, so a typo is reported instead of ignored:

```yaml title="examples/orders-server/invalid-typo.yaml (invalid)"
--8<-- "examples/orders-server/invalid-typo.yaml"
```

```console
--8<-- "examples/orders-server/outputs/10-config-typo.txt"
```

Every problem is listed at once, with the place it was found, and the exit code is `2`. This file has several:

```yaml title="examples/orders-server/invalid-many.yaml (invalid)"
--8<-- "examples/orders-server/invalid-many.yaml"
```

```console
--8<-- "examples/orders-server/outputs/11-config-many.txt"
```

## IDE autocompletion & validation

You can enable autocompletion, type hints, hover descriptions, and schema validation in VS Code (with the YAML extension), JetBrains (PyCharm, IntelliJ), Neovim, and any editor supporting the YAML language server by adding the schema header at the top of `mcph.yaml`:

```yaml
# yaml-language-server: $schema=https://mcp-harness-io.github.io/mcph/latest/schemas/mcph.schema.json
```

The schema is hosted on the documentation site and updated with every release.

## `mcph init`

`mcph init` writes a starter file, and never overwrites an existing one:

```console
--8<-- "examples/orders-server/outputs/2-init-python.txt"
```

| Option | What it does |
|---|---|
| `[DIRECTORY]` | Where to write `mcph.yaml` (default: the current directory, created if needed). The global `-c` does not apply to `init`. |
| `--template minimal\|multi-server\|oauth` | Which starter to write (see below). Default: `minimal`. |
| `--server-cmd TEXT` | How the `stdio` server starts, split like a shell would: `"uv run python src/server.py"`. Not for `oauth`, which has no `stdio` server. |
| `--extend SOURCE` | A pack to extend. Repeat it for several. It **replaces** the default `builtin:core`, so add `--extend builtin:core` to keep the core rules next to a pack of yours. |
| `--force` | Overwrite an existing `mcph.yaml`. |

The three templates:

=== "minimal"

    One `stdio` server.

    ```yaml
    servers:
      - name: my-server
        transport: stdio              # mcph starts this server and talks to it over stdio
        # How to start it; mcph runs it from the directory of this file.
        command: python
        args: ["src/server.py"]
        # env:                        # extra environment variables for the server
        #   LOG_LEVEL: WARNING
    ```

=== "multi-server"

    The same `stdio` server, plus an `http` server with a bearer token from an environment variable.

    ```yaml
    servers:
      - name: my-server
        transport: stdio              # mcph starts this server and talks to it over stdio
        # How to start it; mcph runs it from the directory of this file.
        command: python
        args: ["src/server.py"]
        # env:                        # extra environment variables for the server
        #   LOG_LEVEL: WARNING

      - name: docs
        transport: http               # a server that is already running; mcph does not start it
        url: http://localhost:8080/mcp
        auth:                         # optional: send a bearer token
          type: bearer
          token: ${DOCS_TOKEN}        # the token comes from this environment variable
    ```

=== "oauth"

    One `http` server that signs in with OAuth.

    ```yaml
    servers:
      - name: docs
        transport: http               # a server that is already running; mcph does not start it
        url: https://example.com/mcp
        auth:
          type: oauth                 # sign in through the browser with: mcph server login docs
          # scopes: [api.read]
          # ignore_issuer_trailing_slash: true   # only if login stops with an issuer mismatch
    ```

Every template starts with `extends: [builtin:core]`, and the file has comments that say more than shown here.

## Keys of `mcph.yaml`

| Key | Required | What it is |
|---|---|---|
| `version` | no | `"1"`, the only version. |
| `servers` | **yes** | The list of servers, at least one. [Below](#servers). |
| `agents` | no | Named agent configurations shared across eval runners, matrices, judges, and interactive `mcph agent test`. [Below](#agents). |
| `extends` | no | The packs whose rules `doctor` uses, and whose rubrics a task of an eval suite may name: a directory, `builtin:<name>`, or a Git pack (`git+https://...@<ref>#path=<subpath>`). Without a pack there is no rule; `builtin:core` has the rules and the rubric that ship with `mcph`. |
| `doctor` | no | Settings of `mcph doctor`. `rules` sets how serious each rule is: `error`, `warn` or `off`, as in the [quick start](../index.md#quick-start). |
| `eval` | no | Settings of `mcph eval`: the `suites` to run, and the `judges` that score them. [Below](#eval). |

## Agents

Named agents defined under `agents:` can be referenced in `mcph agent test --agent <name>`, as eval suite runners (`runner: <name>`), matrix axes (`matrix: runner: [...]`), and rubric judges (`judge: <name>`). See [Configuring Agents](../agents/configuring.md).

```yaml
agents:
  haiku: {preset: claude, model: haiku}
  luna: {preset: codex, model: gpt-6-luna}
  custom:
    command: [my-agent, --model, "{model}", --mcp-config, "{mcp_config}", "{prompt}"]
    model: small
    timeout: 300
```

## Servers

`servers` is a list. Every server has a `transport`, which says how `mcph` reaches it, and a `name`:

| Key | What it is |
|---|---|
| `name` | **Required.** Unique in the file. Starts with a letter or a digit and has only letters, digits, `_` and `-`. Other commands name the server by it: `mcph proxy --target orders`, `mcph server login docs`. |
| `transport` | **Required.** `stdio` or `http`. |
| `primary` | Optional. `true` marks the server you are developing; at most one may. It is accepted and checked, but no command uses it yet. |
| `env_file` | Optional. One dotenv file, or a list of them. See [Environment & Secrets](environment.md). |

Two servers with the same name, or two with `primary: true`, are an error.

### `stdio` servers

```yaml
servers:
  - name: orders
    transport: stdio
    command: uv
    args: ["run", "python", "src/server.py"]
    env:
      LOG_LEVEL: WARNING
      API_KEY: ${API_KEY}
```

| Key | What it is |
|---|---|
| `command` | **Required.** The program that starts the server. |
| `args` | Its arguments, as a list (default: none). |
| `env` | The variables the server gets, as a mapping. A value may hold `${NAME}`, which takes a variable of the environment `mcph` runs in. |

The server runs from the directory of `mcph.yaml` and gets a **minimal environment** (`HOME`, `PATH` and a few basics) plus what `env_file` and `env` give it. The rest of your environment is not passed on, so a run does not depend on whose shell it is. [Environment & Secrets](environment.md) has the rules.

### `http` servers

An `http` server speaks Streamable HTTP. It can either be an external, already running service, or a local server that `mcph` starts as a child process and stops when finished:

```yaml
servers:
  - name: docs
    transport: http
    url: http://localhost:8080/mcp
    auth:
      type: bearer
      token: ${DOCS_TOKEN}

  # Command-backed local HTTP server: mcph starts it and stops it when done
  - name: security-localhost
    transport: http
    url: http://localhost:8080/mcp
    auth:
      type: oauth
    command: uv
    args: ["run", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
    env_file:
      - .config.env
    env:
      PYTHONPATH: "."
```

| Key | What it is |
|---|---|
| `url` | **Required.** The endpoint of the server, an `http://` or `https://` URL such as `http://localhost:8080/mcp`. |
| `auth` | How to authenticate, if the server needs it: `bearer`, `oauth`, or `client_credentials`. Below. |
| `command` | Optional. The program that starts the server process locally (e.g. `uv`, `python`). When set, `mcph` starts the server, waits for it to become ready, and terminates it when finished. |
| `args` | Arguments for `command`, as a list (default: none). |
| `env` | Variables for the server process (with `command`), winning over `env_file`. |

`http` means **Streamable HTTP**. The old HTTP+SSE transport is not supported, and `transport: sse` is refused with a message that says so.

## Authentication

An `http` server may need credentials. `auth` has a `type`:

### `bearer` token

```yaml
auth:
  type: bearer
  token: ${DOCS_TOKEN}
```

`token` is a reference to an environment variable, written as `${NAME}`. It can also sit in other text. `mcph` takes the value from the environment it runs in or, if that does not have the variable, from the `env_file` of the server. It sends it as `Authorization: Bearer ...` to the server's URL only, and never prints it.

**The token cannot be written into the file.** A literal token is refused (see the error above): it would end up in Git. In YAML's `{...}` style, put the reference in quotes: `auth: {type: bearer, token: "${DOCS_TOKEN}"}`.

[`examples/docs-server`](https://github.com/mcp-harness-io/mcph/tree/main/examples/docs-server) is a server that answers `401` to a request without the token:

```python title="examples/docs-server/server.py"
--8<-- "examples/docs-server/server.py"
```

Started with `DOCS_TOKEN=s3cret python server.py`, and with the `mcph.yaml` of the example (`token: ${DOCS_TOKEN}`, as above), `mcph doctor run` says what is wrong with each way of getting the token wrong. This is the right token:

```console
--8<-- "examples/docs-server/outputs/1-doctor-token.txt"
```

A token the server rejects:

```console
--8<-- "examples/docs-server/outputs/2-doctor-token-rejected.txt"
```

No `auth` at all for the server (`without-auth.yaml` of the example: the same `mcph.yaml` without its `auth` lines):

```console
--8<-- "examples/docs-server/outputs/3-doctor-without-auth.txt"
```

And when the variable is set nowhere, `mcph` does not even try:

```console
--8<-- "examples/docs-server/outputs/4-doctor-token-not-set.txt"
```

!!! note
    Before 0.3.0 the token was written as `token_env: DOCS_TOKEN`. That is now an error that says what to write instead (`token: ${DOCS_TOKEN}`).

### `oauth` and `client_credentials`

```yaml
auth:
  type: oauth
  # client_id: ${BILLING_CLIENT_ID}          # optional: for M2M client_credentials
  # client_secret: ${BILLING_CLIENT_SECRET}  # optional: for M2M client_credentials
  # token_endpoint: https://auth.corp/token  # optional override
```

For browser-based OAuth (when `client_secret` is omitted), `mcph server login SERVER` opens your browser to sign in once. For headless CI and automated pipelines (or with `type: client_credentials`), `mcph` uses the client credentials to acquire and refresh access tokens automatically without opening a browser.

| Key | What it is |
|---|---|
| `client_id` | Optional client identifier (e.g. `${CLIENT_ID}` or literal name). |
| `client_secret` | Optional client secret reference (`${CLIENT_SECRET}`). Enables headless M2M `client_credentials` token acquisition. |
| `token_endpoint` | Optional token endpoint URL override (auto-discovered from authorization server metadata if omitted). |
| `scopes` | Optional list of scopes (words without spaces). |
| `ignore_issuer_trailing_slash` | Optional, `true` or `false` (default `false`). Accepts a server that announces its authorization server as `https://auth.example.com/` while that server describes itself as `https://auth.example.com`. The standard wants the two to be identical, so the right fix is on the server. Turn this on only if login stops with `Authorization server metadata issuer mismatch`. It tolerates that one difference and nothing else. |

## `eval`

`eval` is the section of `mcph eval`. Its keys are described on [Repeats & Matrix](../evals/repeats.md) (the suites), [Eval Runners](../evals/runners.md) and [Judges](../evals/judges.md); this is the shape:

```yaml
eval:
  judges:                          # how rubrics are judged, by name
    sonnet: {preset: claude, model: sonnet}
  judge: sonnet                    # the judge that every suite uses that does not name its own
  suites:                          # the suites to run, as `servers` is a list of servers
    - name: order-tracking         # unique; letters, digits, _ and -
      path: suites/order-tracking.yaml   # its file, with its tasks and checks
      target: orders               # the server the agent gets (default: the only server, or the gateway)
      runners:                     # the ways to run an agent, by name
        haiku: {preset: claude, model: haiku}
        golden: {preset: replay, trace: traces/golden/} # offline trace replay runner
      runner: haiku                # the one to use when nothing else says
      matrix: {runner: [haiku]}    # the cells to run: runner, model and target lists, exclude, include
      repeat: 5                    # runs of every task in each cell (default 1)
      pass_rate: 0.8               # the share of those runs that has to pass (default 1: all of them)
      judge: sonnet                # the judge of the rubrics of this suite
```

## Files written

| Where | What | When |
|---|---|---|
| `.mcph/traces/<session>.jsonl`, next to `mcph.yaml` | A trace: everything a client and a server said to each other. Only you can read it. | `mcph proxy`, `mcph agent test`, `mcph eval run` (when it runs tasks) |
| `.mcph/evals/<run>-<suites>.json` | The report of a run of tasks. | `mcph eval run` |
| `.mcph/judge/` | What a judge answered, so that the same run is not judged twice. | `mcph eval run` with rubrics |
| The state directory of `mcph` (set `MCPH_STATE_DIR` to put it elsewhere) | The tokens of the servers you signed in to, in files only you can read. | `mcph server login` |

When `mcph` creates a `.mcph` directory it puts a `.gitignore` in it that ignores everything, because a trace holds the arguments and results of tool calls.
