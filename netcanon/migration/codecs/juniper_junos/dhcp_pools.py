"""The Junos lines of a tree's DHCP pools, and the job's warnings; and
the one range the parser reads a pool as.

A pool is an address-assignment pool and, where it names its
interface, a ``dhcp-local-server`` group of the same name that binds
it there:

* ``set access address-assignment pool <P> family inet network <CIDR>``
* ``set access address-assignment pool <P> family inet range <R> low <ip>``
  and ``... high <ip>``
* ``set access address-assignment pool <P> family inet dhcp-attributes
  router|name-server|maximum-lease-time|domain-name <value>``
* ``set system services dhcp-local-server group <P> interface <iface>``,
  where ``<iface>`` is a logical interface: the tree keeps unit 0 in the
  device's record, so a pool on ``ge-0/0/1`` is bound to ``ge-0/0/1.0``
  (:func:`.port_names.logical_unit`), and the parser reads that unit
  back as the device

Juniper, *Junos OS DHCP User Guide*, of a pool of the DHCP local
server: "If no range is specified, the pool will use all available
addresses within the subnet specified.  (Broadcast addresses,
interface addresses, and excluded addresses are not available.)"  The
CLI reference of ``range`` names its ``low`` ("Lower limit of an
address range") and its ``high`` ("Upper limit") and does not say what
a range with one of them is.

So a pool of the tree that states no range is written as its network,
which Junos hands out itself.  A pool that states one end of its range
hands out its network's hosts from that end (:mod:`.._dhcp_pools`), and
is written as one whole range: from the end it states to the other end
of the hosts, less the addresses this output gives its own interfaces
-- where those leave several runs, the largest -- under a ``# review:``
line.  A pool that
can be given no address (one that states no network and not both ends
of a range, an end outside its network, nothing left once the output's
own addresses are taken out) is a ``# review:`` line in place of its
lines, and has no group.  Each review line is also a warning of the job
(``JunosCodec.render_warnings``), read from the same function.

A pool that states both ends of its range and no network is written
with the network of the address of its interface that holds the range,
under a ``# review:`` line: Juniper's procedure for an IPv4 pool
configures "the network address and the prefix length of the addresses
in the pool", and no page of it says what a pool with none hands out or
whether it commits.  Where no address of the pool's interface in the
output holds the range (or the pool names no interface), the pool is a
``# review:`` line in place of its lines, as above.  A pool of a Junos
config is written as it stands: the device read it so.

A pool can state several ranges (``range <R> low|high``), and Juniper's
subscriber-management pages say every range of a pool is searched for
an address to hand out.  The parser reads a pool's ranges by name and
holds every run their addresses make (:func:`one_range`): the largest
as the pool's range, the others in ``more_ranges``, and the renderer
writes each as a range of its own (``r1`` the largest, then ``r2`` and
on in address order).  A range that cannot be read is a row of the
sections not translated (:func:`pool_rows`), as is a pool that states
neither a network nor a range, which the tree has no addresses of.

A pool can also exclude addresses from what it hands out:
``excluded-address <ip>`` and ``excluded-range <R> low|high <ip>``
under ``family inet`` (Juniper: from Junos 18.1R1, "to prevent them
from being allocated from an address pool"), and ``exclude-address
<ip>`` in the older ``system services dhcp pool <CIDR>``.  The tree has
no place for an exclusion, so the parser takes the excluded addresses
out of what the pool hands out (:func:`pool_reading`): where they take
out none of it, the pool is read as it was; otherwise it is read as the
runs left once the excluded addresses and the device's own interface
addresses (which Junos does not hand out either) are taken out, each
with both its ends stated, the largest as the pool's range; and a row
says a pool that is left with no address, and an exclusion that cannot
be read (:func:`exclusion_rows`).

Nothing here reads config text; a loop over what the tree holds is
ticked all the same, since a pasted config can give an output many
pools and interfaces.
"""

from __future__ import annotations

import functools
import ipaddress
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ...canonical.intent import CanonicalDHCPPool, CanonicalIntent, CanonicalInterface
from ...canonical.transforms import synthesize_svis_from_vlan_l3
from ...limits import tick, ticked
from .._dhcp_pools import Handed, OwnAddresses, as_int, as_text, hosts, what_it_hands_out
from .._helpers import a_few_named
from .._lost_statements import Loss
from .port_names import logical_unit

