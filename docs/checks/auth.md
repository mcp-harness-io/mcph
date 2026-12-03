# Authentication & OAuth

A server that needs authentication refuses a client that has no token. This page explains what `mcph doctor run` says when that happens, how it checks the OAuth setup a server announces, and how to sign in to a server that uses OAuth. The rules and the exit codes of `doctor` are on [Running Doctor](doctor.md).

## Refusals

When an `http` server answers `401` (or `403`, for a token that lacks a scope), `doctor` says why instead of a generic error. The first line says what happened, and the lines under it say what the server announced about its authentication:

| Line | What it is |
|---|---|
| `challenge:` | The `WWW-Authenticate` header of the refusal. |
| `error:`, `server says:` | The error code and the explanation the server gave, when it gave them. |
| `scope the server asks for:` | The scope the server says the token needs. |
| `metadata:` | The URL of the server's protected resource metadata ([RFC 9728](https://www.rfc-editor.org/rfc/rfc9728)). |
| `authorization server:` | The authorization server the resource announces. |
| `scopes:` | The scopes the resource says it supports. |

What the first line says depends on how the server is set up in `mcph.yaml`:

| `auth` of the server | The first line |
|---|---|
| none | ``authentication required: the server answered 401 (add `auth` to this server in mcph.yaml)`` |
| `bearer`, the token is rejected | `the server rejected the token in $DOCS_TOKEN (HTTP 401)` |
| `bearer`, the token lacks a scope | `the token in $DOCS_TOKEN lacks a scope the server requires` |
| `oauth`, not logged in | ``not logged in (run `mcph server auth login docs`)`` |
| `oauth`, the token expired and cannot be renewed | ``the stored token expired 3 min ago (run `mcph server auth login docs`)`` |
| `oauth`, the server rejects the stored token | ``the server rejected the stored token (HTTP 401); run `mcph server auth login docs` again`` |
| `oauth`, the token lacks a scope | ``the stored token lacks a scope the server requires (add it to `scopes`, then run `mcph server auth login docs` again)`` |

