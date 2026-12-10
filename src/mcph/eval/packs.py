"""The rubrics of the packs under ``extends``, for ``mcph eval``.

A task names a rubric of a pack by its id (``rubrics: [acme.session_hygiene]``). Finding it takes the manifests of the
packs and their rubric files, and nothing else: no code of a pack is imported, so a pack of rubrics runs no code, and a
pack whose rules are broken does not stop an eval. Nothing is read when no task names one, so an ``extends`` that the
eval does not use is not looked at.
"""

from __future__ import annotations

import difflib
from collections.abc import Iterable
from typing import TYPE_CHECKING

from mcph.eval.checks import EvalCheck
from mcph.eval.rubric import ResolvedRubric
from mcph.eval.suite import EvalError, Task, _unknown_pack_rubric
from mcph.extensions.pack import PackError
from mcph.extensions.registry import load_registry
from mcph.extensions.rubrics import load_rubrics

if TYPE_CHECKING:  # ``mcph.config`` imports ``mcph.eval``: this module must not need it to be imported
    from mcph.config import Config
    from mcph.eval.suite import Suite


def pack_eval_checks(
    config: Config | None,
    tasks: Iterable[Task],
) -> dict[str, EvalCheck]:
    """The custom eval checks of the packs under ``extends`` in ``config``, by id,
    when one of the ``tasks`` asks for one of them."""
    tasks_list = list(tasks)
    asked: list[tuple[Task, str]] = [
        (task, name) for task in tasks_list for name in task.custom_checks
    ]
    if not asked:
        return {}
    if config is None:
        task, name = asked[0]
        raise EvalError(
            f"the task {task.id!r} asks for the check {name!r}, which is of a pack, and there is no mcph.yaml "
            "to name packs in: they go under `extends` in it"
        )
    try:
        registry = load_registry(config.extends, config.base_dir)
    except PackError as exc:
        raise EvalError(str(exc)) from exc

    checks_by_id = {check.id: check for check in registry.checks}
    for task, name in asked:
        if name not in checks_by_id:
            raise EvalError(_unknown_pack_check(task.id, name, list(checks_by_id.keys())))
    return checks_by_id


def _unknown_pack_check(task_id: str, name: str, known: list[str]) -> str:
    message = f"the task {task_id!r} asks for the check {name!r}, which no pack under `extends` provides"
    message += f" (the checks of the packs are: {', '.join(known)})" if known else " (no pack has a check)"
    closest = difflib.get_close_matches(name, known, n=1)
    message += f": did you mean {closest[0]!r}?" if closest else "."
    return message + " To use the check of another pack, add the pack to `extends` in mcph.yaml."



def pack_rubrics(
    config: Config | None,
    tasks: Iterable[Task],
    suites: Iterable[Suite] | Suite | None = None,
) -> dict[str, ResolvedRubric]:
    """The rubrics of the packs under ``extends`` in ``config``, by id, when one of the ``tasks`` names one of them,
    or a rubric in ``suites`` extends one of them.

    Nothing is read, and the result is empty, when no task names a rubric of a pack (a name with a dot) and no
    rubric extends one. Raises :class:`EvalError` when one does and there is no ``config`` to name packs in, or a
    pack cannot be read.
    """
    tasks_list = list(tasks)
    asked: list[tuple[Task, str]] = []
    if suites is not None:
        suites_list = [suites] if hasattr(suites, "pack_rubrics_for") else list(suites)
        for suite in suites_list:
            for task in tasks_list:
                for name in suite.pack_rubrics_for(task):
                    asked.append((task, name))
    else:
        asked = [(task, name) for task in tasks_list for name in task.pack_rubrics]

    if not asked:
        return {}
    if config is None:
        task, name = asked[0]
        raise EvalError(
            f"the task {task.id!r} is scored by the rubric {name!r}, which is of a pack, and there is no mcph.yaml "
            "to name packs in: they go under `extends` in it"
        )
    try:
        index = load_rubrics(config.extends, config.base_dir)
    except PackError as exc:
        raise EvalError(str(exc)) from exc
    return {
        rubric.id: ResolvedRubric.of(rubric.rubric, pack=rubric.pack, pack_version=rubric.version)
        for rubric in index.rubrics
    }


