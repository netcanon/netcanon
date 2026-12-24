"""What an NX-OS ``vrrp <group>`` or ``vrrpv3 <group>`` block states.

NX-OS runs VRRP version 2 under ``feature vrrp``, and version 3 under
``feature vrrpv3``, in blocks of their own: "When VRRPv3 is in use,
VRRPv2 is unavailable; you must disable any VRRPv2 configuration before
configuring VRRPv3" (Cisco's Nexus 9000 NX-OS Unicast Routing
Configuration Guide, Release 10.6(x), "Configure VRRPv3").  A version 2
group is a block under its interface ("Configure VRRP", the example of
Router A)::

    interface ethernet 1/1
      ip address 10.1.0.1/16
      no shutdown
      vrrp 1
        priority 120
        authentication text cisco
        advertisement-interval 3
        address 10.1.0.10
        no shutdown

The statements read into a version 2 group (:class:`Groups`) are the
ones that page and Release 10.1(x) give: ``address <ip> [secondary]``
(the group's one virtual IPv4 address), ``priority`` (1 to 254),
``preempt`` and ``no preempt`` (a group preempts by default),
``authentication text <key>``, ``advertisement-interval`` (1 to 255
seconds, 1 by default) and ``shutdown`` / ``no shutdown``.  A group's
version is 2: the row of NX-OS in ``VRRP_VERSION_NOT_STATED``.

A version 3 group of IPv4 addresses is ``vrrpv3 <1-255> address-family
ipv4``, and its statements, read the same way, are the ones "Configure
VRRPv3" and the command reference of Release 10.1(x) give for that mode:
``address <ip> [primary]`` and ``address <ip> secondary`` (a group has
one primary address and may have secondary ones), ``priority`` (1 to
254), ``preempt [delay minimum <seconds>]`` and ``no preempt``,
``timers advertise <milliseconds>`` (100 to 40950, 1000 by default),
and ``shutdown`` / ``no shutdown``.  The tree holds an interval in
whole seconds, so ``timers advertise`` is read where it is a whole
number of seconds.  What a version 3 group does where its block states
no ``preempt`` is not on Cisco's pages; it is read as RFC 5798's
default, ``Preempt_Mode`` True (inferred).

A version 3 group of IPv6 addresses is ``vrrpv3 <1-255> address-family
ipv6``, and it is read into the group of its number: its addresses are
the group's IPv6 virtual addresses.  The command reference (Releases
10.2(x) and 10.5(x), "A Commands") gives two address statements in that
mode, ``address <ipv6_addr> primary`` and ``address <ipv6_addr>``, and
the guide gives ``address ip-address [ primary | secondary ]`` for
either family (10.6(x), "Create VRRPv3 groups"): each is read, the
primary address first and then the others in the order they are
stated.  Its other statements are read as the IPv4 family's are.  Where
one number has both families in force, the group takes the IPv4
family's priority, preemption and interval, and an IPv6 family that
states others is said in a row (``vrrpv3 ipv6 settings``): the tree
holds one of each for a group.  A family that is shut is left out and
said on its own (``disabled-vrrp``), and a group none of whose families
is in force is not in the tree.

Any other statement is said in a row of ``dropped_tier3_sections``
(:meth:`Read.rows`), one row a kind, naming a few of the places and
never a value.

A version 2 group is in force only where the last of its ``shutdown``
and ``no shutdown`` is ``no shutdown``: the guide's step "Enables the
VRRP group, which is disabled by default" (Release 10.1(x)).  A version
3 group is in force unless the last of the two is ``shutdown``: Cisco's
examples of version 3 configure a group with neither and show it
running, and the sentence on a disabled default is in the version 2
section alone.  A group that is not in force is left out and said in a
row that names its interface and number (``disabled-vrrp``), as an
AOS-CX VRRP family whose block does not say ``no shutdown`` is.  Both
are readings of the guide; what a device prints for a group it runs was
not seen (the ``show running-config vrrp`` reference of Release 10.5(x)
gives its syntax alone).

One interface does not open a group of each version with one number:
NX-OS runs one version at a time, and the block opened second is said
and not read.  Up to 0.8.2 neither kind of block was read, and a line
of the group was read as the interface's own -- the group's ``no
shutdown`` among them.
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
#: "Configure VRRP", ``vrrp number``), and of a ``vrrpv3`` group
#: (``vrrpv3 <1-255>``, Release 10.6(x)).  The parser and the renderer
#: both ask these.
GROUP_IDS = range(1, 256)

#: The priorities of a group: "The valid priority range for a virtual
#: router is from 1 to 254" (10.1(x)); a ``vrrpv3`` group's are the same
#: (10.6(x), "Configure VRRPv3").
PRIORITIES = range(1, 255)

#: The advertisement intervals of a ``vrrp`` group, in seconds: "The
#: range is from 1 to 255.  The default is 1 second." (Release 10.6(x),
#: "Configure VRRP").
INTERVALS = range(1, 256)

#: The advertisement intervals of a ``vrrpv3`` group, in milliseconds:
#: ``timers advertise`` takes 100 to 40950, 1000 by default (10.6(x),
#: "Configure VRRPv3").
V3_INTERVALS_MS = range(100, 40951)

#: The intervals the tree holds (whole seconds) that a ``vrrpv3`` group
#: takes: 1 to 40 seconds, written as 1000 to 40000 milliseconds.
V3_INTERVALS = range(1, 41)

#: The seconds of ``preempt delay minimum``: 0 to 3600 (10.6(x),
#: "Configure VRRPv3").
PREEMPT_DELAYS = range(3601)

#: What each kind of statement that is not read leaves out, for its row.
#: A kind of a ``vrrpv3`` block is ``vrrpv3 <kind>``, and takes the
#: words of ``<kind>`` where it has none of its own (:func:`_left_out`).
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
    "a group number of both versions": (
        "this block is not read: the interface opened a group of the "
        "other VRRP version with this number before it, which is read, "
        "and NX-OS runs one VRRP version at a time"
    ),
    "priority": "the statement is not read: the group has priority 100",
    "priority forwarding-threshold": (
        "the priority is read, and its forwarding threshold is not "
        "translated"
    ),
    "track": "the priority tracking is not translated",
    "vrrpv3 group": "the VRRP version 3 group is not translated",
    "vrrpv3 ipv6 settings": (
        "the group's IPv6 family states a priority, a preemption or an "
        "interval other than its IPv4 family's, and the group is read "
        "with the IPv4 family's: the tree holds one of each for a group"
    ),
    "vrrpv3 timers advertise": (
        "an interval that is no whole second is not read: the group "
        "advertises every second"
    ),
    "vrrpv3 preempt delay": (
        "preemption is read, and its delay is not translated"
    ),
    "vrrpv3 description": "the description is not translated",
    "vrrpv3 object-track": "the priority tracking is not translated",
    "vrrpv3 vrrp2": (
        "the group's interoperation with VRRP version 2 is not translated"
    ),
    "another statement": "the statement is not translated",
}

#: The statements of a ``vrrp`` group the reader knows by name.  Any
#: other word is said as "another statement": a row shows a word of the
#: config only where the word is one of the grammar's.
_KNOWN = frozenset({
    "address", "advertisement-interval", "authentication", "preempt",
    "priority", "shutdown", "track",
})

#: The same, for a ``vrrpv3`` group (10.6(x), "Configure VRRPv3").
_KNOWN_V3 = frozenset({
    "address", "description", "object-track", "preempt", "priority",
    "shutdown", "timers", "vrrp2",
})


@dataclass
class _Group:
    #: 2 for a ``vrrp`` block, 3 for a ``vrrpv3`` one.
    version: int = 2
    #: The one address of a version 2 group; the primary address of a
    #: version 3 one.
    address: str = ""
    #: The secondary addresses of a version 3 group, in the order they
    #: are first stated (a dict, so that a line is looked up once).
    secondary: dict[str, None] = field(default_factory=dict)
    priority: int = 100
    preempt: bool = True
    authentication: str = ""
    interval: int = 1
    #: The last of ``shutdown`` (False) and ``no shutdown`` (True).
    up: bool | None = None
    #: Whether the interface opened the group's IPv4 family (a version 2
    #: group, or ``vrrpv3 <N> address-family ipv4``): a version 3 group
    #: opened by its IPv6 family alone has none.
    v4: bool = True
    #: The IPv6 family of a version 3 group (``vrrpv3 <N> address-family
    #: ipv6``), its statements read into a group of their own:
    #: ``address`` is its primary address, ``secondary`` each other one.
    v6: _Group | None = None

    def in_force(self) -> bool:
        """Version 2: only under ``no shutdown``.  Version 3: unless
        under ``shutdown``."""
        return self.up is True if self.version == 2 else self.up is not False

    def virtual_ips(self) -> list[str]:
        """The primary address first, then each secondary one."""
        rest = [a for a in self.secondary if a != self.address]
        return [self.address, *rest] if self.address else rest


class Groups:
    """The ``vrrp`` and ``vrrpv3`` groups of one interface, as its
    blocks state them."""

    def __init__(self) -> None:
        self._groups: dict[int, _Group] = {}
        #: ``(kind, group)`` for each statement not read; ``group`` is
        #: ``None`` for a statement of the interface.
        self.unread: list[tuple[str, int | None]] = []

    def open(self, gid: int, version: int = 2, family: str = "ipv4") -> bool:
        """A group of *version* is configured, whatever its lines go on
        to state -- its *family* (``ipv4`` or ``ipv6``) where it is of
        version 3; ``False`` where the interface has opened a group of
        the other version with this number, which is not read."""
        group = self._groups.get(gid)
        if group is None:
            group = self._groups[gid] = _Group(version=version, v4=family != "ipv6")
        if group.version != version:
            return False
        if family == "ipv6":
            if group.v6 is None:
                group.v6 = _Group(version=3)
        else:
            group.v4 = True
        return True

    def left_out(self, kind: str, gid: int | None = None) -> None:
        """A statement of *kind* is not read."""
        self.unread.append((kind, gid))

    def statement(
        self, gid: int, words: Sequence[str], *, negated: bool, family: str = "ipv4",
    ) -> None:
        """Read one statement of group *gid*: *words* from its keyword
        on, after a ``no`` where *negated*, in the block of its *family*
        (``ipv6``: ``vrrpv3 <N> address-family ipv6``)."""
        group = self._groups.setdefault(gid, _Group())
        if family == "ipv6" and group.v6 is not None:
            group = group.v6
        else:
            family = "ipv4"
        keyword = words[0].lower()
        rest = list(words[1:])
        prefix = "vrrpv3 " if group.version == 3 else ""
        if negated:
            if keyword == "preempt" and not rest:
                group.preempt = False
            elif keyword == "shutdown" and not rest:
                group.up = True
            else:
                self.left_out(prefix + "another statement", gid)
            return
        if group.version == 3:
            kind = _read_v3(group, keyword, rest, family)
        else:
            kind = _read(group, keyword, rest)
        if kind:
            self.left_out(prefix + kind, gid)

    def built(self, name: str) -> tuple[list[CanonicalVRRPGroup], list[tuple[str, tuple[str, ...]]]]:
        """The groups in force, in the order of their numbers, and a
        ``disabled-vrrp`` statement for each group of interface *name*
        that is not (:func:`netcanon.migration._tier3_detection.left_out_rows`)."""
        groups: list[CanonicalVRRPGroup] = []
        left_out: list[tuple[str, tuple[str, ...]]] = []
        for gid, g in sorted(self._groups.items()):
            if g.version != 3:
                if g.in_force():
                    groups.append(_canonical(
                        gid, g, g.virtual_ips(), [], VRRP_VERSION_NOT_STATED["cisco_nxos"],
                    ))
                else:
                    left_out.append(("disabled-vrrp", ("interface", name, "vrrp", str(gid))))
                continue
            # A version 3 group: each family that is opened and shut is
            # said on its own, and the group is what its families in
            # force state.
            v6 = g.v6
            v4_on = g.v4 and g.in_force()
            v6_on = v6 is not None and v6.in_force()
            for family, opened, on in (("ipv4", g.v4, v4_on), ("ipv6", v6 is not None, v6_on)):
                if opened and not on:
                    left_out.append(("disabled-vrrp", (
                        "interface", name, "vrrpv3", str(gid), "address-family", family,
                    )))
            if v6 is None or not v6_on:
                if v4_on:
                    groups.append(_canonical(gid, g, g.virtual_ips(), [], 3))
                continue
            if v4_on and _settings(v6) != _settings(g):
                self.left_out("vrrpv3 ipv6 settings", gid)
            groups.append(_canonical(
                gid, g if v4_on else v6, g.virtual_ips() if v4_on else [], v6.virtual_ips(), 3,
            ))
        return groups, left_out


def _settings(group: _Group) -> tuple[int, bool, int]:
    """What one family of a version 3 group states of the group as a
    whole: its priority, its preemption and its interval."""
    return group.priority, group.preempt, group.interval


def _canonical(
    gid: int, group: _Group, virtual_ips: list[str], virtual_ipv6s: list[str],
    version: int | None,
) -> CanonicalVRRPGroup:
    """Group *gid*, its settings those *group* states, with its
    addresses of each family and its *version*."""
    return CanonicalVRRPGroup(
        group_id=gid,
        mode="vrrp",
        virtual_ips=virtual_ips,
        virtual_ipv6s=virtual_ipv6s,
        priority=group.priority,
        preempt=group.preempt,
        advertisement_interval=group.interval,
        authentication=group.authentication,
        vrrp_version=version,
    )


def _read(group: _Group, keyword: str, rest: list[str]) -> str | None:
    """Read a statement of version 2 *group* that is not negated; the
    kind of row it needs, or ``None``."""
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


def _read_v3(group: _Group, keyword: str, rest: list[str], family: str = "ipv4") -> str | None:
    """Read a statement of version 3 *group*, in the block of its
    *family*, that is not negated; the kind of row it needs (to be
    prefixed ``vrrpv3``), or ``None``.

    An address with no word after it is the primary one in the IPv4
    family (``address <ip_addr> [ primary ]``, the command reference of
    Releases 10.2(x) and 10.5(x)), and another one in the IPv6 family,
    where the reference gives ``address <ipv6_addr>`` apart from
    ``address <ipv6_addr> primary`` and Cisco's NX-API REST guide
    (10.6(x)) writes each global address so, after a link-local
    primary.  ``secondary`` is read in either family, as the guide
    gives it.
    """
    if keyword == "address":
        v6 = family == "ipv6"
        role = rest[1].lower() if len(rest) == 2 else ("secondary" if v6 else "primary")
        if len(rest) not in (1, 2) or not (_ipv6 if v6 else _ipv4)(rest[0]) or (
            role not in ("primary", "secondary")
        ):
            return "address"
        if role == "primary":
            group.address = rest[0]
        else:
            group.secondary[rest[0]] = None
        return None
    if keyword == "priority":
        if len(rest) == 1 and _a_number_in(rest[0], PRIORITIES):
            group.priority = int(rest[0])
            return None
        return "priority"
    if keyword == "preempt":
        if not rest:
            group.preempt = True
            return None
        if len(rest) == 3 and [w.lower() for w in rest[:2]] == ["delay", "minimum"] and (
            _a_number_in(rest[2], PREEMPT_DELAYS, digits=4)
        ):
            group.preempt = True
            return "preempt delay"
        return "another statement"
    if keyword == "shutdown":
        if rest:
            return "another statement"
        group.up = False
        return None
    if keyword == "timers":
        if len(rest) == 2 and rest[0].lower() == "advertise":
            ms = rest[1]
            if _a_number_in(ms, V3_INTERVALS_MS, digits=5):
                if int(ms) % 1000 == 0:
                    group.interval = int(ms) // 1000
                    return None
                return "timers advertise"
        return "another statement"
    return keyword if keyword in _KNOWN_V3 else "another statement"


def _a_number_in(word: str, numbers: range, digits: int = 3) -> bool:
    """Whether *word* is a number of *numbers*, written in at most
    *digits* digits."""
    return word.isascii() and word.isdigit() and len(word) <= digits and int(word) in numbers


def _left_out(kind: str) -> str:
    """The words of the row of *kind* (:data:`_LEFT_OUT`)."""
    return _LEFT_OUT.get(kind) or _LEFT_OUT[kind.removeprefix("vrrpv3 ")]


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
            label = kind if kind.startswith("vrrpv3 ") else f"vrrp {kind}"
            rows.append(f"{label}: {where} -- {_left_out(kind)}")
        return [*rows, *left_out_rows(self.left_out, rest="disabled-vrrp")]


def _ipv4(word: str) -> bool:
    """Whether *word* is an IPv4 address."""
    try:
        ipaddress.IPv4Address(word)
    except ValueError:
        return False
    return True


def _ipv6(word: str) -> bool:
    """Whether *word* is an IPv6 address, written with no zone and no
    prefix length (the longest such text is 45 characters)."""
    if len(word) > 45 or "%" in word or "/" in word:
        return False
    try:
        ipaddress.IPv6Address(word)
    except ValueError:
        return False
    return True
