"""A VyOS SNMPv3 trap target is read where it states only what its host and user hold.

VyOS sends a host SNMPv3 notifications through ``service snmp v3
trap-target <address>`` (VyOS documentation, "SNMP"): the security name
it is sent as (``user``), an authentication key and a privacy key of its
own -- each of which the commit requires, in exactly one of
``plaintext-password`` and ``encrypted-password`` -- and ``type``, whose
default is ``inform``, ``port`` (162) and ``protocol`` (UDP).  Up to
0.8.1 the parser read no ``v3 trap-target`` and gave no row for one:
such a target was left out of every output with nothing said.

The tree holds a host as an address, a user and a level, and the keys on
the user.  So the parser reads a trap target as a host
(``snmp_targets.V3TrapTargets``) only where it states nothing else:
``type trap``, port 162 and UDP, a user the config declares, and on each
side the user's protocol and the user's key in the user's leaf.  Any
other trap target is the row ``service snmp v3 trap-target``, and no
host.

Every form below is typed by hand, with what it states.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.migration.codecs.vyos import snmp_targets

pytestmark = pytest.mark.unit

HOST = "192.0.2.40"
ROW = "service snmp v3 trap-target"

#: A user, and a host sent traps as that user with the user's keys.
USER = [
    "set service snmp v3 user fakeV3User group fakeGroup",
    "set service snmp v3 user fakeV3User auth plaintext-password fakeAuthPass",
    "set service snmp v3 user fakeV3User auth type sha",
    "set service snmp v3 user fakeV3User privacy plaintext-password fakePrivPass",
    "set service snmp v3 user fakeV3User privacy type aes",
]
TARGET = [
    f"set service snmp v3 trap-target {HOST} auth plaintext-password fakeAuthPass",
    f"set service snmp v3 trap-target {HOST} auth type sha",
    f"set service snmp v3 trap-target {HOST} privacy plaintext-password fakePrivPass",
    f"set service snmp v3 trap-target {HOST} privacy type aes",
    f"set service snmp v3 trap-target {HOST} type trap",
    f"set service snmp v3 trap-target {HOST} user fakeV3User",
]
TEXT = "\n".join(["set system host-name r1", *USER, *TARGET]) + "\n"

#: The same config as VyOS prints it.
BRACE = f"""\
service {{
    snmp {{
        v3 {{
            trap-target {HOST} {{
                auth {{
                    plaintext-password fakeAuthPass
                    type sha
                }}
                privacy {{
                    plaintext-password fakePrivPass
                    type aes
                }}
                type trap
                user fakeV3User
            }}
            user fakeV3User {{
                auth {{
                    plaintext-password fakeAuthPass
                    type sha
                }}
                group fakeGroup
                privacy {{
                    plaintext-password fakePrivPass
                    type aes
                }}
            }}
        }}
    }}
}}
system {{
    host-name r1
}}
"""

#: What the text states: one host, sent traps as the user, with both keys.
READ = [(HOST, "fakeV3User", "priv")]


def _read(text: str) -> tuple[list[tuple[str, str, str]], bool]:
    """The v3 hosts *text* gives, and whether it has the row."""
    tree = get_codec("vyos").parse(text)
    hosts = [
        (h.address, h.v3_user, h.security_level)
        for h in (tree.snmp.trap_hosts if tree.snmp else [])
        if h.v3_user
    ]
    return hosts, ROW in tree.dropped_tier3_sections


def _edit(drop: str = "", add: str = "") -> str:
    """:data:`TEXT` without the target's line that ends with *drop*, and
    with the target's statement *add*."""
    lines = [ln for ln in TEXT.splitlines() if not (drop and ln.endswith(drop))]
    if add:
        lines.append(f"set service snmp v3 trap-target {HOST} {add}")
    return "\n".join(lines) + "\n"


def test_a_host_is_read_and_is_no_row() -> None:
    assert _read(TEXT) == (READ, False)


def test_the_brace_form_is_read_the_same() -> None:
    assert _read(BRACE) == (READ, False)


def test_the_user_is_read_once_and_whole() -> None:
    """The target's ``user`` and keys make no user of their own, and
    change none."""
    tree = get_codec("vyos").parse(TEXT)
    assert tree.snmp is not None
    assert [
        (u.name, u.group, u.auth_protocol, u.auth_passphrase, u.priv_protocol,
         u.priv_passphrase)
        for u in tree.snmp.v3_users
    ] == [("fakeV3User", "fakeGroup", "sha", "fakeAuthPass", "aes", "fakePrivPass")]


