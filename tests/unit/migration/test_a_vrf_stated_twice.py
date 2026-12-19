"""A VRF stated in two stanzas is one VRF, on every target.

A hand-merged config writes ``vrf context A`` twice, and the device
enters the same VRF each time.  Four parsers made a record of each
stanza, and the NX-OS and Junos renderers write what belongs to a VRF
under each record of its name: two stanzas of one VRF wrote each of its
routes twice, and two thousand of a short stanza held more than 600 MB
to render (``tools/stanza_cost_search.py --stage render`` found it).
:mod:`netcanon.migration._routing_instances` makes one record of a
name where every parse ends and again before every render.

Each grammar below is written twice: the VRF in two stanzas, and the
same lines in one.  What the device holds is typed beside it by hand,
and the two texts must give the same tree and the same output on every
public codec.  A tree with two records of a name, which no parser
makes any more, is rendered against the tree with one.  And each gate
is taken out, and the codecs that fail without it are pinned.
"""

from __future__ import annotations

import pytest

from netcanon.migration._routing_instances import one_record_per_name, with_one_record_per_name
from netcanon.migration.canonical.intent import CanonicalRoutingInstance, CanonicalStaticRoute
from netcanon.migration.codecs import base
from netcanon.migration.codecs.registry import get_codec, list_public_codecs

