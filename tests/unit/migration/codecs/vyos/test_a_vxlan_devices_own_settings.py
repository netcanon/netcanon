"""What a VyOS VXLAN device states beyond its VNI is said, and a disabled one is left out.

A VyOS ``interfaces vxlan vxlanN`` device is read for its VNI (or its
``vlan-to-vni`` map), its source, its remote ends or group, and its
port.  Up to 0.8.2 every other line of it was left out with nothing
said: the device's own address, its MTU, a ``parameters`` node -- and
``disable``, so that a VNI the source holds down was written live onto
every target that writes a VNI, in jobs that said ``completed``.  A
device that states no VNI and no map was dropped whole, with nothing
said either.

Now a disabled device is left out with its VNI and its map, in a
left-out row (as an AOS-CX VTEP held shut is), a device with no VNI is
a row of its own, and the settings of a device that are not read are
named by their words in one row -- never by their values.

Read here: the tree from both forms VyOS prints, the rows, and the
output of every public codec as text and with the target's own parser.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_REAL = Path(__file__).resolve().parents[4] / "fixtures" / "real" / "vyos"

#: One device of each kind: settings the tree has no field for
#: (``vxlan0``), ``disable`` as a leaf (``vxlan1``) and as a node with
#: nothing under it (``vxlan2``, a single VXLAN device), no VNI and no
#: map (``vxlan3``), and every setting read (``vxlan4``).
_BLOCK = """interfaces {
    ethernet eth1 {
        address 198.51.100.1/24
    }
    vxlan vxlan0 {
        address 192.0.2.1/24
        mtu 1450
        parameters {
            nolearning
        }
        remote 198.51.100.11
        vni 7010
    }
    vxlan vxlan1 {
        disable
        remote 198.51.100.12
        vni 7020
    }
    vxlan vxlan2 {
        disable { }
        vlan-to-vni 30 {
            vni 30030
        }
    }
    vxlan vxlan3 {
        remote 198.51.100.13
    }
    vxlan vxlan4 {
        remote 198.51.100.14
        vni 7040
    }
}
system {
    host-name vyos
}
"""

#: The same config in the set form.
_SET = (
    "set interfaces ethernet eth1 address '198.51.100.1/24'\n"
    "set interfaces vxlan vxlan0 address '192.0.2.1/24'\n"
    "set interfaces vxlan vxlan0 mtu '1450'\n"
    "set interfaces vxlan vxlan0 parameters nolearning\n"
    "set interfaces vxlan vxlan0 remote '198.51.100.11'\n"
    "set interfaces vxlan vxlan0 vni '7010'\n"
    "set interfaces vxlan vxlan1 disable\n"
    "set interfaces vxlan vxlan1 remote '198.51.100.12'\n"
    "set interfaces vxlan vxlan1 vni '7020'\n"
    "set interfaces vxlan vxlan2 disable\n"
    "set interfaces vxlan vxlan2 vlan-to-vni 30 vni '30030'\n"
    "set interfaces vxlan vxlan3 remote '198.51.100.13'\n"
    "set interfaces vxlan vxlan4 remote '198.51.100.14'\n"
    "set interfaces vxlan vxlan4 vni '7040'\n"
    "set system host-name 'vyos'\n"
)

#: The rows, typed by hand.
_SETTINGS_ROW = (
    "interfaces vxlan: 1 VXLAN device(s) (vxlan0) state settings that are "
    "not translated (address, mtu, parameters): the VNI is written with its "
    "source, its remote ends or group, and its port"
)
_NO_VNI_ROW = (
    "interfaces vxlan: 1 VXLAN device(s) (vxlan3) state no VNI and no "
    "vlan-to-vni map, so the tree holds no VNI of them: not translated"
)
_DISABLED_ROWS = [
    f"disabled: interfaces vxlan {name} (a VXLAN device the source holds "
    "disabled, so it carries none of its VNIs; not translated)"
    for name in ("vxlan1", "vxlan2")
]

#: What the disabled devices state that a target would write had they
#: been translated: their VNIs and the remote end of one.
_DISABLED_WORDS = ("7020", "30030", "198.51.100.12")


def _vyos():
    return get_codec("vyos")


@pytest.mark.parametrize("text", [_BLOCK, _SET], ids=["block", "set"])
class TestTheTree:
    def test_the_vnis_in_force_are_read(self, text: str) -> None:
        tree = _vyos().parse(text)
        assert [(v.vni, v.flood_list) for v in tree.vxlan_vnis] == [
            (7010, ["198.51.100.11"]),
            (7040, ["198.51.100.14"]),
        ]

    def test_a_disabled_device_is_left_out_and_said(self, text: str) -> None:
        rows = _vyos().parse(text).dropped_tier3_sections
        for row in _DISABLED_ROWS:
            assert row in rows
            assert is_left_out_row(row)

    def test_the_settings_not_read_are_named_by_their_words(self, text: str) -> None:
        rows = _vyos().parse(text).dropped_tier3_sections
        assert _SETTINGS_ROW in rows
        assert not is_left_out_row(_SETTINGS_ROW)
        assert not any("192.0.2.1" in row or "1450" in row for row in rows)

    def test_a_device_with_no_vni_is_said(self, text: str) -> None:
        rows = _vyos().parse(text).dropped_tier3_sections
        assert _NO_VNI_ROW in rows

    def test_a_device_whose_settings_are_all_read_is_in_no_row(
        self, text: str,
    ) -> None:
        rows = _vyos().parse(text).dropped_tier3_sections
        assert not any("vxlan4" in row for row in rows)


def test_the_two_forms_are_one_tree() -> None:
    block, set_form = _vyos().parse(_BLOCK), _vyos().parse(_SET)
    assert block.vxlan_vnis == set_form.vxlan_vnis
    assert [r for r in block.dropped_tier3_sections if "vxlan" in r] == [
        r for r in set_form.dropped_tier3_sections if "vxlan" in r
    ]


@pytest.mark.parametrize("name", ["wcni-kind-gw0.conf", "wcni-kind-gw1.conf"])
def test_the_committed_devices_say_their_address(name: str) -> None:
    """Both ends of the committed tunnel give the VXLAN device an
    address of its own, which the tree has no field for."""
    text = (_REAL / name).read_text(encoding="utf-8")
    assert "    vxlan vxlan0 {\n        address " in text
    rows = _vyos().parse(text).dropped_tier3_sections
    assert any(
        row.startswith("interfaces vxlan: 1 VXLAN device(s) (vxlan0) state settings")
        and "(address)" in row
        for row in rows
    )


def _reached(output: str, tree) -> list[str]:
    """What of the disabled devices an output carries: their words in
    its text, and their VNIs as its own parser reads it back."""
    found = [word for word in _DISABLED_WORDS if word in output]
    if tree is not None:
        found += [
            str(v.vni) for v in tree.vxlan_vnis if v.vni in (7020, 30030)
        ]
    return found


@pytest.mark.parametrize("target", list_public_codecs())
def test_onto_every_codec_a_disabled_device_stays_out(target: str) -> None:
    codec = get_codec(target)
    job = run_plan_with_checked_names(_vyos(), codec, _BLOCK, port_rename_map={})
    output = job.rendered or ""
    tree = codec.parse(output) if output else None
    assert _reached(output, tree) == []
    for row in (*_DISABLED_ROWS, _SETTINGS_ROW, _NO_VNI_ROW):
        assert row in job.dropped_tier3_sections


class TestTheCheckCanFail:
    def test_a_vni_in_the_text_is_found(self) -> None:
        assert _reached("    vxlan vxlan1 {\n        vni 7020\n", None) == ["7020"]

    def test_a_vni_the_parser_reads_back_is_found(self) -> None:
        tree = _vyos().parse(_BLOCK.replace("        disable\n", ""))
        assert _reached("", tree) == ["7020"]
