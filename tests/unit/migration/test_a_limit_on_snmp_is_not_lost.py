"""No output answers SNMP for a host the source does not answer.

A community line can carry its own limit, and those are left out where
the tree has no form for them.  A source can say it elsewhere: a list of
hosts over the whole of SNMP, an SNMP service that runs in one VRF, or
one that is switched off.  Up to 0.8.2 most of those statements were a
row at best, and the communities and the SNMPv3 users they limit were
written for every host.

:data:`LIMITED` holds such a text a statement, typed by hand from the
vendors' pages the parsers name.  Beside each stands the same text
without the statement, whose output has the community and the user: a
reader that finds nothing in either would pass the first half alone.
Outputs are read as text, for the names; the readers are Python's ``in``.

A target can answer with nothing written, too.  RouterOS and AOS-CX have
a community of their own, ``public``, for as long as no other is there
(:class:`TestABuiltInCommunity`).
"""

from __future__ import annotations

import re
from typing import NamedTuple

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPCommunity,
    CanonicalSNMPTrapHost,
    CanonicalSNMPv3User,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

PUBLIC = sorted(list_public_codecs())

COMMUNITY = "fakeComm"
USER = "fakeUser"
#: A host sent SNMPv3 notifications as the user.
V3_HOST = "192.0.2.77"
#: Nothing of a text that a row may show.
SECRETS = (COMMUNITY, USER, V3_HOST, "fakeAuth123", "fakePriv123")


class Limited(NamedTuple):
    codec: str
    #: The text, with ``{limit}`` where its statement stands.
    text: str
    limit: str
    #: How the rows that say it begin or what they hold, a row each.
    rows: tuple[str, ...]
    #: What stands in the place of the statement in the text that is
    #: answered to everyone.
    without: str = ""
    #: The statement limits the users only, or the communities only.
    community_stays: bool = False
    user_stays: bool = False


_EOS = (
    "hostname r1\n"
    "{limit}"
    "snmp-server community fakeComm ro\n"
    "snmp-server group OPS v3 priv\n"
    "snmp-server user fakeUser OPS v3 auth sha fakeAuth123 priv aes fakePriv123\n"
    "snmp-server host 192.0.2.77 version 3 priv fakeUser\n"
)
_NXOS = (
    "hostname r1\n"
    "snmp-server community fakeComm group network-operator\n"
    "snmp-server user fakeUser network-operator auth sha fakeAuth123 priv aes-128 fakePriv123\n"
    "snmp-server host 192.0.2.77 traps version 3 priv fakeUser\n"
    "{limit}"
)
_IOSXR = "hostname r1\nsnmp-server community fakeComm RO\n{limit}"
_PEERS = (
    "control-plane\n management-plane\n  inband\n   interface TenGigE0/0/0/0\n"
    "    allow {protocol} peer\n     address ipv4 192.0.2.0/24\n    !\n   !\n  !\n !\n!\n"
)
_INTERFACES = (
    "control-plane\n management-plane\n  inband\n   interface {which}\n"
    "    allow {what}\n   !\n  !\n !\n!\n"
)
_JUNOS = (
    "set system host-name r1\n"
    "{limit}"
    "set snmp community fakeComm authorization read-only\n"
    "set snmp v3 usm local-engine user fakeUser authentication-sha "
    'authentication-password "fakeAuth123"\n'
    "set snmp v3 usm local-engine user fakeUser privacy-aes128 "
    'privacy-password "fakePriv123"\n'
)
_AOSCX = (
    "hostname r1\nsnmp-server vrf default\n{limit}"
    "snmp-server community fakeComm\n"
    "snmpv3 user fakeUser auth sha auth-pass plaintext fakeAuth123 "
    "priv aes priv-pass plaintext fakePriv123\n"
)
_AOSS = (
    'hostname "r1"\n{limit}'
    'snmp-server community "fakeComm" {access}\n'
    "snmpv3 enable\n"
    'snmpv3 user "fakeUser" auth sha "fakeAuth123" priv aes "fakePriv123"\n'
    'snmpv3 group "operatorauth" user "fakeUser" sec-model ver3\n'
)
_AOSS_HOST = (
    _AOSS.replace("{access}", "operator")
    + 'snmpv3 notify "n1" tagvalue "t1"\n'
    'snmpv3 targetaddress "a1" params "p1" 192.0.2.77 taglist "t1"\n'
    'snmpv3 params "p1" user "fakeUser" sec-model ver3 message-processing ver3 priv\n'
)
_AOSS_LISTED = (
    "snmp-server community: 1 ",
    "snmpv3 user: 1 SNMPv3 user(s) answered only to the hosts of a list",
)
_FORTIOS = (
    'config system global\n    set hostname "r1"\nend\n'
    "{limit}"
    'config system snmp community\n    edit 1\n        set name "fakeComm"\n'
    # Every host: a community with no host entry answers no one.
    "        config hosts\n            edit 1\n"
    "                set ip 0.0.0.0 0.0.0.0\n            next\n        end\n"
    "    next\nend\n"
    'config system snmp user\n    edit "fakeUser"\n'
    "        set notify-hosts 192.0.2.77\n"
    "        set security-level auth-priv\n"
    "        set auth-proto sha\n        set auth-pwd fakeAuth123\n"
    "        set priv-proto aes\n        set priv-pwd fakePriv123\n    next\nend\n"
)
_SYSINFO = "config system snmp sysinfo\n    set status {status}\nend\n"
_ROUTEROS = (
    "/system identity\nset name=r1\n"
    "/snmp community\n"
    "set [ find default=yes ] name=fakeComm\n"
    "add name=fakeUser security=private{on_the_user} authentication-protocol=SHA1 "
    'authentication-password="fakeAuth123" encryption-protocol=AES '
    'encryption-password="fakePriv123"\n'
    "{limit}"
)


