"""Small things that the text about a trace and the text about its checks have in common."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable

from mcph.trace.analysis import Call

CLIP = 100
"""How many characters of an argument or a result fit in a line."""


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def format_ms(value: float) -> str:
    return f"{value:.0f} ms" if value >= 10 else f"{value:.1f} ms"


def format_duration(ms: float) -> str:
    """A time that can be long: milliseconds up to a second, then seconds, then minutes."""
    if ms < 1000:
        return format_ms(ms)
    if ms < 60_000:
        return f"{ms / 1000:.1f} s"
    return f"{int(ms // 60_000)} min {int(ms % 60_000 // 1000)} s"


def format_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KiB"
    return f"{size / (1024 * 1024):.1f} MiB"


def clip(text: str, limit: int) -> str:
    """One line of at most ``limit`` characters: white space is squeezed, a cut is marked with an ellipsis."""
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def call_text(call: Call) -> str:
    """What a call was for, in a line: ``orders.cancel_order {"order_id":1042}``."""
    arguments = json.dumps(call.arguments, ensure_ascii=False, separators=(",", ":"))
    return f"{call.ref} {clip(arguments, CLIP)}"


def call_label(call: Call) -> str:
    """A call in a line, with its place in the trace: ``seq 17  orders.cancel_order {"order_id":1042}``."""
    return f"seq {call.seq}  {call_text(call)}"


def seq_list(seqs: Iterable[int], *, shown: int = 5) -> str:
    """``1, 2, 3``, and ``, ...`` when there are more than ``shown``."""
    seqs = list(seqs)
    return ", ".join(str(seq) for seq in seqs[:shown]) + (", ..." if len(seqs) > shown else "")


def call_outcome(call: Call) -> str:
    """How a call ended, in words: ``ok``, ``tool error``, ``protocol error -32602``, ``unanswered``."""
    if call.outcome == "protocol_error":
        code = call.result.get("code") if isinstance(call.result, dict) else None
        return f"protocol error {code}" if code is not None else "protocol error"
    return {"ok": "ok", "tool_error": "tool error", "unanswered": "unanswered"}[call.outcome]
