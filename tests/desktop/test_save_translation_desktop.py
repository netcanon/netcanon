"""
Desktop smoke test -- the embedded server keeps a translation's output as a
stored config, as the web platform does.

Saving is server logic, and the Migrate page is a page the desktop window
shows, so the desktop platform needs no code of its own; this proves the
embedded ``ServerThread`` writes the output into the configs folder the
desktop preferences name, lists it marked as translated, and refuses output
that has no device type to be stored under.

Complements ``tests/integration/test_save_translation_api.py`` (TestClient)
and ``tests/e2e/test_migrate_save_output.py`` (the page).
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


class TestSaveATranslationOnTheEmbeddedServer:
    def test_it_is_written_listed_marked_and_refused_without_a_type(self, tmp_path: Path) -> None:
        settings = Settings(
            data_dir=tmp_path / "data", configs_dir=tmp_path / "configs",
            backup_concurrency=1,
        )
        app = create_app(settings)
        port = _free_port()
        server = ServerThread(app, port=port, log_level="critical")
        body = {
            "raw_text": "hostname new-sw\n", "target": "aruba_aoscx",
            "source": "cisco_iosxe_cli", "host": "sw1",
        }
        server.start()
        try:
            server.wait_ready(timeout=10.0)
            saved, record = _request(port, "POST", "/api/v1/configs/", body)
            listed_status, listed = _request(port, "GET", "/api/v1/configs/")
            refused, _answer = _request(port, "POST", "/api/v1/configs/", {**body, "target": "dell_os10"})
        finally:
            server.stop()
            server.join(timeout=5.0)

        assert saved == 200
        assert (record["device_type"], record["host"], record["translated_from"]) == (
            "ArubaCX", "sw1", "cisco_iosxe_cli",
        )
        written = tmp_path / "configs" / "ArubaCX" / "sw1" / record["filename"]
        assert written.read_text(encoding="utf-8") == "hostname new-sw\n"
        assert listed_status == 200
        assert [(c["filename"], c["translated_from"]) for c in listed] == [
            (record["filename"], "cisco_iosxe_cli"),
        ]
        assert refused == 422
