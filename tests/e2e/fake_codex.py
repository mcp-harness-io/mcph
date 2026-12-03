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

With ``--output-schema`` it is a judge: it takes the flags of ``codex_judge_command`` (and exits with 2 if one is missing, or if
it is given an MCP server), reads the schema file, reads the criteria from the prompt, and answers each of them in its last
message. Then:

    FAKE_CODEX_JUDGE_MODE ok (the default) | shell (it runs a shell command) | invalid (its answer misses the criteria) |
                          fail (the turn fails) | crash
    FAKE_CODEX_VERDICTS   the verdicts that are not ``met``, as ``grounded=not_met,tone=cannot_tell``
    FAKE_CODEX_JUDGE_LOG  a file that gets, as a line of JSON for each judgment, the arguments, the schema, the prompt and the directory
    FAKE_CODEX_PAUSE and FAKE_CODEX_MARKER work as for the agent
"""

import asyncio
import json
import os
import re
import sys
import time
import tomllib
from pathlib import Path

REQUIRED = ["exec", "--json", "--strict-config", "--ignore-user-config", "--ignore-rules", "--ephemeral",
            "--skip-git-repo-check", "--sandbox", "--disable", "-c"]

argv = sys.argv[1:]
judging = "--output-schema" in argv
missing = [flag for flag in (REQUIRED if not judging else [*REQUIRED, "--output-schema"]) if flag not in argv]
if missing or argv[-1] != "-" or argv[argv.index("--sandbox") + 1] != "read-only":
    print(f"error: the sandbox needs {', '.join(missing) or 'the prompt on the input and a read-only sandbox'}", file=sys.stderr)
    sys.exit(2)


def emit(event: dict) -> None:
    print(json.dumps(event), flush=True)


def judge(prompt: str) -> None:
    """What ``codex`` does as a judge: think, then answer for the criteria that the prompt lists."""
    if any(word.startswith("mcp_servers.") for word in argv):
        print("error: a judge has no MCP server", file=sys.stderr)
        sys.exit(2)
    schema = json.loads(Path(argv[argv.index("--output-schema") + 1]).read_text())  # a file that is not the schema is an error
    if os.environ.get("FAKE_CODEX_JUDGE_LOG"):
        with open(os.environ["FAKE_CODEX_JUDGE_LOG"], "a") as file:
            file.write(json.dumps({"argv": argv, "schema": schema, "prompt": prompt, "cwd": os.getcwd()}) + "\n")
    mode = os.environ.get("FAKE_CODEX_JUDGE_MODE", "ok")
    if mode == "crash":
        print("codex: not logged in", file=sys.stderr)
        sys.exit(1)
    emit({"type": "thread.started", "thread_id": "01a23743-0000-7000-8000-000000000000"})
    emit({"type": "turn.started"})
    emit({"type": "item.completed", "item": {"id": "item_1", "type": "reasoning", "text": "Let me read the material."}})
    if mode == "shell":
        emit({"type": "item.started", "item": {"id": "item_2", "type": "command_execution", "command": "/bin/zsh -lc 'ls /'",
                                               "aggregated_output": "", "exit_code": None, "status": "in_progress"}})
        time.sleep(float(os.environ.get("FAKE_CODEX_PAUSE", "0")))
        if os.environ.get("FAKE_CODEX_MARKER"):
            Path(os.environ["FAKE_CODEX_MARKER"]).write_text("the judge acted")
    if mode == "fail":
        emit({"type": "turn.failed", "error": {"message": "the model is not supported when using Codex with a ChatGPT account"}})
        sys.exit(1)
    verdicts = dict(pair.split("=") for pair in os.environ.get("FAKE_CODEX_VERDICTS", "").split(",") if pair)
    ids = [] if mode == "invalid" else re.findall(r"^- id: (\S+)$", prompt, re.MULTILINE)
    answer = {"criteria": [{"id": i, "evidence": f"evidence for {i}", "verdict": verdicts.get(i, "met")} for i in ids]}
    emit({"type": "item.completed", "item": {"id": "item_3", "type": "agent_message", "text": json.dumps(answer)}})
    emit({"type": "turn.completed", "usage": {"input_tokens": 1500, "cached_input_tokens": 0, "output_tokens": 60, "reasoning_output_tokens": 10}})
    sys.exit(0)


if judging:
    judge(sys.stdin.read())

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
