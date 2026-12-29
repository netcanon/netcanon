"""Onto NX-OS the management port goes in VRF ``management``.

By Cisco's guide ``mgmt0`` can be in no other VRF.  Up to 0.9.0 it was
written in the source's (``MGMT``, ``Mgmt-vrf``), with that VRF's static
routes, which the switch does not take as they stand.  Where the port is
all there is in its VRF, the port and the routes are written in
``management`` and a comment line says so; where the VRF holds anything
else, or the source has a ``management`` beside it, nothing moves and the
line asks the reader to do it.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import get_args

import pytest
from pydantic import BaseModel

from netcanon.migration.canonical import intent as model
from netcanon.migration.canonical.intent import (
    CanonicalEvpnType5Route,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalRoutingInstance,
    CanonicalStaticRoute,
)
from netcanon.migration.codecs.aruba_aoscx.render import _MANAGEMENT_VRFS as AOSCX
from netcanon.migration.codecs.cisco_nxos.render import _MANAGEMENT_VRFS as NXOS
from netcanon.migration.codecs.cisco_nxos.render import render_intent
from netcanon.migration.codecs.dell_os10.render import _MANAGEMENT_VRFS as OS10
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

ADDRESS = "192.0.2.5"
_MOVED = (
    "the source has the port in VRF {}; the port and the static routes of that VRF are "
    "written in management, the VRF NX-OS has for it"
)
_STAYS = (
    "NX-OS has a VRF of its own for the management port, management, and by Cisco's guide "
    "takes the port in no other -- put the port and any routes of VRF {} there"
)


def _eos(vrf: str, *more: str, head: str = "") -> str:
    return (
        f"hostname s1\n!\nvrf instance {vrf}\n{head}!\ninterface Management1\n   vrf {vrf}\n"
        f"   ip address {ADDRESS}/24\n!\n" + "".join(f"{part}\n!\n" for part in more)
    )


def _iosxe(vrf: str, *more: str, head: str = "") -> str:
    return (
        f"hostname s1\n!\nvrf definition {vrf}\n{head} !\n address-family ipv4\n"
        f" exit-address-family\n!\ninterface GigabitEthernet0/0\n vrf forwarding {vrf}\n"
        f" ip address {ADDRESS} 255.255.255.0\n!\n" + "".join(f"{part}\n!\n" for part in more)
        + "end\n"
    )


def _iosxr(vrf: str, *more: str) -> str:
    return (
        f"hostname s1\n!\nvrf {vrf}\n!\ninterface MgmtEth0/RP0/CPU0/0\n vrf {vrf}\n"
        f" ipv4 address {ADDRESS} 255.255.255.0\n!\n" + "".join(f"{part}\n!\n" for part in more)
    )


def _junos(vrf: str, *more: str) -> str:
    return "".join(f"set {line}\n" for line in (
        "system host-name s1",
        f"routing-instances {vrf} instance-type virtual-router",
        f"routing-instances {vrf} interface fxp0.0",
        f"interfaces fxp0 unit 0 family inet address {ADDRESS}/24", *more,
    ))


def _job(source: str, text: str, target: str = "cisco_nxos") -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _said(job: MigrationJob) -> list[str]:
    """The comment lines about the management port's VRF."""
    return [
        line.strip().removeprefix("! review: ") for line in (job.rendered or "").splitlines()
        if "review: the source has the port in VRF" in line
        or "of its own for the management port" in line
    ]


def _stanza(text: str, header: str) -> list[str]:
    """The lines of the stanza under *header*, which is there once."""
    lines = text.splitlines()
    assert lines.count(header) == 1, header
    held = []
    for line in lines[lines.index(header) + 1:]:
        if not line.startswith(" "):
            break
        held.append(line.strip())
    return held


# ---------------------------------------------------------------------------
# It moves
# ---------------------------------------------------------------------------

#: By source: a config with two static routes in the port's VRF.
WITH_ROUTES: dict[str, Callable[[str], str]] = {
    "arista_eos": lambda vrf: _eos(
        vrf, f"ip route vrf {vrf} 0.0.0.0/0 192.0.2.1",
        f"ip route vrf {vrf} 198.51.100.0/24 192.0.2.2",
    ),
    "cisco_iosxe_cli": lambda vrf: _iosxe(
        vrf, f"ip route vrf {vrf} 0.0.0.0 0.0.0.0 192.0.2.1",
        f"ip route vrf {vrf} 198.51.100.0 255.255.255.0 192.0.2.2",
    ),
    "cisco_iosxr": lambda vrf: _iosxr(
        vrf, f"router static\n vrf {vrf}\n  address-family ipv4 unicast\n"
        "   0.0.0.0/0 192.0.2.1\n   198.51.100.0/24 192.0.2.2\n  !\n !",
    ),
    "juniper_junos": lambda vrf: _junos(
        vrf, f"routing-instances {vrf} routing-options static route 0.0.0.0/0 next-hop 192.0.2.1",
        f"routing-instances {vrf} routing-options static route 198.51.100.0/24 next-hop 192.0.2.2",
    ),
}


