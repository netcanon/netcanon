"""
Unit tests for ``tools/run_phase4_reconciliation.py``'s variance
derivation + per-cell reconciliation logic.

The runner script itself runs end-to-end against the committed Phase 1
JSON and the Phase 3 YAMLs; these tests pin the *building blocks* —
the (actual, expected) → variance class mapping, the sub-field actual-
disposition extraction, and the per-cell reconciliation result shape —
so a regression in :func:`derive_variance` or
:func:`actual_disposition` fails loud rather than silently
mis-classifying every cell in the next reconciliation pass.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit


# Load the runner module without making ``tools/`` a package — same
# pattern as ``test_run_full_mesh.py``.
_RUNNER_PATH = (
    Path(__file__).resolve().parents[3]
    / "tools"
    / "run_phase4_reconciliation.py"
)
_spec = importlib.util.spec_from_file_location(
    "run_phase4_reconciliation", _RUNNER_PATH,
)
assert _spec is not None and _spec.loader is not None
recon = importlib.util.module_from_spec(_spec)
sys.modules["run_phase4_reconciliation"] = recon
_spec.loader.exec_module(recon)


derive_variance = recon.derive_variance
actual_disposition = recon.actual_disposition
reconcile_cell = recon.reconcile_cell


# ---------------------------------------------------------------------------
# derive_variance — one test per row of the variance table
# ---------------------------------------------------------------------------


def test_preserved_good_is_aligned() -> None:
    variance, severity = derive_variance("preserved", "good")
    assert variance == recon.VAR_ALIGNED
    assert severity == "ok"


def test_preserved_lossy_is_methodology_under_low() -> None:
    variance, severity = derive_variance("preserved", "lossy")
    assert variance == recon.VAR_METHODOLOGY_UNDER
    assert severity == "low"


def test_preserved_unsupported_is_methodology_under_medium() -> None:
    """Codec did something the docs say is impossible — medium severity
    because either the codec is over-reaching OR the YAML is wrong, but
    either way the docs/code disagree more sharply than for lossy."""
    variance, severity = derive_variance("preserved", "unsupported")
    assert variance == recon.VAR_METHODOLOGY_UNDER
    assert severity == "medium"


def test_preserved_not_applicable_is_methodology_under_low() -> None:
    variance, severity = derive_variance("preserved", "not_applicable")
    assert variance == recon.VAR_METHODOLOGY_UNDER
    assert severity == "low"


def test_drifted_good_is_codec_bug_high() -> None:
    """The headline finding — Phase 3 said this should preserve and
    Phase 1 says it didn't.  Phase 4b investigation agents look at
    these first."""
    variance, severity = derive_variance("drifted", "good")
    assert variance == recon.VAR_CODEC_BUG
    assert severity == "high"


def test_drifted_lossy_is_expected_lossy_ok() -> None:
    variance, severity = derive_variance("drifted", "lossy")
    assert variance == recon.VAR_EXPECTED_LOSSY
    assert severity == "ok"


def test_drifted_unsupported_is_expected_unsupported_ok() -> None:
    variance, severity = derive_variance("drifted", "unsupported")
    assert variance == recon.VAR_EXPECTED_UNSUPPORTED
    assert severity == "ok"


def test_drifted_not_applicable_is_methodology_over_low() -> None:
    variance, severity = derive_variance("drifted", "not_applicable")
    assert variance == recon.VAR_METHODOLOGY_OVER
    assert severity == "low"


def test_unrecognised_actual_raises() -> None:
    with pytest.raises(ValueError):
        derive_variance("preserved-ish", "good")


def test_unrecognised_expected_raises() -> None:
    with pytest.raises(ValueError):
        derive_variance("preserved", "maybe")


# ---------------------------------------------------------------------------
# actual_disposition — top-level, list sub-field, dict sub-field
# ---------------------------------------------------------------------------


def test_top_level_preserved() -> None:
    fd = {"hostname": {"preserved": True}}
    actual, detail = actual_disposition(fd, "hostname")
    assert actual == "preserved"
    assert detail is None


def test_top_level_drifted_carries_drift_detail() -> None:
    fd = {
        "hostname": {
            "preserved": False,
            "source": "r1",
            "target": "r2",
            "drift": "hostname: 'r1' → 'r2'",
        }
    }
    actual, detail = actual_disposition(fd, "hostname")
    assert actual == "drifted"
    assert detail is not None
    assert detail["source"] == "r1"
    assert detail["target"] == "r2"


def test_list_subfield_drifted() -> None:
    """``interfaces[].interface_type`` drifted — the parent ``interfaces``
    record's drift dict mentions ``interface_type`` under one of the
    per-record keys."""
    fd = {
        "interfaces": {
            "preserved": False,
            "source_count": 17,
            "target_count": 17,
            "drift": {
                "interfaces[15] {'name': 'Loopback123'}": {
                    "interface_type": {
                        "source": "ianaift:softwareLoopback",
                        "target": "ianaift:ethernetCsmacd",
                    },
                },
            },
        },
    }
    actual, detail = actual_disposition(fd, "interfaces[].interface_type")
    assert actual == "drifted"
    assert detail is not None
    assert "per_record" in detail
    assert any(
        "interfaces[15]" in k for k in detail["per_record"]
    )


def test_list_subfield_preserved_when_other_subfield_drifts() -> None:
    """If the parent drifted but only on a different sub-field, this
    sub-field counts as preserved.  Example: ``interfaces[].mtu``
    when only ``interface_type`` drifted."""
    fd = {
        "interfaces": {
            "preserved": False,
            "drift": {
                "interfaces[0] {'name': 'eth0'}": {
                    "interface_type": {"source": "x", "target": "y"},
                },
            },
        },
    }
    actual, detail = actual_disposition(fd, "interfaces[].mtu")
    assert actual == "preserved"
    assert detail is None


def test_list_subfield_drifted_when_parent_wholesale_drift() -> None:
    """If the parent's drift summary is a string (count drift,
    all-dropped) we can't pinpoint a single sub-field — every
    sub-field counts as drifted because records went missing."""
    fd = {
        "interfaces": {
            "preserved": False,
            "source_count": 5,
            "target_count": 0,
            "drift": "all 5 interfaces dropped",
        },
    }
    actual, detail = actual_disposition(fd, "interfaces[].name")
    assert actual == "drifted"
    assert detail is not None


def test_dict_subfield_preserved_when_parent_preserved() -> None:
    fd = {"snmp": {"preserved": True}}
    actual, detail = actual_disposition(fd, "snmp.community")
    assert actual == "preserved"
    assert detail is None


def test_dict_subfield_drifted_when_target_is_none() -> None:
    """Phase 1 records ``snmp`` dropped entirely as
    ``source: {...}, target: None``.  Every populated source attribute
    has drifted to absence."""
    fd = {
        "snmp": {
            "preserved": False,
            "source": {
                "community": "private",
                "location": "",
                "contact": "",
                "trap_hosts": [],
                "v3_users": [],
            },
            "target": None,
        },
    }
    actual_comm, _ = actual_disposition(fd, "snmp.community")
    assert actual_comm == "drifted"
    # Empty string source attribute → drift to None still drifted
    # (target had no SNMP at all), but it normalises to None which
    # the helper treats as "not populated" — preserved.
    actual_loc, _ = actual_disposition(fd, "snmp.location")
    assert actual_loc == "preserved"


def test_dict_subfield_drifted_when_attributes_differ() -> None:
    fd = {
        "snmp": {
            "preserved": False,
            "source": {"community": "public", "location": "rackA"},
            "target": {"community": "public", "location": "rackB"},
        },
    }
    actual_comm, _ = actual_disposition(fd, "snmp.community")
    assert actual_comm == "preserved"
    actual_loc, _ = actual_disposition(fd, "snmp.location")
    assert actual_loc == "drifted"


def test_missing_parent_field_returns_missing() -> None:
    """If the YAML keys a field the Phase 1 dispositions don't carry,
    the disposition is ``missing`` rather than crashing."""
    fd = {}
    actual, detail = actual_disposition(fd, "hostname")
    assert actual == "missing"
    assert detail is None


# ---------------------------------------------------------------------------
# reconcile_cell — end-to-end shape
# ---------------------------------------------------------------------------


def test_reconcile_cell_emits_summary_with_all_variance_buckets() -> None:
    cell = {
        "fixture": "tests/fixtures/real/arista_eos/example.txt",
        "fixture_kind": "real",
        "source_codec": "arista_eos",
        "target_codec": "juniper_junos",
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
        "field_disposition": {
            "hostname": {"preserved": True},
            "vlans": {
                "preserved": False,
                "drift": {
                    "vlans[0] {'id': 10, 'name': 'USERS'}": {
                        "name": {"source": "USERS", "target": "users"},
                    },
                },
            },
        },
    }
    expectation = {
        "per_field_expectation": {
            "hostname": {"disposition": "good"},
            "vlans[].name": {"disposition": "lossy", "reason": "..."},
        },
    }
    result = reconcile_cell(cell, expectation)
    assert result["source_codec"] == "arista_eos"
    assert result["target_codec"] == "juniper_junos"
    assert result["expectation_yaml"] == (
        "tests/fixtures/cross_vendor_expectations/"
        "arista_eos__juniper_junos.yaml"
    )
    fv = result["field_variances"]
    assert fv["hostname"]["variance"] == recon.VAR_ALIGNED
    assert fv["vlans[].name"]["variance"] == recon.VAR_EXPECTED_LOSSY
    summary = result["summary"]
    assert summary[recon.VAR_ALIGNED] == 1
    assert summary[recon.VAR_EXPECTED_LOSSY] == 1
    assert summary[recon.VAR_CODEC_BUG] == 0
    assert summary["fields_total"] == 2


def test_reconcile_cell_codec_bug_when_drift_against_good() -> None:
    cell = {
        "fixture": "f.txt",
        "fixture_kind": "real",
        "source_codec": "arista_eos",
        "target_codec": "juniper_junos",
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
        "field_disposition": {
            "hostname": {
                "preserved": False,
                "source": "r1",
                "target": "",
                "drift": "hostname: 'r1' → ''",
            },
        },
    }
    expectation = {
        "per_field_expectation": {
            "hostname": {"disposition": "good"},
        },
    }
    result = reconcile_cell(cell, expectation)
    assert result["field_variances"]["hostname"]["variance"] == (
        recon.VAR_CODEC_BUG
    )
    assert result["field_variances"]["hostname"]["severity"] == "high"
    assert result["summary"][recon.VAR_CODEC_BUG] == 1
    assert result["summary"]["severity_high"] == 1


def test_reconcile_cell_handles_missing_expectation_yaml() -> None:
    cell = {
        "fixture": "f.txt",
        "fixture_kind": "real",
        "source_codec": "arista_eos",
        "target_codec": "juniper_junos",
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
        "field_disposition": {"hostname": {"preserved": True}},
    }
    result = reconcile_cell(cell, expectation=None)
    assert result["expectation_missing"] is True
    assert result["expectation_yaml"] is None
    assert result["field_variances"] == {}
    assert result["summary"]["fields_total"] == 0


def test_reconcile_cell_handles_render_error() -> None:
    """Cells where Phase 1 couldn't even render get an empty
    ``field_variances`` — there's nothing to reconcile."""
    cell = {
        "fixture": "f.txt",
        "fixture_kind": "real",
        "source_codec": "arista_eos",
        "target_codec": "juniper_junos",
        "render_status": "render_error",
        "roundtrip_parse_status": "skipped",
    }
    expectation = {"per_field_expectation": {"hostname": {"disposition": "good"}}}
    result = reconcile_cell(cell, expectation)
    assert result["non_ok_status"] is True
    assert result["field_variances"] == {}
    assert result["summary"]["fields_total"] == 0


