"""A Junos anycast gateway that is the IRB unit's own address is that
address and one ``mac``, the same on every switch.

Juniper has two anycast gateways for an EVPN-VXLAN fabric.  One stands
beside an address of each switch's own::

    set interfaces irb unit 101 family inet address 10.1.101.2/24 virtual-gateway-address 10.1.101.1

and Juniper says that the two addresses must be different.  The other is
that of its edge-routed fabric with an anycast gateway: the IRB unit has
the same address and the same ``mac`` on each leaf::

    set interfaces irb unit 101 family inet address 10.1.101.1/24
    set interfaces irb unit 101 mac 00:00:11:11:aa:aa

(``mac`` at ``[edit interfaces irb unit <n>]``, "Specify the MAC address
of the IRB interface", from Junos 13.2.)  The gateways of NX-OS (``fabric
forwarding mode anycast-gateway``), of Arista (``ip address virtual``) and
of a Catalyst are of that second kind.

Up to 0.8.1 they came out on Junos as ``address X/24
virtual-gateway-address X``, the MAC the source sets once was not written,
and ``mac`` was not read, which nothing said.  The configs here are typed
from the documented forms.
"""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalVlan,
    CanonicalVxlan,
)
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

JUNOS = get_codec("juniper_junos")

MAC = "00:00:11:11:aa:aa"
OTHER = "00:00:22:22:bb:bb"

#: Two VLANs with a VNI, each with its IRB unit, and one with none.
FABRIC = "".join(
    f"set vlans t{vid} vlan-id {vid}\n"
    f"set vlans t{vid} l3-interface irb.{vid}\n"
    + (f"set vlans t{vid} vxlan vni {10000 + vid}\n" if vid != 300 else "")
    for vid in (101, 102, 300)
)


def _unit(vid: int, *lines: str, address: str = "") -> str:
    ip = address or f"10.1.{vid % 200}.1/24"
    return (
        f"set interfaces irb unit {vid} family inet address {ip}\n"
        + "".join(f"set interfaces irb unit {vid} {line}\n" for line in lines)
    )


def _held(tree: CanonicalIntent, vid: int) -> list[tuple[str, str, str]]:
    """(address, gateway, the gateway's own MAC) of the unit, wherever the
    tree holds its addresses: its own record, or that of its VLAN."""
    held = next((i for i in tree.interfaces if i.name == f"irb.{vid}"), None)
    if held is None:
        held = next(v for v in tree.vlans if v.id == vid)
    return [
        (a.ip, a.virtual_gateway_address, a.virtual_gateway_mac)
        for a in (*held.ipv4_addresses, *getattr(held, "ipv6_addresses", ()))
    ]


def _rows(tree: CanonicalIntent) -> list[str]:
    return [r for r in tree.dropped_tier3_sections if "(`mac`)" in r]


# --- what is read ------------------------------------------------------


@pytest.mark.parametrize(
    "more", [(), ('description "tenant"',)], ids=["folded-onto-its-vlan", "a-record-of-its-own"],
)
def test_the_unit_of_a_vni_is_a_gateway(more: tuple[str, ...]) -> None:
    tree = JUNOS.parse(FABRIC + _unit(101, f"mac {MAC}", *more))
    assert any(i.name == "irb.101" for i in tree.interfaces) == bool(more)
    assert _held(tree, 101) == [("10.1.101.1", "10.1.101.1", "")]
    assert tree.anycast_gateway_mac == MAC
    assert _rows(tree) == []


def test_the_order_of_the_lines_does_not_matter() -> None:
    lines = (FABRIC + _unit(101, f"mac {MAC}")).splitlines(keepends=True)
    tree = JUNOS.parse("".join(reversed(lines)))
    assert _held(tree, 101) == [("10.1.101.1", "10.1.101.1", "")]
    assert tree.anycast_gateway_mac == MAC


def test_a_vni_ahead_of_its_vlan_id_is_read() -> None:
    """Junos takes the lines of a VLAN in any order.  Up to 0.8.1 the
    VNI was in no record there, and nothing said so."""
    tree = JUNOS.parse(
        "set switch-options vtep-source-interface lo0.0\n"
        "set interfaces lo0 unit 0 family inet address 10.255.0.1/32\n"
        "set vlans t101 vxlan vni 10101\n"
        "set vlans t101 vlan-id 101\n"
        "set vlans t101 vxlan vni 10101\n"
        "set vlans none vxlan vni 10999\n"
    )
    assert [(v.vlan_id, v.vni, v.source_interface) for v in tree.vxlan_vnis] == [
        (101, 10101, "lo0"),
    ]
    # One VNI on both sides of its ``vlan-id`` is one statement, not an
    # entry the device holds twice.  The VLAN with no number is a row.
    (row,) = tree.dropped_tier3_sections
    assert row.startswith("vlans none: no number in `vlan-id`")


