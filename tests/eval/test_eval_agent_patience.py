"""How long mcph lets the agent, and what it started, take: with the patience they have in life.

The other tests of the runner (``test_eval_agent.py``) shorten the patience so that they do not have to
wait; these keep the values of the module, because what they check is that the time is given.
"""

import asyncio
import os
import sys
import textwrap
import time

from mcph.eval import agent
from mcph.eval.agent import TextOutput, run_command


def python(code: str) -> list[str]:
    return [sys.executable, "-c", textwrap.dedent(code)]


def run(argv, tmp_path, *, timeout=20.0):
    return asyncio.run(run_command(argv, cwd=tmp_path, env=os.environ, timeout=timeout, output=TextOutput()))


def test_what_a_program_started_by_the_command_writes_after_the_command_ended_is_read(tmp_path):
    ready = tmp_path / "ready"
    late = f"""
        import time
        open({str(ready)!r}, "w").write("x")
        time.sleep(0.3)
        print("late", flush=True)
    """
    code = f"""
        import pathlib, subprocess, sys, time
        subprocess.Popen([sys.executable, "-c", {textwrap.dedent(late)!r}])
        while not pathlib.Path({str(ready)!r}).exists():
            time.sleep(0.02)
        print("first", flush=True)
    """
    started = time.monotonic()

    finished = run(python(code), tmp_path)

    assert finished.answer == "first\nlate"
    assert time.monotonic() - started < agent.PIPES_PATIENCE + 3  # it waited for the program, not for the whole patience


def test_the_programs_a_command_started_have_time_to_end_by_themselves_before_they_are_asked_to_stop(tmp_path):
    ready, outcome = tmp_path / "ready", tmp_path / "outcome"
    child = f"""
        import signal, sys, time
        def asked(*_):
            open({str(outcome)!r}, "w").write("asked to stop")
            sys.exit(0)
        signal.signal(signal.SIGTERM, asked)
        open({str(ready)!r}, "w").write("x")
        time.sleep(0.8)
        open({str(outcome)!r}, "w").write("ended by itself")
    """
    code = f"""
        import pathlib, subprocess, sys, time
        subprocess.Popen(
            [sys.executable, "-c", {textwrap.dedent(child)!r}],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        while not pathlib.Path({str(ready)!r}).exists():
            time.sleep(0.02)
    """

    run(python(code), tmp_path)

    assert outcome.read_text() == "ended by itself"


def test_a_command_that_is_asked_to_stop_has_time_to_wind_up_before_it_is_killed(tmp_path):
    ready, outcome = tmp_path / "ready", tmp_path / "outcome"
    code = f"""
        import signal, sys, time
        def wind_up(*_):
            time.sleep(0.6)
            open({str(outcome)!r}, "w").write("wound up")
            sys.exit(0)
        signal.signal(signal.SIGTERM, wind_up)
        open({str(ready)!r}, "w").write("x")
        time.sleep(60)
    """

    async def stopped() -> int | None:
        process = await asyncio.create_subprocess_exec(
            *python(code), stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL, start_new_session=True,
        )
        deadline = time.monotonic() + 10
        while not ready.exists() and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        await agent._stop(process)
        return process.returncode

    assert asyncio.run(stopped()) == 0
    assert outcome.read_text() == "wound up"
