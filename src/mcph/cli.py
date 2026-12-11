# src/mcph/cli.py
import asyncio
import os
import time
from dataclasses import dataclass
from enum import StrEnum
from functools import partial
from pathlib import Path
from typing import Annotated, TypeGuard

import typer

from mcph import __version__
from mcph.config import (
    DEFAULT_CONFIG_NAME,
    ClientCredentialsAuthConfig,
    Config,
    ConfigError,
    HttpServerConfig,
    OAuthAuthConfig,
    ServerConfig,
    default_config_path,
    load_config,
)
from mcph.doctor import (
    format_report,
    format_rules,
    format_server_inspect,
    format_server_inspect_json,
    format_server_inspect_schema,
    run_doctor,
)
from mcph.eval import (
    EvalError,
    Runner,
    Suite,
    build_run_report,
    check_traces,
    diff_reports,
    fail_unscored,
    format_diff,
    format_diff_markdown,
    format_junit,
    format_prompt_result,
    format_results,
    default_report_path,
    format_run_report,
    load_suite,
    read_run_report,
    report_results,
    run_failed,
    write_file,
)
from mcph.eval.checks import EvalCheck, require_judge
from mcph.eval.config import SuiteConfig
from mcph.eval.judge_backend import check_installed
from mcph.eval.judge_cache import CACHE_DIR
from mcph.eval.judging import Chosen, choose_judge, collect_batch_report
from mcph.eval.json_report import BatchEntry
from mcph.eval.live import chosen_suites, plan_prompt, plan_run, run_plan
from mcph.eval.packs import pack_eval_checks, pack_rubrics
from mcph.eval.rubric import ResolvedRubric
from mcph.extensions import (
    Registry,
    format_packs,
    format_verification,
    load_extensions,
    load_pack_rubrics,
    load_packs,
    verify_pack,
)
from mcph.mcp_client import (
    DEFAULT_TIMEOUT_SECONDS,
    ServerError,
    ServerSnapshot,
    ToolInfo,
    snapshot_server,
)
from mcph.oauth_login import DEFAULT_LOGIN_TIMEOUT_SECONDS, LoginError
from mcph.oauth_login import login as sign_in
from mcph.oauth_m2m import get_client_credentials, obtain_token_with_client_credentials
from mcph.proxy import run_proxy
from mcph.proxy.configured import Plan, ProxyError, plan_for, plan_for_gateway
from mcph.proxy.gateway import server_part_problem
from mcph.proxy.listener import (
    DEFAULT_HOST,
    DEFAULT_PATH,
    DEFAULT_PORT,
    Listen,
    ListenError,
    Transport,
    listen_options,
)
from mcph.scaffold import (
    DEFAULT_EXTENDS,
    ScaffoldError,
    Template,
    render_config,
    write_config,
)
from mcph.server_process import managed_server_process
from mcph.token_store import TokenStore, TokenStoreError
from mcph.trace import (
    Redactor,
    TraceError,
    TraceWriter,
    Upstream,
    analyze,
    check_trace_file,
    default_trace_path,
    format_analysis,
    format_check_json,
    format_check_text,
    new_session_id,
    read_trace,
)
from mcph.trace.text import plural

app = typer.Typer(
    name="mcph",
    help=f"MCP Harness ({__version__}) — diagnostics, real-client proxy, and scored agent evals for MCP servers.",
    no_args_is_help=True,
    context_settings={"help_option_names": ["-h", "--help"]},
)


def version_callback(value: bool) -> None:
    if value:
        typer.echo(f"mcph {__version__}")
        raise typer.Exit()


@dataclass
class AppState:
    """Global options shared by all commands."""

    config_path: Path | None = None


def config_callback(ctx: typer.Context, value: Path | None) -> Path | None:
    if value is not None:
        ctx.ensure_object(AppState).config_path = value
    return value


ConfigOption = Annotated[
    Path | None,
    typer.Option(
        "--config",
        "-c",
        callback=config_callback,
        is_eager=True,
        help="Path to the mcph.yaml config file (default: ./mcph.yaml).",
        show_default=False,
    ),
]


@app.callback()
def main(
    ctx: typer.Context,
    config: ConfigOption = None,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=version_callback,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    ctx.ensure_object(AppState)


@app.command()
def init(
    ctx: typer.Context,
    directory: Annotated[
        Path,
        typer.Argument(help="The project directory (created if it does not exist)."),
    ] = Path("."),
    template: Annotated[
        Template, typer.Option(help="Which starter config to write.")
    ] = Template.MINIMAL,
    extend: Annotated[
        list[str] | None,
        typer.Option(
            "--extend",
            help="A pack whose rules to use: a directory or builtin:<name>. "
            "Repeat for several (default: builtin:core).",
            show_default=False,
        ),
    ] = None,
    server_cmd: Annotated[
        str | None,
        typer.Option(
            help="The command that starts your stdio server, "
            "such as 'uv run python src/server.py'."
        ),
    ] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Overwrite an existing mcph.yaml.")
    ] = False,
    config: ConfigOption = None,
) -> None:
    """Write a starter mcph.yaml into DIRECTORY.

    The file extends the core pack (builtin:core) unless you name other packs with
    --extend. It never overwrites an existing mcph.yaml unless you pass --force.
    Exits with 1 if nothing was written.
    """
    if ctx.ensure_object(AppState).config_path is not None:
        typer.echo("Error: init writes mcph.yaml into DIRECTORY, so -c does not apply", err=True)
        raise typer.Exit(2)
    existed = (directory / DEFAULT_CONFIG_NAME).exists()
    try:
        text = render_config(
            template, extends=extend or DEFAULT_EXTENDS, server_command=server_cmd
        )
        path = write_config(directory, text, force=force)
    except ScaffoldError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from None
    typer.echo(f"{'Overwrote' if existed else 'Created'} {os.path.abspath(path)}")
    if template is Template.OAUTH:
        typer.echo(
            "Edit the server entry, sign in with `mcph server login docs`, "
            "then run `mcph doctor run`."
        )
    else:
        typer.echo("Edit the server entries, then run `mcph doctor run`.")


doctor_app = typer.Typer(
    help="Check the MCP servers in mcph.yaml.",
    no_args_is_help=True,
)
app.add_typer(doctor_app, name="doctor")


@doctor_app.callback()
def doctor_group(ctx: typer.Context, config: ConfigOption = None) -> None:
    pass


@doctor_app.command()
def run(
    ctx: typer.Context,
    timeout: Annotated[
        float,
        typer.Option(
            min=0.1,
            help="Seconds to wait for each server to start and answer.",
        ),
    ] = DEFAULT_TIMEOUT_SECONDS,
    strict: Annotated[
        bool,
        typer.Option(
            "--strict", help="Also exit with 1 if there are warnings (for CI)."
        ),
    ] = False,
    profile: Annotated[
        bool,
        typer.Option(
            "--profile",
            "-p",
            help="Show estimated token budget breakdown for tools on each server.",
        ),
    ] = False,
    config: ConfigOption = None,
) -> None:
    """Check that the configured MCP servers respond.

    Starts stdio servers and connects to http servers (which must already be
    running), then checks what each exposes against the rules of the packs under
    `extends` in mcph.yaml. Without any pack there is no rule.
    Exits with 1 if a server fails (or, with --strict, has warnings), and with 2
    if the config is invalid.
    """
    config_obj = _load_config_or_exit(ctx)
    registry = _load_extensions_or_exit(config_obj)
    report = asyncio.run(run_doctor(config_obj, rules=registry.rules, timeout=timeout))
    typer.echo(format_report(report, config_path=config_obj.path, profile=profile))
    raise typer.Exit(0 if report.passed(strict=strict) else 1)


