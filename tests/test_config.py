import textwrap
from pathlib import Path

import pytest

from mcph.config import (
    BearerAuthConfig,
    ClientCredentialsAuthConfig,
    Config,
    ConfigError,
    DoctorConfig,
    HttpServerConfig,
    OAuthAuthConfig,
    StdioServerConfig,
    load_config,
)


def write(tmp_path: Path, text: str, name: str = "mcph.yaml") -> Path:
    path = tmp_path / name
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    return path


def load(tmp_path: Path, text: str) -> Config:
    return load_config(write(tmp_path, text))


def error_for(tmp_path: Path, text: str) -> str:
    with pytest.raises(ConfigError) as excinfo:
        load(tmp_path, text)
    return str(excinfo.value)


MINIMAL = """\
servers:
  - name: orders
    transport: stdio
    command: uv
"""


# --- valid configs ---------------------------------------------------------


def test_minimal_config_applies_defaults(tmp_path):
    config = load(tmp_path, MINIMAL)

    assert config.version == "1"
    [server] = config.servers
    assert server.name == "orders"
    assert server.transport == "stdio"
    assert server.command == "uv"
    assert server.args == []
    assert server.env == {}
    assert server.env_file == []
    assert server.primary is False


def test_full_server_entry(tmp_path):
    config = load(
        tmp_path,
        """\
        version: "1"
        servers:
          - name: orders
            primary: true
            transport: stdio
            command: uv
            args: ["run", "python", "src/server.py"]
            env:
              LOG_LEVEL: "WARNING"
          - name: github
            transport: stdio
            command: npx
            args: ["-y", "@modelcontextprotocol/server-github"]
        """,
    )

    orders, github = config.servers
    assert orders.args == ["run", "python", "src/server.py"]
    assert orders.env == {"LOG_LEVEL": "WARNING"}
    assert orders.primary is True
    assert github.name == "github"


@pytest.mark.parametrize("version", ["1", '"1"'])
def test_version_accepts_int_and_string(tmp_path, version):
    config = load(tmp_path, f"version: {version}\n" + MINIMAL)

    assert config.version == "1"


@pytest.mark.parametrize("name", ["orders", "legacy_crm", "my-server", "2fa", "A1"])
def test_valid_server_names(tmp_path, name):
    config = load(tmp_path, MINIMAL.replace("orders", name))

    assert config.servers[0].name == name


def test_primary_server_prefers_the_marked_one(tmp_path):
    config = load(
        tmp_path,
        """\
        servers:
          - {name: first, transport: stdio, command: a}
          - {name: second, transport: stdio, command: b, primary: true}
        """,
    )

    assert config.primary_server.name == "second"


def test_primary_server_defaults_to_the_first(tmp_path):
    config = load(
        tmp_path,
        """\
        servers:
          - {name: first, transport: stdio, command: a}
          - {name: second, transport: stdio, command: b}
        """,
    )

    assert config.primary_server.name == "first"


# --- locating the file ------------------------------------------------------


def test_path_is_the_absolute_path_of_the_config_file(tmp_path):
    path = write(tmp_path, MINIMAL)

    assert load_config(path).path == path


def test_config_built_in_code_has_no_path():
    config = Config(
        servers=[StdioServerConfig(name="a", transport="stdio", command="x")]
    )

    assert config.path is None
    assert config.base_dir == Path.cwd()


def test_base_dir_is_the_directory_of_the_config_file(tmp_path):
    nested = tmp_path / "project"
    nested.mkdir()
    config = load_config(write(nested, MINIMAL))

    assert config.base_dir == nested


def test_base_dir_is_absolute_for_relative_paths(tmp_path, monkeypatch):
    write(tmp_path, MINIMAL, name="custom.yaml")
    monkeypatch.chdir(tmp_path)

    config = load_config("custom.yaml")

    assert config.base_dir == Path.cwd()
    assert config.base_dir.is_absolute()


def test_default_path_is_mcph_yaml_in_the_working_directory(tmp_path, monkeypatch):
    write(tmp_path, MINIMAL)
    monkeypatch.chdir(tmp_path)

    config = load_config()

    assert config.servers[0].name == "orders"
    assert config.base_dir == Path.cwd()


def test_missing_file(tmp_path):
    missing = tmp_path / "nope.yaml"

    with pytest.raises(ConfigError, match="Config file not found") as excinfo:
        load_config(missing)

    assert str(missing) in str(excinfo.value)


def test_unreadable_file(tmp_path):
    # A directory exists but cannot be read as a file.
    with pytest.raises(ConfigError, match="Cannot read config file"):
        load_config(tmp_path)


# --- invalid content --------------------------------------------------------


def test_invalid_yaml_reports_the_position(tmp_path):
    message = error_for(tmp_path, "servers: [unclosed\n")

    assert "Invalid YAML" in message
    assert "line" in message and "column" in message


def test_invalid_yaml_without_a_position(tmp_path):
    # Control characters make the YAML reader fail before it has a line/column.
    message = error_for(tmp_path, "servers: \x00\n")

    assert "Invalid YAML" in message
    assert "special characters are not allowed" in message


def test_empty_file_reports_missing_servers(tmp_path):
    message = error_for(tmp_path, "")

    assert "servers: Field required" in message


def test_top_level_must_be_a_mapping(tmp_path):
    message = error_for(tmp_path, "- a\n- b\n")

    assert "top level must be a mapping" in message
    assert "list" in message


