"""The lines of a kept group that name a VLAN a map moved.

A Junos group's body is kept as its source states it
(``CanonicalIntent.group_content``) beside the tree that already has what
was read of it, and is written back between two Junos configs.  Of a body
that names a VLAN the operator renumbers or drops, the lines that name it
are no longer true, and written again they bring the VLAN back under its
old id.  Every other line is as right as it was, and can state what the
tree does not (``authentication-order``).  Up to 0.8.2 all the bodies
went, with a sentence that said nothing was lost.

A set line holds its whole path, so a line can go alone.  A word counts
only where the grammar has a VLAN or an interface there: ``mtu 20``, the
``unit 20`` of a port that is not VLAN 20's and a VLAN called ``default``
beside ``route default`` are no match.  A wildcard (``vlans <*>``) names
no VLAN.

The parser moves names too: a routed unit goes by the number of the VLAN
that names it (``irb.5`` of VLAN 101 is ``irb.101``).  That is a renaming
and no more, so the lines that name the unit are written with its name.

Public functions:
    * :func:`take_out_lines_of_moved_vlans`
    * :func:`rename_units_in_groups`
    * :func:`units_named_in`
    * :func:`without_groups`
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections.abc import Collection, Iterator, Mapping
from itertools import pairwise
from typing import TYPE_CHECKING

from ..limits import charge, ticked

if TYPE_CHECKING:
    from .intent import CanonicalIntent

#: A word after which a VLAN stands, by its id or its name: ``vlan
#: members``, ``protocols vstp vlan``, ``guest-vlan``.
_THEN_A_VLAN = re.compile(r"(?<![a-z0-9-])(?:[a-z0-9-]+-)?vlan")

#: One after which its id stands and nothing else: ``vlan-id``,
#: ``native-vlan-id``, ``vlan-id-list``, a filter's ``user-vlan-id``.
_THEN_AN_ID = re.compile(r"(?<![a-z0-9-])(?:[a-z0-9-]+-)?vlan-id(?:-list)?")

#: One after which ONE range stands, which cannot be written as two.
_THEN_ONE_RANGE = frozenset({"vlan-id-range"})

#: The levels a VLAN is defined at, by its name.
_VLANS = frozenset({"vlans", "bridge-domains"})

#: One after which text of the operator's own stands.
_THEN_FREE_TEXT = frozenset({"announcement", "description", "host-name", "message"})

#: The levels whose lines ask for a VLAN or an interface: a condition
#: of a filter's or a policy's term, which matches more without it.
_CONDITIONS = frozenset({"firewall", "policy-options"})

#: One after which the name of a group stands, below the top level.
_THEN_A_GROUP = frozenset({"apply-groups", "apply-groups-except"})

#: The table a line of the main instance states its routes for, where it
#: names one of the main tables.
_MAIN_TABLES = frozenset({"inet.0", "inet6.0"})

#: A run of ids, and an id behind its tag protocol (``0x8100.20``).
_RUN = re.compile(r"(\d{1,4})-(\d{1,4})")
_WITH_A_TPID = re.compile(r"0x[0-9a-f]{4}\.(\d{1,4})", re.I)

#: What a line is found to be: kept as it is, kept though it names a
#: moved VLAN, or not written back.
_STANDS, _STILL_NAMES, _GOES = "stands", "still names", "goes"


class _Moved:
    """What a map moved, as a line of a group can name it."""

    def __init__(
        self, ids: Collection[int], names: set[str], interfaces: set[str],
        routes: set[tuple[str, str]], networks: set[str],
    ) -> None:
        self.ids = sorted(ids)
        self.numbers = {str(vid) for vid in ids}
        self.names = names
        self.interfaces = interfaces
        self.routes = routes
        self.networks = networks
        self.pools: set[str] = set()
        # The DHCP server groups that bind an interface that stands.
        self.serving: set[str] = set()

    def what_is_left(self, value: str) -> list[str]:
        """*value*, an id or a run of ids, without the moved ones."""
        if value in self.numbers:
            return []
        run = _RUN.fullmatch(value)
        if run is None:
            return [value]
        low, high = int(run[1]), int(run[2])
        inside = self.ids[bisect_left(self.ids, low):bisect_right(self.ids, high)]
        if not inside:
            return [value]
        left = []
        for vid in [*inside, high + 1]:
            if low < vid:
                left.append(str(low) if low == vid - 1 else f"{low}-{vid - 1}")
            low = vid + 1
        return left


def _level(line: list[str]) -> int:
    """Where the statement of *line* begins: after the instance it is in."""
    return 2 if line[0] == "routing-instances" else 0


def _routes_table(line: list[str]) -> str:
    """The routing instance *line* states its routes for, by its level or
    by the table it names (``rib A.inet.0``); ``""`` for the main one."""
    at = _level(line)
    if at:
        return line[1]
    if line[at + 1:at + 2] != ["rib"] or len(line) < at + 3 or line[at + 2] in _MAIN_TABLES:
        return ""
    return re.sub(r"\.inet6?\.0$", "", line[at + 2])


def _pool_of(line: list[str]) -> tuple[str, int] | None:
    """The name of the DHCP pool *line* is of and where it stands."""
    if line[:3] == ["access", "address-assignment", "pool"] and len(line) > 3:
        return line[3], 3
    if line[:4] == ["system", "services", "dhcp", "pool"] and len(line) > 4:
        return line[4], 4
    return None


_SERVER_GROUP = ["system", "services", "dhcp-local-server", "group"]


def _of_a_gone_object(line: list[str], moved: _Moved) -> bool:
    """Whether *line* is under the name of a VLAN, an interface, a static
    route or a DHCP pool that is gone or is called something else."""
    at = _level(line)
    if len(line) > at + 1 and line[at] in _VLANS and line[at + 1] in moved.names:
        return True
    if line[0] == "interfaces" and line[2:3] == ["unit"] and len(line) > 3:
        if f"{line[1]}.{line[3]}" in moved.interfaces:
            return True
        if line[3] == "0" and line[1] in moved.interfaces:
            return True
    pool = _pool_of(line)
    if pool is not None and (pool[0] in moved.pools or pool[0] in moved.networks):
        return True
    # The server group of a pool that is gone, by its name: one with no
    # interface is a commit error.  One that serves another interface
    # still stands.
    if line[:4] == _SERVER_GROUP and line[4:5] and line[4] in moved.pools - moved.serving:
        return True
    return any(
        line[i:i + 2] == ["static", "route"]
        and (_routes_table(line), line[i + 2]) in moved.routes
        for i in range(at, min(at + 5, len(line) - 2))
    )


def _read(line: list[str], moved: _Moved) -> tuple[str, list[list[str]]]:
    """What becomes of *line*, and the lines written for it: itself, none,
    or one for each id or run of ids its range names beside the moved."""
    at = _level(line) if line else 0
    if len(line) <= at:
        return _STANDS, [line]
    condition = line[at] in _CONDITIONS
    if not condition and _of_a_gone_object(line, moved):
        return _GOES, []
    if any(
        word in moved.interfaces and before not in _THEN_FREE_TEXT
        for before, word in pairwise(line)
    ):
        return (_STILL_NAMES, [line]) if condition else (_GOES, [])
    for at, word in enumerate(line[:-1]):
        if word == "vlan-tags":
            tags = [_WITH_A_TPID.sub(r"\1", w) for w in line[at + 1:]]
            if any(
                kind in ("outer", "inner") and tag in moved.numbers
                for kind, tag in pairwise(tags)
            ):
                return _GOES, []
            continue
        by_name = _THEN_A_VLAN.fullmatch(word) is not None
        if not by_name and _THEN_AN_ID.fullmatch(word) is None and word not in _THEN_ONE_RANGE:
            continue
        where = at + 1 + (by_name and line[at + 1] == "members" and len(line) > at + 2)
        value = line[where]
        left = [] if by_name and value in moved.names else moved.what_is_left(value)
        if left == [value]:
            continue
        if condition or (word in _THEN_ONE_RANGE and len(left) > 1):
            return _STILL_NAMES, [line]
        # A line a value, as the parser writes out a list
        # (``_set_statements``), each with the whole path.
        charge("words", len(left) * len(line), value)
        return _GOES, [[*line[:where], kept, *line[where + 1:]] for kept in left]
    return _STANDS, [line]


def _without(
    bodies: dict[str, list[list[str]]], moved: _Moved,
) -> tuple[dict[str, list[list[str]]], dict[str, tuple[int, int]]]:
    """*bodies* without the lines that name what *moved*, and by group how
    many went and how many stand though they name it."""
    written: dict[str, list[list[str]]] = {}
    counted: dict[str, tuple[int, int]] = {}
    for group, body in bodies.items():
        new_body: list[list[str]] = []
        gone = still = 0
        for line in ticked(body):
            found, instead = _read(line, moved)
            gone += found == _GOES
            still += found == _STILL_NAMES
            new_body.extend(instead)
        written[group], counted[group] = new_body, (gone, still)
    return written, counted


def _write_back(
    intent: CanonicalIntent, written: dict[str, list[list[str]]],
) -> dict[str, int]:
    """Give *intent* the bodies *written*.  A group with no line left is not
    written, and a line of another that applies it would name a group the
    output does not define: returned is how many such lines went, by group."""
    emptied = {group for group, body in written.items() if not body}
    more = without_groups(written, emptied)
    intent.group_content = {group: body for group, body in written.items() if body}
    intent.apply_groups = [g for g in intent.apply_groups if written.get(g, True)]
    return more


#: The groups the warnings name before one counts the rest.
_GROUPS_NAMED = 20


def take_out_lines_of_moved_vlans(
    intent: CanonicalIntent, *, ids: Collection[int], names: set[str],
    interfaces: set[str], routes: set[tuple[str, str]], networks: set[str],
    pools: set[str],
) -> list[str]:
    """Take out of each kept group the lines that name a VLAN a map moved.

    A line that names others beside it (``members 10-30``, a list) stays
    with the others.  A line of a filter's or a policy's term stays as it
    is, and is said: without its condition the term matches more.

    Args:
        intent: The tree, its VLANs moved.
        ids: The ids the map moved or dropped, VLANs' and tags'.
        names: The names of the VLANs that are gone: dropped, or merged
            into one of another name.
        interfaces: The interfaces that are gone or are called something
            else now, by the name they had.
        routes: The static routes that went and have no other next hop, by
            routing instance and destination.  One destination can be in two
            tables, and the lines of the other stand.
        networks: The networks no DHCP pool of the tree has any more.
        pools: The names, in the source, of the DHCP pools that are gone.
            The group need not state a pool's network: another place can.

    Returns:
        The sentences for the job's warnings: how many lines of which
        group, never what a line says, since it can hold a key.
    """
    if not ids or not intent.group_content:
        return []
    moved = _Moved(ids, set(names), interfaces, routes, networks)
    moved.pools |= pools
    still_named = {vlan.name for vlan in intent.vlans}
    for body in intent.group_content.values():
        for line in ticked(body):
            # A second name of a moved VLAN is on no record of the tree.
            if (
                len(line) == 4 and line[0] in _VLANS
                and line[2] == "vlan-id" and line[3] in moved.numbers
                and line[1] not in still_named
            ):
                moved.names.add(line[1])
            if (
                line[:4] == _SERVER_GROUP and line[5:6] == ["interface"] and len(line) > 6
                and interfaces.isdisjoint(line[6:]) and "exclude" not in line[7:]
            ):
                moved.serving.add(line[4])
            pool = _pool_of(line)
            if pool is not None and any(
                before == "network" and word in networks
                for before, word in pairwise(line)
            ):
                moved.pools.add(pool[0])
    written, counted = _without(intent.group_content, moved)
    for group, more in _write_back(intent, written).items():
        counted[group] = (counted[group][0] + more, counted[group][1])
    said = []
    touched = 0
    for group, (gone, still) in counted.items():
        if not gone and not still:
            continue
        touched += 1
        if touched > _GROUPS_NAMED:
            continue
        if gone:
            said.append(
                f"vlan_rename: {gone} line(s) of the apply-group {group} named a VLAN the "
                f"map renumbers or drops, or what went with it, and are not written as the "
                f"source has them; what was read of them is in the output outside the group. "
                f"Look at groups {group} in the source for a setting that is in no output"
            )
        if still:
            said.append(
                f"vlan_rename: {still} line(s) of the apply-group {group} are written as the "
                f"source has them and still name a VLAN the map renumbers or drops, or its "
                f"interface: a condition of a filter or a policy, or one range of ids, says "
                f"something else without it. Change them by hand, in groups {group}"
            )
    if touched > _GROUPS_NAMED:
        said.append(
            f"vlan_rename: {touched - _GROUPS_NAMED} more apply-group(s) have such lines"
        )
    return said


#: A routed unit, the device and its number apart.
_UNIT = re.compile(r"(?<![a-z])([a-z]+)\.(\d{1,10})")


def rename_units_in_groups(
    intent: CanonicalIntent, names: Mapping[str, str], gone: Collection[str],
) -> tuple[dict[str, int], list[str], list[str]]:
    """Give each routed unit the name it goes by in the lines of the kept
    groups, all at once, so that two units can take one another's.

    A line that names a unit of *gone* goes.  Where a condition of a filter
    or a policy names one, its whole group goes: the number is another
    unit's now, and the term would match that one, or, without the line,
    everything.  A range of units (``interface irb.5 upto irb.9``) goes if a
    unit in it, or one that comes to be in it, is given another name.

    Args:
        intent: The tree; its groups are changed in place.
        names: The name each unit goes by, by its own (``irb.5``).
        gone: The units that are in the tree no more.

    Returns:
        How many lines that name a unit of *gone* went, by group, those that
        applied an emptied group among them; the groups that lost a range;
        and the groups that went whole.
    """
    if not intent.group_content:
        return {}, [], []
    numbers: dict[str, list[int]] = {}
    for name in {*names, *names.values(), *gone}:
        unit = _UNIT.fullmatch(name)
        if unit is not None:
            numbers.setdefault(unit[1], []).append(int(unit[2]))
    for of_device in numbers.values():
        of_device.sort()
    stand = {
        group: [line for line in ticked(body) if not _a_range_over(line, numbers)]
        for group, body in intent.group_content.items()
    }
    written, counted = _without(stand, _Moved((), set(), set(gone), set(), set()))
    whole = [group for group, (_went, still) in counted.items() if still]
    ranges = [
        group for group, body in intent.group_content.items()
        if group not in whole and len(stand[group]) < len(body)
    ]
    for group, body in written.items():
        written[group] = [] if group in whole else [
            _with_the_names(line, names) for line in ticked(body)
        ]
    lost = {
        group: went for group, (went, still) in counted.items() if went and not still
    }
    for group, more in _write_back(intent, written).items():
        lost[group] = lost.get(group, 0) + more
    return lost, ranges, whole


def units_named_in(line: list[str]) -> Iterator[str]:
    """The units *line* of a group names, ``irb unit 5`` as ``irb.5``."""
    if line[:1] == ["interfaces"] and line[2:3] == ["unit"] and len(line) > 3:
        yield f"{line[1]}.{line[3]}"
    for before, word in pairwise(line):
        if before not in _THEN_FREE_TEXT and _UNIT.fullmatch(word):
            yield word


def _a_range_over(line: list[str], numbers: Mapping[str, list[int]]) -> bool:
    """Whether *line* states a range of units with one of *numbers*, by the
    device and in order, in it."""
    if "upto" not in line[1:-1]:
        return False
    at = line.index("upto", 1)
    low, high = _UNIT.fullmatch(line[at - 1]), _UNIT.fullmatch(line[at + 1])
    if low is None or high is None or low[1] != high[1]:
        return False
    of_device = numbers.get(low[1], [])
    first = bisect_left(of_device, int(low[2]))
    return first < len(of_device) and of_device[first] <= int(high[2])


def _with_the_names(line: list[str], names: Mapping[str, str]) -> list[str]:
    """*line* with the name each unit of *names* goes by, where the grammar
    has an interface."""
    new = [
        names.get(word, word) if before not in _THEN_FREE_TEXT else word
        for before, word in zip(["", *line], line, strict=False)
    ]
    if line[:1] == ["interfaces"] and line[2:3] == ["unit"] and len(line) > 3:
        name = names.get(f"{line[1]}.{line[3]}")
        if name is not None:
            new[3] = name.rpartition(".")[2]
    return new


def without_groups(
    bodies: dict[str, list[list[str]]], gone: Collection[str] | None = None,
) -> dict[str, int]:
    """Take out of *bodies* (in place) each line that applies a group that is
    not there below the top level, or keeps it from one (``vlans apply-groups
    G``): written, it names a group the output does not define.  A body that
    has no line left is a group that is gone too, for the lines of the others.

    Args:
        bodies: The lines of each group.
        gone: The groups that are not there; ``None`` for every one that
            has no body.

    Returns:
        How many lines went, by group; a group that lost none is not here.
    """
    # The body of each line that names a group, by that group: the bodies
    # are read once here and those that lose a line once more.
    named_in: dict[str, list[str]] = {}
    for group, body in bodies.items():
        for line in ticked(body):
            if _applies_a_group(line):
                named_in.setdefault(line[-1], []).append(group)
    if gone is None:
        gone = [name for name in named_in if not bodies.get(name)]
    left = {group: len(body) for group, body in bodies.items()}
    lost: dict[str, int] = {}
    todo = list(gone)
    done = set(todo)
    while todo:
        for group in named_in.get(todo.pop(), ()):
            lost[group] = lost.get(group, 0) + 1
            left[group] -= 1
            if not left[group] and group not in done:
                done.add(group)
                todo.append(group)
    for group in lost:
        bodies[group] = [
            line for line in ticked(bodies[group])
            if not (_applies_a_group(line) and line[-1] in done)
        ]
    return lost


def _applies_a_group(line: list[str]) -> bool:
    """Whether *line* ends in ``apply-groups G`` or ``apply-groups-except G``."""
    return len(line) > 1 and line[-2] in _THEN_A_GROUP
