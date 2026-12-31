"""
The words of a static route line, for the parsers that read one a word at
a time (NX-OS, EOS, IOS XR).

A line states a destination, a next hop -- an address, an interface, or
both -- and then options: a word with its value (``tag 5``), a word alone
(``permanent``), and the distance, which is a number with no word before
it.  Three things went wrong where a parser took the words as they came: a
distance after an option was lost, the value of an option it did not know
was the distance, and such an option was the interface.

So each platform has its own table of the words it is known to write, with
the number of values each takes (:class:`RouteWords`).  A word that is not
in the table ends the reading: what a number after it means is not known,
so it is never the distance.  The route is in the output without those
words, and a row of the job says so (:class:`StaticRoutes`).
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from .._tier3_detection import row_that_holds_the_job
from ..canonical.intent import CanonicalStaticRoute
from ._helpers import (
    _mask_to_prefix,
    a_few_named,
    next_hop_elsewhere_rows,
    shown_name,
    spaced_port_name,
)
from .base import ParseError

#: The words that name the VRF the next hop is in, where it is not the
#: route's own: ``vrf`` on Cisco's platforms, ``egress-vrf`` on EOS.
_NAMES_A_VRF = frozenset({"vrf", "egress-vrf"})

_FAMILIES = {"ip": 4, "ipv6": 6}


@dataclass(frozen=True)
class RouteWords:
    """The options one platform writes on a static route line.

    Attributes:
        takes: Each word, in lower case, and how many values follow it.
        not_carried: Those of them that change what the route does and
            have no place in the tree, with what the route in the output
            is without them.
        after_the_distance: The words the platform writes after the
            distance only: a number that follows one of them is not it.
        free_text: The words that begin a text of more than one word.
        after_free_text: The words that may follow such a text.  It is
            text up to the end of the line where the word after its first
            is none of them.
        interface_after_address: What an interface looks like that is
            written after the address, or ``None`` where the platform
            writes none there.
        no_form_for: The words that begin a next hop of a kind the tree has
            no form for, in lower case, each with what it is.
    """

    takes: Mapping[str, int]
    not_carried: Mapping[str, str]
    after_the_distance: frozenset[str] = frozenset()
    free_text: frozenset[str] = frozenset()
    after_free_text: frozenset[str] = frozenset()
    interface_after_address: re.Pattern[str] | None = None
    no_form_for: Mapping[str, str] = field(default_factory=dict)


@dataclass
class RouteTail:
    """What a line states after its destination.

    Attributes:
        gateway: The next hop's address, ``""`` for none.
        interface: The interface the route goes out of, ``""`` for none.
        distance: The distance, 0 where the line states none.
        options: The words of the table the line has, in lower case, each
            with its first value.
        unread: The words from the first one that is not known on.
        no_form: The word of ``RouteWords.no_form_for`` the next hop begins
            with, ``""`` where the tree can hold it.
    """

    gateway: str = ""
    interface: str = ""
    distance: int = 0
    options: dict[str, str] = field(default_factory=dict)
    unread: Sequence[str] = ()
    no_form: str = ""


def _is_a_number(word: str) -> bool:
    return word.isascii() and word.isdigit()


def _is_address(word: str, version: int) -> bool:
    try:
        return ipaddress.ip_address(word).version == version
    except ValueError:
        return False


def _interface_at(
    words: Sequence[str], at: int, version: int, table: RouteWords,
) -> tuple[str, int]:
    """The interface that begins at word *at*, and how many words it is
    written in; ``("", 0)`` where none does.

    A name begins with a letter and has a digit: a keyword of the platform
    that the table does not have (``dhcp``) is no interface.  A type and
    its number may stand apart (``vlan 10``, ``null 0``), as Cisco's own
    examples have them.  An address of either family is no number: an
    IPv6 route may have an IPv4 address behind a word (EOS ``vtep``).
    """
    first = words[at]
    if not first[:1].isalpha() or first.lower() in table.takes:
        return "", 0
    second = words[at + 1] if at + 1 < len(words) else None
    if second and (_is_address(second, 4) or _is_address(second, 6)):
        second = None
    name = spaced_port_name(first, second)
    if not any(map(str.isdigit, name)):
        return "", 0
    return name, 1 if name == first else 2


def _next_hop(
    words: Sequence[str], version: int, table: RouteWords,
) -> tuple[str, str, int]:
    """The address, the interface and the number of words of the next hop
    *words* begin with."""
    if not words:
        return "", "", 0
    if _is_address(words[0], version):
        interface, used = "", 0
        if table.interface_after_address and len(words) > 1:
            interface, used = _interface_at(words, 1, version, table)
            if not table.interface_after_address.match(interface):
                interface, used = "", 0
        return words[0], interface, 1 + used
    interface, used = _interface_at(words, 0, version, table)
    if used and used < len(words) and _is_address(words[used], version):
        return words[used], interface, used + 1
    return "", interface, used


def read_route_tail(
    words: Sequence[str], version: int, table: RouteWords,
) -> RouteTail | None:
    """Read what follows the destination of a static route line.

    Args:
        words: The words of the line after the destination.
        version: 4 or 6, the family of the destination.
        table: The words of the platform.

    Returns:
        What the line states, or ``None`` where it does not begin with a
        next hop.
    """
    tail = RouteTail()
    if len(words) > 1 and words[0].lower() in _NAMES_A_VRF:
        # IOS XR and EOS write the VRF of the next hop ahead of it.
        tail.options["vrf"] = words[1]
        words = words[2:]
    if words and words[0].lower() in table.no_form_for:
        tail.no_form = words[0].lower()
        return tail
    tail.gateway, tail.interface, at = _next_hop(words, version, table)
    if not at:
        return None
    distance_may_follow = True
    while at < len(words):
        word = words[at].lower()
        if distance_may_follow and _is_a_number(word):
            tail.distance = int(word)
            distance_may_follow = False
            at += 1
            continue
        values = table.takes.get(word)
        if values is None or at + values >= len(words):
            tail.unread = words[at:]
            break
        tail.options[word] = words[at + 1] if values else ""
        at += 1 + values
        if word in table.after_the_distance:
            distance_may_follow = False
        if word in table.free_text and words[at:] and words[at].lower() not in table.after_free_text:
            break
    return tail


def ip_route_line(line: str) -> tuple[list[str], int] | None:
    """The words of *line* behind ``ip route`` or ``ipv6 route``, one at
    least, and 4 or 6; ``None`` for any other line."""
    if line.lstrip()[:2].lower() != "ip":
        return None
    words = line.split()
    if len(words) < 3 or words[0].lower() not in _FAMILIES or words[1].lower() != "route":
        return None
    return words[2:], _FAMILIES[words[0].lower()]


def vrf_of_a_route(line: str) -> str | None:
    """The VRF of a line that states a static route, ``""`` for the
    global table; ``None`` for any other line.

    For the parsers that read a route line by a pattern: a line that
    begins as a route -- ``ip route``, ``ipv6 route`` or OS10's
    ``management route`` in column 0, then a destination, a ``vrf
    <name>`` or a ``topology <name>`` between them -- and that no
    pattern takes is a route in force that is not in the output.  A
    line with a keyword where the destination goes (``ip route static
    bfd``) is a setting, and no route.
    """
    words = line.split()
    if line[:1].isspace() or len(words) < 3 or words[1].lower() != "route":
        return None
    kind = words[0].lower()
    if kind not in _FAMILIES and kind != "management":
        return None
    vrf, at = "management" if kind == "management" else "", 2
    if words[at].lower() in ("vrf", "topology") and len(words) > at + 2:
        vrf, at = words[at + 1] if words[at].lower() == "vrf" else "", at + 2
    return vrf if begins_a_destination(words[at]) else None


def states_a_route(line: str) -> bool:
    """Whether *line* states a static route (:func:`vrf_of_a_route`)."""
    return vrf_of_a_route(line) is not None


def unread_routes_row(
    head: str, count: int, vrfs: Iterable[str],
    why: str = "its destination or its next hop",
) -> str:
    """The row that says *count* route lines are not read, and holds
    the job.

    Args:
        head: Where the routes are, as the row begins (``ip route``).
        count: How many lines.
        vrfs: Their VRFs, ``""`` for the global table, each once.
        why: What of such a line is not read.
    """
    where = a_few_named([
        f"VRF {shown_name(vrf)}" if vrf else "the global table" for vrf in vrfs
    ])
    return row_that_holds_the_job(
        f"{head}: {count} route(s) in {where} whose line is not read, for {why}: not in the output"
    )


def begins_a_destination(word: str) -> bool:
    """Whether *word* is where a route's destination would be, and not a
    keyword (``ip route static bfd ...``, ``maximum path ipv4 4``)."""
    return word[:1].isdigit() or ":" in word


def read_destination(words: Sequence[str], version: int) -> tuple[str, int]:
    """The destination *words* begin with, as ``<prefix>/<length>``, and
    how many words it is; ``("", 0)`` where it is none.

    Args:
        words: The words of the line from the destination on.
        version: 4 or 6: a prefix of the other family is none.
    """
    first = words[0]
    if "/" in first:
        try:
            read = ipaddress.ip_interface(first)
        except ValueError:
            return "", 0
        return (first, 1) if read.version == version else ("", 0)
    # Cisco's pages allow the mask as four numbers; that a device prints
    # it so is not established (UNVERIFIED).
    if version == 4 and len(words) > 1 and _is_address(first, 4):
        try:
            return f"{first}/{_mask_to_prefix(words[1], vendor='static route')}", 2
        except ParseError:
            pass
    return "", 0


@dataclass
class StaticRoutes:
    """The static routes of a config, and what is said of those that are
    not in the tree, or not whole.

    Args:
        head: Where the routes are, as a row begins (``ip route``).
        table: The words of the platform.
        elsewhere_form: How the platform writes a next hop in another
            VRF, for the row that counts them.
    """

    head: str
    table: RouteWords
    elsewhere_form: str
    routes: list[CanonicalStaticRoute] = field(default_factory=list)
    _elsewhere: int = 0
    _settings: int = 0
    _without: dict[str, int] = field(default_factory=dict)
    _no_form: dict[str, int] = field(default_factory=dict)
    _in_part: int = 0
    _unread: int = 0
    #: The VRFs of the lines counted in ``_unread``, in the config's order.
    _unread_in: dict[str, None] = field(default_factory=dict)

    def add(self, words: Sequence[str], version: int, vrf: str) -> None:
        """Read one route line.

        Args:
            words: Its words, from the destination on (one at least).
            version: 4 or 6, the family the line is of.
            vrf: The VRF it is in, ``""`` for the global table.
        """
        destination, used = read_destination(words, version)
        tail = read_route_tail(words[used:], version, self.table) if used else None
        if tail is None:
            self._unread += 1
            self._unread_in[vrf] = None
            return
        own = vrf or "default"
        away = tail.options.get("vrf", own) != own
        if away or not _NAMES_A_VRF.isdisjoint(map(str.lower, tail.unread)):
            self._elsewhere += 1
            return
        if tail.no_form:
            self._no_form[tail.no_form] = self._no_form.get(tail.no_form, 0) + 1
            return
        self._in_part += bool(tail.unread)
        for word in tail.options:
            if word in self.table.not_carried:
                self._without[word] = self._without.get(word, 0) + 1
        self.routes.append(CanonicalStaticRoute(
            destination=destination,
            gateway=tail.gateway,
            interface=tail.interface,
            metric=tail.distance,
            vrf=vrf,
        ))

    def a_setting(self) -> None:
        """Count a line that sets something for static routes and is none,
        or is a route of a multicast table."""
        self._settings += 1

    def rows(self) -> list[str]:
        """A row for each kind of thing to say, none where there is
        nothing.  No row shows an address."""
        rows = next_hop_elsewhere_rows(self.head, self._elsewhere, self.elsewhere_form)
        if self._unread:
            rows.append(unread_routes_row(self.head, self._unread, self._unread_in))
        for word, what in self.table.no_form_for.items():
            if word in self._no_form:
                rows.append(row_that_holds_the_job(
                    f"{self.head}: {self._no_form[word]} route(s) to {what}: the tree has no form "
                    "for one, so they are not in the output"
                ))
        for word, without in self.table.not_carried.items():
            if word in self._without:
                rows.append(row_that_holds_the_job(
                    f"{self.head}: {self._without[word]} route(s) with {word}: {without}"
                ))
        if self._in_part:
            rows.append(row_that_holds_the_job(
                f"{self.head}: {self._in_part} route(s) with words after the next hop that are not "
                "read: each is in the output without them, and a distance among them is not in it"
            ))
        if self._settings:
            rows.append(
                f"{self.head}: {self._settings} line(s) with a setting of static routing or a route "
                "that is not unicast: not translated"
            )
        return rows
