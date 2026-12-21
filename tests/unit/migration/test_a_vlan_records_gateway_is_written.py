"""A VLAN record's address keeps its gateway on the interface written for it.

The Junos parser folds the address of an `irb` unit that a VLAN binds
with `l3-interface` onto the VLAN, gateway and all, and keeps no
interface for the unit.  A target that states a VLAN's address on an
interface of the VLAN gets one written for it
(`synthesize_svis_from_vlan_l3`), and that interface held the address
alone: the anycast gateway of a Junos leaf was in no output of EOS,
AOS-CX, NX-OS or IOS-XE, each of which has a form for it.

Each of the two ways Juniper has to state such a gateway is sent through
the plan path onto each of the four, and the output's own lines for it,
typed here by hand from each target's grammar, are looked for in the
VLAN's stanza.  The output is read by its target's parser as well.  The
last tests hand the check the interface as it was written before.
"""

from __future__ import annotations

import pytest

import netcanon.migration.canonical.transforms as transforms
import netcanon.migration.codecs.aruba_aoscx.render as aoscx_render
import netcanon.migration.codecs.cisco_nxos.render as nxos_render
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalIPv4Address,
    CanonicalVlan,
)
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_VLAN = """set system host-name leaf1
set vlans V20 vlan-id 20
set vlans V20 vxlan vni 10020
set vlans V20 l3-interface irb.20
"""
#: The gateway is the unit's own address, with one `mac` on every leaf.
_OWN = _VLAN + """set interfaces irb unit 20 family inet address 192.0.2.1/24
set interfaces irb unit 20 mac 02:00:00:00:00:0a
"""
#: The gateway stands beside the unit's own address, with its own MAC.
_BESIDE = _VLAN + (
    "set interfaces irb unit 20 family inet address 192.0.2.2/24 "
    "virtual-gateway-address 192.0.2.1\n"
    "set interfaces irb unit 20 virtual-gateway-v4-mac 02:00:00:00:00:0a\n"
)

_HEADER = {
    "arista_eos": "interface Vlan20",
    "aruba_aoscx": "interface vlan 20",
    "cisco_iosxe_cli": "interface Vlan20",
    "cisco_nxos": "interface Vlan20",
}

#: What the VLAN's stanza has for each source, and what the switch has.
_WRITTEN = {
    "arista_eos": (
        ["ip address virtual 192.0.2.1/24"],
        ["ip virtual-router mac-address 02:00:00:00:00:0a"],
    ),
    "aruba_aoscx": (
        [
            "ip address 192.0.2.1/24",
            "active-gateway ip mac 02:00:00:00:00:0a",
            "active-gateway ip 192.0.2.1",
        ],
        [],
    ),
    "cisco_iosxe_cli": (
        ["mac-address 0200.0000.000a", "ip address 192.0.2.1 255.255.255.0"], [],
    ),
    "cisco_nxos": (
        ["ip address 192.0.2.1/24", "fabric forwarding mode anycast-gateway"],
        ["fabric forwarding anycast-gateway-mac 0200.0000.000a"],
    ),
}

#: The two that have a form for a gateway beside the address.
_WRITTEN_BESIDE = {
    "arista_eos": ["ip address 192.0.2.2/24", "ip virtual-router address 192.0.2.1"],
    "aruba_aoscx": [
        "ip address 192.0.2.2/24",
        "active-gateway ip mac 02:00:00:00:00:0a",
        "active-gateway ip 192.0.2.1",
    ],
}


def _output(target: str, source: str) -> str:
    job = run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec(target), source, port_rename_map={},
    )
    assert job.rendered, job.error
    return job.rendered


def _stanza(text: str, header: str) -> list[str]:
    """The indented lines under ``header``, which the text has once."""
    lines = text.splitlines()
    assert lines.count(header) == 1, header
    body: list[str] = []
    for line in lines[lines.index(header) + 1:]:
        if line[:1] != " ":
            break
        body.append(line.strip())
    return body


