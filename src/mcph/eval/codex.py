"""``preset: codex``: ``codex exec`` in a sandbox, as far as codex lets mcph make one.

An agent has more attached than the server that is evaluated. ``codex exec`` loads the MCP servers, plugins
and hooks of the user's ``config.toml``, a shell, the web search, the connectors that come with a ChatGPT
login (an MCP server of its own, ``codex_apps``), and can start other agents. An eval has to run it with
the server under test and nothing else, so the command line of the preset says so
(``--ignore-user-config``, the features that give tools switched off, a read-only sandbox, and the server
under test given with ``-c`` overrides: ``codex mcp add`` would write to the user's own configuration).

What the preset cannot do is what the ``claude`` preset does: ask the agent what it has. ``codex exec --json``
writes no event that lists its MCP servers and tools, so mcph checks what the agent **does**.
:class:`CodexOutput` reads every item that ``codex`` writes and stops the run at once if the agent ran a
shell command, changed a file, searched the web, started another agent, called a tool of any other MCP
server (the three tools that ``codex`` has to list and read the resources of its servers are its own, and allowed),
or wrote an item that mcph does not know (a newer ``codex`` may have a tool that this one has never
seen). The tool is reported when it starts, so it may already have run: the command line is what keeps it
from doing harm (nothing can be written, and a shell has no network), and the check is what tells you it
happened. JavaScript that the model runs in the code mode of ``codex`` leaves no item, so it cannot be seen (the tools
it calls do show up as items).

A **judge** (``mcph.eval.judge_backend``) is run the same way with no server at all and an output schema
(:func:`codex_judge_command`, :class:`CodexJudgeOutput`): it reads what the agent and its tools wrote, which nobody can
trust, so any item that is not the model talking stops it.
"""

from __future__ import annotations

import json
from typing import Any

from mcph.eval.agent import SandboxViolation
from mcph.eval.judge import Judge
from mcph.eval.runner import Runner
from mcph.trace.text import clip

FEATURES_OFF = (
    "shell_tool",  # the shell, ...
    "unified_exec",  # ... in both of its forms
    "apps",  # the connectors of the ChatGPT login: the MCP server ``codex_apps``
    "plugins",
    "hooks",
    "multi_agent",  # no other agents to start
    "view_image",
    "image_generation",
    "computer_use",
    "browser_use",
)
"""What ``--disable`` switches off. ``codex`` refuses a name that it does not know, so a version that
dropped one of them makes the run fail, and does not run without it."""

_HARMLESS = {"agent_message", "reasoning", "todo_list", "error"}
"""The items that are the model thinking, talking, or keeping a list: nothing the server under test is without."""

BUILT_IN_SERVER = "codex"
"""What ``codex`` calls itself in the ``server`` of a call of one of its own tools."""

RESOURCE_TOOLS = ("list_mcp_resources", "list_mcp_resource_templates", "read_mcp_resource")
"""The tools that ``codex`` has of its own, to see what the MCP servers it was given offer. It reports them
as calls of a server named ``codex``; they reach the servers of the configuration, so here the server under test."""

_DONE = {
    "command_execution": "ran a shell command",
    "file_change": "changed files",
    "web_search": "searched the web",
    "collab_tool_call": "started another agent",
}
"""What the agent did, as the message of a run that is stopped says it."""

FAILURE_LIMIT = 300
"""How much of the message of a failed turn is kept in the sentence about it."""


def toml_value(value: str | list[str]) -> str:
    """``value`` as a TOML string, or an array of them: what a ``-c`` option takes after the ``=``.

    A JSON string is a TOML basic string (the escapes are the same), and nothing is turned into the
    surrogate pairs that TOML does not have.
    """
    return json.dumps(value, ensure_ascii=False)


def _sandboxed() -> list[str]:
    """``codex exec`` with the sandbox of a run: none of the user's configuration, no tool that does anything, read-only."""
    command = [
        "codex",
        "exec",
        "--json",
        "--strict-config",  # an option or a key that this codex does not know is an error, not a no-op
        "--ignore-user-config",  # none of the user's MCP servers, plugins or hooks (the login stays)
        "--ignore-rules",  # none of the user's execution policy rules
        "--ephemeral",  # no session files
        "--skip-git-repo-check",  # the directory of a run is an empty one
        "--sandbox",
        "read-only",  # nothing can be written, and no shell command reaches the network
    ]
    for feature in FEATURES_OFF:
        command += ["--disable", feature]
    return [*command, "-c", 'web_search="disabled"']


def codex_command(runner: Runner, model: str | None = None) -> list[str]:
    """The command of ``preset: codex``, with ``{server}``, ``{mcp_command}`` and ``{mcp_args}`` still in it.

    The prompt is not in it: ``-`` makes codex read it from the standard input, where a prompt that
    starts with a dash is not taken for an option. ``model`` is the one a matrix chose; without it the model
    of the runner, and without that the default of ``codex``.
    """
    command = [
        *_sandboxed(),
        "-c",
        "mcp_servers.{server}.command={mcp_command}",  # the server under test: the proxy that records the session
        "-c",
        "mcp_servers.{server}.args={mcp_args}",
        "-c",
        'mcp_servers.{server}.default_tools_approval_mode="approve"',  # nobody is there to approve: it would be refused
    ]
    if model := model or runner.model:
        command += ["--model", model]
    return [*command, "-"]


