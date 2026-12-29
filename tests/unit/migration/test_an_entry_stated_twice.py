"""An entry a config states twice is one entry, on every target.

A config merged by hand from two printouts, or pasted with a stanza in
it twice, states nothing the device does not hold from one: a route
entered again is the same route, an address configured again is the
same address, and an NTP server entered again is the same server.
Most parsers made an entry of each statement, and every target wrote
what the tree held: the route twice, the address a second time (on
IOS-XE as a SECONDARY address of itself), one time server at two
priorities on AOS-S, one RADIUS server as two on FortiOS.  EOS
read a DHCP range stated twice as two ranges that overlap and left
the pool out.  ``netcanon/migration/_stated_twice.py`` makes each such
entry one where every parse ends, and one row of the sections the job
did not translate says where, by the path of each place and a count.

Each source is typed in its own grammar twice over: the text with its
statements written twice, and the same text with each written once.
The two must read as one tree and write one output on every public
codec.  RouterOS and OPNsense are not here: a RouterOS ``add`` entered
twice adds twice, and an OPNsense element is not entered.

Records of one name that state DIFFERENT things are not this rule's
(a VRF's is ``test_a_vrf_stated_twice.py``): an AOS-S ``vlan`` stanza
written twice is still two records of the VLAN, and the source below
writes its VLAN once.
"""

from __future__ import annotations

import pytest

from netcanon.migration import _stated_twice
from netcanon.migration._stated_twice import (
    KEPT_AS_THEY_ARE,
    WHICH,
    each_entry_once,
    each_entry_once_said,
    stated_twice_row,
)
from netcanon.migration.canonical import intent as intent_module
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalStaticRoute,
)
from netcanon.migration.codecs import base
from netcanon.migration.codecs.arista_eos.dhcp_pools import _runs
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit


def _text(*parts: tuple[str, int]) -> str:
    return "".join(text * times for text, times in parts)


def _both(*parts: tuple[str, int | None]) -> tuple[str, str]:
    """The text with each part of ``None`` times written twice, and the
    text with it written once."""
    return tuple(  # type: ignore[return-value]
        _text(*((text, n if times is None else times) for text, times in parts))
        for n in (2, 1)
    )