#: Per source codec: the VRF in two stanzas, the same lines in one, and
#: what the device holds for it (typed by hand, defaults left out).
SOURCES: dict[str, tuple[str, str, dict]] = {
    "cisco_nxos": (
        "hostname leaf\n"
        "vrf context A\n  description first\n  rd 65001:1\n"
        "  ip route 10.1.0.0/16 192.0.2.1\n"
        "vrf context A\n  vni 50001\n  address-family ipv4 unicast\n"
        "    route-target import 65001:1\n    route-target export 65001:2\n"
        "  ip route 10.2.0.0/16 192.0.2.2\n"
        "interface Ethernet1/1\n  no switchport\n  vrf member A\n  ip address 10.9.0.1/24\n",
        "hostname leaf\n"
        "vrf context A\n  description first\n  rd 65001:1\n"
        "  ip route 10.1.0.0/16 192.0.2.1\n"
        "  vni 50001\n  address-family ipv4 unicast\n"
        "    route-target import 65001:1\n    route-target export 65001:2\n"
        "  ip route 10.2.0.0/16 192.0.2.2\n"
        "interface Ethernet1/1\n  no switchport\n  vrf member A\n  ip address 10.9.0.1/24\n",
        {"name": "A", "description": "first", "route_distinguisher": "65001:1",
         "rt_imports": ["65001:1"], "rt_exports": ["65001:2"], "l3_vni": 50001},
    ),
    "cisco_iosxe_cli": (
        "hostname r1\n!\n"
        "vrf definition A\n description first\n rd 65001:1\n !\n"
        " address-family ipv4\n exit-address-family\n!\n"
        "vrf definition A\n !\n address-family ipv4\n  route-target import 65001:1\n"
        "  route-target export 65001:2\n exit-address-family\n!\n"
        "interface GigabitEthernet1\n vrf forwarding A\n ip address 10.9.0.1 255.255.255.0\n!\n"
        "ip route vrf A 10.1.0.0 255.255.0.0 192.0.2.1\n!\nend\n",
        "hostname r1\n!\n"
        "vrf definition A\n description first\n rd 65001:1\n !\n"
        " address-family ipv4\n exit-address-family\n !\n"
        " address-family ipv4\n  route-target import 65001:1\n"
        "  route-target export 65001:2\n exit-address-family\n!\n"
        "interface GigabitEthernet1\n vrf forwarding A\n ip address 10.9.0.1 255.255.255.0\n!\n"
        "ip route vrf A 10.1.0.0 255.255.0.0 192.0.2.1\n!\nend\n",
        {"name": "A", "description": "first", "route_distinguisher": "65001:1",
         "rt_imports": ["65001:1"], "rt_exports": ["65001:2"]},
    ),
    "arista_eos": (
        "hostname leaf\n!\n"
        "vrf instance A\n   description first\n!\n"
        "vrf instance A\n   description second\n!\n"
        "interface Ethernet1\n   no switchport\n   vrf A\n   ip address 10.9.0.1/24\n!\n"
        "ip route vrf A 10.1.0.0/16 192.0.2.1\n!\n"
        "router bgp 65001\n   vrf A\n      rd 65001:1\n      route-target import evpn 65001:1\n!\nend\n",
        "hostname leaf\n!\n"
        "vrf instance A\n   description first\n   description second\n!\n"
        "interface Ethernet1\n   no switchport\n   vrf A\n   ip address 10.9.0.1/24\n!\n"
        "ip route vrf A 10.1.0.0/16 192.0.2.1\n!\n"
        "router bgp 65001\n   vrf A\n      rd 65001:1\n      route-target import evpn 65001:1\n!\nend\n",
        # The later description replaces the first, as on the switch.
        {"name": "A", "description": "second", "route_distinguisher": "65001:1",
         "rt_imports": ["65001:1"]},
    ),
    "cisco_iosxr": (
        "hostname pe1\n"
        "vrf A\n description first\n address-family ipv4 unicast\n"
        "  import route-target\n   65001:1\n  !\n !\n!\n"
        "vrf A\n address-family ipv4 unicast\n"
        "  export route-target\n   65001:2\n  !\n !\n!\n"
        "interface GigabitEthernet0/0/0/1\n vrf A\n ipv4 address 10.9.0.1 255.255.255.0\n!\n"
        "router static\n vrf A\n  address-family ipv4 unicast\n   10.1.0.0/16 192.0.2.1\n  !\n !\n!\n"
        "router bgp 65001\n vrf A\n  rd 65001:1\n !\n!\nend\n",
        "hostname pe1\n"
        "vrf A\n description first\n address-family ipv4 unicast\n"
        "  import route-target\n   65001:1\n  !\n"
        "  export route-target\n   65001:2\n  !\n !\n!\n"
        "interface GigabitEthernet0/0/0/1\n vrf A\n ipv4 address 10.9.0.1 255.255.255.0\n!\n"
        "router static\n vrf A\n  address-family ipv4 unicast\n   10.1.0.0/16 192.0.2.1\n  !\n !\n!\n"
        "router bgp 65001\n vrf A\n  rd 65001:1\n !\n!\nend\n",
        {"name": "A", "description": "first", "route_distinguisher": "65001:1",
         "rt_imports": ["65001:1"], "rt_exports": ["65001:2"]},
    ),
    "aruba_aoscx": (
        "hostname sw1\n"
        "vrf A\n    rd 65001:1\n"
        "vrf A\n    route-target import 65001:1 evpn\n    route-target export 65001:2 evpn\n"
        "interface 1/1/1\n    no shutdown\n    vrf attach A\n    ip address 10.9.0.1/24\n"
        "ip route 10.1.0.0/16 192.0.2.1 vrf A\n",
        "hostname sw1\n"
        "vrf A\n    rd 65001:1\n    route-target import 65001:1 evpn\n"
        "    route-target export 65001:2 evpn\n"
        "interface 1/1/1\n    no shutdown\n    vrf attach A\n    ip address 10.9.0.1/24\n"
        "ip route 10.1.0.0/16 192.0.2.1 vrf A\n",
        {"name": "A", "route_distinguisher": "65001:1",
         "rt_imports": ["65001:1"], "rt_exports": ["65001:2"]},
    ),
    "dell_os10": (
        "hostname sw1\n!\nip vrf A\n!\nip vrf A\n!\n"
        "interface ethernet1/1/1\n no switchport\n ip vrf forwarding A\n ip address 10.9.0.1/24\n!\n"
        "ip route vrf A 10.1.0.0/16 192.0.2.1\n",
        "hostname sw1\n!\nip vrf A\n!\n"
        "interface ethernet1/1/1\n no switchport\n ip vrf forwarding A\n ip address 10.9.0.1/24\n!\n"
        "ip route vrf A 10.1.0.0/16 192.0.2.1\n",
        {"name": "A"},
    ),
    "juniper_junos": (
        "set system host-name r1\n"
        "set interfaces ge-0/0/1 unit 0 family inet address 10.9.0.1/24\n"
        "set routing-instances A instance-type vrf\n"
        "set routing-instances A route-distinguisher 65001:1\n"
        "set system domain-name example.net\n"
        "set routing-instances A interface ge-0/0/1.0\n"
        "set routing-instances A description first\n"
        "set routing-instances A routing-options static route 10.1.0.0/16 next-hop 192.0.2.1\n",
        "set system host-name r1\n"
        "set interfaces ge-0/0/1 unit 0 family inet address 10.9.0.1/24\n"
        "set routing-instances A instance-type vrf\n"
        "set routing-instances A route-distinguisher 65001:1\n"
        "set routing-instances A interface ge-0/0/1.0\n"
        "set routing-instances A description first\n"
        "set routing-instances A routing-options static route 10.1.0.0/16 next-hop 192.0.2.1\n"
        "set system domain-name example.net\n",
        {"name": "A", "description": "first", "route_distinguisher": "65001:1"},
    ),
    "vyos": (
        "set system host-name r1\n"
        "set vrf name A table '100'\n"
        "set system domain-name example.net\n"
        "set interfaces ethernet eth1 vrf 'A'\n"
        "set interfaces ethernet eth1 address '10.9.0.1/24'\n"
        "set vrf name A protocols static route 10.1.0.0/16 next-hop 192.0.2.1\n",
        "set system host-name r1\n"
        "set vrf name A table '100'\n"
        "set vrf name A protocols static route 10.1.0.0/16 next-hop 192.0.2.1\n"
        "set system domain-name example.net\n"
        "set interfaces ethernet eth1 vrf 'A'\n"
        "set interfaces ethernet eth1 address '10.9.0.1/24'\n",
        {"name": "A"},
    ),
}

