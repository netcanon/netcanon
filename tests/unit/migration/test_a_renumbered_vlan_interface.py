"""A VLAN's interface goes where the map takes its VLAN, whole and once.

The VLAN map (``vlan_rename_map``) gave a VLAN another id, and its
interface followed only where the target calls it ``Vlan<N>``.  On the
others the interface of the old id stayed with the address and a second
one was made for the new id, with the address again; two VLANs that
swapped ids had their interfaces joined into one; a chain (10 to 20, 20
to 30) wrote the address of VLAN 10 twice; and on every target a static
route out of the interface kept the old name.  Some of these jobs said
``completed``.

Every case is read from the rendered OUTPUT: with the target's own
parser, by address, and as text.  What each platform calls the interface
of a VLAN is typed by hand here.
"""

from __future__ import annotations

import re
from collections import Counter

import pytest

from netcanon.migration.canonical import port_names, vlan_names
from netcanon.migration.canonical.intent import (
    CanonicalDHCPPool,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalStaticRoute,
    CanonicalVlan,
    CanonicalVRRPGroup,
)
from netcanon.migration.canonical.vlan_names import translate_vlan_ids
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_a_review_line_holds_the_job import _captures

_OF_10, _OF_20 = "10.0.10.1", "10.0.20.1"
_ROUTE = "10.9.0.0"

_SOURCE = (
    "hostname sw1\n"
    "vlan 10\n"
    " name staff\n"
    "vlan 20\n"
    " name voice\n"
    "!\n"
    "interface GigabitEthernet1/0/1\n"
    " switchport mode access\n"
    " switchport access vlan 10\n"
    "!\n"
    "interface Vlan10\n"
    " description staff gateway\n"
    f" ip address {_OF_10} 255.255.255.0\n"
    "!\n"
    "interface Vlan20\n"
    f" ip address {_OF_20} 255.255.255.0\n"
    "!\n"
    f"ip route {_ROUTE} 255.255.0.0 Vlan10\n"
)

#: What each target calls the interface of VLAN ``{}``.  IOS XR routes a
#: VLAN on a BVI and VyOS on a vif of a port; neither is made.
_CALLED = {
    "arista_eos": "Vlan{}",
    "aruba_aoscx": "vlan {}",
    "aruba_aoss": "Vlan{}",
    "cisco_iosxe": "Vlan{}",
    "cisco_iosxe_cli": "Vlan{}",
    "cisco_nxos": "Vlan{}",
    "dell_os10": "vlan{}",
    "fortigate_cli": "vlan{}",
    "juniper_junos": "irb.{}",
    "mikrotik_routeros": "vlan{}",
    "opnsense": "vlan0.{}",
}

#: Where a route out of an interface alone is a line of the output, and
#: the words that name the interface of VLAN 30 there.
_ROUTE_OUT_OF_30 = {
    "arista_eos": "ip route 10.9.0.0/16 Vlan30",
    "aruba_aoscx": "ip route 10.9.0.0/16 vlan 30",
    "cisco_iosxe_cli": "ip route 10.9.0.0 255.255.0.0 Vlan30",
    "cisco_nxos": "ip route 10.9.0.0/16 Vlan30",
    "dell_os10": "ip route 10.9.0.0/16 interface vlan 30",
    "fortigate_cli": 'set device "vlan30"',
    "mikrotik_routeros": "dst-address=10.9.0.0/16 gateway=vlan30",
}


def _job(target: str, vlans, entries=None, text: str = _SOURCE, source: str = "cisco_iosxe_cli"):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text,
        port_rename_map=entries or {}, vlan_rename_map=vlans,
    )


def _ips(iface) -> list[str]:
    return [a.ip for a in [*iface.ipv4_addresses, *iface.ipv6_addresses]]