SOURCES: dict[str, tuple[str, str]] = {
    "cisco_iosxe_cli": _both(
        ("hostname r1\n!\n", 1),
        ("interface GigabitEthernet1\n ip address 192.0.2.1 255.255.255.0\n"
         " vrrp 12 ip 192.0.2.254\n!\n", None),
        ("ip route 10.0.0.0 255.0.0.0 192.0.2.9\n", None),
        ("ntp server 198.51.100.123\n", None),
        ("ip name-server 198.51.100.53\n", None),
        ("radius server R1\n address ipv4 192.0.2.77 auth-port 1812 acct-port 1813\n"
         " key fakeRadiusKey\n!\n", None),
        ("end\n", 1),
    ),
    "cisco_nxos": _both(
        ("hostname n1\nfeature vrrp\n", 1),
        ("interface Ethernet1/1\n  no switchport\n  ip address 192.0.2.1/24\n  no shutdown\n", None),
        ("ip route 10.0.0.0/8 192.0.2.9\n", None),
        ("ntp server 198.51.100.123 use-vrf default\n", None),
    ),
    "arista_eos": _both(
        ("hostname e1\n!\n", 1),
        ("interface Ethernet1\n   no switchport\n   ip address 192.0.2.1/24\n"
         "   ipv6 address 2001:db8::1/64\n   dhcp server ipv4\n!\n", None),
        ("ip route 10.0.0.0/8 192.0.2.9\n", None),
        ("ip name-server vrf default 198.51.100.53\n", None),
        ("ntp server 198.51.100.123\n", None),
        ("dhcp server\n   subnet 192.0.2.0/24\n", 1),
        ("      range 192.0.2.100 192.0.2.200\n", None),
        ("      default-gateway 192.0.2.1\n!\nend\n", 1),
    ),
    "aruba_aoss": _both(
        ('hostname "s1"\n', 1),
        ("ip route 0.0.0.0 0.0.0.0 192.0.2.9\n", None),
        ('snmp-server host 192.0.2.50 community "public"\n', None),
        ('vlan 1\n   name "DEFAULT_VLAN"\n   untagged 1-4\n'
         "   ip address 192.0.2.1 255.255.255.0\n   exit\n", 1),
    ),
    "aruba_aoscx": _both(
        ("hostname c1\n", 1),
        ("interface 1/1/1\n    no shutdown\n    ip address 192.0.2.1/24\n", None),
        ("ip route 0.0.0.0/0 192.0.2.9\n", None),
    ),
    "cisco_iosxr": _both(
        ("hostname x1\n", 1),
        ("ntp\n server 198.51.100.123\n!\n", None),
        ("vrf A\n address-family ipv4 unicast\n  import route-target\n", 1),
        ("   65001:1\n", None),
        ("  !\n !\n!\n", 1),
        ("router static\n address-family ipv4 unicast\n", 1),
        ("  10.0.0.0/8 192.0.2.9\n", None),
        (" !\n!\nend\n", 1),
    ),
    "dell_os10": _both(
        ("hostname d1\n", 1),
        ("interface ethernet1/1/1\n no switchport\n ip address 192.0.2.1/24\n no shutdown\n!\n", None),
        ("ip route 10.0.0.0/8 192.0.2.9\n", None),
        ("management route 0.0.0.0/0 192.168.33.1\n", None),
    ),
    "vyos": _both(
        ("set system host-name 'v1'\n", 1),
        ("set interfaces ethernet eth0 address '192.0.2.1/24'\n", None),
        ("set protocols static route 10.0.0.0/8 next-hop 192.0.2.9\n", None),
        ("set system ntp server 198.51.100.123\n", None),
    ),
    "fortigate_cli": _both(
        ('config system global\n    set hostname "f1"\nend\n'
         "config system ntp\n    set ntpsync enable\n    set type custom\n"
         "    config ntpserver\n", 1),
        ('        edit 1\n            set server "198.51.100.123"\n        next\n', None),
        ("    end\nend\n", 1),
    ),
    "juniper_junos": _both(
        ("set system host-name j1\n", 1),
        ("set interfaces ge-0/0/0 unit 0 family inet address 192.0.2.1/24\n", None),
        ("set routing-options static route 10.0.0.0/8 next-hop 192.0.2.9\n", None),
        ("set system ntp server 198.51.100.123\n", None),
    ),
}

#: The parsers that make an entry of each statement written twice, so
#: that the tree holds it twice without the gate.  Junos reads a set
#: line a second time into the same place.
HELD_TWICE = {
    "arista_eos", "aruba_aoscx", "aruba_aoss", "cisco_iosxe_cli", "cisco_iosxr",
    "cisco_nxos", "dell_os10", "fortigate_cli", "vyos",
}


def _said(tree: CanonicalIntent) -> list[str]:
    return [row for row in tree.dropped_tier3_sections if row.startswith("stated twice: ")]


def _without_the_row(tree: CanonicalIntent) -> dict:
    held = tree.model_dump()
    held["dropped_tier3_sections"] = [
        row for row in held["dropped_tier3_sections"] if row not in _said(tree)
    ]
    return held


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_twice_reads_as_once(source: str) -> None:
    twice, once = SOURCES[source]
    codec = get_codec(source)
    assert _without_the_row(codec.parse(twice)) == _without_the_row(codec.parse(once))


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_twice_is_said_in_one_row_and_once_in_none(source: str) -> None:
    twice, once = SOURCES[source]
    codec = get_codec(source)
    assert len(_said(codec.parse(twice))) == (source in HELD_TWICE)
    assert _said(codec.parse(once)) == []


