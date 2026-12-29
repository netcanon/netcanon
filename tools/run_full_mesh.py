#!/usr/bin/env python
"""
Cross-mesh translation fidelity runner (Phase 1 of the audit).

Walks every committed fixture (both real-world captures and synthetic
hand-authored kitchen-sinks) × every bidirectional codec in the registry,
performs ``target_codec.parse(target_codec.render(source_codec.parse(raw)))``,
and records per-canonical-field drift between the source-side canonical
tree and the round-tripped target-side canonical tree.

The source side of that comparison is a ``deepcopy`` taken BEFORE the
render, not the tree the render was handed — ``render`` may mutate its
argument (see :func:`process_cell`).

What this is
------------
A *mechanical* drift report.  It tells you which top-level
:class:`CanonicalIntent` fields survived a parse-render-parse trip
through each target codec, and which dropped or mutated.  It does NOT
yet tell you whether that drift is expected (target vendor genuinely
has no concept of feature X) or a codec defect.  Phase 3 of the audit
adds vendor-doc-grounded expectations to interpret the matrix; this
script is the foundation it consumes.

Operator usage
--------------

    python tools/run_full_mesh.py [--matrix]

Outputs a timestamped JSON file under
``tests/fixtures/real/_cross_mesh_runs/<timestamp>.json``.  Pass
``--matrix`` to ALSO regenerate ``tests/fixtures/real/CROSS_MESH_RESULTS.md``
from that JSON (the operator commits the .md manually; per-run JSON is
gitignored).

Architecture
------------
* Real fixture source-codec discovery mirrors
  ``tests/unit/migration/test_real_captures.py::_DIR_TO_CODEC_NAME``
  (human-short labels bridged to format-qualified codec names).
* Synthetic fixture discovery uses the directory name as the codec name
  directly — kitchen-sinks live at
  ``tests/fixtures/synthetic/<codec_name>/kitchen_sink.<ext>`` and the
  parent dir IS the registered ``CodecBase.name``.
* Target-codec discovery walks the codec registry and filters to
  ``direction == "bidirectional"`` (skips parse_only + the mock codec).
* Drift is computed via :func:`compute_field_disposition`, exposed for
  unit testing.
* "fields_unsupported_in_target" is derived from each target codec's
  ``CapabilityMatrix.unsupported`` declaration (vxlan_vnis declared
  unsupported on aruba_aoss → drift on that field is expected, not a
  codec bug).
* ``trivially_preserved`` flags — Wave 10α.  Per-field bool flagging
  cells where both source and target sides are in zero-state (empty
  list, empty dict, None / "" / 0 scalar).  Phase 4's reconciler routes
  these to ``TRIVIAL_EMPTY`` so they don't masquerade as
  ``METHODOLOGY_ISSUE_under``.
* ``subfields_with_data`` — Wave 10γ.  On list-parent records, the
  union of sub-field names that have non-empty data on at least one
  record across both sides.  Phase 4's sub-field cascade reads this
  set so a list with rows but no data on a given sub-field
  (e.g. ``interfaces`` populated but every row's ``switchport_mode``
  is None) routes to ``TRIVIAL_EMPTY``.
  On a dict field (``snmp``), the attributes that have data on either
  side, so that an ``snmp.location`` empty on both sides routes there
  as well -- also where only one side holds the dict (a target that
  writes no ``snmp``).

Constraints honoured
--------------------
* Standalone executable — no pytest dependency at runtime.
* Self-contained — no internet, no external API calls.
* Honest about misses — fixtures with no source-codec mapping are
  reported in the JSON's ``unmapped_fixtures`` field, not silently
  dropped.
* Idempotent — re-running produces a new timestamped JSON; the matrix
  .md gets overwritten when ``--matrix`` is passed.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
import time
import traceback
from collections import deque
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Make repo root importable when invoked directly via
# ``python tools/run_full_mesh.py`` from any working directory.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from netcanon.migration._disabled_accounts import (  # noqa: E402
    without_disabled_accounts,
)

# Side-effect imports register every codec with the registry.
from netcanon.migration._routing_instances import (  # noqa: E402
    mac_vrfs_of_no_vlan,
)
from netcanon.migration.canonical.intent import (  # noqa: E402
    CanonicalIntent,
    CanonicalRoutingInstance,
)
from netcanon.migration.canonical.transforms import (  # noqa: E402
    ports_with_sub_interfaces,
)
from netcanon.migration.codecs import (  # noqa: E402, F401
    arista_eos,
    aruba_aoscx,
    aruba_aoss,
    cisco_iosxe,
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
from netcanon.migration.codecs.base import CodecBase  # noqa: E402
from netcanon.migration.codecs.registry import (  # noqa: E402
    get_codec,
    list_codecs,
)

REAL_FIXTURES_ROOT = _REPO_ROOT / "tests" / "fixtures" / "real"
SYNTHETIC_FIXTURES_ROOT = _REPO_ROOT / "tests" / "fixtures" / "synthetic"
RUNS_DIR = REAL_FIXTURES_ROOT / "_cross_mesh_runs"
MATRIX_PATH = REAL_FIXTURES_ROOT / "CROSS_MESH_RESULTS.md"


# Fixture-directory -> codec mapping.  Imported from the netcanon
# package (NOT the pytest harness) so this script stays standalone while
# sharing one source of truth with test_real_captures.py — the two used
# to keep hand-replicated copies that drifted (see project memory).
from netcanon.migration.fixture_dirs import (  # noqa: E402
    DIR_TO_CODEC_NAME as _DIR_TO_CODEC_NAME,
)

#: Per-vendor native fixture extensions.  Mirrors the filter in
#: ``test_real_captures.py::_discover_fixtures``.
_FIXTURE_EXTENSIONS = {".txt", ".cfg", ".xml", ".conf", ".rsc", ".set"}


# Top-level CanonicalIntent fields we audit drift on.  Intentionally
# excludes the metadata fields (source_vendor / source_format /
# source_version) — those describe WHICH parser ran, not what survived.
_AUDITED_FIELDS: tuple[str, ...] = (
    "hostname",
    "domain",
    "dns_servers",
    "ntp_servers",
    "timezone",
    "syslog_servers",
    "interfaces",
    "vlans",
    "static_routes",
    "dhcp_servers",
    "snmp",
    "lags",
    "local_users",
    "radius_servers",
    "vxlan_vnis",
    "evpn_type5_routes",
    "routing_instances",
    "raw_sections",
    "apply_groups",
    "group_content",
    # v0.2.0 Wave A ship-before-wire — every codec currently declares
    # ``/anycast-gateway-mac`` ``unsupported`` so the audit cell flags
    # the drop as expected; per-codec wire-up in Wave C will flip the
    # capability declaration to ``supported`` for codecs with native
    # anycast grammar (Junos, Arista EOS, Cisco IOS-XE SD-Access).
    "anycast_gateway_mac",
)


# Mapping from canonical field name → the IDENTITY xpath(s) that make a
# record of that field exist at all.  A field is "unsupported by design"
# for a target ONLY when the target declares that identity leaf
# unsupported — i.e. the record itself cannot be represented, so drift on
# it is expected, not a defect.  If merely a SUB-detail is unsupported
# (e.g. ``/vxlan-vnis/udp-port`` while ``/vxlan-vnis/vni`` is supported),
# the record still renders and any drift on it is a REAL loss the ratchet
# must SEE, not mask.
#
# (HEAD-review Fid-F2) The previous rule matched ``any(startswith(prefix))``
# over the whole ``/<field>/`` prefix, so a single unsupported sub-leaf
# (aruba_aoscx/vyos declare only ``/vxlan-vnis/l2vni-route-target`` +
# ``/routing-instances/instance/{description,route-distinguisher,rt-*,
# l3-vni}`` while their identity ``/vxlan-vnis/vni`` +
# ``/routing-instances/instance/name`` are SUPPORTED) flagged the WHOLE
# field unsupported-by-design and structurally blinded the drift ratchet —
# the only mesh guard for those two YAML-less codecs — to VXLAN /
# routing-instance regressions.  Keying on the identity leaf restores
# visibility; codecs that genuinely cannot hold the record still declare
# the identity leaf unsupported (aoss/iosxe/iosxr/fortigate/mikrotik/
# opnsense) and stay flagged.
_FIELD_TO_IDENTITY_XPATHS: dict[str, tuple[str, ...]] = {
    "vxlan_vnis": ("/vxlan-vnis/vni",),
    # Every codec declares the granular ``/evpn-type5-routes/route``
    # identity (the canonical vocabulary; normalised in the 2026-06 vocab
    # pass, review #8).
    "evpn_type5_routes": ("/evpn-type5-routes/route",),
    # A routing-instance's identity is the instance itself: some codecs
    # declare the bare ``/routing-instances/instance`` unsupported, others
    # the ``.../name`` leaf — either makes the record unrepresentable.
    "routing_instances": (
        "/routing-instances/instance",
        "/routing-instances/instance/name",
    ),
    # Other fields don't have a stable xpath-identity convention in the
    # current matrix — leave them keyed only by direct equality below.
}


# ---------------------------------------------------------------------------
# Field-comparison helpers
# ---------------------------------------------------------------------------


def _relativize_tb(tb: str) -> str:
    """Rewrite absolute repo-root paths in a captured traceback to repo-
    relative, so the committed matrix never embeds an operator's local
    filesystem layout (a committed-artifact PII leak)."""
    root = str(_REPO_ROOT)
    return tb.replace(root + "\\", "").replace(root + "/", "").replace(root, "")


def _identity(rec: dict[str, Any], id_keys: list[str]) -> str:
    """The identity a record is sorted and paired by: the first of
    *id_keys* that holds a value, or the whole record serialised."""
    for k in id_keys:
        v = rec.get(k)
        if v is not None and v != "":
            return str(v)
    # Fallback — JSON-serialise the whole record for a stable order.
    return json.dumps(rec, sort_keys=True, default=str)


def _normalise_records(items: list[dict[str, Any]], id_keys: list[str]) -> list[dict[str, Any]]:
    """Sort a list of dict records by the first available identity key
    so set-equality comparison is order-independent.

    Mirrors the sort the round-trip harnesses use
    (``tests/unit/migration/_round_trip_meaning.py``).
    """
    return sorted(items, key=lambda rec: _identity(rec, id_keys))


def _addresses(rec: dict[str, Any]) -> tuple[str, ...]:
    """What a record keeps when it comes back under another name: the
    addresses it holds (``ip/prefix_length``, IPv4 and IPv6), sorted.
    Empty for a record that holds none, or a list whose records have no
    address fields."""
    held: list[str] = []
    for field in ("ipv4_addresses", "ipv6_addresses"):
        for addr in rec.get(field) or ():
            if isinstance(addr, dict) and addr.get("ip"):
                held.append(f"{addr.get('ip')}/{addr.get('prefix_length')}")
    return tuple(sorted(held))


#: Lists whose records are their identity: a VLAN is its id, and a
#: VLAN of another id is another VLAN, never this one back under another
#: name.  A record of such a list that no record of its identity answers
#: is not paired with a record left over on the other side.  Paired, the
#: VLAN 10 an IOS XR output cannot hold was compared with the VLAN 100
#: the IOS XR parser reads from a sub-interface's tag, and drifted in its
#: name and its addresses as if a VLAN had come back renamed.
_AN_ID_IS_THE_RECORD = frozenset({"vlans"})


def _paired_by_identity(
    src: list[dict[str, Any]],
    tgt: list[dict[str, Any]],
    id_keys: list[str],
    *,
    pair_left_over: bool = True,
) -> list[tuple[int, dict[str, Any], dict[str, Any]]]:
    """Pair the records of two sorted lists of one length, each source
    record with the first target record of its identity
    (:func:`_identity`) that is not yet paired.  A record left over on
    both sides -- one that came back under another name -- is paired
    with the left-over record that holds the same addresses
    (:func:`_addresses`), and the records still left over are paired in
    their sorted order.

    Pairing by position alone compared every record after a renamed one
    with its neighbour: an AOS-S output writes a routed sub-interface as
    the VLAN of its tag, the target parser reads it back as
    ``Vlan<tag>``, which sorts elsewhere, and every interface in between
    drifted in its admin state and addresses on a cell where each came
    back whole.  Pairing the renamed records by their sorted order alone
    did the same among them: a Junos ``irb`` unit and three tagged units
    came back as four ``Vlan<id>`` records, whose ids sort in another
    order than the source names, and the ``irb`` unit's addresses were
    compared with a sub-interface's.  A rename does not change the
    addresses a record holds.

    Args:
        src: The source records, sorted by :func:`_normalise_records`.
        tgt: The target records, sorted the same way; as many as *src*.
        id_keys: The list's identity keys (:data:`_LIST_ID_KEYS`).
        pair_left_over: Whether a record no record of its identity
            answers is paired at all (:data:`_AN_ID_IS_THE_RECORD`).

    Returns:
        ``(index of the source record in src, source record, target
        record)`` for every source record that is paired, in the order
        of *src*: every one, unless *pair_left_over* is false.
    """
    waiting: dict[str, deque[int]] = {}
    for j, rec in enumerate(tgt):
        waiting.setdefault(_identity(rec, id_keys), deque()).append(j)
    partner: dict[int, int] = {}
    for i, rec in enumerate(src):
        queue = waiting.get(_identity(rec, id_keys))
        if queue:
            partner[i] = queue.popleft()
    if not pair_left_over:
        return [(i, src[i], tgt[partner[i]]) for i in sorted(partner)]
    taken = set(partner.values())
    by_addresses: dict[tuple[str, ...], deque[int]] = {}
    for j, rec in enumerate(tgt):
        if j not in taken and _addresses(rec):
            by_addresses.setdefault(_addresses(rec), deque()).append(j)
    for i, rec in enumerate(src):
        if i not in partner:
            queue = by_addresses.get(_addresses(rec)) if _addresses(rec) else None
            if queue:
                partner[i] = queue.popleft()
    taken = set(partner.values())
    left_over = iter(j for j in range(len(tgt)) if j not in taken)
    for i in range(len(src)):
        if i not in partner:
            partner[i] = next(left_over)
    return [(i, src[i], tgt[partner[i]]) for i in range(len(src))]


# ---------------------------------------------------------------------------
# Which LAG is which
# ---------------------------------------------------------------------------
#
# A LAG is the ports in it, and its name can change: AOS-S names a trunk
# ``trk1`` to ``trk144``, so Junos ``ae0`` is ``trk2`` in a config that
# has an ``ae1``.  Paired by name alone, or by the order of the names, two
# renamed LAGs were compared with each other.  So a LAG is paired by its
# members, and everything else the target has under its name is held to
# that pairing: members that agree say nothing of a LAG whose VLANs or
# address went to its neighbour.

#: The number a LAG's name ends in.
_LAG_NUMBER = re.compile(r"(?<!\d)(\d+)$")

#: An output's own sentence for a LAG it writes under another name.
#: The source's name may hold a space (AOS-CX ``lag 256``).
_LAG_WRITTEN_AS = re.compile(r"the LAG (\S.*?) is written as ([^\s,]+)")


def _lag_number(name: str) -> int | None:
    found = _LAG_NUMBER.search(name)
    return int(found.group(1)) if found else None


def _lag_members(lag: dict[str, Any]) -> tuple[str, ...]:
    return tuple(sorted(lag.get("members") or ()))


def lag_names_said(rendered: str) -> dict[str, str]:
    """The LAGs *rendered* says it writes under another name: the
    source's name -> the name written."""
    return dict(_LAG_WRITTEN_AS.findall(rendered))


