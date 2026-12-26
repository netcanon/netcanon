"""A trap host sent SNMPv3 notifications names its user, and goes where the user goes.

IOS-XE, NX-OS, EOS and OS10 write such a host ``snmp-server host
<address> [traps] version 3 {noauth | auth | priv} <user>``: the user
stands where a v2c host's community goes.  Up to 0.8.2 the four parsers
read no such line (it was a row), and before that read it as a v2c host
sent the tree's first community.  The tree now holds the user and the
level (``CanonicalSNMPTrapHost.v3_user``, ``security_level``), and the
four renderers write the host -- beside a user the output writes, and
only there: a host sent notifications as a user the target does not
have is a comment line that says so.  Junos writes such a host as the
statements that make one (a target address, its parameters, a notify
entry, and a notify view in the VACM access of the user's group), and
its parser reads them back; VyOS as a ``v3 trap-target`` sent traps with
its user's keys, which its parser reads back too; FortiOS as an
address of its user's ``notify-hosts``, sent at the user's own level,
read back the same way; RouterOS as a ``trap-target`` under
``trap-version=3``, sent as the record ``trap-community`` names, where
every trap host is one of that user; AOS-S as a ``snmpv3 notify``
entry, a ``snmpv3 targetaddress`` and the ``snmpv3 params`` it names;
and AOS-CX as ``snmp-server host <address> trap version v3 user
<user>``, which states no level (the switch sends at the level of the
user's keys), so only where the user is written at the host's level.
OPNsense has no setting for any trap host, and the codec writes a
comment line that names the host and its user.

Every public codec is a target here, and its output is read as text by
a reader typed below for each grammar: where the host is written (a
line in force, a comment line, nowhere), compared for EQUALITY with a
table typed by hand; on the four, the line in force typed by hand, with
no community in it.  And what goes with the user: a rename of the user
moves the host, a drop of the user drops it, and the sanitiser gives
the host the user's placeholder.  Each reader is handed the defect it
is for.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPCommunity,
    CanonicalSNMPTrapHost,
    CanonicalSNMPv3User,
)
from netcanon.migration.canonical.snmp_names import translate_snmp_community
from netcanon.migration.canonical.snmpv3_user_names import translate_snmpv3_users
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.tools.sanitize import sanitize_intent

pytestmark = pytest.mark.unit

HOST = "192.0.2.40"

#: The comment marker of each target that writes a comment line about a
#: trap host, typed by hand.
MARKER = {
    "arista_eos": "!",
    "aruba_aoscx": "!",
    "cisco_iosxe_cli": "!",
    "cisco_iosxr": "!",
    "cisco_nxos": "!",
    "dell_os10": "!",
    "aruba_aoss": ";",
    "cisco_iosxe": "<!--",
    "fortigate_cli": "#",
    "juniper_junos": "#",
    "mikrotik_routeros": "#",
    "opnsense": "<!--",
    "vyos": "/*",
}

#: Where each target writes a host sent SNMPv3 notifications as a user
#: the output writes, typed by hand.  ``comment``: a comment line, the
#: target writing no SNMPv3 user (IOS XR, IOS-XE NETCONF) or no host
#: sent as one (OPNsense).
WRITTEN = {
    "arista_eos": "in force",
    "aruba_aoscx": "in force",
    "aruba_aoss": "in force",
    "cisco_iosxe": "comment",
    "cisco_iosxe_cli": "in force",
    "cisco_iosxr": "comment",
    "cisco_nxos": "in force",
    "dell_os10": "in force",
    "fortigate_cli": "in force",
    "juniper_junos": "in force",
    "mikrotik_routeros": "in force",
    "opnsense": "comment",
    "vyos": "in force",
}

#: The line in force that names the host on each target that writes
#: one, typed by hand from each vendor's command reference.  On Junos
#: the host is several statements (:data:`JUNOS_HOST`), and this is the
#: one that names the address.
LINE = {
    "arista_eos": f"snmp-server host {HOST} version 3 priv fakeV3User",
    "aruba_aoscx": f"snmp-server host {HOST} trap version v3 user fakeV3User",
    "aruba_aoss": (
        f'snmpv3 targetaddress "v3-trap-1" params "v3-trap-1" {HOST} '
        f'taglist "v3-traps"'
    ),
    "cisco_iosxe_cli": f"snmp-server host {HOST} version 3 priv fakeV3User",
    "cisco_nxos": f"snmp-server host {HOST} traps version 3 priv fakeV3User",
    "dell_os10": f"snmp-server host {HOST} traps version 3 priv fakeV3User",
    "fortigate_cli": f"set notify-hosts {HOST}",
    "juniper_junos": f"set snmp v3 target-address v3-trap-1 address {HOST}",
    "mikrotik_routeros": f"set trap-community=fakeV3User trap-target={HOST} trap-version=3",
    "vyos": f"trap-target {HOST} {{",
}

#: Every statement of the host on Junos, typed by hand from Juniper's
#: "SNMPv3 Traps" and "Access Privileges for an SNMP Group": where the
#: host is and the user and level it is sent as, a notify entry of type
#: ``trap`` whose tag is on the host's list, and the notify view the
#: user's group sends at that level -- every notification, as the
#: ``snmp-server host ... version 3`` line of the other four gives its
#: group.  With no notify view the group sends nothing.
JUNOS_HOST = [
    f"set snmp v3 target-address v3-trap-1 address {HOST}",
    "set snmp v3 target-address v3-trap-1 tag-list v3-traps",
    "set snmp v3 target-address v3-trap-1 target-parameters v3-trap-1",
    "set snmp v3 target-parameters v3-trap-1 parameters message-processing-model v3",
    "set snmp v3 target-parameters v3-trap-1 parameters security-model usm",
    "set snmp v3 target-parameters v3-trap-1 parameters security-level privacy",
    "set snmp v3 target-parameters v3-trap-1 parameters security-name fakeV3User",
    "set snmp v3 notify v3-traps type trap",
    "set snmp v3 notify v3-traps tag v3-traps",
    "set snmp v3 vacm access group fakeGroup default-context-prefix security-model usm "
    "security-level privacy notify-view all-notifications",
    "set snmp view all-notifications oid .1 include",
]

#: The text that makes the host in each grammar: its line, or on Junos
#: every statement of it.
#: Every statement of the host on VyOS, typed by hand from VyOS's
#: "SNMP" page: a ``v3 trap-target`` sent traps (the default is
#: ``inform``) as the user, with an authentication and a privacy key
#: of its own, each of which the commit requires -- its user's, in the
#: leaf the user's are written in.  As the renderer writes it, a line
#: each with its indentation taken off.
VYOS_HOST = [
    f"trap-target {HOST} {{",
    "auth {",
    "plaintext-password fakeAuthPass",
    "type sha",
    "}",
    "privacy {",
    "plaintext-password fakePrivPass",
    "type aes",
    "}",
    "type trap",
    "user fakeV3User",
    "}",
]

#: The same host in VyOS's set form, which a source text states.
VYOS_HOST_SET = [
    f"set service snmp v3 trap-target {HOST} auth plaintext-password fakeAuthPass",
    f"set service snmp v3 trap-target {HOST} auth type sha",
    f"set service snmp v3 trap-target {HOST} privacy plaintext-password fakePrivPass",
    f"set service snmp v3 trap-target {HOST} privacy type aes",
    f"set service snmp v3 trap-target {HOST} type trap",
    f"set service snmp v3 trap-target {HOST} user fakeV3User",
]

#: The user and its host on FortiOS, typed by hand from Fortinet's CLI
#: reference, ``config system snmp user``: the host is an address of the
#: user's own ``notify-hosts``, sent notifications at the user's
#: ``security-level`` -- so the text of the host holds the user, and the
#: user's text (:data:`USER_LINE`) is empty.
FORTIOS_HOST = [
    "config system snmp sysinfo",
    "    set status enable",
    "end",
    "config system snmp user",
    '    edit "fakeV3User"',
    "        set security-level auth-priv",
    f"        set notify-hosts {HOST}",
    "        set auth-proto sha",
    '        set auth-pwd "fakeAuthPass"',
    "        set priv-proto aes",
    '        set priv-pwd "fakePrivPass"',
    "    next",
    "end",
]

#: Every statement of the host on AOS-S, typed by hand from HP's
#: "Configuring SNMPv3 notification" and the order a switch prints them
#: in: a notify entry whose tag selects the host, the host's target
#: address with that tag on its list, and the parameters it names, the
#: user and the level.  The type of a notify entry that names none is
#: ``trap``.
AOSS_HOST = [
    'snmpv3 notify "v3-traps" tagvalue "v3-traps"',
    LINE["aruba_aoss"],
    'snmpv3 params "v3-trap-1" user "fakeV3User" sec-model ver3 message-processing ver3 priv',
]

HOST_TEXT = {name: LINE[name] for name in LINE} | {
    "aruba_aoss": "\n".join(AOSS_HOST),
    "fortigate_cli": "\n".join(FORTIOS_HOST),
    "juniper_junos": "\n".join(JUNOS_HOST),
    "mikrotik_routeros": "/snmp\n" + LINE["mikrotik_routeros"],
    "vyos": "\n".join(VYOS_HOST_SET),
}

#: The first line of a text in each grammar.
HEAD = {
    # The switch enables its SNMP agent on no VRF until a line names one.
    "aruba_aoscx": "hostname r1\nsnmp-server vrf default",
    "aruba_aoss": 'hostname "r1"',
    "fortigate_cli": 'config system global\n    set hostname "r1"\nend',
    "juniper_junos": "set system host-name r1",
    "mikrotik_routeros": "/system identity\nset name=r1",
    "vyos": "set system host-name r1",
}

#: How a line that writes the user begins, in each grammar, its
#: indentation taken off.  On Junos a user sends notifications only
#: through the VACM access of its group (:data:`JUNOS_HOST`), so the
#: line is the one that puts the user in a group: a user of a platform
#: with no groups (FortiOS, RouterOS) is written with none, and its host
#: is a comment line.
USER_WRITTEN = {
    "aruba_aoscx": "snmpv3 user fakeV3User ",
    "aruba_aoss": 'snmpv3 user "fakeV3User" ',
    "fortigate_cli": 'edit "fakeV3User"',
    "juniper_junos": (
        "set snmp v3 vacm security-to-group security-model usm "
        "security-name fakeV3User group "
    ),
    "mikrotik_routeros": "add name=fakeV3User ",
    "vyos": "user fakeV3User {",
}

#: Each grammar's SNMPv3 user line, whose keys are passphrases, typed by
#: hand: the user a host line of the same text names.
USER_LINE = {
    "arista_eos": (
        "snmp-server user fakeV3User fakeGroup v3 auth sha fakeAuthPass "
        "priv aes fakePrivPass"
    ),
    # HPE, AOS-CX SNMP/MIB Guide, ``snmpv3 user``.
    "aruba_aoscx": (
        "snmpv3 user fakeV3User auth sha auth-pass plaintext fakeAuthPass "
        "priv aes priv-pass plaintext fakePrivPass"
    ),
    # A switch answers SNMPv3 after ``snmpv3 enable``, and its user is
    # in one of the switch's own groups.
    "aruba_aoss": (
        'snmpv3 enable\n'
        'snmpv3 user "fakeV3User" auth sha "fakeAuthPass" priv aes "fakePrivPass"\n'
        'snmpv3 group "managerpriv" user "fakeV3User" sec-model ver3'
    ),
    "cisco_iosxe_cli": (
        "snmp-server user fakeV3User fakeGroup v3 auth sha fakeAuthPass "
        "priv aes 128 fakePrivPass"
    ),
    "cisco_nxos": (
        "snmp-server user fakeV3User fakeGroup auth sha fakeAuthPass "
        "priv aes-128 fakePrivPass"
    ),
    "dell_os10": (
        "snmp-server user fakeV3User fakeGroup 3 auth sha fakeAuthPass "
        "priv aes fakePrivPass"
    ),
    # In the host's own text (:data:`FORTIOS_HOST`).
    "fortigate_cli": "",
    "juniper_junos": (
        "set snmp v3 usm local-engine user fakeV3User authentication-sha "
        "authentication-password fakeAuthPass\n"
        "set snmp v3 usm local-engine user fakeV3User privacy-aes128 "
        "privacy-password fakePrivPass\n"
        "set snmp v3 vacm security-to-group security-model usm "
        "security-name fakeV3User group fakeGroup"
    ),
    # A record of ``security=private`` is the user (MikroTik, RouterOS
    # manual, ``/snmp/community``).
    "mikrotik_routeros": (
        "/snmp\nset enabled=yes\n/snmp community\n"
        "add name=fakeV3User security=private authentication-protocol=SHA1 "
        "authentication-password=fakeAuthPass encryption-protocol=AES "
        "encryption-password=fakePrivPass"
    ),
    "vyos": (
        "set service snmp v3 user fakeV3User group fakeGroup\n"
        "set service snmp v3 user fakeV3User auth plaintext-password fakeAuthPass\n"
        "set service snmp v3 user fakeV3User auth type sha\n"
        "set service snmp v3 user fakeV3User privacy plaintext-password fakePrivPass\n"
        "set service snmp v3 user fakeV3User privacy type aes"
    ),
}


def _naming(out: str, host: str) -> list[str]:
    """The lines of *out* that name *host*, an address that is not part
    of a longer one."""
    pattern = re.compile(rf"(?<![\d.]){re.escape(host)}(?![\d.])")
    return [ln.strip() for ln in out.splitlines() if pattern.search(ln)]


def _in_force(codec: str, out: str, host: str) -> list[str]:
    """The lines of *out* that name *host* and are no comment."""
    marker = MARKER.get(codec)
    return [
        ln for ln in _naming(out, host) if not (marker and ln.startswith(marker))
    ]


def _how(codec: str, out: str, host: str) -> str:
    """``none``, ``in force`` or ``comment``: how *out* writes *host*."""
    if not _naming(out, host):
        return "none"
    return "in force" if _in_force(codec, out, host) else "comment"


def _user(name: str = "fakeV3User", **kinds: str) -> CanonicalSNMPv3User:
    return CanonicalSNMPv3User(
        name=name, group="fakeGroup",
        auth_protocol="sha", auth_passphrase="fakeAuthPass",
        auth_kind=kinds.get("auth_kind", "plaintext"),
        priv_protocol="aes", priv_passphrase="fakePrivPass",
        priv_kind=kinds.get("priv_kind", "plaintext"),
    )


def _tree(
    users: list[CanonicalSNMPv3User] | None = None,
    hosts: list[CanonicalSNMPTrapHost] | None = None,
    source: str = "cisco_iosxe_cli",
) -> CanonicalIntent:
    """A tree with a community, so that a target that sent the host one
    would show it, a user, and a host sent notifications as the user."""
    return CanonicalIntent(
        source_vendor=source,
        hostname="r1",
        snmp=CanonicalSNMP(
            communities=[CanonicalSNMPCommunity(community="fakeCommA")],
            v3_users=[_user()] if users is None else users,
            trap_hosts=hosts if hosts is not None else [
                CanonicalSNMPTrapHost(
                    address=HOST, v3_user="fakeV3User", security_level="priv",
                ),
            ],
        ),
    )


def test_the_tables_name_every_public_codec() -> None:
    assert set(WRITTEN) == set(list_public_codecs())
    assert {name for name, way in WRITTEN.items() if way == "in force"} == set(LINE)
    assert set(LINE) == set(USER_LINE)


def test_each_target_writes_the_host_as_the_table_says() -> None:
    measured = {
        name: _how(name, get_codec(name).render(_tree()), HOST)
        for name in list_public_codecs()
    }
    assert measured == WRITTEN


@pytest.mark.parametrize("name", sorted(LINE))
def test_the_line_in_force_names_the_user_and_no_community(name: str) -> None:
    out = get_codec(name).render(_tree())
    assert _in_force(name, out, HOST) == [LINE[name]]
    assert "fakeCommA" not in HOST_TEXT[name] and "2c" not in HOST_TEXT[name]
    assert "fakeV3User" in HOST_TEXT[name]


def test_junos_writes_every_statement_of_the_host_together() -> None:
    lines = get_codec("juniper_junos").render(_tree()).splitlines()
    at = lines.index(JUNOS_HOST[0])
    assert lines[at:at + len(JUNOS_HOST)] == JUNOS_HOST


def test_vyos_writes_every_statement_of_the_host_together() -> None:
    lines = [ln.strip() for ln in get_codec("vyos").render(_tree()).splitlines()]
    at = lines.index(VYOS_HOST[0])
    assert lines[at:at + len(VYOS_HOST)] == VYOS_HOST


#: Hosts VyOS writes as a review line in place of a ``v3 trap-target``,
#: though the output writes their user, typed by hand: a host sent at a
#: level short of ``priv`` (a trap target is sent with both keys), one
#: that is not an IP address (a trap target is keyed by one), and a
#: second host of an address already written.
VYOS_SAID = [
    ([CanonicalSNMPTrapHost(address=HOST, v3_user="fakeV3User", security_level="auth")],
     "(auth)"),
    ([CanonicalSNMPTrapHost(address="nms.example.net", v3_user="fakeV3User",
                            security_level="priv")],
     "is not an IP address"),
    ([CanonicalSNMPTrapHost(address=HOST, v3_user="fakeV3User", security_level="priv"),
      CanonicalSNMPTrapHost(address=HOST, v3_user="fakeV3User", security_level="priv")],
     "keys a trap target by its address"),
]


@pytest.mark.parametrize(("hosts", "why"), VYOS_SAID)
def test_vyos_says_the_hosts_it_cannot_write(
    hosts: list[CanonicalSNMPTrapHost], why: str,
) -> None:
    out = get_codec("vyos").render(_tree(hosts=hosts))
    said = [ln.strip() for ln in out.splitlines() if " review: " in ln and why in ln]
    assert len(said) == 1, said
    assert said[0].startswith("/* service snmp v3 trap-target ") and "fakeV3User" in said[0]
    written = [ln.strip() for ln in out.splitlines()].count(f"trap-target {HOST} {{")
    assert written == (1 if len(hosts) == 2 else 0)


#: Hosts FortiOS writes as a review line in place of a ``notify-hosts``
#: address, though the output writes their user, typed by hand: a host
#: sent at a level that is not the user's (FortiOS sends a user's
#: notifications at the user's own level), and one whose address is
#: not IPv4 (the codec writes ``notify-hosts`` only).
FORTIOS_SAID = [
    (CanonicalSNMPTrapHost(address=HOST, v3_user="fakeV3User", security_level="auth"),
     "at auth"),
    (CanonicalSNMPTrapHost(address="nms.example.net", v3_user="fakeV3User",
                           security_level="priv"),
     "is not an IPv4 address"),
    (CanonicalSNMPTrapHost(address="2001:db8::40", v3_user="fakeV3User",
                           security_level="priv"),
     "is not an IPv4 address"),
]


@pytest.mark.parametrize(("host", "why"), FORTIOS_SAID)
def test_fortios_says_the_hosts_it_cannot_write(
    host: CanonicalSNMPTrapHost, why: str,
) -> None:
    out = get_codec("fortigate_cli").render(_tree(hosts=[host]))
    said = [ln.strip() for ln in out.splitlines() if " review: " in ln and why in ln]
    assert len(said) == 1, said
    assert said[0].startswith(f"# snmp user fakeV3User notify-hosts {host.address} ")
    assert "set notify-hosts" not in out
    assert 'edit "fakeV3User"' in out


def test_fortios_writes_a_users_hosts_on_one_line_once_each() -> None:
    """``notify-hosts`` is a list (Fortinet's Ansible collection types it
    so): a user's hosts are one line, an address twice is one host."""
    hosts = [
        CanonicalSNMPTrapHost(address=address, v3_user="fakeV3User", security_level="priv")
        for address in (HOST, "192.0.2.41", HOST)
    ]
    out = get_codec("fortigate_cli").render(_tree(hosts=hosts))
    assert [ln.strip() for ln in out.splitlines() if "notify-hosts" in ln] == [
        f"set notify-hosts {HOST} 192.0.2.41",
    ]
    back = get_codec("fortigate_cli").parse(out).snmp
    assert back is not None
    assert [(h.address, h.v3_user, h.security_level) for h in back.trap_hosts] == [
        (HOST, "fakeV3User", "priv"), ("192.0.2.41", "fakeV3User", "priv"),
    ]