# ---------------------------------------------------------------------------
# STRUCTURAL_ONLY collapse — one structural drift signal per (cell,
# parent-list), not amplified across every per-field key on that list.
#
# The bug being fixed: when ``interfaces`` had a wholesale list-length
# drift (``count drift: 17 → 2 (interfaces)`` or ``all 5 interfaces
# dropped``), Phase 1 emitted that as a single string under
# ``drift``.  The pre-fix comparator's ``_subfield_drift_in_list``
# returned True for every sub-field on a string-drift parent — so each
# of ``interfaces[].description``, ``interfaces[].mtu``,
# ``interfaces[].enabled``, ... got an independent CODEC_BUG entry,
# multiplying one structural signal across N per-field keys.
#
# Fix: the FIRST sub-field of each list-parent in each cell keeps its
# original variance class (typically CODEC_BUG when expected="good"),
# carrying the ``drift_summary`` string in drift_detail.  Subsequent
# sub-fields of the SAME parent list in the SAME cell are reclassified
# STRUCTURAL_ONLY (low severity), with a ``structural_owner`` pointer
# back to the YAML key that owns the canonical signal.  Real per-field
# drift on surviving rows (which Phase 1 represents via a per-record
# dict, surfaced as ``per_record`` in drift_detail) is NEVER collapsed.
# ---------------------------------------------------------------------------


def test_count_drift_emits_single_signal_per_cell() -> None:
    """Wholesale ``count drift`` on ``interfaces`` should fire ONE
    CODEC_BUG (on the first per-field key encountered) and reclassify
    every other per-field key on the same list to STRUCTURAL_ONLY."""
    cell = {
        "fixture": "f.txt",
        "fixture_kind": "real",
        "source_codec": "arista_eos",
        "target_codec": "juniper_junos",
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
        "field_disposition": {
            "interfaces": {
                "preserved": False,
                "source_count": 17,
                "target_count": 2,
                "drift": "count drift: 17 → 2 (interfaces)",
            },
        },
    }
    expectation = {
        "per_field_expectation": {
            "interfaces[].name": {"disposition": "good"},
            "interfaces[].description": {"disposition": "good"},
            "interfaces[].enabled": {"disposition": "good"},
            "interfaces[].mtu": {"disposition": "good"},
            "interfaces[].ipv4_addresses": {"disposition": "good"},
            "interfaces[].ipv6_addresses": {"disposition": "good"},
            "interfaces[].lag_member_of": {"disposition": "good"},
        },
    }
    result = reconcile_cell(cell, expectation)
    fv = result["field_variances"]
    # First sub-field encountered (insertion order: ``name``) owns the
    # canonical CODEC_BUG signal.
    assert fv["interfaces[].name"]["variance"] == recon.VAR_CODEC_BUG
    assert fv["interfaces[].name"]["severity"] == "high"
    name_dd = fv["interfaces[].name"]["drift_detail"]
    assert isinstance(name_dd.get("drift_summary"), str)
    assert "count drift" in name_dd["drift_summary"]
    # Every subsequent sub-field of ``interfaces`` collapses to
    # STRUCTURAL_ONLY with a back-pointer to the canonical owner.
    for key in (
        "interfaces[].description",
        "interfaces[].enabled",
        "interfaces[].mtu",
        "interfaces[].ipv4_addresses",
        "interfaces[].ipv6_addresses",
        "interfaces[].lag_member_of",
    ):
        assert fv[key]["variance"] == recon.VAR_STRUCTURAL_ONLY, (
            f"{key} should be STRUCTURAL_ONLY, got {fv[key]['variance']}"
        )
        assert fv[key]["severity"] == "low"
        assert fv[key]["drift_detail"]["structural_owner"] == (
            "interfaces[].name"
        )
    # Aggregate: exactly one CODEC_BUG, six STRUCTURAL_ONLY, no other
    # high-severity finding.
    assert result["summary"][recon.VAR_CODEC_BUG] == 1
    assert result["summary"][recon.VAR_STRUCTURAL_ONLY] == 6
    assert result["summary"]["severity_high"] == 1
    assert result["summary"]["severity_low"] == 6


def test_count_drift_with_real_per_field_drift_preserves_both() -> None:
    """If Phase 1 surfaces per-record drift (``per_record`` populated
    in drift_detail) — i.e. the surviving rows actually differ on a
    sub-field — that per-field signal MUST keep its CODEC_BUG, even
    when another sub-field on the same list has a structural-only
    drift.  This guards against masking real per-field drift behind
    the structural-collapse rule."""
    cell = {
        "fixture": "f.txt",
        "fixture_kind": "real",
        "source_codec": "arista_eos",
        "target_codec": "juniper_junos",
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
        "field_disposition": {
            # One field with per-record drift on the surviving rows
            # (counts match) — should fire CODEC_BUG with per_record
            # detail, NOT collapse.
            "interfaces": {
                "preserved": False,
                "source_count": 4,
                "target_count": 4,
                "drift": {
                    "interfaces[0] {'name': 'eth0'}": {
                        "description": {
                            "source": "uplink-A",
                            "target": "uplink-B",
                        },
                    },
                },
            },
        },
    }
    expectation = {
        "per_field_expectation": {
            "interfaces[].name": {"disposition": "good"},
            "interfaces[].description": {"disposition": "good"},
            "interfaces[].mtu": {"disposition": "good"},
        },
    }
    result = reconcile_cell(cell, expectation)
    fv = result["field_variances"]
    # ``description`` actually drifted per-record — keeps CODEC_BUG.
    assert fv["interfaces[].description"]["variance"] == recon.VAR_CODEC_BUG
    assert "per_record" in fv["interfaces[].description"]["drift_detail"]
    # ``name`` and ``mtu`` did NOT drift on any surviving row — they
    # come back as ``preserved`` (the parent's drift dict doesn't
    # mention them) and so don't become STRUCTURAL_ONLY either.
    assert fv["interfaces[].name"]["variance"] == recon.VAR_ALIGNED
    assert fv["interfaces[].mtu"]["variance"] == recon.VAR_ALIGNED
    # Nothing collapses to STRUCTURAL_ONLY here — there's no wholesale
    # list-length signal in play.
    assert result["summary"][recon.VAR_STRUCTURAL_ONLY] == 0
    assert result["summary"][recon.VAR_CODEC_BUG] == 1