def _with(text: str, **words: str) -> str:
    """*text* with *words* put in, its ``{limit}`` left for later."""
    for name, word in words.items():
        text = text.replace("{" + name + "}", word)
    return text


_ROS = _with(_ROUTEROS, on_the_user="")
_ROS_ON = "/snmp\nset enabled=yes\n"
_FOS_ON = _with(_SYSINFO, status="enable")

LIMITED: dict[str, Limited] = {
    "EOS: a list over SNMP": Limited(
        "arista_eos", _EOS, "snmp-server ipv4 access-list MGMT\n",
        ("snmp-server community: 1 ", "snmp-server user: 1 "),
    ),
    # One address family alone is a limit: what the other may ask, no
    # reader says.
    "EOS: a list of IPv6 hosts alone": Limited(
        "arista_eos", _EOS, "snmp-server ipv6 access-list SIX\n",
        ("snmp-server community: 1 ", "snmp-server user: 1 "),
    ),
    "EOS: a list in the default VRF beside a VRF with none": Limited(
        "arista_eos", _EOS,
        "snmp-server vrf OPS\nsnmp-server ipv4 access-list MGMT vrf default\n",
        ("snmp-server community: 1 ", "snmp-server user: 1 "),
    ),
    "EOS: another VRF only": Limited(
        "arista_eos", _EOS, "no snmp-server vrf default\nsnmp-server vrf OPS\n",
        ("snmp-server community: 1 ", "snmp-server vrf: 1 trap host(s) and 1 SNMPv3 user(s) "),
    ),
    "EOS: off in the default VRF, and in no other": Limited(
        "arista_eos", _EOS, "no snmp-server vrf default\n",
        ("disabled: SNMP is switched off on the source (no snmp-server vrf default): "
         "1 community(ies), 1 SNMPv3 user(s) and 1 trap host(s) ",),
    ),
    "NX-OS: an ACL on the user's own line": Limited(
        "cisco_nxos", _NXOS, "snmp-server user fakeUser use-ipv4acl MGMT\n",
        ("snmp-server user: 1 ",), community_stays=True,
    ),
    "NX-OS: SNMP off": Limited(
        "cisco_nxos", _NXOS, "no snmp-server protocol enable\n",
        ("disabled: SNMP is switched off on the source (no snmp-server protocol enable): "
         "1 community(ies), 1 SNMPv3 user(s) and 1 trap host(s) ",),
        without="no snmp-server protocol enable\nsnmp-server protocol enable\n",
    ),
    "IOS XR: SNMP from named peers": Limited(
        "cisco_iosxr", _IOSXR, _with(_PEERS, protocol="SNMP"),
        ("snmp-server community: 1 ",),
        # No limit by host.  It is one by interface, which a row says
        # (IN_PART): the router answers SNMP on the management Ethernet
        # alone then.
        without=_with(_PEERS, protocol="SSH"),
    ),
    "IOS XR: every protocol from named peers": Limited(
        "cisco_iosxr", _IOSXR, _with(_PEERS, protocol="all"), ("snmp-server community: 1 ",),
    ),
    "Junos: the SNMP process off": Limited(
        "juniper_junos", _JUNOS, "set system processes snmp disable\n",
        ("disabled: SNMP is switched off on the source (`system processes snmp disable`): "
         "1 community(ies), 1 SNMPv3 user(s) ",),
        without="set system processes ntp disable\n",
    ),
    "AOS-CX: SNMPv3 only": Limited(
        "aruba_aoscx", _AOSCX, "snmp-server snmpv3-only\n",
        ("snmp-server community: 1 ",), user_stays=True,
        without="snmp-server snmpv3-only\nno snmp-server snmpv3-only\n",
    ),
    "AOS-S: SNMPv3 only": Limited(
        "aruba_aoss", _with(_AOSS, access="operator"), "snmpv3 only\n",
        ("snmp-server community: 1 ",), user_stays=True,
        without="snmpv3 only\nno snmpv3 only\n",
    ),
    "AOS-S: the hosts that may manage it": Limited(
        "aruba_aoss", _AOSS_HOST, "ip authorized-managers 192.0.2.0 255.255.255.0 access manager\n",
        _AOSS_LISTED,
        without=(
            "ip authorized-managers 192.0.2.0 255.255.255.0 access manager access-method ssh\n"
            "ip authorized-managers 192.0.2.0 255.255.255.0 access-method telnet\n"
            "ip authorized-managers 192.0.2.9 access-method web\n"
            "ipv6 authorized-managers 2001:db8::9 access-method tftp\n"
        ),
    ),
    "AOS-S: every method named": Limited(
        "aruba_aoss", _AOSS_HOST, "ip authorized-managers 192.0.2.9 access operator access-method all\n",
        _AOSS_LISTED,
    ),
    "AOS-S: SNMP named behind another method": Limited(
        "aruba_aoss", _AOSS_HOST,
        "ip authorized-managers 192.0.2.9 access-method ssh\n"
        "ip authorized-managers 192.0.2.9 access-method snmp\n",
        _AOSS_LISTED,
    ),
    "AOS-S: the IPv6 hosts that may manage it": Limited(
        "aruba_aoss", _AOSS_HOST, "ipv6 authorized-managers 2001:db8::9 access manager\n",
        _AOSS_LISTED,
    ),
    "FortiOS: no status line": Limited(
        "fortigate_cli", _FORTIOS, "",
        ("disabled: SNMP counts as switched off, because the text has no "
         "`set status enable` under `config system snmp sysinfo` (if it is on, add ",),
        without=_FOS_ON,
    ),
    "FortiOS: status disable": Limited(
        "fortigate_cli", _FORTIOS, _with(_SYSINFO, status="disable"),
        ("disabled: SNMP is switched off on the source (`set status disable`",),
        without=_FOS_ON,
    ),
    "FortiOS: a view on the user": Limited(
        "fortigate_cli",
        _FOS_ON + _FORTIOS.replace("edit \"fakeUser\"\n", "edit \"fakeUser\"\n{limit}")
        .replace("end\n{limit}", "end\n", 1),
        '        set mib-view "V"\n',
        ("config system snmp user: 1 ",), community_stays=True,
    ),
    "FortiOS: a user that may ask nothing": Limited(
        "fortigate_cli",
        _FOS_ON + _FORTIOS.replace("edit \"fakeUser\"\n", "edit \"fakeUser\"\n{limit}")
        .replace("end\n{limit}", "end\n", 1),
        "        set queries disable\n",
        ("config system snmp user: 1 ",), community_stays=True,
        without="        set queries enable\n",
    ),
    "RouterOS: no enabled=yes": Limited(
        "mikrotik_routeros", _ROS, "",
        ("disabled: SNMP counts as switched off, because the text has no "
         "`enabled=yes` under `/snmp` (if it is on, add ",),
        without=_ROS_ON,
    ),
    "RouterOS: enabled=no": Limited(
        "mikrotik_routeros", _ROS, "/snmp\nset enabled=no\n",
        ("disabled: SNMP is switched off on the source (`enabled=no` under `/snmp`)",),
        without=_ROS_ON,
    ),
    "RouterOS: another VRF": Limited(
        "mikrotik_routeros", _ROS, "/snmp\nset enabled=yes vrf=OPS\n",
        ("/snmp community: 1 community(ies) ", "/snmp set vrf: 0 trap host(s) and 1 "),
        without="/snmp\nset enabled=yes vrf=main\n",
    ),
    "RouterOS: addresses on the user": Limited(
        "mikrotik_routeros",
        _with(_ROUTEROS, limit=_ROS_ON).replace("{on_the_user}", "{limit}"),
        " addresses=192.0.2.0/24",
        ("/snmp community: 1 SNMPv3 user(s) ",), community_stays=True,
        without=" addresses=::/0",
    ),
    "RouterOS: a user with no read access": Limited(
        "mikrotik_routeros",
        _with(_ROUTEROS, limit=_ROS_ON).replace("{on_the_user}", "{limit}"),
        " read-access=no",
        ("/snmp community: 1 SNMPv3 user(s) ",), community_stays=True,
        without=" read-access=yes",
    ),
}

