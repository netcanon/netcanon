"""An IPv6 address the device makes itself, and the ports whose address
is not in the output, for the parsers.

``ipv6 address 2001:db8::/64 eui-64`` states a prefix.  The device makes
the last 64 bits from its own hardware address, so no config has the
address, and another device would make another one.  Up to 0.9.0 the EOS,
RouterOS and Junos parsers read the bare prefix as the address of the
interface, and the IOS-XE CLI, OS10, AOS-S and VyOS parsers read nothing
and said nothing.  Every parser leaves such an address out of the tree
now and names it in a row of ``dropped_tier3_sections`` that holds the
job ``partial`` (:func:`.._tier3_detection.row_that_holds_the_job`).

The spelling, by the vendors' pages, read as search excerpts:
``eui-64`` on IOS-XE, IOS XR, AOS-S, OS10 and Junos, ``eui64`` on NX-OS
and AOS-CX, ``eui-64=yes`` on RouterOS, and ``ipv6 address eui64
<prefix>`` on VyOS.  No page of Arista's was seen that prints the EOS
form.  :meth:`MadeAddresses.line` reads both spellings, for the seven
platforms that state it as ``ipv6 address <prefix> eui-64``: a line
nobody reads is worse than a row for it.  The Junos parser reads
``eui-64`` alone, the VyOS one ``eui64`` alone, and the RouterOS one its
key.

``ipv6 address use-link-local-only`` (NX-OS) turns IPv6 on with the
link-local address the device makes, and is named the same way; so is
``ipv6 enable`` where nothing else gives the interface an IPv6 address
(:mod:`._address_lines`).

So is an address whose prefix the device takes from a pool: RouterOS
``address=::1/64 from-pool=isp``.  The config states the last part, and
the pool gives the prefix, often one a provider hands out (MikroTik, "IP
Addressing" and "DHCP", read as search excerpts).  Up to 0.9.0 the last
part was read as the whole address, and the output had ``::1/64`` on the
port.

And so is one that names a prefix the config states elsewhere, or a
provider hands out: IOS-XE ``ipv6 address <prefix-name>
::1:0:0:0:1/64`` (Cisco's IPv6 command reference, ``ipv6
general-prefix``, read as a search excerpt).  Up to 0.9.0 no parser read
it, and nothing said so.

A port whose only address is left out is still a routed port, and the
output has to say so on a target whose ports are switched until told
otherwise (:func:`stay_routed`).
"""

from __future__ import annotations

from collections.abc import Collection, Iterable

from .._tier3_detection import LEFT_OUT_ROWS_SHOWN, row_that_holds_the_job
from ..canonical.intent import CanonicalInterface
from ._address_words import shown

#: The word for an address made from the hardware address.
EUI_64 = ("eui-64", "eui64")

#: What a row says of each kind of statement.
_FROM_A_PREFIX = (
    "the device makes the address from this prefix and its own hardware "
    "address, so it is left out: write an address on the target by hand"
)
_LINK_LOCAL = (
    "IPv6 runs on the link-local address the device makes, which is not "
    "translated: turn IPv6 on there by hand"
)
_FROM_A_POOL = (
    "the device takes the prefix of this address from a pool as it runs, so "
    "the address is left out: write an address on the target by hand"
)
#: The words a platform itself has ahead of an address, so that they are
#: no prefix's name: ``ipv6 address virtual <address>`` (EOS) and ``ipv6
#: address link-local <address>`` (AOS-CX).
_NO_NAME = frozenset({"virtual", "link-local"})

_FROM_A_NAMED_PREFIX = (
    "the device makes the address from this and a prefix the config gives "
    "by its name, so it is left out: write the address on the target by hand"
)


