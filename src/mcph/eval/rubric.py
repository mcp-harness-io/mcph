"""Rubrics: what a good run looks like, in words, as weighted yes/no criteria.

A rubric is written in a suite file, under ``rubrics:``, and a task names the ones it is scored by::

    rubrics:
      order-handling:
        threshold: 0.7          # the share of the weight that has to be met; without it the rubric only measures
        criteria:
          - id: grounded
            weight: 4           # default 1; 0 records the criterion without counting it
            required: true      # not met: the rubric fails, whatever the score
            needs: [answer]     # without the final answer (a recorded trace has none) it is not asked
            question: Is every statement the final answer makes about the order stated by a tool result?
    tasks:
      - id: cancel-after-shipping
        rubrics: [order-handling]

A judge answers each question with yes, no or cannot tell, and mcph does the arithmetic (``mcph.eval.score``).
Unknown keys are errors, as in the rest of a suite file.

A rubric can also come from a pack (``rubrics:`` in its ``mcph-pack.yaml``), and a task names it by its id, which has a
dot: ``rubrics: [acme.session_hygiene]``. Either way a task's rubric is found as a :class:`ResolvedRubric`, which
knows where it came from (:class:`RubricOrigin`), and that is what a result records.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
"""What the name of a rubric and the id of a criterion are made of: letters, digits, ``_`` and ``-``. No dot."""

PACK_RUBRIC_ID = re.compile(r"[a-z0-9][a-z0-9_-]*\.[a-z0-9][a-z0-9_]*")
"""What the id of a rubric of a pack looks like: ``namespace.name``, as the id of a rule does (lowercase letters,
digits and ``_``, and ``-`` in the namespace). The dot is what tells it from a rubric that a suite file defines."""


def is_pack_rubric(name: str) -> bool:
    """Whether a task, by this name, asks for a rubric of a pack (it has a dot) and not one of its suite file."""
    return "." in name


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Need(StrEnum):
    """What a criterion cannot be answered without. mcph does not ask it when this is missing."""

    ANSWER = "answer"
    """The final text of the agent. A recorded trace has none: it is not part of the traffic."""
    PROMPT = "prompt"
    """What the agent was asked: a run of mcph has it, a recorded trace only when its task has a ``prompt``."""
    CALLS = "calls"
    """At least one tool call in the session."""


class Criterion(_Strict):
    """One question about a session, for a judge to answer with yes or no."""

    id: str
    """Told apart from the others of its rubric by this: letters, digits, ``_`` and ``-``."""
    question: str
    """Something that can be answered with yes or no from the session. Say what holds when nothing happened that
    it is about ("Met if it never tried to change one"): then the answer does not have to be guessed."""
    weight: int | float = 1
    """How much it counts, 0 or more. 0 records the answer without counting it."""
    required: bool = False
    """Not met, the rubric fails whatever the score; not decided, the rubric is not passed on a guess."""
    needs: list[Need] = Field(default_factory=list)
    """What it cannot be answered without (``answer``, ``prompt``, ``calls``): without it the criterion is skipped."""

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not NAME.fullmatch(value):
            raise ValueError("must start with a letter or digit and have only letters, digits, '_' and '-'")
        return value

    @field_validator("question")
    @classmethod
    def _question(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must be a question that a judge can answer with yes or no")
        return value

    @field_validator("weight", mode="before")
    @classmethod
    def _weight(cls, value: Any) -> Any:
        if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value) or value < 0:
            raise ValueError("must be a number, 0 or more")
        return value


class Rubric(_Strict):
    """Criteria that together say what a good run is, and how much of the weight has to be met."""

    description: str | None = None
    threshold: float | None = None
    """The share of the weight of the answered criteria that has to be met (above 0, up to 1). Without it the
    rubric only measures: it fails only when a ``required`` criterion is not met."""
    criteria: list[Criterion] = Field(min_length=1)

    @field_validator("threshold", mode="before")
    @classmethod
    def _threshold(cls, value: Any) -> Any:
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int | float) or not 0 < value <= 1
        ):
            raise ValueError(
                "must be a number above 0 and at most 1, the share of the weight that has to be met "
                "(leave it out to only measure)"
            )
        return value

    @model_validator(mode="after")
    def _criteria_make_sense(self) -> Rubric:
        seen: set[str] = set()
        for criterion in self.criteria:
            if criterion.id in seen:
                raise ValueError(f"the criterion id {criterion.id!r} is used twice")
            seen.add(criterion.id)
        if not any(criterion.weight > 0 for criterion in self.criteria):
            raise ValueError("no criterion has a weight above 0, so the rubric could never be scored")
        return self


def rubric_hash(rubric: Rubric) -> str:
    """A hash of what decides how a rubric scores: its threshold, and its criteria in order with their ``id``,
    ``question``, ``weight``, ``required`` and ``needs``.

    The description is for people and does not count, and neither does the name or the id that the rubric goes by.
    A weight and the threshold are numbers (``2`` and ``2.0`` hash alike), ``needs`` is a set, and white space in a
    question is one space, so that only a change of what is asked or of how it counts changes the hash.
    """
    content = {
        "threshold": None if rubric.threshold is None else float(rubric.threshold),
        "criteria": [
            {
                "id": criterion.id,
                "question": " ".join(criterion.question.split()),
                "weight": float(criterion.weight),
                "required": criterion.required,
                "needs": sorted({need.value for need in criterion.needs}),
            }
            for criterion in rubric.criteria
        ],
    }
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class RubricOrigin:
    """Which rubric a result is of: its hash, and for a rubric of a pack the pack it came from."""

    hash: str
    """See :func:`rubric_hash`: the same rubric always has the same hash, whatever file it is written in."""
    pack: str | None = None
    """The name of the pack, for a rubric that a pack provides; ``None`` for one that a suite file defines."""
    pack_version: str | None = None
    """The version of that pack."""


@dataclass(frozen=True)
class ResolvedRubric:
    """A rubric that a task names, found: the rubric and where it came from."""

    rubric: Rubric
    origin: RubricOrigin

    @classmethod
    def of(cls, rubric: Rubric, *, pack: str | None = None, pack_version: str | None = None) -> ResolvedRubric:
        """The rubric with its origin made from it: its hash, and the pack when it is a pack's."""
        return cls(rubric, RubricOrigin(rubric_hash(rubric), pack, pack_version))