def test_the_triplet_form_is_the_same_mac() -> None:
    tree = JUNOS.parse(FABRIC + _unit(101, "mac 0000.1111.AAAA"))
    assert tree.anycast_gateway_mac == MAC


def test_a_units_ipv6_address_is_one_too() -> None:
    """Its link-local address is not: it is written as it stands."""
    tree = JUNOS.parse(FABRIC + _unit(
        101, f"mac {MAC}", "family inet6 address 2001:db8:101::1/64",
        "family inet6 address fe80::1/64",
    ))
    assert _held(tree, 101) == [
        ("10.1.101.1", "10.1.101.1", ""),
        ("2001:db8:101::1", "2001:db8:101::1", ""),
        ("fe80::1", "", ""),
    ]


def test_a_second_mac_is_the_addresss_own() -> None:
    tree = JUNOS.parse(FABRIC + _unit(101, f"mac {MAC}") + _unit(102, f"mac {OTHER}"))
    assert tree.anycast_gateway_mac == MAC
    assert _held(tree, 101) == [("10.1.101.1", "10.1.101.1", "")]
    assert _held(tree, 102) == [("10.1.102.1", "10.1.102.1", OTHER)]


def test_beside_a_virtual_gateway_no_mac_is_the_switchs() -> None:
    """The gateway of the other unit has Junos's MAC, and one MAC for the
    whole switch would be written for it as well."""
    tree = JUNOS.parse(
        FABRIC + _unit(101, f"mac {MAC}")
        + _unit(102, address="10.1.102.2/24 virtual-gateway-address 10.1.102.1"),
    )
    assert tree.anycast_gateway_mac == ""
    assert _held(tree, 101) == [("10.1.101.1", "10.1.101.1", MAC)]
    assert _held(tree, 102) == [("10.1.102.2", "10.1.102.1", "")]


def test_a_unit_need_not_have_its_vlans_number() -> None:
    """The unit goes by its VLAN's (``test_a_units_number_is_its_own.py``),
    and a row about its MAC names it as the config does."""
    text = (
        "set vlans tenant vlan-id 101\n"
        "set vlans tenant l3-interface irb.5\n"
        "set vlans tenant vxlan vni 10101\n"
    ) + _unit(5, f"mac {MAC}", 'description "tenant"')
    tree = JUNOS.parse(text)
    assert _held(tree, 101) == [("10.1.5.1", "10.1.5.1", "")]
    assert _rows(tree) == []
    (row,) = _rows(JUNOS.parse(text.replace("set vlans tenant vxlan vni 10101\n", "")))
    assert row.startswith("interfaces irb unit 5: ")


@pytest.mark.parametrize(
    ("vid", "text"),
    [
        (300, _unit(300, f"mac {MAC}")),
        (400, _unit(400, f"mac {MAC}")),
        (101, _unit(
            101, f"mac {MAC}", address="10.1.101.2/24 virtual-gateway-address 10.1.101.1",
        )),
        (101, _unit(
            101, f"mac {MAC}",
            "family inet address 10.1.101.1/24 vrrp-group 1 virtual-address 10.1.101.254",
        )),
        (101, f"set interfaces irb unit 101 mac {MAC}\n"),
        (101, _unit(101, "mac not-a-mac")),
    ],
    ids=["no-vni", "in-no-vlan", "a-virtual-gateway", "a-vrrp-group", "no-address", "no-mac"],
)
def test_another_units_mac_is_said(vid: int, text: str) -> None:
    """It makes no gateway, and one row names the unit and no MAC."""
    tree = JUNOS.parse(FABRIC + text)
    assert not [ip for ip, gateway, _ in (_held(tree, vid) if vid != 101 else []) if gateway]
    assert not [
        a for record in (*tree.interfaces, *tree.vlans) for a in record.ipv4_addresses
        if a.virtual_gateway_address == a.ip
    ]
    assert tree.anycast_gateway_mac == ""
    (row,) = _rows(tree)
    assert row.startswith(f"interfaces irb unit {vid}: ")
    said = " ".join(tree.dropped_tier3_sections)
    assert MAC not in said
    assert "not-a-mac" not in said


