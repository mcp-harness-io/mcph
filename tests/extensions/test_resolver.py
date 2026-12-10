from pathlib import Path

import pytest

from mcph.extensions import (
    BuiltinResolver,
    DirectoryResolver,
    PackError,
    ResolvedPack,
    resolve_pack,
)


@pytest.fixture
def base(tmp_path):
    """The directory of a mcph.yaml with a packs directory next to it."""
    (tmp_path / "project" / "packs" / "acme").mkdir(parents=True)
    return tmp_path / "project"


# --- a local directory ------------------------------------------------------------------------


@pytest.mark.parametrize("source", ["./packs/acme", "packs/acme", "packs/../packs/acme/"])
def test_a_relative_directory_is_taken_from_the_directory_of_the_config(base, source):
    resolved = DirectoryResolver().resolve(source, base)

    assert resolved == ResolvedPack(source, base / "packs" / "acme")


def test_the_directory_is_relative_to_the_config_and_not_to_the_working_directory(
    base, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)

    assert DirectoryResolver().resolve("./packs/acme", base).directory == base / "packs" / "acme"


def test_an_absolute_directory_is_used_as_it_is(base, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    resolved = DirectoryResolver().resolve(str(elsewhere), base)

    assert resolved.directory == elsewhere


def test_a_home_directory_is_expanded(base, tmp_path, monkeypatch):
    (tmp_path / "home" / "packs" / "mine").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    resolved = DirectoryResolver().resolve("~/packs/mine", base)

    assert resolved.directory == tmp_path / "home" / "packs" / "mine"


def test_the_resolved_directory_is_absolute_even_for_a_relative_base(
    base, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)

    resolved = DirectoryResolver().resolve("./packs/acme", Path("project"))

    assert resolved.directory.is_absolute()
    assert resolved.directory == base / "packs" / "acme"


def test_a_directory_that_does_not_exist_is_reported_with_its_path_and_source(base):
    with pytest.raises(PackError) as excinfo:
        DirectoryResolver().resolve("./packs/nope", base)

    assert str(excinfo.value) == (
        f"pack directory not found: {base / 'packs' / 'nope'} (from './packs/nope')"
    )


def test_a_file_is_not_a_pack_directory(base):
    (base / "packs" / "file.txt").write_text("x")

    with pytest.raises(PackError, match="'./packs/file.txt' is not a directory"):
        DirectoryResolver().resolve("./packs/file.txt", base)


@pytest.mark.parametrize(
    "source",
    [
        "builtin:core",
        "git+https://example.com/p.git@v1",
        "https://example.com/p",
        "git@github.com:org/p.git",
    ],
)
def test_the_directory_resolver_leaves_sources_with_a_scheme_to_others(base, source):
    assert DirectoryResolver().resolve(source, base) is None


# --- a pack bundled with mcph -----------------------------------------------------------------


@pytest.fixture
def bundled(tmp_path):
    root = tmp_path / "bundled"
    for name in ("core", "cursor"):
        (root / name).mkdir(parents=True)
        (root / name / "mcph-pack.yaml").write_text(f'name: {name}\nversion: "1"\n')
    (root / "not-a-pack").mkdir()  # no manifest
    return root


def test_a_builtin_pack_is_found_in_the_bundled_directory(bundled, base):
    resolved = BuiltinResolver(bundled).resolve("builtin:core", base)

    assert resolved == ResolvedPack("builtin:core", bundled / "core")


def test_builtin_resolver_resolves_from_mcph_packs(base):
    resolved = BuiltinResolver().resolve("builtin:core", base)
    assert resolved is not None
    assert resolved.source == "builtin:core"
    assert (resolved.directory / "mcph-pack.yaml").is_file()
    assert "core" in BuiltinResolver().available()


def test_builtin_resolver_resolves_from_entry_points(tmp_path, base, monkeypatch):
    custom_dir = tmp_path / "custom_pack"
    custom_dir.mkdir()
    (custom_dir / "mcph-pack.yaml").write_text("name: custom_ep\nversion: '1.0'\n")

    class DummyEP:
        name = "custom_ep"
        def load(self):
            return lambda: custom_dir

    import importlib.metadata
    monkeypatch.setattr(importlib.metadata, "entry_points", lambda group="": [DummyEP()] if group == "mcph.packs" else [])

    resolver = BuiltinResolver()
    resolved = resolver.resolve("builtin:custom_ep", base)
    assert resolved is not None
    assert resolved.directory == custom_dir
    assert "custom_ep" in resolver.available()


def test_builtin_resolver_exception_resilience_in_available(monkeypatch):
    import mcph_packs
    monkeypatch.setattr(mcph_packs, "list_packs", lambda: (_ for _ in ()).throw(RuntimeError("broken list_packs")))
    import importlib.metadata
    monkeypatch.setattr(importlib.metadata, "entry_points", lambda group="": (_ for _ in ()).throw(RuntimeError("broken eps")))

    resolver = BuiltinResolver()
    assert resolver.available() == []


def test_builtin_resolver_when_mcph_packs_is_none(tmp_path, base, monkeypatch):
    import mcph.extensions.resolver.builtin as builtin_mod
    monkeypatch.setattr(builtin_mod, "mcph_packs", None)
    import importlib.metadata
    monkeypatch.setattr(importlib.metadata, "entry_points", lambda group="": [])

    resolver = BuiltinResolver()
    with pytest.raises(PackError, match="no built-in pack named 'nope'"):
        resolver.resolve("builtin:nope", base)
    assert resolver.available() == []




def test_an_unknown_builtin_pack_lists_the_available_ones(bundled, base):
    with pytest.raises(PackError) as excinfo:
        BuiltinResolver(bundled).resolve("builtin:nope", base)

    assert str(excinfo.value) == (
        "no built-in pack named 'nope' in 'builtin:nope' (available: core, cursor)"
    )


@pytest.mark.parametrize("source", ["builtin:", "builtin:a/b", "builtin:../x", "builtin:not-a-pack"])
def test_a_builtin_name_must_be_the_name_of_a_bundled_pack(bundled, base, source):
    with pytest.raises(PackError, match="no built-in pack named"):
        BuiltinResolver(bundled).resolve(source, base)


def test_when_nothing_is_bundled_there_is_nothing_available(tmp_path, base):
    resolver = BuiltinResolver(tmp_path / "missing")

    assert resolver.available() == []
    with pytest.raises(PackError, match=r"\(available: none\)"):
        resolver.resolve("builtin:core", base)


def test_the_builtin_resolver_leaves_other_sources_to_others(bundled, base):
    assert BuiltinResolver(bundled).resolve("./packs/acme", base) is None


def test_only_directories_with_a_manifest_are_available(bundled):
    assert BuiltinResolver(bundled).available() == ["core", "cursor"]


# --- choosing a resolver ----------------------------------------------------------------------


def test_the_default_resolvers_handle_directories(base):
    resolved = resolve_pack("./packs/acme", base)

    assert resolved.directory == base / "packs" / "acme"
    assert resolved.source == "./packs/acme"


def test_a_source_that_no_resolver_understands_is_unsupported(base):
    with pytest.raises(PackError) as excinfo:
        resolve_pack("custom://example.com/p", base)

    assert str(excinfo.value) == (
        "unsupported pack source 'custom://example.com/p': "
        "use a directory, 'builtin:<name>', or 'git+https://...@<ref>'"
    )


@pytest.mark.parametrize(
    ("source", "expected_hint"),
    [
        ("https://github.com/org/repo.git", "use 'git+https://github.com/org/repo.git@<ref>'"),
        ("git@github.com:org/repo.git", "use 'git+ssh://git@github.com:org/repo.git@<ref>'"),
    ],
)
def test_unsupported_git_url_formats_provide_helpful_error_messages(base, source, expected_hint):
    with pytest.raises(PackError) as excinfo:
        resolve_pack(source, base)

    assert expected_hint in str(excinfo.value)


@pytest.mark.parametrize("source", ["", "   "])
def test_an_empty_source_is_an_error(base, source):
    with pytest.raises(PackError, match="must not be empty"):
        resolve_pack(source, base)


def test_the_first_resolver_that_is_responsible_decides(base, bundled):
    class Fixed:
        def resolve(self, source, base_dir):
            return ResolvedPack(source, Path("/fixed"))

    class Never:
        def resolve(self, source, base_dir):
            return None

    assert resolve_pack("anything", base, [Never(), Fixed(), DirectoryResolver()]).directory == Path(
        "/fixed"
    )
    assert resolve_pack("./packs/acme", base, [Fixed(), DirectoryResolver()]).directory == Path(
        "/fixed"
    )


def test_without_resolvers_nothing_is_supported(base):
    with pytest.raises(PackError, match="unsupported pack source"):
        resolve_pack("./packs/acme", base, [])


def test_a_resolver_that_fails_ends_the_search(base, bundled):
    resolvers = [BuiltinResolver(bundled), DirectoryResolver()]

    with pytest.raises(PackError, match="no built-in pack named 'nope'"):
        resolve_pack("builtin:nope", base, resolvers)