def _carried(tree) -> list[tuple[str, str]]:
    """Each address of *tree* with the interface that carries it.  The
    Junos parser has an ``irb`` unit that states nothing but an address
    on its VLAN, with no interface."""
    on = [(ip, iface.name) for iface in tree.interfaces for ip in _ips(iface)]
    names = {iface.name for iface in tree.interfaces}
    if tree.source_vendor == "juniper_junos":
        on += [
            (a.ip, f"irb.{vlan.id}") for vlan in tree.vlans
            if f"irb.{vlan.id}" not in names for a in vlan.ipv4_addresses
        ]
    return on


def _where(job) -> dict[str, list[str]]:
    """Each address of the output to the interfaces that carry it, by
    the target's parser."""
    out: dict[str, list[str]] = {}
    for ip, name in _carried(get_codec(job.target_codec).parse(job.rendered)):
        out.setdefault(ip, []).append(name)
    return out


def _lines(job, words: str) -> list[str]:
    """The lines of the output with *words*, comment lines apart."""
    return [
        line for line in job.rendered.splitlines()
        if words in line and not line.lstrip().startswith(("!", ";", "#", "<!--"))
    ]


def _is_on(job, **on: int) -> None:
    """Each address is on the interface of the VLAN given, and on that
    one alone, in the parse and in the text.  The keyword is ``of_10``
    or ``of_20``, the VLAN whose address it was."""
    where = _where(job)
    for whose, vlan_id in on.items():
        ip = {"of_10": _OF_10, "of_20": _OF_20}[whose]
        assert where.get(ip) == [_CALLED[job.target_codec].format(vlan_id)], job.rendered
        # An OpenConfig list states its key beside the record.
        assert len(_lines(job, ip)) == (2 if job.target_codec == "cisco_iosxe" else 1)


def _is_named(job, vlan_id: int) -> bool:
    """A line of the output that is not a comment names the interface of
    VLAN *vlan_id*, or states its id."""
    called = re.escape(_CALLED[job.target_codec].format(vlan_id))
    return any(
        re.search(
            rf"(?<![\w.]){called}(?!\d)|vlan(?:-?id)?[ =]{vlan_id}\b|<tag>{vlan_id}<",
            line, re.I,
        )
        for line in _lines(job, "")
    )


@pytest.mark.parametrize("target", sorted(_CALLED))
def test_a_vlan_given_another_id_takes_its_interface_along(target: str) -> None:
    before, job = _job(target, None), _job(target, {10: 30})
    _is_on(before, of_10=10, of_20=20)
    _is_on(job, of_10=30, of_20=20)
    assert _is_named(before, 10) and not _is_named(before, 30)
    assert _is_named(job, 30) and not _is_named(job, 10), job.rendered
    assert job.status is before.status
    assert not job.unshown_entries and not job.fused_ports


@pytest.mark.parametrize("target", sorted(_ROUTE_OUT_OF_30))
def test_a_route_out_of_the_interface_goes_along(target: str) -> None:
    job = _job(target, {10: 30})
    assert _ROUTE_OUT_OF_30[target] in job.rendered, job.rendered


@pytest.mark.parametrize("target", sorted(_CALLED))
def test_two_vlans_that_swap_ids_swap_their_interfaces(target: str) -> None:
    _is_on(_job(target, {10: 20, 20: 10}), of_10=20, of_20=10)


@pytest.mark.parametrize("target", sorted(_CALLED))
@pytest.mark.parametrize("vlans", [{10: 20, 20: 30}, {20: 30, 10: 20}], ids=["10-first", "20-first"])
def test_a_vlan_moved_onto_an_id_another_leaves(target: str, vlans) -> None:
    _is_on(_job(target, vlans), of_10=20, of_20=30)