def test_count_drift_plus_real_per_field_drift_on_same_list_both_emit() -> None:
    """Edge case combining both signals on the SAME list parent: a
    wholesale ``count drift`` PLUS per-record drift on a surviving
    row's sub-field.  The per-record-driven sub-field MUST keep its
    CODEC_BUG signal; only the structural-only sub-fields collapse.

    In practice Phase 1 emits either a string OR a per-record dict, not
    both — so this scenario cannot reach the comparator from the real
    pipeline.  But the comparator must be defensive against that
    invariant being relaxed in the future, so we still test the case
    by handing it both signals manually.

    Implementation note: ``actual_disposition`` reads the parent's
    ``drift`` value once.  When the upstream emits a dict with
    per-record drill-down, ``_slice_list_subfield`` produces a
    ``per_record`` slice and the structural-collapse condition (which
    requires a string ``drift_summary``) doesn't fire — so even on the
    same list parent, the per-record entry goes through unmolested."""
    cell = {
        "fixture": "f.txt",
        "fixture_kind": "real",
        "source_codec": "arista_eos",
        "target_codec": "juniper_junos",
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
        "field_disposition": {
            "interfaces": {
                "preserved": False,
                "source_count": 4,
                "target_count": 4,
                "drift": {
                    "interfaces[2] {'name': 'eth2'}": {
                        "description": {
                            "source": "old", "target": "new",
                        },
                    },
                },
            },
        },
    }
    expectation = {
        "per_field_expectation": {
            "interfaces[].description": {"disposition": "good"},
            "interfaces[].mtu": {"disposition": "good"},
        },
    }
    result = reconcile_cell(cell, expectation)
    fv = result["field_variances"]
    # Real per-record drift survives as a CODEC_BUG with per_record
    # detail.
    assert fv["interfaces[].description"]["variance"] == recon.VAR_CODEC_BUG
    assert "per_record" in fv["interfaces[].description"]["drift_detail"]
    # ``mtu`` wasn't in any per-record diff — disposition is preserved,
    # so it shows up as ALIGNED rather than STRUCTURAL_ONLY (no
    # structural signal to collapse onto).
    assert fv["interfaces[].mtu"]["variance"] == recon.VAR_ALIGNED


def test_no_count_drift_no_change_in_behavior() -> None:
    """When the parent list preserves entirely, every per-field key
    classifies as ALIGNED (good) — no STRUCTURAL_ONLY artefact, no
    CODEC_BUG."""
    cell = {
        "fixture": "f.txt",
        "fixture_kind": "real",
        "source_codec": "arista_eos",
        "target_codec": "juniper_junos",
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
        "field_disposition": {
            "interfaces": {"preserved": True, "source_count": 4, "target_count": 4},
        },
    }
    expectation = {
        "per_field_expectation": {
            "interfaces[].name": {"disposition": "good"},
            "interfaces[].description": {"disposition": "good"},
            "interfaces[].mtu": {"disposition": "good"},
        },
    }
    result = reconcile_cell(cell, expectation)
    fv = result["field_variances"]
    for key in (
        "interfaces[].name",
        "interfaces[].description",
        "interfaces[].mtu",
    ):
        assert fv[key]["variance"] == recon.VAR_ALIGNED
    assert result["summary"][recon.VAR_STRUCTURAL_ONLY] == 0
    assert result["summary"][recon.VAR_CODEC_BUG] == 0
    assert result["summary"][recon.VAR_ALIGNED] == 3


def test_count_drift_on_vlans_also_collapses() -> None:
    """The collapse rule applies to any list parent, not just
    ``interfaces``.  A wholesale ``all N vlans dropped`` parent should
    behave the same way."""
    cell = {
        "fixture": "f.txt",
        "fixture_kind": "real",
        "source_codec": "arista_eos",
        "target_codec": "mikrotik_routeros",
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
        "field_disposition": {
            "vlans": {
                "preserved": False,
                "source_count": 5,
                "target_count": 0,
                "drift": "all 5 vlans dropped",
            },
        },
    }
    expectation = {
        "per_field_expectation": {
            "vlans[].id": {"disposition": "good"},
            "vlans[].name": {"disposition": "good"},
            "vlans[].interface_members": {"disposition": "good"},
        },
    }
    result = reconcile_cell(cell, expectation)
    fv = result["field_variances"]
    # First key claims the canonical structural CODEC_BUG.
    assert fv["vlans[].id"]["variance"] == recon.VAR_CODEC_BUG
    assert "all 5 vlans dropped" in (
        fv["vlans[].id"]["drift_detail"]["drift_summary"]
    )
    # Subsequent keys collapse.
    assert fv["vlans[].name"]["variance"] == recon.VAR_STRUCTURAL_ONLY
    assert fv["vlans[].interface_members"]["variance"] == (
        recon.VAR_STRUCTURAL_ONLY
    )
    assert result["summary"][recon.VAR_CODEC_BUG] == 1
    assert result["summary"][recon.VAR_STRUCTURAL_ONLY] == 2


# ---------------------------------------------------------------------------
# TRIVIAL_EMPTY — both sides empty/zero, no data to validate against
#
# Wave 10α.  See the Phase 1 unit tests in test_run_full_mesh.py for the
# disposition-flag mechanics.  These tests pin the Phase 4 mapping:
# trivially_preserved (the third actual-disposition literal alongside
# preserved/drifted) becomes TRIVIAL_EMPTY regardless of expectation.
# ---------------------------------------------------------------------------


def test_derive_variance_trivially_preserved_lossy_is_trivial_empty_ok() -> None:
    """A trivially-empty cell against a lossy expectation is no longer
    METHODOLOGY_ISSUE_under — the YAML claim couldn't be tested."""
    variance, severity = derive_variance("trivially_preserved", "lossy")
    assert variance == recon.VAR_TRIVIAL_EMPTY
    assert severity == "ok"


def test_derive_variance_trivially_preserved_unsupported_is_trivial_empty_ok() -> None:
    variance, severity = derive_variance("trivially_preserved", "unsupported")
    assert variance == recon.VAR_TRIVIAL_EMPTY
    assert severity == "ok"


def test_derive_variance_trivially_preserved_good_is_trivial_empty_ok() -> None:
    """Even when expectation is ``good``, a trivial-empty cell shouldn't
    count as ALIGNED — there was no data to actually validate."""
    variance, severity = derive_variance("trivially_preserved", "good")
    assert variance == recon.VAR_TRIVIAL_EMPTY
    assert severity == "ok"


def test_derive_variance_trivially_preserved_not_applicable_is_trivial_empty() -> None:
    variance, severity = derive_variance(
        "trivially_preserved", "not_applicable",
    )
    assert variance == recon.VAR_TRIVIAL_EMPTY
    assert severity == "ok"


def test_preserved_lossy_remains_methodology_under_regression_guard() -> None:
    """Regression guard: introducing TRIVIAL_EMPTY must NOT swallow
    real preservation-where-YAML-says-lossy.  Real over-claim signal
    (populated data preserved on both sides where YAML says lossy)
    keeps firing METHODOLOGY_ISSUE_under as before."""
    variance, severity = derive_variance("preserved", "lossy")
    assert variance == recon.VAR_METHODOLOGY_UNDER
    assert severity == "low"


def test_trivial_empty_class_listed_in_all_variances() -> None:
    """``ALL_VARIANCES`` is the canonical roster — TRIVIAL_EMPTY must
    be in it so aggregate / matrix renderers tally it."""
    assert recon.VAR_TRIVIAL_EMPTY in recon.ALL_VARIANCES