#: The targets with no form for a community answered to every host.
ANSWERS_NO_ONE_BY_IT = {"fortigate_cli"}


def _job(source: str, target: str, text: str):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


@pytest.mark.parametrize("case", sorted(LIMITED))
class TestWhatTheSourceLimits:

    def test_no_output_holds_what_is_limited(self, case: str) -> None:
        """The target may be the source's own platform: the statement is
        not written there either, so the rule is the same."""
        limited = LIMITED[case]
        for target in PUBLIC:
            job = _job(limited.codec, target, _with(limited.text, limit=limited.limit))
            out = job.rendered or ""
            if not limited.community_stays:
                assert COMMUNITY not in out, target
            if not limited.user_stays:
                # No line names a user that is not written: the host sent
                # notifications as it is gone with it.
                assert USER not in out, target
                assert V3_HOST not in out, target

    def test_the_same_text_without_it_is_written(self, case: str) -> None:
        limited = LIMITED[case]
        text = _with(limited.text, limit=limited.without)
        outputs = {t: _job(limited.codec, t, text).rendered or "" for t in PUBLIC}
        assert {t for t in PUBLIC if COMMUNITY not in outputs[t]} <= ANSWERS_NO_ONE_BY_IT
        if USER in text:
            assert len([t for t in PUBLIC if USER in outputs[t]]) >= 9
        if V3_HOST in text:
            assert V3_HOST in outputs[limited.codec]

    def test_a_row_says_it_and_shows_no_name(self, case: str) -> None:
        limited = LIMITED[case]
        tree = get_codec(limited.codec).parse(_with(limited.text, limit=limited.limit))
        rows = tree.dropped_tier3_sections
        for said in limited.rows:
            assert len([row for row in rows if row.startswith(said)]) == 1, rows
        assert [row for row in rows if any(secret in row for secret in SECRETS)] == []
        open_tree = get_codec(limited.codec).parse(_with(limited.text, limit=limited.without))
        assert not [
            row for row in open_tree.dropped_tier3_sections if row.startswith(limited.rows)
        ]


