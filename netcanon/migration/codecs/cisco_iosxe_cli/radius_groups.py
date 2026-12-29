"""The RADIUS servers an IOS-XE config reaches in a VRF.

``radius server <name>`` and ``radius-server host <address>`` say what a
server is.  Where it is reached is said in a group that names it::

    aaa group server radius MGMT
     server name ISE-1
     ip vrf forwarding Mgmt-vrf

Cisco's note on per-VRF RADIUS has the VRF in the group and says that with
none "the feature uses the global routing table".

A canonical server has no VRF, and every renderer writes one in the
target's global table, where a server of a management VRF is not reached or
is another host: who can log in changes.  :func:`servers_by_table` leaves
such a server out and says so, in a row that holds the job.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import pairwise

from ..._tier3_detection import row_that_holds_the_job
from ...canonical.intent import CanonicalRADIUSServer
from ...limits import ticked
from .._helpers import a_few_named, server_elsewhere_rows, shown_name

_GROUP_RE = re.compile(r"^aaa\s+group\s+server\s+radius\s+(\S+)", re.IGNORECASE)
_SERVER_RE = re.compile(r"^radius\s+server\s+(\S+)", re.IGNORECASE)
_ADDRESS_RE = re.compile(r"^\s+address\s+\S", re.IGNORECASE)
_BY_NAME_RE = re.compile(r"^\s+server\s+name\s+(\S+)", re.IGNORECASE)
_BY_ADDRESS_RE = re.compile(r"^\s+server\s+(\S+)", re.IGNORECASE)
_PRIVATE_RE = re.compile(r"^\s+server-private\s+(\S+)", re.IGNORECASE)
#: Cisco's note prints ``ip vrf forwarding``; the form without ``ip`` is
#: the one an interface has, and is read too.
_VRF_RE = re.compile(r"^\s+(?:ip\s+)?vrf\s+forwarding\s+(\S+)", re.IGNORECASE)

_HEAD = "aaa group server radius"
_FORM = "ip vrf forwarding <name>"


@dataclass
class _Group:
    """One group, whose stanza may be met more than once."""

    vrf: str = ""
    #: The servers it takes from the config: ``name <x>`` or an address.
    takes: set[str] = field(default_factory=set)
    #: The servers that are its own (``server-private``).
    own: set[str] = field(default_factory=set)


def _asks_every_server(line: str) -> bool:
    """Whether an ``aaa`` *line*, or one under it, names the group
    ``radius``: every server of the config, and in no VRF."""
    words = line.lower().split()
    return words[:1] in (["aaa"], ["group"]) and ("group", "radius") in pairwise(words)


def _groups(raw: str) -> tuple[list[_Group], bool]:
    """The groups of *raw*, and whether a line asks every server."""
    groups: dict[str, _Group] = {}
    every = False
    current: _Group | None = None
    for line in ticked(raw.splitlines()):
        if header := _GROUP_RE.match(line):
            current = groups.setdefault(header.group(1), _Group())
            continue
        every = every or _asks_every_server(line)
        if line[:1].strip():
            current = None
        if current is None:
            continue
        if named := _BY_NAME_RE.match(line):
            current.takes.add(f"name {named.group(1)}")
        elif at := _BY_ADDRESS_RE.match(line):
            current.takes.add(at.group(1))
        elif own := _PRIVATE_RE.match(line):
            current.own.add(own.group(1))
        elif vrf := _VRF_RE.match(line):
            current.vrf = vrf.group(1)
    return list(groups.values()), every


def rows_of_servers_not_read(raw: str, names: Iterable[str]) -> list[str]:
    """The row for each ``radius server`` of *raw* that is not in *names*,
    those the parser read: one whose ``address`` is not IPv4 (``address
    ipv6``), which it does not take, or that has none.  Up to 0.9.0 nothing
    said that the output has no such server.  The pipeline holds the job for
    it (:mod:`netcanon.migration._login_servers`).
    """
    read = set(names)
    #: By name, whether the server states an address.
    lost: dict[str, bool] = {}
    current = ""
    for line in ticked(raw.splitlines()):
        if header := _SERVER_RE.match(line):
            current = "" if header.group(1) in read else header.group(1)
            if current:
                lost.setdefault(current, False)
        elif line[:1].strip():
            current = ""
        elif current and _ADDRESS_RE.match(line):
            lost[current] = True
    said = [
        f"{a_few_named(some)} ({why})"
        for stated, why in ((True, "its address is not IPv4"), (False, "it states no address"))
        if (some := [shown_name(name) for name, has_one in lost.items() if has_one is stated])
    ]
    return [f"radius server: {', '.join(said)}; not translated"] if said else []


def servers_by_table(
    raw: str, servers: Iterable[tuple[str, CanonicalRADIUSServer]],
) -> tuple[list[CanonicalRADIUSServer], list[str]]:
    """The servers of *raw* that are reached in the global table, and the
    rows for those reached in a VRF.

    Args:
        raw: The config.
        servers: Each server it defines, with the name it is defined
            under (``""`` for a ``radius-server host`` line).

    Returns:
        The servers to write: one that only groups of a VRF take is left
        out, and one that a group of no VRF takes as well, or that a line
        asks as one of ``group radius``, stays.  And the rows, each of
        which holds the job.  A server a group of a VRF has as its own is
        counted with the ones left out; no other row tells its VRF.
    """
    groups, every = _groups(raw)
    in_a_vrf = {who for g in groups if g.vrf for who in g.takes}
    in_none = {who for g in groups if not g.vrf for who in g.takes}
    kept: list[CanonicalRADIUSServer] = []
    lost = sum(len(g.own) for g in groups if g.vrf)
    both = 0
    for name, server in ticked(servers):
        known_as = {f"name {name}", server.host} if name else {server.host}
        if not known_as & in_a_vrf:
            kept.append(server)
        elif every or known_as & in_none:
            kept.append(server)
            both += 1
        else:
            lost += 1
    rows = [row_that_holds_the_job(row) for row in server_elsewhere_rows(_HEAD, lost, _FORM)]
    if both:
        rows.append(row_that_holds_the_job(
            f"{_HEAD}: {both} server(s) reached in the global table and, by a "
            f"group of its own, in a VRF ({_FORM}): written for the global "
            "table alone"
        ))
    return kept, rows
