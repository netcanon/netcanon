"""A link-local IPv6 address in the form each platform has for it.

A global IPv6 address is ``ipv6 address <address>/<length>`` on every
CLI here.  A link-local one is not: NX-OS has a line of its own for it
(``ipv6 link-local``), IOS XR and AOS-S take no prefix length and want
the word ``link-local`` after the address, AOS-CX wants the word ahead
of it, and OS10 has the length and the word.  Up to 0.8.2 the first
four were written ``ipv6 address fe80::1/64`` (AOS-S with the word
after the length), which none of their references has, and none of
those parsers read its own platform's line.  Nothing said so: each
parser read back what its own renderer wrote.

Each platform's line is written out here by hand, from the vendors'
references, and read as text.
"""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv6Address,
    CanonicalVlan,
)
from netcanon.migration.canonical.port_names import translate_port_names
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

#: The line of ``fe80::1``, of 64 bits, on an interface.
ITS_LINE = {
    # "ipv6 link-local {ipv6-addr | use-bia}" (Cisco Nexus 9000 Series
    # NX-OS Command Reference, "I Commands", 10.1(x)).
    "cisco_nxos": "ipv6 link-local fe80::1",
    # "ipv6 address ipv6-address link-local [route-tag ...]" (Cisco ASR
    # 9000 IP Addresses command reference, "Network Stack IPv4 and
    # IPv6 Commands").
    "cisco_iosxr": "ipv6 address fe80::1 link-local",
    # "ipv6 address link-local [<IPV6-ADDR>/<MASK>]" (HPE AOS-CX IP
    # Services Guide, 10.14).
    "aruba_aoscx": "ipv6 address link-local fe80::1/64",
    # "ipv6 address ipv6-prefix link-local", with ``FE80::1/64
    # link-local`` (Dell SmartFabric OS10 user guide, 10.5.1).
    "dell_os10": "ipv6 address fe80::1/64 link-local",
    # "ipv6 address fe80::<interface-id> link-local" (HPE ArubaOS-Switch
    # IPv6 Configuration Guide, 16.08).
    "aruba_aoss": "ipv6 address fe80::1 link-local",
}

#: Those that take the address with no prefix length.
WITH_NO_LENGTH = {
    "cisco_nxos": "NX-OS", "cisco_iosxr": "IOS XR", "aruba_aoss": "AOS-S",
}

#: A VLAN interface of each platform, which each takes an address on,
#: with room for the line.  IOS XR has no VLAN interface: a port.
STANZA = {
    "cisco_nxos": "vlan 30\ninterface Vlan30\n  no shutdown\n  {line}\n",
    "cisco_iosxr": "interface GigabitEthernet0/0/0/1\n {line}\n!\n",
    "aruba_aoscx": "vlan 30\ninterface vlan 30\n    {line}\n",
    "dell_os10": "interface vlan30\n no shutdown\n {line}\n!\n",
    "aruba_aoss": 'vlan 30\n   name "v30"\n   {line}\n   exit\n',
}


def _tree(length: int, *more: CanonicalIPv6Address) -> CanonicalIntent:
    """A VLAN interface and a port, each with ``fe80::1``."""
    addresses = [
        CanonicalIPv6Address(ip="fe80::1", prefix_length=length, scope="link-local"),
        *more,
    ]
    return CanonicalIntent(
        hostname="r1",
        vlans=[CanonicalVlan(id=30, name="v30")],
        interfaces=[
            CanonicalInterface(name=name, ipv6_addresses=addresses)
            for name in ("GigabitEthernet1/0/1", "Vlan30")
        ],
    )


def _output(target: str, tree: CanonicalIntent) -> list[str]:
    """The lines *target*'s renderer writes for *tree*, whose names are
    IOS-XE's, without their indentation."""
    codec = get_codec(target)
    translate_port_names(tree, get_codec("cisco_iosxe_cli"), codec)
    return [line.strip() for line in codec.render(tree).splitlines()]


def _addresses(target: str, line: str) -> list[tuple[str, int, str]]:
    """What *target*'s parser reads of a stanza that holds *line*."""
    tree = get_codec(target).parse("hostname r1\n" + STANZA[target].format(line=line))
    return [
        (address.ip, address.prefix_length, address.scope)
        for iface in tree.interfaces for address in iface.ipv6_addresses
    ]


