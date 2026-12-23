"""What an NX-OS ``vrrp <group>`` block states.

NX-OS runs VRRP version 2 under ``feature vrrp``, and version 3 under
``feature vrrpv3``, in blocks of their own ("When VRRPv3 is in use,
VRRPv2 is unavailable").  A version 2 group is a block under its
interface (Cisco's Nexus 9000 NX-OS Unicast Routing Configuration
Guide, Release 10.6(x), "Configure VRRP", the example of Router A)::

    interface ethernet 1/1
      ip address 10.1.0.1/16
      no shutdown
      vrrp 1
        priority 120
        authentication text cisco
        advertisement-interval 3
        address 10.1.0.10
        no shutdown

The statements read into the group (:class:`Groups`) are the ones that
page and Release 10.1(x) give: ``address <ip> [secondary]`` (the
group's one virtual IPv4 address), ``priority`` (1 to 254),
``preempt`` and ``no preempt`` (a group preempts by default),
``authentication text <key>``, ``advertisement-interval`` (1 to 255
seconds, 1 by default) and ``shutdown`` / ``no shutdown``.  Any other
statement is said in a row of ``dropped_tier3_sections``
(:meth:`Read.rows`), one row a kind, naming a few of the places and
never a value.  A group's version is 2: the row of NX-OS in
``VRRP_VERSION_NOT_STATED``.

A group is in force only where the last of its ``shutdown`` and ``no
shutdown`` is ``no shutdown``: the guide's step "Enables the VRRP
group, which is disabled by default" (Release 10.1(x)).  A group under
``shutdown``, or that states neither, is left out and said in a row
that names its interface and number (``disabled-vrrp``), as an AOS-CX
VRRP family whose block does not say ``no shutdown`` is.  This is a
reading of the guide's default; what a device prints for a group it
runs was not seen (the ``show running-config vrrp`` reference of
Release 10.5(x) gives its syntax alone).

A ``vrrpv3`` group (version 3) is not read: its block is said in a
row, and none of its lines is taken for the interface's own.  Up to
0.8.2 neither kind of block was read, and a line of the group was
read as the interface's own -- the group's ``no shutdown`` among them.
"""
from __future__ import annotations

import ipaddress
from collections.abc import Sequence
from dataclasses import dataclass, field

from ..._tier3_detection import left_out_rows
from ...canonical.intent import CanonicalVRRPGroup
from .._helpers import NAMES_SHOWN, VRRP_VERSION_NOT_STATED
from .._hsrp import read_key

#: The group numbers of a ``vrrp`` group: "The range is 1-255" (Cisco's
#: Nexus 9000 NX-OS Unicast Routing Configuration Guide, Release 10.1(x),
#: "Configure VRRP", ``vrrp number``).  The parser and the renderer
#: both ask these three.
GROUP_IDS = range(1, 256)

#: The priorities of a group: "The valid priority range for a virtual
#: router is from 1 to 254" (10.1(x)).
PRIORITIES = range(1, 255)

#: The advertisement intervals, in seconds: "The range is from 1 to 255.
#: The default is 1 second." (Release 10.6(x), "Configure VRRP").
INTERVALS = range(1, 256)

#: What each kind of statement that is not read leaves out, for its row.
_LEFT_OUT: dict[str, str] = {
    "address": "the statement is not read: no virtual address is taken from it",
    "address secondary": (
        "the address is read, and what secondary says of it is not "
        "translated"
    ),
    "a second address": (
        "a group has one virtual IPv4 address; this one is not read"
    ),
    "advertisement-interval": (
        "the statement is not read: the group advertises every second"
    ),
    "authentication": (
        "the statement is not read, and the group is written with no "
        "authentication"
    ),
    "a group number outside 1-255": "the group is not translated",
    "priority": "the statement is not read: the group has priority 100",
    "priority forwarding-threshold": (
        "the priority is read, and its forwarding threshold is not "
        "translated"
    ),
    "track": "the priority tracking is not translated",
    "vrrpv3 group": "the VRRP version 3 group is not translated",
    "another statement": "the statement is not translated",
}

#: The statements of a group the reader knows by name.  Any other word
#: is said as "another statement": a row shows a word of the config only
#: where the word is one of the grammar's.
_KNOWN = frozenset({
    "address", "advertisement-interval", "authentication", "preempt",
    "priority", "shutdown", "track",
})


@dataclass
class _Group:
    address: str = ""
    priority: int = 100
    preempt: bool = True
    authentication: str = ""
    interval: int = 1
    #: The last of ``shutdown`` (False) and ``no shutdown`` (True).
    up: bool | None = None