def test_the_row_names_each_place_and_how_many_and_no_value() -> None:
    twice, _once = SOURCES["cisco_iosxe_cli"]
    (row,) = _said(get_codec("cisco_iosxe_cli").parse(twice))
    assert row == (
        "stated twice: 6 entry(ies) equal in every field to one stated before "
        "(dns_servers: 1, ntp_servers: 1, interfaces.ipv4_addresses: 1, "
        "interfaces.vrrp_groups.virtual_ips: 1, static_routes: 1, "
        "radius_servers: 1): the device holds each once, and each is written once"
    )
    for value in ("192.0.2", "10.0.0.0", "198.51.100", "fakeRadiusKey", "GigabitEthernet1"):
        assert value not in row


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_twice_writes_what_once_writes_on_every_target(source: str) -> None:
    twice, once = SOURCES[source]
    codec = get_codec(source)
    a, b = codec.parse(twice), codec.parse(once)
    differ = [
        target for target in list_public_codecs()
        if get_codec(target).render(a) != get_codec(target).render(b)
    ]
    assert differ == []


def test_the_once_texts_hold_what_they_were_written_for() -> None:
    """Each text states what it is for once: a check of a source that
    read nothing would pass the two above."""
    for source, (_twice, once) in SOURCES.items():
        tree = get_codec(source).parse(once)
        held = (
            len(tree.static_routes) + len(tree.ntp_servers)
            + sum(len(i.ipv4_addresses) for i in tree.interfaces)
        )
        assert held >= 1, source


def test_without_the_gate_these_parsers_hold_an_entry_twice(monkeypatch) -> None:
    """And without the pass after it, which marks every address of an
    interface but the first: a second entry would differ by its mark."""
    monkeypatch.setattr(base, "each_entry_once_said", lambda tree: 0)
    monkeypatch.setattr(base, "primary_address_first", lambda tree, codec_name: None)
    held = {
        source for source, (twice, _once) in SOURCES.items()
        if each_entry_once(get_codec(source).parse(twice))
    }
    assert held == HELD_TWICE


@pytest.mark.parametrize(("target", "line"), [
    ("cisco_iosxe_cli", "ip address 192.0.2.1 255.255.255.0"),
    ("cisco_nxos", "ip address 192.0.2.1/24"),
    ("fortigate_cli", "set ip 192.0.2.1 255.255.255.0"),
    ("juniper_junos", "family inet address 192.0.2.1/24"),
])
def test_an_address_stated_twice_is_written_once(target: str, line: str) -> None:
    twice, _once = SOURCES["arista_eos"]
    out = get_codec(target).render(get_codec("arista_eos").parse(twice))
    assert out.count(line) == 1
    assert "secondary" not in out


def test_a_radius_server_stated_twice_is_one_server_on_fortios() -> None:
    twice, _once = SOURCES["cisco_iosxe_cli"]
    out = get_codec("fortigate_cli").render(get_codec("cisco_iosxe_cli").parse(twice))
    assert out.count('set server "192.0.2.77"') == 1


def test_an_ntp_server_stated_twice_is_one_server_on_aoss() -> None:
    """AOS-S takes three SNTP servers; a server stated twice is not a
    second one, nor a reason for a review line."""
    twice, _once = SOURCES["cisco_iosxe_cli"]
    out = get_codec("aruba_aoss").render(get_codec("cisco_iosxe_cli").parse(twice))
    assert out.count("198.51.100.123") == 1


class TestARangeStatedTwice:
    """EOS disables a subnet whose ranges overlap; a range stated twice
    is one range, not two that overlap."""

    def test_the_pool_is_kept(self) -> None:
        twice, once = SOURCES["arista_eos"]
        codec = get_codec("arista_eos")
        assert len(codec.parse(once).dhcp_servers) == 1
        assert len(codec.parse(twice).dhcp_servers) == 1

    def test_a_range_twice_is_one_run(self) -> None:
        assert _runs([(5, 9), (5, 9)]) == [(5, 9)]

    def test_two_ranges_that_overlap_still_disable_the_subnet(self) -> None:
        assert _runs([(5, 9), (7, 12)]) is None