@pytest.mark.parametrize("target", sorted(ITS_LINE))
def test_a_link_local_address_is_written_in_the_platforms_form(target: str) -> None:
    lines = _output(target, _tree(64))
    named = [line for line in lines if "fe80::1" in line]
    said = [line for line in named if line[0] in "!;"]
    # In no other form.
    assert set(named) - set(said) == {ITS_LINE[target]}
    # And nothing is said of it, but that AOS-S has no address on a port,
    # and that IOS XR has no name for the VLAN interface that holds it too.
    why = {
        "aruba_aoss": "AOS-S holds an address in a VLAN",
        "cisco_iosxr": "cisco_iosxr has no name for the interface of a VLAN",
    }
    assert all(why[target] in line for line in said)
    assert bool(said) == (target in why)


@pytest.mark.parametrize("target", sorted(ITS_LINE))
def test_a_global_address_beside_it_is_written_as_before(target: str) -> None:
    beside = CanonicalIPv6Address(ip="2001:db8::1", prefix_length=64)
    lines = _output(target, _tree(64, beside))
    assert "ipv6 address 2001:db8::1/64" in lines
    assert ITS_LINE[target] in lines


@pytest.mark.parametrize("target", sorted(ITS_LINE))
def test_the_platforms_line_is_read(target: str) -> None:
    assert _addresses(target, ITS_LINE[target]) == [("fe80::1", 64, "link-local")]


@pytest.mark.parametrize("target", sorted(ITS_LINE))
def test_the_line_an_earlier_output_has_is_still_read(target: str) -> None:
    """A config translated by 0.8.1 states it with a length: its address
    is of ``fe80::/10``, which is link-local with or without the word."""
    assert _addresses(target, "ipv6 address fe80::1/64 link-local") \
        == [("fe80::1", 64, "link-local")]


@pytest.mark.parametrize(("target", "line"), [
    # The address made from the port's own MAC: the text has none.
    ("cisco_nxos", "ipv6 link-local use-bia"),
    # The address the switch makes itself.
    ("aruba_aoscx", "ipv6 address link-local"),
])
def test_a_line_with_no_address_gives_none(target: str, line: str) -> None:
    assert _addresses(target, line) == []


def test_ios_xrs_route_tag_after_the_word_is_passed_over() -> None:
    assert _addresses("cisco_iosxr", "ipv6 address fe80::1 link-local route-tag 5") \
        == [("fe80::1", 64, "link-local")]


@pytest.mark.parametrize("target", sorted(WITH_NO_LENGTH))
def test_a_length_the_platform_cannot_state_is_said(target: str) -> None:
    """A carrier's IOS-XE config gives a link-local address 126 bits."""
    said = (
        f"the source gives the link-local address fe80::1 a prefix length of "
        f"126, and {WITH_NO_LENGTH[target]} takes none on one: it is written "
        f"without"
    )
    lines = _output(target, _tree(126))
    assert ITS_LINE[target] in lines
    marker = ";" if target == "aruba_aoss" else "!"
    assert f"{marker} review: {said}" in lines
    job = run_plan(
        get_codec("cisco_iosxe_cli"), get_codec(target),
        "hostname r1\nvlan 30\n name v30\n!\ninterface Vlan30\n"
        " ipv6 address fe80::1/126 link-local\n!\n"
        "interface GigabitEthernet1/0/1\n"
        " ipv6 address fe80::1/126 link-local\n!\nend\n",
    )
    assert job.status == "partial"
    assert any(warning.endswith(f"-- {said}.") for warning in job.warnings)


@pytest.mark.parametrize("target", sorted(set(ITS_LINE) - set(WITH_NO_LENGTH)))
def test_a_length_the_platform_states_is_written(target: str) -> None:
    lines = _output(target, _tree(126))
    assert ITS_LINE[target].replace("/64", "/126") in lines
    assert not [line for line in lines if "review" in line and "fe80" in line]


def test_a_length_on_an_aos_s_loopback_is_said() -> None:
    tree = CanonicalIntent(hostname="r1", interfaces=[CanonicalInterface(
        name="Loopback1", ipv6_addresses=[
            CanonicalIPv6Address(ip="fe80::1", prefix_length=128, scope="link-local"),
        ],
    )])
    lines = _output("aruba_aoss", tree)
    at = lines.index("ipv6 address fe80::1 link-local")
    assert lines[at - 1] == (
        "; review: fe80::1/128 link-local is written with no prefix length: an "
        "AOS-S loopback address has none"
    )
