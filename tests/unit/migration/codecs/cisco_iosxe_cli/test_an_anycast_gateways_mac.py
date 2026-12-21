"""An IOS-XE anycast gateway is an interface with the same address and
the same ``mac-address`` on every switch.

Cisco's guides for the Catalyst 9000 make a distributed anycast gateway
so, and have no line that names it::

    interface Vlan101
     mac-address 0000.1111.aaaa
     vrf forwarding green
     ip address 10.1.101.1 255.255.255.0

("BGP EVPN VXLAN Configuration Guide", IOS XE 17, "Configuring EVPN
VXLAN Integrated Routing and Bridging": the MAC is configured by hand,
the same one, on the VLAN interface of the Layer 2 VNI of every VTEP;
"LISP VXLAN Fabric Configuration Guide", IOS XE 17.9, "Configuring Fabric
Edge Node": the same, on an interface with a ``lisp mobility`` line.)

Up to 0.8.1 this codec wrote NX-OS's lines, ``fabric forwarding
anycast-gateway-mac`` and ``fabric forwarding mode anycast-gateway``, and
did not read ``mac-address``: a Catalyst's gateway was a plain address on
every target.  The configs here are typed from the guides' form.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalVRRPGroup,
    CanonicalVxlan,
)
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

IOSXE = get_codec("cisco_iosxe_cli")
NXOS = get_codec("cisco_nxos")
EOS = get_codec("arista_eos")

MAC = "0000.1111.aaaa"
AS_HELD = "00:00:11:11:aa:aa"
OTHER = "0000.2222.bbbb"
OTHER_HELD = "00:00:22:22:bb:bb"

#: Two VLANs with a Layer 2 VNI.
FABRIC = (
    "vlan configuration 101\n"
    " member evpn-instance 101 vni 10101\n"
    "vlan configuration 102\n"
    " member evpn-instance 102 vni 10102\n"
    "!\n"
    "interface nve1\n"
    " no ip address\n"
    " source-interface Loopback1\n"
    " host-reachability protocol bgp\n"
    " member vni 10101 mcast-group 225.0.0.101\n"
    " member vni 10102 mcast-group 225.0.0.102\n"
    "!\n"
)


def _svi(vlan: int, *lines: str, address: str = "") -> str:
    ip = address or f"10.1.{vlan}.1"
    body = "".join(f" {line}\n" for line in lines)
    return f"interface Vlan{vlan}\n{body} ip address {ip} 255.255.255.0\n!\n"


def _held(tree: CanonicalIntent, name: str) -> list[tuple[str, str, str]]:
    """(address, gateway, the gateway's own MAC) of *name*."""
    iface = next(i for i in tree.interfaces if i.name == name)
    return [
        (a.ip, a.virtual_gateway_address, a.virtual_gateway_mac)
        for a in iface.ipv4_addresses
    ]


def _rows(tree: CanonicalIntent) -> list[str]:
    return [r for r in tree.dropped_tier3_sections if r.startswith("mac-address")]


def _stanza(text: str, name: str) -> list[str]:
    """The lines under ``interface <name>``, stripped."""
    found = re.search(rf"^interface {re.escape(name)}\n((?:[ ].*\n)*)", text, re.MULTILINE)
    assert found, text
    return [line.strip() for line in found.group(1).splitlines()]


# --- what is read ------------------------------------------------------


def test_the_vlan_interface_of_a_vni_is_a_gateway() -> None:
    tree = IOSXE.parse(FABRIC + _svi(101, f"mac-address {MAC}"))
    assert _held(tree, "Vlan101") == [("10.1.101.1", "10.1.101.1", "")]
    assert tree.anycast_gateway_mac == AS_HELD
    assert _rows(tree) == []
    # The VLAN's record has the address as the interface does.
    vlan = next(v for v in tree.vlans if v.id == 101)
    assert [a.virtual_gateway_address for a in vlan.ipv4_addresses] == ["10.1.101.1"]


def test_the_fabric_is_read_wherever_it_stands() -> None:
    tree = IOSXE.parse(_svi(101, f"mac-address {MAC}") + FABRIC)
    assert _held(tree, "Vlan101") == [("10.1.101.1", "10.1.101.1", "")]


def test_the_mac_is_read_after_the_address_too() -> None:
    text = FABRIC + (
        "interface Vlan101\n"
        " ip address 10.1.101.1 255.255.255.0\n"
        " ip address 10.9.101.1 255.255.255.0 secondary\n"
        f" mac-address {MAC}\n"
        "!\n"
    )
    assert _held(IOSXE.parse(text), "Vlan101") == [
        ("10.1.101.1", "10.1.101.1", ""), ("10.9.101.1", "10.9.101.1", ""),
    ]


def test_a_lisp_mobility_interface_is_a_gateway() -> None:
    tree = IOSXE.parse(_svi(
        50, f"mac-address {MAC}", "no lisp mobility liveness test",
        "lisp mobility AVlan50-IPV4",
    ))
    assert _held(tree, "Vlan50") == [("10.1.50.1", "10.1.50.1", "")]
    assert tree.anycast_gateway_mac == AS_HELD
    assert _rows(tree) == []


def test_the_liveness_line_alone_is_no_fabric() -> None:
    """``lisp mobility liveness test`` names no mobility group."""
    tree = IOSXE.parse(_svi(50, f"mac-address {MAC}", "lisp mobility liveness test"))
    assert _held(tree, "Vlan50") == [("10.1.50.1", "", "")]
    assert len(_rows(tree)) == 1


def test_a_second_mac_is_the_addresss_own() -> None:
    tree = IOSXE.parse(
        FABRIC + _svi(101, f"mac-address {MAC}") + _svi(102, f"mac-address {OTHER}"),
    )
    assert tree.anycast_gateway_mac == AS_HELD
    assert _held(tree, "Vlan101") == [("10.1.101.1", "10.1.101.1", "")]
    assert _held(tree, "Vlan102") == [("10.1.102.1", "10.1.102.1", OTHER_HELD)]


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("Vlan300", _svi(300, f"mac-address {MAC}")),
        (
            "GigabitEthernet1/0/1",
            "interface GigabitEthernet1/0/1\n no switchport\n"
            f" mac-address {MAC}\n ip address 10.3.0.1 255.255.255.0\n!\n",
        ),
        (
            "Vlan101",
            _svi(101, f"mac-address {MAC}", "vrrp 1 ip 10.1.101.254", address="10.1.101.2"),
        ),
        (
            "Vlan101",
            _svi(101, f"mac-address {MAC}", "standby 1 ip 10.1.101.254", address="10.1.101.2"),
        ),
        ("Vlan102", f"interface Vlan102\n mac-address {MAC}\n no ip address\n!\n"),
    ],
    ids=["no-vni", "a-routed-port", "a-vrrp-group", "an-hsrp-group", "no-address"],
)
def test_another_interfaces_mac_is_said(name: str, text: str) -> None:
    """It is no gateway, and one row names the interface and no MAC."""
    tree = IOSXE.parse(FABRIC + text)
    assert [vga for _, vga, _ in _held(tree, name)] in ([], [""])
    assert tree.anycast_gateway_mac == ""
    (row,) = _rows(tree)
    assert name in row
    assert MAC not in " ".join(tree.dropped_tier3_sections)
    assert AS_HELD not in " ".join(tree.dropped_tier3_sections)


