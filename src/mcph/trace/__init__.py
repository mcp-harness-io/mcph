"""Traces: recordings of the MCP traffic a proxy saw, in a documented format.

``schema`` has the events (see ``docs/trace-format.md``), ``redact`` hides secrets,
and ``storage`` writes and reads the files.
"""

from mcph.trace.redact import REDACTED, Redactor
from mcph.trace.schema import (
    SCHEMA_VERSION,
    Message,
    SessionEnd,
    SessionStart,
    TraceEvent,
    Upstream,
    event_json_schema,
    parse_event,
)
from mcph.trace.storage import (
    Observation,
    TraceError,
    TraceWriter,
    check_trace,
    classify,
    default_trace_path,
    is_complete,
    new_session_id,
    read_trace,
)

__all__ = [
    "REDACTED",
    "SCHEMA_VERSION",
    "Message",
    "Observation",
    "Redactor",
    "SessionEnd",
    "SessionStart",
    "TraceError",
    "TraceEvent",
    "TraceWriter",
    "Upstream",
    "check_trace",
    "classify",
    "default_trace_path",
    "event_json_schema",
    "is_complete",
    "new_session_id",
    "parse_event",
    "read_trace",
]