def test_many_such_units_are_one_row() -> None:
    tree = JUNOS.parse("".join(_unit(n, f"mac {MAC}") for n in range(501, 540)))
    (row,) = _rows(tree)
    assert "irb unit 501" in row
    assert "more" in row
    assert "irb unit 539" not in row


# --- what is written ---------------------------------------------------


def _tree(
    *v4: CanonicalIPv4Address, v6: tuple[CanonicalIPv6Address, ...] = (),
    mac: str = MAC, vni: bool = True, name: str = "irb.101",
) -> CanonicalIntent:
    return CanonicalIntent(
        hostname="leaf1",
        anycast_gateway_mac=mac,
        vlans=[CanonicalVlan(id=101, name="t101")],
        interfaces=[CanonicalInterface(
            name=name, ipv4_addresses=list(v4), ipv6_addresses=list(v6),
        )],
        vxlan_vnis=[
            CanonicalVxlan(vlan_id=101, vni=10101, source_interface="lo0"),
        ] if vni else [],
    )


def _own(ip: str = "10.1.101.1", mac: str = "") -> CanonicalIPv4Address:
    return CanonicalIPv4Address(
        ip=ip, prefix_length=24, virtual_gateway_address=ip, virtual_gateway_mac=mac,
    )


_UNIT = "set interfaces irb unit 101 "


def _lines(tree: CanonicalIntent, begins: str = _UNIT) -> list[str]:
    """The lines of the unit, without what each begins with."""
    return [
        line.removeprefix(begins)
        for line in JUNOS.render(tree).splitlines() if line.startswith(begins)
    ]


def _said(tree: CanonicalIntent) -> list[str]:
    """The comment lines for the operator."""
    return [
        line for line in JUNOS.render(tree).splitlines()
        if line.startswith("# review: ")
    ]


def test_a_gateway_is_written_as_the_units_mac() -> None:
    tree = _tree(_own(), v6=(CanonicalIPv6Address(
        ip="2001:db8:101::1", prefix_length=64, virtual_gateway_address="2001:db8:101::1",
    ),))
    lines = _lines(tree)
    assert "family inet address 10.1.101.1/24" in lines
    assert "family inet6 address 2001:db8:101::1/64" in lines
    assert [line for line in lines if "mac" in line] == [f"mac {MAC}"]
    assert "virtual-gateway" not in JUNOS.render(tree)
    assert _said(tree) == []


def test_a_vlans_record_alone_is_written_the_same() -> None:
    """The unit made of a VLAN that has an address and no interface."""
    tree = _tree()
    tree.interfaces = []
    tree.vlans[0].ipv4_addresses = [_own()]
    lines = _lines(tree)
    assert "family inet address 10.1.101.1/24" in lines
    assert f"mac {MAC}" in lines
    assert "virtual-gateway" not in JUNOS.render(tree)


def test_the_gateways_own_mac_is_the_one_written() -> None:
    lines = _lines(_tree(_own(mac=OTHER)))
    assert [line for line in lines if "mac" in line] == [f"mac {OTHER}"]


def test_a_second_mac_is_said() -> None:
    tree = _tree(_own(), _own("10.9.101.1", mac=OTHER))
    assert [line for line in _lines(tree) if "mac" in line] == [f"mac {MAC}"]
    (said,) = _said(tree)
    assert "`mac` holds one" in said


def test_a_gateway_with_no_mac_is_said() -> None:
    tree = _tree(_own(), mac="")
    assert not [line for line in _lines(tree) if "mac" in line]
    assert "family inet address 10.1.101.1/24" in _lines(tree)
    (said,) = _said(tree)
    assert "states no MAC" in said


def test_a_gateway_with_no_fabric_is_said() -> None:
    """The line is written, and the operator told what it needs."""
    tree = _tree(_own(), vni=False)
    assert f"mac {MAC}" in _lines(tree)
    (said,) = _said(tree)
    assert "has no VNI" in said
    assert "use VRRP" in said


