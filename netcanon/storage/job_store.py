"""
File-based backup job persistence.

Jobs are written as individual JSON files (one per job) so that the
complete job history — including which config files each job produced —
survives server restarts.  The ``jobs/`` directory sits alongside the
``configs/`` directory in the data root.

Where the store is given a cap (``max_jobs``, the setting
``max_disk_jobs``) it keeps that many records and removes the finished
ones whose files changed longest ago -- when a new job is recorded, and
once when the store is opened.  A job that is not finished is never
removed, nor a file that cannot be read.  With no cap (the default)
every record is kept.  Removing a job's record removes no config file
the job saved.

A server that stops while a job is pending or running leaves its record
so on disk, and nothing would ever finish it.  Every server holds a lock
on a file beside the records while it runs (:meth:`FileJobStore.
start_serving`); the one that starts while no other process holds it
records each such job as finished, and a server that starts while
another process uses the records leaves them as they are.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from ..models.backup import BackupJob, JobStatus

logger = logging.getLogger(__name__)

#: The file a server holds its lock on, beside the records.  Its name does
#: not end ``.json``, so no listing of the records sees it.
IN_USE_FILE = ".in-use.lock"

#: How often a server that waits for its hold on the records says so.
_SAY_EVERY_SECONDS = 30.0

if sys.platform == "win32":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class _Overlapped(ctypes.Structure):
        _fields_ = [
            ("Internal", ctypes.c_void_p),
            ("InternalHigh", ctypes.c_void_p),
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
            ("hEvent", wintypes.HANDLE),
        ]

    _KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _KERNEL32.LockFileEx.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        wintypes.DWORD, ctypes.POINTER(_Overlapped),
    ]
    _KERNEL32.LockFileEx.restype = wintypes.BOOL
    _KERNEL32.UnlockFileEx.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        ctypes.POINTER(_Overlapped),
    ]
    _KERNEL32.UnlockFileEx.restype = wintypes.BOOL
    _LOCKFILE_FAIL_IMMEDIATELY = 0x1
    _LOCKFILE_EXCLUSIVE_LOCK = 0x2

    def _lock(fd: int, *, exclusive: bool, wait: bool = False) -> bool:
        """Lock the first byte of *fd*'s file; False if another holds it.

        With *wait*, wait until no other holds it in a way that refuses
        this lock.
        """
        flags = 0 if wait else _LOCKFILE_FAIL_IMMEDIATELY
        if exclusive:
            flags |= _LOCKFILE_EXCLUSIVE_LOCK
        return bool(_KERNEL32.LockFileEx(
            msvcrt.get_osfhandle(fd), flags, 0, 1, 0, ctypes.byref(_Overlapped()),
        ))

    def _unlock(fd: int) -> None:
        """Let go of the lock :func:`_lock` took on *fd*."""
        _KERNEL32.UnlockFileEx(
            msvcrt.get_osfhandle(fd), 0, 1, 0, ctypes.byref(_Overlapped()),
        )

else:
    import fcntl

    def _lock(fd: int, *, exclusive: bool, wait: bool = False) -> bool:
        """Lock *fd*'s file; False if another holds it.

        With *wait*, wait until no other holds it in a way that refuses
        this lock.
        """
        how = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(fd, how if wait else how | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    def _unlock(fd: int) -> None:
        """Let go of the lock :func:`_lock` took on *fd*."""
        fcntl.flock(fd, fcntl.LOCK_UN)

#: The states a job ends in.  Only a job in one of them is removed by the
#: cap: a job that is pending or running is still being written.
_FINISHED = frozenset(
    {JobStatus.completed, JobStatus.partial, JobStatus.failed}
)


class FileJobStore:
    """Persist and reload ``BackupJob`` objects as JSON files.

    Each completed job is written to ``{jobs_dir}/{job_id}.json``.
    On startup the entire directory is scanned and all valid records
    are loaded into the in-memory jobs registry.

    Args:
        jobs_dir: Directory where job JSON files are stored.  Created
            automatically if it does not exist.
        max_jobs: How many job records to keep, or ``None`` (the
            default) to keep every one.  See :meth:`prune`.

    Raises:
        ValueError: If *max_jobs* is given and is less than 1.
    """

    def __init__(self, jobs_dir: Path, max_jobs: int | None = None) -> None:
        if max_jobs is not None and max_jobs < 1:
            raise ValueError(f"max_jobs must be None or >= 1, got {max_jobs!r}")
        self._dir = jobs_dir
        self._dir.mkdir(parents=True, exist_ok=True)
        self._max = max_jobs
        # One prune at a time: jobs are saved from request threads and
        # from the backup runner's, and two prunes would each count the
        # same files and remove twice as many.
        self._prune_lock = threading.Lock()
        self._listeners: list[Callable[[list[str]], None]] = []
        # The descriptor of IN_USE_FILE while this server holds it.
        self._in_use: int | None = None
        logger.debug("FileJobStore initialised at %s", self._dir)
        if max_jobs is not None:
            self.prune()

    @property
    def max_jobs(self) -> int | None:
        """How many job records the store keeps; ``None`` for every one."""
        return self._max

    def on_removed(self, listener: Callable[[list[str]], None]) -> None:
        """Call *listener* with the ids of the jobs each prune removes.

        The registry listens, so that its memory-resident list names no
        job whose record is gone.
        """
        self._listeners.append(listener)

    def prune(self, spare: str | None = None) -> list[str]:
        """Remove finished jobs past the cap, those changed longest ago.

        The records are ordered by when their files last changed: a job's
        file is written when the job starts and when it ends, so a
        finished job's file says when it finished.  The oldest finished
        jobs are removed until no more than ``max_jobs`` records are
        left.  A job that is pending or running is kept, and so is a file
        that does not parse (it is logged each time a prune reads it);
        both count toward the cap, so a finished job goes in their place,
        and the directory holds more than ``max_jobs`` records only while
        such files are more than the finished jobs there are to remove.

        Args:
            spare: The id of a job this prune never removes: :meth:`save`
                passes the job it has just recorded.

        Returns:
            The ids of the jobs removed, oldest first; empty with no cap.
        """
        if self._max is None:
            return []
        removed: list[str] = []
        with self._prune_lock:
            files = self._records()
            excess = len(files) - self._max
            if excess <= 0:
                return []
            for _changed, _name, path in sorted(files):
                if excess <= 0:
                    break
                if path.stem == spare:
                    continue
                job = self.load_one(path.stem)
                if job is None or job.status not in _FINISHED:
                    continue
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    logger.warning("Could not remove job record %s: %s", path.name, exc)
                    continue
                removed.append(path.stem)
                excess -= 1
        if removed:
            logger.info(
                "Removed %d finished job record(s) past the cap of %d",
                len(removed), self._max,
            )
            for listener in self._listeners:
                listener(removed)
        return removed

    def save(self, job: BackupJob) -> None:
        """Write *job* to disk as ``{job_id}.json``.

        Overwrites any existing file for the same job ID (idempotent —
        safe to call after status updates).  Where the store has a cap,
        recording a NEW job prunes the oldest finished ones (see
        :meth:`prune`).
        """
        path = self._dir / f"{job.id}.json"
        new = not path.exists()
        # Atomic write: write to temp then rename to prevent corruption.
        tmp = path.with_suffix(".tmp")
        tmp.write_text(job.model_dump_json(), encoding="utf-8")
        tmp.replace(path)
        logger.debug("Persisted job %s", job.id)
        if new and self._max is not None:
            self.prune(spare=job.id)

    def start_serving(self) -> list[str] | None:
        """Hold the records for this server, and finish the jobs that a
        server which stopped left pending or running.

        Every server that uses the records holds a SHARED lock on
        :data:`IN_USE_FILE` beside them for as long as it runs, and the
        operating system lets it go when the process ends, however it
        ends.  A server that can take that lock EXCLUSIVELY as it starts
        is the only process using the records, so no job they say is
        pending or running can still run anywhere: it records each such
        job as finished (:meth:`finish_interrupted`), then holds the lock
        shared as every server does, waiting for it where another server
        that started in between is finishing the records.  Call it before
        the server runs a job or takes a request.  A server that cannot -- another
        process uses the records, and a job that process runs may be
        among them -- changes nothing, and says why in one warning.  So a
        server that starts beside others (several workers on one data
        directory, or one of them started again) never takes a job
        another one runs for a job a stopped server left.

        Returns:
            The ids of the jobs it finished, or ``None`` where it changed
            nothing because another process uses the records or the lock
            file cannot be opened.

        Raises:
            RuntimeError: If this store already holds the records.
        """
        if self._in_use is not None:
            raise RuntimeError(f"the job records in {self._dir} are already held")
        try:
            fd = os.open(self._dir / IN_USE_FILE, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError as exc:
            logger.warning(
                "Job records left pending or running are not finished: the "
                "lock file in %s cannot be opened (%s)", self._dir, exc,
            )
            return None
        self._in_use = fd
        finished: list[str] | None = None
        if _lock(fd, exclusive=True):
            try:
                finished = self.finish_interrupted()
            finally:
                _unlock(fd)
        else:
            logger.warning(
                "Job records left pending or running are not finished at "
                "this start: another process uses %s, and a job it runs "
                "may be among them",
                self._dir,
            )
        # The exclusive lock cannot become the shared one in place, so
        # another server can start in between: it finds no job of this one
        # running, since none has started (the lifespan starts the
        # scheduler and takes requests only after this returns), and it
        # holds the lock exclusively only while it finishes the records.
        # Wait for it, however long that is: a server that ran without its
        # hold would have its own jobs finished by the next one to start.
        if not _lock(fd, exclusive=False):
            self._wait_for_the_hold(fd)
        return finished

    def _wait_for_the_hold(self, fd: int) -> None:
        """Take the shared hold on *fd*, however long it takes, and say so
        every :data:`_SAY_EVERY_SECONDS` while waiting: a peer stuck with
        the records held must not turn this start into a silent hang."""
        path = self._dir / IN_USE_FILE
        logger.info(
            "Waiting for another process to finish the job records in %s",
            self._dir,
        )
        held = threading.Event()
        began = time.monotonic()

        def say_it() -> None:
            while not held.wait(_SAY_EVERY_SECONDS):
                logger.warning(
                    "This server is still waiting for its hold on %s, which "
                    "another process holds exclusively: it has waited %.0f s",
                    path, time.monotonic() - began,
                )

        sayer = threading.Thread(target=say_it, name="job-records-wait", daemon=True)
        sayer.start()
        try:
            _lock(fd, exclusive=False, wait=True)
        finally:
            held.set()
            sayer.join()

    def stop_serving(self) -> None:
        """Let go of the hold :meth:`start_serving` took.

        Safe to call when nothing is held, and more than once.
        """
        fd, self._in_use = self._in_use, None
        if fd is None:
            return
        try:
            _unlock(fd)
        finally:
            os.close(fd)

    def finish_interrupted(
        self, is_live: Callable[[str], bool] | None = None,
    ) -> list[str]:
        """Record as finished every job the records say is pending or
        running, other than one *is_live* names.

        Call it only where no other process can be running a job of these
        records: :meth:`start_serving` does, with the records held
        exclusively.  Each device the job had not finished is recorded
        as failed, with that reason; the job is then ``failed`` where no
        device succeeded, ``partial`` where some did, and ``completed``
        where all did, as the runner decides it.  Its ``completed_at`` is
        when it is recorded so, and its file keeps the time it had, so
        the cap removes it in its place rather than as the newest.  One
        warning a job.  A job that is finished, a file that does not
        parse and a job *is_live* names are left as they are, so a
        second call changes nothing the first did not.

        Args:
            is_live: Says whether a job id belongs to a job this process
                is still running.  ``None`` where none can be: a server
                that is starting runs no job yet.

        Returns:
            The ids of the jobs it finished, in file-name order.  Where
            the store has a cap, the records are then pruned.
        """
        finished: list[str] = []
        now = datetime.now(UTC)
        for path in sorted(self._dir.glob("*.json")):
            job_id = path.stem
            if is_live is not None and is_live(job_id):
                continue
            job = self.load_one(job_id)
            if job is None or job.status in _FINISHED:
                continue
            was = job.status
            for result in job.results:
                if result.status not in ("success", "failed"):
                    # The reason first, as the runner writes it: a status
                    # that says failed is read with its error.
                    if not result.error:
                        result.error = (
                            f"{result.host}: the server stopped before this "
                            "device's backup finished."
                        )
                    result.status = "failed"
            succeeded = sum(1 for r in job.results if r.status == "success")
            if succeeded == 0:
                job.status = JobStatus.failed
            elif succeeded == len(job.results):
                job.status = JobStatus.completed
            else:
                job.status = JobStatus.partial
            job.completed_at = now
            try:
                times = path.stat()
                self.save(job)
                os.utime(path, ns=(times.st_atime_ns, times.st_mtime_ns))
            except OSError as exc:
                logger.warning("Could not finish job record %s: %s", path.name, exc)
                continue
            logger.warning(
                "Backup job %s was %s when its server stopped; it is now "
                "recorded as %s",
                job_id, was.value, job.status.value,
            )
            finished.append(job_id)
        if finished:
            self.prune()
        return finished

    def _records(self) -> list[tuple[int, str, Path]]:
        """Each record's file time (ns), file name and path, in no order."""
        files: list[tuple[int, str, Path]] = []
        for path in self._dir.glob("*.json"):
            try:
                files.append((path.stat().st_mtime_ns, path.name, path))
            except OSError:
                continue  # removed between the listing and the stat
        return files

    def load_newest(self, count: int) -> list[BackupJob]:
        """Load the *count* jobs whose records were written last.

        Reads the file times of the directory and parses only the newest
        *count* records -- and every other record whose file has the
        time of the last one taken, since the times cannot order those
        -- rather than every record (:meth:`load_all`): opening a store
        costs a look at each file and a parse of each job taken.  A job's
        file is written when the job starts and when it ends, so these
        are the jobs started or finished last; a long job that finished
        last is among them, ahead of a short one started after it.  A
        file that does not parse is logged and skipped, and the next one
        is taken.

        Args:
            count: How many jobs to load; 0 or less loads none.

        Returns:
            Up to *count* jobs, newest first by ``created_at``.
        """
        if count <= 0:
            return []
        jobs: list[BackupJob] = []
        last: int | None = None
        for changed, _name, path in sorted(self._records(), reverse=True):
            if last is not None and changed != last:
                break
            job = self.load_one(path.stem)
            if job is None:
                continue
            jobs.append(job)
            if len(jobs) == count:
                last = changed
        jobs.sort(key=lambda j: j.created_at, reverse=True)
        return jobs[:count]

    def load_page(self, offset: int, count: int) -> tuple[list[BackupJob], int]:
        """Load one page of every record on disk, the newest file first.

        Orders the records by the time each file was last written (and by
        file name where two times are the same), skips *offset* of them
        and parses the next *count*: a page costs a look at each file and
        a parse of the jobs on it, never a parse of every record.  A job's
        file is written when the job starts and when it ends, so a job
        that finished last comes ahead of one started after it.  A file
        that does not parse is logged and left out, so a page can hold
        fewer than *count* jobs.

        Args:
            offset: How many of the newest records to skip first.
            count: How many records to read; 0 or less reads none.

        Returns:
            The jobs of the page, newest file first, and how many records
            the directory holds.
        """
        records = sorted(self._records(), reverse=True)
        jobs: list[BackupJob] = []
        start = max(offset, 0)
        for _changed, _name, path in records[start:start + max(count, 0)]:
            job = self.load_one(path.stem)
            if job is not None:
                jobs.append(job)
        return jobs, len(records)

    def load_all(self) -> dict[str, BackupJob]:
        """Load all job records from disk.

        Corrupt or unreadable files are logged and skipped rather than
        crashing startup.

        Returns:
            Mapping of job ID → ``BackupJob``, sorted newest-first by
            ``created_at``.
        """
        jobs: dict[str, BackupJob] = {}
        for path in sorted(self._dir.glob("*.json")):
            try:
                job = BackupJob.model_validate_json(
                    path.read_text(encoding="utf-8")
                )
                jobs[job.id] = job
            except Exception as exc:
                logger.error(
                    "CORRUPT FILE SKIPPED: %s — %s", path.name, exc
                )
        logger.info(
            "Loaded %d persisted job(s) from %s", len(jobs), self._dir
        )
        return jobs

    def load_one(self, job_id: str) -> BackupJob | None:
        """Load a single job from disk by ID.

        Used by ``BackupJobRegistry`` as the lazy-load fallback when an
        operator queries an evicted-from-memory job by ID.  Disk is the
        source of truth — the in-memory registry only caches the most-
        recent N jobs; this method retrieves anything older.

        Args:
            job_id: UUID string identifying the job.

        Returns:
            The ``BackupJob`` if its JSON file exists and parses; ``None``
            if the file is missing OR corrupt.  Corrupt files are logged
            (same shape as ``load_all``) so operators can spot the
            problem in logs.
        """
        path = self._dir / f"{job_id}.json"
        if not path.exists():
            return None
        try:
            return BackupJob.model_validate_json(
                path.read_text(encoding="utf-8")
            )
        except Exception as exc:
            logger.error(
                "CORRUPT FILE SKIPPED: %s — %s", path.name, exc
            )
            return None

    def list_job_ids(self) -> list[str]:
        """List every job ID with a JSON file on disk.

        Cheap directory scan — does not parse the JSON.  Used for
        ``len(registry)`` semantics (the operator-meaningful "total
        jobs ever recorded", which includes evicted-from-memory ones)
        and for diagnostics endpoints.

        Returns:
            List of job ID strings, sorted by filename (which is
            effectively chronological for UUID4-named files since
            ``glob`` returns them in filesystem order — explicit sort
            for determinism in tests).
        """
        return sorted(p.stem for p in self._dir.glob("*.json"))
