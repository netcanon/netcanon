"""
Integration tests for R8 backup-job registry: bounded memory + disk
lazy-load.

Pre-R8 ``app.state.jobs`` was an unbounded ``dict[str, BackupJob]``
that grew indefinitely as jobs ran.  R8 replaces it with
:class:`netcanon.storage.job_registry.BackupJobRegistry`, an LRU-
bounded cache backed by ``FileJobStore``.  These tests assert the
end-to-end contract from the operator-facing API:

* ``POST /api/v1/backups/`` over the cap → oldest jobs evict from
  memory (don't appear in ``GET /api/v1/backups/``).
* ``GET /api/v1/backups/{id}`` for an evicted-but-on-disk job still
  returns 200 with the full record (lazy-loads transparently).
* ``GET /api/v1/backups/{id}`` for a truly-missing job returns 404.

The route handlers themselves are unchanged from pre-R8 — they
operate on a dict-like surface.  These tests confirm the registry
swap didn't break any of the contracts they relied on.
"""

from __future__ import annotations

import os
import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from netcanon.models.backup import BackupJob, JobStatus

pytestmark = pytest.mark.integration


def _make_job(
    *,
    job_id: str | None = None,
    created_at: datetime | None = None,
) -> BackupJob:
    return BackupJob(
        id=job_id or str(uuid.uuid4()),
        status=JobStatus.completed,
        created_at=created_at or datetime.now(UTC),
        total_devices=1,
    )


class TestBoundedMemory:
    def test_list_endpoint_returns_memory_resident_only(self, client):
        """Seed more jobs on disk than the cache holds, then verify the
        list endpoint returns only memory-resident.  Uses the actual
        registry on app.state (which warmed from the empty dir at
        startup) — we directly insert via the registry's __setitem__
        + the underlying disk store to control state."""
        registry = client.app.state.jobs
        store = client.app.state.job_store
        # Force a small cap for this test by replacing the registry
        # with one capped at 3.
        from netcanon.storage.job_registry import BackupJobRegistry
        client.app.state.jobs = BackupJobRegistry(
            store, max_memory_jobs=3, warm_cache=False,
        )
        # Insert 5 jobs (cap is 3 → 2 oldest evict from memory).
        base = datetime(2026, 5, 1, tzinfo=UTC)
        jobs = [
            _make_job(created_at=base + timedelta(hours=i))
            for i in range(5)
        ]
        for j in jobs:
            store.save(j)
            client.app.state.jobs[j.id] = j
        # List endpoint returns memory-resident jobs only.
        resp = client.get("/api/v1/backups/")
        assert resp.status_code == 200
        listed_ids = [j["id"] for j in resp.json()]
        # The 3 most-recent inserts survived; the 2 oldest are evicted.
        assert set(listed_ids) == {j.id for j in jobs[-3:]}
        # The headers say what the list leaves out: it holds 3, and 5
        # are on disk, the 2 older ones by id only.
        assert resp.headers["X-Total-Count"] == "3"
        assert resp.headers["X-Jobs-Recorded"] == "5"
        # Restore the registry so other tests aren't affected.
        client.app.state.jobs = registry


class TestPagingTheList:
    """``GET /api/v1/backups/?limit=&offset=`` returns the list a page
    at a time, newest first, and ``X-Total-Count`` says how many jobs
    the whole list holds."""

    @pytest.fixture()
    def five(self, client):
        """Five jobs an hour apart, in memory and on disk; their ids,
        newest first."""
        registry = client.app.state.jobs
        store = client.app.state.job_store
        from netcanon.storage.job_registry import BackupJobRegistry
        client.app.state.jobs = BackupJobRegistry(
            store, max_memory_jobs=10, warm_cache=False,
        )
        base = datetime(2026, 5, 1, tzinfo=UTC)
        jobs = [_make_job(created_at=base + timedelta(hours=i)) for i in range(5)]
        for j in jobs:
            store.save(j)
            client.app.state.jobs[j.id] = j
        yield [j.id for j in reversed(jobs)]
        client.app.state.jobs = registry

    def test_each_page_is_the_next_of_the_newest(self, client, five):
        pages = []
        for offset in (0, 2, 4):
            resp = client.get(f"/api/v1/backups/?limit=2&offset={offset}")
            assert resp.status_code == 200
            assert resp.headers["X-Total-Count"] == "5"
            assert resp.headers["X-Jobs-Recorded"] == "5"
            pages.append([j["id"] for j in resp.json()])
        assert pages == [five[0:2], five[2:4], five[4:5]]

    def test_no_limit_is_the_whole_list(self, client, five):
        resp = client.get("/api/v1/backups/?offset=1")
        assert [j["id"] for j in resp.json()] == five[1:]
        resp = client.get("/api/v1/backups/")
        assert [j["id"] for j in resp.json()] == five
        assert resp.headers["X-Total-Count"] == "5"

    def test_past_the_end_is_empty(self, client, five):
        resp = client.get("/api/v1/backups/?limit=2&offset=5")
        assert resp.status_code == 200
        assert resp.json() == []
        assert resp.headers["X-Total-Count"] == "5"

    @pytest.mark.parametrize("query", [
        "limit=0", "limit=1001", "limit=-1", "offset=-1", "limit=two",
    ])
    def test_a_value_out_of_range_is_refused(self, client, query):
        resp = client.get(f"/api/v1/backups/?{query}")
        assert resp.status_code == 422, query


