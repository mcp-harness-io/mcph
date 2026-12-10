"""The programs that judge: how each is run, what comes back from it, and what stops the others when one breaks its sandbox.

The programs are small ones of the tests: a Python script for a command, and a stand-in for ``claude`` and for ``codex`` that
writes what the real program writes (the sandbox and the answer are read the way they are in life).
"""

import asyncio
import json
import os
import stat
import sys
import textwrap
import time
from pathlib import Path

import pytest
from judge_builders import python_judge

from mcph.eval import EvalError, Judge
from mcph.eval import agent as agent_module
from mcph.eval.agent import SandboxViolation
from mcph.eval.judge_backend import STDERR_SHOWN, Ask, CliBackend, Reply, backend_for, check_installed, program_of
from mcph.eval.judge_request import ANSWER_SCHEMA


@pytest.fixture(autouse=True)
def short_patience(monkeypatch):
    """Nothing in these tests has to wait for the patience that a command is given in life."""
    monkeypatch.setattr(agent_module, "PIPES_PATIENCE", 0.3)
    monkeypatch.setattr(agent_module, "GROUP_PATIENCE", 0.3)
    monkeypatch.setattr(agent_module, "STOP_PATIENCE", 0.5)


def run(judge: Judge, *asks: Ask) -> tuple[list[Reply], list[tuple[Ask, Reply]]]:
    """The replies of a backend to the asks, and what it said was done, in the order it said it."""
    done: list[tuple[Ask, Reply]] = []
    replies = asyncio.run(CliBackend(judge).run(list(asks), lambda ask, reply: done.append((ask, reply))))
    return replies, done


def one(judge: Judge, prompt: str = "the prompt") -> Reply:
    replies, _ = run(judge, Ask("k", prompt))
    return replies[0]


def program(directory: Path, name: str, source: str) -> Path:
    """A program called ``name`` in ``directory``, a Python script."""
    directory.mkdir(exist_ok=True)
    path = directory / name
    path.write_text(f"#!{sys.executable}\n{textwrap.dedent(source)}")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def on_the_path(monkeypatch, directory: Path) -> None:
    monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")


def gone(pid: int, seconds: float = 8.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


# --- which program, and whether it is there ---------------------------------------------------------------------------------


def test_the_program_of_a_preset_is_its_name_and_that_of_a_command_is_its_first_word():
    assert program_of(Judge(preset="claude")) == "claude"
    assert program_of(Judge(preset="codex")) == "codex"
    assert program_of(Judge(command=["my-judge", "--fast"])) == "my-judge"


def test_a_program_that_is_not_on_the_path_is_an_error_that_names_the_judge_and_the_program():
    with pytest.raises(EvalError) as caught:
        check_installed("mine", Judge(command=["no-such-judge-anywhere"]))

    assert str(caught.value) == "the command 'no-such-judge-anywhere' of the judge 'mine' was not found: is it installed, and on the PATH?"


def test_a_preset_whose_program_is_missing_is_an_error_too(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))

    with pytest.raises(EvalError, match="the command 'codex' of the judge 'gpt' was not found"):
        check_installed("gpt", Judge(preset="codex"))


def test_a_program_that_is_there_is_no_error():
    check_installed("mine", Judge(command=[sys.executable]))


def test_a_placeholder_for_a_model_that_is_not_given_is_an_error_before_anything_is_run():
    with pytest.raises(EvalError) as caught:
        check_installed("mine", Judge(command=[sys.executable, "--model", "{model}"]))

    assert str(caught.value) == (
        "the judge 'mine' has {model} in its command, and no model is set: give the judge a `model:`, or take the placeholder out"
    )


def test_a_placeholder_for_a_model_that_is_given_is_fine():
    check_installed("mine", Judge(command=[sys.executable, "{model}"], model="small"))


def test_the_backend_of_a_judge_runs_a_program_for_each_judgment():
    assert isinstance(backend_for(Judge(preset="claude")), CliBackend)


# --- a command --------------------------------------------------------------------------------------------------------------


def test_the_prompt_goes_in_on_the_standard_input_and_what_the_command_prints_is_the_answer():
    judge = python_judge("import sys; print(sys.stdin.read().upper())")

    reply = one(judge, "- starts with a dash\nand has two lines")

    assert reply == Reply("k", text="- STARTS WITH A DASH\nAND HAS TWO LINES")