@pytest.mark.parametrize("key", ["gateway", "typo"])
def test_unknown_top_level_key_is_rejected(tmp_path, key):
    message = error_for(tmp_path, MINIMAL + f"{key}: {{}}\n")

    assert f"{key}: Extra inputs are not permitted" in message


def test_unknown_server_key_is_rejected(tmp_path):
    message = error_for(tmp_path, MINIMAL + "    auth: {type: bearer}\n")

    assert "servers[0].auth: Extra inputs are not permitted" in message


def test_http_server_entry(tmp_path):
    config = load(
        tmp_path,
        """\
        servers:
          - name: docs
            transport: http
            url: https://example.com/mcp
            primary: true
        """,
    )

    [server] = config.servers
    assert isinstance(server, HttpServerConfig)
    assert server.url == "https://example.com/mcp"
    assert server.primary is True


def test_stdio_and_http_servers_can_be_mixed(tmp_path):
    config = load(
        tmp_path,
        """\
        servers:
          - {name: local, transport: stdio, command: uv}
          - {name: remote, transport: http, url: "http://127.0.0.1:8080/mcp"}
        """,
    )

    assert [type(server) for server in config.servers] == [
        StdioServerConfig,
        HttpServerConfig,
    ]
    assert config.primary_server.name == "local"


def test_server_names_must_be_unique_across_transports(tmp_path):
    message = error_for(
        tmp_path,
        """\
        servers:
          - {name: a, transport: stdio, command: uv}
          - {name: a, transport: http, url: "http://x/mcp"}
        """,
    )

    assert "duplicate server name 'a'" in message


def test_http_server_requires_a_url(tmp_path):
    message = error_for(tmp_path, "servers:\n  - {name: docs, transport: http}\n")

    assert "servers[0].url: Field required" in message
    assert ".http." not in message  # pydantic's union tag is not a YAML key


@pytest.mark.parametrize(
    "url", ["ftp://example.com/mcp", "localhost:8080/mcp", "/mcp", "example.com", ""]
)
def test_http_url_must_be_http_or_https(tmp_path, url):
    message = error_for(
        tmp_path,
        f"servers:\n  - {{name: docs, transport: http, url: '{url}'}}\n",
    )

    assert "servers[0].url: must be an http:// or https:// URL" in message


def test_http_server_accepts_command_args_and_env(tmp_path):
    config = load(
        tmp_path,
        "servers:\n"
        "  - name: docs\n"
        "    transport: http\n"
        "    url: http://x/mcp\n"
        "    command: uv\n"
        "    args: [run, server.py]\n"
        "    env: {PORT: '8080'}\n"
        "    env_file: .env\n",
    )
    server = config.servers[0]
    assert isinstance(server, HttpServerConfig)
    assert server.command == "uv"
    assert server.args == ["run", "server.py"]
    assert server.env == {"PORT": "8080"}
    assert server.env_file == [".env"]


def test_http_server_env_references_are_validated(tmp_path):
    message = error_for(
        tmp_path,
        "servers:\n"
        "  - name: docs\n"
        "    transport: http\n"
        "    url: http://x/mcp\n"
        "    command: uv\n"
        "    env: {PORT: '${}'}\n",
    )
    assert "the value of PORT has a '${' that is not a variable reference" in message


@pytest.mark.parametrize(
    ("key", "value", "expected"),
    [
        ("args", "['run']", "args is only for a server with `command`"),
        ("env", "{A: '1'}", "env is only for a server with `command`"),
    ],
)
def test_http_server_rejects_args_or_env_without_command(tmp_path, key, value, expected):
    message = error_for(
        tmp_path,
        "servers:\n"
        f"  - {{name: docs, transport: http, url: 'http://x/mcp', {key}: {value}}}\n",
    )
    assert f"servers[0]: {expected}" in message


def test_stdio_server_rejects_a_url(tmp_path):
    message = error_for(tmp_path, MINIMAL + "    url: http://x/mcp\n")

    assert "servers[0].url: Extra inputs are not permitted" in message


def test_stdio_server_still_requires_a_command(tmp_path):
    message = error_for(tmp_path, "servers:\n  - {name: a, transport: stdio}\n")

    assert "servers[0].command: Field required" in message
    assert ".stdio." not in message


def test_transport_is_required(tmp_path):
    message = error_for(tmp_path, "servers:\n  - {name: orders, command: uv}\n")

    assert "servers[0].transport: Field required (stdio or http)" in message


def test_unknown_transport_is_rejected(tmp_path):
    message = error_for(
        tmp_path, "servers:\n  - {name: a, transport: grpc, url: 'http://x/mcp'}\n"
    )

    assert message.endswith("servers[0].transport: Input should be 'stdio' or 'http'")


@pytest.mark.parametrize("value", ["sse", "SSE", "'  sse '"])
def test_sse_transport_says_that_http_is_streamable_http(tmp_path, value):
    message = error_for(
        tmp_path, f"servers:\n  - {{name: a, transport: {value}, url: 'http://x/sse'}}\n"
    )

    assert message.endswith(
        "servers[0].transport: Input should be 'stdio' or 'http'. "
        "'http' is Streamable HTTP; the old HTTP+SSE transport is not supported"
    )


def test_unsupported_version_is_rejected(tmp_path):
    message = error_for(tmp_path, 'version: "2"\n' + MINIMAL)

    assert "version: Input should be '1'" in message


