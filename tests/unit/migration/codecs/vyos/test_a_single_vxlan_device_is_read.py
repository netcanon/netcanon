"""A single VXLAN device's VLAN-to-VNI map is translated, its VLANs as stated.

VyOS 1.4 and later map VLANs to VNIs on one VXLAN device (VyOS's VXLAN
page, "Single VXLAN device (SVD)": ``set interfaces vxlan <interface>
vlan-to-vni <vlan> vni <vni>``).  Up to 0.8.2 the parser read none of it
and said nothing; then a row said the map was not translated, since the
tree's VNI record could not say that its VLAN is stated, beside the VyOS
VNIs whose VLAN is derived from the VNI.  The record says it now
(``vlan_derived``), and the map is read: each entry a VNI on its VLAN,
with the device's source and port, alike from the set form and the
block form.  A target that binds a VNI to a VLAN writes the VLAN with no
comment line; VyOS, whose codec writes for 1.3 as well, writes a device
of its own for each VNI and says that the VLAN is not written.

Read here: the tree, and the output as TEXT for the lines each grammar
binds VNI 10010 to VLAN 10 with, typed by hand for each target.
"""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalVlan,
    CanonicalVxlan,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

#: VyOS's own example of a single VXLAN device, with a source address.
_SET = (
    "set interfaces dummy dum0 address '198.51.100.1/32'\n"
    "set interfaces bridge br0 member interface vxlan0\n"
    "set interfaces vxlan vxlan0 parameters external\n"
    "set interfaces vxlan vxlan0 source-address '198.51.100.1'\n"
    "set interfaces vxlan vxlan0 vlan-to-vni 10 vni '10010'\n"
    "set interfaces vxlan vxlan0 vlan-to-vni 11 vni '10011'\n"
    "set interfaces vxlan vxlan0 vlan-to-vni 30 vni '10030'\n"
)

#: The same config as VyOS prints it.
_BLOCK = """interfaces {
    bridge br0 {
        member {
            interface vxlan0 {
            }
        }
    }
    dummy dum0 {
        address 198.51.100.1/32
    }
    vxlan vxlan0 {
        parameters {
            external
        }
        source-address 198.51.100.1
        vlan-to-vni 10 {
            vni 10010
        }
        vlan-to-vni 11 {
            vni 10011
        }
        vlan-to-vni 30 {
            vni 10030
        }
    }
}
"""

#: The VNIs of the example: (VLAN, VNI, derived, source address, port).
_READ = [
    (10, 10010, False, "198.51.100.1", 8472),
    (11, 10011, False, "198.51.100.1", 8472),
    (30, 10030, False, "198.51.100.1", 8472),
]

#: Per target, the lines that bind VNI 10010 to VLAN 10, as the target's
#: grammar spells them.
_BINDS = {
    "arista_eos": ["vxlan vlan 10 vni 10010"],
    "aruba_aoscx": ["vni 10010", "vlan 10"],
    "cisco_iosxe_cli": ["vlan configuration 10", "member evpn-instance 1 vni 10010"],
    "cisco_nxos": ["vlan 10", "vn-segment 10010"],
}

_VYOS_SAYS = (
    "/* VNI {vni} -- review: the source binds it to VLAN {vlan}; it is "
    "written as a vxlan device of its own, which VyOS binds to a bridge, "
    "and the VLAN is not written (VyOS 1.4 and later state it with "
    "vlan-to-vni on a single VXLAN device) */"
)


def _vnis(tree) -> list[tuple]:
    return [
        (v.vlan_id, v.vni, v.vlan_derived, v.source_address, v.udp_port)
        for v in tree.vxlan_vnis
    ]


def _rows(tree) -> list[str]:
    return [
        row for row in (tree.dropped_tier3_sections or [])
        if row.startswith("interfaces vxlan vlan-to-vni")
    ]


def _run(target: str, text: str = _SET):
    return run_plan_with_checked_names(
        get_codec("vyos"), get_codec(target), text, port_rename_map={},
    )


def _lines(out: str) -> list[str]:
    return [line.strip() for line in out.splitlines()]


@pytest.mark.parametrize("text", [_SET, _BLOCK], ids=["set", "block"])
def test_the_map_is_read(text):
    tree = get_codec("vyos").parse(text)
    assert _vnis(tree) == _READ
    assert _rows(tree) == []


