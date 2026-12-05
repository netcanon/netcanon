"""A next hop that states no distance keeps its place beside one that
states one.

In the tree a static route's ``metric`` of 0 is "not stated", and each
renderer writes it as its TARGET's own default (5 on Junos, 10 on
FortiOS, 1 on most others).  Where a destination's next hops mix a
stated and an unstated distance, that changed which was the backup: an
IOS-XE route that states none (1 on the router) beside a floating route
of distance 3 came out on Junos at 5 beside 3, the backup in front, in
a job that said ``completed``.  The parse boundary now gives such a
next hop its SOURCE platform's default, from one table
(``netcanon/migration/_route_distances.py``).

What is checked here:

* the table, against each platform's default typed by hand from the
  vendor's page, and every public codec is in it or named with its
  reason (:data:`NO_DISTANCE`);
* each source's own grammar: the tree holds the stated distance and,
  for the next hop that states none, the platform's default -- or
  still "not stated" where the default is not established;
* every such source onto every public codec: the OUTPUT, read back
  with the target's parser, holds both distances as the source meant
  them, so the backup is still the backup; the targets that write no
  static route are a set pinned by hand, and so are those that install
  one route a destination, which write the primary alone;
* a destination none of whose next hops states a distance, and a route
  of another VRF, are left as they were.

Each check is handed the defect it is for, at the end.
"""

from __future__ import annotations

import functools

import pytest

from netcanon.migration._route_distances import (
    NOT_ESTABLISHED,
    ROUTE_THAT_STATES_NO_DISTANCE,
)
from netcanon.migration.codecs import base
from netcanon.migration.codecs.juniper_junos import parse as junos_parse
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

PUBLIC = list_public_codecs()

#: Each platform's default distance for a static route that states
#: none, typed by hand from the vendor's own page (the pages are named
#: beside the table), or NOT_ESTABLISHED where no page that could be
#: read states it.
BY_HAND: dict[str, int | str] = {
    "arista_eos": NOT_ESTABLISHED,
    "aruba_aoscx": 1,
    "aruba_aoss": 1,
    "cisco_iosxe_cli": 1,
    "cisco_iosxr": 1,
    "cisco_nxos": 1,
    "dell_os10": NOT_ESTABLISHED,
    "fortigate_cli": 10,
    "juniper_junos": 5,
    "mikrotik_routeros": NOT_ESTABLISHED,
    "vyos": 1,
}

#: The public codecs that are in no row of the table, and why.
NO_DISTANCE: dict[str, str] = {
    "cisco_iosxe": "the NETCONF parser reads no static route",
    "opnsense": "an OPNsense static route has no distance",
}

#: The targets whose output holds no static route at all.  Typed by
#: hand; each declares its routes unsupported.
WRITE_NO_ROUTE = frozenset({"cisco_iosxe"})

#: The targets that install one route a destination and have no
#: distance: the primary is written, at none, and the backup is left
#: out and said.  OPNsense deletes a route's destination before it adds
#: the route (core ``system.inc``), so a second route would replace the
#: first.
WRITE_THE_PRIMARY_ALONE = frozenset({"opnsense"})

DESTINATION = "10.9.0.0/16"
#: The next hop that states no distance, and the one that states one.
UNSTATED, STATED = "192.0.2.1", "192.0.2.2"

