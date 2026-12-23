"""CI guard: the cross-vendor mesh fidelity + honesty baseline.

Runs the full committed-fixture mesh (``tools/run_full_mesh``) and the
Phase-4 reconciliation (``tools/run_phase4_reconciliation``) IN-PROCESS
and asserts the fidelity/honesty properties don't regress against the
committed baseline (``tests/fixtures/real/_phase4_runs/latest.json``):

* reparse of a codec's OWN render never crashes (an absolute invariant —
  the exact class of regression #229 was, but locked in across every
  committed fixture × target pair rather than one endpoint),
* render failures stay within a documented allowlist (a new render crash
  on the committed corpus is a codec regression),
* the reconciled high-severity ``CODEC_BUG`` count doesn't exceed the
  baseline (the confusion-matrix fidelity ratchet),
* no NEW codec-bug ``(source, target)`` pair appears, and
* no YAML-less pair's raw mechanical drift exceeds the baseline — the
  coverage ratchet that catches regressions on the ~723/1224 cells the
  CODEC_BUG ratchet is structurally blind to (#14).

This turns the manual ``python tools/run_full_mesh.py`` +
``run_phase4_reconciliation.py`` dogfood loop into a permanent CI
invariant.  When a codec bug is legitimately fixed (``CODEC_BUG`` drops)
or the fixture corpus changes, regenerate ``latest.json`` to ratchet the
baseline: ``python tools/run_phase4_reconciliation.py --write-baseline``
overwrites the committed ``latest.json`` (a bare run leaves it untouched
so inspecting drift never silently moves the baseline — Tests-T1).  The
absolute ceiling in :data:`_ABSOLUTE_CODEC_BUG_CEILING` below is the
non-self-referential backstop: raising the committed baseline still
cannot lift ``CODEC_BUG`` past that hard literal without editing it here.

Runtime: the mesh is ~1200 cells / ~7s in-process — heavier than a unit
test, hence ``integration``.  It writes NO timestamped JSON (calls the
in-memory ``run_full_mesh()`` directly, not the CLI ``main``).
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from collections import Counter
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.integration

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BASELINE_PATH = (
    _REPO_ROOT / "tests" / "fixtures" / "real" / "_phase4_runs" / "latest.json"
)

# Render failures EXPECTED on the committed corpus, keyed by
# (source_codec, target_codec, fixture_basename) — NOT pair-only (#36): a
# pair-scoped allowlist let a regression that crashed on any of the 12
# committed REAL vyos captures hide inside an allowlisted (vyos, target) pair.
# Every committed cell renders OK on current main, so this is empty; scope any
# genuinely render-incapable cell here BY BASENAME (e.g. the vyos synthetic
# kitchen-sink on a target lacking a render path) rather than a whole pair.
_ALLOWED_RENDER_FAILURES: set[tuple[str, str, str]] = set()


def _load_tool(mod_name: str, rel_path: str):
    """Import a ``tools/*.py`` runner without making ``tools/`` a package
    (mirrors the pattern in tests/unit/audit)."""
    path = _REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def mesh_and_recon(tmp_path_factory):
    """Run the mesh + reconciliation ONCE for the whole module."""
    rfm = _load_tool("run_full_mesh_ciguard", "tools/run_full_mesh.py")
    recon = _load_tool(
        "run_phase4_reconciliation_ciguard", "tools/run_phase4_reconciliation.py"
    )
    mesh = rfm.run_full_mesh()
    # run_reconciliation reads a mesh JSON off disk; hand it an in-repo-free
    # tmp path (the robust relative_to fallback handles the display path).
    mesh_json = tmp_path_factory.mktemp("ciguard") / "mesh.json"
    mesh_json.write_text(json.dumps(mesh), encoding="utf-8")
    result = recon.run_reconciliation(mesh_json)
    return mesh, result


@pytest.fixture(scope="module")
def baseline():
    return json.loads(_BASELINE_PATH.read_text(encoding="utf-8"))


def _fixture_name(cell: dict) -> str:
    return Path(cell["fixture"]).name


def test_reparse_of_own_render_never_crashes(mesh_and_recon):
    """Every cell whose render succeeded must reparse without crashing —
    ``roundtrip_parse_status`` is only ever ``ok`` or ``skipped`` (skipped
    tracks the render failures).  A codec that emits config its own parser
    can't read (e.g. an out-of-range value, the #229 class) turns this red."""
    mesh, _ = mesh_and_recon
    crashed = [
        c for c in mesh["cells"]
        if c["roundtrip_parse_status"] not in ("ok", "skipped")
    ]
    assert not crashed, (
        "reparse of the codec's own render crashed for:\n"
        + "\n".join(
            f"  {c['source_codec']} -> {c['target_codec']} "
            f"[{_fixture_name(c)}]: {c['roundtrip_parse_status']}"
            for c in crashed[:15]
        )
    )


def test_render_failures_within_allowlist(mesh_and_recon):
    """Render failures on the committed corpus stay within the documented
    allowlist; a new (source, target) render crash is a codec regression."""
    mesh, _ = mesh_and_recon
    failing = {
        (c["source_codec"], c["target_codec"], _fixture_name(c))
        for c in mesh["cells"]
        if c["render_status"] != "ok"
    }
    new = failing - _ALLOWED_RENDER_FAILURES
    assert not new, (
        f"new render failure(s) beyond the allowlist: {sorted(new)}. "
        "If intentional, add the (source, target, fixture) triple to "
        "_ALLOWED_RENDER_FAILURES with a reason; otherwise it's a codec "
        "render regression."
    )


def test_codec_bug_count_within_baseline(mesh_and_recon, baseline):
    """The reconciled high-severity CODEC_BUG count must not exceed the
    committed baseline.  Uses ``<=`` so a legitimate FIX (fewer bugs)
    passes — ratchet latest.json down when that happens."""
    _, result = mesh_and_recon
    live = result["aggregate"]["CODEC_BUG"]
    base = baseline["aggregate"]["CODEC_BUG"]
    assert live <= base, (
        f"cross-vendor CODEC_BUG count regressed: live={live} > baseline={base}.\n"
        f"live pairs: {result['pair_codec_bug_counts']}\n"
        "A previously-good field now drifts on the committed corpus — "
        "investigate the new pair before re-baselining."
    )


def test_methodology_issue_buckets_within_baseline(mesh_and_recon, baseline):
    """The honesty-debt buckets must not exceed the committed baseline (Fid-F7).

    ``METHODOLOGY_ISSUE_under`` = (preserved, lossy/unsupported): the
    expectation over-declares a loss the render doesn't actually incur on the
    corpus.  ``METHODOLOGY_ISSUE_over`` = (drifted, not_applicable): the
    expectation under-declares — a field the source populates and the target
    drops is mislabelled 'structurally absent'.  Both are honesty debt that
    should only SHRINK: a promotion sweep (Fid-F7) or a
    ``not_applicable``→``unsupported`` fix lowers them, and ``<=`` lets that
    pass.  A new wire-up that lands a parse/render half WITHOUT flipping the
    source-side disposition YAML grows ``METHODOLOGY_under`` (the exact
    unpinned drift Fid-F7 flagged — 908→922→926 across the promotion wave)
    and turns this red, forcing the honesty flip to ship WITH the wire-up
    rather than accrete as silent, unaudited debt.  When a bucket legitimately
    moves, regenerate the baseline consciously
    (``tools/run_phase4_reconciliation.py --write-baseline``)."""
    _, result = mesh_and_recon
    for bucket in ("METHODOLOGY_ISSUE_under", "METHODOLOGY_ISSUE_over"):
        live = result["aggregate"][bucket]
        base = baseline["aggregate"][bucket]
        assert live <= base, (
            f"{bucket} regressed: live={live} > baseline={base}.\n"
            "The expectation-vs-reality mismatch debt grew — a wire-up likely "
            "landed a parse/render half without flipping the source-side "
            "disposition YAML (METHODOLOGY_under), or a not_applicable "
            "disposition now hides a real drop (METHODOLOGY_over).  Flip the "
            "stale disposition(s) in the same change, or re-baseline "
            "consciously (tools/run_phase4_reconciliation.py --write-baseline)."
        )


# The absolute, human-audited ceiling on cross-vendor CODEC_BUG cells.
# UNLIKE test_codec_bug_count_within_baseline (which compares against the
# committed latest.json — a file run_phase4_reconciliation.py rewrites when
# passed --write-baseline), this is a hard literal the reconciliation tool
# cannot move.  Together they close the self-referential loop: regenerating
# the baseline can never lift CODEC_BUG past this line without a human
# editing it here.  Lower it (never raise) as the residual tail is triaged
# down; it stood at 5 as of HEAD-review Fid-F2, at 4 once a trap
# host's own community was read, at 2 once an EOS ``ip address
# virtual`` was the interface's own address, on its VLAN's record too,
# and at 0 once a tree said which address of an interface is primary.
_ABSOLUTE_CODEC_BUG_CEILING = 0


def test_codec_bug_count_within_absolute_ceiling(mesh_and_recon):
    """(Tests-T1) A CONSTANT-pinned ceiling, independent of the committed
    latest.json baseline, so regenerating the baseline can never silently
    ratchet CODEC_BUG upward — only a human edit to the literal can."""
    _, result = mesh_and_recon
    live = result["aggregate"]["CODEC_BUG"]
    assert live <= _ABSOLUTE_CODEC_BUG_CEILING, (
        f"cross-vendor CODEC_BUG count {live} exceeds the absolute ceiling "
        f"{_ABSOLUTE_CODEC_BUG_CEILING}.  Either a real regression, or the "
        f"residual tail genuinely grew — raise the literal here ONLY after "
        f"triaging each pair.\nlive pairs: {result['pair_codec_bug_counts']}"
    )


def test_cross_mesh_results_md_reproduces(mesh_and_recon):
    """(Fid-F1) The committed ``CROSS_MESH_RESULTS.md`` must byte-reproduce
    from the current tree.  The file's own header promises this ("a
    non-empty ``git diff`` here means real drift, not a new run time"), yet
    it silently went stale for the entire #224..#356 promotion wave because
    render-side codec changes skipped the ``--matrix`` regen (the review's
    Fid-F1).  This pins the contract: ``render_matrix_md`` over the same
    in-process mesh the other guards use must equal the committed file.
    Regenerate + commit with ``python tools/run_full_mesh.py --matrix``."""
    rfm = _load_tool("run_full_mesh_ciguard", "tools/run_full_mesh.py")
    mesh, _ = mesh_and_recon
    rendered = rfm.render_matrix_md(mesh)
    committed = (
        _REPO_ROOT / "tests" / "fixtures" / "real" / "CROSS_MESH_RESULTS.md"
    ).read_text(encoding="utf-8")
    # ``splitlines()`` normalises the committed file's CRLF against the
    # renderer's ``\n`` joins, so the assert catches content drift, not the
    # git-checkout line-ending policy.
    assert rendered.splitlines() == committed.splitlines(), (
        "CROSS_MESH_RESULTS.md is stale vs the current mesh render — "
        "regenerate with `python tools/run_full_mesh.py --matrix` and commit "
        "(doc-only).  A non-empty diff here means real render drift the "
        "committed matrix no longer reflects."
    )


def test_no_new_codec_bug_pairs(mesh_and_recon, baseline):
    """No NEW codec-bug (source, target) pair appears vs the baseline —
    catches a regression even if the total count is coincidentally equal."""
    _, result = mesh_and_recon
    live_pairs = {
        (p["source_codec"], p["target_codec"])
        for p in result["pair_codec_bug_counts"]
    }
    base_pairs = {
        (p["source_codec"], p["target_codec"])
        for p in baseline["pair_codec_bug_counts"]
    }
    new = live_pairs - base_pairs
    assert not new, (
        f"new codec-bug pair(s) not in the baseline: {sorted(new)}. "
        "A previously-clean codec pair now produces a high-severity "
        "fidelity drift on the committed corpus."
    )


def test_no_pair_codec_bug_count_regressed(mesh_and_recon, baseline):
    """No EXISTING pair's codec-bug count may exceed its baseline (TEST-2).

    The aggregate-total and pair-membership guards above both miss an
    intra-corpus shuffle where one pair drops (e.g. 1→0, leaving the set)
    while another rises (2→3): the total stays equal and no NEW pair
    appears, so both pass green while a real per-pair regression hides.
    This pins each pair's count with ``<=`` so a genuine fix (lower count)
    still passes but a rise is caught."""
    _, result = mesh_and_recon

    def _by_pair(rows):
        return {
            (r["source_codec"], r["target_codec"]): r["codec_bug_count"]
            for r in rows
        }

    live = _by_pair(result["pair_codec_bug_counts"])
    base = _by_pair(baseline["pair_codec_bug_counts"])
    regressed = {
        pair: (base[pair], live[pair])
        for pair in base
        if live.get(pair, 0) > base[pair]
    }
    assert not regressed, (
        "existing codec-bug pair(s) regressed (baseline→live): "
        f"{regressed}. A previously-tolerated pair now drifts MORE on the "
        "committed corpus even though the aggregate total / pair set held."
    )


def test_no_yaml_less_pair_drift_regressed(mesh_and_recon, baseline):
    """No YAML-less (source, target) pair may drift MORE than the committed
    baseline (#14).

    The 56 expectation YAMLs cover only the original 8-codec cross-mesh; the
    4 newest codecs' pairs (cisco_nxos / cisco_iosxr / aruba_aoscx / vyos)
    plus every same-vendor pair — ~723/1224 cells — have no YAML, so their
    ``field_variances`` is empty and NO field can classify as ``CODEC_BUG``.
    The four CODEC_BUG guards above are therefore structurally blind to them:
    a regression that drops every static route on ``arista_eos -> cisco_nxos``
    keeps all of them green.  This pins each YAML-less pair's raw mechanical
    ``fields_drifted`` total (from the Phase-1 mesh, expectation-independent)
    with ``<=`` — a genuine improvement (less drift) still passes, a
    regression (more drift) turns red.  Long-term fix: author expectation
    YAMLs for these pairs so they get the richer CODEC_BUG classification.
    """
    _, result = mesh_and_recon

    def _by_pair(rows):
        return {
            (r["source_codec"], r["target_codec"]): r["drifted_total"]
            for r in rows
        }

    live = _by_pair(result["pair_drift_yaml_less"])
    base = _by_pair(baseline["pair_drift_yaml_less"])
    # The ``<=`` ratchet below iterates the BASELINE pairs, so a pair that is
    # YAML-less in LIVE but ABSENT from the baseline would never be checked
    # (HEAD-review Fid-F5).  Reaching that state needs an expectation-YAML
    # rename/swap that keeps the coverage counts equal (so
    # test_expectation_yaml_coverage_not_reduced stays green) yet moves a pair
    # into the unpinned yaml-less bucket.  Pin the pair SET so any such shuffle
    # turns red and forces a conscious re-baseline.  (88 == 88 at HEAD.)
    assert set(live) == set(base), (
        "YAML-less cross-mesh pair SET changed vs the baseline "
        f"(added: {sorted(set(live) - set(base))}; "
        f"removed: {sorted(set(base) - set(live))}).\nAn expectation-YAML "
        "rename/swap moved a (source, target) pair into (or out of) the "
        "unpinned yaml-less bucket without tripping the coverage guard — the "
        "moved pair's drift is no longer ratcheted.  Re-author the expectation "
        "coverage or regenerate the baseline consciously "
        "(tools/run_phase4_reconciliation.py --write-baseline)."
    )
    regressed = {
        pair: (base[pair], live.get(pair, 0))
        for pair in base
        if live.get(pair, 0) > base[pair]
    }
    assert not regressed, (
        "YAML-less cross-mesh pair(s) drifted MORE than the baseline "
        f"(baseline->live): {regressed}.\nA field that used to round-trip on "
        "an uncovered pair now drops, and the CODEC_BUG ratchet can't see it. "
        "Investigate the regression before re-baselining "
        "(regenerate tests/fixtures/real/_phase4_runs/latest.json's "
        "pair_drift_yaml_less via tools/run_phase4_reconciliation.py)."
    )


def test_mesh_cell_count_matches_baseline(mesh_and_recon, baseline):
    """The baseline was computed on a fixed corpus size; if fixtures are
    added/removed the count shifts and the CODEC_BUG baseline must be
    regenerated alongside — this makes that coupling explicit rather than
    letting a silently-shrunk corpus weaken the ratchet."""
    mesh, _ = mesh_and_recon
    assert mesh["cells_total"] == baseline["cells_total"], (
        f"mesh cell count {mesh['cells_total']} != baseline "
        f"{baseline['cells_total']}. Adding/removing a fixture (or a codec) "
        "changes this — regenerate tests/fixtures/real/_phase4_runs/latest.json "
        "(python tools/run_phase4_reconciliation.py) and commit it."
    )


def test_expectation_yaml_coverage_not_reduced(mesh_and_recon, baseline):
    """No pair-expectation YAML silently drops out of coverage (#35).

    The four CODEC_BUG guards classify only the cells that HAVE a pair
    expectation YAML.  A codec rename orphans a YAML silently (the loader keys
    by filename stem), removing its CODEC_BUG classification while cells_total,
    the aggregate count and the vanished-pair checks all stay green.  Pin the
    coverage denominator: fewer loaded YAMLs, MORE uncovered cells, or fewer
    classified field-cells all turn this red.  live==baseline today
    (56>=56, 723<=723) so no re-baseline is needed."""
    _, result = mesh_and_recon
    assert (
        result["expectation_yamls_loaded"]
        >= baseline["expectation_yamls_loaded"]
    ), (
        "expectation-YAML coverage regressed: "
        f"{result['expectation_yamls_loaded']} < baseline "
        f"{baseline['expectation_yamls_loaded']} — a pair YAML was "
        "deleted/orphaned (codec rename?) and its CODEC_BUG coverage vanished."
    )
    assert len(result["cells_without_expectation_yaml"]) <= len(
        baseline["cells_without_expectation_yaml"]
    ), (
        "cross-vendor cells without a pair YAML rose vs baseline — a pair lost "
        "its expectation YAML; the CODEC_BUG ratchet is now blind to it. "
        "Investigate before re-baselining latest.json."
    )
    assert (
        result["aggregate"]["fields_total"]
        >= baseline["aggregate"]["fields_total"]
    ), (
        "reconciled field-cells dropped vs baseline — fewer fields are being "
        "classified than the committed coverage floor."
    )


# ---------------------------------------------------------------------------
# Per-pair unevidenced-declaration ratchet.
#
# A field declared ``lossy`` / ``unsupported`` whose loss is NEVER observed on
# any cell of its pair is an unevidenced claim: the corpus preserves the data
# every time, and the YAML says it does not.  The aggregate Fid-F7 ratchet
# above cannot catch this at authoring time, because adding a pair legitimately
# grows METHODOLOGY_under and forces a conscious re-baseline that absorbs
# whatever the new pair brought with it -- including hedged declarations.
#
# So this ratchet is PER PAIR, and a pair not listed below must score ZERO.
# That is the property that makes authoring (or delegating) a new pair safe:
# "when unsure, mark it lossy" no longer passes silently.  It is achievable --
# cisco_nxos__arista_eos, authored field-by-field against measured per-fixture
# behaviour rather than from the capability matrices, scores 0.
#
# The 53 seeded pairs are pre-existing debt, left at their measured values
# rather than "fixed" in bulk: the Fid-F7 sweep already investigated this class
# and found most candidates are honest sub-canonical lossy the mesh is blind to
# (the loss is real, just below the granularity Phase 1 compares at).  Lowering
# an entry is always allowed; raising one is a conscious edit.
#
# ⚠️ These entries do NOT tighten themselves when a codec improves, so slack
# accumulates silently and a future hedged declaration can hide inside it.
# Re-measured 2026-09-28 after the trunk-only VLAN fix: the total had drifted
# to 157 allowed against 144 observed — 13 of slack, exactly the
# METHODOLOGY_under reduction that fix produced.  Lowered 11 entries back to
# measured reality.  **Re-measure this table whenever a change moves
# METHODOLOGY_ISSUE_under**, with the same helper the test uses
# (``_unevidenced_by_pair`` against the newest ``_phase4_runs`` archive) —
# never by hand, and never from the capability matrices.
#
# One entry has since been RAISED, from 2 to 3: juniper_junos__mikrotik_routeros.
# Its ``interfaces[].description`` loss was observed on one record only, an
# empty ``st0`` that the Junos parser made beside the capture's ``st0`` units
# and that no line of the capture configures.  That record is no longer made.
# The loss is real (a secure-tunnel interface with no description comes back
# with a ``review:`` comment for one) and no committed capture shows it; the
# YAML's reason says so.  The same re-measure found no entry with slack.
#
# And one more, from 2 to 3: aruba_aoss__juniper_junos.  Its ``vlans[].name``
# loss was observed on one capture only, a KB.15.15 config whose three VLANs
# the AOS-S parser read with no name (every line of it is at column 0, and a
# stanza used to end at the first such line); the Junos render writes a VLAN
# with no name ``VLAN-<id>``.  The parser reads those names now.  The loss is
# real -- a VLAN with no name, one named ``all`` and one whose name reads as
# VLAN ids are written ``VLAN-<id>``, and a name outside the characters
# Juniper's page gives (``DEFAULT_VLAN``) is written as it is -- and no cell's
# round trip shows it; the YAML's reason says so.
#
# When the RouterOS renderer began writing a value with white space in it as
# one string, two entries rose by one and came back down:
# cisco_iosxe_cli__mikrotik_routeros (`secret=7 <blob>` had read back as `7`)
# is at 1 again because a type-7 key is now refused on RouterOS, the server
# written with no secret and the key gone in the round trip; and
# vyos__mikrotik_routeros (`servers=time1.vyos.net { },...` had read back as
# one server) is at 0 again because the VyOS parser reads `server <host> { }`
# as the node it is, and the YAML declares `ntp_servers` good.
#
# And four more, each by one, for ``radius_servers``: aruba_aoss__arista_eos
# (2 to 3), aruba_aoss__cisco_iosxe_cli (3 to 4), aruba_aoss__fortigate_cli
# (2 to 3) and aruba_aoss__opnsense (6 to 7).  An AOS-S ``encrypted-key
# "<blob>"`` is a form only AOS-S reads, and since 2026-10 it is refused on
# every other target (the server kept, with a review line): the field is
# lossy on every pair from AOS-S.  The only committed AOS-S input with RADIUS
# is the kitchen sink, whose keys are written as typed, so every cell
# preserves the key.  Until then the parser had read the blob as the secret,
# and the three pairs declared ``good``; on the fourth the key was lost on
# the way back (the FortiGate parser put a typed secret behind
# ``fortios:``), which no longer happens, and the loss that remains there
# -- a non-default acct-port -- no capture shows either.  The loss is real
# and pinned by ``tests/unit/migration/test_a_radius_key_says_its_form.py``;
# the YAML reasons say so.
#
# And three down, each by one, for ``vlans``: aruba_aoss__cisco_iosxe_cli
# (4 to 3), cisco_iosxe__cisco_iosxe_cli (2 to 1) and opnsense__cisco_iosxe_cli
# (2 to 1).  A VLAN name that holds white space is written on IOS-XE as one
# word, with a review line, and the VLAN list is compared whole: the loss
# each of the three declared is now what their cells show.
#
# And fortigate_cli__opnsense down by one (5 to 4), for
# ``interfaces[].description``: a member of an aggregate has a record of its
# own, written onto OPNsense in its lagg's ``<members>`` alone, so its
# ``set alias`` is not written -- the loss the YAML now names, which the
# synthetic kitchen sink's two members show.
#
# And one pair is seeded at 1 that was absent: opnsense__aruba_aoss.  Its
# ``interfaces[].description`` loss was observed on one cell only, where the
# comparator lined records up by position after a rename; the OPNsense VLAN
# devices of that cell are now compared as a list whose size changes, and the
# drift is attributed to ``interfaces[].name``.  The loss is real -- AOS-S has
# one label for a VLAN interface, the VLAN's ``name``, so the description
# OPNsense gives a VLAN device's zone is not in the output, on both cells that
# hold one -- and no cell's comparison shows it; the YAML's reason says so.
# The same re-measure lowered seven OPNsense entries to what they observe.
#
# And five entries onto or from OPNsense are what the union of that change
# with the LAG-member one measures.  cisco_iosxe_cli__opnsense (4: the
# member's ``ipv4_addresses`` and ``mtu``), cisco_nxos__opnsense (1) and
# dell_os10__opnsense (1: ``interfaces[].description``) and
# juniper_junos__opnsense (5: ``description`` and ``enabled``) hold a loss
# that is real -- a member of a LAG is written in its lagg alone -- and
# that no cell shows any more: every cell that holds such a member now has
# VLAN devices read back from ``<vlans>``, so its list is compared whole.
# Each YAML reason says so.  opnsense__juniper_junos stays at 4: the
# Junos renderer writes a VLAN device with no address as a unit of its
# device, so the kitchen sink keeps all ten names and ``interfaces[].name``
# is still preserved on every cell.
#
# Re-measured again after a VLAN's label became its name onto the targets
# whose VLAN has only a name: mikrotik_routeros__juniper_junos falls to 1,
# its ``vlans[].name`` now declared good (the comment is the name there).
#
# And three down after a VLAN device on a port became a sub-interface of
# it on OPNsense: cisco_nxos__opnsense (1 to 0), fortigate_cli__opnsense
# (4 to 3) and juniper_junos__opnsense (5 to 4), each for
# ``interfaces[].description``.  A switch VLAN written onto OPNsense is
# read back as a sub-interface of its port, not as a VLAN interface of a
# device of its own, so on more cells the output's interface list keeps
# its size and is compared record by record: a VLAN interface there comes
# back with its VLAN's name as its description, and the FortiGate kitchen
# sink shows its aggregate members' loss.  The YAML reasons say so.
#
# And one down after no target writes an account with no password:
# mikrotik_routeros__arista_eos (2 to 1), for ``local_users``.  A RouterOS
# export prints no passwords, so its users had been written onto EOS as
# accounts with no secret, and arrived against the declared loss; each is a
# review comment now, no account arrives, and the YAML says unsupported.
#
# And one up, from 2 to 3, when the IOS-XE CLI parser began to read the
# interface whose subnet is a DHCP pool's network: cisco_iosxe_cli__arista_eos,
# for ``dhcp_servers``.  The EOS renderer names a pool after its interface
# and the EOS parser reads the name back as the interface, so every cell's
# pool now comes back whole.  The loss is real -- no line of the EOS output
# says that the interface serves the pool, which is why
# ``/dhcp-servers/pool/interface`` is lossy on EOS -- and below what the
# round trip compares; the YAML's reason says so.  The same re-measure
# lowered two entries onto IOS-XE NETCONF that already had slack on the
# commit before it (cisco_iosxe_cli__cisco_iosxe 2 to 1,
# fortigate_cli__cisco_iosxe 3 to 2), both left with
# ``interfaces[].interface_type`` and the second with
# ``interfaces[].ipv6_addresses``.
#
# And three up, each by one, for ``dhcp_servers``, when the OPNsense parser
# began to give a pool the subnet of its zone's address as its network:
# aruba_aoss__opnsense (5 to 6), cisco_iosxe_cli__opnsense (4 to 5) and
# fortigate_cli__opnsense (3 to 4).  Every cell's pool now comes back whole.
# The loss is real and no committed capture shows it: an AOS-S or IOS-XE
# pool that serves clients a relay forwards names no interface, and is
# written under ``<lan>``, a zone the output has only if an interface is
# called that, so it comes back as no pool; and the FortiGate parser kept
# the first ``ip-range`` of a pool and read no ``exclude-range``, below what
# the round trip compares.  The YAML reasons say so.  The same re-measure
# lowered opnsense__fortigate_cli (5 to 4): a pool with no gateway now
# comes back from FortiOS with no network, the loss its YAML declares.
#
# And that one back up, from 4 to 5, when the FortiGate parser began to read
# a pool as its server hands addresses out: opnsense__fortigate_cli, for
# ``dhcp_servers``.  It reads a pool's network as the subnet its netmask
# makes around its range, so the pool with no gateway comes back whole.  The
# loss is real and no committed capture shows it: a pool with no range is
# written with no ``config ip-range``, which hands out nothing, and comes
# back as no pool; and a fifth DNS server is a ``# review:`` line.  The
# YAML's reason says so.  fortigate_cli__opnsense stays at 4: the parser
# now reads every range less every exclusion and keeps the largest run,
# with a row for the others, which is still below what the round trip
# compares.
#
# The FortiGate renderer then gave a pool with no range its network's
# hosts, less the output's own addresses: such a pool now comes back as a
# range the source did not state, not as no pool.  No class moved: the
# Junos pools with no range were drift onto FortiGate before and are drift
# now, with a range read back, and no OPNsense capture has such a pool.
# opnsense__fortigate_cli stays at 5.
#
# Raised by one each, for ``dhcp_servers``, when the RouterOS renderer began
# to write each pool's ``/ip dhcp-server`` (on its interface, with its lease
# time) and the parser to read a pool only where an enabled server takes it:
# arista_eos__mikrotik_routeros (1 to 2), aruba_aoss__mikrotik_routeros (4 to
# 5), cisco_iosxe_cli__mikrotik_routeros (1 to 2),
# fortigate_cli__mikrotik_routeros (2 to 3), mikrotik_routeros__arista_eos
# (1 to 2), mikrotik_routeros__cisco_iosxe_cli (1 to 2),
# mikrotik_routeros__opnsense (5 to 6) and opnsense__mikrotik_routeros (3 to
# 4).  Every pool of the corpus on those pairs now comes back whole; before,
# each came back with no interface.  Each loss is real and no committed
# capture shows it: an AOS-S or IOS-XE pool that serves clients a relay
# forwards names no interface, is written with no server and comes back as
# no pool; an EOS pool's name is where its interface goes, and is written
# as the server's interface; a FortiOS lease that does not end comes back as
# RouterOS's 30m; an EOS or IOS-XE lease holds whole minutes; an OPNsense
# pool on a zone with no static address has no network, so RouterOS is
# given none of its options; and a RouterOS server on a port the config
# states nothing else of is no zone of an OPNsense output.  Each YAML's
# reason says which.  juniper_junos__mikrotik_routeros is not raised: every
# pool of one Junos capture names no interface and now comes back as no
# pool, the loss its YAML declares.
#
# One up and three down, for ``dhcp_servers``, when the EOS codec began to
# read and write EOS's own DHCP server (a ``subnet`` of ``dhcp server``,
# served on an interface with ``dhcp server ipv4``) in place of ``ip dhcp
# pool``, whose name it had taken for the pool's interface: what the
# paragraphs above say of an EOS pool's name no longer holds.
# arista_eos__cisco_iosxe_cli (1 to 2): the synthetic kitchen sink's pools
# now come back whole.  The loss is real and no committed capture shows it:
# the IOS-XE CLI parser reads a pool less its default router, so a range that
# begins at the gateway comes back one address shorter (pinned in
# ``tests/unit/migration/codecs/arista_eos/test_dhcp_pool_round_trip.py``).
# arista_eos__mikrotik_routeros (2 to 1): the kitchen sink's subnet served to
# relayed clients only names no interface and comes back as no pool, the loss
# its YAML declares.  cisco_iosxe_cli__arista_eos (3 to 2) and
# mikrotik_routeros__arista_eos (2 to 1): EOS states a domain for its whole
# server, so the kitchen sinks' pools of differing domains come back without
# theirs.  fortigate_cli__arista_eos stays at 1: its kitchen sink shows the
# same loss, which its YAML now declares where it had called the field good.
#
# Seeded at 1, for ``routing_instances``, when the IOS-XE CLI parser began
# to leave out a route whose next hop is in another VRF:
# cisco_iosxe_cli__cisco_nxos.  The one committed input whose VRF routes
# name no ``vrf definition`` holds them with ``global``, so none reaches the
# render, and no cell shows any more that NX-OS makes a bare ``vrf
# context`` for such a route.  The loss is real, and
# ``test_a_next_hop_in_another_vrf.py`` shows it on a config of its own;
# the YAML's reason says so.
#
# Re-measured when the RouterOS parser began to read a command written with
# its menu's path (``/system identity set name=...``, ``/user add ...``):
# METHODOLOGY_under rose by 11 and no entry moved, since each field that a
# committed script now preserves is lost on another cell of its pair.  The
# re-measure found fifteen entries with slack, each by one, left by earlier
# changes, and lowered them to what they observe; fortigate_cli__aruba_aoss
# observes none and is no longer listed.
#
# Raised for ``snmp.communities`` when the tree began to hold every SNMP
# community with its access, where it had held one string:
# aruba_aoscx__fortigate_cli (0 to 1), aruba_aoscx__opnsense (0 to 1),
# dell_os10__fortigate_cli (0 to 1) and dell_os10__opnsense (1 to 2).
# FortiOS SNMP is read-only, so a community that may write is written
# read-only; OPNsense takes one read community, so the first is written and
# the rest are counted in a comment.  The loss is real and pinned by
# ``tests/unit/migration/test_snmp_communities.py``; no committed AOS-CX or
# OS10 input states a read-write community or a second one, and the YAML
# reasons say so.  The same declaration on the NX-OS, Junos and VyOS pairs
# is observed and moves nothing.  Lowered in the same change:
# cisco_iosxe_cli__arista_eos (2 to 1) and cisco_iosxe_cli__aruba_aoss (1 to
# 0, no longer listed), whose ``snmp`` loss is now observed -- a committed
# input that restricts every community it states holds none, so each of its
# trap hosts is a comment line, not a host; and fortigate_cli__juniper_junos
# (4 to 3), whose ``snmp.communities`` is no longer declared lost, the
# FortiGate parser reading every community.
#
# Lowered for ``snmp.trap_hosts`` when a trap host began to hold the
# community its source sends it, where every host had been sent the
# tree's first: juniper_junos__mikrotik_routeros (3 to 2), whose loss is
# now observed -- the Junos kitchen sink's trap group is named by a
# community the device does not state, and RouterOS sends its traps with
# a community record that answers queries, so each target is a comment
# line; and juniper_junos__arista_eos (2 to 1), whose YAML no longer
# declares the field lost, the group's name being carried as the
# community each target is sent.
#
# Raised for ``snmp`` and ``snmp.v3_users`` when a RouterOS SNMP record
# became a community or a v3 user by its ``security`` level:
# mikrotik_routeros__aruba_aoss (1 to 2), mikrotik_routeros__cisco_nxos
# (0 to 1), mikrotik_routeros__fortigate_cli (2 to 3) and
# mikrotik_routeros__juniper_junos (1 to 2).  Each committed export's
# default community had been read as a v3 user with no key, and the loss
# of that user on these four targets was the only cell to show what their
# YAMLs declare.  The declared losses stand for a real v3 user -- one an
# export prints without its key is lost on each of the four, as the
# misread ones were -- and, onto FortiOS, for a community that may write,
# which it writes read-only (``tests/unit/migration/test_snmp_communities.py``).
# No committed RouterOS input has either, and the synthetic kitchen sink's
# two v3 users, each with a passphrase, arrive on all four.
#
# Raised for ``snmp.trap_hosts`` (and ``snmp``) when the IOS-XE NETCONF
# codec began to read SNMP: cisco_iosxe__cisco_iosxe_cli (1 to 3),
# cisco_iosxe__cisco_iosxr (0 to 1), cisco_iosxe__fortigate_cli (1 to 2),
# cisco_iosxe__mikrotik_routeros (0 to 2) and cisco_iosxe__opnsense (0 to
# 1).  Each of the five targets writes a host sent a community the device
# does not state as a review line, not a host, and RouterOS and OPNsense
# send every host one community; the loss is real and pinned by
# ``tests/unit/migration/test_a_trap_host_keeps_its_community.py``.  The
# one committed NETCONF input sends its host a community the device
# states, so every cell preserves the field, and the YAML reasons say
# so.  The same re-measure found three entries with slack, each by one,
# and lowered them to what they observe: arista_eos__aruba_aoss (2 to 1),
# arista_eos__cisco_iosxe_cli (2 to 1) and mikrotik_routeros__aruba_aoss
# (2 to 1).
#
# Raised for ``snmp.trap_hosts`` when an SNMPv3 user whose group restricts
# it to a MIB view, an ACL or a context began to be left out at the
# parse, with every trap host sent as it: dell_os10__cisco_iosxe (0 to
# 1), dell_os10__cisco_iosxr (0 to 1) and dell_os10__opnsense (2 to 3).
# The hosts of the committed OS10 inputs that these targets lost were all
# sent as such a user, and are no longer in the source tree; the one cell
# that still populates the field sends its host a community.  The
# declared loss is real for a host sent as a user that is kept, which
# each of the three writes as a comment
# (``tests/unit/migration/test_a_v3_trap_host_names_its_user.py``), and
# the YAML reasons say no committed cell shows it.
#
# Raised for ``static_routes`` when OPNsense began to write static
# routes: aruba_aoss__opnsense (5 to 6).  OPNsense installs one route a
# destination, so of the AOS-S routes that share one the first is
# written and each other is left out under a comment.  The harness keys
# a static route by its destination alone, so the next hop left out is
# no drift to it; the loss is real, declared, and pinned by
# ``tests/unit/migration/codecs/mikrotik_routeros/test_a_list_of_gateways.py``
# and ``tests/unit/migration/codecs/juniper_junos/test_a_routes_preference.py``.
#
# Raised for ``interfaces[].vrrp_groups`` when NX-OS began to write a VRRP
# group of version 2 in its own form, where it had written every VRRP group
# as HSRP: cisco_iosxe_cli__cisco_nxos (1 to 2).  The one committed IOS-XE
# input with a group (version 2, one address) now comes back whole.  The
# loss is real and no committed input of the pair shows it; each part is
# pinned in
# ``tests/unit/migration/codecs/cisco_nxos/test_a_vrrp_group_stays_vrrp.py``.
# A group of version 3 is written as HSRP, and so is every other group of
# its interface (``test_a_group_beside_one_of_version_3_is_written_as_hsrp_with_it``).
# A second address, an MD5 key, a priority of 255 and an interval of 300
# seconds are left out, each under a comment line
# (``test_it_is_said_and_not_written``, one case each).  The YAML's reason
# says no committed cell shows it.
# ---------------------------------------------------------------------------

_UNEVIDENCED_BASELINE: dict[str, int] = {
    "arista_eos__aruba_aoss": 1,
    "arista_eos__cisco_iosxe": 2,
    "arista_eos__cisco_iosxe_cli": 1,
    "arista_eos__fortigate_cli": 1,
    "arista_eos__juniper_junos": 3,
    "arista_eos__mikrotik_routeros": 1,
    "arista_eos__opnsense": 3,
    "aruba_aoscx__fortigate_cli": 1,
    "aruba_aoscx__opnsense": 1,
    "aruba_aoss__arista_eos": 1,
    "aruba_aoss__cisco_iosxe": 1,
    "aruba_aoss__cisco_iosxe_cli": 1,
    "aruba_aoss__fortigate_cli": 2,
    "aruba_aoss__juniper_junos": 1,
    "aruba_aoss__mikrotik_routeros": 4,
    "aruba_aoss__opnsense": 5,
    "cisco_iosxe__cisco_iosxe_cli": 3,
    "cisco_iosxe__cisco_iosxr": 1,
    "cisco_iosxe__fortigate_cli": 2,
    "cisco_iosxe__mikrotik_routeros": 2,
    "cisco_iosxe_cli__arista_eos": 1,
    "cisco_iosxe_cli__cisco_iosxe": 1,
    "cisco_iosxe_cli__cisco_nxos": 2,
    "cisco_iosxe_cli__fortigate_cli": 3,
    "cisco_iosxe_cli__juniper_junos": 4,
    "cisco_iosxe_cli__mikrotik_routeros": 2,
    "cisco_iosxe_cli__opnsense": 4,
    "dell_os10__cisco_iosxe": 1,
    "dell_os10__cisco_iosxr": 1,
    "dell_os10__fortigate_cli": 1,
    "dell_os10__opnsense": 2,
    "fortigate_cli__arista_eos": 1,
    "fortigate_cli__cisco_iosxe": 2,
    "fortigate_cli__cisco_iosxe_cli": 1,
    "fortigate_cli__juniper_junos": 3,
    "fortigate_cli__mikrotik_routeros": 3,
    "fortigate_cli__opnsense": 3,
    "juniper_junos__arista_eos": 1,
    "juniper_junos__aruba_aoss": 1,
    "juniper_junos__cisco_iosxe": 1,
    "juniper_junos__cisco_iosxe_cli": 1,
    "juniper_junos__fortigate_cli": 2,
    "juniper_junos__mikrotik_routeros": 2,
    "juniper_junos__opnsense": 3,
    "mikrotik_routeros__arista_eos": 1,
    "mikrotik_routeros__aruba_aoss": 1,
    "mikrotik_routeros__cisco_iosxe_cli": 2,
    "mikrotik_routeros__cisco_nxos": 1,
    "mikrotik_routeros__fortigate_cli": 3,
    "mikrotik_routeros__juniper_junos": 1,
    "mikrotik_routeros__opnsense": 5,
    "opnsense__arista_eos": 2,
    "opnsense__cisco_iosxe": 1,
    "opnsense__aruba_aoss": 1,
    "opnsense__cisco_iosxe_cli": 1,
    "opnsense__fortigate_cli": 4,
    "opnsense__juniper_junos": 2,
    "opnsense__mikrotik_routeros": 4,
}

_EVIDENCED = {"EXPECTED_LOSSY", "EXPECTED_UNSUPPORTED"}


def _unevidenced_by_pair(result: dict) -> dict[str, int]:
    """Count, per pair, fields declared lossy/unsupported with no observed loss.

    Derived from the reconciler's OWN variance classes rather than by
    re-joining actual-vs-expected here, so the ratchet and the audit cannot
    disagree: a field counts as unevidenced when at least one cell classified
    METHODOLOGY_ISSUE_under (preserved against a declared loss) and NO cell
    classified EXPECTED_LOSSY / EXPECTED_UNSUPPORTED anywhere in the pair.
    """
    seen: dict[tuple[str, str], dict[str, set[str]]] = {}
    for cell in result["cells"]:
        key = (cell["source_codec"], cell["target_codec"])
        fields = seen.setdefault(key, {})
        for field, var in (cell.get("field_variances") or {}).items():
            fields.setdefault(field, set()).add(var["variance"])
    out: dict[str, int] = {}
    for (src, tgt), fields in seen.items():
        n = sum(
            1 for classes in fields.values()
            if "METHODOLOGY_ISSUE_under" in classes and not (classes & _EVIDENCED)
        )
        if n:
            out[f"{src}__{tgt}"] = n
    return out


def test_no_new_pair_declares_a_loss_it_never_observes(mesh_and_recon):
    """A NEW pair may not claim a loss the corpus never exhibits.

    Verified red by adding a `lossy` disposition for a field that always
    survives on cisco_nxos__arista_eos; the pair is absent from the baseline,
    so its allowance is 0 and the guard fires.
    """
    _, result = mesh_and_recon
    live = _unevidenced_by_pair(result)
    offenders = []
    for pair, n in sorted(live.items()):
        allowed = _UNEVIDENCED_BASELINE.get(pair, 0)
        if n > allowed:
            offenders.append(f"{pair}: {n} unevidenced (allowed {allowed})")
    assert not offenders, (
        "expectation YAML(s) declare a loss the corpus never exhibits -- every "
        "cell of the pair PRESERVES the field while the YAML calls it lossy or "
        "unsupported:\n  " + "\n  ".join(offenders) + "\n\n"
        "For a new pair the allowance is 0.  Author each disposition against "
        "what the mesh actually does for that pair (source matrix + target "
        "matrix + per-fixture behaviour), not from the capability matrices "
        "alone, and do not hedge to `lossy` when unsure -- an unevidenced "
        "`lossy` is over-claiming loss exactly as a missing declaration is "
        "under-claiming it.  If the loss is real but sub-canonical (below the "
        "granularity Phase 1 compares at), say so in the reason and seed the "
        "pair in _UNEVIDENCED_BASELINE deliberately."
    )


def test_unevidenced_declaration_debt_does_not_grow_in_total(mesh_and_recon):
    """The per-pair allowances above must not be silently traded off.

    A pair improving while another regresses would leave every per-pair
    assertion green.  The total is ratcheted too, so debt can only shrink.
    """
    _, result = mesh_and_recon
    live = sum(_unevidenced_by_pair(result).values())
    base = sum(_UNEVIDENCED_BASELINE.values())
    assert live <= base, (
        f"total unevidenced declarations grew: live={live} > baseline={base}. "
        f"Lowering an entry in _UNEVIDENCED_BASELINE is always fine; raising "
        f"one is a conscious edit that belongs in the same change as the "
        f"disposition it excuses."
    )


# ---------------------------------------------------------------------------
# The counts a pair's notes give.
#
# A reason (or a note) may say what the committed inputs show for its
# field, in one of a few fixed sentences: ``Measured over 8 cells:
# drifted on 3, preserved on 2, both sides empty on 3``, ``Preserved on
# 6 of 8 cells. On 2 further cells the whole `interfaces` list drifted at
# once``, ``all 8 cells are empty on both sides``, ``Drifts on 2 of 8
# cells`` and the others in ``_COUNT_SENTENCES``.  "All 8 cells" is every
# cell of the pair, and "drifts" ("preserved") is untrue of a field that
# drifts (is preserved) on none.  Those are numbers in prose, and nothing
# in such a sentence goes stale loudly: when this check was written, many
# of them no longer described the run -- most on the OS10 pairs, whose
# inputs had grown since they were measured -- and some were false
# whatever their numbers, a field said to drift on no cell drifting on
# several, or a drift said to be the whole list's being the field's own.
# Each sentence is held to this run's cells, by the disposition each
# records for the field (``drifted``, ``preserved``,
# ``trivially_preserved``) and, for a drift said to be the whole list's,
# by its variance (``STRUCTURAL_ONLY``).
# A count written in any other way is not read here.  The patterns and the
# conditions are written out here rather than taken from
# ``tools/refresh_measured_counts.py``, which writes the numbers: a check
# that asks the writer agrees with it.
# ---------------------------------------------------------------------------

_EXPECTATIONS_DIR = _REPO_ROOT / "tests" / "fixtures" / "cross_vendor_expectations"

# After "N cells" in a sentence that counts every cell of the pair: no
# clause.  "On all 5 cells that carry IPv6" is read by the two kinds of
# a clause below, as the cells that populate the field.
_EVERY = r"(?! (?:that|which|whose|carrying|with|where)\b)"

# Read from an entry's text with each run of white space made one space.
_COUNT_SENTENCES: dict[str, re.Pattern[str]] = {
    "measured": re.compile(
        r"Measured over (?P<n>\d+) cells?: ?drifted on (?P<d>\d+), ?preserved on "
        r"(?P<p>\d+), ?(?:and )?both sides empty on (?P<e>\d+)"
    ),
    "all empty": re.compile(r"\ball (?P<n>\d+) cells? are empty on both sides"),
    # "... of all 7 cells that carry an SNMP block" counts some of them.
    "empty of all": re.compile(
        r"\b[Ee]mpty on both sides of all (?P<n>\d+) cells?(?! that\b)"
    ),
    "all that populate it": re.compile(
        r"\b[Pp]reserved on all (?P<p>\d+) (?:(?:committed )?cells? that populate "
        r"(?:it|them)|populated cells?)\b"
    ),
    "no cell drifts": re.compile(
        r"\b[Pp]reserved on (?P<p>\d+) of (?P<n>\d+) cells?; ?no cell drifts"
    ),
    "empty on the other": re.compile(
        r"\b[Pp]reserved on (?P<p>\d+) of (?P<n>\d+) cells?, and empty on both "
        r"sides on the other (?P<e>\d+)"
    ),
    "further cells": re.compile(
        r"\b[Pp]reserved on (?P<p>\d+) of (?P<n>\d+) cells?\. ?On (?P<d>\d+) "
        r"further cells? the whole `(?P<list>[^` ]+)` list drifted at once"
    ),
    "the other": re.compile(
        r"\b[Pp]reserved on (?P<p>\d+) of (?P<n>\d+) cells?\. ?On the other "
        r"(?P<d>\d+) the whole `(?P<list>[^` ]+)` list drifted at once"
    ),
    # Not the three above, which say more.
    "preserved on P of N": re.compile(
        r"\b[Pp]reserved(?: verbatim| exactly)? on (?P<p>\d+) of (?P<n>\d+) cells?\b"
        + _EVERY
        + r"(?!; ?no cell drifts)(?!, and empty on both sides)"
        r"(?!\. ?On (?:\d+ further|the other) )"
    ),
    "drifts on D of N": re.compile(
        r"\b[Dd]rift(?:s|ed) on (?P<d>\d+) of (?P<n>\d+) cells?\b" + _EVERY
    ),
    "drifts on D of the populated": re.compile(
        r"\b[Dd]rift(?:s|ed) on (?P<d>\d+) of (?:the )?(?P<m>\d+) (?:populated "
        r"cells?|(?:committed )?cells? that populate it)\b(?!, preserved on \d)"
    ),
    "drifted on D of the populated, preserved on P": re.compile(
        r"\b[Dd]rift(?:s|ed) on (?P<d>\d+) of (?:the )?(?P<m>\d+) (?:committed )?"
        r"cells? that populate it, preserved on (?P<p>\d+)"
    ),
    "drifted on every populated": re.compile(
        r"\b[Dd]rift(?:s|ed) on (?P<d>\d+) committed cells? that populates? it\b"
    ),
    "preserved on all": re.compile(
        r"\b[Pp]reserved on all (?P<n>\d+) cells?\b" + _EVERY
    ),
    "drifts on all": re.compile(r"\b[Dd]rift(?:s|ed) on all (?P<n>\d+) cells?\b" + _EVERY),
    "empty on all": re.compile(r"\b[Ee]mpty on all (?P<n>\d+) cells?\b" + _EVERY),
    "preserved on all that": re.compile(
        r"\b[Pp]reserved on all (?P<p>\d+) (?:committed )?cells? "
        r"(?!that populate (?:it|them)\b)(?:that|which|whose|carrying|with|where)\b"
    ),
    "drifts on all that": re.compile(
        r"\b[Dd]rift(?:s|ed) on all (?P<d>\d+) (?:committed )?cells? "
        r"(?:that|which|whose|carrying|with|where)\b"
    ),
    "not populated on any": re.compile(
        r"\b[Nn]ot populated on any of the (?P<n>\d+) cells?\b"
    ),
    "not populated on this pair": re.compile(
        r"\b[Nn]ot populated on this pair \(0 of (?P<n>\d+) cells?\)"
    ),
}


def _true_of(kind: str, said: dict, field: str, run: tuple) -> bool:
    """Whether a sentence of *kind*, with the groups *said*, is true of a
    field whose run is (cells, drifted, preserved, both empty, drifted as
    a whole list)."""
    n, d, p, e, whole = run
    num = {k: int(v) for k, v in said.items() if k != "list"}
    if kind == "measured":
        return num == {"n": n, "d": d, "p": p, "e": e}
    if kind in ("all empty", "empty of all"):
        return d == 0 and p == 0 and num["n"] == n
    if kind == "all that populate it":
        return d == 0 and num["p"] == p and p > 0
    if kind == "no cell drifts":
        return d == 0 and num == {"p": p, "n": n}
    if kind == "empty on the other":
        return d == 0 and num == {"p": p, "n": n, "e": e}
    # "Preserved" of a field preserved on no cell, and "drifts" of a field
    # that drifts on none, are untrue whatever the numbers.
    if kind == "preserved on P of N":
        return p > 0 and num == {"p": p, "n": n}
    if kind == "drifts on D of N":
        return d > 0 and num == {"d": d, "n": n}
    if kind == "drifts on D of the populated":
        return d > 0 and num == {"d": d, "m": d + p}
    if kind == "drifted on D of the populated, preserved on P":
        return d > 0 and num == {"d": d, "m": d + p, "p": p}
    if kind == "drifted on every populated":
        return d > 0 and p == 0 and num == {"d": d}
    # "All N cells" is every cell of the pair.
    if kind == "preserved on all":
        return p == n == num["n"]
    if kind == "drifts on all":
        return d == n == num["n"]
    if kind in ("empty on all", "not populated on any", "not populated on this pair"):
        return d == 0 and p == 0 and num["n"] == n
    # "All 5 cells that carry IPv6": the clause names the cells that
    # populate the field, so the number is all of them, and no cell of
    # the pair drifts (is preserved) beside them.
    if kind == "preserved on all that":
        return d == 0 and num["p"] == p > 0
    if kind == "drifts on all that":
        return p == 0 and num["d"] == d > 0
    if kind not in ("further cells", "the other"):
        raise AssertionError(f"no condition for the kind {kind!r}")
    # A drift of the whole list: every drifted cell is one, and the list
    # named is the one the field is in.
    if not (d > 0 and whole == d and field.startswith(said["list"] + "[]")):
        return False
    if num != {"p": p, "n": n, "d": d}:
        return False
    return kind == "further cells" or p + d == n


def _expectation_docs() -> list[tuple[str, str, str, dict]]:
    out = []
    for path in sorted(_EXPECTATIONS_DIR.glob("*.yaml")):
        source, target = path.stem.split("__")
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        out.append((path.name, source, target, doc))
    return out


def _runs_by_field(result: dict) -> dict[tuple[str, str, str], tuple]:
    tally: dict[tuple[str, str, str], Counter] = {}
    for cell in result["cells"]:
        for field, var in (cell.get("field_variances") or {}).items():
            key = (cell["source_codec"], cell["target_codec"], field)
            c = tally.setdefault(key, Counter())
            c[var["actual"]] += 1
            if var["actual"] == "drifted" and var.get("variance") == "STRUCTURAL_ONLY":
                c["whole"] += 1
    return {
        key: (
            c["drifted"] + c["preserved"] + c["trivially_preserved"] + c["missing"],
            c["drifted"], c["preserved"], c["trivially_preserved"], c["whole"],
        )
        for key, c in tally.items()
    }


def _counts_said_otherwise(
    runs: dict[tuple[str, str, str], tuple],
    docs: list[tuple[str, str, str, dict]],
) -> tuple[Counter, list[str]]:
    """How many count sentences of each kind *docs* hold, and each that
    the run (``_runs_by_field``) shows to be untrue."""
    seen: Counter = Counter()
    wrong: list[str] = []
    for name, source, target, doc in docs:
        for field, entry in (doc.get("per_field_expectation") or {}).items():
            text = " ".join(
                " ".join(v.split())
                for v in (entry or {}).values() if isinstance(v, str)
            )
            run = runs.get((source, target, field), (0, 0, 0, 0, 0))
            for kind, pattern in _COUNT_SENTENCES.items():
                for m in pattern.finditer(text):
                    seen[kind] += 1
                    if not _true_of(kind, m.groupdict(), field, run):
                        wrong.append(
                            f"  {name} {field}: {m.group(0)!r} -- the run has "
                            f"{run[0]} cells, drifted on {run[1]} ({run[4]} of "
                            f"the whole list), preserved on {run[2]}, both "
                            f"sides empty on {run[3]}"
                        )
    return seen, wrong


@pytest.fixture(scope="module")
def runs_and_docs(mesh_and_recon):
    _, result = mesh_and_recon
    return _runs_by_field(result), _expectation_docs()


def test_the_counts_a_pairs_notes_give_are_the_runs(runs_and_docs):
    """Every count sentence of a kind in ``_COUNT_SENTENCES`` is true of
    this run, number for number."""
    seen, wrong = _counts_said_otherwise(*runs_and_docs)
    unread = sorted(set(_COUNT_SENTENCES) - set(seen))
    assert not unread, (
        f"no sentence of the kind(s) {unread} was read: a pattern no longer "
        "matches the sentences, or the last one was rewritten (then take the "
        "kind out here and in the tool)"
    )
    assert not wrong, (
        f"{len(wrong)} count sentence(s) in the expectation YAMLs are not "
        "true of the mesh:\n"
        + "\n".join(wrong[:25])
        + "\nRun `python tools/refresh_measured_counts.py --write`.  It "
        "rewrites the numbers, and names a sentence that is untrue whatever "
        "its numbers, which is rewritten by hand; read the reason of each "
        "count whose drifted cells move to or from 0."
    )


def _bent(docs, i, field, key, value):
    name, source, target, doc = docs[i]
    bent = json.loads(json.dumps(doc))
    bent["per_field_expectation"][field][key] = value
    return [*docs[:i], (name, source, target, bent), *docs[i + 1:]]


def test_a_count_the_run_does_not_show_is_found(runs_and_docs):
    """The check above, handed a sentence of each kind with one number
    made wrong."""
    runs, docs = runs_and_docs
    bent_kinds = set()
    for kind, pattern in _COUNT_SENTENCES.items():
        for i, (name, _, _, doc) in enumerate(docs):
            hit = next(
                (
                    (field, key, " ".join(value.split()))
                    for field, entry in (doc.get("per_field_expectation") or {}).items()
                    for key, value in (entry or {}).items()
                    if isinstance(value, str) and pattern.search(" ".join(value.split()))
                ),
                None,
            )
            if hit is None:
                continue
            field, key, value = hit
            m = pattern.search(value)
            first = next(g for g in m.groupdict() if g != "list")
            bumped = str(int(m.group(first)) + 1)
            value = value[: m.start(first)] + bumped + value[m.end(first):]
            _, wrong = _counts_said_otherwise(
                runs, _bent(docs, i, field, key, value),
            )
            assert [w for w in wrong if w.startswith(f"  {name} {field}:")], (
                f"a wrong count in {name} {field} ({kind}) was not found"
            )
            bent_kinds.add(kind)
            break
    assert bent_kinds == set(_COUNT_SENTENCES), (
        f"no sentence to bend of the kind(s) "
        f"{sorted(set(_COUNT_SENTENCES) - bent_kinds)}"
    )


def test_a_sentence_untrue_whatever_its_numbers_is_found(runs_and_docs):
    """"No cell drifts" of a field a cell drifts on, and "the whole list
    drifted" of a field whose own value drifts, each with the run's own
    numbers, are found."""
    runs, docs = runs_and_docs
    found = set()
    for i, (name, source, target, doc) in enumerate(docs):
        for field, entry in (doc.get("per_field_expectation") or {}).items():
            n, d, p, _, whole = runs.get((source, target, field), (0, 0, 0, 0, 0))
            if not d or "[]" not in field or not isinstance(entry, dict):
                continue
            key = "note" if "note" in entry else "reason"
            if not isinstance(entry.get(key), str):
                continue
            if "no cell drifts" not in found:
                said = f"Preserved on {p} of {n} cells; no cell drifts."
                kind = "no cell drifts"
            elif "further cells" not in found and whole < d:
                listed = field.split("[]", 1)[0]
                said = (
                    f"Preserved on {p} of {n} cells. On {d} further cells the "
                    f"whole `{listed}` list drifted at once."
                )
                kind = "further cells"
            else:
                continue
            _, wrong = _counts_said_otherwise(
                runs, _bent(docs, i, field, key, f"{entry[key]} {said}"),
            )
            assert [w for w in wrong if w.startswith(f"  {name} {field}:")], (
                f"{kind!r} of {name} {field}, which drifts, was not found"
            )
            found.add(kind)
        if len(found) == 2:
            break
    assert found == {"no cell drifts", "further cells"}, found


#: A sentence of one count that is untrue of a run whatever its number,
#: given the run's (cells, drifted, preserved): the sentence, or None.
_UNTRUE_OF_ONE_COUNT = {
    "preserved on all": lambda n, d, p: f"Preserved on all {n} cells." if d else None,
    "drifts on all": lambda n, d, p: f"Drifts on all {n} cells." if p and not d else None,
    "empty on all": lambda n, d, p: f"Empty on all {n} cells." if p else None,
    "preserved on P of N": (
        lambda n, d, p: f"Preserved on 0 of {n} cells." if d and not p else None
    ),
    "drifts on D of N": (
        lambda n, d, p: f"Drifts on 0 of {n} cells." if p and not d else None
    ),
    "preserved on all that": (
        lambda n, d, p: f"Preserved on all {p} cells that carry it." if d and p else None
    ),
    "drifts on all that": (
        lambda n, d, p: f"Drifts on all {d} cells that carry it." if d and p else None
    ),
}


def test_a_sentence_of_one_count_untrue_whatever_its_numbers_is_found(runs_and_docs):
    """"All N cells" of a field some cell does not share, "preserved" of a
    field preserved on none and "drifts" of one that drifts on none, each
    with the run's own number of cells, are found."""
    runs, docs = runs_and_docs
    found = set()
    for i, (name, source, target, doc) in enumerate(docs):
        for field, entry in (doc.get("per_field_expectation") or {}).items():
            if not isinstance(entry, dict):
                continue
            key = "note" if "note" in entry else "reason"
            if not isinstance(entry.get(key), str):
                continue
            n, d, p, _, _ = runs.get((source, target, field), (0, 0, 0, 0, 0))
            for kind, untrue in _UNTRUE_OF_ONE_COUNT.items():
                said = untrue(n, d, p) if kind not in found else None
                if said is None:
                    continue
                m = _COUNT_SENTENCES[kind].search(said)
                assert m, (kind, said)
                _, wrong = _counts_said_otherwise(
                    runs, _bent(docs, i, field, key, f"{entry[key]} {said}"),
                )
                assert [w for w in wrong if w.startswith(f"  {name} {field}: {m.group(0)!r}")], (
                    f"{said!r} of {name} {field} was not found"
                )
                found.add(kind)
        if len(found) == len(_UNTRUE_OF_ONE_COUNT):
            break
    assert found == set(_UNTRUE_OF_ONE_COUNT), found
