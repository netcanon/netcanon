"""A backup job is on disk as it runs: a queued row for each device from
the moment it is made, and each device's outcome as it finishes.

A server that stops mid-job then leaves the next start a record to finish
device by device (``FileJobStore.finish_interrupted``).  Before this, the
record on disk was the job as it was made -- ``pending``, with no rows --
until the job had run to its end, so every job a stopped server left came
back ``failed`` with no row and nothing on it to say why, and no job came
back ``partial`` however many of its devices had been saved.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from netcanon.config import Settings
from netcanon.models.backup import BackupJob, ConfigRecord, JobStatus
from netcanon.models.device import BackupRequest, DeviceCredentials, DeviceTarget
from netcanon.services import backup_runner
from netcanon.storage.job_store import FileJobStore

pytestmark = pytest.mark.unit

# No probe command (skips the probe branch without a loader) + a file extension.
_STUB_DEF = SimpleNamespace(probe=SimpleNamespace(command=""), file_extension="txt")
_DEFINITIONS = {"X": _STUB_DEF}
_FINISHED = ("success", "failed")
_STOPPED = "the server stopped before this device's backup finished"


class _OkCollector:
    """Returns a config without touching the network."""

    def collect(self, device, definition) -> str:
        return "synthetic-config"


class _StubStorage:
    def save(self, *, device_type, host, timestamp, extension, content,
             device_profile_id=None, schedule_id=None) -> ConfigRecord:
        return ConfigRecord(
            device_type=device_type, host=host, timestamp=timestamp,
            filename=f"{host}.{extension}", file_extension=extension,
            size_bytes=len(content), device_profile_id=device_profile_id,
        )


class _Recorder:
    """A job store that keeps what each write wrote, and can refuse the
    first write."""

    def __init__(self, *, refuse_first: bool = False) -> None:
        self.written: list[dict] = []
        self._refuse = refuse_first

    def save(self, job: BackupJob) -> None:
        if self._refuse:
            self._refuse = False
            raise OSError("no space left on the device")
        self.written.append(job.model_dump(mode="json"))


def _device(type_key: str, host: str) -> DeviceTarget:
    return DeviceTarget(
        type_key=type_key, host=host,
        credentials=DeviceCredentials(username="u", password="p"),
    )


def _job() -> BackupJob:
    return BackupJob(id="job", created_at=datetime.now(UTC))


def _run(job: BackupJob, devices: list[DeviceTarget], store: _Recorder, *,
         max_workers: int) -> None:
    with patch("netcanon.api.routes.backups.get_collector",
               return_value=_OkCollector()):
        backup_runner.run_backup_job(
            job, BackupRequest(devices=devices), _DEFINITIONS,
            storage=_StubStorage(), job_store=store, max_workers=max_workers,
            settings=Settings(),
        )


def _rows(written: dict) -> list[tuple[str, str]]:
    return [(row["host"], row["status"]) for row in written["results"]]


class TestQueueDevices:
    def test_a_row_for_each_device_in_order(self):
        job = _job()
        backup_runner.queue_devices(
            job, [_device("X", "192.0.2.1"), _device("Y", "192.0.2.2")],
        )
        assert [(r.device_type, r.host, r.status) for r in job.results] == [
            ("X", "192.0.2.1", "queued"), ("Y", "192.0.2.2", "queued"),
        ]

    def test_rows_already_made_are_kept(self):
        """The runner is handed the job the route made the rows of: it
        keeps them, so a worker updates the row that is on disk."""
        devices = [_device("X", "192.0.2.1")]
        job = _job()
        backup_runner.queue_devices(job, devices)
        made = job.results[0]
        backup_runner.queue_devices(job, devices)
        assert len(job.results) == 1
        assert job.results[0] is made

    def test_rows_for_other_devices_are_made_again(self):
        job = _job()
        backup_runner.queue_devices(job, [_device("X", "192.0.2.9")])
        backup_runner.queue_devices(
            job, [_device("X", "192.0.2.1"), _device("X", "192.0.2.2")],
        )
        assert [r.host for r in job.results] == ["192.0.2.1", "192.0.2.2"]


class TestEachDeviceIsWritten:
    def test_one_device_at_a_time(self):
        """Serial: a write after each device, then one at the end."""
        store = _Recorder()
        _run(_job(), [_device("X", "192.0.2.1"), _device("NOPE", "192.0.2.2")],
             store, max_workers=1)
        assert [w["status"] for w in store.written] == [
            "running", "running", "partial",
        ]
        assert _rows(store.written[0]) == [
            ("192.0.2.1", "success"), ("192.0.2.2", "queued"),
        ]
        assert _rows(store.written[1]) == [
            ("192.0.2.1", "success"), ("192.0.2.2", "failed"),
        ]

    def test_several_devices_at_once(self):
        """Parallel: a write as each device finishes, so by the n-th write
        at least n devices have finished; then one at the end."""
        store = _Recorder()
        devices = [_device("X", f"192.0.2.{n}") for n in (1, 2, 3)]
        _run(_job(), devices, store, max_workers=3)
        assert len(store.written) == len(devices) + 1
        for n, written in enumerate(store.written[:-1], start=1):
            assert sum(s in _FINISHED for _host, s in _rows(written)) >= n
        assert store.written[-1]["status"] == "completed"

    def test_the_rows_the_route_made_are_the_rows_that_finish(self):
        devices = [_device("X", "192.0.2.1"), _device("X", "192.0.2.2")]
        job = _job()
        backup_runner.queue_devices(job, devices)
        _run(job, devices, _Recorder(), max_workers=2)
        assert job.status is JobStatus.completed
        assert [(r.host, r.status) for r in job.results] == [
            ("192.0.2.1", "success"), ("192.0.2.2", "success"),
        ]

    def test_a_write_that_fails_does_not_stop_the_job(self):
        store = _Recorder(refuse_first=True)
        job = _job()
        _run(job, [_device("X", "192.0.2.1"), _device("X", "192.0.2.2")],
             store, max_workers=1)
        assert job.status is JobStatus.completed
        assert [w["status"] for w in store.written] == ["running", "completed"]


class TestWhatTheNextStartFinds:
    def test_a_job_stopped_after_its_first_device_is_partial(self, tmp_path):
        """The record a job leaves when its server stops after the first of
        two devices: the next start keeps that device's outcome and
        finishes the other, with the reason."""
        store = _Recorder()
        _run(_job(), [_device("X", "192.0.2.1"), _device("X", "192.0.2.2")],
             store, max_workers=1)
        jobs = FileJobStore(tmp_path / "jobs")
        jobs.save(BackupJob.model_validate(store.written[0]))
        assert jobs.finish_interrupted() == ["job"]
        left = jobs.load_one("job")
        assert left is not None
        assert left.status is JobStatus.partial
        assert [(r.host, r.status) for r in left.results] == [
            ("192.0.2.1", "success"), ("192.0.2.2", "failed"),
        ]
        assert left.results[0].error is None
        assert _STOPPED in (left.results[1].error or "")

    def test_a_job_that_never_ran_says_why_for_each_device(self, tmp_path):
        """The record the route writes, for a server that stopped before
        the job ran."""
        job = _job()
        backup_runner.queue_devices(
            job, [_device("X", "192.0.2.1"), _device("X", "192.0.2.2")],
        )
        jobs = FileJobStore(tmp_path / "jobs")
        jobs.save(job)
        assert jobs.finish_interrupted() == ["job"]
        left = jobs.load_one("job")
        assert left is not None
        assert left.status is JobStatus.failed
        assert [r.status for r in left.results] == ["failed", "failed"]
        assert all(_STOPPED in (r.error or "") for r in left.results)
