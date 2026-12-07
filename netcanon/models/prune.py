"""
Models for pruning stored configuration files by a retention rule.

``POST /api/v1/configs/prune`` deletes the stored configs a rule does not
keep.  The rule is the operator's, stated in the request, and nothing is
deleted unless the request says ``dry_run: false``: the default answer
lists what the rule selects and deletes nothing.  See
:mod:`netcanon.services.config_prune` for how a rule selects.
"""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator

#: The most configs a rule may keep per device, and the most days it may
#: keep: far past any real retention, and small enough to be a number.
MAX_KEEP_NEWEST = 100_000
MAX_KEEP_DAYS = 36_500


class ConfigPruneRequest(BaseModel):
    """Request body for ``POST /api/v1/configs/prune``.

    A device is a ``device_type`` and a host.  A stored config is kept when
    it is one of its device's ``keep_newest`` newest, or when it is
    younger than ``keep_days`` days; it is selected only when neither keeps
    it.  The newest config of each device is always kept, so a rule never
    leaves a device with no backup.

    Attributes:
        keep_newest: Keep this many of each device's newest configs.
        keep_days: Keep every config from the last this-many days.
        device_type: Only configs of this ``type_key`` are in scope.
        host: Only configs of this host are in scope (spelled as it was
            backed up; ``router-1.example.com`` and its stored form
            ``router-1-example-com`` are the same host).
        dry_run: When ``True`` (the default), list what the rule selects
            and delete nothing.

    At least one of ``keep_newest`` and ``keep_days`` must be given.
    """

    keep_newest: int | None = Field(None, ge=1, le=MAX_KEEP_NEWEST)
    keep_days: int | None = Field(None, ge=1, le=MAX_KEEP_DAYS)
    device_type: str | None = Field(None, min_length=1, max_length=64)
    host: str | None = Field(None, min_length=1, max_length=255)
    dry_run: bool = True

    @model_validator(mode="after")
    def _says_what_to_keep(self) -> ConfigPruneRequest:
        if self.keep_newest is None and self.keep_days is None:
            raise ValueError(
                "give keep_newest, keep_days or both: with neither, "
                "nothing says which configs to keep"
            )
        return self


class ConfigPruneResult(BaseModel):
    """Response body for ``POST /api/v1/configs/prune``.

    Attributes:
        dry_run: Whether the request deleted nothing.
        selected: The filenames the rule does not keep, newest first.
            On a dry run these are the files a real run would delete.
        deleted: The filenames deleted.  Empty on a dry run.
        missing: Selected filenames that were already gone when the
            delete reached them (another request deleted them first).
        failed: Selected filenames the store could not delete; each is
            still on disk.
        kept: How many configs in scope the rule keeps.
    """

    dry_run: bool
    selected: list[str] = []
    deleted: list[str] = []
    missing: list[str] = []
    failed: list[str] = []
    kept: int = 0
