"""A crash on a config is logged with its frames and types, never its message.

A codec that crashes on a config can raise an exception whose message
quotes the line it was reading -- a password, a key, a community -- and
``logger.exception`` writes the message under the traceback.  On the
loggers whose records can carry such a crash the traceback is written by
``netcanon.logging_config.traceback_without_messages``: every frame,
every exception's type, and none of their messages, causes, contexts and
notes included.  The message still reaches the client that sent the text
(the job's ``error``).

Held here: the text itself, the filter on a logger, ``run_plan``'s three
crash paths with a secret planted in the exception, and a table of every
module of ``netcanon`` and ``netcanon_desktop`` that logs a traceback --
the ones whose logger keeps messages out, and for each of the others the
reason no config text reaches it.  A module that starts to log a
traceback fails the last test until it is in the table.  The sanitiser's
crash net, the application's handler of an unhandled error and
``uvicorn.error`` are held in
``tests/integration/test_a_crash_log_holds_no_config_text.py``.
"""

from __future__ import annotations

import ast
import importlib
import logging
import traceback
from pathlib import Path

import pytest

from netcanon.logging_config import (
    ExceptionMessagesOut,
    keep_exception_messages_out,
    traceback_without_messages,
)
from netcanon.migration.codecs.base import ParseError, RenderError
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

#: What a config could hold, in the shape a codec's message would quote it.
_SECRET = "snmp-server community Pl4nted-S3cret RO"
_MARK = "Pl4nted-S3cret"

_ROOT = Path(__file__).resolve().parents[2]


def _raise_with(message: str) -> None:
    raise ValueError(message)


def _caught(fn) -> BaseException:
    try:
        fn()
    except BaseException as exc:
        return exc
    raise AssertionError("nothing was raised")


class TestTheText:
    def test_the_message_is_gone_and_where_it_broke_is_kept(self):
        exc = _caught(lambda: _raise_with(_SECRET))
        text = traceback_without_messages(exc)
        assert _MARK not in text
        assert text.startswith("Traceback (most recent call last):")
        assert "ValueError (its message is not logged)" in text
        # The frames: this file, and the function that raised.
        assert Path(__file__).name in text
        assert "_raise_with" in text
        assert not text.endswith("\n")

    def test_the_standard_traceback_has_it(self):
        # The defect the text is for: what logger.exception writes
        # without it.  A check that could not see the message would
        # pass the line above as well.
        exc = _caught(lambda: _raise_with(_SECRET))
        assert _MARK in "".join(traceback.format_exception(exc))

    def test_a_cause_says_nothing_either(self):
        def outer():
            try:
                _raise_with(_SECRET)
            except ValueError as inner:
                raise ParseError(f"line 3: {_SECRET}") from inner

        text = traceback_without_messages(_caught(outer))
        assert _MARK not in text
        assert "ValueError (its message is not logged)" in text
        assert (
            "netcanon.migration.codecs.base.ParseError (its message is not logged)"
            in text
        )
        assert "was the direct cause of the following exception" in text
        # Oldest first, as Python writes a chain.
        assert text.index("ValueError") < text.index("ParseError")

    def test_a_context_says_nothing_either(self):
        def outer():
            try:
                _raise_with(_SECRET)
            except ValueError:
                raise KeyError(_SECRET)  # noqa: B904 -- a context, on purpose

        text = traceback_without_messages(_caught(outer))
        assert _MARK not in text
        assert "During handling of the above exception" in text
        assert "KeyError (its message is not logged)" in text

    def test_a_suppressed_context_is_left_out_as_python_leaves_it(self):
        def outer():
            try:
                _raise_with(_SECRET)
            except ValueError:
                raise KeyError("k") from None

        text = traceback_without_messages(_caught(outer))
        assert "ValueError" not in text
        assert "KeyError (its message is not logged)" in text

    def test_a_note_is_left_out_with_the_message(self):
        def noted():
            exc = ValueError("v")
            exc.add_note(_SECRET)
            raise exc

        assert _MARK not in traceback_without_messages(_caught(noted))

    def test_a_groups_members_are_counted_not_shown(self):
        def grouped():
            raise ExceptionGroup("g", [ValueError(_SECRET), KeyError(_SECRET)])

        text = traceback_without_messages(_caught(grouped))
        assert _MARK not in text
        assert "ExceptionGroup (its message is not logged), a group of 2 not shown" in text

    def test_an_exception_that_was_never_raised(self):
        assert traceback_without_messages(ValueError(_SECRET)) == (
            "ValueError (its message is not logged)"
        )


