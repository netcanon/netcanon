"""Onto IOS-XE and EOS an allowed-VLAN list is written as ranges.

Both renderers wrote a list id by id.  A trunk of ``1-99,101-4094`` --
a line whose whole point is VLAN 100 -- came out as one line of some
19,000 characters, from every source and between two configs of the
platform itself, though both devices print a list as ranges (the
committed EOS inputs hold ``2-4094``).  Each now writes what NX-OS,
OS10 and AOS-CX already wrote: a run of three ids or more as
``lo-hi``, two in a row as ``lo,hi``, the ids in order.  The same goes
for a list kept on a port that is not a trunk.

What the renderers charge before they write is the length of those
lines as written (``tests/unit/migration/test_limits.py``,
``TestTheRenderersCountFirst``).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_TARGETS = ("cisco_iosxe_cli", "arista_eos")

_LEAD = {
    "cisco_iosxe_cli": " switchport trunk allowed vlan ",
    "arista_eos": "   switchport trunk allowed vlan ",
}

_TRUNK = {
    "cisco_iosxe_cli": (
        "hostname s1\nvlan 10\n!\ninterface GigabitEthernet1/0/1\n"
        " switchport mode {mode}\n switchport trunk allowed vlan {ids}\n!\n"
    ),
    "arista_eos": (
        "hostname s1\nvlan 10\n!\ninterface Ethernet1\n"
        "   switchport mode {mode}\n   switchport trunk allowed vlan {ids}\n!\n"
    ),
    "cisco_nxos": (
        "hostname s1\nvlan 10\ninterface Ethernet1/1\n  switchport\n"
        "  switchport mode {mode}\n  switchport trunk allowed vlan {ids}\n"
    ),
}

_EOS_INPUTS = Path(__file__).resolve().parents[2] / "fixtures" / "real" / "arista_eos"

#: (as the source states it, as the target writes it)
_LISTS = [
    ("1-99,101-4094", "1-99,101-4094"),
    ("2-4094", "2-4094"),
    ("10,11,20,30-35", "10,11,20,30-35"),
    ("35,30-34,10", "10,30-35"),
]


def _written(rendered: str, target: str) -> list[str]:
    lead = _LEAD[target]
    return [line[len(lead):] for line in rendered.splitlines() if line.startswith(lead)]


def _lists(tree) -> list[set[int]]:
    return [set(i.trunk_allowed_vlans) for i in tree.interfaces if i.trunk_allowed_vlans]


class TestOntoIOSXEAndEOS:
    @pytest.mark.parametrize("target", _TARGETS)
    @pytest.mark.parametrize("source", sorted(_TRUNK))
    @pytest.mark.parametrize(("ids", "written"), _LISTS)
    @pytest.mark.parametrize("mode", ["trunk", "access"])
    def test_a_list_is_written_as_ranges(
        self, source: str, target: str, ids: str, written: str, mode: str,
    ) -> None:
        text = _TRUNK[source].format(mode=mode, ids=ids)
        job = run_plan_with_checked_names(
            get_codec(source), get_codec(target), text, port_rename_map={},
        )
        assert _written(job.rendered, target) == [written]
        # Read back by the target, the ids the source stated.
        assert _lists(get_codec(target).parse(job.rendered)) == _lists(get_codec(source).parse(text))


class TestTheCommittedInputs:
    @pytest.mark.parametrize("target", _TARGETS)
    def test_no_list_is_a_long_line(self, target: str) -> None:
        inputs = sorted(p for p in _EOS_INPUTS.glob("*") if p.suffix not in (".md", ".json", ".yaml"))
        written: list[str] = []
        for path in inputs:
            tree = get_codec("arista_eos").parse(path.read_text(encoding="utf-8"))
            rendered = get_codec(target).render(tree)
            written += _written(rendered, target)
            assert _lists(get_codec(target).parse(rendered)) == _lists(tree), path.name
        assert "2-4094" in written
        assert max(len(ids) for ids in written) < 100