@pytest.mark.parametrize("source, vrf", [
    ("arista_eos", "MGMT"), ("arista_eos", "mgmt"), ("arista_eos", "Management"),
    ("cisco_iosxe_cli", "Mgmt-vrf"), ("cisco_iosxe_cli", "Mgmt-intf"),
    ("cisco_iosxr", "MGMT"), ("juniper_junos", "OOB"),
])
def test_the_port_and_its_routes_are_in_management(source: str, vrf: str) -> None:
    job = _job(source, WITH_ROUTES[source](vrf))
    assert job.rendered is not None
    assert _stanza(job.rendered, "vrf context management") == [
        "ip route 0.0.0.0/0 192.0.2.1", "ip route 198.51.100.0/24 192.0.2.2",
    ]
    said = _MOVED.format(vrf)
    port = _stanza(job.rendered, "interface mgmt0")
    assert port[port.index(f"! review: {said}") + 1] == "vrf member management"
    assert port.index("vrf member management") < port.index(f"ip address {ADDRESS}/24")
    # The old name is in the line that says so and nowhere else.
    assert [line for line in job.rendered.splitlines() if re.search(rf"\b{vrf}\b", line)] == [
        f"  ! review: {said}",
    ]
    assert f"Review: interface mgmt0 -- {said}." in job.warnings
    assert job.status.value == "partial"


def test_the_line_alone_holds_the_job() -> None:
    assert _job("arista_eos", _eos("management")).status.value == "completed"
    job = _job("arista_eos", _eos("MGMT"))
    assert _said(job) == [_MOVED.format("MGMT")] and job.status.value == "partial"


def test_a_description_is_written_with_it() -> None:
    job = _job("arista_eos", _eos("MGMT", head="   description out of band\n"))
    assert job.rendered is not None
    assert _stanza(job.rendered, "vrf context management") == ["description out of band"]
    assert _said(job) == [_MOVED.format("MGMT")]


def test_a_vrf_no_line_declares_moves_too() -> None:
    text = _eos("MGMT", "ip route vrf MGMT 0.0.0.0/0 192.0.2.1").replace("vrf instance MGMT\n!\n", "")
    job = _job("arista_eos", text)
    assert job.rendered is not None
    assert _stanza(job.rendered, "vrf context management") == ["ip route 0.0.0.0/0 192.0.2.1"]


@pytest.mark.parametrize("route, written", [
    ("ip route vrf MGMT 198.51.100.0/24 Null0", "ip route 198.51.100.0/24 Null0"),
    ("ipv6 route vrf MGMT 2001:db8::/32 2001:db8:1::1", "ipv6 route 2001:db8::/32 2001:db8:1::1"),
])
def test_a_route_of_another_kind_goes_with_it(route: str, written: str) -> None:
    job = _job("arista_eos", _eos("MGMT", route))
    assert job.rendered is not None
    assert _stanza(job.rendered, "vrf context management") == [written]


def test_every_other_vrf_and_route_is_left_alone() -> None:
    job = _job("arista_eos", _eos(
        "MGMT", "vrf instance BLUE", "interface Ethernet1\n   no switchport\n   vrf BLUE\n"
        "   ip address 203.0.113.1/24", "ip route vrf BLUE 0.0.0.0/0 203.0.113.9",
        "ip route 0.0.0.0/0 198.51.100.9",
    ))
    assert job.rendered is not None
    assert _stanza(job.rendered, "vrf context management") == []
    assert _stanza(job.rendered, "vrf context BLUE") == ["ip route 0.0.0.0/0 203.0.113.9"]
    assert "vrf member BLUE" in _stanza(job.rendered, "interface Ethernet0/1")
    assert "ip route 0.0.0.0/0 198.51.100.9" in job.rendered.splitlines()


