"""An AOS-CX VRF's RD, its route-targets and its L3 VNI are translated.

HPE prints a VRF's RD and route-targets in the VRF's own stanza, and
the symmetric-IRB L3 VNI of a VRF under the VTEP (AOS-CX 10.06 VXLAN
EVPN Guide, whose forms are written out below by hand)::

    vrf VRF1
        rd 65001:1
        route-target export 65001:1 evpn
        route-target import 65001:1 evpn
    interface vxlan 1
        vni 100001
            routing
            vrf VRF1

Up to 0.8.1 the parser read neither and no row said so: from AOS-CX a
tenant VRF arrived on every target as a name, and onto AOS-CX the
same, in jobs that said ``completed``.  The checks read the AOS-CX
output with readers of this module's own (the lines of each ``vrf``
stanza, the lines under each ``vni``), beside the parser, and read
every public codec's output back with its own parser.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalRoutingInstance,
    CanonicalVxlan,
)
from netcanon.migration.codecs.aruba_aoscx import parse as cx_parse
from netcanon.migration.codecs.aruba_aoscx import render as cx_render
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

AOSCX = get_codec("aruba_aoscx")
FIXTURES = Path(__file__).resolve().parents[4] / "fixtures" / "real" / "aruba_aoscx"
_INPUTS = sorted(FIXTURES.glob("*.cfg"))

_GUIDE = (
    "hostname leaf1\n"
    "vrf VRF1\n"
    "    rd 65001:1\n"
    "    route-target export 65001:1 evpn\n"
    "    route-target import 65001:1 evpn\n"
    "vlan 10\n"
    "interface vlan 10\n"
    "    vrf attach VRF1\n"
    "    ip address 10.10.10.1/24\n"
    "interface loopback 0\n"
    "    ip address 192.0.2.1/32\n"
    "interface vxlan 1\n"
    "    source ip 192.0.2.1\n"
    "    no shutdown\n"
    "    vni 10010\n"
    "        vlan 10\n"
    "    vni 100001\n"
    "        routing\n"
    "        vrf VRF1\n"
)

_EOS = (
    "hostname l1\n"
    "vlan 10\n"
    "vrf instance T1\n"
    "interface Loopback1\n"
    "   ip address 192.0.2.1/32\n"
    "interface Vlan10\n"
    "   vrf T1\n"
    "   ip address 10.10.10.1/24\n"
    "interface Vxlan1\n"
    "   vxlan source-interface Loopback1\n"
    "   vxlan vlan 10 vni 10010\n"
    "   vxlan vrf T1 vni 50001\n"
    "router bgp 65001\n"
    "   vrf T1\n"
    "      rd 192.0.2.1:1\n"
    "      route-target import evpn 1:50001\n"
    "      route-target export evpn 1:50001\n"
)

_EOS_MAC_VRF = (
    "hostname l1\n"
    "vlan 10\n"
    "interface Loopback1\n"
    "   ip address 192.0.2.1/32\n"
    "interface Vxlan1\n"
    "   vxlan source-interface Loopback1\n"
    "   vxlan vlan 10 vni 10010\n"
    "router bgp 65001\n"
    "   vlan 10\n"
    "      rd 192.0.2.1:10\n"
    "      route-target both 10:10010\n"
    "      redistribute learned\n"
)

#: An NX-OS L3 VNI is the VNI of a VLAN of its own, and its VRF's RD
#: is ``auto``.
_NXOS = (
    "hostname n1\n"
    "feature nv overlay\n"
    "vrf context T1\n"
    "  vni 50001\n"
    "  rd auto\n"
    "  address-family ipv4 unicast\n"
    "    route-target both auto\n"
    "    route-target both auto evpn\n"
    "vlan 1,10,777\n"
    "vlan 10\n"
    "  vn-segment 10010\n"
    "vlan 777\n"
    "  vn-segment 50001\n"
    "interface loopback1\n"
    "  ip address 192.0.2.1/32\n"
    "interface nve1\n"
    "  no shutdown\n"
    "  source-interface loopback1\n"
    "  member vni 10010\n"
    "  member vni 50001 associate-vrf\n"
)

_VRF_HEADER = re.compile(r"^vrf[ \t]+(\S+)[ \t]*$")
_VNI_HEADER = re.compile(r"^([ \t]+)vni[ \t]+(\d+)[ \t]*$")


def _vrf_stanzas(text: str) -> dict[str, list[str]]:
    """The lines of each top-level ``vrf <name>`` stanza, stripped, by
    the VRF's name: what the text states, read without the parser."""
    stanzas: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        m = _VRF_HEADER.match(line)
        if m:
            current = stanzas.setdefault(m.group(1), [])
            continue
        if line[:1].isspace() and current is not None:
            if line.strip():
                current.append(line.strip())
            continue
        current = None
    return stanzas


