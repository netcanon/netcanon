"""An interface that is not the management port, in the VRF a platform has
for that port, and the management port in a VRF that is not that one.

Some platforms have a VRF of their own for the management port, under a
name of its own: ``management`` on NX-OS and Dell OS10, ``mgmt`` on
AOS-CX, ``Mgmt-vrf`` and ``Mgmt-intf`` on IOS-XE, ``mgmt_junos`` on Junos.
A source on which such a name is any other VRF's can have a front port, a
VLAN interface or a loopback in it, and the output then puts that
interface in the target's own.  Whether the target takes it is said where
a page says it, and said to be unknown where none was found; the line is
written either way, so that the interface is in the VRF the source gives.
The same goes for the other half: a Catalyst's management port is in
``Mgmt-vrf``, and NX-OS takes its own in ``management`` alone.  Where the
port is all there is in its VRF, and pages show how the target writes its
own, the port and its routes are moved there (:meth:`ManagementVrfs.moved`).

A name is compared as it is written: a VRF ``Management`` on a platform
that has a ``management`` is another one until a page says otherwise.
"""
from __future__ import annotations

import ipaddress
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TypeVar

from .._global_table import GLOBAL_TABLE
from .._said import review
from ..canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalRoutingInstance,
    CanonicalStaticRoute,
)
from ._helpers import L3_INSTANCE_TYPES, a_few_named, ticked

__all__ = ["ManagementVrfs", "give_the_port_its_vrf", "routes_by_interface", "states_an_address"]

_InAVrf = TypeVar("_InAVrf", CanonicalInterface, CanonicalStaticRoute)