#: How many characters of a pool's name a row shows.
_NAME_SHOWN = 40

#: The head of a row for a pool, and the words of its exclusions, by
#: whether the pool is of the older ``system services dhcp`` form.
_EXCLUSION_HEADS = (
    (False, "access address-assignment pool", "family inet excluded-address or excluded-range"),
    (True, "system services dhcp pool", "exclude-address"),
)


def one_range(
    ranges: Mapping[str, Mapping[str, str]], network: str,
) -> tuple[str, str, list[list[Any]], bool]:
    """The range the tree holds of a pool whose ranges are *ranges* (by
    name, each its ``low`` and its ``high`` where it states them), the
    other runs the pool hands out, and whether a range cannot be read.

    A pool of one range is that range as it stands: an end it does not
    state is left unstated, which the tree reads as the edge of the
    network's hosts (:mod:`.._dhcp_pools`).  Of several, the ranges are
    read as the tree reads one -- an end a range does not state is the
    edge of the hosts of *network* -- and those that meet or overlap are
    one run.  The largest run is the pool's range (the lower of two as
    large); an end of it that no range states is left unstated, so that
    a renderer reads it as the tree reads such an end (less the output's
    own addresses), and not as an address the source wrote.  The others
    are returned as they are, for :func:`pool_reading` to state.  A
    range that cannot be read (an end that is not an address, a low
    above its high, one end and no network) hands out nothing the tree
    can count.

    Returns:
        The low and the high of the pool's range (``""`` for one not
        stated); the other runs in address order, each ``[low, high, low
        stated, high stated]``; and ``True`` where a range cannot be
        read, which a row says (:func:`pool_rows`).
    """
    if len(ranges) <= 1:
        bounds = next(iter(ranges.values()), {})
        return bounds.get("low", ""), bounds.get("high", ""), [], False
    runs, unread = _runs(ranges, _edge(network))
    if not runs:
        bounds = next(iter(ranges.values()))
        return bounds.get("low", ""), bounds.get("high", ""), [], True
    kept = max(runs, key=lambda run: (run[1] - run[0], -run[0]))
    low, high, low_stated, high_stated = kept
    return (
        as_text(low) if low_stated else "",
        as_text(high) if high_stated else "",
        [run for run in runs if run is not kept],
        unread,
    )


def _stated(
    runs: Sequence[Sequence[Any]], own: Callable[[], OwnAddresses],
) -> tuple[tuple[str, str], ...]:
    """The other runs of a pool (:func:`one_range`), each with both its
    ends stated: a run as its ranges state it, and one with an end no
    range states from that edge of the network's hosts, less the
    device's own addresses, which Junos does not hand out (its DHCP
    guide: "interface addresses ... are not available") and which an
    end the source did not write would otherwise hold."""
    stated: list[tuple[int, int]] = []
    for low, high, low_stated, high_stated in ticked(runs):
        if low_stated and high_stated:
            stated.append((low, high))
        else:
            stated.extend(_less([(low, high)], own().spans_within(low, high)))
    return tuple((as_text(low), as_text(high)) for low, high in stated)


def _edge(network: str) -> tuple[int, int] | None:
    """The first and the last host of *network*, or ``None`` where it
    is not stated or is not an IPv4 network."""
    try:
        return hosts(ipaddress.IPv4Network(network, strict=False)) if network else None
    except ValueError:
        return None


def _runs(
    ranges: Mapping[str, Mapping[str, str]], edge: tuple[int, int] | None,
) -> tuple[list[list[Any]], bool]:
    """The runs a pool's *ranges* make, in order, each ``[low, high,
    low stated, high stated]`` (an end a range does not state is the
    *edge* of the network's hosts), and whether some range cannot be
    read."""
    spans: list[tuple[int, int, bool, bool]] = []
    for bounds in ticked(ranges.values()):
        low = as_int(bounds["low"]) if "low" in bounds else (edge[0] if edge else None)
        high = as_int(bounds["high"]) if "high" in bounds else (edge[1] if edge else None)
        if low is not None and high is not None and low <= high:
            spans.append((low, high, "low" in bounds, "high" in bounds))
    runs: list[list[Any]] = []
    for low, high, low_stated, high_stated in ticked(sorted(spans)):
        if runs and low <= runs[-1][1] + 1:
            run = runs[-1]
            if low == run[0]:
                run[2] = run[2] or low_stated
            if high > run[1]:
                run[1], run[3] = high, high_stated
            elif high == run[1]:
                run[3] = run[3] or high_stated
        else:
            runs.append([low, high, low_stated, high_stated])
    return runs, len(spans) < len(ranges)