@doctor_app.command()
def rules(ctx: typer.Context, config: ConfigOption = None) -> None:
    """List the rules of the packs under `extends`, without starting any server.

    Shows every rule with its severity: the default, or what `doctor.rules` in
    mcph.yaml made of it (the default is shown next to a changed one). Without
    a mcph.yaml in the current directory no pack is loaded, so there is no rule.
    """
    config_obj = _load_config_if_present(ctx)
    if config_obj is None:
        typer.echo(format_rules([], {}, config_path=None))
        return
    registry = _load_extensions_or_exit(config_obj)
    typer.echo(format_rules(registry.packs, config_obj.doctor.rules, config_path=config_obj.path))


pack_app = typer.Typer(
    help="Inspect and check the packs that add rules and rubrics.",
    no_args_is_help=True,
)
app.add_typer(pack_app, name="pack")


@pack_app.callback()
def pack_group(ctx: typer.Context, config: ConfigOption = None) -> None:
    pass


@pack_app.command("list")
def list_packs(ctx: typer.Context, config: ConfigOption = None) -> None:
    """List the packs under `extends` with the rules and rubrics each one defines.

    Without a mcph.yaml in the current directory no pack is loaded.
    """
    config_obj = _load_config_if_present(ctx)
    if config_obj is None:
        typer.echo(format_packs([], config_path=None))
        return
    try:
        registry = load_packs(config_obj)
        rubrics = load_pack_rubrics(config_obj).rubrics
    except ConfigError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from None
    typer.echo(format_packs(registry.packs, config_path=config_obj.path, rubrics=rubrics))


@pack_app.command()
def verify(
    path: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=False,
            help="The directory of the pack (the one with mcph-pack.yaml).",
        ),
    ] = Path("."),
    config: ConfigOption = None,
) -> None:
    """Check a pack: its manifest, its rule files and the rules they define, its rubric files.

    This imports the rule files, so it runs the Python of the pack; the rubric
    files are only read. Exits with 1 if the pack has problems (all of them are
    listed), and with 2 if PATH is not a directory.
    """
    report = verify_pack(Path(os.path.abspath(path)))
    typer.echo(format_verification(report, path=str(path)))
    raise typer.Exit(1 if report.problems else 0)


server_app = typer.Typer(
    help="Work with the servers of mcph.yaml.",
    no_args_is_help=True,
)
app.add_typer(server_app, name="server")


@server_app.callback()
def server_group(ctx: typer.Context, config: ConfigOption = None) -> None:
    pass


ServerArgument = Annotated[
    str, typer.Argument(help="Name of the server in mcph.yaml.", show_default=False)
]


@server_app.command()
def login(
    ctx: typer.Context,
    server: ServerArgument,
    timeout: Annotated[
        float,
        typer.Option(
            min=1.0, help="Seconds to wait for the sign-in in the browser to finish."
        ),
    ] = DEFAULT_LOGIN_TIMEOUT_SECONDS,
    config: ConfigOption = None,
) -> None:
    """Sign in to an OAuth server and store its token.

    For servers configured with client credentials, mcph acquires the token
    headlessly without opening a browser. For browser-based OAuth, it opens
    your browser. The token is kept in a file only you can read, and `mcph doctor run`
    uses it.
    """
    config_obj = _load_config_or_exit(ctx)
    target = _oauth_server_or_exit(ctx, server)
    creds = get_client_credentials(target, base_dir=config_obj.base_dir)

    async def _do_login() -> None:
        async with managed_server_process(target, base_dir=config_obj.base_dir, timeout=timeout):
            if creds is not None:
                def announce_m2m(endpoint: str) -> None:
                    typer.echo(
                        f"Acquiring token for {target.name} ({target.url}) from {endpoint} using client_credentials grant"
                    )

                token = await obtain_token_with_client_credentials(
                    target,
                    creds[0],
                    creds[1],
                    timeout=timeout,
                    store=TokenStore(),
                    announce=announce_m2m,
                )
                typer.echo(f"Logged in to {target.name}; the token {token.describe()} (client_credentials grant).")
                return

            typer.echo(f"Signing in to {target.name} ({target.url})")

            def announce(url: str) -> None:
                typer.echo(f"Opening your browser. If it does not open, visit:\n  {url}")

            token = await sign_in(target, TokenStore(), announce=announce, timeout=timeout)
            typer.echo(f"Logged in to {target.name}; the token {token.describe()}.")
            if token.refreshable:
                typer.echo("mcph renews it with the refresh token that the server issued.")
            else:
                typer.echo(
                    "The server issued no refresh token, so you will have to log in again then."
                )

    try:
        asyncio.run(_do_login())
    except ServerError as exc:
        typer.echo(f"Error: {exc.message}", err=True)
        if exc.stderr_tail:
            typer.echo(exc.stderr_tail, err=True)
        raise typer.Exit(1) from None
    except (LoginError, TokenStoreError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from None


@server_app.command()
def status(
    ctx: typer.Context,
    server: Annotated[
        str | None,
        typer.Argument(help="Only this server (default: all OAuth servers).", show_default=False),
    ] = None,
    config: ConfigOption = None,
) -> None:
    """Show which OAuth servers are logged in, when the token expires, and whether a refresh token is kept."""
    config_obj = _load_config_or_exit(ctx)
    if server is not None:
        servers = [_oauth_server_or_exit(ctx, server)]
    else:
        servers = [s for s in config_obj.servers if _uses_oauth(s)]
    if not servers:
        typer.echo("No server in the config uses `auth: {type: oauth}`.")
        return

    store = TokenStore()
    width = max(len(s.name) for s in servers)
    for target in servers:
        creds = get_client_credentials(target, base_dir=config_obj.base_dir)
        try:
            token = asyncio.run(store.load(target))
        except TokenStoreError as exc:
            description = f"unreadable: {exc}"
        else:
            if token is None:
                description = "not logged in"
            else:
                grant = "client_credentials grant" if creds is not None else ("refresh token stored" if token.refreshable else "no refresh token")
                description = f"logged in; the token {token.describe()}; {grant}"
        typer.echo(f"{target.name:<{width}}  {description}")


@server_app.command()
def logout(ctx: typer.Context, server: ServerArgument, config: ConfigOption = None) -> None:
    """Delete the stored token of an OAuth server."""
    target = _oauth_server_or_exit(ctx, server)
    if TokenStore().delete(target):
        typer.echo(f"Logged out of {target.name}.")
    else:
        typer.echo(f"{target.name} was not logged in.")


@server_app.command(name="inspect")
def inspect(
    ctx: typer.Context,
    server: Annotated[
        str,
        typer.Argument(
            help="Name of the server in mcph.yaml (or 'gateway' for all servers).",
            show_default=False,
        ),
    ],
    profile: Annotated[
        bool,
        typer.Option(
            "--profile",
            "-p",
            help="Show estimated token weight breakdown for tools and schemas.",
        ),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Output server inspection details and schemas as JSON.",
        ),
    ] = False,
    schema_only: Annotated[
        bool,
        typer.Option(
            "--schema",
            help="Output only the input JSON schemas of the tools.",
        ),
    ] = False,
    timeout: Annotated[
        float,
        typer.Option(
            min=0.1,
            help="Seconds to wait for the server to start and answer.",
        ),
    ] = DEFAULT_TIMEOUT_SECONDS,
    config: ConfigOption = None,
) -> None:
    """Inspect an MCP server, its tools, parameter schemas, and estimated token footprint."""
    config_obj = _load_config_or_exit(ctx)

    async def _inspect_single(target: ServerConfig) -> ServerSnapshot:
        return await snapshot_server(target, cwd=config_obj.base_dir, timeout=timeout)

    async def _inspect_gateway() -> ServerSnapshot:
        if not config_obj.servers:
            typer.echo("Error: no servers configured in mcph.yaml", err=True)
            raise typer.Exit(2)
        all_tools: list[ToolInfo] = []
        started = time.perf_counter()
        for s in config_obj.servers:
            snap = await snapshot_server(s, cwd=config_obj.base_dir, timeout=timeout)
            for tool in snap.tools:
                prefixed_name = (
                    f"{s.name}_{tool.name}"
                    if len(config_obj.servers) > 1
                    else tool.name
                )
                all_tools.append(
                    ToolInfo(
                        name=prefixed_name,
                        description=tool.description,
                        title=tool.title,
                        input_schema=tool.input_schema,
                        output_schema=tool.output_schema,
                        annotations=tool.annotations,
                        estimated_tokens=tool.estimated_tokens,
                    )
                )
        elapsed = time.perf_counter() - started
        return ServerSnapshot(
            server_name="gateway",
            server_version=None,
            protocol_version="2024-11-05",
            startup_seconds=elapsed,
            tools=tuple(all_tools),
            transport="gateway",
        )

    try:
        if server == "gateway":
            snapshot = asyncio.run(_inspect_gateway())
        else:
            target_server = _find_server_or_exit(config_obj, server)
            snapshot = asyncio.run(_inspect_single(target_server))
    except ServerError as exc:
        typer.echo(f"Error: {exc.message}", err=True)
        if exc.stderr_tail:
            typer.echo(exc.stderr_tail, err=True)
        raise typer.Exit(1) from None

    if json_output:
        typer.echo(format_server_inspect_json(snapshot, server))
    elif schema_only:
        typer.echo(format_server_inspect_schema(snapshot))
    else:
        typer.echo(format_server_inspect(snapshot, server, profile=profile))


