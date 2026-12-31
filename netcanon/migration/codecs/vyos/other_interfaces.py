"""The VyOS interfaces the parser makes no record of, where they have an
address: PPPoE, a mobile modem, an SSTP client, and any other kind that
states one.

VyOS documentation, "PPPoE", "WWAN" and "SSTP Client" (latest, read
2026-12-31): a PPPoE interface negotiates its address, an SSTP client asks
its server for one, and a ``wwan`` interface has an ``address`` statement
like an Ethernet port's.  ``disable`` under each takes it down.

Up to VyOS 1.2 PPPoE stood under its port (``interfaces ethernet eth0
pppoe 0``).  The page says the syntax changed after 1.2 and does not print
the older form: UNVERIFIED, from memory.  A line nobody reads is worse
than a row for it.

Public surface:
    * :class:`OtherInterfaces`
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from itertools import accumulate, takewhile

from ...limits import ticked
from .._helpers import shown_name
from .._lost_addresses import LostAddresses
from .bridges import states_an_address

#: The kinds that take an address with no statement of it.
_TAKES = {
    "pppoe": "takes its address by PPPoE",
    "sstpc": "takes its address from the SSTP server it calls",
}
_STATES = "has an address, on a kind of interface that is not translated"

#: The nodes that are a VLAN of the interface they stand in.
_VLANS = frozenset({"vif", "vif-s", "vif-c"})

#: The deepest node read here: ``ipv6 address`` in a VLAN of a VLAN.
_DEPTH = 6

_Node = tuple[str, str]


class OtherInterfaces:
    """What one config states of the addresses of such interfaces."""

    def __init__(self, read: Collection[str]) -> None:
        """*read* are the kinds something else reads the addresses of."""
        self._read = frozenset(read)
        self._stated: dict[tuple[_Node, ...], str] = {}
        self._disabled: set[tuple[_Node, ...]] = set()

    def node(self, stack: Sequence[_Node], key: str, value: str) -> None:
        """Read *key* *value*, a setting or a node, of the node *stack*
        leads to.

        Args:
            stack: The open nodes from the top, each a word and its name.
            key: The word of the line.
            value: What follows it, unquoted.
        """
        if not 1 <= len(stack) <= _DEPTH or stack[0][0] != "interfaces":
            return
        place = tuple(stack)
        if key == "disable":
            self._disabled.add(place)
        elif key == "pppoe" or (len(stack) == 1 and key in _TAKES):
            self._stated[(*place, (key, value))] = _TAKES[key]
        elif len(stack) > 1 and stack[1][0] not in self._read | _TAKES.keys():
            vlans = tuple(takewhile(lambda node: node[0] in _VLANS, place[2:]))
            under = [word for word, _name in place[2 + len(vlans):]]
            if states_an_address(under, key, value):
                self._stated[(*place[:2], *vlans)] = _STATES

    def rows(self) -> list[str]:
        """The rows (:class:`.._lost_addresses.LostAddresses`)."""
        lost = LostAddresses()
        for place, stated in ticked(self._stated.items()):
            # A port that is down takes what is under it down with it.
            above = accumulate((node,) for node in place)
            lost.add(
                " ".join(["interfaces", *(f"{word} {shown_name(name)}" for word, name in place[1:])]),
                stated, on=self._disabled.isdisjoint(above),
            )
        return lost.rows()