def _vni_blocks(text: str) -> dict[int, list[str]]:
    """The lines under each ``vni <N>`` of a VTEP, stripped, by VNI."""
    blocks: dict[int, list[str]] = {}
    current: list[str] | None = None
    depth = ""
    for line in text.splitlines():
        m = _VNI_HEADER.match(line)
        if m:
            depth = m.group(1)
            current = blocks.setdefault(int(m.group(2)), [])
            continue
        indent = line[: len(line) - len(line.lstrip())]
        if current is not None and line.strip() and len(indent) > len(depth):
            current.append(line.strip())
            continue
        current = None
    return blocks


def _vrf(text: str, name: str) -> CanonicalRoutingInstance:
    return next(r for r in AOSCX.parse(text).routing_instances if r.name == name)


def _rows(text: str) -> list[str]:
    return [
        r for r in AOSCX.parse(text).dropped_tier3_sections
        if r.startswith(("vrf:", "interface vxlan:"))
    ]


def _guide_with(vrf_lines: str = "", vni_lines: str = "") -> str:
    """The guide's VRF with *vrf_lines* appended to its stanza, and
    *vni_lines* appended to its VTEP."""
    text = _GUIDE.replace(
        "    route-target import 65001:1 evpn\n",
        "    route-target import 65001:1 evpn\n" + vrf_lines,
    )
    return text + vni_lines


class TestFromAOSCX:
    def test_the_guides_vrf_is_read_whole(self) -> None:
        vrf = _vrf(_GUIDE, "VRF1")
        assert vrf.route_distinguisher == "65001:1"
        assert vrf.rt_imports == ["65001:1"]
        assert vrf.rt_exports == ["65001:1"]
        assert vrf.l3_vni == 100001
        assert [(v.vlan_id, v.vni) for v in AOSCX.parse(_GUIDE).vxlan_vnis] == [(10, 10010)]
        assert _rows(_GUIDE) == []

    def test_both_is_an_import_and_an_export_and_one_written_twice_is_one(self) -> None:
        text = _guide_with(
            "    route-target both 65001:9 evpn\n"
            "    route-target import 65001:9 evpn\n",
        )
        vrf = _vrf(text, "VRF1")
        assert vrf.rt_imports == ["65001:1", "65001:9"]
        assert vrf.rt_exports == ["65001:1", "65001:9"]

    def test_a_vrf_met_twice_is_one_record(self) -> None:
        text = _GUIDE + "vrf VRF1\n    route-target export 65001:7 evpn\n"
        vrfs = [r for r in AOSCX.parse(text).routing_instances if r.name == "VRF1"]
        assert len(vrfs) == 1
        assert vrfs[0].rt_exports == ["65001:1", "65001:7"]
        assert vrfs[0].route_distinguisher == "65001:1"

    def test_a_line_not_read_is_counted_in_a_row_that_names_no_vrf(self) -> None:
        text = _guide_with(
            "    route-target export 65001:3\n"
            "    some-setting 1\n",
        )
        rows = _rows(text)
        assert rows == [
            "vrf: 2 line(s) of a VRF stanza not read (a setting other than "
            "`rd` and `route-target ... evpn`); not translated",
        ]
        assert "VRF1" not in rows[0]
        assert _vrf(text, "VRF1").rt_exports == ["65001:1"]

    @pytest.mark.parametrize(
        ("lines", "row"),
        [
            (
                "    vni 5\n        routing\n",
                "1 L3 VNI(s) of the default VRF (`routing` and no `vrf`); not translated",
            ),
            (
                "    vni 5\n        vrf VRF1\n",
                "1 VNI(s) that name a VRF and say no `routing`; not translated",
            ),
            (
                "    vni 5\n        vlan 20\n        routing\n        vrf VRF1\n",
                "1 VNI(s) that hold a VLAN and `routing` or a VRF: the VLAN's "
                "binding is read, the routing is not translated",
            ),
            (
                "    vni 5\n        routing\n        vrf VRF1\n",
                "1 L3 VNI(s) of a VRF that an L3 VNI before it is for; the first "
                "is read, the rest are not translated",
            ),
            (
                "    vtep-peer 192.0.2.9\n",
                "1 other line(s) not read; not translated",
            ),
        ],
        ids=["default", "no-routing", "vlan-and-routing", "a-second", "lines"],
    )
    def test_a_vni_not_translated_is_said(self, lines: str, row: str) -> None:
        text = _GUIDE + lines
        assert _rows(text) == ["interface vxlan: " + row]
        # The L3 VNI the VTEP states first is still the VRF's.
        assert _vrf(text, "VRF1").l3_vni == 100001

    def test_the_vlan_of_a_vni_that_also_routes_is_read(self) -> None:
        text = _GUIDE + "    vni 5\n        vlan 20\n        routing\n"
        pairs = {(v.vlan_id, v.vni) for v in AOSCX.parse(text).vxlan_vnis}
        assert (20, 5) in pairs

    def test_an_l3_vni_of_a_vrf_not_declared_makes_the_vrf(self) -> None:
        text = _GUIDE + "    vni 7000\n        routing\n        vrf ghost\n"
        assert _vrf(text, "ghost").l3_vni == 7000

    def test_a_vtep_that_is_down_carries_no_l3_vni(self) -> None:
        text = _GUIDE.replace("    no shutdown\n", "")
        tree = AOSCX.parse(text)
        assert _vrf(text, "VRF1").l3_vni is None
        assert tree.vxlan_vnis == []

    def test_aoscx_to_aoscx_the_lines_come_back_as_written(self) -> None:
        job = run_plan_with_checked_names(AOSCX, AOSCX, _GUIDE, port_rename_map={})
        assert job.status is MigrationJobStatus.completed
        assert _vrf_stanzas(job.rendered)["VRF1"] == _vrf_stanzas(_GUIDE)["VRF1"]
        assert _vni_blocks(job.rendered)[100001] == ["routing", "vrf VRF1"]
        assert _vni_blocks(job.rendered)[10010] == ["vlan 10"]

    @pytest.mark.parametrize("path", _INPUTS, ids=lambda p: p.stem)
    def test_a_committed_input_has_what_its_vrf_stanzas_state(self, path: Path) -> None:
        text = path.read_text(encoding="utf-8", errors="replace")
        tree = AOSCX.parse(text)
        for name, lines in _vrf_stanzas(text).items():
            vrf = next(r for r in tree.routing_instances if r.name == name)
            rds = [ln.split()[1] for ln in lines if ln.split()[0] == "rd"]
            assert vrf.route_distinguisher == (rds[-1] if rds else "")
            stated = [ln for ln in lines if ln.startswith("route-target ")]
            assert len(vrf.rt_imports) + len(vrf.rt_exports) <= 2 * len(stated)
        # No committed AOS-CX configuration states an L3 VNI (the
        # documents say so): a new one is a cell to read.
        assert all(r.l3_vni is None for r in tree.routing_instances)