def _load_config_or_exit(ctx: typer.Context) -> Config:
    state = ctx.ensure_object(AppState)
    try:
        return load_config(state.config_path)
    except ConfigError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from None


def _load_extensions_or_exit(config: Config) -> Registry:
    try:
        return load_extensions(config)
    except ConfigError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from None


def _load_config_if_present(ctx: typer.Context) -> Config | None:
    """The config; ``None`` if none was asked for and ``./mcph.yaml`` does not exist."""
    state = ctx.ensure_object(AppState)
    if state.config_path is None and not default_config_path().exists():
        return None
    return _load_config_or_exit(ctx)


def _uses_oauth(server: ServerConfig) -> TypeGuard[HttpServerConfig]:
    return isinstance(server, HttpServerConfig) and isinstance(
        server.auth, OAuthAuthConfig | ClientCredentialsAuthConfig
    )


def _find_server_or_exit(config: Config, name: str) -> ServerConfig:
    for server in config.servers:
        if server.name == name:
            return server
    known = ", ".join(s.name for s in config.servers)
    typer.echo(
        f"Error: no server named {name!r} in {config.path} (known: {known})",
        err=True,
    )
    raise typer.Exit(2)


def _oauth_server_or_exit(ctx: typer.Context, name: str) -> HttpServerConfig:
    server = _find_server_or_exit(_load_config_or_exit(ctx), name)
    if not _uses_oauth(server):
        typer.echo(
            f"Error: server {name!r} does not use OAuth login "
            "(it needs `transport: http` and `auth: {type: oauth}` or `auth: {type: client_credentials}`)",
            err=True,
        )
        raise typer.Exit(2)
    return server


