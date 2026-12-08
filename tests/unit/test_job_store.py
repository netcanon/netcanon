"""
Unit tests for ``netcanon.storage.job_store.FileJobStore`` and
``netcanon.storage.schedule_store.FileScheduleStore``.

All I/O is directed to pytest's ``tmp_path`` — no network, no shared state.
"""
from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest

from netcanon.models.backup import BackupJob, JobStatus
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
