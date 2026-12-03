# Configuration & Auth

Everything mcph knows about your project is in one file, `mcph.yaml`: the servers, the packs whose rules are used, and the settings of `doctor` and `eval`. It holds no secrets: a token or a key is always a reference to an [environment variable](environment.md).

## The file

mcph reads `./mcph.yaml`, in the directory you run it from. `-c` (`--config`) names another file. It goes **before** the command:

```console
$ mcph -c other.yaml doctor run
```

`stdio` servers run from the directory that holds the file, wherever you run mcph from. `mcph.yaml` is checked as a whole before anything runs, and a key that mcph does not know is an error, so a typo is reported instead of ignored:

```yaml title="mcph.yaml (invalid)"
servers:
  - name: orders
    transport: stdio
    command: python
    args: ["src/server.py"]
    env_files: .env              # should be env_file
```

```console
$ mcph doctor run
Error: Invalid config /path/to/mcph.yaml:
  servers[0].env_files: Extra inputs are not permitted
```

Every problem is listed at once, with the place it was found, and the exit code is `2`. This file has several:

```yaml title="mcph.yaml (invalid)"
servers:
  - {name: a, transport: http, url: "http://localhost:1/mcp", auth: {type: bearer, token_env: DOCS_TOKEN}}
  - {name: b, transport: http, url: "http://localhost:1/mcp", auth: {type: bearer, token: abc123}}
  - {name: c, transport: http, url: "http://localhost:1/mcp", env_file: .env}
  - {name: d, transport: sse, url: "http://localhost:1/mcp"}
  - {name: e, transport: stdio}
```

```console
$ mcph doctor run
Error: Invalid config /path/to/mcph.yaml:
  servers[0].auth: `token_env` was replaced by `token`: write `token: ${DOCS_TOKEN}` instead
  servers[1].auth.token: the token must come from an environment variable, for example ${DOCS_TOKEN}; a token written into mcph.yaml would end up in Git
  servers[2]: env_file holds the variables of a bearer token: use it with `auth: {type: bearer, token: ${NAME}}`, or remove it
  servers[3].transport: Input should be 'stdio' or 'http'. 'http' is Streamable HTTP; the old HTTP+SSE transport is not supported
  servers[4].command: Field required
```

## Start with `mcph init`

`mcph init` writes a starter file, and never overwrites an existing one:

```console
$ mcph init --server-cmd "python src/server.py"
Created /path/to/mcph.yaml
Edit the server entries, then run `mcph doctor run`.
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
          type: oauth                 # sign in through the browser with: mcph server auth login docs
          # scopes: [api.read]
          # ignore_issuer_trailing_slash: true   # only if login stops with an issuer mismatch
    ```

Every template starts with `extends: [builtin:core]`, and the file has comments that say more than shown here.

## The keys of `mcph.yaml`

