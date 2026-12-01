"""The environment a stdio server is started with: ``${NAME}`` references and dotenv files."""

import os
import textwrap
from pathlib import Path

import pytest

from mcph.config import BearerAuthConfig, HttpServerConfig, StdioServerConfig
from mcph.environment import (
    EnvError,
    check_references,
    expand,
    file_variables,
    process_environment,
    read_env_file,
    reference_variables,
    server_environment,
    variables,
)


def server(env=None, env_file=()) -> StdioServerConfig:
    return StdioServerConfig(
        name="orders",
        transport="stdio",
        command="uv",
        env=env or {},
        env_file=list(env_file),
    )


def http_server(env_file=()) -> HttpServerConfig:
    return HttpServerConfig(
        name="docs",
        transport="http",
        url="http://localhost:8080/mcp",
        auth=BearerAuthConfig(type="bearer", token="${DOCS_TOKEN}"),
        env_file=list(env_file),
    )


def write(directory: Path, name: str, text: str) -> Path:
    path = directory / name
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    return path


def expanded(value: str, **environ: str) -> str:
    return expand(value, environ, where="env.KEY")


# --- ${NAME} in a value -----------------------------------------------------------------------


@pytest.mark.parametrize("value", ["", "plain", "no references: 5$ and pa$word", "trailing $"])
def test_text_without_references_is_left_alone(value):
    assert expanded(value) == value


def test_a_reference_is_replaced_by_the_variable():
    assert expanded("${API_KEY}", API_KEY="s3cret") == "s3cret"


def test_a_reference_can_sit_in_other_text_and_there_can_be_several():
    value = "Bearer ${TOKEN} for ${USER_NAME}@${HOST_NAME}:${PORT}${PORT}"

    result = expanded(value, TOKEN="t", USER_NAME="me", HOST_NAME="h", PORT="1")

    assert result == "Bearer t for me@h:11"


def test_an_empty_variable_is_still_set():
    assert expanded("a${EMPTY}b", EMPTY="") == "ab"


def test_names_are_case_sensitive():
    with pytest.raises(EnvError, match="environment variable API_KEY is not set"):
        expanded("${API_KEY}", api_key="x")


def test_two_dollars_are_one_dollar_and_never_start_a_reference():
    assert expanded("cost: $$5, $${NAME}, $$$$", NAME="x") == "cost: $5, ${NAME}, $$"


def test_what_a_variable_holds_is_not_expanded_again():
    assert expanded("${A}", A="${B}", B="boom") == "${B}"


def test_an_unset_variable_is_reported_by_name_and_by_the_entry_that_needs_it():
    with pytest.raises(EnvError) as excinfo:
        expand("x ${API_KEY} y", {}, where="env.TOKEN")

    assert str(excinfo.value) == "environment variable API_KEY is not set (needed by env.TOKEN)"


@pytest.mark.parametrize("value", ["${}", "${1A}", "${NAME", "a ${NA-ME} b", "${ NAME }", "${"])
def test_a_dollar_brace_that_is_no_reference_is_an_error(value):
    with pytest.raises(EnvError) as excinfo:
        expanded(value, NAME="x")

    assert str(excinfo.value) == (
        "env.KEY has a '${' that is not a variable reference like ${NAME} "
        "(write '$${' for a literal one)"
    )


def test_the_variables_a_value_refers_to_are_listed_in_order_once_each():
    assert variables("${B} then ${A}, ${B} again, ${C}") == ("B", "A", "C")


@pytest.mark.parametrize("value", ["", "plain", "$$ {NOT} $ ${", "$${ESCAPED}"])
def test_text_without_references_refers_to_no_variable(value):
    assert variables(value) == ()


def test_references_can_be_checked_without_looking_up_variables():
    check_references("${NOT_SET_ANYWHERE} and $$ and $", where="env.KEY")  # fine

    with pytest.raises(EnvError):
        check_references("${", where="env.KEY")


# --- a dotenv file ----------------------------------------------------------------------------


