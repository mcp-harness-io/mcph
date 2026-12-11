"""``mcph proxy --target NAME``: choose how to proxy a server of ``mcph.yaml``.

A ``stdio`` server is run by the raw recorder (:mod:`mcph.proxy.raw`), byte for byte, with
the command, the directory and the environment of its entry. An ``http`` server is reached
by the relay (:mod:`mcph.proxy.relay`) with the authentication of its entry, for a client
that talks stdio, or served on a local URL by the reverse proxy
(:mod:`mcph.proxy.reverse`), for a client that connects by URL. The choice is made, and
everything that can be wrong with the entry (or with the port) is found, *before* a trace
is created: a :class:`Plan` says what the trace is about and how to run.
"""

from __future__ import annotations

import contextlib
import signal
import threading
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from mcp import StdioServerParameters
from mcp.client.stdio import stdio_client

from mcph.config import Config, HttpServerConfig, ServerConfig, StdioServerConfig
from mcph.environment import EnvError, process_environment
from mcph.mcp_client import DEFAULT_TIMEOUT_SECONDS, ServerError
from mcph.proxy import gateway, listener, relay
from mcph.proxy.gateway import Backend, GatewayError, Streams
from mcph.proxy.listener import Listen, ListenError
from mcph.proxy.log import say
from mcph.proxy.raw import run_proxy
from mcph.proxy.recorder import Recorder, end_trace
from mcph.proxy.reverse import ReverseProxy
from mcph.proxy.upstream import HttpUpstream, open_http_upstream
from mcph.server_process import managed_server_process, sync_managed_server_process
from mcph.token_store import TokenStore
from mcph.trace import TraceWriter, Upstream
from mcph.trace.schema import ProxyMode


_SIGNALS = [
    getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, name)
]


def _ignore_signals() -> dict[int, object]:
    if threading.current_thread() is not threading.main_thread():
        return {}
    return {signum: signal.signal(signum, signal.SIG_IGN) for signum in _SIGNALS}


def _restore_signals(previous: dict[int, object]) -> None:
    for signum, handler in previous.items():
        signal.signal(signum, handler)  # type: ignore[arg-type]


class ProxyError(Exception):
    """The server cannot be proxied as its entry stands. The message says why."""


@dataclass(frozen=True)
class Plan:
    """How to proxy one server: what to record about it, and how to run."""

    upstream: Upstream | None
    """What the trace says about the server (``None`` for a gateway, which has ``upstreams``)."""
    proxy_mode: ProxyMode
    secrets: tuple[str, ...]
    """What goes to the server and must not show in the trace."""
    start: Callable[[TraceWriter], int]
    """Run the proxy until it is over, end the trace and return the exit code."""
    upstreams: tuple[Upstream, ...] = ()
    """What the trace says about the servers of a gateway, in the order of ``mcph.yaml``."""
    namespace_tools: bool | None = None
    """For a gateway: whether the names of tools and prompts get the name of their server in front."""


def plan_for(
    server: ServerConfig,
    base_dir: Path,
    *,
    store: TokenStore | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    log: Callable[[str], None] = say,
    listen: Listen | None = None,
) -> Plan:
    """Decide how to proxy ``server``, an entry of the ``mcph.yaml`` in ``base_dir``.

    With ``listen`` the server is served on a local URL instead of through the standard
    streams; the port is taken here (see :func:`mcph.proxy.listener.bind`).

    Raises :class:`ProxyError` if it cannot be done: a file of its environment is missing,
    a variable is not set, a bearer token cannot be had, the port is taken, or a ``stdio``
    server is to be served on a URL (that needs a bridge that is not built).
    """
    if isinstance(server, StdioServerConfig):
        if listen is not None:
            raise ProxyError(
                f"the server {server.name!r} is a stdio server, and only a server with "
                "`transport: http` can be served on a URL"
            )
        return _plan_stdio(server, base_dir, log)
    assert isinstance(server, HttpServerConfig)
    return _plan_http(server, base_dir, store or TokenStore(), timeout, log, listen)


def _plan_stdio(server: StdioServerConfig, base_dir: Path, log: Callable[[str], None]) -> Plan:
    try:
        env = process_environment(server, base_dir)
    except EnvError as exc:
        raise ProxyError(str(exc)) from exc
    command = [server.command, *server.args]
    return Plan(
        upstream=Upstream(transport="stdio", name=server.name, command=command),
        proxy_mode="passthrough",
        secrets=(),
        start=partial(run_proxy, command, env=env, cwd=base_dir, log=log),
    )


def _plan_http(
    server: HttpServerConfig,
    base_dir: Path,
    store: TokenStore,
    timeout: float,
    log: Callable[[str], None],
    listen: Listen | None,
) -> Plan:
    try:
        upstream = open_http_upstream(server, store, timeout=timeout, log=log, base_dir=base_dir)
    except ServerError as exc:
        raise ProxyError(exc.message) from exc
    if listen is not None:
        return _plan_listener(server, upstream, listen, log, base_dir=base_dir, timeout=timeout)

    command = [server.command, *server.args] if server.command is not None else None

    def start(trace: TraceWriter) -> int:
        recorder = Recorder(trace, log)
        recorder.start()
        proc_exit: int | None = None
        try:
            with sync_managed_server_process(server, base_dir, timeout=timeout, log=log) as proc:
                exit_code_result = relay.run(upstream, server.url, recorder, log=log)
                if proc is not None:
                    proc_exit = proc.poll()
                return exit_code_result
        except ServerError as exc:
            log(f"mcph proxy: {exc.message}")
            if exc.stderr_tail:
                log(exc.stderr_tail)
            return 1
        finally:
            saved = _ignore_signals()
            try:
                recorder.stop()
                end_trace(trace, proc_exit)
            finally:
                _restore_signals(saved)

    return Plan(
        upstream=Upstream(transport="http", name=server.name, url=server.url, command=command),
        proxy_mode="reserialized",
        secrets=upstream.secrets,
        start=start,
    )


