"""An OS10 ``interface range`` of Ethernet ports is read as each port it names.

OS10 configures every port an ``interface range`` stanza names with the
stanza's lines (Dell: "bulk configuration").  Dell KB 000196765 types the
list ``interface range ethernet 1/1/3, 1/1/14-1/1/15``; the switch prints
``interface range ethernet1/1/13-1/1/14``.  Up to 0.8.2 the parser took
every such stanza out with a row, and a port named only by a range was in
no record: its VLANs and its LAG were in no output, and the job listed the
range's header and no port of it.

Each port a range of Ethernet ports names is now read with every line of
the stanza.  A port the list names twice is one port (Dell merges
overlapping ranges), and a port that a range names and a stanza of its
own configures is ONE interface with the lines of both, in the order the
text has them -- written out beside the port's own stanza it was two, and
a target wrote the port twice.  Not read, and still a row: a range of
port channels or VLANs, a list not read whole, and a range whose lines
set what one interface holds.

What each config here means is typed beside it by hand, and the tree is
held to that.  The plan output onto every public codec is read for the
range ports' VLANs by the reader of ``test_vlan_members_reach_the_output``
(the target's parser, and the text where it has a reader for it), and for
their LAG by the target's parser.  Each check is handed the defect it is
for, and has to fail.
"""

from __future__ import annotations

from typing import Any

import pytest

from netcanon.migration.codecs.dell_os10 import parse as os10_parse
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_vlan_members_reach_the_output import (
    TARGETS_DEFAULT,
    WRITES_NO_LAG_MEMBERS,
    _lag_members,
    _squeezed,
    judge,
)

PUBLIC = list_public_codecs()
OS10 = get_codec("dell_os10")

#: Two VLANs, a LAG, three access ports by one range and three LAG
#: members by another, the second list typed as Dell's KB types it.
CONFIG = (
    "hostname s1\n"
    "interface vlan10\n no shutdown\n!\n"
    "interface vlan20\n no shutdown\n!\n"
    "interface port-channel5\n no shutdown\n switchport mode trunk\n"
    " switchport trunk allowed vlan 10,20\n!\n"
    "interface range ethernet1/1/1-1/1/3\n description access-ports\n"
    " switchport access vlan 10\n no shutdown\n!\n"
    "interface range ethernet 1/1/7, 1/1/9-1/1/10\n description lag-members\n"
    " channel-group 5 mode active\n no shutdown\n!\n"
)
#: What CONFIG states, by hand.
ACCESS = ("ethernet1/1/1", "ethernet1/1/2", "ethernet1/1/3")
MEMBERS = ("ethernet1/1/7", "ethernet1/1/9", "ethernet1/1/10")
#: The memberships of CONFIG's ports, by hand: the three access ports
#: untagged in VLAN 10, and the LAG tagged in VLANs 10 and 20.
MEMBERSHIPS = 3 + 2


def _records(tree: Any) -> dict[str, list[Any]]:
    out: dict[str, list[Any]] = {}
    for iface in tree.interfaces:
        out.setdefault(iface.name, []).append(iface)
    return out


def _check_each_port_is_read() -> None:
    tree = OS10.parse(CONFIG)
    records = _records(tree)
    for name in ACCESS:
        assert len(records.get(name, [])) == 1, (name, sorted(records))
        port = records[name][0]
        assert (port.description, port.access_vlan, port.enabled) == ("access-ports", 10, True), name
    for name in MEMBERS:
        assert len(records.get(name, [])) == 1, (name, sorted(records))
        port = records[name][0]
        assert (port.description, port.lag_member_of) == ("lag-members", "port-channel5"), name
    assert not [n for n in records if n.startswith("ethernet") and n not in ACCESS + MEMBERS], sorted(records)
    vlan10 = next(v for v in tree.vlans if v.id == 10)
    assert set(ACCESS) <= set(vlan10.untagged_ports), vlan10.untagged_ports
    assert {("port-channel5", name) for name in MEMBERS} <= _lag_members(tree)
    assert not [row for row in tree.dropped_tier3_sections if "range" in row], tree.dropped_tier3_sections


def test_each_port_is_read_with_every_line() -> None:
    _check_each_port_is_read()


