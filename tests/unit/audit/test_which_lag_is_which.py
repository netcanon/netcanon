"""Which LAG of an output is which of the source's, in the full mesh.

A LAG's name can change on the way (AOS-S has ``trk1`` to ``trk144``, so
Junos ``ae0`` is ``trk2`` beside an ``ae1``), and the mesh pairs LAGs by
their members (``pair_lags`` in ``tools/run_full_mesh.py``).  That alone
would pass an output that has each LAG's ports together and one LAG's
VLANs on the other, so everything else the output has under a LAG's name
is held to the same pairing (``lag_differences``).

Each test here is of the comparison: it is handed a target tree with
one thing right or wrong, and what the mesh and the reconciliation make
of it is read.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Iterable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalLAG,
    CanonicalVlan,
)
from netcanon.migration.codecs.registry import get_codec

pytestmark = pytest.mark.unit

_TOOLS = Path(__file__).resolve().parents[3] / "tools"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"{name}_which_lag", _TOOLS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mesh = _load("run_full_mesh")
recon = _load("run_phase4_reconciliation")

A, B = ("1", "2"), ("3", "4")


def _tree(
    lags: dict[str, Iterable[str]],
    vlans: dict[int, list[str]] | None = None,
    addresses: dict[str, str] | None = None,
    descriptions: dict[str, str] | None = None,
) -> CanonicalIntent:
    """LAGs with their members, the VLANs tagged on them, and what an
    interface of a LAG's name states."""
    addresses, descriptions = addresses or {}, descriptions or {}
    return CanonicalIntent(
        lags=[CanonicalLAG(name=name, members=list(ports)) for name, ports in lags.items()],
        interfaces=[
            CanonicalInterface(name=port, lag_member_of=name)
            for name, ports in lags.items() for port in ports
        ] + [
            CanonicalInterface(
                name=name, description=descriptions.get(name, ""),
                ipv4_addresses=[
                    CanonicalIPv4Address(ip=addresses[name], prefix_length=24),
                ] if name in addresses else [],
            )
            for name in sorted({*addresses, *descriptions})
        ],
        vlans=[
            CanonicalVlan(id=vid, name=f"v{vid}", tagged_ports=ports)
            for vid, ports in (vlans or {}).items()
        ],
    )