#: Hosts RouterOS writes as a review line in place of a ``trap-target``,
#: though the output writes their user, typed by hand: RouterOS sends
#: every trap target one ``trap-version``, as the one record
#: ``trap-community`` names, at that record's ``security`` (MikroTik,
#: RouterOS manual, ``/snmp``).  So a host sent at a level that is not
#: its user's, one that is not an IP address, and a host of a second user
#: are said; and so is every v3 host of a tree with a v1 / v2c host.
ROUTEROS_SAID = [
    ([CanonicalSNMPTrapHost(address=HOST, v3_user="fakeV3User", security_level="auth")],
     "which is written at priv"),
    ([CanonicalSNMPTrapHost(address="nms.example.net", v3_user="fakeV3User",
                            security_level="priv")],
     "is not an IP address"),
    ([CanonicalSNMPTrapHost(address="192.0.2.41", v3_user="fakeV3User", security_level="priv"),
      CanonicalSNMPTrapHost(address=HOST, v3_user="fakeOther", security_level="priv")],
     "which is fakeV3User here"),
    ([CanonicalSNMPTrapHost(address="192.0.2.41"),
      CanonicalSNMPTrapHost(address=HOST, v3_user="fakeV3User", security_level="priv")],
     "leaves to the v1 / v2c trap hosts"),
]


