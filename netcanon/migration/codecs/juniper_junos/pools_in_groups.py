"""The DHCP pools an output's configuration groups give already.

Between two Junos configs the body of an applied group is written as the
source has it (``CanonicalIntent.group_content``), beside the lines the
renderer makes of the tree, which holds what the group gave.  For most
statements the two are one statement with one value.  A DHCP pool is
not: the tree has no name for it, so the renderer names it after its
interface (``pool_irb_101``), and the output had two pools for one
network -- the group's, and that one.  Juniper's page on
address-assignment pools says that two pools with one network prefix
cannot be created; what a device does with such an output has not been
seen.

So each pool is written once:

* in its group, where the groups' lines as they are applied give the
  pool the tree holds: its name, network, ranges, options and interface;
* outside, where anything differs (a part of the pool stated outside the
  group, a pattern's lines, a VLAN the operator renumbered).  The
  groups' lines for that pool are then left out, and the job says so.
  Where one of them states what is in no other line of the output (an
  option the parser does not read), it is a review line, and the job is
  ``partial``.

A pattern's lines (``pool <*>``) are given to every pool they match, so
one goes only where it would give a pool written outside something else
than that pool has: a second range, another router.  A server group that
is left with no interface is not written: one that binds none is a commit
error.

Public functions:
    * :func:`settle`
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ...canonical.intent import CanonicalDHCPPool, CanonicalIntent
from ...limits import ticked
from .._helpers import a_few_named
from .dhcp_pools import own_addresses_of, pool_names, shown_name, unread_statements
from .group_wildcards import MOST_PATTERNS, is_wildcard, read_pattern
from .parse import apply_access, apply_system_services_dhcp, pool_of_entry, unit_0_as_held
from .port_names import logical_unit
from .server_groups import ServerGroups

#: Where a pool, a pool of the older form and a server group stand, each
#: followed by its name.
_POOL = ["access", "address-assignment", "pool"]
_OLDER_POOL = ["system", "services", "dhcp", "pool"]
_SERVER = ["system", "services", "dhcp-local-server", "group"]

#: The statements of a pool that say which addresses it hands out.
_ADDRESSES = frozenset({"network", "range", "excluded-address", "excluded-range"})


@dataclass
class Settled:
    """Where each DHCP pool of an output is written.

    Attributes:
        names: The name of each pool written outside the groups, by its
            place in ``tree.dhcp_servers`` (:func:`.dhcp_pools.pool_names`).
            The others are the groups'.
        bound: The logical interfaces of the pools the groups give, each
            bound to a server group in one of them.
        bodies: The lines of each group, less those of the pools that
            are written outside and of the server groups left with no
            interface.
        gone: How many lines that is.
        lost: Those of them that state what is in no output.
        groups: The groups they were in, as a sentence shows them.
    """

    names: dict[int, str] = field(default_factory=dict)
    bound: set[str] = field(default_factory=set)
    bodies: dict[str, list[list[str]]] = field(default_factory=dict)
    gone: int = 0
    lost: list[tuple[str, ...]] = field(default_factory=list)
    groups: list[str] = field(default_factory=list)

    def said(self) -> str:
        """What the job says of the lines left out, or ``""``."""
        if not self.gone:
            return ""
        lines = (
            f"{self.gone} line(s) of the apply-group(s) {a_few_named(self.groups)} for a DHCP "
            "pool or its server group are not written in the group: what this output has of "
            "them is outside it"
        )
        if not self.lost:
            return lines
        return (
            f"{lines}, and {len(self.lost)} of the lines state(s) something that is in no output. "
            "Look at those groups in the source, and write it by hand"
        )


def _pool_named(line: Sequence[str]) -> str:
    """The name the parser keeps the pool of *line* by, or ``""``."""
    if line[:3] == _POOL and len(line) > 3:
        return line[3]
    if line[:4] == _OLDER_POOL and len(line) > 4:
        return f"_legacy:{line[4]}"
    return ""


def _bound(line: Sequence[str]) -> str:
    """The logical interface *line* binds a server group to, or ``""``."""
    if line[:4] == _SERVER and len(line) > 6 and line[5] == "interface" and "exclude" not in line[7:]:
        return logical_unit(line[6])
    return ""


def _given(
    bodies: Mapping[str, list[list[str]]], applied: Iterable[str],
) -> tuple[dict[str, dict[str, Any]], ServerGroups]:
    """The pools and the server groups' interfaces that the lines of the
    groups *applied* give, read as the parser reads them: the first
    group's last, so that its values win."""
    pools: dict[str, dict[str, Any]] = {}
    binds = ServerGroups()
    for group in reversed(list(applied)):
        for line in ticked(bodies.get(group, ())):
            if is_wildcard(_pool_named(line)):
                continue
            if line[:3] == _POOL:
                apply_access(line[1:], pools)
            elif line[:2] == ["system", "services"]:
                apply_system_services_dhcp(line[2:], pools, binds)
    return pools, binds