| Key | Required | What it is |
|---|---|---|
| `version` | no | `"1"`, the only version. |
| `servers` | **yes** | The list of servers, at least one. [Below](#servers). |
| `extends` | no | The packs whose rules `doctor` uses, and whose rubrics a task of an eval suite may name: a directory, or `builtin:<name>`. Without a pack there is no rule; `builtin:core` has the rules and the rubric that ship with mcph. |
| `doctor` | no | Settings of `mcph doctor`. `rules` sets how serious each rule is: `error`, `warn` or `off`, as in the [quick start](../index.md#quick-start). |
| `eval` | no | Settings of `mcph eval`: the `suites` to run, and the `judges` that score them. [Below](#eval). |

## Servers

`servers` is a list. Every server has a `transport`, which says how mcph reaches it, and a `name`:

| Key | What it is |
|---|---|
| `name` | **Required.** Unique in the file. Starts with a letter or a digit and has only letters, digits, `_` and `-`. Other commands name the server by it: `mcph proxy --server orders`, `mcph server auth login docs`. |
| `transport` | **Required.** `stdio` or `http`. |
| `primary` | Optional. `true` marks the server you are developing; at most one may. It is accepted and checked, but no command uses it yet. |
| `env_file` | Optional. One dotenv file, or a list of them. See [Environment & Secrets](environment.md). |

Two servers with the same name, or two with `primary: true`, are an error.

### A `stdio` server: mcph starts it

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
| `env` | The variables the server gets, as a mapping. A value may hold `${NAME}`, which takes a variable of the environment mcph runs in. |

The server runs from the directory of `mcph.yaml` and gets a **minimal environment** (`HOME`, `PATH` and a few basics) plus what `env_file` and `env` give it. The rest of your environment is not passed on, so a run does not depend on whose shell it is. [Environment & Secrets](environment.md) has the rules.

### An `http` server: already running

```yaml
servers:
  - name: docs
    transport: http
    url: http://localhost:8080/mcp
    auth:
      type: bearer
      token: ${DOCS_TOKEN}
```

| Key | What it is |
|---|---|
| `url` | **Required.** The endpoint of a server you have already started, an `http://` or `https://` URL such as `http://localhost:8080/mcp`. mcph does not start it. |
| `auth` | How to authenticate, if the server needs it: `bearer` or `oauth`. Below. |

`http` means **Streamable HTTP**. The old HTTP+SSE transport is not supported, and `transport: sse` is refused with a message that says so.

## Authentication

An `http` server may need credentials. `auth` has a `type`:

### `bearer`: a token from the environment

```yaml
auth:
  type: bearer
  token: ${DOCS_TOKEN}
```

`token` is a reference to an environment variable, written as `${NAME}`. It can also sit in other text. mcph takes the value from the environment it runs in or, if that does not have the variable, from the `env_file` of the server. It sends it as `Authorization: Bearer ...` to the server's URL only, and never prints it.

**The token cannot be written into the file.** A literal token is refused (see the error above): it would end up in Git. In YAML's `{...}` style, put the reference in quotes: `auth: {type: bearer, token: "${DOCS_TOKEN}"}`.

For this server, which answers `401` to a request without the token:

```python title="src/docs_server.py"
import os

import uvicorn
from mcp.server.mcpserver import MCPServer
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

TOKEN = os.environ["DOCS_TOKEN"]

mcp = MCPServer("docs-server")


@mcp.tool()
def search_docs(query: str) -> str:
    """Search the documentation."""
    return f"3 results for {query}"


class RequireToken(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if request.headers.get("authorization") != f"Bearer {TOKEN}":
            return Response("unauthorized", status_code=401, headers={"WWW-Authenticate": "Bearer"})
        return await call_next(request)


app = mcp.streamable_http_app()
app.add_middleware(RequireToken)

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8080, log_level="warning")
```

started with `DOCS_TOKEN=s3cret python src/docs_server.py`, `mcph doctor run` says what is wrong with each way of getting it wrong. This is the server with the token:

```console
$ API_KEY=abc123 DOCS_TOKEN=s3cret mcph doctor run
...
docs
  OK     connected in 64 ms (docs-server, MCP 2026-07-28), 1 tool
  OK     core.tool_name_snake_case
  SKIP   oauth.metadata, oauth.issuer, oauth.pkce, oauth.registration: not needed, the server accepted the connection
```

With a token the server rejects:

```console
$ API_KEY=abc123 DOCS_TOKEN=nope mcph doctor run
...
docs
  ERROR  the server rejected the token in $DOCS_TOKEN (HTTP 401)
         challenge: Bearer
         no OAuth protected resource metadata found
  SKIP   core.tool_name_snake_case: mcph could not connect to the server
  SKIP   oauth.metadata, oauth.issuer, oauth.pkce, oauth.registration: the server announced no authorization server
```

With no `auth` for the server at all:

```console
$ API_KEY=abc123 mcph -c without-auth.yaml doctor run
...
docs
  ERROR  authentication required: the server answered 401 (add `auth` to this server in mcph.yaml)
         challenge: Bearer
         no OAuth protected resource metadata found
  SKIP   core.tool_name_snake_case: mcph could not connect to the server
  SKIP   oauth.metadata, oauth.issuer, oauth.pkce, oauth.registration: the server announced no authorization server
```

And when the variable is set nowhere, mcph does not even try:

```console
$ API_KEY=abc123 mcph doctor run
...
docs
  ERROR  environment variable DOCS_TOKEN is not set (needed by auth.token)
  SKIP   core.tool_name_snake_case, oauth.metadata, oauth.issuer, oauth.pkce, oauth.registration: mcph could not connect to the server
```

The dots stand for the lines about the `orders` server, which are left out.

!!! note
    Before 0.3.0 the token was written as `token_env: DOCS_TOKEN`. That is now an error that says what to write instead (`token: ${DOCS_TOKEN}`).

### `oauth`: sign in through the browser

```yaml
auth:
  type: oauth
```

An OAuth server asks you to sign in. You do it once, with `mcph server auth login SERVER`, which opens your browser and keeps the token in a file that only you can read. The other commands use the stored token, and renew it with the refresh token when the server issued one.

| Key | What it is |
|---|---|
| `scopes` | Optional list of scopes (words without spaces). With the MCP SDK that mcph uses today the scope of a sign-in is chosen from what the server announces, so this list does not change what is asked for; changing it only makes mcph forget the stored login. |
| `ignore_issuer_trailing_slash` | Optional, `true` or `false` (default `false`). Accepts a server that announces its authorization server as `https://auth.example.com/` while that server describes itself as `https://auth.example.com`. The standard wants the two to be identical, so the right fix is on the server. Turn this on only if login stops with `Authorization server metadata issuer mismatch`. It tolerates that one difference and nothing else. |

For CI, where nobody can sign in through a browser, use a `bearer` token from an environment variable instead.

## `eval`

`eval` is the section of `mcph eval`. Its keys are described with the eval pages; this is the shape:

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
      runner: haiku                # the one to use when nothing else says
      matrix: {runner: [haiku]}    # the cells to run: runner, model and target lists, exclude, include
      repeat: 5                    # runs of every task in each cell (default 1)
      pass_rate: 0.8               # the share of those runs that has to pass (default 1: all of them)
      judge: sonnet                # the judge of the rubrics of this suite
```

## Files that mcph writes

| Where | What | When |
|---|---|---|
| `.mcph/traces/<session>.jsonl`, next to `mcph.yaml` | A trace: everything a client and a server said to each other. Only you can read it. | `mcph proxy`, `mcph client-test`, `mcph eval` (when it runs tasks) |
| `.mcph/evals/<run>-<suites>.json` | The report of a run of tasks. | `mcph eval` |
| `.mcph/judge/` | What a judge answered, so that the same run is not judged twice. | `mcph eval` with rubrics |
| mcph's state directory (set `MCPH_STATE_DIR` to put it elsewhere) | The tokens of the servers you signed in to, in files only you can read. | `mcph server auth login` |

When mcph creates a `.mcph` directory it puts a `.gitignore` in it that ignores everything, because a trace holds the arguments and results of tool calls.
