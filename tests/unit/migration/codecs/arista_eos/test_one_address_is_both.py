"""EOS ``ip address virtual`` is one address: the interface's own and
the gateway.

Arista's manual ("VXLAN Configuration", ``ip address virtual``) gives
the address to the VLAN interface as its primary IPv4 address and as its
virtual one, and asks that the interface's other IPv4 addresses be
removed first.  The parser held it as a gateway with no address of its
own, so a target wrote a line with no address in it (``ip address /24``
on AOS-CX, IOS-XE, NX-OS and AOS-S, ``family inet address /24`` on
Junos), in jobs that were ``partial`` and said nothing of it.  And a
gateway that is the interface's own address (NX-OS ``fabric forwarding
mode anycast-gateway``) was written as two lines, ``ip address virtual
X/M`` and ``ip address X/M``.

The outputs are read as text, by a reader of this module: the address
has to be there, and no line may have a prefix length or a mask with no
address before it.  ``ipv6 address virtual`` is taken to be the same (no
page of Arista's was found that says so for IPv6).
"""

from __future__ import annotations

import re

import pytest

import netcanon.migration  # noqa: F401  (registers the codecs)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

EOS = get_codec("arista_eos")
PUBLIC = list_public_codecs()

LEAF = (
    "hostname leaf1\n"
    "vlan 10\n"
    "!\n"
    "interface Vlan10\n"
    "   ip address virtual 10.1.10.1/24\n"
    "   ip address virtual 10.1.100.1/24 secondary\n"
    "   ipv6 address virtual 2001:db8:10::1/64\n"
    "!\n"
    "interface Vxlan1\n"
    "   vxlan source-interface Loopback1\n"
    "   vxlan udp-port 4789\n"
    "   vxlan vlan 10 vni 10010\n"
    "!\n"
    "ip virtual-router mac-address 00:1c:73:00:dc:01\n"
)

NXOS = (
    "hostname leaf1\n"
    "feature interface-vlan\n"
    "fabric forwarding anycast-gateway-mac 001c.7300.dc01\n"
    "vlan 10\n"
    "  vn-segment 10010\n"
    "interface Vlan10\n"
    "  no shutdown\n"
    "  ip address 10.1.10.1/24\n"
    "  fabric forwarding mode anycast-gateway\n"
)

#: The targets that write no interface for a VLAN interface: their
#: classifiers have no name for one, and the job says so.
_WRITES_NO_SVI = {"cisco_iosxr", "vyos"}

#: The targets that write an interface's first IPv4 address only.
_ONE_IPV4 = {"opnsense"}

#: A length or a mask where an address goes, right after the word that
#: opens the address: ``ip address /24``, ``address=/24``, ``ip address
#: 255.255.255.0``, ``set ip  255.255.255.0``, ``<ipaddr></ipaddr>``.
_NO_ADDRESS = re.compile(
    r"(?:\baddress(?:=|[ ]+)/[0-9]+)"
    r"|(?:\bip address[ ]+255\.[0-9.]+[ ]*$)"
    r"|(?:\bset ip[ ]+255\.[0-9.]+[ ]*$)"
    r"|(?:<ipaddr></ipaddr>)|(?:<ip></ip>)",
    re.MULTILINE,
)


def _job(source: str, target: str, text: str):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _stanza(text: str, header: str) -> list[str]:
    lines = text.splitlines()
    at = lines.index(header)
    body = []
    for line in lines[at + 1:]:
        if not line.startswith(" "):
            break
        body.append(line.strip())
    return body


def _held(tree, name: str) -> list[tuple[str, int, bool, str]]:
    iface = next(i for i in tree.interfaces if i.name == name)
    return [
        (a.ip, a.prefix_length, a.is_secondary, a.virtual_gateway_address)
        for a in (*iface.ipv4_addresses, *iface.ipv6_addresses)
    ]


def test_it_is_read_as_the_interfaces_own_address():
    assert _held(EOS.parse(LEAF), "Vlan10") == [
        ("10.1.10.1", 24, False, "10.1.10.1"),
        ("10.1.100.1", 24, True, "10.1.100.1"),
        ("2001:db8:10::1", 64, False, "2001:db8:10::1"),
    ]


