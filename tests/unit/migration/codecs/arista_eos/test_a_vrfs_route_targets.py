"""A route target is written in the form its block of ``router bgp`` takes.

Arista (EOS User Manual, "EVPN and VCS Commands") gives a VLAN's block
``route-target {import | export | both} <rt>`` and a VRF's
``route-target {import | export} {evpn | vpn-ipv4 | vpn-ipv6} <rt>``.
Up to 0.8.2 a VRF whose import and export targets were the same was
written ``route-target both <rt>``, which is the VLAN's form.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalRoutingInstance,
    CanonicalVlan,
    CanonicalVxlan,
)
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_EOS = get_codec("arista_eos")
_REAL = Path(__file__).resolve().parents[5] / "tests" / "fixtures" / "real"

#: The two forms, as the vendor's page has them.
_VLANS_FORM = re.compile(r"route-target (?:import|export|both) \S+")
_VRFS_FORM = re.compile(
    r"route-target (?:import|export) (?:evpn|vpn-ipv4|vpn-ipv6) \S+"
)


def _tree(
    imports: list[str],
    exports: list[str],
    *,
    kind: str = "vrf",
    vnis: tuple[int, ...] = (),
    l3_vni: int | None = 50001,
) -> CanonicalIntent:
    return CanonicalIntent(
        source_vendor="juniper_junos",
        vlans=[CanonicalVlan(id=10, name="TEN")],
        vxlan_vnis=[CanonicalVxlan(vlan_id=10, vni=vni) for vni in vnis],
        routing_instances=[CanonicalRoutingInstance(
            name="TEN", instance_type=kind, route_distinguisher="10.0.0.1:1",
            rt_imports=imports, rt_exports=exports, l3_vni=l3_vni,
        )],
    )


def _blocks(text: str) -> dict[str, list[str]]:
    """The route-target lines of each ``vlan`` and ``vrf`` block of
    ``router bgp``, by the block's first word, read by indentation."""
    found: dict[str, list[str]] = {"vlan": [], "vrf": []}
    in_bgp, block = False, ""
    for line in text.splitlines():
        if not line.startswith(" ") and line.strip() not in ("", "!"):
            in_bgp, block = line.startswith("router bgp "), ""
            continue
        if not in_bgp:
            continue
        if line.startswith("   ") and line[3:4] not in (" ", "!"):
            block = line.split()[0]
        elif "route-target" in line and "!" not in line and block in found:
            found[block].append(line.strip())
    return found


class TestWhatIsWritten:
    def test_a_vrfs_targets_name_the_address_family(self) -> None:
        text = _EOS.render(_tree(["65000:1"], ["65000:1"]))
        assert _blocks(text) == {"vlan": [], "vrf": [
            "route-target import evpn 65000:1",
            "route-target export evpn 65000:1",
        ]}
        assert "review: vrf TEN" not in text

    def test_targets_that_differ_stand_in_their_order(self) -> None:
        text = _EOS.render(_tree(["65000:1", "65000:2"], ["65000:3"]))
        assert _blocks(text)["vrf"] == [
            "route-target import evpn 65000:1",
            "route-target import evpn 65000:2",
            "route-target export evpn 65000:3",
        ]

    def test_a_vlans_targets_have_the_short_form(self) -> None:
        text = _EOS.render(_tree(
            ["65000:1"], ["65000:1"], kind="mac-vrf", vnis=(10010,), l3_vni=None,
        ))
        assert _blocks(text) == {
            "vlan": ["route-target both 65000:1"], "vrf": [],
        }

    def test_a_vlans_targets_that_differ_name_no_address_family(self) -> None:
        """Up to 0.8.2 ``evpn`` stood here, which is the VRF's form."""
        text = _EOS.render(_tree(
            ["65000:1"], ["65000:2"], kind="mac-vrf", vnis=(10010,), l3_vni=None,
        ))
        assert _blocks(text)["vlan"] == [
            "route-target import 65000:1", "route-target export 65000:2",
        ]

    def test_with_no_vxlan_the_family_is_said_to_be_a_choice(self) -> None:
        text = _EOS.render(_tree(["65000:1"], ["65000:1"], l3_vni=None))
        assert len(_blocks(text)["vrf"]) == 2
        (said,) = [line for line in text.splitlines() if "review:" in line]
        assert said.startswith("      ! review: vrf TEN: the source has no VXLAN")
        assert "vpn-ipv4" in said

    def test_a_vni_of_a_vlan_is_a_vxlan(self) -> None:
        text = _EOS.render(_tree(["65000:1"], ["65000:1"], vnis=(10010,), l3_vni=None))
        assert "the source has no VXLAN" not in text

    def test_a_vrf_with_no_target_has_no_line(self) -> None:
        text = _EOS.render(_tree([], [], l3_vni=None))
        assert "route-target" not in text and "rd 10.0.0.1:1" in text