#: A destination whose two next hops mix a stated and an unstated
#: distance, in each source's own grammar, with the distance stated.
#: Where the platform's default is below the stated distance the next
#: hop that states none is the primary; on FortiOS (10) and Junos (5)
#: it is the backup.
SOURCES: dict[str, tuple[str, int]] = {
    "arista_eos": (
        "hostname r1\n!\ninterface Ethernet1\n   no switchport\n"
        "   ip address 192.0.2.10/24\n!\n"
        f"ip route {DESTINATION} {UNSTATED}\nip route {DESTINATION} {STATED} 3\n",
        3,
    ),
    "aruba_aoscx": (
        "hostname r1\ninterface 1/1/1\n    no shutdown\n    ip address 192.0.2.10/24\n"
        f"ip route {DESTINATION} {UNSTATED}\nip route {DESTINATION} {STATED} distance 3\n",
        3,
    ),
    "aruba_aoss": (
        'hostname "r1"\nvlan 10\n   name "ten"\n'
        "   ip address 192.0.2.10 255.255.255.0\n   exit\n"
        f"ip route 10.9.0.0 255.255.0.0 {UNSTATED}\n"
        f"ip route 10.9.0.0 255.255.0.0 {STATED} distance 3\n",
        3,
    ),
    "cisco_iosxe_cli": (
        "hostname r1\n!\ninterface GigabitEthernet0/0/0\n"
        " ip address 192.0.2.10 255.255.255.0\n!\n"
        f"ip route 10.9.0.0 255.255.0.0 {UNSTATED}\n"
        f"ip route 10.9.0.0 255.255.0.0 {STATED} 3\n!\nend\n",
        3,
    ),
    "cisco_iosxr": (
        "hostname r1\n!\ninterface GigabitEthernet0/0/0/0\n"
        " ipv4 address 192.0.2.10 255.255.255.0\n!\n"
        "router static\n address-family ipv4 unicast\n"
        f"  {DESTINATION} {UNSTATED}\n  {DESTINATION} {STATED} 3\n !\n!\nend\n",
        3,
    ),
    "cisco_nxos": (
        "hostname r1\n\ninterface Ethernet1/1\n  no switchport\n"
        "  ip address 192.0.2.10/24\n\n"
        f"ip route {DESTINATION} {UNSTATED}\nip route {DESTINATION} {STATED} 3\n",
        3,
    ),
    "dell_os10": (
        "hostname r1\n!\ninterface ethernet1/1/1\n no switchport\n"
        " ip address 192.0.2.10/24\n!\n"
        f"ip route {DESTINATION} {UNSTATED}\nip route {DESTINATION} {STATED} 3\n",
        3,
    ),
    "fortigate_cli": (
        'config system interface\n    edit "port1"\n'
        "        set ip 192.0.2.10 255.255.255.0\n    next\nend\n"
        "config router static\n"
        "    edit 1\n        set dst 10.9.0.0 255.255.0.0\n"
        f'        set gateway {UNSTATED}\n        set device "port1"\n    next\n'
        "    edit 2\n        set dst 10.9.0.0 255.255.0.0\n"
        f'        set gateway {STATED}\n        set device "port1"\n'
        "        set distance 5\n    next\nend\n",
        5,
    ),
    "juniper_junos": (
        "set interfaces ge-0/0/0 unit 0 family inet address 192.0.2.10/24\n"
        f"set routing-options static route {DESTINATION} next-hop {UNSTATED}\n"
        f"set routing-options static route {DESTINATION} "
        f"qualified-next-hop {STATED} preference 3\n",
        3,
    ),
    "mikrotik_routeros": (
        "/ip address\nadd address=192.0.2.10/24 interface=ether1\n/ip route\n"
        f"add dst-address={DESTINATION} gateway={UNSTATED}\n"
        f"add dst-address={DESTINATION} gateway={STATED} distance=3\n",
        3,
    ),
    "vyos": (
        "set interfaces ethernet eth0 address '192.0.2.10/24'\n"
        f"set protocols static route {DESTINATION} next-hop {UNSTATED}\n"
        f"set protocols static route {DESTINATION} next-hop {STATED} distance '3'\n",
        3,
    ),
}

#: The sources whose platform's default is established: onto every
#: target, both distances are as the source meant them.
FILLED = sorted(c for c in SOURCES if isinstance(BY_HAND[c], int))


def _distances(tree) -> dict[str, int]:
    """Each next hop of :data:`DESTINATION` in the global table, and its
    distance."""
    return {
        route.gateway: route.metric
        for route in tree.static_routes
        if route.destination == DESTINATION and not route.vrf
    }


@functools.cache
def _read_back(source: str, target: str) -> dict[str, int]:
    job = run_plan_with_checked_names(
        get_codec(source), get_codec(target), SOURCES[source][0], port_rename_map={},
    )
    return _distances(get_codec(target).parse(job.rendered or ""))


def _meant(source: str) -> dict[str, int]:
    """What the source's two next hops are at on the device."""
    default = BY_HAND[source]
    return {UNSTATED: default if isinstance(default, int) else 0, STATED: SOURCES[source][1]}


