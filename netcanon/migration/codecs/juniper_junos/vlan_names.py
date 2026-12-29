"""The names a Junos output gives its VLANs: one name, one VLAN.

Junos keeps a VLAN by its name.  ``set vlans staff vlan-id 20`` and then
``set vlans staff vlan-id 21`` is one VLAN, whose id is 21: VLAN 20 is
gone, and a port whose ``vlan members`` line says ``staff`` is in VLAN
21.  On the platforms this output is made from a VLAN is its number, and
two of them may have one name, so the source's names are not taken as
they stand.

Public function: :func:`written_names`, the one table every line of the
output that names a VLAN asks.
"""

from __future__ import annotations

from collections.abc import Iterable

from ..._said import review
from ...canonical.intent import CanonicalVlan
from .._helpers import _coalesce_vlan_ids

#: The VLAN a Junos switch makes itself, and its id ("a VLAN named
#: default is created when the switch boots", with id 1, which a config
#: may change).  Another VLAN written under that name is no new VLAN: it
#: gives the switch's own one another id.
_THE_SWITCHS_OWN = "default"
_ITS_ID = 1

#: How many names that stood for several VLANs have a line each.
_LINES_SHOWN = 200


def _reads_as_other_ids(name: str, vid: int) -> bool:
    """``50`` and ``200-330`` as the name of some other VLAN: what
    a member list takes for an id and for a range of ids.  A VLAN
    named by its own number (NX-OS ``vlan 409`` / ``name 409``) is
    not such a name: the member ``409`` is that VLAN either way.
    (``str.isdigit``, as the parser reads them, and no pattern.)"""
    low, dash, high = name.partition("-")
    if not low.isdigit() or (dash and not high.isdigit()):
        return False
    return bool(dash) or int(low) != vid


def _by_its_number(vid: int) -> str:
    return f"VLAN-{vid}"


def _own_name(vid: int, name: str, *, junos: bool) -> tuple[str, str]:
    """``(name, why)``: the name VLAN *vid* has where no other VLAN is
    asked, and why it is not the source's (empty where it is, and
    where the source has none).

    ``VLAN-<id>`` for a VLAN with no name, and for a name a member
    list would read as something else.  ``all`` there is every
    VLAN (and Junos does not take it as a VLAN's name); another
    VLAN's number, or a range of numbers, is an id or a range of
    ids.  A trunk that allows the one VLAN named ``all`` was
    written as a trunk of every VLAN.  So is one another platform
    calls ``default``, unless it is VLAN 1; a Junos config that says so
    (*junos*) has changed the id of the switch's own VLAN, and means it.
    """
    if not name:
        return _by_its_number(vid), ""
    if name == "all" or _reads_as_other_ids(name, vid):
        what = "every VLAN" if name == "all" else "VLAN ids"
        return _by_its_number(vid), f"a Junos member list reads that as {what}"
    if name == _THE_SWITCHS_OWN and vid != _ITS_ID and not junos:
        return _by_its_number(vid), (
            f"a Junos switch has a VLAN of that name itself, VLAN {_ITS_ID}, "
            "and would give it this id"
        )
    return name, ""


def written_names(
    vlans: Iterable[CanonicalVlan], *, junos: bool,
) -> tuple[dict[int, str], list[str]]:
    """The name each VLAN of the output has, by its id, and the comment
    lines that say which of them the source calls otherwise.

    No two VLANs have one name.  Where several would, each of them is
    named by its number -- all of them, since nothing says which one the
    name belongs to.  The number of one can be the source's name of
    another (VLAN 22 named ``VLAN-20``), which is then named by its own
    number too, and so on; a VLAN is renamed once, so this ends.

    A VLAN stated twice is one VLAN, with the last name stated.

    Args:
        vlans: the VLANs of the tree.
        junos: whether the source is a Junos config.

    Returns:
        ``(names, lines)``; each line is a warning of the job as well.
    """
    source: dict[int, str] = {}
    for vlan in vlans:
        if vlan.name or vlan.id not in source:
            source[vlan.id] = vlan.name
    names: dict[int, str] = {}
    lines: list[str] = []
    holders: dict[str, set[int]] = {}
    for vid, name in source.items():
        names[vid], why = _own_name(vid, name, junos=junos)
        holders.setdefault(names[vid], set()).add(vid)
        if why:
            lines.append("# review: " + review(
                f"VLAN {vid} is named {name!r} in the source; {why}, "
                f"so it is {names[vid]} here"
            ))

    shared = [name for name, ids in holders.items() if len(ids) > 1]
    said = 0
    unsaid: set[int] = set()
    while shared:
        name = shared.pop()
        ids = holders[name]
        if len(ids) < 2:
            continue
        if said < _LINES_SHOWN:
            said += 1
            lines.append("# review: " + review(
                f"VLANs {_coalesce_vlan_ids(sorted(ids))} would all be named "
                f"{name!r} here, and Junos keeps a VLAN by its name: the last "
                "would take the place of the others, with their ports, so "
                "each of them is VLAN-<its id> here"
            ))
        else:
            unsaid |= ids
        holders[name] = set()
        for vid in sorted(ids):
            names[vid] = _by_its_number(vid)
            of_that_name = holders.setdefault(names[vid], set())
            of_that_name.add(vid)
            if len(of_that_name) > 1:
                shared.append(names[vid])
    if unsaid:
        lines.append("# review: " + review(
            f"the same for VLANs {_coalesce_vlan_ids(sorted(unsaid))}, which "
            "share a name with another VLAN: each is VLAN-<its id> here"
        ))
    return names, lines