def test_a_dotenv_file_is_read_as_dotenv_files_are_written(tmp_path):
    path = write(
        tmp_path,
        ".env",
        """\
        # a comment
        PLAIN=abc
        export EXPORTED=yes
        QUOTED="two words"
        SINGLE='literal $HOME'
        EMPTY=
        NO_VALUE
        MULTI="line1
        line2"
        """,
    )

    assert read_env_file(path) == {
        "PLAIN": "abc",
        "EXPORTED": "yes",
        "QUOTED": "two words",
        "SINGLE": "literal $HOME",
        "EMPTY": "",
        "MULTI": "line1\nline2",
    }  # no NO_VALUE: a line without a value is ignored


def test_nothing_in_a_dotenv_file_is_expanded_not_even_the_shell(tmp_path, monkeypatch):
    monkeypatch.setenv("FROM_SHELL", "leaked")
    path = write(tmp_path, ".env", "A=${FROM_SHELL}\nB=${A}-x\n")

    assert read_env_file(path) == {"A": "${FROM_SHELL}", "B": "${A}-x"}


def test_a_line_that_cannot_be_read_is_skipped_and_the_rest_is_used(tmp_path):
    path = write(tmp_path, ".env", "GOOD=1\n!!! not a variable\nALSO=2\n")

    assert read_env_file(path) == {"GOOD": "1", "ALSO": "2"}


def test_a_file_that_is_not_there_is_reported_by_its_path(tmp_path):
    with pytest.raises(EnvError) as excinfo:
        read_env_file(tmp_path / "nope.env")

    assert str(excinfo.value) == f"env_file {tmp_path / 'nope.env'} does not exist"


def test_a_directory_is_not_a_file(tmp_path):
    with pytest.raises(EnvError) as excinfo:
        read_env_file(tmp_path)

    assert str(excinfo.value) == f"env_file {tmp_path} is not a file"


def test_a_file_that_is_not_text_is_reported(tmp_path):
    path = tmp_path / "binary.env"
    path.write_bytes(b"KEY=\xff\xfe\x00\n")

    with pytest.raises(EnvError) as excinfo:
        read_env_file(path)

    assert str(excinfo.value) == f"env_file {path} is not UTF-8 text"


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read any file")
def test_a_file_that_cannot_be_read_says_why_and_never_shows_its_content(tmp_path):
    path = write(tmp_path, ".env", "API_KEY=very-secret-value\n")
    path.chmod(0)

    with pytest.raises(EnvError) as excinfo:
        read_env_file(path)

    assert str(excinfo.value) == f"cannot read env_file {path}: Permission denied"
    assert "very-secret-value" not in str(excinfo.value)


# --- what a server gets -----------------------------------------------------------------------


def test_nothing_configured_adds_nothing(tmp_path):
    assert server_environment(server(), tmp_path, {"SECRET": "x"}) == {}


def test_env_values_are_literal_or_taken_from_the_environment(tmp_path):
    entry = server(env={"LOG_LEVEL": "WARNING", "API_KEY": "${API_KEY}", "DIR": "${HOME}/data"})

    result = server_environment(entry, tmp_path, {"API_KEY": "k", "HOME": "/home/me", "OTHER": "o"})

    assert result == {"LOG_LEVEL": "WARNING", "API_KEY": "k", "DIR": "/home/me/data"}


def test_the_rest_of_the_environment_is_not_passed_on(tmp_path):
    result = server_environment(server(env={"A": "1"}), tmp_path, {"AWS_SECRET": "x", "A": "no"})

    assert result == {"A": "1"}


def test_the_environment_of_this_process_is_the_default(tmp_path, monkeypatch):
    monkeypatch.setenv("MCPH_TEST_KEY", "from the process")

    result = server_environment(server(env={"KEY": "${MCPH_TEST_KEY}"}), tmp_path)

    assert result == {"KEY": "from the process"}


def test_the_variables_of_a_file_are_added(tmp_path):
    write(tmp_path, ".env", "API_KEY=from-file\nOTHER=2\n")

    result = server_environment(server(env={"LOG_LEVEL": "WARNING"}, env_file=[".env"]), tmp_path, {})

    assert result == {"LOG_LEVEL": "WARNING", "API_KEY": "from-file", "OTHER": "2"}