# ---------------------------------------------------------------------------
# It stays
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("more, head", [
    # Another interface is in it.
    ("interface Ethernet1\n   no switchport\n   vrf MGMT\n   ip address 203.0.113.1/24", ""),
    ("interface Loopback0\n   vrf MGMT\n   ip address 203.0.113.1/32", ""),
    # It is a VRF of an EVPN or an MPLS network.
    ("router bgp 65001\n   vrf MGMT\n      rd 65001:1", ""),
    ("router bgp 65001\n   vrf MGMT\n      route-target import evpn 65001:1", ""),
    ("router bgp 65001\n   vrf MGMT\n      route-target export evpn 65001:1", ""),
    ("interface Vxlan1\n   vxlan vrf MGMT vni 50001", ""),
    # The source has a VRF ``management`` beside it.
    ("vrf instance management", ""), ("vrf instance Management", ""),
    ("interface Ethernet1\n   no switchport\n   vrf management\n   ip address 203.0.113.1/24", ""),
    ("ip route vrf management 0.0.0.0/0 203.0.113.9", ""),
    # A VRF that differs in the letter case alone.
    ("vrf instance mgmt", ""),
    # A route joins it to another VRF.
    ("ip route 198.51.100.0/24 Management1 192.0.2.1", ""),
    ("ip route vrf BLUE 198.51.100.0/24 Management1 192.0.2.1", ""),
    ("ip route vrf MGMT 198.51.100.0/24 Ethernet1 203.0.113.9", ""),
])
def test_a_vrf_that_holds_more_stays(more: str, head: str) -> None:
    job = _job("arista_eos", _eos("MGMT", more, head=head))
    assert _said(job) == [_STAYS.format("MGMT")]
    assert job.rendered is not None
    assert "vrf member MGMT" in _stanza(job.rendered, "interface mgmt0")
    assert "vrf context MGMT" in job.rendered.splitlines()
    assert job.status.value == "partial"


def test_the_ports_of_two_members_of_a_stack_stay() -> None:
    """Both are ``mgmt0``: which of the two the VRF is for is not known."""
    job = _job("arista_eos", _eos(
        "MGMT", "interface Management2\n   vrf MGMT\n   ip address 192.0.2.6/24",
    ))
    assert job.fused_ports == {"mgmt0": ["Management1", "Management2"]}
    assert _said(job) == [_STAYS.format("MGMT")]
    assert "vrf context MGMT" in (job.rendered or "").splitlines()


def _tree(**more: list) -> CanonicalIntent:
    made: dict = {
        "interfaces": [CanonicalInterface(name="mgmt0", vrf="MGMT", dhcp_client=True)],
        "routing_instances": [CanonicalRoutingInstance(name="MGMT")],
    }
    for name, records in more.items():
        made[name] = [*made.get(name, []), *records]
    return CanonicalIntent(source_vendor="arista_eos", **made)


@pytest.mark.parametrize("more", [
    {"evpn_type5_routes": [CanonicalEvpnType5Route(vrf="MGMT", prefix="10.1.0.0/16")]},
    {"evpn_type5_routes": [CanonicalEvpnType5Route(vrf="management", prefix="10.1.0.0/16")]},
    # The port of each of two members of a stack.
    {"interfaces": [CanonicalInterface(name="mgmt0", vrf="MGMT")]},
    {"interfaces": [CanonicalInterface(name="mgmt0", vrf="OOB")]},
    {"interfaces": [CanonicalInterface(name="mgmt0")]},
    # An instance of the name that is no VRF.
    {"routing_instances": [CanonicalRoutingInstance(name="MGMT", instance_type="mac-vrf")]},
    {"routing_instances": [CanonicalRoutingInstance(name="MGMT", l3_vni=0)]},
])
def test_a_tree_that_holds_more_stays(more: dict[str, list]) -> None:
    assert NXOS.moved(_tree())[1] == "MGMT"
    tree = _tree(**more)
    given, moved_from = NXOS.moved(tree)
    assert moved_from == "" and given is tree


@pytest.mark.parametrize("states, said", [
    ({}, ""),
    ({"dhcp_client": True}, "MGMT"),
    ({"dhcp_client_v6": "slaac"}, "MGMT"),
    ({"ipv4_addresses": [CanonicalIPv4Address(ip=ADDRESS, prefix_length=24)]}, "MGMT"),
    ({"ipv6_addresses": [CanonicalIPv6Address(ip="2001:db8::5", prefix_length=64)]}, "MGMT"),
])
def test_an_idle_port_moves_with_nothing_said(states: dict, said: str) -> None:
    tree = CanonicalIntent(
        source_vendor="arista_eos",
        interfaces=[CanonicalInterface(name="mgmt0", vrf="MGMT", **states)],
        routing_instances=[CanonicalRoutingInstance(name="MGMT")],
    )
    given, moved_from = NXOS.moved(tree)
    assert (given.interfaces[0].vrf, moved_from) == ("management", said)


