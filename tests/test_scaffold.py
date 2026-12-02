import pytest
import yaml

from mcph.config import Config, HttpServerConfig, StdioServerConfig, load_config
from mcph.extensions import load_extensions
from mcph.scaffold import ScaffoldError, Template, render_config, write_config


def parsed(text: str) -> Config:
    return Config.model_validate(yaml.safe_load(text))


# --- the templates ----------------------------------------------------------------------------


@pytest.mark.parametrize("template", list(Template))
def test_every_template_is_a_valid_config_that_extends_the_core_pack(template):
    config = parsed(render_config(template))

    assert config.extends == ["builtin:core"]
    assert config.servers


def test_the_minimal_template_has_one_stdio_server_that_starts_src_server_py():
    [server] = parsed(render_config(Template.MINIMAL)).servers

    assert isinstance(server, StdioServerConfig)
    assert (server.name, server.command, server.args) == (
        "my-server",
        "uv",
        ["run", "python", "src/server.py"],
    )


def test_the_multi_server_template_adds_an_http_server_with_a_bearer_token_from_the_environment():
    stdio, http = parsed(render_config(Template.MULTI_SERVER)).servers

    assert isinstance(stdio, StdioServerConfig) and stdio.name == "my-server"
    assert isinstance(http, HttpServerConfig)
    assert (http.name, http.url) == ("docs", "http://localhost:8080/mcp")
    assert (http.auth.type, http.auth.token) == ("bearer", "${DOCS_TOKEN}")


def test_the_oauth_template_has_one_http_server_that_signs_in_with_oauth():
    [server] = parsed(render_config(Template.OAUTH)).servers

    assert isinstance(server, HttpServerConfig)
    assert server.name == "docs" and server.auth.type == "oauth"


def test_the_text_explains_itself_with_comments():
    text = render_config(Template.MINIMAL)

    assert text.startswith("# mcph config. Check the servers below with:  mcph doctor run\n")
    assert "# Without any pack there is no rule. builtin:core has the rules that ship with mcph." in text
    assert "# How to start it; mcph runs it from the directory of this file." in text


def test_the_oauth_template_tells_how_to_sign_in_and_when_to_use_the_trailing_slash_option():
    text = render_config(Template.OAUTH)

    assert "mcph server auth login docs" in text
    assert "# ignore_issuer_trailing_slash: true" in text


# --- the server command -----------------------------------------------------------------------


def test_the_server_command_is_split_like_a_shell_would():
    text = render_config(
        Template.MINIMAL, server_command="python -m my_server --name 'two words' --port 8000"
    )

    [server] = parsed(text).servers
    assert server.command == "python"
    assert server.args == ["-m", "my_server", "--name", "two words", "--port", "8000"]


def test_a_command_without_arguments_has_an_empty_argument_list():
    [server] = parsed(render_config(Template.MINIMAL, server_command="./run-server")).servers

    assert (server.command, server.args) == ("./run-server", [])


def test_a_command_with_a_space_in_its_path_is_quoted_and_read_back_whole():
    [server] = parsed(
        render_config(Template.MINIMAL, server_command='"/opt/my tools/server" --verbose')
    ).servers

    assert (server.command, server.args) == ("/opt/my tools/server", ["--verbose"])


def test_the_server_command_goes_to_the_stdio_server_of_the_multi_server_template():
    stdio, http = parsed(render_config(Template.MULTI_SERVER, server_command="node s.js")).servers

    assert (stdio.command, stdio.args) == ("node", ["s.js"])
    assert http.name == "docs"


@pytest.mark.parametrize("command", ["", "   "])
def test_an_empty_server_command_is_an_error(command):
    with pytest.raises(ScaffoldError, match="--server-cmd must not be empty"):
        render_config(Template.MINIMAL, server_command=command)


def test_a_server_command_with_an_unbalanced_quote_is_an_error():
    with pytest.raises(ScaffoldError, match=r"cannot read --server-cmd 'python \"x': "):
        render_config(Template.MINIMAL, server_command='python "x')


def test_a_server_command_needs_a_template_with_a_stdio_server():
    with pytest.raises(ScaffoldError) as excinfo:
        render_config(Template.OAUTH, server_command="uv run server")

    assert str(excinfo.value) == "--server-cmd needs a template with a stdio server, not 'oauth'"


# --- the packs --------------------------------------------------------------------------------


def test_the_packs_replace_the_default_in_the_order_given():
    config = parsed(render_config(extends=["./packs/team", "builtin:core"]))

    assert config.extends == ["./packs/team", "builtin:core"]


@pytest.mark.parametrize(
    "source",
    [
        "./my packs/team",
        "~/packs/team",
        r"C:\packs\team",
        "-dash",
        "has: colon",
        "a#b",
        "ünï",
        "yes",
        "off",
        "null",
        "123",
        "1.5",
    ],
)
def test_a_source_is_written_so_that_it_reads_back_the_same(source):
    assert parsed(render_config(extends=[source])).extends == [source]


def test_an_empty_source_would_not_be_a_valid_config():
    with pytest.raises(ScaffoldError, match=r"that would not be a valid config \(extends: .*empty"):
        render_config(extends=["builtin:core", ""])


def test_a_source_named_twice_would_not_be_a_valid_config():
    with pytest.raises(ScaffoldError, match="is listed twice"):
        render_config(extends=["./a", "./a"])


def test_the_written_config_loads_and_the_core_pack_resolves(tmp_path):
    path = write_config(tmp_path, render_config(Template.MINIMAL))

    config = load_config(path)

    assert [pack.manifest.name for pack in load_extensions(config).packs] == ["core"]


# --- writing the file -------------------------------------------------------------------------


def test_the_file_is_written_into_the_directory(tmp_path):
    path = write_config(tmp_path, "servers: []\n")

    assert path == tmp_path / "mcph.yaml"
    assert path.read_text() == "servers: []\n"


def test_a_missing_directory_is_created_with_its_parents(tmp_path):
    path = write_config(tmp_path / "a" / "b", "x: 1\n")

    assert path == tmp_path / "a" / "b" / "mcph.yaml" and path.read_text() == "x: 1\n"


def test_an_existing_file_is_kept_unless_forced(tmp_path):
    (tmp_path / "mcph.yaml").write_text("mine\n")

    with pytest.raises(ScaffoldError) as excinfo:
        write_config(tmp_path, "new\n")

    assert str(excinfo.value) == (
        f"{tmp_path / 'mcph.yaml'} already exists; nothing was written (use --force to overwrite it)"
    )
    assert (tmp_path / "mcph.yaml").read_text() == "mine\n"
    write_config(tmp_path, "new\n", force=True)
    assert (tmp_path / "mcph.yaml").read_text() == "new\n"


def test_a_directory_argument_that_is_a_file_is_an_error(tmp_path):
    target = tmp_path / "file"
    target.write_text("x")

    with pytest.raises(ScaffoldError, match="is not a directory"):
        write_config(target, "x\n")


def test_a_failure_to_write_is_reported(tmp_path):
    (tmp_path / "mcph.yaml").mkdir()  # a directory where the file goes

    with pytest.raises(ScaffoldError, match="cannot write .*mcph.yaml"):
        write_config(tmp_path, "x\n", force=True)
