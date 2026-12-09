"""The answers that judges gave, kept so that the same question is not asked twice.

An answer is kept in ``.mcph/judge/`` (next to the traces) under a hash of what was asked (the whole prompt and the
schema, so a new wording of the instructions is a new question), of the judge (its kind, model and command) and of which
of the ``samples`` it is. The same material judged by the same judge is therefore not asked again, over runs, over
``mcph eval --trace`` and over the runs of a CI. Only an answer that mcph checked and found valid is kept, and an entry that
cannot be read, or does not fit what is asked now, is no answer: it is asked again.

An answer may quote the results of tools, so the directory is ignored by version control like the traces, and the files
can be read by their owner only.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from mcph.eval.judge import Judge
from mcph.eval.judge_answer import AnswerError, parse_answer
from mcph.eval.score import Judgment
from mcph.trace.storage import ignore_in_version_control

CACHE_DIR = Path(".mcph") / "judge"
"""Where the answers are kept, relative to the directory of ``mcph.yaml``."""

_FORMAT = 1


@dataclass(frozen=True)
class Kept:
    """An answer of a judge that was kept."""

    judgments: dict[str, Judgment]
    model: str | None
    """The model that gave it, when the judge said which it was."""


def cache_key(digest: str, judge: Judge, sample: int) -> str:
    """The key of one answer: what was asked (``Request.digest``), who was asked and which sample it is."""
    who = {"kind": judge.kind, "model": judge.model, "command": judge.command, "url": judge.url}
    content = {"digest": digest, "judge": who, "sample": sample}
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class JudgeCache:
    """The directory of the answers."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def _path(self, key: str) -> Path:
        return self.directory / key[:2] / f"{key}.json"

    def get(self, key: str, asked: Sequence[str]) -> Kept | None:
        """The answer kept under ``key``, or ``None`` when there is none that can be used for the criteria ``asked``."""
        try:
            data = json.loads(self._path(key).read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("format") != _FORMAT:
                return None
            model = data.get("model")
            judgments = parse_answer(json.dumps({"criteria": data.get("criteria")}), asked)
        except (OSError, ValueError, AnswerError):
            return None
        return Kept(judgments, model if isinstance(model, str) else None)

    def put(self, key: str, kept: Kept) -> None:
        """Keep an answer. A directory that cannot be written is no reason to stop: the answer is used all the same."""
        path = self._path(key)
        entries = [
            {"id": identifier, "verdict": judgment.verdict.value, "evidence": judgment.evidence}
            for identifier, judgment in kept.judgments.items()
        ]
        content = json.dumps({"format": _FORMAT, "model": kept.model, "criteria": entries}, ensure_ascii=False, indent=2)
        with contextlib.suppress(OSError):
            ignore_in_version_control(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            file_descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(file_descriptor, "w", encoding="utf-8") as file:
                file.write(content + "\n")
