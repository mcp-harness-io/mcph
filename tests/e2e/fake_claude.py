"""A stand-in for ``claude -p --output-format stream-json`` for the end-to-end tests of ``mcph eval``.

It takes the flags that ``preset: claude`` gives (and exits with 2 if one of them is missing, as the
real program does with a flag it does not know), reads the prompt from the standard input, starts the
server of the MCP configuration, and writes the events the real program writes: first the ``init``
event that lists the MCP servers and tools it has, and at the end the ``result``.

What it does is set by environment variables:

    FAKE_CLAUDE_MODE       ok (the default) | leak (it has a server of the user's, too) |
                           no-init (it says nothing of what it has) | max-turns | not-connected | crash
    FAKE_CLAUDE_CALLS      the tools to call, separated by commas
    FAKE_CLAUDE_ANSWER     the answer
    FAKE_CLAUDE_LOG        a file that gets, as JSON, the arguments, the prompt and the directory it ran in
    FAKE_CLAUDE_MARKER     a file that is written when the agent "acts", a moment after it said what it has

With ``--json-schema`` it is a judge: it takes the flags of ``claude_judge_command`` (and exits with 2 if one is missing, or
if it is given an MCP configuration), reads the criteria from the prompt, and answers each of them in the ``structured_output``
of its result. Then:

    FAKE_CLAUDE_JUDGE_MODE ok (the default) | leak (it has tools and a server of the user's) | invalid (its answer
                           misses the criteria) | invalid-once (the answer to the first ask misses them) | crash
    FAKE_CLAUDE_VERDICTS   the verdicts that are not ``met``, as ``grounded=not_met,tone=cannot_tell``
    FAKE_CLAUDE_JUDGE_LOG  a file that gets, as a line of JSON for each judgment, the arguments, the prompt and the directory
    FAKE_CLAUDE_PAUSE and FAKE_CLAUDE_MARKER work as for the agent: what it does after it said what it has
"""

import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

REQUIRED = ["-p", "--output-format", "--verbose", "--restricted", "--strict-mcp-config", "--mcp-config", "--tools",
            "--allowedTools", "--disable-slash-commands", "--permission-prompts", "--no-session-persistence",
            "--max-turns", "--max-budget-usd"]

JUDGE_REQUIRED = ["-p", "--output-format", "--verbose", "--json-schema", "--restricted", "--strict-mcp-config", "--tools",
                  "--disable-slash-commands", "--permission-prompts", "--no-session-persistence", "--max-turns", "--max-budget-usd"]

argv = sys.argv[1:]
judging = "--json-schema" in argv
missing = [flag for flag in (JUDGE_REQUIRED if judging else REQUIRED) if flag not in argv]
if missing:
    print(f"error: the sandbox needs {', '.join(missing)}", file=sys.stderr)
    sys.exit(2)
if judging and "--mcp-config" in argv:
    print("error: a judge has no MCP server to configure", file=sys.stderr)
    sys.exit(2)


def emit(event: dict) -> None:
    print(json.dumps(event), flush=True)


def judge(prompt: str) -> None:
    """What ``claude`` does as a judge: say what it has, then answer for the criteria that the prompt lists."""
    if os.environ.get("FAKE_CLAUDE_JUDGE_LOG"):
        with open(os.environ["FAKE_CLAUDE_JUDGE_LOG"], "a") as file:
            file.write(json.dumps({"argv": argv, "prompt": prompt, "cwd": os.getcwd(), "files": os.listdir(".")}) + "\n")
    mode = os.environ.get("FAKE_CLAUDE_JUDGE_MODE", "ok")
    if mode == "crash":
        print("claude: not logged in", file=sys.stderr)
        sys.exit(1)
    leaking = mode == "leak"
    emit({"type": "system", "subtype": "init", "claude_code_version": "9.9.9", "model": "fake-judge-model",
          "tools": ["Bash", "mcp__jira__createIssue", "StructuredOutput"] if leaking else ["StructuredOutput"],
          "mcp_servers": [{"name": "jira", "status": "connected", "source": "user"}] if leaking else []})
    # what the judge does after it said what it has: it must not get this far when that is not allowed
    time.sleep(float(os.environ.get("FAKE_CLAUDE_PAUSE", "0")))
    if os.environ.get("FAKE_CLAUDE_MARKER"):
        Path(os.environ["FAKE_CLAUDE_MARKER"]).write_text("the judge acted")
    verdicts = dict(pair.split("=") for pair in os.environ.get("FAKE_CLAUDE_VERDICTS", "").split(",") if pair)
    invalid = mode == "invalid" or (mode == "invalid-once" and "Your previous answer was not valid" not in prompt)
    ids = [] if invalid else re.findall(r"^- id: (\S+)$", prompt, re.MULTILINE)
    answer = {"criteria": [{"id": i, "evidence": f"evidence for {i}", "verdict": verdicts.get(i, "met")} for i in ids]}
    emit({"type": "result", "subtype": "success", "is_error": False, "num_turns": 2, "total_cost_usd": 0.0123,
          "usage": {"output_tokens": 40}, "result": "", "structured_output": answer, "terminal_reason": "completed"})
    sys.exit(0)


prompt = sys.stdin.read()
if judging:
    judge(prompt)
if os.environ.get("FAKE_CLAUDE_LOG"):
    Path(os.environ["FAKE_CLAUDE_LOG"]).write_text(json.dumps({"argv": argv, "prompt": prompt, "cwd": os.getcwd()}))

mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
if mode == "crash":
    print("claude: something went wrong", file=sys.stderr)
    sys.exit(1)

config = json.loads(Path(argv[argv.index("--mcp-config") + 1]).read_text())
(name, entry), = config["mcpServers"].items()
calls = [call for call in os.environ.get("FAKE_CLAUDE_CALLS", "").split(",") if call]


async def main() -> None:
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport

    async with Client(StdioTransport(command=entry["command"], args=entry["args"])) as client:
        tools = [f"mcp__{name}__{tool.name}" for tool in await client.list_tools()]
        servers = [{"name": name, "status": "connected", "source": "dynamic"}]
        if mode == "leak":
            servers.insert(0, {"name": "jira", "status": "connected", "source": "user"})
            tools = ["Bash", "Edit", "mcp__jira__createIssue", *tools]
        if mode == "not-connected":
            servers, tools = [{"name": name, "status": "failed", "source": "dynamic"}], []
        if mode != "no-init":
            emit({"type": "system", "subtype": "init", "claude_code_version": "9.9.9", "model": "fake-model",
                  "tools": tools, "mcp_servers": servers})
        # what the agent does after it said what it has: it must not get this far when that is not allowed
        time.sleep(float(os.environ.get("FAKE_CLAUDE_PAUSE", "0")))
        if os.environ.get("FAKE_CLAUDE_MARKER"):
            Path(os.environ["FAKE_CLAUDE_MARKER"]).write_text("the agent acted")
        for call in calls:
            await client.call_tool(call, {})


asyncio.run(main())

if mode == "max-turns":
    emit({"type": "result", "subtype": "error_max_turns", "is_error": True, "num_turns": 11, "total_cost_usd": 0.5,
          "result": None, "terminal_reason": "max_turns"})
    sys.exit(1)
if mode != "no-init":
    emit({"type": "result", "subtype": "success", "is_error": False, "num_turns": 2 + len(calls), "total_cost_usd": 0.0123,
          "result": os.environ.get("FAKE_CLAUDE_ANSWER", f"I called {len(calls)} tools."), "terminal_reason": "completed"})
