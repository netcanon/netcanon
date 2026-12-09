"""
Backup schedule models.

A ``BackupSchedule`` defines an automatic recurring backup job.
Schedules are persisted to disk as JSON and loaded at startup so that
automatic backups survive server restarts.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, Field, model_validator

from .prune import MAX_KEEP_DAYS, MAX_KEEP_NEWEST


class ScheduleDevice(BaseModel):
    """A device entry stored inside a schedule definition.

    Credentials are stored as plain strings so the schedule can be
    persisted to disk and executed without user interaction.  The data
    lives only on the local filesystem (``schedules/`` directory).

    Attributes:
        type_key: Must match a loaded definition ``type_key``.
        host: Hostname or IP address.
        port: SSH port.
        username: SSH login name.
        password: SSH login password (plain text for persistence).
        enable_password: Enable/privileged-mode password; ``None`` if not
            required for this device type.
    """

    type_key: str
    host: str
    port: int = Field(22, ge=1, le=65535)
    username: str
    password: str
    enable_password: str | None = None


class ScheduleRetention(BaseModel):
    """Which of a schedule's own configs it keeps after each of its runs.

    After a run, the schedule deletes the configs ITS OWN runs saved that
    this rule does not keep.  A config is kept when it is one of its
    device's ``keep_newest`` newest of them, or when it is younger than
    ``keep_days`` days, and the newest of each device is always kept: the
    selection is the one ``POST /api/v1/configs/prune`` makes
    (:func:`netcanon.services.config_prune.select_for_pruning`).  A config
    of a manual backup, of another schedule, or saved before the store
    recorded which schedule saved it is never in scope; the manual
    endpoint reaches those.

    Attributes:
        keep_newest: Keep this many of each device's newest configs.
        keep_days: Keep every config from the last this-many days.

    At least one must be given: a schedule that keeps every config has no
    rule (``BackupSchedule.retention`` is ``None``).
    """

    keep_newest: int | None = Field(None, ge=1, le=MAX_KEEP_NEWEST)
    keep_days: int | None = Field(None, ge=1, le=MAX_KEEP_DAYS)

    @model_validator(mode="after")
    def _says_what_to_keep(self) -> ScheduleRetention:
        if self.keep_newest is None and self.keep_days is None:
            raise ValueError(
                "give keep_newest, keep_days or both: a schedule that keeps "
                "every config has no retention rule"
            )
        return self


class BackupSchedule(BaseModel):
    """A recurring backup schedule.

    Attributes:
        id: UUID4 string generated at creation.
        name: Human-readable label shown in the UI.
        enabled: When ``False`` the schedule is paused — the APScheduler
            job is removed but the definition is kept on disk.
        interval_minutes: How often the backup runs, in minutes.
        devices: Devices to back up on each run (legacy inline list, kept
            for backward compatibility with pre-profile schedules).
        target_type_keys: Back up all profiles whose ``type_key`` is in
            this list.
        target_device_ids: Back up the specific profile UUIDs in this list.
        created_at: UTC time the schedule was created.
        last_run_at: UTC time of the most recent triggered run.
        next_run_at: UTC time APScheduler will next fire this schedule;
            updated after each registration and each run.
        last_job_id: ID of the most recently triggered ``BackupJob``.
        retention: Which of its own configs the schedule keeps after each
            run (:class:`ScheduleRetention`); ``None``, the default, keeps
            every config its runs save.
    """

    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    enabled: bool = True
    interval_minutes: int = Field(ge=1)
    devices: list[ScheduleDevice] = []
    target_type_keys: list[str] = []   # back up all profiles of these type_keys
    target_device_ids: list[str] = []  # back up these specific profile UUIDs
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC)
    )
    last_run_at: datetime | None = None
    next_run_at: datetime | None = None
    last_job_id: str | None = None
    retention: ScheduleRetention | None = None


class ScheduleCreate(BaseModel):
    """Request body for ``POST /api/v1/schedules/``.

    Attributes:
        name: Human-readable label.
        interval_minutes: Run frequency in minutes (minimum 1).
        target_type_keys: Back up all profiles whose ``type_key`` is in
            this list.
        target_device_ids: Back up the specific profile UUIDs in this list.
        retention: Which of its own configs the schedule keeps after each
            run; omit it to keep every one.

    At least one of ``target_type_keys`` or ``target_device_ids`` must be
    non-empty.
    """

    name: str
    interval_minutes: int = Field(ge=1, description="Interval between runs, in minutes")
    target_type_keys: list[str] = []
    target_device_ids: list[str] = []
    retention: ScheduleRetention | None = None

    @model_validator(mode="after")
    def _at_least_one_target(self) -> ScheduleCreate:
        if not self.target_type_keys and not self.target_device_ids:
            raise ValueError(
                "At least one of target_type_keys or target_device_ids must be non-empty"
            )
        return self


class ScheduleRetentionUpdate(BaseModel):
    """Request body for ``PUT /api/v1/schedules/{schedule_id}/retention``.

    Attributes:
        retention: The schedule's new rule, or ``null`` to keep every
            config.  The field is required, so that a body that leaves it
            out is refused rather than read as "keep every config".
    """

    retention: ScheduleRetention | None


class ScheduleDevicePublic(BaseModel):
    """Read-side view of :class:`ScheduleDevice` with credentials removed.

    The legacy inline ``devices`` list stores per-device ``password`` /
    ``enable_password`` (plaintext in memory, encrypted at rest, decrypted on
    load for backup use).  Every schedule API response serialises through
    :class:`BackupSchedulePublic`, whose ``devices`` use THIS model — so those
    credentials are *write-only* over the API: they never appear in any GET /
    POST / toggle response.  A guard test
    (``tests/unit/test_backup_schedule_public.py``) pins the field set to
    ``ScheduleDevice``'s minus ``{password, enable_password}`` so a new
    ``ScheduleDevice`` field cannot silently fail to surface (or a credential
    field leak back in).
    """

    type_key: str
    host: str
    port: int
    username: str


class BackupSchedulePublic(BaseModel):
    """Read-side view of :class:`BackupSchedule`.

    Identical field set to :class:`BackupSchedule`, but the inline ``devices``
    carry no credentials (:class:`ScheduleDevicePublic`).  Used as the
    ``response_model`` for the list / create / toggle schedule routes so inline
    device credentials never cross the API boundary — the same write-only
    paradigm as :class:`netcanon.models.device_profile.DeviceProfilePublic`.
    """

    id: str
    name: str
    enabled: bool
    interval_minutes: int
    devices: list[ScheduleDevicePublic] = []
    target_type_keys: list[str] = []
    target_device_ids: list[str] = []
    created_at: datetime
    last_run_at: datetime | None = None
    next_run_at: datetime | None = None
    last_job_id: str | None = None
    retention: ScheduleRetention | None = None
