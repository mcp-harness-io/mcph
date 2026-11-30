"""Small stand-ins for MCP servers, written as scripts for the recorder to run."""

import os
import sys
import textwrap
from pathlib import Path

# Answers every JSON request with an empty result; ignores anything else; ends with its input.
PING_SERVER = """
import json, sys
for line in sys.stdin:
    try:
        message = json.loads(line)
    except ValueError:
        continue
    if isinstance(message, dict) and "id" in message and "method" in message:
        reply = {"jsonrpc": "2.0", "id": message["id"], "result": {}}
        sys.stdout.write(json.dumps(reply, separators=(",", ":")) + "\\n")
        sys.stdout.flush()
"""

# Copies its input to its output byte for byte.
CAT_SERVER = """
import os, sys
while True:
    data = os.read(0, 65536)
    if not data:
        break
    os.write(1, data)
"""


def script(directory: Path, name: str, source: str) -> list[str]:
    """Write a script and return the command that runs it."""
    path = directory / f"{name}.py"
    path.write_text(textwrap.dedent(source))
    return [sys.executable, str(path)]


def say(directory: Path, name: str, payload: bytes, *, code: int = 0, stderr: str = "") -> list[str]:
    """A server that writes ``payload`` to stdout (and ``stderr`` to stderr), then exits with ``code``."""
    return script(
        directory,
        name,
        f"""
        import os, sys
        sys.stderr.write({stderr!r})
        sys.stderr.flush()
        os.write(1, {payload!r})
        sys.exit({code})
        """,
    )


def nothing_to_run(directory: Path) -> str:
    return os.fspath(directory / "does-not-exist")