def _not_written(target: str) -> list[str]:
    """The lines of the unit's own gateway that ``target``'s output has not."""
    text = _output(target, _OWN)
    here, of_the_switch = _WRITTEN[target]
    body = _stanza(text, _HEADER[target])
    return [
        *(line for line in here if line not in body),
        *(line for line in of_the_switch if line not in text.splitlines()),
    ]


@pytest.mark.parametrize("target", sorted(_HEADER))
def test_a_gateway_that_is_the_address_is_written(target: str) -> None:
    assert _not_written(target) == []


@pytest.mark.parametrize("target", sorted(_HEADER))
def test_the_target_reads_it_back(target: str) -> None:
    tree = get_codec(target).parse(_output(target, _OWN))
    (record,) = [i for i in tree.interfaces if i.ipv4_addresses]
    assert [
        (a.ip, a.prefix_length, a.virtual_gateway_address, a.is_secondary)
        for a in record.ipv4_addresses
    ] == [("192.0.2.1", 24, "192.0.2.1", False)]
    assert tree.anycast_gateway_mac == "02:00:00:00:00:0a"


@pytest.mark.parametrize("target", sorted(_WRITTEN_BESIDE))
def test_a_gateway_beside_the_address_is_written(target: str) -> None:
    body = _stanza(_output(target, _BESIDE), _HEADER[target])
    assert [line for line in _WRITTEN_BESIDE[target] if line not in body] == []


def test_ios_xe_says_a_gateway_beside_the_address() -> None:
    """IOS-XE has no form for it, and says so as on any interface."""
    body = _stanza(_output("cisco_iosxe_cli", _BESIDE), _HEADER["cisco_iosxe_cli"])
    assert "ip address 192.0.2.2 255.255.255.0" in body
    assert [line for line in body if line.startswith("! review:") and "192.0.2.1" in line]


@pytest.mark.parametrize("target", ["arista_eos", "aruba_aoscx"])
def test_the_two_that_write_both_declare_it(target: str) -> None:
    path = "/vlans/vlan/ipv4/address/virtual-gateway-address"
    assert get_codec(target).capabilities.classify(path) == "supported"


def test_the_first_address_is_the_primary_one() -> None:
    """Whatever the record says: an interface with no primary address has
    none a device takes."""
    addresses = [
        CanonicalIPv4Address(ip="192.0.2.1", prefix_length=24, is_secondary=True),
        CanonicalIPv4Address(
            ip="198.51.100.1", prefix_length=24, virtual_gateway_address="198.51.100.1",
        ),
    ]
    tree = CanonicalIntent(
        hostname="r", vlans=[CanonicalVlan(id=20, name="V20", ipv4_addresses=addresses)],
    )
    (made,) = transforms.synthesize_svis_from_vlan_l3(tree)
    assert [
        (a.ip, a.is_secondary, a.virtual_gateway_address) for a in made.ipv4_addresses
    ] == [("192.0.2.1", False, ""), ("198.51.100.1", True, "198.51.100.1")]
    assert [a.is_secondary for a in addresses] == [True, False]


@pytest.mark.parametrize("target", sorted(_HEADER))
def test_the_check_sees_the_gateway_left_out(
    target: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The interface as it was made: the address, and nothing else."""
    original = transforms.synthesize_svis_from_vlan_l3

    def the_address_alone(intent, name=None):
        return [
            made.model_copy(update={"ipv4_addresses": [
                CanonicalIPv4Address(
                    ip=a.ip, prefix_length=a.prefix_length, is_secondary=a.is_secondary,
                )
                for a in made.ipv4_addresses
            ]})
            for made in original(intent, name)
        ]

    for module in (transforms, nxos_render, aoscx_render):
        monkeypatch.setattr(module, "synthesize_svis_from_vlan_l3", the_address_alone)
    assert _not_written(target)
