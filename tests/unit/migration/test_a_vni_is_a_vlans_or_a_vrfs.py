"""A VNI is a VLAN's or a VRF's, and replicates as its source says.

Two faults of one kind, each in a job that said ``completed``:

* the L3 VNI of a VRF is on a VLAN of its own on NX-OS and IOS-XE, so
  the tree has it twice, and both outputs wrote two member lines for
  it, one of them a VLAN's with a way to replicate broadcast that the
  source does not state;
* the head-end replication of BGP was written for a VNI whose group the
  source states on a line for a range of VNIs, which neither the NX-OS
  nor the IOS-XE parser read.

Each output is read here as text, by a reader of this module, so that
neither codec is asked about its own lines.
"""

from __future__ import annotations

import functools
import re
import time

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalRoutingInstance,
    CanonicalVlan,
    CanonicalVxlan,
)
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_run_plan_checked_names import CAPTURES

NXOS, IOSXE = "cisco_nxos", "cisco_iosxe_cli"
TARGETS = (NXOS, IOSXE)

_MEMBER = re.compile(r"\s+member vni (\d+)(?: (.*))?")


def _members(text: str) -> list[tuple[int, str]]:
    """The ``member vni`` lines under ``interface nve1`` of an output,
    each with what follows the number and what is under it."""
    found: list[tuple[int, list[str]]] = []
    inside = False
    for line in text.splitlines():
        if line and not line[0].isspace():
            inside = line.lower().startswith("interface nve")
            continue
        if not inside:
            continue
        member = _MEMBER.fullmatch(line)
        if member:
            found.append((int(member.group(1)), [member.group(2) or ""]))
        elif found and line.startswith("    "):
            found[-1][1].append(line.strip())
    return [(vni, " / ".join(part for part in said if part)) for vni, said in found]


def _vlans(text: str) -> dict[int, str]:
    """IOS-XE's ``vlan configuration`` stanzas: the VLAN and its member."""
    return {
        int(vlan): member for vlan, member in re.findall(
            r"^vlan configuration (\d+)\n (member .*)$", text, re.MULTILINE,
        )
    }


def _job(source: str, target: str, text: str):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


@functools.cache
def _outputs() -> dict[tuple[str, str], tuple[CanonicalIntent, str]]:
    """Every committed input that has an overlay, onto both targets: the
    source's own tree and the output."""
    found = {}
    for source, paths in CAPTURES.items():
        for path in paths:
            text = path.read_text(encoding="utf-8", errors="replace")
            tree = get_codec(source).parse(text)
            if not tree.vxlan_vnis and all(r.l3_vni is None for r in tree.routing_instances):
                continue
            for target in TARGETS:
                found[path.name, target] = (tree, _job(source, target, text).rendered or "")
    return found


@pytest.mark.parametrize("target", TARGETS)
def test_no_vni_is_written_both_ways(target):
    """One line a VNI: the VRF's where it is a VRF's, else the VLAN's."""
    word = "associate-vrf" if target == NXOS else "vrf "
    wrong, on_a_vlan = [], []
    for (name, onto), (tree, text) in _outputs().items():
        if onto != target:
            continue
        routed = {r.l3_vni for r in tree.routing_instances if r.l3_vni is not None}
        if routed & {v.vni for v in tree.vxlan_vnis}:
            on_a_vlan.append(name)
        lines = _members(text)
        if len({vni for vni, _said in lines}) != len(lines):
            wrong.append((name, "two lines for one VNI"))
        for vni, said in lines:
            if said.startswith(word) is not (vni in routed):
                wrong.append((name, vni, said))
        if not routed <= {vni for vni, _said in lines}:
            wrong.append((name, "an L3 VNI in no line"))
    assert wrong == []
    # The inputs that have an L3 VNI on a VLAN, so that the loop above is
    # known to have met the case.
    assert sorted(on_a_vlan) == [
        "akarneliuk_evpn_vxlan_mcast_leaf_c1l1_nxos939.txt",
        "batfish_nxos_evpn_l3vni_nx1.txt",
        "batfish_nxos_evpn_l3vni_nx2.txt",
        "ciscolive_brkops1104_evpn_leaf_iosxe1715.txt",
        "networklessons_clab_dag_symmetric_irb_leaf1_nxos1027.cfg",
    ]