@pytest.mark.parametrize("target", sorted(set(_CALLED) - {"opnsense"}))
def test_two_vlans_made_one_have_one_interface_with_both_addresses(target: str) -> None:
    """VLAN 20 is still VLAN 20: its name, and its address the primary
    one."""
    job = _job(target, {10: 20})
    name = _CALLED[target].format(20)
    read = get_codec(target).parse(job.rendered)
    (kept,) = (i for i in read.interfaces if i.name == name)
    assert _where(job) == {_OF_10: [name], _OF_20: [name]}, job.rendered
    assert (kept.ipv4_addresses[0].ip, kept.ipv4_addresses[0].is_secondary) == (_OF_20, False)
    assert not _is_named(job, 10), job.rendered
    if target != "cisco_iosxe":
        assert "voice" in job.rendered and "staff\n" not in job.rendered
    (said,) = (w for w in job.warnings if "merged into existing" in w)
    assert "(VLAN 10->20 rename)" in said


def test_a_next_hop_that_names_the_merged_interface_goes_along() -> None:
    """Between two Junos configs a next hop keeps the unit it names.  The
    merged unit is out of the tree by the time names are rewritten."""
    text = "".join(
        f"set vlans v{n} vlan-id {n}\nset vlans v{n} l3-interface irb.{n}\n"
        f"set interfaces irb unit {n} family inet mtu 1400\n"
        f"set interfaces irb unit {n} family inet address 198.51.{n}.1/24\n"
        for n in (20, 30)
    ) + "set routing-options static route 192.0.2.0/24 next-hop irb.20\n"
    codec = get_codec("juniper_junos")
    job = run_plan_with_checked_names(
        codec, codec, text, port_rename_map={}, vlan_rename_map={20: 30},
    )
    assert "set routing-options static route 192.0.2.0/24 next-hop irb.30\n" in job.rendered
    assert "irb.20" not in job.rendered


def test_onto_opnsense_the_second_address_is_the_declared_loss() -> None:
    """An OPNsense interface is written with one address."""
    job = _job("opnsense", {10: 20})
    _is_on(job, of_20=20)
    assert _OF_10 not in job.rendered
    assert job.status is MigrationJobStatus.partial
    assert "/interfaces/interface/ipv4/address/secondary-ip" in {
        p.path for p in job.validation.unsupported_paths
    }


@pytest.mark.parametrize("target", sorted(_CALLED))
def test_a_dropped_vlan_takes_its_interface_and_its_route_and_says_so(target: str) -> None:
    job = _job(target, {10: None})
    _is_on(job, of_20=20)
    assert _OF_10 not in job.rendered and _ROUTE not in job.rendered, job.rendered
    assert not _is_named(job, 10), job.rendered
    assert any("removed because VLAN 10 was dropped" in w for w in job.warnings)
    assert any("static route" in w and "10.9.0.0/16" in w for w in job.warnings)


@pytest.mark.parametrize("target", ["cisco_iosxr", "vyos"])
@pytest.mark.parametrize("vlans", [{10: 30}, {10: 20, 20: 10}, {10: 20}, {10: None}])
def test_where_there_is_no_vlan_interface_there_still_is_none(target: str, vlans) -> None:
    assert not _where(_job(target, vlans))


#: An entry of the port map beside ``{10: 30}``, and where the address of
#: VLAN 10 is: the interface, and whether the job lists the entry.
_WITH_AN_ENTRY = [
    ("arista_eos", "Vlan10", "Vlan30", False),
    ("arista_eos", "Vlan30", "Vlan30", False),
    ("arista_eos", "Ethernet5", "Ethernet5", False),
    ("arista_eos", "users", "users", True),
    ("juniper_junos", "irb.10", "irb.30", False),
    ("juniper_junos", "irb.30", "irb.30", False),
    ("mikrotik_routeros", "users", "users", False),
    ("mikrotik_routeros", "vlan10", "vlan30", False),
    ("mikrotik_routeros", "ether5", "ether5", False),
    ("fortigate_cli", "users", "users", False),
    ("opnsense", "users", "users", False),
    ("dell_os10", "vlan10", "vlan30", False),
    ("aruba_aoscx", "vlan 10", "vlan 30", False),
]


