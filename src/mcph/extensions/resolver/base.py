"""Base protocol and types for pack resolvers."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class ResolvedPack:
    """A source and the directory it stands for."""

    source: str
    directory: Path


class Resolver(Protocol):
    """Turns a source into a pack directory, if it is the resolver for that source."""

    def resolve(self, source: str, base_dir: Path) -> ResolvedPack | None:
        """The pack for ``source``, or ``None`` if this resolver is not responsible for it.

        Raises :class:`PackError` if it is responsible but cannot find the pack.
        """
