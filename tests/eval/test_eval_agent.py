"""Running the command that is the agent: output, time limit, process group."""

import asyncio
import os
import sys
import textwrap
import time
from pathlib import Path

import pytest

from mcph.eval import agent
from mcph.eval.agent import AgentStopped, SandboxViolation, TextOutput, run_command


def python(code: str) -> list[str]:
    return [sys.executable, "-c", textwrap.dedent(code)]


def run(argv, tmp_path, *, timeout=20.0, output=None, **options):
    return asyncio.run(
        run_command(argv, cwd=tmp_path, env=options.pop("env", os.environ), timeout=timeout, output=output or TextOutput(), **options)
    )


def gone(pid: int, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def pid_of(path: Path, seconds: float = 5.0) -> int:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if path.exists() and path.read_text().strip():
            return int(path.read_text())
        time.sleep(0.02)
    raise AssertionError(f"{path} was not written")


class Feeding:
    """An output that raises on its first line, or takes its lines and says what it came to."""

    def __init__(self, raises: Exception | None = None, finish=(None, None, {})):
        self.raises, self.lines, self._finish, self.finished_with = raises, [], finish, None

    def feed(self, line: bytes) -> None:
        self.lines.append(line)
        if self.raises is not None:
            raise self.raises

    def finish(self, exit_code, *, killed):
        self.finished_with = (exit_code, killed)
        return self._finish


@pytest.fixture(autouse=True)
def short_patience(monkeypatch):
    """Nothing in these tests has to wait for the patience it is made to have in life."""
    monkeypatch.setattr(agent, "PIPES_PATIENCE", 0.3)
    monkeypatch.setattr(agent, "GROUP_PATIENCE", 0.3)
    monkeypatch.setattr(agent, "STOP_PATIENCE", 0.5)


# --- a command that runs and ends ---------------------------------------------------------------------------------------------


def test_what_a_command_prints_is_its_answer(tmp_path):
    finished = run(python("print('Order 1042 is in transit.')"), tmp_path)

    assert finished.answer == "Order 1042 is in transit."
    assert (finished.exit_code, finished.timed_out, finished.problem) == (0, False, None)
    assert finished.stderr_tail == "" and finished.agent == {}
    assert finished.duration_ms > 0


def test_the_answer_is_what_was_printed_without_the_white_space_around_it(tmp_path):
    finished = run(python("print('\\n  first\\nsecond  \\n\\n')"), tmp_path)

    assert finished.answer == "first\nsecond"


def test_a_command_that_prints_nothing_has_an_empty_answer(tmp_path):
    assert run(python("pass"), tmp_path).answer == ""


def test_a_command_that_exits_with_an_error_says_so_and_keeps_the_end_of_what_it_wrote_to_stderr(tmp_path):
    finished = run(python("import sys; print('partial'); sys.stderr.write('x' * 9000 + 'the last line\\n'); sys.exit(3)"), tmp_path)

    assert (finished.exit_code, finished.timed_out) == (3, False)
    assert finished.problem == "the command exited with 3"
    assert finished.answer == "partial"
    assert finished.stderr_tail.endswith("the last line") and len(finished.stderr_tail) <= agent.STDERR_TAIL


def test_the_output_says_what_it_came_to_and_the_exit_code_of_a_command_that_ended_by_itself(tmp_path):
    output = Feeding(finish=("an answer", "claude said no", {"turns": 2}))

    finished = run(python("print('a line')"), tmp_path, output=output)

    assert output.lines == [b"a line\n"]
    assert output.finished_with == (0, False)  # it ended by itself
    assert (finished.answer, finished.problem, finished.agent) == ("an answer", "claude said no", {"turns": 2})


def test_a_command_that_exits_with_an_error_has_that_as_its_problem_before_what_the_output_says(tmp_path):
    output = Feeding(finish=(None, "claude said no", {}))

    assert run(python("import sys; sys.exit(1)"), tmp_path, output=output).problem == "the command exited with 1"


# --- what the command is given ----------------------------------------------------------------------------------------------------


def test_the_command_runs_in_the_directory_and_with_the_environment_it_is_given(tmp_path):
    work = tmp_path / "work"
    work.mkdir()

    finished = run(python("import os; print(os.getcwd()); print(os.environ['MCPH_EVAL_TEST'])"), work, env={**os.environ, "MCPH_EVAL_TEST": "yes"})

    assert finished.answer.splitlines() == [str(work.resolve()), "yes"]


def test_the_text_for_the_standard_input_is_delivered_even_when_it_starts_with_a_dash(tmp_path):
    text = "- find order #1042: zażółć ☃"

    finished = run(python("import sys; print(sys.stdin.read())"), tmp_path, stdin_text=text)

    assert finished.answer == text


def test_a_command_that_is_given_no_text_finds_its_standard_input_closed(tmp_path):
    finished = run(python("import sys; print(repr(sys.stdin.read()))"), tmp_path)

    assert finished.answer == "''"


def test_a_command_that_ends_without_reading_its_input_is_not_a_problem(tmp_path):
    finished = run(python("pass"), tmp_path, stdin_text="x" * 5_000_000)

    assert (finished.exit_code, finished.problem) == (0, None)


def test_a_program_that_is_not_there_is_an_error_of_the_caller(tmp_path):
    with pytest.raises(FileNotFoundError):
        run(["/nonexistent/program"], tmp_path)


# --- the time limit -------------------------------------------------------------------------------------------------------------------


def test_a_command_that_does_not_finish_in_time_is_stopped_and_says_so(tmp_path):
    started = time.monotonic()

    finished = run(python("print('begun', flush=True); import time; time.sleep(60)"), tmp_path, timeout=0.7)

    assert finished.timed_out is True and finished.exit_code is None
    assert finished.problem == "the command did not finish in 0.7 s and was stopped"
    assert finished.answer == "begun"  # what it had printed is kept
    assert time.monotonic() - started < 10


def test_a_command_that_ignores_the_request_to_stop_is_killed(tmp_path):
    code = """
        import signal, time
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        time.sleep(60)
    """
    started = time.monotonic()

    finished = run(python(code), tmp_path, timeout=0.5)

    assert finished.timed_out is True
    assert time.monotonic() - started < 10  # it did not get the 60 s


def test_the_time_limit_stops_the_programs_the_command_started_too(tmp_path):
    pids = tmp_path / "child.pid"
    code = f"""
        import subprocess, sys, time
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        open({str(pids)!r}, "w").write(str(child.pid))
        time.sleep(60)
    """

    finished = run(python(code), tmp_path, timeout=1.5)

    assert finished.timed_out is True
    assert gone(pid_of(pids))


def test_a_program_left_behind_by_a_command_that_ended_is_stopped(tmp_path):
    pids = tmp_path / "child.pid"
    code = f"""
        import subprocess, sys
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        open({str(pids)!r}, "w").write(str(child.pid))
        print("done")
    """

    finished = run(python(code), tmp_path)

    assert (finished.answer, finished.exit_code, finished.problem) == ("done", 0, None)
    assert gone(pid_of(pids))


def test_a_program_left_behind_that_ignores_the_request_to_stop_is_killed(tmp_path):
    pids = tmp_path / "child.pid"
    stubborn = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
    code = f"""
        import subprocess, sys
        child = subprocess.Popen(
            [sys.executable, "-c", {stubborn!r}],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        open({str(pids)!r}, "w").write(str(child.pid))
    """

    run(python(code), tmp_path)

    assert gone(pid_of(pids))


def test_a_program_left_behind_that_keeps_the_output_open_does_not_hold_up_the_run(tmp_path):
    pids = tmp_path / "child.pid"
    code = f"""
        import subprocess, sys
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])  # keeps stdout and stderr
        open({str(pids)!r}, "w").write(str(child.pid))
        print("what it said", flush=True)
    """
    started = time.monotonic()

    finished = run(python(code), tmp_path)

    assert finished.answer == "what it said" and finished.exit_code == 0
    assert time.monotonic() - started < 10
    assert gone(pid_of(pids))


def test_an_interrupted_run_leaves_nothing_of_the_agent_behind(tmp_path):
    pids = tmp_path / "child.pid"
    code = f"""
        import subprocess, sys, time
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        open({str(pids)!r}, "w").write(str(child.pid))
        time.sleep(60)
    """

    async def interrupted() -> None:
        task = asyncio.create_task(
            run_command(python(code), cwd=tmp_path, env=os.environ, timeout=60, output=TextOutput())
        )
        while not (pids.exists() and pids.read_text()):
            await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(interrupted())

    assert gone(pid_of(pids))


# --- what the output says ---------------------------------------------------------------------------------------------------------------


def test_an_output_that_finds_a_violation_stops_the_command_at_once_and_the_violation_is_raised(tmp_path):
    pids = tmp_path / "pid"
    code = f"""
        import os, time
        open({str(pids)!r}, "w").write(str(os.getpid()))
        print("the first event", flush=True)
        time.sleep(60)
        open({str(tmp_path / "acted")!r}, "w").write("the agent ran on")
    """
    started = time.monotonic()

    with pytest.raises(SandboxViolation, match="too much"):
        run(python(code), tmp_path, output=Feeding(raises=SandboxViolation("too much")))

    assert time.monotonic() - started < 10
    assert gone(pid_of(pids))
    assert not (tmp_path / "acted").exists()


def test_an_output_that_says_the_run_must_stop_stops_the_command_and_that_is_its_problem(tmp_path):
    output = Feeding(raises=AgentStopped("it could not connect"))
    started = time.monotonic()

    finished = run(python("print('x', flush=True); import time; time.sleep(60)"), tmp_path, output=output)

    assert finished.problem == "it could not connect"
    assert finished.exit_code is None and finished.timed_out is False
    assert output.finished_with == (None, True)  # mcph stopped it
    assert time.monotonic() - started < 10


def test_a_line_of_output_that_is_too_long_to_read_stops_the_command(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "LINE_LIMIT", 1000)

    finished = run(python("import time; print('x' * 5000, flush=True); time.sleep(60)"), tmp_path)

    assert finished.problem == "the agent wrote a line of output that is too long to read"
    assert finished.exit_code is None


def test_only_so_much_of_what_a_command_prints_is_kept_as_its_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "ANSWER_LIMIT", 100)

    finished = run(python("for number in range(200): print(f'line {number:03}')"), tmp_path)

    assert finished.answer.startswith("line 000\nline 001") and len(finished.answer) < 140


def test_a_process_group_that_is_not_ours_to_signal_is_still_there(monkeypatch):
    def refused(group, signum):
        raise PermissionError

    monkeypatch.setattr(agent.os, "killpg", refused)

    assert agent._alive(12345) is True
    agent._signal(12345, 15)  # and asking it to stop is not an error
