"""A VLAN interface of a RouterOS output needs a parent, and one is chosen
where the config names none.  A port that has an address and carries no VLAN
is not it: every VLAN of a switch was tagged on its one routed port, where
the switch sends no tag.  What the config puts on the port decides.
"""

from __future__ import annotations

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
def test_a_routed_port_with_a_sub_interface_is_the_parent(name: str | None) -> None:
    """Under the name the output gives it, an operator's own included."""
    text = _ROUTED["juniper_junos"] + (
        "set interfaces ge-0/0/1 vlan-tagging\n"
        "set interfaces ge-0/0/1 unit 54 vlan-id 54\n"
        "set interfaces ge-0/0/1 unit 54 family inet address 203.0.113.1/24\n"
    )
    job = _job("juniper_junos", text, **({"ge-0/0/1": name} if name else {}))
    port = job.port_renames["ge-0/0/1"]
    assert name in (None, port)
    assert _parents(job) == {10: port, 54: port}


def test_a_sub_interface_of_another_port_does_not_count() -> None:
    text = _ROUTED["juniper_junos"] + (
        "set interfaces ge-0/0/2 vlan-tagging\n"
        "set interfaces ge-0/0/2 unit 54 vlan-id 54\n"
        "set interfaces ge-0/0/2 unit 54 family inet address 203.0.113.1/24\n"
    )
    parents = _parents(_job("juniper_junos", text))
    assert parents[10] == "bridge1"
    assert parents[54] not in ("bridge1", _port_of(_job("juniper_junos", text), "192.0.2.1"))


@pytest.mark.parametrize(("tag", "parent"), [(54, "ether1"), (None, "bridge1")])
def test_a_sub_interface_with_no_tag_puts_no_vlan_on_its_port(tag: int | None, parent: str) -> None:
    tree = CanonicalIntent(
        interfaces=[
            CanonicalInterface(
                name="ether1", ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.1", prefix_length=24)]
            ),
            CanonicalInterface(name="ether1.54", dot1q_vlan=tag),
        ],
        vlans=[CanonicalVlan(id=10, name="vlan10")],
    )
    assert _written(render_intent(tree))[10] == parent


@pytest.mark.parametrize(("named", "parent"), [("ether1", "ether1"), ("ether2", "bridge1")])
def test_a_port_a_vlan_interface_names_is_the_parent_of_the_rest(named: str, parent: str) -> None:
    """VLAN 10's interface states its parent, VLAN 20 has none: the port
    that VLAN 10 names carries a VLAN, and is chosen as it was."""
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
    assert _written(render_intent(tree)) == {10: named, 20: parent}
