# Environment & Secrets

A server often needs a secret: an API key, a database URL, a token. `mcph` never puts one in `mcph.yaml`. It takes it from your environment or from a dotenv file that you keep out of Git, and passes it on.

## A server only gets what you give it

A `stdio` server starts with a **minimal environment**: `HOME`, `PATH` and a few other basics. Your shell's variables, API keys included, do not reach it by themselves. That is on purpose: a run does not depend on whose shell it is.

To see it, take a server that cannot start without a key. [`examples/orders-with-key`](https://github.com/mcp-harness-io/mcph/tree/main/examples/orders-with-key) is the server of the [quick start](../index.md#quick-start) with these lines at the top (it works the same in any language: a server that reads its key from the environment):

```python title="examples/orders-with-key/server.py (the top)"
import os

from mcp.server.mcpserver import MCPServer

API_KEY = os.environ["API_KEY"]  # the server cannot start without it
if API_KEY != "abc123":
    raise SystemExit(f"API_KEY is {API_KEY!r}, expected 'abc123'")

mcp = MCPServer("orders-server")

# ... the three tools, as before
```

Its `mcph.yaml` does not give the server any variable:

```yaml title="mcph.yaml"
extends:
  - builtin:core

servers:
  - name: orders
    transport: stdio
    command: python
    args: ["server.py"]
```

Exporting the variable is not enough:

```console
$ export API_KEY=abc123
$ mcph doctor run
Checking 1 server from /path/to/mcph.yaml

orders
  ERROR  failed while starting the server: Connection closed
         server stderr:
           Traceback (most recent call last):
             File "/path/to/server.py", line 5, in <module>
               API_KEY = os.environ["API_KEY"]  # the server cannot start without it
                         ~~~~~~~~~~^^^^^^^^^^^
             File "<frozen os>", line 714, in __getitem__
           KeyError: 'API_KEY'
  SKIP   core.tool_name_snake_case: mcph could not connect to the server

1 of 1 server failed.
```

When a server cannot start, `doctor` shows what it wrote to its standard error.

`mcph` passes a variable on in two ways, and you can use both.

## From the environment `mcph` runs in: `${NAME}`

Name the variable in an `env` value (the `mcph.yaml` of the example has the first two lines of `env`):

```yaml title="mcph.yaml"
extends:
  - builtin:core

servers:
  - name: orders
    transport: stdio
    command: python
    args: ["server.py"]
    env:
      LOG_LEVEL: WARNING       # a plain value
      API_KEY: ${API_KEY}      # the variable API_KEY of the environment mcph runs in
      DATA_DIR: ${HOME}/data   # a variable can sit in other text
```

```console
$ API_KEY=abc123 mcph doctor run
Checking 1 server from /path/to/mcph.yaml

orders
  OK     started in 330 ms (orders-server, MCP 2026-07-28), 3 tools
  WARN   core.tool_name_snake_case: tool 'cancelOrder' is not snake_case (try 'cancel_order')

All servers OK, 1 warning.
```

The rules of `${...}`:

- It can sit in other text (`Bearer ${TOKEN}`, `${HOME}/data`).
- `$$` is a literal `$`. A `${` that does not start a well-formed `${NAME}` is an error, caught when the file is read.
- A variable that is set nowhere is an error that names it, and `mcph` does not start the server:

```console
$ mcph doctor run
Checking 1 server from /path/to/mcph.yaml

orders
  ERROR  environment variable API_KEY is not set (needed by env.API_KEY)
  SKIP   core.tool_name_snake_case: mcph could not connect to the server

1 of 1 server failed.
```

Values are never printed, only the names of variables and files. In YAML's `{...}` style, put the value in quotes: `env: {API_KEY: "${API_KEY}"}`.

## From a dotenv file: `env_file`

For the variables you do not want in `mcph.yaml`, or in your shell, point the server at a dotenv file:

```yaml title="mcph.yaml"
servers:
  - name: orders
    transport: stdio
    command: python
    args: ["server.py"]
    env_file: .env             # or a list of files: [base.env, local.env]
```

```ini title=".env"
API_KEY=abc123
LOG_LEVEL=DEBUG
```

(`examples/orders-with-key/.env.example` is this file: copy it to `.env`, which Git ignores.)

Every variable of the file reaches the server as it is. Keep the file out of Git, because it usually holds secrets: add `.env` to `.gitignore`.

- `env_file` is a path or a list of paths, relative to the directory of `mcph.yaml` (`~` and absolute paths work).
- It uses dotenv syntax: `KEY=value`, `#` comments, quotes, `export KEY=value`. Nothing in it is expanded.
- It is read when the server starts. A file that is missing is an error for that server:

```console
$ mcph doctor run
Checking 1 server from /path/to/mcph.yaml

orders
  ERROR  env_file /path/to/.env does not exist
  SKIP   core.tool_name_snake_case: mcph could not connect to the server

1 of 1 server failed.
```

## Which one wins

`mcph` follows the rules of Docker Compose.

**For `${NAME}`, the environment wins over the files.** `mcph` looks for the variable in the environment it runs in first, and only if that does not have it in the `env_file` files of the server. A key that you export beats the one in `.env`, so a stale `.env` cannot hide a new value.

With this `mcph.yaml`, and a `.env` that holds the wrong key, `API_KEY=wrong`:

```yaml title="mcph.yaml"
servers:
  - name: orders
    transport: stdio
    command: python
    args: ["server.py"]
    env_file: .env
    env:
      API_KEY: ${API_KEY}
```

the file is used only when the environment does not have the variable:

```console
$ mcph doctor run
...
orders
  ERROR  failed while starting the server: Connection closed
         server stderr:
           API_KEY is 'wrong', expected 'abc123'
...
$ API_KEY=abc123 mcph doctor run
...
orders
  OK     started in 333 ms (orders-server, MCP 2026-07-28), 3 tools
...
```

When neither has the variable, the error says where `mcph` looked:

```console
$ mcph doctor run
...
orders
  ERROR  environment variable API_KEY is not set, nor in .env (needed by env.API_KEY)
...
```

**For a `stdio` server, the `env` entries win over the variables of the files**, as `environment:` wins over `env_file:` in Compose. A later file wins over an earlier one. A variable of a file that `env` does not name is passed on as it is. So with the same `.env` (`API_KEY=wrong`), a plain value in `env` settles it:

```yaml title="mcph.yaml"
    env_file: .env
    env:
      API_KEY: abc123
```

```console
$ mcph doctor run
...
orders
  OK     started in 303 ms (orders-server, MCP 2026-07-28), 3 tools
...
```

From the lowest precedence to the highest, a `stdio` server gets: the minimal environment, the variables of the `env_file` files (a later file over an earlier one), then the `env` entries.

## The token of an `http` server

An `http` server has no process to give variables to. Its bearer token is a variable too, and `${DOCS_TOKEN}` in `token` is looked up the same way: in the environment first, then in the server's own `env_file`:

```yaml title="mcph.yaml"
servers:
  - name: docs
    transport: http
    url: http://localhost:8080/mcp
    env_file: docs.env         # the variables that ${...} in the token may use
    auth:
      type: bearer
      token: ${DOCS_TOKEN}
```

```ini title="docs.env"
DOCS_TOKEN=s3cret
```

```console
$ mcph doctor run
...
docs
  OK     connected in 25 ms (docs-server, MCP 2026-07-28), 1 tool
  OK     core.tool_name_snake_case
  SKIP   oauth.metadata, oauth.issuer, oauth.pkce, oauth.registration: not needed, the server accepted the connection
```

That is what you want for a client, such as an editor, that starts `mcph` without your shell's variables. `env_file` on an `http` server is only for this: without `auth: {type: bearer}` it is an error.

## What does not use `mcph.yaml`

`mcph proxy -- COMMAND` runs a command you give it, not a server of `mcph.yaml`. It passes **its own environment** on to the server unchanged. Give that server its variables in the client's own `env` setting, the one that starts the proxy.
