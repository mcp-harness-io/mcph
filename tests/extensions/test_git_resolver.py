import subprocess
from pathlib import Path

import pytest

from mcph.extensions import GitResolver, PackError, ResolvedPack, resolve_pack


@pytest.fixture
def git_pack_repo(tmp_path):
    """Create a local git repository fixture with multiple tags, commits, branches, and pack subpaths."""
    repo = tmp_path / "remote-repo"
    repo.mkdir()

    def run_git(*args: str) -> str:
        res = subprocess.run(
            ["git", *args],
            cwd=repo,
            capture_output=True,
            text=True,
            check=True,
        )
        return res.stdout.strip()

    run_git("init", "-b", "main")
    run_git("config", "user.name", "Pack Author")
    run_git("config", "user.email", "author@example.com")
    run_git("config", "commit.gpgSign", "false")

    # Initial commit at root: a pack
    (repo / "mcph-pack.yaml").write_text(
        'name: root-pack\nversion: "1.0.0"\ndescription: Root pack\n'
    )
    # A subpath pack
    core_dir = repo / "packs" / "core"
    core_dir.mkdir(parents=True)
    (core_dir / "mcph-pack.yaml").write_text(
        'name: core-pack\nversion: "1.0.0"\ndescription: Core pack\n'
    )
    # A folder without manifest
    (repo / "not-a-pack").mkdir()
    (repo / "not-a-pack" / "readme.txt").write_text("not a pack")

    run_git("add", ".")
    run_git("commit", "-m", "feat: initial v1.0.0")
    run_git("tag", "v1.0.0")
    commit_v1 = run_git("rev-parse", "HEAD")

    # Make v2.0.0 commit
    (repo / "mcph-pack.yaml").write_text(
        'name: root-pack\nversion: "2.0.0"\ndescription: Root pack v2\n'
    )
    (core_dir / "mcph-pack.yaml").write_text(
        'name: core-pack\nversion: "2.0.0"\ndescription: Core pack v2\n'
    )
    run_git("add", ".")
    run_git("commit", "-m", "feat: bump to v2.0.0")
    run_git("tag", "v2.0.0")
    commit_v2 = run_git("rev-parse", "HEAD")

    # Create a branch
    run_git("checkout", "-b", "feature-branch")
    (repo / "feature.txt").write_text("feature")
    run_git("add", ".")
    run_git("commit", "-m", "feat: branch commit")
    run_git("checkout", "main")

    return {
        "path": repo,
        "url": f"file://{repo}",
        "commit_v1": commit_v1,
        "commit_v2": commit_v2,
    }


def test_resolve_pack_from_git_tag(git_pack_repo, tmp_path):
    source = f"git+{git_pack_repo['url']}@v1.0.0"
    resolved = resolve_pack(source, tmp_path)

    assert isinstance(resolved, ResolvedPack)
    assert resolved.source == source
    assert resolved.directory.is_dir()
    manifest = (resolved.directory / "mcph-pack.yaml").read_text()
    assert 'version: "1.0.0"' in manifest


def test_resolve_pack_from_git_commit_sha(git_pack_repo, tmp_path):
    source = f"git+{git_pack_repo['url']}@{git_pack_repo['commit_v2']}"
    resolved = resolve_pack(source, tmp_path)

    assert resolved.directory.is_dir()
    manifest = (resolved.directory / "mcph-pack.yaml").read_text()
    assert 'version: "2.0.0"' in manifest


def test_resolve_pack_with_subpath(git_pack_repo, tmp_path):
    source = f"git+{git_pack_repo['url']}@v1.0.0#path=packs/core"
    resolved = resolve_pack(source, tmp_path)

    assert resolved.directory.name == "core"
    manifest = (resolved.directory / "mcph-pack.yaml").read_text()
    assert 'name: core-pack' in manifest
    assert 'version: "1.0.0"' in manifest


def test_resolve_pack_with_subdirectory_alias(git_pack_repo, tmp_path):
    source = f"git+{git_pack_repo['url']}@v2.0.0#subdirectory=packs/core"
    resolved = resolve_pack(source, tmp_path)

    assert resolved.directory.name == "core"
    manifest = (resolved.directory / "mcph-pack.yaml").read_text()
    assert 'version: "2.0.0"' in manifest


def test_cached_clone_is_reused_without_re_cloning(git_pack_repo, tmp_path, monkeypatch):
    source = f"git+{git_pack_repo['url']}@v1.0.0#path=packs/core"
    resolved_first = resolve_pack(source, tmp_path)

    # Corrupt or remove git executable for the second call to prove no git commands are invoked
    monkeypatch.setattr("shutil.which", lambda exe: None)
    resolved_second = resolve_pack(source, tmp_path)

    assert resolved_first.directory == resolved_second.directory