class Groups:
    """The ``vrrp`` groups of one interface, as its blocks state them."""

    def __init__(self) -> None:
        self._groups: dict[int, _Group] = {}
        #: ``(kind, group)`` for each statement not read; ``group`` is
        #: ``None`` for a statement of the interface.
        self.unread: list[tuple[str, int | None]] = []

    def open(self, gid: int) -> None:
        """A group is configured, whatever its lines go on to state."""
        self._groups.setdefault(gid, _Group())

    def left_out(self, kind: str, gid: int | None = None) -> None:
        """A statement of *kind* is not read."""
        self.unread.append((kind, gid))

    def statement(self, gid: int, words: Sequence[str], *, negated: bool) -> None:
        """Read one statement of group *gid*: *words* from its keyword
        on, after a ``no`` where *negated*."""
        group = self._groups.setdefault(gid, _Group())
        keyword = words[0].lower()
        rest = list(words[1:])
        if negated:
            if keyword == "preempt" and not rest:
                group.preempt = False
            elif keyword == "shutdown" and not rest:
                group.up = True
            else:
                self.left_out("another statement", gid)
            return
        kind = _read(group, keyword, rest)
        if kind:
            self.left_out(kind, gid)

    def built(self, name: str) -> tuple[list[CanonicalVRRPGroup], list[tuple[str, tuple[str, ...]]]]:
        """The groups in force, in the order of their numbers, and a
        ``disabled-vrrp`` statement for each group of interface *name*
        that is not (:func:`netcanon.migration._tier3_detection.left_out_rows`)."""
        groups: list[CanonicalVRRPGroup] = []
        left_out: list[tuple[str, tuple[str, ...]]] = []
        for gid, g in sorted(self._groups.items()):
            if g.up is not True:
                left_out.append(("disabled-vrrp", ("interface", name, "vrrp", str(gid))))
                continue
            groups.append(CanonicalVRRPGroup(
                group_id=gid,
                mode="vrrp",
                virtual_ips=[g.address] if g.address else [],
                priority=g.priority,
                preempt=g.preempt,
                advertisement_interval=g.interval,
                authentication=g.authentication,
                vrrp_version=VRRP_VERSION_NOT_STATED["cisco_nxos"],
            ))
        return groups, left_out


def _read(group: _Group, keyword: str, rest: list[str]) -> str | None:
    """Read a statement of *group* that is not negated; the kind of row
    it needs, or ``None``."""
    if keyword == "address":
        if not rest or not _ipv4(rest[0]) or len(rest) > 2 or (
            len(rest) == 2 and rest[1].lower() != "secondary"
        ):
            return "address"
        if group.address and group.address != rest[0]:
            return "a second address"
        group.address = rest[0]
        return "address secondary" if len(rest) == 2 else None
    if keyword == "priority":
        if rest and _a_number_in(rest[0], PRIORITIES):
            group.priority = int(rest[0])
            return "priority forwarding-threshold" if len(rest) > 1 else None
        return "priority"
    if keyword == "preempt":
        if rest:
            return "another statement"
        group.preempt = True
        return None
    if keyword == "shutdown":
        if rest:
            return "another statement"
        group.up = False
        return None
    if keyword == "advertisement-interval":
        if len(rest) == 1 and _a_number_in(rest[0], INTERVALS):
            group.interval = int(rest[0])
            return None
        return "advertisement-interval"
    if keyword == "authentication":
        kind, group.authentication = read_key(rest)
        return kind
    return keyword if keyword in _KNOWN else "another statement"


def _a_number_in(word: str, numbers: range) -> bool:
    """Whether *word* is a number of *numbers*, written in at most
    three digits."""
    return word.isascii() and word.isdigit() and len(word) <= 3 and int(word) in numbers


@dataclass
class _Seen:
    shown: list[str] = field(default_factory=list)
    count: int = 0


class Read:
    """What the ``vrrp`` and ``vrrpv3`` blocks of a config did not
    read, or left out, for ``dropped_tier3_sections``."""

    def __init__(self) -> None:
        self._seen: dict[str, _Seen] = {}
        #: ``(kind, path)`` of each group that is not in force.
        self.left_out: list[tuple[str, tuple[str, ...]]] = []

    def add(self, interface: str, unread: Sequence[tuple[str, int | None]]) -> None:
        """The kinds of statement of *interface* that are not read, each
        with its group (:attr:`Groups.unread`)."""
        for kind, gid in unread:
            seen = self._seen.setdefault(kind, _Seen())
            seen.count += 1
            if len(seen.shown) < NAMES_SHOWN:
                seen.shown.append(interface if gid is None else f"{interface} group {gid}")

    def rows(self) -> list[str]:
        """One row a kind, then a row for each group not in force."""
        rows = []
        for kind, seen in self._seen.items():
            where = ", ".join(seen.shown)
            rest = seen.count - len(seen.shown)
            if rest > 0:
                where += f" and {rest} more"
            keyword = "vrrpv3" if kind == "vrrpv3 group" else "vrrp"
            what = "group" if kind == "vrrpv3 group" else kind
            rows.append(f"{keyword} {what}: {where} -- {_LEFT_OUT[kind]}")
        return [*rows, *left_out_rows(self.left_out, rest="disabled-vrrp")]


def _ipv4(word: str) -> bool:
    """Whether *word* is an IPv4 address."""
    try:
        ipaddress.IPv4Address(word)
    except ValueError:
        return False
    return True
