"""Resolver for standard built-in packs (``builtin:<name>``)."""

from __future__ import annotations

import importlib.metadata
from pathlib import Path

try:
    import mcph_packs
except ImportError:
    mcph_packs = None  # type: ignore[assignment]

from mcph.extensions.pack import MANIFEST_NAME, PackError
from mcph.extensions.resolver.base import ResolvedPack

BUILTIN_PREFIX = "builtin:"


class BuiltinResolver:
    """``builtin:<name>``: a standard pack from mcph-packs or entry points."""

    def __init__(self, root: Path | None = None) -> None:
        self._root = root

    def resolve(self, source: str, base_dir: Path) -> ResolvedPack | None:
        if not source.startswith(BUILTIN_PREFIX):
            return None
        name = source.removeprefix(BUILTIN_PREFIX)
        if not name or "/" in name:
            available = ", ".join(self.available()) or "none"
            raise PackError(
                f"no built-in pack named {name!r} in {source!r} (available: {available})"
            )

        if self._root is not None:
            directory = self._root / name
            if not (directory / MANIFEST_NAME).is_file():
                available = ", ".join(self.available()) or "none"
                raise PackError(
                    f"no built-in pack named {name!r} in {source!r} (available: {available})"
                )
            return ResolvedPack(source, directory)

        # 1. Try mcph_packs package
        if mcph_packs is not None:
            try:
                pack_path = mcph_packs.get_pack_path(name)
                return ResolvedPack(source, Path(pack_path))
            except (FileNotFoundError, AttributeError):
                pass

        # 2. Try entry points: group="mcph.packs"
        for ep in importlib.metadata.entry_points(group="mcph.packs"):
            if ep.name == name:
                loaded = ep.load()
                pack_path = Path(loaded() if callable(loaded) else loaded)
                if (pack_path / MANIFEST_NAME).is_file():
                    return ResolvedPack(source, pack_path)

        available = ", ".join(self.available()) or "none"
        raise PackError(
            f"no built-in pack named {name!r} in {source!r} (available: {available})"
        )

    def available(self) -> list[str]:
        """The names of the available built-in packs."""
        if self._root is not None:
            if not self._root.is_dir():
                return []
            return sorted(
                path.name
                for path in self._root.iterdir()
                if (path / MANIFEST_NAME).is_file()
            )

        names: set[str] = set()
        if mcph_packs is not None:
            try:
                names.update(mcph_packs.list_packs())
            except Exception:
                pass
        try:
            for ep in importlib.metadata.entry_points(group="mcph.packs"):
                names.add(ep.name)
        except Exception:
            pass
        return sorted(names)
