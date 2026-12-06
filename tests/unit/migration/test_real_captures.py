"""
Real-capture validation harness.

Purpose
-------
Exercise each codec's ``parse()`` against configs we didn't author.  The
per-vendor synthetic fixtures in ``tests/fixtures/<vendor>/`` prove our
codecs handle what we designed them for.  This module proves they also
survive what the *real world* looks like — carrier IOS with VRFs and
QoS, grammar kitchen-sink snippets from Batfish's parser tests, and
anything else we can get our hands on under a permissive license.

What's asserted (hard gate)
---------------------------
For every ``(codec, fixture)`` pair discovered:

1. ``codec.parse(raw)`` does not raise — real configs must never crash
   the pipeline.  Specific ParseError cases that are KNOWN-unsupported
   can be whitelisted via ``_KNOWN_UNSUPPORTED`` below; all others are a
   test failure.
2. The returned object is a ``CanonicalIntent``.
3. The parse yielded *something* — at least one xpath comes out of
   ``iter_xpaths``.  A silent return of an empty intent when the input
   clearly carries config is almost always a parser regression.

What's reported (soft, printed)
-------------------------------
Per fixture the test prints a small table showing how many of each
canonical field got populated — useful for eyeballing coverage
regressions across runs even when nothing breaks.  The
``tests/fixtures/real/RESULTS.md`` file in this tree is a
human-curated snapshot of those numbers as of the last known-good run.

Fixtures are discovered by directory name → codec mapping in
``_VENDOR_TO_CODEC`` below.  Drop new files into the right dir and they
show up automatically — see ``tests/fixtures/real/NOTICE.md`` for the
contract.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from netcanon.migration._user_secrets import holds_no_secret
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalRoutingInstance,
)

# Side-effect imports to auto-register every codec with the registry
# so ``get_codec(name)`` below can look them up by name.  If you add a
# new codec package, add its import here.
from netcanon.migration.codecs import (  # noqa: F401
    arista_eos,
    aruba_aoss,
    cisco_iosxe_cli,
    cisco_iosxr,
    cisco_nxos,
    dell_os10,
    fortigate_cli,
    juniper_junos,
    mikrotik_routeros,
    opnsense,
    vyos,
)
from netcanon.migration.codecs.base import ParseError
from netcanon.migration.codecs.registry import get_codec

pytestmark = pytest.mark.unit


REAL_FIXTURES_ROOT = (
    Path(__file__).resolve().parents[2] / "fixtures" / "real"
)

#: Fixture-directory name → registered codec name.  Single source of
#: truth lives in ``netcanon.migration.fixture_dirs`` and is shared with
#: the offline audit harness (``tools/run_full_mesh.py``) so the two
#: can't drift — they used to keep hand-replicated copies.
#:
#: When adding a fixture directory: add a row in that module.  The
#: ``test_every_fixture_dir_has_codec_mapping`` guard below fails
#: loud if a directory on disk has no mapping.
from netcanon.migration.fixture_dirs import (  # noqa: E402
    DIR_TO_CODEC_NAME as _DIR_TO_CODEC_NAME,
)


def _codec_for_dir(vendor_dir: str) -> Any:
    """Return a fresh codec instance for the *vendor_dir* fixture
    directory.  Looks up the mapping + delegates to the registry.
    Replaces the seven near-identical loader callables this module
    previously hand-maintained.
    """
    codec_name = _DIR_TO_CODEC_NAME[vendor_dir]
    return get_codec(codec_name)


# Legacy alias — kept because ``test_results_md.py`` imports it by
# name.  New code should use ``_codec_for_dir`` or the registry
# directly.
_VENDOR_TO_CODEC: dict[str, Any] = {
    vendor_dir: (lambda name=codec_name: get_codec(name))
    for vendor_dir, codec_name in _DIR_TO_CODEC_NAME.items()
}

# (fixture_path, reason) pairs where we KNOW the file exercises a codec
# input the codec doesn't yet pretend to handle.  Everything else must
# parse cleanly.
_KNOWN_UNSUPPORTED: dict[str, str] = {
    # Empty — no whitelists today.  Every fixture committed should parse.
}

# (fixture_path, reason) pairs where the fixture PARSES cleanly but the
# codec's render path can't reproduce the canonical tree bit-for-bit on
# a round-trip.  These are TODOs on the codec, not the harness — the
# fixture stays in the corpus for parse-coverage validation.
_KNOWN_ROUNDTRIP_GAPS: dict[str, str] = {
    # Every community it states is restricted (an ACL, a view), so none
    # is read.  Its trap hosts then name no community of the tree: one
    # that names none is sent the first, and there is none; one that
    # names its own names a community IOS would make a read community of
    # its own.  Each is written as a comment line, which the parser reads
    # as no host.  The job is `partial` and says each.
    "cisco_iosxe/batfish_cisco_snmp.txt": (
        "trap hosts whose every community is restricted are comment lines"
    ),
}

#: The words of the review line a renderer writes beside a tunnel the
#: tree holds no kind for, written with no mode line, which its device
#: takes for GRE (``tunnel_written_as_gre`` in
#: ``netcanon/migration/codecs/_helpers.py``).
_NO_KIND_WRITTEN_AS_GRE = (
    "the tunnel's kind is not in the tree: it is written with no mode line"
)


def _discover_fixtures() -> list[tuple[str, Path]]:
    """Return ``[(codec_key, path), ...]`` for every fixture found
    under ``tests/fixtures/real/<vendor>/``.  Filters out NOTICE /
    RESULTS / hidden files."""
    out: list[tuple[str, Path]] = []
    if not REAL_FIXTURES_ROOT.is_dir():
        return out
    for vendor_dir in sorted(REAL_FIXTURES_ROOT.iterdir()):
        if not vendor_dir.is_dir():
            continue
        codec_key = vendor_dir.name
        if codec_key not in _VENDOR_TO_CODEC:
            continue
        for path in sorted(vendor_dir.iterdir()):
            if not path.is_file():
                continue
            if path.name.startswith("."):
                continue
            # Per-vendor native extensions.  .rsc = RouterOS export,
            # .conf = FortiOS-style, .cfg = Aruba/IOS, .xml = OPNsense,
            # .set = Junos set-form (``show configuration | display set``).
            if path.suffix.lower() not in {
                ".txt", ".cfg", ".xml", ".conf", ".rsc", ".set",
            }:
                continue
            out.append((codec_key, path))
    return out


_FIXTURE_PARAMS = _discover_fixtures()


def _key(path: Path) -> str:
    """*path* as the tables of set-aside fixtures name it: relative to
    the fixtures' root, with forward slashes on every platform."""
    return str(path.relative_to(REAL_FIXTURES_ROOT)).replace("\\", "/")


