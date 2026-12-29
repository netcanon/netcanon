"""A VLAN interface of a RouterOS output needs a parent, and one is chosen
where the config names none.  A port is the parent of the VLANs it carries
and of no other: every VLAN of a switch was tagged on its one routed port,
or on its one trunk, where the switch sends no such tag.  What the config
puts on the port decides, for each VLAN.
"""

from __future__ import annotations

import itertools
import re

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalVlan,
)
from netcanon.migration.codecs.mikrotik_routeros.render import render_intent
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

#: One routed port and VLAN 10 with an interface of its own, by source.
_ROUTED = {
    "arista_eos": (
        "hostname H\n!\nvlan 10\n   name V10\n!\ninterface Ethernet1\n   no switchport\n"
        "   ip address 192.0.2.1/24\n!\ninterface Vlan10\n   ip address 198.51.100.1/24\n!\n"
    ),
    "aruba_aoscx": (
        "hostname H\nvlan 1,10\ninterface 1/1/1\n    no shutdown\n    ip address 192.0.2.1/24\n"
        "interface vlan 10\n    ip address 198.51.100.1/24\n"
    ),
    "cisco_iosxe_cli": (
        "hostname H\n!\nvlan 10\n name V10\n!\ninterface GigabitEthernet1/0/1\n no switchport\n"
        " ip address 192.0.2.1 255.255.255.0\n!\ninterface Vlan10\n"
        " ip address 198.51.100.1 255.255.255.0\n!\nend\n"
    ),
    "cisco_nxos": (
        "hostname H\nfeature interface-vlan\nvlan 1,10\n\ninterface Vlan10\n  no shutdown\n"
        "  ip address 198.51.100.1/24\n\ninterface Ethernet1/1\n  no switchport\n"
        "  ip address 192.0.2.1/24\n  no shutdown\n"
    ),
    "dell_os10": (
        "hostname H\n!\ninterface vlan10\n no shutdown\n ip address 198.51.100.1/24\n!\n"
        "interface ethernet1/1/1\n no shutdown\n no switchport\n ip address 192.0.2.1/24\n!\n"
    ),
    "juniper_junos": (
        "set system host-name H\n"
        "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24\n"
        "set vlans V10 vlan-id 10\nset vlans V10 l3-interface irb.10\n"
        "set interfaces irb unit 10 family inet address 198.51.100.1/24\n"
    ),
}


def _job(source: str, text: str, **ports: str | None) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec("mikrotik_routeros"), text, port_rename_map=dict(ports)
    )


def _parents(job: MigrationJob) -> dict[int, str]:
    return _written(job.rendered or "")


def _written(text: str) -> dict[int, str]:
    """The parent of each VLAN, from the text of ``/interface vlan``."""
    found: dict[int, str] = {}
    section = ""
    for line in text.splitlines():
        if line.startswith("/"):
            section = line.strip()
        elif section == "/interface vlan" and line.startswith("add "):
            words = dict(re.findall(r"\b(interface|vlan-id)=(\S+)", line))
            found[int(words["vlan-id"])] = words["interface"]
    return found


def _port_of(job: MigrationJob, address: str) -> str:
    return re.findall(rf"address={re.escape(address)}/24 interface=(\S+)", job.rendered or "")[0]


@pytest.mark.parametrize("source", sorted(_ROUTED))
def test_a_port_with_an_address_alone_is_not_the_parent(source: str) -> None:
    job = _job(source, _ROUTED[source])
    parents = _parents(job)
    assert parents[10] == "bridge1", job.rendered
    assert _port_of(job, "192.0.2.1") not in parents.values()
    assert "add name=bridge1" in (job.rendered or "")


def test_the_job_says_completed_as_it_did() -> None:
    assert _job("juniper_junos", _ROUTED["juniper_junos"]).status.value == "completed"


def test_a_vlan_with_no_interface_is_not_on_it_either() -> None:
    text = (
        "set system host-name H\nset vlans V10 vlan-id 10\n"
        "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24\n"
    )
    assert _parents(_job("juniper_junos", text)) == {10: "bridge1"}


def test_an_ipv6_address_alone_is_an_address_too() -> None:
    text = _ROUTED["arista_eos"].replace("ip address 192.0.2.1/24", "ipv6 address 2001:db8::1/64")
    assert _parents(_job("arista_eos", text)) == {10: "bridge1"}


def test_a_routed_port_that_is_a_trunk_is_the_parent() -> None:
    text = _ROUTED["cisco_iosxe_cli"].replace(
        " no switchport\n", " switchport mode trunk\n switchport trunk allowed vlan 10\n"
    )
    job = _job("cisco_iosxe_cli", text)
    assert _parents(job)[10] == job.port_renames["GigabitEthernet1/0/1"]


def test_a_trunk_of_a_lag_does_not_make_the_routed_port_one() -> None:
    """The LAG carries VLAN 10; the routed port beside it still does not."""
    text = _ROUTED["cisco_iosxe_cli"].replace(
        "interface Vlan10\n",
        "interface Port-channel1\n switchport mode trunk\n switchport trunk allowed vlan 10\n!\ninterface Vlan10\n",
    )
    job = _job("cisco_iosxe_cli", text)
    assert _parents(job)[10] == "bridge1"


