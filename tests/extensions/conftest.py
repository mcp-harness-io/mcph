from pathlib import Path

import pytest
from pack_builders import write_pack as write_pack_files

from mcph.config import StdioServerConfig
from mcph.mcp_client import ServerSnapshot, ToolInfo
from mcph.rules import RuleContext

@pytest.fixture
def write_pack(tmp_path):
    """Write a pack directory and return it (``tests/pack_builders.py``).

    ``rules`` maps the files of the pack to their source; the manifest lists them in
    that order. ``rubrics`` does the same for the rubric files (YAML). ``manifest``
    replaces the whole manifest text.
    """

    def write(directory: str = "acme", *, under: Path | None = None, **pack) -> Path:
        return write_pack_files((under or tmp_path) / directory, **pack)

    return write


@pytest.fixture
def context():
    """A rule context for a stdio server that connected and has the tools a and delete_b."""

    def make(*tool_names: str) -> RuleContext:
        snapshot = ServerSnapshot(
            server_name="demo",
            server_version="1.0.0",
            protocol_version="2026-07-28",
            startup_seconds=0.1,
            tools=tuple(ToolInfo(name) for name in tool_names),
        )
        server = StdioServerConfig(name="local", transport="stdio", command="x")
        return RuleContext(server, 5.0, snapshot=snapshot)

    return make
