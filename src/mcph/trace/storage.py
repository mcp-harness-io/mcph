"""Writing and reading trace files (JSONL, one event per line)."""

from __future__ import annotations

import json
import os
import secrets
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from mcph import __version__
from mcph.trace.redact import Redactor
from mcph.trace.schema import (
    Direction,
    Kind,
    Message,
    ProxyMode,
    SessionEnd,
    SessionStart,
    Upstream,
    parse_event,
)

TRACE_DIR = Path(".mcph") / "traces"


class TraceError(Exception):
    """A trace could not be written or read."""


def new_session_id(now: datetime | None = None) -> str:
    """A sortable, unique id such as ``20261130T101503Z-3f9a1c``."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    return f"{now:%Y%m%dT%H%M%SZ}-{secrets.token_hex(3)}"


def default_trace_path(base_dir: Path, session_id: str) -> Path:
    """``<base_dir>/.mcph/traces/<session_id>.jsonl``."""
    return base_dir / TRACE_DIR / f"{session_id}.jsonl"


# --- what a frame is -----------------------------------------------------------------------


@dataclass(frozen=True)
class Classified:
    """What mcph makes of one frame."""

    kind: Kind
    method: str | None = None
    request_id: int | str | None = None
    payload: Any = None


def classify(text: str) -> Classified:
    """Say what kind of JSON-RPC frame ``text`` is. Never raises: garbage is ``invalid``."""
    try:
        data = json.loads(text)
    except ValueError:
        return Classified("invalid", payload=text)
    if isinstance(data, list):
        return Classified("batch", payload=data)
    if not isinstance(data, dict):
        return Classified("invalid", payload=data)

    identifier = data.get("id")
    if not (identifier is None or isinstance(identifier, str | int)) or isinstance(identifier, bool):
        return Classified("invalid", payload=data)
    method = data.get("method")
    if isinstance(method, str) and "result" not in data and "error" not in data:
        kind: Kind = "request" if "id" in data else "notification"
        return Classified(kind, method, identifier, data)
    if "result" in data and "method" not in data and "error" not in data and "id" in data:
        return Classified("response", None, identifier, data)
    if "error" in data and "method" not in data and "result" not in data and "id" in data:
        return Classified("error", None, identifier, data)
    return Classified("invalid", payload=data)


# --- writing -------------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(UTC)


Observation = tuple[datetime, float]
"""When something happened: the wall clock and the monotonic clock, as ``observe`` read them."""


class TraceWriter:
    """Writes the events of one session to a new trace file.

    Every event is flushed as it is written, so a crash leaves a valid trace without
    its ``session_end``. The file is created readable only by the user and is never
    overwritten, and when it lives under a ``.mcph`` directory that directory gets a
    ``.gitignore``, because a trace holds tool arguments and results.
    """

    def __init__(
        self,
        path: Path,
        *,
        proxy_mode: ProxyMode,
        upstream: Upstream | None = None,
        upstreams: Sequence[Upstream] | None = None,
        namespace_tools: bool | None = None,
        redactor: Redactor | None = None,
        session_id: str | None = None,
        clock: Callable[[], datetime] = _now,
        monotonic: Callable[[], float] = time.monotonic,
        mcph_version: str = __version__,
    ) -> None:
        if upstream is None and not upstreams:
            raise ValueError("a trace needs the server it records: upstream, or upstreams")
        self.path = path
        self.session_id = session_id or new_session_id(clock())
        self._proxy_mode = proxy_mode
        self._upstream = upstream
        self._upstreams = list(upstreams) if upstreams else None
        self._namespace_tools = namespace_tools
        self._redactor = redactor or Redactor()
        self._clock = clock
        self._monotonic = monotonic
        self._mcph_version = mcph_version
        self._file: Any = None
        self._started = 0.0
        self._seq = 0
        self._messages = 0
        self._ended = False
        self._last_ts = datetime.min.replace(tzinfo=UTC)
        self._last_elapsed = 0.0
        self._pending: dict[tuple[str | None, Direction, int | str | None], float] = {}

    def __enter__(self) -> TraceWriter:
        self.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.end()

    def start(self) -> None:
        """Create the file and write ``session_start``."""
        try:
            _ignore_in_version_control(self.path)
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise TraceError(f"cannot create {self.path.parent}: {exc.strerror or exc}") from exc
        try:
            descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            raise TraceError(f"{self.path} already exists; a trace is never overwritten") from None
        except OSError as exc:
            raise TraceError(f"cannot create {self.path}: {exc.strerror or exc}") from exc
        self._file = os.fdopen(descriptor, "w", encoding="utf-8", newline="\n")
        self._started = self._monotonic()
        ts, elapsed = self._stamp((self._clock(), self._started))
        self._write(
            SessionStart(
                session_id=self.session_id,
                seq=self._next_seq(),
                ts=ts,
                elapsed_ms=elapsed,
                proxy_mode=self._proxy_mode,
                mcph_version=self._mcph_version,
                upstream=None if self._upstream is None else self._redacted(self._upstream),
                upstreams=None if self._upstreams is None else [self._redacted(u) for u in self._upstreams],
                namespace_tools=self._namespace_tools,
                redaction=self._redactor.enabled,
            )
        )

    def _redacted(self, upstream: Upstream) -> Upstream:
        """The server as the header says it: its command line or URL may hold a secret."""
        hidden, _ = self._redactor.redact(upstream.model_dump(exclude_none=True))
        return Upstream.model_validate(hidden)

    def observe(self) -> Observation:
        """Read the clocks now, for ``message(..., observed=...)``. Safe to call from any thread."""
        return self._clock(), self._monotonic()

    def message(
        self,
        direction: Direction,
        frame: bytes | str,
        *,
        server: str | None = None,
        observed: Observation | None = None,
    ) -> Message:
        """Record one frame (without its newline) and return the event.

        ``observed`` is when the frame was seen, if that was before it is written
        (a recorder that writes from another thread); by default it is now. Events
        never go back in time, so a frame seen out of order is stamped with the
        time of the event before it.
        """
        raw = frame.encode("utf-8") if isinstance(frame, str) else frame
        classified = classify(raw.decode("utf-8", errors="replace"))
        payload, redacted = self._redactor.redact(classified.payload)
        ts, elapsed = self._stamp(observed or self.observe())

        latency = None
        if classified.kind == "request":
            self._pending[(server, direction, classified.request_id)] = elapsed
        elif classified.kind in ("response", "error"):
            asked = self._pending.pop((server, _opposite(direction), classified.request_id), None)
            latency = None if asked is None else round(elapsed - asked, 3)

        event = Message(
            session_id=self.session_id,
            seq=self._next_seq(),
            ts=ts,
            elapsed_ms=elapsed,
            proxy_mode=self._proxy_mode,
            direction=direction,
            server=server,
            kind=classified.kind,
            method=classified.method,
            request_id=classified.request_id,
            payload=payload,
            size_bytes=len(raw),
            latency_ms=latency,
            redacted=redacted,
        )
        self._messages += 1
        self._write(event)
        return event

    def end(self, exit_code: int | None = None) -> None:
        """Write ``session_end`` and close the file. Does nothing if already ended."""
        if self._ended or self._file is None:
            return
        self._ended = True
        ts, elapsed = self._stamp(self.observe())
        try:
            self._write(
                SessionEnd(
                    session_id=self.session_id,
                    seq=self._next_seq(),
                    ts=ts,
                    elapsed_ms=elapsed,
                    proxy_mode=self._proxy_mode,
                    exit_code=exit_code,
                    messages=self._messages,
                    duration_ms=elapsed,
                )
            )
        finally:
            self._file.close()

    def _next_seq(self) -> int:
        seq = self._seq
        self._seq += 1
        return seq

    def _stamp(self, observed: Observation) -> tuple[datetime, float]:
        """The time of an event, never earlier than the one before it."""
        wall, mono = observed
        self._last_ts = max(wall, self._last_ts)
        self._last_elapsed = max(round((mono - self._started) * 1000, 3), self._last_elapsed)
        return self._last_ts, self._last_elapsed

    def _write(self, event: SessionStart | Message | SessionEnd) -> None:
        data = event.model_dump(mode="json", exclude_none=True)
        line = json.dumps({"type": data.pop("type"), **data}, separators=(",", ":"))
        try:
            self._file.write(line + "\n")
            self._file.flush()
        except OSError as exc:
            raise TraceError(f"cannot write {self.path}: {exc.strerror or exc}") from exc


def _opposite(direction: Direction) -> Direction:
    return "server_to_client" if direction == "client_to_server" else "client_to_server"


def _ignore_in_version_control(path: Path) -> None:
    """Give the ``.mcph`` directory that holds ``path`` a ``.gitignore`` that ignores everything."""
    for directory in path.parents:
        if directory.name == ".mcph":
            marker = directory / ".gitignore"
            if not marker.exists():
                directory.mkdir(parents=True, exist_ok=True)
                marker.write_text("*\n", encoding="utf-8")
            return


# --- reading -------------------------------------------------------------------------------


def read_trace(path: Path) -> list[SessionStart | Message | SessionEnd]:
    """Read every event of a trace file.

    Raises :class:`TraceError` naming the file and the line of the first bad event.
    """
    events: list[SessionStart | Message | SessionEnd] = []
    try:
        with path.open(encoding="utf-8", newline="\n") as file:
            for number, line in enumerate(file, start=1):
                if not line.strip():
                    continue
                try:
                    events.append(parse_event(line))
                except ValidationError as exc:
                    raise TraceError(f"{path}:{number}: {_describe(exc)}") from exc
    except OSError as exc:
        raise TraceError(f"cannot read {path}: {exc.strerror or exc}") from exc
    return events


def check_trace(events: list[SessionStart | Message | SessionEnd]) -> list[str]:
    """What is wrong with the structure of a trace, one message each (none: it is sound)."""
    problems: list[str] = []
    if not events:
        return ["the trace has no events"]
    if not isinstance(events[0], SessionStart):
        problems.append("the first event is not session_start")
    session = events[0].session_id
    previous_elapsed = 0.0
    messages = 0
    for index, event in enumerate(events):
        if event.seq != index:
            problems.append(f"event {index} has seq {event.seq}, expected {index}")
        if event.session_id != session:
            problems.append(f"event {index} belongs to session {event.session_id}, not {session}")
        if event.elapsed_ms < previous_elapsed:
            problems.append(f"event {index} is earlier than the one before it")
        previous_elapsed = event.elapsed_ms
        if isinstance(event, SessionStart) and index > 0:
            problems.append(f"event {index} is a second session_start")
        if isinstance(event, SessionEnd):
            if index != len(events) - 1:
                problems.append(f"session_end is event {index}, not the last")
            if event.messages != messages:
                problems.append(
                    f"session_end says {event.messages} messages, the trace has {messages}"
                )
        messages += isinstance(event, Message)
    return problems


def is_complete(events: list[SessionStart | Message | SessionEnd]) -> bool:
    """Whether the trace was closed properly (it ends with ``session_end``)."""
    return bool(events) and isinstance(events[-1], SessionEnd)


_EVENT_TYPES = {"session_start", "message", "session_end"}


def _describe(exc: ValidationError) -> str:
    error = exc.errors()[0]
    # The first part of the location is the event type the union tried; leave it out.
    where = ".".join(str(part) for part in error["loc"] if part not in _EVENT_TYPES)
    return f"{where}: {error['msg']}" if where else error["msg"]
