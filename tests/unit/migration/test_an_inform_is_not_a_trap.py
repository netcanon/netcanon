"""A host sent SNMP informs is carried as one, and is never a trap host.

A host line says which kind of notification its host is sent: traps,
which the device sends once and nothing acknowledges, or informs, which
the host acknowledges and the device sends again until it does (Cisco:
``[traps | informs]``, "If no keyword is specified, traps are sent";
AOS-CX ``{trap | inform}``; AOS-S ``[inform ...]`` after the community).
Up to 0.8.2 the tree held no kind, eight parsers read an inform host as
a trap host, and every target wrote it as one, in jobs that said
nothing.  Then each of them left an inform out, in a row.  Now the tree
holds the kind (``CanonicalSNMPTrapHost.notification``): a v1/v2c host
sent informs is read as one, written as one by every target that has a
form for it, and said in a review line, with no host written, by every
target that has none -- the job is then ``partial``.

An SNMPv3 inform is not in the tree: it is sent as a user of the
RECEIVER's engine (the receiver is authoritative for a notification it
acknowledges, RFC 3414), whose keys the tree does not hold, so a v3
inform line stays a row on every parser, and the model refuses one.

Each grammar's lines are typed below by hand, and so is each target's
line for a host sent informs: the OUTPUT is read as text for that line,
and with the target's own parser.  The checks are handed a reader that
reads an inform as a trap, and have to fail.
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPTrapHost,
)
from netcanon.migration.codecs import _helpers
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

PUBLIC = sorted(list_public_codecs())

#: The host sent traps, and the host sent informs.
TRAPS = "192.0.2.71"
INFORMS = "192.0.2.72"
COMMUNITY = "fakeComm"

_NETCONF = (
    '<data xmlns="urn:ietf:params:xml:ns:netconf:base:1.0">\n'
    '  <interfaces xmlns="http://openconfig.net/yang/interfaces">\n'
    "    <interface><name>GigabitEthernet1</name>"
    "<config><name>GigabitEthernet1</name></config></interface>\n"
    "  </interfaces>\n"
    '  <native xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-native">\n'
    "    <snmp-server>\n"
    '      <community-config xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-snmp">'
    f"<name>{COMMUNITY}</name></community-config>\n"
    '      <host xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-snmp">'
    f"<ip-address>{TRAPS}</ip-address>"
    f"<community-or-user>{COMMUNITY}</community-or-user></host>\n"
    '      <host xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-snmp">'
    f"<ip-address>{INFORMS}</ip-address>"
    f"<community-or-user>{COMMUNITY}</community-or-user><informs/></host>\n"
    "    </snmp-server>\n"
    "  </native>\n"
    "</data>\n"
)

#: Each grammar that names a host's kind of notification on its host
#: line, typed by hand: a host sent traps, then a host sent v2c informs.
SOURCES: dict[str, str] = {
    "cisco_iosxe_cli": (
        "hostname r1\n"
        f"snmp-server community {COMMUNITY} RO\n"
        f"snmp-server host {TRAPS} version 2c {COMMUNITY}\n"
        f"snmp-server host {INFORMS} informs version 2c {COMMUNITY}\n"
    ),
    "cisco_iosxe": _NETCONF,
    "cisco_nxos": (
        "hostname r1\n"
        f"snmp-server community {COMMUNITY} group network-operator\n"
        f"snmp-server host {TRAPS} traps version 2c {COMMUNITY}\n"
        f"snmp-server host {INFORMS} informs version 2c {COMMUNITY}\n"
    ),
    "arista_eos": (
        "hostname r1\n"
        f"snmp-server community {COMMUNITY} ro\n"
        f"snmp-server host {TRAPS} version 2c {COMMUNITY}\n"
        f"snmp-server host {INFORMS} vrf default informs version 2c {COMMUNITY}\n"
    ),
    "dell_os10": (
        "hostname r1\n"
        f"snmp-server community {COMMUNITY} ro\n"
        f"snmp-server host {TRAPS} traps version 2c {COMMUNITY}\n"
        f"snmp-server host {INFORMS} informs version 2c {COMMUNITY}\n"
    ),
    # A host is read where its line states port 162 (the reference gives
    # 161 as the default).
    "cisco_iosxr": (
        "hostname r1\n"
        f"snmp-server community {COMMUNITY} RO\n"
        f"snmp-server host {TRAPS} traps version 2c {COMMUNITY} udp-port 162\n"
        f"snmp-server host {INFORMS} informs version 2c {COMMUNITY} udp-port 162\n"
    ),
    "aruba_aoscx": (
        "hostname r1\n"
        "snmp-server vrf default\n"
        f"snmp-server community {COMMUNITY}\n"
        f"snmp-server host {TRAPS} trap version v2c community {COMMUNITY}\n"
        f"snmp-server host {INFORMS} inform version v2c community {COMMUNITY}\n"
    ),
    "aruba_aoss": (
        'hostname "r1"\n'
        f'snmp-server community "{COMMUNITY}" operator\n'
        f'snmp-server host {TRAPS} community "{COMMUNITY}"\n'
        f'snmp-server host {INFORMS} community "{COMMUNITY}" inform\n'
    ),
}

#: Each target's own line for the host sent informs, typed by hand from
#: its vendor's grammar.
INFORM_LINE: dict[str, str] = {
    "cisco_iosxe_cli": f"snmp-server host {INFORMS} informs version 2c {COMMUNITY}",
    "cisco_nxos": f"snmp-server host {INFORMS} informs version 2c {COMMUNITY}",
    "arista_eos": f"snmp-server host {INFORMS} informs version 2c {COMMUNITY}",
    "dell_os10": f"snmp-server host {INFORMS} informs version 2c {COMMUNITY}",
    "cisco_iosxr": (
        f"snmp-server host {INFORMS} informs version 2c {COMMUNITY} udp-port 162"
    ),
    "aruba_aoscx": (
        f"snmp-server host {INFORMS} inform version v2c community {COMMUNITY}"
    ),
    "aruba_aoss": f'snmp-server host {INFORMS} community "{COMMUNITY}" inform',
}

#: The targets with no form for a host sent v1/v2c informs, each with
#: why: the host is a review line, and no host is written.
NO_INFORM: dict[str, str] = {
    "cisco_iosxe": "where an informs leaf goes in an ip-community entry is not established",
    "fortigate_cli": "a community's hosts are sent traps",
    "juniper_junos": "a trap group's targets are sent traps; an inform is SNMPv3 only",
    "mikrotik_routeros": "a trap target is sent traps",
    "opnsense": "its SNMP plugin has no setting for a trap host",
    "vyos": "a v2c trap target is sent traps; an inform is SNMPv3 only",
}

#: SNMPv3 inform lines, which every parser leaves out: an SNMPv3 inform
#: is sent as a user of the receiver's engine.
V3_INFORMS: dict[str, str] = dict.fromkeys(
    ("cisco_iosxe_cli", "cisco_nxos", "arista_eos", "dell_os10"),
    f"snmp-server host {INFORMS} informs version 3 priv fakeUser\n",
) | {
    "aruba_aoscx": f"snmp-server host {INFORMS} inform version v3 user fakeUser\n",
}


def _hosts(codec: str, text: str) -> list[tuple[str, str]]:
    tree = get_codec(codec).parse(text)
    hosts = tree.snmp.trap_hosts if tree.snmp else []
    return [(host.address, host.notification) for host in hosts]


def _rendered(source: str, target: str) -> str:
    job = run_plan(get_codec(source), get_codec(target), SOURCES[source])
    assert job.rendered is not None, job.error
    return job.rendered


def test_the_tables_cover_every_public_codec() -> None:
    assert sorted(SOURCES) == sorted(INFORM_LINE.keys() | {"cisco_iosxe"})
    assert sorted(INFORM_LINE.keys() | NO_INFORM.keys()) == PUBLIC
    assert not INFORM_LINE.keys() & NO_INFORM.keys()


@pytest.mark.parametrize("codec", sorted(SOURCES))
def test_the_inform_host_is_read_as_one(codec: str) -> None:
    assert _hosts(codec, SOURCES[codec]) == [(TRAPS, "trap"), (INFORMS, "inform")]


@pytest.mark.parametrize("codec", sorted(V3_INFORMS))
def test_a_v3_inform_is_a_row_and_no_host(codec: str) -> None:
    text = SOURCES[codec] + V3_INFORMS[codec]
    assert _hosts(codec, text) == [(TRAPS, "trap"), (INFORMS, "inform")]
    rows = get_codec(codec).parse(text).dropped_tier3_sections
    plain = get_codec(codec).parse(SOURCES[codec]).dropped_tier3_sections
    assert rows != plain
    assert not [row for row in rows if INFORMS in row or COMMUNITY in row]


def test_the_model_refuses_a_v3_inform() -> None:
    with pytest.raises(TypeError, match="receiver's engine"):
        CanonicalSNMPTrapHost(
            address=INFORMS, v3_user="fakeUser", security_level="priv",
            notification="inform",
        )


@pytest.mark.parametrize("target", sorted(INFORM_LINE))
@pytest.mark.parametrize("source", sorted(SOURCES))
def test_a_target_with_a_form_writes_the_inform(source: str, target: str) -> None:
    out = _rendered(source, target)
    lines = out.splitlines()
    assert INFORM_LINE[target] in [line.strip() for line in lines], out
    # The host sent traps is not written as an inform.
    assert not [
        line for line in lines
        if TRAPS in line and re.search(r"(?<!\S)informs?(?!\S)", line)
    ]
    assert _hosts(target, out) == [(TRAPS, "trap"), (INFORMS, "inform")]


@pytest.mark.parametrize("target", sorted(NO_INFORM))
@pytest.mark.parametrize("source", sorted(SOURCES))
def test_a_target_with_no_form_says_it_and_writes_no_host(
    source: str, target: str,
) -> None:
    job = run_plan(get_codec(source), get_codec(target), SOURCES[source])
    assert job.rendered is not None, job.error
    said = [line for line in job.rendered.splitlines() if INFORMS in line]
    assert said, job.rendered
    assert all("review" in line and "informs" in line for line in said), said
    assert (INFORMS, "trap") not in _hosts(target, job.rendered)
    assert (INFORMS, "inform") not in _hosts(target, job.rendered)
    assert job.status == "partial"


@pytest.mark.parametrize("codec", ["cisco_iosxe_cli", "cisco_nxos", "arista_eos", "dell_os10"])
def test_the_check_fails_where_an_inform_is_read_as_a_trap(
    codec: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Handed the shared reader as it was before the kind, the output
    has no inform line for the host, and the reading of it a trap."""
    monkeypatch.setattr(_helpers, "host_line_sends_informs", lambda rest: False)
    out = _rendered(codec, codec)
    assert INFORM_LINE[codec] not in [line.strip() for line in out.splitlines()]
    assert _hosts(codec, out) == [(TRAPS, "trap"), (INFORMS, "trap")]


