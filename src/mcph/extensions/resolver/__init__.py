"""Finding the directory of a pack from the source named in ``mcph.yaml``.

A resolver turns a source string into a directory. The sources understood are:
- A local directory (``./packs/acme``, relative to the directory of ``mcph.yaml``, or absolute).
- ``builtin:<name>`` for a pack bundled with mcph.
- ``git+https://host/org/repo.git@<ref>[#path=<subpath>]`` for a pack from a Git repository.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from mcph.extensions.pack import PackError
from mcph.extensions.resolver.base import ResolvedPack, Resolver
from mcph.extensions.resolver.builtin import (
    BUILTIN_PACKS_DIR,
    BUILTIN_PREFIX,
    BuiltinResolver,
)
from mcph.extensions.resolver.directory import DirectoryResolver, _SCP_RE
from mcph.extensions.resolver.git import (
    CACHE_DIR_ENV,
    GitResolver,
    default_cache_dir,
)


def default_resolvers(cache_dir: Path | None = None) -> tuple[Resolver, ...]:
    return (
        BuiltinResolver(),
        GitResolver(cache_dir=cache_dir) if cache_dir is not None else GitResolver(),
        DirectoryResolver(),
    )


def resolve_pack(
    source: str, base_dir: Path, resolvers: Sequence[Resolver] | None = None
) -> ResolvedPack:
    """The directory of the pack that ``source`` names.

    The first resolver that is responsible for the source decides. Raises
    :class:`PackError` if there is none, or if it cannot find the pack.
    """
    if not source.strip():
        raise PackError("a pack source must not be empty")
    for resolver in resolvers if resolvers is not None else default_resolvers():
        resolved = resolver.resolve(source, base_dir)
        if resolved is not None:
            return resolved
    if source.startswith(("http://", "https://", "ssh://", "git://")):
        raise PackError(
            f"unsupported pack source {source!r}: use 'git+{source}@<ref>' for Git packs"
        )
    if _SCP_RE.match(source):
        raise PackError(
            f"unsupported pack source {source!r}: use 'git+ssh://{source}@<ref>' for Git packs"
        )
    raise PackError(
        f"unsupported pack source {source!r}: use a directory, 'builtin:<name>', or 'git+https://...@<ref>'"
    )


__all__ = [
    "BUILTIN_PACKS_DIR",
    "BUILTIN_PREFIX",
    "CACHE_DIR_ENV",
    "BuiltinResolver",
    "DirectoryResolver",
    "GitResolver",
    "ResolvedPack",
    "Resolver",
    "default_cache_dir",
    "default_resolvers",
    "resolve_pack",
]