def _param_id(p: tuple[str, Path]) -> str:
    codec_key, path = p
    return f"{codec_key}::{path.name}"


def _coverage(intent: CanonicalIntent) -> dict[str, int]:
    """Summarise how much canonical data got extracted — useful for
    detecting silent-drop regressions across runs."""
    return {
        "hostname": 1 if intent.hostname else 0,
        "dns_servers": len(intent.dns_servers),
        "ntp_servers": len(intent.ntp_servers),
        "interfaces": len(intent.interfaces),
        "vlans": len(intent.vlans),
        "static_routes": len(intent.static_routes),
        "lags": len(intent.lags),
        "dhcp_servers": len(intent.dhcp_servers),
        "local_users": len(intent.local_users),
        "radius_servers": len(intent.radius_servers),
        "snmp_set": 1 if intent.snmp is not None else 0,
    }


# ---------------------------------------------------------------------------
# Hard assertions
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    not _FIXTURE_PARAMS,
    reason="no real-capture fixtures present yet",
)
@pytest.mark.parametrize(
    "codec_key,path",
    _FIXTURE_PARAMS,
    ids=[_param_id(p) for p in _FIXTURE_PARAMS],
)
def test_real_capture_parses_cleanly(
    codec_key: str, path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    """Every committed real capture must parse without raising (unless
    explicitly whitelisted) and produce a non-trivial CanonicalIntent."""
    codec = _VENDOR_TO_CODEC[codec_key]()
    raw = path.read_text(encoding="utf-8", errors="replace")

    whitelist_reason = _KNOWN_UNSUPPORTED.get(_key(path))
    try:
        intent = codec.parse(raw)
    except ParseError as exc:
        if whitelist_reason is not None:
            pytest.skip(f"known-unsupported: {whitelist_reason} ({exc})")
        pytest.fail(
            f"{codec_key} raised ParseError on {path.name}: {exc}\n"
            f"First 200 chars: {raw[:200]!r}"
        )

    assert isinstance(intent, CanonicalIntent), (
        f"{codec_key}.parse({path.name}) returned "
        f"{type(intent).__name__}, expected CanonicalIntent"
    )

    # Must extract at least SOMETHING.  A zero-coverage parse of a
    # non-empty config is the silent-drop regression signature we're
    # hunting.
    coverage = _coverage(intent)
    total_extracted = sum(coverage.values())
    assert total_extracted > 0, (
        f"{codec_key}.parse({path.name}) emitted a CanonicalIntent with "
        f"zero populated fields — silent drop?  Coverage: {coverage}"
    )

    # Emit coverage on stdout so -s runs show a human-readable matrix.
    summary = ", ".join(
        f"{k}={v}" for k, v in coverage.items() if v > 0
    )
    print(f"[real-capture] {codec_key}::{path.name}  {summary}")


# ---------------------------------------------------------------------------
# Additional invariant: parse output must be deterministic
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    not _FIXTURE_PARAMS,
    reason="no real-capture fixtures present yet",
)
@pytest.mark.parametrize(
    "codec_key,path",
    _FIXTURE_PARAMS,
    ids=[_param_id(p) for p in _FIXTURE_PARAMS],
)
def test_real_capture_parse_is_deterministic(
    codec_key: str, path: Path,
) -> None:
    """Parsing the same input twice must produce structurally-identical
    trees.  Catches accidental use of ``set`` ordering, ``dict`` key
    order reliance, or time-dependent logic."""
    codec = _VENDOR_TO_CODEC[codec_key]()
    raw = path.read_text(encoding="utf-8", errors="replace")
    try:
        a = codec.parse(raw)
        b = codec.parse(raw)
    except ParseError:
        pytest.skip("parse already covered by test_real_capture_parses_cleanly")
    assert a.model_dump() == b.model_dump(), (
        f"{codec_key}.parse({path.name}) is non-deterministic"
    )


