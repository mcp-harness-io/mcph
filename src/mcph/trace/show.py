"""A trace in plain words: what ``mcph trace show`` prints."""

from __future__ import annotations

import json
import re
import textwrap
from collections.abc import Iterable

from mcph.trace.analysis import Analysis, Call, ServerFacts

_CLIP = 100
"""How many characters of an argument or a result fit in a line."""

_MAX_PROBLEMS = 15

_OUTCOMES = (
    ("ok", "ok"),
    ("tool_error", "tool error"),
    ("protocol_error", "protocol error"),
    ("unanswered", "unanswered"),
)


def format_analysis(analysis: Analysis, *, path: str | None = None) -> str:
    """The text of ``mcph trace show``: the session, the tools, the calls and what went wrong."""
    title = f"Trace {analysis.session_id}" + (f" ({path})" if path else "")
    lines = [title, *_session_lines(analysis), ""]
    lines += _tool_lines(analysis)
    lines += _request_lines(analysis)
    lines += ["", *_call_lines(analysis), "", *_problem_lines(analysis)]
    return "\n".join(lines)


# --- the session ----------------------------------------------------------------------------------------


def _session_lines(analysis: Analysis) -> list[str]:
    count = _plural(analysis.messages, "message")
    if analysis.complete:
        state = f"complete: {count} in {_ms(analysis.duration_ms)}"
    else:
        state = f"cut short, there is no session_end: {count} in {_ms(analysis.duration_ms)} so far"
    if analysis.exit_code is not None:
        state += f", exit code of the server {analysis.exit_code}"
    lines = [f"  recorded by mcph {analysis.mcph_version} ({analysis.proxy_mode}); {state}"]

    if analysis.gateway:
        lines.append(f"  gateway of {_plural(len(analysis.servers), 'server')}{_naming(analysis.namespace_tools)}")
        width = max((len(server.name or "") for server in analysis.servers), default=0)
        lines += [f"    {(server.name or ''):<{width}}  {_server(server)}" for server in analysis.servers]
    else:
        lines += [f"  server: {server.name + '  ' if server.name else ''}{_server(server)}" for server in analysis.servers]

    peers = ", ".join(str(peer) for peer in analysis.clients)
    if peers or analysis.protocol_version:
        label = "clients" if len(analysis.clients) > 1 else "client"
        speaks = f"MCP {analysis.protocol_version}" if analysis.protocol_version else ""
        lines.append(f"  {label}: {', '.join(part for part in (peers, speaks) if part)}")

    if analysis.gateway:
        lines.append("  messages: " + ", ".join(_conversations(analysis)))
    return lines


def _naming(namespace_tools: bool | None) -> str:
    if namespace_tools is None:
        return ""
    return ", tool names prefixed with the server" if namespace_tools else ", tool names as the servers have them"


def _server(server: ServerFacts) -> str:
    """How a server was reached, and what it called itself: ``uv run python orders.py (stdio, calls itself orders 1.0)``."""
    upstream = server.upstream
    where = _clip(" ".join(upstream.command) if upstream.command else (upstream.url or ""), 80)
    details = ", ".join(
        [upstream.transport, *([f"calls itself {server.announced}"] if server.announced else [])]
    )
    return f"{where} ({details})" if where else details


def _conversations(analysis: Analysis) -> list[str]:
    parts = [f"{analysis.frames.get(None, 0)} between the client and the gateway"]
    parts += [f"{analysis.frames.get(server.name, 0)} with {server.name}" for server in analysis.servers]
    return parts


# --- tools and requests -----------------------------------------------------------------------------------


def _tool_lines(analysis: Analysis) -> list[str]:
    if not analysis.tools:
        return ["Tools offered to the client: none"]
    names = ", ".join(tool.name for tool in analysis.tools)
    heading = f"Tools offered to the client ({len(analysis.tools)}): "
    return textwrap.wrap(heading + names, width=100, subsequent_indent="  ", break_long_words=False)


def _request_lines(analysis: Analysis) -> list[str]:
    lines = []
    if analysis.client_requests:
        lines.append("Requests of the client: " + _tally(analysis.client_requests))
    if analysis.server_requests:
        lines.append("Requests of the servers to the client: " + _tally(analysis.server_requests))
    return lines


