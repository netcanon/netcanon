"""
Desktop smoke test -- the embedded server takes a schedule's retention rule
as the web platform does.

The rule is server logic, and the schedule form is a page the desktop window
shows, so the desktop platform needs no code of its own; this proves the
embedded ``ServerThread`` keeps a rule it is given, returns it, and refuses
one that names nothing to keep.

Complements ``tests/integration/test_schedules_api.py::TestScheduleRetention``
(TestClient, and a run that applies the rule) and
``tests/unit/test_config_prune.py`` (the selection).
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from netcanon.config import Settings
from netcanon.main import create_app
from netcanon_desktop.server import ServerThread

pytestmark = pytest.mark.desktop


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _request(port: int, method: str, path: str, body: dict | None = None) -> tuple[int, object]:
    """Send *body* as JSON, if any; the status and the decoded answer."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=data,
        headers={"Content-Type": "application/json"}, method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class TestScheduleRetentionServedByEmbeddedServer:
    def test_a_rule_is_kept_and_one_that_names_nothing_refused(self, tmp_path: Path) -> None:
        settings = Settings(
            data_dir=tmp_path / "data", configs_dir=tmp_path / "configs",
            backup_concurrency=1,
        )
        app = create_app(settings)
        port = _free_port()
        server = ServerThread(app, port=port, log_level="critical")
        payload = {"name": "nightly", "interval_minutes": 1440, "target_type_keys": ["Cisco"]}
        server.start()
        try:
            server.wait_ready(timeout=10.0)
            made, body = _request(
                port, "POST", "/api/v1/schedules/", {**payload, "retention": {"keep_days": 30}},
            )
            listed_status, listed = _request(port, "GET", "/api/v1/schedules/")
            refused, _body = _request(
                port, "POST", "/api/v1/schedules/", {**payload, "retention": {}},
            )
        finally:
            server.stop()
            server.join(timeout=5.0)

        rule = {"keep_newest": None, "keep_days": 30}
        assert made == 201
        assert body["retention"] == rule
        assert listed_status == 200
        assert [s["retention"] for s in listed] == [rule]
        assert refused == 422

    def test_a_rule_is_changed_cleared_and_a_bodiless_change_refused(
        self, tmp_path: Path,
    ) -> None:
        settings = Settings(
            data_dir=tmp_path / "data", configs_dir=tmp_path / "configs",
            backup_concurrency=1,
        )
        app = create_app(settings)
        port = _free_port()
        server = ServerThread(app, port=port, log_level="critical")
        payload = {
            "name": "nightly", "interval_minutes": 1440, "target_type_keys": ["Cisco"],
            "retention": {"keep_days": 30},
        }
        server.start()
        try:
            server.wait_ready(timeout=10.0)
            _made, body = _request(port, "POST", "/api/v1/schedules/", payload)
            path = f"/api/v1/schedules/{body['id']}/retention"
            changed, changed_body = _request(
                port, "PUT", path, {"retention": {"keep_newest": 3}},
            )
            refused, _body = _request(port, "PUT", path, {})
            cleared, cleared_body = _request(port, "PUT", path, {"retention": None})
            _status, listed = _request(port, "GET", "/api/v1/schedules/")
        finally:
            server.stop()
            server.join(timeout=5.0)

        assert changed == 200
        assert changed_body["retention"] == {"keep_newest": 3, "keep_days": None}
        assert refused == 422
        assert cleared == 200
        assert cleared_body["retention"] is None
        assert [s["retention"] for s in listed] == [None]