@app.command()
def proxy(
    ctx: typer.Context,
    command: Annotated[
        list[str] | None,
        typer.Argument(
            help="The command that starts the stdio server, after `--` "
            "(for example: -- uv run python src/server.py).",
            show_default=False,
        ),
    ] = None,
    target: Annotated[
        str | None,
        typer.Option(
            "--target",
            help="A server of mcph.yaml to proxy (or 'gateway' for all servers), instead of a command: a stdio server "
            "runs with its environment, an http server is reached with its auth.",
            show_default=False,
        ),
    ] = None,
    server: Annotated[
        str | None,
        typer.Option(
            "--server",
            help="Deprecated alias for --target.",
            hidden=True,
            show_default=False,
        ),
    ] = None,
    gateway: Annotated[
        bool,
        typer.Option(
            "--gateway",
            help="Serve every server of mcph.yaml behind one endpoint: the names of tools and "
            # No brackets in a help text: depending on the version of Typer, rich takes
            # [gateway] for markup and drops it, or an escape of it shows as it is.
            "prompts get the name of their server in front (orders_get_order). Needs the "
            "gateway extra of mcph.",
        ),
    ] = False,
    namespace_tools: Annotated[
        bool | None,
        typer.Option(
            "--namespace-tools/--no-namespace-tools",
            help="With --gateway or --target gateway: put the server's name in front of tools and prompts (the "
            "default), or leave the names as the servers have them, so that collisions can be "
            "tried: the first server of mcph.yaml wins.",
            show_default=False,
        ),
    ] = None,
    transport: Annotated[
        Transport,
        typer.Option(
            "--transport",
            help="How the client reaches the proxy: on the standard input and output "
            "(stdio), or by URL over Streamable HTTP (http, for a server of mcph.yaml "
            "with transport http, or for the gateway).",
        ),
    ] = Transport.STDIO,
    host: Annotated[
        str | None,
        typer.Option(
            "--host",
            help=f"With --transport http: the address to listen on (default: {DEFAULT_HOST}). "
            "Only a loopback address, unless --allow-remote is given.",
            show_default=False,
        ),
    ] = None,
    port: Annotated[
        int | None,
        typer.Option(
            "--port",
            help=f"With --transport http: the port (default: {DEFAULT_PORT}). 0 picks a free one; "
            "the URL is printed, and written to --ready-file.",
            show_default=False,
        ),
    ] = None,
    path: Annotated[
        str | None,
        typer.Option(
            "--path",
            help=f"With --transport http: the URL path of the endpoint (default: {DEFAULT_PATH}).",
            show_default=False,
        ),
    ] = None,
    ready_file: Annotated[
        Path | None,
        typer.Option(
            "--ready-file",
            help="With --transport http: a file that gets the URL once the proxy accepts "
            "connections, for a program that starts the proxy and has to wait for it.",
            show_default=False,
        ),
    ] = None,
    allow_remote: Annotated[
        bool,
        typer.Option(
            "--allow-remote",
            help="With --transport http: allow a --host that is not a loopback address. The "
            "proxy sends your login of the server, so anyone who can reach it can use it.",
        ),
    ] = False,
    trace_out: Annotated[
        Path | None,
        typer.Option(
            "--trace-out",
            help="Where to write the trace (default: .mcph/traces/<session>.jsonl next "
            "to mcph.yaml, or in the current directory).",
            show_default=False,
        ),
    ] = None,
    no_redact: Annotated[
        bool,
        typer.Option("--no-redact", help="Do not hide secrets in the trace."),
    ] = False,
    config: ConfigOption = None,
) -> None:
    """Record the traffic between an MCP client and a server.

    Give the server as a command after `--` (a stdio server, passed on byte
    for byte): mcph proxy -- uv run python src/server.py

    Or name a server of mcph.yaml with --target. A stdio one runs with the
    command, directory and environment of its entry; an http one is reached
    with its auth (an OAuth login is renewed as it expires). Put it in a
    client's config: mcph -c /path/to/mcph.yaml proxy --target docs

    A client that connects by URL needs --transport http, for a server of
    mcph.yaml that is itself an http server: mcph proxy --target docs
    --transport http --port 8081 serves it at http://127.0.0.1:8081/mcp.
    The proxy runs until SIGINT or SIGTERM and records everything in one trace.

    With --target gateway (or --gateway) the client sees every server of mcph.yaml at once, over
    stdio or by URL: mcph -c mcph.yaml proxy --target gateway. The names of tools
    and prompts get their server's name in front. The trace holds what the
    client and the gateway say to each other, and the traffic between the
    gateway and each server. It needs the gateway extra of mcph; without it
    the command says how to install it.

    The frames are written to a trace (see https://mcp-harness-io.github.io/mcph/latest/reference/trace-format/). With
    stdio, only the server's output goes to stdout. A stdio server's stderr is
    the proxy's stderr, signals are passed on to it, and the proxy exits with
    its exit code.
    """
    target_name = target or server
    if target is not None and server is not None and target != server:
        typer.echo("Error: --target and --server cannot specify different targets", err=True)
        raise typer.Exit(2)
    if target_name == "gateway":
        gateway = True
        target_name = None
    if target_name is not None and command:
        typer.echo("Error: give either --target NAME or a command after `--`, not both", err=True)
        raise typer.Exit(2)
    if gateway and (target_name is not None or command):
        typer.echo(
            "Error: --gateway serves every server of mcph.yaml: leave out --target and the command after `--`",
            err=True,
        )
        raise typer.Exit(2)
    if namespace_tools is not None and not gateway:
        typer.echo("Error: --namespace-tools and --no-namespace-tools only with --gateway", err=True)
        raise typer.Exit(2)
    if target_name is None and not command and not gateway:
        typer.echo(
            "Error: give the server command after `--`, for example: "
            "mcph proxy -- uv run python src/server.py, "
            "or a server of mcph.yaml with --target NAME, or every server with --target gateway (or --gateway)",
            err=True,
        )
        raise typer.Exit(2)
    listen = _listen_or_exit(
        transport,
        command=command,
        host=host,
        port=port,
        path=path,
        ready_file=ready_file,
        allow_remote=allow_remote,
    )
    state = ctx.ensure_object(AppState)
    if gateway:
        if (problem := server_part_problem()) is not None:  # the extra is not installed: start nothing
            typer.echo(f"Error: {problem}", err=True)
            raise typer.Exit(2)
        config_obj = _load_config_or_exit(ctx)
        try:
            plan = plan_for_gateway(
                config_obj,
                listen=listen,
                namespace_tools=True if namespace_tools is None else namespace_tools,
            )
        except ProxyError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(1) from None
        base = config_obj.base_dir
    elif target_name is not None:
        config_obj = _load_config_or_exit(ctx)
        target_server = _find_server_or_exit(config_obj, target_name)
        if listen is not None and not isinstance(target_server, HttpServerConfig):
            typer.echo(
                f"Error: --transport http serves a server with `transport: http`, and {target_name!r} "
                "is a stdio server (a stdio server behind a URL is not supported yet: leave out "
                "--transport http to use it through the standard input and output)",
                err=True,
            )
            raise typer.Exit(2)
        try:
            plan = plan_for(target_server, config_obj.base_dir, listen=listen)
        except ProxyError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(1) from None
        base = config_obj.base_dir
    else:
        assert command is not None
        plan = Plan(
            upstream=Upstream(transport="stdio", command=list(command)),
            proxy_mode="passthrough",
            secrets=(),
            start=partial(run_proxy, command),
        )
        base = state.config_path.parent if state.config_path else Path.cwd()
    session_id = new_session_id()
    path_of_trace = trace_out or default_trace_path(base, session_id)
    trace = TraceWriter(
        path_of_trace,
        proxy_mode=plan.proxy_mode,
        upstream=plan.upstream,
        upstreams=plan.upstreams or None,
        namespace_tools=plan.namespace_tools,
        redactor=Redactor(plan.secrets, enabled=not no_redact),
        session_id=session_id,
    )
    try:
        trace.start()
    except TraceError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from None
    typer.echo(f"mcph proxy: recording to {path_of_trace}", err=True)
    if gateway:
        kinds = ", ".join(f"{u.name} ({u.transport})" for u in plan.upstreams)
        typer.echo(f"mcph proxy: starting the gateway for {kinds}", err=True)
    elif target_name is not None:
        typer.echo(f"mcph proxy: proxying the server {target_name} ({target_server.transport})", err=True)
    raise typer.Exit(plan.start(trace))


def _listen_or_exit(
    transport: Transport,
    *,
    command: list[str] | None,
    host: str | None,
    port: int | None,
    path: str | None,
    ready_file: Path | None,
    allow_remote: bool,
) -> Listen | None:
    """The options of ``--transport http``; ``None`` for stdio. Ends the command if they do not fit."""
    given = {
        "--host": host,
        "--port": port,
        "--path": path,
        "--ready-file": ready_file,
        "--allow-remote": allow_remote or None,
    }
    if transport is Transport.STDIO:
        stray = [name for name, value in given.items() if value is not None]
        if stray:
            typer.echo(f"Error: {', '.join(stray)} only with --transport http", err=True)
            raise typer.Exit(2)
        return None
    if command:
        typer.echo(
            "Error: --transport http serves a server of mcph.yaml: give --target NAME, "
            "not a command after `--`",
            err=True,
        )
        raise typer.Exit(2)
    try:
        return listen_options(
            host=host, port=port, path=path, ready_file=ready_file, allow_remote=allow_remote
        )
    except ListenError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from None