@pytest.mark.parametrize(("hosts", "why"), ROUTEROS_SAID)
def test_routeros_says_the_hosts_it_cannot_write(
    hosts: list[CanonicalSNMPTrapHost], why: str,
) -> None:
    tree = _tree(users=[_user(), _user("fakeOther")], hosts=hosts)
    out = get_codec("mikrotik_routeros").render(tree)
    said = [ln.strip() for ln in out.splitlines() if " review: " in ln and why in ln]
    assert len(said) == 1, said
    assert said[0].startswith(f"# /snmp trap-target {hosts[-1].address} ")
    assert _in_force("mikrotik_routeros", out, hosts[-1].address) == []
    assert "add name=fakeV3User " in out


def test_routeros_writes_one_users_hosts_on_one_line_once_each() -> None:
    """Every host of one user is one ``trap-target`` list, an address
    twice is one host, and the parser reads each back as sent as the
    user at its level."""
    hosts = [
        CanonicalSNMPTrapHost(address=address, v3_user="fakeV3User", security_level="priv")
        for address in (HOST, "2001:db8::40", HOST)
    ]
    codec = get_codec("mikrotik_routeros")
    out = codec.render(_tree(hosts=hosts))
    assert [ln.strip() for ln in out.splitlines() if "trap-version" in ln] == [
        f"set trap-community=fakeV3User trap-target={HOST},2001:db8::40 trap-version=3",
    ]
    back = codec.parse(out).snmp
    assert back is not None
    assert [(h.address, h.v3_user, h.security_level) for h in back.trap_hosts] == [
        (HOST, "fakeV3User", "priv"), ("2001:db8::40", "fakeV3User", "priv"),
    ]