def test_a_gateway_beside_the_address_with_no_fabric_is_said() -> None:
    """A `virtual-gateway-address` is of the same fabric."""
    beside = CanonicalIPv4Address(
        ip="10.1.101.2", prefix_length=24, virtual_gateway_address="10.1.101.1",
    )
    tree = _tree(beside, vni=False)
    assert "family inet address 10.1.101.2/24 virtual-gateway-address 10.1.101.1" in _lines(tree)
    (said,) = _said(tree)
    assert "has no VNI" in said and "use VRRP" in said
    # So is one that only the VLAN's record holds.
    tree.interfaces = []
    tree.vlans[0].ipv4_addresses = [beside]
    assert [line for line in _said(tree) if "has no VNI" in line]
    # An address alone needs none.
    assert _said(_tree(CanonicalIPv4Address(ip="10.1.101.2", prefix_length=24), vni=False)) == []


def test_a_junos_config_keeps_its_gateways_with_no_comment() -> None:
    """What a gateway stands on there may be a line that is not read."""
    text = "set interfaces irb unit 101 family inet address 10.1.101.2/24 " \
        "virtual-gateway-address 10.1.101.1\n"
    out = JUNOS.render(JUNOS.parse(text))
    assert text.strip() in out.splitlines()
    assert "# review:" not in out


def test_a_ports_gateway_is_its_address_and_is_said() -> None:
    tree = _tree(_own(), name="ge-0/0/1")
    begins = "set interfaces ge-0/0/1 unit 0 "
    lines = _lines(tree, begins)
    assert "family inet address 10.1.101.1/24" in lines
    assert not [line for line in lines if "mac" in line]
    (said,) = _said(tree)
    assert "on an IRB unit only" in said


def test_a_gateway_beside_the_address_has_the_switchs_mac() -> None:
    """One line a family: the MAC the source sets once is each unit's."""
    tree = _tree(
        CanonicalIPv4Address(
            ip="10.1.101.2", prefix_length=24, virtual_gateway_address="10.1.101.1",
        ),
        v6=(CanonicalIPv6Address(
            ip="2001:db8:101::2", prefix_length=64, virtual_gateway_address="2001:db8:101::1",
        ),),
    )
    lines = _lines(tree)
    assert "family inet address 10.1.101.2/24 virtual-gateway-address 10.1.101.1" in lines
    assert [line for line in lines if "mac" in line] == [
        f"virtual-gateway-v4-mac {MAC}", f"virtual-gateway-v6-mac {MAC}",
    ]
    assert _said(tree) == []


def test_its_own_mac_comes_before_the_switchs() -> None:
    lines = _lines(_tree(CanonicalIPv4Address(
        ip="10.1.101.2", prefix_length=24,
        virtual_gateway_address="10.1.101.1", virtual_gateway_mac=OTHER,
    )))
    assert [line for line in lines if "mac" in line] == [f"virtual-gateway-v4-mac {OTHER}"]


def test_an_address_that_is_no_gateway_has_no_mac() -> None:
    """The switch's MAC is written on a gateway and nowhere else."""
    tree = _tree(CanonicalIPv4Address(ip="10.1.101.1", prefix_length=24))
    assert MAC not in JUNOS.render(tree)
    assert _said(tree) == []


# --- through a job -----------------------------------------------------

NXOS_LEAF = (
    "hostname leaf1\n"
    "nv overlay evpn\n"
    "feature interface-vlan\n"
    "feature vn-segment-vlan-based\n"
    "feature nv overlay\n"
    "fabric forwarding anycast-gateway-mac 0000.1111.aaaa\n"
    "vlan 101\n"
    "  vn-segment 10101\n"
    "interface Vlan101\n"
    "  no shutdown\n"
    "  ip address 10.1.101.1/24\n"
    "  fabric forwarding mode anycast-gateway\n"
    "interface loopback1\n"
    "  ip address 10.255.0.1/32\n"
    "interface nve1\n"
    "  no shutdown\n"
    "  host-reachability protocol bgp\n"
    "  source-interface loopback1\n"
    "  member vni 10101\n"
    "    mcast-group 225.0.0.101\n"
)
EOS_LEAF = (
    "hostname leaf1\n"
    "vlan 101\n"
    "interface Loopback1\n"
    "   ip address 10.255.0.1/32\n"
    "interface Vlan101\n"
    "   ip address virtual 10.1.101.1/24\n"
    "interface Vxlan1\n"
    "   vxlan source-interface Loopback1\n"
    "   vxlan vlan 101 vni 10101\n"
    "ip virtual-router mac-address 00:00:11:11:aa:aa\n"
)
IOSXE_LEAF = (
    "hostname leaf1\n"
    "vlan configuration 101\n"
    " member evpn-instance 101 vni 10101\n"
    "vlan 101\n"
    " name tenant\n"
    "interface Loopback1\n"
    " ip address 10.255.0.1 255.255.255.255\n"
    "interface Vlan101\n"
    " mac-address 0000.1111.aaaa\n"
    " ip address 10.1.101.1 255.255.255.0\n"
    "interface nve1\n"
    " no ip address\n"
    " source-interface Loopback1\n"
    " host-reachability protocol bgp\n"
    " member vni 10101 mcast-group 225.0.0.101\n"
)


