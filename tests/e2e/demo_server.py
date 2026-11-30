"""A small FastMCP server for the e2e tests; ``mcph doctor`` runs it as a subprocess.

Its behaviour is controlled through environment variables, which the tests set
in the ``env`` block of ``mcph.yaml`` (so that block is exercised too):

E2E_TOOLS          comma-separated tool names to expose (default: get_order,list_orders)
E2E_RICH_TOOL      if set, also expose `rich_order`: a tool with a title, annotations, arguments
                   and an output schema
E2E_STREAM_TOOLS   if set, also expose three tools whose answer is an event stream or waits:
                   `count` (reports progress while it counts), `ask` (asks the client a question
                   in the middle of the call: a request of the server) and `slow` (sleeps)
E2E_VERSION        server version to report (default: 9.9.9)
E2E_PID_FILE       file to write the server's process id to
E2E_FAIL_ON_START  if set, print an error to stderr and exit before serving
E2E_STARTUP_DELAY  seconds to sleep before serving
E2E_TRANSPORT      "http" to serve Streamable HTTP on 127.0.0.1:$E2E_PORT (default: stdio)
E2E_PORT           port for the http transport
E2E_AUTH           http only. "oauth": a complete local OAuth server (registration, sign-in
                   that approves at once, tokens). Any other value: require one of the
                   fixed bearer tokens like an OAuth-protected server;
                   valid tokens: e2e-secret-token (scope api.read) and
                   e2e-writer-token (scopes api.read and api.write)
E2E_REQUIRED_SCOPES  comma-separated scopes a token must have (with E2E_AUTH)
"""

import os
import sys
import time
from pathlib import Path

# The process id, and a failure to start, come before the slow import of FastMCP: a test that
# stops a server that hangs allows it one second to start, and on a busy machine (the tests run
# in parallel) the import alone can take longer.
pid_file = os.environ.get("E2E_PID_FILE")
if pid_file:
    Path(pid_file).write_text(str(os.getpid()))

if os.environ.get("E2E_FAIL_ON_START"):
    print("boom: the demo server refuses to start", file=sys.stderr)
    sys.exit(3)

from fastmcp import FastMCP  # noqa: E402  (late on purpose, see above)

time.sleep(float(os.environ.get("E2E_STARTUP_DELAY", "0")))

auth = None
if os.environ.get("E2E_AUTH") == "oauth":
    from fastmcp.server.auth.providers.in_memory import InMemoryOAuthProvider
    from mcp.server.auth.settings import ClientRegistrationOptions

    auth = InMemoryOAuthProvider(
        base_url=f"http://127.0.0.1:{os.environ['E2E_PORT']}",
        client_registration_options=ClientRegistrationOptions(
            enabled=True,
            valid_scopes=["api.read", "api.write"],
            default_scopes=["api.read"],
        ),
    )
elif os.environ.get("E2E_AUTH"):
    from fastmcp.server.auth import RemoteAuthProvider
    from fastmcp.server.auth.providers.jwt import StaticTokenVerifier
    from pydantic import AnyHttpUrl

    # Unauthenticated requests get a 401 pointing at the protected resource metadata.
    auth = RemoteAuthProvider(
        token_verifier=StaticTokenVerifier(
            tokens={
                "e2e-secret-token": {"client_id": "e2e", "scopes": ["api.read"]},
                "e2e-writer-token": {
                    "client_id": "e2e",
                    "scopes": ["api.read", "api.write"],
                },
            },
            required_scopes=[
                scope
                for scope in os.environ.get("E2E_REQUIRED_SCOPES", "").split(",")
                if scope
            ]
            or None,
        ),
        authorization_servers=[AnyHttpUrl(f"http://127.0.0.1:{os.environ['E2E_PORT']}")],
        base_url=f"http://127.0.0.1:{os.environ['E2E_PORT']}",
        scopes_supported=["api.read", "api.write"],
    )

mcp = FastMCP("e2e-server", version=os.environ.get("E2E_VERSION", "9.9.9"), auth=auth)


def register(tool_name: str) -> None:
    @mcp.tool(name=tool_name)
    def tool() -> str:
        return f"{tool_name} called"


for name in os.environ.get("E2E_TOOLS", "get_order,list_orders").split(","):
    register(name.strip())

if os.environ.get("E2E_RICH_TOOL"):
    from mcp.types import ToolAnnotations

    @mcp.tool(
        name="rich_order",
        title="Rich order",
        description="Fetch an order with every detail.",
        annotations=ToolAnnotations(
            title="Order getter",
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        ),
    )
    def rich_order(order_id: int, verbose: bool = False, tags: list[str] | None = None) -> dict:
        return {"id": order_id}

if os.environ.get("E2E_STREAM_TOOLS"):
    import asyncio

    from fastmcp import Context

    @mcp.tool(name="count")
    async def count(steps: int, ctx: Context) -> str:
        for step in range(1, steps + 1):
            await ctx.report_progress(step, steps, f"step {step}")
            await asyncio.sleep(0.05)
        return f"counted {steps}"

    @mcp.tool(name="ask")
    async def ask(ctx: Context) -> str:
        answer = await ctx.elicit("Your name?", response_type=str)
        return f"hello {answer.data}" if answer.action == "accept" else "no name"

    @mcp.tool(name="slow")
    async def slow(seconds: float) -> str:
        await asyncio.sleep(seconds)
        return "slow done"

if os.environ.get("E2E_TRANSPORT") == "http":
    mcp.run(
        transport="http",
        host="127.0.0.1",
        port=int(os.environ["E2E_PORT"]),
        show_banner=False,
    )
else:
    mcp.run(show_banner=False)