def test_aoss_writes_every_statement_of_the_host_together() -> None:
    lines = get_codec("aruba_aoss").render(_tree()).splitlines()
    at = lines.index(AOSS_HOST[0])
    assert lines[at:at + len(AOSS_HOST)] == AOSS_HOST


def _aoss_users() -> list[CanonicalSNMPv3User]:
    """A user of both protocols, one of authentication alone and one of
    neither."""
    return [
        _user(),
        CanonicalSNMPv3User(
            name="fakeNoPriv", group="fakeGroup", auth_protocol="sha",
            auth_passphrase="fakeAuthPass", auth_kind="plaintext",
        ),
        CanonicalSNMPv3User(name="fakeNoAuth", group="fakeGroup"),
    ]


#: Hosts AOS-S writes as a review line in place of a target address,
#: though the output writes their user, typed by hand: a host sent at a
#: level its user's protocols do not reach (``auth`` is sent with an
#: authentication key, ``priv`` with a privacy key as well), and one
#: whose address is not IPv4 (the codec writes a target address of one).
AOSS_SAID = [
    (CanonicalSNMPTrapHost(address=HOST, v3_user="fakeNoPriv", security_level="priv"),
     "written without a privacy protocol"),
    (CanonicalSNMPTrapHost(address=HOST, v3_user="fakeNoAuth", security_level="auth"),
     "written without an authentication protocol"),
    (CanonicalSNMPTrapHost(address=HOST, v3_user="fakeNoAuth", security_level="priv"),
     "written without an authentication protocol"),
    (CanonicalSNMPTrapHost(address="2001:db8::40", v3_user="fakeV3User",
                           security_level="priv"),
     "is not an IPv4 address"),
    (CanonicalSNMPTrapHost(address="nms.example.net", v3_user="fakeV3User",
                           security_level="priv"),
     "is not an IPv4 address"),
]