def _compared(
    source: CanonicalIntent, target: CanonicalIntent, written_as: dict[str, str] | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """The mesh's ``lags`` record, and each field's variance where every
    LAG field is expected to come back but the name."""
    fields = mesh.compute_field_disposition(source, target, lags_written_as=written_as)
    cell = {
        "fixture": "x", "source_codec": "juniper_junos", "target_codec": "aruba_aoss",
        "render_status": "ok", "roundtrip_parse_status": "ok", "field_disposition": fields,
    }
    expected = {"per_field_expectation": {
        "lags[].name": {"disposition": "lossy"},
        "lags[].members": {"disposition": "good"},
        "lags[].mode": {"disposition": "good"},
        "interfaces[].lag_member_of": {"disposition": "good"},
    }}
    result = recon.reconcile_cell(cell, expected)
    return fields["lags"], {f: v["variance"] for f, v in result["field_variances"].items()}


def _wrong(variances: dict[str, str]) -> set[str]:
    return {field for field, variance in variances.items() if variance == recon.VAR_CODEC_BUG}


SOURCE = _tree(
    {"ae0": A, "ae1": B}, {10: ["ae0"], 20: ["ae1"]},
    addresses={"ae1": "192.0.2.1"}, descriptions={"ae0": "to the core"},
)
RENAMED = {"ae0": "trk2"}


@pytest.mark.parametrize("name", ["ae0", "trk2"], ids=["the name it kept", "its new name"])
def test_a_new_number_and_everything_right_is_no_difference(name: str) -> None:
    """``ae0`` is ``trk2``, and its VLAN and description are under that
    name, or under ``ae0`` as the bare render leaves them."""
    target = _tree(
        {"trk1": B, "trk2": A}, {10: [name], 20: ["trk1"]},
        addresses={"trk1": "192.0.2.1"}, descriptions={name: "to the core"},
    )
    lags, variances = _compared(SOURCE, target, RENAMED)
    assert lags["renamed"] == {"ae0": "trk2", "ae1": "trk1"}
    assert "lag_differences" not in lags
    assert set(lags["drift"]) == {"lags[0] {'name': 'ae0'}", "lags[1] {'name': 'ae1'}"}
    assert all(set(diffs) == {"name"} for diffs in lags["drift"].values())
    assert not _wrong(variances)


def test_members_swapped_under_kept_names_is_a_difference() -> None:
    """``ae0`` and ``ae1`` came back with each other's ports."""
    lags, variances = _compared(SOURCE, _tree({"ae0": B, "ae1": A}, {10: ["ae0"], 20: ["ae1"]}))
    assert all("members" in diffs for diffs in lags["drift"].values())
    assert {"lags[].members", "interfaces[].lag_member_of"} <= _wrong(variances)


def test_members_swapped_under_names_of_the_same_numbers_is_a_difference() -> None:
    """The target's own form of each name, and the ports of each other:
    by their members the two LAGs traded numbers, which the output does
    not say."""
    lags, variances = _compared(
        SOURCE, _tree({"Port-channel0": B, "Port-channel1": A}),
    )
    assert len(lags["lag_differences"]) == 2
    assert all("does not say so" in said for said in lags["lag_differences"])
    assert {recon.LAG_DIFFERENCES, "interfaces[].lag_member_of"} <= _wrong(variances)


@pytest.mark.parametrize("target", [
    _tree({"trk1": B, "trk2": A}, {10: ["trk1"], 20: ["trk2"]}),
    _tree({"trk1": B, "trk2": A}, {10: ["trk1"], 20: ["ae0"]}),
    _tree({"trk1": B, "trk2": A}, {10: ["trk2"], 20: ["trk1"]}, addresses={"trk2": "192.0.2.1"}),
    _tree({"trk1": B, "trk2": A}, {10: ["trk2"], 20: ["trk1"]}, descriptions={"trk1": "to the core"}),
], ids=["VLANs", "one VLAN under the kept name", "address", "description"])
def test_members_right_and_the_rest_on_the_other_lag_is_a_difference(
    target: CanonicalIntent,
) -> None:
    lags, variances = _compared(SOURCE, target, RENAMED)
    assert lags["lag_differences"] and not lags["preserved"]
    assert recon.LAG_DIFFERENCES in _wrong(variances)
    assert "interfaces[].lag_member_of" in _wrong(variances)


def test_vlans_swapped_between_two_lags_that_kept_their_names_is_a_difference() -> None:
    """The LAG records are the same on both sides, and the cell has not
    preserved its LAGs."""
    lags, variances = _compared(SOURCE, _tree({"ae0": A, "ae1": B}, {10: ["ae1"], 20: ["ae0"]}))
    assert not lags["preserved"]
    assert len(lags["lag_differences"]) == 2
    assert recon.LAG_DIFFERENCES in _wrong(variances)


def test_a_lost_member_is_a_difference() -> None:
    lags, variances = _compared(
        SOURCE, _tree({"trk1": B, "trk2": A[:1]}, {10: ["trk2"], 20: ["trk1"]}), RENAMED,
    )
    assert lags["drift"]["lags[0] {'name': 'ae0'}"]["members"]
    assert {"lags[].members", "interfaces[].lag_member_of"} <= _wrong(variances)


@pytest.mark.parametrize("members", [(), A], ids=["no members", "the same members"])
def test_two_lags_that_nothing_tells_apart_are_said_not_guessed(members: tuple[str, ...]) -> None:
    """Neither the members nor the names say which is which."""
    source = _tree({"left": members, "right": members})
    target = _tree({"trk1": members, "trk2": members})
    assert mesh.pair_lags(source.model_dump()["lags"], target.model_dump()["lags"]) == (
        {}, {0: [0, 1], 1: [0, 1]},
    )
    lags, variances = _compared(source, target)
    for diffs in lags["drift"].values():
        assert diffs["members"]["target"] == "one of trk1, trk2: the output does not tell them apart"
    assert "lags[].members" in _wrong(variances)


@pytest.mark.parametrize("members", [(), A], ids=["no members", "the same members"])
def test_two_such_lags_are_told_apart_by_their_numbers(members: tuple[str, ...]) -> None:
    """A name of the same number is the same LAG, and the one left is
    the other; an output that says otherwise is a difference."""
    source, target = _tree({"ae0": members, "ae1": members}), _tree({"trk1": members, "trk2": members})
    lags, _ = _compared(source, target, RENAMED)
    assert lags["renamed"] == {"ae0": "trk2", "ae1": "trk1"}
    assert "lag_differences" not in lags
    lags, variances = _compared(source, target, {"ae0": "trk1", "ae1": "trk2"})
    assert len(lags["lag_differences"]) == 2
    assert recon.LAG_DIFFERENCES in _wrong(variances)


def test_two_lags_in_one_is_a_difference() -> None:
    """As many LAGs or not, and whatever the pair's expectation says."""
    lags, variances = _compared(
        _tree({"UPLINK": A, "trk1": B}), _tree({"trk1": A + B}),
    )
    assert lags["lag_differences"] == ["trk1 has the members of UPLINK and trk1"]
    assert recon.LAG_DIFFERENCES in _wrong(variances)


def test_the_output_says_another_name_than_the_members_do() -> None:
    lags, variances = _compared(
        SOURCE, _tree({"trk1": B, "trk2": A}, {10: ["trk2"], 20: ["trk1"]}), {"ae0": "trk3"},
    )
    assert lags["lag_differences"] == ["ae0 is trk2 by its members, and the output says it is trk3"]
    assert recon.LAG_DIFFERENCES in _wrong(variances)


def test_what_an_output_says_of_its_names_is_read() -> None:
    """Both sentences the AOS-S renderer writes, from the renderer: a
    name with a space in it, and a number AOS-S does not have."""
    text = get_codec("aruba_aoss").render(_tree(
        {"ae0": A, "ae1": B, "lag 256": ("5", "6")}, {10: ["ae0", "lag 256"]},
    ))
    said = mesh.lag_names_said(text)
    assert set(said) == {"ae0", "lag 256"}
    parsed = {lag.name: tuple(lag.members) for lag in get_codec("aruba_aoss").parse(text).lags}
    assert parsed[said["ae0"]] == A and parsed[said["lag 256"]] == ("5", "6")