def test_a_text_that_is_all_switched_off_is_not_completed() -> None:
    """A row of what the source does not run is no sign that the text was
    read: such a job is not ``completed``."""
    text = "/snmp community\nset [ find default=yes ] name=fakeComm\n"
    assert _job("mikrotik_routeros", "arista_eos", text).status is not MigrationJobStatus.completed
    job = _job("mikrotik_routeros", "arista_eos", _ROS_ON + text)
    assert job.status is MigrationJobStatus.completed


@pytest.mark.parametrize(("codec", "text", "line"), [
    (
        "fortigate_cli",
        'config system snmp community\n    edit 1\n        set name "fakeComm"\n'
        "        config hosts\n            edit 1\n"
        "                set ip 0.0.0.0 0.0.0.0\n            next\n        end\n"
        "    next\nend\n",
        "`set status enable` under `config system snmp sysinfo`",
    ),
    (
        "mikrotik_routeros",
        "/snmp community\nset [ find default=yes ] name=fakeComm\n",
        "`enabled=yes` under `/snmp`",
    ),
])
def test_a_text_of_communities_only_names_the_line_it_lacks(
    codec: str, text: str, line: str,
) -> None:
    """One block pasted by itself is a config of the vendor chosen: the
    first sentence says which line is missing, not "another vendor"."""
    job = _job(codec, "arista_eos", text)
    assert job.status is MigrationJobStatus.partial
    assert job.error.startswith(f"Nothing was translated: SNMP counts as switched off, because the text has no {line}")
    assert "most likely" not in job.error and "nothing else was recognized" not in job.error
    assert not [secret for secret in SECRETS if secret in job.error]


