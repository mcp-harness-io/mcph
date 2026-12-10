"""Resolver for packs bundled with mcph (``builtin:<name>``)."""

from __future__ import annotations

from pathlib import Path

from mcph.extensions.pack import MANIFEST_NAME, PackError
from mcph.extensions.resolver.base import ResolvedPack

BUILTIN_PACKS_DIR = Path(__file__).parent.parent / "builtin_packs"
BUILTIN_PREFIX = "builtin:"


class BuiltinResolver:
    """``builtin:<name>``: a pack bundled with mcph."""

    def __init__(self, root: Path = BUILTIN_PACKS_DIR) -> None:
        self._root = root

    def resolve(self, source: str, base_dir: Path) -> ResolvedPack | None:
        if not source.startswith(BUILTIN_PREFIX):
            return None
        name = source.removeprefix(BUILTIN_PREFIX)
        directory = self._root / name
        if not name or "/" in name or not (directory / MANIFEST_NAME).is_file():
            available = ", ".join(self.available()) or "none"
            raise PackError(
                f"no built-in pack named {name!r} in {source!r} (available: {available})"
            )
        return ResolvedPack(source, directory)

    def available(self) -> list[str]:
        """The names of the bundled packs."""
        if not self._root.is_dir():
            return []
        return sorted(
            path.name
            for path in self._root.iterdir()
            if (path / MANIFEST_NAME).is_file()
        )
