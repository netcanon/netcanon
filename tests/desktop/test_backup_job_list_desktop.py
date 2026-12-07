"""
Desktop smoke test -- the embedded server pages the backup-job list as
the web platform does.

The paging is server logic, so the desktop platform needs no code of
its own; this proves the embedded ``ServerThread`` serves it, with the
two headers that say what the list leaves out, and refuses a page size
out of range.

Complements ``tests/integration/test_jobs_disk_fallback.py``
(TestClient).
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from netcanon.config import Settings
from netcanon.main import create_app
from netcanon.models.backup import BackupJob, JobStatus
from netcanon_desktop.server import ServerThread

pytestmark = pytest.mark.desktop


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _lower(headers: object) -> dict[str, str]:
    return {name.lower(): value for name, value in headers.items()}


def _get(port: int, path: str) -> tuple[int, dict[str, str], object]:
    """GET *path*; the status, the headers (names in lower case: the
    server sends them so) and the decoded body, whatever the status."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as resp:
            return resp.status, _lower(resp.headers), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, _lower(exc.headers), json.loads(exc.read().decode("utf-8"))


class TestTheJobListServedByEmbeddedServer:
    def test_a_page_and_its_counts(self, tmp_path: Path) -> None:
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
            base = datetime(2026, 5, 1, tzinfo=UTC)
            ids = []
            for hour in range(3):
                job = BackupJob(
                    id=str(uuid.uuid4()), status=JobStatus.completed, total_devices=1,
                    created_at=base + timedelta(hours=hour),
                )
                app.state.job_store.save(job)
                app.state.jobs[job.id] = job
                ids.append(job.id)
            status, headers, body = _get(port, "/api/v1/backups/?limit=2&offset=1")
            refused, _headers, _body = _get(port, "/api/v1/backups/?limit=0")
        finally:
            server.stop()
            server.join(timeout=5.0)

        assert status == 200
        assert [job["id"] for job in body] == [ids[1], ids[0]]
        assert headers["x-total-count"] == "3"
        assert headers["x-jobs-recorded"] == "3"
        assert refused == 422
