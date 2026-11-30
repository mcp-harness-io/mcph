"""Cutting a byte stream into the frames MCP sends over stdio."""

from __future__ import annotations


class FrameSplitter:
    """Collects bytes and hands out the complete frames: the lines, without their newline.

    MCP over stdio is newline-delimited JSON, and a message never contains a
    newline. Blank lines are not frames and are dropped. What is left at the end of
    the stream without a newline is a frame too (``flush``).
    """

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._scanned = 0  # the bytes up to here are known to hold no newline

    def feed(self, chunk: bytes) -> list[bytes]:
        """Add bytes; return the frames that are now complete, in order."""
        self._buffer += chunk
        frames: list[bytes] = []
        while (end := self._buffer.find(b"\n", self._scanned)) >= 0:
            line = bytes(self._buffer[:end])
            del self._buffer[: end + 1]
            self._scanned = 0
            if line.strip():
                frames.append(line)
        self._scanned = len(self._buffer)
        return frames

    def flush(self) -> list[bytes]:
        """The frame that has no newline after it, if the stream ended in one."""
        rest = bytes(self._buffer)
        self._buffer.clear()
        self._scanned = 0
        return [rest] if rest.strip() else []