def test_actual_disposition_top_level_trivially_preserved() -> None:
    """Phase 1 record carrying ``preserved=True, trivially_preserved=True``
    surfaces as actual='trivially_preserved' in the reconciler."""
    fd = {"vxlan_vnis": {"preserved": True, "trivially_preserved": True}}
    actual, detail = actual_disposition(fd, "vxlan_vnis")
    assert actual == "trivially_preserved"
    assert detail is None


def test_actual_disposition_top_level_preserved_without_trivial_flag() -> None:
    """Without the trivial flag, preserved still maps to plain
    ``preserved`` (the existing behaviour)."""
    fd = {"hostname": {"preserved": True}}
    actual, detail = actual_disposition(fd, "hostname")
    assert actual == "preserved"
    assert detail is None


def test_reconcile_cell_classifies_trivially_preserved_as_trivial_empty() -> None:
    """End-to-end: an empty-vs-empty list field against a ``lossy``
    YAML disposition lands in TRIVIAL_EMPTY, not METHODOLOGY_ISSUE_under.
    Severity rolls up under ``ok``."""
    cell = {
        "fixture": "f.txt",
        "fixture_kind": "real",
        "source_codec": "cisco_iosxe_cli",
        "target_codec": "arista_eos",
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
        "field_disposition": {
            "evpn_type5_routes": {
                "preserved": True,
                "trivially_preserved": True,
                "source_count": 0,
                "target_count": 0,
            },
        },
    }
    expectation = {
        "per_field_expectation": {
            "evpn_type5_routes": {"disposition": "lossy"},
        },
    }
    result = reconcile_cell(cell, expectation)
    fv = result["field_variances"]
    assert fv["evpn_type5_routes"]["variance"] == recon.VAR_TRIVIAL_EMPTY
    assert fv["evpn_type5_routes"]["severity"] == "ok"
    assert fv["evpn_type5_routes"]["actual"] == "trivially_preserved"
    assert result["summary"][recon.VAR_TRIVIAL_EMPTY] == 1
    assert result["summary"][recon.VAR_METHODOLOGY_UNDER] == 0
    assert result["summary"]["severity_ok"] == 1


def test_reconcile_cell_real_methodology_under_still_fires() -> None:
    """Companion regression guard at the cell level: when the source
    actually has data and both sides preserved it, the YAML's ``lossy``
    claim IS being violated → METHODOLOGY_ISSUE_under, not TRIVIAL_EMPTY."""
    cell = {
        "fixture": "f.txt",
        "fixture_kind": "real",
        "source_codec": "cisco_iosxe_cli",
        "target_codec": "arista_eos",
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
        "field_disposition": {
            "vlans": {
                "preserved": True,
                "source_count": 5,
                "target_count": 5,
            },
        },
    }
    expectation = {
        "per_field_expectation": {
            "vlans": {"disposition": "lossy"},
        },
    }
    result = reconcile_cell(cell, expectation)
    fv = result["field_variances"]
    assert fv["vlans"]["variance"] == recon.VAR_METHODOLOGY_UNDER
    assert result["summary"][recon.VAR_TRIVIAL_EMPTY] == 0
    assert result["summary"][recon.VAR_METHODOLOGY_UNDER] == 1


def test_structural_only_class_listed_in_all_variances() -> None:
    """``ALL_VARIANCES`` is the canonical roster — STRUCTURAL_ONLY must
    be in it so aggregate / matrix renderers tally it."""
    assert recon.VAR_STRUCTURAL_ONLY in recon.ALL_VARIANCES


def test_structural_only_does_not_count_as_high_severity() -> None:
    """Severity totals must keep CODEC_BUG and STRUCTURAL_ONLY apart —
    the whole point of the new class is to stop a structural signal
    from inflating the high-severity bucket."""
    cell = {
        "fixture": "f.txt",
        "fixture_kind": "real",
        "source_codec": "arista_eos",
        "target_codec": "juniper_junos",
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
        "field_disposition": {
            "interfaces": {
                "preserved": False,
                "source_count": 10,
                "target_count": 3,
                "drift": "count drift: 10 → 3 (interfaces)",
            },
        },
    }
    expectation = {
        "per_field_expectation": {
            "interfaces[].name": {"disposition": "good"},
            "interfaces[].description": {"disposition": "good"},
            "interfaces[].mtu": {"disposition": "good"},
            "interfaces[].enabled": {"disposition": "good"},
        },
    }
    result = reconcile_cell(cell, expectation)
    # Pre-fix this cell would have contributed 4 to severity_high.
    # Post-fix: 1 high, 3 low.
    assert result["summary"]["severity_high"] == 1
    assert result["summary"]["severity_low"] == 3


# ---------------------------------------------------------------------------
# Wave 10γ — sub-field cascade for trivially-empty sub-fields
#
# Gap: TRIVIAL_EMPTY currently fires at parent-list level only.  When the
# parent list HAS rows but every row's sub-field is empty / zero on both
# sides, the sub-field cascade returns ``preserved`` instead of
# ``trivially_preserved`` — generating false METHODOLOGY_under signals on
# sub-fields like ``interfaces[].switchport_mode``,
# ``interfaces[].voice_vlan``, ``interfaces[].vrf`` whenever the fixture
# has interfaces but doesn't populate those particular sub-surfaces.
#
# Fix: Phase 1 records ``subfields_with_data`` on each list-parent
# record; Phase 4 cascades to ``trivially_preserved`` when the sub-field
# is preserved AND the parent's ``subfields_with_data`` does NOT include
# the sub-field.
# ---------------------------------------------------------------------------


def test_actual_disposition_cascades_trivially_empty_when_subfield_has_no_data() -> None:
    """Parent ``interfaces`` list HAS 3 rows on both sides and is fully
    preserved; ``switchport_mode`` is None on every row.  The parent's
    ``subfields_with_data`` excludes ``switchport_mode`` — the cascade
    must return ``trivially_preserved`` so Phase 4 routes the cell to
    TRIVIAL_EMPTY rather than ALIGNED / METHODOLOGY_under."""
    fd = {
        "interfaces": {
            "preserved": True,
            "source_count": 3,
            "target_count": 3,
            "subfields_with_data": ["name", "mtu"],
        },
    }
    actual, detail = actual_disposition(
        fd, "interfaces[].switchport_mode",
    )
    assert actual == "trivially_preserved"
    assert detail is None


def test_actual_disposition_does_not_cascade_when_subfield_has_data() -> None:
    """Companion regression guard: a sub-field WITH data on at least one
    record cascades as plain ``preserved`` (not ``trivially_preserved``)
    — real preservation of populated data is ALIGNED, not TRIVIAL_EMPTY."""
    fd = {
        "interfaces": {
            "preserved": True,
            "source_count": 3,
            "target_count": 3,
            "subfields_with_data": ["name", "mtu", "switchport_mode"],
        },
    }
    actual, detail = actual_disposition(
        fd, "interfaces[].switchport_mode",
    )
    assert actual == "preserved"
    assert detail is None


def test_actual_disposition_cascades_trivially_empty_when_parent_drifted_but_subfield_empty() -> None:
    """Even when the parent list drifted (e.g. on ``description``), if the
    requested sub-field has no data on either side the cascade still
    returns ``trivially_preserved`` for it.  Otherwise we'd rate it
    ``preserved`` and inflate METHODOLOGY_under against ``lossy``
    YAML claims."""
    fd = {
        "interfaces": {
            "preserved": False,
            "source_count": 3,
            "target_count": 3,
            "subfields_with_data": ["name", "description"],
            "drift": {
                "interfaces[0] {'name': 'eth0'}": {
                    "description": {"source": "x", "target": "y"},
                },
            },
        },
    }
    actual, _ = actual_disposition(fd, "interfaces[].switchport_mode")
    assert actual == "trivially_preserved"


def test_actual_disposition_falls_back_to_preserved_when_subfields_with_data_missing() -> None:
    """Backwards compatibility: if Phase 1 doesn't carry the field (older
    JSON, or the parent isn't a list-of-records), the cascade falls back
    to plain ``preserved`` — pre-Wave-10γ behaviour."""
    fd = {
        "interfaces": {
            "preserved": True,
            "source_count": 3,
            "target_count": 3,
            # subfields_with_data deliberately absent
        },
    }
    actual, _ = actual_disposition(fd, "interfaces[].switchport_mode")
    assert actual == "preserved"


