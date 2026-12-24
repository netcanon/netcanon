"""
Unit tests for ``netcanon_desktop.server``.

Uses a real (but tiny) ASGI app running on a free port so we can verify the
readiness polling without mocking Uvicorn internals.

A server that cannot start is held to what ``wait_ready`` says, and to
saying it at once: an application whose startup fails (the desktop's own,
with its device library moved away, included), a port another socket
holds, and a server that stops for a reason nobody saw, which must make no
claim about the port.  The last tests follow the reason into the message
box ``__main__`` shows.
"""
from __future__ import annotations

import asyncio
import errno
import json
import logging
import os
import socket
import sys
import time
from collections.abc import Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from netcanon.main import create_app
from netcanon_desktop.server import ServerThread
from netcanon_desktop.settings import desktop_settings

pytestmark = pytest.mark.desktop

#: How long a test lets ``wait_ready`` wait, and the most a server that
#: stopped may take to be said to have stopped: well under the first.
_TIMEOUT = 10.0
_AT_ONCE = 5.0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _minimal_app() -> Starlette:
    async def health(request):
        return PlainTextResponse("ok")

    return Starlette(routes=[Route("/", health)])


def _app_whose_startup_raises(exc: BaseException) -> Starlette:
    """An application whose lifespan raises *exc* before it is ready."""

    @asynccontextmanager
    async def lifespan(_app):
        raise exc
        yield  # pragma: no cover - never reached

    return Starlette(routes=[], lifespan=lifespan)


def _app_whose_startup_takes(seconds: float) -> Starlette:
    """An application whose lifespan takes *seconds* to start."""

    @asynccontextmanager
    async def lifespan(_app):
        await asyncio.sleep(seconds)
        yield

    return Starlette(routes=[], lifespan=lifespan)


def _why_it_did_not_start(server: ServerThread) -> tuple[str, float]:
    """Start *server*; what ``wait_ready`` raised, and how long it took."""
    server.start()
    began = time.monotonic()
    try:
        with pytest.raises(RuntimeError) as raised:
            server.wait_ready(timeout=_TIMEOUT)
    finally:
        server.stop()
        server.join(timeout=_TIMEOUT)
    return str(raised.value), time.monotonic() - began


def _installed_with_library_moved(tmp_path: Path):
    """The settings of an installed desktop application whose
    ``preferences.json`` points its definitions at a folder that is not
    there (moved or deleted)."""
    install = tmp_path / "install"
    install.mkdir(parents=True)
    appdata = tmp_path / "AppData" / "Roaming"
    (appdata / "Netcanon").mkdir(parents=True)
    moved = tmp_path / "moved-away" / "definitions"
    (appdata / "Netcanon" / "preferences.json").write_text(
        json.dumps({"definitions_dir": str(moved)}), encoding="utf-8"
    )
    with (
        patch.object(sys, "frozen", True, create=True),
        patch.object(sys, "executable", str(install / "netcanon.exe")),
        patch.dict(os.environ, {"APPDATA": str(appdata)}),
    ):
        settings = desktop_settings()
    assert "moved-away" in str(settings.definitions_dir)
    return settings


@pytest.fixture()
def held_port() -> Iterator[int]:
    """A port of 127.0.0.1 the OS picked, held by a listening socket
    until the test ends."""
    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        holder.bind(("127.0.0.1", 0))
        holder.listen(1)
        yield holder.getsockname()[1]
    finally:
        holder.close()


