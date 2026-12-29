"""No two VLANs of an IOS-XE output have one name.

Cisco's command reference (IOS XE 26.x, Catalyst 9200, ``vlan``): a
VLAN's name is to be unique within the administrative domain, and a VLAN
with no name is ``VLAN`` and its id in four digits.  Up to 0.9.0 two VLANs
that another vendor's config gives one name were written with it both, in
a job that said ``completed``.

The output is read here as text: ``vlan N`` and the ``name`` line under
it, with the switch's own name where there is none.
"""
from __future__ import annotations

import random
import re
from typing import Any
from unittest import mock

import pytest

from netcanon.migration.canonical.intent import CanonicalIntent, CanonicalVlan
from netcanon.migration.codecs.cisco_iosxe_cli import vlan_names
from netcanon.migration.codecs.cisco_iosxe_cli.vlan_names import names_left_out
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit


def _job(source: str, text: str, target: str = "cisco_iosxe_cli") -> Any:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _names(rendered: str) -> dict[int, str]:
    """What the switch calls each VLAN of *rendered*; it has a VLAN 1."""
    called = {1: "default"}
    vid = None
    for line in rendered.splitlines():
        if header := re.fullmatch(r"vlan (\d+)", line):
            vid = int(header[1])
            called.setdefault(vid, f"VLAN{vid:04d}")
        elif not line.startswith(" "):
            vid = None
        elif vid is not None and line.startswith(" name "):
            called[vid] = line.removeprefix(" name ")
    return called


def _lines(rendered: str) -> list[str]:
    return [line for line in rendered.splitlines() if "name has to be unique" in line]


def _written(*vlans: tuple[int, str]) -> tuple[dict[int, str], list[str]]:
    """Names and lines of the output of a tree with *vlans*."""
    tree = CanonicalIntent(hostname="s1", vlans=[CanonicalVlan(id=i, name=n) for i, n in vlans])
    asked = 0
    by_itself = vlan_names._name_with_none_stated

    def counted(vid: int) -> str:
        nonlocal asked
        asked += 1
        # Once to see who states it, once when the VLAN has lost its own:
        # without this a rule that goes round is a test that never ends.
        assert asked <= 2 * len(vlans), f"it goes round: {vlans[:12]}"
        return by_itself(vid)

    with mock.patch.object(vlan_names, "_name_with_none_stated", counted):
        rendered = get_codec("cisco_iosxe_cli").render(tree)
    assert asked or not vlans
    called = _names(rendered)
    assert set(called) == {1} | {i for i, _ in vlans}, "a VLAN is missing"
    assert len(set(called.values())) == len(called), f"one name, two VLANs: {called}"
    return called, _lines(rendered)


_EOS = "hostname s1\n!\nvlan 10\n   name web\n!\nvlan 30\n   name web\n!\n"


def test_two_vlans_of_one_name() -> None:
    job = _job("arista_eos", _EOS)
    assert _names(job.rendered) == {1: "default", 10: "web", 30: "VLAN0030"}
    (line,) = _lines(job.rendered)
    assert line.startswith("! vlan 30 -- review: the source calls it 'web', as it does VLAN 10, which keeps")
    assert "Catalyst 9200" in line and line.endswith("give it a name of its own")
    assert [w for w in job.warnings if w.startswith("Review: vlan 30 -- the source calls it 'web'")]
    assert job.status.value == "partial"
    # The one name is what makes it so.
    other = _job("arista_eos", _EOS.replace("name web", "name db", 1))
    assert other.status.value == "completed" and not _lines(other.rendered)


