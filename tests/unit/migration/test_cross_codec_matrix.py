"""
Full-mesh cross-codec translation matrix.

Auto-generates a parametrized test per ``(source, target)`` pair
where the two codecs share at least one :class:`DeviceClass`, using
each source codec's declared ``sample_input`` as the fixture.  A
pair is left out at collection (:func:`_why_not`), never skipped, so
that no id of the matrix skips on every run:

  * A codec onto itself — covered by the per-codec round-trip tests.
  * The mock codec — its tree is a flat dict of its own shape.
  * The pair shares no device class — the class guard correctly
    refuses to translate (e.g. a pure-firewall codec to a pure-
    switch codec).  This is expected, not a failure.
  * The source codec declares no sample_input — nothing to feed.
  * The target codec is ``parse_only`` — the pipeline would fail
    for a separate, well-tested reason (render-error).

Goal of the matrix is catching **cross-vendor regressions**: when
adding a new codec, or fixing one, changes to the canonical tree
or a renderer must not break any OTHER pair.  The matrix expands
to O(n²) as codecs are added, so running it on every CI pass is
still fast (all renderers are pure-function).

Historical precedent: the OPNsense renderer's bare-numeric
interface-name XML-tag bug was only caught by a hand-written
Aruba→OPNsense test.  This matrix would have caught it
immediately when the Aruba codec landed.
"""

from __future__ import annotations

from itertools import product

import pytest

import netcanon.migration  # noqa: F401 — side-effect: register codecs
from netcanon.migration.codecs.registry import get_codec, list_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit


def _pair_id(src_name: str, tgt_name: str) -> str:
    """Human-readable pytest test ID for a (source, target) pair."""
    return f"{src_name}__to__{tgt_name}"


def _why_not(src_name: str, tgt_name: str) -> str:
    """Why the pair is not in the matrix, or ``""`` where it is.

    Every reason is known before a test runs, so a pair it holds for
    is left out at collection: as a skip, it was an id that skipped on
    every run, which the skip pin (``tests/allowed_skips.py``) counted
    as expected.
    """
    if src_name == tgt_name:
        return "a codec onto itself is covered by its round-trip tests"
    if "mock" in (src_name, tgt_name):
        return "the mock codec's tree is a flat dict of its own shape"
    src, tgt = get_codec(src_name), get_codec(tgt_name)
    if not getattr(src, "sample_input", ""):
        return f"{src_name!r} has no sample_input"
    if getattr(tgt, "direction", "bidirectional") == "parse_only":
        return f"{tgt_name!r} is parse-only"
    if not set(src.capabilities.device_classes) & set(tgt.capabilities.device_classes):
        return "no shared device class"
    return ""


def _enumerate_pairs() -> list[tuple[str, str]]:
    """Every ordered (source, target) codec pair the matrix translates
    (:func:`_why_not`)."""
    names = list_codecs()
    return [pair for pair in product(names, names) if not _why_not(*pair)]


# Pre-enumerate so pytest parametrize sees a stable list.
_ALL_PAIRS = _enumerate_pairs()


@pytest.mark.parametrize(
    ("src_name", "tgt_name"),
    _ALL_PAIRS,
    ids=[_pair_id(s, t) for s, t in _ALL_PAIRS],
)
def test_cross_codec_translation_does_not_crash(
    src_name: str, tgt_name: str,
) -> None:
    """For every compatible pair (:func:`_why_not`), running
    ``src.sample_input`` through the pipeline must produce a
    ``completed`` or ``partial`` job.
    """
    src = get_codec(src_name)
    tgt = get_codec(tgt_name)
    job = run_plan(src, tgt, src.sample_input)

    # ``partial`` is a legitimate terminal state when the target
    # honestly declares some source surfaces as unsupported (e.g. the
    # cisco_iosxe NETCONF codec is a Phase 0.5 stub whose render emits
    # only the openconfig-interfaces subtree — Wave 10γ-2 lifted the
    # remaining surfaces from ``supported`` to ``unsupported``).  The
    # render still produced output; the job's validation flagged the
    # gap.  ``completed`` is the happy path; ``partial`` is the
    # honestly-declared narrow-coverage path.
    assert job.status in (
        MigrationJobStatus.completed,
        MigrationJobStatus.partial,
    ), (
        f"{_pair_id(src_name, tgt_name)}: expected terminal-success "
        f"(completed or partial), got {job.status.value}; "
        f"error={job.error!r}"
    )
    assert job.rendered, (
        f"{_pair_id(src_name, tgt_name)}: terminal-success but "
        f"rendered is empty"
    )


@pytest.mark.parametrize(
    ("src_name", "tgt_name"),
    _ALL_PAIRS,
    ids=[_pair_id(s, t) for s, t in _ALL_PAIRS],
)
def test_every_source_ip_appears_in_rendered_output(
    src_name: str, tgt_name: str,
) -> None:
    """Silent-drop invariant: every IPv4 address in the parsed-source
    tree must appear as a literal substring in the target codec's
    rendered output.  If an IP vanishes between parse and render, the
    translator is losing data.

    Historical context: added after a user reported that
    `interface Vlan11 / ip address 192.168.11.252 ...` rendered to
    Aruba AOS-S produced a valid-looking config with the SVI IP
    entirely missing — the kind of silent data loss invisible
    unless you diff the trees.  See translator-plans.txt "KNOWN
    DATA-LOSS BUGS / BUG 1".

    The invariant is substring-based rather than re-parse based so
    it doesn't depend on the target's parser being able to consume
    foreign-vendor interface names (e.g. AOS-S's parser does not
    accept ``GigabitEthernet0/0/0`` because that's a Cisco-only name
    shape — but the IP on that interface still reaches the rendered
    text, which is what matters).

    The pairs are the sibling crash test's (:func:`_why_not`).  A
    sample with no address would make the check hold of nothing, so
    it fails rather than skips.
    """
    src = get_codec(src_name)
    tgt = get_codec(tgt_name)

    # Collect every IPv4 address from the canonical source tree —
    # both on interfaces AND on VLAN SVI records.
    src_tree = src.parse(src.sample_input)
    source_ips = _collect_source_ips(src_tree)
    assert source_ips, f"{src_name!r}'s sample_input has no IPv4 address to look for"

    rendered = tgt.render(src_tree)

    missing = [ip for ip in source_ips if ip not in rendered]
    assert not missing, (
        f"{_pair_id(src_name, tgt_name)}: translator silently dropped "
        f"{len(missing)} IP(s) during render: {missing}.  "
        f"Every IP from the source tree must appear in the rendered "
        f"output, otherwise data is being lost."
    )


def _collect_source_ips(tree) -> list[str]:
    """Every IP address in the canonical tree, de-duplicated.

    Covers addresses on interfaces AND on VLAN SVI records (IOS-XE
    CLI populates both when `interface Vlan<N>` has an IP).
    """
    seen: list[str] = []
    for iface in tree.interfaces:
        for addr in iface.ipv4_addresses:
            if addr.ip not in seen:
                seen.append(addr.ip)
    for vlan in tree.vlans:
        for addr in vlan.ipv4_addresses:
            if addr.ip not in seen:
                seen.append(addr.ip)
    return seen


def test_matrix_covers_at_least_fifteen_pairs():
    """Sanity check: once the ecosystem has 5+ real codecs, the
    compatible matrix should have at least 15 non-trivial pairs
    (every real-to-real pair that shares a device class)."""
    covered = len(_ALL_PAIRS)
    assert covered >= 15, (
        f"only {covered} real-to-real cross-vendor pairs compatible; "
        f"add more codecs or broaden device_classes"
    )