@pytest.mark.parametrize(
    ("source", "text"),
    [("cisco_nxos", NXOS_LEAF), ("arista_eos", EOS_LEAF), ("cisco_iosxe_cli", IOSXE_LEAF)],
)
def test_another_platforms_gateway_reaches_junos(source: str, text: str) -> None:
    job = run_plan_with_checked_names(get_codec(source), JUNOS, text, port_rename_map={})
    lines = job.rendered.splitlines()
    assert f"{_UNIT}family inet address 10.1.101.1/24" in lines, job.rendered
    assert f"{_UNIT}mac {MAC}" in lines, job.rendered
    assert "virtual-gateway" not in job.rendered
    assert not [w for w in job.warnings if "gateway" in w]
    # And the target's own reader takes it for a gateway.
    back = JUNOS.parse(job.rendered)
    assert _held(back, 101) == [("10.1.101.1", "10.1.101.1", "")]
    assert back.anycast_gateway_mac == MAC


JUNOS_LEAF = (
    "set system host-name leaf1\n"
    "set interfaces lo0 unit 0 family inet address 10.255.0.1/32\n"
    "set switch-options vtep-source-interface lo0.0\n"
    "set vlans t101 vlan-id 101\n"
    "set vlans t101 l3-interface irb.101\n"
    "set vlans t101 vxlan vni 10101\n"
) + _unit(101, f"mac {MAC}")


@pytest.mark.parametrize("own_record", [False, True], ids=["folded", "with-a-description"])
@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("cisco_nxos", (
            "fabric forwarding anycast-gateway-mac 0000.1111.aaaa",
            "ip address 10.1.101.1/24", "fabric forwarding mode anycast-gateway",
        )),
        ("arista_eos", (
            f"ip virtual-router mac-address {MAC}", "ip address virtual 10.1.101.1/24",
        )),
        ("cisco_iosxe_cli", (
            "mac-address 0000.1111.aaaa", "ip address 10.1.101.1 255.255.255.0",
        )),
        ("aruba_aoscx", (
            "ip address 10.1.101.1/24",
            f"active-gateway ip mac {MAC}", "active-gateway ip 10.1.101.1",
        )),
        ("juniper_junos", (
            f"{_UNIT}family inet address 10.1.101.1/24", f"{_UNIT}mac {MAC}",
        )),
    ],
)
def test_a_junos_gateway_reaches_the_others(
    target: str, expected: tuple[str, ...], own_record: bool,
) -> None:
    text = JUNOS_LEAF + (
        f'{_UNIT}description "tenant"\n' if own_record else ""
    )
    job = run_plan_with_checked_names(JUNOS, get_codec(target), text, port_rename_map={})
    lines = [line.strip() for line in job.rendered.splitlines()]
    for line in expected:
        assert line in lines, f"{line}\n---\n{job.rendered}"


def test_the_switchs_mac_is_declared_a_loss() -> None:
    """Junos has one MAC a unit and none for the switch, so what is
    written is less than what was stated, and is no blank."""
    assert JUNOS.capabilities.classify("/anycast-gateway-mac") == "lossy"


def test_a_gateway_without_a_fabric_holds_the_job() -> None:
    """What the comment line says is said on the job as well."""
    nexus = NXOS_LEAF.replace("  vn-segment 10101\n", "")
    job = run_plan_with_checked_names(get_codec("cisco_nxos"), JUNOS, nexus, port_rename_map={})
    assert job.status == MigrationJobStatus.partial
    assert any("use VRRP" in w for w in job.warnings)
