"""The login servers of a config that its translation does not have.

A RADIUS, TACACS+ or LDAP server decides who can log in to a device.  A
statement of one that no parser reads, or that the tree has no place for,
had a row of ``dropped_tier3_sections`` like any section nobody translates,
and a row is not a status: the job said ``completed`` over an output that
asks nobody.

:func:`login_servers_row` reads the rows of a finished parse for those
statements and adds one that holds the job.  The rows themselves stay as
they are.  A server the output does have gives no such row: the parsers make
one only for what they do not read.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable

from ._tier3_detection import holds_the_job, row_that_holds_the_job

#: The rows, whole, that stand for a login server.  A parser that words its
#: row otherwise takes it out of this table without a sound, so each is
#: made by a parse of a typed config in
#: ``test_a_login_server_not_in_the_output.py``.
#:
#: Not here, each on purpose: ``config user saml``, a log-in through a web
#: page of the identity provider, which is no server a switch can ask;
#: OPNsense's ``local``, ``totp`` and ``voucher``, which are kept on the
#: firewall; and a line that sets a key or a time-out for every server
#: (``tacacs-server key``), which names none.
LOGIN_SERVER_ROWS: frozenset[str] = frozenset({
    # AOS-CX, AOS-S, EOS, IOS XR, IOS-XE CLI, NX-OS, OS10.  From EOS, AOS-S
    # and IOS-XE CLI ``radius-server host`` is a line their reader does not
    # take: a server named by an IPv6 address or a host name.
    "radius-server host",
    "tacacs-server host",
    "tacacs server",
    # Junos
    "set access radius-server",
    "set system radius-server",
    "set system tacplus-server",
    # FortiOS
    "config user ldap",
    "config user tacacs+",
    # OPNsense
    "<system><authserver>: a server of type ldap, not translated",
    "<system><authserver>: a server of type ldap-totp, not translated",
    # VyOS
    "system login radius server",
    "system login tacacs server",
})

#: How the rows begin that a parser words by what the config holds: the
#: groups of servers (:mod:`.codecs._server_groups`), and the IOS-XE servers
#: that state no IPv4 address (``radius_groups.rows_of_servers_not_read``).
LOGIN_ROW_HEADS: tuple[str, ...] = (
    "aaa group server radius",
    "aaa group server tacacs+",
    "aaa server-group radius",
    "radius server",
)


def _statement(row: str) -> str:
    """What *row* says is not in the output, or ``""`` where it stands for
    no login server, or holds the job by itself."""
    if holds_the_job(row):
        return ""
    if row in LOGIN_SERVER_ROWS:
        return row.partition(", not translated")[0]
    head = row.partition(": ")[0]
    return head if head != row and head in LOGIN_ROW_HEADS else ""


def login_servers_row(rows: Iterable[str], of_no_server: Collection[str] = ()) -> list[str]:
    """The one row that holds the job for the login servers *rows* stand for,
    or none.

    Args:
        rows: The rows of the job so far.  One that holds the job already
            says its own server, and is not said again.
        of_no_server: The rows among them whose section is in the text and
            defines no server (FortiOS prints an empty ``config user ldap``).

    Returns:
        A list of one row, or an empty one.
    """
    lost = dict.fromkeys(
        said for row in rows if row not in of_no_server and (said := _statement(row))
    )
    if not lost:
        return []
    return [row_that_holds_the_job(
        f"login servers: the output does not have every server that says who can log in "
        f"(`{'`, `'.join(lost)}`); set them up by hand"
    )]
