"""SNMP on IOS XR: the lines the parser reads, and the lines the
renderer writes.

The grammar is Cisco's (IOS XR System Management Command Reference,
"SNMP Server Commands"):

* ``snmp-server community [clear | encrypted] <name> [view <view>]
  [RO | RW] [SDROwner | SystemOwner] [<access-list>]``.  "By default,
  an SNMP community string permits read-only access to all MIB
  objects."  ``SDROwner`` (the default) and ``SystemOwner`` say which
  secure domain routers the community reaches; a device that is not
  partitioned is one, so neither is a restriction.
* ``snmp-server location <text>``, ``snmp-server contact <text>``.
* ``snmp-server host <address> [clear | encrypted] [traps | informs]
  [version {1 | 2c | 3 {auth | noauth | priv}}] <community> [udp-port
  <port>] [<notification-type> ...]``.

What is read.  A community, with its access; one restricted to a view
or an ACL is left out and counted in a row (``Communities``), and so is
one printed ``encrypted``, whose value is the router's encryption of the
community and not the community.  The location and the contact.  A
v1/v2c host whose line states ``udp-port 162``.

What is not, each counted in a row that shows no value.  A host whose
line names no UDP port: the reference gives the default as "The
default UDP port is 161", the port an agent answers queries on, and
no IOS XR page read shows a host printed with its port; the tree holds
no host's port, and every output writes a host to port 162, so the
host is left out rather than sent somewhere its line may not send it.
A host sent to another port.  A host whose community is printed
``encrypted``.  A host sent SNMPv3 notifications: this codec reads no
SNMPv3 user.  A v1/v2c host sent ``informs`` is read as one
(``notification``), and written ``informs``.  Every other ``snmp-server`` line (``user``, ``group``,
``traps``, ``view``, a ``vrf`` stanza and the hosts under it) is said by
the row of the parse that counts the lines no reader takes.

Who may ask.  ``control-plane`` / ``management-plane`` names the
interfaces management traffic is taken on, a protocol at a time, and
``allow {snmp | all} peer`` with ``address ipv4 <prefix>`` under it names
the hosts it is taken from (Cisco, "Management Plane Protection
Commands").  The tree has no form for such hosts, so a router that names
some leaves every community out (:func:`_answered_to_peers`).  With no
host named, the communities are read, and a row says that SNMP is
answered on some interfaces only (:func:`_answered_on_some_interfaces`).

What is written.  Each community, ``RO`` or ``RW``; the location and
the contact; and each v1/v2c host as ``snmp-server host <address> traps
version 2c <community> udp-port 162``, the port stated so that the line
does not rest on the default.  No SNMPv3 user is written (the matrix
says so), so a host sent SNMPv3 notifications is a comment line.
Whether IOS XR, as Cisco documents of IOS, makes a host line's community
that is no ``snmp-server community`` a community of its own is not
established: a host whose community is none of the device's is a
comment line, as on IOS-XE.  Nor does Cisco's IOS XR reference say
whether a second host line for one address adds a receiver or
replaces the first: a second host of one address sent another
community is written as the source holds it, under a line that asks
for a check on the device, as on EOS, NX-OS, OS10 and AOS-CX.
"""

from __future__ import annotations

from typing import Any

from ..._one_value import left_out, splits
from ...canonical.intent import CanonicalSNMP, CanonicalSNMPTrapHost
from ...limits import ticked
from .._helpers import (
    RESTRICTED,
    TRAP_PORT,
    Communities,
    held_by,
    host_line_trap_host,
    no_trap_community,
    second_host_line_doubted,
    trap_only_community,
    v3_trap_user_not_written,
)
from .._snmp_reach import answered_in_part

#: The words of an ``snmp-server`` line this module reads (the second
#: word of the line).
_READ = frozenset({"community", "location", "contact", "host"})

#: Why a community printed ``encrypted`` is not read.
_ENCRYPTED_COMMUNITY = (
    "printed encrypted (encrypted <value>): the value is the router's "
    "encryption of the community, not the community, and written as one "
    "it would be another string"
)

