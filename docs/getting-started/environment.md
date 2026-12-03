# Environment & Secrets

A server often needs a secret: an API key, a database URL, a token. `mcph` never puts one in `mcph.yaml`. It takes it from your environment or from a dotenv file that you keep out of Git, and passes it on.

## Minimal environment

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

This project gives the server no variable. It is `no-env.yaml` of the example (the example's own `mcph.yaml` passes the key on), and the commands on this page name the file they use with `-c`:

```yaml title="examples/orders-with-key/no-env.yaml"
--8<-- "examples/orders-with-key/no-env.yaml"
```

Exporting the variable is not enough:

```console
--8<-- "examples/orders-with-key/outputs/1-exported-is-not-enough.txt"
```

When a server cannot start, `doctor` shows what it wrote to its standard error.

`mcph` passes a variable on in two ways, and you can use both.

## Environment variables

Name the variable in an `env` value (`env.yaml` of the example; its `mcph.yaml` has only the `API_KEY` line):

```yaml title="examples/orders-with-key/env.yaml"
--8<-- "examples/orders-with-key/env.yaml"
```

```console
--8<-- "examples/orders-with-key/outputs/2-env.txt"
```

The rules of `${...}`:

- It can sit in other text (`Bearer ${TOKEN}`, `${HOME}/data`).
- `$$` is a literal `$`. A `${` that does not start a well-formed `${NAME}` is an error, caught when the file is read.
- A variable that is set nowhere is an error that names it, and `mcph` does not start the server:

```console
--8<-- "examples/orders-with-key/outputs/3-env-not-set.txt"
```

Values are never printed, only the names of variables and files. In YAML's `{...}` style, put the value in quotes: `env: {API_KEY: "${API_KEY}"}`.

## Dotenv files

For the variables you do not want in `mcph.yaml`, or in your shell, point the server at a dotenv file:

```yaml title="examples/orders-with-key/dotenv.yaml"
--8<-- "examples/orders-with-key/dotenv.yaml"
```

```ini title=".env"
API_KEY=abc123
LOG_LEVEL=DEBUG
```

(`examples/orders-with-key/.env.example` is this file: copy it to `.env`, which Git ignores. `record.sh` writes the `.env` that an output needs and removes it again.)

Every variable of the file reaches the server as it is. Keep the file out of Git, because it usually holds secrets: add `.env` to `.gitignore`.

- `env_file` is a path or a list of paths, relative to the directory of `mcph.yaml` (`~` and absolute paths work).
- It uses dotenv syntax: `KEY=value`, `#` comments, quotes, `export KEY=value`. Nothing in it is expanded.
- It is read when the server starts. A file that is missing is an error for that server:

```console
--8<-- "examples/orders-with-key/outputs/4-dotenv-missing.txt"
```

## Precedence

`mcph` follows the rules of Docker Compose.

**For `${NAME}`, the environment wins over the files.** `mcph` looks for the variable in the environment it runs in first, and only if that does not have it in the `env_file` files of the server. A key that you export beats the one in `.env`, so a stale `.env` cannot hide a new value.

With this `mcph.yaml`, and a `.env` that holds the wrong key, `API_KEY=wrong`:

```yaml title="examples/orders-with-key/precedence.yaml"
--8<-- "examples/orders-with-key/precedence.yaml"
```

the file is used only when the environment does not have the variable:

```console
--8<-- "examples/orders-with-key/outputs/5-precedence.txt"
```

When neither has the variable, the error says where `mcph` looked:

```console
--8<-- "examples/orders-with-key/outputs/6-precedence-neither.txt"
```

**For a `stdio` server, the `env` entries win over the variables of the files**, as `environment:` wins over `env_file:` in Compose. A later file wins over an earlier one. A variable of a file that `env` does not name is passed on as it is. So with the same `.env` (`API_KEY=wrong`), a plain value in `env` settles it:

```yaml title="examples/orders-with-key/precedence-env.yaml"
--8<-- "examples/orders-with-key/precedence-env.yaml"
```

```console
--8<-- "examples/orders-with-key/outputs/7-precedence-env.txt"
```

From the lowest precedence to the highest, a `stdio` server gets: the minimal environment, the variables of the `env_file` files (a later file over an earlier one), then the `env` entries.

## Bearer tokens

An `http` server has no process to give variables to. Its bearer token is a variable too, and `${DOCS_TOKEN}` in `token` is looked up the same way: in the environment first, then in the server's own `env_file`:

```yaml title="examples/docs-server/env-file.yaml"
--8<-- "examples/docs-server/env-file.yaml"
```

```ini title="examples/docs-server/docs.env"
--8<-- "examples/docs-server/docs.env"
```

```console
--8<-- "examples/docs-server/outputs/5-doctor-env-file.txt"
```

That is what you want for a client, such as an editor, that starts `mcph` without your shell's variables. `env_file` on an `http` server is only for this: without `auth: {type: bearer}` it is an error.

## Outside `mcph.yaml`

`mcph proxy -- COMMAND` runs a command you give it, not a server of `mcph.yaml`. It passes **its own environment** on to the server unchanged. Give that server its variables in the client's own `env` setting, the one that starts the proxy.