#: A header as typed, and the ports it names, in its order, by hand.
LISTS = {
    "interface range ethernet 1/1/3, 1/1/14-1/1/15": ["1/1/3", "1/1/14", "1/1/15"],
    "interface range ethernet1/1/13-1/1/14": ["1/1/13", "1/1/14"],
    "interface range ethernet1/1/1:1-1/1/1:4": ["1/1/1:1", "1/1/1:2", "1/1/1:3", "1/1/1:4"],
    "interface range ethernet1/1/5": ["1/1/5"],
    "interface range ethernet1/1/1-1/1/4,1/1/3-1/1/6": ["1/1/1", "1/1/2", "1/1/3", "1/1/4", "1/1/5", "1/1/6"],
    "interface range Ethernet 1/1/2 , 1/1/4": ["1/1/2", "1/1/4"],
}


@pytest.mark.parametrize("header", sorted(LISTS))
def test_each_list_form(header: str) -> None:
    tree = OS10.parse(f"hostname s1\n{header}\n description d\n!\n")
    named = [iface.name for iface in tree.interfaces if iface.description == "d"]
    assert named == [f"ethernet{port}" for port in LISTS[header]]
    assert tree.dropped_tier3_sections == []


#: A header and a body this reading does not write out port by port,
#: and why.  Each stays a row, which holds the job for the lines under
#: the header, and no port of it has a record.
NOT_WRITTEN_OUT = {
    "port channels: OS10 makes no interface by a range": (
        "interface range port-channel 5-8", " description d\n",
    ),
    "VLANs: the same": ("interface range vlan 30, 40-41", " description d\n"),
    "a run that changes the slot": ("interface range ethernet1/1/1-1/2/4", " description d\n"),
    "a run that counts down": ("interface range ethernet1/1/4-1/1/1", " description d\n"),
    "an item this reading does not know": ("interface range ethernet1/1/1-1/1/2,mgmt1/1/1", " description d\n"),
    "an address, which one interface holds": (
        "interface range ethernet1/1/1-1/1/2", " description d\n ip address 192.0.2.1/24\n",
    ),
    "a VRRP group, the same": ("interface range ethernet1/1/1-1/1/2", " description d\n vrrp-group 1\n"),
}


@pytest.mark.parametrize("why", sorted(NOT_WRITTEN_OUT))
def test_what_is_not_written_out_stays_a_row(why: str) -> None:
    header, body = NOT_WRITTEN_OUT[why]
    tree = OS10.parse(f"hostname s1\n{header}\n{body}!\n")
    assert [iface.name for iface in tree.interfaces if iface.description == "d"] == []
    assert not [iface for iface in tree.interfaces if iface.ipv4_addresses], why
    lines = body.count("\n")
    assert (
        f"{header}: names more than one interface; {lines} line(s) under it are not in the "
        "output; the job is partial for this"
    ) in tree.dropped_tier3_sections, tree.dropped_tier3_sections


def test_an_indented_header_and_a_last_stanza_with_no_line_break() -> None:
    text = (
        "hostname s1\ninterface vlan10\n no shutdown\n"
        " interface range ethernet1/1/1-1/1/2\n description d\n switchport access vlan 10"
    )
    tree = OS10.parse(text)
    ports = {iface.name: iface for iface in tree.interfaces if iface.name.startswith("ethernet")}
    assert sorted(ports) == ["ethernet1/1/1", "ethernet1/1/2"]
    assert {(p.description, p.access_vlan) for p in ports.values()} == {("d", 10)}


#: A port with a stanza of its own before the range, one after it, and
#: one with none.  OS10 applies the stanzas in turn, so the last line
#: that sets a description wins: the range's on port 2, its own on 3.
OWN_AND_RANGE = (
    "hostname s1\ninterface vlan10\n no shutdown\n!\n"
    "interface ethernet1/1/2\n description own-before\n!\n"
    "interface range ethernet1/1/1-1/1/3\n description from-range\n"
    " switchport access vlan 10\n no shutdown\n!\n"
    "interface ethernet1/1/3\n description own-after\n!\n"
)
#: By hand: (description, access VLAN) of each port.
OWN_AND_RANGE_PORTS = {
    "ethernet1/1/1": ("from-range", 10),
    "ethernet1/1/2": ("from-range", 10),
    "ethernet1/1/3": ("own-after", 10),
}