def _plan_listener(
    server: HttpServerConfig,
    upstream: HttpUpstream,
    listen: Listen,
    log: Callable[[str], None],
    *,
    base_dir: Path,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> Plan:
    try:
        bound = listener.bind(listen)
    except ListenError as exc:
        raise ProxyError(str(exc)) from exc

    command = [server.command, *server.args] if server.command is not None else None

    def start(trace: TraceWriter) -> int:
        recorder = Recorder(trace, log)
        recorder.start()
        app = ReverseProxy(upstream, server.url, recorder, path=listen.path, log=log)
        proc_exit: int | None = None
        try:
            with sync_managed_server_process(server, base_dir, timeout=timeout, log=log) as proc:
                exit_code_result = listener.serve(
                    app, bound, begin_shutdown=app.begin_shutdown, close=app.close, log=log
                )
                if proc is not None:
                    proc_exit = proc.poll()
                return exit_code_result
        except ServerError as exc:
            log(f"mcph proxy: {exc.message}")
            if exc.stderr_tail:
                log(exc.stderr_tail)
            return 1
        finally:
            saved = _ignore_signals()
            try:
                recorder.stop()
                end_trace(trace, proc_exit)
            finally:
                _restore_signals(saved)

    return Plan(
        upstream=Upstream(transport="http", name=server.name, url=server.url, command=command),
        proxy_mode="passthrough",  # the frames are the bytes that went through
        secrets=upstream.secrets,
        start=start,
    )


# --- a gateway ----------------------------------------------------------------------------------------------


def plan_for_gateway(
    config: Config,
    *,
    store: TokenStore | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    log: Callable[[str], None] = say,
    listen: Listen | None = None,
    namespace_tools: bool = True,
) -> Plan:
    """Decide how to run a gateway over every server of ``config``, on stdio or (with ``listen``) a URL.

    Everything that can be wrong with an entry is found here, before a trace is created, and
    the server it concerns is named. That a server can be reached is only known when the
    gateway starts: then it stops with an error that names the server (exit code 1).

    Raises :class:`ProxyError` if it cannot be done.
    """
    token_store = store or TokenStore()
    backends = [_backend(server, config.base_dir, token_store, timeout, log) for server in config.servers]
    bound = None
    if listen is not None:
        try:
            bound = listener.bind(listen)
        except ListenError as exc:
            raise ProxyError(str(exc)) from exc

    def start(trace: TraceWriter) -> int:
        recorder = Recorder(trace, log)
        recorder.start()
        try:
            if bound is None:
                return gateway.run_stdio(
                    backends, recorder, namespace_tools=namespace_tools, timeout=timeout, log=log
                )
            return gateway.run_http(
                backends, recorder, bound, namespace_tools=namespace_tools, timeout=timeout, log=log
            )
        except GatewayError as exc:
            log(f"Error: {exc}")
            return 1
        finally:
            saved = _ignore_signals()
            try:
                recorder.stop()
                end_trace(trace, None)  # there is no server process of the proxy's own, so no exit code
            finally:
                _restore_signals(saved)

    return Plan(
        upstream=None,
        upstreams=tuple(backend.upstream for backend in backends),
        namespace_tools=namespace_tools,
        proxy_mode="reserialized",  # towards the client the gateway is a server of its own
        secrets=tuple(secret for backend in backends for secret in backend.secrets),
        start=start,
    )


def _backend(
    server: ServerConfig, base_dir: Path, store: TokenStore, timeout: float, log: Callable[[str], None]
) -> Backend:
    """How the gateway reaches a server of ``mcph.yaml``, with what its entry says about it."""
    if isinstance(server, StdioServerConfig):
        try:
            env = process_environment(server, base_dir)
        except EnvError as exc:
            raise ProxyError(f"the server {server.name!r}: {exc}") from exc
        parameters = StdioServerParameters(
            command=server.command, args=list(server.args), env=env, cwd=base_dir
        )
        return Backend(
            name=server.name,
            open=partial(stdio_client, parameters),
            upstream=Upstream(transport="stdio", name=server.name, command=[server.command, *server.args]),
        )
    assert isinstance(server, HttpServerConfig)
    try:
        upstream = open_http_upstream(server, store, timeout=timeout, log=log, base_dir=base_dir)
    except ServerError as exc:
        raise ProxyError(f"the server {server.name!r}: {exc.message}") from exc

    command = [server.command, *server.args] if server.command is not None else None

    if server.command is not None:
        @contextlib.asynccontextmanager
        async def managed_open() -> AsyncIterator[Streams]:
            async with managed_server_process(server, base_dir, timeout=timeout, log=log):
                async with gateway.http_streams(server.url, upstream.client) as streams:
                    yield streams

        open_fn = managed_open
    else:
        open_fn = partial(gateway.http_streams, server.url, upstream.client)

    return Backend(
        name=server.name,
        open=open_fn,
        upstream=Upstream(transport="http", name=server.name, url=server.url, command=command),
        secrets=upstream.secrets,
    )