# ---------------------------------------------------------------------------
# A trap host is sent traps, and asks nothing
# ---------------------------------------------------------------------------

#: The targets whose host line names a community and makes none.  Cisco
#: documents IOS inserting a host line's community as one of the
#: switch's; of these seven no page read says it, so their line stands on
#: that absence and on what each vendor calls the word: the community the
#: notification is sent with.
ONLY_NAMES_WHAT_IT_SENDS = (
    "arista_eos", "aruba_aoscx", "aruba_aoss", "cisco_nxos", "dell_os10",
    "juniper_junos", "vyos",
)


@pytest.mark.parametrize("target", ONLY_NAMES_WHAT_IT_SENDS)
def test_a_host_kept_beside_a_limited_community_opens_none(target: str) -> None:
    """Who may ASK is limited; the traps are still sent.  The host line
    is kept, with the community, and the target's own parser finds the
    host there and no community."""
    text = (
        "hostname r1\nsnmp-server ipv4 access-list MGMT\n"
        "snmp-server community fakeComm ro\n"
        "snmp-server host 192.0.2.31 version 2c fakeComm\n"
    )
    job = _job("arista_eos", target, text)
    snmp = get_codec(target).parse(job.rendered).snmp
    assert [host.address for host in snmp.trap_hosts] == ["192.0.2.31"]
    assert snmp.communities == []


@pytest.mark.parametrize("target", sorted(set(PUBLIC) - set(ONLY_NAMES_WHAT_IT_SENDS)))
def test_the_other_targets_name_no_community_for_such_a_host(target: str) -> None:
    text = (
        "hostname r1\nsnmp-server ipv4 access-list MGMT\n"
        "snmp-server community fakeComm ro\n"
        "snmp-server host 192.0.2.31 version 2c fakeComm\n"
    )
    assert COMMUNITY not in (_job("arista_eos", target, text).rendered or "")


# ---------------------------------------------------------------------------
# A target that answers with nothing written
# ---------------------------------------------------------------------------


def _tree(*, user: bool = False, host: bool = False) -> CanonicalIntent:
    return CanonicalIntent(hostname="r1", source_vendor="arista_eos", snmp=CanonicalSNMP(
        location="here",
        v3_users=[CanonicalSNMPv3User(
            name=USER, group="network-operator", auth_protocol="sha",
            auth_passphrase="fakeAuth123", priv_protocol="aes128",
            priv_passphrase="fakePriv123",
        )] if user else [],
        trap_hosts=[
            CanonicalSNMPTrapHost(address="192.0.2.31", community="fakeTrap"),
        ] if host else [],
    ))