def test_servers_must_not_be_empty(tmp_path):
    message = error_for(tmp_path, "servers: []\n")

    assert "servers: List should have at least 1 item" in message


def test_duplicate_server_names_are_rejected(tmp_path):
    message = error_for(
        tmp_path,
        """\
        servers:
          - {name: orders, transport: stdio, command: a}
          - {name: orders, transport: stdio, command: b}
        """,
    )

    assert "servers: duplicate server name 'orders'" in message


@pytest.mark.parametrize("name", ["bad name", "-leading", "_leading", "a/b", ""])
def test_invalid_server_names_are_rejected(tmp_path, name):
    message = error_for(tmp_path, MINIMAL.replace("orders", f'"{name}"'))

    assert "servers[0].name:" in message


def test_only_one_primary_server_is_allowed(tmp_path):
    message = error_for(
        tmp_path,
        """\
        servers:
          - {name: a, transport: stdio, command: x, primary: true}
          - {name: b, transport: stdio, command: y, primary: true}
        """,
    )

    assert "only one server may set 'primary: true', found: a, b" in message


def test_command_must_not_be_empty(tmp_path):
    message = error_for(tmp_path, MINIMAL.replace("command: uv", 'command: ""'))

    assert "servers[0].command:" in message


def test_args_must_be_strings(tmp_path):
    message = error_for(tmp_path, MINIMAL + "    args: [8080]\n")

    assert "servers[0].args[0]: Input should be a valid string" in message


def test_env_values_must_be_strings(tmp_path):
    message = error_for(tmp_path, MINIMAL + "    env: {PORT: 8080}\n")

    assert "servers[0].env.PORT:" in message


# --- env_file and variable references in env -------------------------------------------


def test_env_file_can_be_one_file(tmp_path):
    config = load(tmp_path, MINIMAL + "    env_file: .env\n")

    assert config.servers[0].env_file == [".env"]


def test_env_file_can_be_a_list_and_keeps_its_order(tmp_path):
    config = load(tmp_path, MINIMAL + "    env_file: [base.env, ~/local.env, /abs/x.env]\n")

    assert config.servers[0].env_file == ["base.env", "~/local.env", "/abs/x.env"]


@pytest.mark.parametrize("value", ["''", "['.env', ' ']"])
def test_a_file_name_must_not_be_empty(tmp_path, value):
    message = error_for(tmp_path, MINIMAL + f"    env_file: {value}\n")

    assert "servers[0].env_file: a file name must not be empty" in message


def test_a_file_listed_twice_is_reported(tmp_path):
    message = error_for(tmp_path, MINIMAL + "    env_file: [.env, other.env, .env]\n")

    assert "servers[0].env_file: '.env' is listed twice" in message


@pytest.mark.parametrize("value", ["5", "{a: b}", "[5]"])
def test_env_file_must_be_a_name_or_a_list_of_names(tmp_path, value):
    message = error_for(tmp_path, MINIMAL + f"    env_file: {value}\n")

    assert "servers[0].env_file" in message


HTTP_BEARER = """\
servers:
  - name: docs
    transport: http
    url: http://localhost:8080/mcp
    auth: {type: bearer, token: "${DOCS_TOKEN}"}
"""


def test_an_http_server_with_a_bearer_token_can_have_an_env_file(tmp_path):
    config = load(tmp_path, HTTP_BEARER + "    env_file: .env\n")

    assert config.servers[0].env_file == [".env"]


def test_an_http_server_can_have_a_list_of_env_files_like_a_stdio_server(tmp_path):
    config = load(tmp_path, HTTP_BEARER + "    env_file: [base.env, ~/local.env]\n")

    assert config.servers[0].env_file == ["base.env", "~/local.env"]


def test_an_http_server_has_no_env_file_unless_it_is_given_one(tmp_path):
    assert load(tmp_path, HTTP_BEARER).servers[0].env_file == []


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("''", "a file name must not be empty"),
        ("[.env, .env]", "'.env' is listed twice"),
        ("5", "env_file"),
    ],
    ids=["empty name", "listed twice", "not a name"],
)
def test_the_env_file_of_an_http_server_is_checked_like_that_of_a_stdio_server(tmp_path, value, message):
    assert message in error_for(tmp_path, HTTP_BEARER + f"    env_file: {value}\n")


@pytest.mark.parametrize(
    "auth",
    [
        "",
        "    auth: {type: oauth}\n",
    ],
    ids=["no auth", "oauth"],
)
def test_an_env_file_of_an_http_server_that_has_no_bearer_token_is_an_error_that_says_what_it_is_for(tmp_path, auth):
    message = error_for(
        tmp_path,
        "servers:\n  - name: docs\n    transport: http\n    url: http://localhost:8080/mcp\n" + auth + "    env_file: .env\n",
    )

    assert "servers[0]: env_file holds the variables of a bearer token" in message
    assert "`auth: {type: bearer, token: ${NAME}}`" in message


def test_references_in_env_values_are_accepted_without_looking_them_up(tmp_path):
    config = load(tmp_path, MINIMAL + "    env: {API_KEY: '${NOT_SET_ANYWHERE}', COST: '$$5'}\n")

    assert config.servers[0].env == {"API_KEY": "${NOT_SET_ANYWHERE}", "COST": "$$5"}