# ---------------------------------------------------------------------------
# Round-trip invariant for bidirectional codecs
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    not _FIXTURE_PARAMS,
    reason="no real-capture fixtures present yet",
)
@pytest.mark.parametrize(
    "codec_key,path",
    _FIXTURE_PARAMS,
    ids=[_param_id(p) for p in _FIXTURE_PARAMS],
)
def test_real_capture_round_trips_stable(
    codec_key: str, path: Path,
) -> None:
    """For bidirectional codecs: ``parse(render(parse(raw))) ==
    parse(raw)``.

    The render output isn't required to be byte-identical to the input
    (real configs carry comments, whitespace, unsupported directives we
    don't model).  What IS required is that the canonical
    *representation* we extract stabilises after one round-trip —
    otherwise the codec is either lossy in a way that compounds
    (bad) or non-deterministic in render (also bad).

    Skips parse_only codecs (cisco_iosxe_cli) and any fixture that
    already raised in parse (covered by the sibling test).
    """
    codec = _VENDOR_TO_CODEC[codec_key]()
    if getattr(codec.__class__, "direction", "") == "parse_only":
        pytest.skip(f"{codec_key} is parse_only; round-trip not applicable")

    gap_reason = _KNOWN_ROUNDTRIP_GAPS.get(_key(path))

    raw = path.read_text(encoding="utf-8", errors="replace")
    try:
        first = codec.parse(raw)
    except ParseError:
        pytest.skip("parse failure already reported by sibling test")

    try:
        rendered = codec.render(first)
    except Exception as exc:
        pytest.fail(
            f"{codec_key}.render() blew up on the parsed-from-real intent: {exc}"
        )

    try:
        second = codec.parse(rendered)
    except ParseError as exc:
        pytest.fail(
            f"{codec_key}.parse(render(parse(raw))) ParseError: {exc}\n"
            f"Rendered (first 400 chars): {rendered[:400]!r}"
        )

    # Strip metadata that encodes WHICH parse produced the tree — it's
    # not a round-trip stability property.
    #
    # Also sort list fields where ordering is cosmetic (interfaces,
    # vlans, static_routes, lags): renderers may emit sections in a
    # different order than the source file (e.g. Aruba emits VLAN
    # stanzas before interfaces but templates often put interfaces
    # first), so a first parse sees a different list order than a
    # re-parse even though canonical meaning is identical.  Sorting
    # by the natural identity key for each type gives us the semantic
    # equality check we actually want.
    # A VRF the first parse's interfaces or routes name and no
    # instance declares is defined by a renderer whose platform
    # refuses a VRF it does not have (IOS-XE `vrf forwarding`), so
    # the re-parse holds an instance of nothing but that name.  It
    # says no more than the naming did, and is left out of the
    # re-parse; an instance with anything more in it, or of a VRF
    # the first parse declares, is compared.
    implied = {
        i.vrf for i in first.interfaces if i.vrf
    } | {r.vrf for r in first.static_routes if r.vrf}
    implied -= {r.name for r in first.routing_instances}

    def _compare(
        intent: CanonicalIntent, implied: frozenset[str] = frozenset(),
    ) -> dict[str, Any]:
        d = intent.model_dump()
        d.pop("source_vendor", None)
        d.pop("source_format", None)
        d.pop("source_version", None)
        # Notification surface populated only on the SOURCE-side parse;
        # render() doesn't re-emit Tier-3 stanzas, so the second parse
        # naturally produces an empty list.  Excluding it from round-
        # trip comparison aligns with how source_vendor / format /
        # version are excluded — both are metadata about the input,
        # not canonical config data.
        d.pop("dropped_tier3_sections", None)
        # A codec that declares /routing/static-route non-supported (e.g.
        # opnsense: parse harvests the <gateways> default route +
        # <staticroutes> entries (#15) but render emits no <staticroutes>
        # block — declared lossy) cannot round-trip the field: the first
        # parse yields routes, render drops them, the re-parse yields none.
        # Exclude it so the round-trip stability check still covers every
        # field the codec CAN render.
        if codec.capabilities.classify("/routing/static-route") != "supported":
            d.pop("static_routes", None)
        # The same for a DHCP pool the codec reads and declares it does
        # not write (aruba_aoss: `dhcp-server pool` is parsed, and the
        # render writes a comment for each pool): the first parse has
        # the pools, the re-parse none.
        if codec.capabilities.classify("/dhcp-servers/pool") == "unsupported":
            d.pop("dhcp_servers", None)
        # An account with no password is not written, on its own
        # codec too (test_an_account_with_no_password.py): the first
        # parse has it, the re-parse does not.
        d["local_users"] = [
            u for u in d["local_users"]
            if not holds_no_secret(u["hashed_password"])
        ]
        d["routing_instances"] = [
            r for r in d["routing_instances"]
            if r["name"] not in implied
            or r != CanonicalRoutingInstance(name=r["name"]).model_dump()
        ]
        # Sort collections by natural identity key.
        for key, id_key in [
            ("interfaces", "name"),
            ("vlans", "id"),
            ("static_routes", "destination"),
            ("lags", "name"),
            ("dhcp_servers", "network"),
            ("local_users", "name"),
            ("radius_servers", "host"),
            # routing_instances order is cosmetic (a set of VRFs /
            # MAC-VRFs has no inherent order), same class as the
            # collections above.  A renderer may emit them in a
            # different order than the source file — e.g. EVPN MAC-VRFs
            # keyed off VLAN names whose synthesis order shifts on a
            # re-parse of rendered output.  Sort by name so the
            # comparison checks canonical *meaning*, not emission order.
            ("routing_instances", "name"),
        ]:
            if key in d and isinstance(d[key], list):
                d[key] = sorted(d[key], key=lambda x: x.get(id_key, ""))
        # Sort INNER port-membership lists on each VLAN.  These are
        # set-semantic in canonical (port X is or isn't a member of
        # VLAN Y; order is cosmetic).  Without this, a render that
        # reorders interface emission (e.g. natural port-name sort)
        # produces port lists in a different order than the source
        # file's order, even though set membership is identical.  The
        # round-trip property we care about is canonical *meaning*,
        # not list ordering.
        for v in d.get("vlans", []):
            if isinstance(v.get("tagged_ports"), list):
                v["tagged_ports"] = sorted(v["tagged_ports"])
            if isinstance(v.get("untagged_ports"), list):
                v["untagged_ports"] = sorted(v["untagged_ports"])
        # Same for LAG members + interface trunk-allowed lists.
        for lag in d.get("lags", []):
            if isinstance(lag.get("members"), list):
                lag["members"] = sorted(lag["members"])
        for iface in d.get("interfaces", []):
            if isinstance(iface.get("trunk_allowed_vlans"), list):
                iface["trunk_allowed_vlans"] = sorted(
                    iface["trunk_allowed_vlans"]
                )
        return d

    # A tunnel the first parse holds no kind for (a mode its parser
    # does not read, and the parse says so in a row) is written with
    # no mode line, which the device takes for GRE, and the re-parse
    # reads GRE.  The output says so beside it, in a review line that
    # holds the job.  The kind is set aside for such a tunnel only,
    # and only where the output has that line once for each.
    kindless = {
        i.name for i in first.interfaces
        if i.interface_type == "ianaift:tunnel" and not i.tunnel_type
    }
    regained = [
        i for i in second.interfaces
        if i.name in kindless and i.tunnel_type == "gre"
    ]
    if regained and rendered.count(_NO_KIND_WRITTEN_AS_GRE) == len(regained):
        for iface in regained:
            iface.tunnel_type = ""

    # A known gap is set aside only while it is one: a fixture of the
    # table that round-trips now fails, so that the change that closes
    # the gap takes its entry out, rather than leave a test skipped that
    # would pass.
    if gap_reason is not None:
        if _compare(first) == _compare(second, frozenset(implied)):
            pytest.fail(
                f"{codec_key} round-trips {path.name} now: take its entry "
                f"out of _KNOWN_ROUNDTRIP_GAPS ({gap_reason})"
            )
        pytest.skip(f"known round-trip gap: {gap_reason}")

    assert _compare(first) == _compare(second, frozenset(implied)), (
        f"{codec_key} round-trip not stable on {path.name}: "
        f"canonical representation changed after parse->render->parse"
    )


