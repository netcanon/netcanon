"""Pin that the cross-mesh audit records the source's MAC-VRFs that no VLAN
is called after, and that the reconciler reads the target's matrix for the
route distinguisher and route targets of one, and of nothing else.

EOS states the three under ``vlan <id>``.  A Junos MAC-VRF can have any name
and hold several VLANs, so for one no VLAN is called after its renderer
writes none of them, under a ``review:`` line, and its matrix declares
``/routing-instances/instance/mac-vrf-of-no-vlan`` unsupported.  The
expectation YAML says ``good`` for the three fields, which holds for a VRF.
Each cell is made by ``process_cell`` itself, from a tree built here.

What the audit cannot see is the ``review:`` line; that it is in the output
whenever the three are left out is held in
``tests/unit/migration/codecs/arista_eos/test_a_mac_vrf_of_no_vlan.py``.
"""

from __future__ import annotations

import copy
import importlib.util
import sys
from pathlib import Path

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalRoutingInstance,
    CanonicalVlan,
)
from netcanon.migration.codecs.registry import get_codec

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, _REPO_ROOT / rel)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


run_full_mesh = _load("run_full_mesh_mac_vrfs", "tools/run_full_mesh.py")
recon = _load("run_phase4_reconciliation_mac_vrfs", "tools/run_phase4_reconciliation.py")

# Any committed fixture: the source below reads none of it.
_FIXTURE = _REPO_ROOT / "tests" / "fixtures" / "synthetic" / "aruba_aoscx" / "kitchen_sink.cfg"

_FIELDS = ("route_distinguisher", "rt_imports", "rt_exports")
_EXPECT_GOOD = {
    "per_field_expectation": {
        f"routing_instances[].{field}": {"disposition": "good"} for field in _FIELDS
    },
}


def _instance(name: str, kind: str) -> CanonicalRoutingInstance:
    return CanonicalRoutingInstance(
        name=name, instance_type=kind, route_distinguisher="65000:1",
        rt_imports=["65000:2"], rt_exports=["65000:3"],
    )


def _tree() -> CanonicalIntent:
    """A MAC-VRF no VLAN is called after, with a routed port in it (which
    is why EOS declares a VRF of its name), and a VRF."""
    return CanonicalIntent(
        interfaces=[CanonicalInterface(
            name="Ethernet1", vrf="L2",
            ipv4_addresses=[CanonicalIPv4Address(ip="10.0.0.1", prefix_length=24)],
        )],
        vlans=[CanonicalVlan(id=20, name="V20")],
        routing_instances=[_instance("L2", "mac-vrf"), _instance("L3", "vrf")],
    )


class _Built(type(get_codec("arista_eos"))):
    """EOS that hands over a tree built here, whatever the text."""

    tree = _tree()

    def parse(self, raw: str) -> CanonicalIntent:
        return copy.deepcopy(self.tree)


def _cell(tree: CanonicalIntent | None = None, target: str = "arista_eos") -> dict:
    source = _Built()
    source.tree = tree or _tree()
    cell = run_full_mesh.process_cell(
        fixture_path=_FIXTURE,
        source_codec=source,
        source_codec_name="arista_eos",
        target_codec=get_codec(target),
        target_codec_name=target,
        fixture_kind="synthetic",
    )
    assert cell["roundtrip_parse_status"] == "ok", cell.get("error")
    return cell


def _fields(cell: dict) -> dict[str, dict]:
    found = recon.reconcile_cell(cell, _EXPECT_GOOD)["field_variances"]
    return {field: found[f"routing_instances[].{field}"] for field in _FIELDS}


def _also_lost_by(cell: dict, name: str, value: object = None) -> dict:
    """*cell* with the three fields of the record *name* drifted too, to
    *value* (``None``: to nothing)."""
    cell = copy.deepcopy(cell)
    drift = cell["field_disposition"]["routing_instances"]["drift"]
    drift[f"routing_instances[9] {{'name': '{name}'}}"] = {
        field: {"source": ["65000:9"], "target": value or []} for field in _FIELDS
    }
    return cell