@pytest.mark.parametrize("value", ["${}", "${1A}", "${NAME", "a ${NA-ME}"])
def test_a_malformed_reference_is_reported_where_it_is(tmp_path, value):
    message = error_for(tmp_path, MINIMAL + f"    env: {{API_KEY: '{value}'}}\n")

    assert (
        "servers[0].env: the value of API_KEY has a '${' that is not a variable reference "
        "like ${NAME} (write '$${' for a literal one)"
    ) in message


def test_all_problems_are_reported_together(tmp_path):
    message = error_for(
        tmp_path,
        """\
        typo: []
        servers:
          - {name: "bad name", transport: stdio, command: ""}
        """,
    )

    assert "typo: Extra inputs are not permitted" in message
    assert "servers[0].name:" in message
    assert "servers[0].command:" in message


# --- auth -------------------------------------------------------------------------

HTTP_WITH_AUTH = """\
servers:
  - name: docs
    transport: http
    url: https://example.com/mcp
    auth:
      type: bearer
      token: ${DOCS_TOKEN}
"""


def test_http_server_can_send_a_bearer_token_from_an_environment_variable(tmp_path):
    config = load(tmp_path, HTTP_WITH_AUTH)

    [server] = config.servers
    assert server.auth == BearerAuthConfig(type="bearer", token="${DOCS_TOKEN}")


def test_auth_is_optional(tmp_path):
    config = load(
        tmp_path,
        "servers:\n  - {name: docs, transport: http, url: 'http://x/mcp'}\n",
    )

    assert config.servers[0].auth is None


@pytest.mark.parametrize("token", ["abc123", "''", "$$abc"])
def test_a_token_cannot_be_written_into_the_config(tmp_path, token):
    message = error_for(tmp_path, HTTP_WITH_AUTH.replace("${DOCS_TOKEN}", token))

    assert (
        "servers[0].auth.token: the token must come from an environment variable, "
        "for example ${DOCS_TOKEN}; a token written into mcph.yaml would end up in Git"
    ) in message


def test_auth_needs_a_type(tmp_path):
    message = error_for(
        tmp_path,
        "servers:\n  - {name: d, transport: http, url: 'http://x/mcp', auth: {}}\n",
    )

    assert "servers[0].auth.type: Field required (bearer or oauth or client_credentials)" in message


def test_bearer_auth_needs_a_token(tmp_path):
    message = error_for(
        tmp_path,
        "servers:\n"
        "  - {name: d, transport: http, url: 'http://x/mcp', auth: {type: bearer}}\n",
    )

    assert "servers[0].auth.token: Field required" in message
    assert ".bearer." not in message  # pydantic's union tag is not a YAML key


def test_unknown_auth_types_are_rejected(tmp_path):
    message = error_for(tmp_path, HTTP_WITH_AUTH.replace("type: bearer", "type: kerberos"))

    assert "servers[0].auth.type: Input should be 'bearer' or 'oauth' or 'client_credentials'" in message


@pytest.mark.parametrize(
    "token", ["${DOCS_TOKEN}", "${PREFIX}${SECRET}", "abc-${SECRET}", "${A}-$$-${B}"]
)
def test_the_token_is_made_of_references_and_may_have_other_text_around_them(tmp_path, token):
    config = load(tmp_path, HTTP_WITH_AUTH.replace("${DOCS_TOKEN}", f"'{token}'"))

    assert config.servers[0].auth.token == token


@pytest.mark.parametrize("token", ["${}", "${1A}", "${NAME", "a ${NA-ME}"])
def test_a_malformed_reference_in_the_token_is_reported_where_it_is(tmp_path, token):
    message = error_for(tmp_path, HTTP_WITH_AUTH.replace("${DOCS_TOKEN}", f"'{token}'"))

    assert (
        "servers[0].auth.token: the token has a '${' that is not a variable reference "
        "like ${NAME} (write '$${' for a literal one)"
    ) in message


def test_token_env_is_gone_and_the_error_says_what_to_write_instead(tmp_path):
    old = HTTP_WITH_AUTH.replace("token: ${DOCS_TOKEN}", "token_env: DOCS_TOKEN")

    message = error_for(tmp_path, old)

    assert (
        "servers[0].auth: `token_env` was replaced by `token`: write `token: ${DOCS_TOKEN}` instead"
    ) in message
    assert "Extra inputs" not in message  # one clear message, not two


@pytest.mark.parametrize("name", ["my token", "1TOKEN", "''", "7"])
def test_the_hint_for_token_env_has_a_placeholder_when_it_holds_no_variable_name(tmp_path, name):
    old = HTTP_WITH_AUTH.replace("token: ${DOCS_TOKEN}", f"token_env: {name}")

    message = error_for(tmp_path, old)

    assert "write `token: ${NAME}` instead" in message


def test_stdio_servers_have_no_auth_setting(tmp_path):
    message = error_for(
        tmp_path, MINIMAL + "    auth: {type: bearer, token: '${TOKEN}'}\n"
    )

    assert "servers[0].auth: Extra inputs are not permitted" in message


# --- oauth ---------------------------------------------------------------------------------


def oauth_server(auth: str) -> str:
    return f"servers:\n  - {{name: d, transport: http, url: 'http://x/mcp', auth: {auth}}}\n"


def test_http_server_can_sign_in_with_oauth(tmp_path):
    config = load(tmp_path, oauth_server("{type: oauth}"))

    assert config.servers[0].auth == OAuthAuthConfig(type="oauth", scopes=[])


