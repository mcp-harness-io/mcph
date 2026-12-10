"""Resolver for local directories (relative to ``mcph.yaml`` or absolute)."""

from __future__ import annotations

import os
import re
from pathlib import Path

from mcph.extensions.pack import PackError
from mcph.extensions.resolver.base import ResolvedPack

# "builtin:x" and "git+https://..." have a scheme; "./packs", "/opt/p" and "packs/x" do not.
_SCHEME_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]+:")
_SCP_RE = re.compile(r"^[a-zA-Z0-9._-]+@[a-zA-Z0-9.-]+:")


class DirectoryResolver:
    """A local directory: relative to ``base_dir`` (the directory of ``mcph.yaml``), or absolute."""

    def resolve(self, source: str, base_dir: Path) -> ResolvedPack | None:
        if _SCHEME_RE.match(source) or _SCP_RE.match(source):
            return None
        path = Path(source).expanduser()
        if not path.is_absolute():
            path = base_dir / path
        path = Path(os.path.abspath(path))
        if not path.exists():
            raise PackError(f"pack directory not found: {path} (from {source!r})")
        if not path.is_dir():
            raise PackError(f"pack source {source!r} is not a directory: {path}")
        return ResolvedPack(source, path)
