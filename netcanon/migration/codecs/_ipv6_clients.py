"""The IPv6 address an interface takes from the network, for the parsers
of the platforms that state it as an ``ipv6 address`` line.

``ipv6 address dhcp`` is a DHCPv6 client, ``ipv6 address autoconfig`` an
address the device makes from a router's advertisements.  The tree has a
field for both (``CanonicalInterface.dhcp_client_v6``).  Up to 0.9.0 the
AOS-CX, AOS-S, NX-OS, OS10 and IOS XR parsers read neither line: the
interface came out with no IPv6 address, from sources whose switch has
one, and nothing was said.  The IOS-XE CLI and EOS parsers read both, and
the later of two lines took the place of the earlier.

The forms, by the vendors' pages, read as search excerpts: both on OS10,
``dhcp full [rapid-commit]`` and ``autoconfig`` on AOS-S, ``dhcp`` on
NX-OS and on a management port of IOS XR, ``autoconfig`` on AOS-CX (whose
DHCPv6 client is a line of its own, ``ipv6 dhcp``), both
on IOS-XE, and ``auto-config`` on EOS.  Every word is read on all seven:
a line nobody reads is worse than a client the platform does not
document.  What is after the word (``full``, ``rapid-commit``) is about
how the client asks, and the tree has no field for it.

``autoconfig default`` also takes the default route from the router's
advertisements (IOS and IOS-XE).  No page read shows the whole form, and
the tree has no field for that: a row names it and holds the job, since
the route is to be set by hand.

``no`` before either line takes that one back.  An interface can state
both, and the tree holds one: the DHCP server's, whatever the order of
the lines, and a row that holds the job ``partial`` names the other.  The
one that is held is not in that row: whether the target writes it is
:mod:`._lost_clients`'s to say.

Public surface:
    * :class:`Ipv6Clients`
"""

from __future__ import annotations

from collections.abc import Iterable

from .._tier3_detection import LEFT_OUT_ROWS_SHOWN, row_that_holds_the_job
from ..canonical.intent import CanonicalInterface
from ..limits import ticked
from ._helpers import a_few_named, shown_name

#: ``dhcp_client_v6`` by the word after ``ipv6 address``.
_CLIENTS = {"dhcp": "dhcp6", "autoconfig": "slaac", "auto-config": "slaac"}


class Ipv6Clients:
    """The interfaces of one config that take an IPv6 address from the
    network, by the name the tree has for them."""

    def __init__(self) -> None:
        self._stated: dict[str, set[str]] = {}
        # The ports with ``autoconfig default``.
        self._default_route: dict[str, None] = {}

    def line(self, port: str, line: str) -> bool:
        """Read *line* of the stanza of *port*, indented or not.

        Returns:
            Whether the line states such an address, or takes one back.
        """
        words = line.split(None, 4)
        taken_back = bool(words) and words[0].lower() == "no"
        if taken_back:
            del words[0]
        if len(words) < 3 or [word.lower() for word in words[:2]] != ["ipv6", "address"]:
            return False
        client = _CLIENTS.get(words[2].lower())
        if client is None:
            return False
        self.states(port, client, taken_back=taken_back)
        if client == "slaac":
            self._default_route.pop(port, None)
            if not taken_back and [word.lower() for word in words[3:4]] == ["default"]:
                self._default_route[port] = None
        return True

    def states(self, port: str, client: str, *, taken_back: bool = False) -> None:
        """*port* states *client*, a ``dhcp_client_v6``, or takes it back."""
        stated = self._stated.setdefault(port, set())
        if taken_back:
            stated.discard(client)
        else:
            stated.add(client)

    def of(self, port: str) -> str:
        """The ``dhcp_client_v6`` of *port*: empty where it states none."""
        stated = self._stated.get(port, ())
        return next((client for client in _CLIENTS.values() if client in stated), "")

    def into(self, interfaces: Iterable[CanonicalInterface]) -> None:
        """Put each client on the record of its interface: on each of them,
        where the parser made more than one, so that a renderer that has a
        word for a client beside an address finds them on one record."""
        for iface in ticked(interfaces):
            if iface.name in self._stated:
                iface.dhcp_client_v6 = self.of(iface.name)

    def rows(self) -> list[str]:
        """One row for each interface that states both clients; past
        :data:`.._tier3_detection.LEFT_OUT_ROWS_SHOWN` of them one that
        counts the rest.  Then one for the interfaces with ``autoconfig
        default``.  Each holds the job ``partial``."""
        both = [port for port, stated in self._stated.items() if len(stated) > 1]
        rows = [
            row_that_holds_the_job(
                f"interface {shown_name(port)}: a second IPv6 address, from a "
                "router's advertisements, is not translated: set it on the target "
                "by hand"
            )
            for port in both[:LEFT_OUT_ROWS_SHOWN]
        ]
        more = len(both) - LEFT_OUT_ROWS_SHOWN
        if more > 0:
            rows.append(row_that_holds_the_job(
                f"interface ...: {more} more interfaces with two IPv6 clients; not listed"
            ))
        if self._default_route:
            ports = [shown_name(port) for port in self._default_route]
            rows.append(row_that_holds_the_job(
                f"ipv6 address autoconfig default: {a_few_named(ports)} -- the default "
                "route it takes from a router's advertisements is not translated: set "
                "it on the target by hand"
            ))
        return rows