def test_oauth_can_ask_for_scopes(tmp_path):
    config = load(tmp_path, oauth_server("{type: oauth, scopes: [api.read, api.write]}"))

    assert config.servers[0].auth.scopes == ["api.read", "api.write"]


@pytest.mark.parametrize("scope", ["'a b'", "''", "' '", '"x\\ty"'])
def test_scopes_must_be_words(tmp_path, scope):
    message = error_for(tmp_path, oauth_server(f"{{type: oauth, scopes: [{scope}]}}"))

    assert "servers[0].auth.scopes: each scope must be a non-empty word" in message
    assert ".oauth." not in message  # pydantic's union tag is not a YAML key


def test_scopes_must_be_strings(tmp_path):
    message = error_for(tmp_path, oauth_server("{type: oauth, scopes: [5]}"))

    assert "servers[0].auth.scopes[0]: Input should be a valid string" in message


def test_oauth_does_not_take_a_token(tmp_path):
    message = error_for(tmp_path, oauth_server("{type: oauth, token: '${TOKEN}'}"))

    assert "servers[0].auth.token: Extra inputs are not permitted" in message


def test_bearer_does_not_take_scopes(tmp_path):
    message = error_for(
        tmp_path, oauth_server("{type: bearer, token: '${TOKEN}', scopes: [a]}")
    )

    assert "servers[0].auth.scopes: Extra inputs are not permitted" in message


def test_the_issuer_trailing_slash_is_not_ignored_unless_asked(tmp_path):
    default = load(tmp_path, oauth_server("{type: oauth}")).servers[0].auth
    asked = load(
        tmp_path, oauth_server("{type: oauth, ignore_issuer_trailing_slash: true}")
    ).servers[0].auth

    assert default.ignore_issuer_trailing_slash is False
    assert asked.ignore_issuer_trailing_slash is True


def test_ignore_issuer_trailing_slash_must_be_a_boolean(tmp_path):
    message = error_for(
        tmp_path, oauth_server("{type: oauth, ignore_issuer_trailing_slash: maybe}")
    )

    assert "servers[0].auth.ignore_issuer_trailing_slash:" in message


# --- client credentials & dual-mode oauth ----------------------------------------------------


def test_http_server_can_use_client_credentials(tmp_path):
    config = load(
        tmp_path,
        oauth_server(
            "{type: client_credentials, client_id: '${CLIENT_ID}', client_secret: '${CLIENT_SECRET}'}"
        ),
    )
    auth = config.servers[0].auth
    assert isinstance(auth, ClientCredentialsAuthConfig)
    assert auth.client_id == "${CLIENT_ID}"
    assert auth.client_secret == "${CLIENT_SECRET}"
    assert auth.token_endpoint is None
    assert auth.scopes == []


def test_oauth_can_configure_client_credentials_for_dual_mode(tmp_path):
    config = load(
        tmp_path,
        oauth_server(
            "{type: oauth, client_id: '${CLIENT_ID}', client_secret: '${CLIENT_SECRET}', token_endpoint: 'https://auth.test/token'}"
        ),
    )
    auth = config.servers[0].auth
    assert isinstance(auth, OAuthAuthConfig)
    assert auth.client_id == "${CLIENT_ID}"
    assert auth.client_secret == "${CLIENT_SECRET}"
    assert auth.token_endpoint == "https://auth.test/token"


@pytest.mark.parametrize("typ", ["oauth", "client_credentials"])
@pytest.mark.parametrize("bad_ref", ["${}", "${1A}", "${NAME"])
def test_client_id_reference_must_be_well_formed(tmp_path, typ, bad_ref):
    auth = f"{{type: {typ}, client_id: '{bad_ref}', client_secret: '${{SECRET}}'}}"
    message = error_for(tmp_path, oauth_server(auth))
    assert "servers[0].auth.client_id: client_id has a '${'" in message


@pytest.mark.parametrize("typ", ["oauth", "client_credentials"])
@pytest.mark.parametrize("bad_ref", ["${}", "${1A}", "${NAME"])
def test_client_secret_reference_must_be_well_formed(tmp_path, typ, bad_ref):
    auth = f"{{type: {typ}, client_id: 'my-id', client_secret: '{bad_ref}'}}"
    message = error_for(tmp_path, oauth_server(auth))
    assert "servers[0].auth.client_secret: client_secret has a '${'" in message


@pytest.mark.parametrize("typ", ["oauth", "client_credentials"])
def test_client_secret_must_come_from_an_env_variable(tmp_path, typ):
    auth = f"{{type: {typ}, client_id: 'my-id', client_secret: 'literal-secret'}}"
    message = error_for(tmp_path, oauth_server(auth))
    assert "servers[0].auth.client_secret: the client_secret must come from an environment variable" in message


def test_oauth_client_secret_without_client_id_is_rejected(tmp_path):
    auth = "{type: oauth, client_secret: '${SECRET}'}"
    message = error_for(tmp_path, oauth_server(auth))
    assert "servers[0].auth: client_id is required when client_secret is provided" in message