#: A host line where the word after ``community`` spells a setting.
_COMMUNITY_INFORM = f"hostname \"r1\"\nsnmp-server host {TRAPS} community inform\n"


def _aoss_hosts(text: str) -> list[tuple[str, str, str]]:
    tree = get_codec("aruba_aoss").parse(text)
    hosts = tree.snmp.trap_hosts if tree.snmp else []
    return [(host.address, host.community, host.notification) for host in hosts]


def test_a_community_named_inform_is_a_community() -> None:
    """On AOS-S the word after ``community`` is the community's name,
    whatever it spells: ``community inform`` is a host sent traps with
    the community ``inform``, and ``inform`` after the community is a
    host sent informs."""
    text = _COMMUNITY_INFORM + f'snmp-server host {INFORMS} community "{COMMUNITY}" inform\n'
    assert _aoss_hosts(text) == [(TRAPS, "inform", "trap"), (INFORMS, COMMUNITY, "inform")]


def test_the_check_fails_where_the_word_after_community_is_a_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parse = importlib.import_module("netcanon.migration.codecs.aruba_aoss.parse")
    monkeypatch.setattr(parse, "_names_a_community", lambda line, host: False)
    assert _aoss_hosts(_COMMUNITY_INFORM) == [(TRAPS, "", "inform")]