@pytest.mark.parametrize(("host", "why"), AOSS_SAID)
def test_aoss_says_the_hosts_it_cannot_write(
    host: CanonicalSNMPTrapHost, why: str,
) -> None:
    out = get_codec("aruba_aoss").render(_tree(users=_aoss_users(), hosts=[host]))
    said = [ln.strip() for ln in out.splitlines() if " review: " in ln and why in ln]
    assert len(said) == 1, said
    assert said[0].startswith(f"; snmpv3 targetaddress {host.address} ")
    assert host.v3_user in said[0]
    assert not [ln for ln in out.splitlines() if ln.startswith(("snmpv3 notify", "snmpv3 targetaddress"))]
    assert f'snmpv3 user "{host.v3_user}"' in out


def test_aoss_writes_each_level_once_and_reads_it_back() -> None:
    """A host at each level its user reaches is a target address and
    parameters of its own, after one notify entry; the same host twice
    is written once; and the parser reads each back as sent as its user
    at its level."""
    hosts = [
        CanonicalSNMPTrapHost(address=address, v3_user=user, security_level=level)
        for address, user, level in (
            (HOST, "fakeV3User", "priv"),
            ("192.0.2.41", "fakeNoPriv", "auth"),
            ("192.0.2.42", "fakeNoAuth", "noauth"),
            (HOST, "fakeV3User", "priv"),
            (HOST, "fakeV3User", "noauth"),
        )
    ]
    codec = get_codec("aruba_aoss")
    out = codec.render(_tree(users=_aoss_users(), hosts=hosts))
    assert [
        ln for ln in out.splitlines()
        if ln.startswith(("snmpv3 notify", "snmpv3 targetaddress", "snmpv3 params"))
    ] == [
        'snmpv3 notify "v3-traps" tagvalue "v3-traps"',
        f'snmpv3 targetaddress "v3-trap-1" params "v3-trap-1" {HOST} taglist "v3-traps"',
        'snmpv3 params "v3-trap-1" user "fakeV3User" sec-model ver3 message-processing ver3 priv',
        'snmpv3 targetaddress "v3-trap-2" params "v3-trap-2" 192.0.2.41 taglist "v3-traps"',
        'snmpv3 params "v3-trap-2" user "fakeNoPriv" sec-model ver3 message-processing ver3 auth',
        'snmpv3 targetaddress "v3-trap-3" params "v3-trap-3" 192.0.2.42 taglist "v3-traps"',
        'snmpv3 params "v3-trap-3" user "fakeNoAuth" sec-model ver3 message-processing ver3 noauth',
        f'snmpv3 targetaddress "v3-trap-4" params "v3-trap-4" {HOST} taglist "v3-traps"',
        'snmpv3 params "v3-trap-4" user "fakeV3User" sec-model ver3 message-processing ver3 noauth',
    ]
    back = codec.parse(out).snmp
    assert back is not None
    assert [(h.address, h.v3_user, h.security_level) for h in back.trap_hosts] == [
        (HOST, "fakeV3User", "priv"),
        ("192.0.2.41", "fakeNoPriv", "auth"),
        ("192.0.2.42", "fakeNoAuth", "noauth"),
        (HOST, "fakeV3User", "noauth"),
    ]