def test_a_command_reports_no_model_no_tokens_and_no_cost():
    reply = one(python_judge("print('{}')"))

    assert (reply.model, reply.tokens_out, reply.cost_usd, reply.problem) == (None, None, None, None)


def test_the_model_is_put_where_the_command_has_its_placeholder():
    judge = Judge(command=[sys.executable, "-c", "import sys; print(sys.argv[1:])", "--model={model}", "{model}"], model="small")

    assert one(judge).text == "['--model=small', 'small']"


def test_a_command_runs_in_an_empty_directory_that_is_gone_afterwards(tmp_path):
    judge = python_judge("import os; print(os.getcwd()); print(os.listdir('.'))")

    lines = (one(judge).text or "").splitlines()

    assert lines[1] == "[]"
    assert not Path(lines[0]).exists()
    assert Path(lines[0]).name.startswith("mcph-judge-")


def test_a_command_gets_the_environment_of_mcph(monkeypatch):
    monkeypatch.setenv("A_SETTING_OF_THE_USER", "kept")

    assert one(python_judge("import os; print(os.environ['A_SETTING_OF_THE_USER'])")).text == "kept"


def test_a_command_that_prints_nothing_gives_an_empty_answer_and_not_none():
    assert one(python_judge("pass")) == Reply("k", text="")


def test_a_command_that_exits_with_an_error_says_so_with_the_end_of_what_it_wrote_to_its_standard_error():
    judge = python_judge("import sys; print('no key', file=sys.stderr); sys.exit(3)")

    reply = one(judge)

    assert reply.text is None
    assert reply.problem == "the command exited with 3 (the end of its standard error: no key)"


def test_only_the_end_of_a_long_standard_error_is_in_the_reason_and_the_cut_is_marked():
    judge = python_judge("import sys; print('start ' + 'a' * 1000 + ' THE END', file=sys.stderr); sys.exit(1)")

    problem = one(judge).problem or ""

    assert problem.startswith("the command exited with 1 (the end of its standard error: …aaaa")
    assert problem.endswith("aaaa THE END)")
    assert "start" not in problem
    assert len(problem) < STDERR_SHOWN + 70


def test_a_standard_error_of_exactly_the_length_shown_is_not_cut():
    judge = python_judge(f"import sys; print('b' * {STDERR_SHOWN}, file=sys.stderr); sys.exit(1)")

    assert (one(judge).problem or "").endswith(f"standard error: {'b' * STDERR_SHOWN})")


def test_the_lines_of_a_standard_error_are_one_line_in_the_reason():
    judge = python_judge("import sys; print('first\\n  second', file=sys.stderr); sys.exit(1)")

    assert (one(judge).problem or "").endswith("standard error: first second)")


def test_a_command_that_exits_with_an_error_and_wrote_nothing_has_only_the_exit_code():
    assert one(python_judge("import sys; sys.exit(2)")).problem == "the command exited with 2"


def test_a_command_that_does_not_finish_in_time_is_stopped_and_says_so():
    judge = python_judge("import time; time.sleep(60)", timeout=0.5)

    started = time.monotonic()
    reply = one(judge)

    assert reply.problem == "the command did not finish in 0.5 s and was stopped"
    assert reply.text is None
    assert time.monotonic() - started < 20


def test_a_command_that_cannot_be_started_says_so_and_is_not_an_error_of_mcph(tmp_path):
    judge = Judge(command=[str(tmp_path / "no-such-judge")])

    reply = one(judge)

    assert reply.problem == "the judge could not be started: No such file or directory"


def test_a_command_that_cannot_be_started_for_a_reason_without_a_message_still_says_which(monkeypatch):
    async def refuse(*args, **kwargs):
        raise OSError()

    monkeypatch.setattr("mcph.eval.judge_backend.run_command", refuse)

    assert one(python_judge("pass")).problem == "the judge could not be started: "


# --- several judgments ------------------------------------------------------------------------------------------------------


