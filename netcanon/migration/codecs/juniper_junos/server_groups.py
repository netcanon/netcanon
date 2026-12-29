"""Which interface each DHCP pool of a Junos config serves.

A Junos config states its pools (``access address-assignment pool``) and
the interfaces the DHCP local server listens on (``system services
dhcp-local-server group <G> interface <unit>``) apart, and nothing links
the two by name.  Juniper: a pool is picked by the network a request
comes from, which is the network of the interface's address, unless
``pool-match-order`` puts another method first (read as search excerpts
of the pages "pool-match-order" and "DHCP Client Attribute and Address
Assignment").  One group can have many interfaces.

The tree holds an interface for each pool, and one only.  A pool is put
on the bound interface that has an address in the pool's network
(:func:`link`), and what the tree does not hold of the groups is a
:class:`.._lost_statements.Loss`.

Up to 0.9.0 the parser kept the last interface of each group, whatever
its address was in, and a pool of another name than any group's was on no
interface.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from ...canonical.intent import CanonicalInterface
from ...limits import ticked
from .._dhcp_pools import as_int
from .._lost_statements import Loss, Statement
from .dhcp_pools import shown_name

#: A bound interface that is one of a logical system or a tenant, which
#: the parser leaves out (:mod:`.systems`); no name has a line break.
LEFT_OUT = "\n"

#: The word that binds a group to every interface.
_EVERY = "all"

#: The method of ``pool-match-order`` that picks a pool by its network,
#: and the default.
_BY_ADDRESS = "ip-address-first"

_SERVER = ("system", "services", "dhcp-local-server", "group")


class ServerGroups:
    """The server groups of a config, as its lines state them."""

    def __init__(self) -> None:
        #: By group, each interface it binds, in the order read, and
        #: whether an ``apply-groups`` group states it.
        self._bound: dict[str, dict[str, bool]] = {}
        #: By group, the interfaces ``exclude`` takes out of it.
        self._excluded: dict[str, set[str]] = {}
        #: The group and the first interface of each line that binds a
        #: range (``upto``), which is not expanded, and whether an
        #: ``apply-groups`` group states it.
        self.ranges: dict[tuple[str, str], bool] = {}
        self._method = ""
        self._method_round = -1

    def read(self, tokens: Sequence[str], *, round_: int = 0, in_a_group: bool = False) -> None:
        """One statement below ``dhcp-local-server``.

        Args:
            tokens: The words after it.
            round_: Which reading of the lines this is; a later one's
                ``pool-match-order`` replaces an earlier one's.
            in_a_group: Whether an ``apply-groups`` group states it.
        """
        if tokens[:1] == ["pool-match-order"]:
            words = [word for word in tokens[1:] if word not in ("[", "]")]
            if words and round_ != self._method_round:
                self._method, self._method_round = words[0], round_
            return
        if len(tokens) < 4 or tokens[0] != "group" or tokens[2] != "interface":
            return
        group, unit, more = tokens[1], tokens[3], tokens[4:]
        if "exclude" in more:
            self._excluded.setdefault(group, set()).add(unit)
            return
        units = self._bound.setdefault(group, {})
        units[unit] = units.get(unit, False) or in_a_group
        if more[:1] == ["upto"]:
            self.ranges[(group, unit)] = self.ranges.get((group, unit), False) or in_a_group

    def __bool__(self) -> bool:
        """Whether a group binds an interface."""
        return any(self._bound.values())

    def groups(self) -> dict[str, dict[str, bool]]:
        """By group, the interfaces it binds, less those it excludes; no
        group that binds none."""
        bound = {
            group: {unit: at for unit, at in units.items() if unit not in self._excluded.get(group, ())}
            for group, units in ticked(self._bound.items())
        }
        return {group: units for group, units in bound.items() if units}

    def units(self) -> set[str]:
        """Every interface a group binds."""
        return {unit for units in ticked(self._bound.values()) for unit in units}

    @property
    def by_address(self) -> bool:
        """Whether a pool is picked by its network before anything else."""
        return self._method in ("", _BY_ADDRESS)

    def rename(self, name_of: Callable[[str], str | None]) -> None:
        """Give each interface the name *name_of* has for it; one it has
        ``None`` for goes, and so does a group left with none.  Every
        line has been read."""
        bound, self._bound, self._excluded = self.groups(), {}, {}
        for group, units in ticked(bound.items()):
            named: dict[str, bool] = {}
            for unit, at in ticked(units.items()):
                now = name_of(unit)
                if now is not None:
                    named[now] = named.get(now, False) or at
            if named:
                self._bound[group] = named
        self.ranges = {
            (group, now): at for (group, unit), at in ticked(self.ranges.items())
            if (now := name_of(unit)) is not None
        }


def _statement(group: str, unit: str) -> Statement:
    return (*_SERVER, group, "interface", unit)


#: What a row says of a bound interface no pool is on.
_HEAD = "system services dhcp-local-server: interface"
_IDLE = (
    "a server group binds it, and the config has no DHCP pool this parser finds for it; "
    "what the source serves its clients there is not translated"
)
_NO_POOL = (
    "a server group binds it, and the config states no DHCP pool; the server is not translated"
)
_BESIDE = (
    "a server group binds it too, and the tree holds one interface for a DHCP pool, so its "
    "clients have no pool in the output"
)
_NOT_EXPANDED = (
    "on no interface: the server groups bind a range of interfaces (`upto`), which this "
    "parser does not expand"
)


@dataclass
class Linked:
    """What :func:`link` finds.

    Attributes:
        interfaces: By pool, the interface it serves, by the tree's name,
            or :data:`LEFT_OUT` for one of a system.  A pool of no
            interface is not in it.
        losses: What the tree does not hold of the groups.
    """

    interfaces: dict[str, str] = field(default_factory=dict)
    losses: list[Loss] = field(default_factory=list)


def link(
    networks: Mapping[str, str], groups: ServerGroups, interfaces: Iterable[CanonicalInterface],
    held: Callable[[str], str], *, left_out: Collection[str] = (), older: bool = False,
) -> Linked:
    """Put each pool on the interface it serves.

    A pool goes on the bound interface, of no routing instance, that has an
    address in the pool's network: the pools and the groups of an instance
    are not read.  Where several have, the one of the group with the pool's
    name is taken, or else the first.  Where none has, or another method
    comes first in ``pool-match-order``, the pool goes on the last
    interface of the group with its name, or of the one group there is if
    it is the one pool.

    Args:
        networks: By pool, its network, ``""`` where it states none.
        groups: The server groups.
        interfaces: Every interface, with the addresses it has.
        held: The tree's name for an interface a statement names.
        left_out: The networks of the interfaces of a system, whose pools
            are left out with them.
        older: Whether the config has a pool of the older form, which
            names no interface and is not in *networks*.
    """
    linked = Linked()
    bound = groups.groups()
    if not bound:
        return linked
    # Each interface once, with the first statement that binds it.
    binding: dict[str, tuple[str, str, bool]] = {}
    for group, units in ticked(bound.items()):
        for unit, at in ticked(units.items()):
            binding.setdefault(held(unit), (group, unit, at))
    of_pool = {pool: _network(text) for pool, text in ticked(networks.items())}
    serving = _serving(of_pool.values(), binding, interfaces) if groups.by_address else {}
    # The interface of the group with a pool's name, among several.
    named: dict[tuple[str, ipaddress.IPv4Network | None], str] = {}
    for network, units in ticked(serving.items()):
        for unit in ticked(units):
            named.setdefault((binding[unit][0], network), unit)
    only = next(iter(bound)) if len(bound) == len(networks) == 1 else ""
    beside: dict[str, str] = {}
    for pool, network in ticked(of_pool.items()):
        # Of two pools with one network, which Juniper does not allow,
        # the first names the others.
        units = serving.get(network, [])
        if units:
            chosen = named.get((pool, network)) or units[0]
            linked.interfaces[pool] = chosen
            if len(units) > 1:
                for unit in ticked(units):
                    if unit != chosen:
                        beside.setdefault(unit, pool)
                serving[network] = [chosen]
            continue
        of_group = [unit for unit in bound.get(pool) or bound.get(only, ()) if unit != _EVERY]
        kept = [unit for unit in of_group if unit != LEFT_OUT]
        if len(kept) < len(of_group) and (not kept or networks[pool] in left_out):
            linked.interfaces[pool] = LEFT_OUT
        elif kept:
            linked.interfaces[pool] = held(kept[-1])
    served = set(linked.interfaces.values())
    for unit, (group, stated, at) in ticked(binding.items()):
        lines = (_statement(group, stated),) if at else ()
        if unit in beside:
            shown = f"{shown_name(unit)} (pool {shown_name(beside[unit])})"
            linked.losses.append(Loss(_HEAD, shown, _BESIDE, lines))
        elif unit not in served and unit != LEFT_OUT:
            has_pool = bool(networks) or older
            linked.losses.append(
                Loss(_HEAD, shown_name(unit), _IDLE if has_pool else _NO_POOL, lines, holds=has_pool),
            )
    if groups.ranges:
        ranges = groups.ranges
        lines = tuple(_statement(*of) for of in ranges) if all(ranges.values()) else ()
        linked.losses.extend(
            Loss("access address-assignment pool", shown_name(pool), _NOT_EXPANDED, lines)
            for pool in ticked(networks) if pool not in linked.interfaces
        )
    return linked


def _network(text: str) -> ipaddress.IPv4Network | None:
    try:
        return ipaddress.IPv4Network(text, strict=False) if text else None
    except ValueError:
        return None


def _serving(
    networks: Iterable[ipaddress.IPv4Network | None], bound: Collection[str],
    interfaces: Iterable[CanonicalInterface],
) -> dict[ipaddress.IPv4Network | None, list[str]]:
    """By network, the interfaces of *bound* that have an address in it, in
    the order of *bound*."""
    wanted = {network for network in networks if network is not None}
    lengths = {network.prefixlen for network in wanted}
    held: dict[str, dict[ipaddress.IPv4Network, None]] = {}
    for iface in ticked(interfaces):
        if iface.vrf or iface.name not in bound:
            continue
        there = held.setdefault(iface.name, {})
        for address in ticked(iface.ipv4_addresses):
            number = as_int(address.ip)
            for length in lengths if number is not None else ():
                network = ipaddress.IPv4Network((number >> (32 - length) << (32 - length), length))
                if network in wanted:
                    there[network] = None
    serving: dict[ipaddress.IPv4Network | None, list[str]] = {}
    for name in ticked(bound):
        for network in held.get(name, ()):
            serving.setdefault(network, []).append(name)
    return serving
