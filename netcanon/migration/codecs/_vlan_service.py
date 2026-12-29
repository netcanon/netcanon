"""A VLAN the source has out of service.

A VLAN can be configured and off.  EOS says so with ``state suspend``
under its ``vlan`` line, AOS-CX with ``shutdown``, and IOS-XE and NX-OS
have both, as two settings: ``no shutdown`` does not lift ``state
suspend``, nor ``state active`` a ``shutdown``.  Up to 0.9.0 no parser
read either, and the VLAN forwarded in every output, in jobs that said
``completed``.

The tree has the two as notes on the VLAN's record
(``CanonicalVlan._suspended`` and ``._shut``), which :func:`stated` reads.
A target that has a form for it writes it (:class:`ServiceForms`), under a
review line where the platform is not known to take it for that VLAN's id;
for every other target the pipeline makes a row
(:func:`rows_of_vlans_left_in_service`).  Each holds the job ``partial``.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from .._roles import same_platform
from .._said import review_line
from .._tier3_detection import LEFT_OUT_ROWS_SHOWN, row_that_holds_the_job
from ..canonical.intent import CanonicalVlan
from ..limits import ticked

SUSPEND, SHUTDOWN = "state suspend", "shutdown"

#: What a line under a ``vlan`` header says, by its words in lower case:
#: the note it sets, and to what.
_STATED = {
    ("state", "suspend"): ("_suspended", True),
    ("state", "active"): ("_suspended", False),
    ("no", "state"): ("_suspended", False),
    ("no", "state", "suspend"): ("_suspended", False),
    ("default", "state"): ("_suspended", False),
    ("shutdown",): ("_shut", True),
    ("no", "shutdown"): ("_shut", False),
    ("default", "shutdown"): ("_shut", False),
}


def stated(line: str) -> tuple[str, bool] | None:
    """The note a *line* under a ``vlan`` header sets and its value, or
    ``None`` where the line is about something else."""
    return _STATED.get(tuple(line.lower().split(None, 3)))


def _words(vlan: CanonicalVlan) -> list[str]:
    """The words the source has *vlan* out of service with."""
    return [SUSPEND] * vlan._suspended + [SHUTDOWN] * vlan._shut


@dataclass(frozen=True)
class ServiceForms:
    """How a platform takes a VLAN out of service.

    Attributes:
        codec: The name its codec is registered under.
        platform: The platform's name, for a review line.
        takes: The VLAN ids it is known to take each of its words for, as
            ranges, first and last id.
    """

    codec: str
    platform: str
    takes: dict[str, Sequence[tuple[int, int]]]

    def lines(self, vlan: CanonicalVlan, source_vendor: str) -> list[str]:
        """The lines that take *vlan* out of service, as the source has it:
        each word it states where this platform has it, and the platform's
        other word for one it does not have.  None where the VLAN is in
        service, or this platform is not known to take a word for its id.

        Args:
            vlan: A VLAN of the tree.
            source_vendor: The tree's.  Where it is this platform the lines are
                the source's own, whatever the id, unless a VLAN map gave
                the VLAN another one.
        """
        own = same_platform(source_vendor, self.codec) and not vlan._renumbered
        known = [
            word for word, ids in self.takes.items()
            if own or any(low <= vlan.id <= high for low, high in ids)
        ]
        if not known:
            return []
        said = _words(vlan)
        return [word for word in known if word in said] or known[:1] * bool(said)

    def left_in(self, vlans: Iterable[CanonicalVlan], source_vendor: str) -> list[str]:
        """The review lines, with no comment mark, for the *vlans* that are
        out of service on the source and for which :meth:`lines` has none:
        one each, and past :data:`LEFT_OUT_ROWS_SHOWN` one for the rest."""
        ids = [
            vlan.id for vlan in ticked(vlans)
            if _words(vlan) and not self.lines(vlan, source_vendor)
        ]
        shown = [f"vlan {vid}" for vid in ids[:LEFT_OUT_ROWS_SHOWN]]
        more = len(ids) - LEFT_OUT_ROWS_SHOWN
        if more > 0:
            shown.append(f"{more} more VLANs")
        return [
            review_line(
                where,
                "out of service on the source and in service here: "
                f"{self.platform} is not known to take `{next(iter(self.takes))}` for its "
                "id -- take it off the ports by hand",
            )
            for where in shown
        ]


def rows_of_vlans_left_in_service(vlans: Iterable[CanonicalVlan]) -> list[str]:
    """One row for each of *vlans* that the source has out of service, for a
    target with no form for it; past :data:`LEFT_OUT_ROWS_SHOWN` of them one
    that counts the rest.  Each holds the job ``partial``.

    Args:
        vlans: The VLANs of the tree to render, by the target's ids.
    """
    off = [(vlan.id, words) for vlan in ticked(vlans) if (words := _words(vlan))]
    rows = [
        row_that_holds_the_job(
            f"vlan {vid}: out of service on the source (`{'`, `'.join(words)}`), which is not "
            "translated: where the output has the VLAN it is in service; take it out of "
            "service by hand"
        )
        for vid, words in off[:LEFT_OUT_ROWS_SHOWN]
    ]
    more = len(off) - LEFT_OUT_ROWS_SHOWN
    if more > 0:
        rows.append(row_that_holds_the_job(
            f"vlan ...: {more} more VLANs that are out of service on the source, "
            "the same for each; not listed"
        ))
    return rows