def _check_a_port_of_a_range_and_its_own_stanza_is_one() -> None:
    records = _records(OS10.parse(OWN_AND_RANGE))
    ports = {name: found for name, found in records.items() if name.startswith("ethernet")}
    assert {name: len(found) for name, found in ports.items()} == dict.fromkeys(OWN_AND_RANGE_PORTS, 1)
    assert {name: (found[0].description, found[0].access_vlan) for name, found in ports.items()} == (
        OWN_AND_RANGE_PORTS
    )


def test_a_port_of_a_range_and_its_own_stanza_is_one_interface() -> None:
    _check_a_port_of_a_range_and_its_own_stanza_is_one()


@pytest.mark.parametrize("name", PUBLIC)
def test_a_port_of_a_range_and_its_own_stanza_is_written_once(name: str) -> None:
    job = run_plan_with_checked_names(OS10, get_codec(name), OWN_AND_RANGE, port_rename_map={})
    assert job.rendered is not None, job.error
    assert not job.fused_ports, job.fused_ports
    assert not [w for w in job.warnings if "multiple source ports" in w], job.warnings


#: The tally entries of :func:`judge` that account for a membership.
ACCOUNTED = ("kept", "listed by the job", "declared", "said in the stanza", TARGETS_DEFAULT)


def _check_the_ports_reach(name: str) -> None:
    target = get_codec(name)
    job = run_plan_with_checked_names(OS10, target, CONFIG, port_rename_map={})
    verdict = judge(OS10, target, CONFIG, job)
    assert verdict["wrong"] == [], verdict["wrong"]
    assert sum(verdict["tally"][what] for what in ACCOUNTED) == MEMBERSHIPS, dict(verdict["tally"])
    if name in WRITES_NO_LAG_MEMBERS:
        return
    # A member the job drops or lists is said, and the job is not
    # ``completed`` (AOS-S has no name for an OS10 port).
    listed = (
        set(job.port_drops) | set(job.untranslated_ports) | set(job.unresolved_ports)
        | {port for ports in job.fused_ports.values() for port in ports}
    )
    if listed & set(MEMBERS):
        assert job.status.value != "completed", sorted(listed)
    have = {(_squeezed(lag), _squeezed(member)) for lag, member in _lag_members(target.parse(job.rendered))}
    lag = _squeezed(job.port_renames.get("port-channel5", "port-channel5"))
    members = {_squeezed(job.port_renames.get(port, port)) for port in MEMBERS if port not in listed}
    assert {(lag, member) for member in members} <= have, (lag, sorted(have))


@pytest.mark.parametrize("name", PUBLIC)
def test_the_ports_vlans_and_lag_reach_every_target(name: str) -> None:
    _check_the_ports_reach(name)


class TestTheChecksCanFail:
    """Each check above, handed the defect it is for."""

    def test_no_range_written_out(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(os10_parse, "_ranges_written_out", lambda raw: raw)
        with pytest.raises(AssertionError):
            _check_each_port_is_read()
        with pytest.raises(AssertionError):
            _check_the_ports_reach("cisco_nxos")

    def test_a_range_written_out_for_its_first_port_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        real = os10_parse._range_ports

        def first_only(header: str, runs: Any, body: list[str]) -> list[str] | None:
            ports = real(header, runs, body)
            return None if ports is None else ports[:1]

        monkeypatch.setattr(os10_parse, "_range_ports", first_only)
        with pytest.raises(AssertionError):
            _check_each_port_is_read()

    def test_a_range_beside_the_ports_own_stanza(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Read as no port's own stanza, a range's port is written out
        # beside it: two stanzas, which the reader of the interfaces
        # makes one -- and two records where it does not either.
        monkeypatch.setattr(os10_parse, "_own_port", lambda header: None)
        _check_a_port_of_a_range_and_its_own_stanza_is_one()
        each = iter(range(10**6))
        monkeypatch.setattr(os10_parse, "one_interface", lambda name: str(next(each)))
        with pytest.raises(AssertionError):
            _check_a_port_of_a_range_and_its_own_stanza_is_one()

    def test_a_range_written_out_without_its_lines(self, monkeypatch: pytest.MonkeyPatch) -> None:
        real = os10_parse._blocks

        def no_vlan(raw: str) -> Any:
            return [(header, [line for line in body if "access vlan" not in line]) for header, body in real(raw)]

        monkeypatch.setattr(os10_parse, "_blocks", no_vlan)
        with pytest.raises(AssertionError):
            _check_each_port_is_read()