@pytest.mark.parametrize("declared", [True, False])
def test_the_vlan_holds_what_its_interface_holds(declared: bool):
    """The record a target that writes addresses under its VLANs reads:
    the address with its gateway and its secondary flag, on a VLAN the
    config declares and on one only its interface names."""
    text = LEAF if declared else LEAF.replace("vlan 10\n!\n", "", 1)
    assert text.startswith("hostname leaf1\nvlan 10\n") == declared
    (vlan,) = EOS.parse(text).vlans
    assert [
        (a.ip, a.prefix_length, a.is_secondary, a.virtual_gateway_address)
        for a in vlan.ipv4_addresses
    ] == [
        ("10.1.10.1", 24, False, "10.1.10.1"),
        ("10.1.100.1", 24, True, "10.1.100.1"),
    ]


def test_the_vlans_address_is_a_record_of_its_own():
    """A pass that edits one of the two does not edit the other."""
    tree = EOS.parse(LEAF)
    svi = next(i for i in tree.interfaces if i.name == "Vlan10")
    tree.vlans[0].ipv4_addresses[0].virtual_gateway_address = ""
    assert svi.ipv4_addresses[0].virtual_gateway_address == "10.1.10.1"


def test_it_is_written_as_it_was():
    job = _job("arista_eos", "arista_eos", LEAF)
    assert _stanza(job.rendered, "interface Vlan10") == [
        "ip address virtual 10.1.10.1/24",
        "ip address virtual 10.1.100.1/24 secondary",
        "ipv6 address virtual 2001:db8:10::1/64",
    ]
    assert _held(EOS.parse(job.rendered), "Vlan10") == _held(EOS.parse(LEAF), "Vlan10")


def test_a_gateway_that_is_the_address_is_one_line():
    """An NX-OS anycast SVI: ``ip address X/M`` beside ``ip address
    virtual X/M`` read back as two records."""
    job = _job("cisco_nxos", "arista_eos", NXOS)
    assert _stanza(job.rendered, "interface Vlan10") == ["ip address virtual 10.1.10.1/24"]
    assert _held(EOS.parse(job.rendered), "Vlan10") == [
        ("10.1.10.1", 24, False, "10.1.10.1"),
    ]
    back = _job("arista_eos", "cisco_nxos", job.rendered)
    body = _stanza(back.rendered, "interface Vlan10")
    assert "ip address 10.1.10.1/24" in body
    assert "fabric forwarding mode anycast-gateway" in body


@pytest.mark.parametrize("target", PUBLIC)
def test_every_target_writes_the_address(target: str):
    out = _job("arista_eos", target, LEAF).rendered or ""
    assert not _NO_ADDRESS.findall(out)
    if target in _WRITES_NO_SVI:
        # Both name the address in a comment line; no command has it.
        commands = [line for line in out.splitlines() if not line.lstrip().startswith(("!", "/*"))]
        assert "10.1.10.1" in out
        assert not [line for line in commands if "10.1.10.1" in line]
        return
    assert "10.1.10.1" in out
    assert ("10.1.100.1" in out) == (target not in _ONE_IPV4)


def test_the_pins_name_public_codecs():
    assert set(PUBLIC) >= _WRITES_NO_SVI | _ONE_IPV4


@pytest.mark.parametrize("line", [
    "    ip address /24",
    "   ip address  255.255.255.0",
    "set interfaces irb unit 10 family inet address /24 virtual-gateway-address 10.1.10.1",
    "add address=/24 interface=vlan10",
    "        set ip  255.255.255.0",
    "      <ipaddr></ipaddr>",
])
def test_the_reader_sees_a_line_with_no_address(line: str):
    assert _NO_ADDRESS.search(f"interface x\n{line}\n!\n")


@pytest.mark.parametrize("line", [
    "    ip address 10.1.10.1/24",
    "   ip address 10.1.10.1 255.255.255.0",
    "add address=10.1.10.1/24 interface=vlan10",
    "        set ip 10.1.10.1 255.255.255.0",
])
def test_the_reader_passes_over_a_whole_line(line: str):
    assert not _NO_ADDRESS.search(f"interface x\n{line}\n!\n")