_NXOS_L3 = (
    "hostname leaf\nvlan 10\n  vn-segment 10010\nvlan 777\n  vn-segment 100777\n"
    "vrf context BLUE\n  vni 100777\n"
    "interface nve1\n  no shutdown\n  host-reachability protocol bgp\n"
    "  source-interface loopback1\n  member vni 10010\n"
    "    ingress-replication protocol bgp\n  member vni 100777 associate-vrf\n"
)
_IOSXE_L3 = (
    "hostname leaf\nvrf definition BLUE\n rd 1:1\n"
    "vlan configuration 10\n member evpn-instance 10 vni 10010\n"
    "vlan configuration 777\n member vni 100777\n"
    "interface nve1\n no ip address\n source-interface Loopback1\n"
    " host-reachability protocol bgp\n member vni 10010 ingress-replication\n"
    " member vni 100777 vrf BLUE\n"
)


@pytest.mark.parametrize("source,text", [(NXOS, _NXOS_L3), (IOSXE, _IOSXE_L3)])
def test_the_vlan_of_an_l3_vni_keeps_it(source, text):
    """The VLAN is in both outputs with its VNI: NX-OS ``vn-segment``,
    and on IOS-XE Cisco's ``member vni`` with no EVPN instance."""
    nxos = _job(source, NXOS, text).rendered
    assert "vlan 777\n" in nxos and "  vn-segment 100777\n" in nxos
    assert _members(nxos) == [
        (10010, "ingress-replication protocol bgp"), (100777, "associate-vrf"),
    ]
    iosxe = _job(source, IOSXE, text).rendered
    assert _vlans(iosxe) == {
        10: "member evpn-instance 1 vni 10010", 777: "member vni 100777",
    }
    assert _members(iosxe) == [(10010, "ingress-replication"), (100777, "vrf BLUE")]


@pytest.mark.parametrize("target", TARGETS)
def test_a_group_of_an_l3_vni_is_said(target):
    tree = CanonicalIntent(
        vlans=[CanonicalVlan(id=30)],
        routing_instances=[CanonicalRoutingInstance(name="BLUE", l3_vni=10030)],
        vxlan_vnis=[CanonicalVxlan(vlan_id=30, vni=10030, mcast_group="239.1.1.30")],
    )
    text = get_codec(target).render(tree)
    assert [vni for vni, _said in _members(text)] == [10030]
    assert "! review: VNI 10030 is a VRF's L3 VNI" in text


def _nxos(nve: str, vlans: range = range(10, 14)) -> str:
    """VLANs with a VNI each, 10010 for VLAN 10, and a VTEP."""
    return "hostname leaf\n" + "".join(
        f"vlan {vlan}\n  vn-segment {10000 + vlan}\n" for vlan in vlans
    ) + "interface nve1\n  no shutdown\n  source-interface loopback1\n" + nve


_GROUP = "239.1.1.1"


@pytest.mark.parametrize("nve", [
    f"  member vni 10010-10012 mcast-group {_GROUP}\n",
    f"  member vni 10010-10012\n    suppress-arp\n    mcast-group {_GROUP}\n",
    f"  global mcast-group {_GROUP} L2\n  member vni 10010-10012\n",
    # A line that names one VNI, and says nothing, leaves it to the range.
    f"  member vni 10010-10012\n    mcast-group {_GROUP}\n  member vni 10011\n    suppress-arp\n",
    # Wider than any VLAN list, and as cheap.
    f"  member vni 1-10012 mcast-group {_GROUP}\n",
])
def test_the_group_of_a_range_is_each_vnis(nve):
    """VNI 10013 is on a VLAN, and no member of the VTEP: nothing says
    how it replicates.  NX-OS is told nothing either; the IOS-XE line
    has to say, so there it is a comment line and the job is held."""
    text = _nxos(nve)
    tree = get_codec(NXOS).parse(text)
    assert [(v.vni, v.mcast_group) for v in tree.vxlan_vnis] == [
        (10010, _GROUP), (10011, _GROUP), (10012, _GROUP), (10013, ""),
    ]
    assert tree.dropped_tier3_sections == []
    nxos = _job(NXOS, NXOS, text)
    assert nxos.status == "completed"
    assert _members(nxos.rendered) == [
        *((vni, f"mcast-group {_GROUP}") for vni in (10010, 10011, 10012)), (10013, ""),
    ]
    iosxe = _job(NXOS, IOSXE, text)
    assert iosxe.status == "partial"
    assert _members(iosxe.rendered) == [
        (vni, f"mcast-group {_GROUP}") for vni in (10010, 10011, 10012)
    ]
    assert " ! review: VNI 10013: the source does not say how" in iosxe.rendered
    # The VLAN keeps its VNI, and the IOS-XE parser says the same of it.
    assert _vlans(iosxe.rendered)[13] == "member evpn-instance 1 vni 10013"
    again = get_codec(IOSXE).parse(iosxe.rendered)
    assert {v.vni: (v.mcast_group, v._replication_unknown) for v in again.vxlan_vnis} == {
        10010: (_GROUP, ""), 10011: (_GROUP, ""), 10012: (_GROUP, ""),
        10013: ("", "not stated"),
    }


