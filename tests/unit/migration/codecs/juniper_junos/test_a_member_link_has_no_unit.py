"""A member link of an aggregated Ethernet bundle is written with no
logical unit on Junos.

A port that has ``ether-options 802.3ad ae<N>`` is a member link, and
the bundle's own unit carries its traffic: Juniper's examples put the
unit, its family and its VLANs on ``ae<N>`` and nothing of a unit on a
member, and Junos refuses to commit a unit on a member link (the error
operators quote is "logical unit is not allowed on aggregated links").
IOS-XE, NX-OS and EOS print a port-channel's switchport lines on each
of its members as well, and the renderer wrote them as the member's
own ``unit 0``: every NX-OS bundle of the committed inputs, and an
AOS-S trunk whose VLANs are listed by its ports, came out as a config
the switch would not commit, in jobs that said ``completed``.

So a member link is written with its physical settings and its bundle
and nothing of a unit.  The bundle carries what its own record states
at Layer 2, or -- where that is nothing -- what every member states
alike, and is then written with it.  A member that states anything of
a unit its bundle does not carry (other VLANs, an address, a DHCP
client, a tag) is said in a review line, and the job is not
``completed``.

What is held here: the output of every committed input with a bundle,
read as TEXT for a unit or a native VLAN on a member link; the
bundle's lines where its members state the VLANs; the review line and
the job's status where a member states more; the output read back
with the Junos parser.  The check of the text is handed the defect it
is for.  (That no VLAN of a member is lost on the way is held by
``tests/unit/migration/test_vlan_members_reach_the_output.py``, which
counts a member's VLAN found on its bundle apart, by source codec.)
"""
from __future__ import annotations

import re
from typing import Any

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_vlan_members_reach_the_output import CAPTURES

JUNOS = "juniper_junos"

_MEMBER = re.compile(
    r"set interfaces (\S+) (?:ether|gigether|fastether)-options 802\.3ad (ae\d+)"
)


def _job(source: str, text: str) -> Any:
    """*text* onto Junos through the plan path, its port names
    translated as the API translates them."""
    return run_plan_with_checked_names(
        get_codec(source), get_codec(JUNOS), text, port_rename_map={},
    )


def member_links(text: str) -> dict[str, str]:
    """member -> bundle, from the ``802.3ad`` lines of *text*: read
    from the text by hand, not by the parser."""
    return {m.group(1): m.group(2) for m in map(_MEMBER.fullmatch, text.splitlines()) if m}


def units_on_members(text: str) -> list[str]:
    """The lines of *text* that give a member link a unit, or a native
    VLAN (a statement of the port's unit 0)."""
    members = member_links(text)
    return [
        line for line in text.splitlines()
        if (m := re.match(r"set interfaces (\S+) (?:unit|native-vlan-id)\b", line))
        and m.group(1) in members
    ]


def _review_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if " is a member link of " in line]


# ---------------------------------------------------------------------------
# Every committed input with a bundle
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def bundled() -> dict[str, tuple[str, Any]]:
    """path under tests/fixtures -> (source codec, its Junos job), for
    every committed input whose tree has a member link."""
    out: dict[str, tuple[str, Any]] = {}
    for codec, label, path in CAPTURES:
        if codec == JUNOS:
            continue
        text = path.read_text(encoding="utf-8")
        if any(iface.lag_member_of for iface in get_codec(codec).parse(text).interfaces):
            out[label] = (codec, _job(codec, text))
    return out


def test_no_member_link_has_a_unit(bundled: dict[str, tuple[str, Any]]) -> None:
    """...but on a name the job lists as two source ports or more: the
    lines of another port under the same name are that port's, and the
    job is not ``completed`` for it."""
    units: dict[str, list[str]] = {}
    fused: dict[str, int] = {}
    for label, (codec, job) in bundled.items():
        lines = units_on_members(job.rendered)
        if job.fused_ports:
            assert job.status != MigrationJobStatus.completed, label
            if n := sum(line.split()[2] in job.fused_ports for line in lines):
                fused[codec] = fused.get(codec, 0) + n
        lines = [line for line in lines if line.split()[2] not in job.fused_ports]
        if lines:
            units[label] = lines
    assert not units, {label: lines[:3] for label, lines in units.items()}
    # Only where a FortiGate's member links share a name with its
    # other ports: the lines set apart, by source codec.  (Two of the
    # ports are DHCPv6 clients, each of them three lines.  An aggregate
    # is not among them: it takes no port's name.)
    assert fused == {"fortigate_cli": 11}, fused


def test_it_read_the_members(bundled: dict[str, tuple[str, Any]]) -> None:
    """A loop over outputs with no member link in them passes the test
    above: the members are there, from the sources that print a
    port-channel's lines on its members among them."""
    by_source: dict[str, int] = {}
    for codec, job in bundled.values():
        by_source[codec] = by_source.get(codec, 0) + len(member_links(job.rendered))
    assert sum(by_source.values()) > 100, by_source
    assert {"cisco_nxos", "aruba_aoss", "arista_eos", "dell_os10"} <= set(by_source), by_source


