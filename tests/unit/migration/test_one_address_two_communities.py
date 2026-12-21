"""One address sent its traps with two SNMP communities, onto every target.

A Cisco-style source can send one address its traps with two communities
(two ``snmp-server host`` lines), and a Junos one too (two trap groups
that list it).  Whether a target keeps both is the TARGET's to say, and
its vendor says it, or no page found does:

* IOS-XE: for the same host and kind of notification, "each succeeding
  command overwrites the previous command", and only the last is in
  effect (Cisco IOS SNMP Support Command Reference, ``snmp-server
  host``, Usage Guidelines).  Two lines would say two hosts, and the
  device would keep the LAST: the address is written with the first
  host's community, and the rest is a review line, said in the job's
  warnings (``partial``).
* AOS-S: a second community name for an address already in use makes
  two entries for the same management station (HPE, ArubaOS-Switch
  16.05 Management and Configuration Guide, "SNMP Trap Receivers").
  Both are written.
* EOS, NX-OS, OS10, AOS-CX, IOS XR: no vendor page found says whether
  a second host line for one address adds a receiver or replaces the
  first.  Both are
  written, as the source holds them, under a doubt line that asks for a
  check on the device; it makes no warning.
* FortiOS, Junos: a host is a record of its community (a community
  record's host, a trap group's target), so both are written.
* RouterOS, VyOS: one community for every host, or one for a trap
  target: the first is written and the rest said (these were said
  before this module).
* OPNsense: its SNMP plugin has no setting for a trap host, so none is
  written and the address is said, once.
* IOS-XE NETCONF: the same device, and the same rule -- Cisco's native
  model is the configuration the CLI's host line makes.

Each output is read twice: as TEXT, by a reader written here for each
target's grammar, and with the target's own parser.  Each check is
handed the defect it is for and has to fail.
"""
from __future__ import annotations

import re
from typing import Any

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

ADDRESS = "192.0.2.77"
FIRST, SECOND = "fakeCommOne", "fakeCommTwo"

#: Sources that send ADDRESS its traps with FIRST and then SECOND, each
#: in its own grammar.
SOURCES = {
    "arista_eos": (
        "hostname zq\n"
        f"snmp-server community {FIRST} ro\n"
        f"snmp-server community {SECOND} ro\n"
        f"snmp-server host {ADDRESS} version 2c {FIRST}\n"
        f"snmp-server host {ADDRESS} version 2c {SECOND}\n"
    ),
    "cisco_iosxr": (
        "hostname zq\n"
        f"snmp-server community {FIRST} RO\n"
        f"snmp-server community {SECOND} RO\n"
        f"snmp-server host {ADDRESS} traps version 2c {FIRST} udp-port 162\n"
        f"snmp-server host {ADDRESS} traps version 2c {SECOND} udp-port 162\n"
    ),
    "juniper_junos": (
        "set system host-name zq\n"
        f"set snmp community {FIRST} authorization read-only\n"
        f"set snmp community {SECOND} authorization read-only\n"
        f"set snmp trap-group {FIRST} targets {ADDRESS}\n"
        f"set snmp trap-group {SECOND} targets {ADDRESS}\n"
    ),
}

BOTH = [FIRST, SECOND]

#: What each public codec writes for the address, typed by hand: the
#: communities it is sent with, in the output's order, and how the
#: output speaks of the second -- ``"doubt"`` (a line that asks for a
#: check on the device, and no warning), ``"said"`` (a review line and
#: a warning: the job is ``partial``), or ``None`` (nothing to say).  On
#: OPNsense, which writes no host, the one line is for the address.
WRITES: dict[str, tuple[list[str], str | None]] = {
    "arista_eos": (BOTH, "doubt"),
    "cisco_nxos": (BOTH, "doubt"),
    "dell_os10": (BOTH, "doubt"),
    "aruba_aoscx": (BOTH, "doubt"),
    "cisco_iosxr": (BOTH, "doubt"),
    "aruba_aoss": (BOTH, None),
    "fortigate_cli": (BOTH, None),
    "juniper_junos": (BOTH, None),
    "cisco_iosxe_cli": ([FIRST], "said"),
    "mikrotik_routeros": ([FIRST], "said"),
    "opnsense": ([], "said"),
    "vyos": ([FIRST], "said"),
    "cisco_iosxe": ([FIRST], "said"),
}

