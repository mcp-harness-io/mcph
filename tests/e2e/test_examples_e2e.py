"""End-to-end tests: ``mcph doctor run`` against the servers of ``examples/``.

The pages of the documentation show what mcph says about these servers, so this is what keeps them
true. The servers are the real ones, started from a copy of their folder in a temporary directory.
"""

import os
import re
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from proxy_clients import free_port
from typer.testing import CliRunner

from mcph.cli import app

pytestmark = pytest.mark.e2e

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


def copy_example(name: str, tmp_path: Path) -> Path:
    """A copy of an example, whose ``python`` is the one that runs the tests.

    The examples say ``command: python``, for the reader. Here ``python`` may not be on the PATH
    of the server, so the interpreter of the tests takes its place.
    """
    folder = tmp_path / name
    shutil.copytree(EXAMPLES / name, folder)
    config = folder / "mcph.yaml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace("command: python\n", f"command: {sys.executable}\n"), encoding="utf-8")
    return folder


def doctor(folder: Path):
    # Never from the folder of the example, to prove paths do not depend on the working directory.
    return CliRunner().invoke(app, ["-c", str(folder / "mcph.yaml"), "doctor", "run"])


def test_orders_server_starts_and_has_a_tool_that_is_not_snake_case(tmp_path):
    result = doctor(copy_example("orders-server", tmp_path))

    assert result.exit_code == 0, result.output
    assert re.search(r"OK +started in \d+ ms \(orders-server, MCP \S+\), 3 tools", result.output)
    assert "WARN   core.tool_name_snake_case: tool 'cancelOrder' is not snake_case (try 'cancel_order')" in result.output
    assert "All servers OK, 1 warning." in result.output


def test_orders_with_key_needs_the_variable_that_mcph_yaml_passes_on(tmp_path, monkeypatch):
    folder = copy_example("orders-with-key", tmp_path)
    monkeypatch.delenv("API_KEY", raising=False)

    missing = doctor(folder)

    assert missing.exit_code == 1, missing.output
    assert "ERROR  environment variable API_KEY is not set (needed by env.API_KEY)" in missing.output

    monkeypatch.setenv("API_KEY", "abc123")
    works = doctor(folder)

    assert works.exit_code == 0, works.output
    assert re.search(r"OK +started in \d+ ms \(orders-server, MCP \S+\), 3 tools", works.output)


def test_orders_with_key_gets_nothing_of_the_environment_that_mcph_yaml_does_not_name(tmp_path, monkeypatch):
    # The environment page: exporting the variable is not enough when mcph.yaml does not pass it on.
    folder = copy_example("orders-with-key", tmp_path)
    config = folder / "mcph.yaml"
    config.write_text(config.read_text(encoding="utf-8").split("    env:")[0], encoding="utf-8")
    monkeypatch.setenv("API_KEY", "abc123")

    result = doctor(folder)

    assert result.exit_code == 1, result.output
    assert "failed while starting the server" in result.output
    assert "KeyError: 'API_KEY'" in result.output


@contextmanager
def running(name: str, tmp_path: Path, **environment: str) -> Iterator[Path]:
    """The example ``name`` running on a free port; yields its folder (copied, its URL on that port)."""
    folder = copy_example(name, tmp_path)
    port = free_port()
    config = folder / "mcph.yaml"
    config.write_text(config.read_text(encoding="utf-8").replace(":8080/", f":{port}/"), encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "server.py"],
        cwd=folder,
        env={**os.environ, "PORT": str(port), **environment},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 60
        while True:
            assert process.poll() is None, f"the {name} example stopped"
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
                break
            except OSError:
                assert time.monotonic() < deadline, f"the {name} example did not start"
                time.sleep(0.1)
        yield folder
    finally:
        process.terminate()
        process.wait(timeout=10)


@pytest.fixture
def docs_server(tmp_path) -> Iterator[Path]:
    """The ``docs-server`` example running on a free port (token ``s3cret``); yields its folder."""
    with running("docs-server", tmp_path, DOCS_TOKEN="s3cret") as folder:
        yield folder