class TestTheFilter:
    def _logger(self, name: str) -> logging.Logger:
        logger = logging.getLogger(f"netcanon.tests.crash_log.{name}")
        logger.filters.clear()
        return logger

    def test_a_logger_with_it_writes_no_message(self, caplog):
        logger = keep_exception_messages_out(self._logger("with"))
        caplog.set_level(logging.ERROR, logger=logger.name)
        try:
            _raise_with(_SECRET)
        except ValueError:
            logger.exception("parse crashed on %s", "vyos")
        assert "parse crashed on vyos" in caplog.text
        assert "ValueError (its message is not logged)" in caplog.text
        assert _MARK not in caplog.text
        # No formatter can render the exception itself.
        (record,) = caplog.records
        assert record.exc_info is None

    def test_a_logger_without_it_writes_the_message(self, caplog):
        # The defect: the same call on a logger the filter is not on.
        logger = self._logger("without")
        caplog.set_level(logging.ERROR, logger=logger.name)
        try:
            _raise_with(_SECRET)
        except ValueError:
            logger.exception("parse crashed")
        assert _MARK in caplog.text

    def test_it_is_put_on_once(self):
        logger = self._logger("once")
        keep_exception_messages_out(logger)
        keep_exception_messages_out(logger)
        assert sum(isinstance(f, ExceptionMessagesOut) for f in logger.filters) == 1

    def test_a_record_with_no_exception_is_left_as_it_is(self, caplog):
        logger = keep_exception_messages_out(self._logger("plain"))
        caplog.set_level(logging.INFO, logger=logger.name)
        logger.info("no crash here")
        (record,) = caplog.records
        assert record.exc_text is None


_SOURCE = "set system host-name r1\n"


def _fresh(name: str):
    """A codec of *name* of its own, whose methods a test may replace."""
    return type(get_codec(name))()


class TestRunPlan:
    """``run_plan``'s three crash paths, each with the secret planted."""

    @pytest.fixture()
    def logged(self, caplog):
        caplog.set_level(logging.ERROR, logger="netcanon.services.migration_pipeline")
        return caplog

    def _held(self, job, logged, kind: str) -> None:
        assert job.status == MigrationJobStatus.failed
        # The client that sent the text is told.
        assert _MARK in (job.error or "")
        # The log is not.
        assert logged.records, "run_plan logged nothing"
        assert _MARK not in logged.text
        assert f"{kind} (its message is not logged)" in logged.text

    def test_a_parse_error(self, logged):
        source = _fresh("vyos")

        def parse(raw):
            raise ParseError(f"line 1: {_SECRET}")

        source.parse = parse
        job = run_plan(source, _fresh("juniper_junos"), _SOURCE)
        self._held(job, logged, "netcanon.migration.codecs.base.ParseError")

    def test_a_render_error(self, logged):
        target = _fresh("juniper_junos")

        def render(tree):
            raise RenderError(f"cannot write {_SECRET}")

        target.render = render
        job = run_plan(_fresh("vyos"), target, _SOURCE)
        self._held(job, logged, "netcanon.migration.codecs.base.RenderError")

    def test_an_unexpected_error_and_its_cause(self, logged):
        def transform(tree):
            try:
                {}[_SECRET]
            except KeyError as exc:
                raise IndexError(_SECRET) from exc

        job = run_plan(
            _fresh("vyos"), _fresh("juniper_junos"), _SOURCE, transforms=[transform],
        )
        self._held(job, logged, "IndexError")
        assert "KeyError (its message is not logged)" in logged.text


# ---------------------------------------------------------------------------
# Every module that logs a traceback
# ---------------------------------------------------------------------------

#: The modules whose logger keeps messages out: each can log a crash on
#: config text a request carried.
_KEEPS_MESSAGES_OUT = {
    "netcanon.services.migration_pipeline":
        "run_plan's nets: a codec's crash on the config it was given",
    "netcanon.api.routes.sanitize":
        "the sanitiser's crash net: a codec's crash on the upload",
    "netcanon.api.routes.ui":
        "the handler of an unhandled error, which is where a crash after "
        "run_plan's net arrives (run_translation lets it through)",
}

