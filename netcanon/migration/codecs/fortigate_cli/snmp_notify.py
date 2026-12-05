"""The hosts a FortiOS SNMPv3 user sends its notifications to: ``notify-hosts``.

FortiOS has no trap host of its own for SNMPv3.  A user entry of
``config system snmp user`` names the managers it sends notifications
(traps) to, ``set notify-hosts`` (IPv4) and ``set notify-hosts6``
(IPv6), and sends them at the user's own ``security-level``, from port
``trap-lport`` to port ``trap-rport`` (each 162 by default), while
``trap-status`` is ``enable`` (the default) and the user's ``status``
is too (Fortinet, FortiOS CLI reference, ``config system snmp user``).
Fortinet's own Ansible collection, generated from the FortiOS schema,
types ``notify_hosts`` as a list (``fortios_system_snmp_user``), so a
user's hosts are one line, separated by spaces.

The tree holds such a host as an address, a user and a level
(``CanonicalSNMPTrapHost``).  So a ``notify-hosts`` address is read as a
host only where the user sends it traps to port 162 at a level the tree
has: any other is counted in a row (:func:`rows`), and no host.  An IPv6
host is a row too: the codec writes none, as it writes no IPv6 host of a
community.  The renderer writes a host on its user's entry only where
the host is sent at the level the user is written at, and its address
is IPv4 (:func:`notify_line`); each other host is a review line.

Up to 0.8.1 the parser read no ``notify-hosts`` and gave no row for one,
so such a host was in no output with nothing said; and as a target each
such host was a ``# ... -- review:`` comment.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable

from ..._said import review_line
from ...canonical.intent import CanonicalSNMPTrapHost
from ...limits import ticked

#: A ``security-level`` as the tree's level of a host sent at it.
_LEVEL = {"no-auth-no-priv": "noauth", "auth-no-priv": "auth", "auth-priv": "priv"}

#: The ``security-level`` FortiOS writes for each level of the tree.
LEVEL_WRITTEN = {level: word for word, level in _LEVEL.items()}


def _first(settings: dict[str, list[str]], key: str, default: str) -> str:
    """The first word of the setting *key*, lower case, or *default*
    where the entry does not print it (``show`` leaves a default out)."""
    words = settings.get(key) or [default]
    return words[0].lower()


def _ipv4(word: str) -> bool:
    """Whether *word* is an IPv4 address a host can have."""
    try:
        address = ipaddress.IPv4Address(word)
    except ValueError:
        return False
    return not address.is_unspecified


def read_notify_hosts(
    user: str, settings: dict[str, list[str]],
) -> tuple[list[CanonicalSNMPTrapHost], int, int]:
    """The hosts the user entry *user* whose settings are *settings*
    sends notifications to.

    Returns:
        ``(hosts, unread, v6)``: a host for each ``notify-hosts``
        address the user sends traps to on port 162 at a level the tree
        has, once each, in the order printed; how many addresses are not
        read so; and how many ``notify-hosts6`` addresses there are.
    """
    words = [
        word for value in ticked(settings.get("notify-hosts") or [])
        for word in value.split()
    ]
    v6 = sum(len(value.split()) for value in ticked(settings.get("notify-hosts6") or []))
    level = _LEVEL.get(_first(settings, "security-level", "no-auth-no-priv"))
    sends = (
        level is not None
        and _first(settings, "status", "enable") == "enable"
        and _first(settings, "trap-status", "enable") == "enable"
        and _first(settings, "trap-rport", "162") == "162"
    )
    hosts: list[CanonicalSNMPTrapHost] = []
    taken: set[str] = set()
    unread = 0
    for word in ticked(words):
        if not sends or not _ipv4(word):
            unread += 1
            continue
        if word in taken:
            continue
        taken.add(word)
        hosts.append(CanonicalSNMPTrapHost(
            address=word, v3_user=user, security_level=level or "",
        ))
    return hosts, unread, v6


def rows(unread: int, v6: int) -> list[str]:
    """The rows of the parse for the ``notify-hosts`` addresses that are
    not read (:func:`read_notify_hosts`)."""
    out: list[str] = []
    if unread:
        out.append(
            f"config system snmp user / notify-hosts: {unread} host(s) of a "
            "user that is disabled, sends no traps, or sends them to a port "
            "other than 162, or that are not an IPv4 address; not translated"
        )
    if v6:
        out.append(
            f"config system snmp user / notify-hosts6: {v6} IPv6 host(s) "
            "sent SNMPv3 notifications; not translated"
        )
    return out


def notify_line(
    user: str, level: str, hosts: Iterable[CanonicalSNMPTrapHost],
) -> tuple[str, list[str]]:
    """The ``set notify-hosts`` line of the user *user*, written at
    *level*, for *hosts* (the hosts sent SNMPv3 notifications as it),
    and the review lines of those it does not hold.

    FortiOS sends a user's notifications at the user's own level, and
    this codec writes an IPv4 host only (``notify-hosts``), so a host
    sent at another level, or whose address is not IPv4, is a review
    line.  An address twice is written once: it is one host.

    Returns:
        ``(line, said)``: the line, indented for the user's entry, or
        ``""`` where no host is written; and the review lines, without
        a comment marker.
    """
    written: list[str] = []
    taken: set[str] = set()
    said: list[str] = []
    for host in ticked(hosts):
        where = f"snmp user {user} notify-hosts {host.address}"
        if not _ipv4(host.address):
            said.append(review_line(where, (
                f"this trap host, sent SNMPv3 notifications as the user "
                f"{user}, is not an IPv4 address, and this codec writes a "
                f"FortiOS notify host by its IPv4 address only; not written: "
                f"add it to the user's notify-hosts (or notify-hosts6) on "
                f"the device"
            )))
        elif host.security_level != level:
            said.append(review_line(where, (
                f"this trap host is sent SNMPv3 notifications as the user "
                f"{user} at {host.security_level or 'no level'}, and FortiOS "
                f"sends a user's notifications at the user's own security "
                f"level ({LEVEL_WRITTEN.get(level, level)}); not written: "
                f"re-create it on the device"
            )))
        elif host.address not in taken:
            taken.add(host.address)
            written.append(host.address)
    line = f"        set notify-hosts {' '.join(written)}" if written else ""
    return line, said
