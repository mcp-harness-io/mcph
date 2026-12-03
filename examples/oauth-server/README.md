# oauth-server

An `http` (Streamable HTTP) server with two tools that is protected by OAuth: a complete authorization server in memory (it registers clients, signs you in and issues tokens) next to the MCP endpoint. It signs in **without asking for a password**, so it is for trying `mcph`, never for real use.

It uses the server part of FastMCP, which comes with the `gateway` extra of `mcph`:

```bash
pip install "mcph[gateway]"
cd examples/oauth-server
python server.py &                    # serves http://127.0.0.1:8080/mcp; PORT=9000 changes the port
mcph doctor run                       # fails: not logged in, and the OAuth checks pass
mcph server auth login docs           # opens your browser, which comes back at once
mcph server auth status
mcph doctor run                       # works
mcph server auth logout docs
```

The tokens are kept in `mcph`'s state directory; set `MCPH_STATE_DIR` to a scratch directory to leave your own logins alone.

## A server that announces its issuer wrongly

Real servers sometimes announce their authorization server with a trailing slash (`http://127.0.0.1:8080/`) while that server's own metadata says its issuer without one. The standard wants the two to be identical. Start the server with `ISSUER_WITHOUT_SLASH=1` to see what `mcph` says:

```bash
ISSUER_WITHOUT_SLASH=1 python server.py &
mcph doctor run                       # oauth.issuer warns, and says what to set
mcph server auth login docs           # fails: Authorization server metadata issuer mismatch
```

Then add `ignore_issuer_trailing_slash: true` under `auth` in `mcph.yaml` and log in again.
