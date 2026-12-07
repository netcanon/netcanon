"""
Desktop smoke test -- the embedded server prunes stored configs by a
retention rule as the web platform does.

Pruning is server logic, so the desktop platform needs no code of its own;
this proves the embedded ``ServerThread`` serves it: a dry run deletes
nothing, a real run deletes what the dry run listed, and a rule that says
nothing about what to keep is refused.

Complements ``tests/integration/test_configs_api.py::TestPruneConfigs``
(TestClient) and ``tests/unit/test_config_prune.py`` (the selection).
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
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


def _post(port: int, path: str, body: dict) -> tuple[int, object]:
    """POST *body* as JSON; the status and the decoded answer."""
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class TestPruneServedByEmbeddedServer:
    def test_a_dry_run_then_a_real_one(self, tmp_path: Path) -> None:
        settings = Settings(
            data_dir=tmp_path / "data", configs_dir=tmp_path / "configs",
            backup_concurrency=1,
        )
        app = create_app(settings)
        port = _free_port()
        server = ServerThread(app, port=port, log_level="critical")
        server.start()
        try:
            server.wait_ready(timeout=10.0)
            # The store is made at startup.
            now = datetime.now(UTC)
            names = [
                app.state.storage.save(
                    "Cisco", "192.168.1.1", now - timedelta(days=d), "cfg", "hostname a\n",
                ).filename
                for d in (0, 1, 2)
            ]
            dry_status, dry = _post(port, "/api/v1/configs/prune", {"keep_newest": 1})
            after_dry = {r.filename for r in app.state.storage.list_configs()}
            real_status, real = _post(
                port, "/api/v1/configs/prune", {"keep_newest": 1, "dry_run": False},
            )
            refused, _body = _post(port, "/api/v1/configs/prune", {"dry_run": False})
        finally:
            server.stop()
            server.join(timeout=5.0)

        assert dry_status == 200
        assert dry["selected"] == names[1:] and dry["deleted"] == []
        assert after_dry == set(names)
        assert real_status == 200
        assert real["deleted"] == names[1:]
        assert {r.filename for r in app.state.storage.list_configs()} == {names[0]}
        assert refused == 422
