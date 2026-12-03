"""``preset: claude``: ``claude -p`` in a sandbox, with the server under test and nothing else.

An agent has more attached than the server that is evaluated. ``claude -p`` loads the MCP servers that
are configured for the user (a Jira server, say, with tools that create, edit and delete issues), the
built-in tools (Bash, Edit, Write, WebFetch), skills and plugins, and the user's own settings. An eval
has to run it with the server under test and nothing else, so the command line of the preset says so
(``--restricted --strict-mcp-config --tools ""``, with the tools of that one server allowed), and mcph
does not take it on trust: the first thing ``claude`` writes, with ``--output-format stream-json``, is an
event that lists the MCP servers and the tools it has, and :class:`ClaudeOutput` stops the run at once
if there is any that is not the server under test (or if that event cannot be read).

``--safe-mode`` is not used: it also switches off the server under test.

A **judge** (``mcph.eval.judge_backend``) is run with ``claude -p`` the same way, with no server at all and the one tool
that returns a structured answer (:func:`claude_judge_command`, :class:`ClaudeJudgeOutput`): it reads what the agent and
its tools wrote, which nobody can trust, so it must have nothing to act with.
"""

from __future__ import annotations

import json
from typing import Any

from mcph.eval.agent import AgentStopped, SandboxViolation
from mcph.eval.judge import Judge
from mcph.eval.runner import Runner

JUDGE_TOOL = "StructuredOutput"
"""The one tool that ``claude --json-schema`` gives a judge: it is how the answer comes back."""
JUDGE_MAX_TURNS = 3
"""The turns a judgment may take: the answer comes in the second."""


def claude_command(runner: Runner, model: str | None = None) -> list[str]:
    """The command of ``preset: claude``, with ``{mcp_config}`` and ``{server}`` still in it.

    The prompt is not in it: it goes in on the standard input, where a prompt that starts with a dash
    is not taken for an option. ``model`` is the one a matrix chose; without it the model of the runner.
    """
    command = [
        "claude",
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--restricted",  # no settings of the user, no tools that run code, no WebFetch
        "--strict-mcp-config",  # only the servers of --mcp-config: none of the user's own
        "--mcp-config",
        "{mcp_config}",
        "--tools",
        "",  # no built-in tool at all
        "--allowedTools",
        "mcp__{server}",  # the tools of the server under test may be used, without asking
        "--disable-slash-commands",  # no skills, no commands
        "--permission-prompts",
        "none",  # nobody is there to answer: what would ask is refused
        "--no-session-persistence",
        "--max-turns",
        str(runner.max_turns),
        "--max-budget-usd",
        f"{runner.max_budget_usd:g}",
    ]
    if model := model or runner.model:
        command += ["--model", model]
    return command


def claude_judge_command(judge: Judge, schema: dict[str, Any]) -> list[str]:
    """The command of a judge with ``preset: claude``: the flags of the agent's, with no MCP server at all.

    The prompt goes in on the standard input. ``--json-schema`` makes the answer a structured one, and it is the one
    tool the judge has. ``schema`` is the shape of the answer.
    """
    command = [
        "claude",
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--json-schema",
        json.dumps(schema),
        "--restricted",
        "--strict-mcp-config",  # and no --mcp-config: no server of the user's, and none of ours
        "--tools",
        "",  # no built-in tool at all
        "--disable-slash-commands",
        "--permission-prompts",
        "none",
        "--no-session-persistence",
        "--max-turns",
        str(JUDGE_MAX_TURNS),
        "--max-budget-usd",
        f"{judge.max_budget_usd:g}",
    ]
    if judge.model:
        command += ["--model", judge.model]
    return command


