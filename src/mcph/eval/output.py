"""Writing the files that ``mcph eval`` makes: the JSON report and the JUnit XML."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from mcph.eval.suite import EvalError
from mcph.trace.storage import ignore_in_version_control

EVALS_DIR = Path(".mcph") / "evals"
"""Where the report of a ``mcph eval`` goes when ``--report`` does not say, relative to the directory of ``mcph.yaml``."""


def default_report_path(base_dir: Path, run_id: str, suites: Iterable[str]) -> Path:
    """``<base_dir>/.mcph/evals/<run_id>-<suites>.json``: the run id is the one the traces of the run start with."""
    return base_dir / EVALS_DIR / f"{run_id}-{'-'.join(dict.fromkeys(suites))}.json"


def write_file(path: Path, text: str) -> None:
    """Write ``text`` to ``path``, which is replaced if it exists, and make the directories it needs.

    A file under a ``.mcph`` directory gets that directory's ``.gitignore``, as a trace does: what is
    in it comes from the tool arguments and answers of a session. Raises :class:`EvalError` when the
    file cannot be written.
    """
    try:
        ignore_in_version_control(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise EvalError(f"cannot write {path}: {exc.strerror or exc}") from exc
