"""Resolver for Git-distributed packs (``git+https://host/repo.git@<ref>[#path=<subpath>]``)."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path, PurePosixPath

import platformdirs

from mcph.extensions.pack import MANIFEST_NAME, PackError
from mcph.extensions.resolver.base import ResolvedPack

GIT_PREFIX = "git+"
CACHE_DIR_ENV = "MCPH_CACHE_DIR"

_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")


def default_cache_dir() -> Path:
    """The default cache directory for mcph; ``MCPH_CACHE_DIR`` overrides it."""
    override = os.environ.get(CACHE_DIR_ENV)
    if override:
        return Path(override)
    return Path(platformdirs.user_cache_dir("mcph", appauthor=False))


class GitResolver:
    """``git+https://host/repo.git@<ref>[#path=<subpath>]``: a pack cloned from a Git repository."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        self._cache_dir = cache_dir

    @property
    def cache_dir(self) -> Path:
        base = self._cache_dir if self._cache_dir is not None else default_cache_dir()
        return base / "packs"

    def resolve(self, source: str, base_dir: Path) -> ResolvedPack | None:
        if not source.startswith(GIT_PREFIX):
            return None
        repo_url, ref, subpath = self._parse_source(source)
        target_dir = self._clone_and_checkout(source, repo_url, ref)
        pack_dir = (target_dir / subpath).resolve() if subpath else target_dir.resolve()
        manifest_path = pack_dir / MANIFEST_NAME
        if not manifest_path.is_file():
            sub_msg = f" in {subpath!r}" if subpath else ""
            raise PackError(f"git pack from {source!r} has no {MANIFEST_NAME}{sub_msg}")
        return ResolvedPack(source, pack_dir)

    def _parse_source(self, source: str) -> tuple[str, str, str]:
        """Extract (repo_url, ref, subpath) from a git+ source."""
        raw = source.removeprefix(GIT_PREFIX)
        if not raw:
            raise PackError(f"invalid git pack source {source!r}: missing repository URL")

        # Parse #path= or #subdirectory=
        subpath = ""
        if "#" in raw:
            url_part, fragment = raw.split("#", 1)
            if fragment.startswith("path="):
                subpath = fragment.removeprefix("path=")
            elif fragment.startswith("subdirectory="):
                subpath = fragment.removeprefix("subdirectory=")
            else:
                raise PackError(
                    f"invalid fragment {fragment!r} in git pack source {source!r}: "
                    "use '#path=<subpath>'"
                )
            pure = PurePosixPath(subpath)
            if pure.is_absolute() or ".." in pure.parts:
                raise PackError(
                    f"invalid subpath {subpath!r} in git pack source {source!r}: "
                    "must be a relative path inside the repository"
                )
        else:
            url_part = raw

        if not url_part.strip():
            raise PackError(f"invalid git pack source {source!r}: missing repository URL")

        # Parse @ref
        if "@" not in url_part:
            raise PackError(
                f"unpinned git pack source {source!r}: a tag or commit SHA ref is required "
                f"(e.g. '{source}@v1.0.0')"
            )
        repo_url, ref = url_part.rsplit("@", 1)
        if not repo_url.strip():
            raise PackError(f"invalid git pack source {source!r}: missing repository URL")
        if not ref.strip():
            raise PackError(f"unpinned git pack source {source!r}: ref after '@' must not be empty")

        return repo_url.strip(), ref.strip(), subpath.strip()

    def _clone_and_checkout(self, source: str, repo_url: str, ref: str) -> Path:
        """Clone and checkout the ref in the cache directory, reusing cache if present."""
        url_hash = hashlib.sha256(f"{repo_url}@{ref}".encode("utf-8")).hexdigest()[:12]
        clean_url = repo_url.rstrip("/").removesuffix(".git").split("/")[-1]
        repo_slug = re.sub(r"[^a-zA-Z0-9_-]", "_", clean_url) or "repo"
        safe_ref = re.sub(r"[^a-zA-Z0-9_.-]", "_", ref)
        repo_dir = self.cache_dir / f"{repo_slug}_{safe_ref}_{url_hash}"

        if repo_dir.is_dir() and (repo_dir / ".git").exists():
            return repo_dir

        git_exe = shutil.which("git")
        if not git_exe:
            raise PackError(
                f"git is required to load git pack from {source!r}, but 'git' was not found in PATH"
            )

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        temp_dir = self.cache_dir / f".tmp_{repo_slug}_{safe_ref}_{url_hash}_{os.getpid()}"
        if temp_dir.exists():
            shutil.rmtree(temp_dir, ignore_errors=True)

        try:
            res = subprocess.run(
                ["git", "clone", "--no-checkout", repo_url, str(temp_dir)],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode != 0:
                err = res.stderr.strip() or res.stdout.strip()
                raise PackError(f"cannot clone git repository from {source!r}: {err}")

            is_tag = (
                subprocess.run(
                    ["git", "-C", str(temp_dir), "rev-parse", "--verify", "--quiet", f"refs/tags/{ref}"],
                    capture_output=True,
                ).returncode
                == 0
            )

            is_commit = False
            if _COMMIT_SHA_RE.fullmatch(ref):
                is_commit = (
                    subprocess.run(
                        ["git", "-C", str(temp_dir), "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
                        capture_output=True,
                    ).returncode
                    == 0
                )

            is_branch = (
                subprocess.run(
                    ["git", "-C", str(temp_dir), "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{ref}"],
                    capture_output=True,
                ).returncode
                == 0
            )

            if is_branch and not is_tag and not is_commit:
                raise PackError(
                    f"unsupported branch ref {ref!r} in git pack source {source!r}: "
                    "only tags and commit SHAs are supported for reproducibility"
                )

            checkout_target = f"refs/tags/{ref}" if is_tag else ref
            checkout_res = subprocess.run(
                ["git", "-C", str(temp_dir), "checkout", "--quiet", checkout_target],
                capture_output=True,
                text=True,
                check=False,
            )
            if checkout_res.returncode != 0:
                err = checkout_res.stderr.strip() or checkout_res.stdout.strip()
                raise PackError(f"cannot checkout ref {ref!r} in git pack {source!r}: {err}")

            if not repo_dir.exists():
                temp_dir.rename(repo_dir)
            else:
                shutil.rmtree(temp_dir, ignore_errors=True)
            return repo_dir
        except Exception:
            if temp_dir.exists():
                shutil.rmtree(temp_dir, ignore_errors=True)
            raise
