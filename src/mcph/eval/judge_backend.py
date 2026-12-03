"""The programs that judge: ``claude``, ``codex`` and a command of the user's, run for each judgment in an empty directory.

A backend takes a batch of asks and gives a batch of replies, though the three of them here only loop (``concurrency``
at a time): a backend that submits the asks to a service and collects the replies later fits the same shape.

* ``claude`` and ``codex`` are run in a sandbox, with no tool at all, as far as the program lets mcph make one, and the
  first event (``claude``) or every item (``codex``) is read to see that it holds: a judge that has a tool is stopped at
  once with :class:`~mcph.eval.agent.SandboxViolation`, as an agent that has too much is (``mcph.eval.claude``,
  ``mcph.eval.codex``).
* A ``command`` gets the prompt on its standard input and writes its answer, a JSON object, to its standard output. It is
  the user's program, and mcph cannot look inside it.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from mcph.eval.agent import Output, TextOutput, run_command
from mcph.eval.claude import ClaudeJudgeOutput, claude_judge_command
from mcph.eval.codex import CodexJudgeOutput, codex_judge_command
from mcph.eval.judge import Judge
from mcph.eval.judge_request import ANSWER_SCHEMA
from mcph.eval.suite import EvalError

STDERR_SHOWN = 200
"""How many characters of the end of its standard error go into the reason a judgment failed."""


@dataclass(frozen=True)
class Ask:
    """One judgment to be had: what to ask, and the key that its reply is matched by."""

    key: str
    prompt: str


@dataclass(frozen=True)
class Reply:
    """What came of an :class:`Ask`: the text of the answer, or why there is none."""

    key: str
    text: str | None = None
    """What the judge answered, to be read by ``mcph.eval.judge_answer``."""
    problem: str | None = None
    """Why there is no answer: the judge failed, or did not finish in time."""
    model: str | None = None
    """The model, when the judge said which it was."""
    tokens_out: int | None = None
    cost_usd: float | None = None


class Backend(Protocol):
    """What gets the answers of a judge."""

    async def run(self, asks: Sequence[Ask], done: Callable[[Ask, Reply], None]) -> list[Reply]:
        """The replies to ``asks``, in the same order. ``done`` is told of each as it comes.

        Raises :class:`~mcph.eval.agent.SandboxViolation` when a judge has more than it may; the other asks are stopped.
        """


def program_of(judge: Judge) -> str:
    """The program that runs the judge: what has to be on the ``PATH``."""
    return judge.preset or (judge.command or [""])[0]


def check_installed(name: str, judge: Judge) -> None:
    """Raise :class:`EvalError` when the program of the judge, or the model it needs, is missing: before anything is run."""
    program = program_of(judge)
    if shutil.which(program) is None:
        raise EvalError(f"the command {program!r} of the judge {name!r} was not found: is it installed, and on the PATH?")
    if judge.model is None and any("{model}" in argument for argument in judge.command or []):
        raise EvalError(
            f"the judge {name!r} has {{model}} in its command, and no model is set: give the judge a `model:`, "
            "or take the placeholder out"
        )


class CliBackend:
    """A judge that is a program: one process for each ask, ``concurrency`` of them at a time."""

    def __init__(self, judge: Judge) -> None:
        self.judge = judge

    async def run(self, asks: Sequence[Ask], done: Callable[[Ask, Reply], None]) -> list[Reply]:
        limit = asyncio.Semaphore(self.judge.concurrency)

        async def one(ask: Ask) -> Reply:
            async with limit:
                reply = await self._ask(ask)
            done(ask, reply)
            return reply

        try:
            async with asyncio.TaskGroup() as group:
                tasks = [group.create_task(one(ask)) for ask in asks]
        except ExceptionGroup as failed:  # the first judge that broke its sandbox: the others were stopped with it
            raise failed.exceptions[0] from None
        return [task.result() for task in tasks]

    async def _ask(self, ask: Ask) -> Reply:
        judge = self.judge
        with tempfile.TemporaryDirectory(prefix="mcph-judge-") as directory:
            workdir = Path(directory)
            output: Output
            if judge.preset == "claude":
                command, output = claude_judge_command(judge, ANSWER_SCHEMA), ClaudeJudgeOutput()
            elif judge.preset == "codex":
                schema = workdir / "answer.schema.json"
                schema.write_text(json.dumps(ANSWER_SCHEMA), encoding="utf-8")
                command = [argument.replace("{schema}", str(schema)) for argument in codex_judge_command(judge)]
                output = CodexJudgeOutput()
            else:
                command = [argument.replace("{model}", judge.model or "") for argument in judge.command or []]
                output = TextOutput()
            try:
                finished = await run_command(
                    command, cwd=workdir, env=os.environ, timeout=judge.timeout, output=output, stdin_text=ask.prompt
                )
            except OSError as exc:  # it was there a moment ago (check_installed), or it cannot be run
                return Reply(ask.key, problem=f"the judge could not be started: {exc.strerror or exc}")
        details = finished.agent
        tokens = details.get("tokens")
        tokens_out = details.get("tokens_out")
        if tokens_out is None and isinstance(tokens, dict):  # codex: what it used, in a summary of the turn
            tokens_out = tokens.get("output_tokens")
        reply = Reply(
            ask.key,
            model=details.get("model") if isinstance(details.get("model"), str) else None,
            tokens_out=tokens_out if isinstance(tokens_out, int) else None,
            cost_usd=details.get("cost_usd") if isinstance(details.get("cost_usd"), int | float) else None,
        )
        if finished.problem is not None:
            stderr = f" (the end of its standard error: {_end_of(finished.stderr_tail, STDERR_SHOWN)})" if finished.stderr_tail else ""
            return replace(reply, problem=f"{finished.problem}{stderr}")
        return replace(reply, text=finished.answer or "")


def _end_of(text: str, limit: int) -> str:
    """The end of ``text`` as one line of at most ``limit`` characters, with an ellipsis in front when the start is left out."""
    line = " ".join(text.split())
    return line if len(line) <= limit else "…" + line[-(limit - 1) :]


def backend_for(judge: Judge) -> Backend:
    """The backend that runs this judge."""
    return CliBackend(judge)
