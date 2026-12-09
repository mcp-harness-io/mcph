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

A server that needs authentication announces how to get a token: its protected resource metadata names an authorization server, and that server has metadata of its own. A mistake there stops a client from signing in at all, so `doctor` checks it, before anyone tries. The checks are four rules of the `core` pack, and you can set each of them like any other rule (see [Rules](rules.md)):

| Rule | Severity | Looks for |
|---|---|---|
| `oauth.metadata` | error | The authorization server's metadata can be found and has an authorization and a token endpoint. |
| `oauth.issuer` | error (warning if only a trailing slash differs) | The metadata's `issuer` is the authorization server the resource announced. |
| `oauth.pkce` | error | PKCE with `S256` is advertised. |
| `oauth.registration` | warning | Dynamic client registration is offered. |

They only send unauthenticated requests, and only for a server that needs authentication. For a server that accepted the connection they are listed as `SKIP: not needed, the server accepted the connection`, as in the outputs on [Running Doctor](doctor.md#reading-the-output).

This is the [`oauth-server`](https://github.com/mcp-harness-io/mcph/tree/main/examples/oauth-server) example before anyone signed in. The server refused, so the tools could not be listed, but the OAuth setup is fine:

```console
--8<-- "examples/oauth-server/outputs/1-doctor-before-login.txt"
```

When the setup is wrong, the rule says what and where. Here the authorization server's metadata cannot be found (again the test server, which has no such metadata):

```console
  ERROR  oauth.metadata: cannot find the metadata of the authorization server http://127.0.0.1:8081/ (tried: http://127.0.0.1:8081/.well-known/oauth-authorization-server (404); http://127.0.0.1:8081/.well-known/openid-configuration (404))
  SKIP   oauth.issuer, oauth.pkce, oauth.registration: the authorization server's metadata was not found
```

The other rules are skipped because they need that metadata.

## Signing in

A server that uses OAuth has `auth: {type: oauth}` in `mcph.yaml` (see [Configuration & Auth](../getting-started/configuration.md#oauth-and-client_credentials)), and you sign in once with `mcph server auth login`. To try it on your machine, use the `oauth-server` example. It runs a complete OAuth server in memory, which approves every sign-in without asking for a password, so it is for trying `mcph` and nothing else:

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
--8<-- "examples/oauth-server/outputs/2-login.txt"
```

(`record.sh` shortens the URL: its client id, state and code challenge are random. It signs in with `approve.sh` in place of a browser, which approves at once.) `login` opens your browser on the server's sign-in page. With a real server you sign in there, and the page sends the browser back to a small web server that `mcph` runs on your machine for the purpose, which hands over the code. If the browser does not open, the URL is printed to visit by hand. `--timeout SECONDS` is how long to wait for you (default 300). A server that is unknown, or does not use `auth: {type: oauth}`, exits with `2`, and a sign-in that fails exits with `1`.

From then on every command uses the token:

```console
--8<-- "examples/oauth-server/outputs/3-status-doctor.txt"
```

`mcph server auth status` lists every OAuth server of the file (or the one you name), with when its token expires and whether a refresh token is kept. `mcph server auth logout docs` deletes the stored token:

```console
--8<-- "examples/oauth-server/outputs/4-logout.txt"
```

### Access and refresh tokens

An access token usually expires after a few minutes or an hour. When the server issued a **refresh token** too, `mcph` uses it to get a new access token as soon as the old one has expired, or is about to, so `doctor` and the other commands keep working without another sign-in for as long as the authorization server accepts the refresh token.

To see it without waiting an hour, `tamper.py` of the example changes the expiry of the stored token to three minutes ago (and, in the second case below, deletes the refresh token):

```console
--8<-- "examples/oauth-server/outputs/5-refresh.txt"
```

`doctor` renewed the token on its own. When the server issued no refresh token, or the authorization server no longer accepts it (it expired or was revoked), `doctor` says so and asks you to sign in again:

```console
--8<-- "examples/oauth-server/outputs/6-no-refresh.txt"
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

### Machine-to-Machine (M2M) & CI

Nobody can sign in through a browser in an automated CI job. For non-interactive machine-to-machine authentication against OAuth 2.1 servers, configure `client_id` and `client_secret` (either with `type: client_credentials` or under `type: oauth`):

```yaml
servers:
  - name: billing
    transport: http
    url: https://billing.internal.corp/mcp
    auth:
      type: client_credentials
      client_id: ${BILLING_CLIENT_ID}
      client_secret: ${BILLING_CLIENT_SECRET}
      scopes: [billing.read, billing.write]
      token_endpoint: https://auth.internal.corp/oauth/token  # optional override
```

`mcph` acquires access tokens automatically without opening a browser and renews them when expired. With `type: oauth`, omitting `client_secret` in local development uses the interactive browser sign-in, while providing `client_secret` in CI runs the headless `client_credentials` exchange.

A static [`bearer` token](../getting-started/configuration.md#bearer-token) from an environment variable is also supported for servers that accept one.

## Issuer mismatch

An authorization server is announced twice: by the resource (in its protected resource metadata), and by itself (the `issuer` of its own metadata). The standard ([RFC 8414](https://www.rfc-editor.org/rfc/rfc8414)) wants the two to be identical. Some servers differ by a trailing slash, `https://auth.example.com/` against `https://auth.example.com`, and a strict client refuses to sign in.

The `oauth-server` example does it on request: start it with `ISSUER_WITHOUT_SLASH=1`. `doctor` sees it before anyone signs in, as a warning that says what to set:

```console
--8<-- "examples/oauth-server/outputs/7-issuer-doctor.txt"
```

and the sign-in stops:

```console
--8<-- "examples/oauth-server/outputs/8-issuer-login-fails.txt"
```

The right fix is on the server. Until it is fixed, you can have `mcph` accept the difference, and only that difference:

```yaml title="examples/oauth-server/slash.yaml"
--8<-- "examples/oauth-server/slash.yaml"
```

```console
--8<-- "examples/oauth-server/outputs/9-issuer-login-ok.txt"
```

An issuer that differs in any other way is still refused.
