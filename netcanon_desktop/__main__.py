"""
Entry point for ``python -m netcanon_desktop``.

Bootstraps the ``DesktopApp`` and hands control to it.  Any fatal startup
error (server timeout, WebView2 not available, etc.) is reported in a message
box rather than a traceback to the console, since the application runs without
a visible console when built with ``base="Win32GUI"``.
"""
from __future__ import annotations

import logging
import sys


def main() -> None:
    """Bootstrap the Netcanon desktop application."""
    _configure_logging()
    logger = logging.getLogger(__name__)

    # Refuse to start a second instance — a duplicate would fail to
    # bind the embedded server's port and surface as a confusing
    # fatal-error MessageBox.  Show a friendly hint instead and exit.
    from netcanon_desktop.single_instance import acquire_singleton

    if not acquire_singleton():
        logger.info("Another Netcanon instance is already running — exiting")
        _already_running()
        sys.exit(0)

    try:
        from netcanon_desktop.app import DesktopApp

        app = DesktopApp()
        app.run()
    except Exception as exc:
        logger.critical("Fatal startup error", exc_info=True)
        _fatal(str(exc))


def _configure_logging() -> None:
    """Set up the root logger before any other module is imported.

    The log file is :func:`_log_file`'s: in frozen (installed) mode
    ``%APPDATA%\\Netcanon\\netcanon.log``; in dev mode none, and only the
    console handler is added.
    """
    from netcanon.logging_config import configure_logging

    configure_logging(level="INFO", log_file=_log_file())


def _log_file():
    """The log file of an installed (frozen) application, or ``None``.

    Returns:
        ``%APPDATA%\\Netcanon\\netcanon.log`` when frozen; ``None`` in
        development, where the log goes to the console only.
    """
    import os
    from pathlib import Path

    if not getattr(sys, "frozen", False):
        return None
    base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    return base / "Netcanon" / "netcanon.log"


def _fatal(message: str) -> None:
    """Show a message box and exit — works even without a console window.

    The box holds *message*, kept short by whoever raised it, and the
    path of the log file, where the whole traceback is written.

    Args:
        message: Why the application did not start.
    """
    text = f"Netcanon failed to start:\n\n{message}"
    log_file = _log_file()
    if log_file is not None:
        text += f"\n\nThe log has the details:\n{log_file}"
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            0,
            text,
            "Netcanon — Fatal Error",
            0x10,  # MB_ICONERROR
        )
    except Exception:
        print(f"FATAL: {text}", file=sys.stderr)
    sys.exit(1)


def _already_running() -> None:
    """Show a friendly "already running" hint via MessageBoxW.

    Quiet on non-Windows / when ctypes.windll is unavailable so the
    function is safe to call from test runs on Linux / macOS.
    """
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            0,
            "Netcanon is already running.\n\n"
            "Check your system tray for the Netcanon icon.",
            "Netcanon",
            0x40,  # MB_ICONINFORMATION
        )
    except Exception:
        # Non-Windows or no display — log-only behaviour is fine.
        pass


if __name__ == "__main__":
    main()
