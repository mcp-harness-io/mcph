"""End-to-end tests: ``mcph doctor`` sending bearer tokens to a protected server."""

import re

import pytest

pytestmark = pytest.mark.e2e

SECRET = "e2e-secret-token"  # valid, scope api.read
WRITER = "e2e-writer-token"  # valid, scopes api.read and api.write
VARIABLE = "E2E_TOKEN"


def check(project, url, monkeypatch, token, *args):
    """Run doctor against ``url`` with ``token`` in the environment variable."""
    if token is None:
        monkeypatch.delenv(VARIABLE, raising=False)
    else:
        monkeypatch.setenv(VARIABLE, token)
    project.write_config(project.http_entry("docs", url, token_variable=VARIABLE))
    return project.doctor(*args)


def test_a_valid_token_lets_doctor_in(project, start_http_server, monkeypatch):
    url = start_http_server(auth=1)

    result = check(project, url, monkeypatch, SECRET)

    assert result.exit_code == 0, result.output
    assert re.search(r"docs\n +OK +connected in \d+ ms \(e2e-server .*, 2 tools", result.output)
    assert SECRET not in result.output


def test_a_wrong_token_is_reported_as_rejected(project, start_http_server, monkeypatch):
    url = start_http_server(auth=1)

    result = check(project, url, monkeypatch, "not-a-valid-token")

    assert result.exit_code == 1, result.output
    assert f"ERROR  the server rejected the token in ${VARIABLE} (HTTP 401)" in result.output
    assert "error: invalid_token" in result.output
    assert "server says: " in result.output
    assert re.search(r"authorization server: http://127\.0\.0\.1:\d+/", result.output)
    assert "not-a-valid-token" not in result.output


def test_a_token_without_the_required_scope_says_which_scope_is_needed(
    project, start_http_server, monkeypatch
):
    url = start_http_server(auth=1, required_scopes="api.write")

    result = check(project, url, monkeypatch, SECRET)

    assert result.exit_code == 1, result.output
    assert f"the server rejected the token in ${VARIABLE}" in result.output
    assert "scope the server asks for: api.write" in result.output
    assert SECRET not in result.output


def test_a_token_with_the_required_scope_is_accepted(
    project, start_http_server, monkeypatch
):
    url = start_http_server(auth=1, required_scopes="api.write")

    result = check(project, url, monkeypatch, WRITER)

    assert result.exit_code == 0, result.output
    assert "All servers OK." in result.output


def test_a_missing_variable_is_reported_and_the_other_servers_are_still_checked(
    project, start_http_server, monkeypatch
):
    url = start_http_server(auth=1)
    monkeypatch.delenv(VARIABLE, raising=False)
    project.write_config(
        project.http_entry("docs", url, token_variable=VARIABLE), project.demo_server("local")
    )

    result = project.doctor()

    assert result.exit_code == 1, result.output
    assert (
        f"ERROR  environment variable {VARIABLE} is not set (needed by auth.token)"
    ) in result.output
    assert re.search(r"local\n +OK +started in", result.output)
    assert "1 of 2 servers failed." in result.output


def test_an_empty_variable_is_reported(project, start_http_server, monkeypatch):
    url = start_http_server(auth=1)

    result = check(project, url, monkeypatch, "  ")

    assert result.exit_code == 1, result.output
    assert f"ERROR  auth.token is empty (${VARIABLE} is empty)" in result.output


def test_a_token_can_be_put_together_from_a_variable_and_text(
    project, start_http_server, monkeypatch
):
    url = start_http_server(auth=1)
    monkeypatch.setenv("E2E_TOKEN_START", "e2e")  # the server's token is e2e-secret-token
    entry = project.http_entry("docs", url)
    entry["auth"] = {"type": "bearer", "token": "${E2E_TOKEN_START}-secret-token"}
    project.write_config(entry)

    result = project.doctor()

    assert result.exit_code == 0, result.output
    assert "All servers OK." in result.output
    assert SECRET not in result.output


