"""SNMP answers on the target only where the last word of the text is that
it does.

``/snmp`` is one record, so its lines name none.  A text that is typed can
switch the service on and off again, with a command or a key cut short, and
such a line was passed over: the communities of a router that answers no one
came out in force.  A line in a form that is not read closes where it may
switch SNMP off, and changes nothing where it says something else.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec

ON = (
    "# 2026-01-01 00:00:00 by RouterOS 7.14\n/system identity\nset name=r1\n"
    "/snmp community\nset [ find default=yes ] disabled=yes\nadd name=opsread\n"
    "/snmp\nset contact=noc enabled=yes\n"
)
OFF = "disabled: SNMP is switched off on the source"
MAY_BE_OFF = "disabled: SNMP counts as switched off, because a later line"


def _read(line: str) -> tuple[list[str], str, list[str]]:
    tree = get_codec("mikrotik_routeros").parse(ON + line + "\n")
    return (
        [c.community for c in tree.snmp.communities], tree.snmp.contact,
        tree.dropped_tier3_sections,
    )


@pytest.mark.parametrize("line", [
    "set enabled=no", "set enab=no", "/snmp set ena=no", "set contact=noc enabled=no",
    "/snmp set enabled=no; print", "set enab=no\nset location=attic",
    "se enabled=no\nset enabled=no",
])
def test_a_line_that_switches_it_off_is_read(line: str) -> None:
    communities, contact, rows = _read(line)
    assert communities == []
    assert contact == "noc"
    assert [row[:len(OFF)] for row in rows] == [OFF]


@pytest.mark.parametrize("line", [
    "se enabled=no", "s enabled=no", "Set enabled=no", "SET ENABLED=no",
    "/snmp se enabled=no", "/snmp Set enabled=no", "/snmp s enabled=no",
    "{ set enabled=no }", "set Enabled=no", "set en=no", "set enabled no",
    ":foreach k in=enabled do={ set $k=no }", "edit enabled", "set $what",
    "Set vrf=mgmt", "set VRF=mgmt",
    # in `/snmp` or in the menu of the command before the `;`
    "/ip address print; set enabled=no",
    # what is said after it is no answer
    "se enabled=no\nset contact=noc", "se vrf=mgmt\nset enabled=yes",
])
def test_a_form_that_is_not_read_counts_as_off(line: str) -> None:
    communities, contact, rows = _read(line)
    assert communities == []
    assert contact == "noc"
    assert [row[:len(MAY_BE_OFF)] for row in rows] == [MAY_BE_OFF]
    assert "1 community(ies)" in rows[0]
    assert "opsread" not in rows[0]


@pytest.mark.parametrize("line", [
    "set contact=noc", 'set location="no one enabled=no here"', "set trap-version=2",
    "set engine-id=80003a8c04", "set src-address=192.0.2.1", "set some-new-key=no",
    "se contact=noc", "Set location=attic", "print", "export", "print; print",
    "Set enabled=yes", "Set vrf=main", "/ip address print; print",
    # the last word is that it is on
    "set enabled=no\nset enabled=yes", "se enabled=no\nset enabled=yes",
    "Set vrf=mgmt\nset enabled=yes vrf=main",
])
def test_any_other_line_changes_nothing(line: str) -> None:
    assert _read(line) == (["opsread"], "noc", [])


@pytest.mark.parametrize("line", ["set loc=attic", "/snmp set loca=attic"])
def test_a_key_cut_short_is_read(line: str) -> None:
    tree = get_codec("mikrotik_routeros").parse(ON + line + "\n")
    assert tree.snmp.location == "attic"


def test_another_vrf_by_a_key_cut_short() -> None:
    communities, _, rows = _read("set vr=mgmt")
    assert communities == []
    assert len(rows) == 1 and "VRF other than the global table" in rows[0]


def test_a_text_that_never_switches_it_on_says_that() -> None:
    text = ON.replace(" enabled=yes", "") + "se enabled=no\n"
    rows = get_codec("mikrotik_routeros").parse(text).dropped_tier3_sections
    assert len(rows) == 1 and "the text has no `enabled=yes`" in rows[0]


def test_a_path_that_may_be_the_menu_below_keeps_its_row() -> None:
    assert "/snmp c" in _read("/snmp c disable opsread")[2]


@pytest.mark.parametrize("target", ["cisco_iosxe_cli", "arista_eos", "juniper_junos", "aruba_aoss"])
def test_the_output_lets_no_one_in(target: str) -> None:
    codec = get_codec("mikrotik_routeros")
    assert "opsread" in get_codec(target).render(codec.parse(ON))
    assert "opsread" not in get_codec(target).render(codec.parse(ON + "se enabled=no\n"))