@pytest.mark.parametrize(("target", "entry", "on", "listed"), _WITH_AN_ENTRY)
def test_an_entry_and_the_map_are_both_taken(target: str, entry: str, on: str, listed: bool) -> None:
    """The entry names the interface, the map gives the VLAN its id:
    what a name says of a VLAN goes with it, and any other name stands."""
    job = _job(target, {10: 30}, {"Vlan10": entry})
    assert _where(job)[_OF_10] == [on], job.rendered
    assert len(_lines(job, _OF_10)) == 1
    assert (list(job.unshown_entries) == ["Vlan10"]) is listed
    if on == "users" and not listed:
        assert re.search(r"vlan-id=30|vlanid 30|<tag>30<", job.rendered), job.rendered
        assert not re.search(r"vlan-id=10\b|vlanid 10\b|<tag>10<", job.rendered)


def test_an_entry_dropped_and_a_vlan_kept_is_not_made_again() -> None:
    job = _job("arista_eos", {10: 30}, {"Vlan10": None})
    assert _OF_10 not in job.rendered and "vlan 30" in job.rendered


_ROUTEROS = (
    "/interface bridge\n"
    "add name=bridge1 vlan-filtering=yes\n"
    "{more}"
    "/interface vlan\n"
    "add interface=bridge1 name=vlan10 vlan-id=10\n"
    "add interface=bridge1 name=vlan30 vlan-id=40\n"
    "/ip address\n"
    "add address=10.0.10.1/24 interface=vlan10 network=10.0.10.0\n"
    "add address=10.0.20.1/24 interface=vlan30 network=10.0.20.0\n"
)


def test_on_routeros_a_name_that_is_taken_is_left_and_said() -> None:
    """``vlan30`` is the interface of VLAN 40 there, by its ``vlan-id``."""
    text = _ROUTEROS.format(more="")
    job = _job("mikrotik_routeros", {10: 30}, text=text, source="mikrotik_routeros")
    assert _where(job) == {_OF_10: ["vlan10"], _OF_20: ["vlan30"]}, job.rendered
    assert re.search(r"name=vlan10 vlan-id=30\b", job.rendered), job.rendered
    assert re.search(r"name=vlan30 vlan-id=40\b", job.rendered), job.rendered
    assert any("'vlan10' keeps its name" in w and "'vlan30'" in w for w in job.warnings)


def test_on_routeros_a_free_name_stands_and_the_id_is_the_new_one() -> None:
    text = _ROUTEROS.format(more="").replace("vlan10", "users")
    job = _job("mikrotik_routeros", {10: 30, 40: 10}, text=text, source="mikrotik_routeros")
    assert _where(job) == {_OF_10: ["users"], _OF_20: ["vlan30"]}, job.rendered
    assert re.search(r"name=users vlan-id=30\b", job.rendered), job.rendered
    assert re.search(r"name=vlan30 vlan-id=10\b", job.rendered), job.rendered