@pytest.mark.parametrize("name", [None, "uplink"])
def test_a_routed_port_is_the_parent_of_its_sub_interface_alone(name: str | None) -> None:
    """Under the name the output gives it, an operator's own included.  The
    port does not carry VLAN 10."""
    text = _ROUTED["juniper_junos"] + (
        "set interfaces ge-0/0/1 vlan-tagging\n"
        "set interfaces ge-0/0/1 unit 54 vlan-id 54\n"
        "set interfaces ge-0/0/1 unit 54 family inet address 203.0.113.1/24\n"
    )
    job = _job("juniper_junos", text, **({"ge-0/0/1": name} if name else {}))
    port = job.port_renames["ge-0/0/1"]
    assert name in (None, port)
    assert _parents(job) == {10: "bridge1", 54: port}


def test_a_sub_interface_of_another_port_does_not_count() -> None:
    text = _ROUTED["juniper_junos"] + (
        "set interfaces ge-0/0/2 vlan-tagging\n"
        "set interfaces ge-0/0/2 unit 54 vlan-id 54\n"
        "set interfaces ge-0/0/2 unit 54 family inet address 203.0.113.1/24\n"
    )
    parents = _parents(_job("juniper_junos", text))
    assert parents[10] == "bridge1"
    assert parents[54] not in ("bridge1", _port_of(_job("juniper_junos", text), "192.0.2.1"))


@pytest.mark.parametrize(("tag", "inner"), [(10, None), (54, None), (None, None), (54, 10)])
def test_the_tag_of_a_sub_interface_is_no_vlan_of_the_switch(tag: int | None, inner: int | None) -> None:
    """It is local to its port, VLAN 10's own id included: RouterOS takes one
    VLAN interface of a tag on a port."""
    tree = CanonicalIntent(
        interfaces=[
            CanonicalInterface(
                name="ether1", ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.1", prefix_length=24)]
            ),
            CanonicalInterface(name="ether1.54", dot1q_vlan=tag, dot1q_inner_vlan=inner),
        ],
        vlans=[CanonicalVlan(id=10, name="vlan10")],
    )
    text = render_intent(tree)
    assert re.findall(r"interface=(\S+) name=vlan10 ", text) == ["bridge1"], text


@pytest.mark.parametrize("named", ["ether1", "ether2"])
def test_a_port_a_vlan_interface_names_is_not_the_parent_of_the_rest(named: str) -> None:
    """VLAN 10's interface states its parent, VLAN 20 has none, and no line
    puts VLAN 20 on the port."""
    tree = CanonicalIntent(
        interfaces=[
            CanonicalInterface(
                name="ether1", ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.1", prefix_length=24)]
            ),
            CanonicalInterface(name="ether2"),
            CanonicalInterface(name="vlan10", interface_type="ianaift:l3ipvlan", vlan_parent=named),
        ],
        vlans=[CanonicalVlan(id=10, name="vlan10"), CanonicalVlan(id=20, name="vlan20")],
    )
    assert _written(render_intent(tree)) == {10: named, 20: "bridge1"}


# ---------------------------------------------------------------------------
# Asked for each VLAN
# ---------------------------------------------------------------------------

#: Three VLANs with an interface each, and one port.
_SWITCH = (
    "hostname H\n!\nvlan 10\n!\nvlan 20\n!\nvlan 30\n!\ninterface GigabitEthernet1/0/1\n{port}!\n"
    + "".join(
        f"interface Vlan{vid}\n ip address 10.0.{vid}.1 255.255.255.0\n!\n" for vid in (10, 20, 30)
    ) + "end\n"
)
_TRUNK = " switchport mode trunk\n switchport trunk native vlan 30\n"


def test_a_trunk_is_the_parent_of_the_vlans_it_lists() -> None:
    job = _job("cisco_iosxe_cli", _SWITCH.format(port=_TRUNK + " switchport trunk allowed vlan 20,30\n"))
    assert _parents(job) == {10: "bridge1", 20: "ether1", 30: "ether1"}
    assert (job.rendered or "").count("add name=bridge1\n") == 1


@pytest.mark.parametrize("listed", ["", " switchport trunk allowed vlan all\n"])
def test_a_trunk_of_every_vlan_is_the_parent_of_them_all(listed: str) -> None:
    job = _job("cisco_iosxe_cli", _SWITCH.format(port=_TRUNK + listed))
    assert _parents(job) == {10: "ether1", 20: "ether1", 30: "ether1"}
    assert "bridge1" not in (job.rendered or "")


