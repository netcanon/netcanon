"""The ``vlan`` stanzas of a config, where one header may open several VLANs.

``vlan 20-22,30`` declares four VLANs, and the lines below it are said of
each of them; a later ``vlan 21`` says something of VLAN 21 alone.  EOS
prints VLANs with the same settings on one line, and IOS-XE, NX-OS and
AOS-CX take such a header.  Read as a header of one VLAN, or as none, the
VLANs were not in the output and nothing said so.

:class:`VlanStanzas` is what the four parsers keep while they read.
"""

from __future__ import annotations

import re

from .._tier3_detection import row_that_holds_the_job
from ..canonical.intent import CanonicalVlan
from ..limits import ticked
from ._helpers import _parse_vlan_list
from ._vlan_service import stated as _service_stated

#: A ``vlan`` header that names more than one id: digits, and then a
#: comma or a hyphen.  Whatever follows is a part of the list, read or
#: counted.  ``vlan 20`` is each parser's own, and so is a statement
#: that begins with the word (``vlan internal order ascending range 1006
#: 1199``, ``vlan configuration 20,30``).
VLAN_LIST_RE = re.compile(r"^vlan[^\S\n]+([0-9]+[^\S\n]*[,\-].*)$", re.IGNORECASE)

#: One part of such a list, in ASCII digits.
_PART_RE = re.compile(r"([0-9]{1,10})(?:[^\S\n]*-[^\S\n]*([0-9]{1,10}))?")


def _ids_of(part: str) -> tuple[list[int], bool]:
    """``(ids, whole)``: the VLANs one *part* of a list names, and whether
    that is all it says -- not where it is no id and no range, where an id
    is outside 1-4094 and where a range runs backwards."""
    matched = _PART_RE.fullmatch(part.strip())
    if matched is None:
        return [], False
    low = int(matched.group(1))
    high = int(matched.group(2) or low)
    ids = [vid for vid in _parse_vlan_list(f"{low}-{high}") if 1 <= vid <= 4094]
    return ids, 1 <= low <= high <= 4094


#: ``shutdown vlan 20`` and ``no shutdown vlan 20``, top-level lines of IOS.
_SHUT_BY_ID_RE = re.compile(
    r"^(no[^\S\n]+)?shutdown[^\S\n]+vlan[^\S\n]+([0-9]{1,10})[^\S\n]*$", re.IGNORECASE
)


class VlanStanzas:
    """The VLANs a config declares, one record each, in the order they
    are first named.

    A parser opens a stanza (:meth:`opens_several`, :meth:`open`), hands
    over what the lines below it state (:meth:`says`), and closes it
    (:meth:`close`).  What is stated is put on the VLANs once, when the
    stanza closes: a long stanza of many VLANs is not written to each of
    them a line at a time.
    """

    def __init__(self) -> None:
        self.vlans: list[CanonicalVlan] = []
        self._by_id: dict[int, CanonicalVlan] = {}
        self._open: list[int] = []
        self._stated: dict[str, str | bool] = {}
        self._parts_not_read = 0

    def opens_several(self, line: str) -> bool:
        """Open the stanza of a header that names a list, and say whether
        *line* is one."""
        header = VLAN_LIST_RE.match(line)
        if header is None:
            return False
        ids: list[int] = []
        for part in ticked(header.group(1).split(",")):
            named, whole = _ids_of(part)
            ids += named
            self._parts_not_read += not whole
        self.open(*ids)
        return True

    def open(self, *ids: int) -> None:
        """Open the stanza of the VLANs *ids*, each of which there is."""
        self.close()
        for vid in ids:
            self._declared(vid)
        self._open = list(ids)

    def _declared(self, vid: int) -> CanonicalVlan:
        """The record of the VLAN *vid*, made where there is none."""
        if vid not in self._by_id:
            self._by_id[vid] = CanonicalVlan(id=vid, name="")
            self.vlans.append(self._by_id[vid])
        return self._by_id[vid]

    def shut_by_its_id(self, line: str) -> bool:
        """Read ``shutdown vlan <id>`` or its ``no`` form, which IOS takes
        outside any stanza, and say whether *line* is one.  A VLAN that is
        taken out of service so is one the config has."""
        said = _SHUT_BY_ID_RE.match(line)
        if said is None:
            return False
        self.close()
        vid = int(said.group(2))
        if 1 <= vid <= 4094 and (vid in self._by_id or not said.group(1)):
            self._declared(vid)._shut = not said.group(1)
        return True

    @property
    def is_open(self) -> bool:
        return bool(self._open)

    def says(self, field: str, value: str | bool) -> None:
        """The open stanza states *value* for *field*."""
        self._stated[field] = value

    def service_line(self, line: str) -> None:
        """Read a *line* of the open stanza that takes its VLANs out of
        service or puts them back (:mod:`._vlan_service`)."""
        note = _service_stated(line)
        if note is not None:
            self.says(*note)

    def close(self) -> None:
        """The stanza ends; what it states is each of its VLANs'."""
        if self._stated:
            for vid in self._open:
                for field, value in self._stated.items():
                    setattr(self._by_id[vid], field, value)
        self._open = []
        self._stated = {}

    def rows(self) -> list[str]:
        """The row for the parts of lists that were not read."""
        if not self._parts_not_read:
            return []
        return [row_that_holds_the_job(
            f"vlan: {self._parts_not_read} part(s) of a `vlan <list>` line name "
            "no VLAN, or not all they say (an id outside 1-4094, a range that "
            "runs backwards, a part that is no id); those are not translated"
        )]
