"""A small agent for the end-to-end tests of ``mcph eval``.

It reads the MCP client configuration it is given, starts the server that the configuration names
(``mcph proxy``, as any client would), calls the tools it is told to, and prints an answer.

    fake_agent.py MCP_CONFIG [--call TOOL ...] [--mode MODE] [--pid-file FILE] [--child-file FILE]

Modes: ``ok`` (the default); ``fail`` (exit with 3 before it connects); ``hang`` (connect, call, and
then never end); ``no-connect`` (answer without using the server); ``child`` (use the server, and
leave a program behind that outlives the agent).
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("config")
parser.add_argument("--call", action="append", default=[])
parser.add_argument("--mode", default="ok")
parser.add_argument("--pid-file")
parser.add_argument("--child-file")
args = parser.parse_args()

if args.pid_file:
    Path(args.pid_file).write_text(str(os.getpid()))

if args.mode == "fail":
    print("the agent failed on purpose", file=sys.stderr)
    sys.exit(3)
if args.mode == "no-connect":
    print("an answer that never asked the server")
    sys.exit(0)


async def use(entry: dict) -> list[str]:
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport

    async with Client(StdioTransport(command=entry["command"], args=entry["args"])) as client:
        tools = [tool.name for tool in await client.list_tools()]
        for name in args.call:
            await client.call_tool(name, {})
        if args.mode == "hang":
            await asyncio.sleep(300)
    return tools


(entry,) = json.loads(Path(args.config).read_text())["mcpServers"].values()
tools = asyncio.run(use(entry))

if args.mode == "child":
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    Path(args.child_file).write_text(str(child.pid))

print(f"answer: used {', '.join(args.call) or 'nothing'} of {len(tools)} tools")