def test_both_vlans_keep_their_ports_and_their_vni() -> None:
    """The line goes, not the name in the tree: an EVPN instance is found
    by the name of its VLAN."""
    text = _EOS + (
        "interface Ethernet1\n   switchport access vlan 10\n!\n"
        "interface Ethernet2\n   switchport access vlan 30\n!\n"
        "interface Loopback0\n   ip address 192.0.2.1/32\n!\n"
        "interface Vxlan1\n   vxlan source-interface Loopback0\n"
        "   vxlan vlan 10 vni 10010\n   vxlan vlan 30 vni 10030\n!\n"
        "router bgp 65000\n"
        "   vlan 10\n      rd 192.0.2.1:10\n      route-target both 10:10\n   !\n"
        "   vlan 30\n      rd 192.0.2.1:30\n      route-target both 30:30\n   !\n!\n"
    )
    job = _job("arista_eos", text)
    alone = _job("arista_eos", text.replace("name web", "name db", 1))
    assert _names(job.rendered)[30] == "VLAN0030"
    back = get_codec("cisco_iosxe_cli").parse(job.rendered)
    assert {v.vlan_id: v.vni for v in back.vxlan_vnis} == {10: 10010, 30: 10030}
    assert [i.access_vlan for i in back.interfaces if i.switchport_mode == "access"] == [10, 30]
    for vlan, vni in ((10, 10010), (30, 10030)):
        assert f"vlan configuration {vlan}" in job.rendered and f"vni {vni}" in job.rendered

    def about_evpn(rendered: str) -> list[str]:
        return [
            line for line in rendered.splitlines() if not line.startswith("!")
            and ("vni" in line or line.startswith(" rd ") or "route-target" in line)
        ]

    assert about_evpn(job.rendered) == about_evpn(alone.rendered)
    assert " rd 192.0.2.1:30" in about_evpn(job.rendered)


@pytest.mark.parametrize("order", [(10, 30, 40), (40, 30, 10), (30, 10, 40), (40, 10, 30)])
def test_a_name_that_is_the_switchs_for_a_vlan_that_lost_its_own(order: tuple[int, ...]) -> None:
    """VLAN 30 loses ``web`` and is VLAN0030, which VLAN 40 states."""
    stated = {10: "web", 30: "web", 40: "VLAN0030"}
    called, lines = _written(*((vid, stated[vid]) for vid in order))
    first, second = [vid for vid in order if vid != 40]
    assert called[first] == "web" and called[second] == f"VLAN{second:04d}"
    if second == 30:
        assert called[40] == "VLAN0040" and len(lines) == 2
        assert any(
            "vlan 40 --" in line and "'VLAN0030', which is what the switch calls VLAN 30" in line
            for line in lines
        )
    else:
        assert called[40] == "VLAN0030" and len(lines) == 1


def test_a_long_run_of_them() -> None:
    """Each VLAN states the switch's name for the next, the last is a
    second ``web``: every one but VLAN 5 loses its name."""
    chain = [(vid, f"VLAN{vid + 1:04d}") for vid in range(100, 200)]
    called, lines = _written((5, "web"), *chain, (200, "web"))
    assert called[5] == "web" and all(called[vid] == f"VLAN{vid:04d}" for vid in range(100, 201))
    assert len(lines) == 101


def test_the_line_names_who_has_the_name_in_the_end() -> None:
    """VLANs 10 and 30 are both named VLAN0021, and VLAN 21 has no name:
    neither keeps it."""
    called, (line,) = _written((10, "VLAN0021"), (30, "VLAN0021"), (21, ""))
    assert called == {1: "default", 10: "VLAN0010", 30: "VLAN0030", 21: "VLAN0021"}
    assert "vlan 10,30 --" in line and "calls each 'VLAN0021', which is what the switch calls VLAN 21" in line
    assert line.endswith("give each a name of its own")


@pytest.mark.parametrize("vlans", [
    [(20, "VLAN0020"), (21, "")],
    [(1, "default"), (20, "a")],
    [(1, ""), (20, "a"), (21, "")],
    [(20, "Staff"), (21, "staff")],
    [(20, "VLAN0021")],
    # The switch calls VLAN 1 `default`, so that name is free.
    [(1, ""), (20, "VLAN0001")],
    # One VLAN in two records.
    [(20, "a"), (20, "a")],
    [],
])
def test_no_line_where_each_name_is_one_vlans(vlans: list[tuple[int, str]]) -> None:
    assert names_left_out([CanonicalVlan(id=i, name=n) for i, n in vlans]) == (set(), [])


