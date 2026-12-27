"""A port that takes its address from another interface is named, and
the job is ``partial``.

``ip unnumbered Loopback0`` gives a port no address of its own.  The
tree has no form for it and no output has the statement.  Up to 0.8.2
nothing said so: the port was written with no address, in jobs that
said ``completed``.  Each case is asked of the whole job, onto every
public codec, and the port is first looked for in the tree, so that a
case whose port was never read cannot pass.
"""

from __future__ import annotations

import pytest

from netcanon.migration._tier3_detection import LEFT_OUT_ROWS_SHOWN
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_HOLDS = "; the job is partial for this"

#: By case: the source, the port, the lines of its stanza, and what the
#: row says before its reason.
_FORMS = {
    "ios": ("cisco_iosxe_cli", "GigabitEthernet1/0/1", ["ip unnumbered Loopback0"], "ip unnumbered Loopback0"),
    "ios, type and number apart": (
        "cisco_iosxe_cli", "GigabitEthernet1/0/1", ["ip unnumbered Loopback 0"], "ip unnumbered Loopback0"),
    "ios, a type with a hyphen and its number apart": (
        "cisco_iosxe_cli", "Tunnel100", ["ip unnumbered Port-channel 1"], "ip unnumbered Port-channel1"),
    "ios, polled": ("cisco_iosxe_cli", "Vlan200", ["ip unnumbered Loopback2 poll"], "ip unnumbered Loopback2"),
    "ios, IPv6": ("cisco_iosxe_cli", "Tunnel100", ["ipv6 unnumbered Loopback0"], "ipv6 unnumbered Loopback0"),
    "nx-os": ("cisco_nxos", "Ethernet1/1", ["no switchport", "medium p2p", "ip unnumbered loopback0"],
              "ip unnumbered loopback0"),
    "eos": ("arista_eos", "Ethernet1", ["no switchport", "ip address unnumbered Loopback0"],
            "ip address unnumbered Loopback0"),
    "ios xr": ("cisco_iosxr", "TenGigE0/0/0/1", ["ipv4 unnumbered Loopback0"], "ipv4 unnumbered Loopback0"),
    "ios xr, type and number apart": (
        "cisco_iosxr", "TenGigE0/0/0/1", ["ipv4 unnumbered loopback 5"], "ipv4 unnumbered loopback5"),
}


def _text(port: str, lines: list[str], before: str = "") -> str:
    body = "".join(f" {line}\n" for line in lines)
    return f"hostname r1\n!\n{before}interface {port}\n{body}!\nend\n"


def _job(source: str, target: str, text: str):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _rows(source: str, text: str) -> list[str]:
    """The rows of the parse that are about a borrowed address."""
    return [
        row for row in get_codec(source).parse(text).dropped_tier3_sections
        if "unnumbered" in row or "take an address from another" in row
    ]


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
@pytest.mark.parametrize("case", sorted(_FORMS))
def test_the_port_is_named_and_the_job_is_partial(case: str, target: str) -> None:
    source, port, lines, said = _FORMS[case]
    text = _text(port, lines)
    (iface,) = get_codec(source).parse(text).interfaces
    assert iface.name == port
    assert not iface.ipv4_addresses and not iface.ipv6_addresses
    job = _job(source, target, text)
    about = [row for row in job.dropped_tier3_sections if port in row]
    assert len(about) == 1, job.dropped_tier3_sections
    assert about[0].startswith(f"interface {port}: {said} -- "), about[0]
    assert about[0].endswith(_HOLDS)
    assert job.status.value == "partial"


@pytest.mark.parametrize("source, port, lines", [
    ("cisco_iosxe_cli", "GigabitEthernet1/0/1", ["ip address 192.0.2.1 255.255.255.0"]),
    ("cisco_nxos", "Ethernet1/1", ["no switchport", "ip address 192.0.2.1/24"]),
    ("arista_eos", "Ethernet1", ["no switchport", "ip address 192.0.2.1/24"]),
    ("cisco_iosxr", "TenGigE0/0/0/1", ["ipv4 address 192.0.2.1 255.255.255.0"]),
])
def test_a_port_with_an_address_has_no_row(source: str, port: str, lines: list[str]) -> None:
    text = _text(port, lines)
    (iface,) = get_codec(source).parse(text).interfaces
    assert [a.ip for a in iface.ipv4_addresses] == ["192.0.2.1"]
    assert _rows(source, text) == []


