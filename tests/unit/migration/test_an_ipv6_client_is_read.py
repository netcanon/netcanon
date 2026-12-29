"""An IPv6 address an interface takes from the network is read from every
platform that states it as an ``ipv6 address`` line.

Up to 0.9.0 the AOS-CX, AOS-S, NX-OS, OS10 and IOS XR parsers read
neither ``ipv6 address dhcp`` nor ``ipv6 address autoconfig``, and the
IOS XR one not ``ipv4 address dhcp``: the interface came out with no
address, and nothing said so.  The IOS-XE CLI and EOS parsers read both
IPv6 lines, and of two kept the later one alone.

The expected client is typed beside each line, by the vendors' pages.
What each target writes of it is read from the text of the output, and
the rows for the targets that write none are
``test_a_client_not_written_is_said.py``'s.
"""
from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import CanonicalInterface
from netcanon.migration.codecs._ipv6_clients import Ipv6Clients
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

#: By platform: a config with ``{}`` for the lines of one interface.
_CONFIGS = {
    "dell_os10": (
        "! Version 10.5.1.0\nhostname sw\n!\ninterface vlan20\n no shutdown\n{}!\n",
        "vlan20", " ",
    ),
    "aruba_aoss": (
        "; J9773A Configuration Editor; Created on release #YA.16.04.0008\n"
        'hostname "sw"\nvlan 20\n   name "V20"\n   untagged 5\n{}   exit\n',
        "Vlan20", "   ",
    ),
    "cisco_nxos": (
        "version 9.3(5)\nhostname sw\nfeature interface-vlan\nvlan 20\n"
        "interface Vlan20\n  no shutdown\n{}",
        "Vlan20", "  ",
    ),
    "cisco_iosxr": (
        "!! IOS XR Configuration 7.3.2\nhostname sw\ninterface MgmtEth0/RP0/CPU0/0\n{}!\nend\n",
        "MgmtEth0/RP0/CPU0/0", " ",
    ),
    "aruba_aoscx": (
        "!\n!Version ArubaOS-CX ML.10.10.1000\nhostname sw\nvlan 20\ninterface vlan20\n{}",
        "vlan20", "    ",
    ),
    "cisco_iosxe_cli": (
        "version 17.9\nhostname sw\n!\ninterface Vlan20\n no shutdown\n{}!\nend\n",
        "Vlan20", " ",
    ),
    "arista_eos": (
        "hostname sw\n!\nvlan 20\n!\ninterface Vlan20\n{}!\nend\n",
        "Vlan20", "   ",
    ),
}

#: The lines, and the client each states.
_LINES = [
    ("dell_os10", "ipv6 address dhcp", "dhcp6"),
    ("dell_os10", "ipv6 address autoconfig", "slaac"),
    ("aruba_aoss", "ipv6 address dhcp full", "dhcp6"),
    ("aruba_aoss", "ipv6 address dhcp full rapid-commit", "dhcp6"),
    ("aruba_aoss", "ipv6 address autoconfig", "slaac"),
    ("cisco_nxos", "ipv6 address dhcp", "dhcp6"),
    ("cisco_iosxr", "ipv6 address dhcp", "dhcp6"),
    ("aruba_aoscx", "ipv6 address autoconfig", "slaac"),
    ("cisco_iosxe_cli", "ipv6 address dhcp", "dhcp6"),
    ("cisco_iosxe_cli", "ipv6 address autoconfig", "slaac"),
    ("arista_eos", "ipv6 address dhcp", "dhcp6"),
    ("arista_eos", "ipv6 address auto-config", "slaac"),
]

_DHCP, _AUTO = "ipv6 address dhcp", "ipv6 address autoconfig"


def _config(source: str, *lines: str) -> str:
    text, _name, indent = _CONFIGS[source]
    return text.replace("{}", "".join(f"{indent}{line}\n" for line in lines))


def _interface(source: str, *lines: str) -> CanonicalInterface:
    tree = get_codec(source).parse(_config(source, *lines))
    [iface] = [iface for iface in tree.interfaces if iface.name == _CONFIGS[source][1]]
    return iface


