"""
``/api/v1/schedules`` routes.

Schedules define recurring automatic backup jobs.  Each schedule is
persisted to disk as JSON and re-registered with APScheduler on startup.
After each run, a schedule that has a retention rule deletes the configs
its own runs saved that the rule does not keep (``_apply_retention``).
``PUT /{schedule_id}/retention`` changes the rule, or clears it; the new
rule applies from the schedule's next run.

The APScheduler ``AsyncIOScheduler`` executes ``_run_scheduled_backup``
as an async coroutine.  The actual SSH work runs in a thread pool via
``asyncio.to_thread`` so it never blocks the event loop.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request

from ...models.backup import BackupJob, JobStatus
from ...models.schedule import (
    BackupSchedule,
    BackupSchedulePublic,
    ScheduleCreate,
    ScheduleRetentionUpdate,
)
from ...storage.job_store import FileJobStore
from ...storage.schedule_store import (
    SCHEDULE_REGISTRY_LOCK,
    FileScheduleStore,
)
from ..deps import get_schedule_store, get_scheduler, get_schedules

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/schedules", tags=["schedules"])

#: Shared OpenAPI error declarations (API-C4) so the generated schema and
#: clients see the full non-2xx surface, not just the auto ``[2xx, 422]``.
#: Mirrors the ``_JOB_STATUS_RESPONSES`` template in migration.py.
_SCHEDULE_404: dict[int | str, dict] = {
    404: {"description": "No schedule with this id exists."}
}
_CAPACITY_409: dict[int | str, dict] = {
    409: {"description": "The schedule capacity limit (200) is reached."}
}
_PERSIST_500: dict[int | str, dict] = {
    500: {
        "description": (
            "Persisting the schedule to disk failed (OSError); the in-memory "
            "registry and the APScheduler job were rolled back so the listed "
            "state stays consistent with disk (C3, the #47b sibling)."
        )
    }
}


# ---------------------------------------------------------------------------
# Scheduler helpers (also called from main.py lifespan)
# ---------------------------------------------------------------------------


def register_schedule_job(scheduler, schedule: BackupSchedule, app) -> None:
    """Add or replace the APScheduler job for *schedule*.

    Uses an ``IntervalTrigger`` so the job fires every
    ``schedule.interval_minutes`` minutes.  Passing ``replace_existing=True``
    makes this safe to call on re-registration after a restart.
    """
    from apscheduler.triggers.interval import IntervalTrigger

    scheduler.add_job(
        _run_scheduled_backup,
        trigger=IntervalTrigger(minutes=schedule.interval_minutes),
        id=schedule.id,
        replace_existing=True,
        kwargs={"schedule_id": schedule.id, "app": app},
    )
    logger.debug(
        "Registered APScheduler job for schedule '%s' (every %d min)",
        schedule.name,
        schedule.interval_minutes,
    )


def _filter_egress_allowed(devices: list, schedule_name: str) -> list:
    """Return only the *devices* whose host passes the egress allow-list.

    Synchronous on purpose: ``assert_egress_allowed`` does a blocking
    ``socket.getaddrinfo``, so the scheduled coroutine offloads this whole
    loop to a worker thread via ``asyncio.to_thread`` (run3) instead of
    stalling the event loop once per device.
    """
    from ...services.egress import EgressBlocked, assert_egress_allowed

    kept = []
    for d in devices:
        try:
            assert_egress_allowed(d.host)
            kept.append(d)
        except EgressBlocked as exc:
            logger.warning(
                "Schedule '%s': skipping target %s — %s",
                schedule_name,
                d.host,
                exc,
            )
    return kept


async def _run_scheduled_backup(schedule_id: str, app) -> None:
    """Coroutine executed by APScheduler for each scheduled run.

    Creates a ``BackupJob``, runs ``run_backup_job`` in a thread pool
    (blocking SSH must not run on the event loop), persists the job, and
    updates the schedule's ``last_run_at`` / ``next_run_at``.
    """
    try:
        await _run_scheduled_backup_inner(schedule_id, app)
    except Exception as exc:
        logger.error(
            "Scheduled backup for schedule %s failed: %s",
            schedule_id, exc, exc_info=True,
        )


async def _run_scheduled_backup_inner(schedule_id: str, app) -> None:
    """Resolve targets, build a job, and dispatch ``run_backup_job``.

    The actual blocking SSH/NETCONF work in ``run_backup_job`` is
    dispatched via ``asyncio.to_thread`` so it never runs on the
    APScheduler / FastAPI event loop.  Exceptions are allowed to
    propagate; the outer ``_run_scheduled_backup`` wrapper logs and
    swallows them so a single bad run doesn't tear down the scheduler.

    Target resolution honours the new profile-based shape first
    (``schedule.target_type_keys`` + ``schedule.target_device_ids``),
    falling back to inline ``schedule.devices`` for backward
    compatibility with old-style schedules.  When no targets resolve,
    the run is skipped (logged at WARNING) rather than creating an
    empty job.

    Tests patch ``netcanon.api.routes.backups.get_collector`` to mock
    device collection — see AGENTS.md "Hard Rules".  The collector is
    invoked transitively via ``run_backup_job``.

    Args:
        schedule_id: ID of the ``BackupSchedule`` to run.  Looked up
            against ``app.state.schedules``; missing or disabled
            schedules return without effect.
        app: The FastAPI ``app`` instance, used as the carrier for all
            shared registries (``schedules``, ``device_profiles``,
            ``jobs``, ``definitions``, ``storage``, ``scheduler``,
            ``schedule_store``, ``settings``).

    Side effects:
        * Inserts a new ``BackupJob`` into ``app.state.jobs``.
        * Persists the job (via ``run_backup_job``'s ``job_store``).
        * Updates ``schedule.last_run_at`` / ``last_job_id`` /
          ``next_run_at`` and persists the schedule.
    """
    # Local imports to avoid circular dependency at module load time
    from pydantic import SecretStr

    from ...models.device import BackupRequest, DeviceCredentials, DeviceTarget
    from ...models.device_profile import DeviceProfile
    from ...services.backup_runner import (
        _job_executor,
        finalize_crashed_job,
        queue_devices,
        run_backup_job,
    )
    from ...storage.device_profile_store import DEVICE_PROFILE_REGISTRY_LOCK

    schedules = app.state.schedules
    schedule = schedules.get(schedule_id)
    if not schedule or not schedule.enabled:
        return

    # Snapshot the shared device-profile registry under its lock (CONC-6):
    # this coroutine runs on the scheduler/event-loop thread while the
    # create/update/delete routes mutate the same dict from FastAPI's
    # threadpool. Iterating the live dict raced a mutation -> "dictionary
    # changed size during iteration" RuntimeError that silently skipped the
    # whole scheduled run. The lock is held only for the O(n) copy.
    with DEVICE_PROFILE_REGISTRY_LOCK:
        device_profiles: dict[str, DeviceProfile] = dict(app.state.device_profiles)

    # Resolve target devices (new-style: profile-based).
    # Build a type_key index for O(n) instead of O(n*m) resolution.
    target: dict[str, DeviceProfile] = {}
    if schedule.target_type_keys:
        from collections import defaultdict

        by_type: dict[str, list[tuple[str, DeviceProfile]]] = defaultdict(list)
        for pid, p in device_profiles.items():
            by_type[p.type_key].append((pid, p))
        for type_key in schedule.target_type_keys:
            for pid, p in by_type.get(type_key, []):
                target[pid] = p
    for device_id in schedule.target_device_ids:
        if device_id in device_profiles:
            target[device_id] = device_profiles[device_id]

    if target:
        devices = [
            DeviceTarget(
                type_key=p.type_key,
                host=p.host,
                port=p.port,
                credentials=DeviceCredentials(
                    username=p.username,
                    password=SecretStr(p.password),
                    enable_password=(
                        SecretStr(p.enable_password) if p.enable_password else None
                    ),
                ),
                device_profile_id=p.id,
            )
            for p in target.values()
        ]
    elif schedule.devices:
        # Backward compat: fall back to inline devices (old-style schedules)
        devices = [
            DeviceTarget(
                type_key=d.type_key,
                host=d.host,
                port=d.port,
                credentials=DeviceCredentials(
                    username=d.username,
                    password=SecretStr(d.password),
                    enable_password=(
                        SecretStr(d.enable_password) if d.enable_password else None
                    ),
                ),
            )
            for d in schedule.devices
        ]
    else:
        logger.warning(
            "Schedule '%s' has no resolvable targets — skipping run", schedule.name
        )
        return

    # Egress allow-list (opt-in via Settings.block_private_egress): drop any
    # scheduled target that resolves to loopback / link-local rather than
    # failing the whole run (review finding #3).  ``assert_egress_allowed``
    # does a blocking, timeout-less ``socket.getaddrinfo`` per host; this
    # coroutine runs ON the APScheduler/asyncio event loop, so the whole
    # filter is offloaded to a worker thread (run3) — otherwise a slow DNS
    # answer stalls the loop, scaling with the device count.
    if app.state.settings.block_private_egress:
        devices = await asyncio.to_thread(
            _filter_egress_allowed, devices, schedule.name
        )
        if not devices:
            logger.warning(
                "Schedule '%s': all targets blocked by egress policy — "
                "skipping run",
                schedule.name,
            )
            return

    request = BackupRequest(devices=devices)

    job = BackupJob(
        id=str(uuid.uuid4()),
        status=JobStatus.pending,
        created_at=datetime.now(UTC),
        total_devices=len(devices),
        schedule_id=schedule.id,
        schedule_name=schedule.name,
    )
    app.state.jobs[job.id] = job
    logger.info(
        "Schedule '%s' triggered job %s (%d device(s)): %s",
        schedule.name,
        job.id,
        len(devices),
        [d.host for d in devices],
    )

    job_store: FileJobStore = app.state.job_store
    max_workers = getattr(app.state.settings, "backup_concurrency", 10)
    # (#26) Persist the pending job immediately, mirroring backups.py's CONC-5
    # save.  Without it a scheduled job LRU-evicted mid-run — or EVERY
    # scheduled run when max_memory_jobs=0 — disk-misses and GET /{id} 404s
    # while the job is genuinely running (the tool's primary unattended mode).
    # With a queued row for each device (queue_devices), so a server that
    # stops before or during the run leaves the next start a row to finish
    # for each.  run_backup_job writes the job again as each device
    # finishes, and once at the end.
    queue_devices(job, devices)
    try:
        job_store.save(job)
    except OSError as exc:
        logger.warning(
            "Could not persist pending scheduled job %s at creation: %s",
            job.id,
            exc,
        )
    # (#27) Dispatch onto the dedicated backup-job executor rather than
    # asyncio's default pool — the default pool is shared with /sanitize and
    # the egress DNS filter, and startup re-registration anchors same-interval
    # schedules together so they burst after a restart.  ``run_in_executor``
    # keeps the exact await-to-completion semantics ``asyncio.to_thread`` had
    # (this coroutine still blocks until the run finishes); only the pool
    # changes.  Args are passed positionally — ``run_in_executor`` takes no
    # kwargs, which matches ``run_backup_job``'s positional call here.
    loop = asyncio.get_running_loop()
    try:
        await loop.run_in_executor(
            _job_executor(),
            run_backup_job,
            job,
            request,
            app.state.definitions,
            app.state.storage,
            job_store,
            max_workers,
            # P1C3 layered-definition + probe wiring — schedule-triggered
            # backups get the same overlay resolution + detected_facts
            # persistence as interactive ones.
            getattr(app.state, "definition_loader", None),
            getattr(app.state, "device_profiles", None),
            getattr(app.state, "device_profile_store", None),
            # (HEAD-review F5) app's live Settings as the 10th positional arg
            # (``run_in_executor`` takes no kwargs) so the scheduled job's
            # collectors use the app-configured data dir / TOFU known_hosts
            # store rather than a worker-resolved ``Settings()`` from env.
            getattr(app.state, "settings", None),
        )
    except Exception as exc:
        # (HEAD-review F3) The runner raised before its own terminal logic;
        # finalize the job so it can't strand non-terminal, then re-raise so
        # the outer ``_run_scheduled_backup`` wrapper logs it.
        finalize_crashed_job(job, job_store, exc)
        raise

    # A minutes-long backup ran above; the operator may have deleted this
    # schedule in the meantime.  Re-check existence under the registry lock
    # before persisting — otherwise this post-run save rewrites the deleted
    # schedule's JSON and resurrects it on the next startup reload (the delete
    # route removed it from both the registry and disk).
    with SCHEDULE_REGISTRY_LOCK:
        if schedule_id not in schedules:
            logger.info(
                "Schedule '%s' (id=%s) was removed during its run; skipping "
                "the post-run save so it is not resurrected on disk.",
                schedule.name,
                schedule_id[:8],
            )
            return
        schedule.last_run_at = datetime.now(UTC)
        schedule.last_job_id = job.id
        # Refresh next_run_at from the live scheduler
        ap_job = app.state.scheduler.get_job(schedule_id)
        if ap_job and ap_job.next_run_time:
            schedule.next_run_at = ap_job.next_run_time
        app.state.schedule_store.save(schedule)

    if schedule.retention is not None:
        await _apply_retention(schedule, app)


async def _apply_retention(schedule: BackupSchedule, app) -> None:
    """Delete the configs *schedule*'s own runs saved that its rule does not keep.

    Runs after each of the schedule's runs, on the backup-job executor: it
    walks the store and deletes files, which is not work for the event
    loop.  Only configs that record this schedule's id are in scope (see
    :class:`~netcanon.models.schedule.ScheduleRetention`).  A failure is
    logged and leaves the configs as they are: the run it follows has
    already been recorded, and the next run applies the rule again.
    """
    from ...services.backup_runner import _job_executor
    from ...services.config_prune import prune_schedule_configs

    loop = asyncio.get_running_loop()
    try:
        result = await loop.run_in_executor(
            _job_executor(),
            prune_schedule_configs,
            app.state.storage,
            schedule.id,
            schedule.retention,
            datetime.now(UTC),
        )
    except Exception:
        logger.warning(
            "Schedule '%s': its retention rule was not applied this run",
            schedule.name,
            exc_info=True,
        )
        return
    if result.selected:
        logger.info(
            "Schedule '%s' retention: deleted %d config(s), %d already gone, "
            "%d not deleted; kept %d of its own",
            schedule.name,
            len(result.deleted),
            len(result.missing),
            len(result.failed),
            result.kept,
        )


# ---------------------------------------------------------------------------
# API routes
# ---------------------------------------------------------------------------


@router.get(
    "/",
    response_model=list[BackupSchedulePublic],
    summary="List all backup schedules",
)
def list_schedules(
    schedules: dict[str, BackupSchedule] = Depends(get_schedules),
) -> list[BackupSchedule]:
    """Return all schedules sorted newest-first."""
    return sorted(schedules.values(), key=lambda s: s.created_at, reverse=True)


@router.post(
    "/",
    status_code=201,
    response_model=BackupSchedulePublic,
    summary="Create a backup schedule",
    responses={**_CAPACITY_409, **_PERSIST_500},
)
def create_schedule(
    body: ScheduleCreate,
    request: Request,
    schedules: dict[str, BackupSchedule] = Depends(get_schedules),
    schedule_store: FileScheduleStore = Depends(get_schedule_store),
    scheduler=Depends(get_scheduler),
) -> BackupSchedule:
    """Create a new recurring backup schedule and register it immediately."""
    # Lock the cap-check + insert + persist as one critical section so the
    # 200-limit can't be raced past and the save can't collide with a
    # concurrent delete/toggle (shared registry + shared on-disk store).
    with SCHEDULE_REGISTRY_LOCK:
        if len(schedules) >= 200:
            raise HTTPException(
                status_code=409,
                detail="Maximum schedule limit reached (200). Delete unused schedules first.",
            )
        schedule = BackupSchedule(**body.model_dump())
        schedules[schedule.id] = schedule
        try:
            schedule_store.save(schedule)

            register_schedule_job(scheduler, schedule, request.app)

            # Capture the first calculated next_run_at
            ap_job = scheduler.get_job(schedule.id)
            if ap_job and ap_job.next_run_time:
                schedule.next_run_at = ap_job.next_run_time
                schedule_store.save(schedule)
        except OSError as exc:
            # Sole persistence — roll back the in-memory insert (and any
            # APScheduler job registered before the failing save) so a
            # disk-full / permission error can't leave a schedule that is
            # listed by GET, never fires, and vanishes on restart (C3, the
            # #47b create-half sibling).
            schedules.pop(schedule.id, None)
            if scheduler.get_job(schedule.id):
                scheduler.remove_job(schedule.id)
            logger.error("Failed to persist new schedule: %s", exc)
            raise HTTPException(
                status_code=500,
                detail="Failed to persist schedule to disk.",
            ) from exc

    logger.info(
        "Created schedule '%s' (every %d min, id=%s)",
        schedule.name,
        schedule.interval_minutes,
        schedule.id[:8],
    )
    return schedule


@router.delete(
    "/{schedule_id}",
    status_code=204,
    summary="Delete a backup schedule",
    responses={**_SCHEDULE_404, **_PERSIST_500},
)
def delete_schedule(
    schedule_id: str,
    schedules: dict[str, BackupSchedule] = Depends(get_schedules),
    schedule_store: FileScheduleStore = Depends(get_schedule_store),
    scheduler=Depends(get_scheduler),
) -> None:
    """Delete a schedule and remove its APScheduler job."""
    # Lock the whole remove (registry + disk + APScheduler job) so it is
    # atomic w.r.t. a schedule-triggered run's post-completion save — the
    # save re-checks membership under this same lock, so a delete that wins
    # the lock keeps the schedule deleted (no resurrection).
    with SCHEDULE_REGISTRY_LOCK:
        if schedule_id not in schedules:
            raise HTTPException(
                status_code=404, detail=f"Schedule not found: {schedule_id!r}"
            )
        schedule = schedules[schedule_id]
        del schedules[schedule_id]
        try:
            schedule_store.delete(schedule_id)
        except OSError as exc:
            # unlink can fail (a Windows AV / indexer file lock raises
            # PermissionError).  Without a rollback the schedule is gone from
            # memory but its JSON survives and RESURRECTS at next startup via
            # load_all — re-insert and 500 (C3, the #47b delete-half sibling).
            # The APScheduler job is still registered (we roll back BEFORE
            # removing it below), so nothing is orphaned.
            schedules[schedule_id] = schedule
            logger.error("Failed to delete schedule from disk: %s", exc)
            raise HTTPException(
                status_code=500,
                detail="Failed to delete schedule from disk.",
            ) from exc
        if scheduler.get_job(schedule_id):
            scheduler.remove_job(schedule_id)
    logger.info("Deleted schedule %s", schedule_id)


@router.put(
    "/{schedule_id}/retention",
    response_model=BackupSchedulePublic,
    summary="Change which of its own configs a schedule keeps",
    responses={**_SCHEDULE_404, **_PERSIST_500},
)
def set_schedule_retention(
    schedule_id: str,
    body: ScheduleRetentionUpdate,
    schedules: dict[str, BackupSchedule] = Depends(get_schedules),
    schedule_store: FileScheduleStore = Depends(get_schedule_store),
) -> BackupSchedule:
    """Replace a schedule's retention rule; ``null`` keeps every config.

    The rule is the one ``POST /`` takes (``retention``).  Nothing is
    deleted when it changes: the new rule applies after the schedule's next
    run, to the configs its own runs saved, as any rule does.

    Args:
        schedule_id: The schedule's id.
        body: The new rule, or ``null``.

    Returns:
        The schedule, with its new rule.

    Raises:
        HTTPException 404: No schedule has *schedule_id*.
        HTTPException 422: The body has no ``retention`` field, or the rule
            names nothing to keep or a value out of range.
        HTTPException 500: The schedule could not be saved; its rule is
            left as it was.
    """
    # The same lock as create / delete / toggle: the registry, the disk and
    # a run's post-completion save are changed together or not at all.
    with SCHEDULE_REGISTRY_LOCK:
        if schedule_id not in schedules:
            raise HTTPException(
                status_code=404, detail=f"Schedule not found: {schedule_id!r}"
            )
        schedule = schedules[schedule_id]
        before = schedule.retention
        schedule.retention = body.retention
        try:
            schedule_store.save(schedule)
        except OSError as exc:
            # Roll back, or the rule in memory would differ from the one a
            # restart loads.
            schedule.retention = before
            logger.error("Failed to persist schedule retention: %s", exc)
            raise HTTPException(
                status_code=500,
                detail="Failed to persist schedule to disk.",
            ) from exc
    logger.info(
        "Changed the retention rule of schedule %s (%s)",
        schedule_id[:8],
        "a rule" if body.retention else "every config kept",
    )
    return schedule


@router.post(
    "/{schedule_id}/toggle",
    response_model=BackupSchedulePublic,
    summary="Enable or disable a schedule",
    responses={**_SCHEDULE_404, **_PERSIST_500},
)
def toggle_schedule(
    schedule_id: str,
    request: Request,
    schedules: dict[str, BackupSchedule] = Depends(get_schedules),
    schedule_store: FileScheduleStore = Depends(get_schedule_store),
    scheduler=Depends(get_scheduler),
) -> BackupSchedule:
    """Flip ``enabled`` on a schedule; registers or removes the APScheduler job."""
    # Lock the read-modify-(register|remove)-persist as one critical section
    # (shared registry + APScheduler + on-disk store), matching create/delete.
    with SCHEDULE_REGISTRY_LOCK:
        if schedule_id not in schedules:
            raise HTTPException(
                status_code=404, detail=f"Schedule not found: {schedule_id!r}"
            )
        schedule = schedules[schedule_id]
        was_enabled = schedule.enabled
        prev_next_run = schedule.next_run_at
        schedule.enabled = not schedule.enabled

        if schedule.enabled:
            register_schedule_job(scheduler, schedule, request.app)
            ap_job = scheduler.get_job(schedule_id)
            if ap_job and ap_job.next_run_time:
                schedule.next_run_at = ap_job.next_run_time
        else:
            if scheduler.get_job(schedule_id):
                scheduler.remove_job(schedule_id)
            schedule.next_run_at = None

        try:
            schedule_store.save(schedule)
        except OSError as exc:
            # Roll BOTH the in-memory flag AND the APScheduler job set back to
            # the pre-toggle state so a failed persist can't leave memory +
            # scheduler ahead of disk (a restart would silently revert to the
            # old enabled value) (C3, the #47b toggle sibling).  Reconcile the
            # job set to match was_enabled rather than reversing the action.
            schedule.enabled = was_enabled
            schedule.next_run_at = prev_next_run
            if was_enabled:
                register_schedule_job(scheduler, schedule, request.app)
            elif scheduler.get_job(schedule_id):
                scheduler.remove_job(schedule_id)
            logger.error("Failed to persist schedule toggle: %s", exc)
            raise HTTPException(
                status_code=500,
                detail="Failed to persist schedule to disk.",
            ) from exc
    logger.info(
        "Schedule '%s' %s", schedule.name, "enabled" if schedule.enabled else "disabled"
    )
    return schedule
