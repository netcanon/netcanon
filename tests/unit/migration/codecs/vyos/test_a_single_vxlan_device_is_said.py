"""A single VXLAN device's VLAN-to-VNI map is said, never dropped in silence.

VyOS 1.4 and later map VLANs to VNIs on one VXLAN device (VyOS's VXLAN
page, "Single VXLAN device (SVD)": ``set interfaces vxlan <interface>
vlan-to-vni <vlan> vni <vni>``).  The parser read none of it and said
nothing: such a device has no ``vni`` of its own, so the tree had no VNI,
and every job -- onto VyOS too -- said ``completed`` with the overlay
gone.  The tree's VNI record cannot say that its VLAN is stated, beside
the VyOS VNIs whose VLAN is derived from the VNI, so the map is not
translated: a row of the sections not translated names the devices and
counts the mappings, read alike from the set form and the block form.
"""

from __future__ import annotations

import pytest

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

_ROW = (
    "interfaces vxlan vlan-to-vni: 3 VLAN-to-VNI mapping(s) of a single "
    "VXLAN device (vxlan0): the tree holds no VNI whose VLAN a VyOS config "
    "states, so none is translated"
)


@pytest.mark.parametrize("text", [_SET, _BLOCK], ids=["set", "block"])
def test_the_map_is_a_row(text):
    tree = get_codec("vyos").parse(text)
    assert _ROW in tree.dropped_tier3_sections
    assert tree.vxlan_vnis == []


def test_many_devices_are_one_row():
    text = "".join(
        f"set interfaces vxlan vxlan{n} vlan-to-vni {n + 1} vni '{10000 + n}'\n"
        for n in range(5)
    )
    rows = [
        row for row in get_codec("vyos").parse(text).dropped_tier3_sections
        if row.startswith("interfaces vxlan vlan-to-vni")
    ]
    assert rows == [
        "interfaces vxlan vlan-to-vni: 5 VLAN-to-VNI mapping(s) of a single "
        "VXLAN device (vxlan0, vxlan1, vxlan2 and 2 more): the tree holds no "
        "VNI whose VLAN a VyOS config states, so none is translated"
    ]


def test_a_device_with_a_vni_of_its_own_is_read_as_before():
    tree = get_codec("vyos").parse(
        "set interfaces vxlan vxlan10 vni '10010'\n"
        "set interfaces vxlan vxlan10 source-address '198.51.100.1'\n"
    )
    assert [v.vni for v in tree.vxlan_vnis] == [10010]
    assert not [
        row for row in tree.dropped_tier3_sections if "vlan-to-vni" in row
    ]


@pytest.mark.parametrize("target", list_public_codecs())
def test_every_job_carries_the_row(target):
    job = run_plan_with_checked_names(
        get_codec("vyos"), get_codec(target), _SET, port_rename_map={},
    )
    assert _ROW in (job.dropped_tier3_sections or [])
