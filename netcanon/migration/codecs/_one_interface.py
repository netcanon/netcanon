"""One interface, however many stanzas a config opens it in.

A device applies the lines of an interface to one interface, in the order
it meets them, whichever stanza they are in.  The parsers of IOS-XE CLI,
NX-OS, OS10, AOS-CX and IOS XR read it so: a stanza that is met again goes
on with the record of the first (``one_of`` of :func:`._scanner.scan_stanzas`,
which is given :func:`one_interface`).  What the headers say beyond that,
and no parser reads, is in the rows of :func:`rows_of_headers`: a line that
takes an interface back, and an interface that is also written by a short
form of its name.  Where a parser reads the headers apart from the records,
for the members of its LAGs, :func:`members_as_recorded` gives a member the
name its record has.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from itertools import islice, pairwise
from string import ascii_lowercase
from typing import TYPE_CHECKING

from .._tier3_detection import LEFT_OUT_ROWS_SHOWN, row_that_holds_the_job
from ..limits import ticked
from ._helpers import shown_name

if TYPE_CHECKING:
    from ..canonical.intent import CanonicalInterface, CanonicalLAG

#: Types that are a kind of interface of their own although the name of
#: another kind begins with them (``tunnel-ipsec``, ``tunnel-te``,
#: ``Ethernet-Internal``, ``vfc-port-channel``): no short form of it.
_KINDS_OF_THEIR_OWN = frozenset({"ethernet", "tunnel", "tunnel-ip", "vfc"})


def one_interface(name: str) -> str:
    """What tells an interface from another, of the *name* its header
    gives: ``Vlan 10``, ``vlan10`` and ``Vlan10`` are one."""
    return "".join(name.split()).lower()


def rows_of_headers(
    raw: str,
    header: Callable[[str], re.Match[str] | None],
    name: Callable[[re.Match[str]], str],
    interfaces: Iterable[CanonicalInterface],
) -> list[str]:
    """The rows, each of which holds the job, for what the headers of a
    config say of its interfaces and the records do not hold.

    Args:
        raw: The config, as the interface reader is given it.
        header: What matches the line that opens an interface's stanza.
        name: The interface a match of *header* names.
        interfaces: The records that were read.
    """
    return [
        *_rows_of_the_taken_back(raw, header, name),
        *_rows_of_short_forms(iface.name for iface in interfaces),
    ]


def members_as_recorded(
    lags: list[CanonicalLAG], interfaces: Iterable[CanonicalInterface],
) -> list[CanonicalLAG]:
    """*lags*, each member under the name of its record and once: a later
    stanza can write ``gigabitethernet 1/0/1`` for the port the first one
    calls ``GigabitEthernet1/0/1``."""
    recorded: dict[str, str] = {}
    for iface in ticked(interfaces):
        recorded.setdefault(one_interface(iface.name), iface.name)
    for lag in lags:
        lag.members = list(dict.fromkeys(
            recorded.get(one_interface(member), member) for member in lag.members
        ))
    return lags


def _bounded(rows: Iterable[str], rest: str) -> list[str]:
    """At most ``LEFT_OUT_ROWS_SHOWN`` of *rows*, and *rest* where there
    are more."""
    shown = list(islice(rows, LEFT_OUT_ROWS_SHOWN + 1))
    if len(shown) > LEFT_OUT_ROWS_SHOWN:
        shown[-1] = rest
    return [row_that_holds_the_job(row) for row in shown]


def _type_and_number(key: str) -> tuple[str, str]:
    """``ethernet1/1-4`` as ``("ethernet", "1/1-4")``."""
    number = key.lstrip(ascii_lowercase + "-")
    return key[:len(key) - len(number)], number


def _rows_of_the_taken_back(
    raw: str,
    header: Callable[[str], re.Match[str] | None],
    name: Callable[[re.Match[str]], str],
) -> list[str]:
    """A row for each interface that a line in column 0 takes back after
    its stanza (``no interface Vlan10``, ``default interface Ethernet1/1``).

    The device goes on without what the stanza states ahead of that line;
    the line is not read, and the record keeps it.  A line that names no
    interface opened ahead of it takes nothing back, unless it names more
    than one (``default interface range ...``, ``Ethernet1/1-4``): it is
    then taken to name each that is ahead of it, which errs to the side of
    saying too much.
    """
    opened: dict[str, str] = {}
    taken: dict[str, None] = {}
    ahead_of_a_range = 0
    for line in ticked(raw.splitlines()):
        found = header(line)
        if found is not None:
            opened.setdefault(one_interface(name(found)), name(found))
            continue
        word, _, rest = line.partition(" ")
        if word.lower() not in ("no", "default"):
            continue
        found = header(rest.lstrip())
        if found is None:
            continue
        key = one_interface(name(found))
        number = _type_and_number(key)[1]
        if key in opened:
            taken[key] = None
        elif key == "range" or "-" in number or "," in number:
            ahead_of_a_range = len(opened)
    taken.update(dict.fromkeys(islice(opened, ahead_of_a_range)))
    return _bounded(
        (
            f"interface {shown_name(opened[key])}: taken back by a later line of the "
            "config (`no interface` or `default interface`), which is not read: the "
            "output still has what is stated ahead of that line"
            for key in taken
        ),
        "interface: more of them are taken back by a later line of the config",
    )


def _rows_of_short_forms(names: Iterable[str]) -> list[str]:
    """A row for each of *names* that is a short form of another
    (``Gi1/0/1`` beside ``GigabitEthernet1/0/1``): the same number, and a
    type the other's begins with, and that is no kind of its own.  The
    device has one interface there, and the tree two records, each with a
    part of what is stated."""
    by_number: dict[str, dict[str, str]] = {}
    for name in ticked(names):
        kind, number = _type_and_number(one_interface(name))
        if kind and number:
            by_number.setdefault(number, {}).setdefault(kind, name)
    found: dict[str, str] = {}
    for kinds in by_number.values():
        # Where any type begins with this one, the next in order does.
        ordered = sorted(kinds)
        for short, long in pairwise(ordered):
            if long.startswith(short) and short not in _KINDS_OF_THEIR_OWN:
                found[kinds[short]] = kinds[long]
    return _bounded(
        (
            f"interface {shown_name(short)}: a short form of {shown_name(long)}, which is "
            "also in the config: the two are written apart, and the device has one "
            "interface with what both state"
            for short, long in found.items()
        ),
        "interface: more of them are also written by a short form of the name",
    )
