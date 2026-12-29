"""A VRF the output puts a port or a route in is declared in the output.

A part of a config has the port or the route and not the VRF's own
stanza, and OS10 states a route of its management VRF with no line that
makes the VRF.  Every example of the vendors makes the VRF first.  Up to
0.9.0 only the IOS-XE CLI and Junos outputs declared such a VRF: on EOS,
IOS XR, OS10 and AOS-CX a port or a route was put in a VRF the output did
not make, on NX-OS and VyOS a port, in jobs that said ``completed``.

What the devices do with such a line is not established here: no page
found says it.  The declaration is written because a VRF declared once
too often is one with nothing in it.

Each output is read as text, by the declaration each platform prints,
typed here.
"""

from __future__ import annotations

import pytest

from netcanon.migration._routing_instances import (
    vrfs_with_no_record,
    with_each_vrf_declared,
)
from netcanon.migration.canonical.intent import (
    CanonicalEvpnType5Route,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalRoutingInstance,
    CanonicalStaticRoute,
)
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

#: The line that makes VRF ``<name>``, stripped, in each platform's config.
_DECLARES = {
    "arista_eos": "vrf instance {}",
    "aruba_aoscx": "vrf {}",
    "cisco_iosxe_cli": "vrf definition {}",
    "cisco_iosxr": "vrf {}",
    "cisco_nxos": "vrf context {}",
    "dell_os10": "ip vrf {}",
    "vyos": "name {} {{",
}

#: Targets whose output has the port of a sub-interface of two 802.1Q
#: tags; what each makes of the tags is not asked here.
_WRITES_THE_PORT = ("arista_eos", "cisco_iosxe_cli", "cisco_iosxr", "dell_os10")

_PORT = """interface GigabitEthernet1/0/1
 no switchport
 vrf forwarding RED
 ip address 192.0.2.1 255.255.255.0
!
"""
_ROUTE = "ip route vrf BLUE 198.51.100.0 255.255.255.0 192.0.2.9\n!\n"
_TWO_TAGS = """interface GigabitEthernet1/0/2.30
 encapsulation dot1Q 20 second-dot1q 30
 vrf forwarding GREEN
 ip address 203.0.113.1 255.255.255.0
!
"""


def _job(*parts, target, source="cisco_iosxe_cli"):
    text = "hostname a\n!\n" + "".join(parts) + "end\n"
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _declared(job, target, name):
    """How often the output has the line that makes the VRF.  On IOS XR
    and AOS-CX the same words stand indented under a port or a route, so
    a line at the margin is asked for there."""
    line = _DECLARES[target].format(name)
    return sum(
        (text.strip() if target == "vyos" else text) == line
        for text in job.rendered.splitlines()
    )


@pytest.mark.parametrize("target", _DECLARES)
class TestTheOutputMakesTheVrf:
    def test_of_a_port(self, target):
        job = _job(_PORT, target=target)
        assert job.status.value == "completed"
        assert _declared(job, target, "RED") == 1

    def test_of_a_route(self, target):
        job = _job(_ROUTE, target=target)
        assert _declared(job, target, "BLUE") == 1

    def test_of_a_port_and_a_route_each_once(self, target):
        job = _job(_PORT, _ROUTE, _ROUTE.replace("BLUE", "RED"), target=target)
        assert [_declared(job, target, name) for name in ("RED", "BLUE")] == [1, 1]

    def test_one_the_source_declares_is_not_made_twice(self, target):
        job = _job("vrf definition RED\n!\n", _PORT, target=target)
        assert _declared(job, target, "RED") == 1

    def test_the_target_reads_it_back(self, target):
        codec = get_codec(target)
        tree = codec.parse(_job(_PORT, _ROUTE, target=target).rendered)
        assert {"RED", "BLUE"} <= {ri.name for ri in tree.routing_instances}

    def test_of_a_port_the_output_leaves_out_it_does_not(self, target):
        job = _job(_TWO_TAGS, target=target)
        assert _declared(job, target, "GREEN") == (target in _WRITES_THE_PORT)


