"""Which stored configs a retention rule keeps.

:func:`netcanon.services.config_prune.select_for_pruning` is pure: records
and a time in, the records the rule does not keep out.  Each case states
the expected filenames by hand.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from netcanon.models.backup import ConfigRecord
from netcanon.models.prune import ConfigPruneRequest
from netcanon.models.schedule import BackupSchedule, ScheduleCreate, ScheduleRetention
from netcanon.services.config_prune import (
    prune_schedule_configs,
    select_for_pruning,
    stored_host,
)
from netcanon.storage.file_store import FileConfigStore

pytestmark = pytest.mark.unit

NOW = datetime(2026, 6, 30, 12, 0, tzinfo=UTC)


def _record(device_type: str, host: str, days_ago: int, suffix: str = "") -> ConfigRecord:
    ts = NOW - timedelta(days=days_ago)
    name = f"{device_type}_{stored_host(host)}_{ts:%Y%m%d_%H%M%S}{suffix}.cfg"
    return ConfigRecord(
        device_type=device_type, host=host.replace("-", "."), timestamp=ts,
        filename=name, file_extension="cfg", size_bytes=10,
    )


def _names(records: list[ConfigRecord]) -> list[str]:
    return [r.filename for r in records]


#: Five configs of one switch, one a day, newest first; two of a router.
SWITCH = [_record("Cisco", "192.168.1.1", d) for d in (0, 1, 2, 3, 4)]
ROUTER = [_record("Juniper", "192.168.1.2", d) for d in (10, 40)]


def _select(**rule: object) -> tuple[list[str], int]:
    selected, kept = select_for_pruning(
        list(reversed(SWITCH)) + ROUTER, ConfigPruneRequest(**rule), NOW,
    )
    return _names(selected), kept


def test_keep_newest_keeps_that_many_of_each_device() -> None:
    selected, kept = _select(keep_newest=2)
    assert selected == _names(SWITCH[2:])
    assert kept == 2 + 2


def test_keep_days_keeps_what_is_younger() -> None:
    # The router's newest is 10 days old: kept anyway, as each device's
    # newest always is.  Its other config is 40 days old.
    selected, kept = _select(keep_days=2)
    assert selected == _names(SWITCH[3:] + ROUTER[1:])
    assert kept == 3 + 1


def test_a_config_either_rule_keeps_is_kept() -> None:
    selected, _kept = _select(keep_newest=1, keep_days=3)
    assert selected == _names(SWITCH[4:] + ROUTER[1:])


def test_the_newest_of_a_device_is_always_kept() -> None:
    selected, kept = _select(keep_days=1)
    assert ROUTER[0].filename not in selected
    assert SWITCH[0].filename not in selected
    assert kept == 2 + 1


def test_a_device_type_narrows_the_rule() -> None:
    selected, kept = _select(keep_newest=1, device_type="Juniper")
    assert selected == _names(ROUTER[1:])
    assert kept == 1


def test_a_host_is_compared_as_the_store_writes_it() -> None:
    # A name with a hyphen is read back from a filename with a dot in its
    # place; the rule names it as it was backed up.
    named = [_record("Aruba", "router-1.example.com", d) for d in (0, 1)]
    selected, kept = select_for_pruning(
        named + SWITCH, ConfigPruneRequest(keep_newest=1, host="router-1.example.com"), NOW,
    )
    assert _names(selected) == _names(named[1:])
    assert kept == 1


def test_two_configs_of_one_second_are_ordered_by_their_suffix() -> None:
    first = _record("Cisco", "10.0.0.1", 5)
    second = _record("Cisco", "10.0.0.1", 5, suffix="_1")
    selected, _kept = select_for_pruning([first, second], ConfigPruneRequest(keep_newest=1), NOW)
    assert _names(selected) == [first.filename]


def test_nothing_in_scope_selects_nothing() -> None:
    selected, kept = _select(keep_newest=1, host="10.9.9.9")
    assert (selected, kept) == ([], 0)


def test_a_rule_must_say_what_to_keep() -> None:
    with pytest.raises(ValidationError, match="keep_newest, keep_days or both"):
        ConfigPruneRequest()
    with pytest.raises(ValidationError):
        ConfigPruneRequest(keep_newest=0)
    with pytest.raises(ValidationError):
        ConfigPruneRequest(keep_days=0)


def test_a_rule_is_a_dry_run_unless_it_says_otherwise() -> None:
    assert ConfigPruneRequest(keep_newest=3).dry_run is True


# ---------------------------------------------------------------------------
# A schedule's own rule: prune_schedule_configs
# ---------------------------------------------------------------------------


def _save(
    store: FileConfigStore,
    days_ago: int,
    *,
    schedule_id: str | None = None,
    profile_id: str | None = None,
) -> str:
    return store.save(
        "Cisco", "192.168.1.1", NOW - timedelta(days=days_ago), "cfg", "hostname a\n",
        device_profile_id=profile_id, schedule_id=schedule_id,
    ).filename


def test_a_schedule_deletes_only_the_configs_its_own_runs_saved(tmp_path) -> None:
    store = FileConfigStore(tmp_path)
    own = [_save(store, d, schedule_id="sched-a") for d in (0, 1, 2)]
    other = [_save(store, d, schedule_id="sched-b") for d in (3, 4)]
    manual = [_save(store, d) for d in (5, 6)]
    # A profile's backup saved before the store recorded the schedule.
    unrecorded = [_save(store, d, profile_id="profile-1") for d in (7, 8)]

    result = prune_schedule_configs(
        store, "sched-a", ScheduleRetention(keep_newest=1), NOW,
    )

    assert result.dry_run is False
    assert result.selected == own[1:] and result.deleted == own[1:]
    assert result.kept == 1
    assert {r.filename for r in store.list_configs()} == {
        own[0], *other, *manual, *unrecorded,
    }


def test_a_schedule_keeps_the_newest_of_a_device_too(tmp_path) -> None:
    store = FileConfigStore(tmp_path)
    own = [_save(store, d, schedule_id="sched-a") for d in (40, 50)]

    result = prune_schedule_configs(
        store, "sched-a", ScheduleRetention(keep_days=7), NOW,
    )

    assert result.deleted == own[1:]


def test_the_schedule_is_kept_beside_the_config(tmp_path) -> None:
    store = FileConfigStore(tmp_path)
    name = _save(store, 0, schedule_id="sched-a", profile_id="profile-1")

    (record,) = store.list_configs()
    assert (record.filename, record.schedule_id, record.device_profile_id) == (
        name, "sched-a", "profile-1",
    )
    store.delete(name)
    assert list(tmp_path.rglob("*.meta.json")) == []


def test_a_schedule_rule_must_say_what_to_keep() -> None:
    with pytest.raises(ValidationError):
        ScheduleRetention()
    with pytest.raises(ValidationError):
        ScheduleRetention(keep_newest=0)


def test_a_schedule_keeps_every_config_unless_it_has_a_rule() -> None:
    targets = {"name": "n", "interval_minutes": 60, "target_type_keys": ["Cisco"]}
    assert BackupSchedule(**ScheduleCreate(**targets).model_dump()).retention is None
    ruled = ScheduleCreate(**targets, retention={"keep_days": 30})
    assert BackupSchedule(**ruled.model_dump()).retention == ScheduleRetention(keep_days=30)
