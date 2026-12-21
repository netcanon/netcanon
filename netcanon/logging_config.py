"""
Centralised logging configuration for Netcanon.

Call ``configure_logging()`` once at application startup (before any other
module is imported) to set up handlers, formatters, and third-party
suppression.  The function is **idempotent**: if the root logger already has
handlers (e.g. because uvicorn or a test harness configured logging first),
it returns immediately so duplicate handlers are never added.

Usage (web, from a custom ``__main__.py`` or startup script)::

    from netcanon.logging_config import configure_logging
    configure_logging(level="INFO")

Usage (desktop)::

    from netcanon.logging_config import configure_logging
    from pathlib import Path
    configure_logging(level="INFO", log_file=Path("/path/to/netcanon.log"))

Under the ``uvicorn`` CLI, uvicorn configures only its own ``uvicorn.*``
loggers (its default ``LOGGING_CONFIG`` has no ``root`` entry), so the root
logger is left to this function — it is NOT a no-op there and does set the
application's root level.  It short-circuits only when *real* (non-pytest)
root handlers already exist (a prior call, or a host that installed its own
root config).

Log format::

    2026-04-23 12:34:56 INFO     netcanon.api.routes.backups  [req=a3c91f] Created backup job …

The ``[req=xxx]`` column surfaces a per-request correlation id set
by FastAPI middleware in ``main.py`` and threaded through via
``REQUEST_ID_CTX`` (a ``contextvars.ContextVar``).  Records emitted
outside any request (startup, scheduler, test helpers) carry the
sentinel ``-`` so column alignment stays consistent.  Filtering by
correlation id is a ``grep``-one-liner once a request id is known.

A crash's message is kept out of the log where it can quote a
config (:func:`keep_exception_messages_out`): the traceback names its
frames and the type of each exception in it, and nothing an
exception says.
"""
from __future__ import annotations

import contextvars
import logging
import logging.handlers
import traceback
from pathlib import Path

_LOG_FORMAT = (
    "%(asctime)s %(levelname)-8s %(name)-40s [req=%(request_id)s] %(message)s"
)
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

# Third-party loggers suppressed to WARNING regardless of the root level.
# These produce excessive output at INFO/DEBUG that obscures application logs.
_SUPPRESS_TO_WARNING = (
    "paramiko",       # SSH key-exchange and transport internals
    "uvicorn.access", # Per-request HTTP access log (too chatty for desktop)
    "multipart",      # HTTP multipart parsing internals
    "asyncio",        # Event-loop debug noise at DEBUG level
)


# ---------------------------------------------------------------------------
# Request-ID correlation (Phase 9 logging audit)
# ---------------------------------------------------------------------------
#
# A ``contextvars.ContextVar`` threaded through FastAPI's middleware gives
# every log record emitted within the scope of a single HTTP request a
# shared correlation id.  ContextVars propagate cleanly across ``await``
# boundaries (unlike ``threading.local``), so async handlers + run_in_
# executor tasks + background tasks all inherit the same id.
#
# ``REQUEST_ID_CTX.get()`` returns the current id (a short 8-char UUID
# prefix) or ``"-"`` when no request is in flight (startup, scheduler
# fires, test helpers) — the dash reads as "no correlation available"
# rather than a misleading empty string.  The ``RequestIdFilter`` below
# injects this value into every ``LogRecord`` as ``request_id`` so the
# formatter can include it unconditionally.

REQUEST_ID_CTX: contextvars.ContextVar[str] = contextvars.ContextVar(
    "request_id",
    default="-",
)