class _FakeWindll:
    """``ctypes.windll`` with a ``MessageBoxW`` that keeps what it is shown."""

    def __init__(self) -> None:
        self.shown: list[tuple[str, str]] = []
        self.user32 = SimpleNamespace(MessageBoxW=self._box)

    def _box(self, _owner, text, title, _flags) -> int:
        self.shown.append((title, text))
        return 1


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestServerThread:
    def test_server_starts_and_responds(self):
        port = _free_port()
        app = _minimal_app()
        server = ServerThread(app, port=port, log_level="critical")
        server.start()
        try:
            server.wait_ready(timeout=10.0)
            import urllib.request

            body = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3).read()
            assert body == b"ok"
        finally:
            server.stop()

    def test_url_property(self):
        port = _free_port()
        app = _minimal_app()
        server = ServerThread(app, host="127.0.0.1", port=port)
        assert server.url == f"http://127.0.0.1:{port}"

    def test_wait_ready_timeout_raises(self):
        """wait_ready should raise RuntimeError if the event is never set."""
        port = _free_port()
        app = _minimal_app()
        server = ServerThread(app, port=port)
        # Do NOT call server.start() — the ready event will never be set.
        with pytest.raises(RuntimeError, match="did not start") as raised:
            server.wait_ready(timeout=0.1)
        assert "port" not in str(raised.value)

    def test_thread_is_daemon(self):
        port = _free_port()
        app = _minimal_app()
        server = ServerThread(app, port=port)
        assert server.daemon is True

    def test_stop_signals_server(self):
        port = _free_port()
        app = _minimal_app()
        server = ServerThread(app, port=port, log_level="critical")
        server.start()
        server.wait_ready(timeout=10.0)
        server.stop()
        # Give Uvicorn a moment to honour the exit flag
        server.join(timeout=5.0)
        assert not server.is_alive()


class TestAServerThatDidNotStart:
    """``wait_ready`` says why, at once, and names the port only where the
    bind failed because the port is in use."""

    def test_a_startup_that_raises_is_named(self):
        exc = FileNotFoundError("library folder moved\nsecond line of the message")
        server = ServerThread(_app_whose_startup_raises(exc), port=_free_port(), log_level="critical")
        message, took = _why_it_did_not_start(server)
        assert message == "Embedded server stopped during startup: FileNotFoundError: library folder moved"
        assert took < _AT_ONCE

    def test_a_long_message_is_cut_short(self):
        exc = RuntimeError("x" * 2000)
        server = ServerThread(_app_whose_startup_raises(exc), port=_free_port(), log_level="critical")
        message, _took = _why_it_did_not_start(server)
        assert message.startswith("Embedded server stopped during startup: RuntimeError: xxx")
        assert len(message) < 400

    def test_the_desktop_with_its_library_moved_away(self, tmp_path):
        """The case the defect was found by: ``create_app``'s startup
        cannot load the device library, and the message says so, not
        that the port is in use."""
        settings = _installed_with_library_moved(tmp_path)
        server = ServerThread(create_app(settings), port=_free_port(), log_level="critical")
        message, took = _why_it_did_not_start(server)
        assert message.startswith(
            "Embedded server stopped during startup: FileNotFoundError: Definitions directory not found: "
        )
        assert "moved-away" in message
        assert "port" not in message
        assert took < _AT_ONCE

    def test_a_port_already_held_is_named(self, held_port):
        server = ServerThread(_minimal_app(), port=held_port, log_level="warning")
        message, took = _why_it_did_not_start(server)
        assert message == (
            f"Embedded server could not listen on 127.0.0.1:{held_port}: "
            f"port {held_port} is already in use by another program."
        )
        assert took < _AT_ONCE

    def test_a_bind_failure_nobody_saw_makes_no_claim_about_the_port(self, held_port):
        """At ``critical`` uvicorn's record of the bind is dropped before
        any handler sees it: the server is said to have stopped, and the
        port is not blamed on no evidence."""
        server = ServerThread(_minimal_app(), port=held_port, log_level="critical")
        message, took = _why_it_did_not_start(server)
        assert message == "Embedded server stopped during startup."
        assert took < _AT_ONCE

    def test_a_bind_failure_of_another_kind_is_not_called_the_port_in_use(self):
        port = _free_port()
        server = ServerThread(_minimal_app(), port=port, log_level="warning")

        def run(sockets=None):
            logging.getLogger("uvicorn.error").error(OSError(errno.EACCES, "access forbidden"))
            sys.exit(3)

        server._server.run = run
        message, _took = _why_it_did_not_start(server)
        assert message == (
            f"Embedded server could not listen on 127.0.0.1:{port}: "
            f"PermissionError: [Errno {errno.EACCES}] access forbidden"
        )
        assert "in use" not in message

    def test_an_exit_for_no_reason_seen_makes_no_claim_about_the_port(self):
        server = ServerThread(_minimal_app(), port=_free_port(), log_level="warning")
        server._server.run = lambda sockets=None: sys.exit(3)
        message, took = _why_it_did_not_start(server)
        assert message == "Embedded server stopped during startup."
        assert took < _AT_ONCE

    def test_another_thread_s_bind_record_is_not_taken(self):
        """The record is read from the server's own thread only."""
        port = _free_port()
        server = ServerThread(_minimal_app(), port=port, log_level="warning")

        def run(sockets=None):
            import threading

            elsewhere = threading.Thread(
                target=lambda: logging.getLogger("uvicorn.error").error(OSError(errno.EADDRINUSE, "in use"))
            )
            elsewhere.start()
            elsewhere.join()
            sys.exit(3)

        server._server.run = run
        message, _took = _why_it_did_not_start(server)
        assert message == "Embedded server stopped during startup."

    def test_a_startup_still_running_at_the_timeout_makes_no_claim_about_the_port(self):
        server = ServerThread(_app_whose_startup_takes(2.0), port=_free_port(), log_level="critical")
        server.start()
        try:
            with pytest.raises(RuntimeError) as raised:
                server.wait_ready(timeout=0.5)
        finally:
            server.stop()
            server.join(timeout=_TIMEOUT)
        assert str(raised.value) == "Embedded server did not start within 0.5s: its startup had not finished."


