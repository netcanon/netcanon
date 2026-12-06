"""A DHCP client is written on AOS-S and OS10.

An interface that takes its IPv4 address from a DHCP server is ``ip
address dhcp`` in an OS10 interface (Dell's OS10 guide gives it in
INTERFACE mode, from 10.3.0E), and ``ip address dhcp-bootp`` in an
AOS-S ``vlan`` stanza or in ``oobm`` (a switch's factory configuration
has it in VLAN 1, and a 2930M prints it in ``oobm``).  Both parsers read
it; neither renderer wrote it, so a client came out with no address.

AOS-S takes such an address in a VLAN or in ``oobm`` and not on a port,
and a VLAN or an OS10 interface takes one or the other, a static
address or a client: in those cases the static address is written, the
client is not, and a review line in the stanza says so, which holds the
job.  NX-OS writes no client: that its interfaces take one by this
command is not established here (``test_a_dhcp_client_is_read.py``
holds that the job says so).

Held here: a client from four grammars onto both targets, read back by
the target's parser and by a reader of the text of its own; each review
line, and the job it holds.  Each check is handed the output without
the line it is for, and fails.
"""
from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

TARGETS = ("aruba_aoss", "dell_os10")

#: A VLAN interface that is a DHCP client, in each grammar.
SOURCES = {
    "aruba_aoss": 'hostname "sw"\nvlan 20\n   name "V20"\n   untagged 4\n   ip address dhcp-bootp\n   exit\n',
    "dell_os10": "hostname sw\ninterface vlan20\n no shutdown\n ip address dhcp\n!\n",
    "arista_eos": "hostname sw\n!\nvlan 20\n!\ninterface Vlan20\n   ip address dhcp\n!\nend\n",
    "cisco_iosxe_cli": "hostname sw\n!\nvlan 20\n!\ninterface Vlan20\n ip address dhcp\n!\nend\n",
}

#: What each target writes for VLAN 20's client, a stanza header and
#: the line in its body, typed by hand.
WRITTEN = {
    "aruba_aoss": (re.compile(r"^vlan 20$"), "ip address dhcp-bootp"),
    "dell_os10": (re.compile(r"^interface [Vv]lan20$"), "ip address dhcp"),
}


def _body(text: str, header: re.Pattern[str]) -> list[str]:
    """The lines of the first stanza whose header matches, stripped: a
    reader of the text of its own (a stanza ends at a line in column 0)."""
    lines = text.splitlines()
    for n, line in enumerate(lines):
        if header.match(line):
            body = []
            for after in lines[n + 1:]:
                if not after[:1].isspace():
                    break
                body.append(after.strip())
            return body
    return []


def _check_written(target: str, text: str) -> None:
    header, line = WRITTEN[target]
    assert line in _body(text, header), target
    clients = [i.name.lower() for i in get_codec(target).parse(text).interfaces if i.dhcp_client]
    assert clients == ["vlan20"], (target, clients)


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("source", sorted(SOURCES))
def test_the_client_is_written(source: str, target: str) -> None:
    job = run_plan_with_checked_names(
        get_codec(source), get_codec(target), SOURCES[source], port_rename_map={},
    )
    _check_written(target, job.rendered)


@pytest.mark.parametrize("target", TARGETS)
def test_the_check_fails_without_the_line(target: str) -> None:
    job = run_plan_with_checked_names(
        get_codec("arista_eos"), get_codec(target), SOURCES["arista_eos"], port_rename_map={},
    )
    _, line = WRITTEN[target]
    without = "\n".join(ln for ln in job.rendered.splitlines() if ln.strip() != line) + "\n"
    assert without != job.rendered
    with pytest.raises(AssertionError):
        _check_written(target, without)


# ---------------------------------------------------------------------------
# Where the client is not written: a review line, and the job held
# ---------------------------------------------------------------------------

#: A VLAN interface with a static address that is a DHCP client as well.
_BOTH = (
    "hostname sw\n!\nvlan 20\n!\ninterface Vlan20\n   ip address 192.0.2.2/24\n"
    "   ip address dhcp\n!\nend\n"
)

#: A routed port that is a DHCP client, sent onto an AOS-S port by an
#: entry of the port map.
_PORT = "hostname sw\n!\ninterface Ethernet1\n   no switchport\n   ip address dhcp\n!\nend\n"


def _check_said(target: str, text: str, header: re.Pattern[str], status: str) -> None:
    body = _body(text, header)
    said = [ln for ln in body if "review:" in ln and "DHCP server" in ln]
    assert len(said) == 1, (target, body)
    assert not any(ln.startswith("ip address dhcp") for ln in body), (target, body)
    assert status != "completed", target


@pytest.mark.parametrize("target", TARGETS)
def test_beside_a_static_address_it_is_said(target: str) -> None:
    job = run_plan_with_checked_names(
        get_codec("arista_eos"), get_codec(target), _BOTH, port_rename_map={},
    )
    header, _ = WRITTEN[target]
    _check_said(target, job.rendered, header, job.status.value)
    # The static address is written.
    assert "192.0.2.2" in "\n".join(_body(job.rendered, header)), target


def test_on_an_aoss_port_it_is_said() -> None:
    job = run_plan_with_checked_names(
        get_codec("arista_eos"), get_codec("aruba_aoss"), _PORT,
        port_rename_map={"Ethernet1": "1"},
    )
    _check_said("aruba_aoss", job.rendered, re.compile(r"^interface 1$"), job.status.value)


def test_the_said_check_fails_without_the_review_line() -> None:
    job = run_plan_with_checked_names(
        get_codec("arista_eos"), get_codec("aruba_aoss"), _BOTH, port_rename_map={},
    )
    without = "\n".join(
        ln for ln in job.rendered.splitlines() if not ("review:" in ln and "DHCP server" in ln)
    ) + "\n"
    with pytest.raises(AssertionError):
        _check_said("aruba_aoss", without, WRITTEN["aruba_aoss"][0], job.status.value)
