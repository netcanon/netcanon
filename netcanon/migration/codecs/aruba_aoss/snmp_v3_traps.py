"""The hosts AOS-S sends SNMPv3 notifications, as a renderer writes them.

A host is three lines, each naming the next (HP ProCurve Management and
Configuration Guide, "Configuring SNMPv3 notification"; Aruba 2530
Management and Configuration Guide, "Configuring SNMPv3 notifications
(CLI)"): a ``snmpv3 notify`` entry whose tag selects the host, a
``snmpv3 targetaddress`` naming the host's address, the tag and its
parameters, and ``snmpv3 params`` naming the user and the level.  The
output writes one notify entry, ``v3-traps``, of the type a notify
entry has where none is named (trap), and for each host a target
address and parameters ``v3-trap-<n>``, after the users, in the order a
switch prints them.  The guides print ``msg-processing`` in the syntax
and a switch's printout ``message-processing``, which is written.

A host is written beside a user the output writes, at a level the
user's protocols allow (``auth`` needs an authentication protocol,
``priv`` a privacy protocol as well), and at an IPv4 address, the form
this codec writes and its parser reads.  Any other host is a comment
line with ``review:`` naming the host and the user, and the job is
``partial``.  Up to 0.8.2 every such host was that comment.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable, Mapping

from ..._said import review_line
from ...canonical.intent import CanonicalSNMPTrapHost, CanonicalSNMPv3User
from ...limits import ticked
from .._helpers import v3_trap_user_not_written

_AGAIN = "not written: re-create it on the device"

#: The name of the notify entry and of its tag.
TAG = "v3-traps"


def _an_ipv4_address(word: str) -> bool:
    """Whether *word* is an IPv4 address that names a host."""
    try:
        return not ipaddress.IPv4Address(word).is_unspecified
    except ValueError:
        return False


def _lacks(level: str, user: CanonicalSNMPv3User) -> str:
    """The protocol *user* is written without that *level* needs, or
    ``""``."""
    if level in ("auth", "priv") and not user.auth_protocol:
        return "an authentication protocol"
    if level == "priv" and not user.priv_protocol:
        return "a privacy protocol"
    return ""


def v3_trap_lines(
    hosts: Iterable[CanonicalSNMPTrapHost],
    written: Mapping[str, CanonicalSNMPv3User],
) -> list[str]:
    """The lines AOS-S is written for the trap hosts sent SNMPv3
    notifications, and a comment line for each host that is not
    written.

    Args:
        hosts: The tree's trap hosts sent SNMPv3 notifications.
        written: Each user the output writes, by name.

    Returns:
        The notify entry ahead of the first host written, each host's
        target address and parameters, and the comment lines, each
        beginning ``;``: in the order of the hosts.  A host the same as
        one written (its address, user and level) is written once.
    """
    lines: list[str] = []
    taken: set[tuple[str, str, str]] = set()
    for host in ticked(hosts):
        where = f"snmpv3 targetaddress {host.address}"
        sent = (
            f"this trap host is sent SNMPv3 notifications as the user "
            f"{host.v3_user} ({host.security_level})"
        )
        user = written.get(host.v3_user)
        if user is None:
            lines.append(v3_trap_user_not_written(";", where, host.v3_user))
            continue
        lacked = _lacks(host.security_level, user)
        if lacked:
            lines.append("; " + review_line(where, (
                f"{sent}, and the user is written without {lacked}, "
                f"which that level needs; {_AGAIN}"
            )))
            continue
        if not _an_ipv4_address(host.address):
            lines.append("; " + review_line(where, (
                f"{sent}, and is not an IPv4 address, which this codec "
                f"writes for a target address; {_AGAIN}"
            )))
            continue
        key = (host.address, host.v3_user, host.security_level)
        if key in taken:
            continue
        taken.add(key)
        if len(taken) == 1:
            lines.append(f'snmpv3 notify "{TAG}" tagvalue "{TAG}"')
        name = f"v3-trap-{len(taken)}"
        lines.append(
            f'snmpv3 targetaddress "{name}" params "{name}" {host.address} '
            f'taglist "{TAG}"'
        )
        lines.append(
            f'snmpv3 params "{name}" user "{host.v3_user}" sec-model ver3 '
            f"message-processing ver3 {host.security_level}"
        )
    return lines