class TestOntoAOSCX:
    def test_an_eos_vrf_keeps_its_rd_its_targets_and_its_l3_vni(self) -> None:
        job = run_plan_with_checked_names(get_codec("arista_eos"), AOSCX, _EOS, port_rename_map={})
        assert job.status is MigrationJobStatus.completed
        assert _vrf_stanzas(job.rendered)["T1"] == [
            "rd 192.0.2.1:1",
            "route-target export 1:50001 evpn",
            "route-target import 1:50001 evpn",
        ]
        assert _vni_blocks(job.rendered)[50001] == ["routing", "vrf T1"]

    def test_a_mac_vrf_keeps_its_name_and_says_what_is_left_out(self) -> None:
        job = run_plan_with_checked_names(
            get_codec("arista_eos"), AOSCX, _EOS_MAC_VRF, port_rename_map={},
        )
        assert job.status is MigrationJobStatus.partial
        names = [r.name for r in get_codec("arista_eos").parse(_EOS_MAC_VRF).routing_instances]
        assert len(names) == 1
        assert _vrf_stanzas(job.rendered)[names[0]] == []
        assert "192.0.2.1:10" not in job.rendered
        assert "10:10010" not in job.rendered
        assert f"! review: the source's routing instance {names[0]} is of type mac-vrf" in job.rendered

    def test_rd_auto_is_not_written_and_the_job_says_so(self) -> None:
        job = run_plan_with_checked_names(get_codec("cisco_nxos"), AOSCX, _NXOS, port_rename_map={})
        assert job.status is MigrationJobStatus.partial
        lines = _vrf_stanzas(job.rendered)["T1"]
        assert not any(ln.startswith("rd ") for ln in lines)
        assert lines[0].startswith("! review: VRF T1 has rd auto on the source")
        assert "route-target export auto evpn" in lines
        assert any("rd auto" in w for w in job.warnings)

    def test_an_nxos_l3_vni_is_written_as_the_vrfs_and_its_vlan_is_said(self) -> None:
        job = run_plan_with_checked_names(get_codec("cisco_nxos"), AOSCX, _NXOS, port_rename_map={})
        blocks = _vni_blocks(job.rendered)
        assert blocks[50001] == ["routing", "vrf T1"]
        assert blocks[10010] == ["vlan 10"]
        assert "! vni 50001 -- review: VNI 50001 is VLAN 777's" in job.rendered
        assert AOSCX.parse(job.rendered).routing_instances[0].l3_vni == 50001

    @pytest.mark.parametrize(
        ("name", "vni", "said"),
        [
            ("default", 5000, "HPE says the default VRF should not be an EVPN-enabled VRF"),
            ("T1", 16777215, "is not in 1 to 16777214"),
            ("T1", 0, "is not in 1 to 16777214"),
        ],
        ids=["default-vrf", "above-the-range", "zero"],
    )
    def test_an_l3_vni_aoscx_does_not_take_is_said(self, name: str, vni: int, said: str) -> None:
        tree = CanonicalIntent(
            hostname="s1",
            routing_instances=[CanonicalRoutingInstance(name=name, l3_vni=vni)],
        )
        out = AOSCX.render(tree)
        assert vni not in _vni_blocks(out)
        assert said in out

    def test_a_vlans_vni_stays_where_the_l3_vni_is_not_written(self) -> None:
        tree = CanonicalIntent(
            hostname="s1",
            vxlan_vnis=[CanonicalVxlan(vlan_id=777, vni=5000, source_address="192.0.2.1")],
            routing_instances=[CanonicalRoutingInstance(name="default", l3_vni=5000)],
        )
        out = AOSCX.render(tree)
        assert _vni_blocks(out)[5000] == ["vlan 777"]
        assert "HPE says the default VRF should not be an EVPN-enabled VRF" in out

    def test_one_l3_vni_for_two_vrfs_is_written_once(self) -> None:
        tree = CanonicalIntent(
            hostname="s1",
            routing_instances=[
                CanonicalRoutingInstance(name="A", l3_vni=5000),
                CanonicalRoutingInstance(name="B", l3_vni=5000),
            ],
        )
        out = AOSCX.render(tree)
        assert _vni_blocks(out)[5000] == ["routing", "vrf A"]
        assert "the L3 VNI of VRF B is the L3 VNI of another VRF above" in out