def settle(
    tree: CanonicalIntent, name_of: Callable[[CanonicalDHCPPool, int], str],
) -> Settled:
    """Where each DHCP pool of *tree* is written, and the bodies of its
    groups without the lines of the pools written outside them.

    Args:
        tree: The tree to render.  It is not changed.
        name_of: The name a pool has outside of a group after its
            interface, from the pool and its place in
            ``tree.dhcp_servers``.
    """
    bodies = {g: tree.group_content[g] for g in tree.apply_groups if tree.group_content.get(g)}
    settled = Settled(bodies=bodies)
    if not bodies:
        settled.names = pool_names(tree.dhcp_servers, name_of, dict(enumerate(tree.dhcp_servers)))
        return settled
    given, binds = _given(bodies, tree.apply_groups)
    own = own_addresses_of(tree)
    records = {i.name for i in ticked(tree.interfaces)}
    bound = {unit_0_as_held(name, records) for units in binds.groups().values() for name in ticked(units)}
    places: list[int] = []
    served_outside: set[str] = set()
    for place, pool in enumerate(ticked(tree.dhcp_servers)):
        entry = given.get(pool._name)
        # A pool is linked to its interface by address, whatever the
        # server group that binds it is called (:mod:`.server_groups`).
        same_interface = not pool.interface or pool.interface in bound
        served = logical_unit(pool.interface) if pool.interface else ""
        if entry is not None and same_interface and _alike(pool, pool_of_entry(entry, own)):
            settled.bound.add(served)
            continue
        places.append(place)
        served_outside.add(served)
    written = {tree.dhcp_servers[place]._name for place in ticked(places)}
    settled.names = pool_names(tree.dhcp_servers, name_of, places, given.keys() - written)
    outside = {
        pool._name: _Outside(pool, settled.names[place], unread_statements(given.get(pool._name) or {}))
        for place, pool in ((place, tree.dhcp_servers[place]) for place in ticked(places))
    }
    _take_out(settled, outside, served_outside - settled.bound - {""})
    return settled


def statements_written(settled: Settled) -> set[tuple[str, ...]]:
    """The statements of the groups the output has, or whose loss a review
    line says.  A line that states more of an interface of a server group
    binds the interface as well."""
    lines = [*settled.lost, *(tuple(line) for body in settled.bodies.values() for line in ticked(body))]
    return {*lines, *(line[:7] for line in ticked(lines) if list(line[:4]) == _SERVER and "exclude" not in line)}


def _alike(pool: CanonicalDHCPPool, other: CanonicalDHCPPool) -> bool:
    """Whether two pools state the same, whatever interface they are on."""
    return pool.model_dump(exclude={"interface"}) == other.model_dump(exclude={"interface"})


@dataclass(frozen=True)
class _Outside:
    """A pool written outside the groups.

    Attributes:
        pool: The pool.
        name: The name it is written with.
        unread: The ranges and the exclusions the groups state of it
            that the parser cannot read, and so the pool has not.
    """

    pool: CanonicalDHCPPool
    name: str
    unread: frozenset[tuple[str, str]]


def _is_not_read(line: Sequence[str]) -> bool:
    """Whether *line*, of a pool or a server group, states something the
    parser takes nothing of."""
    if line[:3] == _POOL and (len(line) < 5 or line[4:] == ["family", "inet"]):
        return False
    pools: dict[str, dict[str, Any]] = {}
    binds = ServerGroups()
    if line[:3] == _POOL:
        apply_access(line[1:], pools)
        return not any(pools.values())
    apply_system_services_dhcp(line[2:], pools, binds)
    # A pool of the older form is called by its network.
    return len(line) > 5 and not binds and not any(set(p) - {"network"} for p in pools.values())


