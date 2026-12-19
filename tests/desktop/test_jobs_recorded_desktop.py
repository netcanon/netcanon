"""
Desktop smoke test -- the embedded server lists every job recorded on disk
as the web platform does.

Listing the records is server logic, and the Jobs page is a page the desktop
window shows, so the desktop platform needs no code of its own; this proves
the embedded ``ServerThread`` answers ``?recorded=true`` and
``/jobs?recorded=1`` with jobs that are on disk and not in memory.

Complements ``tests/integration/test_jobs_disk_fallback.py::
TestBrowsingEveryRecordedJob`` (TestClient) and
``tests/unit/test_job_store.py::TestFileJobStoreLoadPage`` (the order).
"""

from __future__ import annotations

import json
import os
import socket
import urllib.request
import uuid
from datetime import UTC, datetime
from email.message import Message
from pathlib import Path

import pytest

from netcanon.config import Settings
from netcanon.main import create_app
from netcanon.models.backup import BackupJob, BackupResult, JobStatus
from netcanon_desktop.server import ServerThread

pytestmark = pytest.mark.desktop


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(port: int, path: str) -> tuple[int, Message, str]:
    """The status, the headers (names in any case) and the text of ``GET path``."""
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as resp:
        return resp.status, resp.headers, resp.read().decode("utf-8")


class TestRecordedJobsServedByEmbeddedServer:
    def test_jobs_on_disk_and_not_in_memory_are_listed(self, tmp_path: Path) -> None:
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
            store = app.state.job_store
            ids = []
            for n in range(3):
                job = BackupJob(
                    id=str(uuid.uuid4()), status=JobStatus.completed,
                    created_at=datetime(2026, 5, 1, n, tzinfo=UTC), total_devices=1,
                )
                store.save(job)  # on disk only: the memory list never saw it
                when = (n + 1) * 10**9
                os.utime(store._dir / f"{job.id}.json", ns=(when, when))
                ids.append(job.id)
            memory_status, _headers, memory = _get(port, "/api/v1/backups/")
            status, headers, listed = _get(port, "/api/v1/backups/?recorded=true")
            page_status, _headers, page = _get(port, "/jobs?recorded=1")
        finally:
            server.stop()

        assert memory_status == 200
        assert json.loads(memory) == []
        assert status == 200
        assert [j["id"] for j in json.loads(listed)] == ids[::-1]
        assert headers["X-Total-Count"] == "3"
        assert page_status == 200
        assert 'data-testid="jobs-recorded-note"' in page
        for job_id in ids:
            assert f'data-job-id="{job_id}"' in page


class TestAJobAStoppedServerLeftDesktop:
    def test_the_embedded_server_serves_it_finished(self, tmp_path: Path) -> None:
        """A desktop that was quit, or ended, with a backup pending starts
        again with that job finished, as the web platform does."""
        from netcanon.storage.job_store import FileJobStore

        settings = Settings(
            data_dir=tmp_path / "data", configs_dir=tmp_path / "configs",
            backup_concurrency=1,
        )
        left = BackupJob(
            id=str(uuid.uuid4()), status=JobStatus.pending,
            created_at=datetime(2026, 5, 1, tzinfo=UTC), total_devices=1,
            results=[BackupResult(
                device_type="Cisco", host="192.0.2.1", status="queued",
                duration_seconds=0.0,
            )],
        )
        FileJobStore(settings.effective_data_dir / "jobs").save(left)
        app = create_app(settings)
        port = _free_port()
        server = ServerThread(app, port=port, log_level="critical")
        server.start()
        try:
            server.wait_ready(timeout=10.0)
            status, _headers, body = _get(port, f"/api/v1/backups/{left.id}")
        finally:
            server.stop()
        assert status == 200
        assert json.loads(body)["status"] == "failed"
        row = json.loads(body)["results"][0]
        assert row["status"] == "failed"
        assert "the server stopped before this device's backup finished" in (
            row["error"]
        )
