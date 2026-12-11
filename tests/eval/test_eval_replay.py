"""Testing offline trace replay runner: trace resolution, replay execution, and path expansion."""

from pathlib import Path

import pytest

from mcph.eval import EvalError, Runner, Task
from mcph.eval.config import SuiteConfig
from mcph.eval.replay import expand_trace_paths, replay_task, resolve_trace_path
from mcph.trace import Message, SessionEnd, SessionStart, Upstream
from mcph.trace.storage import TraceWriter

GOLDEN = Path(__file__).parent.parent / "trace" / "golden"
GATEWAY = GOLDEN / "session_gateway.jsonl"
BASIC = GOLDEN / "session_basic.jsonl"


def create_trace(path: Path, session_id: str = "sess-1") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with TraceWriter(path, proxy_mode="reserialized", upstream=Upstream(transport="stdio", name="orders"), session_id=session_id) as writer:
        writer.message("client_to_server", '{"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}')
        writer.end()
    return path


# --- resolve_trace_path ------------------------------------------------------------------------------------------------


def test_resolve_trace_path_from_task_explicit_file(tmp_path):
    trace_file = create_trace(tmp_path / "cancel.jsonl")
    task = Task(id="cancel-order", trace=str(trace_file))

    found = resolve_trace_path(task, None, None, tmp_path)
    assert found == trace_file


def test_resolve_trace_path_from_task_relative_file(tmp_path):
    trace_file = create_trace(tmp_path / "my-traces" / "cancel.jsonl")
    task = Task(id="cancel-order", trace="my-traces/cancel.jsonl")

    found = resolve_trace_path(task, None, None, tmp_path)
    assert found == trace_file


def test_resolve_trace_path_with_task_placeholder(tmp_path):
    traces_dir = tmp_path / "traces"
    traces_dir.mkdir()
    trace_file = create_trace(traces_dir / "cancel-order.jsonl")
    task = Task(id="cancel-order")
    suite_entry = SuiteConfig(name="suite", path="suite.yaml", trace="traces/{task}.jsonl")

    found = resolve_trace_path(task, None, suite_entry, tmp_path)
    assert found == trace_file


def test_resolve_trace_path_from_directory_exact_match(tmp_path):
    traces_dir = tmp_path / "golden"
    traces_dir.mkdir()
    trace_file = create_trace(traces_dir / "track-order.jsonl")
    task = Task(id="track-order")
    suite_entry = SuiteConfig(name="suite", path="suite.yaml", trace="golden")

    found = resolve_trace_path(task, None, suite_entry, tmp_path)
    assert found == trace_file


def test_resolve_trace_path_from_directory_repetition_match(tmp_path):
    traces_dir = tmp_path / "golden"
    traces_dir.mkdir()
    trace_r1 = create_trace(traces_dir / "order-r1.jsonl", session_id="r1")
    trace_r2 = create_trace(traces_dir / "order-r2.jsonl", session_id="r2")
    task = Task(id="order")
    runner = Runner(preset="replay", trace="golden")

    found_r1 = resolve_trace_path(task, runner, None, tmp_path, repetition=1)
    found_r2 = resolve_trace_path(task, runner, None, tmp_path, repetition=2)

    assert found_r1 == trace_r1
    assert found_r2 == trace_r2


def test_resolve_trace_path_from_directory_prefix_match(tmp_path):
    traces_dir = tmp_path / "golden"
    traces_dir.mkdir()
    trace_file = create_trace(traces_dir / "cancel-order-20261211.jsonl")
    task = Task(id="cancel-order")
    suite_entry = SuiteConfig(name="suite", path="suite.yaml", trace="golden")

    found = resolve_trace_path(task, None, suite_entry, tmp_path)
    assert found == trace_file


def test_resolve_trace_path_from_directory_substring_match(tmp_path):
    traces_dir = tmp_path / "golden"
    traces_dir.mkdir()
    trace_file = create_trace(traces_dir / "recorded_cancel-order_trace.jsonl")
    task = Task(id="cancel-order")
    suite_entry = SuiteConfig(name="suite", path="suite.yaml", trace="golden")

    found = resolve_trace_path(task, None, suite_entry, tmp_path)
    assert found == trace_file


def test_resolve_trace_path_default_mcph_traces(tmp_path):
    traces_dir = tmp_path / ".mcph" / "traces"
    traces_dir.mkdir(parents=True)
    trace_file = create_trace(traces_dir / "get-order.jsonl")
    task = Task(id="get-order")

    found = resolve_trace_path(task, None, None, tmp_path)
    assert found == trace_file


def test_resolve_trace_path_missing_file_error(tmp_path):
    task = Task(id="order", trace="nonexistent.jsonl")
    with pytest.raises(EvalError, match=r"trace file not found.*nonexistent.jsonl"):
        resolve_trace_path(task, None, None, tmp_path)


def test_resolve_trace_path_missing_dir_error(tmp_path):
    task = Task(id="order")
    suite_entry = SuiteConfig(name="suite", path="suite.yaml", trace="nonexistent_dir/")
    with pytest.raises(EvalError, match=r"trace directory not found.*nonexistent_dir"):
        resolve_trace_path(task, None, suite_entry, tmp_path)


def test_resolve_trace_path_no_match_in_directory(tmp_path):
    traces_dir = tmp_path / "golden"
    traces_dir.mkdir()
    create_trace(traces_dir / "other-task.jsonl")
    task = Task(id="my-task")
    suite_entry = SuiteConfig(name="suite", path="suite.yaml", trace="golden")

    with pytest.raises(EvalError, match=r"no trace file found for task 'my-task' in "):
        resolve_trace_path(task, None, suite_entry, tmp_path)


# --- replay_task -------------------------------------------------------------------------------------------------------


def test_replay_task_creates_subject_and_run_record():
    task = Task(id="gateway-test", prompt="test prompt")
    subject, path_str = replay_task(task, GATEWAY)

    assert path_str == str(GATEWAY)
    assert subject.analysis.complete is True
    assert len(subject.analysis.calls) > 0
    assert subject.run is not None
    assert subject.run.prompt == "test prompt"
    assert subject.run.command == ("replay", str(GATEWAY))
    assert subject.run.exit_code == 0
    assert subject.run.agent == {"preset": "replay", "trace": str(GATEWAY)}
    assert subject.run.duration_ms > 0


def test_replay_task_corrupt_trace_raises_eval_error(tmp_path):
    corrupt = tmp_path / "corrupt.jsonl"
    corrupt.write_text("invalid json\n")
    task = Task(id="corrupt")

    with pytest.raises(EvalError):
        replay_task(task, corrupt)


# --- expand_trace_paths -----------------------------------------------------------------------------------------------


def test_expand_trace_paths_files_and_directories(tmp_path):
    traces_dir = tmp_path / "traces"
    traces_dir.mkdir()
    t1 = create_trace(traces_dir / "t1.jsonl")
    t2 = create_trace(traces_dir / "t2.jsonl")
    standalone = create_trace(tmp_path / "standalone.jsonl")

    expanded = expand_trace_paths([traces_dir, standalone])
    assert expanded == [t1, t2, standalone]


def test_expand_trace_paths_empty_directory_raises_eval_error(tmp_path):
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()

    with pytest.raises(EvalError, match=r"no \.jsonl trace files found in directory"):
        expand_trace_paths([empty_dir])
