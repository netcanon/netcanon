"""A crash on a request's config text reaches no log with its message.

The API's half of ``tests/unit/test_a_crash_log_holds_no_config_text.py``:
the sanitiser's crash net, the application's handler of an unhandled
error, and ``uvicorn.error``, on which uvicorn logs that error again when
Starlette re-raises it.  Each is handed an exception whose message holds
a planted secret, and the captured log is read for it.  The client's
answer is held as it was: the sanitiser names the exception's type, and
an unhandled error is a bare 500.
"""

from __future__ import annotations

import io
import logging

import pytest
from fastapi.testclient import TestClient

from netcanon.logging_config import ExceptionMessagesOut

pytestmark = pytest.mark.integration

_SECRET = "snmp-server community Pl4nted-S3cret RO"
_MARK = "Pl4nted-S3cret"


def _crash(*_a, **_k):
    try:
        {}[_SECRET]
    except KeyError as exc:
        raise IndexError(f"line 7: {_SECRET}") from exc


class TestTheSanitisersNet:
    def test_its_log_has_the_type_and_not_the_message(self, client, monkeypatch, caplog):
        caplog.set_level(logging.ERROR, logger="netcanon.api.routes.sanitize")
        monkeypatch.setattr("netcanon.api.routes.sanitize.sanitize_text", _crash)
        resp = client.post(
            "/api/v1/sanitize",
            data={"source_vendor": "aruba_aoss"},
            files={"config": ("c.cfg", "hostname x\n", "text/plain")},
        )
        assert resp.status_code == 422
        assert "IndexError" in resp.json()["detail"]
        assert any(r.name == "netcanon.api.routes.sanitize" for r in caplog.records)
        assert "IndexError (its message is not logged)" in caplog.text
        assert "KeyError (its message is not logged)" in caplog.text
        assert _MARK not in caplog.text


class TestAnUnhandledError:
    def test_neither_log_has_the_message(self, test_app, caplog):
        @test_app.get("/__crash_on_config__", include_in_schema=False)
        async def _boom():  # pragma: no cover - body never returns
            _crash()

        caplog.set_level(logging.ERROR)
        with TestClient(test_app, raise_server_exceptions=False) as c:
            resp = c.get("/__crash_on_config__")
        assert resp.status_code == 500
        assert resp.json() == {"detail": "Internal Server Error"}
        assert any(r.name == "netcanon.api.routes.ui" for r in caplog.records)
        assert "IndexError (its message is not logged)" in caplog.text
        assert _MARK not in caplog.text

    def test_uvicorn_logs_it_again_without_the_message(self, test_app):
        # What uvicorn does with the error Starlette re-raises after the
        # handler has answered (``Exception in ASGI application``, with the
        # exception as exc_info).  The application is made first: that is
        # where the filter is put on uvicorn's logger.  The text is read
        # from a handler on that logger, as uvicorn's own handler would
        # write it: uvicorn's logging config stops the ``uvicorn`` loggers
        # from propagating, so a capture at the root may see nothing.
        assert test_app is not None
        uvicorn_error = logging.getLogger("uvicorn.error")
        assert any(isinstance(f, ExceptionMessagesOut) for f in uvicorn_error.filters)
        written = io.StringIO()
        handler = logging.StreamHandler(written)
        handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        level, disabled = uvicorn_error.level, uvicorn_error.disabled
        uvicorn_error.addHandler(handler)
        uvicorn_error.setLevel(logging.ERROR)
        uvicorn_error.disabled = False
        try:
            try:
                _crash()
            except IndexError as exc:
                uvicorn_error.error("Exception in ASGI application\n", exc_info=exc)
        finally:
            uvicorn_error.removeHandler(handler)
            uvicorn_error.setLevel(level)
            uvicorn_error.disabled = disabled
        text = written.getvalue()
        assert "Exception in ASGI application" in text
        assert "IndexError (its message is not logged)" in text
        assert _MARK not in text
