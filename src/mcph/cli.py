# src/mcph/cli.py
import asyncio
import os
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Annotated, TypeGuard

import typer

from mcph import __version__
from mcph.config import (
    DEFAULT_CONFIG_NAME,
    Config,
    ConfigError,
    HttpServerConfig,
    OAuthAuthConfig,
    ServerConfig,
    default_config_path,
    load_config,
)
from mcph.doctor import format_report, format_rules, run_doctor
from mcph.extensions import (
    Registry,
    format_packs,
    format_verification,
    load_extensions,
    load_packs,
    verify_pack,
)
from mcph.mcp_client import DEFAULT_TIMEOUT_SECONDS
from mcph.oauth_login import DEFAULT_LOGIN_TIMEOUT_SECONDS, LoginError
from mcph.oauth_login import login as sign_in
from mcph.proxy import run_proxy
from mcph.proxy.configured import Plan, ProxyError, plan_for
from mcph.scaffold import (
    DEFAULT_EXTENDS,
    ScaffoldError,
    Template,
    render_config,
    write_config,
)
from mcph.token_store import TokenStore, TokenStoreError
from mcph.trace import (
    Redactor,
    TraceError,
    TraceWriter,
    Upstream,
    default_trace_path,
    new_session_id,
)

app = typer.Typer(
    name="mcph",
    help="MCP Harness — diagnostics, real-client proxy, and LLM-as-a-judge evals for MCP servers.",
    no_args_is_help=True,
)


@dataclass
class AppState:
    """Global options shared by all commands."""

    config_path: Path | None = None


@app.callback()
def main(
    ctx: typer.Context,
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            "-c",
            help="Path to the mcph.yaml config file (default: ./mcph.yaml).",
        ),
    ] = None,
) -> None:
    ctx.obj = AppState(config_path=config)


@app.command()
def version() -> None:
    """Print the installed mcph version."""
    typer.echo(f"mcph {__version__}")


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
            "Edit the server entry, sign in with `mcph auth login docs`, "
            "then run `mcph doctor run`."
        )
    else:
        typer.echo("Edit the server entries, then run `mcph doctor run`.")


# Not no_args_is_help: with click < 8.2 that exits with 0, and a CI job that still
# calls a bare `mcph doctor` must fail instead of passing without checking anything.
doctor_app = typer.Typer(help="Check the MCP servers in mcph.yaml.")
app.add_typer(doctor_app, name="doctor")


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
) -> None:
    """Check that the configured MCP servers respond.

    Starts stdio servers and connects to http servers (which must already be
    running), then checks what each exposes against the rules of the packs under
    `extends` in mcph.yaml. Without any pack there is no rule.
    Exits with 1 if a server fails (or, with --strict, has warnings), and with 2
    if the config is invalid.
    """
    config = _load_config_or_exit(ctx)
    registry = _load_extensions_or_exit(config)
    report = asyncio.run(run_doctor(config, rules=registry.rules, timeout=timeout))
    typer.echo(format_report(report, config_path=config.path))
    raise typer.Exit(0 if report.passed(strict=strict) else 1)


@doctor_app.command()
def rules(ctx: typer.Context) -> None:
    """List the rules of the packs under `extends`, without starting any server.

    Shows every rule with its severity: the default, or what `doctor.rules` in
    mcph.yaml made of it (the default is shown next to a changed one). Without
    a mcph.yaml in the current directory no pack is loaded, so there is no rule.
    """
    config = _load_config_if_present(ctx)
    if config is None:
        typer.echo(format_rules([], {}, config_path=None))
        return
    registry = _load_extensions_or_exit(config)
    typer.echo(format_rules(registry.packs, config.doctor.rules, config_path=config.path))


pack_app = typer.Typer(
    help="Inspect and check the packs that add rules.", no_args_is_help=True
)
app.add_typer(pack_app, name="pack")


@pack_app.command("list")
def list_packs(ctx: typer.Context) -> None:
    """List the packs under `extends` with the rules each one defines.

    Without a mcph.yaml in the current directory no pack is loaded.
    """
    config = _load_config_if_present(ctx)
    if config is None:
        typer.echo(format_packs([], config_path=None))
        return
    try:
        registry = load_packs(config)
    except ConfigError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from None
    typer.echo(format_packs(registry.packs, config_path=config.path))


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
) -> None:
    """Check a pack: its manifest, its rule files and the rules they define.

    This imports the rule files, so it runs the Python of the pack. Exits with 1
    if the pack has problems (all of them are listed), and with 2 if PATH is not
    a directory.
    """
    report = verify_pack(Path(os.path.abspath(path)))
    typer.echo(format_verification(report, path=str(path)))
    raise typer.Exit(1 if report.problems else 0)


auth_app = typer.Typer(
    help="Sign in to HTTP servers that use OAuth (auth: {type: oauth}).",
    no_args_is_help=True,
)
app.add_typer(auth_app, name="auth")

ServerArgument = Annotated[
    str, typer.Argument(help="Name of the server in mcph.yaml.", show_default=False)
]