def _restated() -> list[CanonicalInterface]:
    return [CanonicalInterface(name="e1", description=d) for d in ("uplink", "spare", "uplink")]


def _last_description(tree: CanonicalIntent, name: str) -> str:
    return [i.description for i in tree.interfaces if i.name == name][-1]


def test_a_port_restated_ends_where_the_source_ends_on_eos() -> None:
    """NX-OS makes a record of each stanza of a port, and EOS writes
    each record: the output's last description of the port is the
    one the source states last."""
    text = "hostname n1\n" + "".join(
        f"interface Ethernet1/1\n  description {d}\n" for d in ("uplink", "spare", "uplink")
    )
    job = run_plan(get_codec("cisco_nxos"), get_codec("arista_eos"), text)
    assert job.rendered is not None, job.error
    said: list[str] = []
    port = ""
    for line in job.rendered.splitlines():
        if line.startswith("interface "):
            port = line.split(None, 1)[1].strip()
        elif port == "Ethernet1/1" and line.strip().startswith("description "):
            said.append(line.strip().split(None, 1)[1])
    assert said and said[-1] == "uplink", job.rendered


class TestEachEntryOnce:
    """The rule itself, list by list."""

    def test_names_and_numbers_keep_the_first_of_each_in_order(self) -> None:
        tree = CanonicalIntent(ntp_servers=["b", "a", "b", "c", "a"])
        assert each_entry_once(tree) == 2
        assert tree.ntp_servers == ["b", "a", "c"]

    def test_records_equal_in_every_field_are_one(self) -> None:
        route = CanonicalStaticRoute(destination="10.0.0.0/8", gateway="192.0.2.9")
        other = CanonicalStaticRoute(destination="10.0.0.0/8", gateway="192.0.2.10")
        tree = CanonicalIntent(static_routes=[route, other, route.model_copy()])
        assert each_entry_once(tree) == 1
        assert tree.static_routes == [route, other]

    def test_the_first_is_kept_and_nothing_moves(self) -> None:
        """In an ordered list a later entry equal to an earlier one is
        shadowed by it: it is taken out, and the rest keep their order."""
        a, b, c = (
            CanonicalStaticRoute(destination=f"10.{n}.0.0/16", gateway="192.0.2.9") for n in range(3)
        )
        tree = CanonicalIntent(static_routes=[a, b, a.model_copy(), c, b.model_copy()])
        assert each_entry_once(tree) == 2
        assert tree.static_routes == [a, b, c]

    def test_a_field_that_differs_is_another_entry(self) -> None:
        """Equal in every field: a metric (as a sequence number or an
        action would) makes another entry."""
        route = CanonicalStaticRoute(destination="10.0.0.0/8", gateway="192.0.2.9")
        tree = CanonicalIntent(static_routes=[route, route.model_copy(update={"metric": 5})])
        assert each_entry_once(tree) == 0

    def test_where_is_told_by_path_without_an_index(self) -> None:
        address = CanonicalIPv4Address(ip="192.0.2.1", prefix_length=24)
        tree = CanonicalIntent(
            ntp_servers=["a", "a"],
            interfaces=[
                CanonicalInterface(name="e1", ipv4_addresses=[address, address.model_copy()]),
                CanonicalInterface(name="e2", ipv4_addresses=[address.model_copy()] * 3),
            ],
        )
        where: dict[str, int] = {}
        assert each_entry_once(tree, where) == 4
        assert where == {"interfaces.ipv4_addresses": 3, "ntp_servers": 1}

    def test_no_row_where_nothing_was_stated_twice(self) -> None:
        assert stated_twice_row({}) == []
        tree = CanonicalIntent(ntp_servers=["a", "b"])
        assert each_entry_once_said(tree) == 0
        assert tree.dropped_tier3_sections == []

    def test_the_row_is_added_once_whatever_the_places(self) -> None:
        tree = CanonicalIntent(ntp_servers=["a", "a"], dns_servers=["b", "b", "b"],
                               dropped_tier3_sections=["router bgp 65000"])
        assert each_entry_once_said(tree) == 3
        assert tree.dropped_tier3_sections == [
            "router bgp 65000",
            "stated twice: 3 entry(ies) equal in every field to one stated before "
            "(dns_servers: 2, ntp_servers: 1): the device holds each once, and each is written once",
        ]

    def test_records_of_one_name_that_differ_are_both_kept(self) -> None:
        tree = CanonicalIntent(interfaces=[
            CanonicalInterface(name="e1", description="a"),
            CanonicalInterface(name="e1", description="b"),
        ])
        assert each_entry_once(tree) == 0
        assert [i.description for i in tree.interfaces] == ["a", "b"]

    def test_a_record_restated_after_another_of_its_name_is_kept(self) -> None:
        """Three stanzas of one port that say uplink, spare and uplink:
        the device ends on uplink, and so does the tree.  Folded into the
        first, the third would be taken out and the tree would end on
        spare."""
        tree = CanonicalIntent(interfaces=_restated())
        assert each_entry_once(tree) == 0
        assert _last_description(tree, "e1") == "uplink"

    def test_a_route_restated_after_another_distance_is_kept(self) -> None:
        route = CanonicalStaticRoute(destination="10.0.0.0/8", gateway="192.0.2.9")
        tree = CanonicalIntent(static_routes=[
            route, route.model_copy(update={"metric": 5}), route.model_copy(),
        ])
        assert each_entry_once(tree) == 0
        assert [r.metric for r in tree.static_routes] == [0, 5, 0]

    def test_a_block_pasted_twice_is_once(self) -> None:
        e1 = CanonicalInterface(name="e1", description="uplink")
        e2 = CanonicalInterface(name="e2", description="spare")
        tree = CanonicalIntent(interfaces=[e1, e2, e1.model_copy(), e2.model_copy()])
        assert each_entry_once(tree) == 2
        assert tree.interfaces == [e1, e2]

    def test_the_check_fails_where_the_first_is_kept_whatever_came_between(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Handed the rule as it was, each kind a thing in every field,
        the third stanza is taken out and the tree ends on spare."""
        monkeypatch.setattr(_stated_twice, "WHICH", {})
        tree = CanonicalIntent(interfaces=_restated())
        assert each_entry_once(tree) == 1
        assert _last_description(tree, "e1") == "spare"

    def test_each_identity_names_fields_of_its_kind(self) -> None:
        for kind, fields in WHICH.items():
            model = getattr(intent_module, kind)
            assert fields and set(fields) <= set(model.model_fields), kind

    def test_a_record_s_own_lists_are_read_first(self) -> None:
        """Two records that differ only by an entry one of them states
        twice are one record."""
        address = CanonicalIPv4Address(ip="192.0.2.1", prefix_length=24)
        tree = CanonicalIntent(interfaces=[
            CanonicalInterface(name="e1", ipv4_addresses=[address]),
            CanonicalInterface(name="e1", ipv4_addresses=[address, address.model_copy()]),
        ])
        assert each_entry_once(tree) == 2
        assert [len(i.ipv4_addresses) for i in tree.interfaces] == [1]

    def test_the_lists_kept_as_they_are(self) -> None:
        assert {"dropped_tier3_sections", "apply_groups"} == KEPT_AS_THEY_ARE
        tree = CanonicalIntent(dropped_tier3_sections=["x", "x"], apply_groups=["g", "g"])
        assert each_entry_once(tree) == 0
        assert tree.dropped_tier3_sections == ["x", "x"]
        assert tree.apply_groups == ["g", "g"]