_COMMENT = ("!", "#", ";", "<!--", "/*")
_A = re.escape(ADDRESS)
_CISCO = re.compile(rf"snmp-server host {_A} (?:traps )?version 2c (\S+)")
#: IOS XR: the port is stated, Cisco's IOS XR reference giving 161 as
#: the default.
_IOSXR = re.compile(rf"snmp-server host {_A} traps version 2c (\S+) udp-port 162")


def _sent(target: str, text: str) -> list[str]:
    """The communities *text* sends ADDRESS its traps with, in order,
    read by this module and not by the codec: each grammar's host form
    as its vendor prints it."""
    lines = [
        line.strip() for line in text.splitlines()
        if line.strip() and not line.strip().startswith(_COMMENT)
    ]
    found: list[str] = []
    if target in ("arista_eos", "cisco_iosxe_cli", "cisco_nxos", "dell_os10"):
        found = [m.group(1) for line in lines if (m := _CISCO.fullmatch(line))]
    elif target == "cisco_iosxr":
        found = [m.group(1) for line in lines if (m := _IOSXR.fullmatch(line))]
    elif target == "aruba_aoscx":
        host = re.compile(rf"snmp-server host {_A} trap version v2c community (\S+)")
        found = [m.group(1) for line in lines if (m := host.fullmatch(line))]
    elif target == "aruba_aoss":
        host = re.compile(rf'snmp-server host {_A} community "([^"]*)"')
        found = [m.group(1) for line in lines if (m := host.fullmatch(line))]
    elif target == "juniper_junos":
        group = re.compile(rf"set snmp trap-group (\S+) targets {_A}")
        found = [m.group(1) for line in lines if (m := group.fullmatch(line))]
    elif target == "fortigate_cli":
        # A community record names itself, then lists its hosts.
        name = None
        for line in lines:
            if m := re.fullmatch(r'set name "([^"]*)"', line):
                name = m.group(1)
            elif re.fullmatch(rf'set ip "{_A} 255\.255\.255\.255"', line):
                found.append(name or "")
    elif target == "vyos":
        # trap-target <address> { community <c> }
        open_target = False
        for line in lines:
            if line == f"trap-target {ADDRESS} {{":
                open_target = True
            elif open_target and (m := re.fullmatch(r"community (\S+)", line)):
                found.append(m.group(1))
                open_target = False
    elif target == "mikrotik_routeros":
        # Every trap target is sent the trap community: the one
        # ``trap-community=`` names, or the default community's.
        default = next(
            (m.group(1) for line in lines
             if (m := re.fullmatch(r"set \[ find default=yes \] name=(\S+)", line))),
            "",
        )
        for line in lines:
            if re.search(rf"\btrap-target={_A}(?:\s|$)", line):
                m = re.search(r"\btrap-community=(\S+)", line)
                found.append(m.group(1) if m else default)
    elif target == "cisco_iosxe":
        # The NETCONF output's ``ip-community`` entries, read as one
        # text: an address and the community it is sent.
        found = re.findall(
            rf"<ip-community><ip-address>{_A}</ip-address>"
            r"<community-or-user>([^<]*)</community-or-user>",
            "".join(lines),
        )
    elif target == "opnsense":
        # Any element that holds the address.
        found = [line for line in lines if ADDRESS in line]
    return found


