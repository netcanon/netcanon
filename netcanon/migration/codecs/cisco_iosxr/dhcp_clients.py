"""The lines of an interface that takes its address from a DHCP server, on
IOS XR: ``ipv4 address dhcp`` and ``ipv6 address dhcp``.

By Cisco's guides:

* "DHCPv4 or DHCPv6 client can be enabled only on management and BVI
  interfaces." and "Either DHCPv4, DHCPv6, static IPv4, or static IPv6 can
  be configured on an interface." (NCS 540, IOS XR 26.1.x; the page does
  not say since which release a BVI takes one).
* "DHCP client can be enabled only on management interfaces." (XR 12000,
  IOS XR 4.3; read as a search excerpt).
* Both lines under one ``interface MgmtEth`` (NCS 1020, 24.3; read as a
  search excerpt).

By its letter the sentence on what an interface can have allows one of
the four, which the last example does not keep to.  It is taken here for
one family at a time, and for an address that is not a link-local one,
of which no page read says anything: a router has a link-local address
beside any other.

An interface can have more than one record, where a config opens its
stanza twice: its clients and its addresses are looked for by its name,
and its lines stand in one stanza.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import NamedTuple

from ..._said import review
from ...canonical.intent import CanonicalInterface
from ...limits import ticked
from .._helpers import (
    client_beside_an_address,
    has_a_global_ipv6,
    static_ipv6_by_name,
)
from .port_names import classify_port_name


class ClientLines(NamedTuple):
    """What a stanza has for the clients of its interface."""

    ipv4: tuple[str, ...] = ()
    ipv6: tuple[str, ...] = ()
    #: The review lines ahead of the stanza.
    said: tuple[str, ...] = ()


NO_CLIENT = ClientLines()

#: The routed interface of a bridge domain, which the classifier has no
#: kind for.
_BVI_RE = re.compile(r"BVI[0-9]+", re.IGNORECASE)


def _takes_a_client(name: str) -> bool:
    """Whether the router takes a DHCP client on the interface *name*."""
    return classify_port_name(name).kind == "mgmt" or _BVI_RE.fullmatch(name) is not None


def left_out(iface: CanonicalInterface) -> tuple[str, ...]:
    """The families whose client on *iface* has neither a line nor a
    comment line in the output (:meth:`..base.CodecBase.clients_left_out`)."""
    if not _takes_a_client(iface.name):
        return ("ipv4", "ipv6")
    return () if iface.dhcp_client_v6 in ("", "dhcp6") else ("ipv6",)


def client_lines(interfaces: Sequence[CanonicalInterface]) -> dict[int, ClientLines]:
    """The client lines of each management port and each BVI, by the
    place in *interfaces* of its first record, whose stanza has them."""
    asks: dict[str, set[str]] = {}
    static_v4: set[str] = set()
    for iface in ticked(interfaces):
        name = iface.name.lower()
        left = left_out(iface)
        if iface.dhcp_client and "ipv4" not in left:
            asks.setdefault(name, set()).add("ipv4")
        if iface.dhcp_client_v6 and "ipv6" not in left:
            asks.setdefault(name, set()).add("ipv6")
        if iface.ipv4_addresses:
            static_v4.add(name)
    static_v6 = static_ipv6_by_name(interfaces)
    lines: dict[int, ClientLines] = {}
    for place, iface in enumerate(ticked(interfaces)):
        name = iface.name.lower()
        families = asks.pop(name, None)
        if families is None:
            continue
        beside = {
            "ipv4": name in static_v4,
            "ipv6": has_a_global_ipv6(static_v6.get(name, ())),
        }
        written: dict[str, tuple[str, ...]] = {}
        said: list[str] = []
        for family in sorted(families):
            form = f"{family} address dhcp"
            if beside[family]:
                said.append("! review: " + review(
                    client_beside_an_address(form), f"interface {iface.name}",
                ))
            else:
                written[family] = (f" {form}",)
        lines[place] = ClientLines(said=tuple(said), **written)
    return lines
