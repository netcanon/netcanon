"""
Which ports the members of a Junos ``interface-range`` are.

What the range states is given to them where ``parse.parse_intent``
folds the ranges.  The rules are Juniper's pages on
interface ranges, read as excerpts, not in full:

* a ``member-range`` is "all possible interfaces between start-range
  and end-range", in the order of slot, PIC and port;
* a ``member`` may hold numbers in square brackets
  (``et-0/[1-10]/0``, ``et-0/[1,2,3]/3``), or ``*``, which stands for
  a number of ports that is the platform's;
* the port's own statement has priority over its range's, and a range
  defined earlier over a later one.

UNVERIFIED: that a statement an applied group makes for the port has
priority over its range, as the port's own has; and that a range
stated at the top level is defined before one a group states, and the
groups' in the order they are applied.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator
from itertools import chain, product
from typing import Any

from ..._tier3_detection import row_that_holds_the_job
from ...limits import charge, ticked
from .._helpers import a_few_named

#: A port: its type, slot, PIC and port number.
_PORT_RE = re.compile(r"([a-z]{2,4})-([0-9]{1,4})/([0-9]{1,4})/([0-9]{1,4})")
#: The same with numbers in square brackets.
_BRACKETS_RE = re.compile(
    r"([a-z]{2,4})-([0-9]{1,4}|\[[0-9,-]{1,64}\])"
    r"/([0-9]{1,4}|\[[0-9,-]{1,64}\])/([0-9]{1,4}|\[[0-9,-]{1,64}\])"
)
_FROM_TO_RE = re.compile(r"([0-9]{1,4})(?:-([0-9]{1,4}))?")
#: What makes a ``member`` a pattern and no port's name.
_A_WILDCARD = frozenset("*?[]<>")

_Place = tuple[int, int, int]

#: Why a range, or a port of one, is in a row, in the order of the rows.
NO_MEMBER = (
    "no member is stated, so what it holds is given to no port"
)
WILDCARD = (
    "a member that is a wildcard, other than numbers in square brackets, "
    "stands for as many ports as the platform has; it is given to no port"
)
NOT_A_RANGE = (
    "a member-range that does not go up from one port to another of the "
    "same type (<type>-<slot>/<pic>/<port>) is given to no port"
)
ACROSS_SLOTS = (
    "a member-range goes over more than one slot or PIC, and the config does "
    "not say how many ports each has; it is given to its two ends and to the "
    "ports between that have a statement under interfaces, are in another "
    "interface-range or are in a routing instance, and any other is missing"
)
#: What a row of the last three adds for a range that states ``disable``:
#: such a port keeps the target's own default, which is often up.
SHUT_BY_HAND = (
    ".  The range switches its ports off (disable): shut the ports that are "
    "not in the output by hand on the target"
)
REASONS = (NO_MEMBER, WILDCARD, NOT_A_RANGE, ACROSS_SLOTS)


class RangeRows:
    """What of the ranges is not translated: by reason, the ranges
    it is said of, in the order met."""

    def __init__(self) -> None:
        self._met: dict[tuple[str, bool], dict[str, None]] = {}

    def say(self, reason: str, name: str, *, off: bool = False) -> None:
        """Say *reason* of the range *name*, which switches its ports
        *off*."""
        self._met.setdefault((reason, off), {})[name] = None

    def rows(self) -> list[str]:
        """A row for each reason, a few names and a count of the rest;
        the ranges that switch their ports off in a row of their own.
        But for a range with no member, the source configures ports the
        output does not have: such a row holds the job ``partial``."""
        return [
            (str if reason == NO_MEMBER else row_that_holds_the_job)(
                f"interfaces interface-range {a_few_named(list(self._met[reason, off]))}: "
                f"{reason}{SHUT_BY_HAND if off else ''}"
            )
            for reason in REASONS for off in (False, True) if (reason, off) in self._met
        ]


def _port(name: str) -> tuple[str, _Place] | None:
    """The type and the place of the port *name*, written with its
    unit 0 or without; ``None`` for any other name."""
    match = _PORT_RE.fullmatch(name.removesuffix(".0"))
    if match is None:
        return None
    return match[1], (int(match[2]), int(match[3]), int(match[4]))


def _name(kind: str, place: Iterable[int]) -> str:
    return f"{kind}-{'/'.join(map(str, place))}"


def _in_brackets(word: str) -> Iterator[str] | None:
    """The ports of a ``member`` with numbers in square brackets,
    counted before one is made; ``None`` where *word* is another
    wildcard."""
    match = _BRACKETS_RE.fullmatch(word)
    if match is None:
        return None
    numbers: list[list[range]] = []
    many = 1
    for part in match.groups()[1:]:
        spans = [_FROM_TO_RE.fullmatch(span) for span in part.strip("[]").split(",")]
        runs = [range(int(span[1]), int(span[2] or span[1]) + 1) for span in spans if span]
        if len(runs) < len(spans) or not all(runs):
            return None
        numbers.append(runs)
        many *= sum(map(len, runs))
    charge("ports", many, f"member {word}")
    return (_name(match[1], place) for place in product(*(chain(*runs) for runs in numbers)))


def _ends_of(what: list[str]) -> tuple[str, _Place, _Place] | None:
    """The type and the two ends of a ``member-range``, whose words
    after the keyword are *what*; ``None`` where they are no range."""
    if len(what) != 3 or what[1] != "to":
        return None
    low, high = _port(what[0]), _port(what[2])
    if low is None or high is None or low[0] != high[0] or low[1] > high[1]:
        return None
    return low[0], low[1], high[1]


def members_of_ranges(
    range_state: dict[str, dict[str, Any]], stated: Iterable[str], said: RangeRows,
) -> dict[str, list[str]]:
    """The ports each range's statements are given to, each once: a
    port written with its unit 0 is the port.

    Args:
        range_state: By name, the ``members`` and the ``ranges`` (the
            words after ``member-range``) each range states, its
            ``attrs``, and whether it ``states`` anything else.
        stated: The names of the interfaces the output has a record
            for without the ranges: the ports a range across slots is
            known to mean are looked for among these and among the
            members of every range.
        said: Where what is given to no port is said, of a range that
            states something: one that does not loses nothing.
    """
    members: dict[str, dict[str, None]] = {}
    across: list[tuple[str, str, _Place, _Place]] = []
    for rname, rstate in ticked(range_state.items()):
        found = members.setdefault(rname, {})
        reasons = [] if rstate["members"] or rstate["ranges"] else [NO_MEMBER]
        for word in ticked(rstate["members"]):
            ports = _in_brackets(word) if _A_WILDCARD.intersection(word) else (word.removesuffix(".0"),)
            if ports is None:
                reasons.append(WILDCARD)
            else:
                found.update(dict.fromkeys(ticked(ports)))
        for what in ticked(rstate["ranges"]):
            ends = _ends_of(what)
            if ends is None:
                reasons.append(NOT_A_RANGE)
                continue
            kind, low, high = ends
            if low[:2] == high[:2]:
                charge("ports", high[2] - low[2] + 1, f"member-range {' '.join(what)}")
                found.update((_name(kind, (*low[:2], n)), None) for n in range(low[2], high[2] + 1))
            else:
                reasons.append(ACROSS_SLOTS)
                across.append((rname, *ends))
                found.update({_name(kind, low): None, _name(kind, high): None})
        if rstate["states"]:
            for reason in reasons:
                said.say(reason, rname, off=rstate["attrs"].get("enabled") is False)
    if across:
        named: dict[str, set[_Place]] = {}
        for name in ticked(chain(stated, *members.values())):
            port = _port(name.partition(".")[0])
            if port is not None:
                named.setdefault(port[0], set()).add(port[1])
        in_order = {kind: sorted(places) for kind, places in named.items()}
        for rname, kind, low, high in ticked(across):
            places = in_order[kind]
            first, last = bisect_left(places, low), bisect_right(places, high)
            charge("ports", last - first, "member-range")
            members[rname].update((_name(kind, place), None) for place in places[first:last])
    return {rname: list(found) for rname, found in members.items()}