# ---------------------------------------------------------------------------
# Drift guards — fail loud on structural mismatches between the
# fixture tree, the codec registry, and the mapping above.
# ---------------------------------------------------------------------------


def test_every_set_aside_fixture_is_committed() -> None:
    """An entry of ``_KNOWN_ROUNDTRIP_GAPS`` or ``_KNOWN_UNSUPPORTED``
    for a fixture that was renamed or removed sets nothing aside and
    never fails: each names a fixture this module runs."""
    committed = {_key(path) for _, path in _FIXTURE_PARAMS}
    assert set(_KNOWN_ROUNDTRIP_GAPS) - committed == set()
    assert set(_KNOWN_UNSUPPORTED) - committed == set()


def test_a_known_gap_that_round_trips_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """The round-trip test, handed an entry for a fixture that
    round-trips, fails and names the entry: the defect the table is
    guarded for is an entry left in after its gap closed."""
    codec_key, path = next(
        (key, path) for key, path in _FIXTURE_PARAMS
        if key == "arista_eos" and _key(path) not in _KNOWN_ROUNDTRIP_GAPS
    )
    monkeypatch.setitem(_KNOWN_ROUNDTRIP_GAPS, _key(path), "fake gap")
    # Every outcome is caught: a skip let through here would skip this
    # test too, and a skipped guard passes a local run.
    with pytest.raises(BaseException) as raised:
        test_real_capture_round_trips_stable(codec_key, path)
    assert raised.type is pytest.fail.Exception, raised.type
    assert "take its entry out" in str(raised.value)


