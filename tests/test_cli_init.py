import re

import pytest
from typer.testing import CliRunner

from mcph.cli import app
from mcph.config import load_config

runner = CliRunner()

ANSI = re.compile(r"\x1b\[[0-9;]*m")
NEXT = "Edit the server entries, then run `mcph doctor run`."


def plain(text: str) -> str:
    return ANSI.sub("", text)


def test_init_writes_a_starter_config_into_the_current_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["init"])

    assert result.exit_code == 0, result.output
    path = (tmp_path / "mcph.yaml").resolve()
    assert result.output.splitlines() == [f"Created {path}", NEXT]
    config = load_config(path)
    assert config.extends == ["builtin:core"]
    assert [server.name for server in config.servers] == ["my-server"]


def test_init_creates_the_directory_it_is_given(tmp_path):
    target = tmp_path / "new project" / "api"

    result = runner.invoke(app, ["init", str(target)])

    assert result.exit_code == 0, result.output
    assert (target / "mcph.yaml").is_file()
    assert result.output.startswith(f"Created {target.resolve() / 'mcph.yaml'}")


def test_an_existing_config_is_kept_and_init_says_so(tmp_path):
    (tmp_path / "mcph.yaml").write_text("mine\n")

    result = runner.invoke(app, ["init", str(tmp_path)])

    assert result.exit_code == 1
    assert "already exists; nothing was written (use --force to overwrite it)" in plain(
        result.output
    )
    assert (tmp_path / "mcph.yaml").read_text() == "mine\n"


def test_force_overwrites_and_says_so(tmp_path):
    (tmp_path / "mcph.yaml").write_text("mine\n")

    result = runner.invoke(app, ["init", str(tmp_path), "--force"])

    assert result.exit_code == 0, result.output
    assert result.output.startswith("Overwrote ")
    assert load_config(tmp_path / "mcph.yaml").extends == ["builtin:core"]


def test_the_oauth_template_says_how_to_sign_in(tmp_path):
    result = runner.invoke(app, ["init", str(tmp_path), "--template", "oauth"])

    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[1] == (
        "Edit the server entry, sign in with `mcph server auth login docs`, then run `mcph doctor run`."
    )
    [server] = load_config(tmp_path / "mcph.yaml").servers
    assert server.transport == "http" and server.auth.type == "oauth"


def test_the_multi_server_template_has_a_stdio_and_an_http_server(tmp_path):
    result = runner.invoke(app, ["init", str(tmp_path), "--template", "multi-server"])

    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[1] == NEXT
    config = load_config(tmp_path / "mcph.yaml")
    assert [(s.name, s.transport) for s in config.servers] == [
        ("my-server", "stdio"),
        ("docs", "http"),
    ]


def test_server_cmd_becomes_the_command_and_arguments_of_the_server(tmp_path):
    result = runner.invoke(
        app, ["init", str(tmp_path), "--server-cmd", "python -m my_server --name 'two words'"]
    )

    assert result.exit_code == 0, result.output
    [server] = load_config(tmp_path / "mcph.yaml").servers
    assert (server.command, server.args) == ("python", ["-m", "my_server", "--name", "two words"])


def test_extend_replaces_the_default_packs_and_can_be_repeated(tmp_path):
    result = runner.invoke(
        app, ["init", str(tmp_path), "--extend", "./packs/team", "--extend", "builtin:core"]
    )

    assert result.exit_code == 0, result.output
    assert load_config(tmp_path / "mcph.yaml").extends == ["./packs/team", "builtin:core"]


def test_a_pack_that_does_not_exist_yet_can_be_named(tmp_path):
    result = runner.invoke(app, ["init", str(tmp_path), "--extend", "./packs/not-yet"])

    assert result.exit_code == 0, result.output  # packs are not resolved by init


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (["--server-cmd", ""], "--server-cmd must not be empty"),
        (["--server-cmd", 'python "x'], "cannot read --server-cmd"),
        (["--template", "oauth", "--server-cmd", "a b"], "needs a template with a stdio server"),
        (["--extend", ""], "that would not be a valid config"),
        (["--extend", "./a", "--extend", "./a"], "is listed twice"),
    ],
)
def test_bad_input_is_an_error_and_nothing_is_written(tmp_path, options, message):
    target = tmp_path / "project"

    result = runner.invoke(app, ["init", str(target), *options])

    assert result.exit_code == 1
    assert message in plain(result.output)
    assert not target.exists()


def test_a_directory_argument_that_is_a_file_is_an_error(tmp_path):
    (tmp_path / "file").write_text("x")

    result = runner.invoke(app, ["init", str(tmp_path / "file")])

    assert result.exit_code == 1
    assert "is not a directory" in plain(result.output)


def test_the_global_config_option_does_not_apply_and_is_not_silently_ignored(tmp_path):
    result = runner.invoke(app, ["-c", str(tmp_path / "other.yaml"), "init", str(tmp_path / "p")])

    assert result.exit_code == 2
    assert "init writes mcph.yaml into DIRECTORY, so -c does not apply" in plain(result.output)
    assert not (tmp_path / "p").exists()


def test_an_unknown_template_is_a_usage_error(tmp_path):
    result = runner.invoke(app, ["init", str(tmp_path), "--template", "huge"])

    assert result.exit_code == 2
    assert "minimal" in plain(result.output) and "multi-server" in plain(result.output)


def test_the_new_project_works_with_the_other_commands(tmp_path, core_pack):
    runner.invoke(app, ["init", str(tmp_path)])

    listed = runner.invoke(app, ["-c", str(tmp_path / "mcph.yaml"), "pack", "list"])
    rules = runner.invoke(app, ["-c", str(tmp_path / "mcph.yaml"), "doctor", "rules"])

    assert listed.exit_code == 0 and f"core {core_pack.manifest.version} (builtin:core)" in listed.output
    assert rules.exit_code == 0 and "core.tool_name_snake_case" in rules.output


def test_init_is_in_the_help():
    result = runner.invoke(app, ["--help"])

    assert "init" in plain(result.output)