def test_what_a_member_states_alone_is_said(bundled: dict[str, tuple[str, Any]]) -> None:
    """Each review line for a member link is on a job that is not
    ``completed``, and names a port the output makes a member link."""
    for label, (_codec, job) in bundled.items():
        reviewed = _review_lines(job.rendered)
        if reviewed:
            assert job.status != MigrationJobStatus.completed, label
        members = member_links(job.rendered)
        for line in reviewed:
            name = line.split("review: ", 1)[1].split(" ", 1)[0]
            assert name in members, (label, line)


# ---------------------------------------------------------------------------
# Each shape, typed
# ---------------------------------------------------------------------------

_VLANS_IOS = "vlan 10\n name a\n!\nvlan 20\n name b\n!\n"


def _ios(bundle: str, first: str, second: str) -> str:
    """An IOS-XE config: VLANs 10 and 20, the port-channel's own lines
    (none for an empty *bundle*: no stanza), and two members."""
    stanza = f"interface Port-channel1\n{bundle}!\n" if bundle else ""
    return (
        "hostname sw1\n!\n" + _VLANS_IOS + stanza
        + f"interface GigabitEthernet1/0/1\n{first} channel-group 1 mode active\n!\n"
        + f"interface GigabitEthernet1/0/2\n{second} channel-group 1 mode active\n!\nend\n"
    )


_TRUNK_IOS = " switchport mode trunk\n switchport trunk allowed vlan 10,20\n"

#: A port-channel and two members that state the same trunk, as each
#: of the three platforms prints it.
_SAME: dict[str, str] = {
    "cisco_iosxe_cli": _ios(_TRUNK_IOS, _TRUNK_IOS, _TRUNK_IOS),
    "cisco_nxos": (
        "hostname sw1\nvlan 10\n  name a\nvlan 20\n  name b\n"
        + "".join(
            f"interface {name}\n  switchport\n  switchport mode trunk\n"
            f"  switchport trunk allowed vlan 10,20\n{extra}"
            for name, extra in (
                ("port-channel1", ""),
                ("Ethernet1/1", "  channel-group 1 mode active\n"),
                ("Ethernet1/2", "  channel-group 1 mode active\n"),
            )
        )
    ),
    "arista_eos": (
        "hostname sw1\n!\nvlan 10\n   name a\n!\nvlan 20\n   name b\n!\n"
        + "".join(
            f"interface {name}\n   switchport mode trunk\n"
            f"   switchport trunk allowed vlan 10,20\n{extra}!\n"
            for name, extra in (
                ("Port-Channel1", ""),
                ("Ethernet1", "   channel-group 1 mode active\n"),
                ("Ethernet2", "   channel-group 1 mode active\n"),
            )
        )
        + "end\n"
    ),
}

_BUNDLE_TRUNK = [
    "set interfaces ae1 unit 0 family ethernet-switching interface-mode trunk",
    "set interfaces ae1 unit 0 family ethernet-switching vlan members a",
    "set interfaces ae1 unit 0 family ethernet-switching vlan members b",
]


def _bundle_reads_back(rendered: str, mode: str, vlans: set[int]) -> None:
    """The Junos parser reads *rendered* back as ``ae1`` in *mode* with
    *vlans*, and two members of ``ae1`` that state no VLAN."""
    back = get_codec(JUNOS).parse(rendered)
    by_name = {iface.name: iface for iface in back.interfaces}
    members = [iface for iface in back.interfaces if iface.lag_member_of == "ae1"]
    assert len(members) == 2
    assert all(m.switchport_mode is None and not m.trunk_allowed_vlans for m in members)
    bundle = by_name["ae1"]
    assert bundle.switchport_mode == mode
    assert set(bundle.trunk_allowed_vlans) | ({bundle.access_vlan} - {None}) == vlans


@pytest.mark.parametrize("source", sorted(_SAME))
def test_the_bundle_carries_what_its_members_print(source: str) -> None:
    job = _job(source, _SAME[source])
    assert job.status == MigrationJobStatus.completed, job.error
    lines = job.rendered.splitlines()
    assert all(line in lines for line in _BUNDLE_TRUNK), job.rendered
    assert len(member_links(job.rendered)) == 2
    assert units_on_members(job.rendered) == []
    assert _review_lines(job.rendered) == []
    _bundle_reads_back(job.rendered, "trunk", {10, 20})


def test_a_bundle_with_no_lines_of_its_own_takes_its_members() -> None:
    """IOS-XE members whose port-channel has no stanza: the bundle is
    written with what the members state alike."""
    job = _job("cisco_iosxe_cli", _ios("", _TRUNK_IOS, _TRUNK_IOS))
    assert job.status == MigrationJobStatus.completed, job.error
    lines = job.rendered.splitlines()
    assert all(line in lines for line in _BUNDLE_TRUNK), job.rendered
    assert units_on_members(job.rendered) == [] and _review_lines(job.rendered) == []
    _bundle_reads_back(job.rendered, "trunk", {10, 20})