def test_many_such_interfaces_are_one_row() -> None:
    tree = IOSXE.parse("".join(_svi(n, f"mac-address {MAC}") for n in range(201, 240)))
    (row,) = _rows(tree)
    assert "Vlan201" in row
    assert "more" in row
    assert "Vlan239" not in row


def test_a_submodes_line_is_not_the_interfaces() -> None:
    """A ``mac-address`` deeper than the interface's own lines is a
    submode's."""
    text = FABRIC + (
        "interface Vlan101\n"
        " ip address 10.1.101.1 255.255.255.0\n"
        " some-submode 1\n"
        f"  mac-address {MAC}\n"
        "!\n"
    )
    tree = IOSXE.parse(text)
    assert _held(tree, "Vlan101") == [("10.1.101.1", "", "")]
    assert tree.anycast_gateway_mac == ""


def test_a_word_that_is_no_mac_makes_no_gateway() -> None:
    tree = IOSXE.parse(FABRIC + _svi(101, "mac-address auto"))
    assert _held(tree, "Vlan101") == [("10.1.101.1", "", "")]
    assert tree.anycast_gateway_mac == ""


def test_the_old_lines_mac_stays_the_switchs() -> None:
    """In a config that has both forms the NX-OS line states the
    switch's MAC, and another the interface's own."""
    text = (
        f"fabric forwarding anycast-gateway-mac {MAC}\n!\n"
        + FABRIC + _svi(101, f"mac-address {OTHER}")
    )
    tree = IOSXE.parse(text)
    assert tree.anycast_gateway_mac == AS_HELD
    assert _held(tree, "Vlan101") == [("10.1.101.1", "10.1.101.1", OTHER_HELD)]


# --- what is written ---------------------------------------------------


def _tree(
    *addresses: CanonicalIPv4Address, mac: str = AS_HELD, vni: bool = True,
    groups: list[CanonicalVRRPGroup] | None = None,
) -> CanonicalIntent:
    return CanonicalIntent(
        hostname="leaf1",
        anycast_gateway_mac=mac,
        interfaces=[CanonicalInterface(
            name="Vlan101", interface_type="ianaift:l3ipvlan", description="tenant",
            ipv4_addresses=list(addresses), vrrp_groups=groups or [],
        )],
        vxlan_vnis=[
            CanonicalVxlan(vlan_id=101, vni=10101, source_interface="Loopback1"),
        ] if vni else [],
    )


def _own(ip: str = "10.1.101.1", mac: str = "") -> CanonicalIPv4Address:
    return CanonicalIPv4Address(
        ip=ip, prefix_length=24, virtual_gateway_address=ip, virtual_gateway_mac=mac,
    )


