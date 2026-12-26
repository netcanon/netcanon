"""Who may ask SNMP of a source, where the source says it in no form the
tree holds: what is left out for it, and the rows that say so.

The tree holds a community, an SNMPv3 user and a trap host, and every
output answers a community and a user to every host, in the global
table, for as long as its agent runs.  A source may say less: a list of
hosts over all of SNMP, an agent that answers in another VRF only, an
agent that is off.  Written without that, a target answers hosts the
source does not.  So what such a statement limits is left out, whole:
the communities (:class:`.._helpers.Communities`), the SNMPv3 users and
every trap host sent as one of them, since a host line that names a user
is a line that composes the user, and left behind it names one the
output does not have.

A v1/v2c trap host is another matter.  Its community is what the source
SENDS its traps with, and a limit on who may ASK does not touch it: the
host is kept, and an output that would make a community of the string
says so in place of the line (``trap_only_community``).  An agent that
is off, or runs in another VRF, sends nothing where the output would:
its hosts are left out too.

Every row counts, and none names a community, a user or a host.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from typing import TYPE_CHECKING

from ..limits import ticked

if TYPE_CHECKING:
    from ..canonical.intent import CanonicalSNMP

#: Why a community is not read where a list of hosts limits the whole
#: agent, as its row says it.
LISTED_WITH_THE_AGENT = (
    "answered only to the hosts of a list over all of SNMP: the tree has "
    "no form for it, and written without it a community would be open to "
    "every host"
)

#: Why a community is not read where the agent answers in another VRF
#: only, as its row says it.
ANSWERED_IN_ANOTHER_VRF = (
    "answered only in a VRF other than the global table, where the "
    "source's SNMP agent runs: the tree holds no agent's VRF, and every "
    "output answers a community in the global table"
)

#: Why a community is not read where the whole agent answers SNMPv3
#: messages only, as its row says it.
ANSWERED_IN_V3_ONLY = (
    "answered by no one: the source accepts SNMPv3 messages only, and every "
    "output answers a community"
)

#: ``no snmp-server`` and nothing after it.
_NO_SNMP_SERVER_RE = re.compile(
    r"^no[^\S\n]+snmp-server[^\S\n]*$", re.IGNORECASE | re.MULTILINE,
)


def users_left_out(
    snmp: CanonicalSNMP | None, left: Collection[str], head: str, why: str,
) -> list[str]:
    """Take the SNMPv3 users named in *left* out of *snmp*, in place,
    and every trap host sent notifications as one of them.

    Args:
        snmp: The SNMP record the parser made, or ``None``.
        left: The names of the users to leave out.
        head: Where the users are, as the row begins
            (``snmp-server user``).
        why: What limits them, as the row goes on after their number.

    Returns:
        The row that counts them, or none where none is left out.
    """
    if snmp is None or not left:
        return []
    kept = [user for user in ticked(snmp.v3_users) if user.name not in left]
    users = len(snmp.v3_users) - len(kept)
    if not users:
        return []
    snmp.v3_users = kept
    hosts = len(snmp.trap_hosts)
    snmp.trap_hosts = [
        host for host in ticked(snmp.trap_hosts) if host.v3_user not in left
    ]
    lost = hosts - len(snmp.trap_hosts)
    receivers = (
        f"; {lost} trap host(s) sent notifications as one of them are left "
        "out too, and are sent nothing by the output"
    ) if lost else ""
    return [f"{head}: {users} SNMPv3 user(s) {why}{receivers}; not translated"]


def every_user_left_out(snmp: CanonicalSNMP | None, head: str, why: str) -> list[str]:
    """:func:`users_left_out` of every SNMPv3 user of *snmp*."""
    if snmp is None:
        return []
    return users_left_out(snmp, {user.name for user in ticked(snmp.v3_users)}, head, why)


def agent_in_another_vrf(snmp: CanonicalSNMP | None, head: str) -> list[str]:
    """Leave out the users and the trap hosts of an agent that runs only
    in a VRF other than the global table, in place.  Its communities are
    set aside by the parser, for :data:`ANSWERED_IN_ANOTHER_VRF`, and
    their own rows count them.

    Args:
        snmp: The SNMP record the parser made, or ``None``.
        head: The statement that says where the agent runs
            (``snmp-server vrf``), as the row begins.

    Returns:
        The row that counts the hosts and the users, or none where
        there are none.
    """
    if snmp is None or not (snmp.trap_hosts or snmp.v3_users):
        return []
    hosts, users = len(snmp.trap_hosts), len(snmp.v3_users)
    snmp.trap_hosts, snmp.v3_users = [], []
    return [
        f"{head}: {hosts} trap host(s) and {users} SNMPv3 user(s) of an SNMP "
        "agent that runs only in a VRF other than the global table: the tree "
        "holds no agent's VRF, and every output answers a user and sends a "
        "trap in the global table; not translated"
    ]


def agent_off(
    snmp: CanonicalSNMP | None, why: str, advice: str = "", *,
    since: str = ", since the source answers no one and sends nothing",
) -> list[str]:
    """Leave out all an agent states that does not run: the
    communities, the users and the trap hosts of *snmp*, in place.  The
    location and the contact open nothing, and are kept.

    Args:
        snmp: The SNMP record the parser made, its communities read, or
            ``None``.
        why: The statement that switches the agent off, or the one the
            text lacks, as the row begins.
        advice: What a reader can do, where the parser had to infer it.
        since: What the statement means, where the source makes it.

    Returns:
        One row that counts them, or none where there are none.  It
        begins as a row of what the source holds and does not run does
        (``_tier3_detection.is_left_out_row``): a text that is all such
        statements is no translated config.
    """
    if snmp is None or not (snmp.communities or snmp.v3_users or snmp.trap_hosts):
        return []
    left = (
        f"{len(snmp.communities)} community(ies), {len(snmp.v3_users)} SNMPv3 "
        f"user(s) and {len(snmp.trap_hosts)} trap host(s)"
    )
    snmp.communities, snmp.v3_users, snmp.trap_hosts = [], [], []
    return [
        f"disabled: {why}: {left} left out{since}"
        f"{'; ' + advice if advice else ''}; not translated"
    ]


def may_be_off_rows(raw: str, snmp: CanonicalSNMP | None) -> list[str]:
    """The row for a text that holds ``no snmp-server`` on a line of its
    own beside communities or users it states.  The command switches SNMP
    off, and a device then prints none of them: such a text is no
    printout, and which of the two is in force cannot be read from it."""
    if snmp is None or not (snmp.communities or snmp.v3_users):
        return []
    if _NO_SNMP_SERVER_RE.search(raw) is None:
        return []
    return [
        "no snmp-server: SNMP may be switched off on the source, whose text "
        "states communities or users beside this line, and the output "
        "answers them: if it is off, take the SNMP lines out of the output"
    ]


def answered_in_part(snmp: CanonicalSNMP | None, head: str, where: str) -> list[str]:
    """The row for a source that answers SNMP on some of its interfaces
    or addresses only.  The tree holds no such limit, and what it limits
    is translated: a host the source answers there is one the output
    answers too, and which of the target's interfaces are meant is the
    reader's to say.

    Args:
        snmp: The SNMP record the parser made, or ``None``.
        head: The statement, as the row begins
            (``service snmp listen-address``).
        where: Where the source answers (``on ...``, ``at ...``).

    Returns:
        The row, or none where the tree holds no community and no user.
    """
    if snmp is None or not (snmp.communities or snmp.v3_users):
        return []
    return [
        f"{head}: the source answers SNMP {where} only, and the output does "
        "not state it: limit SNMP on the target in the same way, or to the "
        "hosts that may ask; not translated"
    ]


def says_nothing(snmp: CanonicalSNMP | None) -> bool:
    """Whether *snmp* holds nothing any more, so that the tree is given
    none rather than an empty one."""
    return snmp is not None and not (
        snmp.communities or snmp.location or snmp.contact
        or snmp.trap_hosts or snmp.v3_users
    )


def rows_with(rows: list[str], notes: dict[str, str]) -> list[str]:
    """*rows*, each that is a key of *notes* with what the note says
    behind it, in brackets.

    For a statement no reader takes that may limit who may ask SNMP: its
    row is the command's words alone, which say nothing of what it does
    to the communities and the users the output has.
    """
    return [f"{row} ({notes[row]})" if row in notes else row for row in rows]
