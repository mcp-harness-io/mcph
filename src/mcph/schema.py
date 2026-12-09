"""JSON Schemas of mcph configuration, pack manifests, trace events, and eval reports."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from mcph import DOCS_URL
from mcph.config import config_json_schema
from mcph.eval.json_report import report_json_schema
from mcph.extensions.pack import pack_manifest_json_schema
from mcph.trace.schema import event_json_schema

SCHEMA_BASE_URL = f"{DOCS_URL}/schemas"
MCPH_SCHEMA_URL = f"{SCHEMA_BASE_URL}/mcph.schema.json"
MCPH_PACK_SCHEMA_URL = f"{SCHEMA_BASE_URL}/mcph-pack.schema.json"
TRACE_EVENT_SCHEMA_URL = f"{SCHEMA_BASE_URL}/trace-event.schema.json"
RUN_REPORT_SCHEMA_URL = f"{SCHEMA_BASE_URL}/run-report.schema.json"

SCHEMAS: dict[str, Callable[[], dict[str, Any]]] = {
    "mcph.schema.json": config_json_schema,
    "mcph-pack.schema.json": pack_manifest_json_schema,
    "trace-event.schema.json": event_json_schema,
    "run-report.schema.json": report_json_schema,
}


def generate_schemas() -> dict[str, dict[str, Any]]:
    """Generate all JSON Schemas mapped by filename."""
    return {name: getter() for name, getter in SCHEMAS.items()}


def update_schemas(schemas_dir: Path) -> None:
    """Write all JSON Schemas to disk."""
    import json

    schemas_dir.mkdir(parents=True, exist_ok=True)
    for filename, schema in generate_schemas().items():
        path = schemas_dir / filename
        path.write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    repo_root = Path(__file__).resolve().parents[2]
    update_schemas(repo_root / "schemas")
    print(f"Updated {len(SCHEMAS)} schema files in schemas/")