class TestABuiltInCommunity:
    """RouterOS (``public``, in the record ``find default=yes``) and
    AOS-CX (``public``, until another is made) answer a community nobody
    wrote.  An output that turns SNMP on and writes none closes it."""

    ROUTEROS_OFF = "set [ find default=yes ] disabled=yes"
    AOSCX_OFF = "snmp-server snmpv3-only"

    @pytest.mark.parametrize("with_what", [{"user": True}, {"host": True}, {}])
    def test_routeros(self, with_what: dict[str, bool]) -> None:
        codec = get_codec("mikrotik_routeros")
        out = codec.render(_tree(**with_what))
        lines = out.splitlines()
        assert "set enabled=yes" in out
        assert lines.count(self.ROUTEROS_OFF) == 1
        assert lines.index(self.ROUTEROS_OFF) > lines.index("/snmp community")
        assert codec.parse(out).snmp.communities == []

    def test_routeros_with_a_community_gives_it_the_record(self) -> None:
        out = _job("arista_eos", "mikrotik_routeros", _with(_EOS, limit="")).rendered
        assert self.ROUTEROS_OFF not in out
        assert re.search(r"^set \[ find default=yes \] .*name=fakeComm", out, re.MULTILINE)

    def test_routeros_closes_it_by_what_was_written(self) -> None:
        """A community RouterOS cannot hold, the only one, is left out
        before the render: the record is closed all the same.  Beside one
        it can hold, that one takes the record, whichever comes first."""
        two = CanonicalSNMPCommunity(
            community=COMMUNITY, clients=["192.0.2.0/25", "198.51.100.0/25"],
        )
        tree = _tree()
        tree.snmp.communities = [two]
        codec = get_codec("mikrotik_routeros")
        out = codec.render(tree)
        assert COMMUNITY not in out and out.splitlines().count(self.ROUTEROS_OFF) == 1
        tree.snmp.communities = [two, CanonicalSNMPCommunity(community="fakeOther")]
        out = codec.render(tree)
        assert COMMUNITY not in out and self.ROUTEROS_OFF not in out
        assert "set [ find default=yes ] name=fakeOther" in out.splitlines()

    @pytest.mark.parametrize("source", ["vyos", "mikrotik_routeros"])
    def test_routeros_with_trap_hosts_says_what_to_check(self, source: str) -> None:
        """Whether traps are sent as a record that is switched off is on
        no page read: the comment line says so, and holds the job."""
        text = {
            "vyos": "set system host-name r1\nset service snmp trap-target 192.0.2.31\n",
            "mikrotik_routeros": (
                "/system identity\nset name=r1\n/snmp community\n"
                "set [ find default=yes ] disabled=yes\n"
                "/snmp\nset enabled=yes trap-target=192.0.2.31\n"
            ),
        }[source]
        job = _job(source, "mikrotik_routeros", text)
        lines = job.rendered.splitlines()
        assert "set enabled=yes trap-target=192.0.2.31" in lines
        [said] = [line for line in lines if "check that they arrive" in line]
        assert lines[lines.index(said) + 1] == self.ROUTEROS_OFF
        assert job.status is MigrationJobStatus.partial
        assert [w for w in job.warnings if "check that they arrive" in w]

    def test_aoscx_with_users_only(self) -> None:
        codec = get_codec("aruba_aoscx")
        lines = codec.render(_tree(user=True)).splitlines()
        assert lines.count(self.AOSCX_OFF) == 1 and "snmp-server vrf default" in lines
        [said] = [line for line in lines if line.startswith("! " + self.AOSCX_OFF)]
        assert "before 10.10" in said and "configure a community of your own" in said
        assert "trap hosts" not in said

    def test_aoscx_with_trap_hosts_says_what_to_check(self) -> None:
        """Whether v1/v2c traps are sent under the line is on no page
        read: the comment line says so, and holds the job."""
        text = (
            "hostname r1\nsnmp-server ipv4 access-list MGMT\n"
            "snmp-server community fakeComm ro\n"
            "snmp-server host 192.0.2.31 version 2c fakeComm\n"
        )
        job = _job("arista_eos", "aruba_aoscx", text)
        lines = job.rendered.splitlines()
        assert self.AOSCX_OFF in lines
        [said] = [line for line in lines if line.startswith("! " + self.AOSCX_OFF)]
        assert "check that they arrive" in said
        assert job.status is MigrationJobStatus.partial
        assert [w for w in job.warnings if "check that they arrive" in w]

    def test_aoscx_with_a_community_or_with_no_snmp(self) -> None:
        with_one = _job("arista_eos", "aruba_aoscx", _with(_EOS, limit="")).rendered
        assert self.AOSCX_OFF not in with_one
        nothing = get_codec("aruba_aoscx").render(_tree())
        assert self.AOSCX_OFF not in nothing and "snmp-server vrf" not in nothing