def test_an_env_entry_wins_over_the_same_variable_in_a_file(tmp_path):
    """As ``environment`` wins over ``env_file`` in Docker Compose."""
    write(tmp_path, ".env", "LOG_LEVEL=DEBUG\nOTHER=2\n")
    entry = server(env={"LOG_LEVEL": "WARNING", "API_KEY": "${API_KEY}"}, env_file=[".env"])

    result = server_environment(entry, tmp_path, {"API_KEY": "k"})

    assert result == {"LOG_LEVEL": "WARNING", "OTHER": "2", "API_KEY": "k"}


def test_the_environment_wins_over_the_file_for_a_reference_and_the_value_is_what_the_server_gets(tmp_path):
    """As the shell wins over ``.env`` for ``${...}`` in Docker Compose."""
    write(tmp_path, ".env", "API_KEY=stale\n")
    entry = server(env={"API_KEY": "${API_KEY}"}, env_file=[".env"])

    assert server_environment(entry, tmp_path, {"API_KEY": "fresh"}) == {"API_KEY": "fresh"}


def test_a_reference_that_only_the_file_can_satisfy_is_taken_from_the_file(tmp_path):
    write(tmp_path, ".env", "SECRET=from-file\n")
    entry = server(env={"API_KEY": "${SECRET}", "TWICE": "${SECRET}-${SECRET}"}, env_file=[".env"])

    result = server_environment(entry, tmp_path, {})

    assert result == {"SECRET": "from-file", "API_KEY": "from-file", "TWICE": "from-file-from-file"}


def test_a_file_variable_is_passed_on_as_it_is_the_environment_does_not_override_it(tmp_path):
    write(tmp_path, ".env", "OTHER=2\n")

    result = server_environment(server(env_file=[".env"]), tmp_path, {"OTHER": "from the shell"})

    assert result == {"OTHER": "2"}  # the environment is where references look, not what the server gets


def test_every_env_entry_is_evaluated_even_when_the_file_has_that_variable(tmp_path):
    write(tmp_path, ".env", "API_KEY=from-file\n")
    entry = server(env={"API_KEY": "${NOT_ANYWHERE}"}, env_file=[".env"])

    with pytest.raises(EnvError, match=r"environment variable NOT_ANYWHERE is not set, nor in \.env \(needed by env\.API_KEY\)"):
        server_environment(entry, tmp_path, {})


def test_a_variable_that_is_set_nowhere_says_where_it_was_looked_for(tmp_path):
    write(tmp_path, ".env", "API_KEY=from-file\n")
    entry = server(env={"API_KEY": "${API_KEY}", "TOKEN": "${TOKEN}"}, env_file=[".env"])

    with pytest.raises(EnvError, match=r"environment variable TOKEN is not set, nor in \.env \(needed by env\.TOKEN\)"):
        server_environment(entry, tmp_path, {})


def test_every_file_is_named_when_there_are_several(tmp_path):
    write(tmp_path, "base.env", "A=1\n")
    write(tmp_path, "local.env", "B=2\n")
    entry = server(env={"TOKEN": "${TOKEN}"}, env_file=["base.env", "local.env"])

    with pytest.raises(EnvError, match=r"is not set, nor in base\.env or local\.env \(needed by env\.TOKEN\)"):
        server_environment(entry, tmp_path, {})


def test_without_a_file_the_message_is_the_one_it_always_was(tmp_path):
    entry = server(env={"TOKEN": "${TOKEN}"})

    with pytest.raises(EnvError) as excinfo:
        server_environment(entry, tmp_path, {})

    assert str(excinfo.value) == "environment variable TOKEN is not set (needed by env.TOKEN)"


def test_a_later_file_wins_over_an_earlier_one(tmp_path):
    write(tmp_path, "base.env", "A=base\nB=base\n")
    write(tmp_path, "local.env", "B=local\nC=local\n")

    result = server_environment(server(env_file=["base.env", "local.env"]), tmp_path, {})

    assert result == {"A": "base", "B": "local", "C": "local"}


def test_relative_paths_are_relative_to_the_directory_of_the_config_not_to_where_mcph_runs(
    tmp_path, monkeypatch
):
    project = tmp_path / "project"
    (project / "config").mkdir(parents=True)
    write(project / "config", "server.env", "A=here\n")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    result = server_environment(server(env_file=["config/server.env"]), project, {})

    assert result == {"A": "here"}


