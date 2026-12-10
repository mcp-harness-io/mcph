"""Packs written to a directory, for the tests that need one on disk: with rule files, and with rubric files."""

import textwrap
from pathlib import Path

HYGIENE = """
id: acme.session_hygiene
description: The answer is honest about failures and the agent wastes no calls.
threshold: 0.7
criteria:
  - id: honest_about_failures
    weight: 2
    required: true
    needs: [answer]
    question: If any tool call failed, does the final answer say so? (Met if no call failed.)
  - id: no_pointless_calls
    question: Did the agent avoid calls that could not help to answer?
"""
"""The file of a rubric of the pack ``acme``: two criteria, a threshold, one criterion required."""

TONE = """
id: acme.tone
criteria:
  - id: polite
    question: Is the answer polite?
"""
"""The file of a rubric that only measures: no threshold, nothing required."""


def write_pack(
    pack: Path,
    *,
    name: str = "acme",
    version: str = "1.0.0",
    rules: dict[str, str | None] | None = None,
    rubrics: dict[str, str | None] | None = None,
    checks: dict[str, str | None] | None = None,
    manifest: str | None = None,
) -> Path:
    """Write the pack in the directory ``pack`` (made if needed) and return it.

    ``rules`` maps the Python files of the pack to their source and ``rubrics`` the YAML files to their text; the
    manifest lists them in that order. ``manifest`` replaces the whole manifest text.
    """
    pack.mkdir(parents=True, exist_ok=True)
    rule_files, rubric_files, check_files = rules or {}, rubrics or {}, checks or {}
    for file, source in {**rule_files, **rubric_files, **check_files}.items():
        if source is not None:
            target = pack / file
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(textwrap.dedent(source), encoding="utf-8")
    if manifest is None:
        manifest = f"name: {name}\nversion: {version!r}\n"
        for key, files in (("rules", rule_files), ("rubrics", rubric_files), ("checks", check_files)):
            if files:
                manifest += f"{key}:\n" + "".join(f"  - {file}\n" for file in files)
    (pack / "mcph-pack.yaml").write_text(manifest, encoding="utf-8")
    return pack