def _job(source: str, target: str, *lines: str):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), _config(source, *lines), port_rename_map={},
    )


def _rows(job) -> list[str]:
    return [row for row in job.dropped_tier3_sections if "takes an" in row or "a second IPv6" in row]


@pytest.mark.parametrize(("source", "line", "client"), _LINES)
def test_the_line_is_the_interfaces_client(source: str, line: str, client: str) -> None:
    iface = _interface(source, line)
    assert (iface.dhcp_client_v6, iface.dhcp_client) == (client, False)
    assert not iface.ipv6_addresses


@pytest.mark.parametrize(("source", "line", "client"), _LINES)
def test_the_output_has_the_client(source: str, line: str, client: str) -> None:
    """FortiOS says ``set ip6-mode dhcp`` for one, and Junos the type of
    its client for either."""
    if client == "dhcp6":
        assert "set ip6-mode dhcp" in _job(source, "fortigate_cli", line).rendered
    word = {"dhcp6": "stateful", "slaac": "autoconfig"}[client]
    assert f"dhcpv6-client client-type {word}" in _job(source, "juniper_junos", line).rendered


@pytest.mark.parametrize("target", list_public_codecs())
@pytest.mark.parametrize(("source", "line", "client"), _LINES)
def test_no_target_leaves_it_out_in_silence(source: str, line: str, client: str, target: str) -> None:
    """The client is in the output, by the target's own parser, or the
    job is ``partial`` and names it, or names the interface as one the
    output does not have."""
    job = _job(source, target, line)
    back = get_codec(target).parse(job.rendered).interfaces
    if client in {iface.dhcp_client_v6 for iface in back}:
        assert not _rows(job)
        return
    if (source, target) == ("cisco_iosxr", "aruba_aoss"):
        # The management port is `oobm`, a stanza the AOS-S parser reads
        # nothing of, so its text is what shows the client.
        stanza = job.rendered.split("\noobm\n", 1)[1].split("\n   exit\n", 1)[0]
        assert "\n   ipv6 address dhcp full" in f"\n{stanza}"
        assert job.status.value == "completed" and not _rows(job)
        return
    assert job.status.value == "partial"
    name = _CONFIGS[source][1]
    assert _rows(job) or any(
        (name.lower() in warning.lower() and "not in the output" in warning)
        or "takes its IPv6 address" in warning
        or f"mgmt interface '{name}'" in warning
        for warning in job.warnings
    )


def test_ios_xr_reads_its_ipv4_client() -> None:
    iface = _interface("cisco_iosxr", "ipv4 address dhcp")
    assert (iface.dhcp_client, iface.dhcp_client_v6) == (True, "")
    assert "set mode dhcp" in _job("cisco_iosxr", "fortigate_cli", "ipv4 address dhcp").rendered


@pytest.mark.parametrize("source", list(_CONFIGS))
@pytest.mark.parametrize("line", [
    "no ipv6 address dhcp", "no ipv6 address autoconfig", "ipv6 address", "ipv6 address dhcpx",
    "ipv6 dhcp relay", "ipv6 nd autoconfig",
])
def test_another_line_is_no_client(source: str, line: str) -> None:
    iface = [i for i in get_codec(source).parse(_config(source, line)).interfaces
             if i.name == _CONFIGS[source][1]]
    assert not any(i.dhcp_client_v6 or i.dhcp_client for i in iface)


@pytest.mark.parametrize("source", list(_CONFIGS))
def test_a_client_stands_beside_an_address(source: str) -> None:
    for lines in ((_AUTO, "ipv6 address 2001:db8:20::1/64"), ("ipv6 address 2001:db8:20::1/64", _AUTO)):
        iface = _interface(source, *lines)
        assert iface.dhcp_client_v6 == "slaac"
        assert [(a.ip, a.prefix_length) for a in iface.ipv6_addresses] == [("2001:db8:20::1", 64)]