def test_every_fixture_dir_has_codec_mapping() -> None:
    """Every non-hidden, non-underscored subdirectory under
    ``tests/fixtures/real/`` must appear in ``_DIR_TO_CODEC_NAME``.
    Guard against adding a new fixture directory (e.g.
    ``tests/fixtures/real/aos_cx/``) without wiring it to a codec —
    the old _discover_fixtures loop silently skipped unmapped
    directories, which means unmapped fixtures got zero validation
    coverage.

    Underscore-prefixed directories (e.g. ``_cross_mesh_runs/``) are
    operator scratch space owned by ``tools/``-layer scripts and are
    intentionally exempt; ``.gitignore`` excludes their contents from
    version control.
    """
    if not REAL_FIXTURES_ROOT.is_dir():
        pytest.skip(f"{REAL_FIXTURES_ROOT} does not exist")
    subdirs = [
        d.name for d in REAL_FIXTURES_ROOT.iterdir()
        if d.is_dir()
        and not d.name.startswith(".")
        and not d.name.startswith("_")
    ]
    missing = [d for d in subdirs if d not in _DIR_TO_CODEC_NAME]
    assert not missing, (
        f"Fixture directories with no codec mapping: {missing}.  "
        f"Add them to ``_DIR_TO_CODEC_NAME`` at the top of this "
        f"file, or remove the directories.  Known mappings: "
        f"{sorted(_DIR_TO_CODEC_NAME.keys())}"
    )