def _is_lost(line: Sequence[str], of: _Outside) -> bool:
    """Whether *line*, of the pool *of*, states what the pool has not.  A
    pool's one gateway is the last the parser read, and a device may hand
    out every one it is given."""
    words = line[6:] if line[:3] == _POOL else line[5:]
    if words[:1] == ["dhcp-attributes"]:
        words = words[1:]
    if words[:1] == ["router"] and len(words) > 1:
        return words[1] != of.pool.gateway
    if tuple(words[:2]) in of.unread:
        return True
    return _is_not_read(line)


class _Given:
    """What a pattern's lines would give the pools written outside.

    Attributes:
        read: Whether the pattern is one this reads.
        matched: The pools the pattern matches by the name each is
            written with.
        left: Whether it matches one by the name the source has for it
            and not by that one.
        new: Whether it matches one by that name alone.
    """

    def __init__(self, word: str | None, outside: Iterable[_Outside]) -> None:
        pattern = read_pattern(word) if word is not None else None
        self.read = pattern is not None
        self.matched: list[CanonicalDHCPPool] = []
        self.left = self.new = False
        if pattern is None:
            return
        for one in ticked(outside):
            before, now = pattern.matches(one.pool._name), pattern.matches(one.name)
            self.left |= before and not now
            self.new |= now and not before
            if now:
                self.matched.append(one.pool)
        self.gateways = {pool.gateway for pool in self.matched}
        self.leases = {str(pool.lease_time) for pool in self.matched}
        self.domains = {pool.domain_name for pool in self.matched}
        self.servers = set.intersection(*(set(pool.dns_servers) for pool in self.matched)) if self.matched else set()

    def becomes(self, line: Sequence[str]) -> tuple[bool, bool]:
        """Whether *line* goes, and whether what it states is then in no
        output."""
        if not self.read:
            return True, True
        if _is_not_read(line):
            goes = self.new or (self.left and not self.matched)
            return goes, goes
        # A line that only opens the pool states nothing.
        if not self.matched or len(line) < 7:
            return False, False
        if line[6] in _ADDRESSES:
            return True, False
        attribute, value = line[7], line[8]
        if attribute == "router":
            return (self.gateways != {value},) * 2
        if attribute == "name-server":
            return (value not in self.servers,) * 2
        if attribute == "domain-name":
            return self.domains != {value}, "" in self.domains
        return self.leases != {value}, False


def _take_out(settled: Settled, outside: Mapping[str, _Outside], served: set[str]) -> None:
    """Take out of the bodies of *settled* the lines of the pools
    *outside*, those that bind a server group to an interface of *served*,
    and those of a server group that is left with no interface."""
    patterns: dict[str, _Given] = {}
    bodies = settled.bodies
    binds_left: dict[str, int] = {}
    for body in bodies.values():
        for line in ticked(body):
            unit = _bound(line)
            if unit:
                binds_left[line[4]] = binds_left.get(line[4], 0) + (unit not in served)

    def becomes(line: Sequence[str]) -> tuple[bool, bool]:
        """Whether *line* goes, and whether what it states is then in no
        output."""
        name = _pool_named(line)
        if is_wildcard(name):
            if not outside:
                return False, False
            if name not in patterns:
                patterns[name] = _Given(name if len(patterns) < MOST_PATTERNS else None, outside.values())
            return patterns[name].becomes(line)
        if name:
            of = outside.get(name)
            return of is not None, of is not None and _is_lost(line, of)
        if line[:4] != _SERVER or len(line) < 5:
            return False, False
        if _bound(line) in served:
            return True, False
        goes = not is_wildcard(line[4]) and not binds_left.get(line[4])
        return goes, goes and _is_not_read(line)

    for group, body in bodies.items():
        kept: list[list[str]] = []
        for line in ticked(body):
            goes, lost = becomes(line)
            if lost:
                settled.lost.append(tuple(line))
            if not goes:
                kept.append(line)
        if len(kept) < len(body):
            settled.gone += len(body) - len(kept)
            settled.groups.append(f"`{shown_name(group)}`")
            bodies[group] = kept