def _config(*lines: str) -> str:
    return (
        "hostname leaf\n!\nvrf instance RED\n!\nrouter bgp 65000\n"
        "   vrf RED\n      rd 65000:1\n"
        + "".join(f"      {line}\n" for line in lines) + "!\n"
    )


class TestWhatIsRead:
    @pytest.mark.parametrize("family", ["", "evpn ", "vpn-ipv4 ", "vpn-ipv6 "])
    def test_the_value_and_not_the_family(self, family: str) -> None:
        tree = _EOS.parse(_config(
            f"route-target import {family}65000:1",
            f"route-target export {family}65000:2",
        ))
        (vrf,) = tree.routing_instances
        assert (vrf.rt_imports, vrf.rt_exports) == (["65000:1"], ["65000:2"])

    def test_a_target_of_two_families_is_one(self) -> None:
        tree = _EOS.parse(_config(
            "route-target import evpn 65000:1", "route-target import vpn-ipv4 65000:1",
        ))
        assert tree.routing_instances[0].rt_imports == ["65000:1"]

    def test_the_form_an_earlier_release_wrote_is_read(self) -> None:
        tree = _EOS.parse(_config("route-target both 65000:1"))
        (vrf,) = tree.routing_instances
        assert vrf.rt_imports == vrf.rt_exports == ["65000:1"]

    def test_a_route_map_is_no_target(self) -> None:
        """Up to 0.8.2 ``route-map LEAK`` was read as a value."""
        tree = _EOS.parse(_config(
            "route-target import evpn 65000:1", "route-target import evpn route-map LEAK",
        ))
        assert tree.routing_instances[0].rt_imports == ["65000:1"]

    def test_what_is_written_is_read_back(self) -> None:
        tree = _tree(["65000:1", "65000:2"], ["65000:1"])
        (vrf,) = _EOS.parse(_EOS.render(tree)).routing_instances
        assert (vrf.rt_imports, vrf.rt_exports) == (["65000:1", "65000:2"], ["65000:1"])


#: Committed configs with route targets, and the blocks of the EOS
#: output that have them.
_WITH_TARGETS = (
    ("arista_eos", "arista_eos/batfish_eos_evpn_vlan_based_leaf.txt", {"vlan", "vrf"}),
    ("arista_eos", "arista_eos/dtn_dcs_7050sx3_48yc8_eos4321.txt", {"vlan", "vrf"}),
    ("juniper_junos", "junos/batfish_evpntype5_router1_junos2541.set", {"vrf"}),
    ("juniper_junos", "junos/batfish_l3vpn_pe1_junos2541.set", {"vrf"}),
    ("cisco_nxos", "cisco_nxos/batfish_nxos_evpn_l3vni_nx1.txt", {"vrf"}),
)


class TestTheCommittedConfigs:
    @pytest.mark.parametrize(("source", "name", "where"), _WITH_TARGETS)
    def test_every_line_has_its_blocks_form(
        self, source: str, name: str, where: set[str],
    ) -> None:
        text = (_REAL / name).read_text(encoding="utf-8")
        job = run_plan_with_checked_names(get_codec(source), _EOS, text)
        blocks = _blocks(job.rendered)
        assert {block for block, lines in blocks.items() if lines} == where
        assert [t for t in blocks["vrf"] if not _VRFS_FORM.fullmatch(t)] == []
        assert [t for t in blocks["vlan"] if not _VLANS_FORM.fullmatch(t)] == []

    def test_an_mpls_vpn_is_partial_and_the_job_says_why(self) -> None:
        text = (_REAL / "junos" / "batfish_l3vpn_pe1_junos2541.set").read_text(encoding="utf-8")
        job = run_plan_with_checked_names(get_codec("juniper_junos"), _EOS, text)
        assert job.status.value == "partial"
        assert [w for w in job.warnings if "the source has no VXLAN" in w]

    def test_the_vendors_own_configs_have_the_two_forms(self) -> None:
        """The table above, held to what EOS prints.  One lab config
        leaves the address family out in its VRFs, which is why the
        parser reads that too."""
        printed = {"vlan": set(), "vrf": set()}
        for path in sorted((_REAL / "arista_eos").glob("*.txt")):
            for block, lines in _blocks(path.read_text(encoding="utf-8")).items():
                printed[block] |= {" ".join(line.split()[1:-1]) for line in lines}
        assert printed["vlan"] == {"both"}
        assert printed["vrf"] == {"import", "export", "import evpn", "export evpn"}