def test_an_entry_that_is_not_a_vlan_and_a_vni_is_a_row():
    text = _SET + (
        "set interfaces vxlan vxlan0 vlan-to-vni 5000 vni '10050'\n"
        "set interfaces vxlan vxlan0 vlan-to-vni 12 vni '99999999'\n"
        "set interfaces vxlan vxlan0 vlan-to-vni 13 vni '1x'\n"
    )
    tree = get_codec("vyos").parse(text)
    assert _vnis(tree) == _READ
    assert _rows(tree) == [
        "interfaces vxlan vlan-to-vni: 3 VLAN-to-VNI mapping(s) of a single "
        "VXLAN device (vxlan0) whose VLAN is not 1-4094 or whose VNI is not "
        "1-16777215: not translated"
    ]


def test_many_devices_are_one_row():
    text = "".join(
        f"set interfaces vxlan vxlan{n} vlan-to-vni {n + 4095} vni '{10000 + n}'\n"
        for n in range(5)
    )
    tree = get_codec("vyos").parse(text)
    assert tree.vxlan_vnis == []
    assert _rows(tree) == [
        "interfaces vxlan vlan-to-vni: 5 VLAN-to-VNI mapping(s) of a single "
        "VXLAN device (vxlan0, vxlan1, vxlan2 and 2 more) whose VLAN is not "
        "1-4094 or whose VNI is not 1-16777215: not translated"
    ]


def test_a_vlan_set_again_is_one_entry():
    """VyOS keeps one ``vni`` leaf under a VLAN: the last one set."""
    tree = get_codec("vyos").parse(
        "set interfaces vxlan vxlan0 vlan-to-vni 10 vni '10010'\n"
        "set interfaces vxlan vxlan0 vlan-to-vni 10 vni '10020'\n"
    )
    assert [(v.vlan_id, v.vni) for v in tree.vxlan_vnis] == [(10, 10020)]


def test_a_device_with_a_vni_of_its_own_is_read_as_before():
    tree = get_codec("vyos").parse(
        "set interfaces vxlan vxlan10 vni '10010'\n"
        "set interfaces vxlan vxlan10 source-address '198.51.100.1'\n"
    )
    assert _vnis(tree) == [(1822, 10010, True, "198.51.100.1", 8472)]
    assert _rows(tree) == []


@pytest.mark.parametrize("target", sorted(_BINDS))
def test_a_target_that_binds_a_vni_writes_the_stated_vlan(target):
    job = _run(target)
    lines = _lines(job.rendered or "")
    for line in _BINDS[target]:
        assert line in lines, (line, job.rendered)
    assert not [line for line in lines if line.startswith("!") and "10010" in line]
    assert not [w for w in job.warnings if "VNI 10010" in w]


def test_junos_binds_a_stated_vlan_it_declares():
    tree = CanonicalIntent(
        source_vendor="vyos",
        vlans=[CanonicalVlan(id=10, name="v10")],
        vxlan_vnis=[CanonicalVxlan(vlan_id=10, vni=10010)],
    )
    out = get_codec("juniper_junos").render(tree)
    assert [
        line for line in _lines(out)
        if line.startswith("set vlans ") and line.endswith("vxlan vni 10010")
    ]
    assert not [line for line in _lines(out) if line.startswith("#") and "10010" in line]


def test_vyos_says_the_vlan_it_does_not_write():
    job = _run("vyos")
    lines = _lines(job.rendered or "")
    for vlan, vni, *_ in _READ:
        assert _VYOS_SAYS.format(vni=vni, vlan=vlan) in lines
        assert f"vni {vni}" in lines
    assert job.status.value == "partial"


def test_vyos_says_nothing_of_a_vni_whose_vlan_is_derived():
    text = (
        "set interfaces vxlan vxlan10 vni '10010'\n"
        "set interfaces vxlan vxlan10 source-address '198.51.100.1'\n"
    )
    out = _run("vyos", text).rendered or ""
    assert "vni 10010" in _lines(out)
    assert "VNI 10010" not in out


@pytest.mark.parametrize("target", list_public_codecs())
def test_a_job_that_does_not_bind_the_vlan_is_held(target):
    """A target with no line above for the binding has a job that is not
    ``completed``: the VLANs are not left out in silence."""
    job = _run(target)
    assert _rows(job) == []
    if target not in _BINDS:
        assert job.status.value == "partial", job.warnings
