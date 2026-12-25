"""One route is written for each destination, through one gateway for
each next hop, and each gateway has a name of its own.

A destination is a network of one address family, with one number and
one length: two routes share one only where all three are the same,
however each config writes it.
"""

from __future__ import annotations

import ipaddress
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest

from netcanon.migration._one_value import _free_name, _rename_vrfs
from netcanon.migration.canonical.intent import DISCARD_HOP, CanonicalStaticRoute
from netcanon.migration.codecs._xml_text import xml_text
from netcanon.migration.codecs.opnsense.static_routes import (
    _Gateways,
    _key,
    render_routes,
)


def _route(destination: str, gateway: str = "", **more: object) -> CanonicalStaticRoute:
    return CanonicalStaticRoute(destination=destination, gateway=gateway, **more)


def _output(routes: list[CanonicalStaticRoute]) -> ET.Element:
    """What is written for *routes*, read again with its comments."""
    root = ET.Element("opnsense")
    render_routes(root, routes, [])
    return ET.fromstring(
        xml_text(root), ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)),
    )


def _written(*routes: CanonicalStaticRoute) -> tuple[list[str], list[str], list[str]]:
    """The networks written, the next hops of the default routes, and
    the comments, each in order."""
    root = _output(list(routes))
    return (
        [r.findtext("network") or "" for r in root.iterfind("staticroutes/route")],
        [g.findtext("gateway") or "" for g in root.iterfind("gateways/gateway_item")
         if g.findtext("defaultgw") == "1"],
        [c.text or "" for c in root.iter(ET.Comment)
         if "not written" in (c.text or "")],
    )


@pytest.mark.parametrize(("one", "other"), [
    (("10.0.0.0/8", "192.0.2.1"), ("10.0.0.0/16", "192.0.2.2")),
    (("10.0.0.0/24", "192.0.2.1"), ("10.0.0.0/25", "192.0.2.2")),
    (("2001:db8::/32", "2001:db8:f::1"), ("2001:db8::/48", "2001:db8:f::2")),
    # One number and one length, in two families.
    (("10.0.0.0/32", "192.0.2.1"), ("::a00:0/32", "2001:db8:f::1")),
])
def test_two_destinations_are_two_routes(
    one: tuple[str, str], other: tuple[str, str],
) -> None:
    for pair in ((one, other), (other, one)):
        networks, _, left_out = _written(*(_route(*r) for r in pair))
        assert networks == [r[0] for r in pair]
        assert left_out == []


def test_the_default_route_of_each_family() -> None:
    _, hops, left_out = _written(
        _route("0.0.0.0/0", "192.0.2.1"), _route("::/0", "2001:db8:f::1"),
    )
    assert hops == ["192.0.2.1", "2001:db8:f::1"]
    assert left_out == []


@pytest.mark.parametrize("again", [
    "10.0.0.0/24", "10.0.0.9/24", "10.0.0.0/255.255.255.0",
])
def test_one_destination_written_two_ways_is_one(again: str) -> None:
    networks, _, left_out = _written(
        _route("10.0.0.0/24", "192.0.2.1", metric=5),
        _route(again, "192.0.2.2", metric=1),
    )
    assert networks == [again]  # the lower distance, as its route writes it
    assert len(left_out) == 1 and "a backup route (distance 5)" in left_out[0]


def test_one_record_met_twice_is_written_once() -> None:
    route = _route("10.0.0.0/24", "192.0.2.1")
    networks, _, left_out = _written(route, route)
    assert networks == ["10.0.0.0/24"]
    assert len(left_out) == 1 and "a second next hop" in left_out[0]


def test_a_route_that_discards_gives_way_in_either_order() -> None:
    discards = _route("10.0.0.0/24", interface=DISCARD_HOP)
    forwards = _route("10.0.0.0/24", "192.0.2.1", metric=250)
    for pair in ((discards, forwards), (forwards, discards)):
        root = ET.Element("opnsense")
        root = _output(list(pair))
        assert [r.findtext("gateway") for r in root.iterfind("staticroutes/route")] == ["GW"]


def test_the_key_is_the_routes_own_text_where_it_can_be() -> None:
    written = "".join(["10.0.0.", "0/24"])  # not the text of another object
    assert _key(ipaddress.ip_network(written), written) is written
    assert _key(ipaddress.ip_network("10.0.0.9/24", strict=False), "10.0.0.9/24") == written


class _Asked(set):
    """A set that counts how often it is asked for a member."""

    asked = 0

    def __contains__(self, item: object) -> bool:
        self.asked += 1
        return super().__contains__(item)


def _first_free(base: str, taken: set[str]) -> str:
    """The rule for a name, from its first number each time."""
    name, n = base, 1
    while name in taken:
        n += 1
        name = base[: 32 - len(f"_{n}")] + f"_{n}"
    return name


def test_a_gateway_has_the_first_free_name() -> None:
    # The last three are one name once they are cut to make room for a
    # number, so one base can take a number of another.
    zones = [None, "opt1", "a" * 29, "a" * 30, "a" * 28 + "b"]
    gateways, taken = _Gateways(), set[str]()
    for step in range(400):
        zone = zones[(step * step + step // 7) % len(zones)]
        base = f"{zone.upper()}_GW"[:32] if zone else "GW"
        name = _first_free(base, taken)
        taken.add(name)
        assert gateways._name(zone) == name


@pytest.mark.parametrize("order", [1, -1])
def test_a_name_that_is_taken_is_not_given(order: int) -> None:
    gateways = _Gateways()
    taken = ["GW", "GW_2", "GW_4", "GW_7"][::order]
    gateways._names.update(taken)
    assert [gateways._name(None) for _ in range(5)] == [
        "GW_3", "GW_5", "GW_6", "GW_8", "GW_9",
    ]


def test_a_gateways_name_is_found_in_one_step() -> None:
    gateways = _Gateways()
    gateways._names = asked = _Asked()
    names = {gateways._name(None) for _ in range(500)}
    assert len(names) == 500
    assert asked.asked <= 2 * 500


def _vrfs(names: list[str]) -> list[str]:
    tree = SimpleNamespace(
        interfaces=[], static_routes=[], evpn_type5_routes=[],
        routing_instances=[SimpleNamespace(name=n) for n in names],
    )
    _rename_vrfs(tree, lambda name: " " in (name or "") or "\t" in (name or ""), "one word")
    return [r.name for r in tree.routing_instances]


def test_a_renamed_vrf_has_the_first_free_name() -> None:
    assert _vrfs(["a b", "a\tb", "a_b_2", "a  b", "a_b", "c d", "a \tb"]) == [
        "a_b_3", "a_b_4", "a_b_2", "a_b_5", "a_b", "c_d", "a_b_6",
    ]


def test_a_renamed_vrfs_name_is_found_in_one_step() -> None:
    asked, following = _Asked(), dict[str, int]()
    names = {_free_name("a_b", asked, following) for _ in range(500)}
    assert len(names) == 500
    assert asked.asked <= 2 * 500
