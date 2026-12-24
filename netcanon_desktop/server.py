"""
Embedded Uvicorn server running in a daemon thread.

The ``ServerThread`` class starts the FastAPI application on the loopback
interface and exposes a ``wait_ready()`` method that blocks until the HTTP
server is accepting connections, says why it is not when the server
stopped before it was, or raises when a timeout elapses.

Design notes:

* ``_ReadyServer`` overrides ``uvicorn.Server.startup()`` to set a
  ``threading.Event`` *after* the socket is bound and the server loop is
  ready, giving a reliable readiness signal without polling.
* uvicorn ends a server that cannot start with ``sys.exit``: when the
  application's lifespan fails (where ``create_app`` loads the device
  library) and when the socket cannot be bound.  In a thread that ends
  the thread and nothing else, so ``ServerThread`` keeps the reason --
  the exception that left the application during its startup
  (``_StartupWatch``), or the ``OSError`` uvicorn logs from the thread
  when it cannot bind (``_BindError``) -- and ``wait_ready`` stops
  waiting as soon as the thread has ended, and says it.
* The thread is started as a **daemon** so it is automatically killed when
  the main thread (``webview.start()``) exits.
* ``stop()`` sets ``server.should_exit = True``; Uvicorn's internal loop
  picks this up and performs a clean shutdown (draining in-flight requests).
* The server is started on what
  ``netcanon.api.routes._migration_helpers.listening_sockets`` gives for the
  config limits it was told of, as ``netcanon serve`` is.  That is ``None``
  -- the server binds its own socket -- under every set of limits the
  Preferences dialog offers, and on every system without the socket option
  it sets, which Windows is.
"""
from __future__ import annotations

import errno
import logging
import threading
import time
from typing import TYPE_CHECKING, Any

import uvicorn

from netcanon.api.routes._migration_helpers import listening_sockets

if TYPE_CHECKING:
    from starlette.applications import Starlette

#: How long ``wait_ready`` waits at a time before it looks at the thread.
_SLICE = 0.1

#: The longest piece of an exception's message a startup failure quotes.
#: It is shown in a message box; the whole traceback is in the log.
_MAX_QUOTE = 300