The `bearer` cases with their output are on [Configuration & Auth](../getting-started/configuration.md#bearer-token). The scope cases are the ones with no live example here: a server has to answer `403` with `insufficient_scope`, and the messages above are those of the code, which its tests check. (With the MCP SDK that `mcph` uses, `scopes` does not change what a sign-in asks for: see [below](#scopes).)

A server that sends the details looks like this (this is the test server of the `mcph` repository, `tests/e2e/demo_server.py`, which requires a scope that the token does not have; the lines about the authorization server are cut):

```console
$ DOCS_TOKEN=e2e-secret-token mcph doctor run
docs
  ERROR  the server rejected the token in $DOCS_TOKEN (HTTP 401)
         error: invalid_token
         server says: Authentication failed. The provided bearer token is invalid, expired, or no longer recognized by the server. To resolve: clear authentication tokens in your MCP client and reconnect. Your client should automatically re-register and obtain new tokens.
         scope the server asks for: api.write
         metadata: http://127.0.0.1:8081/.well-known/oauth-protected-resource/mcp
         authorization server: http://127.0.0.1:8081/
         scopes: api.read, api.write
```

## OAuth checks

A server that needs authentication announces how to get a token: its protected resource metadata names an authorization server, and that server has metadata of its own. A mistake there stops a client from signing in at all, so `doctor` checks it, before anyone tries. The checks are four rules of the `core` pack, and you can set each of them like any other rule (see [Running Doctor](doctor.md#rules)):

| Rule | Severity | Looks for |
|---|---|---|
| `oauth.metadata` | error | The authorization server's metadata can be found and has an authorization and a token endpoint. |
| `oauth.issuer` | error (warning if only a trailing slash differs) | The metadata's `issuer` is the authorization server the resource announced. |
| `oauth.pkce` | error | PKCE with `S256` is advertised. |
| `oauth.registration` | warning | Dynamic client registration is offered. |

They only send unauthenticated requests, and only for a server that needs authentication. For a server that accepted the connection they are listed as `SKIP: not needed, the server accepted the connection`, as in the outputs on [Running Doctor](doctor.md#reading-the-output).

This is the [`oauth-server`](https://github.com/mcp-harness-io/mcph/tree/main/examples/oauth-server) example before anyone signed in. The server refused, so the tools could not be listed, but the OAuth setup is fine:

```console
$ mcph doctor run
Checking 1 server from /path/to/mcph.yaml

docs
  ERROR  not logged in (run `mcph server auth login docs`)
         challenge: Bearer resource_metadata="http://127.0.0.1:8080/.well-known/oauth-protected-resource/mcp"
         authorization server: http://127.0.0.1:8080/
         scopes: api.read, api.write
  SKIP   core.tool_name_snake_case: mcph could not connect to the server
  OK     oauth.metadata
  OK     oauth.issuer
  OK     oauth.pkce
  OK     oauth.registration

1 of 1 server failed.
```

When the setup is wrong, the rule says what and where. Here the authorization server's metadata cannot be found (again the test server, which has no such metadata):

```console
  ERROR  oauth.metadata: cannot find the metadata of the authorization server http://127.0.0.1:8081/ (tried: http://127.0.0.1:8081/.well-known/oauth-authorization-server (404); http://127.0.0.1:8081/.well-known/openid-configuration (404))
  SKIP   oauth.issuer, oauth.pkce, oauth.registration: the authorization server's metadata was not found
```

The other rules are skipped because they need that metadata.

## Signing in

A server that uses OAuth has `auth: {type: oauth}` in `mcph.yaml` (see [Configuration & Auth](../getting-started/configuration.md#oauth-sign-in)), and you sign in once with `mcph server auth login`. To try it on your machine, use the `oauth-server` example. It runs a complete OAuth server in memory, which approves every sign-in without asking for a password, so it is for trying `mcph` and nothing else:

```bash
pip install "mcph[gateway]"       # the example uses the server part of FastMCP
git clone https://github.com/mcp-harness-io/mcph
cd mcph/examples/oauth-server
python server.py &                # http://127.0.0.1:8080/mcp
export MCPH_STATE_DIR=/tmp/mcph-state   # keep the example's login apart from your own
```

??? example "The example server and its `mcph.yaml`"

    ```python title="examples/oauth-server/server.py"
    --8<-- "examples/oauth-server/server.py"
    ```

    ```yaml title="examples/oauth-server/mcph.yaml"
    --8<-- "examples/oauth-server/mcph.yaml"
    ```

Then:

```console
$ mcph server auth login docs
Signing in to docs (http://127.0.0.1:8080/mcp)
Opening your browser. If it does not open, visit:
  http://127.0.0.1:8080/authorize?response_type=code&client_id=...&redirect_uri=...&scope=api.read+api.write
Logged in to docs; the token expires in 60 min.
mcph renews it with the refresh token that the server issued.
```

(The URL is shortened here.) `login` opens your browser on the server's sign-in page. With a real server you sign in there, and the page sends the browser back to a small web server that `mcph` runs on your machine for the purpose, which hands over the code. If the browser does not open, the URL is printed to visit by hand. `--timeout SECONDS` is how long to wait for you (default 300). A server that is unknown, or does not use `auth: {type: oauth}`, exits with `2`, and a sign-in that fails exits with `1`.

From then on every command uses the token:

```console
$ mcph server auth status
docs  logged in; the token expires in 60 min; refresh token stored

$ mcph doctor run
Checking 1 server from /path/to/mcph.yaml

docs
  OK     connected in 20 ms (docs-server 4.2.6, MCP 2026-07-28), 2 tools
  OK     core.tool_name_snake_case
  SKIP   oauth.metadata, oauth.issuer, oauth.pkce, oauth.registration: not needed, the server accepted the connection

All servers OK.
```

`mcph server auth status` lists every OAuth server of the file (or the one you name), with when its token expires and whether a refresh token is kept. `mcph server auth logout docs` deletes the stored token:

```console
$ mcph server auth logout docs
Logged out of docs.
$ mcph server auth logout docs
docs was not logged in.
$ mcph server auth status
docs  not logged in
```

### Access and refresh tokens

An access token usually expires after a few minutes or an hour. When the server issued a **refresh token** too, `mcph` uses it to get a new access token as soon as the old one has expired, or is about to, so `doctor` and the other commands keep working without another sign-in for as long as the authorization server accepts the refresh token.

To see it without waiting an hour, the stored token of the example was made to expire (by changing its expiry in the stored file):

```console
$ mcph server auth status
docs  logged in; the token expired 3 min ago; refresh token stored

$ mcph doctor run
Checking 1 server from /path/to/mcph.yaml

docs
  OK     connected in 3 ms (docs-server 4.2.6, MCP 2026-07-28), 2 tools
  OK     core.tool_name_snake_case
...
$ mcph server auth status
docs  logged in; the token expires in 60 min; refresh token stored
```

`doctor` renewed the token on its own. When the server issued no refresh token, or the authorization server no longer accepts it (it expired or was revoked), `doctor` says so and asks you to sign in again:

```console
$ mcph server auth status
docs  logged in; the token expired 3 min ago; no refresh token

$ mcph doctor run
Checking 1 server from /path/to/mcph.yaml

docs
  ERROR  the stored token expired 3 min ago (run `mcph server auth login docs`)
         challenge: Bearer resource_metadata="http://127.0.0.1:8080/.well-known/oauth-protected-resource/mcp"
         authorization server: http://127.0.0.1:8080/
         scopes: api.read, api.write
  SKIP   core.tool_name_snake_case: mcph could not connect to the server
  OK     oauth.metadata
...
```

`login` tells you which case you are in right after signing in: either `mcph renews it with the refresh token that the server issued.`, or `The server issued no refresh token, so you will have to log in again then.`

Some authorization servers issue a refresh token only to a client that asks for the `offline_access` scope. The sign-in asks for it when the server's metadata lists it. A login made with a version of `mcph` before 0.3.0 kept no refresh token: sign in once more to get one.

### Token storage

In files that only you can read, in the state directory of `mcph`: `~/Library/Application Support/mcph` on macOS, `~/.local/state/mcph` on Linux (the user state directory of [platformdirs](https://pypi.org/project/platformdirs/)). Set `MCPH_STATE_DIR` to put it elsewhere. A server has a folder of its own there, named after the server and a hash of its URL and `scopes`:

```
$MCPH_STATE_DIR/oauth/docs-3fbcc92eecd0/
```

So a changed URL or changed `scopes` is a new login, and the old one stays where it was until you log out. A refresh token stays valid much longer than an access token, so that directory deserves the care you give your other credentials.

### `scopes`

`scopes` is accepted, but with the MCP SDK that `mcph` uses today it does not change what a sign-in asks for: the SDK takes the scope from what the server announces (its `WWW-Authenticate` header, then its protected resource metadata, then the authorization server's metadata). With the example, which announces `api.read` and `api.write`, the sign-in asked for both whether `scopes` was left out, `[api.read]` or `[api.write]`. Changing `scopes` does make `mcph` forget the stored login, as the folder name above says.

### CI

Nobody can sign in through a browser in a CI job. Use a [`bearer` token](../getting-started/configuration.md#bearer-token) from an environment variable, for a server that accepts one.

## Issuer mismatch

An authorization server is announced twice: by the resource (in its protected resource metadata), and by itself (the `issuer` of its own metadata). The standard ([RFC 8414](https://www.rfc-editor.org/rfc/rfc8414)) wants the two to be identical. Some servers differ by a trailing slash, `https://auth.example.com/` against `https://auth.example.com`, and a strict client refuses to sign in.

The `oauth-server` example does it on request: start it with `ISSUER_WITHOUT_SLASH=1`. `doctor` sees it before anyone signs in, as a warning that says what to set:

```console
$ mcph doctor run
Checking 1 server from /path/to/mcph.yaml

docs
  ERROR  not logged in (run `mcph server auth login docs`)
         challenge: Bearer resource_metadata="http://127.0.0.1:8080/.well-known/oauth-protected-resource/mcp"
         authorization server: http://127.0.0.1:8080/
         scopes: api.read, api.write
  SKIP   core.tool_name_snake_case: mcph could not connect to the server
  OK     oauth.metadata
  WARN   oauth.issuer: the resource announces its authorization server as http://127.0.0.1:8080/ but that server's metadata says http://127.0.0.1:8080; they differ only by a trailing slash, which strict clients refuse (RFC 8414); set `ignore_issuer_trailing_slash: true` under `auth` to have mcph accept it
  OK     oauth.pkce
  OK     oauth.registration

1 of 1 server failed, 1 warning.
```

and the sign-in stops:

```console
$ mcph server auth login docs
Signing in to docs (http://127.0.0.1:8080/mcp)
Error: Authorization server metadata issuer mismatch: http://127.0.0.1:8080 != http://127.0.0.1:8080/ (if the two differ only by a trailing slash, set `ignore_issuer_trailing_slash: true` under `auth`)
```

The right fix is on the server. Until it is fixed, you can have `mcph` accept the difference, and only that difference:

```yaml title="mcph.yaml"
servers:
  - name: docs
    transport: http
    url: http://127.0.0.1:8080/mcp
    auth:
      type: oauth
      ignore_issuer_trailing_slash: true
```

```console
$ mcph server auth login docs
Signing in to docs (http://127.0.0.1:8080/mcp)
Opening your browser. If it does not open, visit:
  http://127.0.0.1:8080/authorize?response_type=code&client_id=...
Logged in to docs; the token expires in 60 min.
mcph renews it with the refresh token that the server issued.
```

An issuer that differs in any other way is still refused.