def test_docs_server_accepts_its_token_and_says_what_is_wrong_with_the_others(docs_server, monkeypatch):
    monkeypatch.setenv("DOCS_TOKEN", "s3cret")
    works = doctor(docs_server)

    assert works.exit_code == 0, works.output
    assert re.search(r"OK +connected in \d+ ms \(docs-server, MCP \S+\), 1 tool", works.output)
    assert "All servers OK." in works.output

    monkeypatch.setenv("DOCS_TOKEN", "nope")
    rejected = doctor(docs_server)

    assert rejected.exit_code == 1, rejected.output
    assert "ERROR  the server rejected the token in $DOCS_TOKEN (HTTP 401)" in rejected.output

    monkeypatch.delenv("DOCS_TOKEN")
    unset = doctor(docs_server)

    assert unset.exit_code == 1, unset.output
    assert "ERROR  environment variable DOCS_TOKEN is not set (needed by auth.token)" in unset.output

    config = docs_server / "mcph.yaml"
    without_auth = docs_server / "without-auth.yaml"
    without_auth.write_text(config.read_text(encoding="utf-8").split("    auth:")[0], encoding="utf-8")
    none = CliRunner().invoke(app, ["-c", str(without_auth), "doctor", "run"])

    assert none.exit_code == 1, none.output
    assert "ERROR  authentication required: the server answered 401" in none.output


def mcph(folder: Path, *args: str, config: str = "mcph.yaml"):
    return CliRunner().invoke(app, ["-c", str(folder / config), *args])


def test_oauth_server_asks_you_to_log_in_and_works_after_you_did(tmp_path, browser):
    with running("oauth-server", tmp_path) as folder:
        before = doctor(folder)

        assert before.exit_code == 1, before.output
        assert "ERROR  not logged in (run `mcph server auth login docs`)" in before.output
        assert "authorization server: http://127.0.0.1:" in before.output
        assert "scopes: api.read, api.write" in before.output
        for rule in ("oauth.metadata", "oauth.issuer", "oauth.pkce", "oauth.registration"):
            assert f"OK     {rule}\n" in before.output

        login = mcph(folder, "server", "auth", "login", "docs")

        assert login.exit_code == 0, login.output
        assert "Opening your browser. If it does not open, visit:" in login.output
        assert "scope=api.read+api.write" in browser[0]  # what the server announces, see the page
        assert re.search(r"Logged in to docs; the token expires in \d+ min\.", login.output)
        assert mcph(folder, "server", "auth", "status").output.strip() == (
            "docs  logged in; the token expires in 60 min; refresh token stored"
        )

        after = doctor(folder)

        assert after.exit_code == 0, after.output
        assert re.search(r"OK +connected in \d+ ms \(docs-server \S+, MCP \S+\), 2 tools", after.output)
        assert "SKIP   oauth.metadata, oauth.issuer, oauth.pkce, oauth.registration: not needed" in after.output

        assert mcph(folder, "server", "auth", "logout", "docs").output.strip() == "Logged out of docs."
        assert mcph(folder, "server", "auth", "status").output.strip() == "docs  not logged in"


def test_oauth_server_that_announces_its_issuer_wrongly_needs_the_option(tmp_path, browser):
    with running("oauth-server", tmp_path, ISSUER_WITHOUT_SLASH="1") as folder:
        warned = doctor(folder)

        assert "WARN   oauth.issuer: the resource announces its authorization server as http://127.0.0.1:" in warned.output
        assert "differ only by a trailing slash" in warned.output
        assert "set `ignore_issuer_trailing_slash: true` under `auth`" in warned.output

        refused = mcph(folder, "server", "auth", "login", "docs")

        assert refused.exit_code == 1, refused.output
        assert "Authorization server metadata issuer mismatch" in refused.output

        config = folder / "mcph.yaml"
        tolerant = folder / "tolerant.yaml"
        tolerant.write_text(
            config.read_text(encoding="utf-8").replace("type: oauth\n", "type: oauth\n      ignore_issuer_trailing_slash: true\n"),
            encoding="utf-8",
        )
        accepted = mcph(folder, "server", "auth", "login", "docs", config="tolerant.yaml")

        assert accepted.exit_code == 0, accepted.output
        assert "Logged in to docs" in accepted.output
