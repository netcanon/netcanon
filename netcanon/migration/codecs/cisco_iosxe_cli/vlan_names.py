"""The names an IOS-XE output gives its VLANs: no two have one.

Cisco's command reference (IOS XE 26.x, Catalyst 9200, ``vlan``) says that
a VLAN's name is 1 to 32 characters and has to be unique within the
administrative domain, and that a VLAN with no name is called ``VLAN`` and
its id in four digits.  It does not say what the switch does with a second
VLAN of one name.  On other platforms a VLAN is its number, and two of
them may have one name.

:func:`names_left_out` says which VLANs are written with no ``name`` line,
so that each name of the output is one VLAN's.  Names that differ in
upper and lower case alone are two names here: the page does not say.
"""

from __future__ import annotations

from collections.abc import Iterable

from ..._said import review_line
from ...canonical.intent import CanonicalVlan
from ...limits import tick, ticked
from .._helpers import _coalesce_vlan_ids, shown_name

#: VLAN 1's name on the switch, which a config does not state.
_NAME_OF_VLAN_1 = "default"

#: How many names have a line each; the VLANs of the rest share one.
_LINES_SHOWN = 200

_THE_PAGE = (
    "Cisco's command reference (Catalyst 9200) says that a VLAN's name has "
    "to be unique"
)


def _name_with_none_stated(vid: int) -> str:
    """What the switch calls VLAN *vid* where the config has no name."""
    return _NAME_OF_VLAN_1 if vid == 1 else f"VLAN{vid:04d}"


def _the_line(name: str, keeper: int, stated: bool, left: list[int]) -> str:
    """The comment line for the VLANs in *left*, which lose *name* to VLAN
    *keeper* -- which states it, or has it with none *stated*."""
    it, one = ("it", "it a name") if len(left) == 1 else ("each", "each a name")
    whose = (
        f"as it does VLAN {keeper}, which keeps the name here" if stated
        else f"which is what the switch calls VLAN {keeper} by itself"
    )
    return "! " + review_line(f"vlan {_coalesce_vlan_ids(sorted(left))}", (
        f"the source calls {it} '{shown_name(name)}', {whose}; {_THE_PAGE}, "
        f"so no name is written: give {one} of its own"
    ))


def names_left_out(vlans: Iterable[CanonicalVlan]) -> tuple[set[int], list[str]]:
    """The VLANs of *vlans*, as they are to be written, that get no ``name``
    line, and the comment lines that say so.

    The first VLAN of a name keeps it, and one that is named as the switch
    names it (VLAN 20 ``VLAN0020``) before any other.  One that is written
    without has the name the switch gives it, which can be the name another
    VLAN states: that one is then written without too, and so on.  A
    VLAN that has lost its name does not lose it again, so this ends.
    ``default`` is VLAN 1's wherever it stands, and where the output does
    not have it at all.

    Args:
        vlans: The VLANs of the output, in the order they are written.

    Returns:
        ``(ids, lines)``; each line is a warning of the job as well.
    """
    names: dict[int, str] = {}
    for vlan in ticked(vlans):
        # A VLAN stated twice is one VLAN, with the last name stated.
        names[vlan.id] = vlan.name or names.get(vlan.id, "")

    holder = {
        name: vid for vid, name in names.items()
        if name == _name_with_none_stated(vid)
    }
    by_itself = {_NAME_OF_VLAN_1: 1}
    for vid, name in names.items():
        if name:
            holder.setdefault(name, vid)
    left = {
        vid for vid, name in names.items()
        if name and (vid != 1 if name in by_itself else holder[name] != vid)
    }
    # Each VLAN written without a name has the switch's name for it.
    unnamed = [vid for vid, name in names.items() if not name or vid in left]
    while unnamed:
        tick()
        vid = unnamed.pop()
        name = _name_with_none_stated(vid)
        by_itself[name] = vid
        other = holder.get(name)
        # `default` is lost from the start, not to a VLAN of this list: a
        # ring through VLAN 1 comes back to a VLAN that was here before.
        if other is not None and other not in left:
            left.add(other)
            unnamed.append(other)

    # Who has each lost name is known only now.
    lost: dict[str, list[int]] = {}
    for vid, name in names.items():
        if vid in left:
            lost.setdefault(name, []).append(vid)
    lines = [
        _the_line(name, by_itself.get(name, holder[name]), name not in by_itself, ids)
        for name, ids in list(lost.items())[:_LINES_SHOWN]
    ]
    rest = sorted(vid for ids in list(lost.values())[_LINES_SHOWN:] for vid in ids)
    if rest:
        lines.append("! " + review_line(f"vlan {_coalesce_vlan_ids(rest)}", (
            f"the same: the source gives each a name that another VLAN has; "
            f"{_THE_PAGE}, so no name is written"
        )))
    return left, lines
