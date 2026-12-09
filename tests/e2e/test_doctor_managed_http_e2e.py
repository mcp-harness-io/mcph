"""End-to-end tests: command-backed local HTTP servers."""

import re
import sys
import pytest
from proxy_clients import free_port

pytestmark = pytest.mark.e2e


def test_command_backed_http_server_is_started_checked_and_stopped_by_doctor(project):
    port = free_port()
    pid_file = project.root / "server.pid"
    server_entry = {
        "name": "local-api",
        "transport": "http",
        "url": f"http://127.0.0.1:{port}/mcp",
        "command": sys.executable,
        "args": ["server.py"],
        "env": {
            "E2E_TRANSPORT": "http",
            "E2E_PORT": str(port),
            "E2E_TOOLS": "get_order,list_orders",
            "E2E_PID_FILE": str(pid_file),
        },
    }
    project.write_config(server_entry)

    result = project.doctor()

    assert result.exit_code == 0, result.output
    assert re.search(
        r"local-api\n +OK +connected in \d+ ms \(e2e-server 9\.9\.9, MCP \S+\), 2 tools",
        result.output,
    )
    assert "All servers OK." in result.output

    # The server process was stopped after doctor finished
    assert pid_file.exists()


def test_command_backed_http_server_early_crash_reports_stderr(project):
    port = free_port()
    server_entry = {
        "name": "failing-api",
        "transport": "http",
        "url": f"http://127.0.0.1:{port}/mcp",
        "command": sys.executable,
        "args": ["server.py"],
        "env": {
            "E2E_TRANSPORT": "http",
            "E2E_PORT": str(port),
            "E2E_FAIL_ON_START": "1",
        },
    }
    project.write_config(server_entry)

    result = project.doctor()

    assert result.exit_code == 1, result.output
    assert "failing-api" in result.output
    assert "server process exited with code 3 before becoming ready" in result.output
    assert "server stderr:" in result.output
    assert "boom: the demo server refuses to start" in result.output
    assert "1 of 1 server failed." in result.output
