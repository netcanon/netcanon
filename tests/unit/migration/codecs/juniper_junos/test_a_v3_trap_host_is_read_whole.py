"""A Junos SNMPv3 trap host is read where every statement that makes it is.

Junos sends a host SNMPv3 notifications through four statements
together (Juniper, "SNMPv3 Traps"; "Access Privileges for an SNMP
Group"): a target address with a tag list and its parameters (the user
and the level), a notify entry of type ``trap`` whose tag is on that
list, and a notify view in the VACM access of the user's group -- with
none, the group sends nothing.  Up to 0.8.1 the parser read none of
these statements (each was a row of ``dropped_tier3_sections``) and the
renderer wrote such a host as a comment line.

Now the parser reads a host (``snmp_notify.V3Notifications``) only
where each statement of it is one it reads and the device sends the
host something; anything else stays a row, in the order of the text,
and a statement that is read is no row.  A notify view is read only
where it is every notification (``oid .1 include`` and nothing else):
a host the tree holds is sent every notification.  A view that sends
fewer restricts the user's group, so that the user is left out, and the
host sent as it with it
(``tests/unit/migration/test_a_v3_user_in_a_restricted_group.py``).

Every form below is typed by hand, with what it states.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.juniper_junos import snmp_notify
from netcanon.migration.codecs.registry import get_codec

pytestmark = pytest.mark.unit

HOST = "192.0.2.40"

#: A user in a group, and a host sent notifications as that user, in
#: names the renderer does not write.
TEXT = "\n".join([
    "set system host-name r1",
    "set snmp v3 usm local-engine user fakeV3User authentication-sha "
    "authentication-password fakeAuthPass",
    "set snmp v3 usm local-engine user fakeV3User privacy-aes128 "
    "privacy-password fakePrivPass",
    "set snmp v3 vacm security-to-group security-model usm "
    "security-name fakeV3User group fakeGroup",
    f"set snmp v3 target-address nms1 address {HOST}",
    'set snmp v3 target-address nms1 tag-list "other t1"',
    "set snmp v3 target-address nms1 target-parameters p1",
    "set snmp v3 target-parameters p1 parameters message-processing-model v3",
    "set snmp v3 target-parameters p1 parameters security-model usm",
    "set snmp v3 target-parameters p1 parameters security-level authentication",
    "set snmp v3 target-parameters p1 parameters security-name fakeV3User",
    "set snmp v3 notify n1 type trap",
    "set snmp v3 notify n1 tag t1",
    "set snmp v3 vacm access group fakeGroup default-context-prefix "
    "security-model usm security-level authentication notify-view v1",
    "set snmp view v1 oid .1 include",
]) + "\n"

#: The rows the five kinds of statement are named by.
ROWS = (
    "set snmp v3 target-address",
    "set snmp v3 target-parameters",
    "set snmp v3 notify",
    "set snmp v3 vacm access",
    "set snmp view",
)

#: The host :data:`TEXT` makes: address, user, level.
READ = [(HOST, "fakeV3User", "auth")]


def _read(text: str) -> tuple[list[tuple[str, str, str]], list[str]]:
    """The v3 trap hosts *text* makes, and its rows of the five kinds,
    in order."""
    tree = get_codec("juniper_junos").parse(text)
    hosts = [
        (h.address, h.v3_user, h.security_level)
        for h in (tree.snmp.trap_hosts if tree.snmp else [])
    ]
    return hosts, [row for row in tree.dropped_tier3_sections if row in ROWS]


def test_a_host_is_read_and_no_statement_of_it_is_a_row() -> None:
    assert _read(TEXT) == (READ, [])


def test_the_brace_form_is_read_the_same() -> None:
    text = """system {
    host-name r1;
}
snmp {
    view v1 {
        oid .1 include;
    }
    v3 {
        usm {
            local-engine {
                user fakeV3User {
                    authentication-sha {
                        authentication-password fakeAuthPass;
                    }
                }
            }
        }
        vacm {
            security-to-group {
                security-model usm {
                    security-name fakeV3User {
                        group fakeGroup;
                    }
                }
            }
            access {
                group fakeGroup {
                    default-context-prefix {
                        security-model usm {
                            security-level authentication {
                                notify-view v1;
                            }
                        }
                    }
                }
            }
        }
        target-address nms1 {
            address 192.0.2.40;
            tag-list "other t1";
            target-parameters p1;
        }
        target-parameters p1 {
            parameters {
                message-processing-model v3;
                security-model usm;
                security-level authentication;
                security-name fakeV3User;
            }
        }
        notify n1 {
            type trap;
            tag t1;
        }
    }
}
"""
    assert _read(text) == (READ, [])


#: Each edit of :data:`TEXT` after which the device sends the host
#: nothing, or sends it what the tree does not hold, typed by hand.  An
#: edit is ``(old, new)`` on the text.  No host is read, so every
#: statement of the five kinds stays a row -- the notify view of every
#: notification too, which no host read is sent.
NOT_READ = {
    "an inform, not a trap": ("notify n1 type trap", "notify n1 type inform"),
    "a port that is not 162": (
        "target-address nms1 target-parameters p1",
        "target-address nms1 target-parameters p1\n"
        "set snmp v3 target-address nms1 port 1162",
    ),
    "a routing instance": (
        "target-address nms1 target-parameters p1",
        "target-address nms1 target-parameters p1\n"
        "set snmp v3 target-address nms1 routing-instance mgmt",
    ),
    "a notify filter": (
        "parameters security-name fakeV3User",
        "parameters security-name fakeV3User\n"
        "set snmp v3 target-parameters p1 notify-filter f1",
    ),
    "a v2c message model": ("message-processing-model v3", "message-processing-model v2c"),
    "a tag no trap entry has": ('tag-list "other t1"', 'tag-list "other"'),
    "a user in no group": (
        "set snmp v3 vacm security-to-group security-model usm "
        "security-name fakeV3User group fakeGroup\n",
        "",
    ),
    "a group with no notify view": ("notify-view v1", "read-view v1"),
    "a notify view of a level stronger than the host's": (
        "security-model usm security-level authentication notify-view v1",
        "security-model usm security-level privacy notify-view v1",
    ),
    "a notify view that is never defined": ("notify-view v1", "notify-view v2"),
    "a notify view that only excludes": ("oid .1 include", "oid .1 exclude"),
}


@pytest.mark.parametrize("case", sorted(NOT_READ))
def test_a_host_the_device_sends_nothing_the_tree_holds_is_rows(case: str) -> None:
    old, new = NOT_READ[case]
    assert old in TEXT
    assert _read(TEXT.replace(old, new, 1)) == ([], list(ROWS))


#: Each edit after which the host is still read, and the rows that are
#: then left, typed by hand.  An access entry's level is the WEAKEST a
#: message may have (RFC 3415, ``vacmAccessSecurityLevel``), and a
#: model of ``any`` takes USM.  An access entry no host read here is
#: sent by (a stronger level than any host's, another security model)
#: is a row beside the host.
READ_STILL = {
    "a notify view of a weaker level": (
        ("security-model usm security-level authentication notify-view v1",
         "security-model usm security-level none notify-view v1"),
        [],
    ),
    "a notify view of any model": (
        ("default-context-prefix security-model usm", "default-context-prefix security-model any"),
        [],
    ),
    "a second notify view of a stronger level": (
        ("set snmp view v1", "set snmp v3 vacm access group fakeGroup default-context-prefix "
         "security-model usm security-level privacy notify-view v1\nset snmp view v1"),
        ["set snmp v3 vacm access"],
    ),
    "a second notify view of another model": (
        ("set snmp view v1", "set snmp v3 vacm access group fakeGroup default-context-prefix "
         "security-model v2c security-level none notify-view v1\nset snmp view v1"),
        ["set snmp v3 vacm access"],
    ),
    "the port the device sends to anyway": (
        ("target-address nms1 target-parameters p1",
         "target-address nms1 target-parameters p1\n"
         "set snmp v3 target-address nms1 port 162"),
        [],
    ),
    "a tag list of one tag": (
        ('tag-list "other t1"', "tag-list t1"),
        [],
    ),
}


@pytest.mark.parametrize("case", sorted(READ_STILL))
def test_a_host_sent_something_is_read(case: str) -> None:
    (old, new), rows = READ_STILL[case]
    assert old in TEXT
    assert _read(TEXT.replace(old, new, 1)) == (READ, rows)


def test_a_view_of_some_notifications_leaves_the_user_out() -> None:
    """A group whose notify view is some notifications (``snmpTraps``)
    restricts its users, as a group that reads one subtree does: the
    user is left out, and the host sent as it with it, in one row that
    counts both.  Up to the change that read a group's views, the host
    was read and the view a row beside it, and every target sent the
    host every notification.  The host's own statements were read and
    are no row; the view and its access entry, which nothing in the
    tree holds, are."""
    text = TEXT.replace("oid .1 include", "oid 1.3.6.1.6.3.1.1.5 include", 1)
    tree = get_codec("juniper_junos").parse(text)
    assert tree.snmp is not None
    assert (tree.snmp.v3_users, tree.snmp.trap_hosts) == ([], [])
    assert _read(text) == ([], ["set snmp v3 vacm access", "set snmp view"])
    left = [row for row in tree.dropped_tier3_sections if "restricted" in row]
    assert len(left) == 1
    assert left[0].startswith("snmp v3 usm local-engine user: 1 SNMPv3 user(s) restricted")
    assert "and 1 trap host(s)" in left[0]
    assert "fakeV3User" not in left[0]


def test_two_addresses_by_one_set_of_parameters_are_two_hosts() -> None:
    text = TEXT + "\n".join([
        "set snmp v3 target-address nms2 address 192.0.2.41",
        "set snmp v3 target-address nms2 tag-list t1",
        "set snmp v3 target-address nms2 target-parameters p1",
    ]) + "\n"
    assert _read(text) == ([*READ, ("192.0.2.41", "fakeV3User", "auth")], [])


def test_one_host_written_twice_is_one_host() -> None:
    text = TEXT + "\n".join([
        f"set snmp v3 target-address nms2 address {HOST}",
        "set snmp v3 target-address nms2 tag-list t1",
        "set snmp v3 target-address nms2 target-parameters p1",
    ]) + "\n"
    assert _read(text) == (READ, [])


def test_a_host_not_read_beside_one_read_keeps_its_rows() -> None:
    """The statements of the host that is read are no row; those of the
    one that is not are, each kind once, at the line it is first met."""
    text = TEXT + "\n".join([
        "set snmp v3 target-address nms2 address 192.0.2.41",
        "set snmp v3 target-address nms2 tag-list t2",
        "set snmp v3 target-address nms2 target-parameters p1",
        "set snmp v3 notify n2 type inform",
        "set snmp v3 notify n2 tag t2",
    ]) + "\n"
    assert _read(text) == (READ, ["set snmp v3 target-address", "set snmp v3 notify"])


def test_rows_keep_the_order_of_the_text() -> None:
    """A view met before the rest is the first row."""
    text = TEXT.replace("set snmp view v1 oid .1 include\n", "").replace(
        "set system host-name r1\n",
        "set system host-name r1\nset snmp view v1 oid .1 include\n",
    ).replace("notify n1 type trap", "notify n1 type inform")
    hosts, rows = _read(text)
    assert hosts == []
    assert rows == [
        "set snmp view", "set snmp v3 target-address", "set snmp v3 target-parameters",
        "set snmp v3 notify", "set snmp v3 vacm access",
    ]


def test_what_the_renderer_writes_is_read_back() -> None:
    junos = get_codec("juniper_junos")
    out = junos.render(junos.parse(TEXT))
    assert _read(out) == (READ, [])


# ---------------------------------------------------------------------------
# The check, handed what it is for
# ---------------------------------------------------------------------------


def test_a_reader_that_reads_nothing_is_seen(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the reader making no host and reading no statement, as up to
    0.8.1, every statement is a row and the first test fails."""
    monkeypatch.setattr(snmp_notify.V3Notifications, "resolve", lambda self, snmp: set())
    assert _read(TEXT) == ([], list(ROWS))
