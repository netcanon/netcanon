"""The trap hosts AOS-CX sends SNMP notifications, as a renderer writes them.

A host is one line (HPE, AOS-CX SNMP/MIB Guide of 10.14 and 10.15,
``snmp-server host``, as their text is indexed: the pages refuse an
automated read; a lab guide's running configuration prints the v3 form):
``snmp-server host <address> trap version v2c community <string>`` for a
host sent v1 / v2c notifications, and ``snmp-server host <address> trap
version v3 user <name>`` for one sent SNMPv3 notifications as a user.  A
host the tree says is sent informs is ``snmp-server host <address> inform
version v2c community <string>`` (the tree holds no SNMPv3 inform: one is
sent as a user of the receiver's engine).  The tree does not say whether
a host is sent v1 or v2c traps, nor its port or its VRF: the output
writes v2c, to the default port, in the default VRF.

A v3 host line states no level.  The switch admits a user at the level of
its keys (``snmpv3 security-level``: by default only a user with
authentication and privacy, ``auth`` a user with authentication alone as
well), so a host is written beside a user the output writes at the host's
own level: ``priv`` for a user written with a privacy protocol, ``auth``
for one written with authentication alone.

A host is written at an IPv4 or IPv6 address (the syntax takes either),
and at most :data:`MOST` of them (the guide of 10.11, as its text is
indexed, allows 30 trap and inform receivers).  A v1 / v2c host is sent
the community its line names.  The communities the switch answers queries
with are written as ``snmp-server community`` lines of their own; whether
a host line's community is also one the switch answers queries with is not
established (no HPE page read says), so the parser reads it as the host's
alone.  Any other host is a comment line with ``review:`` naming the host
(and, for a v3 host, the user), and the job is ``partial``.  Up to 0.8.1
no host was written: the codec declared every one unsupported.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping

from ..._one_value import left_out, splits
from ..._said import review_line
from ...canonical.intent import CanonicalSNMP
from ...limits import ticked
from .._helpers import (
    no_trap_community,
    second_host_line_doubted,
    v3_trap_user_not_written,
)

#: The most trap and inform receivers an AOS-CX switch takes.
MOST = 30

_AGAIN = "not written: re-create it on the device"


def _an_address(word: str) -> bool:
    """Whether *word* is an IPv4 or IPv6 address that names a host."""
    try:
        return not ipaddress.ip_address(word).is_unspecified
    except ValueError:
        return False


def trap_host_lines(snmp: CanonicalSNMP, written: Mapping[str, str]) -> list[str]:
    """The ``snmp-server host`` lines of *snmp*'s trap hosts, and a
    comment line for each host that is not written.

    Args:
        snmp: The tree's SNMP block.
        written: Each SNMPv3 user the output writes, by name, with the
            level of the keys it is written with (``auth`` or ``priv``).

    Returns:
        The lines, each comment line beginning ``!``, in the order of the
        hosts.  A host line the same as one written is written once.
    """
    lines: list[str] = []
    taken: set[str] = set()
    sent_to: dict[str, set[str]] = {}
    for host in ticked(snmp.trap_hosts):
        where = f"snmp-server host {host.address}"
        # A comment line that stands for a host sent informs names
        # `inform`, as the host's own line would.
        said = where + (" inform" if host.notification == "inform" else "")
        if not _an_address(host.address):
            lines.append("! " + review_line(said, (
                f"this trap host is not an IP address, which an AOS-CX "
                f"host line names; {_AGAIN}"
            )))
            continue
        if host.v3_user:
            level = written.get(host.v3_user)
            if level is None:
                lines.append(v3_trap_user_not_written("!", said, host.v3_user))
                continue
            if level != host.security_level:
                lines.append("! " + review_line(said, (
                    f"this trap host is sent SNMPv3 notifications as the "
                    f"user {host.v3_user} ({host.security_level}), and "
                    f"AOS-CX sends them at the level of the user's keys, "
                    f"which is {level} as the user is written; {_AGAIN}"
                )))
                continue
            sent = f"trap version v3 user {host.v3_user}"
        else:
            community = snmp.community_of(host)
            if splits(community):
                lines.append("! " + left_out(said, "ArubaOS-CX"))
                continue
            if not community:
                lines.append(no_trap_community("!", said))
                continue
            sent = f"{host.notification} version v2c community {community}"
        line = f"{where} {sent}"
        if line in taken:
            continue
        if len(taken) == MOST:
            lines.append("! " + review_line(said, (
                f"AOS-CX takes at most {MOST} trap and inform receivers, "
                f"and this output writes {MOST} above; not written"
            )))
            continue
        before = sent_to.setdefault(host.address, set())
        if before:
            lines.append(second_host_line_doubted("!", said, "AOS-CX"))
        before.add(sent)
        taken.add(line)
        lines.append(line)
    return lines
