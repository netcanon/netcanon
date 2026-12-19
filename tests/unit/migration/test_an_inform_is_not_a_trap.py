"""A host sent SNMP informs is not read as a host sent traps.

A host line says which kind of notification its host is sent: traps,
which the device sends once and nothing acknowledges, or informs, which
the host acknowledges and the device sends again until it does (Cisco:
``[traps | informs]``, "If no keyword is specified, traps are sent";
AOS-CX ``{trap | inform}``; AOS-S ``[inform ...]`` after the community).
The tree holds a host as an address and what it is sent with, and no kind
of notification.  Up to 0.8.1 eight parsers -- IOS-XE (CLI and NETCONF),
NX-OS, EOS, IOS XR, AOS-CX, AOS-S and OS10 -- read an inform host as a
trap host, and every target wrote it as one, in jobs that said nothing:
the receiver was then sent traps nothing acknowledged, where the source
sent informs until the receiver had them.  And a device that sends one
host traps and informs with one community (a committed IOS-XE config
does) was two equal trap hosts.  The Junos and VyOS parsers already left
an inform out, in a row.

Now each of those parsers leaves an inform host out, and a row of the
parse says so (``host_line_sends_informs`` in
``netcanon/migration/codecs/_helpers.py`` for the Cisco-style lines).
Each grammar's lines are typed below by hand: a host sent traps and a
host sent informs, with one community.  Each source is parsed, and goes
onto every public codec, whose OUTPUT is read as text for the inform
host's address.  The check is handed the parser that reads an inform as
a trap, and has to fail.  Carrying an inform as an inform is another
change: the tree would need the kind of notification.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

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
#: line, typed by hand: a host sent traps, then a host sent informs.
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
        f'snmp-server host {INFORMS} community "{COMMUNITY}" inform retries 3\n'
    ),
}

#: The parsers that read a host's kind of notification elsewhere and
#: already left an inform out, each in a row of its own tests.
ALREADY_LEFT_OUT = {
    "juniper_junos": "a `type inform` notify entry (test_a_v3_trap_host_is_read_whole)",
    "vyos": "a `trap-target` of type inform (test_a_v3_trap_target_is_read_whole)",
}


def _hosts(codec: str, text: str) -> list[str]:
    tree = get_codec(codec).parse(text)
    return [host.address for host in (tree.snmp.trap_hosts if tree.snmp else [])]


def _rows(codec: str, text: str) -> list[str]:
    return list(get_codec(codec).parse(text).dropped_tier3_sections)


def test_the_grammars_are_the_ones_that_name_the_kind() -> None:
    assert sorted(SOURCES) == sorted({
        "arista_eos", "aruba_aoscx", "aruba_aoss", "cisco_iosxe",
        "cisco_iosxe_cli", "cisco_iosxr", "cisco_nxos", "dell_os10",
    })
    assert not set(SOURCES) & set(ALREADY_LEFT_OUT)


@pytest.mark.parametrize("codec", sorted(SOURCES))
def test_the_trap_host_is_read_and_the_inform_host_is_not(codec: str) -> None:
    assert _hosts(codec, SOURCES[codec]) == [TRAPS]


@pytest.mark.parametrize("codec", sorted(SOURCES))
def test_the_inform_host_is_said_in_a_row_that_shows_no_value(codec: str) -> None:
    text = SOURCES[codec]
    without = re.sub(rf"^.*{re.escape(INFORMS)}.*\n", "", text, flags=re.MULTILINE)
    rows = _rows(codec, text)
    said = [row for row in rows if row.startswith("snmp-server host")]
    assert said, rows
    assert said != [row for row in _rows(codec, without) if row.startswith("snmp-server host")]
    assert not [row for row in rows if INFORMS in row or COMMUNITY in row]


@pytest.mark.parametrize("target", PUBLIC)
@pytest.mark.parametrize("source", sorted(SOURCES))
def test_no_target_writes_the_inform_host(source: str, target: str) -> None:
    job = run_plan(get_codec(source), get_codec(target), SOURCES[source])
    assert job.rendered is not None, job.error
    assert INFORMS not in job.rendered


@pytest.mark.parametrize("codec", ["cisco_iosxe_cli", "cisco_nxos", "arista_eos", "dell_os10"])
def test_the_check_fails_where_an_inform_is_read_as_a_trap(
    codec: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Handed the shared reader as it was, the check sees the inform."""
    monkeypatch.setattr(_helpers, "host_line_sends_informs", lambda rest: False)
    assert _hosts(codec, SOURCES[codec]) == [TRAPS, INFORMS]


def test_a_committed_config_that_sends_one_host_both_is_one_host() -> None:
    """A committed IOS-XE config sends one host traps and informs with
    one community: one host, sent traps, and the inform line a row."""
    path = Path(__file__).parents[2] / "fixtures/real/cisco_iosxe/batfish_cisco_snmp.txt"
    text = path.read_text(encoding="utf-8")
    both = re.findall(
        r"^snmp-server host (\S+) informs version 2c (\S+)[ \t]*$", text, re.MULTILINE,
    )
    assert both
    tree = get_codec("cisco_iosxe_cli").parse(text)
    hosts = [(host.address, host.community) for host in tree.snmp.trap_hosts]
    for pair in both:
        traps = re.findall(
            rf"^snmp-server host {re.escape(pair[0])} version 2c {re.escape(pair[1])}[ \t]*$",
            text, re.MULTILINE,
        )
        assert hosts.count(pair) == len(traps) == 1