#: The parsers that made a record of each stanza, before the boundary
#: made one of a name: measured with that gate taken out.
MADE_TWO_RECORDS = {"arista_eos", "cisco_iosxe_cli", "cisco_iosxr", "cisco_nxos"}

#: The renderers whose output grows with the records of a name times
#: what belongs to the VRF: measured with the render gate taken out.
MULTIPLIED = {"cisco_nxos", "juniper_junos"}

_RECORDS = 200


def _held(record: CanonicalRoutingInstance) -> dict:
    return record.model_dump(exclude_defaults=True)


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_two_stanzas_are_one_record(source: str) -> None:
    two, _one, held = SOURCES[source]
    tree = get_codec(source).parse(two)
    assert [_held(r) for r in tree.routing_instances] == [held]


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_two_stanzas_read_as_one(source: str) -> None:
    two, one, _held_ = SOURCES[source]
    codec = get_codec(source)
    assert codec.parse(two) == codec.parse(one)


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_two_stanzas_write_what_one_writes_on_every_target(source: str) -> None:
    two, one, _held_ = SOURCES[source]
    codec = get_codec(source)
    from_two, from_one = codec.parse(two), codec.parse(one)
    differ = [
        target for target in list_public_codecs()
        if get_codec(target).render(from_two) != get_codec(target).render(from_one)
    ]
    assert differ == []


def _tree_of_one_record():
    _two, one, _held_ = SOURCES["cisco_nxos"]
    return get_codec("cisco_nxos").parse(one)


def _split(tree, records: int = 2):
    """*tree* with its VRF ``A`` as *records* records: the first states
    what the one states but its route targets and VNI, the second
    those, and the rest only the name."""
    (record,) = tree.routing_instances
    first = record.model_copy(update={"rt_imports": [], "rt_exports": [], "l3_vni": None})
    second = CanonicalRoutingInstance(
        name="A", rt_imports=record.rt_imports, rt_exports=record.rt_exports,
        l3_vni=record.l3_vni,
    )
    rest = [CanonicalRoutingInstance(name="A") for _ in range(records - 2)]
    return tree.model_copy(update={"routing_instances": [first, second, *rest]})


def _with_routes(tree, count: int):
    """*tree* with *count* routes and *count* more interfaces in
    VRF ``A``: what NX-OS and Junos write under the VRF."""
    routes = [
        CanonicalStaticRoute(destination=f"10.{n // 256}.{n % 256}.0/24", gateway="192.0.2.1", vrf="A")
        for n in range(count)
    ]
    (port,) = tree.interfaces
    ports = [
        port.model_copy(update={"name": f"Ethernet1/{n + 2}", "ipv4_addresses": []})
        for n in range(count)
    ]
    return tree.model_copy(update={"static_routes": routes, "interfaces": [port, *ports]})