#: The other modules that log a traceback, and why no config text a
#: request carried reaches one.
_NO_CONFIG_TEXT = {
    "netcanon.api.routes.configs":
        "writing a translation's output to disk, and opening a stored file "
        "in the desktop's editor: the errors are the file system's, about a "
        "path, and nothing here parses config text",
    "netcanon.api.routes.schedules":
        "a scheduled backup and its retention rule: the backup side, which "
        "parses no request's config text",
    "netcanon.main":
        "the scheduler's listener for a job that failed: a scheduled backup",
    "netcanon.migration":
        "a codec package that fails to import at start-up, before any "
        "config text has been read",
    "netcanon.services.backup_runner":
        "a backup job: a collector's error about the connection to the "
        "operator's own device.  It parses no request's config text; "
        "whether a collector's message can carry what a device printed is "
        "a question of the backup side, not settled here",
    "netcanon.services.config_prune":
        "deleting a stored file: the file system's error, about a path",
    "netcanon.storage.file_store":
        "listing stored files and their metadata: the file system's and "
        "JSON's errors, about a path",
    "netcanon_desktop.__main__":
        "a desktop start-up that failed, before any request",
    "netcanon_desktop.app":
        "opening the configs folder in the file explorer",
    "netcanon_desktop.preferences_dialog":
        "opening a folder from the preferences dialog",
    "netcanon_desktop.tray":
        "stopping the tray icon at shutdown",
    "netcanon_desktop.window":
        "a window callback at shutdown",
}

_LOGGER_NAMES = {"logger", "log", "logging", "_log", "_logger", "LOG"}
_TRACEBACK_CALLS = {"print_exc", "format_exc", "print_exception", "format_exception"}


def _logs_a_traceback(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        receiver = node.func.value
        if (
            node.func.attr == "exception"
            and isinstance(receiver, ast.Name)
            and receiver.id in _LOGGER_NAMES
        ):
            return True
        if (
            node.func.attr in _TRACEBACK_CALLS
            and isinstance(receiver, ast.Name)
            and receiver.id == "traceback"
        ):
            return True
        for keyword in node.keywords:
            if keyword.arg != "exc_info":
                continue
            if isinstance(keyword.value, ast.Constant) and not keyword.value.value:
                continue
            return True
    return False


def _module_name(path: Path) -> str:
    parts = list(path.relative_to(_ROOT).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _modules_that_log_a_traceback() -> set[str]:
    found = set()
    for package in ("netcanon", "netcanon_desktop"):
        for path in sorted((_ROOT / package).rglob("*.py")):
            if path.name == "logging_config.py" and path.parent.name == "netcanon":
                continue  # the filter itself
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            if _logs_a_traceback(tree):
                found.add(_module_name(path))
    return found


class TestEveryModuleThatLogsATraceback:
    def test_each_is_in_the_table(self):
        found = _modules_that_log_a_traceback()
        tabled = set(_KEEPS_MESSAGES_OUT) | set(_NO_CONFIG_TEXT)
        assert found - tabled == set(), (
            "these modules log a traceback and are in neither table of "
            "this module: put the logger of one that can log a crash on "
            "config text through keep_exception_messages_out and list it "
            "in _KEEPS_MESSAGES_OUT, or list it in _NO_CONFIG_TEXT with the "
            "reason no config text reaches it"
        )
        assert tabled - found == set(), "these no longer log a traceback"

    def test_the_tables_do_not_overlap(self):
        assert set(_KEEPS_MESSAGES_OUT).isdisjoint(_NO_CONFIG_TEXT)

    @pytest.mark.parametrize("name", sorted(_KEEPS_MESSAGES_OUT))
    def test_the_logger_keeps_messages_out(self, name):
        importlib.import_module(name)
        filters = logging.getLogger(name).filters
        assert any(isinstance(f, ExceptionMessagesOut) for f in filters)

    def test_the_finder_finds_each_form(self):
        # Each form the finder knows, and the forms it leaves alone: a
        # finder that found nothing would pass the table test as well.
        def finds(src: str) -> bool:
            return _logs_a_traceback(ast.parse(src))

        assert finds("logger.exception('x')")
        assert finds("logging.exception('x')")
        assert finds("log.error('x', exc_info=True)")
        assert finds("logger.error('x', exc_info=exc)")
        assert finds("logger.error('x', exc_info=e.traceback is not None)")
        assert finds("traceback.print_exc()")
        assert not finds("logger.error('x', exc_info=False)")
        assert not finds("future.exception()")
        assert not finds("logger.error('x: %s', type(exc).__name__)")