def _merged(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """*spans* in order, those that meet or overlap made one."""
    merged: list[tuple[int, int]] = []
    for low, high in ticked(sorted(spans)):
        if merged and low <= merged[-1][1] + 1:
            if high > merged[-1][1]:
                merged[-1] = (merged[-1][0], high)
        else:
            merged.append((low, high))
    return merged


def _less(runs: Sequence[tuple[int, int]], taken: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """What is left of *runs* once *taken* is taken out of them: both
    in order, neither with two spans that meet."""
    left: list[tuple[int, int]] = []
    first = 0
    for low, high in ticked(runs):
        while first < len(taken) and taken[first][1] < low:
            tick()
            first += 1
        at = low
        each = first
        while each < len(taken) and taken[each][0] <= high:
            tick()
            if taken[each][0] > at:
                left.append((at, taken[each][0] - 1))
            at = max(at, taken[each][1] + 1)
            each += 1
        if at <= high:
            left.append((at, high))
    return left


def excluded_spans(
    addresses: Iterable[str], ranges: Mapping[str, Mapping[str, str]],
) -> tuple[list[tuple[int, int]], bool]:
    """The addresses a pool excludes -- each of *addresses*, and each of
    *ranges* (by name, its ``low`` and its ``high``) -- as spans in
    order, and whether one of them cannot be read: an address that is
    not one, or a range that does not state both ends or states a low
    above its high (Juniper's reference names both ends, and does not
    say what a range with one of them excludes)."""
    spans: list[tuple[int, int]] = []
    unread = False
    for address in ticked(addresses):
        value = as_int(address)
        if value is None:
            unread = True
        else:
            spans.append((value, value))
    for bounds in ticked(ranges.values()):
        low, high = as_int(bounds.get("low", "")), as_int(bounds.get("high", ""))
        if low is None or high is None or low > high:
            unread = True
        else:
            spans.append((low, high))
    return _merged(spans), unread


def unread_statements(entry: Mapping[str, Any]) -> frozenset[tuple[str, str]]:
    """Which ranges and exclusions of a pool cannot be read, each by its
    keyword and its name (an address, for ``excluded-address``): one by
    one what :func:`one_range` and :func:`excluded_spans` say of all.

    Args:
        entry: What the parser has read of the pool's lines.
    """
    ranges = entry.get("ranges", {})
    edge = _edge(entry.get("network", ""))
    unread = {
        ("range", name) for name, ends in ticked(ranges.items())
        if len(ranges) > 1 and _runs({name: ends}, edge)[1]
    }
    unread |= {
        ("excluded-address", address) for address in ticked(entry.get("excluded_addresses", ()))
        if excluded_spans((address,), {})[1]
    }
    unread |= {
        ("excluded-range", name) for name, ends in ticked(entry.get("excluded_ranges", {}).items())
        if excluded_spans((), {name: ends})[1]
    }
    return frozenset(unread)


@dataclass(frozen=True)
class Reading:
    """What the tree holds of a pool, and what the rows say of it.

    Attributes:
        start_ip: The low end of the range the tree holds, ``""`` where
            it is not stated.
        end_ip: The high end.
        more: The other runs it hands out, in address order, each with
            both its ends stated (``CanonicalDHCPPool.more_ranges``).
        unread_range: It states a range that cannot be read
            (:func:`one_range`), which is not among its runs.
        none_left: It excludes every address it hands out that is not
            the device's own; the tree holds no pool of it.
        unread: It states an exclusion that cannot be read
            (:func:`excluded_spans`), which is not taken out.
    """

    start_ip: str
    end_ip: str
    more: tuple[tuple[str, str], ...] = ()
    unread_range: bool = False
    none_left: bool = False
    unread: bool = False


def own_addresses_of(tree: CanonicalIntent) -> Callable[[], OwnAddresses]:
    """The addresses of *tree*'s own interfaces, read the first time
    they are asked for: only a pool that excludes an address needs
    them."""
    return functools.cache(lambda: OwnAddresses(pool_interfaces(tree)))


def pool_reading(
    ranges: Mapping[str, Mapping[str, str]],
    network: str,
    excluded_addresses: Iterable[str],
    excluded_ranges: Mapping[str, Mapping[str, str]],
    own: Callable[[], OwnAddresses],
) -> Reading:
    """What the tree holds of a pool whose network is *network*, whose
    ranges are *ranges* (:func:`one_range`), and which excludes
    *excluded_addresses* and *excluded_ranges* (:func:`excluded_spans`).

    The tree has no place for an exclusion.  Where the excluded
    addresses take out nothing the pool hands out, the pool is read as
    :func:`one_range` reads it, its range's ends as stated and its other
    runs with both theirs (:func:`_stated`).  Otherwise what it hands
    out is its ranges -- or, with none, its network's hosts -- less the
    excluded addresses and *own*, the device's own interface addresses
    (Junos's DHCP guide: "Broadcast addresses, interface addresses, and
    excluded addresses are not available"), and each run of that is
    held with both its ends stated, since an end no range states would
    be read as the edge of the hosts, which an excluded address can be:
    the largest (the lower of two as large) as the pool's range, the
    others in address order.  An address that is the device's own is
    taken out of what the pool hands out before an exclusion is weighed,
    so that a pool that excludes only its router's address is read as
    it was.

    Returns:
        The reading, with what a row says of the pool.
    """
    start_ip, end_ip, others, unread_range = one_range(ranges, network)
    excluded, unread = excluded_spans(excluded_addresses, excluded_ranges)
    as_read = Reading(
        start_ip, end_ip, _stated(others, own) if others else (),
        unread_range=unread_range, unread=unread,
    )
    if not excluded:
        return as_read
    edge = _edge(network)
    if ranges:
        before = [(run[0], run[1]) for run in _runs(ranges, edge)[0]]
    else:
        before = [edge] if edge else []
    addresses = own()
    taken: list[tuple[int, int]] = []
    for low, high in ticked(before):
        taken.extend(addresses.spans_within(low, high))
    handed = _less(before, taken)
    left = _less(handed, excluded)
    if left == handed:
        return as_read
    if not left:
        return Reading("", "", none_left=True, unread_range=unread_range, unread=unread)
    kept = max(left, key=lambda run: (run[1] - run[0], -run[0]))
    return Reading(
        as_text(kept[0]), as_text(kept[1]),
        tuple((as_text(low), as_text(high)) for low, high in left if (low, high) != kept),
        unread_range=unread_range, unread=unread,
    )


def shown_name(name: str) -> str:
    """*name* as a row shows it: its first characters, on one line."""
    name = " ".join(name.split()) or "with no name"
    return name if len(name) <= _NAME_SHOWN else name[: _NAME_SHOWN - 1] + "…"


def pool_rows(unread_ranges: Sequence[str], no_addresses: Sequence[str]) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for the pools
    *unread_ranges*, which state a range that cannot be read
    (:func:`one_range`), and *no_addresses*, which state neither a
    network nor a range: a few named and the rest counted."""
    rows: list[str] = []
    if unread_ranges:
        rows.append(
            f"access address-assignment pool {a_few_named([shown_name(n) for n in unread_ranges])}: "
            "family inet range -- a range this parser cannot read (an end that is not an "
            "address, a low above its high, one end and no network) is not translated, so "
            "the target may hand out fewer addresses than the source",
        )
    if no_addresses:
        rows.append(
            f"access address-assignment pool {a_few_named([shown_name(n) for n in no_addresses])}: "
            "family inet with no network and no range -- no address of it the tree can "
            "hold; not translated",
        )
    return rows


def more_routers(key: str, entry: Mapping[str, Any]) -> list[Loss]:
    """The routers of the pool the parser keeps as *key* that the tree has
    no place for: it holds one, the last.  A row shows no address.

    Args:
        key: The pool's name, or ``_legacy:`` and its network.
        entry: What the parser has read of the pool.
    """
    others = {router: at for router, at in entry.get("routers", {}).items() if router != entry.get("gateway")}
    if not others:
        return []
    name = key.removeprefix("_legacy:")
    head: tuple[str, ...] = (
        ("system", "services", "dhcp", "pool", name, "router") if name != key
        else ("access", "address-assignment", "pool", name, "family", "inet", "dhcp-attributes", "router")
    )
    lines = tuple((*head, router) for router in others) if all(others.values()) else ()
    return [Loss(
        " ".join(head[:head.index("pool") + 1]), shown_name(name),
        "more than one `router`: the tree holds one for a pool, the last stated, and the "
        "others are not translated", lines,
    )]


def exclusion_rows(
    none_left: Sequence[tuple[bool, str]],
    unread: Sequence[tuple[bool, str]],
) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for the exclusions of the
    pools (:class:`Reading`): each pool is ``(older form, name)``, and a
    few are named in a row and the rest counted.

    Args:
        none_left: The pools left with no address.
        unread: The pools with an exclusion that cannot be read.
    """
    reasons = (
        (none_left, "every address the pool hands out is excluded or this device's "
                    "own, so it hands out none; not translated"),
        (unread, "an exclusion this parser cannot read (an address that is not one, a "
                 "range without both ends or with its low above its high) is not "
                 "translated, so the target may hand out an address the source does not"),
    )
    rows: list[str] = []
    for pools, reason in reasons:
        for older, head, words in _EXCLUSION_HEADS:
            names = [shown_name(name) for is_older, name in ticked(pools) if is_older == older]
            if names:
                rows.append(f"{head} {a_few_named(names)}: {words} -- {reason}")
    return rows


def pool_interfaces(tree: CanonicalIntent) -> list[CanonicalInterface]:
    """Every interface the output holds an address on: the tree's, and
    the VLAN interfaces the renderer makes of a VLAN's addresses."""
    return [*tree.interfaces, *synthesize_svis_from_vlan_l3(tree)]


def _label(pool: CanonicalDHCPPool) -> str:
    """How a review line and a warning name *pool*."""
    return pool.interface or pool.network or "with no interface and no network"


def _how(pool: CanonicalDHCPPool, own: OwnAddresses) -> Handed | str | None:
    """How *pool* is written: ``None`` as it stands (both ends of its
    range, or a network and no range, which Junos hands out itself); a
    :class:`.._dhcp_pools.Handed` where it states one end of its range;
    and where it can be given no address, the reason."""
    if bool(pool.start_ip) == bool(pool.end_ip) and (pool.network or pool.start_ip):
        return None
    return what_it_hands_out(pool, own)


def pool_names(
    pools: Sequence[CanonicalDHCPPool], name_of: Callable[[CanonicalDHCPPool, int], str],
    places: Iterable[int], taken: Iterable[str] = (),
) -> dict[int, str]:
    """The name each pool of *pools* at *places* is written with, by its
    place: no two alike, and none of *taken*.

    A pool is named after its interface, so two pools on one interface
    would have one name, and the second one's network would be written
    over the first's.  The first on an interface has the name as it is;
    each other has a number after it that gives a name no pool has (the
    second on ``ae0`` is not ``pool_ae0_2`` where ``ae0.2`` has a pool).

    Args:
        pools: The tree's pools.
        name_of: The name after the interface, from the pool and its
            place in *pools*.
        places: The places of the pools written outside the groups.
        taken: The names of the pools the groups of the output give.
    """
    used = set(taken)
    names: dict[int, str] = {}
    again: list[tuple[int, str]] = []
    for place in ticked(places):
        name = name_of(pools[place], place)
        if name in used:
            again.append((place, name))
            continue
        used.add(name)
        names[place] = name
    numbers: dict[str, int] = {}
    for place, name in ticked(again):
        number = numbers.get(name, 2)
        while f"{name}_{number}" in used:
            tick()
            number += 1
        numbers[name] = number + 1
        names[place] = f"{name}_{number}"
        used.add(names[place])
    return names


def _not_of_the_primary(
    interface: str, network: str, networks: Mapping[str, Sequence[ipaddress.IPv4Network]],
) -> ipaddress.IPv4Network | None:
    """The network of the primary address of *interface* (the tree's
    first), where *network*, a pool's on it, is another one."""
    held = networks.get(interface, ())
    own = _as_network(network)
    return held[0] if own is not None and held and not own.overlaps(held[0]) else None


def _as_network(network: str) -> ipaddress.IPv4Network | None:
    """*network* as one, or ``None`` where it is none."""
    try:
        return ipaddress.IPv4Network(network, strict=False) if network else None
    except ValueError:
        return None


def note_what_is_not_of_the_primary(tree: CanonicalIntent) -> None:
    """Note on each pool of *tree*, as a Junos config states it, whether
    it is of another network than its interface's primary address.  The
    output of such a config has what the config had, and nothing is said
    of it; a pool that a map brings onto another's interface is a pool
    the source did not have there."""
    if not tree.dhcp_servers:
        return
    networks = _networks_by_name(pool_interfaces(tree))
    for pool in ticked(tree.dhcp_servers):
        pool._beside_the_primary = _not_of_the_primary(pool.interface, pool.network, networks) is not None


def _networks_by_name(interfaces: Sequence[CanonicalInterface]) -> dict[str, list[ipaddress.IPv4Network]]:
    """The IPv4 networks of the addresses of each interface of the
    output, by the interface's name."""
    held: dict[str, list[ipaddress.IPv4Network]] = {}
    for iface in ticked(interfaces):
        for address in iface.ipv4_addresses:
            try:
                network = ipaddress.IPv4Network(f"{address.ip}/{address.prefix_length}", strict=False)
            except ValueError:
                continue
            held.setdefault(iface.name, []).append(network)
    return held


def _network_holding(
    pool: CanonicalDHCPPool, networks: Mapping[str, Sequence[ipaddress.IPv4Network]],
) -> ipaddress.IPv4Network | str:
    """The network of the address of *pool*'s interface that holds both
    ends of its range, or why there is none (a reason that begins "no"
    or "it", to follow "it states no network, and")."""
    if not pool.interface:
        return "it names no interface whose network it could be given"
    low, high = as_int(pool.start_ip), as_int(pool.end_ip)
    if low is not None and high is not None:
        for network in ticked(networks.get(pool.interface, ())):
            if int(network.network_address) <= low <= high <= int(network.broadcast_address):
                return network
    return f"no address of {pool.interface} in this output holds its range"


def _one_end(label: str, handed: Handed, lines: list[str], warnings: list[str]) -> tuple[str, str]:
    """The review line and the warning of a pool that states one end of
    its range, and the range it is written with."""
    low, high = handed.largest()
    written = f"{as_text(low)}-{as_text(high)}"
    if len(handed.free) > 1:
        written += f", the largest run of {handed.span} that holds none of this output's own addresses"
    elif handed.excluded:
        written += f", which is {handed.span} less this output's own addresses"
    lines.append(
        f"# review: the source states one end of the range of the DHCP pool of {label}, "
        f"and Junos's reference does not say what a range with one end is: written as {written}",
    )
    warnings.append(
        f"Junos DHCP pool {label}: the source states one end of its range; it is written "
        f"as {written}; a review line in the output says so.",
    )
    return as_text(low), as_text(high)


def render_pools(
    pools: Sequence[CanonicalDHCPPool], interfaces: Sequence[CanonicalInterface],
    names: Mapping[int, str],
    quote: Callable[[str], str], quote_always: Callable[[str], str],
    *, own_platform: bool = False, bound_elsewhere: Collection[str] = (),
) -> tuple[list[str], list[str]]:
    """The lines of a Junos output for *pools*, and the job's warnings.

    Args:
        pools: The tree's pools.
        interfaces: Every interface the output holds an address on
            (:func:`pool_interfaces`).
        names: The name of each pool written here, by its place in
            *pools* (:func:`pool_names`).  A pool with no name is one
            another part of the output gives.
        quote: How the renderer writes a name that may need quotes.
        quote_always: How it writes free text.
        own_platform: Whether the tree was read from a Junos config, whose
            pool with no network is written as it stands.
        bound_elsewhere: The logical interfaces another part of the
            output binds a server group to.

    Returns:
        The lines, and one warning for each review line among them.
    """
    own = OwnAddresses(interfaces)
    networks = _networks_by_name(interfaces)
    warnings: list[str] = []
    bound = set(bound_elsewhere)
    written: list[_Written] = []
    # By interface and network: Juniper's page on address-assignment
    # pools says two pools with one network prefix cannot be created.
    first_of: dict[tuple[str, ipaddress.IPv4Network], _Written] = {}
    for idx, pool in enumerate(ticked(pools)):
        if idx not in names:
            # A group of the source gives it, on another interface than
            # the source had it on if a VLAN map merged the two.
            head: list[str] = []
            _said_beside_the_primary(pool, shown_name(pool._name), pool.network, networks, head, warnings)
            written.append(_Written(head))
            continue
        label = _label(pool)
        how = _how(pool, own)
        lines: list[str] = []
        written.append(_Written(lines))
        if isinstance(how, str):
            lines.append(
                f"# review: a DHCP pool of the source ({label}) is not written: {how}, "
                "so there is no address of it to write",
            )
            warnings.append(
                f"Junos DHCP pool {label}: it is not written: {how}; a review line in "
                "the output says so.",
            )
            continue
        network = pool.network
        if how is None and not network and not own_platform:
            # Both ends of a range, and no network.
            held = _network_holding(pool, networks)
            span = f"{pool.start_ip}-{pool.end_ip}"
            if isinstance(held, str):
                lines.append(
                    f"# review: a DHCP pool of the source ({label}) is not written: it states "
                    f"no network, and {held}, {span}",
                )
                warnings.append(
                    f"Junos DHCP pool {label}: it is not written: it states no network, and "
                    f"{held}; a review line in the output says so.",
                )
                continue
            network = str(held)
            lines.append(
                f"# review: the source states no network for the DHCP pool of {label}: written "
                f"with {network}, the network of the address of {pool.interface} that holds "
                f"its range, {span}",
            )
            warnings.append(
                f"Junos DHCP pool {label}: the source states no network; it is written with "
                f"{network}, the network of its interface's address; a review line in the "
                "output says so.",
            )
        start, end = (pool.start_ip, pool.end_ip) if how is None else _one_end(label, how, lines, warnings)
        one = _Written(lines, pool, names[idx], network, [(start, end)])
        one.runs += [(run.start_ip, run.end_ip) for run in ticked(pool.more_ranges)]
        net = _as_network(network)
        if net is not None and (first := first_of.setdefault((pool.interface, net), one)) is not one:
            first.others.append(one)
            continue
        written[-1] = one
    lines = []
    for one in ticked(written):
        lines += one.head
        if one.pool is None:
            continue
        if one.others:
            _one_pool_of_several(one, lines, warnings)
        _pool_lines(one, networks, quote, quote_always, lines, warnings)
        # A group binds at least one interface (a group with none is a
        # commit error), so a pool that names none has no group.  The
        # binding names a logical interface, unit 0 of a device the tree
        # names (up to 0.8.2 the device was written bare, ``ge-0/0/1``).
        # An interface is in one group only (Juniper: "you cannot specify
        # the same interface in more than one group"); a second pool on
        # it has none, since Junos picks a pool by its network.
        unit = logical_unit(one.pool.interface) if one.pool.interface else ""
        if unit and unit not in bound:
            bound.add(unit)
            lines.append(f"set system services dhcp-local-server group {quote(one.name)} interface {unit}")
    return lines, warnings


@dataclass
class _Written:
    """A pool as an output writes it.

    Attributes:
        head: The review lines above it.
        pool: The pool, or ``None`` where only the review lines of one
            are written.
        name: The name it is written with.
        network: Its network, worked out where the source states none.
        runs: The two ends of each run it hands out, each ``""`` where it
            is not stated; one run with neither end is every address of
            the network.
        others: The other pools of this network on this interface.
    """

    head: list[str]
    pool: CanonicalDHCPPool | None = None
    name: str = ""
    network: str = ""
    runs: list[tuple[str, str]] = field(default_factory=list)
    others: list[_Written] = field(default_factory=list)


def _one_pool_of_several(one: _Written, lines: list[str], warnings: list[str]) -> None:
    """Make *one* the pool of its network with the addresses of
    ``one.others`` too.  Its options are its own: where another's differ,
    a review line names what is left out, and a warning holds the job."""
    runs = list(one.runs)
    for other in ticked(one.others):
        lines += other.head
        runs += other.runs
    if ("", "") in runs:
        # A pool with no range hands out the whole network.
        one.runs = [("", "")]
    else:
        spans, odd = [], []
        for low, high in ticked(runs):
            ends = as_int(low), as_int(high)
            if ends[0] is None or ends[1] is None or ends[0] > ends[1]:
                odd.append((low, high))
            else:
                spans.append((ends[0], ends[1]))
        merged = _merged(spans)
        # The largest first, as the parser holds a pool's runs.
        merged.sort(key=lambda span: span[0] - span[1])
        merged[1:] = sorted(merged[1:])
        one.runs = [*((as_text(low), as_text(high)) for low, high in merged), *dict.fromkeys(odd)]
    kept = _options(one.pool)
    left_out: dict[str, None] = {}
    kinds: dict[str, None] = {}
    for other in ticked(one.others):
        for kind, value in _options(other.pool).items():
            if value != kept[kind]:
                kinds.setdefault(kind)
                left_out.setdefault(f"{kind} {value}" if value else f"no {kind}")
    if not kinds:
        return
    label = _label(one.pool)
    lines.append(
        f"# review: the source has {len(one.others) + 1} DHCP pools of {one.network} ({label}), and "
        "Junos takes one pool of a network: they are written as one, with the addresses of all and "
        f"the options of the first; left out of the others: {a_few_named(list(left_out))}",
    )
    warnings.append(
        f"Junos DHCP pool {label}: the source has {len(one.others) + 1} pools of {one.network}, "
        f"written as one; they differ in {', '.join(kinds)}, and the first one's are written; a "
        "review line in the output says so.",
    )


def _options(pool: CanonicalDHCPPool) -> dict[str, str]:
    """What *pool* tells its clients, by the word Junos has for each."""
    return {
        "router": pool.gateway,
        "name-server": " ".join(pool.dns_servers),
        "maximum-lease-time": str(pool.lease_time or ""),
        "domain-name": pool.domain_name,
    }


def _said_beside_the_primary(
    pool: CanonicalDHCPPool, name: str, network: str,
    networks: Mapping[str, Sequence[ipaddress.IPv4Network]],
    lines: list[str], warnings: list[str],
) -> None:
    """A review line and a warning for a pool, *name* in the output, of
    another *network* than its interface's primary address; none where a
    Junos config has the pool there itself."""
    primary = None if pool._beside_the_primary else _not_of_the_primary(pool.interface, network, networks)
    if primary is None:
        return
    lines.append(
        f"# review: the DHCP pool {name}, {network}, may not be served: the primary address "
        f"of {pool.interface} is in {primary}, and Juniper's DHCP guide configures a server "
        "on an interface's primary address only",
    )
    warnings.append(
        f"Junos DHCP pool {name}, {network}: it may not be served: it is not of the network "
        f"of the primary address of {pool.interface}; a review line in the output says so.",
    )


def _pool_lines(
    one: _Written, networks: Mapping[str, Sequence[ipaddress.IPv4Network]],
    quote: Callable[[str], str], quote_always: Callable[[str], str],
    lines: list[str], warnings: list[str],
) -> None:
    """The lines of the pool *one*, under a review line where Junos may
    not serve it."""
    pool = one.pool
    _said_beside_the_primary(pool, one.name, one.network, networks, lines, warnings)
    path = f"set access address-assignment pool {quote(one.name)} family inet"
    if one.network:
        lines.append(f"{path} network {one.network}")
    # Each run the pool hands out is a range of its own.
    for number, (low, high) in enumerate(ticked(one.runs), start=1):
        if low:
            lines.append(f"{path} range r{number} low {low}")
        if high:
            lines.append(f"{path} range r{number} high {high}")
    if pool.gateway:
        lines.append(f"{path} dhcp-attributes router {pool.gateway}")
    for dns in pool.dns_servers:
        lines.append(f"{path} dhcp-attributes name-server {dns}")
    # Junos's default lease is a day; the value is written all the
    # same, so that a tree's lease reads back as it stands.
    if pool.lease_time:
        lines.append(f"{path} dhcp-attributes maximum-lease-time {pool.lease_time}")
    if pool.domain_name:
        lines.append(f"{path} dhcp-attributes domain-name {quote_always(pool.domain_name)}")
