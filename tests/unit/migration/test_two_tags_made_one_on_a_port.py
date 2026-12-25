"""Two sub-interfaces of one port that a VLAN map gives one tag are one
sub-interface, on every target.

``Ethernet1.20`` with ``encapsulation dot1q vlan 20`` and ``Ethernet1.30``
with 30, under the map ``{20: 30}``, came out as two sub-interfaces that
each state tag 30.  A port gives the frames of a tag to one interface, so
one of the two carried nothing, in a job that said ``completed`` on most
targets.  They are merged, as the interfaces of two VLANs are, or, where
they are in different routing tables, one is left out and said.

The tags of each output are counted by lines typed here for each grammar.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_PORT = "GigabitEthernet0/0/1"
_A, _B = "192.0.2.1", "198.51.100.1"

#: What each target writes for tag ``{}`` of a sub-interface.
_TAG_LINE = {
    "arista_eos": r"^ +encapsulation dot1q vlan {}$",
    "aruba_aoscx": r"^ +encapsulation dot1q {}$",
    "cisco_iosxe": r"<oc-vlan:vlan-id>{}</oc-vlan:vlan-id>",
    "cisco_iosxe_cli": r"^ encapsulation dot1Q {}$",
    "cisco_iosxr": r"^ encapsulation dot1q {}$",
    "cisco_nxos": r"^  encapsulation dot1q {}$",
    "fortigate_cli": r"^ +set vlanid {}$",
    "juniper_junos": r"^set interfaces \S+ unit \d+ vlan-id {}$",
    "mikrotik_routeros": r"^add interface=ether1 name=\S+ vlan-id={}$",
    "opnsense": r"<tag>{}</tag>",
    "vyos": r"^ +vif {} \{{$",
}

#: The two that have no sub-interface with a tag.  AOS-S has the VLAN's own
#: interface for it, ``vlan 30``, and OS10 a comment.
_NO_TAG_LINE = frozenset({"aruba_aoss", "dell_os10"})


def _unit(number: int, address: str, *lines: str, tag: str = "") -> str:
    return (
        f"interface {_PORT}.{number}\n encapsulation dot1Q {tag or number}\n"
        + "".join(f" {line}\n" for line in lines)
        + f" ip address {address} 255.255.255.0\n!\n"
    )


def _iosxe(*units: str) -> str:
    return (
        f"hostname r1\n!\nvrf definition RED\n address-family ipv4\n!\ninterface {_PORT}\n"
        f" no shutdown\n!\n{''.join(units)}end\n"
    )


_TWO = _iosxe(_unit(20, _A), _unit(30, _B))


def _run(
    target: str, text: str = _TWO, vlans: dict[int, int | None] | None = None,
    source: str = "cisco_iosxe_cli",
) -> MigrationJob:
    job = run_plan_with_checked_names(
        get_codec(source), get_codec(target), text,
        port_rename_map={}, vlan_rename_map={20: 30} if vlans is None else vlans,
    )
    assert job.rendered, job.error
    return job


def _tags(target: str, job: MigrationJob, *tags: int) -> list[int]:
    """How many sub-interfaces of the output have each of *tags*."""
    return [
        len(re.findall(_TAG_LINE[target].format(tag), job.rendered, re.MULTILINE)) for tag in tags
    ]


def _has(job: MigrationJob, address: str) -> bool:
    return re.search(rf"(?<![\d.]){re.escape(address)}(?![\d.])", job.rendered) is not None


def test_every_target_is_in_one_table() -> None:
    assert set(_TAG_LINE) | _NO_TAG_LINE == set(list_public_codecs())
    assert not set(_TAG_LINE) & _NO_TAG_LINE


@pytest.mark.parametrize("target", sorted(_TAG_LINE))
def test_two_tags_made_one_are_one_sub_interface(target: str) -> None:
    assert _tags(target, _run(target, vlans={}), 20, 30) == [1, 1]
    job = _run(target)
    assert _tags(target, job, 20, 30) == [0, 1]
    assert _has(job, _B)
    # OPNsense has one address for an interface.
    assert _has(job, _A) == (target != "opnsense")
    (said,) = [w for w in job.warnings if "merged into existing" in w]
    assert re.fullmatch(
        r"vlan_rename: sub-interface '\S+\.20' merged into existing '\S+\.30' \(VLAN 20->30 rename\)",
        said,
    )


def test_aoss_has_one_vlan_with_both_addresses() -> None:
    job = _run("aruba_aoss")
    assert re.findall(r"^vlan (\d+)", job.rendered, re.MULTILINE).count("30") == 1
    assert _has(job, _A)
    assert _has(job, _B)


@pytest.mark.parametrize("target", sorted(_TAG_LINE))
@pytest.mark.parametrize("vlans", [{20: 30, 30: 20}, {20: 30, 30: 40}, {20: 40}], ids=[
    "swap", "chain", "rename",
])
def test_a_map_that_makes_no_two_one_merges_none(target: str, vlans: dict[int, int | None]) -> None:
    job = _run(target, vlans=vlans)
    now = {vlans.get(20, 20), vlans.get(30, 30)}
    assert _tags(target, job, 20, 30, 40) == [int(tag in now) for tag in (20, 30, 40)]
    assert _has(job, _A)
    assert _has(job, _B)
    assert not [w for w in job.warnings if "merged into existing" in w]


@pytest.mark.parametrize("target", sorted(_TAG_LINE))
@pytest.mark.parametrize("red", [20, 30])
def test_two_in_different_routing_tables_are_not_merged(target: str, red: int) -> None:
    units = [
        _unit(number, address, *["vrf forwarding RED"] * (number == red))
        for number, address in ((20, _A), (30, _B))
    ]
    job = _run(target, _iosxe(*units))
    assert _tags(target, job, 20, 30) == [0, 1]
    assert not _has(job, _A)
    # FortiOS and RouterOS: an interface of a VRF comes with no address and
    # a row of its own, map or none.
    assert _has(job, _B) == _has(_run(target, _iosxe(*units), {}), _B)
    assert job.status == MigrationJobStatus.partial
    (row,) = [r for r in job.dropped_tier3_sections if r.startswith("vlan 20->30")]
    left, stays = ("VRF RED", "the global table") if red == 20 else ("the global table", "VRF RED")
    assert re.fullmatch(
        rf"vlan 20->30: sub-interface \S+\.20 \({left}\) is left out with its addresses -- "
        rf"\S+\.30 \({stays}\) has VLAN 30 on that port, where a VLAN is one interface, and "
        rf"the two are in different routing tables; the job is partial for this",
        row,
    )


@pytest.mark.parametrize("target", sorted(set(_TAG_LINE) - {"vyos"}))
def test_a_tag_is_its_ports(target: str) -> None:
    """The same two tags on two ports are no merge."""
    other = _unit(30, _B).replace(_PORT, "GigabitEthernet0/0/2")
    text = _iosxe(_unit(20, _A), "interface GigabitEthernet0/0/2\n no shutdown\n!\n", other)
    job = _run(target, text)
    assert not [w for w in job.warnings if "merged into existing" in w]
    assert _has(job, _A)
    assert _has(job, _B)


@pytest.mark.parametrize(("second", "merged"), [("20 second-dot1q 5", True), ("20 second-dot1q 6", False)], ids=[
    "one inner tag", "two inner tags",
])
@pytest.mark.parametrize("target", ["arista_eos", "cisco_iosxe_cli", "cisco_iosxr", "juniper_junos"])
def test_of_two_tags_both_say_which_it_is(target: str, second: str, merged: bool) -> None:
    text = _iosxe(_unit(20, _A, tag=second), _unit(30, _B, tag="30 second-dot1q 5"))
    job = _run(target, text)
    assert _has(job, _A)
    assert _has(job, _B)
    assert bool([w for w in job.warnings if "merged into existing" in w]) == merged


@pytest.mark.parametrize("target", ["arista_eos", "cisco_iosxe_cli", "juniper_junos", "vyos"])
def test_the_untagged_frames_of_the_port_are_said(target: str) -> None:
    job = _run(target, _iosxe(_unit(20, _A, tag="20 native"), _unit(30, _B)))
    assert job.status == MigrationJobStatus.partial
    (row,) = [r for r in job.dropped_tier3_sections if r.startswith("vlan 20->30")]
    assert "and this is lost: that it has the untagged frames of its port" in row


# --- a name that says no tag -------------------------------------------------


_FORTIOS = (
    'config system interface\n    edit "port1"\n        set ip 203.0.113.1 255.255.255.0\n    next\n'
    '    edit "guests"\n        set ip 192.0.2.1 255.255.255.0\n        set interface "port1"\n'
    '        set vlanid 20\n    next\n    edit "users"\n        set ip 198.51.100.1 255.255.255.0\n'
    '        set interface "{}"\n        set vlanid 30\n    next\nend\n'
)
_ROUTEROS = (
    "/interface vlan\nadd interface=ether1 name=guests vlan-id=20\nadd interface={} name=users vlan-id=30\n"
    "/ip address\nadd address=192.0.2.1/24 interface=guests\nadd address=198.51.100.1/24 interface=users\n"
)


@pytest.mark.parametrize(("source", "text", "tag", "same", "other"), [
    ("fortigate_cli", _FORTIOS, r"^ +set vlanid (\d+)$", "port1", "port2"),
    ("mikrotik_routeros", _ROUTEROS, r"^add interface=\S+ name=\S+ vlan-id=(\d+)$", "ether1", "ether2"),
])
def test_the_port_is_the_one_the_config_states(
    source: str, text: str, tag: str, same: str, other: str,
) -> None:
    one = _run(source, text.format(same), source=source)
    assert re.findall(tag, one.rendered, re.MULTILINE) == ["30"]
    assert "vlan_rename: sub-interface 'guests' merged into existing 'users' (VLAN 20->30 rename)" in one.warnings
    assert _has(one, _A)
    two = _run(source, text.format(other), source=source)
    assert re.findall(tag, two.rendered, re.MULTILINE) == ["30", "30"]
    assert not [w for w in two.warnings if "merged into existing" in w]