class TestDiskFallback:
    def test_get_by_id_lazy_loads_evicted_job(self, client):
        """A job that was evicted from memory but still exists on
        disk should be retrievable via ``GET /api/v1/backups/{id}``.
        This is the core promise of the R8 design — operators don't
        lose access to historical jobs just because they're old."""
        registry = client.app.state.jobs
        store = client.app.state.job_store
        from netcanon.storage.job_registry import BackupJobRegistry
        client.app.state.jobs = BackupJobRegistry(
            store, max_memory_jobs=2, warm_cache=False,
        )
        # Persist a job to disk + cache.
        evicted = _make_job()
        store.save(evicted)
        client.app.state.jobs[evicted.id] = evicted
        # Insert 2 more jobs → evicted should fall out of cache.
        for _ in range(2):
            j = _make_job()
            store.save(j)
            client.app.state.jobs[j.id] = j
        # Confirm the targeted job is no longer in memory.
        assert evicted.id not in list(client.app.state.jobs.keys())
        # But GET /api/v1/backups/{id} still returns it (disk fallback).
        resp = client.get(f"/api/v1/backups/{evicted.id}")
        assert resp.status_code == 200
        assert resp.json()["id"] == evicted.id
        client.app.state.jobs = registry

    def test_get_by_id_404_for_truly_missing_job(self, client):
        """A job ID that doesn't exist in memory OR on disk should
        still return 404 — disk fallback doesn't make the API too
        permissive."""
        resp = client.get(f"/api/v1/backups/{uuid.uuid4()}")
        assert resp.status_code == 404


class TestRegistryWiredCorrectly:
    """Sanity check that ``app.state.jobs`` is the registry instance,
    not the pre-R8 plain dict.  Catches accidental regressions where
    a startup hook overwrites it."""

    def test_app_state_jobs_is_registry(self, client):
        from netcanon.storage.job_registry import BackupJobRegistry
        assert isinstance(client.app.state.jobs, BackupJobRegistry)

    def test_registry_uses_settings_cap(self, client):
        """The registry's cap should reflect the Settings value
        (default 1000) — not a hardcoded literal."""
        assert client.app.state.jobs.max_memory_jobs == 1000


class TestBrowsingEveryRecordedJob:
    """``GET /api/v1/backups/?recorded=true`` and ``/jobs?recorded=1``
    page through every job on disk, the most recently written record
    first, past the jobs held in memory."""

    @pytest.fixture()
    def on_disk(self, client):
        """Five jobs on disk, the last three written held in memory; their
        ids in the order their records were written, newest first."""
        registry = client.app.state.jobs
        store = client.app.state.job_store
        from netcanon.storage.job_registry import BackupJobRegistry
        client.app.state.jobs = BackupJobRegistry(
            store, max_memory_jobs=3, warm_cache=False,
        )
        base = datetime(2026, 5, 1, tzinfo=UTC)
        jobs = [_make_job(created_at=base + timedelta(hours=i)) for i in range(5)]
        # The records are written in another order than the jobs began.
        written = [jobs[i] for i in (1, 0, 3, 2, 4)]
        for when, job in enumerate(written, start=1):
            store.save(job)
            os.utime(store._dir / f"{job.id}.json", ns=(when * 10**9, when * 10**9))
            client.app.state.jobs[job.id] = job
        yield [j.id for j in reversed(written)]
        client.app.state.jobs = registry

    def test_every_record_is_listed_newest_file_first(self, client, on_disk):
        resp = client.get("/api/v1/backups/?recorded=true")
        assert resp.status_code == 200
        assert [j["id"] for j in resp.json()] == on_disk
        assert resp.headers["X-Total-Count"] == "5"
        assert resp.headers["X-Jobs-Recorded"] == "5"
        assert len(client.get("/api/v1/backups/").json()) == 3

    def test_each_page_is_the_next_of_the_records(self, client, on_disk):
        pages = [
            [
                j["id"]
                for j in client.get(
                    f"/api/v1/backups/?recorded=true&limit=2&offset={offset}"
                ).json()
            ]
            for offset in (0, 2, 4, 6)
        ]
        assert pages == [on_disk[0:2], on_disk[2:4], on_disk[4:5], []]

    def test_browsing_evicts_none_of_the_jobs_in_memory(self, client, on_disk):
        before = [j["id"] for j in client.get("/api/v1/backups/").json()]
        assert client.get("/api/v1/backups/?recorded=true").status_code == 200
        assert client.get("/jobs?recorded=1").status_code == 200
        assert [j["id"] for j in client.get("/api/v1/backups/").json()] == before

    def test_a_job_in_memory_is_shown_as_memory_holds_it(self, client, on_disk):
        job_id = on_disk[0]
        held = client.app.state.jobs[job_id]
        client.app.state.jobs[job_id] = held.model_copy(
            update={"status": JobStatus.running},
        )
        listed = {
            j["id"]: j for j in client.get("/api/v1/backups/?recorded=true").json()
        }
        assert listed[job_id]["status"] == "running"

    def test_the_jobs_page_links_to_every_record_and_lists_them(
        self, client, on_disk,
    ):
        html = client.get("/jobs").text
        assert 'href="/jobs?recorded=1" data-testid="jobs-browse-recorded-link"' in html
        html = client.get("/jobs?recorded=1").text
        cards = re.findall(r'data-testid="job-card" data-job-id="([^"]+)"', html)
        assert cards == on_disk
        assert 'data-testid="jobs-recorded-note"' in html
        assert 'data-testid="jobs-older-on-disk"' not in html


