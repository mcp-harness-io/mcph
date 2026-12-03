"""A small MCP client for trying mcph: it connects, lists the tools, and calls the ones you name.

    python client.py --call get_order '{"order_id": "1042"}' -- python ../orders-server/server.py
    python client.py --call search_docs '{"query": "mcph"}' --url http://127.0.0.1:8081/mcp

It is the client in the pages about `mcph proxy`: put `mcph proxy --` in front of the command, or
point --url at a proxy, and what it says to the server is recorded.
"""

import argparse
import asyncio
import json

from fastmcp import Client
from fastmcp.client.transports import StdioTransport, StreamableHttpTransport
from mcp.types import Implementation


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--url", help="the Streamable HTTP endpoint of a server (or of a proxy)")
    parser.add_argument(
        "--call",
        nargs=2,
        action="append",
        default=[],
        metavar=("TOOL", "ARGUMENTS"),
        help="call a tool, with its arguments as JSON (repeat for several calls)",
    )
    parser.add_argument("command", nargs="*", help="after --: the command that starts a stdio server")
    args = parser.parse_args()
    if bool(args.url) == bool(args.command):
        parser.error("give a server: --url URL, or a command after --")
    return args


async def talk(args: argparse.Namespace) -> None:
    if args.url:
        transport = StreamableHttpTransport(args.url)
    else:
        transport = StdioTransport(args.command[0], args.command[1:])
    async with Client(transport, client_info=Implementation(name="demo-client", version="1.0")) as client:
        info = client.server_info
        print(f"connected to {info.name if info else '?'}")
        tools = await client.list_tools()
        print("tools: " + ", ".join(tool.name for tool in tools))
        for name, text in args.call:
            result = await client.call_tool(name, json.loads(text), raise_on_error=False)
            body = " ".join(part.text for part in result.content if hasattr(part, "text"))
            print(f"{name}({text}) -> {'ERROR ' if result.is_error else ''}{body}")


async def main() -> None:
    args = arguments()
    try:
        await talk(args)
    except Exception as exc:  # a client that cannot connect says so in one line
        raise SystemExit(f"could not talk to the server: {exc}")


asyncio.run(main())