trace_app = typer.Typer(
    help="Look at the traces that `mcph proxy` records.",
    no_args_is_help=True,
)
app.add_typer(trace_app, name="trace")


@trace_app.callback()
def trace_group(ctx: typer.Context, config: ConfigOption = None) -> None:
    pass


@trace_app.command("print")
def print_trace(
    file: Annotated[
        Path,
        typer.Argument(
            exists=True,
            dir_okay=False,
            help="A trace that `mcph proxy` wrote (a .jsonl file).",
            show_default=False,
        ),
    ],
    config: ConfigOption = None,
) -> None:
    """Print what a trace says, in plain words.

    The session (how it ended, the servers, the client), the tools the
    client was offered, every tool call with its arguments, how it ended
    and how long it took, and what went wrong: error answers, requests
    that were never answered, frames that are not JSON-RPC.

    A tool is named server.tool; behind a gateway the name the client
    used is shown next to it. Exits with 0 when the trace could be read
    (the problems it lists do not change that), and with 1 when it could
    not.
    """
    try:
        events = read_trace(file)
    except TraceError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from None
    try:
        analysis = analyze(events)
    except TraceError as exc:
        typer.echo(f"Error: {file}: {exc}", err=True)
        raise typer.Exit(1) from None
    typer.echo(format_analysis(analysis, path=str(file)))


class CheckFormat(StrEnum):
    TEXT = "text"
    JSON = "json"


@trace_app.command("check")
def check_trace_cmd(
    files: Annotated[
        list[Path],
        typer.Argument(
            exists=True,
            dir_okay=False,
            help="One or more trace files (.jsonl) to validate.",
            show_default=False,
        ),
    ],
    strict: Annotated[
        bool,
        typer.Option(
            "--strict",
            help="Fail if any tool call returned an error or request timed out.",
        ),
    ] = False,
    format: Annotated[
        CheckFormat,
        typer.Option(
            "--format",
            help="Output format: text or json.",
        ),
    ] = CheckFormat.TEXT,
    config: ConfigOption = None,
) -> None:
    """Validate trace files for schema, protocol, lifecycle, and integrity rules.

    Checks that recorded sessions match the trace event JSON Schema, have
    monotonic sequence IDs and timestamps, started and completed cleanly with exit
    code 0, paired all requests with responses, and adhered to tool input schemas.

    Exits with 0 when all traces pass validation, 1 when any trace fails or is
    corrupted, and 2 for bad arguments or missing files.
    """
    results = [check_trace_file(file, strict=strict) for file in files]
    if format == CheckFormat.JSON:
        typer.echo(format_check_json(results))
    else:
        typer.echo(format_check_text(results))
    failed = any(not r.valid for r in results)
    raise typer.Exit(1 if failed else 0)


eval_app = typer.Typer(
    help="Run eval suites or check traces against suite expectations.",
    no_args_is_help=True,
)
app.add_typer(eval_app, name="eval")


@eval_app.callback()
def eval_group(ctx: typer.Context, config: ConfigOption = None) -> None:
    pass


