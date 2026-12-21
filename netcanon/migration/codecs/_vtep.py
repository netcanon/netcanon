"""How the VNIs of a VTEP replicate broadcast, held the same way for both
Cisco grammars.

NX-OS and IOS-XE both say it under ``interface nve1``, on a ``member vni``
line that names one VNI or a run of them (``member vni 5001-5008``; the
IOS XE guide has the run as ``startnumber-endnumber``).  NX-OS says it on
the line, on lines under it, or once for every member with a ``global``
line; IOS-XE says it on the line alone.  What the words are is each
parser's to read; which line a VNI is told by is the same question, and
this module answers it.

A run of VNIs is never made into a VNI each: it is up to 16 million of
them, and only the ones a VLAN has are asked for.
"""

from __future__ import annotations

import dataclasses
import heapq

from ..limits import tick, ticked


@dataclasses.dataclass(slots=True)
class Replication:
    """How one ``member vni`` line has its VNIs replicate broadcast.

    Attributes:
        group: The multicast group, or ``""``.
        peers: The peers of ``ingress-replication protocol static``.
        head_end: An ``ingress-replication`` line, static or BGP's.
        unknown: ``"not read"`` where a line of it has no reading,
            ``"not stated"`` in the answer for a VNI no line says it of.
    """

    group: str = ""
    peers: list[str] = dataclasses.field(default_factory=list)
    head_end: bool = False
    unknown: str = ""

    def says(self) -> bool:
        """Whether any of it was stated."""
        return bool(self.group or self.peers or self.head_end or self.unknown)


@dataclasses.dataclass(slots=True)
class Vtep:
    """What ``interface nve1`` states.

    Attributes:
        source_interface: ``source-interface``, or ``""``.
        one: By VNI, what the lines that name one VNI say.
        spans: The lines that name a run of VNIs: the first, the last,
            and what the line and those under it say.
        every: What the ``global`` lines say of each member that says
            nothing itself.
        unread: The lines with no reading.
        any_unread: Whether one of those may name any VNI at all (its
            numbers are not read either).
    """

    source_interface: str = ""
    one: dict[int, Replication] = dataclasses.field(default_factory=dict)
    spans: list[tuple[int, int, Replication]] = dataclasses.field(default_factory=list)
    every: Replication = dataclasses.field(default_factory=Replication)
    unread: int = 0
    any_unread: bool = False

    def member(self, low: str, high: str | None) -> Replication:
        """Enter one ``member vni`` line.

        Args:
            low: The VNI of the line, or the first of its run.
            high: The last VNI of its run, or ``None`` for a line that
                names one.

        Returns:
            Where what the line says goes: for one VNI, the record its
            earlier lines went to.
        """
        if high is None:
            return self.one.setdefault(int(low), Replication())
        said = Replication()
        self.spans.append((int(low), int(high), said))
        return said

    def numbers_not_read(self) -> None:
        """Count a ``member vni`` line whose VNIs have no reading."""
        self.unread += 1
        self.any_unread = True

    def not_read(self, said: Replication) -> None:
        """Count a line that says how the VNIs of *said* replicate, in a
        form that has no reading."""
        said.unknown = "not read"
        self.unread += 1

    def rows(self) -> list[str]:
        """The Tier-3 row for the lines with no reading, if there are any."""
        if not self.unread:
            return []
        return [
            f"interface nve1: {self.unread} `member vni` or `mcast-group` line(s) are "
            "in a form this parser does not read, so how those VNIs replicate "
            "broadcast is not translated"
        ]

    def replication(self, vnis: list[int]) -> dict[int, Replication]:
        """How each of *vnis* replicates broadcast.

        A VNI's own line is asked first, then the last line in the config
        that has it in a run and says how, then the ``global`` lines, which
        are for members only.

        Each run is entered once and left once, so many runs over the same
        VNIs cost no more than their number.

        Args:
            vnis: The VNIs of the config's VLANs, sorted, each once.

        Returns:
            An answer for each; ``unknown`` in it says that the config does
            not state it, or that the line that does is not read.
        """
        spans = sorted(
            (
                (low, order, high, said)
                for order, (low, high, said) in ticked(enumerate(self.spans))
            ),
            key=lambda span: span[:2],
        )
        entered = 0
        # The runs the VNI is in that say how, the config's last line first;
        # and the last VNI of any run that began.
        saying: list[tuple[int, int, Replication]] = []
        last_member = 0
        answers: dict[int, Replication] = {}
        for vni in ticked(vnis):
            while entered < len(spans) and spans[entered][0] <= vni:
                tick()
                _low, order, high, said = spans[entered]
                entered += 1
                last_member = max(last_member, high)
                if said.says():
                    heapq.heappush(saying, (-order, high, said))
            while saying and saying[0][1] < vni:
                tick()
                heapq.heappop(saying)
            own = self.one.get(vni)
            if own is not None and own.says():
                answers[vni] = own
            elif saying:
                answers[vni] = saying[0][2]
            elif (own is not None or vni <= last_member) and self.every.says():
                answers[vni] = self.every
            else:
                answers[vni] = Replication(
                    unknown="not read" if self.any_unread else "not stated",
                )
        return answers
