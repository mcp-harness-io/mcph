import json
import os

import uvicorn
from fastmcp import FastMCP
from fastmcp.server.auth.providers.in_memory import InMemoryOAuthProvider
from mcp.server.auth.settings import ClientRegistrationOptions

PORT = int(os.environ.get("PORT", "8080"))
BASE_URL = f"http://127.0.0.1:{PORT}"

# A complete OAuth server in memory: it registers clients, signs in (without asking for a
# password: it approves at once) and issues tokens. For trying mcph, never for real use.
auth = InMemoryOAuthProvider(
    base_url=BASE_URL,
    client_registration_options=ClientRegistrationOptions(
        enabled=True,
        valid_scopes=["api.read", "api.write"],
        default_scopes=["api.read"],
    ),
)

mcp = FastMCP("docs-server", auth=auth)


@mcp.tool()
def search_docs(query: str) -> str:
    """Search the documentation."""
    return f"3 results for {query}"


@mcp.tool()
def get_page(page_id: str) -> str:
    """Read one page of the documentation."""
    return f"Page {page_id}"


class IssuerWithoutSlash:
    """With ISSUER_WITHOUT_SLASH=1: the metadata of the authorization server says its issuer
    without the trailing slash, while the server announces it with one. Real servers do this,
    and the standard wants the two to be identical (see `ignore_issuer_trailing_slash`)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] != "/.well-known/oauth-authorization-server":
            return await self.app(scope, receive, send)

        async def rewrite(message):
            if message["type"] == "http.response.start":
                message["headers"] = [(k, v) for k, v in message["headers"] if k != b"content-length"]
            elif message["type"] == "http.response.body":
                metadata = json.loads(message["body"])
                metadata["issuer"] = metadata["issuer"].rstrip("/")
                message["body"] = json.dumps(metadata).encode()
            await send(message)

        await self.app(scope, receive, rewrite)


if __name__ == "__main__":
    app = mcp.http_app()
    if os.environ.get("ISSUER_WITHOUT_SLASH"):
        app = IssuerWithoutSlash(app)
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
