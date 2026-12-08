"""
LRU-bounded in-memory cache of ``BackupJob`` objects.

Disk (via :class:`FileJobStore`) is the source of truth — every job is
persisted to ``jobs/{id}.json``.  The in-memory registry caches the
most-recent N jobs for fast API access; older jobs transparently
lazy-load from disk on get-by-id.

Pre-R8 the in-memory cache was an unbounded ``dict``: every job ever
created stayed in memory forever, so a server that handled 100,000
jobs over its lifetime held ~500 MB of ``BackupJob`` objects.  This
class caps memory usage at ``max_memory_jobs`` (default 1000) without
losing historical visibility — older jobs are still queryable by ID
via the disk fallback.

The registry intentionally mirrors the ``dict``-like surface the route
handlers already use (``__setitem__`` / ``__getitem__`` / ``__contains__``
/ ``__len__`` / ``values()`` / ``get()``) so swapping ``app.state.jobs``
to a registry instance requires no route-handler changes.

Semantic notes:

* ``__len__`` returns the **memory-resident** count, NOT the total disk
  count.  Use :meth:`total_disk_count` for the operator-meaningful
  "jobs ever recorded" number.  The :func:`get_jobs` dependency is
  used for the list endpoint (which wants memory-resident only) and
  the health probe (which wants responsiveness over historical
  accounting), so a fast in-memory ``len()`` is the right default.
* ``values()`` returns memory-resident jobs only.  Old jobs (evicted)
  do NOT appear in ``values()`` — they require a get-by-id lookup,
  which lazy-loads from disk.  The Jobs UI page shows recent jobs
  first and operators rarely scroll past the most-recent 50, so the
  cap is practically invisible at default settings.
* ``__getitem__`` lazy-loads from disk on a memory miss.  The loaded
  job is promoted into the cache (potentially evicting an even-older
  job to make room) so repeated reads of the same historical job stay
  fast.  ``KeyError`` is raised only if the job doesn't exist on disk
  either.
"""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from collections.abc import Iterator

from ..models.backup import BackupJob, JobStatus
from .job_store import FileJobStore

logger = logging.getLogger(__name__)

# A job in a terminal status will not change again, so evicting it from the
# memory cache is safe (disk retains it).  A non-terminal (pending / running)
# job must NOT be evicted: eviction + a later poll would promote the stale
# pending disk snapshot into the cache and mask the live job's eventual
# terminal state forever (#25 — the terminal save writes to disk only, never
# re-inserts into the registry).
_TERMINAL_STATUSES = frozenset(
    {JobStatus.completed, JobStatus.partial, JobStatus.failed}
)


# Default cap on memory-resident jobs.  Sized for the typical Netcanon
# deployment (tens-to-hundreds of devices, schedules running hourly to
# daily, ~10k jobs/year).  At ~5 KB per BackupJob this caps memory at
# ~5 MB.  Override via the ``NETCANON_MAX_MEMORY_JOBS`` env var (read
# in main.py).
DEFAULT_MAX_MEMORY_JOBS = 1000


