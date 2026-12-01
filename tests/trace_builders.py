"""Small traces for the tests: frames are written with the real writer, so they are classified and
timed as in life (every frame is 10 ms after the one before it)."""

import itertools
import json
from pathlib import Path

from trace_scenarios import C2S, S2C, Ticks, writer

from mcph.trace import Analysis, Upstream, analyze, read_trace


_numbers = itertools.count()


def c2s(frame: dict, server: str | None = None) -> tuple:
    return C2S, json.dumps(frame), server


def s2c(frame: dict, server: str | None = None) -> tuple:
    return S2C, json.dumps(frame), server


def request(id, method, params=None) -> dict:
    return {"jsonrpc": "2.0", "id": id, "method": method, **({} if params is None else {"params": params})}


def result(id, value) -> dict:
    return {"jsonrpc": "2.0", "id": id, "result": value}


def error(id, code, message) -> dict:
    return {"jsonrpc": "2.0", "id": id, "error": {"code": code, "message": message}}


def tool(name, **fields) -> dict:
    return {"name": name, "inputSchema": {"type": "object"}, **fields}


def call(id, name, arguments=None) -> dict:
    return request(id, "tools/call", {"name": name, **({} if arguments is None else {"arguments": arguments})})


def text(value) -> dict:
    return {"content": [{"type": "text", "text": value}]}


def _open(tmp_path, upstream, upstreams, namespace_tools):
    options: dict = {}
    if upstreams is not None:
        options = {"upstreams": upstreams, "namespace_tools": namespace_tools, "proxy_mode": "reserialized"}
    path = tmp_path / f"trace-{next(_numbers)}.jsonl"  # a trace is never overwritten
    trace = writer(path, Ticks(), upstream=upstream, **options)
    trace.start()
    return path, trace


def write_trace(tmp_path, frames, *, upstream=None, upstreams=None, namespace_tools=None) -> Path:
    """Write ``frames`` (``c2s`` and ``s2c`` tuples) as a whole trace file, and say where it is."""
    path, trace = _open(tmp_path, upstream, upstreams, namespace_tools)
    for direction, frame, server in frames:
        trace.message(direction, frame, server=server)
    trace.end(exit_code=0)
    return path


def events_of(tmp_path, frames, *, upstream=None, upstreams=None, namespace_tools=None, end=True):
    """Write ``frames`` to a trace file and read the events back.

    Without ``end`` the trace is read before it is closed, as after a crash: it has no ``session_end``."""
    path, trace = _open(tmp_path, upstream, upstreams, namespace_tools)
    try:
        for direction, frame, server in frames:
            trace.message(direction, frame, server=server)
        if end:
            trace.end(exit_code=0)
        return read_trace(path)
    finally:
        trace.end()  # closes the file; nothing happens if it was ended


def analysis_of(tmp_path, frames, **options) -> Analysis:
    return analyze(events_of(tmp_path, frames, **options))


def servers_of(*names: str) -> list[Upstream]:
    return [Upstream(transport="stdio", name=name, command=[name]) for name in names]


def gateway(tmp_path, *, announced, listed, calls=(), namespace_tools=True) -> Analysis:
    """A gateway session. ``announced`` maps each server to the tools it has, and says which servers there
    are; ``listed`` are the names in the client's own ``tools/list``; ``calls`` are frames of the client."""
    frames = []
    for number, (name, tools) in enumerate(announced.items(), start=1):
        frames.append(c2s(request(number, "tools/list"), name))
        frames.append(s2c(result(number, {"tools": [tool(t) for t in tools]}), name))
    frames += [c2s(request(1, "tools/list")), s2c(result(1, {"tools": [tool(t) for t in listed]})), *calls]
    return analysis_of(
        tmp_path, frames, upstreams=servers_of(*announced), namespace_tools=namespace_tools
    )


def listing(*tools) -> list[tuple]:
    """The client asks for the tools and is told about them (seq 1 and 2 of a trace)."""
    return [c2s(request(1, "tools/list")), s2c(result(1, {"tools": list(tools)}))]


def answered(id, name, answer=None, arguments=None):
    """The frames of one call of the client and its answer."""
    return [c2s(call(id, name, arguments)), s2c(answer if answer is not None else result(id, text("done")))]
