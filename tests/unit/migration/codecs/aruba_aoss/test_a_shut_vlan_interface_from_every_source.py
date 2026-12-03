"""A VLAN interface that is shut on the source does not come up on AOS-S.

An AOS-S VLAN holds its address and has no admin state, so a shut VLAN
interface written as its VLAN's address is up on the switch.  Up to 0.7.7
that was so from every grammar; since 0.8.0 the renderer leaves such an
interface out under a ``; review:`` line, and the review line holds the
job.  The 0.8.0 known limitations still said it arrived up, from a bullet
written before that change, and nothing walked every source.

Here a shut VLAN interface holding an address is sent from every public
source codec onto AOS-S through the plan path (with an empty port map, as
every plan endpoint does), and the output is read twice: as text, where
the address may stand on no line but a review line, and with the AOS-S
parser, where no interface and no VLAN may hold it.  The job may not say
``completed``.  The sources are compared for equality with the public
codecs, so a new codec fails until it has its text here.

The IOS XR ``BVI`` is apart: its classifier reads no ``BVI`` name, so the
interface is written under its own name, with ``disable``, and the job is
held for the name (``untranslated_ports``).  The AOS-S renderer's own
tests, by grammar, are in ``test_a_vlan_interface_of_its_grammar.py`` and
``test_an_interface_that_stands_for_a_vlan.py``.
"""

from __future__ import annotations

import types
from typing import Any

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_ADDRESS = "10.10.0.1"
_WHY = "is disabled, and an AOS-S VLAN cannot be"

_NETCONF = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<rpc-reply xmlns="urn:ietf:params:xml:ns:netconf:base:1.0" message-id="101"><data>\n'
    '<interfaces xmlns="http://openconfig.net/yang/interfaces">'
    "<interface><name>Vlan10</name><config><name>Vlan10</name><enabled>false</enabled></config>"
    '<subinterfaces><subinterface><index>0</index><ipv4 xmlns="http://openconfig.net/yang/interfaces/ip">'
    f"<addresses><address><ip>{_ADDRESS}</ip><config><ip>{_ADDRESS}</ip>"
    "<prefix-length>24</prefix-length></config></address></addresses>"
    "</ipv4></subinterface></subinterfaces></interface>"
    "</interfaces></data></rpc-reply>\n"
)

#: A shut VLAN interface that holds ``10.10.0.1/24``, in each source
#: grammar, and the name the review line gives it.
SOURCES: dict[str, tuple[str, str]] = {
    "arista_eos": ("Vlan10", (
        "hostname s1\nvlan 10\ninterface Ethernet1\n   switchport access vlan 10\n"
        f"interface Vlan10\n   shutdown\n   ip address {_ADDRESS}/24\n"
    )),
    "aruba_aoscx": ("vlan 10", (
        "hostname s1\nvlan 10\ninterface 1/1/1\n    no shutdown\n    no routing\n    vlan access 10\n"
        f"interface vlan 10\n    shutdown\n    ip address {_ADDRESS}/24\n"
    )),
    "cisco_iosxe": ("Vlan10", _NETCONF),
    "cisco_iosxe_cli": ("Vlan10", (
        "hostname s1\nvlan 10\ninterface GigabitEthernet1/0/1\n switchport mode access\n"
        f" switchport access vlan 10\ninterface Vlan10\n ip address {_ADDRESS} 255.255.255.0\n shutdown\n"
    )),
    "cisco_iosxr": ("GigabitEthernet0/0/0/1.10", (
        "hostname s1\ninterface GigabitEthernet0/0/0/1\n!\ninterface GigabitEthernet0/0/0/1.10\n"
        f" shutdown\n encapsulation dot1q 10\n ipv4 address {_ADDRESS} 255.255.255.0\n!\n"
    )),
    "cisco_nxos": ("Vlan10", (
        "hostname s1\nfeature interface-vlan\nvlan 10\ninterface Ethernet1/1\n  switchport\n"
        "  switchport mode access\n  switchport access vlan 10\ninterface Vlan10\n  shutdown\n"
        f"  ip address {_ADDRESS}/24\n"
    )),
    "dell_os10": ("vlan10", (
        f"hostname s1\ninterface vlan10\n shutdown\n ip address {_ADDRESS}/24\n"
        "interface ethernet1/1/1\n switchport access vlan 10\n"
    )),
    "fortigate_cli": ("vlan10", (
        'config system global\n    set hostname "s1"\nend\nconfig system interface\n'
        '    edit "port1"\n        set vdom "root"\n        set type physical\n    next\n'
        f'    edit "vlan10"\n        set vdom "root"\n        set ip {_ADDRESS} 255.255.255.0\n'
        '        set status down\n        set interface "port1"\n        set vlanid 10\n    next\nend\n'
    )),
    "juniper_junos": ("irb.10", (
        "set system host-name s1\nset vlans v10 vlan-id 10\nset vlans v10 l3-interface irb.10\n"
        "set interfaces ge-0/0/1 unit 0 family ethernet-switching vlan members v10\n"
        f"set interfaces irb unit 10 disable\nset interfaces irb unit 10 family inet address {_ADDRESS}/24\n"
    )),
    "mikrotik_routeros": ("vlan10", (
        "/system identity\nset name=s1\n/interface vlan\n"
        "add disabled=yes interface=ether1 name=vlan10 vlan-id=10\n/ip address\n"
        f"add address={_ADDRESS}/24 interface=vlan10\n"
    )),
    "opnsense": ("vlan0.10", (
        '<?xml version="1.0"?>\n<opnsense>\n'
        "  <system><hostname>s1</hostname><domain>example.test</domain></system>\n"
        "  <interfaces>\n"
        f"    <opt1><if>vlan0.10</if><ipaddr>{_ADDRESS}</ipaddr><subnet>24</subnet></opt1>\n"
        "  </interfaces>\n"
        "  <vlans>\n    <vlan><if>igb2</if><tag>10</tag><vlanif>vlan0.10</vlanif></vlan>\n"
        "  </vlans>\n</opnsense>\n"
    )),
    "vyos": ("eth0.10", (
        "set system host-name s1\nset interfaces ethernet eth0 vif 10 disable\n"
        f"set interfaces ethernet eth0 vif 10 address {_ADDRESS}/24\n"
    )),
}