def test_what_a_merge_leaves_out_is_named() -> None:
    """A description, an MTU, a VRRP group whose number is taken: the kept
    interface's stand, and the job says what is not there.  (One in
    another VRF is not merged: ``test_a_vlan_map_and_two_routing_tables.py``.)"""
    vlan = {"interface_type": "ianaift:l3ipvlan"}
    tree = CanonicalIntent(
        vlans=[CanonicalVlan(id=10), CanonicalVlan(id=20)],
        interfaces=[
            CanonicalInterface(
                name="Vlan10", description="staff", mtu=9000, enabled=False,
                dhcp_client_v6="slaac",
                ipv4_addresses=[
                    CanonicalIPv4Address(ip=_OF_10, prefix_length=24),
                    CanonicalIPv4Address(ip=_OF_20, prefix_length=24),
                ],
                ipv6_addresses=[
                    CanonicalIPv6Address(ip="2001:db8::1", prefix_length=64),
                    CanonicalIPv6Address(ip="2001:db8::2", prefix_length=64),
                ],
                vrrp_groups=[CanonicalVRRPGroup(group_id=1), CanonicalVRRPGroup(group_id=2)],
                **vlan,
            ),
            CanonicalInterface(
                name="Vlan20", description="voice",
                ipv4_addresses=[CanonicalIPv4Address(ip=_OF_20, prefix_length=24)],
                ipv6_addresses=[CanonicalIPv6Address(ip="2001:db8::2", prefix_length=64)],
                vrrp_groups=[CanonicalVRRPGroup(group_id=1, priority=200)],
                **vlan,
            ),
        ],
        static_routes=[CanonicalStaticRoute(destination="10.9.0.0/16", interface="Vlan10")],
        dhcp_servers=[CanonicalDHCPPool(interface="Vlan10", network="10.0.10.0/24")],
    )
    result = translate_vlan_ids(tree, {10: 20})
    (kept,) = tree.interfaces
    assert (kept.name, kept.description, kept.mtu) == ("Vlan20", "voice", None)
    assert kept.dhcp_client_v6 == "slaac"
    assert [(a.ip, a.is_secondary) for a in kept.ipv4_addresses] == [(_OF_20, False), (_OF_10, True)]
    assert _ips(kept)[2:] == ["2001:db8::2", "2001:db8::1"]
    assert [(g.group_id, g.priority) for g in kept.vrrp_groups] == [(1, 200), (2, 100)]
    assert tree.static_routes[0].interface == tree.dhcp_servers[0].interface == "Vlan20"
    (said,) = (w for w in result.warnings if "merged into existing 'Vlan20'" in w)
    assert said.split("not carried over from it: ")[1] == (
        "the description, MTU 9000, that it is shut down, VRRP group 1"
    )
    (row,) = result.lost_in_merge
    assert "this is lost: that it is shut down; VRRP group 1;" in row


@pytest.mark.parametrize("vlans", [{10: 20}, {20: 10}, {10: 30, 20: 30}])
def test_of_the_addresses_of_two_vlans_made_one_the_first_is_the_primary(vlans) -> None:
    """The record's addresses too, which a target with no interface for
    the VLAN is written from.  An address both have is there once."""
    tree = CanonicalIntent(vlans=[
        CanonicalVlan(id=10, ipv4_addresses=[
            CanonicalIPv4Address(ip=_OF_10, prefix_length=24),
            CanonicalIPv4Address(ip="10.0.99.1", prefix_length=24, is_secondary=True),
        ]),
        CanonicalVlan(id=20, ipv4_addresses=[
            CanonicalIPv4Address(ip=_OF_20, prefix_length=24),
            CanonicalIPv4Address(ip="10.0.99.1", prefix_length=24, is_secondary=True),
        ]),
    ])
    translate_vlan_ids(tree, vlans)
    (kept,) = tree.vlans
    own, other = (_OF_20, _OF_10) if vlans == {10: 20} else (_OF_10, _OF_20)
    assert {(a.ip, a.is_secondary) for a in kept.ipv4_addresses} == {
        (own, False), (other, True), ("10.0.99.1", True),
    }
    assert kept.ipv4_addresses[0].ip == own and len(kept.ipv4_addresses) == 3