@pytest.mark.parametrize("target", list_public_codecs())
def test_a_tree_with_two_records_of_a_name_writes_one(target: str) -> None:
    one = _tree_of_one_record()
    codec = get_codec(target)
    assert codec.render(_split(one)) == codec.render(one)


@pytest.mark.parametrize("target", list_public_codecs())
def test_many_records_of_a_name_write_each_route_once(target: str) -> None:
    one = _with_routes(_tree_of_one_record(), _RECORDS)
    codec = get_codec(target)
    assert codec.render(_split(one, _RECORDS)) == codec.render(one)


def test_without_the_parse_gate_four_parsers_make_two_records(monkeypatch) -> None:
    monkeypatch.setattr(base, "one_record_per_name", lambda instances: None)
    made_two = {
        source for source, (two, _one, _h) in SOURCES.items()
        if len(get_codec(source).parse(two).routing_instances) > 1
    }
    assert made_two == MADE_TWO_RECORDS


def test_without_the_render_gate_two_renderers_multiply(monkeypatch) -> None:
    monkeypatch.setattr(base, "with_one_record_per_name", lambda tree: tree)
    one = _with_routes(_tree_of_one_record(), _RECORDS)
    many = _split(one, _RECORDS)
    multiplied = {
        target for target in list_public_codecs()
        if len(get_codec(target).render(many).splitlines()) > _RECORDS * _RECORDS // 2
    }
    assert multiplied == MULTIPLIED


class TestOneRecordPerName:
    """The merge itself, record by record."""

    def test_a_list_whose_names_are_each_once_is_left(self) -> None:
        records = [CanonicalRoutingInstance(name="A"), CanonicalRoutingInstance(name="B")]
        assert one_record_per_name(records) is None

    def test_a_later_value_replaces_and_a_default_does_not(self) -> None:
        merged = one_record_per_name([
            CanonicalRoutingInstance(name="A", route_distinguisher="1:1", instance_type="mac-vrf"),
            CanonicalRoutingInstance(name="B"),
            CanonicalRoutingInstance(name="A", route_distinguisher="2:2", description="d"),
        ])
        assert [_held(r) for r in merged] == [
            {"name": "A", "route_distinguisher": "2:2", "instance_type": "mac-vrf", "description": "d"},
            {"name": "B"},
        ]

    def test_lists_hold_the_entries_of_both_each_once(self) -> None:
        merged = one_record_per_name([
            CanonicalRoutingInstance(name="A", rt_imports=["1:1", "1:2"]),
            CanonicalRoutingInstance(name="A", rt_imports=["1:2", "1:3"], rt_exports=["9:9"]),
        ])
        assert [_held(r) for r in merged] == [
            {"name": "A", "rt_imports": ["1:1", "1:2", "1:3"], "rt_exports": ["9:9"]},
        ]

    def test_a_record_with_no_name_is_left_as_it_is(self) -> None:
        records = [
            CanonicalRoutingInstance(name="", description="x"),
            CanonicalRoutingInstance(name="", description="y"),
            CanonicalRoutingInstance(name="A"),
            CanonicalRoutingInstance(name="A"),
        ]
        merged = one_record_per_name(records)
        assert [_held(r) for r in merged] == [
            {"name": "", "description": "x"}, {"name": "", "description": "y"}, {"name": "A"},
        ]

    def test_the_records_given_are_not_changed(self) -> None:
        first = CanonicalRoutingInstance(name="A", rt_imports=["1:1"])
        merged = one_record_per_name([first, CanonicalRoutingInstance(name="A", rt_imports=["1:2"])])
        assert first.rt_imports == ["1:1"]
        assert merged[0] is not first

    def test_the_tree_given_to_a_render_is_not_changed(self) -> None:
        tree = _split(_tree_of_one_record())
        copy = with_one_record_per_name(tree)
        assert len(tree.routing_instances) == 2
        assert len(copy.routing_instances) == 1
