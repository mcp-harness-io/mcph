# docs-server

An `http` (Streamable HTTP) server with one tool, `search_docs`, that answers `401` to a request without its bearer token.

You can connect to a server that is already running, or let `mcph` start and stop it automatically using `command:`.

### 1. Already-running server (`mcph.yaml`)

```bash
pip install mcph "mcp>=2"
cd examples/docs-server
DOCS_TOKEN=s3cret python server.py &      # serves http://localhost:8080/mcp; PORT=9000 changes the port
DOCS_TOKEN=s3cret mcph doctor run         # works
DOCS_TOKEN=nope mcph doctor run           # the server rejects the token
```

### 2. Managed local server (`managed.yaml`)

With `command: python` in `managed.yaml`, `mcph` starts the server process, runs the checks, and terminates it when done:

```bash
DOCS_TOKEN=s3cret mcph -c managed.yaml doctor run
```

```
docs
  OK     connected in 41 ms (docs-server, MCP 2026-07-28), 1 tool
  OK     core.tool_name_snake_case
  SKIP   oauth.metadata, oauth.issuer, oauth.pkce, oauth.registration: not needed, the server accepted the connection
```

`mcph.yaml` has `token: ${DOCS_TOKEN}`: the token is never written into the file, it is read from the environment `mcph` runs in.

## Recorded outputs

`outputs/` has what `mcph doctor run` said about this server for the pages of the documentation, as `record.sh` recorded it (the script starts the server with the token `s3cret`). Each other way to set it up is a file here, which a command names with `-c`: `without-auth.yaml` (no `auth`), `env-file.yaml` with `docs.env` (the token from a dotenv file), `rules-off.yaml` (two rules off), `managed.yaml` (managed subprocess), and for the proxy pages `down.yaml` (a port where nothing listens) and `wrong-token.yaml` with `wrong.env` (a token the server rejects).
