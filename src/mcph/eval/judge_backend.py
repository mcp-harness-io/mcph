"""The programs that judge: ``claude``, ``codex``, direct HTTP API, provider Batch APIs, and custom commands.

A backend takes a batch of asks and gives a batch of replies:

* ``claude`` and ``codex`` run in a subprocess sandbox with no tools.
* ``openai``, ``anthropic``, and ``ollama`` communicate directly over HTTP using ``httpx2`` in direct mode
  (concurrent requests) or provider Batch API mode (50% discount).
* A ``command`` gets the prompt on standard input and writes JSON to standard output.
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


import mcph.eval.http_judge as http_judge
from mcph.eval.judge import Judge
from mcph.eval.judge_request import ANSWER_SCHEMA
from mcph.eval.suite import EvalError

STDERR_SHOWN = 200
"""How many characters of the end of its standard error go into the reason a judgment failed."""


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
    if judge.preset in ("openai", "anthropic", "ollama"):
        if judge.model is None:
            raise EvalError(f"the judge {name!r} ({judge.preset}) has no model: give the judge a `model:` in mcph.yaml")
        url = http_judge.default_url_for(judge.preset, judge.url)
        api_key = http_judge.resolve_api_key(judge.preset, judge.api_key)
        if not http_judge.is_loopback_url(url) and judge.preset != "ollama" and not api_key:
            env_name = "ANTHROPIC_API_KEY" if judge.preset == "anthropic" else "OPENAI_API_KEY"
            raise EvalError(f"the judge {name!r} ({judge.preset}) needs an API key: set {env_name} or add api_key: ${{...}} to mcph.yaml")
        return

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


class HttpDirectBackend:
    """A judge that calls an OpenAI-compatible or Anthropic endpoint directly via HTTP."""

    def __init__(self, judge: Judge) -> None:
        self.judge = judge
        self.url = http_judge.default_url_for(judge.preset, judge.url)
        self.api_key = http_judge.resolve_api_key(judge.preset, judge.api_key)

    async def run(self, asks: Sequence[Ask], done: Callable[[Ask, Reply], None]) -> list[Reply]:
        limit = asyncio.Semaphore(self.judge.concurrency)
        model = self.judge.model or ""

        async def one(ask: Ask) -> Reply:
            async with limit:
                if self.judge.preset in ("openai", "ollama"):
                    reply = await http_judge.openai_direct_ask(ask, model, self.url, self.api_key, self.judge.timeout)
                else:
                    reply = await http_judge.anthropic_direct_ask(ask, model, self.url, self.api_key, self.judge.timeout)
            done(ask, reply)
            return reply

        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(one(ask)) for ask in asks]
        return [task.result() for task in tasks]


class BatchBackend:
    """A judge that submits asks as an asynchronous batch to a provider API (50% discount)."""

    def __init__(self, judge: Judge) -> None:
        self.judge = judge
        self.url = http_judge.default_url_for(judge.preset, judge.url)
        self.api_key = http_judge.resolve_api_key(judge.preset, judge.api_key)

    async def run(self, asks: Sequence[Ask], done: Callable[[Ask, Reply], None]) -> list[Reply]:
        if not asks:
            return []
        model = self.judge.model or ""
        if self.judge.preset == "anthropic":
            batch_id = await http_judge.anthropic_batch_submit(asks, model, self.url, self.api_key, self.judge.timeout)
            results = await self._poll_and_fetch_anthropic(batch_id, model, len(asks))
        else:
            batch_id = await http_judge.openai_batch_submit(asks, model, self.url, self.api_key, self.judge.timeout)
            results = await self._poll_and_fetch_openai(batch_id, model, len(asks))

        replies = []
        for ask in asks:
            reply = results.get(ask.key) or Reply(ask.key, problem=f"ask {ask.key} was not returned in batch {batch_id}")
            done(ask, reply)
            replies.append(reply)
        return replies

    async def _poll_and_fetch_anthropic(self, batch_id: str, model: str, total_asks: int) -> dict[str, Reply]:
        interval = 2.0
        elapsed = 0.0
        while elapsed < self.judge.timeout:
            await asyncio.sleep(interval)
            elapsed += interval
            interval = min(interval * 1.5, 30.0)
            status = await http_judge.anthropic_batch_poll(batch_id, self.url, self.api_key, self.judge.timeout)
            if status.is_done:
                if status.is_successful:
                    return await http_judge.anthropic_batch_results(batch_id, model, self.url, self.api_key, self.judge.timeout)
                raise EvalError(f"Anthropic batch {batch_id} {status.status}: {status.error_message or 'unknown error'}")
        raise EvalError(f"Anthropic batch {batch_id} timed out after {self.judge.timeout}s")

    async def _poll_and_fetch_openai(self, batch_id: str, model: str, total_asks: int) -> dict[str, Reply]:
        interval = 2.0
        elapsed = 0.0
        while elapsed < self.judge.timeout:
            await asyncio.sleep(interval)
            elapsed += interval
            interval = min(interval * 1.5, 30.0)
            status = await http_judge.openai_batch_poll(batch_id, self.url, self.api_key, self.judge.timeout)
            if status.is_done:
                if status.is_successful and status.output_file_id:
                    return await http_judge.openai_batch_results(status.output_file_id, model, self.url, self.api_key, self.judge.timeout)
                raise EvalError(f"OpenAI batch {batch_id} {status.status}: {status.error_message or 'unknown error'}")
        raise EvalError(f"OpenAI batch {batch_id} timed out after {self.judge.timeout}s")


def _end_of(text: str, limit: int) -> str:
    """The end of ``text`` as one line of at most ``limit`` characters, with an ellipsis in front when the start is left out."""
    line = " ".join(text.split())
    return line if len(line) <= limit else "…" + line[-(limit - 1) :]


def backend_for(judge: Judge) -> Backend:
    """The backend that runs this judge."""
    if judge.preset in ("openai", "anthropic", "ollama"):
        if judge.batch:
            return BatchBackend(judge)
        return HttpDirectBackend(judge)
    return CliBackend(judge)