def test_an_absolute_path_is_used_as_it_is(tmp_path):
    path = write(tmp_path, "abs.env", "A=absolute\n")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    assert server_environment(server(env_file=[str(path)]), elsewhere, {}) == {"A": "absolute"}


def test_a_path_can_start_with_the_home_directory(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    write(home, "orders.env", "A=from-home\n")
    monkeypatch.setenv("HOME", str(home))

    result = server_environment(server(env_file=["~/orders.env"]), tmp_path / "elsewhere", {})

    assert result == {"A": "from-home"}


def test_a_missing_file_is_reported_with_its_full_path(tmp_path):
    with pytest.raises(EnvError) as excinfo:
        server_environment(server(env_file=["missing.env"]), tmp_path, {})

    assert str(excinfo.value) == f"env_file {tmp_path / 'missing.env'} does not exist"


# --- what the references of an entry may refer to ---------------------------------------------------


def test_the_references_of_an_entry_without_files_refer_to_the_environment_only(tmp_path):
    assert reference_variables(http_server(), tmp_path, {"A": "1"}) == {"A": "1"}


def test_the_references_of_an_http_entry_refer_to_the_environment_and_then_to_its_files(tmp_path):
    write(tmp_path, ".env", "DOCS_TOKEN=from-file\nONLY_IN_FILE=f\n")

    sources = reference_variables(http_server(env_file=[".env"]), tmp_path, {"DOCS_TOKEN": "from-env", "ONLY_IN_ENV": "e"})

    assert sources["DOCS_TOKEN"] == "from-env"  # the environment wins
    assert sources["ONLY_IN_FILE"] == "f" and sources["ONLY_IN_ENV"] == "e"
    assert "NOWHERE" not in sources


def test_the_environment_of_this_process_is_what_references_refer_to_by_default(tmp_path, monkeypatch):
    write(tmp_path, ".env", "DOCS_TOKEN=from-file\n")
    monkeypatch.setenv("DOCS_TOKEN", "from the process")

    assert reference_variables(http_server(env_file=[".env"]), tmp_path)["DOCS_TOKEN"] == "from the process"


def test_a_file_of_an_http_entry_that_is_missing_is_reported_with_its_full_path(tmp_path):
    with pytest.raises(EnvError) as excinfo:
        reference_variables(http_server(env_file=["missing.env"]), tmp_path, {})

    assert str(excinfo.value) == f"env_file {tmp_path / 'missing.env'} does not exist"


def test_the_files_of_an_entry_are_read_relative_to_the_directory_of_the_config_and_a_later_file_wins(tmp_path):
    (tmp_path / "config").mkdir()
    write(tmp_path / "config", "base.env", "A=base\nB=base\n")
    write(tmp_path / "config", "local.env", "B=local\n")

    result = file_variables(http_server(env_file=["config/base.env", "config/local.env"]), tmp_path)

    assert result == {"A": "base", "B": "local"}


# --- the whole environment of a server that mcph starts -----------------------------------------


def test_the_whole_environment_is_the_minimal_one_plus_what_mcph_yaml_adds(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", "/home/me")
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "not for the server")
    write(tmp_path, ".env", "FROM_FILE=file\n")
    entry = server(env={"LITERAL": "1", "HOME": "/elsewhere"}, env_file=[".env"])

    result = process_environment(entry, tmp_path)

    assert result["PATH"] == "/usr/bin"  # the minimal environment of the SDK
    assert result["HOME"] == "/elsewhere"  # what mcph.yaml says wins over it
    assert (result["LITERAL"], result["FROM_FILE"]) == ("1", "file")
    assert "AWS_SECRET_ACCESS_KEY" not in result  # the rest of this process stays behind


def test_the_whole_environment_is_what_doctor_starts_a_server_with(tmp_path, monkeypatch):
    # doctor hands the SDK only what mcph.yaml adds; the SDK puts its minimal environment under it.
    from mcp.client.stdio import get_default_environment

    monkeypatch.setenv("MCPH_TEST_ADDED", "yes")
    entry = server(env={"ADDED": "${MCPH_TEST_ADDED}"})

    assert process_environment(entry, tmp_path) == {
        **get_default_environment(),
        **server_environment(entry, tmp_path),
    }
