"""What the interfaces of one config state of their addresses, beside
the addresses the tree holds: one reader for the seven parsers whose
platform states an address as ``ip address`` and ``ipv6 address`` lines
(IOS-XE CLI, EOS, NX-OS, OS10, AOS-S, AOS-CX and IOS XR).

It puts four readers together, so that a statement is read the same way
on each platform and named in the same words:

* an address borrowed from another interface (:mod:`._unnumbered`);
* an address the device makes itself (:mod:`._made_addresses`);
* an address taken from the network (:mod:`._ipv6_clients`);
* the words after an address (:mod:`._address_words`).

And the VRF an interface is in, for the one that states two.

And ``ipv6 enable``: IPv6 on an interface with the link-local address the
device makes and no other.  It is said where the interface has neither an
IPv6 address nor an IPv6 client; beside one of those it adds nothing, as
they turn IPv6 on themselves (Arista, "IPv6", and Cisco's IPv6 command
reference, read as search excerpts).  Whether it stands alone is known
when the whole config has been read (:meth:`AddressLines.finish`).

Public surface:
    * :class:`AddressLines`
"""

from __future__ import annotations

from collections.abc import Collection, Iterable

from .._tier3_detection import LEFT_OUT_ROWS_SHOWN, row_that_holds_the_job
from ..canonical.intent import CanonicalInterface
from ..limits import ticked
from ._address_words import AddressWords
from ._helpers import a_few_named, shown_name
from ._ipv6_clients import Ipv6Clients
from ._made_addresses import MadeAddresses, stay_routed
from ._unnumbered import Unnumbered

#: The lines that turn IPv6 on and state no address: the device makes the
#: link-local one.  The second is AOS-CX's.
_TURNS_IPV6_ON = ("ipv6 enable", "ipv6 address link-local")


class AddressLines:
    """The address statements of one config's interfaces.

    Args:
        numbered: The words of the platform that stand after an address
            with a number after them and leave it as it is (``tag``).
        alone: Those that stand alone, leave the address as it is, and
            are not in the tree.
    """

    def __init__(self, numbered: Collection[str] = (), alone: Collection[str] = ()) -> None:
        self._borrowed = Unnumbered()
        self._made = MadeAddresses()
        self._clients = Ipv6Clients()
        self._words = AddressWords(numbered, alone)
        # The ports with a line that only turns IPv6 on, and the line.
        self._enabled: dict[str, str] = {}
        # The VRFs each port states, in their order.
        self._vrfs: dict[str, dict[str, None]] = {}

    def line(self, port: str, line: str) -> bool:
        """Read *line* of the stanza of *port*, indented or not, before
        the parser reads it as an address.

        Returns:
            Whether the line was one of the statements the tree holds no
            address for, or took one back.
        """
        words = line.lower().split(None, 3)
        taken_back = words[:1] == ["no"]
        statement = " ".join(words[1:] if taken_back else words)
        if statement in _TURNS_IPV6_ON:
            if not taken_back:
                self._enabled[port] = statement
            elif self._enabled.get(port) == statement:
                del self._enabled[port]
            return True
        return (
            self._made.line(port, line)
            or self._borrowed.line(port, line)
            or self._clients.line(port, line)
        )

    def read(
        self, port: str, address: str, tail: str, *,
        held: Collection[str] = (), kept: bool = False,
    ) -> bool:
        """Read what is stated after an address, and return whether every
        word of it is known (:meth:`._address_words.AddressWords.read`)."""
        return self._words.read(port, address, tail, held=held, kept=kept)

    def vrf(self, port: str, name: str) -> None:
        """*port* states that it is in the VRF *name*."""
        self._vrfs.setdefault(port, {})[name] = None

    def dhcpv6_client(self, port: str, *, taken_back: bool = False) -> None:
        """*port* is a DHCPv6 client, by a line of a platform's own, or is
        one no longer."""
        self._clients.states(port, "dhcp6", taken_back=taken_back)

    def client(self, port: str) -> str:
        """The IPv6 client *port* is by what was read so far, or an empty
        text (``CanonicalInterface.dhcp_client_v6``)."""
        return self._clients.of(port)

    def finish(self, interfaces: Collection[CanonicalInterface]) -> list[str]:
        """Put what was read on the records of *interfaces*, once every
        stanza has been read: the IPv6 clients, and that a port whose
        address is not in the tree is routed.

        Returns:
            The rows of ``dropped_tier3_sections`` for the rest.
        """
        self._clients.into(interfaces)
        self._made.beside_a_client(
            iface.name for iface in ticked(interfaces) if iface.dhcp_client_v6
        )
        for port in self._enabled_alone(interfaces):
            self._made.link_local(port, self._enabled[port])
        stay_routed(interfaces, {*self._borrowed.ports(), *self._made.ports()})
        return [
            *self._borrowed.rows(), *self._made.rows(), *self._words.rows(),
            *self._clients.rows(), *self._rows_of_two_vrfs(),
        ]

    def _rows_of_two_vrfs(self) -> list[str]:
        """A row for each port that states a VRF and then another.  The
        record has the last.  IOS-XE and NX-OS take the addresses stated
        ahead of it off the interface, IOS XR and OS10 refuse the line
        while there is one, and the record keeps them."""
        two = [(port, vrfs) for port, vrfs in ticked(self._vrfs.items()) if len(vrfs) > 1]
        rows = [
            f"interface {shown_name(port)}: states more than one VRF "
            f"({a_few_named([shown_name(vrf) for vrf in vrfs])}): the output has the last, "
            "with the addresses that are stated ahead of it"
            for port, vrfs in two[:LEFT_OUT_ROWS_SHOWN]
        ]
        if len(two) > len(rows):
            rows.append("interface: more of them state more than one VRF")
        return [row_that_holds_the_job(row) for row in rows]

    def _enabled_alone(self, interfaces: Iterable[CanonicalInterface]) -> list[str]:
        """The ports for which turning IPv6 on is all they state of it: with
        no address and no client in the tree, and no IPv6 statement that
        has a row of its own."""
        if not self._enabled:
            return []
        stated = {
            *self._borrowed.ports("IPv6"), *self._made.ports(), *self._words.left_out(),
        }
        stated.update(
            iface.name for iface in ticked(interfaces)
            if iface.ipv6_addresses or iface.dhcp_client_v6
        )
        return [port for port in self._enabled if port not in stated]