def pair_lags(
    source: list[dict[str, Any]], target: list[dict[str, Any]],
) -> tuple[dict[int, int], dict[int, list[int]]]:
    """Which LAG of the target's tree is which of the source's.

    In this order, each step over what the steps before it left: the
    LAG of the same name; the one LAG with the same members, where no
    other one left on either side has them; the one LAG whose name ends
    in the same number, likewise; and the last one, where one is left on each side.

    Args:
        source: The source's LAG records.
        target: The target's.

    Returns:
        ``(pairs, untold)``.  *pairs* is index in *source* -> index in
        *target*.  *untold* is each other source index -> the target
        LAGs it may be: they have the same members, or none, and names
        that say nothing.  No choice is made among them.  The list is
        empty where every target LAG is some other one.
    """
    pairs: dict[int, int] = {}

    def left(records: list[dict[str, Any]], taken: Iterable[int]) -> list[int]:
        gone = set(taken)
        return [i for i in range(len(records)) if i not in gone]

    def pair_by(key: Any) -> None:
        sides = []
        for records, taken in ((source, pairs.keys()), (target, pairs.values())):
            held: dict[Any, list[int]] = {}
            for i in left(records, taken):
                held.setdefault(key(records[i]), []).append(i)
            sides.append(held)
        for value, mine in sides[0].items():
            theirs = sides[1].get(value, [])
            if value not in (None, ()) and len(mine) == len(theirs) == 1:
                pairs[mine[0]] = theirs[0]

    pair_by(lambda lag: lag["name"])
    pair_by(_lag_members)
    pair_by(lambda lag: _lag_number(lag["name"]))
    open_source, open_target = left(source, pairs.keys()), left(target, pairs.values())
    if len(open_source) == len(open_target) == 1:
        pairs[open_source[0]] = open_target[0]
        open_source = []
    return pairs, {i: list(open_target) for i in open_source}


def _states_of_a_lag(dump: dict[str, Any], names: set[str]) -> set[str]:
    """What a tree states under the names of one LAG, beside the LAG's
    own record: its VLANs, its addresses and its description."""
    states: set[str] = set()
    for vlan in dump.get("vlans") or []:
        for field, how in (("tagged_ports", "tagged"), ("untagged_ports", "untagged")):
            if names & set(vlan.get(field) or ()):
                states.add(f"VLAN {vlan['id']} {how}")
    for iface in dump.get("interfaces") or []:
        if iface.get("name") not in names:
            continue
        native = iface.get("trunk_native_vlan")
        for vid in iface.get("trunk_allowed_vlans") or ():
            if vid != native:
                states.add(f"VLAN {vid} tagged")
        for vid in (native, iface.get("access_vlan")):
            if vid is not None:
                states.add(f"VLAN {vid} untagged")
        states.update(f"address {held}" for held in _addresses(iface))
        if iface.get("description"):
            states.add(f"description {iface['description']!r}")
    return states


def lag_differences(
    source_dump: dict[str, Any],
    target_dump: dict[str, Any],
    pairs: dict[int, int],
    written_as: dict[str, str],
) -> list[str]:
    """What the target has under a LAG's name that is another LAG's, one
    sentence each; none where each LAG kept what is its own.

    * Two source LAGs whose members are in one target LAG.
    * A LAG that the output says it writes under one name
      (:func:`lag_names_said`) and whose members it has under another.
    * A LAG whose number went to another LAG, which the output does not
      say.
    * A VLAN, an address or a description that the target states for a
      LAG, and the source for another LAG and not for this one.  What
      the target states for a LAG is what it has under the name of the
      one *pairs* gives, and under the source's name where no LAG of the
      target has that name (the bare render writes a VLAN's port list
      and an interface as the source names them).

    What a LAG lost is not said here: the records themselves are
    compared for that.

    Args:
        source_dump: The source tree's ``model_dump()``.
        target_dump: The target tree's.
        pairs: Which LAG is which (:func:`pair_lags`).
        written_as: What the output says of the names it writes.
    """
    source, target = source_dump.get("lags") or [], target_dump.get("lags") or []
    said: list[str] = []
    for lag in target:
        held = set(_lag_members(lag))
        joined = [s["name"] for s in source if held & set(_lag_members(s))]
        # Where one source LAG has them all, no two were put together.
        if len(joined) > 1 and not any(held <= set(_lag_members(s)) for s in source):
            said.append(f"{lag['name']} has the members of {' and '.join(joined)}")

    renamed = {source[i]["name"]: target[j]["name"] for i, j in pairs.items()}
    comes_from = {new: old for old, new in renamed.items()}
    by_number = {_lag_number(lag["name"]): lag["name"] for lag in target}
    for old, new in renamed.items():
        stated = written_as.get(old)
        if stated is not None:
            if stated.lower() != new.lower():
                said.append(f"{old} is {new} by its members, and the output says it is {stated}")
            continue
        number = _lag_number(old)
        other = by_number.get(number) if number is not None else None
        if (
            _lag_number(new) != number and other in comes_from
            and _lag_number(comes_from[other]) != number
        ):
            said.append(
                f"{old} is {new} by its members, {other} is {comes_from[other]}, "
                f"and the output does not say so"
            )

    target_names = {lag["name"] for lag in target}
    own = {lag["name"]: _states_of_a_lag(source_dump, {lag["name"]}) for lag in source}
    for old, new in renamed.items():
        names = {new} | ({old} - target_names)
        for state in sorted(_states_of_a_lag(target_dump, names) - own[old]):
            others = [name for name, states in own.items() if name != old and state in states]
            if others:
                said.append(f"{old} ({new}) has the {state} of {' and '.join(others)}")
    return said