def test_with_no_target_given_a_name_that_says_its_vlan_is_rewritten() -> None:
    """The function alone, as the pipeline's callers with no target have
    it: ``Vlan10`` goes to ``Vlan30`` in the spelling it has."""
    for name, renamed in (("Vlan10", "Vlan30"), ("vlan 10", "vlan 30"), ("vlan10", "vlan30")):
        tree = CanonicalIntent(
            vlans=[CanonicalVlan(id=10)],
            interfaces=[CanonicalInterface(name=name, interface_type="ianaift:l3ipvlan")],
        )
        result = translate_vlan_ids(tree, {10: 30})
        assert tree.interfaces[0].name == renamed
        assert result.interfaces == {name: renamed}


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
def test_the_vlan_interfaces_of_every_committed_config(target: str) -> None:
    """One VLAN given a free id, two that swap ids, and a chain: the
    output has as many interfaces as with no map, and each address as
    often, under the VLAN the map gives the one it was under; no route
    names an interface that is not there; and the job says what it
    said."""
    codec = get_codec(target)
    asked = placed = 0
    for source, path in _captures():
        parser = get_codec(source)
        text = path.read_text(encoding="utf-8", errors="replace")
        tree = parser.parse(text)
        of_a_vlan = port_names._vlans_of_the_interfaces(tree, parser)
        ids = list(dict.fromkeys(
            of_a_vlan[i.name] for i in tree.interfaces if i.name in of_a_vlan and _ips(i)
        ))
        if not ids:
            continue
        used = {vlan.id for vlan in tree.vlans} | set(of_a_vlan.values())
        free = next(n for n in range(3990, 2, -1) if n not in used)
        maps = [{ids[0]: free}]
        if len(ids) > 1:
            maps += [{ids[0]: ids[1], ids[1]: ids[0]}, {ids[0]: ids[1], ids[1]: free}]
        plain = run_plan_with_checked_names(parser, codec, text, port_rename_map={})
        before = codec.parse(plain.rendered)
        expected = _shape(before)
        for vlans in maps:
            job = run_plan_with_checked_names(
                parser, codec, text, port_rename_map={}, vlan_rename_map=vlans,
            )
            asked += 1
            after = codec.parse(job.rendered)
            assert _shape(after) == expected, (path.name, vlans)
            under = _vlan_of_each_address(before)
            now = _vlan_of_each_address(after)
            wanted = Counter(
                {(ip, vlans.get(vlan, vlan)): n for (ip, vlan), n in under.items()}
            )
            assert now == wanted, (path.name, vlans)
            placed += sum(vlan in vlans for _, vlan in under)
            assert job.status is plain.status, (path.name, vlans)
            assert not job.unshown_entries
    assert asked >= 90
    assert placed >= _PLACED.get(target, 180), placed


#: How many addresses of a VLAN the map moves the test below finds under
#: a VLAN of the output, at the least, where it is not 180: a reader that
#: finds none passes.  IOS XR and VyOS have a sub-interface's VLAN alone.
_PLACED = {"cisco_iosxr": 20, "vyos": 20}


def _vlan_of_each_address(tree) -> Counter:
    """How often each address is under each VLAN: the tag its interface
    states, the VLAN whose record has the interface's name where a name
    is free text, or the id the name ends in where it is a VLAN's;
    ``None`` where the output says no VLAN."""
    records = {vlan.name: vlan.id for vlan in tree.vlans} if tree.source_vendor in (
        "fortigate", "mikrotik_routeros", "opnsense",
    ) else {}
    vlan_of = {}
    for iface in tree.interfaces:
        named = re.fullmatch(r"(?:vlan ?|irb\.|bvi)(\d+)", iface.name, re.I)
        vlan_of[iface.name] = iface.dot1q_vlan or records.get(iface.name) or (
            int(named[1]) if named else None
        )
    return Counter(
        (ip, vlan_of.get(name) or (int(name[4:]) if name.startswith("irb.") else None))
        for ip, name in _carried(tree)
    )


def _shape(tree) -> tuple:
    """What a renumbering may not change: how often each address is on
    an interface, how many interfaces there are, and how many routes are
    out of an interface that is not there."""
    names = {iface.name for iface in tree.interfaces}
    return (
        Counter(ip for ip, _ in _carried(tree)),
        len(tree.interfaces),
        sum(1 for r in tree.static_routes if r.interface and r.interface not in names),
    )