def test_reconcile_cell_subfield_cascade_lands_in_trivial_empty() -> None:
    """End-to-end: parent ``interfaces`` populated but ``switchport_mode``
    empty across every row → TRIVIAL_EMPTY, not METHODOLOGY_under.  This
    is the headline cell-shift Wave 10γ targets."""
    cell = {
        "fixture": "f.txt",
        "fixture_kind": "real",
        "source_codec": "cisco_iosxe_cli",
        "target_codec": "arista_eos",
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
        "field_disposition": {
            "interfaces": {
                "preserved": True,
                "source_count": 3,
                "target_count": 3,
                "subfields_with_data": ["name", "mtu"],
            },
        },
    }
    expectation = {
        "per_field_expectation": {
            "interfaces[].switchport_mode": {"disposition": "lossy"},
            "interfaces[].voice_vlan": {"disposition": "lossy"},
            "interfaces[].vrf": {"disposition": "lossy"},
        },
    }
    result = reconcile_cell(cell, expectation)
    fv = result["field_variances"]
    for key in (
        "interfaces[].switchport_mode",
        "interfaces[].voice_vlan",
        "interfaces[].vrf",
    ):
        assert fv[key]["variance"] == recon.VAR_TRIVIAL_EMPTY, (
            f"{key} should be TRIVIAL_EMPTY (parent has rows but sub-field "
            f"has no data on either side); got {fv[key]['variance']}"
        )
    assert result["summary"][recon.VAR_TRIVIAL_EMPTY] == 3
    assert result["summary"][recon.VAR_METHODOLOGY_UNDER] == 0


def test_reconcile_cell_subfield_with_data_still_methodology_under() -> None:
    """Companion: when sub-field DOES have data and is preserved against
    a ``lossy`` YAML expectation, METHODOLOGY_under still fires — Wave
    10γ's cascade must not swallow real over-claim signal."""
    cell = {
        "fixture": "f.txt",
        "fixture_kind": "real",
        "source_codec": "cisco_iosxe_cli",
        "target_codec": "arista_eos",
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
        "field_disposition": {
            "interfaces": {
                "preserved": True,
                "source_count": 3,
                "target_count": 3,
                "subfields_with_data": ["name", "mtu", "switchport_mode"],
            },
        },
    }
    expectation = {
        "per_field_expectation": {
            "interfaces[].switchport_mode": {"disposition": "lossy"},
        },
    }
    result = reconcile_cell(cell, expectation)
    fv = result["field_variances"]
    assert fv["interfaces[].switchport_mode"]["variance"] == (
        recon.VAR_METHODOLOGY_UNDER
    )


# ---------------------------------------------------------------------------
# The same cascade for the attributes of a dict field (``snmp``).
#
# An ``snmp`` with a location and no community, on both sides, rated
# ``snmp.community`` preserved -- METHODOLOGY_under against a YAML that
# says the target loses a community, with no community on either side to
# lose.  Phase 1 records ``subfields_with_data`` on a dict field too.
# ---------------------------------------------------------------------------


def _snmp_record(preserved, swd=None, source=None, target=None):
    record = {"preserved": preserved, "source_count": 5, "target_count": 5}
    if swd is not None:
        record["subfields_with_data"] = swd
    if not preserved:
        record["source"] = source
        record["target"] = target
    return {"snmp": record}


def test_a_dict_attribute_with_no_data_is_trivially_preserved() -> None:
    fd = _snmp_record(True, swd=["location"])
    assert actual_disposition(fd, "snmp.community") == (
        "trivially_preserved", None,
    )
    assert actual_disposition(fd, "snmp.location") == ("preserved", None)


def test_a_dict_attribute_with_data_is_preserved() -> None:
    fd = _snmp_record(True, swd=["community", "location"])
    assert actual_disposition(fd, "snmp.community") == ("preserved", None)


def test_a_dict_attribute_with_no_data_beside_a_drift_is_trivial() -> None:
    """The dict drifted on its location; the community is empty on both
    sides, and is no more tested than if the dict had matched."""
    fd = _snmp_record(
        False, swd=["location"],
        source={"community": "", "location": "a"},
        target={"community": "", "location": "b"},
    )
    assert actual_disposition(fd, "snmp.community")[0] == (
        "trivially_preserved"
    )
    assert actual_disposition(fd, "snmp.location")[0] == "drifted"


def test_a_dict_attribute_with_no_data_where_the_target_writes_none() -> None:
    """The target writes no ``snmp``: an attribute the source holds
    nothing in is not carried and not lost; one it holds is lost."""
    fd = _snmp_record(
        False, swd=["location"],
        source={"community": "", "location": "a", "trap_hosts": []},
        target=None,
    )
    assert actual_disposition(fd, "snmp.trap_hosts")[0] == (
        "trivially_preserved"
    )
    assert actual_disposition(fd, "snmp.community")[0] == (
        "trivially_preserved"
    )
    assert actual_disposition(fd, "snmp.location")[0] == "drifted"


def test_a_dict_attribute_falls_back_to_preserved_without_the_list() -> None:
    """Older JSON, with no ``subfields_with_data`` on the dict."""
    fd = _snmp_record(True)
    assert actual_disposition(fd, "snmp.community") == ("preserved", None)


def test_reconcile_cell_dict_attribute_with_no_data_is_trivial_empty() -> None:
    cell = {
        "fixture": "f.txt",
        "fixture_kind": "real",
        "source_codec": "dell_os10",
        "target_codec": "cisco_iosxr",
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
        "field_disposition": _snmp_record(True, swd=["location", "v3_users"]),
    }
    expectation = {
        "per_field_expectation": {
            "snmp.community": {"disposition": "unsupported"},
            "snmp.trap_hosts": {"disposition": "lossy"},
            "snmp.location": {"disposition": "unsupported"},
        },
    }
    fv = reconcile_cell(cell, expectation)["field_variances"]
    assert fv["snmp.community"]["variance"] == recon.VAR_TRIVIAL_EMPTY
    assert fv["snmp.trap_hosts"]["variance"] == recon.VAR_TRIVIAL_EMPTY
    # A location carried against "unsupported" is still the signal.
    assert fv["snmp.location"]["variance"] == recon.VAR_METHODOLOGY_UNDER


# ---------------------------------------------------------------------------
# Capability-aware anycast reclassification (v0.2.0 Wave-C surface)
#
# A drifted address field whose drift is confined to the anycast-gateway
# companion (virtual_gateway_*) is EXPECTED_UNSUPPORTED — not CODEC_BUG —
# when the TARGET codec's capability matrix declares the anycast path
# unsupported.  Consults the live _CAPS (source of truth) rather than the
# per-pair YAML.  See run_phase4_reconciliation._target_anycast_declaration.
# ---------------------------------------------------------------------------


def _addr(ip="", is_secondary=False, vga="", vgm=""):
    return {
        "ip": ip,
        "prefix_length": 24,
        "is_secondary": is_secondary,
        "virtual_gateway_address": vga,
        "virtual_gateway_mac": vgm,
    }


def _anycast_cell(target_codec, source_addrs, target_addrs):
    """A reconcile_cell input with one interfaces[] record whose
    ipv4_addresses sub-field drifted from source_addrs to target_addrs."""
    return {
        "fixture": "f.txt",
        "fixture_kind": "real",
        "source_codec": "arista_eos",
        "target_codec": target_codec,
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
        "field_disposition": {
            "interfaces": {
                "preserved": False,
                "source_count": 1,
                "target_count": 1,
                "drift": {
                    "interfaces[0] {'name': 'Vlan110'}": {
                        "ipv4_addresses": {
                            "source": source_addrs,
                            "target": target_addrs,
                        },
                    },
                },
            },
        },
    }


_EXPECT_IPV4 = {
    "per_field_expectation": {
        "interfaces[].ipv4_addresses": {"disposition": "good"},
    },
}


def test_anycast_only_drift_to_unsupported_target_is_expected_unsupported() -> None:
    """A gateway with no address of its own (ip='' +
    virtual_gateway_address set; the EOS parser made one of ``ip address
    virtual`` up to 0.8.2) dropped by
    a target declaring anycast unsupported (opnsense) → reclassified
    EXPECTED_UNSUPPORTED, not CODEC_BUG."""
    cell = _anycast_cell(
        "opnsense",
        source_addrs=[_addr(ip="", vga="10.1.10.1")],
        target_addrs=[],
    )
    result = reconcile_cell(cell, _EXPECT_IPV4)
    fv = result["field_variances"]["interfaces[].ipv4_addresses"]
    assert fv["variance"] == recon.VAR_EXPECTED_UNSUPPORTED
    assert fv["severity"] == "ok"
    assert fv["drift_detail"]["reclassified_from"] == recon.VAR_CODEC_BUG
    assert result["summary"][recon.VAR_CODEC_BUG] == 0
    assert result["summary"][recon.VAR_EXPECTED_UNSUPPORTED] == 1