# ---------------------------------------------------------------------------
# A job a stopped server left pending
# ---------------------------------------------------------------------------


class TestAJobAStoppedServerLeft:
    """A record a server left pending when it stopped is finished when the
    next server starts alone, and served so; a server that starts while
    another process uses the records leaves it."""

    @staticmethod
    def _left_pending(test_settings):
        from netcanon.storage.job_store import FileJobStore

        store = FileJobStore(test_settings.effective_data_dir / "jobs")
        left = _make_job().model_copy(update={"status": JobStatus.pending})
        store.save(left)
        return store, left

    def test_the_next_start_serves_it_finished(self, test_app, test_settings):
        from fastapi.testclient import TestClient

        _store, left = self._left_pending(test_settings)
        with TestClient(test_app) as c:
            got = c.get(f"/api/v1/backups/{left.id}")
            listed = c.get("/api/v1/backups/?recorded=true")
        assert got.status_code == 200
        assert got.json()["status"] == "failed"
        assert got.json()["completed_at"] is not None
        assert [j["status"] for j in listed.json() if j["id"] == left.id] == [
            "failed"
        ]

    def test_a_start_beside_another_server_leaves_it(
        self, test_app, test_settings,
    ):
        from fastapi.testclient import TestClient

        other, left = self._left_pending(test_settings)
        other.start_serving()  # finishes it: started before the record...
        other.save(left)  # ...which another server then wrote again
        try:
            with TestClient(test_app) as c:
                got = c.get(f"/api/v1/backups/{left.id}")
        finally:
            other.stop_serving()
        assert got.json()["status"] == "pending"

    def test_a_job_the_server_never_ran_is_finished_device_by_device(
        self, test_app, test_settings,
    ):
        """The record the route writes, for a server that stopped before
        the job ran: a queued row for each device, each finished with the
        reason at the next start.  The answer to the POST is what it was:
        no rows."""
        from unittest.mock import patch

        from fastapi.testclient import TestClient

        from netcanon.services import backup_runner
        from netcanon.storage.job_store import FileJobStore

        # No executor, so the first server lets go of the records as it
        # stops rather than from a thread that waits for its jobs.
        backup_runner.reset_job_executor()
        devices = [
            {
                "type_key": "Cisco",
                "host": host,
                "credentials": {"username": "admin", "password": "testpass"},
            }
            for host in ("192.0.2.1", "192.0.2.2")
        ]
        with (
            patch("netcanon.api.routes.backups.submit_backup_job"),
            TestClient(test_app) as c,
        ):
            posted = c.post("/api/v1/backups", json={"devices": devices})
        assert posted.status_code == 202
        assert posted.json()["results"] == []
        job_id = posted.json()["id"]
        written = FileJobStore(
            test_settings.effective_data_dir / "jobs"
        ).load_one(job_id)
        assert written is not None
        assert written.status is JobStatus.pending
        assert [(r.host, r.status) for r in written.results] == [
            ("192.0.2.1", "queued"), ("192.0.2.2", "queued"),
        ]
        with TestClient(test_app) as c:
            got = c.get(f"/api/v1/backups/{job_id}").json()
        assert got["status"] == "failed"
        assert [r["status"] for r in got["results"]] == ["failed", "failed"]
        assert all(
            "the server stopped before this device's backup finished"
            in r["error"]
            for r in got["results"]
        )