_AOSS = (
    "; J9727A Configuration Editor; Created on release #WB.16.08.0001\n"
    'hostname "sw"\n'
    "trunk 23-24 trk1 lacp\n"
    'vlan 1\n   name "DEFAULT_VLAN"\n   untagged 1-22\n   no untagged 23-24\n   exit\n'
    'vlan 10\n   name "V10"\n   tagged 23-24\n   exit\n'
)


def test_an_aoss_trunk_listed_by_its_ports() -> None:
    """AOS-S lists a trunk's VLANs by its ports' names as well as by
    ``Trk1``: the bundle carries them."""
    job = _job("aruba_aoss", _AOSS)
    assert job.status == MigrationJobStatus.completed, job.error
    lines = job.rendered.splitlines()
    assert "set interfaces ae1 unit 0 family ethernet-switching interface-mode trunk" in lines
    assert "set interfaces ae1 unit 0 family ethernet-switching vlan members V10" in lines
    assert len(member_links(job.rendered)) == 2
    assert units_on_members(job.rendered) == [] and _review_lines(job.rendered) == []
    _bundle_reads_back(job.rendered, "trunk", {10})


@pytest.mark.parametrize(
    ("label", "text", "said"),
    [
        (
            "a member with fewer VLANs than its bundle",
            _ios(_TRUNK_IOS, _TRUNK_IOS, " switchport mode trunk\n switchport trunk allowed vlan 10\n"),
            {"ge-1/0/2": "its VLANs"},
        ),
        (
            "members that disagree, and a bundle that states nothing",
            _ios("", " switchport mode access\n switchport access vlan 10\n",
                 " switchport mode access\n switchport access vlan 20\n"),
            {"ge-1/0/1": "its VLANs", "ge-1/0/2": "its VLANs"},
        ),
        (
            "a routed member with an address",
            _ios(" no switchport\n ip address 192.0.2.1 255.255.255.0\n",
                 " no switchport\n ip address 198.51.100.1 255.255.255.0\n", " no switchport\n"),
            {"ge-1/0/1": "its addresses"},
        ),
    ],
)
def test_what_a_member_states_alone(label: str, text: str, said: dict[str, str]) -> None:
    """A member that states what its bundle does not carry: not written
    (there is no unit to write it on), said in a review line before the
    member's own line, and the job is ``partial``."""
    job = _job("cisco_iosxe_cli", text)
    assert job.status == MigrationJobStatus.partial, label
    assert units_on_members(job.rendered) == [], label
    lines = job.rendered.splitlines()
    for member, what in said.items():
        review = (
            f"# review: {member} is a member link of ae1, and Junos takes no "
            f"logical unit on a member link; not written: {what}"
        )
        assert review in lines, (label, job.rendered)
        assert lines[lines.index(review) + 1] == f"set interfaces {member} ether-options 802.3ad ae1"
        assert any(member in warning and what in warning for warning in job.warnings), label
    assert len(_review_lines(job.rendered)) == len(said), label
    assert "198.51.100.1" not in job.rendered


def test_a_member_with_no_unit_drops_no_address_of_its_bundle() -> None:
    """The bundle's own address is written on the bundle's unit."""
    job = _job("cisco_iosxe_cli", _ios(
        " no switchport\n ip address 192.0.2.1 255.255.255.0\n", " no switchport\n", " no switchport\n",
    ))
    assert job.status == MigrationJobStatus.completed, job.error
    assert "set interfaces ae1 unit 0 family inet address 192.0.2.1/24" in job.rendered.splitlines()
    assert units_on_members(job.rendered) == [] and _review_lines(job.rendered) == []


# ---------------------------------------------------------------------------
# The check, handed its defect
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("box", ["ether-options", "gigether-options", "fastether-options"])
@pytest.mark.parametrize("line", [
    "set interfaces ge-1/0/1 unit 0 family ethernet-switching interface-mode trunk",
    "set interfaces ge-1/0/1 unit 0 family inet address 192.0.2.9/24",
    "set interfaces ge-1/0/1 native-vlan-id 10",
])
def test_the_check_finds_a_unit_on_a_member(box: str, line: str) -> None:
    job = _job("cisco_iosxe_cli", _SAME["cisco_iosxe_cli"])
    text = job.rendered.replace(" ether-options 802.3ad", f" {box} 802.3ad")
    assert units_on_members(text) == []
    assert units_on_members(text + line + "\n") == [line]
    # ... and the same line on the bundle, or on a port in no bundle,
    # is no member's.
    for other in ("ae1", "ge-1/0/9"):
        assert units_on_members(text + line.replace("ge-1/0/1", other) + "\n") == []