class TestTheMessageBox:
    """The reason reaches the box ``__main__`` shows, with the log's path."""

    def test_the_box_holds_the_reason_and_the_log_file(self, monkeypatch, tmp_path):
        import ctypes

        from netcanon_desktop import __main__ as entry

        windll = _FakeWindll()
        monkeypatch.setattr(ctypes, "windll", windll, raising=False)
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setenv("APPDATA", str(tmp_path))
        with pytest.raises(SystemExit):
            entry._fatal("Embedded server stopped during startup: FileNotFoundError: gone")
        assert windll.shown == [
            (
                "Netcanon \u2014 Fatal Error",
                "Netcanon failed to start:\n\n"
                "Embedded server stopped during startup: FileNotFoundError: gone\n\n"
                f"The log has the details:\n{tmp_path / 'Netcanon' / 'netcanon.log'}",
            )
        ]

    def test_from_source_the_box_names_no_log_file(self, monkeypatch):
        import ctypes

        from netcanon_desktop import __main__ as entry

        windll = _FakeWindll()
        monkeypatch.setattr(ctypes, "windll", windll, raising=False)
        monkeypatch.delattr(sys, "frozen", raising=False)
        with pytest.raises(SystemExit):
            entry._fatal("why")
        assert windll.shown == [("Netcanon \u2014 Fatal Error", "Netcanon failed to start:\n\nwhy")]

    def test_main_shows_why_the_library_did_not_load(self, monkeypatch, tmp_path):
        """From ``main()``: the desktop's startup with its library moved
        away ends in a box that names the library, not the port."""
        import ctypes

        from netcanon_desktop import __main__ as entry

        settings = _installed_with_library_moved(tmp_path)

        class _App:
            def run(self) -> None:
                server = ServerThread(create_app(settings), port=_free_port(), log_level="critical")
                server.start()
                try:
                    server.wait_ready(timeout=_TIMEOUT)
                finally:
                    server.stop()
                    server.join(timeout=_TIMEOUT)

        windll = _FakeWindll()
        monkeypatch.setattr(ctypes, "windll", windll, raising=False)
        monkeypatch.setattr(entry, "_configure_logging", lambda: None)
        monkeypatch.setattr("netcanon_desktop.single_instance.acquire_singleton", lambda: True)
        # A stand-in module: the real one imports the window and the tray.
        monkeypatch.setitem(sys.modules, "netcanon_desktop.app", SimpleNamespace(DesktopApp=_App))
        with pytest.raises(SystemExit):
            entry.main()
        [(_title, text)] = windll.shown
        assert "Embedded server stopped during startup: FileNotFoundError: Definitions directory not found: " in text
        assert "already in use" not in text