def test_the_replies_come_back_in_the_order_of_the_asks_whatever_order_they_finished_in(tmp_path):
    judge = python_judge(
        f"""
        import sys, time
        from pathlib import Path
        prompt = sys.stdin.read()
        finished = Path({str(tmp_path)!r})
        after = {{"slow": "medium", "medium": "fast", "fast": None}}[prompt]  # each ends after the one that has to be told before it
        deadline = time.monotonic() + 20
        while after and not (finished / after).exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        time.sleep(0.3)
        (finished / prompt).touch()
        print(prompt)
        """
    )

    replies, done = run(judge, Ask("1", "slow"), Ask("2", "medium"), Ask("3", "fast"))

    assert [reply.text for reply in replies] == ["slow", "medium", "fast"]
    assert [reply.key for reply in replies] == ["1", "2", "3"]
    assert [ask.key for ask, _ in done] == ["3", "2", "1"]  # what was done first is told first
    assert all(reply is replies[int(ask.key) - 1] for ask, reply in done)


def test_nothing_asked_is_nothing_answered():
    assert run(python_judge("pass")) == ([], [])


def test_a_failed_judgment_does_not_stop_the_others():
    judge = python_judge("import sys; sys.exit(1) if sys.stdin.read() == 'bad' else print('fine')")

    replies, _ = run(judge, Ask("1", "bad"), Ask("2", "good"))

    assert [reply.problem is None for reply in replies] == [False, True]
    assert replies[1].text == "fine"


def concurrent(tmp_path, *, concurrency: int, asks: int, wait_for_partner: bool) -> list[str]:
    """What each of ``asks`` judgments found when it was running: how many were running at that time."""
    running = tmp_path / "running"
    running.mkdir()
    judge = python_judge(
        f"""
        import os, time
        from pathlib import Path
        running = Path({str(running)!r})
        mine = running / f"{{os.getpid()}}.alive"
        mine.touch()


        def count(kind):
            return len(list(running.glob("*." + kind)))


        seen = count("alive")
        deadline = time.monotonic() + 10
        while {wait_for_partner} and seen < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
            seen = max(seen, count("alive"))
        (running / f"{{os.getpid()}}.looked").touch()
        while {wait_for_partner} and count("looked") < 2 and time.monotonic() < deadline:  # nobody leaves before both have looked
            time.sleep(0.02)
        time.sleep(0.2)
        seen = max(seen, count("alive"))
        mine.unlink()
        print(seen)
        """,
        concurrency=concurrency,
    )
    replies, _ = run(judge, *[Ask(str(number), "x") for number in range(asks)])
    return [reply.text or "" for reply in replies]


def test_no_more_judgments_run_at_once_than_the_concurrency_says(tmp_path):
    seen = concurrent(tmp_path, concurrency=1, asks=4, wait_for_partner=False)

    assert seen == ["1", "1", "1", "1"]


def test_as_many_judgments_as_the_concurrency_says_do_run_at_once(tmp_path):
    seen = concurrent(tmp_path, concurrency=2, asks=2, wait_for_partner=True)

    assert seen == ["2", "2"]  # each waited for the other: they were alive together, which the limit of 1 would not have allowed


def test_a_higher_concurrency_than_there_are_asks_is_no_problem(tmp_path):
    assert concurrent(tmp_path, concurrency=8, asks=2, wait_for_partner=False)


# --- claude -----------------------------------------------------------------------------------------------------------------

FAKE_CLAUDE = """
    import json, os, sys, time
    from pathlib import Path

    argv = sys.argv[1:]
    prompt = sys.stdin.read()
    Path(os.environ["JUDGE_LOG"]).write_text(json.dumps({"argv": argv, "prompt": prompt, "cwd": os.getcwd(), "files": os.listdir(".")}))
    mode = os.environ.get("JUDGE_MODE", "ok")


    def emit(event):
        print(json.dumps(event), flush=True)


    if "LEAK" in prompt:
        if mode == "leak-when-the-others-run":
            pids = Path(os.environ["JUDGE_PIDS"])
            while len(list(pids.iterdir())) < 2:
                time.sleep(0.02)
        emit({"type": "system", "subtype": "init", "model": "m", "tools": ["Bash", "StructuredOutput"], "mcp_servers": [{"name": "jira", "source": "user"}]})
        time.sleep(60)
    if "SLEEP" in prompt:
        (Path(os.environ["JUDGE_PIDS"]) / str(os.getpid())).touch()
        emit({"type": "system", "subtype": "init", "model": "m", "tools": ["StructuredOutput"], "mcp_servers": []})
        time.sleep(60)
    emit({"type": "system", "subtype": "init", "claude_code_version": "9.9.9", "model": "claude-sonnet-5-5", "tools": ["StructuredOutput"], "mcp_servers": []})
    result = {"type": "result", "subtype": "success", "is_error": False, "num_turns": 2, "total_cost_usd": 0.0123, "usage": {"output_tokens": 77}}
    if mode == "text":
        result["result"] = 'My answer: {"criteria": []}'
    elif mode == "no-result":
        sys.exit(0)
    elif mode == "error":
        result.update(subtype="error_max_turns", is_error=True, terminal_reason="max_turns")
        emit(result)
        sys.exit(1)
    else:
        result.update(result="", structured_output={"criteria": [{"id": "a", "evidence": "x", "verdict": "met"}]})
    emit(result)
"""