class TestTheTable:
    def test_it_is_what_the_vendors_say(self) -> None:
        assert ROUTE_THAT_STATES_NO_DISTANCE == BY_HAND

    def test_each_codec_is_in_the_table_or_named(self) -> None:
        assert set(ROUTE_THAT_STATES_NO_DISTANCE) | set(NO_DISTANCE) == set(PUBLIC)
        assert not set(ROUTE_THAT_STATES_NO_DISTANCE) & set(NO_DISTANCE)

    def test_the_junos_parser_gives_the_same_default(self) -> None:
        # It fills its own default earlier, where it decides a qualified
        # next hop's preference.
        assert ROUTE_THAT_STATES_NO_DISTANCE["juniper_junos"] == junos_parse._STATIC_DEFAULT_PREFERENCE

    def test_each_source_of_the_table_has_a_text_here(self) -> None:
        assert set(SOURCES) == set(ROUTE_THAT_STATES_NO_DISTANCE)


class TestEachSourceReadsItsDefault:
    @pytest.mark.parametrize("source", sorted(SOURCES))
    def test_the_tree(self, source: str) -> None:
        tree = get_codec(source).parse(SOURCES[source][0])
        assert _distances(tree) == _meant(source)

    def test_a_destination_that_states_none_is_left_as_it_was(self) -> None:
        text = (
            "hostname r1\n!\n"
            f"ip route 10.9.0.0 255.255.0.0 {UNSTATED}\n"
            f"ip route 10.9.0.0 255.255.0.0 {STATED}\n!\nend\n"
        )
        codec = get_codec("cisco_iosxe_cli")
        tree = codec.parse(text)
        assert _distances(tree) == {UNSTATED: 0, STATED: 0}
        written = [ln for ln in codec.render(tree).splitlines() if ln.startswith("ip route")]
        assert written == [
            f"ip route 10.9.0.0 255.255.0.0 {UNSTATED}",
            f"ip route 10.9.0.0 255.255.0.0 {STATED}",
        ]

    def test_a_route_of_another_vrf_is_another_destination(self) -> None:
        text = (
            "hostname r1\n!\nvrf definition RED\n address-family ipv4\n exit-address-family\n!\n"
            f"ip route vrf RED 10.9.0.0 255.255.0.0 {UNSTATED}\n"
            f"ip route 10.9.0.0 255.255.0.0 {STATED} 3\n!\nend\n"
        )
        tree = get_codec("cisco_iosxe_cli").parse(text)
        (in_red,) = [r for r in tree.static_routes if r.vrf == "RED"]
        assert in_red.metric == 0


class TestTheBackupStaysTheBackup:
    @pytest.mark.parametrize("target", PUBLIC)
    @pytest.mark.parametrize("source", FILLED)
    def test_on_every_target(self, source: str, target: str) -> None:
        back = _read_back(source, target)
        if target in WRITE_NO_ROUTE:
            assert back == {}
        elif target in WRITE_THE_PRIMARY_ALONE:
            meant = _meant(source)
            primary = min(meant, key=meant.__getitem__)
            assert back == {primary: 0}
        else:
            assert back == _meant(source)

    def test_the_targets_that_write_no_route(self) -> None:
        assert {t for t in PUBLIC if not _read_back("cisco_iosxe_cli", t)} == WRITE_NO_ROUTE

    def test_the_targets_that_write_one_route(self) -> None:
        assert {
            t for t in PUBLIC if len(_read_back("cisco_iosxe_cli", t)) == 1
        } == WRITE_THE_PRIMARY_ALONE


# ---------------------------------------------------------------------------
# Each check, handed what it is for
# ---------------------------------------------------------------------------


class TestTheChecksSeeTheDefect:
    def test_without_the_fill_the_backup_comes_first_on_junos(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # What every job did up to 0.8.1: "not stated" was written as
        # the target's default, 5 on Junos, beside the floating 3.
        monkeypatch.setattr(base, "fill_unstated_distances", lambda tree, codec_name: None)
        job = run_plan_with_checked_names(
            get_codec("cisco_iosxe_cli"), get_codec("juniper_junos"),
            SOURCES["cisco_iosxe_cli"][0], port_rename_map={},
        )
        back = _distances(get_codec("juniper_junos").parse(job.rendered or ""))
        assert back != _meant("cisco_iosxe_cli")
        assert back[UNSTATED] > back[STATED]

    def test_without_the_fill_the_tree_holds_not_stated(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(base, "fill_unstated_distances", lambda tree, codec_name: None)
        tree = get_codec("cisco_iosxe_cli").parse(SOURCES["cisco_iosxe_cli"][0])
        assert _distances(tree) != _meant("cisco_iosxe_cli")