@auth_app.command()
def login(
    ctx: typer.Context,
    server: ServerArgument,
    timeout: Annotated[
        float,
        typer.Option(
            min=1.0, help="Seconds to wait for the sign-in in the browser to finish."
        ),
    ] = DEFAULT_LOGIN_TIMEOUT_SECONDS,
) -> None:
    """Sign in to an OAuth server through the browser and store its token.

    The token is kept in a file only you can read, and `mcph doctor run` uses it.
    If the server issues a refresh token, mcph keeps it too and renews the token
    with it when it expires; otherwise run this again then.
    """
    target = _oauth_server_or_exit(ctx, server)
    typer.echo(f"Signing in to {target.name} ({target.url})")

    def announce(url: str) -> None:
        typer.echo(f"Opening your browser. If it does not open, visit:\n  {url}")

    try:
        token = asyncio.run(
            sign_in(target, TokenStore(), announce=announce, timeout=timeout)
        )
    except (LoginError, TokenStoreError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from None
    typer.echo(f"Logged in to {target.name}; the token {token.describe()}.")
    if token.refreshable:
        typer.echo("mcph renews it with the refresh token that the server issued.")
    else:
        typer.echo(
            "The server issued no refresh token, so you will have to log in again then."
        )


@auth_app.command()
def status(
    ctx: typer.Context,
    server: Annotated[
        str | None,
        typer.Argument(help="Only this server (default: all OAuth servers)."),
    ] = None,
) -> None:
    """Show which OAuth servers are logged in, when the token expires, and whether a refresh token is kept."""
    if server is not None:
        servers = [_oauth_server_or_exit(ctx, server)]
    else:
        config = _load_config_or_exit(ctx)
        servers = [s for s in config.servers if _uses_oauth(s)]
    if not servers:
        typer.echo("No server in the config uses `auth: {type: oauth}`.")
        return

    store = TokenStore()
    width = max(len(s.name) for s in servers)
    for target in servers:
        try:
            token = asyncio.run(store.load(target))
        except TokenStoreError as exc:
            description = f"unreadable: {exc}"
        else:
            if token is None:
                description = "not logged in"
            else:
                refresh = "refresh token stored" if token.refreshable else "no refresh token"
                description = f"logged in; the token {token.describe()}; {refresh}"
        typer.echo(f"{target.name:<{width}}  {description}")


@auth_app.command()
def logout(ctx: typer.Context, server: ServerArgument) -> None:
    """Delete the stored token of an OAuth server."""
    target = _oauth_server_or_exit(ctx, server)
    if TokenStore().delete(target):
        typer.echo(f"Logged out of {target.name}.")
    else:
        typer.echo(f"{target.name} was not logged in.")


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
        server.auth, OAuthAuthConfig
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
            "(it needs `transport: http` and `auth: {type: oauth}`)",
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
    server: Annotated[
        str | None,
        typer.Option(
            "--server",
            help="A server of mcph.yaml to proxy, instead of a command: a stdio server "
            "runs with its environment, an http server is reached with its auth.",
            show_default=False,
        ),
    ] = None,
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
) -> None:
    """Record the traffic between an MCP client and a server.

    Give the server as a command after `--` (a stdio server, passed on byte
    for byte): mcph proxy -- uv run python src/server.py

    Or name a server of mcph.yaml with --server. A stdio one runs with the
    command, directory and environment of its entry; an http one is reached
    with its auth (an OAuth login is renewed as it expires). Put it in a
    client's config: mcph -c /path/to/mcph.yaml proxy --server docs

    The frames are written to a trace (see docs/trace-format.md). Only the
    server's output goes to stdout. A stdio server's stderr is the proxy's
    stderr, signals are passed on to it, and the proxy exits with its exit
    code.
    """
    if server is not None and command:
        typer.echo("Error: give either --server NAME or a command after `--`, not both", err=True)
        raise typer.Exit(2)
    if server is None and not command:
        typer.echo(
            "Error: give the server command after `--`, for example: "
            "mcph proxy -- uv run python src/server.py, "
            "or a server of mcph.yaml with --server NAME",
            err=True,
        )
        raise typer.Exit(2)
    state = ctx.ensure_object(AppState)
    if server is not None:
        config = _load_config_or_exit(ctx)
        target = _find_server_or_exit(config, server)
        try:
            plan = plan_for(target, config.base_dir)
        except ProxyError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(1) from None
        base = config.base_dir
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
    path = trace_out or default_trace_path(base, session_id)
    trace = TraceWriter(
        path,
        proxy_mode=plan.proxy_mode,
        upstream=plan.upstream,
        redactor=Redactor(plan.secrets, enabled=not no_redact),
        session_id=session_id,
    )
    try:
        trace.start()
    except TraceError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from None
    typer.echo(f"mcph proxy: recording to {path}", err=True)
    if server is not None:
        typer.echo(f"mcph proxy: proxying the server {server} ({target.transport})", err=True)
    raise typer.Exit(plan.start(trace))


@app.command()
def eval() -> None:
    """Execute mcpchecker task suites and score traces with an LLM judge (coming in 0.4.0)."""
    typer.echo("eval: coming in 0.4.0")