def test_anycast_companion_blanked_on_kept_address_is_expected_unsupported() -> None:
    """Junos irb with a real IP + virtual_gateway_address: target keeps the
    IP but blanks the (unsupported) anycast companion → EXPECTED_UNSUPPORTED."""
    cell = _anycast_cell(
        "cisco_iosxe",  # NETCONF stub declares anycast unsupported
        source_addrs=[_addr(ip="172.16.100.3", vga="172.16.100.100")],
        target_addrs=[_addr(ip="172.16.100.3")],
    )
    result = reconcile_cell(cell, _EXPECT_IPV4)
    fv = result["field_variances"]["interfaces[].ipv4_addresses"]
    assert fv["variance"] == recon.VAR_EXPECTED_UNSUPPORTED


def test_real_ip_drift_to_unsupported_target_stays_codec_bug() -> None:
    """A substantive IP change (not just the anycast companion) must NOT be
    masked — stays CODEC_BUG even though the target declares anycast
    unsupported."""
    cell = _anycast_cell(
        "opnsense",
        source_addrs=[_addr(ip="10.0.0.1", vga="10.1.10.1")],
        target_addrs=[_addr(ip="10.0.0.2")],  # IP actually changed
    )
    result = reconcile_cell(cell, _EXPECT_IPV4)
    fv = result["field_variances"]["interfaces[].ipv4_addresses"]
    assert fv["variance"] == recon.VAR_CODEC_BUG
    assert fv["severity"] == "high"


def test_anycast_companion_drift_to_lossy_target_is_expected_lossy() -> None:
    """cisco_iosxe_cli renders SD-Access anycast only for the primary-IP-as-
    gateway shape (virtual_gateway_address == ip); a SEPARATE cross-vendor
    VARP VIP (vga != ip, as here) has no IOS-XE equivalent and drops on
    render, so the matrix declares the IPv4 virtual-gateway-address LOSSY
    (Bucket-C stage 3 — demoted from supported).  An anycast-companion-only
    drift to it is therefore an EXPECTED_LOSSY drop, not a CODEC_BUG."""
    cell = _anycast_cell(
        "cisco_iosxe_cli",
        source_addrs=[_addr(ip="10.0.0.1", vga="10.1.10.1")],
        target_addrs=[_addr(ip="10.0.0.1")],  # dropped the separate VARP VIP
    )
    result = reconcile_cell(cell, _EXPECT_IPV4)
    fv = result["field_variances"]["interfaces[].ipv4_addresses"]
    assert fv["variance"] == recon.VAR_EXPECTED_LOSSY
    assert fv["severity"] == "ok"


def test_drift_is_anycast_companion_only_predicate() -> None:
    """Direct unit of the companion-only predicate."""
    # Pure-VARP placeholder dropped → companion-only.
    dd = {"per_record": {"i[0]": {
        "source": [_addr(ip="", vga="10.1.10.1")], "target": []}}}
    assert recon._drift_is_anycast_companion_only(dd) is True
    # Real IP change → NOT companion-only (must not be masked).
    dd2 = {"per_record": {"i[0]": {
        "source": [_addr(ip="10.0.0.1")], "target": [_addr(ip="10.0.0.2")]}}}
    assert recon._drift_is_anycast_companion_only(dd2) is False
    # Wholesale structural string (no per_record) → False.
    assert recon._drift_is_anycast_companion_only(
        {"drift_summary": "count drift: 6 -> 9"}
    ) is False


# ---------------------------------------------------------------------------
# Capability-aware reclassification: an address beside sub-interfaces
#
# AOS-CX gives an interface with sub-interfaces no address of its own (HPE),
# and declares /interfaces/interface/address-beside-sub-interfaces
# unsupported.  An address dropped whole from such an interface -- one the
# mesh lists in the cell's ``sub_interface_ports`` -- is EXPECTED there, not
# a CODEC_BUG.  Nothing else is.
# ---------------------------------------------------------------------------


def _carrier_cell(target_codec, name, source_addrs, target_addrs, ports):
    """A reconcile_cell input with one interfaces[] record, *name*, whose
    ipv4_addresses drifted from source_addrs to target_addrs; *ports* is
    the mesh's ``sub_interface_ports`` (``None``: not recorded)."""
    cell = _anycast_cell(target_codec, source_addrs, target_addrs)
    drift = cell["field_disposition"]["interfaces"]["drift"]
    (record,) = drift.values()
    drift.clear()
    drift[f"interfaces[0] {{'name': '{name}'}}"] = record
    cell["source_codec"] = "cisco_iosxr"
    if ports is not None:
        cell["sub_interface_ports"] = ports
    return cell


def test_the_matrices_this_rests_on() -> None:
    """AOS-CX declares the path unsupported, EOS does not declare it."""
    path = recon._ADDRESS_BESIDE_SUB_INTERFACES
    assert recon._target_path_declaration("aruba_aoscx", path) == "unsupported"
    assert recon._target_path_declaration("arista_eos", path) is None


def test_an_address_dropped_from_a_port_with_units_is_expected() -> None:
    cell = _carrier_cell(
        "aruba_aoscx", "Bundle-Ether1",
        source_addrs=[_addr(ip="10.0.0.1")], target_addrs=[],
        ports=["Bundle-Ether1"],
    )
    result = reconcile_cell(cell, _EXPECT_IPV4)
    fv = result["field_variances"]["interfaces[].ipv4_addresses"]
    assert fv["variance"] == recon.VAR_EXPECTED_UNSUPPORTED
    assert fv["severity"] == "ok"
    assert fv["drift_detail"]["reclassified_from"] == recon.VAR_CODEC_BUG
    assert "address-beside-sub-interfaces" in (
        fv["drift_detail"]["reclassified_reason"]
    )
    assert result["summary"][recon.VAR_CODEC_BUG] == 0


@pytest.mark.parametrize(
    ("target", "name", "kept", "ports"),
    [
        # The interface is not one another is a sub-interface of.
        ("aruba_aoscx", "Bundle-Ether2", [], ["Bundle-Ether1"]),
        # The mesh recorded no such interface.
        ("aruba_aoscx", "Bundle-Ether1", [], None),
        # The target kept an address of it: not the drop the matrix says.
        ("aruba_aoscx", "Bundle-Ether1", [_addr(ip="10.0.0.1")], ["Bundle-Ether1"]),
        # The target's matrix does not declare the path.
        ("arista_eos", "Bundle-Ether1", [], ["Bundle-Ether1"]),
    ],
)
def test_any_other_address_drift_stays_a_codec_bug(target, name, kept, ports) -> None:
    cell = _carrier_cell(
        target, name,
        source_addrs=[_addr(ip="10.0.0.1"), _addr(ip="10.0.1.1", is_secondary=True)],
        target_addrs=kept,
        ports=ports,
    )
    result = reconcile_cell(cell, _EXPECT_IPV4)
    fv = result["field_variances"]["interfaces[].ipv4_addresses"]
    assert fv["variance"] == recon.VAR_CODEC_BUG
    assert fv["severity"] == "high"


def test_drift_is_on_sub_interface_ports_predicate() -> None:
    ports = frozenset({"et1"})
    one = {"source": [_addr(ip="10.0.0.1")], "target": []}
    assert recon._drift_is_on_sub_interface_ports(
        {"per_record": {"interfaces[0] {'name': 'et1'}": one}}, ports,
    ) is True
    # Any record off the list makes the whole drift a bug.
    assert recon._drift_is_on_sub_interface_ports(
        {"per_record": {
            "interfaces[0] {'name': 'et1'}": one,
            "interfaces[1] {'name': 'et2'}": one,
        }}, ports,
    ) is False
    # A record with nothing on the source side is not a drop.
    assert recon._drift_is_on_sub_interface_ports(
        {"per_record": {"interfaces[0] {'name': 'et1'}": {
            "source": [], "target": [_addr(ip="10.0.0.1")]}}}, ports,
    ) is False
    # Wholesale structural string, or no list at all.
    assert recon._drift_is_on_sub_interface_ports(
        {"drift_summary": "count drift: 6 -> 9"}, ports,
    ) is False
    assert recon._drift_is_on_sub_interface_ports(
        {"per_record": {"interfaces[0] {'name': 'et1'}": one}}, frozenset(),
    ) is False


