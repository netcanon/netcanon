"""
Select and delete stored configuration files by a retention rule.

The rule (:class:`~netcanon.models.prune.ConfigPruneRequest`) is the
operator's.  :func:`select_for_pruning` is pure: it reads config records and
a time and says which the rule does not keep.  :func:`prune_configs` asks the
store for its records, selects, and deletes unless the rule is a dry run.

A device is a ``device_type`` and a host, compared in the form the store
writes into a filename (dots and colons as hyphens), since that is the form
every stored record shares.  Within a device, configs are ordered newest
first by their timestamp, and by filename between two of the same second
(the store gives the later one a ``_1``, ``_2`` ... suffix).

:func:`prune_schedule_configs` applies a schedule's own rule after each of
its runs, to the configs that record its id and to no other.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timedelta

from ..models.backup import ConfigRecord
from ..models.prune import ConfigPruneRequest, ConfigPruneResult
from ..models.schedule import ScheduleRetention
from ..storage.base import BaseConfigStore

logger = logging.getLogger(__name__)


def stored_host(host: str) -> str:
    """*host* in the form the file store writes into a filename."""
    return host.replace(":", "--").replace(".", "-")


def select_for_pruning(
    records: list[ConfigRecord],
    rule: ConfigPruneRequest,
    now: datetime,
) -> tuple[list[ConfigRecord], int]:
    """The records *rule* does not keep, and how many in scope it keeps.

    Args:
        records: Stored config records, in any order.
        rule: The retention rule.  ``dry_run`` is not read here.
        now: The time ``keep_days`` counts back from (timezone-aware).

    Returns:
        ``(selected, kept)``: the records the rule does not keep, newest
        first, and the number of records in scope it keeps.  A record out
        of scope (another ``device_type`` or host than the rule names) is
        in neither.
    """
    want_type = rule.device_type
    want_host = stored_host(rule.host) if rule.host is not None else None
    devices: dict[tuple[str, str], list[ConfigRecord]] = defaultdict(list)
    for record in records:
        key = (record.device_type, stored_host(record.host))
        if want_type is not None and key[0] != want_type:
            continue
        if want_host is not None and key[1] != want_host:
            continue
        devices[key].append(record)

    cutoff = now - timedelta(days=rule.keep_days) if rule.keep_days is not None else None
    selected: list[ConfigRecord] = []
    kept = 0
    for group in devices.values():
        group.sort(key=lambda r: (r.timestamp, r.filename), reverse=True)
        for rank, record in enumerate(group):
            keep = (
                rank == 0
                or (rule.keep_newest is not None and rank < rule.keep_newest)
                or (cutoff is not None and record.timestamp >= cutoff)
            )
            if keep:
                kept += 1
            else:
                selected.append(record)
    selected.sort(key=lambda r: (r.timestamp, r.filename), reverse=True)
    return selected, kept


def prune_configs(
    storage: BaseConfigStore,
    rule: ConfigPruneRequest,
    now: datetime,
) -> ConfigPruneResult:
    """Select the configs *rule* does not keep and, unless it is a dry run,
    delete them.

    A file another request deleted first is reported as missing; a file the
    store could not delete is reported as failed and left where it is.  A
    config saved while this runs is not in the records read, and so is
    never selected.
    """
    selected, kept = select_for_pruning(storage.list_configs(), rule, now)
    result = ConfigPruneResult(
        dry_run=rule.dry_run,
        selected=[r.filename for r in selected],
        kept=kept,
    )
    if rule.dry_run:
        return result
    _delete_selected(storage, selected, result)
    logger.info(
        "Pruned %d config(s), %d already gone, %d not deleted; kept %d",
        len(result.deleted), len(result.missing), len(result.failed), kept,
    )
    return result


def prune_schedule_configs(
    storage: BaseConfigStore,
    schedule_id: str,
    retention: ScheduleRetention,
    now: datetime,
) -> ConfigPruneResult:
    """Delete the configs *schedule_id*'s own runs saved that *retention*
    does not keep.

    Only a config that records this schedule's id
    (:attr:`~netcanon.models.backup.ConfigRecord.schedule_id`) is in
    scope: one of a manual backup, of another schedule, or saved before the
    store recorded the schedule is never selected.  The selection is
    :func:`select_for_pruning`'s, so the newest config of each device is
    always kept.

    Args:
        storage: The config store.
        schedule_id: The id of the schedule the rule belongs to.
        retention: The schedule's rule.
        now: The time ``keep_days`` counts back from (timezone-aware).

    Returns:
        What the rule selected and what became of it.  Never a dry run.
    """
    rule = ConfigPruneRequest(
        keep_newest=retention.keep_newest,
        keep_days=retention.keep_days,
        dry_run=False,
    )
    own = [r for r in storage.list_configs() if r.schedule_id == schedule_id]
    selected, kept = select_for_pruning(own, rule, now)
    result = ConfigPruneResult(
        dry_run=False, selected=[r.filename for r in selected], kept=kept,
    )
    _delete_selected(storage, selected, result)
    return result


def _delete_selected(
    storage: BaseConfigStore,
    selected: list[ConfigRecord],
    result: ConfigPruneResult,
) -> None:
    """Delete each selected config and say in *result* what became of it."""
    for record in selected:
        try:
            storage.delete(record.filename)
        except FileNotFoundError:
            result.missing.append(record.filename)
        except OSError:
            logger.warning("Could not delete config %r", record.filename, exc_info=True)
            result.failed.append(record.filename)
        else:
            result.deleted.append(record.filename)
