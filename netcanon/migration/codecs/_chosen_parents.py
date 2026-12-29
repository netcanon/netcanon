"""
The port a VLAN is put on, where the source does not say which.

OPNsense (a ``<vlan>``'s ``<if>``) and FortiOS (``set interface``) hang
each VLAN on ONE port.  Another platform's config states no such port, so
the renderer takes one: a LAG or a port whose trunk carries the VLAN
(:func:`.._helpers.vlan_carriers`), and where none does, the first LAG or a
port chosen without looking at the VLAN.  Up to 0.9.0 nothing said so: a
switch with one routed port and its VLANs on no trunk had each of them
tagged on that port, in a job that could say ``completed``.

A renderer keeps the parents it took in a :class:`ChosenParents`, and the
job gets at most two rows for them:

* a GUESS: the source does not tag the VLAN on that port -- no port of it
  carries the VLAN, or another one does, or the port has it as its access
  VLAN, untagged.  The row holds the job ``partial``;
* ONE OF SEVERAL: the source tags it there and on other ports as well,
  trunks of every VLAN among them.  The row names them and holds nothing.

A VLAN is in one of the two or in neither: where one port or LAG alone
carries it, that port is the answer.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from .._said import say_in_a_row
from .._tier3_detection import row_that_holds_the_job
from ..canonical.intent import CanonicalIntent
from ..limits import ticked
from ._helpers import NAMES_SHOWN, _coalesce_vlan_ids, shown_name, trunks_in_order

#: How many groups of VLANs (one parent, the same other ports) a row
#: names, and how many runs of ids of each; it counts the rest.
_GROUPS_SHOWN = 5
_RUNS_SHOWN = 10


def _vlans(ids: Iterable[int]) -> str:
    """``VLAN 10``, or ``VLANs 10-12, 20``."""
    ordered = sorted(set(ids))
    runs = _coalesce_vlan_ids(ordered).split(",")
    shown = ", ".join(runs[:_RUNS_SHOWN])
    if len(runs) > _RUNS_SHOWN:
        shown += f" and more ({len(ordered)} in all)"
    return f"VLAN{'s' * (len(ordered) > 1)} {shown}"


def _in_groups(groups: Sequence[tuple[str, set[int]]]) -> str:
    """The first of *groups* (what is said of each, and its VLANs) and a
    count of the VLANs of the rest."""
    shown = [f"{_vlans(ids)} {where}" for where, ids in groups[:_GROUPS_SHOWN]]
    rest = sum(len(ids) for _, ids in groups[_GROUPS_SHOWN:])
    return "; ".join([*shown, f"and {rest} more"] if rest else shown)


class ChosenParents:
    """The parents one render took for VLANs whose parent the source does
    not state.

    Args:
        intent: The tree that is rendered, by the target's names and ids.
    """

    def __init__(self, intent: CanonicalIntent) -> None:
        self._intent = intent
        self._put: dict[tuple[int, str], None] = {}

    def put(self, vid: int, parent: str) -> None:
        """VLAN *vid* is written on *parent*, which the source does not
        state as its parent."""
        self._put[vid, parent] = None

    def settle(self) -> str:
        """Say the parents taken, as rows of the job that is rendering.

        Called once, when every VLAN is written.  The trunks are read once
        for all of them, and only where a parent was taken.

        Returns:
            The words of a comment line for the guesses, ``""`` for none.
        """
        if not self._put:
            return ""
        guessed, several = self._sorted_out()
        words = ""
        if guessed:
            them = "it" if len(set().union(*guessed.values())) == 1 else "them"
            words = (
                f"{_in_groups([(f'on {name}', ids) for name, ids in guessed.items()])} -- the "
                f"source does not tag {them} there; choose the port that goes to the switch"
            )
            say_in_a_row(row_that_holds_the_job(f"vlan parents: {words}"))
        if several:
            said = _in_groups([
                (f"on {name} (also on {others})", ids) for (name, others), ids in several.items()
            ])
            say_in_a_row(
                f"vlan parents: {said} -- the output has a VLAN on one port; "
                "check that it is the port that goes to the switch"
            )
        return words

    def _sorted_out(self) -> tuple[dict[str, set[int]], dict[tuple[str, str], set[int]]]:
        """The guesses, by parent, and the VLANs that are on one of several
        ports, by parent and the names of the others."""
        every, named = self._trunks()
        # Which ports name each VLAN: no more of them than a row shows, and
        # one to tell that there are more.
        named_by: dict[int, list[str]] = {}
        wanted = {vid for vid, _ in self._put}
        for name, lists in ticked(named.items()):
            for vid in set().union(*(wanted.intersection(ids) for ids in lists)):
                names = named_by.setdefault(vid, [])
                names.append(name)
                if len(names) == NAMES_SHOWN + 2:
                    wanted.discard(vid)
        has: dict[str, set[int]] = {}
        guessed: dict[str, set[int]] = {}
        several: dict[tuple[str, str], set[int]] = {}
        in_doubt: list[tuple[int, str, list[str]]] = []
        for vid, parent in ticked(self._put):
            if parent not in has:
                has[parent] = set().union(*named.get(parent, ()))
            if not (vid in has[parent] or parent in every or self._lists_as_tagged(vid, parent)):
                guessed.setdefault(shown_name(parent), set()).add(vid)
                continue
            others = {name: None for name in named_by.get(vid, ()) if name != parent}
            for name in every:
                if len(others) > NAMES_SHOWN:
                    break
                if name != parent:
                    others[name] = None
            if others:
                in_doubt.append((vid, parent, list(others)))
        guesses = set().union(*guessed.values())
        for vid, parent, others in in_doubt:
            if vid in guesses:
                continue
            said = ", ".join(map(shown_name, others[:NAMES_SHOWN]))
            if len(others) > NAMES_SHOWN:
                said += " and more"
            several.setdefault((shown_name(parent), said), set()).add(vid)
        return guessed, several

    def _trunks(self) -> tuple[dict[str, None], dict[str, list[list[int]]]]:
        """The LAGs and ports that are trunks of every VLAN, and the lists
        of those that name their VLANs, each by its name, LAGs first."""
        every: dict[str, None] = {}
        named: dict[str, list[list[int]]] = {}
        for name, iface, is_every in trunks_in_order(self._intent):
            if is_every:
                every[name] = None
            else:
                named.setdefault(name, []).append(iface.trunk_allowed_vlans)
        return every, named

    def _lists_as_tagged(self, vid: int, parent: str) -> bool:
        """Whether a record of VLAN *vid* lists *parent*, or a member of the
        LAG *parent*, as a port that has it tagged."""
        if not hasattr(self, "_records"):
            self._records: dict[int, list[list[str]]] = {}
            for vlan in self._intent.vlans:
                self._records.setdefault(vlan.id, []).append(vlan.tagged_ports)
            self._members = {lag.name: {lag.name, *lag.members} for lag in self._intent.lags}
        ports = self._members.get(parent, {parent})
        return any(not ports.isdisjoint(tagged) for tagged in self._records.get(vid, ()))
