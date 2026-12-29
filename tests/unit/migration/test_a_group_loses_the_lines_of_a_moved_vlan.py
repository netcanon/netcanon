"""A VLAN map takes out of a Junos group the lines that name the VLAN.

Between two Junos configs the body of an applied group is written back as
the source states it, with the statements no reader takes.  A VLAN map
took every body out, whatever it held, and the job said that its content
had been kept: ``authentication-order`` went when an unrelated VLAN was
renumbered.

What is held here: a line that names the moved VLAN, where the grammar has
a VLAN, is not written back; every other line of every group is in the
output as it was; and the warning's count is the one found by comparing
the lines of the source with those of the output, not the code's own.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

#: VLAN 20 with its interface, VLAN 50 beside it, and what a group holds
#: that is of neither.
_BASE = """\
set apply-groups G
set groups G system authentication-order radius
set groups G system services ssh root-login deny
set groups G system login idle-timeout 20
set groups G system syslog host 192.0.2.20 any notice
set vlans users vlan-id 20
set vlans users l3-interface irb.20
set interfaces irb unit 20 family inet address 198.51.100.1/24
set vlans other vlan-id 50
set vlans other l3-interface irb.50
set interfaces irb unit 50 family inet address 203.0.113.1/24
"""

_PORT = "interfaces ge-0/0/1 unit 0 family ethernet-switching"

#: Lines that name VLAN 20 however the map moves it.
_BY_ITS_NUMBER = [
    "vlans users vlan-id 20",
    f"{_PORT} vlan members 20",
    "interfaces ge-0/0/1 native-vlan-id 20",
    "interfaces ge-0/0/2 unit 7 vlan-id 20",
    "interfaces ge-0/0/2 unit 7 vlan-tags outer 20 inner 5",
    "interfaces ge-0/0/2 unit 7 vlan-tags outer 0x8100.20 inner 5",
    "interfaces <ge-*> unit <*> family ethernet-switching vlan members 20",
    "protocols vstp vlan 20 bridge-priority 4k",
    "routing-instances R vlans v vlan-id 20",
]
#: Lines of its interface, which has another name or none.
_BY_ITS_INTERFACE = [
    "interfaces irb unit 20 family inet mtu 1400",
    "protocols ospf area 0.0.0.0 interface irb.20 passive",
    "security zones security-zone trust interfaces irb.20",
    "system services dhcp-local-server group g interface irb.20",
    "routing-options static route 192.0.2.0/24 next-hop irb.20",
]
#: Lines of its name, which stands when only the number moves.
_BY_ITS_NAME = [
    "vlans users description text",
    f"{_PORT} vlan members users",
]
#: Lines where the same words are something else.
_OF_NO_MOVED_VLAN = [
    "interfaces ge-0/0/1 mtu 20",
    "interfaces ge-0/0/1 unit 20 description uplink",
    "interfaces irb unit 200 family inet mtu 1400",
    "protocols ospf area 0.0.0.0 interface irb.200",
    "protocols ospf area 0.0.0.20 interface irb.50",
    "snmp location 20",
    "system host-name irb.20",
    "vlans other description users",
    "vlans <*> description every",
    "interfaces <*> unit <*> family ethernet-switching storm-control default",
    f"{_PORT} vlan members all",
    f"{_PORT} vlan members 21-30",
    f"{_PORT} vlan members other",
]


def _job(lines: list[str], vlan_map: dict[int, int | None], base: str = _BASE):
    junos = get_codec("juniper_junos")
    text = base + "".join(f"set groups G {line}\n" for line in lines)
    job = run_plan_with_checked_names(junos, junos, text, port_rename_map={}, vlan_rename_map=vlan_map)
    _hold_the_count_to_the_lines(text, job)
    return job


def _of_groups(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("set groups ")]


def _said(job, ending: str) -> dict[str, int]:
    """The count each warning gives, by its group."""
    found = {}
    for warning in job.warnings:
        match = re.match(r"vlan_rename: (\d+) line\(s\) of the apply-group (\S+) " + ending, warning)
        if match:
            assert f"groups {match[2]}" in warning.split("apply-group", 1)[1].split(" ", 2)[2]
            found[match[2]] = int(match[1])
    return found


def _hold_the_count_to_the_lines(text: str, job) -> None:
    """The lines of each group that are not in the output as they were."""
    after = set(_of_groups(job.rendered))
    missing: dict[str, int] = {}
    for line in _of_groups(text):
        if line not in after:
            group = line.split()[2]
            missing[group] = missing.get(group, 0) + 1
    said = _said(job, "named")
    # A pool written outside the group takes its lines out of it, which
    # is a warning of its own.
    for warning in job.warnings:
        match = re.match(r"Junos DHCP pools: (\d+) line\(s\) of the apply-group\(s\) `(\S+)` for", warning)
        if match:
            said[match[2]] = said.get(match[2], 0) + int(match[1])
    assert said == missing


def _lines_of_g(job) -> list[str]:
    return [line.removeprefix("set groups G ") for line in _of_groups(job.rendered)][4:]


@pytest.mark.parametrize("line", _BY_ITS_NUMBER + _BY_ITS_INTERFACE)
@pytest.mark.parametrize("new", [None, 40])
def test_a_line_that_names_the_vlan_goes(line: str, new: int | None) -> None:
    job = _job([line], {20: new})
    assert _lines_of_g(job) == []
    assert _said(job, "named") == {"G": 1}


@pytest.mark.parametrize("line", _BY_ITS_NAME)
def test_a_line_of_its_name_goes_with_the_vlan_only(line: str) -> None:
    assert _lines_of_g(_job([line], {20: None})) == []
    assert _lines_of_g(_job([line], {20: 40})) == [line]


@pytest.mark.parametrize("line", _OF_NO_MOVED_VLAN)
@pytest.mark.parametrize("new", [None, 40])
def test_a_line_that_names_another_thing_stands(line: str, new: int | None) -> None:
    job = _job([line], {20: new})
    assert _lines_of_g(job) == [line]
    assert _said(job, "") == {}


@pytest.mark.parametrize("name, stands", [
    ("default", "forwarding-options helpers bootp source-address-giaddr default"),
    ("default", "routing-options static route default next-hop 203.0.113.9"),
    ("mgmt", "system login user mgmt class operator"),
    ("mgmt", "vlans other description mgmt"),
])
def test_a_vlan_named_like_a_word(name: str, stands: str) -> None:
    goes = f"{_PORT} vlan members {name}"
    base = _BASE.replace("users", name)
    assert _lines_of_g(_job([stands, goes], {20: None}, base)) == [stands]


@pytest.mark.parametrize("line, left", [
    (f"{_PORT} vlan members 10-30", ["10-19", "21-30"]),
    (f"{_PORT} vlan members 19-21", ["19", "21"]),
    (f"{_PORT} vlan members 20-30", ["21-30"]),
    ("interfaces ge-0/0/2 unit 7 vlan-id-list 10-20", ["10-19"]),
])
@pytest.mark.parametrize("new", [None, 40])
def test_the_others_of_a_range_are_written_back(line: str, left: list[str], new: int | None) -> None:
    before = line.rsplit(" ", 1)[0]
    assert _lines_of_g(_job([line], {20: new})) == [f"{before} {ids}" for ids in left]


@pytest.mark.parametrize("new", [None, 40])
def test_the_new_number_of_one_of_a_range_is_written(new: int | None) -> None:
    """Beside the group: what the port carried, under the new number."""
    job = _job([f"{_PORT} interface-mode trunk", f"{_PORT} vlan members 10-30"], {20: new})
    written = {
        line.rsplit(" ", 1)[1] for line in job.rendered.splitlines()
        if line.startswith(f"set {_PORT} vlan members ")
    }
    ports = {i.name: i for i in get_codec("juniper_junos").parse(job.rendered).interfaces}
    port = ports.get("ge-0/0/1.0") or ports["ge-0/0/1"]
    carried = {*range(10, 31)} - {20} | ({new} if new else set())
    assert written and "20" not in written
    assert {*port.trunk_allowed_vlans} | {port.access_vlan} - {None} >= carried
    assert 20 not in port.trunk_allowed_vlans


def test_the_others_of_a_list_are_written_back() -> None:
    job = _job([f"{_PORT} vlan members 20", f"{_PORT} vlan members 50"], {20: None})
    assert _lines_of_g(job) == [f"{_PORT} vlan members 50"]


@pytest.mark.parametrize("line", [
    "firewall family ethernet-switching filter f term t from vlan 20",
    "firewall family ethernet-switching filter f term t from user-vlan-id 20",
    "policy-options policy-statement p term t from interface irb.20",
    "interfaces ge-0/0/2 unit 7 vlan-id-range 10-30",
])
def test_a_condition_is_kept_and_said(line: str) -> None:
    """Without it the term matches more than it did."""
    job = _job([line], {20: 40})
    assert _lines_of_g(job) == [line]
    assert _said(job, "are written as") == {"G": 1}


_POOL = [
    "access address-assignment pool P family inet network 198.51.100.0/24",
    "access address-assignment pool P family inet range r low 198.51.100.10",
    "access address-assignment pool P family inet range r high 198.51.100.20",
]


def test_a_pool_goes_with_its_interface_from_another_group() -> None:
    """Its interface in one group, the pool in another: no part is left."""
    base = _BASE + (
        "set apply-groups H\n"
        "set groups H system services dhcp-local-server group g interface irb.20\n"
        "set groups H system ports console log-out-on-disconnect\n"
    )
    job = _job(_POOL, {20: None}, base)
    assert "198.51.100." not in job.rendered
    assert _said(job, "named") == {"G": 3, "H": 1}
    assert "set groups H system ports console log-out-on-disconnect" in job.rendered.splitlines()


def test_a_pool_goes_with_the_interface_that_was_renumbered() -> None:
    """The pool is on irb.40 now, which the group cannot say, so it is
    written outside the group, and in the group it would be a second pool
    of one network."""
    base = _BASE + "set interfaces irb unit 20 description text\n"
    job = _job([*_POOL, "system services dhcp-local-server group g interface irb.20"], {20: 40}, base)
    assert _lines_of_g(job) == []
    assert "set access address-assignment pool pool_irb_40 family inet network 198.51.100.0/24" in (
        job.rendered.splitlines()
    )
    assert "irb.40" in job.rendered and "irb.20" not in job.rendered


def test_every_line_of_a_route_that_went_goes() -> None:
    route = "routing-options static route 192.0.2.0/24"
    job = _job([f"{route} next-hop irb.20", f"{route} preference 7"], {20: None})
    assert "192.0.2.0/24" not in job.rendered


def test_two_vlans_that_swap_their_ids() -> None:
    """Both numbers and both interfaces are in the config still."""
    job = _job([
        "vlans users vlan-id 20", "vlans other vlan-id 50",
        "protocols ospf area 0.0.0.0 interface irb.20",
    ], {20: 50, 50: 20})
    assert _lines_of_g(job) == []
    assert "set vlans users vlan-id 50" in job.rendered.splitlines()
    assert "set vlans other vlan-id 20" in job.rendered.splitlines()


def test_a_second_name_of_the_vlan_goes_with_it() -> None:
    lines = ["vlans again vlan-id 20", "vlans again description text", f"{_PORT} vlan members again"]
    assert _lines_of_g(_job(lines, {20: None})) == []


#: VLAN 20's interface in one routing instance, VLAN 50's in another.
_TWO_TABLES = _BASE + """\
set routing-instances A instance-type virtual-router
set routing-instances A interface irb.20
set routing-instances B instance-type virtual-router
set routing-instances B interface irb.50
"""
_ROUTE = "routing-options static route 198.51.100.0/24"
_IN_A = [f"routing-instances A {_ROUTE} next-hop irb.20", f"routing-instances A {_ROUTE} preference 7"]


@pytest.mark.parametrize("others", [
    [f"routing-instances B {_ROUTE} next-hop 203.0.113.9", f"routing-instances B {_ROUTE} preference 8"],
    [f"{_ROUTE} next-hop 203.0.113.9", f"{_ROUTE} preference 9"],
    ["routing-options rib inet.0 static route 198.51.100.0/24 next-hop 203.0.113.9"],
    # Of a route the tree has not: it states no next hop here.
    [f"routing-instances B {_ROUTE} preference 8"],
    [f"{_ROUTE} preference 9"],
])
def test_a_route_that_went_is_of_one_table(others: list[str]) -> None:
    """Both ways: the other table's lines stand, and none of A's is left
    as a route with no next hop."""
    assert _lines_of_g(_job([*_IN_A, *others], {20: None}, _TWO_TABLES)) == others


def test_a_route_with_another_next_hop_keeps_its_lines() -> None:
    stands = [f"routing-instances A {_ROUTE} qualified-next-hop 203.0.113.9", _IN_A[1]]
    lines = [f"routing-instances A {_ROUTE} qualified-next-hop irb.20 preference 5", *stands]
    assert _lines_of_g(_job(lines, {20: None}, _TWO_TABLES)) == stands


def test_a_pool_of_another_instance_stands() -> None:
    def pool(instance: str, unit: int) -> list[str]:
        return [
            f"routing-instances {instance} access address-assignment pool P family inet network 198.51.100.0/24",
            f"routing-instances {instance} system services dhcp-local-server group g interface irb.{unit}",
        ]
    main = ["access address-assignment pool P family inet network 198.51.100.0/24"]
    lines = [*pool("B", 50), *main, "system services dhcp-local-server group g interface irb.50"]
    assert _lines_of_g(_job([*pool("A", 20)[1:], *lines], {20: None}, _TWO_TABLES)) == lines


def test_a_group_with_no_line_left_is_named_by_no_other() -> None:
    """H is all of VLAN 20, so it is not written: neither is a line that
    applies it below the top, nor K, which has only such a line."""
    base = _BASE + (
        "set apply-groups H\nset groups H vlans users vlan-id 20\n"
        "set apply-groups K\nset groups K protocols apply-groups H\n"
    )
    lines = [
        "vlans apply-groups H", "protocols lldp apply-groups-except H",
        "interfaces apply-groups K", "protocols lldp interface all",
    ]
    job = _job(lines, {20: 40}, base)
    assert _lines_of_g(job) == ["protocols lldp interface all"]
    assert _said(job, "named") == {"G": 3, "H": 1, "K": 1}
    assert not re.search(r"apply-groups(-except)? [HK]\b", job.rendered)


def test_a_filter_on_the_moved_interface_is_still_named() -> None:
    """The line goes, and no output has the filter: the job names it and
    the group."""
    job = _job(["interfaces irb unit 20 family inet filter input ADMINS"], {20: 40})
    assert _lines_of_g(job) == []
    assert _said(job, "named") == {"G": 1}
    (row,) = [r for r in job.dropped_tier3_sections if "ADMINS" in r]
    assert row.startswith("filter in use: family inet filter input ADMINS, on interface irb.20")


def test_a_group_left_with_no_line_is_not_applied() -> None:
    base = _BASE + "set apply-groups H\nset groups H vlans users vlan-id 20\n"
    lines = _job([], {20: 40}, base).rendered.splitlines()
    assert "set apply-groups H" not in lines
    assert "set apply-groups G" in lines


def test_every_line_is_in_the_output_or_counted() -> None:
    """All of them together; the count is held to the lines in ``_job``."""
    job = _job([*_BY_ITS_NUMBER, *_BY_ITS_INTERFACE, *_BY_ITS_NAME, *_OF_NO_MOVED_VLAN], {20: None})
    assert _lines_of_g(job) == _OF_NO_MOVED_VLAN


def test_the_warnings_are_bounded() -> None:
    base = _BASE + "".join(
        f"set apply-groups N{n}\nset groups N{n} vlans users vlan-id 20\n" for n in range(60)
    )
    junos = get_codec("juniper_junos")
    job = run_plan_with_checked_names(junos, junos, base, port_rename_map={}, vlan_rename_map={20: 40})
    assert sum("apply-group" in w for w in job.warnings) == 21
    assert any("40 more apply-group(s)" in w for w in job.warnings)


@pytest.mark.parametrize("line", ["vlans apply-groups H", "vlans apply-groups-except H"])
def test_with_no_map_no_line_names_a_group_that_is_not_written(line: str) -> None:
    """A group applied only below the top is given to its level as the
    parser reads it, and its body is not kept."""
    base = _BASE + "set groups H <*> description text\nset vlans apply-groups H\n"
    junos = get_codec("juniper_junos")
    text = base + f"set groups G {line}\n"
    job = run_plan_with_checked_names(junos, junos, text, port_rename_map={})
    assert _of_groups(job.rendered) == _of_groups(_BASE)
    assert any(line.rsplit(" ", 1)[0] in row for row in job.dropped_tier3_sections)
