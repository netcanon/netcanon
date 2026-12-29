"""The groups of login servers a config defines, for the rows that name them.

A group (``aaa group server tacacs+ ADMINS``) names servers the config defines
elsewhere, or defines servers of its own (``server-private``).  The tree holds
no group.  One whose servers are all in the output is a name the operator gives
again, and its line keeps the plain row it has.  :func:`rows_of_server_groups`
says the others: a group with a server of its own, which nothing else in the
config defines; one that names a server the config does not define, which does
not work on the device either; and every TACACS+ group, since no output has
its servers.

The rows show the names of groups and of servers, and count the servers that
go by an address.  They never show a line, which may hold a key.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..limits import ticked
from ._helpers import a_few_named, shown_name

_GROUP_RE = re.compile(r"^aaa\s+group\s+server\s+(radius|tacacs)\+?\s+(\S+)", re.IGNORECASE)
#: AOS-S: a line for each server of the group.
_AOSS_GROUP_RE = re.compile(
    r'^aaa\s+server-group\s+radius\s+(?:"([^"]*)"|(\S+))\s+host\s+(\S+)', re.IGNORECASE,
)
#: The lines of a group.  No command of the top level begins with one of these
#: words, so in column 0, in a text that lost its indentation, such a line is
#: of the last group whatever stands between the two.
_BY_NAME_RE = re.compile(r"^\s*server\s+name\s+(\S+)", re.IGNORECASE)
_BY_ADDRESS_RE = re.compile(r"^\s*server\s+(\S+)", re.IGNORECASE)
_PRIVATE_RE = re.compile(r"^\s*server-private\s+(\S+)", re.IGNORECASE)
_VRF_RE = re.compile(r"^\s*(?:ip\s+)?vrf\s+forwarding\s+\S", re.IGNORECASE)
_NAMED_SERVER_RE = re.compile(r"^(radius|tacacs)\s+server\s+(\S+)", re.IGNORECASE)
_ITS_ADDRESS_RE = re.compile(r"^\s+address\s+ipv[46]\s+(\S+)", re.IGNORECASE)
_HOST_RE = re.compile(r"^(radius|tacacs)-server\s+host\s+(\S+)", re.IGNORECASE)

_HEADS = {"radius": "aaa group server radius", "tacacs": "aaa group server tacacs+"}
_AOSS_HEAD = "aaa server-group radius"


@dataclass
class _Group:
    """One group, whose stanza may be met more than once."""

    in_a_vrf: bool = False
    #: The servers it names, each once: a name as the config writes it, and
    #: whether it is one (``server name <x>``) or an address.
    names: dict[tuple[str, bool], None] = field(default_factory=dict)
    #: The servers that are its own.
    own: set[str] = field(default_factory=set)

    def said(self, defined: set[tuple[str, bool]]) -> str:
        """Its servers as a row names them."""
        parts = []
        for which, what in ((True, "servers: "), (False, "not defined in the config: ")):
            some = [key for key in self.names if (_key(*key) in defined) is which]
            named = [shown_name(name) for name, by_name in some if by_name]
            said = [a_few_named(named)] if named else []
            if by_address := len(some) - len(named):
                said.append(f"{by_address} by address")
            if said:
                parts.append(f"{what}{', '.join(said)}")
        if self.own:
            parts.append(f"{len(self.own)} of its own")
        return "; ".join(parts)


def _is_of_the_group(line: str, group: _Group) -> bool:
    """Take *line* where it is one of *group*'s."""
    if named := _BY_NAME_RE.match(line):
        group.names[named.group(1), True] = None
    elif at := _BY_ADDRESS_RE.match(line):
        group.names[at.group(1), False] = None
    elif own := _PRIVATE_RE.match(line):
        group.own.add(own.group(1))
    elif _VRF_RE.match(line):
        group.in_a_vrf = True
    else:
        return False
    return True


def _key(name: str, by_name: bool) -> tuple[str, bool]:
    """What two spellings of one server have in common."""
    return name.lower(), by_name


@dataclass
class _Read:
    """What one walk of a config finds."""

    #: By head and name.
    groups: dict[tuple[str, str], _Group] = field(default_factory=dict)
    #: The servers the config defines, by protocol.
    defined: dict[str, set[tuple[str, bool]]] = field(
        default_factory=lambda: {"radius": set(), "tacacs": set()},
    )


def _read_a_header(line: str, read: _Read) -> tuple[_Group | None, str]:
    """Take *line*, one in column 0: the group it opens, if any, and the
    protocol of the server it opens, if any."""
    if header := _GROUP_RE.match(line):
        protocol, name = header.groups()
        return read.groups.setdefault((_HEADS[protocol.lower()], name), _Group()), ""
    if member := _AOSS_GROUP_RE.match(line):
        quoted, bare, host = member.groups()
        group = read.groups.setdefault((_AOSS_HEAD, quoted or bare or ""), _Group())
        group.names[host, False] = None
    elif host_line := _HOST_RE.match(line):
        protocol, host = host_line.groups()
        read.defined[protocol.lower()].add(_key(host, False))
    elif server := _NAMED_SERVER_RE.match(line):
        protocol, name = server.groups()
        read.defined[protocol.lower()].add(_key(name, True))
        return None, protocol.lower()
    return None, ""


def _read(raw: str) -> _Read:
    """The groups and the servers *raw* defines."""
    read = _Read()
    group: _Group | None = None
    last: _Group | None = None
    protocol = ""
    for line in ticked(raw.splitlines()):
        in_column_0 = bool(line[:1].strip())
        its_group = last if in_column_0 else group
        if its_group is not None and _is_of_the_group(line, its_group):
            continue
        if in_column_0:
            group, protocol = _read_a_header(line, read)
            last = group or last
        elif protocol and (address := _ITS_ADDRESS_RE.match(line)):
            read.defined[protocol].add(_key(address.group(1), False))
    return read


def rows_of_server_groups(raw: str, *, a_vrf_is_said: bool = False) -> list[str]:
    """One row for each kind of group in *raw* with a server no output has.

    Args:
        raw: The config, its banners emptied.
        a_vrf_is_said: Whether the caller has a row of its own for the
            servers of a RADIUS group in a VRF (IOS-XE CLI,
            ``radius_groups``), which this one then leaves to it.

    Returns:
        The rows, at most three.  None holds the job by itself:
        :func:`netcanon.migration._login_servers.login_servers_row` does.
    """
    read = _read(raw)
    said: dict[str, list[str]] = {}
    for (head, name), group in ticked(read.groups.items()):
        tacacs = head == _HEADS["tacacs"]
        defined = read.defined["tacacs" if tacacs else "radius"]
        own = group.own and not (a_vrf_is_said and group.in_a_vrf and not tacacs)
        undefined = any(_key(*key) not in defined for key in group.names)
        if own or undefined or (tacacs and group.names):
            said.setdefault(head, []).append(f"{shown_name(name)} ({group.said(defined)})")
    return [f"{head}: {a_few_named(groups)}; not translated" for head, groups in said.items()]