@pytest.fixture
def claude(tmp_path, monkeypatch):
    """A ``claude`` that comes first on the PATH, and the file where it logs how it was run."""
    program(tmp_path / "bin", "claude", FAKE_CLAUDE)
    on_the_path(monkeypatch, tmp_path / "bin")
    log = tmp_path / "claude-log.json"
    monkeypatch.setenv("JUDGE_LOG", str(log))
    return log


def test_claude_is_run_with_the_flags_of_the_sandbox_and_the_schema_and_no_mcp_config(claude):
    one(Judge(preset="claude", model="sonnet"))

    argv = json.loads(claude.read_text())["argv"]

    for flag in ("-p", "--verbose", "--restricted", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
        assert flag in argv
    assert "--mcp-config" not in argv
    assert argv[argv.index("--output-format") + 1] == "stream-json"
    assert json.loads(argv[argv.index("--json-schema") + 1]) == ANSWER_SCHEMA
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--permission-prompts") + 1] == "none"
    assert argv[argv.index("--max-turns") + 1] == "3"
    assert argv[argv.index("--max-budget-usd") + 1] == "0.5"
    assert argv[argv.index("--model") + 1] == "sonnet"


def test_claude_is_given_the_budget_of_the_judge_and_no_model_when_none_is_set(claude):
    one(Judge(preset="claude", max_budget_usd=0.25))

    argv = json.loads(claude.read_text())["argv"]

    assert argv[argv.index("--max-budget-usd") + 1] == "0.25"
    assert "--model" not in argv


def test_claude_gets_the_prompt_on_its_standard_input_in_an_empty_directory(claude):
    one(Judge(preset="claude"), "- the prompt\nof two lines")

    log = json.loads(claude.read_text())

    assert log["prompt"] == "- the prompt\nof two lines"
    assert log["files"] == []
    assert not Path(log["cwd"]).exists()


def test_the_answer_of_claude_is_its_structured_output_and_the_reply_says_what_it_used_and_which_model_it_was(claude):
    reply = one(Judge(preset="claude", model="sonnet"))

    assert reply.problem is None
    assert json.loads(reply.text or "") == {"criteria": [{"id": "a", "evidence": "x", "verdict": "met"}]}
    assert (reply.model, reply.tokens_out, reply.cost_usd) == ("claude-sonnet-5-5", 77, 0.0123)


def test_when_claude_gives_no_structured_output_the_text_of_its_result_is_the_answer(claude, monkeypatch):
    monkeypatch.setenv("JUDGE_MODE", "text")

    assert one(Judge(preset="claude")).text == 'My answer: {"criteria": []}'


def test_a_claude_that_ends_without_an_answer_says_why_and_what_it_cost(claude, monkeypatch):
    monkeypatch.setenv("JUDGE_MODE", "error")

    reply = one(Judge(preset="claude"))

    assert reply.problem == "the command exited with 1: claude ended without an answer (max_turns)"
    assert reply.text is None and reply.cost_usd == 0.0123


def test_a_claude_that_says_what_it_has_and_ends_without_a_result_gives_an_empty_answer(claude, monkeypatch):
    monkeypatch.setenv("JUDGE_MODE", "no-result")

    assert one(Judge(preset="claude")) == Reply("k", text="", model="claude-sonnet-5-5")


# --- HTTP and Batch backend tests --------------------------------------------------------------------------------------------


def test_backend_for_selects_expected_backend():
    from mcph.eval.judge_backend import BatchBackend, HttpDirectBackend

    assert isinstance(backend_for(Judge(preset="openai", model="gpt-4o")), HttpDirectBackend)
    assert isinstance(backend_for(Judge(preset="openai", model="gpt-4o", batch=True)), BatchBackend)
    assert isinstance(backend_for(Judge(preset="anthropic", model="sonnet")), HttpDirectBackend)
    assert isinstance(backend_for(Judge(preset="anthropic", model="sonnet", batch=True)), BatchBackend)
    assert isinstance(backend_for(Judge(preset="ollama", model="llama3.2")), HttpDirectBackend)
    assert isinstance(backend_for(Judge(preset="claude")), CliBackend)


def test_check_installed_for_http_presets(monkeypatch):
    # Missing model
    with pytest.raises(EvalError) as exc:
        check_installed("my-openai", Judge(preset="openai"))
    assert "has no model" in str(exc.value)

    # Missing API key on remote URL
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(EvalError) as exc:
        check_installed("my-openai", Judge(preset="openai", model="gpt-4o"))
    assert "needs an API key: set OPENAI_API_KEY" in str(exc.value)

    # Allowed for loopback URL without key
    check_installed("local", Judge(preset="openai", model="llama", url="http://localhost:11434/v1"))
    check_installed("ollama-judge", Judge(preset="ollama", model="llama3.2"))

    # Allowed with API key
    monkeypatch.setenv("OPENAI_KEY", "secret")
    check_installed("openai-judge", Judge(preset="openai", model="gpt-4o", api_key="${OPENAI_KEY}"))


@pytest.mark.anyio
async def test_http_direct_backend_run(monkeypatch):
    from mcph.eval.judge_backend import HttpDirectBackend

    answer = json.dumps({"criteria": [{"id": "c1", "verdict": "met", "evidence": "ok"}]})
    async def mock_ask(ask, model, url, api_key, timeout, transport=None):
        return Reply(ask.key, text=answer, model=model, tokens_out=42, cost_usd=0.001)

    monkeypatch.setattr("mcph.eval.http_judge.openai_direct_ask", mock_ask)
    monkeypatch.setattr("mcph.eval.http_judge.anthropic_direct_ask", mock_ask)

    # OpenAI direct
    judge = Judge(preset="openai", model="gpt-4o", url="http://localhost:11434/v1")
    backend = HttpDirectBackend(judge)

    done_records = []
    replies = await backend.run([Ask("a1", "prompt 1"), Ask("a2", "prompt 2")], lambda a, r: done_records.append((a, r)))

    assert len(replies) == 2
    assert len(done_records) == 2
    assert replies[0].text == answer
    assert replies[0].tokens_out == 42

    # Anthropic direct
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    judge_anthropic = Judge(preset="anthropic", model="claude-3-haiku-20240307", api_key="${ANTHROPIC_API_KEY}")
    backend_anthropic = HttpDirectBackend(judge_anthropic)
    replies_anthropic = await backend_anthropic.run([Ask("a3", "prompt 3")], lambda a, r: None)
    assert len(replies_anthropic) == 1
    assert replies_anthropic[0].key == "a3"


@pytest.mark.anyio
async def test_batch_backend_run(monkeypatch):
    from mcph.eval.judge_backend import BatchBackend
    from mcph.eval.http_judge import BatchStatus

    # Empty asks
    judge = Judge(preset="openai", model="gpt-4o-mini", batch=True)
    backend = BatchBackend(judge)
    assert await backend.run([], lambda a, r: None) == []

    async def mock_submit(asks, model, url, api_key, timeout, transport=None):
        return "batch-test-123"

    async def mock_poll(batch_id, url, api_key, timeout, transport=None):
        return BatchStatus(id=batch_id, status="completed", total=1, completed=1, output_file_id="file-out-123")

    async def mock_results(output_file_id, model, url, api_key, timeout, transport=None):
        return {"a1": Reply("a1", text='{"criteria": []}', model=model, tokens_out=20, cost_usd=0.0005)}

    monkeypatch.setattr("mcph.eval.http_judge.openai_batch_submit", mock_submit)
    monkeypatch.setattr("mcph.eval.http_judge.openai_batch_poll", mock_poll)
    monkeypatch.setattr("mcph.eval.http_judge.openai_batch_results", mock_results)

    done_records = []
    replies = await backend.run([Ask("a1", "prompt 1")], lambda a, r: done_records.append((a, r)))

    assert len(replies) == 1
    assert replies[0].key == "a1"
    assert replies[0].tokens_out == 20

    # Anthropic batch run
    async def mock_anthropic_submit(asks, model, url, api_key, timeout, transport=None):
        return "msgbatch_123"
    async def mock_anthropic_poll(batch_id, url, api_key, timeout, transport=None):
        return BatchStatus(id=batch_id, status="ended", total=1, completed=1)
    async def mock_anthropic_results(batch_id, model, url, api_key, timeout, transport=None):
        return {"a2": Reply("a2", text='{"criteria": []}', model=model, tokens_out=15, cost_usd=0.0002)}

    monkeypatch.setattr("mcph.eval.http_judge.anthropic_batch_submit", mock_anthropic_submit)
    monkeypatch.setattr("mcph.eval.http_judge.anthropic_batch_poll", mock_anthropic_poll)
    monkeypatch.setattr("mcph.eval.http_judge.anthropic_batch_results", mock_anthropic_results)

    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    anthropic_judge = Judge(preset="anthropic", model="claude-3-haiku-20240307", batch=True, api_key="${ANTHROPIC_API_KEY}")
    anthropic_backend = BatchBackend(anthropic_judge)
    ant_replies = await anthropic_backend.run([Ask("a2", "prompt 2")], lambda a, r: None)
    assert len(ant_replies) == 1
    assert ant_replies[0].key == "a2"

    # Mock asyncio.sleep so polling loops don't block
    async def fast_sleep(s):
        pass
    monkeypatch.setattr(asyncio, "sleep", fast_sleep)

    # Anthropic batch failure
    async def mock_anthropic_poll_failed(batch_id, url, api_key, timeout, transport=None):
        return BatchStatus(id=batch_id, status="cancelled", error_message="Canceled by user")
    monkeypatch.setattr("mcph.eval.http_judge.anthropic_batch_poll", mock_anthropic_poll_failed)
    with pytest.raises(EvalError, match="Anthropic batch msgbatch_123 cancelled"):
        await anthropic_backend.run([Ask("a2", "prompt 2")], lambda a, r: None)

    # OpenAI batch failure & timeout
    async def mock_openai_poll_failed(batch_id, url, api_key, timeout, transport=None):
        return BatchStatus(id=batch_id, status="failed", error_message="Internal error")
    monkeypatch.setattr("mcph.eval.http_judge.openai_batch_poll", mock_openai_poll_failed)
    with pytest.raises(EvalError, match="OpenAI batch batch-test-123 failed"):
        await backend.run([Ask("a1", "prompt 1")], lambda a, r: None)

    # Timeouts
    async def mock_poll_in_progress(batch_id, url, api_key, timeout, transport=None):
        return BatchStatus(id=batch_id, status="in_progress")
    monkeypatch.setattr("mcph.eval.http_judge.openai_batch_poll", mock_poll_in_progress)
    timeout_judge = Judge(preset="openai", model="gpt-4o-mini", batch=True, timeout=0.01)
    timeout_backend = BatchBackend(timeout_judge)
    with pytest.raises(EvalError, match="timed out"):
        await timeout_backend.run([Ask("a1", "prompt 1")], lambda a, r: None)

    monkeypatch.setattr("mcph.eval.http_judge.anthropic_batch_poll", mock_poll_in_progress)
    ant_timeout_judge = Judge(preset="anthropic", model="claude-3-haiku-20240307", batch=True, timeout=0.01, api_key="${ANTHROPIC_API_KEY}")
    ant_timeout_backend = BatchBackend(ant_timeout_judge)
    with pytest.raises(EvalError, match="timed out"):
        await ant_timeout_backend.run([Ask("a2", "prompt 2")], lambda a, r: None)





def test_a_claude_with_a_tool_or_a_server_breaks_its_sandbox_and_nothing_is_answered(claude):
    with pytest.raises(SandboxViolation) as caught:
        one(Judge(preset="claude"), "LEAK")

    assert "claude, as a judge, has MCP servers jira (user) and 1 tools (Bash)" in str(caught.value)


def test_the_judgments_that_are_running_are_stopped_when_one_of_them_breaks_the_sandbox(tmp_path, claude, monkeypatch):
    pids = tmp_path / "pids"
    pids.mkdir()
    monkeypatch.setenv("JUDGE_PIDS", str(pids))
    monkeypatch.setenv("JUDGE_MODE", "leak-when-the-others-run")  # it breaks the sandbox once the other two are running
    judge = Judge(preset="claude", concurrency=4, timeout=30)

    started = time.monotonic()
    with pytest.raises(SandboxViolation):
        run(judge, Ask("1", "SLEEP"), Ask("2", "LEAK"), Ask("3", "SLEEP"))

    assert time.monotonic() - started < 30
    sleepers = [int(path.name) for path in pids.iterdir()]
    assert len(sleepers) == 2
    assert all(gone(pid) for pid in sleepers)


# --- codex ------------------------------------------------------------------------------------------------------------------

FAKE_CODEX = """
    import json, os, sys, time
    from pathlib import Path

    argv = sys.argv[1:]
    prompt = sys.stdin.read()
    schema = Path(argv[argv.index("--output-schema") + 1])
    Path(os.environ["JUDGE_LOG"]).write_text(json.dumps({
        "argv": argv, "prompt": prompt, "cwd": os.getcwd(), "files": sorted(os.listdir(".")),
        "schema": json.loads(schema.read_text()), "schema_path": str(schema),
    }))
    mode = os.environ.get("JUDGE_MODE", "ok")


    def emit(event):
        print(json.dumps(event), flush=True)


    emit({"type": "thread.started", "thread_id": "t"})
    emit({"type": "turn.started"})
    emit({"type": "item.completed", "item": {"id": "item_1", "type": "reasoning", "text": "thinking"}})
    if mode == "shell":
        emit({"type": "item.started", "item": {"id": "item_2", "type": "command_execution", "command": "ls /"}})
        time.sleep(60)
    if mode == "fail":
        emit({"type": "turn.failed", "error": {"message": "not signed in"}})
        sys.exit(1)
    emit({"type": "item.completed", "item": {"id": "item_3", "type": "agent_message", "text": '{"criteria": []}'}})
    emit({"type": "turn.completed", "usage": {"input_tokens": 1200, "cached_input_tokens": 1000, "output_tokens": 30, "reasoning_output_tokens": 5}})
"""


@pytest.fixture
def codex(tmp_path, monkeypatch):
    """A ``codex`` that comes first on the PATH, and the file where it logs how it was run."""
    program(tmp_path / "bin", "codex", FAKE_CODEX)
    on_the_path(monkeypatch, tmp_path / "bin")
    log = tmp_path / "codex-log.json"
    monkeypatch.setenv("JUDGE_LOG", str(log))
    return log


def test_codex_is_run_with_the_sandbox_of_a_run_no_server_and_the_file_of_the_schema(codex):
    one(Judge(preset="codex", model="gpt-x"))

    log = json.loads(codex.read_text())
    argv = log["argv"]

    assert argv[:2] == ["exec", "--json"] and argv[-1] == "-"
    for flag in ("--ignore-user-config", "--ignore-rules", "--ephemeral", "--skip-git-repo-check"):
        assert flag in argv
    assert argv[argv.index("--sandbox") + 1] == "read-only"
    assert argv[argv.index("--model") + 1] == "gpt-x"
    assert not any(word.startswith("mcp_servers.") for word in argv)
    assert log["schema"] == ANSWER_SCHEMA


def test_codex_reads_the_schema_from_a_file_in_the_directory_of_the_judgment_that_is_gone_afterwards(codex):
    one(Judge(preset="codex"))

    log = json.loads(codex.read_text())

    assert log["files"] == ["answer.schema.json"]
    assert Path(log["schema_path"]).parent.resolve() == Path(log["cwd"]).resolve()
    assert not Path(log["cwd"]).exists()


def test_codex_has_no_model_flag_when_none_is_set(codex):
    one(Judge(preset="codex"))

    assert "--model" not in json.loads(codex.read_text())["argv"]


def test_the_answer_of_codex_is_its_last_message_and_the_reply_says_how_many_tokens_it_wrote(codex):
    reply = one(Judge(preset="codex"), "the prompt")

    assert json.loads(codex.read_text())["prompt"] == "the prompt"
    assert reply == Reply("k", text='{"criteria": []}', tokens_out=30)  # it says no cost, and no model


def test_a_codex_that_fails_says_why(codex, monkeypatch):
    monkeypatch.setenv("JUDGE_MODE", "fail")

    reply = one(Judge(preset="codex"))

    assert reply.problem == "the command exited with 1: codex ended without an answer (not signed in)"


def test_a_codex_that_does_anything_but_answer_breaks_its_sandbox(codex, monkeypatch):
    monkeypatch.setenv("JUDGE_MODE", "shell")

    with pytest.raises(SandboxViolation, match="codex, as a judge, ran a shell command"):
        one(Judge(preset="codex"))