def _tally(counts: dict[str, int]) -> str:
    return ", ".join(f"{method} {count}" for method, count in counts.items())


# --- the calls ---------------------------------------------------------------------------------------------


def _call_lines(analysis: Analysis) -> list[str]:
    if not analysis.calls:
        return ["Tool calls: none"]
    tally = [
        f"{sum(1 for call in analysis.calls if call.outcome == outcome)} {label}"
        for outcome, label in _OUTCOMES
        if any(call.outcome == outcome for call in analysis.calls)
    ]
    lines = [f"Tool calls ({len(analysis.calls)}: {', '.join(tally)}):"]
    for call in analysis.calls:
        lines += _call(call, listed=bool(analysis.tools))
    return lines


def _call(call: Call, *, listed: bool) -> list[str]:
    arguments = json.dumps(call.arguments, ensure_ascii=False, separators=(",", ":"))
    alias = f"  (called as {call.name})" if call.name != call.tool else ""
    first = f"  seq {call.seq}  {call.ref} {_clip(arguments, _CLIP)}{alias}"

    parts = [_outcome(call)]
    if call.latency_ms is not None:
        parts.append(_ms(call.latency_ms))
    if call.response_bytes is not None:
        parts.append(_size(call.response_bytes))
    second = ", ".join(parts)
    if call.text:
        second += f": {_clip(call.text, _CLIP)}"
    indent = " " * (len(f"  seq {call.seq}") + 2)
    lines = [first, indent + second]
    if listed and call.definition is None:
        lines.append(indent + "(the client had not been offered this tool)")
    return lines


def _outcome(call: Call) -> str:
    if call.outcome == "protocol_error":
        code = call.result.get("code") if isinstance(call.result, dict) else None
        return f"protocol error {code}" if code is not None else "protocol error"
    return dict(_OUTCOMES)[call.outcome]


# --- what went wrong ----------------------------------------------------------------------------------------


def _problem_lines(analysis: Analysis) -> list[str]:
    problems = list(_problems(analysis))
    if not problems:
        return ["Problems: none"]
    shown = problems[:_MAX_PROBLEMS]
    lines = ["Problems:", *(f"  - {problem}" for problem in shown)]
    if len(problems) > len(shown):
        lines.append(f"  - and {len(problems) - len(shown)} more")
    return lines


def _problems(analysis: Analysis) -> Iterable[str]:
    for reply in analysis.errors:
        where = f" ({reply.server})" if reply.server else ""
        detail = " ".join(str(part) for part in (reply.code, reply.message) if part not in (None, ""))
        yield f"{reply.method}{where} was answered with an error (seq {reply.seq})" + (f": {detail}" if detail else "")
    for waiting in analysis.unanswered:
        where = f" ({waiting.server})" if waiting.server else ""
        yield f"{waiting.method}{where} was never answered (seq {waiting.seq})"
    if analysis.invalid:
        yield f"{_plural(len(analysis.invalid), 'frame')} not JSON-RPC (seq {_seqs(analysis.invalid)})"
    if analysis.batches:
        yield (
            f"{_plural(len(analysis.batches), 'batch frame')} not analysed (seq {_seqs(analysis.batches)}): "
            "batching is not part of the current MCP specification"
        )
    for problem in analysis.structure:
        yield f"structure of the trace: {problem}"


def _seqs(seqs: Iterable[int]) -> str:
    seqs = list(seqs)
    shown = ", ".join(str(seq) for seq in seqs[:5])
    return shown + (", ..." if len(seqs) > 5 else "")


# --- small things ----------------------------------------------------------------------------------------------


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _ms(value: float) -> str:
    return f"{value:.0f} ms" if value >= 10 else f"{value:.1f} ms"


def _size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KiB"
    return f"{size / (1024 * 1024):.1f} MiB"


def _clip(text: str, limit: int) -> str:
    """One line of at most ``limit`` characters: white space is squeezed, a cut is marked with an ellipsis."""
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"
