# Authentication Through the Proxy

A server that uses OAuth wants a token from every client, and a client has to know how to get one: open a browser, run the sign-in, keep the token, renew it when it expires. Many clients cannot, or do it badly. With `mcph proxy` **the client does none of it**:

```text
 client ──────────────►  mcph proxy  ──── OAuth token ───►  server
        no authentication                 signs in, keeps
                                          and renews the token
```

- **Between the client and the proxy there is no authentication.** The client sends no token and needs no support for OAuth.
- **Between the proxy and the server the proxy signs in**, with the token that `mcph server auth login` stored, and **renews it by itself** when it expires.

So a tool that knows nothing about OAuth, such as the [MCP Inspector](https://github.com/modelcontextprotocol/inspector), a script, or a client that only has a URL field, can use a server that is behind a login. The proxy replaces any `Authorization` header the client sends with its own, and the token never reaches the client.

This page follows the [`oauth-server`](https://github.com/mcp-harness-io/mcph/tree/main/examples/oauth-server) example, which runs a complete OAuth server that approves every sign-in. See [Authentication & OAuth](../checks/auth.md#signing-in) for how to start it.

## Signing in once

The server is a server of `mcph.yaml` with `auth: {type: oauth}`:

```yaml title="examples/oauth-server/mcph.yaml"
extends:
  - builtin:core

servers:
  - name: docs
    transport: http
    url: http://127.0.0.1:8080/mcp
    auth:
      type: oauth
```

`mcph server auth login docs` gets the tokens. This is what happens, in the standard OAuth authorization code flow with PKCE:

1. `mcph` finds the authorization server that the MCP server announces, and registers itself there as a client if it has not (dynamic client registration, so there is nothing to configure).
2. It opens your browser on the sign-in page of the authorization server, and starts a small web server on your machine to receive the answer.
3. You sign in. The browser goes back to that local address with a one-time code.
4. `mcph` exchanges the code for tokens: an **access token**, which the server wants with every request and which lives for minutes or an hour, and, if the server issues one, a **refresh token**, which only gets new access tokens and lives much longer.
5. It stores both in the state directory of `mcph`, in files that only you can read.

```console
$ mcph server auth login docs
Signing in to docs (http://127.0.0.1:8080/mcp)
Opening your browser. If it does not open, visit:
  http://127.0.0.1:8080/authorize?response_type=code&client_id=...&redirect_uri=...&scope=api.read+api.write
Logged in to docs; the token expires in 60 min.
mcph renews it with the refresh token that the server issued.
```

The last line says whether a refresh token was issued. The details, `status`, `logout` and where the files are, are on [Authentication & OAuth](../checks/auth.md#signing-in).

Without a login, the proxy still starts. It answers the client's requests with an error that says what to do, and says it on its standard error too:

```console
mcph proxy: not logged in (run `mcph server auth login docs`)
```

## A client that signs in to nothing

With the login stored, start the proxy over HTTP (see [Over HTTP](proxy.md#over-http)):

```console
$ mcph proxy --server docs --transport http --port 9000
mcph proxy: recording to /path/to/examples/oauth-server/.mcph/traces/20261203T155152Z-99e50f.jsonl
mcph proxy: proxying the server docs (http)
mcph proxy: listening on http://127.0.0.1:9000/mcp
```

The demo client (run from `examples/client`) sends no token. To the server itself it is refused, and through the proxy it works:

```console
$ python client.py --call get_page '{"page": "x"}' --url http://127.0.0.1:8080/mcp
could not talk to the server: Server returned an error response

$ python client.py --call search_docs '{"query": "mcph"}' --url http://127.0.0.1:9000/mcp
connected to docs-server
tools: search_docs, get_page
search_docs({"query": "mcph"}) -> 3 results for mcph
```

The first call is to the server (port 8080), the second to the proxy (port 9000). The proxy listens on your own machine only, and refuses requests from web pages, so that this login is not open to anyone else: see [Only you can reach it](proxy.md#only-you-can-reach-it).

The same works over stdio: a client that starts `mcph proxy --server docs` needs no token in its configuration, as in [Over stdio](proxy.md#over-stdio).

## Renewal

An access token does not last. `mcph` renews it by itself, with the refresh token, and the client does not notice:

- **Before a request.** Every request the proxy sends is sent with the stored token. If it has expired, or will within a minute, the proxy gets a new one first. This happens in the middle of a session too, whenever the token runs out, however long the client stays connected.
- **After a refusal.** If the server answers a request with `401` all the same (the token was revoked, or the clocks differ), the proxy renews the token and tries that request once more.
- **One at a time.** Renewals do not overlap, so a refresh token that the authorization server replaces with every use is never used twice. A new refresh token replaces the old one in the store, and so does the new access token.

To see it without waiting an hour, the stored token of the example was made to expire (by changing its expiry in the stored file). The client calls the proxy as before:

```console
$ mcph server auth status
docs  logged in; the token expired 3 min ago; refresh token stored

$ python client.py --call search_docs '{"query": "mcph"}' --url http://127.0.0.1:9000/mcp
connected to docs-server
tools: search_docs, get_page
search_docs({"query": "mcph"}) -> 3 results for mcph

$ mcph server auth status
docs  logged in; the token expires in 60 min; refresh token stored
```

The call worked, and the stored token is a new one. The proxy reads the store for every request, so **a login or a renewal made elsewhere is used at once**: `mcph doctor run` in another terminal, a second proxy, or a new `mcph server auth login`. You never restart the proxy for a token.

## When it cannot renew

A token cannot be renewed when the server issued no refresh token, or the authorization server no longer accepts it (it expired, or was revoked). The proxy then answers the client with an error that says what to do, and says the same on its standard error:

```console
$ mcph server auth status
docs  logged in; the token expired 3 min ago; no refresh token

$ python client.py --call search_docs '{"query": "mcph"}' --url http://127.0.0.1:9000/mcp
could not talk to the server: mcph proxy: the stored token expired 3 min ago (run `mcph server auth login docs`)
```

```console
mcph proxy: the stored token expired 3 min ago (run `mcph server auth login docs`)
```

A refresh that the authorization server refuses says why: ``the server rejected the stored token and refreshing it failed: ... (run `mcph server auth login docs`)``. Sign in again, in another terminal, and leave the proxy running:

```console
$ mcph server auth login docs
Signing in to docs (http://127.0.0.1:8080/mcp)
...
Logged in to docs; the token expires in 60 min.

$ python client.py --call search_docs '{"query": "mcph"}' --url http://127.0.0.1:9000/mcp
connected to docs-server
tools: search_docs, get_page
search_docs({"query": "mcph"}) -> 3 results for mcph
```

Nothing in the stored login is changed by a refresh that fails, so a login that is still valid is never lost to a network error.

## A client that starts the proxy

A client that starts `mcph` as a process gives it a minimal environment, as on [The token a client does not have](proxy.md#the-token-a-client-does-not-have). The stored login is found through your home directory, which a client passes on, so the default place works. If you moved the state directory with `MCPH_STATE_DIR`, the client has to pass that on, in its own `env` setting:

```json
{
  "mcpServers": {
    "docs": {
      "command": "uvx",
      "args": ["mcph", "-c", "/path/to/mcph.yaml", "proxy", "--server", "docs"],
      "env": { "MCPH_STATE_DIR": "/path/to/state" }
    }
  }
}
```

Without it the proxy looks in the default place, finds no login, and says `not logged in`, although `mcph server auth status` in your shell says otherwise.

## Bearer tokens

A server with `auth: {type: bearer}` is treated the same way, with one difference: the token is a fixed value, from an environment variable or the `env_file` of the entry, and `mcph` cannot renew it. The client needs no token here either. See [The token a client does not have](proxy.md#the-token-a-client-does-not-have).
