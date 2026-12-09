from pathlib import Path
from typing import Any

from mkdocs.structure.files import File, Files


def on_files(files: Files, config: dict[str, Any]) -> Files:
    """Include schemas/*.schema.json into the documentation site under /schemas/."""
    root = Path(config["config_file_path"]).resolve().parent
    schemas_dir = root / "schemas"
    for schema_path in sorted(schemas_dir.glob("*.schema.json")):
        rel_path = schema_path.relative_to(root)
        files.append(
            File(
                path=str(rel_path),
                src_dir=str(root),
                dest_dir=config["site_dir"],
                use_directory_urls=config["use_directory_urls"],
            )
        )
    return files