#: Why a host line is not read, by reason.
_NO_PORT = (
    "whose line names no UDP port: Cisco's IOS XR command reference gives "
    "161 as the default, the tree holds no host's port, and every output "
    "writes a host to port 162"
)
_ANOTHER_PORT = (
    "sent to a UDP port other than 162: the tree holds no host's port, and "
    "every output writes a host to port 162"
)
_ENCRYPTED_HOST = (
    "whose community is printed encrypted: the value is the router's "
    "encryption of the community, not the community"
)
_V3_HOST = "sent SNMPv3 notifications: this codec reads no SNMPv3 user"

#: Why a trap host whose community is none of the device's is not
#: written on IOS XR.
TRAP_ONLY_IOSXR = (
    "it is not established whether IOS XR, as Cisco documents of IOS "
    "releases, makes a host line's community that is no snmp-server "
    "community a community of its own"
)

#: The words of a community line after its name that state its access.
_ACCESS = {"ro": False, "rw": True}

#: The words of a community line after its name that restrict nothing
#: on a device that is not partitioned (``SDROwner`` is the default).
_OWNERS = frozenset({"sdrowner", "systemowner"})


def is_read(line: str) -> bool:
    """Whether :func:`read_snmp` takes *line*, a line in column 0: a
    community, the location, the contact or a host.  A line it takes
    and leaves out is counted in a row of its own."""
    words = line.split(None, 2)
    return (
        len(words) == 3 and words[0] == "snmp-server"
        and words[1].lower() in _READ
    )


def _state_community(communities: Communities, words: list[str]) -> None:
    """Hand one ``snmp-server community`` line, its *words* after
    ``community``, to *communities*."""
    first = words[0].lower()
    if first in ("clear", "encrypted") and len(words) > 1:
        if first == "encrypted":
            communities.state(words[1], why=_ENCRYPTED_COMMUNITY)
            return
        words = words[1:]
    name, after = words[0], [w.lower() for w in words[1:]]
    access: bool | None = None
    for word in after:
        if word in _ACCESS:
            access = _ACCESS[word]
        elif word not in _OWNERS:
            # ``view <view>``, an access list (named, or after ``ipv4``
            # or ``ipv6``): each restricts the community.
            communities.state(name, why=RESTRICTED, by=held_by(words[1:]))
            return
    communities.state(name, access)


def _host(words: list[str]) -> tuple[CanonicalSNMPTrapHost | None, str]:
    """The trap host of an ``snmp-server host`` line, its *words* after
    ``host``, or why it is not read."""
    address, rest = words[0], words[1:]
    if rest and rest[0].lower() == "encrypted":
        return None, _ENCRYPTED_HOST
    if rest and rest[0].lower() == "clear":
        rest = rest[1:]
    lowered = [w.lower() for w in rest]
    for at, word in enumerate(lowered):
        if word == "version" and lowered[at + 1:at + 2] == ["3"]:
            return None, _V3_HOST
    if "udp-port" not in lowered:
        return None, _NO_PORT
    host = host_line_trap_host(address, " ".join(rest))
    if host is None:
        return None, _ANOTHER_PORT
    return host, ""


#: Why no community is read where management plane protection names the
#: hosts that may ask.
_ONLY_TO_PEERS = (
    "answered only to the hosts management plane protection names "
    "(control-plane management-plane, allow ... peer): the tree has no form "
    "for it, and written without it a community would be open to every host"
)

#: ``allow <protocol> peer``, as a line of ``management-plane``: the
#: protocols that are SNMP or hold it.
_PEERS_OF_SNMP = (["allow", "snmp", "peer"], ["allow", "all", "peer"])


def _answered_to_peers(raw: str) -> bool:
    """Whether *raw* takes SNMP from named hosts only on an interface of
    its management plane: an ``allow`` of SNMP, or of every protocol,
    with ``peer``.  One interface is enough, since an output answers on
    every one."""
    inside = False
    for line in ticked(raw.splitlines()):
        words = line.lower().split()
        if not words or words[0] == "!":
            continue
        if not line[0].isspace():
            inside = words == ["control-plane"]
        elif inside and words in _PEERS_OF_SNMP:
            return True
    return False


