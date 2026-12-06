"""What the VyOS parser reads of an ``interfaces tunnel tunN`` stanza.

VyOS selects every tunnel through one interface type, and the stanza
says which kind it is with ``encapsulation`` (VyOS, "Tunnel": ``gre``,
``ip6gre``, ``gretap``, ``ipip``, ``ip6ip6``, ``ipip6``, ``sit`` and
more).  The tree holds a tunnel's kind as ``tunnel_type``, whose values
for an IP tunnel are ``gre`` and ``ipip``.  A ``gre`` or ``ipip`` tunnel
is read, with its two ends (``source-address`` and ``remote``), and its
address, description, MTU, state and VRF as any interface's.

Up to 0.8.1 no tunnel was read: the stanza was a row, and a tunnel
reached no target.  What is still not read is said, in one row each:

* a tunnel of another encapsulation, or of none, is left out whole.  A
  ``gretap`` tunnel carries Ethernet frames, ``ip6gre`` runs GRE over
  IPv6, and ``sit`` carries IPv6 over IPv4: none of them is a ``gre``
  or ``ipip`` tunnel of the tree, and a target that wrote one so would
  run another tunnel than the source's;
* a setting of a tunnel that is read and not translated: a
  ``parameters`` node (the GRE key, among others), the ``ip`` and
  ``ipv6`` nodes, ``source-interface``, and an end that is not an
  address.  ``source-interface`` binds a Linux tunnel to a device; it
  is not where the tunnel takes its address, which is what the tree's
  ``tunnel_source_interface`` holds (IOS-XE ``tunnel source
  Loopback0``), so it is not read into that field.

A row names a few tunnels and counts the rest, and shows a setting's
word only where it is a word.
"""
from __future__ import annotations

import ipaddress
import re

from .._helpers import a_few_named

#: VyOS ``encapsulation`` -> the tree's ``tunnel_type``.
ENCAPSULATIONS = {"gre": "gre", "ipip": "ipip"}

#: The leaves of a tunnel that the parser reads as any interface's.
READ_AS_AN_INTERFACE = frozenset({"address", "description", "disable", "mtu", "vrf"})

#: A word of the config a row may show.
_A_WORD_RE = re.compile(r"[a-z][a-z0-9-]{0,31}")

#: The row's path.
_WHERE = "interfaces tunnel"


def _word(text: str) -> str:
    word = text.strip().lower()
    return word if _A_WORD_RE.fullmatch(word) else "(a setting)"


def _an_address(value: str) -> bool:
    try:
        ipaddress.ip_address(value.strip())
    except ValueError:
        return False
    return True


class Tunnels:
    """The tunnels of one config, as the parser meets their lines."""

    def __init__(self) -> None:
        self._tunnel: dict[str, dict] = {}
        self._left_out: set[str] = set()

    def _touch(self, name: str) -> dict:
        tunnel = self._tunnel.get(name)
        if tunnel is None:
            tunnel = {"encapsulation": None, "remote": "", "source": "", "unread": {}}
            self._tunnel[name] = tunnel
        return tunnel

    def leaf(self, name: str, key: str, value: str) -> bool:
        """Take one leaf of tunnel *name*.

        Args:
            name: The tunnel's name (``tun0``).
            key: The leaf's word.
            value: The leaf's value, ``""`` for a flag.

        Returns:
            ``False`` for a leaf the parser reads as any interface's
            (:data:`READ_AS_AN_INTERFACE`), which it is left to;
            ``True`` for every other, taken here.
        """
        tunnel = self._touch(name)
        if key in READ_AS_AN_INTERFACE:
            return False
        if key == "encapsulation":
            tunnel["encapsulation"] = value.strip().lower()
        elif key == "remote" and _an_address(value):
            tunnel["remote"] = value.strip()
        elif key == "source-address" and _an_address(value):
            tunnel["source"] = value.strip()
        else:
            tunnel["unread"][_word(key)] = None
        return True

    def node(self, name: str, word: str) -> None:
        """A node opened in tunnel *name* (``parameters``, ``ip``): no
        setting in it is read."""
        self._touch(name)["unread"][_word(word)] = None

    def resolve(self, scratch: dict[str, dict]) -> set[str]:
        """Put what was read of each tunnel on its interface's scratch.

        Args:
            scratch: The parser's interface scratch, by name; a tunnel's
                has the kind ``"tunnel"``.

        Returns:
            The names of the tunnels that are not translated, to be
            left out of the tree.
        """
        left_out: set[str] = set()
        for name, sc in scratch.items():
            if sc.get("kind") != "tunnel":
                continue
            tunnel = self._touch(name)
            kind = ENCAPSULATIONS.get(tunnel["encapsulation"] or "")
            if kind is None:
                left_out.add(name)
                continue
            sc["interface_type"] = "ianaift:tunnel"
            sc["tunnel_type"] = kind
            sc["tunnel_source_address"] = tunnel["source"]
            sc["tunnel_destination"] = tunnel["remote"]
        self._left_out = left_out
        return left_out

    def rows(self) -> list[str]:
        """The rows for what was not read, after :meth:`resolve`."""
        left_out = self._left_out
        rows: list[str] = []
        named = []
        for name, tunnel in self._tunnel.items():
            if name not in left_out:
                continue
            encapsulation = tunnel["encapsulation"]
            if not encapsulation:
                named.append(f"{name} (no encapsulation)")
            elif _A_WORD_RE.fullmatch(encapsulation):
                named.append(f"{name} {encapsulation}")
            else:
                named.append(f"{name} (an encapsulation)")
        if named:
            rows.append(
                f"{_WHERE}: {len(named)} tunnel(s) ({a_few_named(named)}) not "
                "translated: the tree holds a gre or an ipip tunnel, and this "
                "one states another encapsulation or none"
            )
        names = [
            name for name, tunnel in self._tunnel.items()
            if name not in left_out and tunnel["unread"]
        ]
        if names:
            words = list(dict.fromkeys(
                word for name in names for word in self._tunnel[name]["unread"]
            ))
            rows.append(
                f"{_WHERE}: {len(names)} tunnel(s) ({a_few_named(names)}) state "
                f"settings that are not translated ({a_few_named(words)}): the "
                "tunnel is written with its encapsulation, its two ends and its "
                "addresses"
            )
        return rows
