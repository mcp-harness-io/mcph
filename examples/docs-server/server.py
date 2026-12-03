import os

import uvicorn
from mcp.server.mcpserver import MCPServer
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

TOKEN = os.environ["DOCS_TOKEN"]
PORT = int(os.environ.get("PORT", "8080"))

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
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