# Per-list-field identity keys (the "natural" key by which two records
# are considered the same record).  Mirrors the round-trip harnesses'
# ``tests/unit/migration/_round_trip_meaning.py`` so this script speaks
# the same drift vocabulary the rest of the test corpus does.
_LIST_ID_KEYS: dict[str, list[str]] = {
    "interfaces":         ["name"],
    "vlans":              ["id", "name"],
    "static_routes":      ["destination"],
    "lags":               ["name"],
    "dhcp_servers":       ["network"],
    "local_users":        ["name"],
    "radius_servers":     ["host"],
    "vxlan_vnis":         ["vni", "vlan_id"],
    "evpn_type5_routes":  ["prefix", "vrf"],
    "routing_instances":  ["name"],
}


def _set_equal_lists(a: list[Any], b: list[Any]) -> bool:
    """Set-equality comparison for two lists, treating elements as
    equal when their JSON serialisations match (handles dicts, scalars,
    nested lists)."""
    norm_a = sorted(json.dumps(x, sort_keys=True, default=str) for x in a)
    norm_b = sorted(json.dumps(x, sort_keys=True, default=str) for x in b)
    return norm_a == norm_b


#: Per-list-field nested subfields that are TARGET-DETERMINED rendering
#: artifacts rather than operator intent, and so must NOT count as drift
#: in a cross-vendor comparison.  An interface's IPv6 addresses are equals
#: on every platform, and a codec that marks one ``is_secondary`` says
#: nothing the others hold.  An IPv4 address's flag was here too, as
#: "target-determined": that is what hid a port of two addresses from
#: Junos, RouterOS, VyOS or AOS-S, written on five targets as two
#: primaries of which the device keeps one.  A parsed tree has its
#: primary address first and the others marked, whoever made it
#: (``_primary_address.py``), so the flag is compared.
_COSMETIC_LIST_SUBFIELDS: dict[str, dict[str, tuple[str, ...]]] = {
    "interfaces": {
        "ipv6_addresses": ("is_secondary",),
    },
}

#: Fields of a record that one platform alone has, which no other codec
#: can write or read back: an OPNsense zone's key (``zone_key``: the
#: ``wan`` / ``lan`` / ``optN`` an interface is assigned under).  Every
#: cell from OPNsense onto another codec would count it as interface
#: drift, and a cell whose interfaces drift for it is not compared for
#: the drift that matters.  Left out on both sides before the compare;
#: as for ``is_secondary`` the OPNsense diagonal is then blind to it,
#: and ``tests/unit/migration/codecs/opnsense/test_a_zone_keeps_its_key.py``
#: holds the key between two OPNsense configs.
_PLATFORM_ONLY_FIELDS: dict[str, tuple[str, ...]] = {
    "interfaces": ("zone_key",),
}

#: List fields where a record IDENTICAL to an earlier one, in every
#: sub-field, says nothing the first did not.  A routing table holds a
#: destination by one next hop at one distance once, however many times
#: the config states it: IOS XR takes the same ``router static`` line
#: twice, and the AOS-S parser reads ``ip default-gateway`` and an ``ip
#: route 0.0.0.0 0.0.0.0`` by the same next hop as the same record.  A
#: target that writes such a route once -- VyOS, whose loader refuses a
#: node written twice under one node -- has lost nothing, and two such
#: records on one side and one on the other is no drift.  Only identical
#: records are folded: a route that differs in anything at all (its
#: distance, its interface, its VRF) still counts on its own.
_STATED_ONCE: frozenset[str] = frozenset({"static_routes"})


def _distinct_records(field: str, records: list[Any]) -> list[Any]:
    """Return *records* without a record identical to an earlier one,
    for a field in :data:`_STATED_ONCE`; any other field as it is.

    Args:
        field: The canonical list field the records are of.
        records: The field's records, as ``model_dump`` gives them.

    Returns:
        The records in their order, each identical record once.
    """
    if field not in _STATED_ONCE:
        return records
    seen: set[str] = set()
    out: list[Any] = []
    for rec in records:
        key = json.dumps(rec, sort_keys=True, default=str)
        if key not in seen:
            seen.add(key)
            out.append(rec)
    return out

#: The ``snmp`` dict carries a ``v3_users`` USM list whose ``auth_passphrase``
#: / ``priv_passphrase`` are OPAQUE pre-hashed secrets — each vendor localises
#: the credential into its own on-box digest / encryption envelope (Cisco
#: ``ENC``-prefixed, AOS-CX SHA-1, MikroTik AES, …), so the SAME logical
#: passphrase never ports byte-for-byte cross-vendor even when both codecs
#: fully support v3.  Comparing the opaque hash false-flags drift on a
#: credential the operator did not change (a target-determined rendering
#: artifact, not operator intent).
#: This strip targets cross-vendor comparison; caveat, it also runs on the 12
#: intra-vendor diagonals in ``pair_drift_yaml_less``, so a same-vendor
#: passphrase corruption would not surface on the mesh diagonal — the snmpv3
#: sub-field walk unit tests pin that per-codec.  Blanked on BOTH sides before
#: the snmp-dict compare so
#: a passphrase-only difference reads as preserved; any OTHER snmp drift
#: (communities / contact / location / trap_hosts / v3 group / protocols) still
#: surfaces.  (Scoped subset of promotion #20 — the whole-``snmp``-dict flip
#: stays blocked on those other, matrix-undeclared surfaces.)
#: ``auth_kind`` / ``priv_kind`` ride along for the same reason: they describe
#: the PROVENANCE of a value that is itself blanked here, and only the three
#: marker-bearing grammars record one at all -- so a target whose grammar
#: carries no marker re-parses an empty kind and every cross-vendor snmp cell
#: would read as drifted on a field the operator never expressed.
_COSMETIC_SNMP_V3_SUBFIELDS: tuple[str, ...] = (
    "auth_passphrase",
    "priv_passphrase",
    "auth_kind",
    "priv_kind",
)


#: The leaves of the canonical tree that hold a secret: a local user's
#: hash, a RADIUS server's key, an SNMP community (a community record's
#: and a trap host's), an SNMPv3 user's passphrases and a VRRP group's
#: authentication.  The results table and the reconciliation baseline
#: are committed, so neither shows one: each is a digest from the dump
#: on (:func:`_hidden`).  A new secret field of the canonical model goes
#: here; ``tests/unit/tools/test_run_full_mesh_hides_secrets.py`` walks
#: the model and fails for a field whose name says secret and that is
#: not here.
_SECRET_LEAVES: frozenset[str] = frozenset({
    "hashed_password",
    "key",
    "community",
    "auth_passphrase",
    "priv_passphrase",
    "authentication",
})


def _hidden(value: Any) -> Any:
    """*value*, a dumped tree or a part of one, with each non-empty
    secret leaf (:data:`_SECRET_LEAVES`) put as a short digest of it.

    The digest keeps what every comparison here asks of a value -- two
    secrets are equal or they are not, and an empty one is empty -- so
    no cell and no reconciliation class moves; what the table prints
    is the digest, never the secret.
    """
    if isinstance(value, dict):
        return {
            k: (
                _digest(v)
                if k in _SECRET_LEAVES and isinstance(v, str) and v
                else _hidden(v)
            )
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_hidden(v) for v in value]
    return value


def _digest(secret: str) -> str:
    """A secret as the table shows it: eight hex digits of its SHA-256."""
    return f"<hidden {hashlib.sha256(secret.encode('utf-8')).hexdigest()[:8]}>"


def _strip_cosmetic_subfields(field: str, records: list[Any]) -> list[Any]:
    """Return a copy of *records* with target-determined cosmetic
    subfields removed (see :data:`_COSMETIC_LIST_SUBFIELDS`), and the
    fields one platform alone has (:data:`_PLATFORM_ONLY_FIELDS`), so the
    cross-vendor field comparison reflects operator intent rather than a
    target codec's mandatory rendering choices.  Non-matching fields and
    non-dict rows pass through untouched."""
    spec = _COSMETIC_LIST_SUBFIELDS.get(field, {})
    own = _PLATFORM_ONLY_FIELDS.get(field, ())
    if not spec and not own:
        return records
    out: list[Any] = []
    for rec in records:
        if not isinstance(rec, dict):
            out.append(rec)
            continue
        rec = {k: v for k, v in rec.items() if k not in own}
        for nested_key, drop in spec.items():
            nested = rec.get(nested_key)
            if isinstance(nested, list):
                rec[nested_key] = [
                    {k: v for k, v in item.items() if k not in drop}
                    if isinstance(item, dict) else item
                    for item in nested
                ]
        out.append(rec)
    return out


def _strip_cosmetic_snmp(field: str, snmp: Any) -> Any:
    """Return a copy of the ``snmp`` dict with each ``v3_users`` record's
    opaque auth/priv passphrase hashes blanked (see
    :data:`_COSMETIC_SNMP_V3_SUBFIELDS`), and each ``trap_hosts`` record's
    community set to the one the host is sent (its own, or else the first
    community).  No-op for any other field or a non-dict value, so the
    caller can apply it unconditionally in the dict-comparison branch."""
    if field != "snmp" or not isinstance(snmp, dict):
        return snmp
    out = dict(snmp)
    # A trap host that names no community of its own is sent the first
    # (``CanonicalSNMP.community_of``): a host that names the first and
    # one that names none are one statement, and a parser that keeps the
    # community a host line names beside one that keeps none must not
    # read as drift.  Each host is compared by the community it is SENT.
    hosts = snmp.get("trap_hosts")
    if isinstance(hosts, list):
        communities = snmp.get("communities") or []
        first = (
            communities[0].get("community", "")
            if communities and isinstance(communities[0], dict) else ""
        )
        out["trap_hosts"] = [
            {**h, "community": h.get("community") or first}
            if isinstance(h, dict) else h
            for h in hosts
        ]
    users = snmp.get("v3_users")
    if not isinstance(users, list):
        return out
    out["v3_users"] = [
        {k: ("" if k in _COSMETIC_SNMP_V3_SUBFIELDS else v)
         for k, v in u.items()}
        if isinstance(u, dict) else u
        for u in users
    ]
    return out