def _answered_on_some_interfaces(raw: str) -> bool:
    """Whether the management plane of *raw* names interfaces, and not
    every one for SNMP: "no interfaces except designated management
    interfaces accept network management traffic destined to the
    device" once it does (Cisco, "Implementing Management Plane
    Protection", as its text is indexed).  ``interface all`` that
    allows SNMP, or every protocol, is no limit."""
    inside = named = every = False
    for line in ticked(raw.splitlines()):
        words = line.lower().split()
        if not words or words[0] == "!":
            continue
        if not line[0].isspace():
            inside = words == ["control-plane"]
        elif inside and words[0] == "interface":
            named, every = True, words[1:] == ["all"]
        elif inside and every and words in (["allow", "snmp"], ["allow", "all"]):
            return False
    return named


def read_snmp(raw: str) -> tuple[CanonicalSNMP | None, list[str]]:
    """The SNMP an IOS XR config states, and the rows of what is left
    out.

    Args:
        raw: The config text, its banners emptied.

    Returns:
        The tree's SNMP block (``None`` where no line is read), and the
        rows: the communities left out, then the hosts.
    """
    communities = Communities(default=False)
    location = contact = ""
    hosts: list[CanonicalSNMPTrapHost] = []
    not_read: dict[str, int] = {}
    seen = False
    for line in ticked(raw.splitlines()):
        if not line.startswith("snmp-server") or not is_read(line):
            continue
        seen = True
        words = line.split()
        kind, rest = words[1].lower(), words[2:]
        if kind == "community":
            _state_community(communities, rest)
        elif kind in ("location", "contact"):
            value = line.split(None, 2)[2].strip()
            if kind == "location":
                location = value
            else:
                contact = value
        else:
            host, why = _host(rest)
            if host is None:
                not_read[why] = not_read.get(why, 0) + 1
            else:
                hosts.append(host)
    if _answered_to_peers(raw):
        communities.set_aside(_ONLY_TO_PEERS)
    rows = communities.rows("snmp-server community") + [
        f"snmp-server host: {count} host(s) {why}; not translated"
        for why, count in not_read.items()
    ]
    if not seen:
        return None, rows
    snmp = CanonicalSNMP(
        communities=communities.read(), location=location, contact=contact,
        trap_hosts=hosts,
    )
    if _answered_on_some_interfaces(raw):
        rows += answered_in_part(
            snmp, "control-plane management-plane",
            "on the interfaces its management plane allows it on",
        )
    return snmp, rows


def snmp_lines(snmp: Any) -> list[str]:
    """The ``snmp-server`` lines of the tree's SNMP block *snmp*."""
    out: list[str] = []
    for c in snmp.communities:
        if splits(c.community):
            out.append("! " + left_out("an SNMP community", "Cisco IOS XR"))
            continue
        out.append(
            f"snmp-server community {c.community} {'RW' if c.read_write else 'RO'}"
        )
    if snmp.location:
        out.append(f"snmp-server location {snmp.location}")
    if snmp.contact:
        out.append(f"snmp-server contact {snmp.contact}")
    out.extend(_trap_host_lines(snmp))
    return out


def _trap_host_lines(snmp: Any) -> list[str]:
    """The ``snmp-server host`` lines of *snmp*'s trap hosts; a second
    host of one address under a line that asks for a check on the
    device (`second_host_line_doubted`)."""
    lines: list[str] = []
    written: dict[str, set[str]] = {}
    for host in snmp.trap_hosts:
        # A host sent informs is `informs` after its address, in its
        # line and in any review line that stands for it.
        where = f"snmp-server host {host.address}" + (
            " informs" if host.notification == "inform" else ""
        )
        if host.v3_user:
            # No SNMPv3 user is written on IOS XR.
            lines.append(v3_trap_user_not_written("!", where, host.v3_user))
            continue
        community = snmp.community_of(host)
        if splits(community):
            lines.append("! " + left_out(where, "Cisco IOS XR"))
            continue
        if not community:
            lines.append(no_trap_community("!", where))
            continue
        if not snmp.is_a_read_community(community):
            lines.append(trap_only_community("!", where, TRAP_ONLY_IOSXR))
            continue
        sent = f"version 2c {community} udp-port {TRAP_PORT}"
        if host.notification != "inform":
            sent = f"traps {sent}"
        before = written.setdefault(host.address, set())
        if before and sent not in before:
            lines.append(second_host_line_doubted("!", where, "Cisco IOS XR"))
        before.add(sent)
        lines.append(f"{where} {sent}")
    return lines