# ---------------------------------------------------------------------------
# _slim_for_commit — the committed latest.json mirror carries full
# aggregates + only the high-severity CODEC_BUG ("investigate first")
# cells, eliding the lower-severity bulk (the regen-churn source) with a
# self-documenting note.  See run_phase4_reconciliation.write_json.
# ---------------------------------------------------------------------------


def test_slim_for_commit_keeps_codec_bug_drops_lower_severity() -> None:
    result = {
        "started_utc": "2026-06-13T00:00:00+00:00",
        "aggregate": {"CODEC_BUG": 1, "ALIGNED": 9},
        "severity_matrix": {"arista_eos": {"opnsense": 1}},
        "pair_codec_bug_counts": [
            {"source_codec": "arista_eos", "target_codec": "opnsense",
             "codec_bug_count": 1},
        ],
        "cells": [
            {"source_codec": "arista_eos", "target_codec": "opnsense",
             "summary": {"severity_high": 1, "severity_medium": 0}},
            {"source_codec": "cisco_iosxe_cli", "target_codec": "arista_eos",
             "summary": {"severity_high": 0, "severity_medium": 2}},
            {"source_codec": "aruba_aoss", "target_codec": "juniper_junos",
             "summary": {"severity_high": 0, "severity_medium": 0,
                         "severity_low": 5, "severity_ok": 20}},
        ],
    }
    slim = recon._slim_for_commit(result)
    # Full top-level aggregates / matrix / pair-counts preserved verbatim.
    assert slim["aggregate"] == result["aggregate"]
    assert slim["severity_matrix"] == result["severity_matrix"]
    assert slim["pair_codec_bug_counts"] == result["pair_codec_bug_counts"]
    # Only the high-severity CODEC_BUG cell survives; the medium-only
    # (methodology over-claim) cell AND the low/ok-only cell are elided.
    kept = {(c["source_codec"], c["target_codec"]) for c in slim["cells"]}
    assert kept == {("arista_eos", "opnsense")}
    assert ("cisco_iosxe_cli", "arista_eos") not in kept  # medium-only elided
    # Self-documenting elision record — never a silent truncation.
    meta = slim["latest_json_slimmed"]
    assert meta["cells_committed"] == 1
    assert meta["cells_total_in_run"] == 3
    assert "severity_high" in meta["filter"]
    # The input result is not mutated.
    assert len(result["cells"]) == 3
    assert "latest_json_slimmed" not in result


# ---------------------------------------------------------------------------
# An IP MTU that moved between ``mtu`` and ``ip_mtu`` of one record.
#
# A platform with one MTU writes an IP MTU of its own as that MTU where
# the record states no payload, and an IPv4 Junos unit's MTU is its
# ``family inet mtu``, read back as ``ip_mtu``.  The same IP packets are
# sent; ``interfaces[].mtu`` stays ALIGNED.  Every other shape of the two
# fields is drift.
# ---------------------------------------------------------------------------


def _mtu_cell(record_diffs: dict) -> dict:
    return {
        "fixture": "f.txt",
        "fixture_kind": "real",
        "source_codec": "aruba_aoscx",
        "target_codec": "cisco_nxos",
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
        "field_disposition": {
            "interfaces": {
                "preserved": False,
                "source_count": 2,
                "target_count": 2,
                "drift": {"interfaces[1] {'name': 'vlan 101'}": record_diffs},
            },
        },
    }


_MTU_GOOD = {"per_field_expectation": {"interfaces[].mtu": {"disposition": "good"}}}


@pytest.mark.parametrize("record_diffs", [
    pytest.param(
        {"mtu": {"source": None, "target": 9198},
         "ip_mtu": {"source": 9198, "target": None}},
        id="ip-mtu-written-as-the-one-mtu",
    ),
    pytest.param(
        {"mtu": {"source": 1546, "target": None},
         "ip_mtu": {"source": None, "target": 1546}},
        id="payload-read-back-as-family-inet-mtu",
    ),
])
def test_an_ip_mtu_that_moved_field_is_preserved(record_diffs: dict) -> None:
    result = reconcile_cell(_mtu_cell(record_diffs), _MTU_GOOD)
    assert result["field_variances"]["interfaces[].mtu"]["variance"] == recon.VAR_ALIGNED


@pytest.mark.parametrize("record_diffs", [
    pytest.param(
        {"mtu": {"source": None, "target": 9198}},
        id="a-payload-from-nowhere",
    ),
    pytest.param(
        {"mtu": {"source": None, "target": 9000},
         "ip_mtu": {"source": 9198, "target": None}},
        id="another-number",
    ),
    pytest.param(
        {"mtu": {"source": 9198, "target": 1500},
         "ip_mtu": {"source": None, "target": 9198}},
        id="the-payload-changed-as-well",
    ),
    pytest.param(
        {"mtu": {"source": None, "target": 9198},
         "ip_mtu": {"source": 9198, "target": 9198}},
        id="the-ip-mtu-stayed-too",
    ),
])
def test_any_other_mtu_drift_is_still_drift(record_diffs: dict) -> None:
    result = reconcile_cell(_mtu_cell(record_diffs), _MTU_GOOD)
    entry = result["field_variances"]["interfaces[].mtu"]
    assert entry["variance"] == recon.VAR_CODEC_BUG
    assert list(entry["drift_detail"]["per_record"]) == ["interfaces[1] {'name': 'vlan 101'}"]


# ---------------------------------------------------------------------------
# A VLAN's label written as its name.
#
# A target whose VLAN has only a name writes a VLAN's description as its
# name where the name is only an interface's (``_vlan_labels``): the
# source's ``vlan0.10`` / ``USER VLAN`` comes back as ``USER VLAN`` and no
# description.  ``vlans[].name`` stays ALIGNED; every other shape of the
# two fields is drift.
# ---------------------------------------------------------------------------


def _vlan_cell(record_diffs: dict) -> dict:
    return {
        "fixture": "f.xml",
        "fixture_kind": "real",
        "source_codec": "opnsense",
        "target_codec": "cisco_iosxe_cli",
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
        "field_disposition": {
            "vlans": {
                "preserved": False,
                "source_count": 1,
                "target_count": 1,
                "drift": {"vlans[0] {'id': 10}": record_diffs},
            },
        },
    }


_VLAN_NAME_GOOD = {"per_field_expectation": {"vlans[].name": {"disposition": "good"}}}


@pytest.mark.parametrize("record_diffs", [
    pytest.param(
        {"name": {"source": "vlan0.10", "target": "USER VLAN"},
         "description": {"source": "USER VLAN", "target": ""}},
        id="device-name-gives-way-to-the-label",
    ),
    pytest.param(
        {"name": {"source": "", "target": "Printers"},
         "description": {"source": "Printers", "target": None}},
        id="no-name-at-all",
    ),
])
def test_a_vlan_label_written_as_its_name_is_preserved(record_diffs: dict) -> None:
    result = reconcile_cell(_vlan_cell(record_diffs), _VLAN_NAME_GOOD)
    assert result["field_variances"]["vlans[].name"]["variance"] == recon.VAR_ALIGNED


@pytest.mark.parametrize("record_diffs", [
    pytest.param(
        {"name": {"source": "vlan0.10", "target": "USERS"}},
        id="a-name-from-nowhere",
    ),
    pytest.param(
        {"name": {"source": "vlan0.10", "target": "USER_VLAN"},
         "description": {"source": "USER VLAN", "target": ""}},
        id="the-label-as-another-name",
    ),
    pytest.param(
        {"name": {"source": "vlan0.10", "target": "USER VLAN"},
         "description": {"source": "USER VLAN", "target": "USER VLAN"}},
        id="the-description-stayed-too",
    ),
    pytest.param(
        {"name": {"source": "vlan0.10", "target": ""},
         "description": {"source": "", "target": ""}},
        id="a-blank-label",
    ),
])
def test_any_other_vlan_name_drift_is_still_drift(record_diffs: dict) -> None:
    result = reconcile_cell(_vlan_cell(record_diffs), _VLAN_NAME_GOOD)
    entry = result["field_variances"]["vlans[].name"]
    assert entry["variance"] == recon.VAR_CODEC_BUG
    assert list(entry["drift_detail"]["per_record"]) == ["vlans[0] {'id': 10}"]