@pytest.mark.parametrize("name", sorted(n for n, w in WRITTEN.items() if w == "comment"))
def test_the_comment_line_names_the_user(name: str) -> None:
    lines = _naming(get_codec(name).render(_tree()), HOST)
    assert lines and all(" review: " in ln and "fakeV3User" in ln for ln in lines), lines


@pytest.mark.parametrize("name", sorted(list_public_codecs()))
def test_a_host_whose_user_is_not_in_the_tree_is_in_force_nowhere(name: str) -> None:
    out = get_codec(name).render(_tree(users=[]))
    assert not _in_force(name, out, HOST), (name, _in_force(name, out, HOST))


@pytest.mark.parametrize("name", sorted(list_public_codecs()))
def test_a_host_whose_user_is_refused_is_in_force_nowhere(name: str) -> None:
    """The user's keys are localised to another vendor's device, so no
    other vendor writes the user (the shared USM policy): its host is a
    comment line where the user is not written.  The keys are a Junos
    device's, and onto Junos an IOS-XE device's."""
    tree = _tree(
        users=[_user(auth_kind="localised", priv_kind="localised")],
        source="cisco_iosxe_cli" if name == "juniper_junos" else "juniper_junos",
    )
    out = get_codec(name).render(tree)
    assert "snmp-server user fakeV3User" not in out
    assert not _in_force(name, out, HOST), (name, _in_force(name, out, HOST))
    if name in LINE:
        assert any("fakeV3User" in ln and " review: " in ln for ln in _naming(out, HOST))


#: An address sent v2c traps and also SNMPv3 notifications as a user:
#: how many lines in force name it on each target that writes a v3 host,
#: and whether a line asks for a check on the device, typed by hand.
#: IOS-XE keeps one host line an address, and says the second; NX-OS,
#: EOS and OS10 write both, the second behind such a line.  Junos sends
#: v1 / v2c traps through a trap group and SNMPv3 notifications through
#: a target address, two statements that hold no place in common, and
#: writes both with nothing to check, and so does VyOS: a ``trap-target``
#: of ``snmp`` and one of ``snmp v3`` are two nodes.  So does FortiOS: a
#: host of a community record and an address of a user's
#: ``notify-hosts``.  RouterOS sends every trap target one
#: ``trap-version``: the v2c host is written and the v3 host said.
#: AOS-S writes both with nothing to check: an ``snmp-server host`` and
#: an ``snmpv3 targetaddress`` are two tables of the switch.  AOS-CX
#: writes both, the second behind such a line: both are ``snmp-server
#: host`` lines of one address.
TWO_WAYS = {
    "arista_eos": (2, True),
    "aruba_aoscx": (2, True),
    "aruba_aoss": (2, False),
    "cisco_iosxe_cli": (1, True),
    "cisco_nxos": (2, True),
    "dell_os10": (2, True),
    "fortigate_cli": (2, False),
    "juniper_junos": (2, False),
    "mikrotik_routeros": (1, True),
    "vyos": (2, False),
}


@pytest.mark.parametrize("name", sorted(TWO_WAYS))
def test_an_address_sent_two_ways(name: str) -> None:
    tree = _tree(hosts=[
        CanonicalSNMPTrapHost(address=HOST),
        CanonicalSNMPTrapHost(address=HOST, v3_user="fakeV3User", security_level="priv"),
    ])
    out = get_codec(name).render(tree)
    lines = _in_force(name, out, HOST)
    count, checked = TWO_WAYS[name]
    assert len(lines) == count, lines
    if name in ("fortigate_cli", "vyos"):
        # A block's community is on a line of its own: read both hosts
        # back instead, each with the community it is sent.
        back = get_codec(name).parse(out).snmp
        assert back is not None
        assert [(h.address, back.community_of(h), h.v3_user) for h in back.trap_hosts] == [
            (HOST, "fakeCommA", ""), (HOST, "", "fakeV3User"),
        ]
    elif name == "mikrotik_routeros":
        # The record a target is sent is a setting of its own: read the
        # v2c host back, with the community it is sent.
        back = get_codec(name).parse(out).snmp
        assert back is not None
        assert [(h.address, back.community_of(h), h.v3_user) for h in back.trap_hosts] == [
            (HOST, "fakeCommA", ""),
        ]
    else:
        assert "fakeCommA" in lines[0]
    assert any(" review: " in ln for ln in _naming(out, HOST)) is checked


