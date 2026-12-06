"""An AOS-S port that a VLAN lists both tagged and untagged.

HPE gives a port one participation in each VLAN -- tagged, untagged,
no or forbid -- so a config that lists one port both ways in one VLAN
states two things the switch cannot both hold, and the parser does not
read which one it keeps.  The parser kept both memberships, and every
target was written both: on a target whose trunk list holds its native
VLAN (the tree's convention), a VLAN the switch may carry tagged came
out carried untagged, in a job that said ``completed``.  HPE's own
one-line example, ``interface 1,6,7-10 tagged vlan 1,3,5``, does this
on a config whose VLAN 1 lists those ports untagged.

Neither membership is translated now, and a row of the job's
``dropped_tier3_sections`` names the VLAN and the first few ports, as
a row names a port's line for a VLAN no stanza declares.  A membership
a later ``no`` line takes out is not one of the two.  No committed AOS-S input has
the shape: the texts here are typed, in the forms HPE documents.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.aruba_aoss.codec import ArubaAOSSCodec
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_AOSS = ArubaAOSSCodec()

#: The two in a VLAN stanza: ports 1 and 2 are untagged and tagged in
#: VLAN 1, and VLAN 10 makes all four trunks.
_IN_THE_VLAN = """\
hostname "sw"
vlan 1
   name "DEFAULT_VLAN"
   untagged 1-4
   tagged 1-2
   exit
vlan 10
   name "TEN"
   tagged 1-4
   exit
"""

#: HPE's example: the ports' own stanza tags them in VLAN 1, which
#: lists them untagged.
_IN_THE_PORT = """\
hostname "sw"
vlan 1
   name "DEFAULT_VLAN"
   untagged 1-10
   exit
vlan 3
   name "THREE"
   exit
vlan 5
   name "FIVE"
   exit
interface 1,6,7-10
   tagged vlan 1,3,5
   exit
"""


def _vlan(tree, vid: int):
    return next(v for v in tree.vlans if v.id == vid)


def _rows(tree) -> list[str]:
    return [row for row in tree.dropped_tier3_sections if "listed tagged and untagged" in row]


def test_in_a_vlan_stanza_neither_is_translated_and_a_row_says_so() -> None:
    tree = _AOSS.parse(_IN_THE_VLAN)
    one = _vlan(tree, 1)
    assert one.untagged_ports == ["3", "4"]
    assert one.tagged_ports == []
    assert _vlan(tree, 10).tagged_ports == ["1", "2", "3", "4"]
    assert _rows(tree) == [
        "vlan 1 (ports 1,2: listed tagged and untagged, where a port has one of "
        "the two in a VLAN and which one is not read; not translated)"
    ]


def test_hpes_own_example_leaves_vlan_1_to_the_ports_it_does_not_name() -> None:
    tree = _AOSS.parse(_IN_THE_PORT)
    one = _vlan(tree, 1)
    assert one.untagged_ports == ["2", "3", "4", "5"]
    assert one.tagged_ports == []
    for vid in (3, 5):
        assert _vlan(tree, vid).tagged_ports == ["1", "6", "7", "8", "9", "10"]
    # Six ports: the row names four and counts the rest.
    assert _rows(tree) == [
        "vlan 1 (ports 1,6,7,8 and 2 more: listed tagged and untagged, where a "
        "port has one of the two in a VLAN and which one is not read; not translated)"
    ]


def test_a_membership_a_later_line_takes_out_is_not_one_of_the_two() -> None:
    text = _IN_THE_VLAN.replace("   tagged 1-2\n", "   tagged 1-2\n   no tagged 1-2\n")
    tree = _AOSS.parse(text)
    one = _vlan(tree, 1)
    assert one.untagged_ports == ["1", "2", "3", "4"]
    assert one.tagged_ports == []
    assert _rows(tree) == []


def test_a_port_in_no_other_list_keeps_its_record() -> None:
    """A port named only by the two keeps the record a port named by a
    list has: it is a port of the switch, in no VLAN the output can
    say, and not a port the output leaves out."""
    text = 'hostname "sw"\nvlan 1\n   name "DEFAULT_VLAN"\n   untagged 1-4\n   tagged 4\n   exit\n'
    tree = _AOSS.parse(text)
    assert _vlan(tree, 1).untagged_ports == ["1", "2", "3"]
    assert sorted(i.name for i in tree.interfaces) == ["1", "2", "3", "4"]
    assert _rows(tree) == [
        "vlan 1 (port 4: listed tagged and untagged, where a port has one of "
        "the two in a VLAN and which one is not read; not translated)"
    ]


@pytest.mark.parametrize(("text", "carried"), [(_IN_THE_VLAN, [10]), (_IN_THE_PORT, [3, 5])])
def test_the_port_record_carries_neither(text: str, carried: list[int]) -> None:
    """The port's own record, which most renderers write a port from,
    has VLAN 1 neither as its untagged VLAN nor on its list, and keeps
    the VLANs it is tagged in alone."""
    tree = _AOSS.parse(text)
    port = next(i for i in tree.interfaces if i.name == "1")
    assert port.trunk_allowed_vlans == carried
    assert port.trunk_native_vlan is None
    assert port.access_vlan is None


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
def test_every_job_says_the_two(target: str) -> None:
    """The row reaches the job onto every target."""
    job = run_plan_with_checked_names(_AOSS, get_codec(target), _IN_THE_VLAN, port_rename_map={})
    assert [row for row in job.dropped_tier3_sections or [] if "listed tagged and untagged" in row] == [
        "vlan 1 (ports 1,2: listed tagged and untagged, where a port has one of "
        "the two in a VLAN and which one is not read; not translated)"
    ]