def test_a_token_written_into_the_config_is_refused_before_anything_is_sent(
    project, start_http_server
):
    url = start_http_server(auth=1)
    entry = project.http_entry("docs", url)
    entry["auth"] = {"type": "bearer", "token": SECRET}
    project.write_config(entry)

    result = project.doctor()

    assert result.exit_code == 2, result.output
    assert "servers[0].auth.token: the token must come from an environment variable" in result.output
    assert "would end up in Git" in result.output


def test_the_old_token_env_key_says_what_to_write_instead(project, start_http_server):
    url = start_http_server(auth=1)
    entry = project.http_entry("docs", url)
    entry["auth"] = {"type": "bearer", "token_env": VARIABLE}
    project.write_config(entry)

    result = project.doctor()

    assert result.exit_code == 2, result.output
    assert (
        f"`token_env` was replaced by `token`: write `token: ${{{VARIABLE}}}` instead"
    ) in result.output


def test_a_token_is_harmless_for_a_server_that_does_not_need_one(
    project, start_http_server, monkeypatch
):
    url = start_http_server()

    result = check(project, url, monkeypatch, SECRET)

    assert result.exit_code == 0, result.output


def test_the_token_never_shows_up_when_the_connection_fails(
    project, closed_port_url, monkeypatch
):
    result = check(project, closed_port_url, monkeypatch, SECRET)

    assert result.exit_code == 1, result.output
    assert "failed while connecting to" in result.output
    assert SECRET not in result.output


def test_without_auth_the_message_suggests_adding_auth(project, start_http_server):
    url = start_http_server(auth=1)
    project.write_config(project.http_entry("docs", url))

    result = project.doctor()

    assert result.exit_code == 1, result.output
    assert (
        "authentication required: the server answered 401 "
        "(add `auth` to this server in mcph.yaml)"
    ) in result.output


# --- the token in the env_file of the server -------------------------------------------------------------


def check_with_env_file(project, url, monkeypatch, *, in_file, in_environment=None):
    """Run doctor against ``url`` with the token in ``.env`` of the server, and perhaps in the environment too."""
    if in_environment is None:
        monkeypatch.delenv(VARIABLE, raising=False)
    else:
        monkeypatch.setenv(VARIABLE, in_environment)
    (project.root / ".env").write_text(f"{VARIABLE}={in_file}\n")
    entry = project.http_entry("docs", url, token_variable=VARIABLE)
    entry["env_file"] = ".env"
    project.write_config(entry)
    return project.doctor()


def test_a_token_that_is_only_in_the_env_file_of_the_server_lets_doctor_in(project, start_http_server, monkeypatch):
    url = start_http_server(auth=1)

    result = check_with_env_file(project, url, monkeypatch, in_file=SECRET)

    assert result.exit_code == 0, result.output
    assert re.search(r"docs\n +OK +connected in \d+ ms", result.output)
    assert SECRET not in result.output


def test_the_environment_wins_over_the_env_file_a_stale_file_does_not_hide_a_new_token(
    project, start_http_server, monkeypatch
):
    url = start_http_server(auth=1)

    result = check_with_env_file(project, url, monkeypatch, in_file="stale-token", in_environment=SECRET)

    assert result.exit_code == 0, result.output
    assert "stale-token" not in result.output


def test_the_environment_wins_over_the_env_file_even_when_it_is_the_environment_that_is_wrong(
    project, start_http_server, monkeypatch
):
    url = start_http_server(auth=1)

    result = check_with_env_file(project, url, monkeypatch, in_file=SECRET, in_environment="not-a-valid-token")

    assert result.exit_code == 1, result.output
    assert f"ERROR  the server rejected the token in ${VARIABLE} (HTTP 401)" in result.output
    assert "not-a-valid-token" not in result.output


def test_a_token_that_is_nowhere_says_where_it_was_looked_for(project, start_http_server, monkeypatch):
    url = start_http_server(auth=1)
    monkeypatch.delenv(VARIABLE, raising=False)
    (project.root / ".env").write_text("SOMETHING_ELSE=1\n")
    entry = project.http_entry("docs", url, token_variable=VARIABLE)
    entry["env_file"] = ".env"
    project.write_config(entry)

    result = project.doctor()

    assert result.exit_code == 1, result.output
    assert f"environment variable {VARIABLE} is not set, nor in .env (needed by auth.token)" in result.output
