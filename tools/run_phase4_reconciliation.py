#!/usr/bin/env python
"""
Phase 4a — cross-mesh fidelity reconciliation.

Joins Phase 1's mechanical drift JSON
(``tests/fixtures/real/_cross_mesh_runs/<timestamp>.json``) with the
Phase 3 vendor-doc-grounded expectation YAMLs
(``tests/fixtures/cross_vendor_expectations/<src>__<tgt>.yaml``) to
produce a per-cell variance classification: did each canonical field's
ACTUAL disposition (preserved / drifted / trivially_preserved) match the
EXPECTED disposition (good / lossy / unsupported / not_applicable)?

What this is
------------
A *reconciliation* layer — it does NOT re-run translations.  It reads
the latest mechanical JSON in
``tests/fixtures/real/_cross_mesh_runs/`` and joins each cell to its
matching ``<source_codec>__<target_codec>.yaml``, then per-field
classifies the (actual, expected) tuple into one of:

* ``ALIGNED``                — preserved, expected good (the boring case)
* ``CODEC_BUG``              — drifted, expected good (high severity)
* ``EXPECTED_LOSSY``         — drifted, expected lossy (matches docs)
* ``EXPECTED_UNSUPPORTED``   — drifted, expected unsupported (matches docs).
                              ALSO assigned when a drifted address field's
                              drift is confined to the anycast-gateway
                              companion (``virtual_gateway_*``) and the
                              TARGET codec's capability matrix declares the
                              anycast path unsupported — the matrix is the
                              source of truth; the per-pair YAML can't say
                              "good EXCEPT the anycast sub-attribute".  See
                              :func:`_target_anycast_declaration`.  And
                              when every address the drift is in is that
                              of an interface another is a sub-interface
                              of, dropped whole, onto a target whose
                              matrix declares
                              ``/interfaces/interface/address-beside-sub-interfaces``
                              unsupported (or ``EXPECTED_LOSSY``, lossy):
                              :func:`_drift_is_on_sub_interface_ports`.
                              And when every record that lost its route
                              distinguisher or route targets is a MAC-VRF
                              no VLAN of the source is called after, onto
                              a target whose matrix declares
                              ``/routing-instances/instance/mac-vrf-of-no-vlan``
                              unsupported:
                              :func:`_drift_is_on_mac_vrfs_of_no_vlan`.
* ``METHODOLOGY_ISSUE_under``— preserved against {lossy/unsupported/N-A}
                              expectation (codec doing more than docs claim,
                              OR Phase 1 false-positive: source had no
                              instance of the field so trivially preserved)
* ``METHODOLOGY_ISSUE_over`` — drifted against ``not_applicable``
                              (Phase 3 said "shouldn't apply"; Phase 1 saw
                              drift anyway — usually because the field is
                              absent on both sides and a sentinel mismatch
                              triggered)
* ``STRUCTURAL_ONLY``        — drifted-but-only-because-the-parent-list-row-
                              count-changed.  When ``interfaces[]`` has 17
                              source rows and 2 target rows, every sub-field
                              of the missing 15 trivially "drifts"; we
                              don't want to multiply that one structural
                              signal across description / mtu / enabled /
                              ipv4_addresses / ... — so the FIRST sub-field
                              of each affected list parent in each cell
                              keeps its CODEC_BUG / EXPECTED_LOSSY / etc.
                              class and carries the ``drift_summary``
                              string; subsequent sub-fields of the same
                              list in the same cell are reclassified
                              STRUCTURAL_ONLY (low severity).  Real
                              per-field drift on surviving rows (carried
                              via ``per_record`` slices in drift_detail)
                              is NEVER collapsed.
* ``TRIVIAL_EMPTY``         — both source and target sides have NO data
                              on the field (both empty lists / dicts, or
                              both scalars in their zero state).  The
                              cell aligns benignly by absence of data;
                              the YAML's lossy / unsupported / good claim
                              couldn't be tested against any real round-
                              trip.  Distinct from ALIGNED (real
                              preservation of populated data) and from
                              METHODOLOGY_ISSUE_under (real preservation
                              where YAML claimed lossy — actionable
                              over-claim signal).  Severity ``ok``.
                              Wave 10α (commit `35c7bf0`).

The variance class drives downstream Phase 4b investigation: agents
only need to look at the CODEC_BUG buckets per source vendor; the
expected-* buckets ARE the ground truth.

Operator usage
--------------

    python tools/run_phase4_reconciliation.py [--mesh-json PATH]

* By default reads the most recent file in
  ``tests/fixtures/real/_cross_mesh_runs/``.  Pass ``--mesh-json`` to
  pin a specific run (useful when reconciling against a known-good
  baseline).
* Always writes a timestamped JSON to
  ``tests/fixtures/real/_phase4_runs/<timestamp>.json``.
* Always re-emits ``tests/fixtures/real/PHASE4_RECONCILIATION.md``
  (the skeleton report) with aggregate counts and per-cell severity
  matrix.  The "Top codec bugs" section is a placeholder — Phase 4b
  investigation agents fill it in per source vendor.

Constraints honoured
--------------------
* Standalone executable — no pytest dependency at runtime.
* Self-contained — no internet, no external API calls.
* Honest about misses — cells whose pair YAML doesn't exist are reported
  in the JSON's ``cells_without_expectation_yaml`` field rather than
  silently dropped, and the generated report names which codecs are
  uncovered.  Both the counts and the codec names are DERIVED from the
  loaded expectations: a hand-maintained list there went stale the moment
  the first cisco_nxos pair YAML landed, still asserting zero coverage
  while the count beside it had already moved.
* Idempotent — re-running produces a new timestamped JSON; the
  skeleton .md gets overwritten on every invocation.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from functools import cache, partial
from pathlib import Path
from typing import Any

import yaml

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


REAL_FIXTURES_ROOT = _REPO_ROOT / "tests" / "fixtures" / "real"
CROSS_MESH_RUNS_DIR = REAL_FIXTURES_ROOT / "_cross_mesh_runs"
PHASE4_RUNS_DIR = REAL_FIXTURES_ROOT / "_phase4_runs"
PHASE4_REPORT_PATH = REAL_FIXTURES_ROOT / "PHASE4_RECONCILIATION.md"
EXPECTATIONS_DIR = (
    _REPO_ROOT / "tests" / "fixtures" / "cross_vendor_expectations"
)


# Variance class labels — kept as module-level constants so unit tests
# and downstream consumers (Phase 4b investigation agents) can refer to
# them without reaching into magic strings.
VAR_ALIGNED = "ALIGNED"
VAR_CODEC_BUG = "CODEC_BUG"
VAR_EXPECTED_LOSSY = "EXPECTED_LOSSY"
VAR_EXPECTED_UNSUPPORTED = "EXPECTED_UNSUPPORTED"
VAR_METHODOLOGY_UNDER = "METHODOLOGY_ISSUE_under"
VAR_METHODOLOGY_OVER = "METHODOLOGY_ISSUE_over"
# Sub-field of a list (interfaces[], vlans[], routing_instances[], ...)
# that drifted ONLY because the parent list's row count differs (or the
# whole list was dropped / appeared).  We can't pin the drift to this
# specific sub-field — every sub-field of the missing rows would
# trivially "drift" — so we collapse the per-cell signal: the FIRST
# sub-field of each affected parent in each cell keeps the original
# variance class (typically CODEC_BUG) carrying the structural drift
# detail, and every subsequent sub-field of the SAME parent in the SAME
# cell gets STRUCTURAL_ONLY (low severity, distinct from CODEC_BUG so
# severity totals stay honest).  This stops a single "row-count drift"
# signal from multiplying across N per-field keys on the same list.
VAR_STRUCTURAL_ONLY = "STRUCTURAL_ONLY"
# Wave 10α — both source and target sides have NO data on the field
# (both empty lists / dicts, or both scalars in their zero state).  The
# cell aligns benignly by absence of data; the YAML's ``lossy`` /
# ``unsupported`` / ``good`` claim couldn't be tested against any real
# round-trip.  Distinct from ALIGNED (which marks real preservation of
# populated data) and from METHODOLOGY_ISSUE_under (which now means
# real preservation where YAML claimed lossy — actionable over-claim
# signal).  Severity ``ok``.  Phase 1 sets the upstream flag in
# ``run_full_mesh.py::compute_field_disposition``.
VAR_TRIVIAL_EMPTY = "TRIVIAL_EMPTY"

ALL_VARIANCES = (
    VAR_ALIGNED,
    VAR_CODEC_BUG,
    VAR_EXPECTED_LOSSY,
    VAR_EXPECTED_UNSUPPORTED,
    VAR_METHODOLOGY_UNDER,
    VAR_METHODOLOGY_OVER,
    VAR_STRUCTURAL_ONLY,
    VAR_TRIVIAL_EMPTY,
)


# ---------------------------------------------------------------------------
# Vendor-correct LAG-name canonicalisation
# ---------------------------------------------------------------------------
#
# Every vendor names its link-aggregation bundles differently:
#
# * Cisco IOS / IOS-XE / NX-OS / Arista EOS — ``Port-channel<N>`` (also
#   accepts ``Port-Channel<N>`` from older Arista images and the short
#   alias ``Po<N>``)
# * Juniper Junos                          — ``ae<N>``
# * Aruba AOS-S                            — ``trk<N>`` (some images
#   capitalise to ``Trk<N>``)
#
# When a Junos source's ``ae1`` round-trips through a Cisco target, the
# string token differs by design — the LAG bundle (members + LACP mode
# + aggregation semantics) is preserved, only the operator-facing name
# changes.  Treating that string mismatch as drift on
# ``lags[].name`` (or its downstream effect on ``interfaces[].
# lag_member_of``) produces spurious CODEC_BUG findings against fields
# whose Phase 3 expectation YAML correctly says ``good``.
#
# :func:`_canonical_lag_name` recognises the documented LAG name
# shapes and returns a stable canonical token (``"LAG<N>"``).  Names
# that don't match (loopbacks, VLANs, physical port names, free-form
# strings like ``fortilink`` / ``lacp trunk``) return ``None`` so the
# caller falls back to raw equality and surfaces real drift.
#
# The regex is intentionally strict — anchored on both ends and
# allowing ONLY the documented prefixes.  See Wave 9 β for the
# original four shapes (ae / Po / Port-channel / trk); Wave 10 γ-3
# extended the set to include FortiGate's ``agg<N>`` (per FortiOS CLI
# Reference, ``config system interface`` with ``type aggregate``) and
# RouterOS's ``bond<N>`` (per RouterOS bonding-interface
# documentation), both of which are vendor-native LAG-bundle names
# that round-trip semantically equivalent to ae<N> / Port-channel<N>.

_LAG_NAME_RE = re.compile(
    r"^(?:ae|Po|Port-channel|Port-Channel|trk|Trk|agg|bond)(\d+)$",
)


#: The field a cell has in its variances, beside the expectation's, where
#: one LAG of the output has what is another's.
LAG_DIFFERENCES = "lags[] (what each one has)"


def _canonical_lag_name(name: Any) -> str | None:
    """Map a vendor-native LAG name to a stable canonical token.

    Returns ``"LAG<N>"`` for documented LAG shapes
    (``ae<N>`` / ``Po<N>`` / ``Port-channel<N>`` / ``Port-Channel<N>``
    / ``trk<N>`` / ``Trk<N>`` / ``agg<N>`` / ``bond<N>``); returns
    ``None`` for any other input (including ``None``, empty strings,
    loopback / VLAN / physical-port names).

    Args:
        name: The vendor-native interface name, typically pulled from
            ``CanonicalLAG.name`` or ``CanonicalInterface.lag_member_of``.

    Returns:
        ``"LAG<N>"`` if the name matches a known LAG shape, else
        ``None``.
    """
    if not isinstance(name, str) or not name:
        return None
    m = _LAG_NAME_RE.match(name)
    if not m:
        return None
    return f"LAG{m.group(1)}"


#: YAML field-keys whose drift values may be vendor-correct LAG
#: renames.  When :func:`actual_disposition` resolves a list-subfield
#: drift on one of these keys, it canonicalises both sides via
#: :func:`_canonical_lag_name` before classifying — equal canonical
#: tokens (e.g. ``ae1`` / ``Port-channel1`` → ``LAG1``) collapse the
#: per-record drift to "preserved".  Anything that doesn't match the
#: LAG-name regex falls through to raw equality, so non-LAG drift on
#: these same fields (e.g. ``Loopback0`` → ``lo0``) still surfaces.
_LAG_NAME_FIELDS: frozenset[str] = frozenset({
    "lags[].name",
    "interfaces[].lag_member_of",
})


def _ip_mtu_moved(
    record_key: str,
    record_diffs: dict[str, Any],
    field_disposition: dict[str, Any],
) -> bool:
    """True iff a record's ``mtu`` drift is its IP MTU, written in
    the other field of the same record.

    One side states an IP MTU of its own (``ip_mtu``) and no payload
    (``mtu``); the other states that number as its payload and no IP
    MTU of its own, which makes the IP MTU the payload.  Both send IP
    packets of the same size.  A platform with one MTU writes an IP
    MTU that has no payload beside it as that MTU
    (``one_mtu_written``), and Junos states a unit's MTU only by
    family, so an IPv4 unit's MTU reads back as ``family inet mtu``,
    its IP MTU.  Any other pair of values (a payload that changed as
    well, an IP MTU that is another number, an IP MTU beside a payload
    that one side lost) is not equivalent and surfaces as drift.

    Args:
        record_key: The record's Phase 1 key (unused).
        record_diffs: One record's Phase 1 diffs, keyed by sub-field,
            each ``{"source": ..., "target": ...}``.
        field_disposition: The cell's Phase 1 dispositions (unused).

    Returns:
        ``True`` when the only MTU drift of the record is that move.
    """
    mtu = record_diffs.get("mtu")
    ip_mtu = record_diffs.get("ip_mtu")
    if not isinstance(mtu, dict) or not isinstance(ip_mtu, dict):
        return False
    for here, there in (("source", "target"), ("target", "source")):
        if (
            mtu.get(here) is None
            and ip_mtu.get(there) is None
            and ip_mtu.get(here) is not None
            and ip_mtu.get(here) == mtu.get(there)
        ):
            return True
    return False


def _vlan_label_moved(
    record_key: str,
    record_diffs: dict[str, Any],
    field_disposition: dict[str, Any],
) -> bool:
    """True iff a VLAN record's ``name`` drift is its label, written
    as its name.

    A target whose VLAN has only a name writes a VLAN's description
    as its name where the name is only the name of an interface of
    the config, or empty (``netcanon/migration/_vlan_labels.py``):
    the source holds the interface's name (``vlan0.10``) and the
    label (``USER VLAN``) as its description, the target reads back
    that label as the name and no description.  The interface keeps
    the name it had.  Any other pair of values (a name that is not
    the label as it was stated, a description that came back as
    well) is not equivalent and surfaces as drift.

    Args:
        record_key: The record's Phase 1 key (unused).
        record_diffs: One record's Phase 1 diffs, keyed by sub-field,
            each ``{"source": ..., "target": ...}``.
        field_disposition: The cell's Phase 1 dispositions (unused).

    Returns:
        ``True`` when the record's name drift is that move.
    """
    name = record_diffs.get("name")
    description = record_diffs.get("description")
    if not isinstance(name, dict) or not isinstance(description, dict):
        return False
    label = description.get("source")
    return (
        isinstance(label, str)
        and bool(label.strip())
        and not description.get("target")
        and name.get("target") == label
    )


def _vrrp_version_supplied(
    record_key: str,
    record_diffs: dict[str, Any],
    field_disposition: dict[str, Any],
) -> bool:
    """True iff an interface's ``vrrp_groups`` drift is a VRRP version
    the target supplied where the source stated none.

    A group whose config states no version runs its platform's own, and
    a parser puts that value where a vendor page says what it is
    (``VRRP_VERSION_NOT_STATED`` in ``netcanon/migration/codecs/
    _helpers.py``).  A source whose platform's default is not
    established holds ``None``; a target whose parser reads its own
    default back holds a value (a group of the IOS-XE classic form is
    version 2).  Nothing the source stated was lost: a value was
    supplied.  Any other difference in any group of the record, a
    version the source stated that came back as another or as none, or
    a list summarised past its third group, is not equivalent and
    surfaces as drift.

    Args:
        record_key: The record's Phase 1 key (unused).
        record_diffs: One record's Phase 1 diffs, keyed by sub-field,
            each ``{"source": ..., "target": ...}``.
        field_disposition: The cell's Phase 1 dispositions (unused).

    Returns:
        ``True`` when the record's only group drift is a version the
        target supplied.
    """
    groups = record_diffs.get("vrrp_groups")
    if not isinstance(groups, dict):
        return False
    source, target = groups.get("source"), groups.get("target")
    if not isinstance(source, list) or not isinstance(target, list):
        return False
    if len(source) != len(target) or not all(isinstance(g, dict) for g in (*source, *target)):
        return False
    by_id = {(g.get("mode"), g.get("group_id")): g for g in target}
    if len(by_id) != len(target):
        return False
    supplied = False
    for group in source:
        other = by_id.pop((group.get("mode"), group.get("group_id")), None)
        if other is None:
            return False
        rest = {key: value for key, value in group.items() if key != "vrrp_version"}
        if rest != {key: value for key, value in other.items() if key != "vrrp_version"}:
            return False
        if group.get("vrrp_version") != other.get("vrrp_version"):
            if group.get("vrrp_version") is not None or other.get("vrrp_version") is None:
                return False
            supplied = True
    return supplied


def _record_identity(record_key: str) -> dict[str, Any]:
    """The id keys of a Phase 1 per-record drift key.

    Phase 1 keys a record ``"<field>[<i>] <ident>"``, ``<ident>``
    the ``repr`` of a dict of the record's id keys on the SOURCE
    side (``"interfaces[65] {'name': 'Vlan10'}"``).

    Args:
        record_key: The key.

    Returns:
        The dict, or ``{}`` for a key of another shape.
    """
    _, _, ident = record_key.partition("] ")
    try:
        value = ast.literal_eval(ident)
    except (ValueError, SyntaxError):
        return {}
    return value if isinstance(value, dict) else {}


def _vlan_label_on_its_interface(
    record_key: str,
    record_diffs: dict[str, Any],
    field_disposition: dict[str, Any],
) -> bool:
    """True iff an interface's ``description`` drift is its VLAN's
    name, written as the one label of a target whose VLAN IS that
    interface.

    RouterOS (``/interface vlan``) and FortiOS (``set type vlan``)
    label a VLAN with its interface's ``comment=`` or alias, and
    write the VLAN's label there where the interface states no
    description of its own (``netcanon/migration/_vlan_labels.py``).
    The target's parser reads it back as the description of the
    VLAN and of the interface, so an SVI that had none (NX-OS
    ``interface Vlan10`` beside ``vlan 10`` / ``name VLAN10``) comes
    back with ``VLAN10``: the VLAN's name, in the one place the
    target has for it.  Equivalent only where the interface had no
    description, and the cell's VLAN that the target names after
    this interface came back with the same text as its description
    and had it as its name in the source -- or the start of its
    name, where the target holds fewer characters (a FortiOS alias
    holds 25; that loss is the VLAN's, declared on ``vlans[].name``
    and ``vlans[].description``).  An interface that lost
    or changed a description of its own, or gained a text no VLAN
    of it was named, surfaces as drift -- as does a label read from
    a VLAN whose record did not drift, which this cannot see.

    Read per record, not declared per pair: the move touches only
    the SVIs of named VLANs, and a pair's ``lossy`` would hide a
    lost description on every other interface of its cells.

    Args:
        record_key: The interface record's Phase 1 key.
        record_diffs: Its Phase 1 diffs, keyed by sub-field.
        field_disposition: The cell's Phase 1 dispositions, for its
            ``vlans`` records.

    Returns:
        ``True`` when the description drift is that label.
    """
    description = record_diffs.get("description")
    if not isinstance(description, dict) or description.get("source"):
        return False
    label = description.get("target")
    if not isinstance(label, str) or not label.strip():
        return False
    renamed = record_diffs.get("name")
    name = (
        renamed.get("target") if isinstance(renamed, dict)
        else _record_identity(record_key).get("name")
    )
    if not isinstance(name, str) or not name:
        return False
    vlans = field_disposition.get("vlans")
    drift = vlans.get("drift") if isinstance(vlans, dict) else None
    if not isinstance(drift, dict):
        return False
    for vlan_diffs in drift.values():
        if not isinstance(vlan_diffs, dict):
            continue
        vlan_name = vlan_diffs.get("name")
        vlan_description = vlan_diffs.get("description")
        if (
            isinstance(vlan_name, dict)
            and isinstance(vlan_description, dict)
            and isinstance(vlan_name.get("source"), str)
            and vlan_name["source"].startswith(label)
            and vlan_name.get("target") == name
            and vlan_description.get("target") == label
        ):
            return True
    return False


def _lag_renamed_with_its_members(
    record_key: str,
    record_diffs: dict[str, Any],
    field_disposition: dict[str, Any],
) -> bool:
    """True iff a member port's ``lag_member_of`` drift is its LAG's
    new name, whatever number that has.

    AOS-S numbers a trunk from 1, so Junos ``ae0`` is ``trk2`` beside an
    ``ae1``, and :func:`_lag_name_equivalence` knows a LAG by its number.
    Phase 1 pairs the LAGs by their members (``pair_lags``) and says
    which name each has in the output (``renamed``).  A port whose LAG
    is named so is in the LAG it was in, where that LAG came back with
    every member and the cell has no LAG with what is another's
    (``lag_differences``).  Both names are of a form
    :func:`_canonical_lag_name` knows, as for a name of the same number:
    the forms it does not know (``Bundle-Ether1``, ``lag 1``) are drift
    here as there.

    Args:
        record_key: The interface record's Phase 1 key.
        record_diffs: Its Phase 1 diffs, keyed by sub-field.
        field_disposition: The cell's Phase 1 dispositions, for its
            ``lags`` record.

    Returns:
        ``True`` when the drift is that name.
    """
    lags = field_disposition.get("lags")
    slice_ = record_diffs.get("lag_member_of")
    if not isinstance(lags, dict) or not isinstance(slice_, dict):
        return False
    old, new = slice_.get("source"), slice_.get("target")
    drift = lags.get("drift")
    if _canonical_lag_name(old) is None or _canonical_lag_name(new) is None:
        return False
    if (
        (lags.get("renamed") or {}).get(old) != new
        or lags.get("lag_differences") or not isinstance(drift, dict)
    ):
        return False
    return not any(
        _record_identity(key).get("name") == old and "members" in diffs
        for key, diffs in drift.items() if isinstance(diffs, dict)
    )


#: YAML field-keys whose per-record drift is read with the WHOLE
#: record's diffs and the cell's other records, for a value one side
#: holds in a sibling field or in a record of another list.  Each is
#: called ``(record_key, record_diffs, field_disposition)``.  See
#: :func:`_ip_mtu_moved`, :func:`_vlan_label_moved`,
#: :func:`_vlan_label_on_its_interface`, :func:`_vrrp_version_supplied`
#: and :func:`_lag_renamed_with_its_members`.
_RECORD_EQUIVALENCES: dict[
    str, Callable[[str, dict[str, Any], dict[str, Any]], bool]
] = {
    "interfaces[].lag_member_of": _lag_renamed_with_its_members,
    "interfaces[].mtu": _ip_mtu_moved,
    "vlans[].name": _vlan_label_moved,
    "interfaces[].description": _vlan_label_on_its_interface,
    "interfaces[].vrrp_groups": _vrrp_version_supplied,
}


# ---------------------------------------------------------------------------
# Variance derivation (the single load-bearing decision in this module)
# ---------------------------------------------------------------------------


def derive_variance(
    actual: str, expected: str,
) -> tuple[str, str]:
    """Map an (actual, expected) field-disposition pair to its variance
    class + severity.

    Args:
        actual: One of ``"preserved"`` / ``"drifted"`` /
            ``"trivially_preserved"``.  Sourced from the per-field
            ``preserved`` + ``trivially_preserved`` flags in the Phase 1
            mechanical drift JSON.  ``"trivially_preserved"`` (Wave 10α)
            marks cells where both sides have NO data on this field —
            the YAML disposition couldn't be tested.
        expected: One of ``"good"`` / ``"lossy"`` / ``"unsupported"`` /
            ``"not_applicable"``.  Sourced from the Phase 3 YAML's
            ``per_field_expectation[<field>].disposition``.

    Returns:
        ``(variance_class, severity)`` where variance_class is one of
        the ``VAR_*`` module constants and severity is one of
        ``"ok"`` / ``"low"`` / ``"medium"`` / ``"high"``.

    Raises:
        ValueError: If ``actual`` or ``expected`` is not a recognised
            literal — this is a bug in the caller, not a data
            classification issue.
    """
    if actual not in ("preserved", "drifted", "trivially_preserved"):
        raise ValueError(
            f"actual must be 'preserved' / 'drifted' / "
            f"'trivially_preserved'; got {actual!r}"
        )
    if expected not in ("good", "lossy", "unsupported", "not_applicable"):
        raise ValueError(
            f"expected must be one of "
            f"good/lossy/unsupported/not_applicable; got {expected!r}"
        )

    if actual == "trivially_preserved":
        # Both sides empty — no data to validate the YAML disposition
        # against.  Always TRIVIAL_EMPTY / ok regardless of the YAML's
        # claim; surfaces fixture-coverage gaps without polluting the
        # methodology-issue signal.  See Wave 10α.
        return VAR_TRIVIAL_EMPTY, "ok"

    if actual == "preserved":
        if expected == "good":
            return VAR_ALIGNED, "ok"
        if expected == "lossy":
            return VAR_METHODOLOGY_UNDER, "low"
        if expected == "unsupported":
            return VAR_METHODOLOGY_UNDER, "medium"
        # not_applicable
        return VAR_METHODOLOGY_UNDER, "low"

    # actual == "drifted"
    if expected == "good":
        return VAR_CODEC_BUG, "high"
    if expected == "lossy":
        return VAR_EXPECTED_LOSSY, "ok"
    if expected == "unsupported":
        return VAR_EXPECTED_UNSUPPORTED, "ok"
    # not_applicable
    return VAR_METHODOLOGY_OVER, "low"


# ---------------------------------------------------------------------------
# Capability-aware reclassification — v0.2.0 anycast / VARP surface
# ---------------------------------------------------------------------------
#
# A drifted address field whose drift is confined to the anycast-gateway
# companion attributes (``virtual_gateway_address`` / ``virtual_gateway_mac``)
# is NOT a codec bug when the TARGET codec declares the matching
# capability-matrix path ``unsupported`` / ``lossy``.  Arista VARP and Junos
# anycast-gateway SOURCES populate these companions; TARGETS that haven't
# wired the v0.2.0 Wave-C anycast surface (and honestly declare it
# unsupported in their ``_CAPS``) drop them on render.  Before this check,
# such cells false-flagged CODEC_BUG only because the per-pair expectation
# YAML's field-level ``good`` disposition can't express "supported EXCEPT
# the anycast sub-attribute".  The codec capability matrix IS the source of
# truth, so we consult it directly rather than patching N per-pair YAMLs.
_ANYCAST_ADDR_ATTRS: tuple[str, ...] = (
    "virtual_gateway_address",
    "virtual_gateway_mac",
)


@cache
def _target_path_declaration(target_codec: str, path: str) -> str | None:
    """Return ``"unsupported"`` / ``"lossy"`` if *target_codec*'s capability
    matrix declares *path* at that level, else ``None`` (the codec does not
    declare it so, or its matrix can't be loaded).

    Reads the live codec ``_CAPS``.  The import is lazy + cached so the
    reconciler stays importable and the importlib-loaded building-block
    unit tests don't pay the codec-registry import unless a cell asks.
    """
    try:
        from netcanon.migration.codecs.registry import get_codec

        caps = get_codec(target_codec).capabilities
    except Exception:
        return None
    if path in {
        getattr(u, "path", None) for u in getattr(caps, "unsupported", [])
    }:
        return "unsupported"
    if path in {getattr(lo, "path", None) for lo in getattr(caps, "lossy", [])}:
        return "lossy"
    return None


@cache
def _target_anycast_declaration(target_codec: str, family: str) -> str | None:
    """Return ``"unsupported"`` / ``"lossy"`` if *target_codec*'s capability
    matrix declares the per-family anycast-gateway virtual-address path
    (``/interfaces/interface/<family>/address/virtual-gateway-address``,
    *family* = ``"ipv4"`` / ``"ipv6"``) at that level, else ``None`` (the
    codec supports that family's anycast, or its matrix can't be loaded).

    Per-FAMILY because codecs differ by family: ``cisco_iosxe_cli`` writes
    an IPv4 anycast gateway that is the interface's own address and no
    other (``lossy``), and no IPv6 one (``unsupported``).  A drift to
    ``juniper_junos``, which declares neither, is a real bug; the same
    drift to ``opnsense`` / ``cisco_iosxe`` (NETCONF), which declare IPv4
    anycast unsupported, is EXPECTED.

    Reads the live codec ``_CAPS`` (the authoritative record of what each
    codec renders) rather than the coarser per-pair expectation YAML.  The
    import is lazy + cached so the reconciler stays importable and the
    importlib-loaded building-block unit tests don't pay the codec-registry
    import unless a real anycast cell exercises it.
    """
    return _target_path_declaration(
        target_codec,
        f"/interfaces/interface/{family}/address/virtual-gateway-address",
    )


def _addr_list_without_anycast(addr_list: Any) -> list[Any] | None:
    """Reconstruct the address list a target WITHOUT anycast support would
    legitimately render from *addr_list*: blank the anycast companion
    attributes on every record, then drop records that thereby become
    content-free (no real ``ip``).  Returns ``None`` if the input isn't a
    list (caller treats that as "can't explain → leave as drift").
    """
    if not isinstance(addr_list, list):
        return None
    out: list[Any] = []
    for addr in addr_list:
        if not isinstance(addr, dict):
            out.append(addr)
            continue
        stripped = {
            k: ("" if k in _ANYCAST_ADDR_ATTRS else v)
            for k, v in addr.items()
        }
        if stripped.get("ip"):
            out.append(stripped)
        # else: a pure-anycast / content-free SVI placeholder — a target
        # without anycast support has nothing to render for it, so it is
        # legitimately omitted (not dropped data).
    return out


def _drift_is_anycast_companion_only(drift_detail: dict[str, Any]) -> bool:
    """True iff every per-record address drift in *drift_detail* is fully
    explained by the target blanking the anycast companion attributes and
    dropping the resulting content-free placeholder records.

    Any residual drift on a substantive attribute (``ip`` /
    ``prefix_length`` / ``is_secondary``) makes this ``False`` — so a real
    address change is never masked behind the anycast reclassification.
    """
    per_record = drift_detail.get("per_record")
    if not isinstance(per_record, dict) or not per_record:
        return False
    for slice_ in per_record.values():
        if not isinstance(slice_, dict):
            return False
        expected = _addr_list_without_anycast(slice_.get("source"))
        if expected is None or expected != slice_.get("target"):
            return False
    return True


# ---------------------------------------------------------------------------
# Capability-aware reclassification — an address beside sub-interfaces
# ---------------------------------------------------------------------------
#
# A target that gives an interface with sub-interfaces no address of its own
# (AOS-CX, by HPE's guide) writes none: the output gives the address in a
# review line, and the job is partial, its validation listing the path below.
# The per-pair YAML says ``good`` for ``interfaces[].ipv4_addresses`` on such
# a pair and cannot say "good EXCEPT on a port that has sub-interfaces", so
# the matrix is read here, as for anycast.  Which interfaces those are is the
# mesh's record of the SOURCE tree (the cell's ``sub_interface_ports``), made
# by the one rule the walker and the renderer read
# (``ports_with_sub_interfaces`` in ``canonical/transforms.py``).
_ADDRESS_BESIDE_SUB_INTERFACES = (
    "/interfaces/interface/address-beside-sub-interfaces"
)


def _drift_is_on_sub_interface_ports(
    drift_detail: dict[str, Any], ports: frozenset[str],
) -> bool:
    """True iff every per-record address drift in *drift_detail* is that of
    an interface of *ports* whose every address the target dropped.

    A record of another interface, a record the target kept any address
    of, or a drift with no per-record slice makes this ``False``: an
    address that changed, or one dropped from a port with no
    sub-interfaces, is never masked.

    Args:
        drift_detail: The sub-field's drift detail.
        ports: The source's interfaces that another is a sub-interface
            of, by name.

    Returns:
        Whether the drift is confined to such addresses.
    """
    per_record = drift_detail.get("per_record")
    if not isinstance(per_record, dict) or not per_record or not ports:
        return False
    for key, slice_ in per_record.items():
        if not isinstance(slice_, dict):
            return False
        if _record_identity(key).get("name") not in ports:
            return False
        if not slice_.get("source") or slice_.get("target"):
            return False
    return True


# ---------------------------------------------------------------------------
# Capability-aware reclassification: the targets of a MAC-VRF of no VLAN
# ---------------------------------------------------------------------------
#
# EOS states the route distinguisher and the route targets of a MAC-VRF under
# ``vlan <id>``.  For one no VLAN of the source is called after it writes
# none of the three, under a review line that names it.  The per-pair YAML
# says ``good`` for the three fields, which holds for a VRF, and cannot say
# "good EXCEPT for such a MAC-VRF".  Which those are is the mesh's record of
# the SOURCE tree (the cell's ``mac_vrfs_of_no_vlan``), made by the rule the
# walker reads (``mac_vrfs_of_no_vlan`` in ``_routing_instances.py``).  Only
# ``unsupported`` is asked for: a target that declares the path lossy writes
# the MAC-VRF as a VRF, and what it does with the three its YAML says.
_MAC_VRF_OF_NO_VLAN = "/routing-instances/instance/mac-vrf-of-no-vlan"

_FIELDS_OF_AN_EVPN_INSTANCE = (
    "routing_instances[].route_distinguisher",
    "routing_instances[].rt_imports",
    "routing_instances[].rt_exports",
)


def _drift_is_on_mac_vrfs_of_no_vlan(
    drift_detail: dict[str, Any], names: frozenset[str],
) -> bool:
    """True iff every per-record drift in *drift_detail* is that of an
    instance of *names* whose whole value the target dropped.

    The test is that of :func:`_drift_is_on_sub_interface_ports`, on
    records of another list: a VRF that lost its targets, alone or beside
    such a MAC-VRF, a value that changed or was kept in part, and a drift
    with no per-record slice each make this ``False``.

    Args:
        drift_detail: The sub-field's drift detail.
        names: The source's MAC-VRFs that no VLAN is called after.

    Returns:
        Whether the drift is confined to them.
    """
    return _drift_is_on_sub_interface_ports(drift_detail, names)


# ---------------------------------------------------------------------------
# Sub-field actual-disposition extraction
# ---------------------------------------------------------------------------


def _subfield_drift_in_list(
    parent_record: dict[str, Any],
    subfield: str,
    *,
    equivalence: Callable[[dict[str, Any]], bool] | None = None,
    record_equivalence: Callable[[str, dict[str, Any]], bool] | None = None,
) -> bool | None:
    """For a list-of-records canonical field (e.g. ``interfaces``,
    ``vlans``), determine whether a specific sub-field (e.g. ``name``,
    ``mtu``) drifted.

    Returns ``True`` if the sub-field drifted in any record, ``False``
    if every record's sub-field was preserved, or ``None`` if no
    determination is possible (parent missing the drift drill-down).

    The Phase 1 ``compute_field_disposition`` already drills per-record
    via :func:`_LIST_ID_KEYS`, so the sub-field signal is encoded in the
    keys of the ``drift`` dict.  Format:

        "interfaces[15] {'name': 'Loopback123'}": {
            "interface_type": {"source": "...", "target": "..."}
        }

    A sub-field has drifted iff its name appears as a key in any of the
    inner per-record diff dicts.

    Args:
        parent_record: The Phase 1 cell record for the parent list
            field (e.g. ``interfaces`` or ``lags``).
        subfield: The sub-field name to check (e.g. ``name``,
            ``lag_member_of``).
        equivalence: Optional callable mapping a per-record
            ``{"source": ..., "target": ...}`` slice to ``True`` when
            the values are vendor-equivalent (e.g. a documented LAG
            rename like ``ae1`` ↔ ``Port-channel1``).  When provided,
            per-record diffs that satisfy the equivalence are skipped
            so they don't fire drift.  See :data:`_LAG_NAME_FIELDS` /
            :func:`_canonical_lag_name` for the LAG case.
        record_equivalence: Optional callable mapping one record's
            key and whole diffs dict to ``True`` when the sub-field's
            drift is a value held in another field or record (see
            :data:`_RECORD_EQUIVALENCES`).  Such records are skipped
            too.

    Returns:
        ``True`` if the sub-field drifted on a record no equivalence
        accounts for, ``False`` otherwise.
    """
    if parent_record.get("preserved"):
        return False
    drift = parent_record.get("drift")
    if not isinstance(drift, dict):
        # Drift summary is a string ("all N dropped", count drift, etc.)
        # — the entire list lost coherence.  Treat every sub-field as
        # drifted: we can't claim any individual sub-field was
        # preserved when records are missing wholesale.
        return True
    for record_key, record_diffs in drift.items():
        if record_key == "..." or not isinstance(record_diffs, dict):
            continue
        if subfield not in record_diffs:
            continue
        if equivalence is not None:
            slice_ = record_diffs[subfield]
            if isinstance(slice_, dict) and equivalence(slice_):
                continue
        if record_equivalence is not None and record_equivalence(
            record_key, record_diffs,
        ):
            continue
        return True
    # Drift dict exists but doesn't mention this sub-field — it was
    # preserved across every record that drifted on OTHER fields.
    return False


def _lag_name_equivalence(
    slice_: dict[str, Any], renamed: dict[str, str] | None = None,
) -> bool:
    """True iff a per-record drift slice ``{"source": ..., "target":
    ...}`` is a vendor-correct LAG-name rename.

    Both sides must canonicalise to the same ``LAG<N>`` token via
    :func:`_canonical_lag_name`.  Anything that doesn't match a LAG
    shape (None, empty strings, loopback / VLAN / physical names) is
    NOT equivalent — the caller falls back to surfacing the drift.  Nor
    is a name of the same number that is another LAG's: *renamed* is
    what Phase 1 says each LAG is called in the output, by its members
    (``pair_lags``).
    """
    if renamed and renamed.get(slice_.get("source"), slice_.get("target")) != slice_.get("target"):
        return False
    src_canon = _canonical_lag_name(slice_.get("source"))
    tgt_canon = _canonical_lag_name(slice_.get("target"))
    if src_canon is None or tgt_canon is None:
        return False
    return src_canon == tgt_canon


def _subfield_drift_in_dict(
    parent_record: dict[str, Any], subfield: str,
) -> bool | None:
    """For a singleton-dict canonical field (e.g. ``snmp``), determine
    whether a specific attribute drifted.

    The Phase 1 record stores ``source`` and ``target`` snapshots when
    the parent didn't preserve.  We compare the requested attribute on
    both sides directly.  Returns ``None`` only if neither snapshot is
    available.
    """
    if parent_record.get("preserved"):
        return False
    src = parent_record.get("source")
    tgt = parent_record.get("target")
    # ``target`` can legitimately be None (Phase 1 records that as
    # "snmp dropped entirely").  In that case every sub-field on the
    # source side has drifted to absence.
    if tgt is None:
        if isinstance(src, dict):
            return src.get(subfield) not in (None, "", [], {})
        return True
    if not isinstance(src, dict) or not isinstance(tgt, dict):
        return None
    return src.get(subfield) != tgt.get(subfield)


def actual_disposition(
    field_disposition: dict[str, Any], yaml_field_key: str,
) -> tuple[str, dict[str, Any] | None]:
    """Extract ``"preserved"`` or ``"drifted"`` for a YAML field key
    against the Phase 1 ``field_disposition`` block.

    YAML field keys come in three shapes:

    * ``hostname``, ``static_routes``, ``lags`` — top-level field name;
      look up directly.
    * ``interfaces[].name``, ``vlans[].id`` — list sub-field; look up
      the parent then drill into per-record drift drill-down.
    * ``snmp.communities``, ``snmp.location`` — dict sub-field; look
      up the parent then compare the attribute on the source/target
      snapshots.

    Returns ``(disposition, drift_detail)`` where drift_detail is the
    raw Phase 1 record (or a sub-field slice of it) when drifted, or
    ``None`` when preserved.  ``disposition`` is ``"missing"`` when the
    parent canonical field isn't in the Phase 1 dispositions at all
    (shouldn't happen — every audited field is unconditionally present
    — but we fail open rather than crash).
    """
    # Form: "interfaces[].name" — list sub-field.  Checked BEFORE the
    # "snmp.location" dot-split because list-subfield keys also contain
    # a dot ("[].").
    if yaml_field_key.endswith("[]") or "[]." in yaml_field_key:
        if "[]." in yaml_field_key:
            parent_name, subfield = yaml_field_key.split("[].", 1)
        else:
            # Bare "<list>[]" (no sub-field) — equivalent to the parent.
            parent_name = yaml_field_key.removesuffix("[]")
            subfield = None
        parent = field_disposition.get(parent_name)
        if parent is None:
            return "missing", None
        if subfield is None:
            return _disposition_from_record(parent)
        # When the YAML field carries a LAG-name reference, apply the
        # vendor-correct LAG canonicalisation so renames like
        # ``ae1`` ↔ ``Port-channel1`` collapse to "preserved" rather
        # than firing CODEC_BUG.  See :data:`_LAG_NAME_FIELDS` /
        # :func:`_canonical_lag_name` for the rationale.
        equivalence = (
            partial(
                _lag_name_equivalence,
                renamed=(field_disposition.get("lags") or {}).get("renamed"),
            )
            if yaml_field_key in _LAG_NAME_FIELDS
            else None
        )
        cell_equivalence = _RECORD_EQUIVALENCES.get(yaml_field_key)
        record_equivalence = (
            partial(cell_equivalence, field_disposition=field_disposition)
            if cell_equivalence is not None else None
        )
        sub_drifted = _subfield_drift_in_list(
            parent, subfield, equivalence=equivalence,
            record_equivalence=record_equivalence,
        )
        if sub_drifted:
            return "drifted", _slice_list_subfield(
                parent, subfield, equivalence=equivalence,
                record_equivalence=record_equivalence,
            )
        # Cascade Wave 10α's TRIVIAL_EMPTY signal to sub-fields: if the
        # parent list is empty on both sides, every sub-field thereof
        # is also trivially-empty (there's no row to host the sub-field
        # in either intent).
        if parent.get("trivially_preserved"):
            return "trivially_preserved", None
        # Wave 10γ — sub-field cascade for trivially-empty sub-fields.
        # Parent list HAS rows on both sides but the sub-field has no
        # data on any record (e.g. ``interfaces`` populated but every
        # row's ``switchport_mode`` is None / "").  Phase 1 records the
        # set of sub-fields with data on the parent record as
        # ``subfields_with_data``; if the requested sub-field isn't in
        # it, the cell aligns by absence-of-data on this sub-field —
        # route to TRIVIAL_EMPTY rather than ALIGNED / METHODOLOGY_under.
        # When ``subfields_with_data`` is missing (older JSON, or a
        # non-dict-record list field), we fall through to plain
        # ``preserved`` — pre-Wave-10γ behaviour.
        subfields_with_data = parent.get("subfields_with_data")
        if (
            subfields_with_data is not None
            and subfield not in subfields_with_data
        ):
            return "trivially_preserved", None
        return "preserved", None

    # Form: "snmp.community" — dict sub-field.
    if "." in yaml_field_key:
        parent_name, subfield = yaml_field_key.split(".", 1)
        parent = field_disposition.get(parent_name)
        if parent is None:
            return "missing", None
        sub_drifted = _subfield_drift_in_dict(parent, subfield)
        if sub_drifted is None:
            # Parent drifted but we can't tell about this attribute —
            # treat as drifted (conservative; the caller will see it
            # bucket per the parent's disposition).
            return "drifted", _slice_dict_subfield(parent, subfield)
        if sub_drifted:
            return "drifted", _slice_dict_subfield(parent, subfield)
        # Cascade Wave 10α's TRIVIAL_EMPTY signal to dict sub-fields:
        # ``snmp`` empty/absent on both sides means every
        # ``snmp.community`` / ``snmp.location`` / etc. sub-field is
        # also trivially-empty.
        if parent.get("trivially_preserved"):
            return "trivially_preserved", None
        # And an attribute empty on both sides of a dict that has data
        # on another (an ``snmp`` with a location and no community):
        # the cell aligns by absence, as a list's sub-field does above.
        # Without ``subfields_with_data`` (older JSON) it is plain
        # ``preserved``.
        subfields_with_data = parent.get("subfields_with_data")
        if (
            subfields_with_data is not None
            and subfield.split(".", 1)[0] not in subfields_with_data
        ):
            return "trivially_preserved", None
        return "preserved", None

    # Form: bare top-level field name.
    parent = field_disposition.get(yaml_field_key)
    if parent is None:
        return "missing", None
    return _disposition_from_record(parent)


def _disposition_from_record(
    record: dict[str, Any],
) -> tuple[str, dict[str, Any] | None]:
    """Map a top-level Phase 1 record's ``preserved`` /
    ``trivially_preserved`` flags to the actual-disposition string +
    drift detail.

    Wave 10α adds the ``trivially_preserved`` literal: returned when the
    Phase 1 record carries ``preserved=True`` AND
    ``trivially_preserved=True`` (both sides empty / zero on this
    field — no data to validate the YAML's disposition claim against).
    See :data:`VAR_TRIVIAL_EMPTY`.
    """
    if record.get("preserved"):
        if record.get("trivially_preserved"):
            return "trivially_preserved", None
        return "preserved", None
    detail = {
        k: record.get(k)
        for k in ("source", "target", "drift", "source_count", "target_count")
        if k in record
    }
    return "drifted", detail or None


def _slice_dict_subfield(
    parent: dict[str, Any], subfield: str,
) -> dict[str, Any]:
    """Build a compact drift-detail snippet for a dict sub-field."""
    src = parent.get("source")
    tgt = parent.get("target")
    snippet: dict[str, Any] = {"subfield": subfield}
    if isinstance(src, dict):
        snippet["source"] = src.get(subfield)
    if isinstance(tgt, dict):
        snippet["target"] = tgt.get(subfield)
    elif tgt is None and isinstance(src, dict):
        snippet["target"] = None
    return snippet


def _slice_list_subfield(
    parent: dict[str, Any],
    subfield: str,
    *,
    equivalence: Callable[[dict[str, Any]], bool] | None = None,
    record_equivalence: Callable[[str, dict[str, Any]], bool] | None = None,
) -> dict[str, Any]:
    """Build a compact drift-detail snippet for a list sub-field — the
    per-record diffs filtered down to just the requested attribute.

    When an ``equivalence`` callable is provided, per-record diffs that
    satisfy it (e.g. vendor-correct LAG renames like ``ae1`` ↔
    ``Port-channel1``) are skipped so they don't appear in the
    drift_detail.  This keeps the slice honest: the
    ``per_record`` dict only carries diffs that actually drifted under
    the field's vendor-equivalence rules.
    """
    drift = parent.get("drift")
    snippet: dict[str, Any] = {"subfield": subfield}
    if not isinstance(drift, dict):
        # Wholesale list drift (count differs / all-dropped) — no
        # per-record detail to slice.  Preserve the summary string.
        snippet["drift_summary"] = drift
        return snippet
    per_record: dict[str, Any] = {}
    for record_key, record_diffs in drift.items():
        if not isinstance(record_diffs, dict):
            continue
        if subfield not in record_diffs:
            continue
        slice_ = record_diffs[subfield]
        if (
            equivalence is not None
            and isinstance(slice_, dict)
            and equivalence(slice_)
        ):
            continue
        if record_equivalence is not None and record_equivalence(
            record_key, record_diffs,
        ):
            continue
        per_record[record_key] = slice_
    if per_record:
        snippet["per_record"] = per_record
    return snippet


# ---------------------------------------------------------------------------
# Expectation YAML loading
# ---------------------------------------------------------------------------


def load_expectation_yamls() -> dict[tuple[str, str], dict[str, Any]]:
    """Read every ``<src>__<tgt>.yaml`` and return a dict keyed by
    ``(source_codec, target_codec)`` with the raw parsed YAML body.

    Files that don't match the ``<src>__<tgt>.yaml`` shape (e.g. a
    stray README) are skipped silently — schema validation lives in
    ``tools/load_cross_vendor_expectations.py``.
    """
    out: dict[tuple[str, str], dict[str, Any]] = {}
    if not EXPECTATIONS_DIR.is_dir():
        return out
    for path in sorted(EXPECTATIONS_DIR.glob("*.yaml")):
        stem = path.stem
        if "__" not in stem:
            continue
        src, tgt = stem.split("__", 1)
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            continue
        out[(src, tgt)] = data
    return out


# ---------------------------------------------------------------------------
# Per-cell reconciliation
# ---------------------------------------------------------------------------


def reconcile_cell(
    cell: dict[str, Any],
    expectation: dict[str, Any] | None,
) -> dict[str, Any]:
    """Reconcile one Phase 1 cell against its Phase 3 expectation YAML.

    Returns a record carrying:
    * ``fixture`` / ``source_codec`` / ``target_codec`` /
      ``fixture_kind`` — pass-through identifiers
    * ``expectation_yaml`` — the YAML path used (or ``None`` if missing)
    * ``field_variances`` — per-YAML-field variance classification
    * ``summary`` — count of each variance class + total fields
    * ``cell_status`` — pass-through from Phase 1's WARN / OK / RENDER /
      PARSE / SOURCE classification, so downstream filters can skip
      cells that didn't even render
    """
    src = cell["source_codec"]
    tgt = cell["target_codec"]
    out: dict[str, Any] = {
        "fixture": cell["fixture"],
        "source_codec": src,
        "target_codec": tgt,
        "fixture_kind": cell.get("fixture_kind", "real"),
        "render_status": cell.get("render_status"),
        "roundtrip_parse_status": cell.get("roundtrip_parse_status"),
    }
    pair_yaml_path = (
        f"tests/fixtures/cross_vendor_expectations/{src}__{tgt}.yaml"
    )
    out["expectation_yaml"] = pair_yaml_path if expectation else None

    if expectation is None:
        out["expectation_missing"] = True
        out["field_variances"] = {}
        out["summary"] = dict.fromkeys(ALL_VARIANCES, 0) | {
            "fields_total": 0,
        }
        return out

    field_disposition = cell.get("field_disposition") or {}
    if cell.get("render_status") != "ok" or cell.get(
        "roundtrip_parse_status",
    ) != "ok":
        # Render or parse failed — there's no field_disposition to
        # reconcile against.  Mark the cell explicitly and emit empty
        # field_variances so downstream consumers can filter.
        out["non_ok_status"] = True
        out["field_variances"] = {}
        out["summary"] = dict.fromkeys(ALL_VARIANCES, 0) | {
            "fields_total": 0,
        }
        return out

    per_field = expectation.get("per_field_expectation") or {}
    carriers = frozenset(
        p for p in (cell.get("sub_interface_ports") or ())
        if isinstance(p, str)
    )
    mac_vrfs = frozenset(
        n for n in (cell.get("mac_vrfs_of_no_vlan") or ())
        if isinstance(n, str)
    )
    field_variances: dict[str, Any] = {}
    counts: Counter[str] = Counter()
    severity_counts: Counter[str] = Counter()
    missing_in_phase1 = 0
    # Track which list-parents have already had a sub-field claim the
    # structural-drift signal in this cell.  Subsequent sub-fields of
    # the SAME parent that drifted PURELY because of the wholesale
    # list-length signal get reclassified as STRUCTURAL_ONLY rather
    # than amplifying the count-drift across N per-field keys.  Each
    # entry maps parent-list name -> the YAML key that "owns" the
    # structural signal (kept for cross-references in the per-record
    # JSON, useful when an investigator wants to find the canonical
    # CODEC_BUG entry that this STRUCTURAL_ONLY entry is shadowing).
    structural_parent_claimed: dict[str, str] = {}

    for yaml_field_key, entry in per_field.items():
        if not isinstance(entry, dict):
            continue
        expected = entry.get("disposition")
        if expected not in (
            "good", "lossy", "unsupported", "not_applicable",
        ):
            continue
        actual, drift_detail = actual_disposition(
            field_disposition, yaml_field_key,
        )
        if actual == "missing":
            # The audited canonical field doesn't appear in this
            # cell's Phase 1 dispositions at all.  This shouldn't
            # happen (every audited top-level field is always present
            # in field_disposition) — flag it but don't crash.
            missing_in_phase1 += 1
            field_variances[yaml_field_key] = {
                "actual": "missing",
                "expected": expected,
                "variance": "MISSING_PHASE1",
                "severity": "low",
            }
            continue
        variance, severity = derive_variance(actual, expected)

        # Structural-only collapse — only applies to drifted list
        # sub-fields where the underlying drift is purely a wholesale
        # list-length / list-dropped string (no per-record dict).  Real
        # per-field drift carries a ``per_record`` slice in
        # drift_detail and is left untouched; structural-only
        # drift_detail carries a ``drift_summary`` string and is
        # collapsed to a single entry per (cell, parent-list).
        if (
            actual == "drifted"
            and "[]." in yaml_field_key
            and isinstance(drift_detail, dict)
            and isinstance(drift_detail.get("drift_summary"), str)
            and "per_record" not in drift_detail
        ):
            parent_name = yaml_field_key.split("[].", 1)[0]
            if parent_name in structural_parent_claimed:
                # Another sub-field already carried the structural
                # signal for this parent — collapse this one to
                # STRUCTURAL_ONLY so it doesn't multiply the count.
                variance = VAR_STRUCTURAL_ONLY
                severity = "low"
                drift_detail = dict(drift_detail)
                drift_detail["structural_owner"] = (
                    structural_parent_claimed[parent_name]
                )
            else:
                structural_parent_claimed[parent_name] = yaml_field_key

        # Capability-aware reclassification (v0.2.0 anycast / VARP surface).
        # A CODEC_BUG on an address field whose per-record drift is confined
        # to the anycast-gateway companion attributes is EXPECTED when the
        # TARGET codec's capability matrix declares the anycast path
        # unsupported / lossy.  The matrix is the source of truth; this
        # corrects the per-pair YAML's inability to say "good EXCEPT the
        # anycast sub-attribute".  Never fires on the wholesale structural
        # drift string (which has no ``per_record``), nor on real ip /
        # prefix / secondary drift (which fails the companion-only check).
        if (
            variance == VAR_CODEC_BUG
            and "[]." in yaml_field_key
            and yaml_field_key.split("[].", 1)[1]
            in ("ipv4_addresses", "ipv6_addresses")
            and isinstance(drift_detail, dict)
            and _drift_is_anycast_companion_only(drift_detail)
        ):
            family = (
                "ipv4"
                if yaml_field_key.endswith("ipv4_addresses")
                else "ipv6"
            )
            anycast_decl = _target_anycast_declaration(tgt, family)
            if anycast_decl in ("unsupported", "lossy"):
                variance = (
                    VAR_EXPECTED_UNSUPPORTED
                    if anycast_decl == "unsupported"
                    else VAR_EXPECTED_LOSSY
                )
                severity = "ok"
                drift_detail = dict(drift_detail)
                drift_detail["reclassified_from"] = VAR_CODEC_BUG
                drift_detail["reclassified_reason"] = (
                    f"drift confined to anycast-gateway companion "
                    f"(virtual_gateway_*); target {tgt!r} declares the "
                    f"anycast capability path {anycast_decl}"
                )

        # Capability-aware reclassification: an address beside
        # sub-interfaces.  A CODEC_BUG on an interface address field whose
        # every per-record drift is an interface another is a sub-interface
        # of (the mesh's ``sub_interface_ports``), every address of it gone,
        # is EXPECTED when the TARGET's matrix declares
        # /interfaces/interface/address-beside-sub-interfaces unsupported /
        # lossy.  A record of another interface, or one the target kept an
        # address of, leaves the CODEC_BUG as it was.
        if (
            variance == VAR_CODEC_BUG
            and yaml_field_key
            in ("interfaces[].ipv4_addresses", "interfaces[].ipv6_addresses")
            and isinstance(drift_detail, dict)
            and _drift_is_on_sub_interface_ports(drift_detail, carriers)
        ):
            beside_decl = _target_path_declaration(
                tgt, _ADDRESS_BESIDE_SUB_INTERFACES,
            )
            if beside_decl in ("unsupported", "lossy"):
                variance = (
                    VAR_EXPECTED_UNSUPPORTED
                    if beside_decl == "unsupported"
                    else VAR_EXPECTED_LOSSY
                )
                severity = "ok"
                drift_detail = dict(drift_detail)
                drift_detail["reclassified_from"] = VAR_CODEC_BUG
                drift_detail["reclassified_reason"] = (
                    f"drift confined to the addresses of interfaces another "
                    f"is a sub-interface of; target {tgt!r} declares "
                    f"{_ADDRESS_BESIDE_SUB_INTERFACES} {beside_decl}"
                )

        # Capability-aware reclassification: the route distinguisher and
        # route targets of a MAC-VRF no VLAN is called after (the mesh's
        # ``mac_vrfs_of_no_vlan``), each gone whole, onto a target whose
        # matrix declares them unsupported.  A record of a VRF among them
        # leaves the CODEC_BUG as it was.
        if (
            variance == VAR_CODEC_BUG
            and yaml_field_key in _FIELDS_OF_AN_EVPN_INSTANCE
            and isinstance(drift_detail, dict)
            and _drift_is_on_mac_vrfs_of_no_vlan(drift_detail, mac_vrfs)
            and _target_path_declaration(tgt, _MAC_VRF_OF_NO_VLAN)
            == "unsupported"
        ):
            variance = VAR_EXPECTED_UNSUPPORTED
            severity = "ok"
            drift_detail = dict(drift_detail)
            drift_detail["reclassified_from"] = VAR_CODEC_BUG
            drift_detail["reclassified_reason"] = (
                f"drift confined to MAC-VRFs no VLAN of the source is called "
                f"after; target {tgt!r} declares {_MAC_VRF_OF_NO_VLAN} "
                f"unsupported"
            )

        record: dict[str, Any] = {
            "actual": actual,
            "expected": expected,
            "variance": variance,
            "severity": severity,
        }
        if drift_detail:
            record["drift_detail"] = drift_detail
        field_variances[yaml_field_key] = record
        counts[variance] += 1
        severity_counts[severity] += 1

    # One LAG has what is another's (Phase 1's ``lag_differences``).  No
    # expectation covers that: a pair's ``lossy`` says what a target has
    # no form for, not that the VLANs of one LAG may be on its neighbour.
    lag_differences = (field_disposition.get("lags") or {}).get("lag_differences")
    if lag_differences:
        field_variances[LAG_DIFFERENCES] = {
            "actual": "drifted",
            "expected": "good",
            "variance": VAR_CODEC_BUG,
            "severity": "high",
            "drift_detail": {"differences": lag_differences},
        }
        counts[VAR_CODEC_BUG] += 1
        severity_counts["high"] += 1

    summary = {v: counts.get(v, 0) for v in ALL_VARIANCES}
    summary["fields_total"] = sum(counts.values())
    summary["missing_in_phase1"] = missing_in_phase1
    summary["severity_high"] = severity_counts.get("high", 0)
    summary["severity_medium"] = severity_counts.get("medium", 0)
    summary["severity_low"] = severity_counts.get("low", 0)
    summary["severity_ok"] = severity_counts.get("ok", 0)

    out["field_variances"] = field_variances
    out["summary"] = summary
    return out


# ---------------------------------------------------------------------------
# Run orchestration
# ---------------------------------------------------------------------------


def latest_mesh_run() -> Path:
    """Return the most recently modified ``*.json`` in
    ``_cross_mesh_runs/``.  Raises ``FileNotFoundError`` if none exist.
    """
    if not CROSS_MESH_RUNS_DIR.is_dir():
        raise FileNotFoundError(
            f"Cross-mesh runs dir does not exist: {CROSS_MESH_RUNS_DIR}.  "
            f"Run `python tools/run_full_mesh.py` first to generate one."
        )
    candidates = sorted(
        CROSS_MESH_RUNS_DIR.glob("*.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        raise FileNotFoundError(
            f"No JSON runs in {CROSS_MESH_RUNS_DIR}.  "
            f"Run `python tools/run_full_mesh.py` first."
        )
    return candidates[0]


def run_reconciliation(mesh_json_path: Path) -> dict[str, Any]:
    """Read the Phase 1 mesh JSON + every Phase 3 YAML, reconcile, and
    return the structured result.
    """
    mesh = json.loads(mesh_json_path.read_text(encoding="utf-8"))
    expectations = load_expectation_yamls()

    started = datetime.now(UTC).isoformat(timespec="seconds")
    cells_out: list[dict[str, Any]] = []
    intra_vendor_cells: list[dict[str, str]] = []
    cells_without_yaml: list[dict[str, str]] = []

    for cell in mesh.get("cells", []):
        src = cell["source_codec"]
        tgt = cell["target_codec"]
        key = (src, tgt)
        expectation = expectations.get(key)
        if expectation is None:
            # Intra-vendor self-pairs (e.g. arista_eos -> arista_eos)
            # are expected to have no Phase 3 YAML — Phase 3 is
            # cross-vendor only.  Bucket those separately so a
            # genuinely missing cross-vendor YAML stays loud.
            if src == tgt:
                intra_vendor_cells.append({
                    "fixture": cell["fixture"],
                    "source_codec": src,
                    "target_codec": tgt,
                })
            else:
                cells_without_yaml.append({
                    "fixture": cell["fixture"],
                    "source_codec": src,
                    "target_codec": tgt,
                })
        cells_out.append(reconcile_cell(cell, expectation))

    aggregate = aggregate_counts(cells_out)
    severity_matrix = build_severity_matrix(cells_out)
    pair_codec_bug_counts = build_pair_codec_bug_counts(cells_out)

    return {
        "started_utc": started,
        # Display path only.  A mesh JSON handed in from outside the repo
        # tree (e.g. a pytest tmp_path when a CI guard reconciles an
        # in-memory mesh) isn't relative to _REPO_ROOT — fall back to the
        # bare filename rather than letting relative_to() raise.
        "mesh_json": (
            mesh_json_path.relative_to(_REPO_ROOT).as_posix()
            if mesh_json_path.is_relative_to(_REPO_ROOT)
            else mesh_json_path.name
        ),
        "mesh_run_started_utc": mesh.get("started_utc"),
        "cells_total": len(cells_out),
        "expectation_yamls_loaded": len(expectations),
        # Derived, never hardcoded: the coverage note below names which
        # codecs are blind, and a hand-maintained list there went stale the
        # moment the first cisco_nxos pair YAML landed (it kept asserting
        # zero coverage while the count beside it had already moved).
        "covered_codecs": sorted({c for pair in expectations for c in pair}),
        "all_codecs": sorted(
            {c["source_codec"] for c in cells_out}
            | {c["target_codec"] for c in cells_out}
        ),
        "intra_vendor_cells_skipped": intra_vendor_cells,
        "cells_without_expectation_yaml": cells_without_yaml,
        "aggregate": aggregate,
        "severity_matrix": severity_matrix,
        "pair_codec_bug_counts": pair_codec_bug_counts,
        "pair_drift_yaml_less": build_pair_drift_counts(
            mesh.get("cells", []), set(expectations)
        ),
        "cells": cells_out,
    }


def aggregate_counts(cells: list[dict[str, Any]]) -> dict[str, int]:
    """Sum every variance bucket across every cell."""
    agg: Counter[str] = Counter()
    fields_total = 0
    severity: Counter[str] = Counter()
    for cell in cells:
        s = cell.get("summary") or {}
        for v in ALL_VARIANCES:
            agg[v] += s.get(v, 0)
        fields_total += s.get("fields_total", 0)
        for sev in ("high", "medium", "low", "ok"):
            severity[sev] += s.get(f"severity_{sev}", 0)
    out = {v: agg.get(v, 0) for v in ALL_VARIANCES}
    out["fields_total"] = fields_total
    out["severity_high"] = severity["high"]
    out["severity_medium"] = severity["medium"]
    out["severity_low"] = severity["low"]
    out["severity_ok"] = severity["ok"]
    return out


def build_severity_matrix(
    cells: list[dict[str, Any]],
) -> dict[str, dict[str, int]]:
    """Per (source_codec, target_codec) cell — count of CODEC_BUG
    findings.  Returns nested dict: ``{src: {tgt: count, ...}, ...}``.
    Only counts the high-severity ``CODEC_BUG`` class — the matrix is
    designed to highlight the cells worth investigating in Phase 4b.
    """
    pair_counts: dict[tuple[str, str], int] = {}
    for cell in cells:
        s = cell.get("summary") or {}
        n = s.get(VAR_CODEC_BUG, 0)
        if n == 0:
            continue
        key = (cell["source_codec"], cell["target_codec"])
        pair_counts[key] = pair_counts.get(key, 0) + n
    out: dict[str, dict[str, int]] = {}
    for (src, tgt), n in pair_counts.items():
        out.setdefault(src, {})[tgt] = n
    return out


def build_pair_codec_bug_counts(
    cells: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Flat sorted list of (source, target, codec_bug_count) for the
    top-N renderer in the markdown report.
    """
    pair_counts: dict[tuple[str, str], int] = {}
    for cell in cells:
        s = cell.get("summary") or {}
        n = s.get(VAR_CODEC_BUG, 0)
        if n == 0:
            continue
        key = (cell["source_codec"], cell["target_codec"])
        pair_counts[key] = pair_counts.get(key, 0) + n
    out = [
        {"source_codec": src, "target_codec": tgt, "codec_bug_count": n}
        for (src, tgt), n in pair_counts.items()
    ]
    out.sort(key=lambda r: (-r["codec_bug_count"], r["source_codec"], r["target_codec"]))
    return out


def build_pair_drift_counts(
    mesh_cells: list[dict[str, Any]],
    yaml_pairs: set[tuple[str, str]],
) -> list[dict[str, Any]]:
    """Per (source, target) pair WITHOUT a Phase-3 expectation YAML: the
    total MECHANICALLY-drifted fields summed across the pair's cells (#14).

    Uses the Phase-1 mesh cell's ``summary.fields_drifted`` — the raw
    round-trip drift count, which exists independent of any expectation
    YAML.  (The RECONCILED disposition can't help here: a YAML-less cell
    has ``field_variances={}`` and its every field punts to ALIGNED /
    TRIVIAL_EMPTY, so the CODEC_BUG ratchet is structurally blind to these
    pairs — the 4 newest codecs' pairs + every same-vendor pair, ~723/1224
    cells.)  Pinning this coverage-independent drift total per pair against
    the committed baseline turns a regression that silently drops fields on
    an uncovered pair (e.g. arista -> cisco_nxos) from green into red, until
    a proper expectation YAML is authored (the long-term fix).
    """
    pair_drift: dict[tuple[str, str], int] = {}
    for cell in mesh_cells:
        key = (cell["source_codec"], cell["target_codec"])
        # YAML-covered pairs are already guarded by the CODEC_BUG ratchet.
        if key in yaml_pairs:
            continue
        drifted = (cell.get("summary") or {}).get("fields_drifted", 0)
        pair_drift[key] = pair_drift.get(key, 0) + drifted
    out = [
        {"source_codec": src, "target_codec": tgt, "drifted_total": n}
        for (src, tgt), n in pair_drift.items()
    ]
    out.sort(key=lambda r: (r["source_codec"], r["target_codec"]))
    return out


# ---------------------------------------------------------------------------
# Markdown skeleton
# ---------------------------------------------------------------------------


def render_skeleton_md(result: dict[str, Any]) -> str:
    """Render the top-level ``PHASE4_RECONCILIATION.md`` skeleton.

    Carries:
    * A reproducible provenance line (no wall-clock stamp — the git
      commit that updates the file is the provenance)
    * Aggregate variance counts (one row per VAR_* class)
    * Per-(source × target) severity matrix (CODEC_BUG count per cell)
    * Top codec-bug pairs (placeholder for Phase 4b investigation)
    * Cross-references back to the per-run JSON + Phase 1 + Phase 3
    """
    lines: list[str] = []
    lines.append("# Phase 4 — Cross-mesh fidelity reconciliation\n")
    lines.append(
        f"Generated by `tools/run_phase4_reconciliation.py`.  Reconciles "
        f"Phase 1 mechanical drift (the latest `tools/run_full_mesh.py` "
        f"run) against the {result['expectation_yamls_loaded']} per-pair "
        f"Phase 3 expectation YAMLs.  Provenance is the git commit that "
        f"updates this file, not a wall-clock stamp — regeneration is "
        f"byte-reproducible for a given tree.\n"
    )
    lines.append(
        f"Total cells reconciled: **{result['cells_total']}**.  Each "
        f"cell carries one ``field_variances`` entry per audited "
        f"canonical field present in its pair YAML.\n"
    )
    intra_n = len(result.get("intra_vendor_cells_skipped", []))
    if intra_n:
        lines.append(
            f"Intra-vendor self-pairs skipped (no Phase 3 YAML — by "
            f"design, Phase 3 is cross-vendor only): **{intra_n}** "
            f"cell(s).  Their fields show up in the per-run JSON with "
            f"empty ``field_variances``.\n"
        )
    if result.get("cells_without_expectation_yaml"):
        n = len(result["cells_without_expectation_yaml"])
        m = result.get("expectation_yamls_loaded", 0)
        total = result.get("cells_total", 0)
        covered = result.get("covered_codecs") or []
        every = result.get("all_codecs") or []
        blind = [c for c in every if c not in set(covered)]
        blind_txt = (
            f"**{' / '.join(blind)} have ZERO expectation coverage** as "
            f"both source and target, so any drift into or out of "
            f"{'those codecs' if len(blind) > 1 else 'that codec'} is "
            f"structurally invisible to this residual.  "
            if blind else
            "Every codec now has at least one pair YAML, so no codec is "
            "wholly invisible to this residual — though individual PAIRS "
            "may still lack one.  "
        )
        lines.append(
            f"**Coverage note:** {n} cross-vendor cell(s) have no matching "
            f"pair YAML.  The {m} expectation YAMLs cover a "
            f"{len(covered)}-codec subset ({len(covered)} of the "
            f"{len(every)} codecs); {blind_txt}"
            f"That makes these {n} of {total} cells expected, NOT a "
            f"missing-files error — the headline residual is computed over "
            f"the covered subset, not the full mesh.  Detail in the "
            f"per-run JSON.\n"
        )

    lines.append("## Aggregate variance counts\n")
    agg = result["aggregate"]
    lines.append("| Variance class | Count | Severity |")
    lines.append("|---|---:|---|")
    severity_for: dict[str, str] = {
        VAR_ALIGNED: "ok",
        VAR_EXPECTED_LOSSY: "ok",
        VAR_EXPECTED_UNSUPPORTED: "ok",
        VAR_METHODOLOGY_UNDER: "low/medium",
        VAR_METHODOLOGY_OVER: "low",
        VAR_CODEC_BUG: "**high**",
        VAR_STRUCTURAL_ONLY: "low",
        VAR_TRIVIAL_EMPTY: "ok",
    }
    for v in ALL_VARIANCES:
        lines.append(f"| {v} | {agg.get(v, 0)} | {severity_for[v]} |")
    lines.append(f"| **Total field-cells classified** | **{agg.get('fields_total', 0)}** | |")
    lines.append("")
    lines.append(
        "Severity roll-up: "
        f"{agg.get('severity_high', 0)} high, "
        f"{agg.get('severity_medium', 0)} medium, "
        f"{agg.get('severity_low', 0)} low, "
        f"{agg.get('severity_ok', 0)} ok.\n"
    )

    lines.append("## Per-cell matrix — CODEC_BUG counts\n")
    lines.append(
        "Each cell shows the number of CODEC_BUG (drifted-where-docs-"
        "say-good) findings summed across every fixture in that "
        "(source codec, target codec) pair.  Empty cells = zero "
        "high-severity findings (could still have lower-severity "
        "variance — see per-cell JSON).  Diagonal cells are intra-"
        "vendor round-trips and should normally be zero.\n"
    )
    matrix = result["severity_matrix"]
    targets = sorted({
        tgt
        for tgt_map in matrix.values()
        for tgt in tgt_map
    } | _all_target_codecs(result))
    sources = sorted(set(matrix.keys()) | _all_source_codecs(result))
    if not sources or not targets:
        lines.append("(no CODEC_BUG findings across any cell)\n")
    else:
        header = ["src ↓ / tgt →", *targets]
        lines.append("| " + " | ".join(header) + " |")
        lines.append("|" + "|".join(["---"] * len(header)) + "|")
        for src in sources:
            row = [src]
            for tgt in targets:
                n = matrix.get(src, {}).get(tgt, 0)
                row.append(str(n) if n else "")
            lines.append("| " + " | ".join(row) + " |")
        lines.append("")

    lines.append("## Top codec-bug pairs (severity=high)\n")
    lines.append(
        "Ordered by total CODEC_BUG findings across every fixture in "
        "the (source → target) pair.  Phase 4b investigation agents "
        "will fill in per-vendor findings reports under "
        "``tests/fixtures/real/phase4_findings_<source_vendor>.md`` — "
        "this skeleton just lists the pairs that need investigation.\n"
    )
    pairs = result["pair_codec_bug_counts"]
    if not pairs:
        lines.append("No pairs with CODEC_BUG findings — every drifted "
                     "field aligned with a documented expectation.\n")
    else:
        lines.append("| Rank | Source codec | Target codec | Σ CODEC_BUG |")
        lines.append("|---:|---|---|---:|")
        for rank, rec in enumerate(pairs[:20], start=1):
            lines.append(
                f"| {rank} | {rec['source_codec']} | "
                f"{rec['target_codec']} | {rec['codec_bug_count']} |"
            )
        lines.append("")
        lines.append(
            "(Top 20 shown.  Full list in the per-run JSON's "
            "``pair_codec_bug_counts`` array.)\n"
        )

    lines.append("## Per-vendor findings reports — Phase 4b placeholder\n")
    lines.append(
        "This section is populated by Phase 4b investigation agents.  "
        "Each agent reads the per-run JSON in "
        "``tests/fixtures/real/_phase4_runs/`` for its assigned source "
        "vendor and produces a "
        "``tests/fixtures/real/phase4_findings_<source_vendor>.md`` "
        "with per-CODEC_BUG triage notes (fixture path, target codec, "
        "field, drift detail, suspected root cause, suggested fix or "
        "expectation-YAML correction).\n"
    )

    lines.append("## See also\n")
    lines.append(
        "- ``tools/run_phase4_reconciliation.py`` — generation script "
        "(its module docstring defines every variance class, including "
        "the structural-collapse rule that produces "
        "``STRUCTURAL_ONLY`` entries)\n"
        "- ``tests/fixtures/real/_phase4_runs/`` — per-run JSON outputs. "
        "A SLIM ``latest.json`` (full aggregates + only the high-severity "
        "CODEC_BUG 'investigate first' cells) is committed for Phase 4b "
        "agents; every FULL per-run JSON (incl. the ok-severity bulk) is "
        "gitignored — regenerate locally for the complete cell set\n"
        "- ``tests/fixtures/cross_vendor_expectations/`` — Phase 3 "
        "vendor-doc-grounded expectations (56 pair YAMLs)\n"
        "- ``tests/fixtures/real/CROSS_MESH_RESULTS.md`` — Phase 1 "
        "mechanical drift matrix (the input this report joins against)\n"
        "- ``tools/run_full_mesh.py`` — Phase 1 generator\n"
        "- ``tests/fixtures/real/user_smoke_findings.md`` — operator-"
        "spotted issues + methodology improvements (incl. the 2026-05-03 "
        "structural-collapse comparator fix)\n"
    )
    return "\n".join(lines) + "\n"


def _all_source_codecs(result: dict[str, Any]) -> set[str]:
    return {c["source_codec"] for c in result["cells"]}


def _all_target_codecs(result: dict[str, Any]) -> set[str]:
    return {c["target_codec"] for c in result["cells"]}


# ---------------------------------------------------------------------------
# IO helpers
# ---------------------------------------------------------------------------


def _slim_for_commit(result: dict[str, Any]) -> dict[str, Any]:
    """Return a slim copy of *result* for the committed ``latest.json``
    mirror: full top-level metadata (aggregate counts, severity matrix,
    pair-codec-bug counts) but only the **high-severity ``CODEC_BUG``**
    cells — the Phase 4b "investigate first" set the docstring's variance
    table points agents at first.

    Everything lower-severity (``EXPECTED_*`` / ``ALIGNED`` /
    ``TRIVIAL_EMPTY`` at ``ok``; methodology over-claims at low/medium;
    ``STRUCTURAL_ONLY`` at low) is the bulk of the full file and the
    source of the multi-100k-line churn every fixture-corpus regen
    otherwise adds to the committed artifact — it is elided here.  Its
    *counts* survive in the full top-level ``aggregate`` block, so the
    summary stays complete; only the lower-severity per-cell DETAIL moves
    to the gitignored ``<timestamp>.json`` beside this file (regenerate
    with ``tools/run_phase4_reconciliation.py`` for the complete set).
    The elision is recorded under ``latest_json_slimmed`` so the
    committed file is self-documenting and never silently truncated.
    """
    cells = result.get("cells", [])
    actionable = [
        c
        for c in cells
        if (c.get("summary") or {}).get("severity_high", 0)
    ]
    slim = dict(result)
    slim["cells"] = actionable
    slim["latest_json_slimmed"] = {
        "note": (
            "Committed mirror — high-severity CODEC_BUG cells only (the "
            "Phase 4b 'investigate first' set).  Lower-severity "
            "methodology / structural / ok cells are summarised in the "
            "full top-level `aggregate` block above; their per-cell "
            "detail is in the gitignored <timestamp>.json beside this "
            "file (regenerate with tools/run_phase4_reconciliation.py)."
        ),
        "filter": "summary.severity_high > 0  (CODEC_BUG cells)",
        "cells_committed": len(actionable),
        "cells_total_in_run": len(cells),
    }
    return slim


def write_json(result: dict[str, Any], *, write_baseline: bool = False) -> Path:
    """Write the reconciliation result to two files:

    * ``<timestamp>.json`` — the FULL per-run archive: every cell,
      including the ``ok``-severity ``ALIGNED`` / ``EXPECTED_*`` /
      ``TRIVIAL_EMPTY`` bulk.  Gitignored (operator scratch / full local
      fidelity).
    * ``latest.json``      — a SLIM, committed mirror produced by
      :func:`_slim_for_commit`: full top-level aggregates + matrix +
      pair-counts, but only the high-severity ``CODEC_BUG``
      ("investigate first") cells.  Committed so the
      ``phase4_findings_<vendor>.md``
      docs keep a stable, linkable raw-data source WITHOUT the
      multi-100k-line churn the full cell list adds to every
      fixture-corpus regen.  Self-documents its filter under
      ``latest_json_slimmed``.

    Returns the timestamped path (the canonical "this run" identifier).
    ``latest.json`` is the SLIM committed baseline mirror; it is rewritten
    ONLY when ``write_baseline=True`` (CLI ``--write-baseline``).  By
    default it is left untouched so a contributor running this tool to
    inspect drift does not silently move the committed fidelity ratchet the
    cross-mesh CI guard pins against (Tests-T1).
    """
    PHASE4_RUNS_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_path = PHASE4_RUNS_DIR / f"{timestamp}.json"
    out_path.write_text(
        json.dumps(result, indent=2, default=str), encoding="utf-8",
    )
    if write_baseline:
        latest_path = PHASE4_RUNS_DIR / "latest.json"
        latest_path.write_text(
            json.dumps(_slim_for_commit(result), indent=2, default=str),
            encoding="utf-8",
        )
    return out_path


def write_skeleton(body: str, *, write_baseline: bool = False) -> Path | None:
    """Write the committed ``PHASE4_RECONCILIATION.md`` skeleton — ONLY when
    ``write_baseline=True``.  Like ``latest.json`` it is a committed
    artifact, so a default (inspect-only) run leaves it untouched and this
    returns ``None`` (Tests-T1)."""
    if not write_baseline:
        return None
    PHASE4_REPORT_PATH.write_text(body, encoding="utf-8")
    return PHASE4_REPORT_PATH


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Reconcile the latest Phase 1 mechanical drift JSON against "
            "the Phase 3 per-pair expectation YAMLs."
        ),
    )
    parser.add_argument(
        "--mesh-json",
        type=Path,
        default=None,
        help=(
            "Path to a specific Phase 1 cross-mesh JSON.  If omitted, "
            "the most recent file under "
            "tests/fixtures/real/_cross_mesh_runs/ is used."
        ),
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress progress prints; only emit the final JSON path.",
    )
    parser.add_argument(
        "--write-baseline",
        action="store_true",
        help=(
            "Overwrite the COMMITTED baseline artifacts "
            "(tests/fixtures/real/_phase4_runs/latest.json and "
            "tests/fixtures/real/PHASE4_RECONCILIATION.md).  Default: leave "
            "them untouched and write only the gitignored timestamped run, "
            "so inspecting drift never silently moves the fidelity ratchet "
            "the cross-mesh CI guard pins against."
        ),
    )
    args = parser.parse_args(argv)

    if args.mesh_json is None:
        mesh_json_path = latest_mesh_run()
    else:
        mesh_json_path = args.mesh_json
        if not mesh_json_path.is_file():
            print(
                f"ERROR: --mesh-json {mesh_json_path} does not exist",
                file=sys.stderr,
            )
            return 2

    if not args.quiet:
        print(
            f"Reconciling against {mesh_json_path.name}...",
            file=sys.stderr,
        )

    result = run_reconciliation(mesh_json_path)
    json_path = write_json(result, write_baseline=args.write_baseline)
    body = render_skeleton_md(result)
    md_path = write_skeleton(body, write_baseline=args.write_baseline)

    if not args.quiet:
        agg = result["aggregate"]
        print(
            f"Reconciled {result['cells_total']} cells "
            f"({agg.get('fields_total', 0)} field-cells classified):",
            file=sys.stderr,
        )
        for v in ALL_VARIANCES:
            print(f"  {v:30s} {agg.get(v, 0)}", file=sys.stderr)
        print(f"Wrote JSON to {json_path}", file=sys.stderr)
        if md_path is not None:
            print(f"Wrote skeleton to {md_path}", file=sys.stderr)
        else:
            print(
                "Baseline artifacts (latest.json + PHASE4_RECONCILIATION.md) "
                "left untouched; pass --write-baseline to refresh them.",
                file=sys.stderr,
            )

    print(json_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