@pytest.mark.parametrize("vrf, said", [("MGMT", "MGMT"), ("OTHER", "")])
def test_a_route_of_its_vrf_is_enough_to_say_it(vrf: str, said: str) -> None:
    tree = CanonicalIntent(
        source_vendor="arista_eos",
        interfaces=[CanonicalInterface(name="mgmt0", vrf="MGMT")],
        routing_instances=[CanonicalRoutingInstance(name="MGMT")],
        static_routes=[CanonicalStaticRoute(
            destination="0.0.0.0/0", gateway="192.0.2.1", vrf=vrf,
        )],
    )
    assert NXOS.moved(tree)[1] == said


@pytest.mark.parametrize("vrf", ["", "management"])
def test_a_port_in_no_vrf_or_in_its_own_is_left_there(vrf: str) -> None:
    tree = CanonicalIntent(interfaces=[CanonicalInterface(name="mgmt0", vrf=vrf)])
    given, moved_from = NXOS.moved(tree)
    assert moved_from == "" and given is tree


def test_a_next_hop_in_another_vrf_is_a_row_of_the_job() -> None:
    """The tree has no form for a route from one VRF into another, so
    such a route cannot keep the port where it is: each parser says that
    it left it out."""
    for source, text in {
        "arista_eos": _eos("MGMT", "ip route 198.51.100.0/24 egress-vrf MGMT 192.0.2.1"),
        "cisco_iosxe_cli": _iosxe(
            "Mgmt-vrf", "ip route vrf Mgmt-vrf 198.51.100.0 255.255.255.0 203.0.113.1 global",
        ),
        "cisco_iosxr": _iosxr(
            "MGMT", "router static\n address-family ipv4 unicast\n"
            "  198.51.100.0/24 vrf MGMT 192.0.2.1\n !",
        ),
        "juniper_junos": _junos(
            "MGMT", "routing-options static route 198.51.100.0/24 next-table MGMT.inet.0",
        ),
    }.items():
        job = _job(source, text)
        assert [r for r in job.dropped_tier3_sections if "next hop is in another VRF" in r], source
        assert len(_said(job)) == 1 and "198.51.100.0" not in (job.rendered or ""), source


# ---------------------------------------------------------------------------
# Who moves it, and what it reads
# ---------------------------------------------------------------------------


def test_the_tree_it_is_given_is_not_changed() -> None:
    tree = _tree(static_routes=[
        CanonicalStaticRoute(destination="0.0.0.0/0", gateway="192.0.2.1", vrf="MGMT"),
    ])
    before = tree.model_dump_json()
    assert "vrf member management" in render_intent(tree)
    assert tree.model_dump_json() == before


def test_a_config_of_the_platform_itself_is_written_as_it_stands() -> None:
    text = (
        f"hostname s1\nvrf context MGMT\ninterface mgmt0\n  vrf member MGMT\n"
        f"  ip address {ADDRESS}/24\n"
    )
    job = _job("cisco_nxos", text)
    assert job.rendered is not None and job.status.value == "completed"
    assert "vrf member MGMT" in _stanza(job.rendered, "interface mgmt0")


def test_nx_os_alone_moves_it() -> None:
    """No page or config shows how Dell OS10 and AOS-CX write the port in
    their own VRF, so there the line stays."""
    assert (NXOS.moves, OS10.moves, AOSCX.moves) == (True, False, False)
    for platform, port in ((OS10, "mgmt1/1/1"), (AOSCX, "mgmt")):
        tree = CanonicalIntent(interfaces=[CanonicalInterface(name=port, vrf="MGMT")])
        assert platform.is_the_port(port) and platform.moved(tree) == (tree, "")
    for target in ("dell_os10", "aruba_aoscx"):
        [said] = _said(_job("arista_eos", WITH_ROUTES["arista_eos"]("MGMT"), target))
        assert said.endswith("put the port and any routes of VRF MGMT there")


def test_every_place_that_names_a_vrf_is_read() -> None:
    """A new field that names a VRF, or that a routing instance has, is a
    thing the move has to know of."""
    records = [
        cls for cls in vars(model).values()
        if isinstance(cls, type) and issubclass(cls, BaseModel)
    ]
    assert {
        f"{cls.__name__}.{name}" for cls in records for name, field in cls.model_fields.items()
        if "vrf" in name.lower() or CanonicalRoutingInstance in get_args(field.annotation)
    } == {
        "CanonicalInterface.vrf", "CanonicalStaticRoute.vrf", "CanonicalEvpnType5Route.vrf",
        "CanonicalIntent.routing_instances",
    }
    assert set(CanonicalRoutingInstance.model_fields) == {
        "name", "instance_type", "route_distinguisher", "rt_imports", "rt_exports",
        "description", "l3_vni",
    }