def test_a_vnis_own_line_is_asked_before_a_range():
    tree = get_codec(NXOS).parse(_nxos(
        "  global mcast-group 239.1.1.9 L2\n"
        "  member vni 10010-10013\n    ingress-replication protocol bgp\n"
        f"  member vni 10011\n    mcast-group {_GROUP}\n"
        "  member vni 10012\n    ingress-replication protocol static\n"
        "      peer-ip 192.0.2.11\n"
    ))
    assert [(v.mcast_group, v.flood_list) for v in tree.vxlan_vnis] == [
        ("", []), (_GROUP, []), ("", ["192.0.2.11"]), ("", []),
    ]
    text = get_codec(NXOS).render(tree)
    assert _members(text) == [
        (10010, "ingress-replication protocol bgp"),
        (10011, f"mcast-group {_GROUP}"),
        (10012, "ingress-replication protocol static / peer-ip 192.0.2.11"),
        (10013, "ingress-replication protocol bgp"),
    ]


@pytest.mark.parametrize("nve", [
    "  global ingress-replication protocol bgp\n  member vni 10010-10013\n",
    "  member vni 10010-10013\n    ingress-replication protocol bgp\n",
])
def test_bgp_replication_of_a_range_is_each_vnis(nve):
    for target, said in ((NXOS, "ingress-replication protocol bgp"), (IOSXE, "ingress-replication")):
        job = _job(NXOS, target, _nxos(nve))
        assert job.status == "completed"
        assert _members(job.rendered) == [(vni, said) for vni in range(10010, 10014)]


@pytest.mark.parametrize("nve", [
    f"  member vni 10010-10013 mcast-group {_GROUP} 239.1.1.4\n",
    f"  member vni 10010-10013\n    mcast-group {_GROUP} 239.1.1.4\n",
    f"  member vni 10010,10011-10013\n    mcast-group {_GROUP}\n",
])
@pytest.mark.parametrize("target", TARGETS)
def test_a_form_that_is_not_read_holds_the_job(nve, target):
    """A second address, whose meaning no page of Cisco's that was found
    says, and a list with commas: no VNI is given a way to replicate."""
    job = _job(NXOS, target, _nxos(nve))
    assert job.status == "partial"
    # NX-OS has the bare line and the comment under it, IOS-XE the comment.
    assert [said[:10] for _vni, said in _members(job.rendered)] == (
        ["! review: "] * 4 if target == NXOS else []
    )
    for vni in range(10010, 10014):
        assert f"! review: VNI {vni}: a line of the source that says how" in job.rendered


def _iosxe(nve: str, vlans: range = range(10, 14)) -> str:
    """The same VLANs and VTEP in IOS-XE's words."""
    return "hostname leaf\n" + "".join(
        f"vlan configuration {vlan}\n member evpn-instance {vlan} vni {10000 + vlan}\n"
        for vlan in vlans
    ) + "interface nve1\n no ip address\n source-interface Loopback1\n" + nve