@pytest.mark.parametrize("typ", ["oauth", "client_credentials"])
@pytest.mark.parametrize("bad_url", ["ftp://auth.test/token", "/token", "not-a-url"])
def test_token_endpoint_must_be_http_or_https(tmp_path, typ, bad_url):
    auth = f"{{type: {typ}, client_id: 'id', client_secret: '${{SECRET}}', token_endpoint: '{bad_url}'}}"
    message = error_for(tmp_path, oauth_server(auth))
    assert "servers[0].auth.token_endpoint: must be an http:// or https:// URL" in message


@pytest.mark.parametrize("scope", ["'a b'", "''", "' '"])
def test_client_credentials_scopes_must_be_words(tmp_path, scope):
    auth = f"{{type: client_credentials, client_id: 'id', client_secret: '${{SECRET}}', scopes: [{scope}]}}"
    message = error_for(tmp_path, oauth_server(auth))
    assert "servers[0].auth.scopes: each scope must be a non-empty word" in message


def test_client_credentials_with_valid_endpoint_and_scopes(tmp_path):
    config = load(
        tmp_path,
        oauth_server(
            "{type: client_credentials, client_id: 'id', client_secret: '${SEC}', "
            "token_endpoint: 'https://as.test/token', scopes: [read, write]}"
        ),
    )
    auth = config.servers[0].auth
    assert auth.token_endpoint == "https://as.test/token"
    assert auth.scopes == ["read", "write"]


def test_env_file_is_accepted_with_client_credentials(tmp_path):
    text = (
        "servers:\n"
        "  - name: docs\n"
        "    transport: http\n"
        "    url: http://x/mcp\n"
        "    env_file: creds.env\n"
        "    auth: {type: client_credentials, client_id: '${ID}', client_secret: '${SECRET}'}\n"
    )
    config = load(tmp_path, text)
    assert config.servers[0].env_file == ["creds.env"]


def test_env_file_is_accepted_with_oauth_when_client_id_or_secret_is_given(tmp_path):
    text = (
        "servers:\n"
        "  - name: docs\n"
        "    transport: http\n"
        "    url: http://x/mcp\n"
        "    env_file: creds.env\n"
        "    auth: {type: oauth, client_id: '${ID}', client_secret: '${SECRET}'}\n"
    )
    config = load(tmp_path, text)
    assert config.servers[0].env_file == ["creds.env"]


def test_explicit_null_fields_in_oauth_config(tmp_path):
    config = load(
        tmp_path,
        oauth_server(
            "{type: oauth, client_id: null, client_secret: null, token_endpoint: null}"
        ),
    )
    auth = config.servers[0].auth
    assert auth.client_id is None
    assert auth.client_secret is None
    assert auth.token_endpoint is None


def test_explicit_null_token_endpoint_in_client_credentials(tmp_path):
    config = load(
        tmp_path,
        oauth_server(
            "{type: client_credentials, client_id: 'cid', client_secret: '${SEC}', token_endpoint: null}"
        ),
    )
    auth = config.servers[0].auth
    assert auth.token_endpoint is None


# --- agents section -------------------------------------------------------------------------------------------------


def test_agents_map_format(tmp_path):
    text = (
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "agents:\n"
        "  haiku: {preset: claude, model: haiku}\n"
        "  luna: {preset: codex, model: gpt-6-luna}\n"
    )
    config = load(tmp_path, text)
    assert len(config.agents) == 2
    assert config.agents["haiku"].preset == "claude"
    assert config.agents["haiku"].model == "haiku"
    assert config.agents["luna"].preset == "codex"


def test_agents_list_single_key_format(tmp_path):
    text = (
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "agents:\n"
        "  - haiku: {preset: claude, model: haiku}\n"
        "  - luna: {preset: codex, model: gpt-6-luna}\n"
    )
    config = load(tmp_path, text)
    assert len(config.agents) == 2
    assert config.agents["haiku"].preset == "claude"
    assert config.agents["luna"].preset == "codex"


def test_agents_list_named_format(tmp_path):
    text = (
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "agents:\n"
        "  - name: haiku\n"
        "    preset: claude\n"
        "    model: haiku\n"
        "  - name: luna\n"
        "    preset: codex\n"
        "    model: gpt-6-luna\n"
    )
    config = load(tmp_path, text)
    assert len(config.agents) == 2
    assert config.agents["haiku"].preset == "claude"
    assert config.agents["luna"].preset == "codex"


def test_agents_invalid_list_item_non_dict(tmp_path):
    text = (
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "agents:\n"
        "  - haiku\n"
    )
    message = error_for(tmp_path, text)
    assert "agents: each agent in the list must be a mapping" in message


def test_agents_invalid_list_item_multi_key_no_name(tmp_path):
    text = (
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "agents:\n"
        "  - {preset: claude, model: haiku}\n"
    )
    message = error_for(tmp_path, text)
    assert "agents: each agent in the list must be a single-key mapping (e.g. `haiku: {...}`) or include `name:`" in message


def test_agents_duplicate_name_in_list(tmp_path):
    text = (
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "agents:\n"
        "  - haiku: {preset: claude, model: haiku}\n"
        "  - haiku: {preset: codex}\n"
    )
    message = error_for(tmp_path, text)
    assert "agents: duplicate agent name 'haiku'" in message


@pytest.mark.parametrize("name", ["a b", "a.b", "-a", "a/b", ""])
def test_agent_name_must_be_valid(tmp_path, name):
    text = (
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        f"agents:\n"
        f"  '{name}': {{preset: claude}}\n"
    )
    message = error_for(tmp_path, text)
    assert f"the agent name '{name}' must start with a letter or digit and have only letters, digits, '_' and '-'" in message


