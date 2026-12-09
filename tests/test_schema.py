"""Tests for JSON Schemas and their export / validation."""

import json
import runpy
import sys
from pathlib import Path

import pytest
import yaml
from jsonschema import ValidationError as JsonSchemaValidationError, validate
from jsonschema.validators import validator_for

from mcph.config import config_json_schema
from mcph.extensions import pack_manifest_json_schema
from mcph.schema import (
    MCPH_PACK_SCHEMA_URL,
    MCPH_SCHEMA_URL,
    RUN_REPORT_SCHEMA_URL,
    SCHEMAS,
    TRACE_EVENT_SCHEMA_URL,
    generate_schemas,
    update_schemas,
)

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS_DIR = ROOT / "schemas"
EXAMPLES_DIR = ROOT / "examples"


def test_schema_urls_are_constructed_properly():
    assert MCPH_SCHEMA_URL == "https://mcp-harness-io.github.io/mcph/latest/schemas/mcph.schema.json"
    assert MCPH_PACK_SCHEMA_URL == "https://mcp-harness-io.github.io/mcph/latest/schemas/mcph-pack.schema.json"
    assert TRACE_EVENT_SCHEMA_URL == "https://mcp-harness-io.github.io/mcph/latest/schemas/trace-event.schema.json"
    assert RUN_REPORT_SCHEMA_URL == "https://mcp-harness-io.github.io/mcph/latest/schemas/run-report.schema.json"


def test_config_json_schema_matches_direct_call():
    assert config_json_schema() == SCHEMAS["mcph.schema.json"]()


def test_pack_manifest_json_schema_matches_direct_call():
    assert pack_manifest_json_schema() == SCHEMAS["mcph-pack.schema.json"]()


def test_generate_schemas_returns_all_four_schemas():
    schemas = generate_schemas()
    assert set(schemas.keys()) == {
        "mcph.schema.json",
        "mcph-pack.schema.json",
        "trace-event.schema.json",
        "run-report.schema.json",
    }


@pytest.mark.parametrize("filename", sorted(SCHEMAS.keys()))
def test_all_schemas_are_registered_and_match_checked_in_files(filename: str):
    schema_file = SCHEMAS_DIR / filename
    assert schema_file.is_file(), f"{filename} is not in {SCHEMAS_DIR}"
    expected = SCHEMAS[filename]()
    actual = json.loads(schema_file.read_text(encoding="utf-8"))
    assert actual == expected, (
        f"schemas/{filename} is out of date: "
        f"run `uv run python -m mcph.schema`"
    )


@pytest.mark.parametrize("filename", sorted(SCHEMAS.keys()))
def test_each_schema_is_a_valid_json_schema(filename: str):
    schema = SCHEMAS[filename]()
    validator_cls = validator_for(schema)
    validator_cls.check_schema(schema)


def test_update_schemas_writes_files_to_directory(tmp_path: Path):
    update_schemas(tmp_path)
    for filename, getter in SCHEMAS.items():
        written_file = tmp_path / filename
        assert written_file.is_file()
        assert json.loads(written_file.read_text(encoding="utf-8")) == getter()


def test_main_updates_schemas(capsys, monkeypatch):
    monkeypatch.delitem(sys.modules, "mcph.schema", raising=False)
    runpy.run_module("mcph.schema", run_name="__main__")
    out = capsys.readouterr().out
    assert "Updated 4 schema files in schemas/" in out


EXAMPLE_CONFIGS = sorted(EXAMPLES_DIR.rglob("mcph.yaml"))


@pytest.mark.parametrize("config_path", EXAMPLE_CONFIGS, ids=lambda p: str(p.relative_to(ROOT)))
def test_mcph_schema_validates_all_example_configs(config_path: Path):
    schema = config_json_schema()
    data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    validate(instance=data, schema=schema)


EXAMPLE_PACKS = sorted(
    p for p in EXAMPLES_DIR.rglob("mcph-pack.yaml")
    if "broken" not in str(p)
)


@pytest.mark.parametrize("pack_path", EXAMPLE_PACKS, ids=lambda p: str(p.relative_to(ROOT)))
def test_mcph_pack_schema_validates_all_example_packs(pack_path: Path):
    schema = pack_manifest_json_schema()
    data = yaml.safe_load(pack_path.read_text(encoding="utf-8"))
    validate(instance=data, schema=schema)


@pytest.mark.parametrize(
    "invalid_config",
    [
        {},  # missing servers
        {"servers": []},  # empty servers
        {"servers": [{"name": "s"}]},  # missing transport
        {"servers": [{"name": "s", "transport": "unknown"}]},  # invalid transport
        {"servers": [{"name": "s", "transport": "stdio", "command": "uv"}], "unknown_field": 123},  # extra field
    ],
)
def test_mcph_schema_rejects_invalid_config(invalid_config: dict):
    schema = config_json_schema()
    with pytest.raises(JsonSchemaValidationError):
        validate(instance=invalid_config, schema=schema)


@pytest.mark.parametrize(
    "invalid_manifest",
    [
        {},  # missing name and version
        {"name": "test"},  # missing version
        {"version": "1.0"},  # missing name
        {"name": "test", "version": "1.0", "unknown_key": "val"},  # extra field
    ],
)
def test_mcph_pack_schema_rejects_invalid_manifest(invalid_manifest: dict):
    schema = pack_manifest_json_schema()
    with pytest.raises(JsonSchemaValidationError):
        validate(instance=invalid_manifest, schema=schema)


def test_docs_hook_includes_all_schemas():
    import importlib.util
    from mkdocs.structure.files import Files

    hook_file = ROOT / "docs" / "hooks" / "schemas.py"
    spec = importlib.util.spec_from_file_location("docs.hooks.schemas", hook_file)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    files = Files([])
    config = {
        "config_file_path": str(ROOT / "mkdocs.yml"),
        "site_dir": str(ROOT / "site"),
        "use_directory_urls": True,
    }
    result = module.on_files(files, config)
    dest_uris = {f.dest_uri for f in result}
    assert dest_uris == {
        "schemas/mcph.schema.json",
        "schemas/mcph-pack.schema.json",
        "schemas/trace-event.schema.json",
        "schemas/run-report.schema.json",
    }