def test_a_gateway_is_written_as_the_interfaces_mac() -> None:
    text = IOSXE.render(_tree(_own()))
    assert _stanza(text, "Vlan101") == [
        "description tenant",
        f"mac-address {MAC}",
        "ip address 10.1.101.1 255.255.255.0",
    ]
    assert "fabric" not in text
    assert "review" not in text


def test_the_gateways_own_mac_is_the_one_written() -> None:
    body = _stanza(IOSXE.render(_tree(_own(mac=OTHER_HELD))), "Vlan101")
    assert f"mac-address {OTHER}" in body
    assert f"mac-address {MAC}" not in body


def test_a_second_mac_is_said() -> None:
    body = _stanza(
        IOSXE.render(_tree(_own(), _own("10.9.101.1", mac=OTHER_HELD))), "Vlan101",
    )
    assert [line for line in body if line.startswith("mac-address")] == [f"mac-address {MAC}"]
    (said,) = [line for line in body if line.startswith("! review:")]
    assert "`mac-address` holds one" in said


def test_a_gateway_with_no_mac_is_said() -> None:
    body = _stanza(IOSXE.render(_tree(_own(), mac="")), "Vlan101")
    assert not [line for line in body if line.startswith("mac-address")]
    (said,) = [line for line in body if line.startswith("! review:")]
    assert "states no MAC" in said
    assert "ip address 10.1.101.1 255.255.255.0" in body


def test_a_gateway_with_no_fabric_is_said() -> None:
    """The line is written, and the operator told what it needs."""
    body = _stanza(IOSXE.render(_tree(_own(), vni=False)), "Vlan101")
    assert f"mac-address {MAC}" in body
    (said,) = [line for line in body if line.startswith("! review:")]
    assert "VXLAN fabric" in said
    assert "HSRP or VRRP" in said


def test_an_address_that_is_no_gateway_has_no_mac() -> None:
    """The switch's MAC is written on a gateway and nowhere else."""
    text = IOSXE.render(_tree(CanonicalIPv4Address(ip="10.1.101.1", prefix_length=24)))
    assert "mac-address" not in text
    assert "review" not in text


def test_a_gateway_beside_the_address_has_no_mac() -> None:
    text = IOSXE.render(_tree(CanonicalIPv4Address(
        ip="10.1.101.2", prefix_length=24, virtual_gateway_address="10.1.101.1",
    )))
    assert "mac-address" not in text.replace("`mac-address`", "")
    assert "differs from primary IP" in text


# --- through a job -----------------------------------------------------

NXOS_LEAF = (
    "hostname leaf1\n"
    "nv overlay evpn\n"
    "feature interface-vlan\n"
    "feature vn-segment-vlan-based\n"
    "feature nv overlay\n"
    f"fabric forwarding anycast-gateway-mac {MAC}\n"
    "vlan 101\n"
    "  vn-segment 10101\n"
    "interface Vlan101\n"
    "  no shutdown\n"
    "  ip address 10.1.101.1/24\n"
    "  fabric forwarding mode anycast-gateway\n"
    "interface nve1\n"
    "  no shutdown\n"
    "  host-reachability protocol bgp\n"
    "  source-interface loopback1\n"
    "  member vni 10101\n"
    "    mcast-group 225.0.0.101\n"
)


def test_a_nexus_gateway_reaches_a_catalyst_and_comes_back() -> None:
    job = run_plan_with_checked_names(NXOS, IOSXE, NXOS_LEAF, port_rename_map={})
    body = _stanza(job.rendered, "Vlan101")
    assert f"mac-address {MAC}" in body
    assert "ip address 10.1.101.1 255.255.255.0" in body
    assert "fabric forwarding" not in job.rendered
    back = run_plan_with_checked_names(IOSXE, NXOS, job.rendered, port_rename_map={})
    assert f"fabric forwarding anycast-gateway-mac {MAC}" in back.rendered
    assert "  fabric forwarding mode anycast-gateway" in back.rendered


def test_a_catalysts_gateway_reaches_an_arista() -> None:
    text = "hostname leaf1\n!\n" + FABRIC + _svi(101, f"mac-address {MAC}")
    job = run_plan_with_checked_names(IOSXE, EOS, text, port_rename_map={})
    assert f"ip virtual-router mac-address {AS_HELD}" in job.rendered
    assert "   ip address virtual 10.1.101.1/24" in job.rendered


def test_a_gateway_without_a_fabric_holds_the_job() -> None:
    """What the comment line says is said on the job as well."""
    text = (
        "hostname sw1\n"
        f"ip virtual-router mac-address {AS_HELD}\n"
        "interface Vlan101\n"
        "   ip address 10.1.101.2/24\n"
        "   ip virtual-router address 10.1.101.1\n"
        "!\n"
    )
    assert run_plan_with_checked_names(
        EOS, IOSXE, text, port_rename_map={},
    ).status == MigrationJobStatus.partial
    nexus = NXOS_LEAF.replace("  vn-segment 10101\n", "")
    job = run_plan_with_checked_names(NXOS, IOSXE, nexus, port_rename_map={})
    assert job.status == MigrationJobStatus.partial
    assert any("use HSRP or VRRP" in w for w in job.warnings)