class ClaudeOutput:
    """Reads what ``claude -p --output-format stream-json`` writes: the sandbox, and then the answer."""

    def __init__(self, server: str) -> None:
        self.server = server
        self.init: dict[str, Any] | None = None
        self.result: dict[str, Any] | None = None

    def feed(self, line: bytes) -> None:
        """Take one line of the output. Raises :class:`SandboxViolation` or :class:`AgentStopped`."""
        try:
            event = json.loads(line)
        except ValueError:
            return  # something that is not an event (a warning); the events are what counts
        if not isinstance(event, dict):
            return
        if event.get("type") == "system" and event.get("subtype") == "init":
            self._audit(event)  # every one: a second session would have its own servers
            self.init = self.init or event
        elif event.get("type") == "result":
            self.result = event

    def finish(self, exit_code: int | None, *, killed: bool) -> tuple[str | None, str | None, dict[str, Any]]:
        """``(answer, problem, details)`` once the command has ended.

        ``killed``: mcph stopped the command (a timeout, or it had to stop), so that a missing event
        is no news. Raises :class:`SandboxViolation` when ``claude`` said nothing that can be checked
        yet ended well: it may have run with anything.
        """
        if self.init is None:
            if exit_code == 0 and not killed:
                raise SandboxViolation(
                    "claude finished without saying which MCP servers and tools it had, so the sandbox cannot be "
                    "checked (is this a version of claude that writes a different output?)"
                )
            return None, None, {}
        details = self._details()
        result = self.result
        if result is None:
            return None, None, details
        details.update(
            turns=result.get("num_turns"),
            cost_usd=result.get("total_cost_usd"),
        )
        if result.get("subtype") == "success" and not result.get("is_error"):
            answer = result.get("result")
            return (answer if isinstance(answer, str) else ""), None, details
        subtype = result.get("subtype")
        reason = result.get("terminal_reason") or (subtype if subtype != "success" else None) or "an error"
        return None, f"claude ended without an answer ({reason})", details

    # --- the sandbox ---------------------------------------------------------------------------------

    def _audit(self, init: dict[str, Any]) -> None:
        servers, tools = init.get("mcp_servers"), init.get("tools")
        if not isinstance(servers, list) or not isinstance(tools, list):
            raise SandboxViolation(
                "the first event of claude does not list its MCP servers and tools, so the sandbox cannot "
                "be checked (is this a version of claude that writes a different output?)"
            )
        others = [_describe(entry) for entry in servers if _name(entry) != self.server]
        prefix = f"mcp__{self.server}__"
        strangers = [str(tool) for tool in tools if not str(tool).startswith(prefix)]
        if others or strangers:
            found = []
            if others:
                found.append("MCP servers " + ", ".join(others))
            if strangers:
                shown = ", ".join(strangers[:8]) + (", ..." if len(strangers) > 8 else "")
                found.append(f"{len(strangers)} tools that are not of the server under test ({shown})")
            raise SandboxViolation(
                f"claude has {' and '.join(found)}: a run has to have the server under test, {self.server}, and "
                "nothing else. The run was stopped before the agent did anything."
            )
        mine = [entry for entry in servers if _name(entry) == self.server]
        status = mine[0].get("status") if mine and isinstance(mine[0], dict) else None
        if status != "connected":
            raise AgentStopped(f"claude could not connect to the server under test ({status or 'it is not there'})")

    def _details(self) -> dict[str, Any]:
        init = self.init or {}
        return {
            "agent": "claude",
            "version": init.get("claude_code_version"),
            "model": init.get("model"),
            "mcp_servers": [_name(entry) for entry in init.get("mcp_servers") or []],
            "tools": [str(tool) for tool in init.get("tools") or []],
        }


class ClaudeJudgeOutput(ClaudeOutput):
    """What :class:`ClaudeOutput` is for a judge: it may have the one tool of the structured answer and nothing else, and
    its answer is the structured one."""

    def __init__(self) -> None:
        super().__init__(server="")

    def finish(self, exit_code: int | None, *, killed: bool) -> tuple[str | None, str | None, dict[str, Any]]:
        """``(answer, problem, details)``: the answer is the JSON of the structured output (the text of the result when
        there is none: mcph checks it either way), and the details have ``tokens_out`` and ``cost_usd`` when claude said."""
        answer, problem, details = super().finish(exit_code, killed=killed)
        if self.result is None:
            return answer, problem, details
        usage = self.result.get("usage")
        tokens = usage.get("output_tokens") if isinstance(usage, dict) else None
        if isinstance(tokens, int) and not isinstance(tokens, bool):
            details["tokens_out"] = tokens
        structured = self.result.get("structured_output")
        if problem is None and isinstance(structured, dict):
            answer = json.dumps(structured)
        return answer, problem, details

    def _audit(self, init: dict[str, Any]) -> None:
        servers, tools = init.get("mcp_servers"), init.get("tools")
        if not isinstance(servers, list) or not isinstance(tools, list):
            raise SandboxViolation(
                "the first event of claude does not list its MCP servers and tools, so the sandbox of the judge cannot "
                "be checked (is this a version of claude that writes a different output?)"
            )
        strangers = [str(tool) for tool in tools if tool != JUDGE_TOOL]
        if servers or strangers:
            found = []
            if servers:
                found.append("MCP servers " + ", ".join(_describe(entry) for entry in servers))
            if strangers:
                shown = ", ".join(strangers[:8]) + (", ..." if len(strangers) > 8 else "")
                found.append(f"{len(strangers)} tools ({shown})")
            raise SandboxViolation(
                f"claude, as a judge, has {' and '.join(found)}: a judge reads what the agent and its tools wrote, which "
                f"nobody can trust, so it has to have no tool but {JUDGE_TOOL} and no MCP server. The judgment was stopped "
                "before the judge did anything."
            )


def _name(entry: Any) -> str | None:
    return entry.get("name") if isinstance(entry, dict) and isinstance(entry.get("name"), str) else None


def _describe(entry: Any) -> str:
    name = _name(entry) or str(entry)
    source = entry.get("source") if isinstance(entry, dict) else None
    return f"{name} ({source})" if source else name