@pytest.mark.parametrize("nve", [
    f" member vni 10010-10012 mcast-group {_GROUP}\n",
    # The word of the syntax line of Cisco's guide.
    f" member vni 10010-10012 multicast-group {_GROUP}\n",
    f" member vni 10010 mcast-group {_GROUP}\n member vni 10011-10012 mcast-group {_GROUP}\n",
    f" member vni 4096-10012 mcast-group {_GROUP} local-routing\n",
])
def test_the_group_of_an_iosxe_range_is_each_vnis(nve):
    """VNI 10013 is on a VLAN and on no line of the VTEP."""
    text = _iosxe(nve)
    tree = get_codec(IOSXE).parse(text)
    assert {v.vni: (v.vlan_id, v.mcast_group, v._replication_unknown) for v in tree.vxlan_vnis} == {
        10010: (10, _GROUP, ""), 10011: (11, _GROUP, ""), 10012: (12, _GROUP, ""),
        10013: (13, "", "not stated"),
    }
    assert tree.dropped_tier3_sections == []
    groups = [(vni, f"mcast-group {_GROUP}") for vni in (10010, 10011, 10012)]
    nxos = _job(IOSXE, NXOS, text)
    assert nxos.status == "completed"
    assert _members(nxos.rendered) == [*groups, (10013, "")]
    iosxe = _job(IOSXE, IOSXE, text)
    assert iosxe.status == "partial"
    assert _members(iosxe.rendered) == groups
    assert " ! review: VNI 10013: the source does not say how" in iosxe.rendered


@pytest.mark.parametrize("way", ["", " ingress-replication"])
def test_bgp_replication_of_an_iosxe_range_is_each_vnis(way):
    """And a VNI's own line is asked before the range it is in."""
    text = _iosxe(f" member vni 10011 mcast-group {_GROUP}\n member vni 10010-10013{way}\n")
    for target, said in ((NXOS, "ingress-replication protocol bgp"), (IOSXE, "ingress-replication")):
        job = _job(IOSXE, target, text)
        assert job.status == "completed"
        assert sorted(_members(job.rendered)) == [
            (vni, f"mcast-group {_GROUP}" if vni == 10011 else said) for vni in range(10010, 10014)
        ]


@pytest.mark.parametrize("nve", [
    f" member vni 10010-10013 mcast-group {_GROUP} 239.1.1.4\n",
    f" member vni 10010,10011-10013 mcast-group {_GROUP}\n",
    " member vni 10010-10013 mcast-group ff0e::1\n",
    " member vni 10010-10013 vrf BLUE\n",
    " member vni 10010-10013 no-such-word\n",
])
@pytest.mark.parametrize("target", TARGETS)
def test_an_iosxe_form_that_is_not_read_holds_the_job(nve, target):
    """Cisco says that the VNIs map to a range of groups one to one or
    many to one, and not which VNI has which: no VNI is given one."""
    text = "vrf definition BLUE\n rd 1:1\n" + _iosxe(nve)
    tree = get_codec(IOSXE).parse(text)
    (row,) = tree.dropped_tier3_sections
    assert row.startswith("interface nve1: 1 `member vni` or `mcast-group` line(s) are in a form")
    assert [(r.name, r.l3_vni) for r in tree.routing_instances] == [("BLUE", None)]
    job = _job(IOSXE, target, text)
    assert job.status == "partial"
    assert [said[:10] for _vni, said in _members(job.rendered)] == (
        ["! review: "] * 4 if target == NXOS else []
    )
    for vni in range(10010, 10014):
        assert f"! review: VNI {vni}: a line of the source that says how" in job.rendered


@pytest.mark.parametrize("source", [NXOS, IOSXE])
def test_many_ranges_over_every_vni_cost_no_more_than_their_number(source):
    """Each range is entered once and left once; asked of each VNI again,
    6,000 of them over 4,000 VNIs are 24 million questions."""
    config, under = (_nxos, "\n   ") if source == NXOS else (_iosxe, "")
    text = config("".join(
        f"  member vni 1-{16777214 - n}{under} mcast-group {_GROUP}\n" for n in range(6000)
    ), range(2, 4001))
    began = time.perf_counter()
    tree = get_codec(source).parse(text)
    took = time.perf_counter() - began
    assert {v.mcast_group for v in tree.vxlan_vnis} == {_GROUP}
    assert took < 10
