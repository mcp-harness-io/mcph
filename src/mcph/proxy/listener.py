"""Serving on a local port: the options, the checks, readiness and shutdown of ``--transport http``.

What listens (the proxy of an ``http`` server, :mod:`mcph.proxy.reverse`) is an ASGI
application. This module is the part that does not depend on what it is:

* the **options** (:func:`listen_options`) and the **port** (:func:`bind`, which also
  makes ``--port 0`` mean "a free one"). Both are done before a trace is created, so that
  a mistake or a port that is taken costs nothing;
* the **safety**: the listener uses the login of the user, so it is bound to a loopback
  address unless the user says otherwise, and on loopback it answers only to a loopback
  ``Host`` and ``Origin`` (:func:`guard`), which keeps a web page from reaching it
  through DNS rebinding;
* **readiness**: the moment the listener accepts connections, one line on standard error
  and, if asked, a file with the URL, so that a parent process knows where and when;
* **shutdown** on SIGINT, SIGTERM or SIGHUP: stop accepting, end what is idle, let
  requests in progress finish for a few seconds, then close what the application opened.
"""

from __future__ import annotations

import contextlib
import errno
import ipaddress
import logging
import os
import re
import signal
import socket
from collections.abc import Awaitable, Callable, Generator
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from enum import StrEnum
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

import anyio
import uvicorn
from mcp_types import INVALID_REQUEST

from mcph.proxy.asgi import ASGIApp, Out, Receive, Scope, Send, refuse
from mcph.proxy.log import describe, say

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080
DEFAULT_PATH = "/mcp"
SHUTDOWN_GRACE_SECONDS = 5
"""How long requests that are in progress may take to finish once a shutdown has begun."""

_SIGNALS = [
    getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, name)
]
_PATH = re.compile(r"/[A-Za-z0-9._~!$&'()*+,;=:@%/-]*")


class Transport(StrEnum):
    """How a client reaches the proxy."""

    STDIO = "stdio"
    HTTP = "http"


class ListenError(Exception):
    """The listener cannot be set up as asked. The message says why and what to do."""


@dataclass(frozen=True)
class Listen:
    """Where to listen, as the user asked."""

    host: str
    port: int
    path: str
    ready_file: Path | None
    allow_remote: bool


def is_loopback(name: str | None) -> bool:
    """Whether a host name or address is this machine itself: ``localhost`` or a loopback address."""
    if not name:
        return False
    if name.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(name.strip("[]")).is_loopback
    except ValueError:
        return False


def listen_options(
    *,
    host: str | None = None,
    port: int | None = None,
    path: str | None = None,
    ready_file: Path | None = None,
    allow_remote: bool = False,
) -> Listen:
    """Check the options of ``--transport http`` and fill in the defaults.

    Raises :class:`ListenError` for anything that cannot work, in a sentence that says
    what to do.
    """
    host = DEFAULT_HOST if host is None else host.strip()
    port = DEFAULT_PORT if port is None else port
    path = DEFAULT_PATH if path is None else path
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]  # the way a URL writes an IPv6 address
    if not host:
        raise ListenError("--host is empty")
    if host.lower() == "localhost":
        host = DEFAULT_HOST  # one address, so that the URL says where it is
    if not 0 <= port <= 65535:
        raise ListenError(f"--port {port} is not a port number (0 to 65535; 0 lets mcph pick a free one)")
    if not _PATH.fullmatch(path):
        raise ListenError(f"--path {path!r} is not a URL path: it starts with / and holds no space, ? or #")
    if not allow_remote and not is_loopback(host):
        raise ListenError(
            f"--host {host} is not a loopback address. The proxy uses your login of the server, "
            "so anyone who can reach this port could use it. Give --allow-remote if that is what you want"
        )
    if ready_file is not None:
        if ready_file.is_dir():
            raise ListenError(f"--ready-file {ready_file} is a directory")
        if not ready_file.parent.is_dir():
            raise ListenError(f"the directory of --ready-file {ready_file} does not exist")
    return Listen(host, port, path, ready_file, allow_remote)


@dataclass
class Bound:
    """A port that is taken, and what is known about it now."""

    sock: socket.socket
    listen: Listen
    port: int
    """The port: the one that was asked for, or the free one that was picked for ``--port 0``."""

    @property
    def url(self) -> str:
        host = f"[{self.listen.host}]" if ":" in self.listen.host else self.listen.host
        return f"http://{host}:{self.port}{self.listen.path}"

    @property
    def loopback(self) -> bool:
        return is_loopback(self.listen.host)