@pytest.mark.parametrize(("target", "marker"), [("aruba_aoscx", "!"), ("aruba_aoss", ";")])
def test_a_comment_line_for_an_inform_host_names_inform(target: str, marker: str) -> None:
    """A host sent informs that the output cannot write (here, no
    community is known) is a comment line that names ``inform``, as
    the host's own line would."""
    tree = CanonicalIntent(hostname="r1", snmp=CanonicalSNMP(trap_hosts=[
        CanonicalSNMPTrapHost(address=INFORMS, notification="inform"),
    ]))
    out = get_codec(target).render(tree)
    head = f"{marker} snmp-server host {INFORMS} inform -- review:"
    assert [line for line in out.splitlines() if line.strip().startswith(head)], out


def test_the_doubt_line_says_informs_beside_traps() -> None:
    """A second host line for one address can be the same community
    sent informs beside traps: the line that doubts it says so, and
    does not say another community."""
    line = _helpers.second_host_line_doubted("!", f"snmp-server host {INFORMS}", "X")
    assert "informs beside traps" in line
    assert "adds a receiver or replaces the first" in line


def test_a_committed_config_that_sends_one_host_both_is_two_hosts() -> None:
    """A committed IOS-XE config sends one host traps and informs with
    one community: two hosts, one of each kind.  The community is none
    of the device's, so IOS-XE says each host in a review line, the
    inform's naming ``informs``; NX-OS writes each."""
    path = Path(__file__).parents[2] / "fixtures/real/cisco_iosxe/batfish_cisco_snmp.txt"
    text = path.read_text(encoding="utf-8")
    both = re.findall(
        r"^snmp-server host (\S+) informs version 2c (\S+)[ \t]*$", text, re.MULTILINE,
    )
    assert both
    tree = get_codec("cisco_iosxe_cli").parse(text)
    community = tree.snmp.community_of
    hosts = [
        (host.address, community(host), host.notification)
        for host in tree.snmp.trap_hosts
    ]
    for address, sent in both:
        assert hosts.count((address, sent, "inform")) == 1
        assert hosts.count((address, sent, "trap")) == 1
    ios = run_plan(get_codec("cisco_iosxe_cli"), get_codec("cisco_iosxe_cli"), text)
    nxos = run_plan(get_codec("cisco_iosxe_cli"), get_codec("cisco_nxos"), text)
    assert ios.rendered is not None and nxos.rendered is not None
    ios_lines = ios.rendered.splitlines()
    nxos_lines = nxos.rendered.splitlines()
    for address, sent in both:
        assert [
            line for line in ios_lines
            if line.startswith(f"! snmp-server host {address} informs -- review:")
        ]
        assert f"snmp-server host {address} informs version 2c {sent}" in nxos_lines
        assert f"snmp-server host {address} traps version 2c {sent}" in nxos_lines