class RequestIdFilter(logging.Filter):
    """Inject the current ``REQUEST_ID_CTX`` value onto every record.

    Installed on every handler ``configure_logging`` creates.  Records
    emitted outside a request scope (startup logs, scheduler fires)
    carry the sentinel ``"-"`` so the formatter column stays
    consistently-aligned.

    Attaches as a filter rather than injecting a custom LogRecord
    subclass because filters compose cleanly with uvicorn's own
    handlers + pytest's caplog without needing a dictConfig rebuild.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        # `hasattr` guard preserves any explicitly-set request_id
        # someone passed via the ``extra={...}`` kwarg.  Rare, but
        # honest — deliberate instrumentation shouldn't be overwritten.
        if not hasattr(record, "request_id"):
            record.request_id = REQUEST_ID_CTX.get()
        return True


# ---------------------------------------------------------------------------
# A crash's message stays out of the log
# ---------------------------------------------------------------------------
#
# A codec that crashes on a config can raise an exception whose message
# quotes the line it was reading -- a password, a key, a community -- and
# ``logger.exception`` writes that message under the traceback.  The
# frames are lines of this program's own source; the messages are the
# only part of a traceback the config can reach.  So on a logger whose
# records can carry such a crash, the traceback is written with its
# frames and the type of each exception, and no message: where it
# broke and what kind of thing broke, which is what a bug needs, and
# nothing of what was pasted.  The message still goes to the client
# that sent the text, in the job's error or the response.

_CAUSE = (
    "\nThe above exception was the direct cause of the following "
    "exception:\n\n"
)
_CONTEXT = (
    "\nDuring handling of the above exception, another exception "
    "occurred:\n\n"
)


def _type_name(exc: BaseException) -> str:
    kind = type(exc)
    if kind.__module__ in ("builtins", "__main__"):
        return kind.__qualname__
    return f"{kind.__module__}.{kind.__qualname__}"


def traceback_without_messages(exc: BaseException) -> str:
    """*exc*'s traceback with its frames and types and no message.

    Laid out as Python lays out a traceback, its causes and contexts
    first, each followed by the line that links it to the next; but
    where Python ends an exception with its message, this ends it with
    its type and the words ``(its message is not logged)``.  Notes
    added to an exception are left out with its message, and the
    members of an exception group are counted, not shown.

    Args:
        exc: The exception, as raised (its ``__traceback__`` set).

    Returns:
        The text, with no trailing newline (as
        :meth:`logging.Formatter.formatException` returns it).
    """
    chain: list[BaseException] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append(current)
        if current.__cause__ is not None:
            current = current.__cause__
        elif current.__suppress_context__:
            current = None
        else:
            current = current.__context__
    parts: list[str] = []
    # Oldest first, as Python writes a chain: each exception after the
    # line that says how the one before it led to it.
    for index in range(len(chain) - 1, -1, -1):
        one = chain[index]
        if index < len(chain) - 1:
            parts.append(_CAUSE if one.__cause__ is chain[index + 1] else _CONTEXT)
        if one.__traceback__ is not None:
            parts.append("Traceback (most recent call last):\n")
            parts.extend(traceback.extract_tb(one.__traceback__).format())
        line = f"{_type_name(one)} (its message is not logged)"
        if isinstance(one, BaseExceptionGroup):
            line += f", a group of {len(one.exceptions)} not shown"
        parts.append(line + "\n")
    return "".join(parts).rstrip("\n")


class ExceptionMessagesOut(logging.Filter):
    """Write a record's traceback with no exception's message in it.

    Put on a LOGGER, it acts on the records made on that logger, before
    any handler sees them, whatever the handlers are (this module's,
    uvicorn's, pytest's): the record's ``exc_text`` is set to
    :func:`traceback_without_messages` and its ``exc_info`` cleared, so
    that no formatter can render the exception itself.  A logger's
    filter does not see a record a child logger made, so it goes on
    each logger that needs it (:func:`keep_exception_messages_out`).
    """

    def filter(self, record: logging.LogRecord) -> bool:
        exc_info = record.exc_info
        if exc_info and exc_info[1] is not None:
            record.exc_text = traceback_without_messages(exc_info[1])
            record.exc_info = None
        return True


def keep_exception_messages_out(logger: logging.Logger) -> logging.Logger:
    """Put :class:`ExceptionMessagesOut` on *logger*, once.

    For a logger whose records can carry a crash on config text: the
    pipeline's, the sanitiser's, the application's handler of an
    unhandled error, and ``uvicorn.error``, which logs that error again
    when the framework re-raises it.  Which modules are on that list
    and why the others are not is pinned in
    ``tests/unit/test_a_crash_log_holds_no_config_text.py``.

    Args:
        logger: The logger to keep messages out of.

    Returns:
        *logger*, so that a module can write
        ``logger = keep_exception_messages_out(logging.getLogger(__name__))``.
    """
    if not any(isinstance(f, ExceptionMessagesOut) for f in logger.filters):
        logger.addFilter(ExceptionMessagesOut())
    return logger


def configure_logging(
    level: str = "INFO",
    log_file: Path | None = None,
) -> None:
    """Configure the root logger for production use.

    Sets up a ``StreamHandler`` (stderr) and an optional
    ``RotatingFileHandler``.  Both use the same structured format with
    timestamps, level, logger name, and message.

    Args:
        level: Root log level — ``"DEBUG"``, ``"INFO"``, ``"WARNING"``,
            ``"ERROR"``, or ``"CRITICAL"`` (case-insensitive).
            Defaults to ``"INFO"``.
        log_file: If provided, a rotating file handler is added that writes
            to this path.  The parent directory is created if it does not
            exist.  Files rotate at 5 MB; up to 3 backups are kept.
    """
    root = logging.getLogger()

    # Guard against duplicate configuration.  We skip only when the root
    # logger already has handlers from *real* user or framework code
    # (uvicorn CLI, a prior call to this function, etc.).  pytest installs
    # its own ``_pytest.logging.LogCaptureHandler`` instances on the root
    # logger during test runs; those come from the ``_pytest`` package and
    # must not block our setup — otherwise tests cannot observe what this
    # function does.
    if any(
        not type(h).__module__.startswith("_pytest")
        for h in root.handlers
    ):
        return

    root.setLevel(level.upper())
    formatter = logging.Formatter(_LOG_FORMAT, datefmt=_DATE_FORMAT)

    # Single filter instance is reused across handlers — no per-handler
    # state, and ``logging.Filter`` is designed to be shared.
    request_id_filter = RequestIdFilter()

    # ── Console handler (stderr) ─────────────────────────────────────────
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    console.addFilter(request_id_filter)
    root.addHandler(console)

    # ── Rotating file handler (desktop / server deployments) ─────────────
    if log_file is not None:
        log_file = Path(log_file)
        log_file.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(
            log_file,
            maxBytes=5 * 1024 * 1024,  # 5 MB per file
            backupCount=3,
            encoding="utf-8",
        )
        fh.setFormatter(formatter)
        fh.addFilter(request_id_filter)
        root.addHandler(fh)

    # ── Suppress noisy third-party loggers ───────────────────────────────
    for name in _SUPPRESS_TO_WARNING:
        logging.getLogger(name).setLevel(logging.WARNING)