@pytest.mark.parametrize("target", list_public_codecs())
def test_onto_every_codec_a_job_that_says_completed_keeps_them(target: str) -> None:
    """From the guide's VRF onto each public codec: the job keeps the
    RD, the route-targets and the L3 VNI, read back with the target's
    own parser, or it is not ``completed``."""
    codec = get_codec(target)
    job = run_plan_with_checked_names(AOSCX, codec, _GUIDE, port_rename_map={})
    if job.status is not MigrationJobStatus.completed:
        return
    vrf = next(r for r in codec.parse(job.rendered).routing_instances if r.name == "VRF1")
    assert (vrf.route_distinguisher, vrf.rt_imports, vrf.rt_exports, vrf.l3_vni) == (
        "65001:1", ["65001:1"], ["65001:1"], 100001,
    )


class TestTheCheckCanFail:
    def test_an_rd_not_read_is_seen(self, monkeypatch) -> None:
        monkeypatch.setattr(cx_parse, "_VRF_RD_RE", re.compile(r"(?!)"))
        assert _vrf(_GUIDE, "VRF1").route_distinguisher != "65001:1"

    def test_a_line_not_counted_is_seen(self, monkeypatch) -> None:
        monkeypatch.setattr(cx_parse, "_VRF_NOT_READ", "")
        text = _guide_with("    some-setting 1\n")
        assert _rows(text) != [
            "vrf: 1 line(s) of a VRF stanza not read (a setting other than "
            "`rd` and `route-target ... evpn`); not translated",
        ]

    def test_an_l3_vni_not_given_is_seen(self, monkeypatch) -> None:
        monkeypatch.setattr(cx_parse, "_give_l3_vnis", lambda intent, l3: None)
        assert _vrf(_GUIDE, "VRF1").l3_vni is None

    def test_a_vrf_written_as_its_name_is_seen(self, monkeypatch) -> None:
        monkeypatch.setattr(cx_render, "_render_vrf", lambda ri: [f"vrf {ri.name}"])
        job = run_plan_with_checked_names(AOSCX, AOSCX, _GUIDE, port_rename_map={})
        assert _vrf_stanzas(job.rendered)["VRF1"] != _vrf_stanzas(_GUIDE)["VRF1"]

    def test_an_l3_vni_written_where_aoscx_takes_none_is_seen(self, monkeypatch) -> None:
        monkeypatch.setattr(cx_render, "_l3_vni_not_written", lambda ri, taken: "")
        tree = CanonicalIntent(
            hostname="s1",
            routing_instances=[CanonicalRoutingInstance(name="default", l3_vni=5000)],
        )
        assert 5000 in _vni_blocks(AOSCX.render(tree))

    def test_the_readers_see_what_they_are_for(self) -> None:
        assert _vrf_stanzas("vrf A\n    rd 1:1\nvlan 1\n") == {"A": ["rd 1:1"]}
        assert _vni_blocks(
            "interface vxlan 1\n    vni 5\n        routing\n    vni 6\n        vlan 6\n",
        ) == {5: ["routing"], 6: ["vlan 6"]}