def test_the_cell_lists_the_mac_vrf_and_not_the_vrf() -> None:
    assert _cell()["mac_vrfs_of_no_vlan"] == ["L2"]


def test_a_mac_vrf_a_vlan_is_called_after_is_not_listed() -> None:
    tree = _tree()
    tree.vlans = [CanonicalVlan(id=20, name="L2")]
    assert "mac_vrfs_of_no_vlan" not in _cell(tree)


def test_a_mac_vrf_that_states_none_of_the_three_is_not_listed() -> None:
    tree = _tree()
    tree.routing_instances[0] = CanonicalRoutingInstance(name="L2", instance_type="mac-vrf")
    assert "mac_vrfs_of_no_vlan" not in _cell(tree)


def test_the_loss_of_the_mac_vrf_alone_is_expected() -> None:
    for field, found in _fields(_cell()).items():
        assert found["variance"] == recon.VAR_EXPECTED_UNSUPPORTED, field
        assert found["severity"] == "ok", field
        assert found["drift_detail"]["reclassified_from"] == recon.VAR_CODEC_BUG
        assert "mac-vrf-of-no-vlan" in found["drift_detail"]["reclassified_reason"]
        (key,) = found["drift_detail"]["per_record"]
        assert "'L2'" in key, field


def test_the_loss_of_a_vrf_is_a_codec_bug() -> None:
    cell = _cell()
    drift = cell["field_disposition"]["routing_instances"]["drift"]
    (key,) = drift
    drift[key.replace("'L2'", "'L3'")] = drift.pop(key)
    assert {f["variance"] for f in _fields(cell).values()} == {recon.VAR_CODEC_BUG}


def test_the_loss_of_both_is_a_codec_bug() -> None:
    cell = _also_lost_by(_cell(), "L3")
    assert {f["variance"] for f in _fields(cell).values()} == {recon.VAR_CODEC_BUG}


def test_a_value_the_target_changed_is_a_codec_bug() -> None:
    cell = _cell()
    (record,) = cell["field_disposition"]["routing_instances"]["drift"].values()
    for field in _FIELDS:
        record[field] = {"source": ["65000:1"], "target": ["65000:7"]}
    assert {f["variance"] for f in _fields(cell).values()} == {recon.VAR_CODEC_BUG}


def test_without_the_cells_list_it_is_a_codec_bug() -> None:
    cell = _cell()
    del cell["mac_vrfs_of_no_vlan"]
    assert {f["variance"] for f in _fields(cell).values()} == {recon.VAR_CODEC_BUG}


@pytest.mark.parametrize("declared", [None, "lossy"])
def test_onto_a_target_that_does_not_declare_it_unsupported_it_is_a_codec_bug(
    monkeypatch: pytest.MonkeyPatch, declared: str | None,
) -> None:
    """A target that calls the path lossy writes the MAC-VRF as a VRF."""
    real = recon._target_path_declaration
    monkeypatch.setattr(
        recon, "_target_path_declaration",
        lambda target, path: declared if path == recon._MAC_VRF_OF_NO_VLAN else real(target, path),
    )
    assert {f["variance"] for f in _fields(_cell()).values()} == {recon.VAR_CODEC_BUG}


def test_another_field_of_the_same_record_is_not_let_by() -> None:
    cell = _cell()
    (record,) = cell["field_disposition"]["routing_instances"]["drift"].values()
    record["l3_vni"] = {"source": 50010, "target": None}
    expect = {"per_field_expectation": {"routing_instances[].l3_vni": {"disposition": "good"}}}
    found = recon.reconcile_cell(cell, expect)["field_variances"]["routing_instances[].l3_vni"]
    assert found["variance"] == recon.VAR_CODEC_BUG
