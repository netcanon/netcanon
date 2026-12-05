"""A VLAN merge puts no port on both lists of one VLAN.

A trunk carries VLAN 1 untagged and VLAN 10 tagged, and the VLAN
pane's map gives VLAN 10 the id 1, or VLAN 1 the id 10.  The port's
own lines then make the merged VLAN its untagged VLAN, and every
target that writes a port from those lines wrote it so.  AOS-S is
written from the VLANs' member lists, which the merge joined as they
stood: the merged VLAN's stanza had ``untagged <port>`` AND ``tagged
<port>``, in a job whose warnings spoke of the VLANs only.  The merge
now takes such a port off the merged VLAN's tagged list, and says so.

The output is read back with the AOS-S parser, which keeps a port that
a VLAN's text lists both ways on both lists, so a port on both lines
of the output is on both lists of the tree read back.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_SOURCE = """hostname sw
!
vlan 10
 name users
!
interface GigabitEthernet1/0/1
 switchport mode trunk
 switchport trunk allowed vlan 1,10
!
interface GigabitEthernet1/0/2
 switchport mode access
 switchport access vlan 10
!
end
"""


@pytest.mark.parametrize(
    ("vlan_map", "merged"), [({10: 1}, 1), ({1: 10}, 10)], ids=["10-to-1", "1-to-10"],
)
def test_the_merged_vlan_is_the_trunks_untagged_vlan_on_aoss(vlan_map, merged) -> None:
    aoss = get_codec("aruba_aoss")
    job = run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), aoss, _SOURCE,
        port_rename_map={}, vlan_rename_map=vlan_map, force=True,
    )
    assert job.rendered is not None, job.error
    trunk = job.port_renames["GigabitEthernet1/0/1"]
    access = job.port_renames["GigabitEthernet1/0/2"]
    (vlan,) = [v for v in aoss.parse(job.rendered).vlans if v.id == merged]
    assert trunk in vlan.untagged_ports, job.rendered
    assert trunk not in vlan.tagged_ports, job.rendered
    # The access port of the other VLAN is untagged in the merged one.
    assert access in vlan.untagged_ports
    assert any(
        "taken off its tagged list" in w and repr(trunk) in w for w in job.warnings
    ), job.warnings