def _job(source: str, raw: str) -> Any:
    return run_plan_with_checked_names(
        get_codec(source), get_codec("aruba_aoss"), raw, port_rename_map={},
    )


def _problems(job: Any, name: str) -> list[str]:
    """What is wrong with *job*, the translation of a shut VLAN interface
    *name* holding ``_ADDRESS`` onto AOS-S."""
    problems: list[str] = []
    if job.status == MigrationJobStatus.completed:
        problems.append("the job says completed")
    out = job.rendered or ""
    live = [
        line.strip() for line in out.splitlines()
        if _ADDRESS in line and not line.lstrip().startswith(";")
    ]
    if live:
        problems.append(f"the address is on a line of the output: {live}")
    # A unit of a port is named in the output as the port translator
    # renamed it (``eth0.10`` is ``1.10``).
    shown = (getattr(job, "port_renames", None) or {}).get(name, name)
    review = f"; review: interface {shown} {_WHY}; not written"
    if review not in [line.strip() for line in out.splitlines()]:
        problems.append(f"no review line for {shown}")
    if out:
        tree = get_codec("aruba_aoss").parse(out)
        holders = [
            f"interface {i.name}" for i in tree.interfaces
            if any(a.ip == _ADDRESS for a in i.ipv4_addresses)
        ] + [
            f"vlan {v.id}" for v in tree.vlans
            if any(a.ip == _ADDRESS for a in v.ipv4_addresses)
        ]
        if holders:
            problems.append(f"the AOS-S parser reads the address on {holders}")
    return problems


def test_every_public_source_is_here() -> None:
    assert set(SOURCES) == set(list_public_codecs()) - {"aruba_aoss"}


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_a_shut_vlan_interface_is_not_up_on_aoss(source: str) -> None:
    name, raw = SOURCES[source]
    tree = get_codec(source).parse(raw)
    shut = [i for i in tree.interfaces if i.name == name]
    # The source text says what it is meant to: one interface, shut,
    # holding the address (on itself, or on its VLAN's record).
    assert [i.enabled for i in shut] == [False], (source, [i.name for i in tree.interfaces])
    held = [a.ip for i in shut for a in i.ipv4_addresses] + [
        a.ip for v in tree.vlans for a in v.ipv4_addresses
    ]
    assert _ADDRESS in held, source
    assert _problems(_job(source, raw), name) == []


def test_an_iosxr_bvi_is_held_for_its_name_and_written_disabled() -> None:
    raw = (
        "hostname s1\ninterface BVI10\n shutdown\n"
        f" ipv4 address {_ADDRESS} 255.255.255.0\n!\n"
    )
    job = _job("cisco_iosxr", raw)
    assert job.status == MigrationJobStatus.partial
    assert job.untranslated_ports == ["BVI10"]
    lines = (job.rendered or "").splitlines()
    body = lines[lines.index("interface BVI10") + 1:]
    body = body[:body.index("   exit")]
    assert "   disable" in body and "   enable" not in body, body


@pytest.mark.parametrize("defect", ["completed", "live", "unsaid", "parsed"])
def test_the_check_sees_each_defect(defect: str) -> None:
    name, raw = SOURCES["cisco_iosxe_cli"]
    job = _job("cisco_iosxe_cli", raw)
    assert _problems(job, name) == []
    out = job.rendered or ""
    review = f"; review: interface {name} {_WHY}; not written"
    if defect == "completed":
        broken = types.SimpleNamespace(status=MigrationJobStatus.completed, rendered=out)
        expected = "the job says completed"
    elif defect == "live":
        broken = types.SimpleNamespace(
            status=job.status, rendered=out.replace("vlan 10\n", f"vlan 10\n   ; x {_ADDRESS}\n", 1)
            + f"\n; {_ADDRESS}\nhostname {_ADDRESS}\n",
        )
        expected = "the address is on a line of the output"
    elif defect == "unsaid":
        broken = types.SimpleNamespace(status=job.status, rendered=out.replace(review, ";"))
        expected = f"no review line for {name}"
    else:
        broken = types.SimpleNamespace(
            status=job.status,
            rendered=out.replace("vlan 10\n", f"vlan 10\n   ip address {_ADDRESS}/24\n", 1),
        )
        expected = "the AOS-S parser reads the address"
    assert any(p.startswith(expected) for p in _problems(broken, name)), (defect, _problems(broken, name))
