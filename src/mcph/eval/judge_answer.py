"""What a judge answered: found in its output, checked, and when it was asked several times, made one.

A judge can be told the shape of its answer (a JSON schema) but cannot be made to keep to it by every backend, and a
program of the user's gets no schema at all. So mcph checks every answer itself, whoever gave it: a JSON object with
an entry, ``id``, ``evidence`` and ``verdict``, for every criterion that was asked, once. What is wrong is said in words,
so that a judge that is asked again can mend it.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence

from mcph.eval.checks import CriterionVerdict
from mcph.eval.judge_request import VERDICTS
from mcph.eval.score import Judgment

_FEW_PROBLEMS = 4
"""How many things that are wrong with an answer are listed; the rest are counted."""


class AnswerError(Exception):
    """The answer of a judge cannot be used: the message says what is wrong with it."""


def last_json_object(text: str) -> dict[str, object]:
    """The last JSON object in ``text``, whatever surrounds it (words, a code fence, an earlier object).

    Raises :class:`AnswerError` when there is none.
    """
    decoder = json.JSONDecoder()
    found: dict[str, object] | None = None
    position = text.find("{")
    while position != -1:
        try:
            value, end = decoder.raw_decode(text, position)
        except ValueError:
            position = text.find("{", position + 1)
            continue
        if isinstance(value, dict):
            found = value
        position = text.find("{", end)
    if found is None:
        raise AnswerError("the answer has no JSON object" if text.strip() else "the answer is empty")
    return found


def parse_answer(text: str, asked: Sequence[str]) -> dict[str, Judgment]:
    """The judgments in the answer ``text``, by the id of the criterion, if it is what was asked.

    ``asked`` are the ids of the criteria that the judge was asked. Raises :class:`AnswerError` with everything that
    is wrong: no JSON object, no list of ``criteria``, an entry that is not an object or has no ``id``, ``evidence`` or
    ``verdict`` that fits, an id that was not asked or comes twice, a criterion that was asked and has no entry.
    """
    data = last_json_object(text)
    entries = data.get("criteria")
    if not isinstance(entries, list):
        raise AnswerError("the answer has no `criteria` list: it must be an object with the key `criteria`")
    problems: list[str] = []
    judgments: dict[str, Judgment] = {}
    for number, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            problems.append(f"entry {number} of `criteria` is not an object")
            continue
        identifier, verdict, evidence = entry.get("id"), entry.get("verdict"), entry.get("evidence")
        if not isinstance(identifier, str):
            problems.append(f"entry {number} of `criteria` has no `id` that is a string")
            continue
        if identifier not in asked:
            problems.append(f"{identifier!r} is not a criterion that was asked (they are: {', '.join(asked)})")
        elif identifier in judgments:
            problems.append(f"the criterion {identifier!r} is answered twice")
        elif verdict not in VERDICTS:
            problems.append(f"the verdict of {identifier!r} must be one of {', '.join(VERDICTS)}, not {verdict!r}")
        elif not isinstance(evidence, str):
            problems.append(f"the evidence of {identifier!r} must be a string")
        else:
            judgments[identifier] = Judgment(CriterionVerdict(verdict), evidence.strip())
    if left := [identifier for identifier in asked if identifier not in judgments and not _mentioned(identifier, entries)]:
        problems.append(f"the criteria {', '.join(left)} are not answered" if len(left) > 1 else f"the criterion {left[0]} is not answered")
    if problems:
        shown = "; ".join(problems[:_FEW_PROBLEMS]) + (f"; and {len(problems) - _FEW_PROBLEMS} more" if len(problems) > _FEW_PROBLEMS else "")
        raise AnswerError(f"the answer is not what was asked: {shown}")
    return judgments


def _mentioned(identifier: str, entries: list[object]) -> bool:
    """Whether an entry names the criterion: a bad one has been said to be bad, it need not also be said missing."""
    return any(isinstance(entry, dict) and entry.get("id") == identifier for entry in entries)


def vote(answers: Sequence[dict[str, Judgment]]) -> dict[str, Judgment]:
    """One judgment for each criterion from the answers of several asks: the verdict that most of them gave.

    A tie, two answers that differ or three that all do, is ``cannot_tell``, and the evidence says so: a judge that
    cannot make up its mind has not decided. With one answer it is that answer.
    """
    first = answers[0]
    if len(answers) == 1:
        return dict(first)
    result = {}
    for identifier in first:
        given = [answer[identifier] for answer in answers]
        counts = Counter(judgment.verdict for judgment in given)
        (top, most), *rest = counts.most_common()
        if rest and rest[0][1] == most:
            split = ", ".join(f"{count} {_words(verdict)}" for verdict, count in counts.most_common())
            result[identifier] = Judgment(CriterionVerdict.CANNOT_TELL, f"The answers differ: {split}.")
            continue
        evidence = next(judgment.evidence for judgment in given if judgment.verdict is top)
        if most < len(given):
            evidence = f"{evidence} ({most} of {len(given)} answers said {_words(top)})".strip()
        result[identifier] = Judgment(top, evidence)
    return result


def _words(verdict: CriterionVerdict) -> str:
    return verdict.value.replace("_", " ")