def test_agent_validation_errors(tmp_path):
    base = "servers:\n  - {name: orders, transport: stdio, command: x}\nagents:\n"

    # Neither preset nor command
    msg = error_for(tmp_path, base + "  bad: {}\n")
    assert "give either a `preset`" in msg and "or a `command`" in msg

    # Both preset and command
    msg = error_for(tmp_path, base + "  bad: {preset: claude, command: [x, '{mcp_config}']}\n")
    assert "give either a `preset`" in msg and "or a `command`" in msg

    # Codex with max_turns or max_budget_usd
    msg = error_for(tmp_path, base + "  bad: {preset: codex, max_turns: 5}\n")
    assert "max_turns: only for `preset: claude`" in msg

    # Command with max_turns
    msg = error_for(tmp_path, base + "  bad: {command: [x, '{mcp_config}'], max_turns: 5}\n")
    assert "max_turns: only for `preset: claude`, not for a `command`" in msg

    # Empty command
    msg = error_for(tmp_path, base + "  bad: {command: []}\n")
    assert "a `command` starts with the program to run" in msg

    # Model without {model} in command
    msg = error_for(tmp_path, base + "  bad: {command: [x, '{mcp_config}'], model: fast}\n")
    assert "model: the `command` never uses {model}" in msg

    # Command running claude without --strict-mcp-config
    msg = error_for(tmp_path, base + "  bad: {command: [claude, -p, '{mcp_config}']}\n")
    assert "this runs `claude` without --strict-mcp-config" in msg

    # Command running codex without --ignore-user-config
    msg = error_for(tmp_path, base + "  bad: {command: [codex, exec, '{mcp_config}']}\n")
    assert "this runs `codex` without --ignore-user-config" in msg


def test_agent_as_runner_and_as_judge(tmp_path):
    text = (
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "agents:\n"
        "  haiku: {preset: claude, model: haiku, max_budget_usd: 0.75}\n"
        "  luna: {preset: codex, model: gpt-6-luna}\n"
        "  runner_cmd: {command: [agent, '{mcp_config}', '{prompt}'], timeout: 60}\n"
        "  judge_cmd: {command: [judge, --model, '{model}'], timeout: 45, samples: 3}\n"
    )
    config = load(tmp_path, text)
    haiku_runner = config.agents["haiku"].as_runner()
    assert haiku_runner.preset == "claude"
    assert haiku_runner.model == "haiku"
    assert haiku_runner.max_budget_usd == 0.75

    haiku_judge = config.agents["haiku"].as_judge()
    assert haiku_judge.preset == "claude"
    assert haiku_judge.model == "haiku"
    assert haiku_judge.max_budget_usd == 0.75

    luna_runner = config.agents["luna"].as_runner()
    assert luna_runner.preset == "codex"
    assert luna_runner.model == "gpt-6-luna"

    # runner_cmd cannot be a judge because of {mcp_config} and {prompt}
    with pytest.raises(ValueError, match="a judge `command` cannot use {mcp_config}"):
        config.agents["runner_cmd"].as_judge()

    # judge_cmd cannot be a runner because it lacks {mcp_config}
    with pytest.raises(ValueError, match="the `command` never uses {mcp_config}"):
        config.agents["judge_cmd"].as_runner()

    assert config.agents["judge_cmd"].as_judge().samples == 3

    # takes_a_model property
    assert config.agents["haiku"].takes_a_model is True
    assert config.agents["judge_cmd"].takes_a_model is True
    no_model = load(tmp_path, "servers:\n  - {name: o, transport: stdio, command: x}\nagents:\n  nomodel: {command: [x, '{mcp_config}']}\n")
    assert no_model.agents["nomodel"].takes_a_model is False

    # runners_of filters out incompatible agents and judges() filters out incompatible agents
    from mcph.eval.config import SuiteConfig
    suite = SuiteConfig.model_validate({"name": "s", "path": "s.yaml"})
    suite_runners = config.runners_of(suite)
    assert "runner_cmd" in suite_runners
    assert "judge_cmd" not in suite_runners

    judges_map = config.judges()
    assert "judge_cmd" in judges_map
    assert "runner_cmd" not in judges_map


def test_agent_api_presets_as_judge_and_runner(tmp_path):
    text = (
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "agents:\n"
        "  gpt_batch:\n"
        "    preset: openai\n"
        "    model: gpt-4o\n"
        "    url: https://api.openai.com/v1\n"
        "    api_key: ${OPENAI_API_KEY}\n"
        "    batch: true\n"
        "  ant:\n"
        "    preset: anthropic\n"
        "    model: claude-3-5-sonnet\n"
        "    api_key: ${ANTHROPIC_API_KEY}\n"
        "  ollama_agent:\n"
        "    preset: ollama\n"
        "    model: llama3.2\n"
    )
    config = load(tmp_path, text)

    # API presets cannot be runners
    with pytest.raises(ValueError, match="preset: openai cannot be used as an eval runner"):
        config.agents["gpt_batch"].as_runner()

    with pytest.raises(ValueError, match="preset: anthropic cannot be used as an eval runner"):
        config.agents["ant"].as_runner()

    # as_judge works and retains attributes
    gpt_judge = config.agents["gpt_batch"].as_judge()
    assert gpt_judge.preset == "openai"
    assert gpt_judge.model == "gpt-4o"
    assert gpt_judge.url == "https://api.openai.com/v1"
    assert gpt_judge.api_key == "${OPENAI_API_KEY}"
    assert gpt_judge.batch is True

    ollama_judge = config.agents["ollama_agent"].as_judge()
    assert ollama_judge.preset == "ollama"
    assert ollama_judge.model == "llama3.2"
    assert ollama_judge.batch is False