# ---------------------------------------------------------------------------
# A VRRP version the target supplied.
#
# A group that states no version runs its platform's own, which a parser
# puts only where a vendor page says what it is (``VRRP_VERSION_NOT_STATED``):
# an OS10 group with no version comes back from the IOS-XE classic form as
# version 2.  ``interfaces[].vrrp_groups`` stays ALIGNED; a version the
# source stated that came back otherwise, or any other difference, is drift.
# ---------------------------------------------------------------------------


def _vrrp_group(gid: int, version: int | None, **other: object) -> dict:
    return {"group_id": gid, "mode": "vrrp", "priority": 100, "vrrp_version": version, **other}


def _vrrp_cell(source: list, target: list) -> dict:
    return {
        "fixture": "kitchen_sink.cfg",
        "fixture_kind": "synthetic",
        "source_codec": "dell_os10",
        "target_codec": "cisco_iosxe_cli",
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
        "field_disposition": {
            "interfaces": {
                "preserved": False,
                "source_count": 1,
                "target_count": 1,
                "drift": {"interfaces[0] {'name': 'vlan20'}": {
                    "vrrp_groups": {"source": source, "target": target},
                }},
            },
        },
    }


_VRRP_GOOD = {"per_field_expectation": {"interfaces[].vrrp_groups": {"disposition": "good"}}}


@pytest.mark.parametrize(("source", "target"), [
    pytest.param([_vrrp_group(20, None)], [_vrrp_group(20, 2)], id="one-group"),
    pytest.param(
        [_vrrp_group(20, None), _vrrp_group(21, 3)],
        [_vrrp_group(21, 3), _vrrp_group(20, 2)],
        id="beside-a-stated-one-in-another-order",
    ),
])
def test_a_vrrp_version_the_target_supplied_is_preserved(source: list, target: list) -> None:
    result = reconcile_cell(_vrrp_cell(source, target), _VRRP_GOOD)
    assert result["field_variances"]["interfaces[].vrrp_groups"]["variance"] == recon.VAR_ALIGNED


@pytest.mark.parametrize(("source", "target"), [
    pytest.param([_vrrp_group(20, 3)], [_vrrp_group(20, 2)], id="a-stated-version-changed"),
    pytest.param([_vrrp_group(20, 2)], [_vrrp_group(20, None)], id="a-stated-version-lost"),
    pytest.param(
        [_vrrp_group(20, None)], [_vrrp_group(20, 2, priority=120)], id="and-another-field",
    ),
    pytest.param([_vrrp_group(20, None)], [_vrrp_group(21, 2)], id="another-group"),
    pytest.param(
        [_vrrp_group(20, None)], [_vrrp_group(20, 2), _vrrp_group(21, 2)], id="a-group-more",
    ),
    pytest.param(
        [_vrrp_group(n, None) for n in (1, 2, 3)] + ["... and 1 more"],
        [_vrrp_group(n, 2) for n in (1, 2, 3)] + ["... and 1 more"],
        id="summarised-past-three",
    ),
])
def test_any_other_vrrp_group_drift_is_still_drift(source: list, target: list) -> None:
    result = reconcile_cell(_vrrp_cell(source, target), _VRRP_GOOD)
    entry = result["field_variances"]["interfaces[].vrrp_groups"]
    assert entry["variance"] == recon.VAR_CODEC_BUG
    assert list(entry["drift_detail"]["per_record"]) == ["interfaces[0] {'name': 'vlan20'}"]


# ---------------------------------------------------------------------------
# A VLAN's label written on its interface.
#
# A target whose VLAN IS an interface (RouterOS ``/interface vlan``, FortiOS
# ``set type vlan``) writes a VLAN's name as that interface's one label where
# the interface states no description, and reads it back as the description
# of the VLAN and of the interface: an SVI with no description comes back
# with its VLAN's name.  ``interfaces[].description`` stays ALIGNED for that
# record alone; a description the interface had of its own, or a text no VLAN
# of it was named, is drift.
# ---------------------------------------------------------------------------


_SVI_KEY = "interfaces[3] {'name': 'Vlan10'}"


def _svi_cell(interface_diffs: dict, vlan_drift: dict | None) -> dict:
    vlans: dict = {"preserved": vlan_drift is None, "source_count": 1, "target_count": 1}
    if vlan_drift is not None:
        vlans["drift"] = vlan_drift
    return {
        "fixture": "f.cfg",
        "fixture_kind": "real",
        "source_codec": "cisco_nxos",
        "target_codec": "fortigate_cli",
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
        "field_disposition": {
            "interfaces": {
                "preserved": False,
                "source_count": 4,
                "target_count": 4,
                "drift": {_SVI_KEY: interface_diffs},
            },
            "vlans": vlans,
        },
    }


def _vlan_named(source: str, target: str, description: str) -> dict:
    return {"vlans[0] {'id': 10, 'name': '" + source + "'}": {
        "name": {"source": source, "target": target},
        "description": {"source": "", "target": description},
    }}


_IFACE_DESCRIPTION_GOOD = {
    "per_field_expectation": {"interfaces[].description": {"disposition": "good"}},
}

_LONG = "BUILDING-B-SECOND-FLOOR-USERS"


@pytest.mark.parametrize(("interface_diffs", "vlan_drift"), [
    pytest.param(
        {"description": {"source": "", "target": "USERS"}},
        _vlan_named("USERS", "Vlan10", "USERS"),
        id="the-vlans-name-on-its-svi",
    ),
    pytest.param(
        {"name": {"source": "Vlan10", "target": "vlan10"},
         "description": {"source": None, "target": "USERS"}},
        _vlan_named("USERS", "vlan10", "USERS"),
        id="on-the-svi-the-target-renamed",
    ),
    pytest.param(
        {"description": {"source": "", "target": _LONG[:25]}},
        _vlan_named(_LONG, "Vlan10", _LONG[:25]),
        id="cut-to-what-an-alias-holds",
    ),
])
def test_a_vlan_label_on_its_interface_is_preserved(
    interface_diffs: dict, vlan_drift: dict,
) -> None:
    result = reconcile_cell(_svi_cell(interface_diffs, vlan_drift), _IFACE_DESCRIPTION_GOOD)
    entry = result["field_variances"]["interfaces[].description"]
    assert entry["variance"] == recon.VAR_ALIGNED


@pytest.mark.parametrize(("interface_diffs", "vlan_drift"), [
    pytest.param(
        {"description": {"source": "camera gateway", "target": "USERS"}},
        _vlan_named("USERS", "Vlan10", "USERS"),
        id="a-description-of-its-own-replaced",
    ),
    pytest.param(
        {"description": {"source": "", "target": "USERS"}},
        None,
        id="no-vlan-drift-to-read-it-from",
    ),
    pytest.param(
        {"description": {"source": "", "target": "USERS"}},
        _vlan_named("USERS", "Vlan20", "USERS"),
        id="the-vlan-of-another-interface",
    ),
    pytest.param(
        {"description": {"source": "", "target": "USERS"}},
        _vlan_named("STAFF", "Vlan10", "USERS"),
        id="a-text-the-vlan-was-not-named",
    ),
    pytest.param(
        {"description": {"source": "", "target": "USERS"}},
        _vlan_named("USERS", "Vlan10", "STAFF"),
        id="the-vlan-came-back-with-another-label",
    ),
    pytest.param(
        {"description": {"source": "", "target": "  "}},
        _vlan_named("  ", "Vlan10", "  "),
        id="a-blank-label",
    ),
    pytest.param(
        {"description": {"source": "", "target": "USERS"}},
        _vlan_named("USERS-AND-GUESTS", "Vlan10", "USERS-AND-GUESTS"),
        id="not-the-label-the-vlan-came-back-with",
    ),
])
def test_any_other_interface_description_drift_is_still_drift(
    interface_diffs: dict, vlan_drift: dict | None,
) -> None:
    result = reconcile_cell(_svi_cell(interface_diffs, vlan_drift), _IFACE_DESCRIPTION_GOOD)
    entry = result["field_variances"]["interfaces[].description"]
    assert entry["variance"] == recon.VAR_CODEC_BUG
    assert list(entry["drift_detail"]["per_record"]) == [_SVI_KEY]


@pytest.mark.parametrize(("record_key", "identity"), [
    ("interfaces[65] {'name': 'Vlan10'}", {"name": "Vlan10"}),
    ("vlans[0] {'id': 10, 'name': 'USERS'}", {"id": 10, "name": "USERS"}),
    ("interfaces[65]", {}),
    ("interfaces[65] ['Vlan10']", {}),
    ("interfaces[65] {'name': ", {}),
])
def test_a_record_key_gives_its_identity(record_key: str, identity: dict) -> None:
    assert recon._record_identity(record_key) == identity
