"""
Unit tests for ``netcanon.storage.job_store.FileJobStore`` and
``netcanon.storage.schedule_store.FileScheduleStore``.

All I/O is directed to pytest's ``tmp_path`` — no network, no shared state.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest

from netcanon.models.backup import BackupJob, BackupResult, JobStatus
from netcanon.models.schedule import BackupSchedule, ScheduleDevice
from netcanon.storage.job_store import FileJobStore
from netcanon.storage.schedule_store import FileScheduleStore

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ts(
    year: int = 2026,
    month: int = 4,
    day: int = 14,
    hour: int = 12,
    minute: int = 0,
    second: int = 0,
) -> datetime:
    """Return a UTC datetime for use as a stable timestamp in tests."""
    return datetime(year, month, day, hour, minute, second, tzinfo=UTC)


def _make_job(
    *,
    status: JobStatus = JobStatus.completed,
    total_devices: int = 3,
    created_at: datetime | None = None,
) -> BackupJob:
    """Return a minimal ``BackupJob`` suitable for persistence tests."""
    return BackupJob(
        id=str(uuid.uuid4()),
        status=status,
        total_devices=total_devices,
        created_at=created_at or _ts(),
    )


def _make_schedule(
    *,
    name: str = "nightly",
    interval_minutes: int = 60,
) -> BackupSchedule:
    """Return a minimal ``BackupSchedule`` suitable for persistence tests."""
    device = ScheduleDevice(
        type_key="Cisco",
        host="192.168.1.1",
        username="admin",
        password="secret",
    )
    return BackupSchedule(
        name=name,
        interval_minutes=interval_minutes,
        devices=[device],
    )


# ---------------------------------------------------------------------------
# FileJobStore — save()
# ---------------------------------------------------------------------------


class TestFileJobStoreSave:
    def test_save_creates_json_file_named_after_job_id(self, tmp_path: Path):
        store = FileJobStore(tmp_path)
        job = _make_job()
        store.save(job)
        assert (tmp_path / f"{job.id}.json").exists()

    def test_save_creates_store_directory_if_missing(self, tmp_path: Path):
        jobs_dir = tmp_path / "new_jobs_dir"
        assert not jobs_dir.exists()
        store = FileJobStore(jobs_dir)
        job = _make_job()
        store.save(job)
        assert (jobs_dir / f"{job.id}.json").exists()

    def test_save_round_trips_correctly_via_model_validate_json(self, tmp_path: Path):
        store = FileJobStore(tmp_path)
        job = _make_job(status=JobStatus.completed, total_devices=5, created_at=_ts())
        store.save(job)
        raw = (tmp_path / f"{job.id}.json").read_text(encoding="utf-8")
        loaded = BackupJob.model_validate_json(raw)
        assert loaded.id == job.id
        assert loaded.status == job.status
        assert loaded.total_devices == job.total_devices
        assert loaded.created_at == job.created_at


# ---------------------------------------------------------------------------
# FileJobStore — load_all()
# ---------------------------------------------------------------------------


class TestFileJobStoreLoadAll:
    def test_empty_directory_returns_empty_dict(self, tmp_path: Path):
        store = FileJobStore(tmp_path)
        assert store.load_all() == {}

    def test_after_one_save_load_all_returns_one_entry_keyed_by_job_id(
        self, tmp_path: Path
    ):
        store = FileJobStore(tmp_path)
        job = _make_job()
        store.save(job)
        result = store.load_all()
        assert len(result) == 1
        assert job.id in result

    def test_after_two_saves_load_all_returns_both_entries(self, tmp_path: Path):
        store = FileJobStore(tmp_path)
        job_a = _make_job(created_at=_ts(second=0))
        job_b = _make_job(created_at=_ts(second=1))
        store.save(job_a)
        store.save(job_b)
        result = store.load_all()
        assert len(result) == 2
        assert job_a.id in result
        assert job_b.id in result

    def test_load_all_silently_skips_corrupt_json_file(self, tmp_path: Path):
        store = FileJobStore(tmp_path)
        garbage_file = tmp_path / "badjob.json"
        garbage_file.write_text("not valid json }{", encoding="utf-8")
        # must not raise
        result = store.load_all()
        assert result == {}

    def test_load_all_preserves_status_total_devices_and_created_at(
        self, tmp_path: Path
    ):
        store = FileJobStore(tmp_path)
        job = _make_job(
            status=JobStatus.failed,
            total_devices=7,
            created_at=_ts(hour=9, minute=30),
        )
        store.save(job)
        loaded = store.load_all()[job.id]
        assert loaded.status == JobStatus.failed
        assert loaded.total_devices == 7
        assert loaded.created_at == _ts(hour=9, minute=30)


# ---------------------------------------------------------------------------
# FileJobStore — load_one() (R8 lazy-load fallback)
# ---------------------------------------------------------------------------


class TestFileJobStoreLoadOne:
    """``load_one`` powers ``BackupJobRegistry``'s disk fallback for
    get-by-id when the job has been evicted from the in-memory cache.
    Same parse + corrupt-skip semantics as ``load_all`` but for a
    single record."""

    def test_load_one_returns_job_when_file_exists(self, tmp_path: Path):
        store = FileJobStore(tmp_path)
        job = _make_job()
        store.save(job)
        result = store.load_one(job.id)
        assert result is not None
        assert result.id == job.id
        assert result.status == job.status

    def test_load_one_returns_none_when_file_missing(self, tmp_path: Path):
        """No file → ``None``.  Callers (BackupJobRegistry) translate
        this to ``KeyError`` to match dict semantics."""
        store = FileJobStore(tmp_path)
        result = store.load_one("nonexistent-job-id")
        assert result is None

    def test_load_one_returns_none_for_corrupt_file(self, tmp_path: Path):
        """Corrupt JSON → ``None`` (same behaviour as a missing file).
        Corruption is logged for operator visibility but doesn't
        propagate as an exception — same defensive pattern as
        ``load_all``."""
        store = FileJobStore(tmp_path)
        corrupt_id = "corrupt-id"
        (tmp_path / f"{corrupt_id}.json").write_text("not valid JSON")
        result = store.load_one(corrupt_id)
        assert result is None

    def test_load_one_round_trip_preserves_fields(self, tmp_path: Path):
        store = FileJobStore(tmp_path)
        job = _make_job(
            status=JobStatus.partial,
            total_devices=5,
            created_at=_ts(hour=14, minute=22),
        )
        store.save(job)
        result = store.load_one(job.id)
        assert result is not None
        assert result.status == JobStatus.partial
        assert result.total_devices == 5
        assert result.created_at == _ts(hour=14, minute=22)


# ---------------------------------------------------------------------------
# FileJobStore — list_job_ids() (R8 disk-scan diagnostics)
# ---------------------------------------------------------------------------


class TestFileJobStoreListJobIds:
    """Cheap directory scan used by ``BackupJobRegistry.total_disk_count``
    + diagnostic endpoints.  Returns only filenames — does not parse
    the JSON files."""

    def test_list_empty_dir_returns_empty_list(self, tmp_path: Path):
        store = FileJobStore(tmp_path)
        assert store.list_job_ids() == []

    def test_list_returns_one_id_per_json_file(self, tmp_path: Path):
        store = FileJobStore(tmp_path)
        jobs = [_make_job() for _ in range(3)]
        for j in jobs:
            store.save(j)
        result = store.list_job_ids()
        assert sorted(result) == sorted(j.id for j in jobs)

    def test_list_ignores_non_json_files(self, tmp_path: Path):
        store = FileJobStore(tmp_path)
        (tmp_path / "stray.txt").write_text("not a job")
        (tmp_path / "readme.md").write_text("# notes")
        store.save(_make_job())
        result = store.list_job_ids()
        assert len(result) == 1


# ---------------------------------------------------------------------------
# FileJobStore — the cap (max_jobs, the setting max_disk_jobs)
# ---------------------------------------------------------------------------


def _record(store: FileJobStore, jobs_dir: Path, job: BackupJob, when: int) -> None:
    """Save *job* and say its file last changed at *when* (seconds): the
    order the cap removes in, made exact for the test."""
    store.save(job)
    os.utime(jobs_dir / f"{job.id}.json", ns=(when * 10**9, when * 10**9))


def _on_disk(jobs_dir: Path) -> set[str]:
    return {p.stem for p in jobs_dir.glob("*.json")}


class TestFileJobStoreCap:
    def test_no_cap_keeps_every_record(self, tmp_path: Path):
        store = FileJobStore(tmp_path)
        jobs = [_make_job() for _ in range(5)]
        for when, job in enumerate(jobs, start=1):
            _record(store, tmp_path, job, when)
        assert store.max_jobs is None
        assert _on_disk(tmp_path) == {j.id for j in jobs}
        assert store.prune() == []

    def test_a_new_job_removes_the_oldest_finished(self, tmp_path: Path):
        store = FileJobStore(tmp_path, max_jobs=2)
        a, b, c = (_make_job() for _ in range(3))
        _record(store, tmp_path, a, 1)
        _record(store, tmp_path, b, 2)
        assert _on_disk(tmp_path) == {a.id, b.id}
        _record(store, tmp_path, c, 3)
        assert _on_disk(tmp_path) == {b.id, c.id}

    def test_an_update_removes_nothing(self, tmp_path: Path):
        """Only a new record prunes: a status update writes a file that
        is already there."""
        store = FileJobStore(tmp_path, max_jobs=1)
        running = _make_job(status=JobStatus.running)
        _record(store, tmp_path, running, 1)
        done = _make_job()
        _record(store, tmp_path, done, 2)  # kept: the job it records
        running.status = JobStatus.completed
        _record(store, tmp_path, running, 3)
        assert _on_disk(tmp_path) == {running.id, done.id}

    def test_opening_the_store_applies_the_cap(self, tmp_path: Path):
        plain = FileJobStore(tmp_path)
        jobs = [_make_job() for _ in range(5)]
        for when, job in enumerate(jobs, start=1):
            _record(plain, tmp_path, job, when)
        FileJobStore(tmp_path, max_jobs=3)
        assert _on_disk(tmp_path) == {j.id for j in jobs[2:]}

    def test_a_job_that_is_not_finished_is_kept(self, tmp_path: Path):
        plain = FileJobStore(tmp_path)
        pending = _make_job(status=JobStatus.pending)
        running = _make_job(status=JobStatus.running)
        done = [_make_job(status=s) for s in (
            JobStatus.completed, JobStatus.partial, JobStatus.failed,
        )]
        for when, job in enumerate([pending, running, *done], start=1):
            _record(plain, tmp_path, job, when)
        removed = FileJobStore(tmp_path, max_jobs=2).prune()
        assert removed == []  # the prune on opening took them already
        # Of five records past a cap of 2, the two that are not finished
        # stay; the three finished go, oldest first, until two are left.
        assert _on_disk(tmp_path) == {pending.id, running.id}

    def test_a_file_that_does_not_parse_is_kept_and_counted(self, tmp_path: Path):
        """It is the oldest, and it stays; it is one of the records the
        cap counts, so the oldest finished job goes in its place."""
        plain = FileJobStore(tmp_path)
        (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
        os.utime(tmp_path / "broken.json", ns=(1, 1))
        jobs = [_make_job() for _ in range(2)]
        for when, job in enumerate(jobs, start=2):
            _record(plain, tmp_path, job, when)
        FileJobStore(tmp_path, max_jobs=2)
        assert _on_disk(tmp_path) == {"broken", jobs[1].id}

    def test_the_listener_hears_what_was_removed(self, tmp_path: Path):
        store = FileJobStore(tmp_path, max_jobs=1)
        heard: list[list[str]] = []
        store.on_removed(heard.append)
        a, b = _make_job(), _make_job()
        _record(store, tmp_path, a, 1)
        _record(store, tmp_path, b, 2)
        assert heard == [[a.id]]

    def test_the_registry_forgets_a_removed_job(self, tmp_path: Path):
        from netcanon.storage.job_registry import BackupJobRegistry

        store = FileJobStore(tmp_path, max_jobs=1)
        registry = BackupJobRegistry(store, max_memory_jobs=10, warm_cache=False)
        a, b = _make_job(), _make_job()
        for when, job in ((1, a), (2, b)):
            registry[job.id] = job
            _record(store, tmp_path, job, when)
        assert [j.id for j in registry.values()] == [b.id]
        with pytest.raises(KeyError):
            registry[a.id]

    @pytest.mark.parametrize("cap", [0, -1])
    def test_a_cap_below_one_is_refused(self, tmp_path: Path, cap: int):
        with pytest.raises(ValueError):
            FileJobStore(tmp_path, max_jobs=cap)


# ---------------------------------------------------------------------------
# FileJobStore — load_newest() (the registry's warm start)
# ---------------------------------------------------------------------------


def _reads(store: FileJobStore, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The ids of the records *store* parses from now on."""
    read: list[str] = []
    real = store.load_one

    def load_one(job_id: str) -> BackupJob | None:
        read.append(job_id)
        return real(job_id)

    monkeypatch.setattr(store, "load_one", load_one)
    return read