# ---------------------------------------------------------------------------
# What is said, and limits nothing here
# ---------------------------------------------------------------------------

_IOS = "hostname r1\n{limit}snmp-server community fakeComm RO\n"

#: A statement the tree has no form for, whose community is written all
#: the same: what it does is a doubt, or limits an interface only.  The
#: row says what the output does and what to do.
SAID: dict[str, tuple[str, str, str]] = {
    "IOS-XE: no snmp-server beside a community": (
        "cisco_iosxe_cli", _with(_IOS, limit="no snmp-server\n"),
        "no snmp-server: SNMP may be switched off on the source",
    ),
    "EOS: no snmp-server beside a community": (
        "arista_eos", _with(_EOS, limit="no snmp-server\n"),
        "no snmp-server: SNMP may be switched off on the source",
    ),
    "Junos: the interfaces it answers on": (
        "juniper_junos", _with(_JUNOS, limit="set snmp interface ge-0/0/0.0\n"),
        "set snmp interface (the source answers SNMP on the interfaces it names only",
    ),
    "AOS-S: no snmp-server enable": (
        "aruba_aoss", _with(_AOSS, access="operator", limit="no snmp-server enable\n"),
        "no snmp-server enable (SNMP may be switched off on the source",
    ),
    "AOS-S: the hosts that may manage it by SSH": (
        "aruba_aoss", _with(
            _AOSS, access="operator",
            limit="ip authorized-managers 192.0.2.0 255.255.255.0 access-method ssh\n",
        ),
        "ip authorized-managers (the hosts that may manage the source; ",
    ),
}


#: A limit by interface or by the switch's own address: what it limits
#: is translated, and a row says where the source answers.  The text,
#: how the row begins, and the same text with no such limit.
IN_PART = {
    "VyOS: a listen address": (
        "vyos", "set system host-name r1\nset service snmp community fakeComm authorization ro\n",
        "set service snmp listen-address 192.0.2.1\n",
        "service snmp listen-address: the source answers SNMP at the addresses it names only, ",
        "",
    ),
    "VyOS: a listen address with its port": (
        "vyos", "set system host-name r1\nset service snmp community fakeComm authorization ro\n",
        "set service snmp listen-address 192.0.2.1 port 161\n",
        "service snmp listen-address: the source answers SNMP at the addresses it names only, ",
        "",
    ),
    "VyOS: a listen address in braces": (
        "vyos",
        "system {\n    host-name r1\n}\nservice {\n    snmp {\n"
        "        community fakeComm {\n            authorization ro\n        }\n{limit}    }\n}\n",
        "        listen-address 192.0.2.1 {\n            port 161\n        }\n",
        "service snmp listen-address: the source answers SNMP at the addresses it names only, ",
        "",
    ),
    "IOS XR: SNMP on one interface": (
        "cisco_iosxr", _IOSXR, _INTERFACES.replace("{which}", "TenGigE0/0/0/0").replace("{what}", "SNMP"),
        "control-plane management-plane: the source answers SNMP on the interfaces ",
        _INTERFACES.replace("{which}", "all").replace("{what}", "SNMP"),
    ),
    "IOS XR: SSH on every interface, SNMP on none": (
        "cisco_iosxr", _IOSXR, _INTERFACES.replace("{which}", "all").replace("{what}", "SSH"),
        "control-plane management-plane: the source answers SNMP on the interfaces ",
        _INTERFACES.replace("{which}", "all").replace("{what}", "all"),
    ),
}