@pytest.mark.parametrize("lines", [(_DHCP, _AUTO), (_AUTO, _DHCP), (_AUTO, _DHCP, _AUTO)])
@pytest.mark.parametrize("source", list(_CONFIGS))
def test_of_two_clients_the_dhcp_one_is_read_and_the_other_said(source: str, lines: tuple[str, ...]) -> None:
    assert _interface(source, *lines).dhcp_client_v6 == "dhcp6"
    job = _job(source, "juniper_junos", *lines)
    assert _rows(job) == [
        f"interface {_CONFIGS[source][1]}: a second IPv6 address, from a router's "
        "advertisements, is not translated: set it on the target by hand; the job is partial for this"
    ]
    assert job.status.value == "partial"
    # One of them alone has no such row, and the same line twice is one.
    assert _rows(_job(source, "juniper_junos", _AUTO, _AUTO)) == []


@pytest.mark.parametrize("source", list(_CONFIGS))
def test_a_target_that_writes_neither_names_each_once(source: str) -> None:
    # The management port of IOS XR is AOS-CX's too, which has no IPv6 client.
    target = "aruba_aoscx" if source == "cisco_iosxr" else "cisco_iosxe"
    rows = _rows(_job(source, target, _DHCP, _AUTO))
    assert sorted(row.partition(": ")[2] for row in rows) == [
        "a second IPv6 address, from a router's advertisements, is not translated: set it on "
        "the target by hand; the job is partial for this",
        "takes an IPv6 address from a DHCP server, which is not translated: set it on the "
        "target by hand; the job is partial for this",
    ]


@pytest.mark.parametrize(("lines", "client"), [
    ((_DHCP, f"no {_DHCP}"), ""),
    ((_AUTO, f"no {_AUTO}"), ""),
    ((_DHCP, _AUTO, f"no {_DHCP}"), "slaac"),
    ((_DHCP, _AUTO, f"no {_AUTO}"), "dhcp6"),
    ((_AUTO, f"no {_DHCP}"), "slaac"),
    ((_AUTO, f"no {_AUTO}", _AUTO), "slaac"),
])
@pytest.mark.parametrize("source", list(_CONFIGS))
def test_a_line_with_no_takes_its_own_client_back(
    source: str, lines: tuple[str, ...], client: str,
) -> None:
    beside = "ipv6 address 2001:db8:20::1/64"
    assert _interface(source, beside, *lines).dhcp_client_v6 == client
    # One is left, or none, so no second one is lost.
    assert _rows(_job(source, "juniper_junos", beside, *lines)) == []


def test_ios_xr_takes_its_ipv4_client_back() -> None:
    assert not _interface("cisco_iosxr", "ipv4 address dhcp", "no ipv4 address dhcp").dhcp_client


def test_an_aoss_vlan_met_again_takes_its_client_back() -> None:
    raw = _config("aruba_aoss", "ipv6 address 2001:db8:20::1/64", _AUTO)
    for again, client in ((f"no {_AUTO}", ""), ("untagged 6", "slaac")):
        tree = get_codec("aruba_aoss").parse(f"{raw}vlan 20\n   {again}\n   exit\n")
        first = next(i for i in tree.interfaces if i.name == "Vlan20")
        assert first.dhcp_client_v6 == client


@pytest.mark.parametrize("source", [source for source in _CONFIGS if source != "aruba_aoss"])
def test_an_interface_that_is_shut_down_stays_down_with_its_client(source: str) -> None:
    iface = _interface(source, _AUTO, "shutdown")
    assert (iface.enabled, iface.dhcp_client_v6) == (False, "slaac")
    out = _job(source, "juniper_junos", _AUTO, "shutdown").rendered
    assert "client-type autoconfig" in out
    assert " disable\n" in out


def test_aoss_out_of_band_lines_are_not_a_vlans() -> None:
    raw = _config("aruba_aoss").replace(
        "vlan 20\n", "oobm\n   ip address dhcp-bootp\n   ipv6 address dhcp full\n   exit\nvlan 20\n")
    assert not any(i.dhcp_client_v6 for i in get_codec("aruba_aoss").parse(raw).interfaces)


