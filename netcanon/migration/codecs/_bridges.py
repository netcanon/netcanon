"""The bridges of one config and the ports each connects, for the parsers
of the platforms that have bridges and read no membership.

A bridge puts its ports in one layer 2 network, apart from the ports of
every other bridge.  The canonical tree has no form for that, and no
parser reads which ports a bridge has, so on the target its ports are
connected by nothing, or by whatever the target does with a port that
nothing is said of.  Up to 0.8.2 nothing said so, and the job could say
``completed``.  Each bridge in force that has a port in force is now a
row of ``dropped_tier3_sections``, beside the one that names the section
(``/interface bridge port``, ``interfaces bridge``): it names the bridge
and its ports and holds the job ``partial``
(:func:`.._tier3_detection.row_that_holds_the_job`).

An address of a bridge that the parser does not put into the tree is in
no output either: the row says so, and a bridge with such an address and
no port has a row for it.
"""

from __future__ import annotations

import re

from .._tier3_detection import LEFT_OUT_ROWS_SHOWN, row_that_holds_the_job
from ._helpers import a_few_named

#: A name a row shows: a letter or a digit first, and the characters an
#: interface name is made of, a space among them, since RouterOS takes
#: any text for a name (``TV set``).  Any other is not quoted.
_A_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ./:_+#-]{0,62}")


class Bridges:
    """The bridges of one config, in the order they are met.

    Args:
        path: What each row begins with: the path the membership is
            stated under.
    """

    def __init__(self, path: str) -> None:
        self._path = path
        # By bridge: its ports, and the interfaces of it (the bridge, a
        # VLAN interface on it) that state an address not in the tree.
        self._ports: dict[str, dict[str, None]] = {}
        self._addressed: dict[str, dict[str, None]] = {}
        # The interfaces of a bridge the source holds disabled.
        self._off: set[str] = set()
        # The bridges whose own interface the parser reads.
        self._apart: set[str] = set()

    def port(self, bridge: str, name: str) -> None:
        """Note that *name*, as a row is to say it, is a port of *bridge*."""
        self._ports.setdefault(bridge, {})[name] = None

    def address(self, bridge: str, interface: str) -> None:
        """Note an address of *interface*, *bridge* or a VLAN interface
        on it, that the parser does not put into the tree."""
        self._ports.setdefault(bridge, {})
        self._addressed.setdefault(bridge, {})[interface] = None

    def apart(self, bridge: str) -> None:
        """Note that the parser reads the interface *bridge* itself, with
        its address, so that the row is about the connection alone."""
        self._apart.add(bridge)

    def off(self, interface: str) -> None:
        """Note that the source holds *interface*, a bridge or a VLAN
        interface on one, disabled.  Nothing on it is in force."""
        self._off.add(interface)

    def rows(self) -> list[str]:
        """One row for each bridge in force with a port or an address to
        say; past :data:`.._tier3_detection.LEFT_OUT_ROWS_SHOWN` of them
        one that counts the rest.  Each holds the job ``partial``."""
        said = []
        for bridge, ports in self._ports.items():
            addressed = [
                name for name in self._addressed.get(bridge, ()) if name not in self._off
            ]
            if bridge not in self._off and (ports or addressed):
                said.append((bridge, list(ports), addressed))
        rows = [self._row(*one) for one in said[:LEFT_OUT_ROWS_SHOWN]]
        more = len(said) - LEFT_OUT_ROWS_SHOWN
        if more > 0:
            rows.append(row_that_holds_the_job(
                f"{self._path} ...: {more} more bridge(s) whose ports or address "
                "are not translated; not listed"
            ))
        return rows

    def _row(self, bridge: str, ports: list[str], addressed: list[str]) -> str:
        """The row of *bridge*."""
        by_hand = []
        if ports:
            by_hand.append(
                f"it connects {_named(ports)}, which is not translated: "
                "connect them on the target by hand, as the source does"
            )
            if bridge in self._apart:
                by_hand.append(
                    "this row is about the connection alone, and the "
                    "interface of that name is read with any address it has"
                )
        if addressed:
            by_hand.append(
                f"the address of {_named(addressed)} is not translated: "
                "write it on the target by hand"
            )
        return row_that_holds_the_job(f"{self._path} {_shown(bridge)}: {'; '.join(by_hand)}")


def _shown(name: str) -> str:
    """*name*, or that it is not shown.  A list of interfaces is a name
    after the words ``interface list``."""
    word = name.removeprefix("interface list ")
    return name if _A_NAME_RE.fullmatch(word) else "(a name not shown)"


def _named(names: list[str]) -> str:
    return a_few_named([_shown(name) for name in names])
