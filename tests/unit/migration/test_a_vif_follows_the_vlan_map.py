"""A VLAN map takes a VyOS ``vif`` with its VLAN.

On VyOS a sub-interface has no tag apart from its number: ``ethernet eth1
{ vif 20 { ... } }`` is ``eth1.20`` and carries VLAN 20.  The VLAN map
moved the tag of the tree and left the name, so VLAN 20 renumbered 99 came
out as ``vif 20`` under a review line, and VLAN 99 was nowhere.  The name
now goes with the tag (``translate_vlan_ids``, ``named_by_tag``), and what
refers to it follows.

What each output must hold is typed by hand, as the addresses of each
vif: a count of vifs would not tell a swap from nothing done.  The output
is read as text, by a reader typed here, and with the VyOS parser.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.models.port_inventory import Inventory, InventoryMember, PhysicalPort
from netcanon.services.migration_pipeline import run_plan_with_checked_names, run_plan_with_models

_PORT = "GigabitEthernet0/0/1"
_A, _B = "192.0.2.1/24", "198.51.100.1/24"


def _unit(number: int, tag: str, address: str, *lines: str) -> str:
    return (
        f"interface {_PORT}.{number}\n encapsulation dot1Q {tag}\n"
        + "".join(f" {line}\n" for line in lines)
        + f" ip address {address.partition('/')[0]} 255.255.255.0\n!\n"
    )


def _iosxe(*units: str, tail: str = "") -> str:
    return (
        "hostname r1\n!\nvrf definition RED\n address-family ipv4\n!\n"
        f"interface {_PORT}\n no shutdown\n!\n" + "".join(units) + tail + "end\n"
    )


_TWO = _iosxe(_unit(20, "20", _A), _unit(30, "30", _B))


def _run(
    text: str, vlans: dict[int, int | None], ports: dict[str, str | None] | None = None,
    source: str = "cisco_iosxe_cli",
) -> MigrationJob:
    job = run_plan_with_checked_names(
        get_codec(source), get_codec("vyos"), text,
        port_rename_map=ports or {}, vlan_rename_map=vlans,
    )
    assert job.rendered, job.error
    return job


def _vifs(text: str) -> dict[str, list[str]]:
    """``{"eth1.20": [addresses]}``, each vif block of *text* by its
    parent block and its number.  Read by braces."""
    found: dict[str, list[str]] = {}
    path: list[str] = []
    for line in (raw.strip() for raw in text.splitlines()):
        if line.endswith("{"):
            path.append(line[:-1].strip())
            continue
        if line == "}":
            path.pop()
            continue
        if len(path) == 3 and path[0] == "interfaces" and path[2].startswith("vif "):
            name = f"{path[1].split()[1]}.{path[2].split()[1]}"
            found.setdefault(name, [])
            if line.startswith("address "):
                found[name].append(line.split()[1].strip('"'))
    return found


def _read_back(text: str) -> dict[str, tuple[int | None, list[str]]]:
    """The same with the VyOS parser: each sub-interface with an address
    to its tag and its addresses."""
    return {
        i.name: (i.dot1q_vlan, [f"{a.ip}/{a.prefix_length}" for a in i.ipv4_addresses])
        for i in get_codec("vyos").parse(text).interfaces
        if "." in i.name
    }


def _holds(job: MigrationJob, expected: dict[str, list[str]]) -> None:
    assert _vifs(job.rendered) == expected
    assert _read_back(job.rendered) == {
        name: (int(name.rpartition(".")[2]), held) for name, held in expected.items()
    }


@pytest.mark.parametrize(("vlans", "expected"), [
    ({20: 99}, {"eth1.30": [_B], "eth1.99": [_A]}),
    # Two that swap, and a chain, are no merge.
    ({20: 30, 30: 20}, {"eth1.20": [_B], "eth1.30": [_A]}),
    ({20: 30, 30: 40}, {"eth1.30": [_A], "eth1.40": [_B]}),
    ({30: 40, 20: 30}, {"eth1.30": [_A], "eth1.40": [_B]}),
    # Two that end on one tag are one vif, with both addresses.
    ({20: 30}, {"eth1.30": [_B, _A]}),
    ({20: 50, 30: 50}, {"eth1.50": [_A, _B]}),
    # Told apart by the tag each had, not by the names of the moment.
    ({20: 30, 30: 50}, {"eth1.30": [_A], "eth1.50": [_B]}),
    # A map of another VLAN moves neither.
    ({500: 501}, {"eth1.20": [_A], "eth1.30": [_B]}),
], ids=[
    "rename", "swap", "chain", "chain, listed last first", "merge", "merge on a new tag",
    "one takes the other's place", "neither",
])
def test_each_address_is_on_the_vif_of_its_vlan(
    vlans: dict[int, int | None], expected: dict[str, list[str]],
) -> None:
    job = _run(_TWO, vlans)
    _holds(job, expected)
    assert job.status == MigrationJobStatus.completed, job.error
    assert "review" not in job.rendered
    assert not job.fused_ports


def test_a_rename_is_said() -> None:
    assert (
        "vlan_rename: sub-interface renamed 'eth1.20'->'eth1.99' to track the VLAN 20->99 rename"
    ) in _run(_TWO, {20: 99}).warnings


def test_the_unit_need_not_be_numbered_as_its_tag_in_the_source() -> None:
    job = _run(_iosxe(_unit(7, "20", _A), _unit(20, "30", _B)), {20: 99})
    _holds(job, {"eth1.30": [_B], "eth1.99": [_A]})


def test_a_tag_moves_on_every_port_and_merges_on_none() -> None:
    """A tag is its port's: two ports with VLAN 20 and VLAN 30 are no
    merge, and a bond's unit goes as a port's does."""
    text = (
        "interfaces {\n    ethernet eth1 {\n        vif 20 {\n            address 192.0.2.1/24\n        }\n    }\n"
        "    ethernet eth2 {\n        vif 30 {\n            address 198.51.100.1/24\n        }\n    }\n"
        "    bonding bond0 {\n        member {\n            interface eth3\n        }\n"
        "        vif 20 {\n            address 203.0.113.1/24\n        }\n    }\n}\n"
        "system {\n    host-name r1\n}\n"
    )
    job = _run(text, {20: 30}, source="vyos")
    _holds(job, {"bond0.30": ["203.0.113.1/24"], "eth1.30": [_A], "eth2.30": [_B]})
    assert job.status == MigrationJobStatus.completed, job.error


# --- two on one tag ----------------------------------------------------------


@pytest.mark.parametrize(("lines", "words", "status"), [
    ((" description one", " description two"), "the description", "completed"),
    ((" mtu 1400", " mtu 1300"), "MTU 1400", "completed"),
    ((" ip mtu 1400", " ip mtu 1300"), "IP MTU 1400", "completed"),
    ((" vrrp 5 ip 192.0.2.7", " vrrp 5 ip 198.51.100.7"), "VRRP group 5", "partial"),
    ((" shutdown", ""), "that it is shut down", "partial"),
], ids=["description", "mtu", "ip mtu", "vrrp group", "shutdown"])
def test_a_merge_says_what_was_lost(lines: tuple[str, str], words: str, status: str) -> None:
    """The sub-interface that has the tag already keeps its settings.
    What its hosts reach it by, or that it was out of service, holds the
    job."""
    moved, stays = (line.strip() for line in lines)
    text = _iosxe(
        _unit(20, "20", _A, *filter(None, [moved])), _unit(30, "30", _B, *filter(None, [stays])),
    )
    job = _run(text, {20: 30})
    _holds(job, {"eth1.30": [_B, _A]})
    assert [w for w in job.warnings if "merged" in w] == [
        "vlan_rename: sub-interface 'eth1.20' merged into existing 'eth1.30' "
        f"(VLAN 20->30 rename); not carried over from it: {words}"
    ]
    assert job.status.value == status


@pytest.mark.parametrize("red", [20, 30])
def test_two_in_different_routing_tables_are_not_merged(red: int) -> None:
    """Merged, the networks of one would be in the other's routing table.
    The one the map moves is left out with its route, a row names both,
    and the job is ``partial``."""
    vrf = "vrf forwarding RED"
    text = _iosxe(
        _unit(20, "20", _A, *[vrf] * (red == 20)), _unit(30, "30", _B, *[vrf] * (red == 30)),
        tail=(
            f"ip route {'vrf RED ' * (red == 20)}203.0.113.0 255.255.255.0 {_PORT}.20 192.0.2.9\n!\n"
        ),
    )
    job = _run(text, {20: 30})
    _holds(job, {"eth1.30": [_B]})
    left, stays = ("VRF RED", "the global table") if red == 20 else ("the global table", "VRF RED")
    assert job.dropped_tier3_sections == [
        f"vlan 20->30: sub-interface eth1.20 ({left}) is left out with its addresses -- "
        f"eth1.30 ({stays}) has VLAN 30 on that port, where a VLAN is one interface, "
        f"and the two are in different routing tables; the job is partial for this"
    ]
    assert job.status == MigrationJobStatus.partial
    assert "1 interface(s) are left out" in job.error
    assert "203.0.113.0/24" not in job.rendered
    assert (
        "vlan_rename: 1 static route(s) that named a dropped interface were "
        "removed with it: 203.0.113.0/24"
    ) in job.warnings


def test_two_in_one_vrf_are_merged() -> None:
    vrf = "vrf forwarding RED"
    job = _run(_iosxe(_unit(20, "20", _A, vrf), _unit(30, "30", _B, vrf)), {20: 30})
    _holds(job, {"eth1.30": [_B, _A]})
    assert not job.dropped_tier3_sections


# --- what refers to it -------------------------------------------------------


def test_a_static_route_follows() -> None:
    text = _iosxe(
        _unit(20, "20", _A), _unit(30, "30", _B),
        tail=f"ip route 203.0.113.0 255.255.255.0 {_PORT}.20\n!\n",
    )
    for vlans, on in (({20: 99}, "eth1.99"), ({20: 30}, "eth1.30"), ({20: 30, 30: 20}, "eth1.30")):
        job = _run(text, vlans)
        assert re.findall(r"^\s*interface (\S+)", job.rendered, re.MULTILINE) == [on]


def test_a_vxlan_source_follows() -> None:
    text = (
        "interfaces {\n    ethernet eth1 {\n        vif 20 {\n            address 192.0.2.1/24\n        }\n    }\n"
        "    vxlan vxlan100 {\n        vni 100\n        source-interface eth1.20\n        port 4789\n    }\n}\n"
        "system {\n    host-name r1\n}\n"
    )
    job = _run(text, {20: 99}, source="vyos")
    _holds(job, {"eth1.99": [_A]})
    assert re.findall(r"source-interface (\S+)", job.rendered) == ["eth1.99"]


# --- an entry of the port map -----------------------------------------------


def test_an_entry_named_by_the_old_tag_goes_with_the_map() -> None:
    """An entry is applied before the VLAN map, and moves to ``eth0`` here."""
    job = _run(_TWO, {20: 99}, {f"{_PORT}.20": "eth0.20"})
    _holds(job, {"eth0.99": [_A], "eth1.30": [_B]})
    assert job.status == MigrationJobStatus.completed, job.error


def test_an_entry_named_by_the_new_tag_stands() -> None:
    job = _run(_TWO, {20: 99}, {f"{_PORT}.20": "eth0.99"})
    _holds(job, {"eth0.99": [_A], "eth1.30": [_B]})
    assert job.status == MigrationJobStatus.completed, job.error
    assert not [w for w in job.warnings if "keeps its name" in w]


def test_an_entry_of_another_number_stands_before_the_map() -> None:
    """The output carries VLAN 77, which the map did not ask for: the
    line in the output and a warning say why."""
    job = _run(_TWO, {20: 99}, {f"{_PORT}.20": "eth0.77"})
    assert _vifs(job.rendered) == {"eth0.77": [_A], "eth1.30": [_B]}
    assert job.status == MigrationJobStatus.partial
    assert job.rendered.count("/* review:") == 1
    assert (
        "vlan_rename: sub-interface 'eth0.77' keeps its name though its VLAN is renumbered "
        "20->99: the name was not made of its tag, and an entry of the port map that gave "
        "it stands before the VLAN map"
    ) in job.warnings


def test_a_name_that_is_anothers_is_not_taken() -> None:
    """An entry gave ``eth1.99`` to the sub-interface of VLAN 30."""
    job = _run(_TWO, {20: 99}, {f"{_PORT}.30": "eth1.99"})
    assert _vifs(job.rendered) == {"eth1.20": [_A], "eth1.99": [_B]}
    assert job.status == MigrationJobStatus.partial
    assert job.rendered.count("/* review:") == 2
    assert (
        "vlan_rename: sub-interface 'eth1.20' keeps its name, since another interface is called 'eth1.99'"
    ) in job.warnings


# --- both devices declared ---------------------------------------------------


def _device(vendor: str, *names: str) -> Inventory:
    return Inventory(
        vendor=vendor, evidence="vendor-doc", port_count=len(names),
        members=[InventoryMember(rank=1, model="x")],
        ports=[
            PhysicalPort(name=name, role="access", ordinal=at, member_rank=1)
            for at, name in enumerate(names, 1)
        ],
    )


@pytest.mark.parametrize(("vlans", "expected"), [
    ({20: 99}, {"eth7.30": [_B], "eth7.99": [_A]}),
    ({20: 30}, {"eth7.30": [_B, _A]}),
    ({20: 30, 30: 20}, {"eth7.20": [_B], "eth7.30": [_A]}),
], ids=["rename", "merge", "swap"])
def test_with_both_devices_declared(
    vlans: dict[int, int | None], expected: dict[str, list[str]],
) -> None:
    """The port is paired by position, and its sub-interfaces are on it."""
    job = run_plan_with_models(
        get_codec("cisco_iosxe_cli"), get_codec("vyos"), _TWO,
        _device("cisco_iosxe", _PORT), _device("vyos", "eth7"), vlan_rename_map=vlans,
    )
    _holds(job, expected)
    assert job.status == MigrationJobStatus.completed, job.error


# --- what is left as it was --------------------------------------------------


@pytest.mark.parametrize("onto", [99, 30])
def test_two_tags_are_left_out_as_before(onto: int) -> None:
    """And are no merge with the one that has the outer tag alone."""
    job = _run(_iosxe(_unit(20, "20 second-dot1q 15", _A), _unit(30, "30", _B)), {20: onto})
    assert _vifs(job.rendered) == {"eth1.30": [_B]}
    assert f"matches two 802.1Q tags here ({onto}, then 15)" in job.rendered


@pytest.mark.parametrize("target", ["cisco_iosxe_cli", "arista_eos", "juniper_junos"])
def test_a_name_stands_where_the_tag_is_a_line_of_its_own(target: str) -> None:
    job = run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec(target), _iosxe(_unit(20, "20", _A)),
        port_rename_map={}, vlan_rename_map={20: 99},
    )
    tree = get_codec(target).parse(job.rendered)
    held = {i.name.rpartition(".")[2]: i.dot1q_vlan for i in tree.interfaces if i.ipv4_addresses}
    assert held == {"20": 99}
    assert not [w for w in job.warnings if "sub-interface renamed" in w]
