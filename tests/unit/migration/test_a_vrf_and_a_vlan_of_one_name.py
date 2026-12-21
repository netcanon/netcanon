"""A VRF and a VLAN of one name are two things, and both are kept.

An EOS ``router bgp`` states two kinds of block: ``vrf <name>``, a VRF,
and ``vlan <id>``, the EVPN instance of one VLAN, which has no name of
its own.  The parser called it after its VLAN and looked it up by that
name, among the VRFs as well.  A VLAN is often called after its VRF, and
then the two were one record: the VRF had the VLAN's type, no ``vrf
instance`` line in an EOS output, and the route targets of both on every
other target.  Two VLANs of one name were one record the same way.

What a config states is read here from its text, by a reader of this
module: the tree is compared with that, and so is the output.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration._routing_instances import vlan_of_an_instance
from netcanon.migration.canonical.vlan_names import translate_vlan_ids
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import (
    run_plan_with_checked_names,
    run_plan_with_overrides,
)
from netcanon.tools.sanitize import sanitize_text

_EOS = get_codec("arista_eos")
_INPUTS = sorted(
    (Path(__file__).resolve().parents[2] / "fixtures" / "real" / "arista_eos").glob("*.txt")
)

#: One VLAN and one VRF, both called RED.
_ONE_NAME = """\
hostname leaf
!
vlan 100
   name RED
!
vrf instance RED
!
interface Ethernet1
   no switchport
   vrf RED
   ip address 10.9.0.1/24
!
interface Vxlan1
   vxlan source-interface Loopback1
   vxlan vlan 100 vni 10100
   vxlan vrf RED vni 5000
!
router bgp 65000
   !
   vlan 100
      rd 10.0.0.1:10100
      route-target both 10100:10100
      redistribute learned
   !
   vrf RED
      rd 10.0.0.1:5000
      route-target import evpn 5000:5000
      route-target export evpn 5000:5000
