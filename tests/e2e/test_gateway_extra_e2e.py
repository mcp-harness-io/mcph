"""End-to-end tests: mcph in an installation without the ``gateway`` extra.

Without the extra FastMCP's server part is not installed, and the gateway is the only thing
that needs it. The environment of the tests has the extra, so these tests run mcph as a process
in which importing that part fails, the way it does in such an installation, and run commands.
"""

import os
import subprocess
import sys

import pytest
from proxy_clients import TIMEOUT

pytestmark = pytest.mark.e2e

# The modules of FastMCP's server part that the gateway imports.
BLOCKED = ("fastmcp.server.server", "fastmcp.server.context", "fastmcp.server.providers.proxy")
PRELUDE = f"import sys\nfor name in {BLOCKED!r}:\n    sys.modules[name] = None\n"  # a None entry: it cannot be imported
WITHOUT_THE_EXTRA = [sys.executable, "-c", PRELUDE + "from mcph.cli import app\napp()"]


def mcph_without_the_extra(project, tmp_path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [*WITHOUT_THE_EXTRA, "-c", str(project.config_path), *args],
        input=b"",
        capture_output=True,
        cwd=tmp_path,
        env=os.environ,
        timeout=TIMEOUT,
    )


def test_the_importing_of_the_server_part_really_fails_in_such_a_process(tmp_path):
    result = subprocess.run(
        [sys.executable, "-c", PRELUDE + "from fastmcp import FastMCP"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        timeout=TIMEOUT,
    )

    assert result.returncode != 0
    assert "FastMCP server support is not installed" in result.stderr  # what a base installation says


def test_everything_but_the_gateway_works_without_the_extra(project, tmp_path):
    project.write_config(project.demo_server("demo", tools="get_order,list_orders"))

    doctor = mcph_without_the_extra(project, tmp_path, "doctor", "run")
    proxied = mcph_without_the_extra(project, tmp_path, "proxy", "--server", "demo", "--trace-out", str(tmp_path / "t.jsonl"))
    version = mcph_without_the_extra(project, tmp_path, "--version")

    assert doctor.returncode == 0, doctor.stderr.decode()
    assert "All servers OK." in doctor.stdout.decode() and ", 2 tools" in doctor.stdout.decode()
    assert proxied.returncode == 0, proxied.stderr.decode()  # a stdio server, recorded as it is
    assert (tmp_path / "t.jsonl").exists()
    assert version.returncode == 0 and version.stdout.decode().startswith("mcph ")


@pytest.mark.parametrize("front", [[], ["--transport", "http", "--port", "0"]], ids=["stdio", "url"])
def test_the_gateway_without_the_extra_says_what_to_install_and_starts_nothing(project, tmp_path, front):
    pid_file = tmp_path / "demo.pid"
    project.write_config(project.demo_server("demo", pid_file=pid_file))

    result = mcph_without_the_extra(project, tmp_path, "proxy", "--gateway", "--trace-out", str(tmp_path / "t.jsonl"), *front)

    assert result.returncode == 2
    stderr = result.stderr.decode()
    assert "Error: --gateway needs FastMCP's server part, which cannot be loaded here" in stderr
    assert "pip install 'mcph[gateway]'" in stderr and "uvx --from 'mcph[gateway]' mcph ..." in stderr
    assert "Traceback" not in stderr
    assert not pid_file.exists()  # no server was started
    assert not (tmp_path / "t.jsonl").exists()  # no trace
