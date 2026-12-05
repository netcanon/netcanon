"""The trap hosts RouterOS sends SNMPv3 notifications, as a renderer writes them.

RouterOS has one set of trap settings, in ``/snmp``: ``trap-target`` lists
the collectors, every one of them sent the one ``trap-version``, as the one
record ``trap-community`` names.  Under ``trap-version=3`` the trap is
"SNMPv3 trap, using the authentication and encryption of the
``trap-community``", whose name "works as ... the security name for SNMPv3"
(MikroTik, RouterOS manual, ``/snmp`` and ``/snmp/community``).  So a host
another platform sends SNMPv3 notifications as a user is written where
every trap host of the tree is one: the hosts of one user, whom the output
writes as a record of that name, at the record's own level, each an IP
address.  Any other host is a comment line with ``review:`` naming the host
and the user, and the job is ``partial``.  Up to 0.8.1 every such host was
that comment.

A record of no authentication is written ``security=none``, a community,
which the parser does not read back as a user: a host sent at ``noauth``
is said, not written.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable

from ..._said import review_line
from ...canonical.intent import CanonicalSNMPTrapHost
from ...limits import ticked
from .._helpers import v3_trap_user_not_written

_AGAIN = "not written: re-create it on the device"


def _an_address(word: str) -> bool:
    """Whether *word* is an IPv4 or IPv6 address that names a host."""
    try:
        return not ipaddress.ip_address(word).is_unspecified
    except ValueError:
        return False


def v3_trap_targets(
    hosts: Iterable[CanonicalSNMPTrapHost],
    others: bool,
    written: dict[str, str],
) -> tuple[str, list[str], list[str]]:
    """The user RouterOS sends the SNMPv3 trap hosts as, their addresses,
    and a comment line for each host that is not written.

    Args:
        hosts: The tree's trap hosts sent SNMPv3 notifications.
        others: Whether the tree has trap hosts sent v1 / v2c traps,
            which the output's one ``trap-version`` is left to.
        written: Each user the output writes as a record, by name, with
            the record's level (``auth`` or ``priv``).

    Returns:
        ``(user, addresses, said)``: the user (``""`` where no host is
        written), each address once in the order of the hosts, and the
        comment lines, each beginning ``#``.
    """
    user = ""
    addresses: list[str] = []
    taken: set[str] = set()
    said: list[str] = []
    for host in ticked(hosts):
        where = f"/snmp trap-target {host.address}"
        sent = (
            f"this trap host is sent SNMPv3 notifications as the user "
            f"{host.v3_user} ({host.security_level})"
        )
        if others:
            said.append("# " + review_line(where, (
                f"{sent}, and RouterOS sends every trap target one "
                f"trap-version, which this output leaves to the v1 / v2c "
                f"trap hosts; {_AGAIN}"
            )))
        elif host.v3_user not in written:
            said.append(v3_trap_user_not_written("#", where, host.v3_user))
        elif written[host.v3_user] != host.security_level:
            said.append("# " + review_line(where, (
                f"{sent}, and RouterOS sends a trap at the security of the "
                f"record trap-community names, which is written at "
                f"{written[host.v3_user]}; {_AGAIN}"
            )))
        elif not _an_address(host.address):
            said.append("# " + review_line(where, (
                f"{sent}, and is not an IP address, which RouterOS takes "
                f"for a trap target; {_AGAIN}"
            )))
        elif user and host.v3_user != user:
            said.append("# " + review_line(where, (
                f"{sent}, and RouterOS sends every trap target as the one "
                f"record trap-community names, which is {user} here; "
                f"{_AGAIN}"
            )))
        else:
            user = host.v3_user
            if host.address not in taken:
                taken.add(host.address)
                addresses.append(host.address)
    return user, addresses, said
