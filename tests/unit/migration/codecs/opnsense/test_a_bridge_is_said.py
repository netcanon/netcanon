"""An OPNsense bridge connects its members, and no output does: a row
names the bridge and the devices of its members, and the job is
``partial``.

``<members>`` lists zones, as OPNsense's guide to a LAN bridge has it:
each port is assigned and enabled, and the assignments are picked as the
bridge's members.
"""

from __future__ import annotations

import pytest

from netcanon.migration._tier3_detection import LEFT_OUT_ROWS_SHOWN
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_ZONES = (
    "<wan><if>igb1</if><enable>1</enable><ipaddr>192.0.2.2</ipaddr><subnet>24</subnet></wan>"
    "<opt1><if>igb2</if><enable>1</enable></opt1>"
    "<opt2><if>igb3</if><enable>1</enable></opt2>"
    "<opt3><if>igb4</if></opt3>"
)


def _config(bridges: str) -> str:
    return (
        "<opnsense><system><hostname>fw1</hostname></system>"
        f"<interfaces>{_ZONES}</interfaces>{bridges}</opnsense>"
    )


def _bridge(members: str, name: str = "bridge0") -> str:
    return f"<bridged><members>{members}</members><bridgeif>{name}</bridgeif></bridged>"


def _rows(bridges: str) -> list[str]:
    """The rows that hold a job for a bridge."""
    tree = get_codec("opnsense").parse(_config(f"<bridges>{bridges}</bridges>"))
    return [
        row for row in tree.dropped_tier3_sections
        if row.startswith("<bridges> ") and row.endswith("the job is partial for this")
    ]


def test_a_bridge_names_the_devices_of_its_zones() -> None:
    (row,) = _rows(_bridge("opt1,opt2"))
    assert row.startswith("<bridges> bridge0: it connects igb2, igb3, which is not translated")


def test_two_bridges_are_two_rows() -> None:
    rows = _rows(_bridge("opt1") + _bridge("opt2", "bridge1"))
    assert [row.split(",")[0] for row in rows] == [
        "<bridges> bridge0: it connects igb2", "<bridges> bridge1: it connects igb3",
    ]


def test_a_member_that_is_disabled_is_not_named() -> None:
    (row,) = _rows(_bridge("opt1,opt3"))
    assert "igb2" in row
    assert "igb4" not in row


def test_a_member_with_no_zone_goes_by_its_own_word() -> None:
    (row,) = _rows(_bridge("opt1, opt9"))
    assert "it connects igb2, opt9, " in row


@pytest.mark.parametrize("bridges", ["", "<bridged/>", _bridge(""), _bridge("opt3")])
def test_what_says_nothing(bridges: str) -> None:
    assert _rows(bridges) == []


def _status(bridges: str, target: str) -> str:
    return run_plan_with_checked_names(
        get_codec("opnsense"), get_codec(target), _config(bridges), port_rename_map={},
    ).status.value


#: The targets that hold the job of ``_ZONES`` for a reason of their own:
#: AOS-S has no address on a port, and the NETCONF codec no host name.
_HELD_ALREADY = {"aruba_aoss", "cisco_iosxe"}


@pytest.mark.parametrize("target", list_public_codecs())
def test_the_job_is_partial_for_its_bridge(target: str) -> None:
    """Onto every target, and without the bridge onto those two alone."""
    assert _status(f"<bridges>{_bridge('opt1,opt2')}</bridges>", target) == "partial"
    assert (_status("", target) == "partial") == (target in _HELD_ALREADY)


def test_the_rows_are_bounded_and_quote_no_markup() -> None:
    more = 4
    rows = _rows("".join(_bridge("opt1", f"bridge{n}") for n in range(LEFT_OUT_ROWS_SHOWN + more)))
    assert len(rows) == LEFT_OUT_ROWS_SHOWN + 1
    assert f"{more} more bridge(s)" in rows[-1]
    (row,) = _rows(_bridge("opt1", "&lt;b&gt;x"))
    assert "(a name not shown)" in row