@eval_app.command("run")
def eval_run(
    ctx: typer.Context,
    suites: Annotated[
        list[str] | None,
        typer.Argument(
            help="The suites to run: their names in `eval.suites` of mcph.yaml (all of them when none is given). "
            "With --trace the suite whose checks the trace is held against: a name, or a suite file.",
            show_default=False,
        ),
    ] = None,
    trace: Annotated[
        list[Path] | None,
        typer.Option(
            "--trace",
            exists=True,
            dir_okay=True,
            help="A recorded trace (or directory of traces) to check, instead of running the tasks. Repeat it for several.",
            show_default=False,
        ),
    ] = None,
    task: Annotated[
        str | None,
        typer.Option(
            "--task",
            help="The task to run, or whose expectations a trace is held against "
            "(a trace needs it when the suite has several).",
            show_default=False,
        ),
    ] = None,
    agent: Annotated[
        list[str] | None,
        typer.Option(
            "--agent",
            help="Run with these agents of mcph.yaml (or presets): a name, or a comma-separated list "
            "(replaces the agents of the matrix).",
            show_default=False,
        ),
    ] = None,
    runner: Annotated[
        list[str] | None,
        typer.Option(
            "--runner",
            help="Deprecated alias for --agent.",
            hidden=True,
            show_default=False,
        ),
    ] = None,
    model: Annotated[
        list[str] | None,
        typer.Option(
            "--model",
            help="Run with these models, for the agents that take one: a name, or a comma-separated list "
            "(replaces the models of the matrix).",
            show_default=False,
        ),
    ] = None,
    target: Annotated[
        list[str] | None,
        typer.Option(
            "--target",
            help="Run against these servers of mcph.yaml, or `gateway` for all of them: a name, or a "
            "comma-separated list (replaces the targets of the matrix).",
            show_default=False,
        ),
    ] = None,
    repeat: Annotated[
        int | None,
        typer.Option(
            "--repeat",
            min=1,
            help="Run every task this many times in each cell, whatever `repeat` the tasks and the "
            "suites have: an agent does not do the same thing every time.",
            show_default=False,
        ),
    ] = None,
    judge: Annotated[
        str | None,
        typer.Option(
            "--judge",
            help="Judge the rubrics of the tasks with this judge of `eval: judges:` in mcph.yaml, instead of the one "
            "the suite names or the default `eval: judge:`.",
            show_default=False,
        ),
    ] = None,
    no_judge: Annotated[
        bool,
        typer.Option(
            "--no-judge",
            help="Leave the rubrics of the tasks off: they are listed as OFF and do not count, and no judge is asked.",
        ),
    ] = False,
    no_cache: Annotated[
        bool,
        typer.Option(
            "--no-cache",
            help="Ask the judge again, whatever it answered before, and keep the new answers (in .mcph/judge/).",
        ),
    ] = False,
    require_scores: Annotated[
        bool,
        typer.Option(
            "--require-scores",
            help="Fail a rubric that was skipped (the judge failed, or nothing could be scored) instead of leaving it out.",
        ),
    ] = False,
    batch: Annotated[
        bool,
        typer.Option(
            "--batch",
            help="Use provider Batch APIs for rubric judging (50% token discount).",
        ),
    ] = False,
    batch_submit: Annotated[
        bool,
        typer.Option(
            "--batch-submit",
            help="Submit uncached rubric judgments to provider Batch APIs, write a partial report, and exit.",
        ),
    ] = False,
    report: Annotated[
        Path | None,
        typer.Option(
            "--report",
            help="Write the results as a JSON report to this file (its format: "
            "https://mcp-harness-io.github.io/mcph/latest/reference/run-report/), instead of to "
            ".mcph/evals/<run>-<suites>.json, where a run of the tasks writes it by default. "
            "With --trace nothing is written unless this is given.",
            show_default=False,
        ),
    ] = None,
    junit: Annotated[
        Path | None,
        typer.Option(
            "--junit",
            help="Also write the results as JUnit XML to this file, for the test reports of CI.",
            show_default=False,
        ),
    ] = None,
    config: ConfigOption = None,
) -> None:
    """Check recorded traces, or run the suites of mcph.yaml with an agent, and say what failed.

    mcph eval run --trace FILE holds a trace against the session checks, which
    need no task: every call worked, the arguments fit the schema of the
    tool, no tool was called that the client was not offered, and so on.
    With a SUITE you set their limits and say what a task expects (tools
    that must, or must not, be called; at most so many calls).

    mcph eval run [SUITE...] without --trace runs the tasks of the suites
    that `eval.suites` of mcph.yaml names (all of them when none is named), one
    after the other, and checks each session. Each suite has its own
    target, `runners` and `matrix` of agents, models and targets: every
    task runs in each cell of it, `repeat` times when the task or its
    suite says so (--repeat chooses): a task passes in a cell when its
    pass rate, the share of its runs that passed, reaches its `pass_rate`
    or that of its suite (by default every run). --agent, --model and
    --target choose what to run instead. The preset `claude` runs
    `claude -p` in a sandbox: with the server under test and nothing
    else, not your own MCP servers. The preset `codex` runs `codex exec`
    the same way, as far as codex lets mcph check what it has.

    A task may name rubrics, of its suite file or (by their id, with a
    dot) of a pack under `extends`: weighted yes/no criteria that a judge
    answers, giving a score. A rubric of a pack is only read from its
    YAML file: no code of a pack runs. The judge is one of `eval: judges:`
    in mcph.yaml (`claude`, `codex` or a command), chosen by the suite,
    by `eval: judge:`, or by --judge; it is asked once the runs are made,
    and what it answered is kept in .mcph/judge/, so the same run is not
    judged twice (--no-cache asks again). A task that names a rubric with
    no judge is refused before anything runs, unless --no-judge leaves the
    rubrics off (listed as OFF). With --trace the judge is read from
    mcph.yaml in the same way. A judge that fails leaves its rubric
    skipped, and does not fail the run; --require-scores makes a skipped
    rubric a failure. When tasks are repeated or run in several cells,
    the mean score of each rubric of each task in each cell is printed
    after the results of the runs.

    The results of a run are also written, as a JSON report, to
    .mcph/evals/<run>-<suites>.json next to mcph.yaml, and the line that
    says so is on the standard error. --report chooses the file instead;
    a check of recorded traces writes a report only with --report.

    A check says OK, FAIL (with every problem), SKIP (the trace does not
    have what the check needs) or OFF (the suite switched it off). Exits
    with 0 when no check failed (when every task passed in every cell, if
    it was run), 1 when one did, and 2 when it could not run: a suite, a trace or mcph.yaml that cannot be read, an unknown
    suite, task, agent, judge or target, a rubric with no judge, an agent
    or a judge that cannot be started, one that breaks the sandbox, or a
    file for --report or --junit that cannot be written (the results are
    printed first).
    """
    given = list(suites or [])
    chosen_agents = agent or runner
    chosen = {"--agent": chosen_agents, "--model": model, "--target": target, "--repeat": repeat}

    def say(message: str) -> None:
        typer.echo(f"mcph eval: {message}", err=True)

    try:
        if judge is not None and no_judge:
            raise EvalError("--judge and --no-judge cannot be used together: --no-judge asks no judge")
        if require_scores and no_judge:
            raise EvalError("--require-scores and --no-judge cannot be used together: --no-judge leaves the rubrics off, so none is scored")
        if batch_submit and no_judge:
            raise EvalError("--batch-submit and --no-judge cannot be used together: --no-judge leaves the rubrics off, so none is submitted")
        if trace:
            if used := [flag for flag, values in chosen.items() if values]:
                raise EvalError(f"{', '.join(used)}: only for running the tasks, not for checking a trace")
            if batch_submit:
                raise EvalError("--batch-submit: only for running the tasks, not for checking a trace")
            if task is not None and not given:
                raise EvalError("--task names a task of a suite: give the suite")
            if len(given) > 1:
                raise EvalError("a trace is held against one suite: give one name or one file")
            suite, suite_name, entry = _suite_to_hold(ctx, given[0]) if given else (None, None, None)
            packs = _pack_rubrics_to_hold(ctx, suite, task)
            custom_checks = _pack_eval_checks_to_hold(ctx, suite, task)
            judge_of, cache_dir = _judge_to_hold(ctx, suite, suite_name, task, entry, packs, judge, no_judge)
            results = check_traces(
                trace,
                suite,
                task,
                suite_name=suite_name,
                no_judge=no_judge,
                pack_rubrics=packs,
                custom_checks=custom_checks,
                judge=judge_of,
                cache_dir=cache_dir,
                use_cache=not no_cache,
                progress=say,
            )
            submitted_batches = []
        else:
            config_obj = _load_config_or_exit(ctx)
            plan = plan_run(
                config_obj,
                chosen_suites(config_obj, given),
                runners=_names(chosen_agents),
                models=_names(model),
                targets=_names(target),
                repeat=repeat,
                task_id=task,
                no_judge=no_judge,
                judge=judge,
                use_cache=not no_cache,
                batch=batch,
                batch_submit=batch_submit,
            )
            say(plan.describe())
            results = run_plan(config_obj, plan, progress=say)
            submitted_batches = getattr(plan, "submitted_batches", [])
            if report is None:
                report = default_report_path(config_obj.base_dir, plan.run_id, (run.suite.name for run in plan.runs))
    except EvalError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from None
    if require_scores:
        results = fail_unscored(results)
    typer.echo(format_results(results))
    try:
        if report is not None:
            write_file(report, format_run_report(build_run_report(results, batches=submitted_batches or None)))
            say(f"the report is in {_shown(report)}")
        if junit is not None:
            write_file(junit, format_junit(results))
    except EvalError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from None
    if batch_submit and submitted_batches:
        for b in submitted_batches:
            say(f"batch {b.id} submitted ({b.asks_count} judgments via {b.provider}). To collect results: mcph report judge {_shown(report)}")
        raise typer.Exit(0)
    raise typer.Exit(1 if run_failed(results) else 0)


agent_app = typer.Typer(
    help="Test and inspect AI agents against MCP servers.",
    no_args_is_help=True,
)
app.add_typer(agent_app, name="agent")


@agent_app.callback()
def agent_group(ctx: typer.Context, config: ConfigOption = None) -> None:
    pass