#: Trap targets that state something the tree does not hold, each an
#: edit of :data:`TEXT`: none is a host, and each is the row.
NOT_READ = {
    "no type (the default is inform)": _edit(drop=" type trap"),
    "an inform": _edit(drop=" type trap", add="type inform"),
    "another port": _edit(add="port 10162"),
    "over TCP": _edit(add="protocol tcp"),
    "a user the config does not declare": _edit(
        drop=" user fakeV3User", add="user fakeOther",
    ),
    "no user": _edit(drop=" user fakeV3User"),
    "an authentication key that is not the user's": _edit(
        drop=" auth plaintext-password fakeAuthPass", add="auth plaintext-password fakeOther1",
    ),
    "the user's key in the other leaf": _edit(
        drop=" auth plaintext-password fakeAuthPass", add="auth encrypted-password fakeAuthPass",
    ),
    "both leaves of a side (VyOS takes one)": _edit(add="auth encrypted-password 0abc"),
    "another authentication protocol": _edit(drop=" auth type sha", add="auth type md5"),
    "no authentication protocol (the default is md5)": _edit(drop=" auth type sha"),
    "a privacy key that is not the user's": _edit(
        drop=" privacy plaintext-password fakePrivPass",
        add="privacy plaintext-password fakeOther2",
    ),
    "no privacy key": _edit(drop=" privacy plaintext-password fakePrivPass"),
    "another privacy protocol": _edit(drop=" privacy type aes", add="privacy type des"),
    "a statement the reader does not read": _edit(add="fake-leaf x"),
    "a node the reader does not read": _edit(add="fake-node x fake-leaf y"),
    "nothing under the target": "\n".join([
        "set system host-name r1", *USER, f"set service snmp v3 trap-target {HOST}",
    ]) + "\n",
}


@pytest.mark.parametrize("case", sorted(NOT_READ))
def test_a_target_that_states_more_than_the_tree_holds_is_the_row(case: str) -> None:
    assert _read(NOT_READ[case]) == ([], True)


#: Trap targets still read: what they state beside the host is what it
#: states by default, or its user holds.
READ_STILL = {
    "port 162 stated": _edit(add="port 162"),
    "UDP stated": _edit(add="protocol udp"),
    "keys VyOS derived, the user's and the target's the same": "\n".join([
        "set system host-name r1",
        *(ln.replace("plaintext-password", "encrypted-password") for ln in USER),
        *(ln.replace("plaintext-password", "encrypted-password") for ln in TARGET),
    ]) + "\n",
}


@pytest.mark.parametrize("case", sorted(READ_STILL))
def test_a_target_that_states_what_the_tree_holds_is_read(case: str) -> None:
    assert _read(READ_STILL[case]) == (READ, False)


def test_a_statement_deeper_than_any_read_is_the_row() -> None:
    """Nodes nested in ``auth`` deeper than the reader reads (which it
    does not walk) keep the target a row."""
    deep = BRACE.replace(
        "                    type sha\n                }}\n                privacy".replace("}}", "}"),
        "                    type sha\n"
        "                    fake-a {\n"
        "                        fake-b {\n"
        "                            fake-c x\n"
        "                        }\n"
        "                    }\n"
        "                }\n"
        "                privacy",
        1,
    )
    assert deep != BRACE
    assert _read(deep) == ([], True)


def test_a_target_not_read_beside_one_read_is_the_row() -> None:
    text = TEXT + "set service snmp v3 trap-target 192.0.2.41 type inform\n"
    assert _read(text) == (READ, True)


def test_a_v2c_target_and_a_v3_target_of_one_address_are_two_hosts() -> None:
    text = TEXT + (
        "set service snmp community fakeCommA authorization ro\n"
        f"set service snmp trap-target {HOST} community fakeCommA\n"
    )
    snmp = get_codec("vyos").parse(text).snmp
    assert snmp is not None
    assert [(h.address, snmp.community_of(h), h.v3_user) for h in snmp.trap_hosts] == [
        (HOST, "fakeCommA", ""), (HOST, "", "fakeV3User"),
    ]


def test_what_the_renderer_writes_is_read_back() -> None:
    out = get_codec("vyos").render(get_codec("vyos").parse(TEXT))
    assert _read(out) == (READ, False)


def test_a_reader_that_reads_nothing_is_seen(monkeypatch: pytest.MonkeyPatch) -> None:
    """The check above, handed a reader that reads no target, fails."""
    monkeypatch.setattr(
        snmp_targets.V3TrapTargets, "resolve", lambda self, users: ([], False),
    )
    assert _read(TEXT) != (READ, False)