#: A config with an address on the interface of VLAN 10 and one on that
#: of VLAN 20, by the two names, from each platform where such a name is
#: free text, and from one where it is not.
_OF_TWO_VLANS = {
    "mikrotik_routeros": (
        "# by RouterOS 7.13\n"
        "/interface bridge\nadd name=bridge1 vlan-filtering=yes\n"
        "/interface vlan\n"
        "add interface=bridge1 name={0} vlan-id=10\n"
        "add interface=bridge1 name={1} vlan-id=20\n"
        "/ip address\n"
        f"add address={_OF_10}/24 interface={{0}}\n"
        f"add address={_OF_20}/24 interface={{1}}\n"
        "/system identity\nset name=r1\n"
    ),
    "fortigate_cli": (
        "config system interface\n"
        '    edit "port1"\n        set ip 192.0.2.1 255.255.255.0\n    next\n'
        '    edit "{0}"\n'
        f"        set ip {_OF_10} 255.255.255.0\n"
        '        set interface "port1"\n        set vlanid 10\n    next\n'
        '    edit "{1}"\n'
        f"        set ip {_OF_20} 255.255.255.0\n"
        '        set interface "port1"\n        set vlanid 20\n    next\n'
        "end\n"
    ),
    "opnsense": (
        '<?xml version="1.0"?>\n<opnsense>\n'
        "<system><hostname>fw1</hostname></system>\n<interfaces>\n"
        "<lan><if>igb1</if><enable>1</enable>"
        "<ipaddr>192.0.2.1</ipaddr><subnet>24</subnet></lan>\n"
        "<opt1><if>{0}</if><enable>1</enable>"
        f"<ipaddr>{_OF_10}</ipaddr><subnet>24</subnet></opt1>\n"
        "<opt2><if>{1}</if><enable>1</enable>"
        f"<ipaddr>{_OF_20}</ipaddr><subnet>24</subnet></opt2>\n"
        "</interfaces>\n<vlans>\n"
        "<vlan><if>igb1</if><tag>10</tag><vlanif>{0}</vlanif></vlan>\n"
        "<vlan><if>igb1</if><tag>20</tag><vlanif>{1}</vlanif></vlan>\n"
        "</vlans>\n</opnsense>\n"
    ),
    "cisco_iosxe_cli": _SOURCE,
}


@pytest.mark.parametrize(
    ("vlans", "of_10", "of_20"),
    [
        ({}, 10, 20),
        ({10: 3990}, 3990, 20),
        ({10: 20, 20: 10}, 20, 10),
        ({10: 20, 20: 3990}, 20, 3990),
        ({10: 20}, 20, 20),
    ],
    ids=["none", "free", "swap", "chain", "merge"],
)
@pytest.mark.parametrize("names", [("vlan10", "vlan20"), ("staff", "voice")], ids=["by-id", "free"])
@pytest.mark.parametrize("source", sorted(_OF_TWO_VLANS))
def test_on_aoss_an_address_is_in_the_vlan_the_map_gives(source, names, vlans, of_10, of_20) -> None:
    """AOS-S has an address in its ``vlan`` stanza.  The stanza was found
    by the interface's name, and a VLAN record keeps the name it had: of
    two RouterOS VLANs that swap ids, ``vlan10`` had the address of
    each in the stanza it was in before the map.

    A FortiOS or OPNsense VLAN interface is a sub-interface of its port,
    and two of them made one VLAN are one of it, as two of any other
    source are."""
    text = _OF_TWO_VLANS[source]
    if source != "cisco_iosxe_cli":
        text = text.format(*names)
    under: dict[str, str] = {}
    stanza = ""
    job = _job("aruba_aoss", vlans, text=text, source=source)
    for line in job.rendered.splitlines():
        if not line.startswith(" "):
            stanza = line
        elif line.strip().startswith("ip address "):
            ip = line.split()[2].split("/")[0]
            assert ip not in under
            under[ip] = stanza
    assert (under.get(_OF_10), under.get(_OF_20)) == (f"vlan {of_10}", f"vlan {of_20}")


def test_every_public_codec_is_in_the_table() -> None:
    assert set(_CALLED) | {"cisco_iosxr", "vyos"} == set(list_public_codecs())


@pytest.mark.parametrize("target", ["arista_eos", "dell_os10", "mikrotik_routeros"])
def test_without_the_step_the_check_fails(target: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The guard is handed the defect it is for."""
    monkeypatch.setattr(vlan_names, "_move_their_interfaces", lambda *a: None)
    with pytest.raises(AssertionError):
        _is_on(_job(target, {10: 30}), of_10=30, of_20=20)