@pytest.mark.parametrize("case", sorted(IN_PART))
def test_a_limit_by_interface_is_said(case: str) -> None:
    """The community is in the output, a row says where the source
    answers it, and a text with no such limit has no such row."""
    codec, text, limit, row, without = IN_PART[case]
    whole = text if "{limit}" in text else text + "{limit}"
    job = _job(codec, "arista_eos", whole.replace("{limit}", limit))
    [said] = [r for r in job.dropped_tier3_sections if r.startswith(row)]
    assert "limit SNMP on the target in the same way" in said
    assert COMMUNITY in job.rendered and not any(s in said for s in SECRETS)
    assert "192.0.2" not in said
    other = _job(codec, "arista_eos", whole.replace("{limit}", without))
    assert COMMUNITY in other.rendered
    assert not [r for r in other.dropped_tier3_sections if "answers SNMP" in r]


@pytest.mark.parametrize("access", ["ping https snmp", "ping"])
def test_fortios_answers_where_an_interface_lists_it(access: str) -> None:
    """FortiOS answers SNMP nowhere by itself, so its row is there for
    every text whose SNMP is on, with the number of interfaces."""
    interface = (
        'config system interface\n    edit "port1"\n'
        f"        set ip 192.0.2.1 255.255.255.0\n        set allowaccess {access}\n    next\nend\n"
    )
    text = _with(_FORTIOS, limit=interface + _FOS_ON)
    job = _job("fortigate_cli", "arista_eos", text)
    [said] = [r for r in job.dropped_tier3_sections if "answers SNMP" in r]
    count = int("snmp" in access)
    assert said.startswith("config system interface / set allowaccess: ")
    assert f"on the interfaces that list snmp ({count} in this text) only" in said
    assert COMMUNITY in job.rendered
    off = _job("fortigate_cli", "arista_eos", _with(_FORTIOS, limit=interface))
    assert not [r for r in off.dropped_tier3_sections if "answers SNMP" in r]


@pytest.mark.parametrize("case", sorted(SAID))
def test_a_statement_that_may_limit_is_said(case: str) -> None:
    codec, text, row = SAID[case]
    job = _job(codec, "cisco_iosxe_cli", text)
    assert COMMUNITY in job.rendered
    assert len([r for r in job.dropped_tier3_sections if r.startswith(row)]) == 1


def test_aoss_restricted_access_reads_and_does_not_write() -> None:
    """``snmpv3 restricted-access``: SNMPv1 and SNMPv2c messages "read
    only".  A community of write access is translated without it."""
    codec = get_codec("aruba_aoss")
    text = _with(_AOSS, access="manager unrestricted")
    wrote = codec.parse(_with(text, limit=""))
    assert [c.read_write for c in wrote.snmp.communities] == [True]
    tree = codec.parse(_with(text, limit="snmpv3 restricted-access\n"))
    assert [c.read_write for c in tree.snmp.communities] == [False]
    said = "snmpv3 restricted-access: 1 community(ies) with write access"
    assert len([r for r in tree.dropped_tier3_sections if r.startswith(said)]) == 1
    assert not [r for r in wrote.dropped_tier3_sections if r.startswith(said)]


@pytest.mark.parametrize("opened", ["vlan 20\nname fakeVlan\n", "interface 1\nname fakePort\n"])
@pytest.mark.parametrize(("limit", "left", "row"), [
    ("snmpv3 only", [], "snmp-server community: 1 "),
    ("snmpv3 restricted-access", [(COMMUNITY, False)],
     "snmpv3 restricted-access: 1 community(ies) with write access"),
])
def test_aoss_reads_the_statement_after_a_stanza_left_open(
    limit: str, left: list[tuple[str, bool]], row: str, opened: str,
) -> None:
    """A text whose indentation is lost, with no ``exit``: the statement
    ends the stanza before it, as each line the top reads does, and is
    no line of that stanza."""
    codec = get_codec("aruba_aoss")
    text = _with(_AOSS, access="manager unrestricted", limit=opened + "{limit}")
    beside = codec.parse(_with(text, limit=""))
    assert [(c.community, c.read_write) for c in beside.snmp.communities] == [(COMMUNITY, True)]
    tree = codec.parse(_with(text, limit=limit + "\n"))
    assert [(c.community, c.read_write) for c in tree.snmp.communities] == left
    assert len([r for r in tree.dropped_tier3_sections if r.startswith(row)]) == 1
    assert not [r for r in beside.dropped_tier3_sections if r.startswith(row)]
