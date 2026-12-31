"""An address of an interface that the tree has no form for.

The tree holds an address as it is written, a DHCP client, and an IPv6
address that comes from DHCPv6 or from a router's advertisements.  An
interface can get its address in other ways: by PPPoE, from the server a
tunnel client calls, from a mobile network, from the prefix another
interface is given.  Up to 0.9.0 the OPNsense and FortiOS parsers read
none of these and said nothing, and the VyOS and RouterOS parsers gave a
plain row for the node or the menu, all in jobs that said ``completed``:
a WAN port came out with no address on every target.  An OPNsense
``<ipaddr>pppoe</ipaddr>`` with a ``<subnet>`` beside it was written as
the address ``pppoe/32``.

Each such interface has one row, both families in it, that holds the job
``partial``; one the source holds off has a plain row, since the output
is no worse than the source is today.

Public surface:
    * :class:`LostAddresses`
"""

from __future__ import annotations

from .._tier3_detection import LEFT_OUT_ROWS_SHOWN, row_that_holds_the_job
from ..limits import ticked

_ON = "no output has it: set it up on the target by hand"
_OFF = "no output has it (the interface is off in the source)"


class LostAddresses:
    """The interfaces of one config whose address is not translated, in
    the order they are met."""

    def __init__(self) -> None:
        # By place: what the config states of the address.
        self._stated: dict[str, dict[str, None]] = {}
        self._on: set[str] = set()

    def add(self, place: str, stated: str, *, on: bool = True) -> None:
        """The interface at *place* has an address that is not translated.

        Args:
            place: The interface, as the config states it
                (``<interfaces><wan>``).
            stated: What the config says of the address (``takes its IPv4
                address by PPPoE``): words of ours, never of the config.
            on: Whether the interface is on in the source.  One stated
                twice is on if either of the two is.
        """
        self._stated.setdefault(place, {})[stated] = None
        if on:
            self._on.add(place)

    def rows(self) -> list[str]:
        """One row for each interface; past
        :data:`.._tier3_detection.LEFT_OUT_ROWS_SHOWN` of them one that
        counts the rest, which holds the job if one of the rest does."""
        rows = [
            row_that_holds_the_job(f"{place}: {' and '.join(stated)}; {_ON}") if place in self._on
            else f"{place}: {' and '.join(stated)}; {_OFF}"
            for place, stated in ticked(list(self._stated.items())[:LEFT_OUT_ROWS_SHOWN])
        ]
        rest = list(self._stated)[LEFT_OUT_ROWS_SHOWN:]
        if rest:
            row = f"interface ...: {len(rest)} more interfaces whose address no output has; not listed"
            rows.append(row if self._on.isdisjoint(rest) else row_that_holds_the_job(row))
        return rows
