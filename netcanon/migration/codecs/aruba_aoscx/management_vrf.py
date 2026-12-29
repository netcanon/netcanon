"""The VRF of the management port of an AOS-CX switch, which no line of its
config states, and that VRF's default route.

``interface mgmt`` prints no ``vrf attach``, and no ``vrf mgmt`` declares
the VRF; its gateway is ``default-gateway <address>`` in the port's own
stanza.  That the port is in a VRF called ``mgmt``, and that the gateway is
the default route of that VRF, is INFERRED: no page read says it in so many
words.  It rests on three things.  Every committed input with the port has
it with no VRF line.  The services of the switch name the VRF (``ntp vrf
mgmt``, ``ssh server vrf mgmt``) with nothing that declares it.  And HPE's
guide for Central, read as a search excerpt, gives the gateway as the route
of the Management VRF that becomes the port's default gateway.

A ``vrf attach`` that a config does state on the port wins over it.
"""
from __future__ import annotations

import ipaddress
import re
from collections.abc import Sequence

from ..._said import review_line
from ...canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalRoutingInstance,
    CanonicalStaticRoute,
)
from ...limits import ticked
from .._helpers import a_few_named
from .management_plane import DEFAULT_VRF

__all__ = [
    "MANAGEMENT_VRF",
    "ManagementRoutes",
    "give_the_management_vrf",
    "is_the_management_port",
    "read_the_gateway",
]

#: The VRF of the management port.
MANAGEMENT_VRF = "mgmt"
#: The default route of each family, as ``default-gateway`` is one.
_DEFAULT_ROUTE = {4: "0.0.0.0/0", 6: "::/0"}
#: ``default-gateway <address>`` in the stanza of the port.
_GATEWAY_RE = re.compile(
    r"^[^\S\n]+default-gateway[^\S\n]+(\S+)[^\S\n]*$", re.IGNORECASE,
)


def is_the_management_port(name: str) -> bool:
    """Whether *name* is the management port's."""
    return name.lower() == "mgmt"


def read_the_gateway(name: str, line: str, gateways: dict[int, str]) -> bool:
    """Read *line* of the interface *name* as the management port's gateway,
    into *gateways* by its family, and say whether it is read.

    Not read: a gateway of another interface, a word that is no address of a
    router, an IPv6 link-local address (a route needs an interface with it),
    and a second gateway of a family.
    """
    found = _GATEWAY_RE.match(line)
    if found is None or not is_the_management_port(name):
        return False
    try:
        address = ipaddress.ip_address(found.group(1))
    except ValueError:
        return False
    if address.is_unspecified or address.is_multicast or (
        address.version == 6 and address.is_link_local
    ):
        return False
    return gateways.setdefault(address.version, str(address)) == str(address)


def _states_an_address(port: CanonicalInterface) -> bool:
    """Whether *port* has an address, or takes one from the network."""
    return bool(
        port.ipv4_addresses or port.ipv6_addresses
        or port.dhcp_client or port.dhcp_client_v6
    )


def give_the_management_vrf(intent: CanonicalIntent, gateways: dict[int, str]) -> None:
    """Put the management port of *intent* in the VRF ``mgmt``, unless it
    states another, and *gateways* in its VRF as default routes.

    A port that states no address, where nothing is routed in ``mgmt``, is
    left in no VRF: the config says nothing of the VRF then, and neither
    does an output.
    """
    port = next(
        (i for i in ticked(intent.interfaces) if is_the_management_port(i.name)), None,
    )
    if port is None:
        return
    if not port.vrf:
        if not (
            gateways or _states_an_address(port)
            or any(r.vrf == MANAGEMENT_VRF for r in ticked(intent.static_routes))
        ):
            return
        port.vrf = MANAGEMENT_VRF
        port._vrf_unstated = True
        if all(ri.name != MANAGEMENT_VRF for ri in ticked(intent.routing_instances)):
            intent.routing_instances.append(CanonicalRoutingInstance(name=MANAGEMENT_VRF))
    vrf = "" if port.vrf == DEFAULT_VRF else port.vrf
    for family, gateway in sorted(gateways.items()):
        destination = _DEFAULT_ROUTE[family]
        if not any(
            (r.vrf, r.destination, r.gateway) == (vrf, destination, gateway)
            for r in ticked(intent.static_routes)
        ):
            intent.static_routes.append(CanonicalStaticRoute(
                destination=destination, gateway=gateway, vrf=vrf,
            ))


class ManagementRoutes:
    """How an output writes the VRF ``mgmt`` of the management port of
    *tree*: with no line for the VRF, and its default route in the port's
    stanza.

    Attributes:
        gateways: The ``default-gateway`` lines of the port's stanza.
        said: The comment lines for the routes of the VRF that are written
            ``ip route``, with no ``!``; none where the source is AOS-CX
            (*own*), which stated them.
    """

    def __init__(self, tree: CanonicalIntent, own: bool) -> None:
        port = next((
            i for i in ticked(tree.interfaces)
            if is_the_management_port(i.name) and i.vrf == MANAGEMENT_VRF
        ), None)
        self._has_the_port = port is not None
        self._written: set[int] = set()
        self.gateways: list[str] = []
        self.said: list[str] = []
        if port is None:
            return
        families: set[int] = set()
        others: list[str] = []
        for route in ticked(tree.static_routes):
            if route.vrf != MANAGEMENT_VRF:
                continue
            family = 6 if ":" in route.destination else 4
            if family not in families and _is_its_gateway(route, port, family, own):
                families.add(family)
                self._written.add(id(route))
                self.gateways.append(f"    default-gateway {route.gateway}")
            else:
                others.append(route.destination)
        if others and not own:
            self.said.append(review_line(f"vrf {MANAGEMENT_VRF}", (
                f"the source routes {a_few_named(others)} in the VRF of the management "
                "port; the one route AOS-CX is seen to have there is `default-gateway`, "
                "under `interface mgmt`, for a port with a static address, and no page "
                "found shows `ip route ... vrf mgmt` -- check that the switch takes it"
            )))

    def declares(self, stanza: Sequence[str]) -> bool:
        """Whether *stanza*, a VRF's, is to be written: that of ``mgmt`` is
        not where it states nothing and the port is in it."""
        return not self._has_the_port or list(stanza) != [f"vrf {MANAGEMENT_VRF}"]

    def is_a_gateway(self, route: CanonicalStaticRoute) -> bool:
        """Whether *route* is written ``default-gateway``."""
        return id(route) in self._written


def _is_its_gateway(
    route: CanonicalStaticRoute, port: CanonicalInterface, family: int, own: bool,
) -> bool:
    """Whether ``default-gateway`` under *port* says all of *route*, a route
    of its VRF.  Of a source that is not AOS-CX (*own*), a port that takes
    its address from the network is given none: HPE has the gateway for a
    static address."""
    if (
        route.destination != _DEFAULT_ROUTE[family] or not route.gateway
        or route.metric not in (0, 1)
        or (route.interface and not is_the_management_port(route.interface))
    ):
        return False
    if own:
        return True
    if family == 4:
        return bool(port.ipv4_addresses) and not port.dhcp_client
    return bool(port.ipv6_addresses) and not port.dhcp_client_v6
