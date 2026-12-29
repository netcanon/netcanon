"""A VRF that holds the management port alone is not lost on a target that
keeps that port apart by itself.

AOS-S has no VRF and an ``oobm`` context that HPE has as a management plane
apart from the data plane.  Up to 0.9.0 a job onto it was ``partial`` for the
VRF of a management port whatever that VRF held.  The record is not counted
where the port is all there is in it, and is counted as soon as the VRF holds
one thing more, each of which AOS-S does lose.
"""
from __future__ import annotations

from typing import Any

import pytest

from netcanon.migration._routing_instances import without_vrfs_kept_apart
from netcanon.migration.canonical.intent import (
    CanonicalEvpnType5Route,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalRoutingInstance,
    CanonicalStaticRoute,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from netcanon.services.migration_validate import validate_against

pytestmark = pytest.mark.unit

AOSS = get_codec("aruba_aoss")


def _port(name: str, vrf: str, ip: str) -> CanonicalInterface:
    return CanonicalInterface(
        name=name, vrf=vrf, ipv4_addresses=[CanonicalIPv4Address(ip=ip, prefix_length=24)],
    )


def _tree(**of_the_vrf: Any) -> CanonicalIntent:
    return CanonicalIntent(
        interfaces=[_port("oobm", "MGMT", "192.0.2.5"), _port("1", "", "198.51.100.1")],
        routing_instances=[CanonicalRoutingInstance(name="MGMT", **of_the_vrf)],
    )


def _lost(tree: CanonicalIntent, target: str = "aruba_aoss") -> bool:
    report = validate_against(tree, get_codec(target), source=get_codec("arista_eos"))
    return "/routing-instances/instance" in [u.path for u in report.unsupported_paths]


def test_the_port_alone() -> None:
    tree = _tree()
    assert not _lost(tree)
    assert [ri.name for ri in tree.routing_instances] == ["MGMT"], "the tree is not changed"


@pytest.mark.parametrize("field, value", [
    ("route_distinguisher", "65000:1"),
    ("rt_imports", ["65000:1"]),
    ("rt_exports", ["65000:1"]),
    ("l3_vni", 50010),
    ("description", "out of band"),
    ("instance_type", "virtual-router"),
])
def test_a_field_of_the_vrf_counts(field: str, value: object) -> None:
    assert _lost(_tree(**{field: value}))


def test_each_field_of_a_vrf_is_among_them() -> None:
    assert set(CanonicalRoutingInstance.model_fields) == {
        "name", "route_distinguisher", "rt_imports", "rt_exports", "l3_vni",
        "description", "instance_type",
    }


def test_a_route_counts() -> None:
    tree = _tree()
    tree.static_routes = [
        CanonicalStaticRoute(destination="203.0.113.0/24", gateway="192.0.2.1", vrf="MGMT"),
    ]
    assert _lost(tree)


def test_a_route_of_another_table_does_not() -> None:
    tree = _tree()
    tree.static_routes = [
        CanonicalStaticRoute(destination="203.0.113.0/24", gateway="198.51.100.9"),
    ]
    assert not _lost(tree)


def test_a_second_interface_counts() -> None:
    tree = _tree()
    tree.interfaces[1].vrf = "MGMT"
    assert _lost(tree)


def test_a_type_5_route_counts() -> None:
    tree = _tree()
    tree.evpn_type5_routes = [CanonicalEvpnType5Route(vrf="MGMT", prefix="203.0.113.0/24")]
    assert _lost(tree)


def test_another_vrf_beside_it_counts() -> None:
    tree = _tree()
    tree.routing_instances.append(CanonicalRoutingInstance(name="BLUE"))
    assert _lost(tree)


def test_a_vrf_of_a_front_port_alone_counts() -> None:
    tree = _tree()
    tree.interfaces[0].vrf, tree.interfaces[1].vrf = "", "MGMT"
    assert _lost(tree)


def test_a_vrf_nothing_is_in_counts() -> None:
    tree = _tree()
    tree.interfaces[0].vrf = ""
    assert _lost(tree)


def test_aoss_alone_says_it() -> None:
    names = ["oobm", "mgmt", "mgmt0", "Management1", "mgmt1/1/1", "em0", "mgmt1", "opt_mgmt", "1"]
    said = {
        (target, name) for target in list_public_codecs() for name in names
        if get_codec(target).keeps_apart(name)
    }
    assert said == {("aruba_aoss", "oobm")}
    # Two more that write no VRF, and put the port in their one table.
    for target, name in (("fortigate_cli", "mgmt1"), ("opnsense", "opt_mgmt")):
        tree = _tree()
        tree.interfaces[0].name = name
        assert _lost(tree, target), target


@pytest.mark.parametrize("tree", [{"/system/hostname": "s1"}, CanonicalIntent()])
def test_a_tree_with_no_vrf_is_handed_back(tree: object) -> None:
    assert without_vrfs_kept_apart(tree, AOSS) is tree


_EOS = (
    "hostname s1\n!\nvrf instance MGMT\n!\ninterface Management1\n   vrf MGMT\n"
    "   ip address 192.0.2.5/24\n!\n"
)


@pytest.mark.parametrize("more, status", [
    ("", "completed"),
    ("ip route vrf MGMT 0.0.0.0/0 192.0.2.1\n!\n", "partial"),
])
def test_a_whole_job(more: str, status: str) -> None:
    job = run_plan_with_checked_names(
        get_codec("arista_eos"), AOSS, _EOS + more, port_rename_map={},
    )
    assert "\noobm\n   ip address 192.0.2.5/24\n" in (job.rendered or "")
    assert job.status.value == status


@pytest.mark.parametrize("entry, drops", [("5", []), (None, ["Management1"])])
def test_a_port_that_does_not_come_out_as_oobm(entry: str | None, drops: list[str]) -> None:
    """On a front port the address is in the one table of the switch, which
    the VRF kept it out of; with the port dropped nothing is kept apart."""
    job = run_plan_with_checked_names(
        get_codec("arista_eos"), AOSS, _EOS, port_rename_map={"Management1": entry},
    )
    assert "oobm" not in (job.rendered or "").split()
    assert job.port_drops == drops
    assert "/routing-instances/instance" in [u.path for u in job.validation.unsupported_paths]
    assert job.status.value == "partial"


def test_a_port_named_oobm_by_an_entry() -> None:
    job = run_plan_with_checked_names(
        get_codec("arista_eos"), AOSS, _EOS, port_rename_map={"Management1": "oobm"},
    )
    assert job.status.value == "completed"