def test_every_mapped_codec_is_registered() -> None:
    """Every codec name referenced by ``_DIR_TO_CODEC_NAME`` must
    exist in the registry.  Guards against typos + against removing
    a codec package without cleaning up this dict."""
    from netcanon.migration.codecs.registry import list_codecs
    registered = set(list_codecs())
    bad = [
        (vendor_dir, codec_name)
        for vendor_dir, codec_name in _DIR_TO_CODEC_NAME.items()
        if codec_name not in registered
    ]
    assert not bad, (
        f"Fixture-directory mappings reference unregistered codecs: "
        f"{bad}.  Registered codecs: {sorted(registered)}"
    )


# ---------------------------------------------------------------------------
# GAP-EVPN-2: VXLAN source-interface + udp-port survival on real captures.
#
# Asserts that switch-level VTEP settings (vxlan source-interface +
# vxlan udp-port on Arista; switch-options vtep-source-interface +
# vxlan-port on Junos) populate onto every CanonicalVxlan record at
# parse time.  Pinpointed regression guard against the silent-drop bug
# pattern (#2) flagged in translator-plans.txt.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "fixture_relpath,expected_source_interface",
    [
        # karneliuk_a_eos1_eos4260: ``vxlan source-interface Loopback0``
        ("arista_eos/karneliuk_a_eos1_eos4260.txt", "Loopback0"),
        # batfish_labval_dc1_leaf2a_eos4230: ``vxlan source-interface Loopback1``
        ("arista_eos/batfish_labval_dc1_leaf2a_eos4230.txt", "Loopback1"),
    ],
)
def test_arista_vxlan_source_interface_survives_parse(
    fixture_relpath: str, expected_source_interface: str,
) -> None:
    """VXLAN source-interface must populate onto every CanonicalVxlan
    record when the fixture declares the switch-level setting."""
    path = REAL_FIXTURES_ROOT / fixture_relpath
    if not path.is_file():
        pytest.skip(f"fixture {fixture_relpath} not present")
    codec = get_codec("arista_eos")
    raw = path.read_text(encoding="utf-8", errors="replace")
    intent = codec.parse(raw)
    assert intent.vxlan_vnis, (
        f"{fixture_relpath} produced no CanonicalVxlan records — "
        f"VLAN-to-VNI parse regression?"
    )
    for rec in intent.vxlan_vnis:
        assert rec.source_interface == expected_source_interface, (
            f"{fixture_relpath}: VNI {rec.vni} parsed with "
            f"source_interface={rec.source_interface!r}, expected "
            f"{expected_source_interface!r}"
        )
        assert rec.udp_port == 4789  # both fixtures use the IANA default


# ---------------------------------------------------------------------------
# GAP-EVPN-1: ``router bgp / vlan N / rd ... / route-target both ...``
# populates a CanonicalRoutingInstance keyed by the matching
# CanonicalVlan.name with ``instance_type="mac-vrf"``.  Regression
# guard against the silent-drop bug pattern (#1) flagged in
# translator-plans.txt.
# ---------------------------------------------------------------------------


def test_ipv6_addresses_survive_real_capture_parse() -> None:
    """GAP-EVPN-3: every real-capture fixture that carries static IPv6
    addresses must have those addresses survive on the canonical
    CanonicalInterface.ipv6_addresses field.

    Vendor coverage exercised here:
        * arista_eos / karneliuk_a_eos1_eos4260.txt — Management1
          carries ``ipv6 address fc00:192:168:100::62/64`` (the
          regression target).
        * cisco_iosxe / batfish_cisco_interface.txt — multiple v6
          addresses including a /128 loopback and a /64 SVI.
        * junos / buraglio_netlab_junos184.set — em0 + lo0 carry
          ``family inet6 address`` lines.
        * junos / batfish_evpntype5_router1_junos2541.set — fxp0
          v6 management address.

    The aruba real-capture has only ``ipv6 address dhcp full``
    (stateless DHCP) which doesn't represent a static address;
    fortigate's only v6 lines are the ``set ip6-address ::/0``
    placeholders that we filter; opnsense's v6 lines are
    ``dhcp6`` / ``idassoc6`` keyword markers that we also filter.
    Those vendors are deliberately not asserted here.
    """
    cases = [
        # (fixture_path, codec_id, expected_address, expected_prefix)
        (
            "arista_eos/karneliuk_a_eos1_eos4260.txt",
            "arista_eos",
            "fc00:192:168:100::62",
            64,
        ),
        (
            "cisco_iosxe/batfish_cisco_interface.txt",
            "cisco_iosxe_cli",
            "2001:60:0:C00::B",
            128,
        ),
        (
            "junos/buraglio_netlab_junos184.set",
            "juniper_junos",
            "2001:db8:293:1::fd",
            128,
        ),
        (
            "junos/batfish_evpntype5_router1_junos2541.set",
            "juniper_junos",
            "2001:db8::2",
            64,
        ),
    ]
    for fixture_rel, codec_id, expected_ip, expected_prefix in cases:
        path = REAL_FIXTURES_ROOT / fixture_rel
        if not path.is_file():
            continue
        codec = get_codec(codec_id)
        raw = path.read_text(encoding="utf-8", errors="replace")
        intent = codec.parse(raw)
        observed = [
            (a.ip, a.prefix_length)
            for iface in intent.interfaces
            for a in iface.ipv6_addresses
        ]
        assert (expected_ip, expected_prefix) in observed, (
            f"Expected ({expected_ip}, /{expected_prefix}) in "
            f"{fixture_rel}; observed={observed}"
        )


