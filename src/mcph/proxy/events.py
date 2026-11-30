"""Cutting the event streams of Streamable HTTP into the messages they carry.

Streamable HTTP, the transport of MCP over HTTP, lets a server answer a ``POST`` (and a
``GET`` of the client) with one JSON body or with a ``text/event-stream``: a stream of
server-sent events, each of which carries one JSON-RPC message in its ``data``. That is
the form of an *answer*, which every client and server of Streamable HTTP has to speak.
It is not the HTTP+SSE transport that Streamable HTTP replaced (two endpoints, a ``/sse``
one and a ``/messages`` one), which MCP has deprecated and mcph does not support.

The listener (:mod:`mcph.proxy.reverse`) passes the bytes of a stream on as they come and
uses an :class:`EventSplitter` on the side to find the messages for the trace.
"""

from __future__ import annotations

import codecs
import re

_LINE_END = re.compile(r"\r\n|\r|\n")


class EventSplitter:
    """Collects the bytes of an event stream and hands out the data of its complete events.

    It follows the rules of the format (the WHATWG "server-sent events" standard): the
    lines end in ``\\n``, ``\\r`` or ``\\r\\n``, a blank line ends an event, the ``data`` lines
    of an event are joined with a newline, a line that starts with ``:`` is a comment, and
    only an event that has data is one. Only events of the type ``message`` (the default)
    carry JSON-RPC messages, so the others are not handed out. The bytes may be cut
    anywhere, inside a character or between the ``\\r`` and the ``\\n`` of one line end.
    An event that the stream ended in the middle of is not one, and is dropped.
    """

    def __init__(self) -> None:
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._text = ""
        self._started = False
        self._after_cr = False
        self._data: list[str] = []
        self._type = ""

    def feed(self, chunk: bytes) -> list[str]:
        """Add bytes; return the data of the events that are now complete, in order."""
        text = self._decoder.decode(chunk)
        if text:
            if not self._started:
                self._started = True
                text = text.removeprefix("\ufeff")
            if self._after_cr and text.startswith("\n"):
                text = text[1:]  # the second half of a "\r\n" that the last bytes began
            self._after_cr = False
        self._text += text
        events: list[str] = []
        while (match := _LINE_END.search(self._text)) is not None:
            line, self._text = self._text[: match.start()], self._text[match.end() :]
            # A "\r" ends a line at once, and a "\n" that comes next belongs to it.
            self._after_cr = match.group() == "\r" and not self._text
            if (data := self._line(line)) is not None:
                events.append(data)
        return events

    def _line(self, line: str) -> str | None:
        if line == "":
            data, kind = "\n".join(self._data), self._type or "message"
            self._data, self._type = [], ""
            return data if data and kind == "message" else None
        if line.startswith(":"):
            return None
        name, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if name == "data":
            self._data.append(value)
        elif name == "event":
            self._type = value
        return None  # "id" and "retry" matter to the client, not to the trace