def _named_vrfs(dump: dict[str, Any]) -> set[str]:
    """The VRFs a tree's interfaces and static routes name."""
    names = {i.get("vrf") for i in dump.get("interfaces") or []}
    names |= {r.get("vrf") for r in dump.get("static_routes") or []}
    return {name for name in names if name}


def _without_defined_for_a_name(
    source_dump: dict[str, Any],
    source_instances: list[Any],
    target_instances: list[Any],
) -> list[Any]:
    """The target's routing instances, less each one that holds
    nothing but the name of a VRF the source NAMES and declares no
    instance of.

    A source whose interfaces or routes name a VRF that no instance
    declares (OS10's ``management``, a fragment of a config) still
    has that VRF, and a target that refuses an interface in a VRF it
    does not have (IOS-XE ``vrf forwarding``) defines it: the re-parse
    then holds an instance of nothing but that name, which says no
    more than the naming did.  An instance with anything more in it,
    or of a VRF the source declares or does not name, is compared as
    it is.
    """
    declared = {
        r.get("name") for r in source_instances if isinstance(r, dict)
    }
    implied = _named_vrfs(source_dump) - declared
    if not implied:
        return target_instances
    return [
        r for r in target_instances
        if not (
            isinstance(r, dict)
            and r.get("name") in implied
            and r == CanonicalRoutingInstance(name=r["name"]).model_dump()
        )
    ]


#: Targets that write a member link of a bundle with nothing of a
#: unit, so that its VLANs are its bundle's: Junos takes no logical unit
#: on a port that has ``ether-options 802.3ad`` (``docs/vendors/
#: juniper_junos.md``).  On such a target :func:`compute_field_disposition`
#: reads a member's VLANs where the target put them
#: (:func:`_members_on_their_bundle`).  The guard of the output keeps
#: the same set by hand (``CARRIED_BY_THE_BUNDLE`` in
#: ``tests/unit/migration/test_vlan_members_reach_the_output.py``), and
#: a test holds the two equal.
MEMBERS_CARRIED_BY_THE_BUNDLE: frozenset[str] = frozenset({"juniper_junos"})

#: What a port carries at Layer 2: the fields a member link of such a
#: target has from its bundle.
_LAYER2_FIELDS: tuple[str, ...] = (
    "switchport_mode", "access_vlan", "trunk_allowed_vlans", "trunk_native_vlan",
)


def _bundle_keys(dump: dict[str, Any]) -> dict[str, str]:
    """Each bundle of a tree's dump, and each of its member links, ->
    one key for the bundle: its members' names, sorted.  The members
    are the interfaces that name the bundle and the LAG's own list; a
    bundle with none has no key."""
    members: dict[str, set[str]] = {}
    for iface in dump.get("interfaces") or []:
        bundle = iface.get("lag_member_of")
        if bundle:
            members.setdefault(bundle, set()).add(iface["name"])
    for lag in dump.get("lags") or []:
        members.setdefault(lag["name"], set()).update(lag.get("members") or ())
    keys: dict[str, str] = {}
    for bundle, names in members.items():
        if not names:
            continue
        key = "<bundle of " + ", ".join(sorted(names)) + ">"
        keys[bundle] = key
        for name in names:
            keys.setdefault(name, key)
    return keys


def _on_their_bundle(vlans: list[Any], keys: dict[str, str]) -> list[Any]:
    """*vlans* with each port list that names a bundle or a member link
    of one given by bundle (:func:`_bundle_keys`), once each, sorted;
    every other list as it is."""
    out: list[Any] = []
    for vlan in vlans:
        if not isinstance(vlan, dict):
            out.append(vlan)
            continue
        vlan = dict(vlan)
        for field in ("tagged_ports", "untagged_ports"):
            ports = vlan.get(field) or []
            if any(port in keys for port in ports):
                vlan[field] = sorted({keys.get(port, port) for port in ports})
        out.append(vlan)
    return out