def test_a_vlan_in_two_records_has_the_name_that_one_states() -> None:
    called, (line,) = _written((20, "a"), (20, ""), (21, "a"))
    assert called == {1: "default", 20: "a", 21: "VLAN0021"} and "vlan 21 --" in line


def test_a_vlan_named_as_the_switch_names_it_keeps_that_name() -> None:
    called, (line,) = _written((10, "VLAN0020"), (20, "VLAN0020"))
    assert called[20] == "VLAN0020" and called[10] == "VLAN0010"
    assert "vlan 10 --" in line and "as it does VLAN 20, which keeps" in line


@pytest.mark.parametrize("vlans", [
    [(20, "default")],
    [(20, "default"), (1, "default")],
    [(20, "default"), (1, "")],
    [(1, "default"), (20, "default")],
])
def test_default_is_vlan_1s(vlans: list[tuple[int, str]]) -> None:
    called, (line,) = _written(*vlans)
    assert called == {1: "default", 20: "VLAN0020"}
    assert "vlan 20 --" in line and "'default', which is what the switch calls VLAN 1 by itself" in line


@pytest.mark.parametrize("vlans", [
    [(1, "VLAN0020"), (20, "default")],
    [(20, "default"), (1, "VLAN0020")],
    [(1, "VLAN0020"), (20, "VLAN0021"), (21, "default")],
    [(21, "default"), (20, "VLAN0021"), (1, "VLAN0020")],
])
def test_a_ring_through_vlan_1_ends(vlans: list[tuple[int, str]]) -> None:
    """``default`` is no other VLAN's from the start, and each loss here
    is the next one's: round to VLAN 1, which has its own name again."""
    called, lines = _written(*vlans)
    assert called == {1: "default", **{vid: f"VLAN{vid:04d}" for vid, _ in vlans if vid != 1}}
    assert len(lines) == len(vlans)


def test_any_names_end_up_each_on_one_vlan() -> None:
    """Every VLAN is there, no two have one name, and no name goes that
    could have stayed."""
    rng = random.Random(394)
    lost = 0
    with_vlan_1 = 0
    for _ in range(1200):
        ids = rng.sample(range(1, 13), rng.randint(2, 9))
        pool = ["", "web", "db", "default", *(f"VLAN{vid:04d}" for vid in range(1, 13))]
        stated = [(vid, rng.choice(pool)) for vid in ids]
        called, lines = _written(*stated)
        with_vlan_1 += called[1] != "default"
        # VLAN 1 can have another name, and `default` is still no other's.
        kept = {name for _, name in stated if name and (name != "default" or called[1] == name)}
        assert kept <= set(called.values()), "a name that no VLAN has any more"
        lost += len(lines)
    assert lost > 900 and with_vlan_1 > 200


def test_many_names_are_a_bounded_number_of_lines() -> None:
    vlans = [CanonicalVlan(id=vid, name=f"n{vid // 2}") for vid in range(1000, 2000)]
    left, lines = names_left_out(vlans)
    assert len(left) == 500 and len(lines) == 201
    assert "the same: the source gives each a name that another VLAN has" in lines[-1]


def test_a_name_goes_into_the_line_cut_and_on_one_line() -> None:
    _, (line,) = names_left_out([CanonicalVlan(id=vid, name="n" * 300) for vid in (10, 20)])
    assert "\n" not in line and "n" * 41 not in line


@pytest.mark.parametrize("target", sorted(set(list_public_codecs()) - {"cisco_iosxe_cli"}))
def test_no_other_target_has_the_line(target: str) -> None:
    assert not _lines(_job("arista_eos", _EOS, target).rendered)