!
end
"""


def _bgp(*blocks: str, before: str = "") -> str:
    """A config with *before*, then a ``router bgp`` of *blocks*, each
    ``vlan <id>`` or ``vrf <name>`` with a number that is its own."""
    lines = [before.rstrip("\n"), "router bgp 65000"]
    for number, block in enumerate(blocks, 1):
        both = ["both"] if block.startswith("vlan") else ["import evpn", "export evpn"]
        lines += [f"   {block}", f"      rd 192.0.2.1:{number}"]
        lines += [f"      route-target {way} 65000:{number}" for way in both]
    return "\n".join([*lines, "!", "end", ""])


def _stated(text: str) -> dict[tuple[str, str], tuple[str, list[str], list[str]]]:
    """Each ``vlan <id>`` and ``vrf <name>`` block of the ``router bgp``
    of *text* that states an rd or a route target: ``(rd, imports,
    exports)``.  And a VRF only its ``vrf instance`` line states."""
    blocks: dict[tuple[str, str], tuple[list[str], list[str], list[str]]] = {}
    here = None
    in_bgp = False
    for line in text.splitlines():
        if re.match(r"\S", line) and not line.startswith("!"):
            in_bgp, here = line.startswith("router bgp "), None
            continue
        head = re.fullmatch(r" {3}(vlan|vrf) (\S+)", line.rstrip())
        if in_bgp and re.match(r" {3}\S", line):
            here = head and (head[1], head[2])
            continue
        words = line.split()
        if here is None or not words:
            continue
        rd, imports, exports = blocks.setdefault(here, ([], [], []))
        if words[0] == "rd":
            rd.append(words[1])
        elif words[0] == "route-target" and "route-map" not in words:
            if words[1] in ("import", "both"):
                imports.append(words[-1])
            if words[1] in ("export", "both"):
                exports.append(words[-1])
    return {
        key: (rd[0] if rd else "", imports, exports)
        for key, (rd, imports, exports) in blocks.items() if rd or imports or exports
    }


def _held(tree) -> dict[tuple[str, str], tuple[str, list[str], list[str]]]:
    """The same, of a tree the EOS parser made."""
    by_name = {vlan.name: vlan.id for vlan in tree.vlans if vlan.name}
    found = {}
    for ri in tree.routing_instances:
        key = ("vrf", ri.name)
        if ri.instance_type == "mac-vrf":
            key = ("vlan", str(vlan_of_an_instance(ri.name, by_name)))
        if ri.route_distinguisher or ri.rt_imports or ri.rt_exports:
            assert key not in found
            found[key] = (ri.route_distinguisher, ri.rt_imports, ri.rt_exports)
    return found


def _vrfs(text: str) -> set[str]:
    """The VRFs *text* declares."""
    return set(re.findall(r"(?m)^vrf (?:instance|definition) (\S+)", text))


class TestACommittedConfigKeepsBoth:
    @pytest.mark.parametrize("path", _INPUTS, ids=lambda path: path.stem)
    def test_each_block_is_a_record_of_its_own(self, path: Path) -> None:
        text = path.read_text(encoding="utf-8")
        tree = _EOS.parse(text)
        assert _held(tree) == _stated(text)
        declared = {ri.name for ri in tree.routing_instances if ri.instance_type == "vrf"}
        assert declared >= _vrfs(text)

    @pytest.mark.parametrize("path", _INPUTS, ids=lambda path: path.stem)
    def test_each_block_is_in_the_output(self, path: Path) -> None:
        text = path.read_text(encoding="utf-8")
        rendered = run_plan_with_checked_names(_EOS, _EOS, text).rendered
        assert _stated(rendered) == _stated(text)
        assert _vrfs(rendered) >= _vrfs(text)

    def test_one_of_them_calls_fourteen_vlans_after_their_vrfs(self) -> None:
        """What the two tests above are for: without such a config they
        pass with the two made one."""
        shared = {}
        for path in _INPUTS:
            text = path.read_text(encoding="utf-8")
            names = {vlan.name for vlan in _EOS.parse(text).vlans}
            shared[path.name] = len(names & _vrfs(text))
        assert {name: count for name, count in shared.items() if count} == {
            "dtn_dcs_7050sx3_48yc8_eos4321.txt": 14,
        }


class TestOneName:
    def test_the_two_are_two_records(self) -> None:
        tree = _EOS.parse(_ONE_NAME)
        assert [
            (ri.name, ri.instance_type, ri.route_distinguisher, ri.rt_imports, ri.l3_vni)
            for ri in tree.routing_instances
        ] == [
            ("RED", "vrf", "10.0.0.1:5000", ["5000:5000"], 5000),
            ("VLAN100", "mac-vrf", "10.0.0.1:10100", ["10100:10100"], None),
        ]

    def test_the_eos_output_states_both(self) -> None:
        rendered = run_plan_with_checked_names(_EOS, _EOS, _ONE_NAME).rendered
        assert _vrfs(rendered) == {"RED"}
        assert _stated(rendered) == {
            ("vrf", "RED"): ("10.0.0.1:5000", ["5000:5000"], ["5000:5000"]),
            ("vlan", "100"): ("10.0.0.1:10100", ["10100:10100"], ["10100:10100"]),
        }

    @pytest.mark.parametrize("target", list_public_codecs())
    def test_no_target_gives_the_vrf_the_vlans_targets(self, target: str) -> None:
        """Read from the text: the lines of the VRF, on each target
        that writes its rd or its route targets."""
        rendered = run_plan_with_checked_names(_EOS, get_codec(target), _ONE_NAME).rendered
        tree = get_codec(target).parse(rendered)
        of_red = [ri for ri in tree.routing_instances if ri.name == "RED"]
        writes_vrfs = target not in {
            "aruba_aoss", "cisco_iosxe", "fortigate_cli", "mikrotik_routeros", "opnsense",
        }
        assert len(of_red) == writes_vrfs
        for ri in of_red:
            assert ri.instance_type == "vrf"
            assert ri.route_distinguisher in {"", "10.0.0.1:5000"}
            assert set(ri.rt_imports) | set(ri.rt_exports) <= {"5000:5000"}
        if target in {"cisco_iosxe_cli", "cisco_iosxr", "cisco_nxos", "aruba_aoscx", "juniper_junos"}:
            assert of_red[0].route_distinguisher == "10.0.0.1:5000"
            assert of_red[0].rt_imports == of_red[0].rt_exports == ["5000:5000"]


#: The lines before a ``router bgp``, its blocks, and the name each
#: block's record has, in order.  Typed by hand.
_NAMES: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "a VLAN with a name of its own": (
        "vlan 10\n   name web\n", ("vlan 10",), ("web",),
    ),
    "a VLAN with no name": ("vlan 10\n", ("vlan 10",), ("VLAN10",)),
    "a VLAN no stanza states": ("", ("vlan 10",), ("VLAN10",)),
    "two VLANs of one name": (
        "vlan 10\n   name web\nvlan 20\n   name web\n",
        ("vlan 10", "vlan 20"), ("VLAN10", "VLAN20"),
    ),
    "two VLANs of one name, one with a block": (
        "vlan 10\n   name web\nvlan 20\n   name web\n", ("vlan 20",), ("VLAN20",),
    ),
    "a VRF that only its bgp block states, after the VLAN's": (
        "vlan 10\n   name web\n", ("vlan 10", "vrf web"), ("VLAN10", "web"),
    ),
    "a VRF that only an interface states": (
        "vlan 10\n   name web\ninterface Ethernet1\n   no switchport\n   vrf web\n",
        ("vlan 10",), ("VLAN10",),
    ),
    "a VRF that only a route states": (
        "vlan 10\n   name web\nip route vrf web 10.1.0.0/16 192.0.2.9\n",
        ("vlan 10",), ("VLAN10",),
    ),
    "a VRF called as an id is": (
        "vlan 10\n", ("vlan 10", "vrf VLAN10", "vrf VLAN010"), ("VLAN0010", "VLAN10", "VLAN010"),
    ),
    "a VLAN called as another one's id is": (
        "vlan 10\n   name VLAN20\nvlan 20\n", ("vlan 10", "vlan 20"), ("VLAN20", "VLAN020"),
    ),
    "the same, the other one's block first": (
        "vlan 10\n   name VLAN20\nvlan 20\n", ("vlan 20", "vlan 10"), ("VLAN020", "VLAN20"),
    ),
}


class TestTheNameOfAVlansInstance:
    @pytest.mark.parametrize("case", _NAMES)
    def test_the_records(self, case: str) -> None:
        before, blocks, names = _NAMES[case]
        text = _bgp(*blocks, before=before)
        tree = _EOS.parse(text)
        by_target = {
            ri.rt_imports[0]: ri.name for ri in tree.routing_instances if ri.rt_imports
        }
        assert [by_target[f"65000:{n}"] for n in range(1, len(blocks) + 1)] == list(names)
        assert _held(tree) == _stated(text)

    @pytest.mark.parametrize("case", _NAMES)
    def test_the_output_has_the_same_blocks(self, case: str) -> None:
        before, blocks, _ = _NAMES[case]
        text = _bgp(*blocks, before=before)
        rendered = _EOS.render(_EOS.parse(text))
        assert _stated(rendered) == _stated(text)
        records, again = (
            sorted(_EOS.parse(one).routing_instances, key=lambda ri: ri.name)
            for one in (text, rendered)
        )
        assert again == records

    def test_a_block_met_twice_is_one_instance(self) -> None:
        text = _bgp("vlan 10", "vlan 20", "vlan 10", before="vlan 10\n   name web\n")
        first, second = _EOS.parse(text).routing_instances
        assert (first.name, first.rt_imports) == ("web", ["65000:1", "65000:3"])
        assert (second.name, second.rt_imports) == ("VLAN20", ["65000:2"])

    @pytest.mark.parametrize(
        ("name", "vid"),
        [("web", 7), ("VLAN10", 10), ("VLAN0010", 10), ("VLAN4094", 4094), ("VLAN4095", None),
         ("VLAN0", None), ("VLAN", None), ("vlan10", None), ("VLAN10 ", None), ("db", None)],
    )
    def test_the_vlan_is_read_back(self, name: str, vid: int | None) -> None:
        assert vlan_of_an_instance(name, {"web": 7}) == vid


_JUNOS_MAC_VRF = """\
set vlans web vlan-id 10
set vlans web vxlan vni 10010
set switch-options vtep-source-interface lo0.0
set routing-instances {name} instance-type mac-vrf
set routing-instances {name} route-distinguisher 192.0.2.1:1
set routing-instances {name} vrf-target target:65000:1
"""


class TestAMacVrfOfJunos:
    """Junos names a MAC-VRF as it likes."""

    def test_one_that_no_vlan_is_called_after_is_said(self) -> None:
        job = run_plan_with_checked_names(
            get_codec("juniper_junos"), _EOS, _JUNOS_MAC_VRF.format(name="FABRIC"),
        )
        assert _stated(job.rendered) == {}
        (line,) = [
            line for line in job.rendered.splitlines() if "routing instance FABRIC" in line
        ]
        assert line.startswith("   ! review: ")
        assert "add them under each VLAN of it" in line
        assert [w for w in job.warnings if "routing instance FABRIC" in w]
        assert job.status.value == "partial"

    def test_one_called_after_its_vlan_is_written(self) -> None:
        job = run_plan_with_checked_names(
            get_codec("juniper_junos"), _EOS, _JUNOS_MAC_VRF.format(name="web"),
        )
        assert _stated(job.rendered) == {
            ("vlan", "10"): ("192.0.2.1:1", ["65000:1"], ["65000:1"]),
        }
        assert "MAC-VRF" not in job.rendered


#: A VLAN map, and the ``router bgp`` blocks the output of
#: ``_THREE`` has with it: the VLAN each block's number is under.
_THREE = _bgp(
    "vlan 10", "vlan 20", "vlan 30", "vrf db",
    before="vlan 10\n   name web\nvlan 20\n   name db\nvlan 30\nvrf instance db\n",
)
_MAPS: tuple[tuple[dict[int, int | None], dict[str, int]], ...] = (
    ({}, {"10": 1, "20": 2, "30": 3}),
    ({10: 110}, {"110": 1, "20": 2, "30": 3}),
    ({20: 120}, {"10": 1, "120": 2, "30": 3}),
    ({30: 130}, {"10": 1, "20": 2, "130": 3}),
    ({10: 20, 20: 10}, {"20": 1, "10": 2, "30": 3}),
    ({20: 30, 30: 20}, {"10": 1, "30": 2, "20": 3}),
    ({10: 30, 20: 10, 30: 20}, {"30": 1, "10": 2, "20": 3}),
    ({20: None}, {"10": 1, "30": 3}),
    ({30: None}, {"10": 1, "20": 2}),
    # Into a VLAN that has an instance: that one is kept.
    ({10: 20}, {"20": 2, "30": 3}),
    ({30: 10}, {"10": 1, "20": 2}),
    # Two into a VLAN that has none: the first.
    ({10: 40, 30: 40}, {"40": 1, "20": 2}),
)


class TestAVlanMap:
    @pytest.mark.parametrize(("vlan_map", "blocks"), _MAPS)
    def test_the_instance_goes_with_its_vlan(
        self, vlan_map: dict[int, int | None], blocks: dict[str, int],
    ) -> None:
        job = run_plan_with_overrides(_EOS, _EOS, _THREE, vlan_rename_map=vlan_map)
        stated = _stated(job.rendered)
        assert stated.pop(("vrf", "db")) == ("192.0.2.1:4", ["65000:4"], ["65000:4"])
        assert {vid: int(rd.split(":")[1]) for (_, vid), (rd, _, _) in stated.items()} == blocks
        lost = {1, 2, 3} - set(blocks.values())
        said = [w for w in job.warnings if "EVPN instance" in w]
        assert len(said) == len(lost)

    def test_what_is_said_names_the_vlan(self) -> None:
        job = run_plan_with_overrides(_EOS, _EOS, _THREE, vlan_rename_map={10: 20, 30: None})
        assert [w for w in job.warnings if "EVPN instance" in w] == [
            "vlan_rename: EVPN instance 'web' is of VLAN 10, merged into VLAN 20, which has an "
            "instance of its own — its route distinguisher and route targets removed",
            "vlan_rename: EVPN instance 'VLAN30' is of VLAN 30, which was dropped — its route "
            "distinguisher and route targets removed",
        ]

    @pytest.mark.parametrize(
        ("vlan_map", "name"), [({30: 130}, "VLAN10"), ({10: 110}, "web")],
    )
    def test_a_name_that_still_says_its_vlan_stays(
        self, vlan_map: dict[int, int | None], name: str,
    ) -> None:
        """An operator's own, on Junos: `VLAN10`, where the VLAN is
        called `web`."""
        tree = get_codec("juniper_junos").parse(
            _JUNOS_MAC_VRF.format(name="VLAN10") + "set vlans db vlan-id 30\n"
        )
        translate_vlan_ids(tree, vlan_map)
        assert [ri.name for ri in tree.routing_instances] == [name]

    @pytest.mark.parametrize("vlan_map", [{10: 110}, {10: None}])
    def test_one_that_interfaces_are_in_stays(self, vlan_map: dict[int, int | None]) -> None:
        """A MAC-VRF of Junos can hold more than the VLAN it is called
        after."""
        tree = get_codec("juniper_junos").parse(
            _JUNOS_MAC_VRF.format(name="web")
            + "set routing-instances web interface ge-0/0/1.0\n"
            + "set interfaces ge-0/0/1 unit 0 family ethernet-switching\n"
        )
        before = [ri.model_copy() for ri in tree.routing_instances]
        translate_vlan_ids(tree, vlan_map)
        assert tree.routing_instances == before
        assert [iface.vrf for iface in tree.interfaces if iface.vrf] == ["web"]


class TestTheSanitiser:
    @pytest.mark.parametrize("path", _INPUTS, ids=lambda path: path.stem)
    def test_a_committed_configs_blocks_stay(self, path: Path) -> None:
        text = path.read_text(encoding="utf-8")
        made = _stated(sanitize_text(text, "arista_eos").sanitized_text)
        stated = _stated(text)
        assert [vid for kind, vid in made if kind == "vlan"] == [
            vid for kind, vid in stated if kind == "vlan"
        ]
        assert len(made) == len(stated)

    def test_the_names_are_replaced(self) -> None:
        result = sanitize_text(_ONE_NAME, "arista_eos")
        assert "RED" not in result.sanitized_text
        assert set(_stated(result.sanitized_text)) == {("vrf", "vrf-1"), ("vlan", "100")}
        assert ("VLAN100", "VLAN100") not in {
            (sub.original, sub.redacted) for sub in result.substitutions
        }

    def test_a_mac_vrf_with_interfaces_keeps_them(self) -> None:
        text = (
            _JUNOS_MAC_VRF.format(name="web")
            + "set routing-instances web interface ge-0/0/1.0\n"
            + "set interfaces ge-0/0/1 unit 0 family ethernet-switching\n"
        )
        out = sanitize_text(text, "juniper_junos").sanitized_text
        assert "web" not in out
        names = set(re.findall(r"(?m)^set routing-instances (\S+) ", out))
        assert names == {"vrf-1"}
        assert "set routing-instances vrf-1 interface ge-0/0/1.0" in out