def test_a_port_in_a_vrf() -> None:
    text = _text(
        "GigabitEthernet1/0/1", ["vrf forwarding RED", "ip unnumbered Loopback0"],
        before="vrf definition RED\n address-family ipv4\n exit-address-family\n!\n",
    )
    (iface,) = get_codec("cisco_iosxe_cli").parse(text).interfaces
    assert iface.vrf == "RED"
    (row,) = _rows("cisco_iosxe_cli", text)
    assert row.startswith("interface GigabitEthernet1/0/1: ip unnumbered Loopback0 -- ")
    assert _job("cisco_iosxe_cli", "arista_eos", text).status.value == "partial"


@pytest.mark.parametrize("lender", [
    "", "interface Loopback0\n ip address 192.0.2.1 255.255.255.255\n!\n",
], ids=["the config has no such interface", "it has"])
def test_the_lender_is_named_whether_the_config_has_it_or_not(lender: str) -> None:
    text = _text("GigabitEthernet1/0/1", ["ip unnumbered Loopback0"], before=lender)
    (row,) = _rows("cisco_iosxe_cli", text)
    assert row.startswith("interface GigabitEthernet1/0/1: ip unnumbered Loopback0 -- ")


def test_only_the_borrowed_family_is_named() -> None:
    text = _text("GigabitEthernet1/0/1", ["ip unnumbered Loopback0", "ipv6 address 2001:db8::1/64"])
    (iface,) = get_codec("cisco_iosxe_cli").parse(text).interfaces
    assert [a.ip for a in iface.ipv6_addresses] == ["2001:db8::1"]
    (row,) = _rows("cisco_iosxe_cli", text)
    assert "the IPv4 address of" in row and "ipv6" not in row.lower()


def test_both_families_are_one_row() -> None:
    text = _text("Tunnel100", ["ipv6 unnumbered Loopback1", "ip unnumbered Loopback0"])
    (row,) = _rows("cisco_iosxe_cli", text)
    assert "ip unnumbered Loopback0, ipv6 unnumbered Loopback1 -- " in row
    assert "the IPv4 and IPv6 address of" in row


def test_a_port_met_twice_is_one_row_and_the_last_line_counts() -> None:
    again = "interface GigabitEthernet1/0/1\n ip unnumbered Loopback0\n!\n"
    text = _text("GigabitEthernet1/0/1", ["ip unnumbered Loopback7"], before=again)
    (row,) = _rows("cisco_iosxe_cli", text)
    assert "ip unnumbered Loopback7 -- " in row and "Loopback0" not in row


def test_a_no_form_takes_it_back() -> None:
    text = _text("GigabitEthernet1/0/1", ["ip unnumbered Loopback0", "no ip unnumbered"])
    assert _rows("cisco_iosxe_cli", text) == []


def test_a_word_that_is_no_interface_name_is_not_quoted() -> None:
    text = _text("GigabitEthernet1/0/1", ["ip unnumbered <b>x</b>"])
    (row,) = _rows("cisco_iosxe_cli", text)
    assert row.startswith("interface GigabitEthernet1/0/1: ip unnumbered -- ")
    assert "<" not in row


def test_the_list_of_ports_is_bounded() -> None:
    ports = LEFT_OUT_ROWS_SHOWN + 5
    text = "hostname r1\n!\n" + "".join(
        f"interface Tunnel{n}\n ip unnumbered Loopback0\n!\n" for n in range(1, ports + 1)
    )
    rows = _rows("cisco_iosxe_cli", text)
    assert len(rows) == LEFT_OUT_ROWS_SHOWN + 1
    assert rows[-1].startswith("interface ...: 5 more ") and rows[-1].endswith(_HOLDS)


def test_the_junos_row_is_as_it_was() -> None:
    """Junos says it by the statement and holds no job for it."""
    text = "set system host-name r1\nset interfaces ge-0/0/1 unit 0 family inet unnumbered-address lo0.0\n"
    job = _job("juniper_junos", "arista_eos", text)
    assert [r for r in job.dropped_tier3_sections if "unnumbered" in r] == [
        "set interfaces <name> unit <N> family inet unnumbered-address"]
    assert job.status.value == "completed"
