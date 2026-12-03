# docs-server

An `http` (Streamable HTTP) server with one tool, `search_docs`, that answers `401` to a request without its bearer token. `mcph` does not start an `http` server, so run it first.

```bash
pip install mcph "mcp>=2"
cd examples/docs-server
DOCS_TOKEN=s3cret python server.py &      # serves http://localhost:8080/mcp; PORT=9000 changes the port
DOCS_TOKEN=s3cret mcph doctor run         # works
DOCS_TOKEN=nope mcph doctor run           # the server rejects the token
```

```
docs
  OK     connected in 41 ms (docs-server, MCP 2026-07-28), 1 tool
  OK     core.tool_name_snake_case
  SKIP   oauth.metadata, oauth.issuer, oauth.pkce, oauth.registration: not needed, the server accepted the connection
```

`mcph.yaml` has `token: ${DOCS_TOKEN}`: the token is never written into the file, it is read from the environment `mcph` runs in.
