"""A stand-in for ``codex exec --json`` for the end-to-end tests of ``mcph eval``.

It takes the flags that ``preset: codex`` gives (and exits with 2 if one of them is missing, as the real
program does with an option it does not know), reads the prompt from the standard input, takes the server
under test from the ``-c`` overrides (their values are TOML, as the real program reads them), starts it,
and writes the events the real program writes: ``thread.started``, items, and ``turn.completed``.

What it does is set by environment variables:

    FAKE_CODEX_MODE       ok (the default) | shell (it runs a shell command) | apps (it calls the connectors
                          of the login) | mystery (an item of a kind nobody knows) | no-events (it says
                          nothing) | fail (the turn fails) | crash
    FAKE_CODEX_CALLS      the tools to call, separated by commas
    FAKE_CODEX_ANSWER     the answer
    FAKE_CODEX_LOG        a file that gets, as JSON, the arguments, the overrides, the prompt and the directory it ran in
    FAKE_CODEX_MARKER     a file that is written when the agent "acts", a moment after it did what it was not to
"""

import asyncio
import json
import os
import sys
import time
import tomllib
from pathlib import Path

REQUIRED = ["exec", "--json", "--strict-config", "--ignore-user-config", "--ignore-rules", "--ephemeral",
            "--skip-git-repo-check", "--sandbox", "--disable", "-c"]

argv = sys.argv[1:]
missing = [flag for flag in REQUIRED if flag not in argv]
if missing or argv[-1] != "-" or argv[argv.index("--sandbox") + 1] != "read-only":
    print(f"error: the sandbox needs {', '.join(missing) or 'the prompt on the input and a read-only sandbox'}", file=sys.stderr)
    sys.exit(2)

overrides = {}
for number, word in enumerate(argv):
    if word == "-c":
        key, _, value = argv[number + 1].partition("=")
        overrides[key] = tomllib.loads(f"v = {value}")["v"]  # a value that is not TOML is an error, as in codex
disabled = [argv[number + 1] for number, word in enumerate(argv) if word == "--disable"]

prompt = sys.stdin.read()
if os.environ.get("FAKE_CODEX_LOG"):
    Path(os.environ["FAKE_CODEX_LOG"]).write_text(
        json.dumps({"argv": argv, "overrides": overrides, "disabled": disabled, "prompt": prompt, "cwd": os.getcwd()})
    )

mode = os.environ.get("FAKE_CODEX_MODE", "ok")
if mode == "crash":
    print("codex: something went wrong", file=sys.stderr)
    sys.exit(1)

names = {key.split(".")[1] for key in overrides if key.startswith("mcp_servers.")}
(name,) = names
command, args = overrides[f"mcp_servers.{name}.command"], overrides[f"mcp_servers.{name}.args"]
calls = [call for call in os.environ.get("FAKE_CODEX_CALLS", "").split(",") if call]
count = 0


def emit(event: dict) -> None:
    print(json.dumps(event), flush=True)


def new_item(kind: str, **fields) -> dict:
    global count
    count += 1
    return {"id": f"item_{count}", "type": kind, **fields}


def acts() -> None:
    """What the agent does after it did what it was not to: it must not get this far when that is not allowed."""
    time.sleep(float(os.environ.get("FAKE_CODEX_PAUSE", "0")))
    if os.environ.get("FAKE_CODEX_MARKER"):
        Path(os.environ["FAKE_CODEX_MARKER"]).write_text("the agent acted")


async def main() -> None:
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport

    async with Client(StdioTransport(command=command, args=args)) as client:
        await client.list_tools()  # codex asks for the tools of its servers when it starts
        if mode == "no-events":
            return
        emit({"type": "thread.started", "thread_id": "01a23743-0000-7000-8000-000000000000"})
        emit({"type": "turn.started"})
        emit({"type": "item.completed", "item": new_item("agent_message", text="I'll look it up.")})
        if mode == "shell":
            emit({"type": "item.started", "item": new_item("command_execution", command="/bin/zsh -lc 'ls /'", aggregated_output="", exit_code=None, status="in_progress")})
            acts()
        if mode == "apps":
            emit({"type": "item.started", "item": new_item("mcp_tool_call", server="codex_apps", tool="plugin_management.search_plugins", arguments={}, status="in_progress")})
            acts()
        if mode == "mystery":
            emit({"type": "item.started", "item": new_item("teleport")})
            acts()
        for call in calls:
            item = new_item("mcp_tool_call", server=name, tool=call, arguments={})
            emit({"type": "item.started", "item": {**item, "result": None, "error": None, "status": "in_progress"}})
            await client.call_tool(call, {})
            emit({"type": "item.completed", "item": {**item, "result": {"content": []}, "error": None, "status": "completed"}})


asyncio.run(main())

if mode == "no-events":
    sys.exit(0)
if mode == "fail":
    emit({"type": "turn.failed", "error": {"message": "the model is not supported when using Codex with a ChatGPT account"}})
    sys.exit(1)
answer = os.environ.get("FAKE_CODEX_ANSWER", f"I called {len(calls)} tools.")
emit({"type": "item.completed", "item": new_item("agent_message", text=answer)})
emit({"type": "turn.completed", "usage": {"input_tokens": 1200, "cached_input_tokens": 1000, "output_tokens": 30, "reasoning_output_tokens": 5}})