def test_agents_non_string_name_in_list(tmp_path):
    text = (
        "servers:\n"
        "  - {name: orders, transport: stdio, command: x}\n"
        "agents:\n"
        "  - {123: {preset: claude}}\n"
    )
    message = error_for(tmp_path, text)
    assert "agents: an agent name must be a string" in message






def test_bearer_does_not_take_ignore_issuer_trailing_slash(tmp_path):
    message = error_for(
        tmp_path,
        oauth_server(
            "{type: bearer, token: '${TOKEN}', ignore_issuer_trailing_slash: true}"
        ),
    )

    assert "servers[0].auth.ignore_issuer_trailing_slash: Extra inputs" in message


# --- doctor rule settings ------------------------------------------------------------------


def test_a_config_without_a_doctor_section_changes_no_rule(tmp_path):
    config = load(tmp_path, MINIMAL)

    assert config.doctor == DoctorConfig()
    assert config.doctor.rules == {}


def test_rules_can_be_set_to_error_warn_or_off(tmp_path):
    config = load(
        tmp_path,
        MINIMAL
        + """\
doctor:
  rules:
    core.tool_name_snake_case: error
    oauth.pkce: warn
    oauth.registration: "off"
""",
    )

    assert config.doctor.rules == {
        "core.tool_name_snake_case": "error",
        "oauth.pkce": "warn",
        "oauth.registration": "off",
    }


@pytest.mark.parametrize("spelling", ["off", "Off", "OFF"])
def test_an_unquoted_off_works_although_yaml_reads_it_as_false(tmp_path, spelling):
    config = load(tmp_path, MINIMAL + f"doctor:\n  rules:\n    oauth.pkce: {spelling}\n")

    assert config.doctor.rules == {"oauth.pkce": "off"}


@pytest.mark.parametrize("spelling", ["WARN", "Warn", "warn"])
def test_severities_can_be_written_in_any_case(tmp_path, spelling):
    config = load(tmp_path, MINIMAL + f"doctor:\n  rules:\n    oauth.pkce: {spelling}\n")

    assert config.doctor.rules == {"oauth.pkce": "warn"}


@pytest.mark.parametrize("value", ["on", "true", "yes", "fatal", "ignore", "1", "[]", "~"])
def test_a_rule_setting_must_be_error_warn_or_off(tmp_path, value):
    message = error_for(tmp_path, MINIMAL + f"doctor:\n  rules:\n    oauth.pkce: {value}\n")

    assert message.endswith("doctor.rules.oauth.pkce: Input should be 'error', 'warn' or 'off'")


def test_rules_must_be_a_mapping(tmp_path):
    message = error_for(tmp_path, MINIMAL + "doctor:\n  rules: [oauth.pkce]\n")

    assert message.endswith("doctor.rules: Input should be a valid dictionary")


def test_unknown_doctor_keys_are_rejected(tmp_path):
    message = error_for(tmp_path, MINIMAL + "doctor:\n  strict: true\n")

    assert message.endswith("doctor.strict: Extra inputs are not permitted")


def test_doctor_settings_can_be_built_in_code():
    config = Config(
        servers=[StdioServerConfig(name="a", transport="stdio", command="x")],
        doctor=DoctorConfig(rules={"oauth.pkce": "off"}),
    )

    assert config.doctor.rules == {"oauth.pkce": "off"}


# --- extends ---------------------------------------------------------------------------------


def test_a_config_without_extends_extends_nothing(tmp_path):
    assert load(tmp_path, MINIMAL).extends == []


def test_extends_lists_the_pack_sources_in_order(tmp_path):
    config = load(tmp_path, MINIMAL + "extends:\n  - builtin:core\n  - ./packs/acme\n")

    assert config.extends == ["builtin:core", "./packs/acme"]


def test_a_rule_id_in_the_settings_is_not_checked_when_the_file_is_read(tmp_path):
    # Which ids exist depends on the packs, which are loaded afterwards.
    config = load(tmp_path, MINIMAL + "doctor:\n  rules:\n    acme.anything: warn\n")

    assert config.doctor.rules == {"acme.anything": "warn"}


@pytest.mark.parametrize("source", ['""', '"   "'])
def test_a_pack_source_must_not_be_empty(tmp_path, source):
    message = error_for(tmp_path, MINIMAL + f"extends:\n  - {source}\n")

    assert message.endswith("extends: a pack source must not be empty")


def test_a_pack_source_must_not_be_listed_twice(tmp_path):
    message = error_for(tmp_path, MINIMAL + "extends:\n  - ./packs/a\n  - ./packs/a\n")

    assert message.endswith("extends: './packs/a' is listed twice")


def test_extends_must_be_a_list_of_strings(tmp_path):
    assert error_for(tmp_path, MINIMAL + "extends: ./packs/acme\n").endswith(
        "extends: Input should be a valid list"
    )
    assert error_for(tmp_path, MINIMAL + "extends:\n  - 5\n").endswith(
        "extends[0]: Input should be a valid string"
    )