def bind(listen: Listen) -> Bound:
    """Take the port (and remove a ready file that is left over from an earlier run).

    Raises :class:`ListenError` if the port cannot be had.
    """
    if listen.ready_file is not None:
        try:  # a file that is still there would tell a parent that the proxy is ready when it is not
            listen.ready_file.unlink(missing_ok=True)
        except OSError as exc:
            raise ListenError(f"cannot remove the old {listen.ready_file}: {exc.strerror or exc}") from exc
    try:
        family, _, _, _, address = socket.getaddrinfo(
            listen.host, listen.port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE
        )[0]
    except socket.gaierror as exc:
        raise ListenError(f"cannot listen on {listen.host}: {exc.strerror or exc}") from exc
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        if os.name != "nt":  # there it would let a second listener take the port
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(address)
    except OSError as exc:
        sock.close()
        hint = " (--port 0 picks a free port)" if exc.errno == errno.EADDRINUSE else ""
        raise ListenError(f"cannot listen on {listen.host}:{listen.port}: {exc.strerror or exc}{hint}") from exc
    return Bound(sock, listen, sock.getsockname()[1])


# --- the safety of a listener on loopback ---------------------------------------------------------


def _hostname(value: str | None) -> str | None:
    """The host name in a ``Host`` header (``name:port``) or an ``Origin`` header (a URL)."""
    if value is None:
        return None
    try:
        return urlsplit(value if "//" in value else f"//{value}").hostname
    except ValueError:
        return None


def _rebinding(scope: Scope) -> tuple[int, str] | None:
    """Why a request must be refused as a DNS rebinding attempt, if it must: status and reason."""
    headers = {name.decode("latin-1"): value.decode("latin-1") for name, value in scope["headers"]}
    host, origin = headers.get("host"), headers.get("origin")
    if not is_loopback(_hostname(host)):
        return 421, f"refused a request for the host {host!r}: only a loopback host name is answered"
    if origin is not None and not is_loopback(_hostname(origin)):
        return 403, f"refused a request from the origin {origin!r}: only a loopback origin is answered"
    return None


def guard(app: ASGIApp, log: Callable[[str], None] = say) -> ASGIApp:
    """Let a request through to ``app`` only if its ``Host`` and ``Origin`` are loopback.

    A listener on loopback can be reached by a web page that the user has open, if that
    page's own name is made to point at ``127.0.0.1`` (DNS rebinding). Such a request
    still names the page in its ``Host``, and a browser always sends the page's ``Origin``.
    """
    last: str | None = None

    async def guarded(scope: Scope, receive: Receive, send: Send) -> None:
        nonlocal last
        problem = _rebinding(scope) if scope["type"] == "http" else None
        if problem is None:
            await app(scope, receive, send)
            return
        status, reason = problem
        if reason != last:  # a page that keeps trying must not flood stderr
            last = reason
            log(f"mcph proxy: {reason}")
        await refuse(Out(send), status, INVALID_REQUEST, reason)

    return guarded


# --- serving -----------------------------------------------------------------------------------


class _Said(logging.Handler):
    """Says what uvicorn reports (a warning or an error) the way mcph says everything: one line, on stderr."""

    def __init__(self, log: Callable[[str], None]) -> None:
        super().__init__(level=logging.WARNING)
        self._log = log

    def emit(self, record: logging.LogRecord) -> None:
        self._log(f"mcph proxy: {record.getMessage().strip()}")


class _Server(uvicorn.Server):
    """uvicorn's server, which leaves the signals to mcph.

    uvicorn handles SIGINT and SIGTERM itself, and when it has stopped it sends the signal
    again to the process, which then ends at once: before the trace is ended. mcph handles
    the signals (and SIGHUP, which uvicorn does not) and ends the process itself.
    """

    @contextlib.contextmanager
    def capture_signals(self) -> Generator[None, None, None]:
        yield


def serve(
    app: ASGIApp,
    bound: Bound,
    *,
    begin_shutdown: Callable[[], None],
    close: Callable[[], Awaitable[None]],
    log: Callable[[str], None] = say,
    lifespan: Callable[[], AbstractAsyncContextManager[None]] | None = None,
) -> int:
    """Serve ``app`` on the port until a signal ends it. Returns the exit code.

    ``begin_shutdown`` is called when a signal arrives, to end what is idle at once (an
    event stream that a client keeps open would otherwise hold the shutdown up for the
    whole grace period), and ``close`` after the last request is over, to end what the
    application has opened at the server. The exit code is 0 for a clean stop, 1 if the
    listener failed. A second signal does not wait for the requests that are running.
    (uvicorn's own "force exit" would not help: since Python 3.12 its last step waits for
    every connection to be closed.)

    ``lifespan`` is for an application that needs one (FastMCP's). It is entered before the
    port is served and left at the first signal, before uvicorn waits for the connections:
    such an application ends the streams that its clients hold open when its lifespan ends,
    which is what lets the stop be prompt and clean. An exception from entering it (a server
    that cannot be reached, say) stops the listener and is raised here, after the clean-up; one
    from leaving it is reported, like a failing ``close``, and does not change the exit code.
    A signal while it is still being entered cancels that.
    """
    return anyio.run(partial(_serve, app, bound, begin_shutdown, close, log, lifespan))


