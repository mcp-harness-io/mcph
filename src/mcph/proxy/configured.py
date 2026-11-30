"""``mcph proxy --server NAME``: choose how to proxy a server of ``mcph.yaml``.

A ``stdio`` server is run by the raw recorder (:mod:`mcph.proxy.raw`), byte for byte, with
the command, the directory and the environment of its entry. An ``http`` server is reached
by the relay (:mod:`mcph.proxy.relay`) with the authentication of its entry, for a client
that talks stdio, or served on a local URL by the reverse proxy
(:mod:`mcph.proxy.reverse`), for a client that connects by URL. The choice is made, and
everything that can be wrong with the entry (or with the port) is found, *before* a trace
is created: a :class:`Plan` says what the trace is about and how to run.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from mcph.config import HttpServerConfig, ServerConfig, StdioServerConfig
from mcph.environment import EnvError, process_environment
from mcph.mcp_client import DEFAULT_TIMEOUT_SECONDS, ServerError
from mcph.proxy import listener, relay
from mcph.proxy.listener import Listen, ListenError
from mcph.proxy.log import say
from mcph.proxy.raw import run_proxy
from mcph.proxy.recorder import Recorder, end_trace
from mcph.proxy.reverse import ReverseProxy
from mcph.proxy.upstream import HttpUpstream, open_http_upstream
from mcph.token_store import TokenStore
from mcph.trace import TraceWriter, Upstream
from mcph.trace.schema import ProxyMode


class ProxyError(Exception):
    """The server cannot be proxied as its entry stands. The message says why."""


@dataclass(frozen=True)
class Plan:
    """How to proxy one server: what to record about it, and how to run."""

    upstream: Upstream
    """What the trace says about the server."""
    proxy_mode: ProxyMode
    secrets: tuple[str, ...]
    """What goes to the server and must not show in the trace."""
    start: Callable[[TraceWriter], int]
    """Run the proxy until it is over, end the trace and return the exit code."""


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
    return _plan_http(server, store or TokenStore(), timeout, log, listen)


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
    store: TokenStore,
    timeout: float,
    log: Callable[[str], None],
    listen: Listen | None,
) -> Plan:
    try:
        upstream = open_http_upstream(server, store, timeout=timeout, log=log)
    except ServerError as exc:
        raise ProxyError(exc.message) from exc
    if listen is not None:
        return _plan_listener(server, upstream, listen, log)

    def start(trace: TraceWriter) -> int:
        recorder = Recorder(trace, log)
        recorder.start()
        try:
            return relay.run(upstream, server.url, recorder, log=log)
        finally:
            recorder.stop()
            end_trace(trace, None)  # there is no server process, so no exit code

    return Plan(
        upstream=Upstream(transport="http", name=server.name, url=server.url),
        proxy_mode="reserialized",
        secrets=upstream.secrets,
        start=start,
    )


def _plan_listener(
    server: HttpServerConfig, upstream: HttpUpstream, listen: Listen, log: Callable[[str], None]
) -> Plan:
    try:
        bound = listener.bind(listen)
    except ListenError as exc:
        raise ProxyError(str(exc)) from exc

    def start(trace: TraceWriter) -> int:
        recorder = Recorder(trace, log)
        recorder.start()
        app = ReverseProxy(upstream, server.url, recorder, path=listen.path, log=log)
        try:
            return listener.serve(
                app, bound, begin_shutdown=app.begin_shutdown, close=app.close, log=log
            )
        finally:
            recorder.stop()
            end_trace(trace, None)  # there is no server process, so no exit code

    return Plan(
        upstream=Upstream(transport="http", name=server.name, url=server.url),
        proxy_mode="passthrough",  # the frames are the bytes that went through
        secrets=upstream.secrets,
        start=start,
    )