@agent_app.command("test")
def agent_test(
    ctx: typer.Context,
    prompt: Annotated[
        str | None,
        # Not `required`: older Typers with a newer Click do not refuse a missing one, so it is refused below.
        typer.Option("--prompt", help="What to ask the agent. Required.", show_default=False),
    ] = None,
    agent: Annotated[
        str | None,
        typer.Option("--agent", help="The agent: a name from `agents:` in mcph.yaml, or a preset (`claude` or `codex`).", show_default=False),
    ] = None,
    runner: Annotated[
        str | None,
        typer.Option("--runner", help="Deprecated alias for --agent.", hidden=True, show_default=False),
    ] = None,
    model: Annotated[
        str | None,
        typer.Option("--model", help="The model, as the agent names it (default: the agent's own choice).", show_default=False),
    ] = None,
    target: Annotated[
        str | None,
        typer.Option(
            "--target",
            help="The server of mcph.yaml to give the agent, or `gateway` for all of them "
            "(default: the only server, or the gateway when there are several).",
            show_default=False,
        ),
    ] = None,
    timeout: Annotated[
        float | None,
        typer.Option("--timeout", help="Seconds the agent may take (default: 120).", show_default=False),
    ] = None,
    max_turns: Annotated[
        int | None,
        typer.Option("--max-turns", help="Only for `claude`: the turns it may take (default: 10).", show_default=False),
    ] = None,
    max_budget_usd: Annotated[
        float | None,
        typer.Option("--max-budget-usd", help="Only for `claude`: what the run may cost, in dollars (default: 1).", show_default=False),
    ] = None,
    config: ConfigOption = None,
) -> None:
    """Run one prompt with an agent against a server of mcph.yaml, or the gateway.

    It is `mcph eval run` for one task that is no part of a suite: the agent
    (`claude` or `codex`, or an agent from `agents:` in mcph.yaml) runs in the same sandbox, in an empty directory
    with the server under test and nothing else, not your own MCP servers.
    It starts `mcph proxy` itself, so the session is recorded to
    .mcph/traces/, and mcph shows the answer in full, the tools it was
    offered and the calls it made (as `mcph trace print` does), and the
    session checks that failed.

    The progress goes to the standard error, the result to the standard
    output. Exits with 0 when no check failed, 1 when one did, and 2 when
    it could not run: no --prompt, mcph.yaml that cannot be read, an unknown
    agent or target, an agent that is not installed or cannot be started, one that
    breaks the sandbox, or a limit that does not fit the agent.
    """
    if prompt is None:
        typer.echo("Error: --prompt is required: what to ask the agent", err=True)
        raise typer.Exit(2)
    if agent is not None and runner is not None and agent != runner:
        typer.echo("Error: --agent and --runner cannot specify different agents", err=True)
        raise typer.Exit(2)
    agent_name = agent or runner or "claude"
    config_obj = _load_config_or_exit(ctx)
    try:
        plan = plan_prompt(
            config_obj, prompt, runner=agent_name, model=model, target=target, timeout=timeout, max_turns=max_turns, max_budget_usd=max_budget_usd
        )
        cell = plan.runs[0].cell
        agent_label = cell.runner + (f" ({cell.model})" if cell.model else "")
        typer.echo(f"mcph agent test: running {agent_label} against {cell.target}: {_limits(cell.runner_settings)}", err=True)
        (result,) = run_plan(config_obj, plan)
    except EvalError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from None
    typer.echo(format_prompt_result(result, analyze(read_trace(Path(result.path)))))
    raise typer.Exit(1 if run_failed([result]) else 0)


def _shown(path: Path) -> Path:
    """``path`` relative to the current directory when it is under it, as the user would type it."""
    try:
        return path.relative_to(Path.cwd())
    except ValueError:
        return path


def _limits(runner: Runner) -> str:
    """What stops a run of ``runner``, for the line that says it is about to start."""
    limits = [f"at most {runner.timeout:g} s"]
    if runner.preset == "claude":
        limits += [plural(runner.max_turns, "turn"), f"${runner.max_budget_usd:g}"]
    return ", ".join(limits)


report_app = typer.Typer(
    help="Work with the run reports that `mcph eval` writes.",
    no_args_is_help=True,
)
app.add_typer(report_app, name="report")


@report_app.callback()
def report_group(ctx: typer.Context, config: ConfigOption = None) -> None:
    pass


@report_app.command("print")
def report_print(
    file: Annotated[
        Path,
        typer.Argument(
            exists=True,
            dir_okay=False,
            help="A run report: the file of `mcph eval run --report`.",
            show_default=False,
        ),
    ],
    config: ConfigOption = None,
) -> None:
    """Print a run report as `mcph eval run` printed it.

    The same text, made by the same code: a block for each run (how it
    went, what the agent answered, every check), the grid of how each
    task did in each cell, and the count of the traces that failed. The
    progress that `mcph eval run` writes to the standard error while it runs
    is not in a report, and is not printed.

    Exits with 0 when the report could be read, whatever it says (it shows
    the results, it does not judge them), and with 2 when it could not: a
    file that is not a run report, or is of a version this mcph does not
    read.
    """
    try:
        results = report_results(read_run_report(file))
    except EvalError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from None
    typer.echo(format_results(results))


@report_app.command("diff")
def report_diff(
    base: Annotated[
        Path,
        typer.Argument(
            exists=True,
            dir_okay=False,
            help="The run report to compare with: the file of `mcph eval run --report`, from before the change.",
            show_default=False,
        ),
    ],
    head: Annotated[
        Path,
        typer.Argument(
            exists=True,
            dir_okay=False,
            help="The run report of the change.",
            show_default=False,
        ),
    ],
    cell: Annotated[
        list[str] | None,
        typer.Option(
            "--cell",
            help="Compare only the cells with this id, such as `sonnet/orders` (the option may be repeated).",
            show_default=False,
        ),
    ] = None,
    fail_on_regression: Annotated[
        bool,
        typer.Option(
            "--fail-on-regression",
            help="Exit with 1 when a task that passed in a cell does not pass now (and with --score-drop: when a mean score fell that much).",
        ),
    ] = False,
    score_drop: Annotated[
        float | None,
        typer.Option(
            "--score-drop",
            help="Count a fall of the mean score of a rubric by this much or more (a share of its weight, such as 0.1) as a "
            "regression, though the task still passes.",
            show_default=False,
        ),
    ] = None,
    require_scores: Annotated[
        bool,
        typer.Option(
            "--require-scores",
            help="Exit with 1 when a rubric in a run of HEAD was skipped (its judge failed, or nothing could be scored) and so has no score.",
        ),
    ] = False,
    markdown: Annotated[
        bool,
        typer.Option("--markdown", help="Write GitHub-flavored Markdown, for a pull request comment or $GITHUB_STEP_SUMMARY."),
    ] = False,
    config: ConfigOption = None,
) -> None:
    """Compare two run reports, and say which tasks stopped passing.

    BASE and HEAD are the JSON reports of `mcph eval run --report`. Their
    tasks in cells (a task is told by its suite, its id and its cell) are
    compared. A regression is a task that passed in a cell in BASE and
    does not pass in HEAD, a task passing when its pass rate reaches what
    is asked of it (its `pass_rate`, or that of its suite), so what a
    suite accepts is not a regression. Improvements, and changes of the
    pass rate that leave it as it was whether the task passes, are listed
    too. For a regression, the checks that failed are, and for a rubric
    the criteria that were not met.

    A task that names rubrics has a mean score for each in each cell: the
    means that are not the same are listed. They are not comparable when
    the rubric was judged by another judge or model, with another version
    of the judge prompt, or the rubric changed: that is said, and pass and
    fail are compared all the same. --score-drop X makes a fall of a mean
    by X or more a regression (and an error if no mean can be compared).

    Exits with 0 when the reports could be compared (with
    --fail-on-regression: and there is no regression, nor a score drop),
    with 1 when --fail-on-regression is given and there is a regression,
    or --require-scores is given and a rubric of HEAD has no score, and
    with 2 when they could not be compared: a file that is not a run
    report or is of a version this mcph does not read, a report without
    runs that mcph made, a --cell that neither report has, no task in a
    cell that both have, or a --score-drop that is not between 0 and 1 or
    has no mean score to compare.
    """
    try:
        compared = diff_reports(
            read_run_report(base),
            read_run_report(head),
            base_name=str(base),
            head_name=str(head),
            cells=cell or [],
            score_drop=score_drop,
            require_scores=require_scores,
        )
    except EvalError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from None
    typer.echo(format_diff_markdown(compared) if markdown else format_diff(compared))
    failed = bool(fail_on_regression and (compared.regressions or compared.score_drops)) or bool(compared.unscored)
    raise typer.Exit(1 if failed else 0)


