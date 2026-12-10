"""Traces: recordings of the MCP traffic a proxy saw, in a documented format.

``schema`` has the events (see the Trace Format page of the documentation), ``redact`` hides secrets,
``storage`` writes and reads the files, and ``analysis`` says what a trace holds (the
tools the client was offered, the calls it made and how each went); ``show`` prints that.
"""

from mcph.trace.analysis import (
    Analysis,
    Call,
    ErrorReply,
    OfferedTool,
    Outcome,
    Peer,
    ServerFacts,
    Unanswered,
    analyze,
    result_text,
)
SessionTrace = Analysis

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
from mcph.trace.show import format_analysis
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
    "Analysis",
    "Call",
    "ErrorReply",
    "Message",
    "Observation",
    "OfferedTool",
    "Outcome",
    "Peer",
    "Redactor",
    "ServerFacts",
    "SessionEnd",
    "SessionStart",
    "SessionTrace",
    "TraceError",
    "TraceEvent",
    "TraceWriter",
    "Unanswered",
    "Upstream",
    "analyze",
    "check_trace",
    "classify",
    "default_trace_path",
    "event_json_schema",
    "format_analysis",
    "is_complete",
    "new_session_id",
    "parse_event",
    "read_trace",
    "result_text",
]
