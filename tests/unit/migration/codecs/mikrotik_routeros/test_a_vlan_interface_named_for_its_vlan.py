"""A RouterOS VLAN interface on an ethernet port, named ``vlan20``, is a
tagged sub-interface of that port on the target, not the target's own
VLAN interface 20.

RouterOS lets an operator name an interface as they like, and ``vlan20``
is what most VLAN interfaces are named.  Written under that name, NX-OS
would read ``interface vlan20`` as a VLAN interface of the whole switch.
A job gives it the name of its port and its tag instead.

What each target writes is typed here by hand, so that no parser of the
product is asked: the lines, one after another, without indentation.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_CONFIG = """\
# 2026-01-02 03:04:05 by RouterOS 7.18.2
/interface ethernet
set [ find default-name=ether1 ] name=ether1
set [ find default-name=ether2 ] name=ether2
set [ find default-name=ether3 ] name=ether3
/interface vlan
add interface=ether1 name=vlan30 vlan-id=30
add interface=ether2 name=vlan20 vlan-id=20
/ip address
add address=192.0.2.1/24 interface=vlan20
add address=203.0.113.1/24 interface=vlan30
"""

#: ether2, VLAN 20, 192.0.2.1 and ether1, VLAN 30, 203.0.113.1: the
#: runs of lines each target has for one of them, ``{p}`` the port's
#: number, ``{v}`` the VLAN and ``{a}`` the address.
_WRITTEN: dict[str, list[str]] = {
    "arista_eos": ["interface Ethernet{p}.{v}\nencapsulation dot1q vlan {v}\nip address {a}/24"],
    "aruba_aoscx": ["interface 1/1/{p}.{v}\nno shutdown\nencapsulation dot1q {v}\nip address {a}/24"],
    # A switch with no routed sub-interface: the VLAN, tagged on the port.
    "aruba_aoss": ["vlan {v}\ntagged {p}\nip address {a}/24"],
    "cisco_iosxe_cli": [
        "interface GigabitEthernet0/{p}.{v}\nencapsulation dot1Q {v}\nip address {a} 255.255.255.0",
    ],
    "cisco_iosxr": [
        "interface GigabitEthernet0/0/0/{p}.{v}\nencapsulation dot1q {v}\nipv4 address {a} 255.255.255.0",
    ],
    "cisco_nxos": [
        "interface Ethernet0/{p}.{v}\nno shutdown\nno switchport\nencapsulation dot1q {v}\nip address {a}/24",
    ],
    # No line for the tag: the job is partial for it, below.
    "dell_os10": ["interface ethernet1/1/{p}.{v}\nno shutdown\nno switchport\nip address {a}/24"],
    "fortigate_cli": [
        'edit "port{p}.{v}"\nset type vlan\nset vlanid {v}\nset interface "port{p}"\nset ip {a} 255.255.255.0',
    ],
    "juniper_junos": [
        "set interfaces ge-0/0/{p} vlan-tagging\nset interfaces ge-0/0/{p} unit {v} vlan-id {v}\n"
        "set interfaces ge-0/0/{p} unit {v} family inet address {a}/24",
    ],
    "mikrotik_routeros": [
        "add interface=ether{p} name=vlan{v} vlan-id={v}", "add address={a}/24 interface=vlan{v}",
    ],
    "opnsense": [
        "<if>igb{p}.{v}</if>\n<enable/>\n<ipaddr>{a}</ipaddr>\n<subnet>24</subnet>",
        "<if>igb{p}</if>\n<tag>{v}</tag>",
    ],
    "vyos": ['ethernet eth{p} {{\nvif {v} {{\naddress "{a}/24"'],
}

#: The port of OpenConfig XML holds its sub-interfaces: read apart.
_XML = "cisco_iosxe"

#: The targets that do not hold the tag on a port of its own, whose jobs
#: say so.
_SAID = {"aruba_aoss", "dell_os10"}

_BOTH = [(2, 20, "192.0.2.1"), (1, 30, "203.0.113.1")]

#: A VLAN interface of the target's own, in any grammar that has one.
_OWN = re.compile(r"(?im)^\s*interface vlan ?(?:20|30)\b|\birb\b|\bvif-?vlan")


def _job(target: str):
    return run_plan_with_checked_names(get_codec("mikrotik_routeros"), get_codec(target), _CONFIG, {})


def _lines(text: str) -> str:
    return "\n" + "\n".join(line.strip() for line in text.splitlines()) + "\n"


def test_each_public_codec_is_here() -> None:
    assert set(_WRITTEN) | {_XML} == set(list_public_codecs())


@pytest.mark.parametrize("target", sorted(_WRITTEN))
def test_the_tag_and_the_address_are_on_the_port(target: str) -> None:
    job = _job(target)
    written = _lines(job.rendered or "")
    for port, vlan, address in _BOTH:
        for run in _WRITTEN[target]:
            assert "\n" + run.format(p=port, v=vlan, a=address) + "\n" in written
        assert written.count(address) == 1
    assert not _OWN.search(written)
    assert job.status.value == ("partial" if target in _SAID else "completed")


def test_openconfig_has_each_under_its_port() -> None:
    job = _job(_XML)
    text = job.rendered or ""
    for port, vlan, address in _BOTH:
        (holder,) = [part for part in text.split("<interface>") if address in part]
        assert f"<name>GigabitEthernet0/{port}</name>" in holder
        assert f"<oc-vlan:vlan-id>{vlan}</oc-vlan:vlan-id>" in holder
        assert f"<index>{vlan}</index>" in holder
    assert not re.search(r"<name>[Vv]lan", text)
    assert job.status.value == "completed"
