"""RouterOS sends its trap hosts SNMPv3 notifications as the record ``trap-community`` names.

Under ``trap-version=3`` the trap is an "SNMPv3 trap, using the
authentication and encryption of the ``trap-community``", whose name
"works as ... the security name for SNMPv3" (MikroTik, RouterOS manual,
``/snmp`` and ``/snmp/community``).  Where that record is an SNMPv3 user
of the config (``security=authorized`` or ``private``), each
``trap-target`` is read as a host sent notifications as the user at its
level; otherwise a row counts the hosts and never names the record.
``trap-community`` is ``public`` where no line states it.  A user record
that is ``disabled`` is not in force: it is no user, and its hosts are
the row.  The forms are typed by hand, and the renderer's output is read
back.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec

pytestmark = pytest.mark.unit

HOST = "192.0.2.40"
HOST6 = "2001:db8::40"

PRIVATE = (
    "/snmp\nset enabled=yes\n/snmp community\n"
    "add name=fakeV3User security=private authentication-protocol=SHA1 "
    "authentication-password=fakeAuthPass encryption-protocol=AES "
    "encryption-password=fakePrivPass\n"
)
AUTHORIZED = (
    "/snmp\nset enabled=yes\n/snmp community\n"
    "add name=fakeV3User security=authorized authentication-protocol=SHA256 "
    "authentication-password=fakeAuthPass\n"
)

#: Texts whose hosts are read, and what each is read as, typed by hand:
#: ``(address, user, level)``.
READ = [
    (PRIVATE + f"/snmp\nset trap-community=fakeV3User trap-target={HOST} trap-version=3\n",
     [(HOST, "fakeV3User", "priv")]),
    (AUTHORIZED + f"/snmp\nset trap-community=fakeV3User trap-target={HOST} trap-version=3\n",
     [(HOST, "fakeV3User", "auth")]),
    # Two targets, one of them IPv6.
    (PRIVATE + f"/snmp\nset trap-community=fakeV3User trap-target={HOST},{HOST6} "
     "trap-version=3\n",
     [(HOST, "fakeV3User", "priv"), (HOST6, "fakeV3User", "priv")]),
    # The settings in sections of their own, before the record.
    (f"/snmp\nset enabled=yes trap-target={HOST}\n/snmp\nset trap-version=3\n"
     + PRIVATE + "/snmp\nset trap-community=fakeV3User\n",
     [(HOST, "fakeV3User", "priv")]),
    # No trap-community stated: the router's default, public.
    ("/snmp\nset enabled=yes\n/snmp community\n"
     "set [ find default=yes ] name=public security=authorized "
     "authentication-protocol=SHA1 authentication-password=fakeAuthPass\n"
     f"/snmp\nset trap-target={HOST} trap-version=3\n",
     [(HOST, "public", "auth")]),
]

#: Texts whose hosts are a row, typed by hand.
NOT_READ = [
    # The user is disabled, so not in force.
    PRIVATE.replace("security=private", "security=private disabled=yes")
    + f"/snmp\nset trap-community=fakeV3User trap-target={HOST} trap-version=3\n",
    # The record is a community (security=none, the default).
    "/snmp\nset enabled=yes\n/snmp community\nadd name=fakeCommA\n"
    f"/snmp\nset trap-community=fakeCommA trap-target={HOST} trap-version=3\n",
    # No record of that name.
    PRIVATE + f"/snmp\nset trap-community=fakeOther trap-target={HOST} trap-version=3\n",
    # No trap-community stated, and the default public is no user.
    PRIVATE + f"/snmp\nset trap-target={HOST} trap-version=3\n",
]


@pytest.mark.parametrize(("text", "want"), READ)
def test_each_host_is_sent_as_the_user(text: str, want: list) -> None:
    tree = get_codec("mikrotik_routeros").parse(text)
    assert tree.snmp is not None
    assert [
        (h.address, h.v3_user, h.security_level, tree.snmp.community_of(h))
        for h in tree.snmp.trap_hosts
    ] == [(*host, "") for host in want]
    assert not [r for r in tree.dropped_tier3_sections if "trap-version=3" in r]


@pytest.mark.parametrize("text", NOT_READ)
def test_a_record_that_is_no_user_is_a_row(text: str) -> None:
    tree = get_codec("mikrotik_routeros").parse(text)
    assert tree.snmp is not None
    assert tree.snmp.trap_hosts == []
    rows = [r for r in tree.dropped_tier3_sections if r.startswith("/snmp trap-version=3")]
    assert len(rows) == 1, tree.dropped_tier3_sections
    assert "1 trap host(s)" in rows[0]
    assert "fakeCommA" not in rows[0] and "fakeOther" not in rows[0]


@pytest.mark.parametrize("disabled", ["yes", "true"])
def test_a_disabled_user_is_not_in_force(disabled: str) -> None:
    """A v3 user record that is ``disabled`` is not read, and one row
    counts it without naming it (up to 0.8.2 it was read as a user in
    force); a user record that is not disabled is read beside it."""
    text = (
        PRIVATE.replace("security=private", f"security=private disabled={disabled}")
        + "add name=fakeOther security=authorized authentication-password=fakeAuthPass\n"
    )
    tree = get_codec("mikrotik_routeros").parse(text)
    assert tree.snmp is not None
    assert [u.name for u in tree.snmp.v3_users] == ["fakeOther"]
    rows = [r for r in tree.dropped_tier3_sections if "SNMPv3 user(s) disabled" in r]
    assert rows == [
        "/snmp community: 1 SNMPv3 user(s) disabled on the source, so not in "
        "force; not translated",
    ]


@pytest.mark.parametrize(("text", "want"), READ)
def test_the_renderer_writes_what_the_parser_read(text: str, want: list) -> None:
    codec = get_codec("mikrotik_routeros")
    out = codec.render(codec.parse(text))
    back = codec.parse(out)
    assert back.snmp is not None
    assert [(h.address, h.v3_user, h.security_level) for h in back.snmp.trap_hosts] == want
    assert [ln for ln in out.splitlines() if "trap-version=3" in ln], out
