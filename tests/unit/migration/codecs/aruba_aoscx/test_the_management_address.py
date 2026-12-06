"""The AOS-CX management port's address is ``ip static`` or ``ip dhcp``,
read and written.

The switch prints the management port's address as ``ip static
<address>/<length>`` under ``interface mgmt`` (both committed inputs
that give the port an address), and HPE's hardening guide for AOS-CX
10.x gives that command there, beside ``ip dhcp``; neither shows ``ip
address``.  The parser read no ``ip static``, so the address was lost
from an AOS-CX source with nothing said, and the renderer wrote ``ip
address`` there, in jobs that said ``completed``.

The port that takes its address from DHCP says ``ip dhcp`` there (four
committed inputs, and the same guide).  The tree has a field for it,
which the parser did not fill and the renderer did not read, so the
port came out with neither, AOS-CX to AOS-CX included.

Read here: the committed inputs' management address and DHCP client,
found by this module's own reading of the text, are the port's in the
tree;
the line is written back as it was; another vendor's management address
is written ``ip static``; an address the port is not written is a
comment line, and the job is ``partial``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

AOSCX = get_codec("aruba_aoscx")
HEAD = "!Version ArubaOS-CX FL.10.13.1000\nhostname sw1\n"
FIXTURES = Path(__file__).resolve().parents[5] / "tests/fixtures/real/aruba_aoscx"
_INPUTS = sorted(FIXTURES.glob("*.cfg"))

#: This module's own reading: the ``ip static`` lines of the ``interface
#: mgmt`` stanza, which ends at the next line in column 0.
_STATIC = re.compile(r"^[ \t]+ip[ \t]+static[ \t]+([0-9.]+)/([0-9]+)[ \t]*$")


def _management_lines(text: str) -> list[str]:
    found: list[str] = []
    inside = False
    for line in text.splitlines():
        if line and not line[0].isspace():
            inside = line.strip() == "interface mgmt"
        elif inside:
            found.append(line)
    return found


def _management_addresses(text: str) -> list[tuple[str, int]]:
    return [
        (m.group(1), int(m.group(2)))
        for m in map(_STATIC.match, _management_lines(text)) if m
    ]


def _management_dhcp(text: str) -> bool:
    return any(line.split() == ["ip", "dhcp"] for line in _management_lines(text))


def _stanza(text: str, head: str) -> list[str]:
    lines = text.splitlines()
    at = lines.index(head)
    end = next((n for n in range(at + 1, len(lines)) if not lines[n].startswith(" ")), len(lines))
    return lines[at + 1:end]


def _job(source: str, target: str, text: str):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


@pytest.mark.parametrize("path", _INPUTS, ids=lambda p: p.stem)
def test_each_committed_management_address_is_read(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    tree = AOSCX.parse(text)
    held = [
        (a.ip, a.prefix_length)
        for i in tree.interfaces if i.name == "mgmt"
        for a in i.ipv4_addresses
    ]
    assert held == _management_addresses(text)


def test_two_committed_inputs_give_the_port_an_address() -> None:
    # Pinned so that the walk above is known to see one at all.
    assert sum(bool(_management_addresses(p.read_text(encoding="utf-8"))) for p in _INPUTS) == 2


@pytest.mark.parametrize("path", _INPUTS, ids=lambda p: p.stem)
def test_each_committed_management_dhcp_client_is_read(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    tree = AOSCX.parse(text)
    held = [i.dhcp_client for i in tree.interfaces if i.name == "mgmt"]
    assert held == ([True] if _management_dhcp(text) else [False] * len(held))


def test_four_committed_inputs_take_the_address_from_dhcp() -> None:
    assert sum(_management_dhcp(p.read_text(encoding="utf-8")) for p in _INPUTS) == 4


MGMT = HEAD + (
    "interface mgmt\n    no shutdown\n    ip static 198.51.100.10/24\n"
    "    default-gateway 198.51.100.1\n"
)


def test_aoscx_to_aoscx_writes_it_back() -> None:
    job = _job("aruba_aoscx", "aruba_aoscx", MGMT)
    stanza = _stanza(job.rendered or "", "interface mgmt")
    assert "    ip static 198.51.100.10/24" in stanza
    assert not any(line.strip().startswith("ip address") for line in stanza)
    assert job.status == MigrationJobStatus.completed


def test_another_vendors_management_address_is_ip_static() -> None:
    eos = "hostname e1\ninterface Management1\n   ip address 198.51.100.10/24\n!\n"
    job = _job("arista_eos", "aruba_aoscx", eos)
    stanza = _stanza(job.rendered or "", "interface mgmt")
    assert "    ip static 198.51.100.10/24" in stanza
    assert not any(line.strip().startswith("ip address") for line in stanza)


def test_an_address_the_port_is_not_written_is_said() -> None:
    eos = (
        "hostname e1\ninterface Management1\n   ip address 198.51.100.10/24\n"
        "   ip address 198.51.100.11/24 secondary\n   ipv6 address 2001:db8::10/64\n!\n"
    )
    job = _job("arista_eos", "aruba_aoscx", eos)
    stanza = _stanza(job.rendered or "", "interface mgmt")
    assert "    ip static 198.51.100.10/24" in stanza
    said = [line for line in stanza if line.startswith("    ! review: ")]
    assert len(said) == 1
    assert "198.51.100.11/24" in said[0] and "2001:db8::10/64" in said[0]
    assert job.status == MigrationJobStatus.partial


DHCP = HEAD + "interface mgmt\n    no shutdown\n    ip dhcp\n"


def test_aoscx_to_aoscx_writes_ip_dhcp_back() -> None:
    job = _job("aruba_aoscx", "aruba_aoscx", DHCP)
    stanza = _stanza(job.rendered or "", "interface mgmt")
    assert "    ip dhcp" in stanza
    assert not any(line.strip().startswith(("ip static", "ip address")) for line in stanza)
    assert job.status == MigrationJobStatus.completed


def test_a_dhcp_client_reaches_another_vendor() -> None:
    job = _job("aruba_aoscx", "juniper_junos", DHCP)
    assert "set interfaces em0 unit 0 family inet dhcp" in (job.rendered or "").splitlines()


def test_another_vendors_dhcp_client_is_ip_dhcp() -> None:
    junos = "set system host-name j1\nset interfaces em0 unit 0 family inet dhcp\n"
    tree = get_codec("juniper_junos").parse(junos)
    assert [i.dhcp_client for i in tree.interfaces if i.name == "em0"] == [True]
    job = _job("juniper_junos", "aruba_aoscx", junos)
    stanza = _stanza(job.rendered or "", "interface mgmt")
    assert "    ip dhcp" in stanza
    assert not any(line.strip().startswith(("ip static", "ip address")) for line in stanza)


def test_the_address_reaches_another_vendor() -> None:
    job = _job("aruba_aoscx", "juniper_junos", MGMT)
    assert "198.51.100.10/24" in (job.rendered or "")
