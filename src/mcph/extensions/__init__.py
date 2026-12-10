"""Extensions: Harness Packs that add rules and rubrics to mcph.

A pack is a directory with a ``mcph-pack.yaml`` manifest. ``pack`` reads the
manifest, ``resolver`` finds the directory a source stands for, ``registry``
loads (and verifies) the packs and collects their rules, ``rubrics`` reads the
rubric files of the packs (YAML, no code), ``loading`` loads the packs a config
names, and ``report`` renders what the ``pack`` commands find.

Without any pack there is no rule: even the rules that ship with mcph are the
bundled ``core`` pack. Pack authors need only :func:`doctor_rule`.
"""

from mcph.eval.checks import EvalCheck, eval_check
from mcph.extensions.pack import (
    MANIFEST_NAME,
    PackError,
    PackManifest,
    load_manifest,
    pack_manifest_json_schema,
)
from mcph.extensions.loading import ADD_A_PACK, load_extensions, load_pack_rubrics, load_packs
from mcph.extensions.registry import (
    LoadedPack,
    PackReport,
    Registry,
    doctor_rule,
    load_pack,
    load_registry,
    verify_pack,
)
from mcph.extensions.report import format_packs, format_verification
from mcph.extensions.resolver import (
    CACHE_DIR_ENV,
    BuiltinResolver,
    DirectoryResolver,
    GitResolver,
    ResolvedPack,
    Resolver,
    default_cache_dir,
    resolve_pack,
)
from mcph.extensions.rubrics import PackRubric, RubricFile, RubricIndex, load_rubrics, read_rubrics

__all__ = [
    "ADD_A_PACK",
    "CACHE_DIR_ENV",
    "MANIFEST_NAME",
    "BuiltinResolver",
    "DirectoryResolver",
    "EvalCheck",
    "GitResolver",
    "LoadedPack",
    "PackError",
    "PackManifest",
    "PackReport",
    "PackRubric",
    "Registry",
    "ResolvedPack",
    "Resolver",
    "RubricFile",
    "RubricIndex",
    "default_cache_dir",
    "doctor_rule",
    "eval_check",
    "format_packs",
    "format_verification",
    "load_extensions",
    "load_manifest",
    "load_pack",
    "load_pack_rubrics",
    "load_packs",
    "load_registry",
    "load_rubrics",
    "pack_manifest_json_schema",
    "read_rubrics",
    "resolve_pack",
    "verify_pack",
]