#: The bind errors that say another program holds the port: POSIX's, and
#: the code a Windows socket gives.
_PORT_IN_USE = frozenset(
    code for code in (errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", None)) if code is not None
)


def _one_line(exc: BaseException) -> str:
    """*exc*'s type and the first line of its message, cut short.

    Args:
        exc: The exception to name.

    Returns:
        ``"<Type>: <first line>"``, or the type alone for an exception
        with no message.
    """
    name = type(exc).__name__
    lines = str(exc).strip().splitlines()
    if not lines:
        return name
    first = lines[0].strip()
    if len(first) > _MAX_QUOTE:
        first = first[: _MAX_QUOTE - 1] + "\u2026"
    return f"{name}: {first}"


class _StartupWatch:
    """The application, served, with the exception that ended its startup.

    An exception that leaves the application in the ``lifespan`` scope
    before the server is ready is why the server did not start: uvicorn
    then ends the server with ``sys.exit``, and the exception itself only
    reaches its log.  One that leaves it after (at shutdown) is not kept.

    Args:
        app: The ASGI application.
        ready: The event set once the server accepts connections.
    """

    def __init__(self, app: Any, ready: threading.Event) -> None:
        self.app = app
        self._ready = ready
        self.failure: BaseException | None = None

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            await self.app(scope, receive, send)
        except BaseException as exc:
            if scope.get("type") == "lifespan" and not self._ready.is_set() and self.failure is None:
                self.failure = exc
            raise


class _BindError(logging.Handler):
    """The ``OSError`` uvicorn logs, from one thread, when it cannot bind.

    uvicorn's startup catches the ``OSError`` of a bind that failed, logs
    the exception itself on ``uvicorn.error`` and ends the server with
    ``sys.exit``.  That record is the only evidence of the bind, and it is
    taken only from the server's own thread.  A record the logger's level
    drops (``log_level="critical"``) is not seen, and the server is then
    said to have stopped during startup, with no claim about the port.

    Args:
        thread_id: The thread whose records are read.
    """

    def __init__(self, thread_id: int) -> None:
        super().__init__()
        self._thread_id = thread_id
        self.error: OSError | None = None

    def emit(self, record: logging.LogRecord) -> None:
        if record.thread == self._thread_id and isinstance(record.msg, OSError) and self.error is None:
            self.error = record.msg


class _ReadyServer(uvicorn.Server):
    """Uvicorn Server subclass that signals a threading.Event on startup."""

    def __init__(self, config: uvicorn.Config, ready_event: threading.Event) -> None:
        super().__init__(config)
        self._ready_event = ready_event

    async def startup(self, sockets=None) -> None:  # type: ignore[override]
        await super().startup(sockets=sockets)
        # Set the event *after* the socket is bound and the lifespan has
        # started — at this point the server will accept HTTP connections.
        self._ready_event.set()


class ServerThread(threading.Thread):
    """Daemon thread that runs the embedded Uvicorn HTTP server.

    Args:
        app: The ASGI application (FastAPI instance) to serve.
        host: IP address to bind (default ``"127.0.0.1"``).
        port: TCP port to listen on (default ``8765``).
        log_level: Uvicorn log level string (default ``"warning"``).

    Example::

        server = ServerThread(app, port=8765)
        server.start()
        server.wait_ready()          # blocks until HTTP is up
        ...
        server.stop()
    """

    def __init__(
        self,
        app: Starlette,
        host: str = "127.0.0.1",
        port: int = 8765,
        log_level: str = "warning",
        config_limits: str | None = None,
    ) -> None:
        """
        Args:
            app: The application to serve.
            host: The address to bind (loopback).
            port: The port to bind.
            log_level: Uvicorn's log level.
            config_limits: The config limits the application runs
                under (``Settings.config_limits``), for the socket the
                server is started on; ``None`` is the standard ones.
        """
        super().__init__(name="netcanon-uvicorn", daemon=True)
        self._ready = threading.Event()
        self._config_limits = config_limits
        self._watch = _StartupWatch(app, self._ready)
        self._bind_error: OSError | None = None
        self._ended_by: BaseException | None = None
        config = uvicorn.Config(
            self._watch,
            host=host,
            port=port,
            log_level=log_level,
            # Prevent uvicorn from calling logging.config.dictConfig() so that
            # the root logger configured by configure_logging() is not replaced.
            log_config=None,
            # Disable signal handlers — the main thread owns signal handling.
            # Without this, uvicorn's SIGINT/SIGTERM handlers conflict with
            # pywebview's own signal management on Windows.
            use_colors=False,
            loop="asyncio",
        )
        self._config = config
        self._server = _ReadyServer(config, self._ready)
        self._host = host
        self._port = port

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def url(self) -> str:
        """Base URL of the embedded server, e.g. ``http://127.0.0.1:8765``."""
        return f"http://{self._host}:{self._port}"

    def wait_ready(self, timeout: float = 15.0) -> None:
        """Block until the server is accepting connections.

        Waits for the internal readiness event set by ``_ReadyServer.startup``
        and then does a single HTTP probe to confirm the socket is truly
        reachable from the application layer.  If the server's thread ends
        first, it stops waiting at once and says why the server stopped.

        Args:
            timeout: Maximum seconds to wait before raising ``RuntimeError``.

        Raises:
            RuntimeError: If the server stopped during its startup (the
                message names the reason: the application's startup
                failure, or the port when the bind failed because it is
                in use), or did not become ready within *timeout* seconds.
        """
        deadline = time.monotonic() + timeout
        started = self.ident is not None
        while not self._ready.wait(max(0.0, min(_SLICE, deadline - time.monotonic()))):
            if started and not self.is_alive():
                raise RuntimeError(self._why_it_stopped())
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    f"Embedded server did not start within {timeout}s: "
                    "its startup had not finished."
                )
        # Brief poll to confirm the socket is reachable at the HTTP layer.
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            try:
                import urllib.request

                urllib.request.urlopen(self.url, timeout=1)
                return
            except Exception:
                time.sleep(0.05)
        # If we reach here the socket event fired but the HTTP layer is not
        # responding — surface a clear error rather than silently opening a
        # blank WebView window.
        raise RuntimeError(
            f"Embedded server at {self.url} is not responding to HTTP "
            "requests after the readiness event was set."
        )

    def stop(self) -> None:
        """Request a clean Uvicorn shutdown.

        Sets ``server.should_exit = True``, which causes Uvicorn's event loop
        to finish in-flight requests and exit.  The daemon thread will then
        terminate naturally.
        """
        self._server.should_exit = True

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _why_it_stopped(self) -> str:
        """Why a server whose thread ended before it was ready stopped.

        The port is named only where the bind failed with the error that
        says the port is in use; a server that stopped for any other
        reason, or for none that was seen, makes no claim about it.
        """
        if self._watch.failure is not None:
            return f"Embedded server stopped during startup: {_one_line(self._watch.failure)}"
        bind = self._bind_error
        where = f"{self._host}:{self._port}"
        if bind is not None and bind.errno in _PORT_IN_USE:
            return (
                f"Embedded server could not listen on {where}: port {self._port} "
                "is already in use by another program."
            )
        if bind is not None:
            return f"Embedded server could not listen on {where}: {_one_line(bind)}"
        if self._ended_by is not None and not isinstance(self._ended_by, SystemExit):
            return f"Embedded server stopped during startup: {_one_line(self._ended_by)}"
        return "Embedded server stopped during startup."

    # ------------------------------------------------------------------
    # threading.Thread interface
    # ------------------------------------------------------------------

    def run(self) -> None:
        """Run the Uvicorn event loop (called by ``threading.Thread.start``).

        The ``SystemExit`` uvicorn ends a server that cannot start with is
        kept rather than raised; any other exception is kept and raised,
        for the thread's own handler to print.
        """
        bind = _BindError(threading.get_ident())
        log = logging.getLogger("uvicorn.error")
        log.addHandler(bind)
        try:
            self._server.run(sockets=listening_sockets(self._config, self._config_limits))
        except SystemExit as exc:
            self._ended_by = exc
        except BaseException as exc:
            self._ended_by = exc
            raise
        finally:
            log.removeHandler(bind)
            self._bind_error = bind.error