@dataclass(frozen=True)
class ManagementVrfs:
    """The VRFs *platform* has for its management port.

    Attributes:
        platform: The platform's name, for a reader.
        is_the_port: Whether a name is its management port's.
        closed: Its VRFs that take no other interface, each with whose
            word that is.
        open: Its VRFs of which no page read says whether they do.
        own: The VRF of the port, where the platform has one name for it
            and may take the port in no other; ``""`` where an operator
            names it (EOS, IOS XR) or the renderer says it (Junos).
        alone: With whose word the port can be in no VRF but *own*;
            ``""`` where no page read says whether it can.
        moves: Whether pages show how the port and its routes are written
            in *own*, so that a renderer may move them there from a VRF
            the source names.  From one it names on no line they move
            either way (:meth:`moved`).
    """

    platform: str
    is_the_port: Callable[[str], bool]
    closed: Mapping[str, str] = field(default_factory=dict)
    open: frozenset[str] = frozenset()
    own: str = ""
    alone: str = ""
    moves: bool = False

    def moved(self, tree: CanonicalIntent) -> tuple[CanonicalIntent, str]:
        """*tree* with the management port, and the static routes of its
        VRF, in the platform's own VRF for that port.

        Nothing moves, and the line of :meth:`says` stays, unless the
        port is all there is in its VRF: no other interface, no RD,
        route-target, L3 VNI or type-5 route, and no route that joins it
        to another VRF through an interface.  Nor where the source has a
        VRF of the platform's own name beside it, declared or not, in any
        letter case: the two would be one.

        Args:
            tree: The tree to render.  It is not changed.

        Returns:
            The tree to render from here on, and the VRF the port was in,
            ``""`` where nothing moved, or where nothing is to be said of
            it: the port states no address, and its VRF has no route, or
            the source names the VRF on no line, being where its platform
            keeps the port, as *own* is here.
        """
        ports = [i for i in ticked(tree.interfaces) if self.is_the_port(i.name)]
        if len(ports) != 1 or ports[0].vrf in ("", self.own):
            return tree, ""
        if not (self.moves or ports[0]._vrf_unstated):
            return tree, ""
        port, old = ports[0], ports[0].vrf
        if self._is_shared(tree, port):
            return tree, ""

        def there(records: Iterable[_InAVrf]) -> list[_InAVrf]:
            return [
                record.model_copy(update={"vrf": self.own}) if record.vrf == old else record
                for record in ticked(records)
            ]

        return tree.model_copy(update={
            "interfaces": there(tree.interfaces),
            "static_routes": there(tree.static_routes),
            "routing_instances": [
                instance.model_copy(update={"name": self.own})
                if instance.name == old else instance
                for instance in ticked(tree.routing_instances)
            ],
        }), "" if port._vrf_unstated or self._is_idle(tree, port) else old

    @staticmethod
    def _is_idle(tree: CanonicalIntent, port: CanonicalInterface) -> bool:
        """Whether *port* states no address, and nothing is routed in its
        VRF: which VRF the output has it in then changes nothing."""
        return not (states_an_address(port) or _is_routed_in(tree, port.vrf))

    def _is_shared(self, tree: CanonicalIntent, port: CanonicalInterface) -> bool:
        """Whether the VRF of *port* holds more than the port and its
        routes, or cannot be told from another VRF of *tree*."""
        old = port.vrf
        names = {old}
        for iface in ticked(tree.interfaces):
            if iface.vrf == old and iface is not port:
                return True
            names.add(iface.vrf)
        for instance in ticked(tree.routing_instances):
            if instance.name == old and (
                instance.instance_type not in L3_INSTANCE_TYPES
                or instance.route_distinguisher or instance.rt_imports
                or instance.rt_exports or instance.l3_vni is not None
            ):
                return True
            names.add(instance.name)
        for advertised in ticked(tree.evpn_type5_routes):
            if advertised.vrf == old:
                return True
            names.add(advertised.vrf)
        for route in ticked(tree.static_routes):
            # Out of the port from another VRF, or out of another
            # interface from this one.
            if route.interface and not route.discards and (
                (route.vrf == old) != self.is_the_port(route.interface)
            ):
                return True
            names.add(route.vrf)
        alike = {old.lower(), self.own.lower()}
        return any(name.lower() in alike for name in names - {old})

    def with_the_global_table_named(
        self, tree: CanonicalIntent, codec_name: str,
    ) -> CanonicalIntent:
        """*tree* with the management port in the VRF by whose name the
        platform calls its global table, where a line of the source states
        that table for the port.

        For a platform that has the port in *own* with no line: without
        the name the output would say the port is there.

        Args:
            tree: The tree to render.  It is not changed.
            codec_name: The codec that renders it, for the name.
        """
        name = GLOBAL_TABLE[codec_name].name
        if not any(self._is_named_global(i) for i in ticked(tree.interfaces)):
            return tree
        return tree.model_copy(update={"interfaces": [
            iface.model_copy(update={"vrf": name}) if self._is_named_global(iface) else iface
            for iface in ticked(tree.interfaces)
        ]})

    def _is_named_global(self, iface: CanonicalInterface) -> bool:
        """Whether *iface* is the management port, and its config states
        the global table for it."""
        return iface._named_global and not iface.vrf and self.is_the_port(iface.name)

    def says(
        self, iface: CanonicalInterface, routes: Sequence[str] = (), moved_from: str = "",
    ) -> str:
        """The words of the review line of *iface*, which the output puts
        in its VRF, or ``""`` where none is due.

        Args:
            iface: The interface, with the VRF the output writes.
            routes: The destinations of the routes that go with it when
                it is put in another VRF, where the output writes them in
                a form of the management VRF's own
                (:func:`routes_by_interface`).
            moved_from: The VRF the source has the management port in,
                where the output has it in another (:meth:`moved`).
        """
        vrf = iface.vrf
        if self.is_the_port(iface.name):
            return self._of_the_port(iface, moved_from)
        if vrf not in self.open and vrf not in self.closed:
            return ""
        why = (
            f"{self.closed[vrf]} no other interface can be in it -- put it"
            if vrf in self.closed else
            "no page found says whether another interface can be in it -- check that, "
            "or put it"
        )
        moves = (
            f", and its {'routes' if len(routes) > 1 else 'route'} "
            f"({a_few_named(routes)}) with it" if routes else ""
        )
        return review(
            f"VRF {vrf} is the one {self.platform} has for its management port, and "
            f"{why} in a VRF of another name{moves}",
            f"interface {iface.name}",
        )


    def _of_the_port(self, iface: CanonicalInterface, moved_from: str) -> str:
        """The same of *iface*, the management port: due where its VRF is
        not the platform's own, or was not in the source, a line of which
        may have the port in the global table."""
        if moved_from:
            return review(
                f"the source has the port in VRF {moved_from}; the port and the static "
                f"routes of that VRF are written in {self.own}, the VRF {self.platform} "
                "has for it",
                f"interface {iface.name}",
            )
        if self.alone and self._is_named_global(iface) and states_an_address(iface):
            return review(
                f"the source has the port in the global table; {self.platform} has it in "
                f"{self.own}, {self.alone} in no other, so the routes of the global table, a "
                f"default route too, do not serve it -- state its routes in VRF {self.own}",
                f"interface {iface.name}",
            )
        if not self.own or iface.vrf in ("", self.own):
            return ""
        why = (
            f"{self.alone} takes the port in no other -- put"
            if self.alone else
            "no page found says whether it takes the port in this one -- check that, or put"
        )
        return review(
            f"{self.platform} has a VRF of its own for the management port, {self.own}, "
            f"and {why} the port and any routes of VRF {iface.vrf} there",
            f"interface {iface.name}",
        )


