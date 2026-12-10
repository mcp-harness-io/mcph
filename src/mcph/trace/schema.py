"""The events of a trace: what ``mcph proxy`` writes and what ``replay`` and ``eval`` read.

The format is described on the Trace Format page of the documentation; these models are its source of
truth, and ``schemas/trace-event.schema.json`` is generated from them.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, Any, Literal

if TYPE_CHECKING:
    from mcph.trace.analysis import Analysis

    SessionTrace = Analysis


from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_serializer, model_validator

SCHEMA_VERSION = 1

ProxyMode = Literal["passthrough", "reserialized"]
"""``passthrough``: bytes forwarded untouched. ``reserialized``: the proxy re-serves the protocol."""

Direction = Literal["client_to_server", "server_to_client"]

Kind = Literal["request", "response", "error", "notification", "batch", "invalid"]


class _Model(BaseModel):
    # Fields a reader does not know are ignored, so a later version that only adds
    # optional fields (not a breaking change) can still be read.
    model_config = ConfigDict(extra="ignore")


class Upstream(_Model):
    """The server that is being recorded."""

    transport: Literal["stdio", "http"]
    name: str | None = None
    """The name in ``mcph.yaml``, if the server came from there."""
    command: list[str] | None = None
    """The command line of a ``stdio`` server."""
    url: str | None = None
    """The URL of an ``http`` server."""


class _Event(_Model):
    schema_version: Literal[1] = SCHEMA_VERSION
    session_id: str
    seq: int = Field(ge=0)
    """0, 1, 2, ... in the order the events were written."""
    ts: datetime
    """When it happened, UTC, with millisecond precision."""
    elapsed_ms: float = Field(ge=0)
    """Milliseconds since the session started (a clock that never goes back)."""
    proxy_mode: ProxyMode

    @field_serializer("ts")
    def _serialize_ts(self, ts: datetime) -> str:
        return ts.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class SessionStart(_Event):
    """The first event of a trace."""

    type: Literal["session_start"] = "session_start"
    mcph_version: str
    upstream: Upstream | None = None
    """The server that is recorded. Missing for a proxy of several servers (``upstreams``)."""
    upstreams: list[Upstream] | None = None
    """The servers of a proxy that has several (a gateway), in the order of ``mcph.yaml``."""
    namespace_tools: bool | None = None
    """For a gateway: whether the names of tools and prompts were prefixed with the server's name."""
    redaction: bool
    """Whether secrets were hidden in this trace."""

    @model_validator(mode="after")
    def _says_which_servers(self) -> SessionStart:
        if self.upstream is None and not self.upstreams:
            raise ValueError("a trace says which server it records: upstream, or upstreams")
        return self


class Message(_Event):
    """One JSON-RPC frame, as the proxy saw it."""

    type: Literal["message"] = "message"
    direction: Direction
    server: str | None = None
    """Which upstream server the frame is to or from, if the proxy has several."""
    kind: Kind
    method: str | None = None
    """The method of a request or a notification."""
    request_id: int | str | None = None
    """The JSON-RPC id of a request, a response or an error."""
    payload: Any = None
    """The parsed frame; for an ``invalid`` one that is not JSON, its text."""
    size_bytes: int = Field(ge=0)
    """The size of the frame as it was sent, before redaction."""
    latency_ms: float | None = None
    """For a response or an error: milliseconds since the request it answers."""
    redacted: int = Field(default=0, ge=0)
    """How many values were hidden in the payload."""


class SessionEnd(_Event):
    """The last event of a trace that was closed properly."""

    type: Literal["session_end"] = "session_end"
    exit_code: int | None = None
    """The exit code of the recorded server, if it exited: 128 + N if a signal N ended it."""
    messages: int = Field(ge=0)
    duration_ms: float = Field(ge=0)


TraceEvent = Annotated[SessionStart | Message | SessionEnd, Field(discriminator="type")]

_ADAPTER: TypeAdapter[SessionStart | Message | SessionEnd] = TypeAdapter(TraceEvent)


def parse_event(line: str | bytes) -> SessionStart | Message | SessionEnd:
    """Read one event from a line of JSON. Raises ``pydantic.ValidationError``."""
    return _ADAPTER.validate_json(line)


def event_json_schema() -> dict[str, Any]:
    """The JSON Schema of one event (one line of a trace)."""
    return _ADAPTER.json_schema()


def __getattr__(name: str) -> Any:
    if name == "SessionTrace":
        from mcph.trace.analysis import Analysis

        return Analysis
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