def _members_on_their_bundle(
    source_dump: dict[str, Any], target_dump: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Both dumps as a target that writes no unit on a member link
    (:data:`MEMBERS_CARRIED_BY_THE_BUNDLE`) carries them.

    A VLAN's port list names a bundle and its member links as one: the
    bundle, by its members' names, on each side.  The target's bundle
    is ``ae<N>`` where the source has ``Port-channel1``, and the bare
    render keeps the bundle's own record under the source's name while
    the members name ``ae<N>``: a target name that is a SOURCE bundle
    is the same key where the target has a bundle of the same members.
    And a member link that the target gives nothing at Layer 2 has the
    Layer 2 of the record that carries its bundle there (the target's
    bundle, or the source's name for it), and so does a member link
    that the SOURCE gives nothing.  A source bundle that states nothing
    at Layer 2, whose member links all state the same, carries that:
    the target writes it on the bundle.  What a member states that its
    bundle does not carry is still drift: the bundle's VLANs are
    compared with the member's own.

    Args:
        source_dump: The source tree's ``model_dump()``.
        target_dump: The target tree's ``model_dump()``.

    Returns:
        ``(source_dump, target_dump)``, copies where anything changed.
    """
    source_keys = _bundle_keys(source_dump)
    target_keys = _bundle_keys(target_dump)
    if not source_keys and not target_keys:
        return source_dump, target_dump
    source_bundles = {
        iface.get("lag_member_of") for iface in source_dump.get("interfaces") or []
    } | {lag["name"] for lag in source_dump.get("lags") or []}
    held = set(target_keys.values())
    for name in source_bundles:
        if name in source_keys and source_keys[name] in held:
            target_keys.setdefault(name, source_keys[name])
    source_dump = dict(source_dump)
    target_dump = dict(target_dump)
    source_dump["vlans"] = _on_their_bundle(source_dump.get("vlans") or [], source_keys)
    target_dump["vlans"] = _on_their_bundle(target_dump.get("vlans") or [], target_keys)

    source_interfaces = _lent_by_the_members(source_dump.get("interfaces") or [])
    source_bundle_of = {
        iface["name"]: iface.get("lag_member_of")
        for iface in source_interfaces if iface.get("lag_member_of")
    }
    source_dump["interfaces"] = _members_with_the_bundles(
        source_interfaces, lambda iface: (iface.get("lag_member_of"),),
    )
    target_dump["interfaces"] = _members_with_the_bundles(
        target_dump.get("interfaces") or [],
        lambda iface: (iface.get("lag_member_of"), source_bundle_of.get(iface["name"])),
    )
    return source_dump, target_dump


def _states_layer2(iface: dict[str, Any]) -> bool:
    """Whether a port's record states anything at Layer 2."""
    return any(iface.get(field) for field in _LAYER2_FIELDS)


def _lent_by_the_members(interfaces: list[Any]) -> list[Any]:
    """*interfaces*, with each bundle record that states nothing at
    Layer 2 given what every one of its member links states alike,
    where they state something."""
    stated: dict[str, set[str]] = {}
    first: dict[str, dict[str, Any]] = {}
    for iface in interfaces:
        bundle = iface.get("lag_member_of")
        if bundle:
            layer2 = {field: iface.get(field) for field in _LAYER2_FIELDS}
            stated.setdefault(bundle, set()).add(json.dumps(
                {**layer2, "trunk_allowed_vlans": sorted(layer2["trunk_allowed_vlans"] or [])},
                sort_keys=True, default=str,
            ))
            first.setdefault(bundle, layer2)
    lent = {
        bundle: first[bundle] for bundle, forms in stated.items()
        if len(forms) == 1 and any(first[bundle].values())
    }
    return [
        {**iface, **lent[iface["name"]]}
        if iface["name"] in lent and not _states_layer2(iface) else iface
        for iface in interfaces
    ]


def _members_with_the_bundles(
    interfaces: list[Any], carriers: Any,
) -> list[Any]:
    """*interfaces*, with each member link that states nothing at
    Layer 2 given the Layer 2 of the first record *carriers* names for
    it (``carriers(iface)``: names) that states some."""
    by_name = {iface["name"]: iface for iface in interfaces}
    out: list[Any] = []
    for iface in interfaces:
        if iface.get("lag_member_of") and not _states_layer2(iface):
            for name in carriers(iface):
                carrier = by_name.get(name) if name else None
                if carrier is not None and _states_layer2(carrier):
                    iface = {**iface, **{f: carrier.get(f) for f in _LAYER2_FIELDS}}
                    break
        out.append(iface)
    return out


def _scalar_summary(value: Any) -> Any:
    """Render a scalar / list / dict value into a JSON-friendly summary.

    Lists of dicts get truncated to the first three records to keep the
    JSON output legible; scalars pass through.  Phase 4 can re-derive
    full state from the source fixture if needed — this summary is
    operator-readable, not lossless.
    """
    if isinstance(value, list):
        if not value:
            return []
        if len(value) <= 3:
            return value
        return [*value[:3], f"... and {len(value) - 3} more"]
    return value


# ---------------------------------------------------------------------------
# Per-field drift computation
# ---------------------------------------------------------------------------


def compute_field_disposition(
    source: CanonicalIntent,
    target: CanonicalIntent,
    target_unsupported_xpaths: Iterable[str] = (),
    *,
    members_carried_by_the_bundle: bool = False,
    lags_written_as: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Compare two canonical intents field-by-field.

    Returns a dict keyed by canonical-intent field name with each value
    being a dict carrying:

    * ``preserved`` — bool (True iff the field round-tripped intact)
    * ``unsupported_in_target`` — bool (True iff the target codec
      declares this field's xpath family as unsupported by design)
    * ``source`` / ``target`` — JSON-friendly summaries (truncated for
      large lists; the operator can drill into the source fixture if
      they need the full state)
    * ``source_count`` / ``target_count`` — for list fields
    * ``drift`` — narrowest-possible explanation of WHAT drifted (e.g.
      ``"all VNIs dropped"``, ``"vlans[0].name: 'Tenant_100' → ''"``)

    With ``members_carried_by_the_bundle`` (a target in
    :data:`MEMBERS_CARRIED_BY_THE_BUNDLE`), a member link's VLANs are
    read on its bundle (:func:`_members_on_their_bundle`).

    The ``lags`` record says which LAG is which where a name changed
    (``renamed``: the source's name -> the target's, by
    :func:`pair_lags`), and what one LAG has of another
    (``lag_differences``, by :func:`lag_differences`, with what the
    output says of its names in *lags_written_as*).  A cell with such a
    difference has not preserved its LAGs, whatever the records say.

    The function is pure and platform-agnostic — unit-tested via
    ``tests/unit/audit/test_run_full_mesh.py``.
    """
    src_dump = _hidden(source.model_dump())
    tgt_dump = _hidden(target.model_dump())
    pairs, _ = pair_lags(src_dump["lags"], tgt_dump["lags"])
    renamed_lags = {
        src_dump["lags"][i]["name"]: tgt_dump["lags"][j]["name"]
        for i, j in pairs.items()
        if src_dump["lags"][i]["name"] != tgt_dump["lags"][j]["name"]
    }
    differences = lag_differences(src_dump, tgt_dump, pairs, lags_written_as or {})
    if members_carried_by_the_bundle:
        src_dump, tgt_dump = _members_on_their_bundle(src_dump, tgt_dump)
    unsupported_xpaths = list(target_unsupported_xpaths)

    out: dict[str, Any] = {}
    for field in _AUDITED_FIELDS:
        src_val = src_dump.get(field)
        tgt_val = tgt_dump.get(field)
        if (
            field == "routing_instances"
            and isinstance(src_val, list) and isinstance(tgt_val, list)
        ):
            tgt_val = _without_defined_for_a_name(src_dump, src_val, tgt_val)

        # Determine whether the target codec has declared this field
        # family as unsupported by design.  Exact-match against direct
        # field names AND prefix-match against the documented prefix
        # convention for the schema-extension fields.
        unsupported = False
        identity_xpaths = _FIELD_TO_IDENTITY_XPATHS.get(field)
        if identity_xpaths:
            # (Fid-F2) Unsupported-by-design only when the record's
            # IDENTITY leaf is declared unsupported — NOT when merely a
            # sub-detail is (that would mask a real, visible loss).
            unsupported = any(
                idx in unsupported_xpaths for idx in identity_xpaths
            )
        # Also accept exact xpath ``/<field>`` — some codecs declare at
        # field level rather than per-leaf.
        if not unsupported:
            unsupported = f"/{field}" in unsupported_xpaths

        record: dict[str, Any] = {
            "unsupported_in_target": unsupported,
        }

        if isinstance(src_val, list) and isinstance(tgt_val, list):
            id_keys = _LIST_ID_KEYS.get(field, [])
            # Drop target-determined cosmetic subfields (an IPv6
            # address's ``is_secondary``) before comparing.
            cmp_src = _strip_cosmetic_subfields(field, src_val)
            cmp_tgt = _strip_cosmetic_subfields(field, tgt_val)
            # A route stated twice is one route (see _STATED_ONCE).
            cmp_src = _distinct_records(field, cmp_src)
            cmp_tgt = _distinct_records(field, cmp_tgt)
            if id_keys:
                norm_src = _normalise_records(cmp_src, id_keys)
                norm_tgt = _normalise_records(cmp_tgt, id_keys)
                preserved = norm_src == norm_tgt
                src_disp, tgt_disp = norm_src, norm_tgt
            else:
                preserved = _set_equal_lists(cmp_src, cmp_tgt)
                src_disp, tgt_disp = cmp_src, cmp_tgt
            record["preserved"] = preserved
            record["source_count"] = len(src_val)
            record["target_count"] = len(tgt_val)
            # Wave 10γ: list parent-records carry the union of sub-field
            # names that have non-empty data on at least one record across
            # BOTH sides.  Phase 4's sub-field cascade consults this set
            # so a list with rows but no data on a particular sub-field
            # (e.g. ``interfaces`` populated but every row's
            # ``switchport_mode`` is None) routes to TRIVIAL_EMPTY rather
            # than ALIGNED / METHODOLOGY_under.  Empty lists skip the
            # field — the parent's ``trivially_preserved`` flag already
            # drives the cascade.
            if src_val or tgt_val:
                record["subfields_with_data"] = _subfields_with_data(
                    cmp_src, cmp_tgt,
                )
            if preserved and not src_val and not tgt_val:
                # Both lists empty — preservation is trivial; the YAML's
                # disposition claim couldn't be tested against any data.
                # Phase 4 routes these to TRIVIAL_EMPTY so they don't
                # masquerade as METHODOLOGY_ISSUE_under noise.  See
                # Wave 10α.
                record["trivially_preserved"] = True
            if not preserved:
                drift = _list_drift_summary(field, src_val, tgt_val)
                record["drift"] = drift
                # Summarise the IDENTITY-NORMALISED lists so the drill-down
                # display order is deterministic run-to-run (independent of
                # the source parse's set-iteration order).
                record["source"] = _scalar_summary(src_disp)
                record["target"] = _scalar_summary(tgt_disp)
        elif isinstance(src_val, dict) and isinstance(tgt_val, dict):
            # Blank cosmetic opaque-hash subfields (snmp v3 passphrases) on
            # both sides so a credential-hash-only difference reads preserved;
            # real snmp drift still surfaces.  See _COSMETIC_SNMP_V3_SUBFIELDS.
            cmp_src = _strip_cosmetic_snmp(field, src_val)
            cmp_tgt = _strip_cosmetic_snmp(field, tgt_val)
            preserved = cmp_src == cmp_tgt
            record["preserved"] = preserved
            record["source_count"] = len(src_val)
            record["target_count"] = len(tgt_val)
            # The list cascade above, for the attributes of one record:
            # an ``snmp`` with a location says nothing of a community
            # that is empty on both sides, so Phase 4 routes such an
            # attribute to TRIVIAL_EMPTY, not ALIGNED / METHODOLOGY_under.
            if src_val or tgt_val:
                record["subfields_with_data"] = _subfields_with_data(
                    [cmp_src], [cmp_tgt],
                )
            if preserved and not src_val and not tgt_val:
                # Both dicts empty — same semantics as the empty-list
                # case above.  See Wave 10α.
                record["trivially_preserved"] = True
            if not preserved:
                # Use the cosmetic-normalised dicts (opaque v3 passphrase
                # hashes blanked) so the drift summary + Phase 4's
                # ``_subfield_drift_in_dict`` reflect real drift, not the
                # per-vendor hash artifact.
                record["drift"] = _dict_drift_summary(cmp_src, cmp_tgt)
                # Store the FULL source/target dicts (not key-lists) so
                # the Phase 4 reconciler's ``_subfield_drift_in_dict``
                # can resolve per-attribute drift instead of bailing
                # out and conservatively flagging every attribute as
                # drifted.  Without this, a single ``snmp.v3_users``
                # difference manifested as four spurious CODEC_BUG
                # cells (community / location / contact / trap_hosts)
                # for cross-vendor pairs that actually preserved those
                # scalars — see Wave 9 α.  The display layer
                # (``_md_inline``) JSON-serialises and truncates dicts
                # to 200 chars, so size impact on the matrix .md is
                # bounded.
                record["source"] = cmp_src
                record["target"] = cmp_tgt
        else:
            # Scalar or None vs structured.  None-vs-empty is treated
            # as preserved (the canonical model uses None for "snmp
            # never declared" but renders as missing — semantically the
            # same as an empty surface).
            preserved = _scalar_equal(src_val, tgt_val)
            record["preserved"] = preserved
            # A dict on one side only (a target that writes no
            # ``snmp`` at all): its attributes with data are the
            # dict's, so that an attribute it holds nothing in routes
            # to TRIVIAL_EMPTY in Phase 4, as when both sides hold it.
            dict_sides = [
                _strip_cosmetic_snmp(field, value)
                for value in (src_val, tgt_val)
                if isinstance(value, dict)
            ]
            if dict_sides:
                record["subfields_with_data"] = _subfields_with_data(
                    dict_sides, [],
                )
            if preserved and _is_empty_zero_state(src_val) and _is_empty_zero_state(tgt_val):
                # Both scalars in their zero state (None / "" / 0 / []).
                # Same TRIVIAL_EMPTY semantics — see Wave 10α.
                record["trivially_preserved"] = True
            if not preserved:
                # Shown as the dict branch shows it: a v3 user's opaque
                # passphrases blanked.  Printed as parsed, the committed
                # table held the passphrase of every v3 user on a source
                # whose target writes no ``snmp`` at all.
                src_shown = _strip_cosmetic_snmp(field, src_val)
                tgt_shown = _strip_cosmetic_snmp(field, tgt_val)
                record["source"] = _scalar_summary(src_shown)
                record["target"] = _scalar_summary(tgt_shown)
                record["drift"] = (
                    f"{field}: {src_shown!r} → {tgt_shown!r}"
                )

        out[field] = record

    lags = out["lags"]
    if renamed_lags:
        lags["renamed"] = renamed_lags
    if differences:
        lags["lag_differences"] = differences
        if lags["preserved"]:
            lags["preserved"] = False
            lags["drift"] = "; ".join(differences)
    return out


def _subfields_with_data(
    src: list[Any], tgt: list[Any],
) -> list[str]:
    """Return a sorted list of sub-field names that have non-empty data
    on at least one record across the union of ``src`` and ``tgt``.

    Used by :func:`compute_field_disposition` to populate the
    ``subfields_with_data`` field on list parent-records (Wave 10γ),
    and on a dict field as a list of its one record (``snmp``).
    Phase 4's sub-field cascade reads this set to detect the case where
    a parent list has rows but a particular sub-field is empty on every
    row — those sub-fields cascade to TRIVIAL_EMPTY rather than
    masquerading as METHODOLOGY_under.

    Non-dict records (e.g. ``dns_servers`` is a list of strings) carry
    no addressable sub-fields; this returns ``[]`` in that case so the
    cascade falls back to plain ``preserved``.
    """
    out: set[str] = set()
    for rec in (*src, *tgt):
        if not isinstance(rec, dict):
            continue
        for k, v in rec.items():
            if not _is_empty_zero_state(v):
                out.add(k)
    return sorted(out)


def _is_empty_zero_state(value: Any) -> bool:
    """True iff ``value`` is in its zero state — None, empty string,
    integer zero, or an empty list / dict / set / tuple.

    Used by :func:`compute_field_disposition` to flag the Wave 10α
    ``trivially_preserved`` case: both source and target sides have NO
    data on this field, so the cell aligns benignly by absence rather
    than by real round-trip preservation.  Phase 4 routes these to
    TRIVIAL_EMPTY so they stop polluting METHODOLOGY_ISSUE_under.

    Mixed-type defence mirrors :func:`_scalar_equal`: unhashable
    container values are checked via ``len`` rather than membership.
    """
    if value is None:
        return True
    if isinstance(value, (str, list, dict, tuple, set)):
        return len(value) == 0
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value == 0
    return False


def _scalar_equal(a: Any, b: Any) -> bool:
    """Semantic scalar equality treating None / "" / empty-list as
    equivalent zero-states.  Reflects how codecs handle 'unset'.

    Defends against mixed-type inputs (e.g. one side returns a None
    while the other returns an empty dict from a Pydantic model dump):
    the membership test against ``empty`` only fires for hashable
    values, so unhashables like dicts / lists fall through to the
    final ``return False``.
    """
    if a == b:
        return True
    empties_hashable = {None, "", 0}
    try:
        if a in empties_hashable and b in empties_hashable:
            return True
    except TypeError:
        # Unhashable types (dict, list) — not part of the empties set.
        pass
    return False


def _list_drift_summary(
    field: str, src: list[Any], tgt: list[Any],
) -> Any:
    """Produce a compact human-readable explanation of HOW two lists
    diverged."""
    if src and not tgt:
        return f"all {len(src)} {field} dropped"
    if not src and tgt:
        return f"{len(tgt)} {field} appeared in target (parser bug?)"
    if len(src) != len(tgt):
        return (
            f"count drift: {len(src)} → {len(tgt)} "
            f"({field})"
        )
    # Same count — drill down to find which records differ.
    id_keys = _LIST_ID_KEYS.get(field, [])
    own = _PLATFORM_ONLY_FIELDS.get(field, ())
    if id_keys and src and isinstance(src[0], dict):
        per_record: dict[str, Any] = {}
        norm_src = _normalise_records(src, id_keys)
        norm_tgt = _normalise_records(tgt, id_keys)
        untold: dict[int, list[int]] = {}
        if field == "lags":
            by_index, untold = pair_lags(norm_src, norm_tgt)
            pairs = [(i, norm_src[i], norm_tgt[j]) for i, j in sorted(by_index.items())]
        else:
            pairs = _paired_by_identity(
                norm_src, norm_tgt, id_keys,
                pair_left_over=field not in _AN_ID_IS_THE_RECORD,
            )
        for i, candidates in untold.items():
            names = ", ".join(norm_tgt[j]["name"] for j in candidates)
            not_told = {
                "source": _scalar_summary(norm_src[i]["name"]),
                "target": f"one of {names}: the output does not tell them apart",
            }
            ident = {k: norm_src[i].get(k) for k in id_keys}
            per_record[f"{field}[{i}] {ident}"] = {"members": not_told, "name": not_told}
        if len(pairs) + len(untold) < len(norm_src):
            # As many records, and not the same ones: a loss of the
            # whole record, which no sub-field of it can be said to keep.
            paired_src = {i for i, _, _ in pairs}
            paired_tgt = {id(t) for _, _, t in pairs}
            gone = [
                _identity(s, id_keys)
                for i, s in enumerate(norm_src) if i not in paired_src
            ]
            new = [
                _identity(t, id_keys)
                for t in norm_tgt if id(t) not in paired_tgt
            ]
            return (
                f"{field} {', '.join(gone)} not in the target; "
                f"{', '.join(new)} in the target only"
            )
        for i, s, t in pairs:
            if s != t:
                diff_fields = sorted(set(s.keys()) | set(t.keys()))
                diffs: dict[str, Any] = {}
                for k in diff_fields:
                    # A field one platform alone has is no drift here,
                    # as it is none in the compare (_PLATFORM_ONLY_FIELDS).
                    if k in own:
                        continue
                    if s.get(k) != t.get(k):
                        diffs[k] = {
                            "source": _scalar_summary(s.get(k)),
                            "target": _scalar_summary(t.get(k)),
                        }
                # Identify which record this is by its id keys.
                ident = {k: s.get(k) for k in id_keys}
                if diffs:
                    per_record[f"{field}[{i}] {ident}"] = diffs
        # No cap on the drill-down — Phase 4's per-record drilldown
        # consumes this dict and earlier capping at 5 records hid
        # genuine sub-field drift on records 6+ (Wave 10β-A reported
        # the leaf2a fixture saturating the cap with 5 LAG drifts and
        # masking switchport_mode drifts on later records).
        # The matrix .md output's display-side truncation
        # (``_md_inline``) handles legibility — data capture must stay
        # lossless so Phase 4 sees every drift signal.
        return per_record
    return "list contents differ"


def _dict_drift_summary(src: dict[str, Any], tgt: dict[str, Any]) -> Any:
    """Compact summary of dict-vs-dict drift (e.g. raw_sections)."""
    only_src = sorted(set(src.keys()) - set(tgt.keys()))
    only_tgt = sorted(set(tgt.keys()) - set(src.keys()))
    # Sorted: the key-set intersection iterates in hash-randomised order, so
    # an unsorted list here made `value_drift_keys` non-deterministic
    # run-to-run (the residual cross-mesh non-determinism after the LAG fix).
    common_diff = sorted(
        k for k in (set(src.keys()) & set(tgt.keys()))
        if src[k] != tgt[k]
    )
    return {
        "only_in_source": only_src[:5] + (
            ["...more"] if len(only_src) > 5 else []
        ),
        "only_in_target": only_tgt[:5] + (
            ["...more"] if len(only_tgt) > 5 else []
        ),
        "value_drift_keys": common_diff[:5] + (
            ["...more"] if len(common_diff) > 5 else []
        ),
    }


# ---------------------------------------------------------------------------
# Per-cell processing
# ---------------------------------------------------------------------------


def _summary_counts(
    field_disposition: dict[str, Any],
) -> dict[str, int]:
    total = len(field_disposition)
    preserved = sum(
        1 for r in field_disposition.values() if r.get("preserved")
    )
    unsupported_only = sum(
        1 for r in field_disposition.values()
        if not r.get("preserved") and r.get("unsupported_in_target")
    )
    drifted = sum(
        1 for r in field_disposition.values()
        if not r.get("preserved") and not r.get("unsupported_in_target")
    )
    return {
        "fields_total": total,
        "fields_preserved": preserved,
        "fields_drifted": drifted,
        "fields_unsupported_in_target": unsupported_only,
    }


def process_cell(
    fixture_path: Path,
    source_codec: CodecBase,
    source_codec_name: str,
    target_codec: CodecBase,
    target_codec_name: str,
    fixture_kind: str = "real",
) -> dict[str, Any]:
    """Run one (fixture, target_codec) cell.  Always returns a record;
    exceptions get captured into the record rather than propagating.

    ``fixture_kind`` is ``"real"`` for real-world captures or
    ``"synthetic"`` for hand-authored kitchen-sink fixtures.  Recorded
    on the cell so downstream consumers (the matrix renderer, future
    drift-trend tooling) can group and display them separately.
    """
    rel_fixture = fixture_path.relative_to(_REPO_ROOT).as_posix()
    cell: dict[str, Any] = {
        "fixture": rel_fixture,
        "fixture_kind": fixture_kind,
        "source_codec": source_codec_name,
        "target_codec": target_codec_name,
        "render_status": "ok",
        "roundtrip_parse_status": "ok",
    }

    raw = fixture_path.read_text(encoding="utf-8", errors="replace")
    t0 = time.perf_counter()

    try:
        # As the pipeline hands it to a target: without an account the
        # source holds disabled that the target does not write so.
        canonical_source = without_disabled_accounts(
            source_codec.parse(raw), target_codec.writes_disabled_user,
        )
    except Exception as exc:
        cell["render_status"] = "source_parse_error"
        cell["roundtrip_parse_status"] = "skipped"
        cell["error"] = f"source parse failed: {exc!r}"
        cell["traceback"] = _relativize_tb(traceback.format_exc(limit=4))
        cell["duration_ms"] = int((time.perf_counter() - t0) * 1000)
        return cell

    # (#481) Snapshot the source BEFORE rendering.  ``render`` is NOT
    # guaranteed to leave its argument alone: the three port-centric
    # render paths (arista_eos, cisco_iosxe_cli, juniper_junos) call
    # ``project_vlan_to_switchport(tree)``, which APPENDS synthesised
    # CanonicalInterface records into the caller's tree in place.  With
    # the live tree on both sides of the comparison below, the audit was
    # scoring ``interfaces`` against a source the render had already
    # back-filled with exactly the records it was about to emit — so the
    # field matched by construction on 15 of the 1339 cells (five
    # aruba_aoss fixtures x three targets).  A measurement whose input is
    # mutable by its subject is not a measurement.  See
    # docs/reviews/2026-09-22-api-full-mesh/40-api-identity-settled.md.
    pristine_source = copy.deepcopy(canonical_source)

    try:
        rendered = target_codec.render(canonical_source)
    except Exception as exc:
        cell["render_status"] = "render_error"
        cell["roundtrip_parse_status"] = "skipped"
        cell["error"] = f"render failed: {exc!r}"
        cell["traceback"] = _relativize_tb(traceback.format_exc(limit=4))
        cell["duration_ms"] = int((time.perf_counter() - t0) * 1000)
        return cell

    try:
        canonical_target = target_codec.parse(rendered)
    except Exception as exc:
        cell["roundtrip_parse_status"] = "parse_error"
        cell["error"] = f"reparse failed: {exc!r}"
        cell["traceback"] = _relativize_tb(traceback.format_exc(limit=4))
        cell["rendered_preview"] = rendered[:400]
        cell["duration_ms"] = int((time.perf_counter() - t0) * 1000)
        return cell

    target_unsupported = [
        u.path for u in target_codec.capabilities.unsupported
    ]
    field_disposition = compute_field_disposition(
        pristine_source, canonical_target, target_unsupported,
        members_carried_by_the_bundle=(
            target_codec_name in MEMBERS_CARRIED_BY_THE_BUNDLE
        ),
        lags_written_as=lag_names_said(rendered),
    )
    cell["field_disposition"] = field_disposition
    # The source's interfaces that another is a sub-interface of by its
    # name: the reconciler reads an address dropped from one of them
    # against the target's matrix
    # (/interfaces/interface/address-beside-sub-interfaces).
    carriers = ports_with_sub_interfaces(pristine_source)
    if carriers:
        cell["sub_interface_ports"] = sorted(carriers)
    # The source's MAC-VRFs that no VLAN is called after, whose route
    # distinguisher and route targets EOS has no place for
    # (/routing-instances/instance/mac-vrf-of-no-vlan).  A name is one
    # record's, whatever its type (_routing_instances).
    no_vlan = mac_vrfs_of_no_vlan(pristine_source)
    if no_vlan:
        cell["mac_vrfs_of_no_vlan"] = sorted(no_vlan)
    cell["summary"] = _summary_counts(field_disposition)
    cell["duration_ms"] = int((time.perf_counter() - t0) * 1000)
    return cell


def cell_status(cell: dict[str, Any]) -> str:
    """Classify a cell into one of {OK, WARN, RENDER, PARSE, SOURCE}.

    * ``RENDER`` — render raised
    * ``PARSE``  — re-parse raised (render produced invalid syntax)
    * ``SOURCE`` — the source codec couldn't even parse its own fixture
    * ``OK``     — every field preserved (or unsupported-by-design)
    * ``WARN``   — at least one field drifted that ISN'T declared
                   unsupported by the target
    """
    if cell["render_status"] == "render_error":
        return "RENDER"
    if cell["render_status"] == "source_parse_error":
        return "SOURCE"
    if cell["roundtrip_parse_status"] == "parse_error":
        return "PARSE"
    summary = cell.get("summary", {})
    if summary.get("fields_drifted", 0) == 0:
        return "OK"
    return "WARN"


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def discover_fixtures() -> tuple[list[tuple[str, Path, str]], list[str]]:
    """Walk both fixture roots and return:
    * ``[(source_codec_name, fixture_path, fixture_kind), ...]`` for
      every recognised fixture, where ``fixture_kind`` is ``"real"`` or
      ``"synthetic"``
    * ``[unmapped_dir_path, ...]`` — directories present on disk but
      missing a known codec mapping (honest about misses)

    Discovery details
    -----------------
    * ``tests/fixtures/real/<vendor>/`` uses the human-short labels
      (``fortigate`` / ``mikrotik`` / ``junos``) bridged via
      ``_DIR_TO_CODEC_NAME`` to format-qualified codec names.
    * ``tests/fixtures/synthetic/<codec>/`` uses the registered codec
      name directly as the directory name (matches ``CodecBase.name``)
      — no translation table needed.  Each kitchen-sink fixture is
      named ``kitchen_sink.<ext>`` and the codec name is the parent
      directory name.
    """
    out: list[tuple[str, Path, str]] = []
    unmapped: list[str] = []

    # Real captures.
    for vendor_dir in sorted(REAL_FIXTURES_ROOT.iterdir()):
        if not vendor_dir.is_dir() or vendor_dir.name.startswith("_"):
            continue
        codec_name = _DIR_TO_CODEC_NAME.get(vendor_dir.name)
        if codec_name is None:
            unmapped.append(f"real/{vendor_dir.name}")
            continue
        for path in sorted(vendor_dir.iterdir()):
            if not path.is_file() or path.name.startswith("."):
                continue
            if path.suffix.lower() not in _FIXTURE_EXTENSIONS:
                continue
            out.append((codec_name, path, "real"))

    # Synthetic kitchen-sinks.  Directory name IS the codec name —
    # one fixture per codec so no per-vendor translation table is
    # needed.  An unrecognised codec name surfaces in unmapped rather
    # than silently dropping coverage.
    if SYNTHETIC_FIXTURES_ROOT.is_dir():
        registered = set(list_codecs())
        for codec_dir in sorted(SYNTHETIC_FIXTURES_ROOT.iterdir()):
            if not codec_dir.is_dir() or codec_dir.name.startswith("_"):
                continue
            codec_name = codec_dir.name
            if codec_name not in registered:
                unmapped.append(f"synthetic/{codec_dir.name}")
                continue
            for path in sorted(codec_dir.iterdir()):
                if not path.is_file() or path.name.startswith("."):
                    continue
                if path.suffix.lower() not in _FIXTURE_EXTENSIONS:
                    continue
                out.append((codec_name, path, "synthetic"))

    return out, unmapped


def discover_target_codecs() -> list[str]:
    """Return registered codec names that are bidirectional (skip
    parse-only codecs and the mock codec)."""
    out: list[str] = []
    for name in list_codecs():
        if name == "mock":
            continue
        codec = get_codec(name)
        direction = getattr(codec.__class__, "direction", "bidirectional")
        if direction != "bidirectional":
            continue
        out.append(name)
    return sorted(out)


# ---------------------------------------------------------------------------
# Run orchestration + JSON output
# ---------------------------------------------------------------------------


def run_full_mesh() -> dict[str, Any]:
    """Run every (fixture, target_codec) cell and return the structured
    result as a Python dict."""
    fixtures, unmapped = discover_fixtures()
    targets = discover_target_codecs()
    cells: list[dict[str, Any]] = []
    started = datetime.now(UTC).isoformat(timespec="seconds")
    t0 = time.perf_counter()
    for source_codec_name, fixture_path, fixture_kind in fixtures:
        source_codec = get_codec(source_codec_name)
        for target_name in targets:
            target_codec = get_codec(target_name)
            cell = process_cell(
                fixture_path=fixture_path,
                source_codec=source_codec,
                source_codec_name=source_codec_name,
                target_codec=target_codec,
                target_codec_name=target_name,
                fixture_kind=fixture_kind,
            )
            cells.append(cell)
    duration_s = round(time.perf_counter() - t0, 2)
    real_fixture_count = sum(1 for _, _, k in fixtures if k == "real")
    synthetic_fixture_count = sum(
        1 for _, _, k in fixtures if k == "synthetic"
    )
    return {
        "started_utc": started,
        "duration_s": duration_s,
        "cells_total": len(cells),
        "fixtures_count": len(fixtures),
        "real_fixtures_count": real_fixture_count,
        "synthetic_fixtures_count": synthetic_fixture_count,
        "targets_count": len(targets),
        "unmapped_fixture_dirs": unmapped,
        "targets": targets,
        "cells": cells,
    }


def write_json(result: dict[str, Any]) -> Path:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_path = RUNS_DIR / f"{timestamp}.json"
    out_path.write_text(
        json.dumps(result, indent=2, default=str), encoding="utf-8"
    )
    return out_path


# ---------------------------------------------------------------------------
# Markdown matrix rendering
# ---------------------------------------------------------------------------


def render_matrix_md(result: dict[str, Any]) -> str:
    """Render the structured run result as the human-readable
    ``CROSS_MESH_RESULTS.md`` body.

    Two matrices are emitted: the real-capture matrix (carrier configs,
    Batfish kitchen-sinks, vendor-published examples) and the synthetic
    kitchen-sink matrix (one hand-authored fixture per codec exercising
    every CapabilityMatrix-supported field).  Each gets its own
    fixture × target grid and its own drill-down section below.

    Real and synthetic fixtures answer different questions:

    * Real: "what survives translation when the source operator picked
      a partial slice of features?"  — driven by what's in the wild.
    * Synthetic: "what survives translation when EVERY supported field
      is exercised at once?"  — driven by capability matrices.

    Mixing them in one matrix would conflate "feature absent in source"
    with "feature dropped in translation", so they live in separate
    sections with separate drill-downs.
    """
    targets: list[str] = result["targets"]
    cells: list[dict[str, Any]] = result["cells"]

    real_cells = [c for c in cells if c.get("fixture_kind", "real") == "real"]
    synthetic_cells = [
        c for c in cells if c.get("fixture_kind") == "synthetic"
    ]

    real_fixtures_n = result.get(
        "real_fixtures_count",
        len({c["fixture"] for c in real_cells}),
    )
    synthetic_fixtures_n = result.get(
        "synthetic_fixtures_count",
        len({c["fixture"] for c in synthetic_cells}),
    )

    lines: list[str] = []
    lines.append("# Cross-mesh translation fidelity matrix\n")
    lines.append(
        f"Generated by `tools/run_full_mesh.py` over {result['cells_total']} "
        f"cells ({real_fixtures_n} real + {synthetic_fixtures_n} synthetic "
        f"fixtures × {result['targets_count']} bidirectional targets).  "  # noqa: RUF001
        "Provenance is the git commit that updates this file, not a "
        "wall-clock stamp — so `--matrix` regeneration is byte-reproducible "
        "for a given tree (a non-empty `git diff` here means real drift, not "
        "a new run time)."
        "\n"
    )
    lines.append(
        "**This is mechanical drift only — the vendor-doc-grounded "
        "expectations that interpret which drift is expected vs which is "
        "a codec defect now live in `tests/fixtures/cross_vendor_expectations/` "
        "(per-pair YAML), reconciled against this matrix by "
        "[`PHASE4_RECONCILIATION.md`](PHASE4_RECONCILIATION.md).**  Treat any "
        "WARN cell not yet explained by a pair expectation as 'unverified' "
        "rather than 'broken'.\n"
    )
    if result.get("unmapped_fixture_dirs"):
        lines.append(
            "Fixture directories present on disk with no source-codec "
            f"mapping: {result['unmapped_fixture_dirs']}.  Add them to "
            "`tools/run_full_mesh.py::_DIR_TO_CODEC_NAME` (real) or to "
            "the codec registry (synthetic) to bring them into the audit.\n"
        )

    lines.append("## Cell legend\n")
    lines.append(
        "- `OK N/M` — N of M canonical fields preserved through the round-trip.\n"
        "- `WARN N/M` — render succeeded but some field drifted that the "
        "target does NOT declare as unsupported by design.\n"
        "- `RENDER` — `target_codec.render()` raised an exception (codec bug).\n"
        "- `PARSE` — `target_codec.parse()` of the rendered output raised "
        "(render emitted invalid syntax — codec bug).\n"
        "- `SOURCE` — source codec couldn't parse its own fixture (parser regression).\n"
        "- The `N/M` count includes `fields_unsupported_in_target` as 'preserved' "
        "for cell-status purposes; per-field unsupported declarations show in the drill-down.\n"
    )

    # ---- Real-capture matrix ----
    lines.append("## Real-capture coverage matrix\n")
    lines.append(
        "Real configs from carriers, Batfish parser tests, and "
        "vendor-published examples.  Source slice is whatever the "
        "original operator chose to deploy — feature absence in a row "
        "doesn't mean the codec can't handle it, just that the fixture "
        "doesn't exercise it.  Use the synthetic matrix below to gauge "
        "feature-complete fidelity.\n"
    )
    lines.extend(
        _render_grid(real_cells, targets, prefix_strip="tests/fixtures/real/")
    )

    if synthetic_cells:
        lines.append("## Synthetic kitchen-sink coverage matrix\n")
        lines.append(
            "One hand-authored fixture per codec exercising every "
            "field the codec's :class:`CapabilityMatrix` declares as "
            "``supported`` or ``lossy``.  Drift here reflects the "
            "WORST-CASE feature-complete cross-translation; rows in "
            "the real matrix should be a strict subset of what the "
            "corresponding synthetic row hits.\n"
        )
        lines.extend(
            _render_grid(
                synthetic_cells,
                targets,
                prefix_strip="tests/fixtures/synthetic/",
            )
        )

    # ---- Roll-up: top drifted (source, target) pairs ----
    lines.append("## Top drifted (source codec → target codec) pairs\n")
    lines.append(
        "Combined across both matrices.  Sums every WARN cell's "
        "``fields_drifted`` count over all (source, target) pair "
        "occurrences.\n"
    )
    pair_drift: dict[tuple[str, str], int] = {}
    for c in cells:
        s = c.get("summary")
        if s is None:
            continue
        key = (c["source_codec"], c["target_codec"])
        pair_drift[key] = pair_drift.get(key, 0) + s.get(
            "fields_drifted", 0
        )
    top_pairs = sorted(
        pair_drift.items(), key=lambda kv: kv[1], reverse=True,
    )[:10]
    lines.append("| Rank | Source codec | Target codec | Σ drifted fields |")
    lines.append("|---:|---|---|---:|")
    for rank, ((src, tgt), n) in enumerate(top_pairs, start=1):
        lines.append(f"| {rank} | {src} | {tgt} | {n} |")
    lines.append("")

    if synthetic_cells:
        lines.append(
            "### Top drifted pairs — synthetic submatrix only\n"
        )
        lines.append(
            "Same roll-up but restricted to the synthetic kitchen-sink "
            "cells.  These pairs see EVERY supported field at once, so "
            "drift here is the most sensitive signal of codec "
            "translation gaps.\n"
        )
        synth_pair_drift: dict[tuple[str, str], int] = {}
        for c in synthetic_cells:
            s = c.get("summary")
            if s is None:
                continue
            key = (c["source_codec"], c["target_codec"])
            synth_pair_drift[key] = synth_pair_drift.get(
                key, 0,
            ) + s.get("fields_drifted", 0)
        top_synth = sorted(
            synth_pair_drift.items(), key=lambda kv: kv[1], reverse=True,
        )[:10]
        lines.append(
            "| Rank | Source codec | Target codec | Σ drifted fields |"
        )
        lines.append("|---:|---|---|---:|")
        for rank, ((src, tgt), n) in enumerate(top_synth, start=1):
            lines.append(f"| {rank} | {src} | {tgt} | {n} |")
        lines.append("")

    # ---- Per-cell drill-downs (real) ----
    lines.append("## Per-cell drill-downs — real captures\n")
    real_drill = [c for c in real_cells if cell_status(c) != "OK"]
    if not real_drill:
        lines.append("Every real-capture cell preserved every field.\n")
    else:
        lines.append(
            f"One section per non-OK real-capture cell ({len(real_drill)} "
            "total).  Sections are ordered by source fixture then target codec.\n"
        )
        for c in sorted(
            real_drill, key=lambda x: (x["fixture"], x["target_codec"]),
        ):
            lines.extend(_render_cell_drilldown(c))

    # ---- Per-cell drill-downs (synthetic) ----
    if synthetic_cells:
        lines.append("## Per-cell drill-downs — synthetic kitchen-sinks\n")
        synth_drill = [
            c for c in synthetic_cells if cell_status(c) != "OK"
        ]
        if not synth_drill:
            lines.append(
                "Every synthetic kitchen-sink cell preserved every field.\n"
            )
        else:
            lines.append(
                f"One section per non-OK synthetic cell "
                f"({len(synth_drill)} total).  Sections are ordered by "
                "source fixture then target codec.\n"
            )
            for c in sorted(
                synth_drill,
                key=lambda x: (x["fixture"], x["target_codec"]),
            ):
                lines.extend(_render_cell_drilldown(c))

    return "\n".join(lines) + "\n"


def _render_grid(
    cells: list[dict[str, Any]],
    targets: list[str],
    prefix_strip: str,
) -> list[str]:
    """Render a fixture × target grid for a subset of cells.  Pulled
    out of ``render_matrix_md`` so the same code drives both the real
    and synthetic submatrices.
    """
    if not cells:
        return ["(no fixtures in this category)\n"]
    by_key: dict[tuple[str, str], dict[str, Any]] = {
        (c["fixture"], c["target_codec"]): c for c in cells
    }
    fixtures = sorted({c["fixture"] for c in cells})
    out: list[str] = []
    header = ["Source fixture", *targets]
    out.append("| " + " | ".join(header) + " |")
    out.append("|" + "|".join(["---"] * len(header)) + "|")
    for fx in fixtures:
        row = [fx.removeprefix(prefix_strip)]
        for tgt in targets:
            cell = by_key.get((fx, tgt))
            if cell is None:
                row.append("—")
                continue
            status = cell_status(cell)
            if status in ("OK", "WARN"):
                summary = cell.get("summary", {})
                preserved = (
                    summary.get("fields_preserved", 0)
                    + summary.get("fields_unsupported_in_target", 0)
                )
                total = summary.get("fields_total", 0)
                row.append(f"{status} {preserved}/{total}")
            else:
                row.append(status)
        out.append("| " + " | ".join(row) + " |")
    out.append("")
    return out


def _render_cell_drilldown(cell: dict[str, Any]) -> list[str]:
    """Render a single cell's per-field drift breakdown."""
    out: list[str] = []
    fx = cell["fixture"]
    for prefix in ("tests/fixtures/real/", "tests/fixtures/synthetic/"):
        if fx.startswith(prefix):
            fx = fx[len(prefix):]
            break
    tgt = cell["target_codec"]
    status = cell_status(cell)
    if status in ("OK", "WARN"):
        summary = cell.get("summary", {})
        preserved = (
            summary.get("fields_preserved", 0)
            + summary.get("fields_unsupported_in_target", 0)
        )
        total = summary.get("fields_total", 0)
        header = f"### {fx} → {tgt}  ({status} {preserved}/{total})"
    else:
        header = f"### {fx} → {tgt}  ({status})"
    out.append(header)
    out.append("")
    if status in ("RENDER", "PARSE", "SOURCE"):
        out.append(f"**Error:** {cell.get('error', '(no detail)')}")
        out.append("")
        if cell.get("traceback"):
            out.append("```")
            out.append(cell["traceback"].strip())
            out.append("```")
            out.append("")
        if cell.get("rendered_preview"):
            out.append("**Rendered preview (first 400 chars):**")
            out.append("```")
            out.append(cell["rendered_preview"])
            out.append("```")
            out.append("")
        return out
    # WARN cells: per-field disposition table.
    out.append("| Field | Disposition | Source | Target | Drift |")
    out.append("|---|---|---|---|---|")
    for field, rec in cell.get("field_disposition", {}).items():
        if rec.get("preserved"):
            disposition = "OK"
        elif rec.get("unsupported_in_target"):
            disposition = "UNSUPPORTED (by design)"
        else:
            disposition = "DRIFT"
        if disposition == "OK":
            continue  # only show the interesting rows
        src_summary = _md_inline(rec.get("source"))
        tgt_summary = _md_inline(rec.get("target"))
        drift = _md_inline(rec.get("drift"))
        out.append(
            f"| {field} | {disposition} | {src_summary} | {tgt_summary} | {drift} |"
        )
    out.append("")
    return out


def _md_inline(value: Any) -> str:
    """Format a value for inline markdown table display."""
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        s = json.dumps(value, default=str)
    else:
        s = str(value)
    s = s.replace("|", "\\|").replace("\n", " ")
    if len(s) > 200:
        s = s[:197] + "..."
    return s


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the cross-mesh translation fidelity audit.",
    )
    parser.add_argument(
        "--matrix",
        action="store_true",
        help=(
            "Also (re)generate tests/fixtures/real/CROSS_MESH_RESULTS.md "
            "from the run output."
        ),
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress progress prints; only emit the final JSON path.",
    )
    args = parser.parse_args(argv)

    if not args.quiet:
        print("Running cross-mesh fidelity audit...", file=sys.stderr)

    result = run_full_mesh()
    json_path = write_json(result)

    if not args.quiet:
        print(
            f"Wrote {result['cells_total']} cells in "
            f"{result['duration_s']}s to {json_path}",
            file=sys.stderr,
        )

    if args.matrix:
        body = render_matrix_md(result)
        MATRIX_PATH.write_text(body, encoding="utf-8")
        if not args.quiet:
            print(f"Wrote matrix to {MATRIX_PATH}", file=sys.stderr)

    print(json_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