# --- the four grammars, read ----------------------------------------------

#: Host lines of each grammar and what each states, typed by hand:
#: ``(user, level)``, or ``None`` for a line the parser does not read
#: (a row).  A ``version 3`` line with no level is not read.
FORMS = {
    "arista_eos": [
        (f"snmp-server host {HOST} version 3 priv fakeV3User", ("fakeV3User", "priv")),
        (f"snmp-server host {HOST} vrf default version 3 auth fakeV3User", ("fakeV3User", "auth")),
        (f"snmp-server host {HOST} traps version 3 noauth fakeV3User udp-port 162",
         ("fakeV3User", "noauth")),
        (f"snmp-server host {HOST} version 3 fakeV3User", None),
        (f"snmp-server host {HOST} informs version 3 noauth fakeV3User", None),
    ],
    "cisco_iosxe_cli": [
        (f"snmp-server host {HOST} version 3 priv fakeV3User", ("fakeV3User", "priv")),
        (f"snmp-server host {HOST} traps version 3 auth fakeV3User", ("fakeV3User", "auth")),
        (f"snmp-server host {HOST} informs version 3 auth fakeV3User", None),
        (f"snmp-server host {HOST} version 3 noauth fakeV3User udp-port 162",
         ("fakeV3User", "noauth")),
        (f"snmp-server host {HOST} version 3 fakeV3User", None),
    ],
    "cisco_nxos": [
        (f"snmp-server host {HOST} traps version 3 priv fakeV3User", ("fakeV3User", "priv")),
        (f"snmp-server host {HOST} traps version 3 auth fakeV3User", ("fakeV3User", "auth")),
        (f"snmp-server host {HOST} informs version 3 auth fakeV3User", None),
        (f"snmp-server host {HOST} traps version 3 noauth fakeV3User udp-port 162",
         ("fakeV3User", "noauth")),
        (f"snmp-server host {HOST} traps version 3 fakeV3User", None),
    ],
    "dell_os10": [
        (f"snmp-server host {HOST} traps version 3 priv fakeV3User", ("fakeV3User", "priv")),
        (f"snmp-server host {HOST} traps version 3 auth fakeV3User udp-port 162",
         ("fakeV3User", "auth")),
        (f"snmp-server host {HOST} informs version 3 auth fakeV3User udp-port 162", None),
        (f"snmp-server host {HOST} traps version 3 noauth fakeV3User envmon",
         ("fakeV3User", "noauth")),
        (f"snmp-server host {HOST} traps version 3 fakeV3User", None),
    ],
}

_CASES = [(name, line, want) for name, forms in FORMS.items() for line, want in forms]


@pytest.mark.parametrize(("name", "line", "want"), _CASES)
def test_each_grammar_reads_its_host_line(name: str, line: str, want: tuple | None) -> None:
    tree = get_codec(name).parse("hostname r1\n" + line + "\n")
    hosts = tree.snmp.trap_hosts if tree.snmp else []
    if want is None:
        assert hosts == []
        assert "snmp-server host" in tree.dropped_tier3_sections
        return
    assert [(h.address, h.community, h.v3_user, h.security_level) for h in hosts] == [
        (HOST, "", *want),
    ]
    assert "snmp-server host" not in tree.dropped_tier3_sections


_PAIRS = [(source, target) for source in sorted(LINE) for target in sorted(LINE)]


@pytest.mark.parametrize(("source", "target"), _PAIRS)
def test_the_host_goes_with_its_user_between_the_four(source: str, target: str) -> None:
    """From each grammar onto each: the host is in force exactly where
    the output writes the user, and the target's parser reads it back
    with its user and level.  Onto itself, both are written."""
    head = HEAD.get(source, "hostname r1")
    text = f"{head}\n{USER_LINE[source]}\n{HOST_TEXT[source]}\n"
    out = get_codec(target).render(get_codec(source).parse(text))
    begins = USER_WRITTEN.get(target, "snmp-server user fakeV3User ")
    user_written = any(ln.lstrip().startswith(begins) for ln in out.splitlines())
    if source == target:
        assert user_written
    assert bool(_in_force(target, out, HOST)) == user_written
    back = get_codec(target).parse(out)
    hosts = [
        (h.address, h.v3_user, h.security_level)
        for h in (back.snmp.trap_hosts if back.snmp else [])
    ]
    assert hosts == ([(HOST, "fakeV3User", "priv")] if user_written else [])


# --- the tree ---------------------------------------------------------------


def test_a_v3_host_is_sent_no_community() -> None:
    with pytest.raises(TypeError):
        CanonicalSNMPTrapHost(
            address=HOST, v3_user="fakeV3User", security_level="priv", community="x",
        )
    with pytest.raises(TypeError):
        CanonicalSNMPTrapHost(address=HOST, v3_user="fakeV3User")
    with pytest.raises(TypeError):
        CanonicalSNMPTrapHost(address=HOST, security_level="priv")


def test_the_first_community_is_not_the_v3_hosts() -> None:
    snmp = _tree().snmp
    assert snmp is not None
    assert snmp.community_of(snmp.trap_hosts[0]) == ""


# --- what goes with the user ------------------------------------------------


def _hosts(tree: CanonicalIntent) -> list[tuple[str, str]]:
    assert tree.snmp is not None
    return [(h.address, h.v3_user) for h in tree.snmp.trap_hosts]