def test_the_vlans_of_a_switch_beside_a_sub_interface() -> None:
    """The port carries its sub-interface's tag 20 and no VLAN of the
    switch, VLAN 20 included."""
    port = (
        " no switchport\n ip address 192.0.2.1 255.255.255.0\n!\n"
        "interface GigabitEthernet1/0/1.20\n encapsulation dot1Q 20\n"
        " ip address 203.0.113.1 255.255.255.0\n"
    )
    job = _job("cisco_iosxe_cli", _SWITCH.format(port=port))
    text = job.rendered or ""
    assert "add interface=ether1 name=ether1.20 vlan-id=20" in text
    assert re.findall(r"interface=(\S+) name=vlan(\d+) ", text) == [
        ("bridge1", "10"), ("bridge1", "20"), ("bridge1", "30"),
    ]


@pytest.mark.parametrize("beside", [
    CanonicalInterface(name="ether1.10", dot1q_vlan=10),
    CanonicalInterface(name="lan", dot1q_vlan=10, vlan_parent="ether1"),
    CanonicalInterface(name="vlan10", interface_type="ianaift:l3ipvlan", vlan_parent="ether1"),
])
def test_a_tag_is_on_a_port_once(beside: CanonicalInterface) -> None:
    """The trunk lists VLAN 10 and an interface has the tag on it already."""
    tree = CanonicalIntent(
        interfaces=[
            CanonicalInterface(name="ether1", trunk_allowed_vlans=[10, 20]),
            beside,
            CanonicalInterface(name="users", interface_type="ianaift:l3ipvlan"),
        ],
        vlans=[CanonicalVlan(id=10, name="users"), CanonicalVlan(id=20, name="vlan20")],
    )
    text = render_intent(tree)
    assert re.findall(r"interface=ether1 name=(\S+) vlan-id=10", text) == [beside.name], text
    assert re.findall(r"interface=(\S+) name=(?:users|vlan20) ", text) == ["bridge1", "ether1"], text


def test_the_same_tag_on_another_port_takes_nothing() -> None:
    tree = CanonicalIntent(
        interfaces=[
            CanonicalInterface(name="ether1", trunk_allowed_vlans=[10]),
            CanonicalInterface(name="ether2.10", dot1q_vlan=10),
        ],
        vlans=[CanonicalVlan(id=10, name="vlan10")],
    )
    text = render_intent(tree)
    assert "add interface=ether1 name=vlan10 vlan-id=10" in text
    assert "add interface=ether2 name=ether2.10 vlan-id=10" in text


def test_it_is_asked_of_the_names_and_vlans_after_the_maps() -> None:
    """VLAN 20 is renumbered to 21, in the trunk's list with it, and the
    port and VLAN 10's interface have names of the operator's own."""
    job = run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec("mikrotik_routeros"),
        _SWITCH.format(port=_TRUNK + " switchport trunk allowed vlan 20\n"),
        port_rename_map={"GigabitEthernet1/0/1": "uplink", "Vlan10": "users"},
        vlan_rename_map={20: 21},
    )
    assert _parents(job) == {10: "bridge1", 21: "uplink", 30: "bridge1"}
    assert "add interface=bridge1 name=users vlan-id=10" in (job.rendered or "")


def test_the_order_of_the_ports_does_not_matter() -> None:
    address = [CanonicalIPv4Address(ip="192.0.2.1", prefix_length=24)]
    ports = [
        CanonicalInterface(name="ether1", trunk_allowed_vlans=[10, 20]),
        CanonicalInterface(name="ether2", trunk_allowed_vlans=list(range(1, 4095))),
        CanonicalInterface(name="ether1.20", dot1q_vlan=20, ipv4_addresses=address),
        CanonicalInterface(name="vlan30", interface_type="ianaift:l3ipvlan", vlan_parent="ether1"),
        CanonicalInterface(name="vlan40", interface_type="ianaift:l3ipvlan"),
    ]
    found = {
        tuple(sorted(re.findall(r"interface=(\S+) name=(\S+) vlan-id", render_intent(CanonicalIntent(
            interfaces=list(order), vlans=[CanonicalVlan(id=v, name=f"vlan{v}") for v in (10, 20, 30, 40)],
        )))))
        for order in itertools.permutations(ports)
    }
    assert found == {(
        ("bridge1", "vlan20"), ("bridge1", "vlan40"), ("ether1", "ether1.20"),
        ("ether1", "vlan10"), ("ether1", "vlan30"),
    )}


def test_a_bridge1_of_the_source_is_declared_once() -> None:
    tree = CanonicalIntent(
        interfaces=[CanonicalInterface(name="bridge1", interface_type="ianaift:bridge", description="lan")],
        vlans=[CanonicalVlan(id=10, name="vlan10")],
    )
    text = render_intent(tree)
    assert _written(text) == {10: "bridge1"}
    assert re.findall(r"^add .*name=bridge1$", text, re.MULTILINE) == ['add comment="lan" name=bridge1']


def test_an_interface_whose_vlan_is_not_known_needs_no_bridge() -> None:
    tree = CanonicalIntent(interfaces=[
        CanonicalInterface(name="users", interface_type="ianaift:l3ipvlan"),
    ])
    assert "bridge1" not in render_intent(tree)