def test_arista_bgp_vlan_mac_vrf_survives_karneliuk_parse() -> None:
    """The karneliuk EOS 4.26 fixture declares
    ``router bgp 65033 / vlan 100 / rd 10.0.255.33:100 /
    route-target both 65000:100``.  All three pieces must populate a
    CanonicalRoutingInstance keyed ``Tenant_100`` (the matching
    CanonicalVlan.name)."""
    path = (
        REAL_FIXTURES_ROOT / "arista_eos" / "karneliuk_a_eos1_eos4260.txt"
    )
    if not path.is_file():
        pytest.skip("karneliuk fixture not present")
    codec = get_codec("arista_eos")
    raw = path.read_text(encoding="utf-8", errors="replace")
    intent = codec.parse(raw)
    ri = next(
        (r for r in intent.routing_instances if r.name == "Tenant_100"),
        None,
    )
    assert ri is not None, (
        f"Expected MAC-VRF for VLAN 100 named Tenant_100; got "
        f"routing_instances={[r.name for r in intent.routing_instances]}"
    )
    assert ri.instance_type == "mac-vrf"
    assert ri.route_distinguisher == "10.0.255.33:100"
    assert ri.rt_imports == ["65000:100"]
    assert ri.rt_exports == ["65000:100"]


@pytest.mark.skipif(
    not _FIXTURE_PARAMS,
    reason="no real-capture fixtures present yet",
)
@pytest.mark.parametrize(
    "codec_key,path",
    _FIXTURE_PARAMS,
    ids=[_param_id(p) for p in _FIXTURE_PARAMS],
)
def test_real_capture_detects_to_unique_codec(
    codec_key: str, path: Path,
) -> None:
    """Auto-detection must resolve every real capture to its own codec
    as the *sole* top scorer.

    Guards the silent failure mode flagged in the 2026-06 review: the
    structural-fallback codecs (NX-OS / AOS-CX / VyOS) all return a
    confidence of 90, ``detect_codec`` breaks score ties alphabetically,
    and the /migrate UI pre-selects only ``candidates[0]``.  A real
    capture that merely *tied* at the top would be silently
    mis-pre-selected.  We assert the expected codec both wins and wins
    outright (strictly above the runner-up) — a genuine config's vendor
    signature is expected to break any structural tie.

    Detection runs over the whole fixture (not the production 500-byte
    prefix) so the committed attribution header can't crowd the vendor
    marker out of the probe window; this exercises the discrimination of
    the probes, not the prefix cutoff.
    """
    from netcanon.services.migration_detect import detect_codec

    expected = _DIR_TO_CODEC_NAME[codec_key]
    raw = path.read_text(encoding="utf-8", errors="replace")
    ranked = detect_codec(raw, probe_bytes=max(len(raw), 1))

    assert ranked, (
        f"{path.name}: no codec detected it at all (expected {expected})"
    )
    top = ranked[0]
    assert top.codec == expected, (
        f"{path.name}: detected as {top.codec} (conf {top.confidence}), "
        f"expected {expected}.  Ranking: "
        f"{[(c.codec, c.confidence) for c in ranked[:4]]}"
    )
    if len(ranked) > 1:
        assert ranked[1].confidence < top.confidence, (
            f"{path.name}: top score {top.confidence} is TIED by "
            f"{ranked[1].codec} — detection would break this tie "
            f"silently/alphabetically.  Ranking: "
            f"{[(c.codec, c.confidence) for c in ranked[:4]]}"
        )


