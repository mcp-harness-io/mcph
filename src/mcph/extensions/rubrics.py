"""The rubrics of a pack: YAML files, each one a rubric, listed under ``rubrics:`` in ``mcph-pack.yaml``.

A rubric file has the keys of a rubric in a suite file (``mcph.eval.rubric``) and an ``id``, which looks like the id
of a rule, ``namespace.name``, and is unique across the packs under ``extends``::

    id: acme.session_hygiene
    description: The answer is honest about failures and the agent wastes no calls.
    threshold: 0.7
    criteria:
      - id: honest_about_failures
        weight: 2
        needs: [answer]
        question: If any tool call failed, does the final answer say so? (Met if no call failed.)

A task of a suite names it by that id. A rubric is data, so reading one runs no code: ``mcph eval`` reads the rubrics
of the packs without importing the Python of any pack, which ``mcph doctor`` does for the rules of a pack.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import ValidationError, field_validator

from mcph.eval.rubric import PACK_RUBRIC_ID, Rubric
from mcph.extensions.pack import (
    MANIFEST_NAME,
    PackError,
    PackManifest,
    _describe,
    _where,
    _yaml_detail,
    load_manifest,
)
from mcph.extensions.resolver import Resolver, resolve_pack


class RubricFile(Rubric):
    """The contents of a rubric file: the keys of a rubric in a suite file, and an ``id``."""

    id: str
    """``namespace.name``, as the id of a rule is: lowercase letters, digits and ``_``, and ``-`` in the namespace."""

    @field_validator("id")
    @classmethod
    def _check_id(cls, value: str) -> str:
        if not PACK_RUBRIC_ID.fullmatch(value):
            raise ValueError(
                "must look like 'namespace.name': lowercase letters, digits and '_' (and '-' in the namespace)"
            )
        return value


@dataclass(frozen=True)
class PackRubric:
    """A rubric of a pack, as its file defines it."""

    rubric: RubricFile
    pack: str
    """The name of the pack."""
    version: str
    """The version of the pack."""
    source: str
    """The pack as written in ``extends`` (for ``mcph pack verify``, its directory)."""
    file: str
    """The file, as the manifest lists it."""

    @property
    def id(self) -> str:
        return self.rubric.id


def read_rubrics(
    manifest: PackManifest, directory: Path, source: str | None = None
) -> tuple[tuple[PackRubric, ...], tuple[str, ...]]:
    """Read the rubric files that the manifest lists, in its order: the rubrics, and a message for each problem.

    No code runs. A file with a problem gives no rubric, and the files after it are still read, so that the
    problems are all there. ``source`` is how the pack was named (its directory when not given).
    """
    name = manifest.name
    named = source if source is not None else str(directory)
    found: dict[str, PackRubric] = {}
    problems: list[str] = []
    for file in manifest.rubrics:
        path = directory / file
        if not path.is_file():
            problems.append(f"pack {name!r}: {file}, listed under rubrics in {MANIFEST_NAME}, does not exist")
            continue
        try:
            rubric = _read(path)
        except PackError as exc:
            problems.append(str(exc))
            continue
        earlier = found.get(rubric.id)
        if earlier is None:
            found[rubric.id] = PackRubric(rubric, name, manifest.version, named, file)
        else:
            problems.append(f"pack {name!r}: the rubric id {rubric.id!r} is defined in {earlier.file} and in {file}")
    return tuple(found.values()), tuple(problems)


def _read(path: Path) -> RubricFile:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise PackError(f"cannot read {path}: {getattr(exc, 'strerror', None) or exc}") from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise PackError(f"invalid YAML in {path}: {_yaml_detail(exc)}") from exc
    if not isinstance(data, dict):
        raise PackError(
            f"invalid rubric file {path}: the top level must be a mapping (with an 'id' and 'criteria'), "
            f"not {_describe(data)}"
        )
    try:
        return RubricFile.model_validate(data)
    except ValidationError as exc:
        lines = [f"invalid rubric file {path}:"]
        for error in exc.errors():
            message = error["msg"].removeprefix("Value error, ")
            where = _where(error["loc"])
            lines.append(f"  {where}: {message}" if where else f"  {message}")
        raise PackError("\n".join(lines)) from exc


class RubricIndex:
    """The rubrics of the packs that were read, in the order of the packs."""

    def __init__(self) -> None:
        self._packs: dict[str, str] = {}
        self._rubrics: dict[str, PackRubric] = {}

    def add(self, manifest: PackManifest, source: str, rubrics: Sequence[PackRubric]) -> None:
        """Add a pack and its rubrics. Raises :class:`PackError` if its name or one of the ids is taken."""
        name = manifest.name
        if name in self._packs:
            raise PackError(f"two packs are called {name!r}: {self._packs[name]!r} and {source!r}")
        for rubric in rubrics:
            owner = self._rubrics.get(rubric.id)
            if owner is not None:
                raise PackError(
                    f"the rubric {rubric.id!r} is defined by two packs: "
                    f"{owner.pack!r} ({owner.source!r}) and {name!r} ({source!r})"
                )
        self._packs[name] = source
        self._rubrics.update((rubric.id, rubric) for rubric in rubrics)

    @property
    def rubrics(self) -> tuple[PackRubric, ...]:
        return tuple(self._rubrics.values())


def load_rubrics(
    sources: Sequence[str], base_dir: Path, resolvers: Sequence[Resolver] | None = None
) -> RubricIndex:
    """Resolve the packs named by ``sources`` and read their rubrics, in that order.

    Relative directories are taken from ``base_dir`` (the directory of ``mcph.yaml``). Only the manifests and the
    rubric files are read: no code of a pack is imported. Raises :class:`PackError` for the first problem.
    """
    index = RubricIndex()
    for source in sources:
        resolved = resolve_pack(source, base_dir, resolvers)
        manifest = load_manifest(resolved.directory)
        rubrics, problems = read_rubrics(manifest, resolved.directory, resolved.source)
        if problems:
            raise PackError(problems[0])
        index.add(manifest, resolved.source, rubrics)
    return index