class TestFileJobStoreLoadNewest:
    def test_only_the_newest_records_are_parsed(self, tmp_path: Path, monkeypatch):
        store = FileJobStore(tmp_path)
        jobs = [_make_job(created_at=_ts(hour=h)) for h in range(5)]
        for when, job in enumerate(jobs, start=1):
            _record(store, tmp_path, job, when)
        read = _reads(store, monkeypatch)
        newest = store.load_newest(2)
        assert [j.id for j in newest] == [jobs[4].id, jobs[3].id]
        assert sorted(read) == sorted([jobs[4].id, jobs[3].id])

    def test_records_of_one_time_are_ordered_by_creation(
        self, tmp_path: Path, monkeypatch,
    ):
        """The file times cannot order them, so each of them is read."""
        store = FileJobStore(tmp_path)
        jobs = [_make_job(created_at=_ts(hour=h)) for h in range(5)]
        for job in reversed(jobs):
            _record(store, tmp_path, job, 7)
        read = _reads(store, monkeypatch)
        newest = store.load_newest(2)
        assert [j.id for j in newest] == [jobs[4].id, jobs[3].id]
        assert len(read) == 5

    def test_a_tie_with_the_last_taken_is_read_and_older_ones_are_not(
        self, tmp_path: Path, monkeypatch,
    ):
        store = FileJobStore(tmp_path)
        jobs = [_make_job(created_at=_ts(hour=h)) for h in range(5)]
        for job, when in zip(jobs, [5, 5, 8, 8, 9], strict=True):
            _record(store, tmp_path, job, when)
        read = _reads(store, monkeypatch)
        newest = store.load_newest(2)
        assert [j.id for j in newest] == [jobs[4].id, jobs[3].id]
        assert sorted(read) == sorted(j.id for j in jobs[2:])

    def test_the_record_written_last_is_taken_whenever_its_job_began(
        self, tmp_path: Path,
    ):
        """A long job that finished last is among the newest."""
        store = FileJobStore(tmp_path)
        long_job = _make_job(created_at=_ts(hour=0))
        jobs = [_make_job(created_at=_ts(hour=h)) for h in range(1, 5)]
        for when, job in enumerate(jobs, start=1):
            _record(store, tmp_path, job, when)
        _record(store, tmp_path, long_job, 9)
        newest = store.load_newest(2)
        assert [j.id for j in newest] == [jobs[3].id, long_job.id]

    def test_a_file_that_does_not_parse_is_skipped_and_the_next_taken(
        self, tmp_path: Path,
    ):
        store = FileJobStore(tmp_path)
        jobs = [_make_job(created_at=_ts(hour=h)) for h in range(3)]
        for when, job in enumerate(jobs, start=1):
            _record(store, tmp_path, job, when)
        (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
        os.utime(tmp_path / "broken.json", ns=(10**10, 10**10))
        newest = store.load_newest(2)
        assert [j.id for j in newest] == [jobs[2].id, jobs[1].id]

    def test_fewer_records_than_asked_are_all_taken(self, tmp_path: Path):
        store = FileJobStore(tmp_path)
        jobs = [_make_job(created_at=_ts(hour=h)) for h in range(2)]
        for when, job in enumerate(jobs, start=1):
            _record(store, tmp_path, job, when)
        assert [j.id for j in store.load_newest(5)] == [jobs[1].id, jobs[0].id]

    def test_none_asked_none_read(self, tmp_path: Path, monkeypatch):
        store = FileJobStore(tmp_path)
        store.save(_make_job())
        read = _reads(store, monkeypatch)
        assert store.load_newest(0) == []
        assert read == []


# ---------------------------------------------------------------------------
# FileScheduleStore — save()
# ---------------------------------------------------------------------------


class TestFileScheduleStoreSave:
    def test_save_creates_json_file_named_after_schedule_id(self, tmp_path: Path):
        store = FileScheduleStore(tmp_path)
        schedule = _make_schedule()
        store.save(schedule)
        assert (tmp_path / f"{schedule.id}.json").exists()

    def test_save_creates_store_directory_if_missing(self, tmp_path: Path):
        schedules_dir = tmp_path / "new_schedules_dir"
        assert not schedules_dir.exists()
        store = FileScheduleStore(schedules_dir)
        schedule = _make_schedule()
        store.save(schedule)
        assert (schedules_dir / f"{schedule.id}.json").exists()

    def test_save_round_trip_preserves_name_and_interval_minutes(
        self, tmp_path: Path
    ):
        store = FileScheduleStore(tmp_path)
        schedule = _make_schedule(name="hourly-backup", interval_minutes=60)
        store.save(schedule)
        result = store.load_all()
        loaded = result[schedule.id]
        assert loaded.name == "hourly-backup"
        assert loaded.interval_minutes == 60


# ---------------------------------------------------------------------------
# FileScheduleStore — delete()
# ---------------------------------------------------------------------------


class TestFileScheduleStoreDelete:
    def test_delete_removes_file_from_disk(self, tmp_path: Path):
        store = FileScheduleStore(tmp_path)
        schedule = _make_schedule()
        store.save(schedule)
        assert (tmp_path / f"{schedule.id}.json").exists()
        store.delete(schedule.id)
        assert not (tmp_path / f"{schedule.id}.json").exists()

    def test_delete_on_nonexistent_id_does_nothing(self, tmp_path: Path):
        store = FileScheduleStore(tmp_path)
        # must not raise FileNotFoundError
        store.delete(str(uuid.uuid4()))


# ---------------------------------------------------------------------------
# FileScheduleStore — load_all()
# ---------------------------------------------------------------------------


class TestFileScheduleStoreLoadAll:
    def test_empty_directory_returns_empty_dict(self, tmp_path: Path):
        store = FileScheduleStore(tmp_path)
        assert store.load_all() == {}

    def test_after_save_load_all_entry_keyed_by_schedule_id(self, tmp_path: Path):
        store = FileScheduleStore(tmp_path)
        schedule = _make_schedule()
        store.save(schedule)
        result = store.load_all()
        assert schedule.id in result

    def test_after_save_and_delete_load_all_returns_empty_dict(self, tmp_path: Path):
        store = FileScheduleStore(tmp_path)
        schedule = _make_schedule()
        store.save(schedule)
        store.delete(schedule.id)
        assert store.load_all() == {}

    def test_load_all_silently_skips_corrupt_json_file(self, tmp_path: Path):
        store = FileScheduleStore(tmp_path)
        garbage_file = tmp_path / "badsched.json"
        garbage_file.write_text("{corrupt: true,,,}", encoding="utf-8")
        # must not raise
        result = store.load_all()
        assert result == {}


# ---------------------------------------------------------------------------
# FileJobStore — load_page() (browsing every record on disk)
# ---------------------------------------------------------------------------


class TestFileJobStoreLoadPage:
    def test_a_page_is_ordered_by_file_time_not_by_creation(self, tmp_path: Path):
        """A long job whose record was written last heads the first page."""
        store = FileJobStore(tmp_path)
        jobs = [_make_job(created_at=_ts(hour=h)) for h in range(5)]
        for job, when in zip(jobs, [3, 1, 5, 2, 4], strict=True):
            _record(store, tmp_path, job, when)
        page, total = store.load_page(0, 5)
        assert [j.id for j in page] == [jobs[i].id for i in (2, 4, 0, 3, 1)]
        assert total == 5

    def test_only_the_page_is_parsed(self, tmp_path: Path, monkeypatch):
        store = FileJobStore(tmp_path)
        jobs = [_make_job(created_at=_ts(hour=h)) for h in range(5)]
        for when, job in enumerate(jobs, start=1):
            _record(store, tmp_path, job, when)
        read = _reads(store, monkeypatch)
        page, total = store.load_page(1, 2)
        assert [j.id for j in page] == [jobs[3].id, jobs[2].id]
        assert sorted(read) == sorted([jobs[3].id, jobs[2].id])
        assert total == 5

    def test_records_of_one_time_are_in_one_order_across_pages(self, tmp_path: Path):
        """Two pages neither show a record twice nor leave one out."""
        store = FileJobStore(tmp_path)
        jobs = [_make_job() for _ in range(5)]
        for job in jobs:
            _record(store, tmp_path, job, 7)
        first, _total = store.load_page(0, 3)
        second, _total = store.load_page(3, 3)
        ids = [j.id for j in first + second]
        assert ids == sorted((j.id for j in jobs), reverse=True)

    def test_a_record_that_does_not_parse_is_left_out_of_its_page(
        self, tmp_path: Path,
    ):
        store = FileJobStore(tmp_path)
        jobs = [_make_job(created_at=_ts(hour=h)) for h in range(3)]
        for when, job in enumerate(jobs, start=1):
            _record(store, tmp_path, job, when)
        (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
        os.utime(tmp_path / "broken.json", ns=(10**10, 10**10))
        page, total = store.load_page(0, 2)
        assert [j.id for j in page] == [jobs[2].id]
        assert total == 4

    def test_past_the_end_and_none_asked_read_nothing(self, tmp_path: Path, monkeypatch):
        store = FileJobStore(tmp_path)
        store.save(_make_job())
        read = _reads(store, monkeypatch)
        assert store.load_page(1, 5) == ([], 1)
        assert store.load_page(0, 0) == ([], 1)
        assert read == []


# ---------------------------------------------------------------------------
# A job a stopped server left pending or running
# ---------------------------------------------------------------------------


def _result(host: str, status: str) -> BackupResult:
    return BackupResult(
        device_type="Cisco", host=host, status=status, duration_seconds=0.0,
    )


def _files(jobs_dir: Path) -> dict[str, tuple[bytes, int]]:
    """Each record's bytes and file time: what a change would move."""
    return {
        p.name: (p.read_bytes(), p.stat().st_mtime_ns)
        for p in sorted(jobs_dir.glob("*.json"))
    }


#: A second process that holds the records as a server does, until its
#: standard input closes.
_HOLDER = """
import sys
from pathlib import Path
from netcanon.storage.job_store import FileJobStore
store = FileJobStore(Path(sys.argv[1]))
store.start_serving()
print("held", flush=True)
sys.stdin.read()
store.stop_serving()
"""


class TestAJobAStoppedServerLeft:
    """A job that was pending or running when its server stopped is so on
    disk, and nothing would ever finish it: the next server that starts
    alone records it as finished, and one that starts beside another
    process leaves every record as it is."""

    def test_a_pending_and_a_running_job_are_finished(self, tmp_path: Path):
        store = FileJobStore(tmp_path)
        pending = _make_job(status=JobStatus.pending)
        running = _make_job(status=JobStatus.running)
        running.results = [_result("a", "success"), _result("b", "queued")]
        done = _make_job(status=JobStatus.completed)
        for job in (pending, running, done):
            store.save(job)
        untouched = (tmp_path / f"{done.id}.json").read_bytes()
        try:
            finished = store.start_serving()
        finally:
            store.stop_serving()
        assert sorted(finished or []) == sorted([pending.id, running.id])
        was_pending = store.load_one(pending.id)
        assert was_pending.status == JobStatus.failed
        assert was_pending.completed_at is not None
        was_running = store.load_one(running.id)
        assert was_running.status == JobStatus.partial
        assert [r.status for r in was_running.results] == ["success", "failed"]
        assert "server stopped" in (was_running.results[1].error or "")
        assert was_running.results[0].error is None
        assert (tmp_path / f"{done.id}.json").read_bytes() == untouched

    def test_a_job_every_device_of_which_succeeded_is_completed(
        self, tmp_path: Path,
    ):
        """As the runner decides it: the job stopped after its last device
        and before its own record was written."""
        store = FileJobStore(tmp_path)
        job = _make_job(status=JobStatus.running)
        job.results = [_result("a", "success")]
        store.save(job)
        assert store.finish_interrupted() == [job.id]
        assert store.load_one(job.id).status == JobStatus.completed

    def test_each_job_is_said_in_a_warning(self, tmp_path: Path, caplog):
        store = FileJobStore(tmp_path)
        job = _make_job(status=JobStatus.pending)
        store.save(job)
        with caplog.at_level(logging.WARNING, logger="netcanon.storage.job_store"):
            store.finish_interrupted()
        said = [r.getMessage() for r in caplog.records]
        assert said == [
            f"Backup job {job.id} was pending when its server stopped; "
            "it is now recorded as failed"
        ]

    def test_a_second_start_changes_nothing(self, tmp_path: Path):
        store = FileJobStore(tmp_path)
        store.save(_make_job(status=JobStatus.pending))
        store.start_serving()
        store.stop_serving()
        before = _files(tmp_path)
        again = FileJobStore(tmp_path)
        try:
            assert again.start_serving() == []
        finally:
            again.stop_serving()
        assert _files(tmp_path) == before

    def test_a_job_this_process_runs_is_left(self, tmp_path: Path):
        store = FileJobStore(tmp_path)
        live = _make_job(status=JobStatus.running)
        left = _make_job(status=JobStatus.pending)
        store.save(live)
        store.save(left)
        assert store.finish_interrupted(is_live={live.id}.__contains__) == [left.id]
        assert store.load_one(live.id).status == JobStatus.running

    def test_a_finished_record_keeps_its_file_time(self, tmp_path: Path):
        """The cap removes the records whose files changed longest ago, so
        a job finished at a later start keeps its place among them."""
        store = FileJobStore(tmp_path)
        job = _make_job(status=JobStatus.pending)
        _record(store, tmp_path, job, 7)
        store.finish_interrupted()
        assert (tmp_path / f"{job.id}.json").stat().st_mtime_ns == 7 * 10**9

    def test_a_finished_job_is_removed_by_the_cap(self, tmp_path: Path):
        """A job left pending is never removed by the cap, being still
        written; once it is finished it can be."""
        store = FileJobStore(tmp_path, max_jobs=1)
        old = _make_job(status=JobStatus.pending)
        new = _make_job(status=JobStatus.completed)
        _record(store, tmp_path, old, 1)
        _record(store, tmp_path, new, 2)
        assert _on_disk(tmp_path) == {old.id, new.id}
        store.finish_interrupted()
        assert _on_disk(tmp_path) == {new.id}

    def test_a_record_that_does_not_parse_is_left(self, tmp_path: Path):
        store = FileJobStore(tmp_path)
        (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
        assert store.finish_interrupted() == []
        assert (tmp_path / "broken.json").read_text(encoding="utf-8") == "{not json"

    def test_the_lock_file_is_not_a_record(self, tmp_path: Path):
        store = FileJobStore(tmp_path)
        store.save(_make_job())
        try:
            store.start_serving()
            assert (tmp_path / ".in-use.lock").exists()
            assert len(store.list_job_ids()) == 1
            assert len(store.load_all()) == 1
        finally:
            store.stop_serving()

    def test_a_server_beside_another_leaves_the_records(self, tmp_path: Path):
        """Several servers on one directory each hold the records shared.
        One started again while another still holds them -- the worker a
        supervisor restarts beside the others -- finishes nothing, though
        the first holder has gone: a job the others run may be pending."""
        first = FileJobStore(tmp_path)
        second = FileJobStore(tmp_path)
        assert first.start_serving() == []
        job = _make_job(status=JobStatus.pending)
        first.save(job)
        try:
            assert second.start_serving() is None
            first.stop_serving()
            restarted = FileJobStore(tmp_path)
            try:
                assert restarted.start_serving() is None
            finally:
                restarted.stop_serving()
            assert second.load_one(job.id).status == JobStatus.pending
        finally:
            first.stop_serving()
            second.stop_serving()
        alone = FileJobStore(tmp_path)
        try:
            assert alone.start_serving() == [job.id]
        finally:
            alone.stop_serving()

    def test_a_server_that_starts_while_another_process_holds_the_records(
        self, tmp_path: Path, caplog,
    ):
        """The other server is another PROCESS here, as two workers are."""
        root = Path(__file__).resolve().parents[2]
        holder = subprocess.Popen(
            [sys.executable, "-c", _HOLDER, str(tmp_path)],
            cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True,
        )
        try:
            assert holder.stdout.readline().strip() == "held"
            store = FileJobStore(tmp_path)
            job = _make_job(status=JobStatus.pending)
            store.save(job)
            before = _files(tmp_path)
            with caplog.at_level(logging.WARNING, logger="netcanon.storage.job_store"):
                try:
                    assert store.start_serving() is None
                finally:
                    store.stop_serving()
            assert _files(tmp_path) == before
            said = [r.getMessage() for r in caplog.records]
            assert len(said) == 1
            assert "another process uses" in said[0]
        finally:
            holder.communicate(timeout=30)
        assert holder.returncode == 0

    def test_a_server_that_starts_in_the_gap_leaves_both_holding(
        self, tmp_path: Path, monkeypatch,
    ):
        """The exclusive lock cannot become the shared one in place, so a
        second server can start between the first letting go of the one
        and taking the other.  It finds nothing to finish -- the first has
        finished the records, and runs no job yet -- and both end up
        holding the records shared, every record as the first left it."""
        from netcanon.storage import job_store

        left = _make_job(status=JobStatus.pending)
        FileJobStore(tmp_path).save(left)
        first = FileJobStore(tmp_path)
        second = FileJobStore(tmp_path)
        real_unlock = job_store._unlock
        in_the_gap: dict[str, object] = {}

        def unlock_then_start_the_second(fd: int) -> None:
            real_unlock(fd)
            if fd == first._in_use and not in_the_gap:
                in_the_gap["records"] = _files(tmp_path)
                in_the_gap["second"] = second.start_serving()

        monkeypatch.setattr(job_store, "_unlock", unlock_then_start_the_second)
        try:
            assert first.start_serving() == [left.id]
            assert in_the_gap["second"] == []
            assert _files(tmp_path) == in_the_gap["records"]
            # Each holds the records: with either alone, a server that
            # starts is still not alone.
            for leaving in (first, second):
                beside = FileJobStore(tmp_path)
                try:
                    assert beside.start_serving() is None
                finally:
                    beside.stop_serving()
                leaving.stop_serving()
            alone = FileJobStore(tmp_path)
            try:
                assert alone.start_serving() == []
            finally:
                alone.stop_serving()
            assert _files(tmp_path) == in_the_gap["records"]
        finally:
            first.stop_serving()
            second.stop_serving()

    def test_a_server_waits_while_another_finishes_the_records(
        self, tmp_path: Path,
    ):
        """A server that finds the records held exclusively -- another
        server finishing them as it starts -- waits for its shared hold
        rather than running without one."""
        from netcanon.storage import job_store

        fd = os.open(tmp_path / job_store.IN_USE_FILE, os.O_RDWR | os.O_CREAT)
        assert job_store._lock(fd, exclusive=True)
        let_go = threading.Timer(0.3, job_store._unlock, args=(fd,))
        store = FileJobStore(tmp_path)
        try:
            let_go.start()
            began = time.monotonic()
            assert store.start_serving() is None
            assert time.monotonic() - began >= 0.25
            beside = FileJobStore(tmp_path)
            try:
                assert beside.start_serving() is None  # the first holds them
            finally:
                beside.stop_serving()
        finally:
            let_go.join()
            store.stop_serving()
            os.close(fd)

    def test_a_server_that_waits_says_so(
        self, tmp_path: Path, monkeypatch, caplog,
    ):
        """A peer stuck with the records held does not make a start a
        silent hang: the server says it is waiting, at an interval (30 s;
        a tenth of a second here), naming the lock and how long."""
        from netcanon.storage import job_store

        monkeypatch.setattr(job_store, "_SAY_EVERY_SECONDS", 0.1)
        fd = os.open(tmp_path / job_store.IN_USE_FILE, os.O_RDWR | os.O_CREAT)
        assert job_store._lock(fd, exclusive=True)
        let_go = threading.Timer(0.45, job_store._unlock, args=(fd,))
        store = FileJobStore(tmp_path)
        try:
            with caplog.at_level(logging.WARNING, logger="netcanon.storage.job_store"):
                let_go.start()
                assert store.start_serving() is None
                held_at = len(caplog.records)
                time.sleep(0.25)  # nothing more is said once it holds them
                assert len(caplog.records) == held_at
        finally:
            let_go.join()
            store.stop_serving()
            os.close(fd)
        waiting = [
            r.getMessage() for r in caplog.records
            if "still waiting" in r.getMessage()
        ]
        assert 2 <= len(waiting) <= 5
        lock = str(tmp_path / job_store.IN_USE_FILE)
        assert all(lock in said and "it has waited" in said for said in waiting)

    def test_holding_twice_is_refused(self, tmp_path: Path):
        store = FileJobStore(tmp_path)
        try:
            store.start_serving()
            with pytest.raises(RuntimeError, match="already held"):
                store.start_serving()
        finally:
            store.stop_serving()
        store.stop_serving()  # a second call lets go of nothing