@pytest.mark.parametrize(
    "codec_key,path",
    _FIXTURE_PARAMS,
    ids=[_param_id(p) for p in _FIXTURE_PARAMS],
)
def test_real_capture_is_never_mis_attributed_at_production_window(
    codec_key: str, path: Path,
) -> None:
    """At the PRODUCTION probe window, a capture may go undetected — but
    it must never be claimed by the WRONG codec.

    The sibling test above deliberately runs at whole-file width to
    exercise probe *discrimination*.  That left nothing measuring the
    cutoff over real data, so the repo had a green corpus-wide detection
    guard for a code path the operator never runs — the same shape as
    the fidelity harness auditing a path the default endpoint doesn't
    use.  A wrong-vendor claim at the real window (defect D5: Dell
    Force10 OS9 taken as Cisco IOS-XE at confidence 95) was invisible to
    it.

    When this landed it could only assert the weaker property — that a
    capture is never claimed by the WRONG codec — because 17 fixtures
    across nine vendors returned no candidate at all at the then-500-byte
    window.  #483 widened the window to 64 KiB after measuring the sweep,
    and the corpus now detects **90 / 0 / 0**, so this asserts the full
    property: every committed capture resolves to its own codec at the
    width the operator actually gets.

    Both halves matter and are asserted separately, because they fail for
    different reasons: silence means no codec saw its marker (a window or
    marker-set problem), while a wrong claim means another codec's marker
    outscored the right one (a probe-discrimination problem).
    """
    from netcanon.services.migration_detect import detect_codec

    expected = _DIR_TO_CODEC_NAME[codec_key]
    raw = path.read_text(encoding="utf-8", errors="replace")
    ranked = detect_codec(raw)

    assert ranked, (
        f"{path.name}: no codec recognised this at the production probe "
        f"window.  Silence is safer than a wrong answer, but the corpus "
        f"measured 90/0/0 when this ratchet was set — so this is a "
        f"regression, not a known limitation."
    )
    top = ranked[0]
    assert top.codec == expected, (
        f"{path.name}: at the PRODUCTION probe window this is claimed by "
        f"{top.codec} (confidence {top.confidence}) but it is a "
        f"{expected} capture.  A confident wrong answer is worse than "
        f"silence.  Ranking: {[(c.codec, c.confidence) for c in ranked[:4]]}"
    )


def test_every_mapped_fixture_dir_yields_at_least_one_capture() -> None:
    """Vacuous-skip guard (run3 ``data-driven-harness-vacuous-skip``).

    The parametrized real-capture suites above ``@skipif`` away to GREEN
    if ``_discover_fixtures`` returns ``[]`` — a relocated fixture root
    or a broken extension filter would silently erase coverage without
    failing the build.  Assert every mapped vendor directory that exists
    on disk contributes at least one discovered fixture.
    """
    # The fixture root is a committed directory — its ABSENCE is the exact
    # failure this canary exists to catch (relocated/renamed root → discovery
    # returns [] → the parametrized suites skip to green).  Skipping here too
    # would let that failure pass silently, so assert instead of skip (T8).
    assert REAL_FIXTURES_ROOT.is_dir(), (
        f"{REAL_FIXTURES_ROOT} is missing — the real-capture corpus root "
        "vanished, so ~300 parametrized tests silently skipped to green. "
        "Restore the fixture root / fix _DIR_TO_CODEC_NAME."
    )
    covered = {codec_key for codec_key, _ in _FIXTURE_PARAMS}
    expected = {
        vendor_dir
        for vendor_dir in _DIR_TO_CODEC_NAME
        if (REAL_FIXTURES_ROOT / vendor_dir).is_dir()
    }
    missing = expected - covered
    assert not missing, (
        f"Real-capture corpus: mapped vendor dirs with no discovered "
        f"fixture: {sorted(missing)} (discovery found "
        f"{len(_FIXTURE_PARAMS)} fixtures across {len(covered)} dirs).  "
        f"A populated dir contributing zero fixtures means the "
        f"parametrized parse/round-trip coverage silently vanished."
    )