def test_multiple_packs_from_same_repo_and_ref_share_cached_checkout(git_pack_repo, tmp_path):
    source_root = f"git+{git_pack_repo['url']}@v1.0.0"
    source_sub = f"git+{git_pack_repo['url']}@v1.0.0#path=packs/core"

    res_root = resolve_pack(source_root, tmp_path)
    res_sub = resolve_pack(source_sub, tmp_path)

    assert res_sub.directory == res_root.directory / "packs" / "core"


def test_unpinned_source_fails_with_helpful_error(git_pack_repo, tmp_path):
    source = f"git+{git_pack_repo['url']}"
    with pytest.raises(PackError) as excinfo:
        resolve_pack(source, tmp_path)

    assert f"unpinned git pack source '{source}': a tag or commit SHA ref is required" in str(
        excinfo.value
    )


def test_branch_ref_is_rejected_for_reproducibility(git_pack_repo, tmp_path):
    source = f"git+{git_pack_repo['url']}@feature-branch"
    with pytest.raises(PackError) as excinfo:
        resolve_pack(source, tmp_path)

    assert "unsupported branch ref 'feature-branch'" in str(excinfo.value)
    assert "only tags and commit SHAs are supported for reproducibility" in str(excinfo.value)


def test_unknown_ref_fails_with_clear_error(git_pack_repo, tmp_path):
    source = f"git+{git_pack_repo['url']}@v9.9.9"
    with pytest.raises(PackError) as excinfo:
        resolve_pack(source, tmp_path)

    assert "cannot checkout ref 'v9.9.9'" in str(excinfo.value)


def test_invalid_fragment_fails(git_pack_repo, tmp_path):
    source = f"git+{git_pack_repo['url']}@v1.0.0#invalid_fragment"
    with pytest.raises(PackError) as excinfo:
        resolve_pack(source, tmp_path)

    assert "use '#path=<subpath>'" in str(excinfo.value)


def test_invalid_subpath_outside_repo_fails(git_pack_repo, tmp_path):
    source = f"git+{git_pack_repo['url']}@v1.0.0#path=../outside"
    with pytest.raises(PackError) as excinfo:
        resolve_pack(source, tmp_path)

    assert "must be a relative path inside the repository" in str(excinfo.value)


def test_missing_manifest_in_git_pack_fails(git_pack_repo, tmp_path):
    source = f"git+{git_pack_repo['url']}@v1.0.0#path=not-a-pack"
    with pytest.raises(PackError) as excinfo:
        resolve_pack(source, tmp_path)

    assert f"git pack from '{source}' has no mcph-pack.yaml in 'not-a-pack'" in str(excinfo.value)


def test_unreachable_repo_url_fails_with_error(tmp_path):
    source = "git+https://invalid-host-that-does-not-exist.test/repo.git@v1.0.0"
    with pytest.raises(PackError) as excinfo:
        resolve_pack(source, tmp_path)

    assert f"cannot clone git repository from '{source}'" in str(excinfo.value)


def test_git_not_installed_fails_with_clear_message(git_pack_repo, tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda exe: None)
    source = f"git+{git_pack_repo['url']}@v1.0.0"
    with pytest.raises(PackError) as excinfo:
        resolve_pack(source, tmp_path)

    assert "git is required to load git pack" in str(excinfo.value)
    assert "'git' was not found in PATH" in str(excinfo.value)


def test_git_resolver_returns_none_for_non_git_sources(tmp_path):
    resolver = GitResolver()
    assert resolver.resolve("builtin:core", tmp_path) is None
    assert resolver.resolve("./packs/acme", tmp_path) is None


def test_git_resolver_with_custom_cache_dir(git_pack_repo, tmp_path):
    custom_cache = tmp_path / "custom-cache"
    resolver = GitResolver(cache_dir=custom_cache)
    assert resolver.cache_dir == custom_cache / "packs"

    source = f"git+{git_pack_repo['url']}@v1.0.0"
    resolved = resolver.resolve(source, tmp_path)
    assert resolved is not None
    assert resolved.directory.is_relative_to(custom_cache / "packs")


def test_default_cache_dir_environment_override(tmp_path, monkeypatch):
    from mcph.extensions import CACHE_DIR_ENV, default_cache_dir

    custom = tmp_path / "env-cache"
    monkeypatch.setenv(CACHE_DIR_ENV, str(custom))
    assert default_cache_dir() == custom


@pytest.mark.parametrize(
    "invalid_source",
    [
        "git+",
        "git+@v1.0.0",
        "git+#path=core",
    ],
)
def test_invalid_git_sources_raise_pack_error(invalid_source, tmp_path):
    with pytest.raises(PackError, match="missing repository URL"):
        resolve_pack(invalid_source, tmp_path)

