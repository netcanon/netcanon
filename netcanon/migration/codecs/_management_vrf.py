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
``Mgmt-vrf``, and NX-OS takes its own in ``management`` alone.

A name is compared as it is written: a VRF ``Management`` on a platform
that has a ``management`` is another one until a page says otherwise.
"""
from __future__ import annotations

import ipaddress
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from .._said import review
from ..canonical.intent import CanonicalInterface, CanonicalStaticRoute
from ._helpers import a_few_named, ticked

__all__ = ["ManagementVrfs", "routes_by_interface"]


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
    """

    platform: str
    is_the_port: Callable[[str], bool]
    closed: Mapping[str, str] = field(default_factory=dict)
    open: frozenset[str] = frozenset()
    own: str = ""
    alone: str = ""

    def says(
        self, iface: CanonicalInterface, routes: Sequence[str] = (),
    ) -> str:
        """The words of the review line of *iface*, which the output puts
        in its VRF, or ``""`` where none is due.

        Args:
            iface: The interface, with the VRF the output writes.
            routes: The destinations of the routes that go with it when
                it is put in another VRF, where the output writes them in
                a form of the management VRF's own
                (:func:`routes_by_interface`).
        """
        vrf = iface.vrf
        if self.is_the_port(iface.name):
            return self._of_the_port(iface)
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


    def _of_the_port(self, iface: CanonicalInterface) -> str:
        """The same of *iface*, the management port: due where its VRF is
        not the platform's own."""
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