async def _serve(
    app: ASGIApp,
    bound: Bound,
    begin_shutdown: Callable[[], None],
    close: Callable[[], Awaitable[None]],
    log: Callable[[str], None],
    lifespan: Callable[[], AbstractAsyncContextManager[None]] | None,
) -> int:
    served = guard(app, log) if bound.loopback else app
    server = _Server(
        uvicorn.Config(
            served,
            interface="asgi3",
            lifespan="off",
            ws="none",
            proxy_headers=False,
            server_header=False,
            access_log=False,
            log_config=None,
            log_level="warning",
            timeout_graceful_shutdown=SHUTDOWN_GRACE_SECONDS,
        )
    )
    code = 0
    stopped = anyio.Event()  # uvicorn has stopped
    leave = anyio.Event()  # the lifespan is to be left
    ready = anyio.Event()  # the lifespan has been entered (or it failed, or a signal came first)
    left = anyio.Event()  # the lifespan has been left
    starting = anyio.CancelScope()
    failure: list[Exception] = []

    def stop() -> None:
        begin_shutdown()
        server.should_exit = True
        leave.set()
        if not ready.is_set():
            starting.cancel()  # a signal while the application is still starting up

    async def run_lifespan() -> None:
        try:
            with starting:
                async with lifespan() if lifespan is not None else contextlib.nullcontext():
                    ready.set()
                    await leave.wait()
        except Exception as exc:
            if ready.is_set():  # it was up: failing to close it is no reason to fail the stop
                log(f"mcph proxy: closing the connections to the servers failed ({describe(exc)})")
            else:
                failure.append(exc)
        finally:
            ready.set()
            left.set()

    async def run_server() -> None:
        nonlocal code
        try:
            await server.serve(sockets=[bound.sock])
        except Exception as exc:
            code = 1
            log(f"mcph proxy: the listener stopped ({describe(exc)})")
        finally:
            stopped.set()

    async def on_signals(everything: anyio.CancelScope) -> None:
        with anyio.open_signal_receiver(*_SIGNALS) as signals:
            async for _ in signals:
                if server.should_exit:
                    everything.cancel()  # a second signal: not a moment more for what is still running
                else:
                    stop()

    reports = logging.getLogger("uvicorn.error")
    said, propagated = _Said(log), reports.propagate
    reports.addHandler(said)
    reports.propagate = False
    try:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(run_lifespan)
            tasks.start_soon(on_signals, tasks.cancel_scope)
            await ready.wait()
            if not failure and not server.should_exit:
                tasks.start_soon(run_server)
                while not server.started and not stopped.is_set():
                    await anyio.sleep(0.01)
                if server.started and not server.should_exit:
                    try:
                        _announce(bound, log)
                    except OSError as exc:
                        code = 1
                        log(f"mcph proxy: cannot write {bound.listen.ready_file}: {exc.strerror or exc}")
                        stop()
                await stopped.wait()
            leave.set()
            await left.wait()  # what the lifespan opened is closed before the signals are let go
            tasks.cancel_scope.cancel()  # the watcher of the signals
        with anyio.CancelScope(shield=True):
            try:
                await close()
            except Exception as exc:
                log(f"mcph proxy: closing the connection to the server failed ({describe(exc)})")
    finally:
        reports.removeHandler(said)
        reports.propagate = propagated
        if bound.listen.ready_file is not None:  # it said "ready"; it must not say so after the end
            with contextlib.suppress(OSError):
                bound.listen.ready_file.unlink(missing_ok=True)
    if failure:
        raise failure[0]
    return code


def _announce(bound: Bound, log: Callable[[str], None]) -> None:
    """Say where the listener is, now that it accepts connections: in the file, then on stderr."""
    path = bound.listen.ready_file
    if path is not None:
        temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        temporary.write_text(bound.url + "\n", encoding="utf-8")
        os.replace(temporary, path)  # a parent never finds half a line
    log(f"mcph proxy: listening on {bound.url}")
