"""A VyOS VNI whose VLAN is derived is on a VLAN no other VNI is on.

VyOS binds the VNI of a ``vxlan`` device of its own to a bridge and
states no VLAN for it, and the tree's field is required, so the parser
gives the VNI ``((vni - 1) % 4094) + 1`` and says so (``vlan_derived``).
Up to 0.8.1 two VNIs that came to the same id -- VNI 10 and VNI 4104,
or a VNI whose id is a VLAN a ``vlan-to-vni`` map states -- were both
written on that VLAN onto EOS, NX-OS, AOS-CX and IOS-XE (CLI), each of
which holds one VNI a VLAN: on the device one binding took the other's
place, beside comment lines that named the same VLAN twice.  The id is
now the first, counting up and round from 4094 to 1, that no stated
VLAN and no smaller VNI has.

Read here: the tree, typed by hand for each form; and the output of
each target that binds a VNI to a VLAN, as TEXT, by a reader of each
grammar written out below, for the VLAN each VNI is bound to.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.migration.codecs.vyos import parse as vyos_parse
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit


def _config(*lines: str) -> str:
    return "\n".join(("set system host-name gw1", *lines)) + "\n"


#: Each form: the text, and the VNIs of its tree as (VLAN, VNI,
#: derived), typed by hand.
FORMS: dict[str, tuple[str, list[tuple[int, int, bool]]]] = {
    "a VNI whose own id is free keeps it": (
        _config("set interfaces vxlan vxlan0 vni 10010", "set interfaces vxlan vxlan0 remote 198.51.100.2"),
        [(1822, 10010, True)],
    ),
    "two VNIs 4094 apart": (
        _config(
            "set interfaces vxlan vxlan0 vni 10", "set interfaces vxlan vxlan0 remote 198.51.100.2",
            "set interfaces vxlan vxlan1 vni 4104", "set interfaces vxlan vxlan1 remote 198.51.100.3",
        ),
        [(10, 10, True), (11, 4104, True)],
    ),
    "the smaller VNI keeps its id, whatever the order of the devices": (
        _config(
            "set interfaces vxlan vxlan0 vni 4104", "set interfaces vxlan vxlan0 remote 198.51.100.3",
            "set interfaces vxlan vxlan1 vni 10", "set interfaces vxlan vxlan1 remote 198.51.100.2",
        ),
        [(10, 10, True), (11, 4104, True)],
    ),
    "a VNI whose id a map states": (
        _config(
            "set interfaces vxlan vxlan0 source-address 198.51.100.1",
            "set interfaces vxlan vxlan0 vlan-to-vni 10 vni 10010",
            "set interfaces vxlan vxlan1 vni 10", "set interfaces vxlan vxlan1 remote 198.51.100.2",
        ),
        [(11, 10, True), (10, 10010, False)],
    ),
    "the next id is taken as well": (
        _config(
            "set interfaces vxlan vxlan0 source-address 198.51.100.1",
            "set interfaces vxlan vxlan0 vlan-to-vni 10 vni 10010",
            "set interfaces vxlan vxlan0 vlan-to-vni 11 vni 10011",
            "set interfaces vxlan vxlan1 vni 10", "set interfaces vxlan vxlan1 remote 198.51.100.2",
        ),
        [(12, 10, True), (10, 10010, False), (11, 10011, False)],
    ),
    "past 4094, round to 1": (
        _config(
            "set interfaces vxlan vxlan0 source-address 198.51.100.1",
            "set interfaces vxlan vxlan0 vlan-to-vni 4094 vni 9999",
            "set interfaces vxlan vxlan1 vni 4094", "set interfaces vxlan vxlan1 remote 198.51.100.2",
        ),
        [(1, 4094, True), (4094, 9999, False)],
    ),
    "one VNI on two devices is one VLAN": (
        _config(
            "set interfaces vxlan vxlan0 vni 10", "set interfaces vxlan vxlan0 remote 198.51.100.2",
            "set interfaces vxlan vxlan1 vni 10", "set interfaces vxlan vxlan1 remote 198.51.100.3",
        ),
        [(10, 10, True), (10, 10, True)],
    ),
}


def _vnis(tree) -> list[tuple[int, int, bool]]:
    return [(v.vlan_id, v.vni, v.vlan_derived) for v in tree.vxlan_vnis]


@pytest.mark.parametrize("form", sorted(FORMS))
def test_the_tree(form: str) -> None:
    text, read = FORMS[form]
    tree = get_codec("vyos").parse(text)
    assert _vnis(tree) == read
    assert not [row for row in tree.dropped_tier3_sections or [] if "no VLAN id is left" in row]


def test_where_every_id_is_taken_the_vni_is_a_row() -> None:
    every = [f"set interfaces vxlan vxlan0 vlan-to-vni {vlan} vni {100000 + vlan}" for vlan in range(1, 4095)]
    text = _config(
        "set interfaces vxlan vxlan0 source-address 198.51.100.1", *every,
        "set interfaces vxlan vxlan1 vni 10", "set interfaces vxlan vxlan1 remote 198.51.100.2",
    )
    tree = get_codec("vyos").parse(text)
    assert [v.vni for v in tree.vxlan_vnis if v.vlan_derived] == []
    assert len(tree.vxlan_vnis) == 4094
    assert [row for row in tree.dropped_tier3_sections if "no VLAN id is left" in row] == [
        "interfaces vxlan: 1 VXLAN device(s) (vxlan1) state a VNI that no VLAN id is left for, "
        "every id being another VNI's: not translated"
    ]


# ---------------------------------------------------------------------------
# The output, read as text
# ---------------------------------------------------------------------------


def _eos(text: str) -> list[tuple[int, int]]:
    """``vxlan vlan <vlan> vni <vni>`` under ``interface Vxlan1``."""
    return [
        (int(m.group(1)), int(m.group(2)))
        for m in re.finditer(r"^\s+vxlan vlan (\d+) vni (\d+)\s*$", text, re.MULTILINE)
    ]


def _aoscx(text: str) -> list[tuple[int, int]]:
    """``vni <vni>`` under ``interface vxlan 1``, and ``vlan <vlan>``
    under it."""
    pairs, vni = [], None
    for line in text.splitlines():
        if m := re.fullmatch(r"\s+vni (\d+)\s*", line):
            vni = int(m.group(1))
        elif (m := re.fullmatch(r"\s+vlan (\d+)\s*", line)) and vni is not None:
            pairs.append((int(m.group(1)), vni))
        elif not line.startswith(" "):
            vni = None
    return pairs


def _nxos(text: str) -> list[tuple[int, int]]:
    """``vlan <vlan>`` and ``vn-segment <vni>`` under it."""
    pairs, vlan = [], None
    for line in text.splitlines():
        if m := re.fullmatch(r"vlan (\d+)\s*", line):
            vlan = int(m.group(1))
        elif (m := re.fullmatch(r"\s+vn-segment (\d+)\s*", line)) and vlan is not None:
            pairs.append((vlan, int(m.group(1))))
        elif not line.startswith(" "):
            vlan = None
    return pairs


def _iosxe(text: str) -> list[tuple[int, int]]:
    """``vlan configuration <vlan>`` and ``member evpn-instance <evi>
    vni <vni>`` under it."""
    pairs, vlan = [], None
    for line in text.splitlines():
        if m := re.fullmatch(r"vlan configuration (\d+)\s*", line):
            vlan = int(m.group(1))
        elif (m := re.fullmatch(r"\s+member evpn-instance \d+ vni (\d+)\s*", line)) and vlan is not None:
            pairs.append((vlan, int(m.group(1))))
        elif not line.startswith(" "):
            vlan = None
    return pairs


READERS = {"arista_eos": _eos, "aruba_aoscx": _aoscx, "cisco_nxos": _nxos, "cisco_iosxe_cli": _iosxe}


def _bound(target: str, text: str) -> list[tuple[int, int]]:
    job = run_plan_with_checked_names(get_codec("vyos"), get_codec(target), text, port_rename_map={})
    return READERS[target](job.rendered or "")


def _what_is_wrong(target: str, text: str) -> tuple[dict[int, set[int]], list[int]]:
    """The VLANs the output binds to more than one VNI, with their VNIs;
    and the VNIs of the tree the output binds to no VLAN."""
    pairs = _bound(target, text)
    by_vlan: dict[int, set[int]] = {}
    for vlan, vni in pairs:
        by_vlan.setdefault(vlan, set()).add(vni)
    tree = get_codec("vyos").parse(text)
    return (
        {vlan: vnis for vlan, vnis in by_vlan.items() if len(vnis) > 1},
        sorted({v.vni for v in tree.vxlan_vnis} - {vni for _vlan, vni in pairs}),
    )


@pytest.mark.parametrize("target", sorted(READERS))
@pytest.mark.parametrize("form", sorted(FORMS))
def test_each_vni_is_on_its_own_vlan_in_the_output(form: str, target: str) -> None:
    text, read = FORMS[form]
    assert _what_is_wrong(target, text) == ({}, [])
    assert set(_bound(target, text)) == {(vlan, vni) for vlan, vni, _derived in read}


#: What the check sees with each VNI given its own id, the old way:
#: three targets bind both VNIs to VLAN 10, and NX-OS writes ``vlan
#: 10`` twice with one ``vn-segment``, so one VNI is bound to no VLAN.
SEEN_THE_OLD_WAY = {
    "arista_eos": (({10: {10, 4104}}, []), ({10: {10, 10010}}, [])),
    "aruba_aoscx": (({10: {10, 4104}}, []), ({10: {10, 10010}}, [])),
    "cisco_iosxe_cli": (({10: {10, 4104}}, []), ({10: {10, 10010}}, [])),
    "cisco_nxos": (({}, [10]), ({}, [10])),
}


class TestTheCheckCanFail:
    """With each VNI given its own id, the old way, the check above
    sees the output bind two VNIs where it holds one."""

    @staticmethod
    def _first_id_only(vnis, stated):
        return {vni: ((vni - 1) % 4094) + 1 for vni in vnis}, []

    @pytest.mark.parametrize("target", sorted(READERS))
    def test_two_vnis_on_one_vlan(self, monkeypatch: pytest.MonkeyPatch, target: str) -> None:
        monkeypatch.setattr(vyos_parse, "_derived_vlan_ids", self._first_id_only)
        assert (
            _what_is_wrong(target, FORMS["two VNIs 4094 apart"][0]),
            _what_is_wrong(target, FORMS["a VNI whose id a map states"][0]),
        ) == SEEN_THE_OLD_WAY[target]