def codex_judge_command(judge: Judge) -> list[str]:
    """The command of a judge with ``preset: codex``: the sandbox of a run, no MCP server at all, and ``{schema}`` (a file
    with the JSON Schema of the answer) as the shape of its last message. The prompt goes in on the standard input."""
    command = [*_sandboxed(), "--output-schema", "{schema}"]
    if judge.model:
        command += ["--model", judge.model]
    return [*command, "-"]


class CodexOutput:
    """Reads what ``codex exec --json`` writes: what the agent does, and then its answer."""

    def __init__(self, server: str) -> None:
        self.server = server
        self.started = False
        self.message: str | None = None
        """The text of the last message of the agent: its answer, when the turn completes."""
        self.completed = False
        self.failure: str | None = None
        self.tokens: dict[str, int] = {}

    def feed(self, line: bytes) -> None:
        """Take one line of the output. Raises :class:`SandboxViolation`."""
        try:
            event = json.loads(line)
        except ValueError:
            return  # something that is not an event (a warning); the events are what counts
        if not isinstance(event, dict):
            return
        kind = event.get("type")
        if kind == "thread.started":
            self.started = True
        elif kind in ("item.started", "item.updated", "item.completed"):
            item = event.get("item")
            self._audit(item)
            if kind == "item.completed" and isinstance(item, dict) and item.get("type") == "agent_message":
                text = item.get("text")
                self.message = text if isinstance(text, str) else ""
        elif kind == "turn.completed":
            self.completed = True
            self._count(event.get("usage"))
        elif kind == "turn.failed":
            error = event.get("error")
            message = error.get("message") if isinstance(error, dict) else None
            self.failure = clip(message, FAILURE_LIMIT) if isinstance(message, str) and message.strip() else "an error"

    def finish(self, exit_code: int | None, *, killed: bool) -> tuple[str | None, str | None, dict[str, Any]]:
        """``(answer, problem, details)`` once the command has ended.

        ``killed``: mcph stopped the command (a timeout, or it had to stop), so that a missing event
        is no news. Raises :class:`SandboxViolation` when ``codex`` wrote nothing that can be read
        yet ended well: it may have done anything.
        """
        if not self.started:
            if exit_code == 0 and not killed:
                raise SandboxViolation(
                    "codex finished without writing the events that say what it did, so the run cannot be checked "
                    "(is this a version of codex that writes a different output?)"
                )
            return None, None, {}
        details: dict[str, Any] = {"agent": "codex"}
        if self.tokens:
            details["tokens"] = self.tokens
        if self.failure is not None:
            return None, f"codex ended without an answer ({self.failure})", details
        if not self.completed:
            return None, None, details
        return self.message or "", None, details

    # --- the sandbox ---------------------------------------------------------------------------------

    def _audit(self, item: Any) -> None:
        kind = item.get("type") if isinstance(item, dict) else None
        kind = kind if isinstance(kind, str) else None
        if kind == "mcp_tool_call":
            server = item.get("server")
            if server == self.server or (server == BUILT_IN_SERVER and item.get("tool") in RESOURCE_TOOLS):
                return
            tool = item.get("tool")
            of = f"the MCP server {server}" if isinstance(server, str) else "an MCP server that has no name"
            what = f"called {tool if isinstance(tool, str) else 'a tool'} of {of}"
        elif kind in _HARMLESS:
            return
        elif kind in _DONE:
            what = _DONE[kind]
            if kind == "command_execution" and isinstance(item.get("command"), str):
                what += f" ({clip(item['command'], 80)})"
        else:
            what = f"wrote an item that mcph does not know ({kind or 'it has no type'})"
        raise SandboxViolation(
            f"codex {what}: a run has to have the server under test, {self.server}, and nothing else, and codex does "
            "not say what it has, so mcph stops a run in which it does anything else. The run was stopped."
        )

    def _count(self, usage: Any) -> None:
        if not isinstance(usage, dict):
            return
        for key in ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens"):
            value = usage.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                self.tokens[key] = self.tokens.get(key, 0) + value


class CodexJudgeOutput(CodexOutput):
    """What :class:`CodexOutput` is for a judge: it has no tool, so any item that is not the model talking, thinking or keeping
    a list stops it (a call of any MCP server included)."""

    def __init__(self) -> None:
        super().__init__(server="")

    def _audit(self, item: Any) -> None:
        kind = item.get("type") if isinstance(item, dict) else None
        if kind in _HARMLESS:
            return
        if kind == "mcp_tool_call":
            what = "called a tool of an MCP server"
        elif kind in _DONE:
            what = _DONE[kind]
        else:
            what = f"wrote an item that mcph does not know ({kind if isinstance(kind, str) else 'it has no type'})"
        raise SandboxViolation(
            f"codex, as a judge, {what}: a judge reads what the agent and its tools wrote, which nobody can trust, so it has "
            "to have no tool at all, and codex does not say what it has, so mcph stops a judgment in which it does anything but "
            "answer. The judgment was stopped."
        )
