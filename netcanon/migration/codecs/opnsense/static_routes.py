"""OPNsense ``<gateways>`` and ``<staticroutes>`` for a tree's static routes.

OPNsense routes through a GATEWAY.  A ``<gateway_item>`` names an
address on an interface (a zone), and a ``<staticroutes><route>``
names the gateway it goes through by the gateway's NAME: the route's
``<gateway>`` is a key of the gateways list (core
``Routes/Route.xml``), and ``system_routing_configure`` (``system.inc``)
installs no route whose gateway is not in that list.  The default
route is the gateway whose ``<defaultgw>`` is set; there is no
``<staticroutes>`` entry for it.  Two gateways are built in, ``Null4``
and ``Null6``, and a route through one of them discards
(``system.inc``: ``-blackhole``).

The gateways are written in the legacy ``<gateways>`` element, which
the gateways model still reads (``Routing/Gateways.php``) and moves
into ``<OPNsense><Gateways>`` on upgrade (``Routing/Migrations/
M1_0_0.php``), as the rest of this output writes the legacy elements.

A gateway's interface is the zone the route names, where the output
writes it, or else the zone whose written address holds the gateway
(the longest prefix that does).  A gateway outside the subnet of the
zone the route names is an IPv4 far gateway (``<fargw>``).  A gateway
no zone holds (a next hop the source resolved through another route,
or one on an interface this output does not write) is written with no
interface, under a ``review:`` comment: OPNsense uses no gateway
without one (``Routing/Gateways.php``, ``gatewaysIndexedByName``), so
the route is in the output for the operator to finish, not lost.

**One route a destination.**  An OPNsense route has no distance, and
``system_routing_configure`` deletes each route's destination before it
adds the route, so of two routes to one destination the last one
written is the one installed: a floating backup written beside its
primary would replace it.  Of the routes to a destination in the
global table, the one written is the route that forwards with the
lowest distance (a distance the tree does not state, 0, counts as the
lowest; the first of equals), or, where none forwards, the route that
discards; the default route is one gateway a family in the same way.

What is not written, each said in a ``review:`` comment in place and a
warning of the job (:func:`.._said.review`):

* every other route to a destination: a backup, a second next hop, a
  route that discards beside one that forwards;
* a route of a VRF: OPNsense has no VRF;
* a route out of an interface alone: an OPNsense route goes through a
  gateway, and a gateway has an address;
* a route whose next hop is not of its destination's family;
* the description of a default route, which is a gateway.

A route's metric is not written: an OPNsense route has none (a
gateway's priority chooses among default gateways).  The capability
matrix says so (``/routing/static-route/metric``).
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable, Mapping, Sequence, Set
from xml.etree import ElementTree as ET

from ..._comments import comment_text
from ..._said import review
from ...canonical.intent import CanonicalInterface, CanonicalStaticRoute
from ...limits import ticked
from .._xml_text import count_ahead, counted

#: OPNsense's built-in gateways of a route that discards, by family.
NULL_GATEWAYS: Mapping[int, str] = {4: "Null4", 6: "Null6"}

#: The longest name a gateway takes (core ``Routing/Gateways.xml``:
#: ``^[a-zA-Z0-9_\-]{1,32}$``).
_NAME_MAX = 32

_Network = ipaddress.IPv4Network | ipaddress.IPv6Network
_Address = ipaddress.IPv4Address | ipaddress.IPv6Address


def _comment(text: str) -> ET.Comment:
    return ET.Comment(f" {comment_text('review: ' + text, 'xml')} ")


def _is_address(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


class _Zones:
    """The zones this output writes, found by the name of their
    interface and by the address each one's interface is written with
    (the first IPv4 and the first IPv6 address: a zone takes one of
    each)."""

    def __init__(self, zones: Iterable[tuple[str, CanonicalInterface]]) -> None:
        self.by_name: dict[str, tuple[str, list[_Network]]] = {}
        # By (family, prefix length), then by network: the first zone
        # written on a network has it.
        self._by_length: dict[tuple[int, int], dict[_Network, str]] = {}
        for tag, iface in zones:
            networks = [
                ipaddress.ip_interface(f"{first.ip}/{first.prefix_length}").network
                for first in (iface.ipv4_addresses[:1] + iface.ipv6_addresses[:1])
                if _is_address(first.ip)
            ]
            self.by_name.setdefault(iface.name, (tag, networks))
            for network in networks:
                self._by_length.setdefault(
                    (network.version, network.prefixlen), {},
                ).setdefault(network, tag)
        self._lengths = sorted(self._by_length, key=lambda key: -key[1])

    def holding(self, address: _Address) -> str | None:
        """The zone whose written address holds *address*, by the
        longest prefix that does."""
        for version, length in self._lengths:
            if version != address.version:
                continue
            network = ipaddress.ip_network(f"{address}/{length}", strict=False)
            zone = self._by_length[(version, length)].get(network)
            if zone is not None:
                return zone
        return None


class _Gateways:
    """The ``<gateway_item>`` elements, one an address.  *defaults* are
    the addresses a default route goes to, whose elements (``default_of``)
    are told so when the route is met; any other is whole when made."""

    def __init__(self, defaults: Set[_Address] = frozenset()) -> None:
        self.items: list[ET.Element] = []
        self.default_of: dict[_Address, ET.Element] = {}
        self._defaults = defaults
        self._by_address: dict[_Address, str] = {}
        self._names: set[str] = set()
        # The number each base was last given: each before it is taken.
        self._last: dict[str, int] = {}

    def _name(self, zone: str | None) -> str:
        base = f"{zone.upper()}_GW"[:_NAME_MAX] if zone else "GW"
        name, n = base, self._last.get(base, 1)
        while name in self._names:
            n += 1
            suffix = f"_{n}"
            name = base[: _NAME_MAX - len(suffix)] + suffix
        self._names.add(name)
        self._last[base] = n
        return name

    def known(self, address: _Address) -> str | None:
        """The name of the gateway of *address*, where it is written."""
        return self._by_address.get(address)

    def add(self, address: _Address, zone: str | None, far: bool) -> str:
        item = ET.Element("gateway_item")
        name = self._name(zone)
        ET.SubElement(item, "name").text = name
        if zone is None:
            item.append(_comment(review(
                f"gateway {name}: no interface of this output is on the "
                f"subnet of {address}, so it is written with no interface, "
                f"and OPNsense uses no gateway without one: choose the "
                f"interface it is reached through"
            )))
        else:
            ET.SubElement(item, "interface").text = zone
        ET.SubElement(item, "gateway").text = str(address)
        ET.SubElement(item, "ipprotocol").text = (
            "inet6" if address.version == 6 else "inet"
        )
        if far:
            ET.SubElement(item, "fargw").text = "1"
        if address in self._defaults:
            self.default_of[address] = item
        count_ahead(item, 2, last=address not in self._defaults)
        self.items.append(item)
        self._by_address[address] = name
        return name


def _place(route: CanonicalStaticRoute) -> str:
    if route.discards:
        return f"static route to {route.destination} that discards"
    hop = route.gateway or route.interface
    return f"static route to {route.destination}" + (f" via {hop}" if hop else "")


def _distance(metric: int) -> str:
    return f"distance {metric}" if metric else "no distance stated"


def _key(destination: _Network, written: str) -> str:
    """The destination of a route, as a key: the network's own text, which
    states its family, its number and its length.  Where the route has it
    written that way, *written* itself, so that no second copy is held."""
    text = str(destination)
    return written if text == written else text


def _rank(route: CanonicalStaticRoute) -> tuple[int, int]:
    """Lower is chosen: a route that forwards before one that discards,
    then by distance (not stated, 0, the lowest)."""
    return (1 if route.discards else 0, route.metric)


def _destination(route: CanonicalStaticRoute) -> _Network | None:
    try:
        return ipaddress.ip_network(route.destination, strict=False)
    except ValueError:
        return None


def _why_not_written(
    route: CanonicalStaticRoute, destination: _Network | None,
) -> str | None:
    """Why *route* is not written whatever else the tree holds, or
    ``None``."""
    if route.vrf:
        return f"a route of the VRF {route.vrf}, and OPNsense has no VRF"
    if destination is None:
        return "a destination that is not a network"
    if route.discards:
        return None
    if not route.gateway:
        return (
            f"a route out of {route.interface} alone, and an OPNsense route "
            f"goes through a gateway, which has an address"
        )
    if not _is_address(route.gateway):
        return "a next hop that is not an address"
    if ipaddress.ip_address(route.gateway).version != destination.version:
        return (
            "a next hop of another address family than its destination, and "
            "OPNsense takes a gateway of the route's own family"
        )
    return None


def _why_not_chosen(
    candidate: CanonicalStaticRoute, chosen: CanonicalStaticRoute,
) -> str:
    """Why *candidate* is not written beside *chosen*, the route of its
    destination that is."""
    if candidate.discards:
        return (
            "a route that discards beside a route of its destination that "
            "forwards, and OPNsense installs one route a destination, with "
            "no distance to put it under the next hop"
        )
    if candidate.metric != chosen.metric:
        return (
            f"a backup route ({_distance(candidate.metric)}) beside the "
            f"route via {chosen.gateway} ({_distance(chosen.metric)}), "
            f"and OPNsense installs one route a destination, with no distance "
            f"to keep it the backup"
        )
    return (
        f"a second next hop of its destination beside {chosen.gateway}, "
        f"and OPNsense installs one route a destination"
    )


def render_routes(
    root: ET.Element,
    routes: Sequence[CanonicalStaticRoute],
    zones: Iterable[tuple[str, CanonicalInterface]],
) -> None:
    """Write *routes* into *root* as ``<gateways>`` and
    ``<staticroutes>``.

    Args:
        root: The ``<opnsense>`` element.
        routes: The tree's static routes, in order.
        zones: Each zone this output writes: its tag and the interface
            it is written from.
    """
    # The destination of each route, or None for one that is not written
    # whatever else the tree holds; and the place in *routes* of the
    # route chosen for each.
    keys: list[str | None] = []
    chosen: dict[str, int] = {}
    for at, route in enumerate(ticked(routes)):
        destination = _destination(route)
        if destination is None or _why_not_written(route, destination) is not None:
            keys.append(None)
            continue
        key = _key(destination, route.destination)
        keys.append(key)
        held = chosen.get(key)
        if held is None or _rank(route) < _rank(routes[held]):
            chosen[key] = at

    found = _Zones(zones)
    gateways = _Gateways({
        ipaddress.ip_address(routes[at].gateway)
        for key, at in chosen.items()
        if key.endswith("/0") and not routes[at].discards
    })
    entries: list[ET.Element] = []

    def left_out(route: CanonicalStaticRoute, why: str) -> None:
        entries.append(_comment(review(f"{_place(route)}: {why}; not written")))

    for at, key in counted(enumerate(keys), entries, 2):
        route = routes[at]
        if key is None:
            left_out(route, _why_not_written(route, _destination(route)) or "")
            continue
        if chosen[key] != at:
            left_out(route, _why_not_chosen(route, routes[chosen[key]]))
            continue
        if route.discards:
            entry = ET.Element("route")
            ET.SubElement(entry, "network").text = route.destination
            ET.SubElement(entry, "gateway").text = NULL_GATEWAYS[6 if ":" in key else 4]
            if route.description:
                ET.SubElement(entry, "descr").text = route.description
            entries.append(entry)
            continue
        address = ipaddress.ip_address(route.gateway)
        gateway = gateways.known(address)
        if gateway is None:
            named = found.by_name.get(route.interface) if route.interface else None
            if named is not None:
                zone, networks = named
                far = not address.is_link_local and not any(
                    address in network for network in networks
                    if network.version == address.version
                )
                if far and address.version == 6:
                    left_out(
                        route,
                        f"a gateway outside the subnet of {route.interface}, "
                        f"and OPNsense takes a far gateway for IPv4 only",
                    )
                    continue
            else:
                zone, far = found.holding(address), False
            gateway = gateways.add(address, zone, far)
        if key.endswith("/0"):
            item = gateways.default_of[address]
            ET.SubElement(item, "defaultgw").text = "1"
            if route.description:
                # The default route is a gateway, and what a gateway's
                # <descr> says is the gateway's.
                item.append(_comment(review(
                    f"{_place(route)}: its description is not written, and "
                    f"OPNsense's default route is a gateway"
                )))
            continue
        entry = ET.Element("route")
        ET.SubElement(entry, "network").text = route.destination
        ET.SubElement(entry, "gateway").text = gateway
        if route.description:
            ET.SubElement(entry, "descr").text = route.description
        entries.append(entry)

    if gateways.items:
        gateways_el = ET.SubElement(root, "gateways")
        gateways_el.extend(gateways.items)
    if entries:
        routes_el = ET.SubElement(root, "staticroutes")
        routes_el.extend(entries)