class MadeAddresses:
    """The IPv6 addresses of one config that the device makes itself, in
    the order they are met."""

    def __init__(self) -> None:
        # By port: the statements, each with what its row says of it.
        self._ports: dict[str, dict[str, str]] = {}

    def line(self, port: str, line: str) -> bool:
        """Read *line* of the stanza of *port*, on a platform that
        states an address as ``ipv6 address <prefix> eui-64``.

        Args:
            port: The interface's name, as the tree has it.
            line: The line, indented or not.

        Returns:
            Whether the line states an address the device makes.
        """
        words = line.split(None, 8)
        if len(words) < 3 or [word.lower() for word in words[:2]] != ["ipv6", "address"]:
            return False
        if words[2].lower() == "use-link-local-only":
            self.link_local(port, "ipv6 address use-link-local-only")
            return True
        if (
            len(words) > 3 and ":" in words[3] and "/" in words[3]
            and not {":", "/"} & set(words[2]) and words[2].lower() not in _NO_NAME
        ):
            # The row does not show the prefix's name, which can be any
            # text.
            stated = shown(f"ipv6 address {words[3]}")
            self._ports.setdefault(port, {})[f"{stated} with a named prefix"] = _FROM_A_NAMED_PREFIX
            return True
        word = next((word.lower() for word in words[3:] if word.lower() in EUI_64), None)
        if word is None:
            return False
        self.made(port, words[2], word)
        return True

    def link_local(self, port: str, statement: str) -> None:
        """*port* runs IPv6 on the link-local address the device makes, by
        *statement*."""
        self._ports.setdefault(port, {})[statement] = _LINK_LOCAL

    def beside_a_client(self, ports: Iterable[str]) -> None:
        """Each of *ports* takes an address from the network as well, which
        turns IPv6 on by itself: that it runs on the link-local address the
        device makes is nothing to say of it (NX-OS wants the line ahead
        of ``ipv6 address dhcp``)."""
        for port in ports:
            stated = self._ports.get(port, {})
            for statement in [text for text, said in stated.items() if said == _LINK_LOCAL]:
                del stated[statement]
            if not stated:
                self._ports.pop(port, None)

    def made(self, port: str, prefix: str, word: str) -> None:
        """*port* states *prefix* (``2001:db8::/64``) for an address the
        device makes, which *word* says (``eui-64=yes``)."""
        self._ports.setdefault(port, {})[f"{shown(f'ipv6 address {prefix}')} {word}"] = _FROM_A_PREFIX

    def pooled(self, port: str, address: str | None) -> None:
        """*port* takes the prefix of an address from a pool; *address* is
        what the config states of it (``::1/64``), if anything.  The row
        does not show the pool's name, which can be any text."""
        stated = shown(f"ipv6 address {address}") if address else "ipv6 address"
        self._ports.setdefault(port, {})[f"{stated} from a pool"] = _FROM_A_POOL

    def ports(self) -> Collection[str]:
        """The ports that have such an address."""
        return self._ports.keys()

    def rows(self) -> list[str]:
        """One row for each address; past
        :data:`.._tier3_detection.LEFT_OUT_ROWS_SHOWN` of them one that
        counts the rest.  Each holds the job ``partial``."""
        stated = [
            (port, statement, said)
            for port, statements in self._ports.items()
            for statement, said in statements.items()
        ]
        rows = [
            row_that_holds_the_job(f"interface {port}: {statement} -- {said}")
            for port, statement, said in stated[:LEFT_OUT_ROWS_SHOWN]
        ]
        more = len(stated) - LEFT_OUT_ROWS_SHOWN
        if more > 0:
            rows.append(row_that_holds_the_job(
                f"interface ...: {more} more IPv6 addresses the device makes itself; "
                "not listed"
            ))
        return rows


def stay_routed(interfaces: Iterable[CanonicalInterface], ports: Collection[str]) -> None:
    """Note on each of *interfaces* that is one of *ports*, whose address
    is not in the tree, that it is routed.

    A renderer writes ``no switchport`` for a port with an address.  With
    its only address left out the port would come out switched, in VLAN 1
    on most targets.  The note is the one a parser makes of ``no
    switchport``, and what it says of a port in a switchport mode, a
    member of a LAG or an interface that is no port is the same: nothing
    (:func:`._routed_ports.said_routed`).
    """
    for iface in interfaces:
        if (
            iface.name in ports
            and iface.switchport_mode is None and not iface.lag_member_of
            and not iface._no_switchport
        ):
            iface._no_switchport = iface._routed_by_its_address = True