@pytest.mark.parametrize(("source", "word"), [
    *((source, "autoconfig") for source in _CONFIGS), ("arista_eos", "auto-config"),
])
def test_the_default_route_of_an_autoconfig_line_is_named(source: str, word: str) -> None:
    """The address is right, and the route is to be set by hand."""
    line = f"ipv6 address {word} default"
    assert _interface(source, line).dhcp_client_v6 == "slaac"
    job = _job(source, "juniper_junos", line)
    said = [row for row in job.dropped_tier3_sections if "default route" in row]
    assert said == [
        f"ipv6 address autoconfig default: {_CONFIGS[source][1]} -- the default route it "
        "takes from a router's advertisements is not translated: set it on the target by hand; "
        "the job is partial for this"
    ]
    assert job.status.value == "partial"
    for later in (_AUTO, f"no {_AUTO}"):
        rows = _job(source, "juniper_junos", line, later).dropped_tier3_sections
        assert not [row for row in rows if "default route" in row]


@pytest.mark.parametrize("line", [_DHCP, _AUTO, "ip address dhcp-bootp"])
def test_an_aoss_vlan_met_three_times_has_one_record_for_its_client(line: str) -> None:
    """The second stanza states no address, so it makes no record of the
    client the first one states; and what the third takes back is gone."""
    def ifaces(*stanzas: str) -> list[CanonicalInterface]:
        raw = _config("aruba_aoss", line) + "".join(
            f"vlan 20\n   {stanza}\n   exit\n" for stanza in stanzas
        )
        return [i for i in get_codec("aruba_aoss").parse(raw).interfaces if i.name == "Vlan20"]

    (iface,) = ifaces("untagged 6", "untagged 7")
    assert iface.dhcp_client or iface.dhcp_client_v6
    if line.startswith("ipv6"):
        assert not any(i.dhcp_client_v6 for i in ifaces("untagged 6", f"no {line}"))
        both = ifaces("ipv6 address 2001:db8:20::1/64", f"no {line}")
        assert [(len(i.ipv6_addresses), i.dhcp_client_v6) for i in both] == [(0, ""), (1, "")]


@pytest.mark.parametrize(("lines", "target"), [
    ((source, client, address), target)
    for source, client, address in (
        ("aruba_aoss", "ip address dhcp-bootp", "ip address 192.0.2.150 255.255.255.0"),
        ("aruba_aoss", "ipv6 address dhcp full", "ipv6 address 2001:db8::1/64"),
        ("cisco_iosxe_cli", _DHCP, "ipv6 address 2001:db8::1/64"),
        ("cisco_nxos", _DHCP, "ipv6 address 2001:db8::1/64"),
        ("dell_os10", _DHCP, "ipv6 address 2001:db8::1/64"),
    )
    for target in ("juniper_junos", "arista_eos")
])
def test_a_client_and_an_address_in_two_stanzas_are_not_silent(
    lines: tuple[str, str, str], target: str,
) -> None:
    """The client first and the address in a stanza after it: the target
    says that the interface has both, as it does of one stanza."""
    source, client, address = lines
    raw = _config(source, client) + "\n" + _config(source, address)
    job = run_plan_with_checked_names(get_codec(source), get_codec(target), raw, port_rename_map={})
    assert job.status.value == "partial"
    assert any("review" in line and "DHCP" in line.upper() for line in job.rendered.splitlines())


def test_a_stanza_met_twice_and_the_most_rows() -> None:
    clients = Ipv6Clients()
    for number in range(203):
        assert clients.line(f"vlan{number}", " IPv6 Address DHCP")
        assert clients.line(f"vlan{number}", " ipv6 address autoconfig")
    records = [CanonicalInterface(name="vlan7"), CanonicalInterface(name="vlan7")]
    clients.into(records)
    assert [iface.dhcp_client_v6 for iface in records] == ["dhcp6", "dhcp6"]
    rows = clients.rows()
    assert len(rows) == 201
    assert rows[-1].startswith("interface ...: 3 more interfaces with two IPv6 clients; not listed")
