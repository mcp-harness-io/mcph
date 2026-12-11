"""What the end-to-end tests of ``mcph eval`` share: the small agent and the stand-ins for ``claude`` and ``codex``, and the
way a suite is written and an ``mcph.yaml`` is made for it."""

import json
import os
import sys
import time
from pathlib import Path

import yaml

HERE = Path(__file__).parent
FAKE_AGENT = HERE / "fake_agent.py"
FAKE_CLAUDE = HERE / "fake_claude.py"
FAKE_CODEX = HERE / "fake_codex.py"
PROGRAM = Path(sys.executable).name
"""What the report calls the agent: the name of the interpreter that runs the small one (``python``, ``python3``...)."""
SUITE = "order-tracking"
"""The name of the suite that most of the tests run."""


def write_suite(project, name: str = SUITE, **suite) -> str:
    """Write the file of a suite, ``suites/<name>.yaml``, and give its name (the entry is up to ``configure``)."""
    path = project.root / "suites" / f"{name}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(suite))
    return name


def agent(*extra: str, timeout: float = 90) -> dict:
    """A runner that runs the small agent with the file that tells it how to start the server."""
    return {"command": [sys.executable, str(FAKE_AGENT), "{mcp_config}", *extra], "timeout": timeout}


def entry(runners: dict, name: str = SUITE, **options) -> dict:
    """The entry of a suite in ``eval.suites``: its name, the path of its file, and how it is run."""
    return {"name": name, "path": f"suites/{name}.yaml", "runners": runners, **options}


def configure(project, *, runners: dict, servers: list | None = None, name: str = SUITE, **options) -> None:
    """Write ``mcph.yaml``: the demo server (as ``orders``, unless there are others) and one suite."""
    project.write_config(*(servers or [project.demo_server("orders")]), suites=[entry(runners, name, **options)])


def two_servers(project) -> list:
    return [project.demo_server("orders"), project.demo_server("billing", tools="pay")]


def task(task_id: str = "lookup", **fields) -> dict:
    prompt = fields.pop("prompt", "Where is order 1042?")
    repeat = fields.pop("repeat", None)
    pass_rate = fields.pop("pass_rate", None)
    checks = fields.pop("checks", None)
    if checks is None:
        checks_list = []
        for k, v in list(fields.items()):
            checks_list.append({k: v})
        checks = checks_list
    res = {"id": task_id, "prompt": prompt}
    if repeat is not None:
        res["repeat"] = repeat
    if pass_rate is not None:
        res["pass_rate"] = pass_rate
    if checks:
        res["checks"] = checks
    return res



def traces(project) -> list[Path]:
    return sorted((project.root / ".mcph" / "traces").glob("*.jsonl"))


def report_of(project, *args: str):
    """Run ``mcph eval run`` with ``--report``, and give the result and what the report says."""
    report = project.root / "report.json"
    result = project.mcph("eval", "run", *args, "--report", str(report))
    return result, json.loads(report.read_text()) if report.exists() else None


def gone(pid: int, seconds: float = 8.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


RUBRIC = {
    "threshold": 0.7,
    "criteria": [{"id": "grounded", "weight": 4, "required": True, "question": "Is every statement stated by a tool result?"}],
}