def _two() -> CanonicalIntent:
    return _tree(
        users=[_user("fakeA"), _user("fakeB")],
        hosts=[
            CanonicalSNMPTrapHost(address="192.0.2.41", v3_user="fakeA", security_level="priv"),
            CanonicalSNMPTrapHost(address="192.0.2.42", v3_user="fakeB", security_level="auth"),
            CanonicalSNMPTrapHost(address="192.0.2.43"),
        ],
    )


def test_a_renamed_user_takes_its_host() -> None:
    tree = _two()
    result = translate_snmpv3_users(tree, {"fakeA": "fakeRenamed"})
    assert _hosts(tree) == [
        ("192.0.2.41", "fakeRenamed"), ("192.0.2.42", "fakeB"), ("192.0.2.43", ""),
    ]
    assert result.applied == {"fakeA": "fakeRenamed"}


def test_two_users_that_swap_names_each_take_their_own_host() -> None:
    tree = _two()
    translate_snmpv3_users(tree, {"fakeA": "fakeB", "fakeB": "fakeA"})
    assert _hosts(tree) == [
        ("192.0.2.41", "fakeB"), ("192.0.2.42", "fakeA"), ("192.0.2.43", ""),
    ]


def test_a_dropped_user_takes_its_host_and_says_so() -> None:
    tree = _two()
    result = translate_snmpv3_users(tree, {"fakeB": None})
    assert _hosts(tree) == [("192.0.2.41", "fakeA"), ("192.0.2.43", "")]
    assert [w for w in result.warnings if "192.0.2.42" in w and "fakeB" in w]


def test_a_user_dropped_for_a_name_taken_takes_its_host() -> None:
    """``fakeB`` renamed onto ``fakeA``, which is kept: the first wins,
    and ``fakeB``'s host is not sent notifications as ``fakeA``."""
    tree = _two()
    result = translate_snmpv3_users(tree, {"fakeB": "fakeA"})
    assert result.dropped == ["fakeB"]
    assert _hosts(tree) == [("192.0.2.41", "fakeA"), ("192.0.2.43", "")]


def test_the_sanitiser_gives_the_host_its_users_placeholder() -> None:
    sanitized, subs = sanitize_intent(_two())
    assert sanitized.snmp is not None
    names = [u.name for u in sanitized.snmp.v3_users]
    assert "fakeA" not in names and "fakeB" not in names
    assert [h.v3_user for h in sanitized.snmp.trap_hosts] == [names[0], names[1], ""]
    assert {s.field for s in subs} >= {
        "snmp.trap_hosts[0].v3_user", "snmp.trap_hosts[1].v3_user",
    }


@pytest.mark.parametrize(("host", "moved"), [
    (CanonicalSNMPTrapHost(address=HOST, v3_user="fakeV3User", security_level="priv"), False),
    (CanonicalSNMPTrapHost(address=HOST), True),
])
def test_the_first_community_going_moves_no_v3_host(
    host: CanonicalSNMPTrapHost, moved: bool,
) -> None:
    """A host that names no community is sent the first, and the first
    going moves it; a v3 host is sent none, and does not move."""
    tree = _tree(hosts=[host])
    assert tree.snmp is not None
    tree.snmp.communities.append(CanonicalSNMPCommunity(community="fakeCommB"))
    result = translate_snmp_community(tree, {"fakeCommA": None})
    assert bool([w for w in result.warnings if "trap hosts" in w]) is moved


# --- each reader, handed the defect it is for -------------------------------


def test_the_readers_see_a_host_in_force() -> None:
    assert _how("mikrotik_routeros", f"set enabled=yes trap-target={HOST}\n", HOST) == "in force"
    assert _how("opnsense", f"<traphost>{HOST}</traphost>\n", HOST) == "in force"
    assert _how("vyos", f"        trap-target {HOST} {{\n", HOST) == "in force"
    assert _how("fortigate_cli", f"        set notify-hosts {HOST}\n", HOST) == "in force"
    assert _how(
        "fortigate_cli", f"        # snmp user u notify-hosts {HOST} -- review: x\n", HOST,
    ) == "comment"
    assert _how("arista_eos", f"snmp-server host {HOST} version 2c fakeCommA\n", HOST) == (
        "in force"
    )
    assert _how(
        "juniper_junos", f"set snmp v3 target-address v3-trap-1 address {HOST}\n", HOST,
    ) == "in force"
    # An XML comment is a comment of the NETCONF output, and an element
    # naming the host is in force.
    assert _how("cisco_iosxe", f"<!-- {HOST} -->\n", HOST) == "comment"
    assert _how("cisco_iosxe", f"<ip-address>{HOST}</ip-address>\n", HOST) == "in force"
    assert _how("aruba_aoscx", f"! {HOST}\n", HOST) == "comment"


def test_the_readers_tell_a_comment_and_nothing_apart() -> None:
    assert _how("opnsense", f"<!-- review: snmp trap host {HOST}: x -->\n", HOST) == "comment"
    assert _how(
        "juniper_junos", f"# set snmp v3 target-address <name> address {HOST} -- review: x\n",
        HOST,
    ) == "comment"
    assert _how("mikrotik_routeros", f"# /snmp trap-target {HOST} -- review: x\n", HOST) == (
        "comment"
    )
    assert _how("arista_eos", "hostname r1\n", HOST) == "none"
    # An address is not found inside a longer one.
    assert _how("arista_eos", f"ip route {HOST}0/32\n", HOST) == "none"