@report_app.command("judge")
def report_judge(
    ctx: typer.Context,
    file: Annotated[
        Path,
        typer.Argument(
            exists=True,
            dir_okay=False,
            help="A run report containing submitted batches (from `mcph eval run --batch-submit`).",
            show_default=False,
        ),
    ],
    timeout: Annotated[
        float,
        typer.Option(
            "--timeout",
            help="How long to wait (in seconds) for pending batches to finish.",
        ),
    ] = 3600.0,
    config: ConfigOption = None,
) -> None:
    """Collect pending batch rubric judgments and finalize the report.

    Polls provider Batch APIs for batches recorded in the report, downloads completed
    verdicts, populates the judge cache, scores the rubrics, and updates the report file.
    """
    def say(message: str) -> None:
        typer.echo(f"mcph report judge: {message}", err=True)

    try:
        report = read_run_report(file)
        if not report.batches:
            raise EvalError(f"{file} has no submitted batches to judge")
        cache_dir = Path.cwd() / CACHE_DIR
        updated_report = asyncio.run(collect_batch_report(report, cache_dir, timeout=timeout, progress=say))
        write_file(file, format_run_report(updated_report))
        say(f"updated report written to {_shown(file)}")
        results = report_results(updated_report)
    except EvalError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from None
    typer.echo(format_results(results))
    raise typer.Exit(1 if run_failed(results) else 0)


def _suite_to_hold(ctx: typer.Context, argument: str) -> tuple[Suite, str, SuiteConfig | None]:
    """The suite that a trace is held against, what the results call it, and its entry in ``eval.suites`` of mcph.yaml
    when it is named by one: a suite file, or the name of a suite of mcph.yaml."""
    if Path(argument).is_file():
        return load_suite(argument), argument, None
    config = _load_config_if_present(ctx)
    if config is None:
        raise EvalError(f"Suite file not found: {argument}")
    for entry in config.eval.suites:
        if entry.name == argument:
            return load_suite(config.base_dir / entry.path), entry.name, entry
    known = ", ".join(entry.name for entry in config.eval.suites) or "none"
    raise EvalError(f"{argument!r} is not a suite file, and not the name of a suite in eval.suites of mcph.yaml (known: {known})")


def _pack_rubrics_to_hold(ctx: typer.Context, suite: Suite | None, task_id: str | None) -> dict[str, ResolvedRubric]:
    """The rubrics of the packs that the task a trace is held against names, found in the packs of mcph.yaml.

    mcph.yaml is read only when the task names one, so a trace is checked as before when it does not."""
    if suite is None:
        return {}
    if task_id is not None or len(suite.tasks) <= 1:
        task = suite.task_named(task_id)
        if task is None or not suite.pack_rubrics_for(task):
            return {}
        tasks = [task]
    else:
        tasks = [t for t in suite.tasks if suite.pack_rubrics_for(t)]
        if not tasks:
            return {}
    return pack_rubrics(_load_config_if_present(ctx), tasks, suites=[suite])


def _pack_eval_checks_to_hold(ctx: typer.Context, suite: Suite | None, task_id: str | None) -> dict[str, EvalCheck]:
    """The custom eval checks of the packs that the task a trace is held against names, found in the packs of mcph.yaml."""
    if suite is None:
        return {}
    if task_id is not None or len(suite.tasks) <= 1:
        task = suite.task_named(task_id)
        if task is None or not task.custom_checks:
            return {}
        tasks = [task]
    else:
        tasks = [t for t in suite.tasks if t.custom_checks]
        if not tasks:
            return {}
    return pack_eval_checks(_load_config_if_present(ctx), tasks)


def _judge_to_hold(
    ctx: typer.Context,
    suite: Suite | None,
    suite_name: str | None,
    task_id: str | None,
    entry: SuiteConfig | None,
    packs: dict[str, ResolvedRubric],
    option: str | None,
    no_judge: bool,
) -> tuple[Chosen | None, Path | None]:
    """The judge for the rubrics of the task that a trace is held against, and where it keeps its answers.

    mcph.yaml is read only when the task names a rubric and a judge is wanted: ``entry`` is the suite's own judge, ``option``
    is ``--judge``. Raises :class:`EvalError` when the task needs a judge and none is to be had."""
    if suite is None or no_judge:
        if option is not None:  # a name that is not a judge is an error, though nothing needs it
            config = _load_config_if_present(ctx)
            if config is None:
                raise EvalError("--judge names a judge of mcph.yaml, and there is no mcph.yaml")
            choose_judge(config, option)
        return None, None

    if task_id is not None or len(suite.tasks) <= 1:
        task = suite.task_named(task_id)
        tasks = [task] if task is not None else []
    else:
        tasks = [t for t in suite.tasks if t.rubrics]

    tasks_needing_judge = [t for t in tasks if t.rubrics]
    if not tasks_needing_judge:
        if option is not None:
            config = _load_config_if_present(ctx)
            if config is None:
                raise EvalError("--judge names a judge of mcph.yaml, and there is no mcph.yaml")
            choose_judge(config, option)
        return None, None

    for task in tasks_needing_judge:
        suite.rubrics_of(task, packs)  # a rubric that cannot be found is the first thing to say

    config = _load_config_if_present(ctx)
    chosen = choose_judge(config, option, entry) if config is not None else None
    if chosen is None or config is None:
        require_judge([(suite_name, task) for task in tasks_needing_judge], config.judges() if config is not None else (), config=config is not None)
    assert chosen is not None and config is not None  # require_judge raised: the task names a rubric
    check_installed(chosen.name, chosen.judge)
    return chosen, config.base_dir / CACHE_DIR


def _names(values: list[str] | None) -> list[str]:
    """What an option that may be repeated and may be a comma-separated list says, as a list."""
    return [name.strip() for value in values or [] for name in value.split(",") if name.strip()]