def states_an_address(port: CanonicalInterface) -> bool:
    """Whether *port* has an address, or takes one from the network."""
    return bool(
        port.ipv4_addresses or port.ipv6_addresses
        or port.dhcp_client or port.dhcp_client_v6
    )


def _is_routed_in(tree: CanonicalIntent, vrf: str) -> bool:
    """Whether *tree* has a static route in *vrf*."""
    return any(route.vrf == vrf for route in ticked(tree.static_routes))


def give_the_port_its_vrf(
    intent: CanonicalIntent, port: CanonicalInterface, vrf: str, *, routed: bool = False,
) -> None:
    """Put *port*, the management port of the config *intent* is parsed
    from, in *vrf*, which its platform has it in with no line that says so.

    A VRF the config states on the port wins.  A port that states no
    address, where nothing is routed in *vrf*, is left in none: the config
    says nothing of the VRF then, and neither does an output.  A port in
    *vrf*, by a line or by this, has the VRF's record too, since a platform
    declares its own nowhere and most targets need it declared.

    Args:
        intent: The tree of the config, with its interfaces, routes and
            routing instances.  Changed.
        port: One of its interfaces.
        vrf: The platform's own VRF for the port.
        routed: Whether the port has a gateway the tree does not hold yet.
    """
    if not port.vrf:
        if not (routed or states_an_address(port) or _is_routed_in(intent, vrf)):
            return
        port.vrf = vrf
        port._vrf_unstated = True
    if port.vrf == vrf and all(ri.name != vrf for ri in ticked(intent.routing_instances)):
        intent.routing_instances.append(CanonicalRoutingInstance(name=vrf))


def routes_by_interface(
    interfaces: Iterable[CanonicalInterface],
    routes: Iterable[CanonicalStaticRoute],
    is_the_port: Callable[[str], bool],
) -> dict[str, list[str]]:
    """The destinations of *routes* by the interface, in the VRF of the
    route, whose IPv4 network the gateway is on.

    Args:
        interfaces: The interfaces of the output.
        routes: Routes that all are in one VRF.
        is_the_port: Whether a name is the management port's: a route
            whose gateway is on a network of that port needs no other.

    Returns:
        The destinations by the interface's name.  A gateway on the
        network of two interfaces is the first one's.
    """
    routes = list(routes)
    if not routes:
        return {}
    # Each network, by its length and its first address.
    on: dict[tuple[int, int], str] = {}
    the_ports: set[tuple[int, int]] = set()
    for iface in ticked(interfaces):
        if iface.vrf != routes[0].vrf:
            continue
        for addr in iface.ipv4_addresses:
            place = _place(addr.ip, addr.prefix_length)
            if place is None:
                continue
            on.setdefault(place, iface.name)
            if is_the_port(iface.name):
                the_ports.add(place)
    lengths = sorted({length for length, _ in on}, reverse=True)
    found: dict[str, list[str]] = {}
    for route in ticked(routes):
        places = [
            place for length in lengths
            if (place := _place(route.gateway, length)) is not None and place in on
        ]
        if places and the_ports.isdisjoint(places):
            found.setdefault(on[places[0]], []).append(route.destination)
    return found


def _place(address: str, length: int) -> tuple[int, int] | None:
    """The network of *length* bits that *address* is on, or ``None``
    where it is no IPv4 address."""
    try:
        number = int(ipaddress.IPv4Address(address))
    except ValueError:
        return None
    return length, number >> (32 - length)