class BackupJobRegistry:
    """LRU-bounded in-memory cache of ``BackupJob`` objects.

    Disk-backed: every memory miss falls through to
    :meth:`FileJobStore.load_one`.  Insertions over the cap evict the
    least-recently-used entry from memory (but NOT from disk —
    persistence is independent of this cache).

    Args:
        job_store: The :class:`FileJobStore` whose data this registry
            caches.  Disk is the source of truth.
        max_memory_jobs: Cap on memory-resident jobs.  Default 1000
            (~5 MB).  Setting this to 0 disables caching entirely
            (every read hits disk).
        warm_cache: When True (default), the constructor preloads the
            ``max_memory_jobs`` most-recent jobs from disk (the records
            written last: :meth:`FileJobStore.load_newest`) so the API
            is fast on the common case (recent jobs) post-restart.
            When False, the cache starts empty and warms lazily.
            Disable for tests that want deterministic starting state.
    """

    def __init__(
        self,
        job_store: FileJobStore,
        max_memory_jobs: int = DEFAULT_MAX_MEMORY_JOBS,
        warm_cache: bool = True,
    ) -> None:
        if max_memory_jobs < 0:
            raise ValueError(
                f"max_memory_jobs must be >= 0, got {max_memory_jobs!r}"
            )
        self._store = job_store
        self._max = max_memory_jobs
        self._cache: OrderedDict[str, BackupJob] = OrderedDict()
        # Guards every access to ``self._cache``.  FastAPI runs sync ``def``
        # routes in a threadpool and the scheduler / backup worker runs on its
        # own thread, so reads (list / dashboard) race writes (job create /
        # status update) — and every read does an LRU ``move_to_end``
        # mutation.  Without this lock, a reader iterating a live ``values()``
        # view while a writer inserts raised ``RuntimeError: OrderedDict
        # mutated during iteration`` (a user-visible 500).  Held only for
        # brief in-memory operations — NEVER across the disk ``load_one`` in
        # ``__getitem__`` — so it can't serialise the backup/disk hot path.
        self._lock = threading.Lock()
        # A record the store removes (its cap, ``max_disk_jobs``) leaves
        # the memory-resident list too: the list names no job that is
        # gone, and a get-by-id of it is a 404.
        job_store.on_removed(self._forget)
        if warm_cache and max_memory_jobs > 0:
            self._warm_from_disk()

    def _forget(self, job_ids: list[str]) -> None:
        """Drop *job_ids* from memory: the store removed their records."""
        with self._lock:
            for job_id in job_ids:
                self._cache.pop(job_id, None)

    def _warm_from_disk(self) -> None:
        """Preload up to ``max_memory_jobs`` most-recent jobs at startup.

        Parses only those jobs (:meth:`FileJobStore.load_newest`, which
        orders the records by their file times), not every record on
        disk: however many jobs the server has kept, startup parses no
        more than ``max_memory_jobs`` of them, and lists the directory.
        """
        recent = self._store.load_newest(self._max)
        # Insert oldest-first so the newest end up at the OrderedDict
        # tail (the LRU "most recent" position).
        for job in reversed(recent):
            self._cache[job.id] = job
        logger.info(
            "BackupJobRegistry warmed: %d job(s) in memory "
            "(disk has %d, cap=%d)",
            len(self._cache),
            self.total_disk_count(),
            self._max,
        )

    # ── Dict-like surface used by the route handlers ─────────────────

    def __setitem__(self, job_id: str, job: BackupJob) -> None:
        """Insert or update a job in the cache.

        Existing entries move to the MRU position (end of OrderedDict);
        new entries are appended and trigger LRU eviction if the cache
        would exceed ``max_memory_jobs``.  Eviction is memory-only —
        the evicted job remains on disk and is still retrievable via
        :meth:`__getitem__`.
        """
        if self._max == 0:
            # Caching disabled — drop on the floor; disk persistence
            # is the responsibility of the caller (job_store.save).
            return
        with self._lock:
            if job_id in self._cache:
                # Existing entry: move to MRU + replace.
                self._cache.move_to_end(job_id)
                self._cache[job_id] = job
                return
            self._cache[job_id] = job
            # (#25) Evict LRU-most TERMINAL jobs — NOT the oldest
            # unconditionally.  Evicting a still-running/pending job and then
            # serving a poll from disk promotes its stale pending snapshot to
            # MRU, masking the live job's terminal state forever.  If every
            # resident job is non-terminal, allow a temporary cap overshoot
            # rather than evict a live job (the #25 escape).
            #
            # Loop rather than evict at most one per insert: once an overshoot
            # has built up (while all residents were non-terminal) and those
            # jobs later terminalise, a single-eviction-per-insert only holds
            # the size steady (evict one, add one = net zero) and the cache
            # stabilises at the peak forever.  The while-loop reclaims the
            # overshoot down to cap the moment terminal candidates appear
            # (HEAD-review F2).  Find the id first, then delete, to avoid
            # mutating during iteration.
            while len(self._cache) > self._max:
                evict_id = next(
                    (
                        jid
                        for jid, j in self._cache.items()  # oldest-first
                        if j.status in _TERMINAL_STATUSES
                    ),
                    None,
                )
                if evict_id is None:
                    logger.debug(
                        "BackupJobRegistry over cap %d but all %d resident "
                        "job(s) are non-terminal; allowing temporary overshoot",
                        self._max,
                        len(self._cache),
                    )
                    break
                del self._cache[evict_id]
                logger.debug(
                    "BackupJobRegistry evicted terminal %s (cache over cap %d)",
                    evict_id,
                    self._max,
                )

    def __getitem__(self, job_id: str) -> BackupJob:
        """Return the job with this ID.

        Memory hit → O(1) return + LRU position refresh.
        Memory miss → disk read via ``load_one``.  If found, the job
        is promoted into the cache (which may evict an even-older
        entry).  If absent from disk, ``KeyError`` is raised — same
        semantics as a plain ``dict``.
        """
        with self._lock:
            if job_id in self._cache:
                self._cache.move_to_end(job_id)
                return self._cache[job_id]
        # Memory miss — hit disk OUTSIDE the lock so the (potentially slow)
        # I/O never serialises the in-memory hot path, then promote via
        # __setitem__ (which re-takes the lock).
        job = self._store.load_one(job_id)
        if job is None:
            raise KeyError(job_id)
        # Promote to cache (may evict) — but ONLY if the disk snapshot is
        # TERMINAL (HEAD-review F1).  A non-terminal disk load means the job was
        # evicted in the window between the runner's in-memory terminal flip and
        # its terminal disk save, OR is a crash leftover (CONC-16).  Caching the
        # stale non-terminal copy would PIN it (non-terminal jobs are
        # eviction-protected, #25) and answer the wrong status until restart.
        # Returning it WITHOUT promotion lets the next poll re-read disk and
        # HEAL the instant the terminal save lands — this also covers the
        # swallowed terminal-save ``OSError`` sibling, which has no timing
        # window at all.
        if job.status in _TERMINAL_STATUSES:
            self[job_id] = job
        return job

    def __contains__(self, job_id: object) -> bool:
        """``job_id in registry`` — checks memory then disk.

        Disk check is a cheap ``path.exists()`` (no JSON parse).
        Returns False for non-string keys (mirrors dict semantics
        but defensive against ``in`` checks with arbitrary types).
        """
        if not isinstance(job_id, str):
            return False
        with self._lock:
            if job_id in self._cache:
                return True
        return (self._store._dir / f"{job_id}.json").exists()

    def __len__(self) -> int:
        """Number of MEMORY-resident jobs.

        Intentionally fast — used by the health probe + UI counters.
        Use :meth:`total_disk_count` for the full disk total.
        """
        return len(self._cache)

    def __iter__(self) -> Iterator[str]:
        """Iterate a snapshot of memory-resident job IDs (LRU order).

        Snapshots under the lock so iteration is safe against concurrent
        cache mutation (see :meth:`values`)."""
        with self._lock:
            return iter(list(self._cache))

    def values(self) -> list[BackupJob]:
        """Snapshot of memory-resident jobs, LRU order (oldest first).

        Returns a *list copy* taken under the lock — NOT a live
        ``dict_values`` view — so a caller can iterate / sort it while
        another thread mutates the cache without raising ``RuntimeError:
        OrderedDict mutated during iteration``.
        """
        with self._lock:
            return list(self._cache.values())

    def keys(self) -> list[str]:
        """Snapshot list of memory-resident job IDs, LRU order (see
        :meth:`values`)."""
        with self._lock:
            return list(self._cache.keys())

    def get(
        self, job_id: str, default: BackupJob | None = None,
    ) -> BackupJob | None:
        """Dict-style ``get`` with default.

        Triggers a disk lazy-load on memory miss.  Returns ``default``
        only when the job isn't on disk either.
        """
        try:
            return self[job_id]
        except KeyError:
            return default

    # ── Registry-specific surface ───────────────────────────────────

    def active_job_count(self) -> int:
        """Number of memory-resident NON-terminal (pending / running) jobs.

        Non-terminal jobs are eviction-protected (they never leave the cache
        until they terminalise — see ``_TERMINAL_STATUSES``), so every
        in-flight job is always memory-resident: this is the EXACT in-flight
        count, not a sample.  It is the basis for the POST /backups intake cap
        (HEAD-review Conc-F4).  Counted under the lock so it is consistent
        against concurrent create / status-update writes."""
        with self._lock:
            return sum(
                1
                for j in self._cache.values()
                if j.status not in _TERMINAL_STATUSES
            )

    def recorded_page(
        self, offset: int, count: int,
    ) -> tuple[list[BackupJob], int]:
        """One page of every job recorded on disk, the newest file first.

        The order and the page are :meth:`FileJobStore.load_page`'s.  A
        job held in memory is returned as memory holds it, since a running
        job's file is written only when it starts and when it ends.  The
        jobs read from disk are not put into memory, so browsing the
        history evicts none of the jobs the memory list holds.

        Args:
            offset: How many of the newest records to skip first.
            count: How many records to read.

        Returns:
            The jobs of the page and how many records are on disk.
        """
        jobs, total = self._store.load_page(offset, count)
        with self._lock:
            return [self._cache.get(job.id, job) for job in jobs], total

    def total_disk_count(self) -> int:
        """Total number of jobs persisted to disk.

        O(n) directory scan but does NOT parse the JSON files.  Use
        sparingly — appropriate for diagnostic / health endpoints
        but not for hot paths.
        """
        return len(self._store.list_job_ids())

    @property
    def max_memory_jobs(self) -> int:
        """The memory cap this registry was configured with."""
        return self._max