def _problems(target: str, job: Any) -> list[str]:
    """What is wrong with *job*'s output, warnings and status for the
    address, against :data:`WRITES`, a sentence each."""
    sent, says = WRITES[target]
    text = job.rendered or ""
    problems: list[str] = []
    if _sent(target, text) != sent:
        problems.append(f"the text sends {_sent(target, text)}, not {sent}")
    back = get_codec(target).parse(text).snmp
    read = sorted(
        (host.address, back.community_of(host)) for host in (back.trap_hosts if back else [])
    )
    if read != sorted((ADDRESS, c) for c in sent):
        problems.append(f"the parser reads back {read}")
    reviews = [line for line in text.splitlines() if ADDRESS in line and "review" in line]
    warned = [w for w in job.warnings if ADDRESS in w]
    if says == "doubt":
        lines = text.splitlines()
        at = [n for n, line in enumerate(lines) if ADDRESS in line and "review" in line]
        if len(at) != 1 or "check it on the device" not in lines[at[0]]:
            problems.append(f"not one doubt line: {len(at)}")
        elif _sent(target, lines[at[0] + 1]) != [SECOND]:
            problems.append("the doubt line is not above the second host")
        if warned:
            problems.append("a doubt is said as a loss")
        if job.status is not MigrationJobStatus.completed:
            problems.append(f"a doubt holds the job: {job.status.value}")
    elif says == "said":
        if len(reviews) != 1 or len(warned) != 1:
            problems.append(f"lines {len(reviews)} and warnings {len(warned)}, not one each")
        if job.status is not MigrationJobStatus.partial:
            problems.append(f"a host left out, in a job {job.status.value}")
    elif sent:
        if reviews or warned:
            problems.append("a line or a warning where nothing is to be said")
        if job.status is not MigrationJobStatus.completed:
            problems.append(f"every host written, in a job {job.status.value}")
    elif job.status is not MigrationJobStatus.partial:
        # A target that writes no trap host loses each.
        problems.append(f"no host written, in a job {job.status.value}")
    return problems


def _job(source: str, target: str) -> Any:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), SOURCES[source], port_rename_map={},
    )


def test_every_public_codec_is_in_the_table() -> None:
    assert set(WRITES) == set(list_public_codecs())


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_the_source_sends_the_address_two_communities(source: str) -> None:
    snmp = get_codec(source).parse(SOURCES[source]).snmp
    assert [(h.address, snmp.community_of(h)) for h in snmp.trap_hosts] == [
        (ADDRESS, FIRST), (ADDRESS, SECOND),
    ]


@pytest.mark.parametrize("source", sorted(SOURCES))
@pytest.mark.parametrize("target", sorted(WRITES))
def test_one_address_two_communities(source: str, target: str) -> None:
    assert _problems(target, _job(source, target)) == []


class TestEachCheckFails:
    """Each check, handed a job with the defect it is for."""

    def test_a_doubt_line_left_out(self) -> None:
        job = _job("arista_eos", "arista_eos")
        text = "\n".join(
            line for line in job.rendered.splitlines()
            if not (ADDRESS in line and "review" in line)
        )
        assert _problems("arista_eos", job.model_copy(update={"rendered": text}))

    def test_a_doubt_said_as_a_loss(self) -> None:
        job = _job("arista_eos", "cisco_nxos")
        warned = job.model_copy(update={"warnings": [*job.warnings, f"Review: {ADDRESS}"]})
        assert _problems("cisco_nxos", warned)

    def test_a_doubt_that_holds_the_job(self) -> None:
        job = _job("arista_eos", "dell_os10")
        held = job.model_copy(update={"status": MigrationJobStatus.partial})
        assert _problems("dell_os10", held)

    def test_the_second_line_written_where_it_replaces_the_first(self) -> None:
        job = _job("arista_eos", "cisco_iosxe_cli")
        text = job.rendered.replace(
            f"snmp-server host {ADDRESS} version 2c {FIRST}",
            f"snmp-server host {ADDRESS} version 2c {FIRST}\n"
            f"snmp-server host {ADDRESS} version 2c {SECOND}",
        )
        assert text != job.rendered
        assert _problems("cisco_iosxe_cli", job.model_copy(update={"rendered": text}))

    def test_a_host_left_out_in_a_completed_job(self) -> None:
        job = _job("juniper_junos", "cisco_iosxe_cli")
        done = job.model_copy(update={"status": MigrationJobStatus.completed})
        assert _problems("cisco_iosxe_cli", done)

    def test_the_aoscx_second_host_lost(self) -> None:
        job = _job("juniper_junos", "aruba_aoscx")
        text = "\n".join(
            line for line in job.rendered.splitlines() if SECOND not in line or ADDRESS not in line
        )
        assert text != job.rendered
        assert _problems("aruba_aoscx", job.model_copy(update={"rendered": text}))

    def test_a_host_lost_where_both_are_kept(self) -> None:
        job = _job("arista_eos", "aruba_aoss")
        text = "\n".join(
            line for line in job.rendered.splitlines() if SECOND not in line or ADDRESS not in line
        )
        assert text != job.rendered
        assert _problems("aruba_aoss", job.model_copy(update={"rendered": text}))