class TestAVrfThePlatformHasByItself:
    """``management`` on NX-OS and ``mgmt`` on AOS-CX: no line makes them."""

    @pytest.mark.parametrize(("target", "name"), [
        ("aruba_aoscx", "mgmt"), ("cisco_nxos", "management"),
    ])
    def test_a_port_in_it_declares_nothing(self, target, name):
        job = _job(_PORT.replace("RED", name), target=target)
        assert _declared(job, target, name) == 0

    @pytest.mark.parametrize("target", _DECLARES)
    def test_the_route_of_an_os10_management_vrf_has_its_vrf(self, target):
        if target == "dell_os10":
            return
        job = run_plan_with_checked_names(
            get_codec("dell_os10"), get_codec(target),
            "ip vrf default\n!\nhostname a\n!\n"
            "management route 198.51.100.0/24 192.0.2.9\n!\n",
            port_rename_map={},
        )
        assert _declared(job, target, "management") == 1


@pytest.mark.parametrize(("codec", "text"), [
    ("arista_eos", "hostname a\n!\ninterface Ethernet1\n   no switchport\n"
                   "   vrf RED\n   ip address 192.0.2.1/24\n!\nend\n"),
    ("cisco_nxos", "hostname a\ninterface Ethernet1/1\n  no switchport\n"
                   "  vrf member RED\n  ip address 192.0.2.1/24\n"),
    ("dell_os10", "ip vrf default\n!\ninterface ethernet1/1/1\n no switchport\n"
                  " ip vrf forwarding RED\n ip address 192.0.2.1/24\n!\n"),
    ("cisco_iosxr", "hostname a\ninterface GigabitEthernet0/0/0/1\n vrf RED\n"
                    " ipv4 address 192.0.2.1 255.255.255.0\n!\nend\n"),
    ("aruba_aoscx", "hostname a\ninterface 1/1/1\n    vrf attach RED\n"
                    "    ip address 192.0.2.1/24\n"),
    ("vyos", "interfaces {\n    ethernet eth1 {\n        address 192.0.2.1/24\n"
             "        vrf RED\n    }\n}\n"),
])
def test_a_config_of_the_platform_itself_gains_no_vrf(codec, text):
    job = run_plan_with_checked_names(
        get_codec(codec), get_codec(codec), text, port_rename_map={},
    )
    assert "RED" in job.rendered
    assert _declared(job, codec, "RED") == 0


class TestTheStep:
    def test_the_order_is_the_ports_then_the_routes(self):
        tree = CanonicalIntent(
            routing_instances=[CanonicalRoutingInstance(name="A", route_distinguisher="1:1")],
            interfaces=[
                CanonicalInterface(name="p1", vrf="C"), CanonicalInterface(name="p2", vrf="A"),
                CanonicalInterface(name="p3"), CanonicalInterface(name="p4", vrf="C"),
            ],
            static_routes=[CanonicalStaticRoute(
                destination="198.51.100.0/24", gateway="192.0.2.9", vrf="B",
            )],
            evpn_type5_routes=[CanonicalEvpnType5Route(vrf="D", prefix="203.0.113.0/24")],
        )
        out = with_each_vrf_declared(tree)
        assert [ri.name for ri in out.routing_instances] == ["A", "C", "B", "D"]
        assert out.routing_instances[0].route_distinguisher == "1:1"
        assert [ri.name for ri in tree.routing_instances] == ["A"]

    def test_a_tree_with_nothing_missing_is_the_same_tree(self):
        tree = CanonicalIntent(interfaces=[
            CanonicalInterface(name="p1"), CanonicalInterface(name="p2", vrf="Default"),
        ])
        assert with_each_vrf_declared(tree) is tree

    def test_what_the_target_has_by_itself_and_what_it_leaves_out(self):
        tree = CanonicalIntent(interfaces=[
            CanonicalInterface(name="p1", vrf="mgmt"),
            CanonicalInterface(name="p2.3", vrf="X", dot1q_vlan=2, dot1q_inner_vlan=3),
        ])
        assert vrfs_with_no_record(tree) == ["mgmt", "X"]
        assert vrfs_with_no_record(tree, ("mgmt",)) == ["X"]
        assert vrfs_with_no_record(tree, two_tags=False) == ["mgmt"]
