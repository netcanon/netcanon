"""
Canonical VLAN-ID rewrite orchestrator.

Cross-vendor VLAN mapping for the Tier-3 migration override modal.
Parallel to :mod:`netcanon.migration.canonical.port_names`, but the
underlying domain is simpler: VLAN IDs are integers 1-4094 with
universal semantics across every switching vendor — there is no
vendor-specific encoding to bridge.  A mapping is just
``dict[int, int | None]``:

    {10: 20, 100: None}

means "rename VLAN 10 → 20; drop VLAN 100 entirely".

Compared with port_names.py the orchestrator is lighter-weight — no
``classify_port_name`` / ``format_port_identity`` bridge is needed
because integers don't require translation between vendors — but
the canonical-tree walker still has to touch every VLAN-referring
field:

    CanonicalVlan.id
    CanonicalInterface.access_vlan
    CanonicalInterface.trunk_allowed_vlans (list)
    CanonicalInterface.trunk_native_vlan
    CanonicalInterface.voice_vlan
    CanonicalInterface.dot1q_vlan (routed L3 sub-interface tag)
    CanonicalVxlan.vlan_id (VLAN-to-VNI mapping)

Drop semantics (map value is None):

    * The :class:`CanonicalVlan` itself is removed from
      ``intent.vlans``.
    * Every interface whose ``access_vlan`` matches is detached
      (``access_vlan = None``) — operator gets a warning and the
      interface becomes unassigned.
    * Dropped IDs are removed from ``trunk_allowed_vlans`` lists.
      A trunk left with an empty list allows NO VLAN, and the
      operator gets a warning that says so.  A list of every id
      (1-4094) is the statement "every VLAN" and is left as it is by
      a drop and by a rename alike.
    * ``trunk_native_vlan`` / ``voice_vlan`` pointing at a dropped
      VLAN are cleared; target device will fall back to vendor
      default (typically VLAN 1).

Collision detection:

    * Two source VLANs mapped to the same target ID → reported as a
      warning; the later-processed VLAN wins in the output, earlier
      entries' data is merged (tagged/untagged ports unioned,
      SVI addresses joined, those of the VLAN merged in as secondary
      ones).  Same-ID merge is load-bearing
      because it's the only sane thing to do when an operator
      squashes 10 and 20 both onto target ID 30.
    * Mapping a VLAN to an ID that already EXISTS in the tree (a
      non-collision rename conflict) → same merge semantics: the
      renamed VLAN's membership is unioned into the existing one.
    * A map can bring a port's native VLAN INTO its allowed list.
      The port stated native VLAN 10 outside a list of 20 and 30 --
      stated and not carried -- and the map sends 10 to 20.  Left
      alone the port would carry VLAN 20 UNTAGGED, which it carried
      tagged.  What is done turns on the ids of the list that the map
      puts on the native VLAN's id.  Where the list names one of
      them as a VLAN -- it has a record in ``intent.vlans`` before
      the map, or the list is a short one, whose every id is a
      VLAN -- two VLANs have been made one, and the native VLAN is
      cleared.  Where it names none so -- ``native vlan 1000`` beside
      ``allowed vlan 2-999,1001-4094``, and 1000 renumbered to 900,
      a number the range covers and no VLAN had -- nothing was
      merged: the new id is taken out of the list, and the port
      still states its native VLAN and still does not carry it.
      Each has a warning of its own.  A native VLAN the list held
      already is renumbered with it as before.

A VLAN's routed interface goes with its VLAN (#18, and
:func:`_move_their_interfaces`).  Which interface is a VLAN's is
:func:`.transforms.its_vlan`: the VLAN the port translator read for it,
which runs before this and gives it a name of the target's, or the one
its name says.  Renumbered 10 to 30, an interface with the name the
target has for the interface of VLAN 10 (``Vlan10``, ``vlan 10``,
``irb.10``) gets the one it has for VLAN 30, and what refers to it (a
static route, a DHCP pool, a VTEP's source, a tracked interface) follows;
one under a name of its own (RouterOS ``users``) keeps the name and is of
VLAN 30.  All the entries of a map are one change: two VLANs that swap
ids swap their interfaces, and only the interfaces of VLANs that end on
ONE id are joined, and only where they are in one routing table: of two
that are not, the one the map moves is left out with what refers to it,
since the source keeps their networks apart.  Dropped with its VLAN, an
interface takes what refers to it, and the job says so.

A routed sub-interface is not a VLAN's interface, and with its VLAN
dropped it goes as one does: its tag cleared, its addresses were on an
interface of no VLAN, or of VLAN 20 still where the target reads the tag
in its name.  Its outer tag decides; the inner one is a customer's.
Renumbered, its 802.1Q tag is rewritten, and its name stands -- but on a target that names one by its
tag (VyOS ``eth1 vif 20`` is ``eth1.20`` and carries VLAN 20), where it
goes with its tag.  On every target two that end on one tag of one port
are one, by the same rules.
"""

from __future__ import annotations

import ipaddress
import logging
from collections.abc import Callable, Collection, Sequence
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from .._routing_instances import name_vlan_instances, vlan_instances
from .._tier3_detection import row_that_holds_the_job
from .group_lines import take_out_lines_of_moved_vlans
from .port_names import (
    NAMED_BEFORE_A_COUNT,
    TakenWithDrops,
    _strip_dropped_ports,
    renumber_what_was_left_out,
    rewrite_port_names,
    split_unit,
    the_first,
)
from .transforms import (
    TRUNK_ALLOWED_SPECIFICITY_BOUND,
    is_every_vlan,
    its_list_is_a_trunks,
    its_vlan,
    synthesize_svis_from_vlan_l3,
    trunk_untagged_vlan,
    vlan_of_interface,
    vlans_with_an_interface,
)

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from .intent import CanonicalIntent, CanonicalInterface, CanonicalIPv4Address


class VlanRenameResult(BaseModel):
    """Outcome of :func:`translate_vlan_ids`.

    Mirrors :class:`PortRenameResult` — exposed so the UI can show
    exactly which VLANs changed, which were dropped, and which
    overrides produced warnings.
    """

    applied: dict[int, int] = Field(default_factory=dict)
    """Map of source_vlan_id → target_vlan_id for every rewrite that
    happened.  VLANs whose ID didn't change are NOT in this map."""

    dropped: list[int] = Field(default_factory=list)
    """VLAN IDs the operator explicitly marked "don't render" via a
    ``None`` value in the rename map.  Every reference to these IDs
    was stripped from the canonical tree before render."""

    interfaces: dict[str, str | None] = Field(default_factory=dict)
    """What became of each VLAN interface, and of each sub-interface
    named by its tag, whose VLAN the map moved and whose name is another
    now: its name as the port translator left it to the name it has in
    the output, or ``None`` where it went with a dropped VLAN or was left
    out (:attr:`left_out`).  One that was merged is on the name of the
    one it was merged into."""

    taken: TakenWithDrops = Field(default_factory=TakenWithDrops)
    """What went with the interfaces of the dropped VLANs: a static
    route out of one, a DHCP pool on one."""

    gone: dict[str, int] = Field(default_factory=dict)
    """Each interface that went with its dropped VLAN, a sub-interface
    among them, to that VLAN: its name as in :attr:`interfaces`."""

    left_out: list[str] = Field(default_factory=list)
    """A row for each interface that is not in the output: the map made
    its VLAN one with a VLAN whose interface is in another routing table
    (the interfaces of two VLANs, or two sub-interfaces on one tag of a
    port).  Each names both, and holds the job ``partial``
    (:func:`.._tier3_detection.row_that_holds_the_job`)."""

    taken_with_left_out: TakenWithDrops = Field(default_factory=TakenWithDrops)
    """What went with the interfaces of :attr:`left_out`."""

    lost_in_merge: list[str] = Field(default_factory=list)
    """A row for each interface that was merged into another and lost what
    its hosts reach it by, or whether it is in service: a virtual gateway,
    its own address, being up or shut down.  Each holds the job
    ``partial`` too; what else a merge loses is a warning."""

    warnings: list[str] = Field(default_factory=list)
    """Per-VLAN advisories — collision hits, interface-detachment
    side effects of drops, out-of-range rejections."""


def translate_vlan_ids(  # noqa: C901
    intent: CanonicalIntent,
    rename_map: dict[int, int | None] | None = None,
    *,
    interface_name: Callable[[int], str] | None = None,
    named_by_tag: bool = False,
) -> VlanRenameResult:
    """Apply *rename_map* to *intent* in-place and return a summary.

    For each entry ``{src: tgt}``:
      * ``tgt`` is an int → rename the VLAN + update every
        referring field (access_vlan, trunk lists, native, voice,
        routed-sub-interface dot1q tag, and VXLAN VNI vlan_id).
      * ``tgt`` is None → drop the VLAN entirely (interfaces detached,
        matching VXLAN VNI mappings removed).

    The VLAN's routed interface moves, is merged or goes with it, and
    what refers to it follows (:func:`_move_their_interfaces`).

    Collisions (two source VLANs → same target ID, or target ID
    already exists in the tree) merge tagged/untagged port lists
    and SVI addresses by union, de-duplicating while preserving
    order of first occurrence.

    A port's native VLAN that its allowed list did NOT hold before
    the map and WOULD hold after it is not left to become a VLAN the
    port carries untagged.  The list is what a trunk carries
    (:func:`.transforms.trunk_untagged_vlan`), so that native VLAN
    was stated and not carried, and it is asked which ids of the list
    as it stood the map puts on the native VLAN's id:

    * The list names one of them as a VLAN.  The port carried that
      VLAN tagged, and the map has made the two VLANs one: left
      alone, every target that writes a native line would carry
      untagged a VLAN the source carried tagged, while a target
      written from the VLANs' member lists kept it tagged.  The
      native VLAN is CLEARED, with a warning that names the
      interface, both ids and that VLAN.  The port then states no
      native VLAN, and both halves of the tree say tagged.
    * It names none of them so.  It covered that number only as part of a
      range, no VLAN had it, and nothing was merged: ``native vlan
      1000`` beside ``allowed vlan 2-999,1001-4094`` with 1000
      renumbered to 900, or ``allowed vlan except 10`` with 10
      renumbered to 4000.  The new id is TAKEN OUT of the list and
      the native VLAN is kept, with a warning of its own: the port
      did not carry that VLAN before the map and does not carry it
      after.

    A list names an id as a VLAN where the id is a VLAN of the
    config -- it has a record in ``intent.vlans`` before the map --
    or where the list as it stood is no longer than
    ``TRUNK_ALLOWED_SPECIFICITY_BOUND``.  The second is the parsers'
    own reading of a list
    (:func:`.transforms.switchport_declared_vlan_ids`): every id of
    a list that short is a VLAN, declared or not, and a longer list
    or a range covers numbers.  A parser makes a record for every
    VLAN the config declares, for an access port's access VLAN, and
    for a trunk's native VLAN and the ids of its short list; in
    such a tree an id of a trunk's list has a record exactly where
    the trunk is that VLAN's tagged member, so after either branch
    the trunk's own fields and the VLANs' member lists say one
    thing.

    This is asked of every port that has the two fields, whatever
    its mode: a port's trunk lines say what it carries when it is a
    trunk, and a port in a dynamic mode or with no mode line can
    become one.  Such a port is no VLAN's tagged member, and no
    record is made from its trunk lines; its short list is read as
    a trunk's is all the same.  Asked for a record alone,
    ``native vlan 10`` beside ``allowed vlan 500`` with 10 given the
    id 500 would be a merge under ``switchport mode trunk`` and,
    in a dynamic mode, a list emptied of its only id -- for which
    such a port has no line, so that it would be written its native
    line alone.  A list longer than the bound is not emptied by one
    id taken out.  A native VLAN the list held before is renumbered
    with the list, and a list of every VLAN holds every native VLAN
    before and after.

    Input validation:
      * Source or target IDs outside 1-4094 → warning; entry
        skipped (invalid IDs can't survive AOS-S validation
        downstream anyway).
      * Mapping a VLAN ID that is present nowhere in the tree — neither
        as a ``vlan`` stanza nor as an interface reference (access /
        native / voice / trunk-allowed) → warning + no-op.  The UI should
        avoid sending these but the orchestrator doesn't crash on them.
        (An ID present only as an interface reference is still rewritten
        by Pass 2, so it is NOT flagged as a no-op.  A trunk-allowed
        list of every id, 1-4094, is no reference to any one VLAN: it
        says "every VLAN" and Pass 2 leaves it alone.)

    Args:
        intent: Canonical tree to mutate.  Passed through the
            pipeline as a transform, so side-effect on ``intent``
            is expected.
        rename_map: ``{source_id: target_id | None}``.  None or
            empty dict → no-op (returns an empty result).
        interface_name: What the target calls the interface of a VLAN
            id (``irb.10``, ``vlan 10``), ``""`` where it has no such
            name.  ``None``: only a name of the form ``Vlan<N>``, in any
            spelling, is taken to say its VLAN.
        named_by_tag: The target's sub-interface is named by its tag
            (``CodecBase.units_are_named_by_their_tag``: VyOS), so one
            called ``<port>.<tag>`` is renamed with its tag.

    Returns:
        :class:`VlanRenameResult` summarising the changes.
    """
    from .intent import CanonicalIntent  # for isinstance guard

    # Entry log fires on EVERY call — including no-op paths — so
    # "did the orchestrator run at all?" is answerable from logs
    # even when the operator's map is empty or the tree is a mock.
    # Outcome (applied/dropped/warnings counts) is logged by
    # run_plan_with_overrides's post-run summary; this line
    # answers the orthogonal "was I even invoked?" question.
    logger.debug(
        "translate_vlan_ids: entry with rename_map=%s "
        "source_vlans=%d",
        "None" if rename_map is None
        else f"{len(rename_map)}-entry dict",
        len(getattr(intent, "vlans", []) or []),
    )

    result = VlanRenameResult()

    # Defensive no-op when called against a non-canonical tree
    # (mock adapters produce plain dicts for testing) — mirrors the
    # guard in translate_port_names so run_plan_with_overrides is
    # safe to wire into the mock adapter's smoke path.
    if not isinstance(intent, CanonicalIntent):
        return result

    if not rename_map:
        return result

    # Normalise + validate the map.  Invalid entries produce warnings
    # and are discarded before any tree mutation — better to run the
    # operator's VALID intent than crash on a stray bad entry.
    valid_map: dict[int, int | None] = {}
    for src, tgt in rename_map.items():
        try:
            src_int = int(src)
        except (TypeError, ValueError):
            result.warnings.append(
                f"vlan_rename: source id {src!r} is not a valid VLAN id"
            )
            continue
        if not (1 <= src_int <= 4094):
            result.warnings.append(
                f"vlan_rename: source id {src_int} out of range 1-4094"
            )
            continue
        if tgt is None:
            valid_map[src_int] = None
            continue
        try:
            tgt_int = int(tgt)
        except (TypeError, ValueError):
            result.warnings.append(
                f"vlan_rename: target id {tgt!r} for source {src_int} "
                f"is not a valid VLAN id"
            )
            continue
        if not (1 <= tgt_int <= 4094):
            result.warnings.append(
                f"vlan_rename: target id {tgt_int} for source "
                f"{src_int} out of range 1-4094"
            )
            continue
        valid_map[src_int] = tgt_int

    if not valid_map:
        return result

    # Split renames from drops for clearer downstream logic.
    renames: dict[int, int] = {
        s: t for s, t in valid_map.items() if t is not None
    }
    drops: set[int] = {s for s, t in valid_map.items() if t is None}

    # ------------------------------------------------------------------
    # Pass 1 — rewrite / drop within intent.vlans themselves.
    # ------------------------------------------------------------------
    # Collect which IDs exist in the source tree so "rename to
    # already-existing ID" is detectable.
    source_ids = {v.id for v in intent.vlans}
    vlan_names_before = {
        v.name for v in intent.vlans if v.name and (v.id in renames or v.id in drops)
    }

    # (#49a) Warn on map entries whose source VLAN is present nowhere — not as
    # a stanza (source_ids) and not as an interface reference (rewritten by
    # Pass 2 below).  The docstring promises this; without it a typo'd entry
    # silently no-ops.  Computed from ORIGINAL interface fields (Pass 2 hasn't
    # run yet).
    referenced_ids: set[int] = set(source_ids)
    for iface in intent.interfaces:
        for vid in (
            iface.access_vlan,
            iface.trunk_native_vlan,
            iface.voice_vlan,
            iface.dot1q_vlan,
        ):
            if vid is not None:
                referenced_ids.add(vid)
        # A list of every id is the statement "every VLAN" and names
        # no VLAN in particular (Pass 2 leaves it as it is for the
        # same reason).  Counted id by id, one trunk that states no
        # allowed list -- every VLAN, on four platforms -- made every
        # id there is "referenced", and a map entry for a VLAN the
        # config does not have was no longer reported.
        if iface.trunk_allowed_vlans and not is_every_vlan(
            iface.trunk_allowed_vlans
        ):
            referenced_ids.update(iface.trunk_allowed_vlans)
    # (#5) VXLAN VNI records carry a vlan_id that this orchestrator now
    # rewrites (Pass 3) — count it as a reference so a rename touching ONLY a
    # vni mapping isn't wrongly flagged "present nowhere".
    for vx in intent.vxlan_vnis:
        referenced_ids.add(vx.vlan_id)
    for missing in sorted((set(renames) | drops) - referenced_ids):
        result.warnings.append(
            f"vlan_rename: VLAN {missing} is present nowhere in the parsed "
            f"config (no stanza or interface reference); entry ignored"
        )

    # Which VLAN each EVPN instance is of, before a name moves (Pass 4).
    evpn_instances = vlan_instances(intent)

    unnamed = _give_vlans_their_interfaces(intent, renames, drops, interface_name)

    # Build the post-rewrite vlans list.  We defer actually assigning
    # back onto intent.vlans until we've resolved all collisions,
    # because a single source VLAN might need to be merged INTO
    # another whose rewrite targets the same ID.
    kept: list = []
    by_target_id: dict[int, object] = {}  # target_id -> CanonicalVlan

    for v in intent.vlans:
        if v.id in drops:
            result.dropped.append(v.id)
            # Don't append — VLAN disappears.
            continue
        new_id = renames.get(v.id, v.id)
        if new_id != v.id:
            result.applied[v.id] = new_id
            # Collision check against existing IDs in the tree that
            # weren't themselves renamed out of the way.
            if new_id in source_ids and new_id not in renames:
                result.warnings.append(
                    f"vlan_rename: target id {new_id} already exists in "
                    f"source config — merging source VLAN {v.id} into {new_id}"
                )
        in_place = v.id == new_id
        v.id = new_id
        v._renumbered = not in_place
        if new_id in by_target_id:
            # Collision: merge this VLAN's data into the existing entry.
            existing = by_target_id[new_id]
            on_both_before = _on_both_lists(existing) | _on_both_lists(v)
            if _out_of_service(existing) != _out_of_service(v):
                result.warnings.append(
                    f"vlan_rename: one of the source VLANs mapped to {new_id} is out "
                    f"of service and another is not -- {new_id} is "
                    + ("out of service" if any(_out_of_service(v if in_place else existing))
                       else "in service")
                    + " in the output; check it"
                )
            _merge_vlan(existing, v, into_src=in_place)
            result.warnings.append(
                f"vlan_rename: multiple source VLANs mapped to {new_id} — "
                f"tagged/untagged port lists merged"
            )
            # A port one of the two VLANs had untagged and the other
            # tagged is now on both lists of the one VLAN.  Its own
            # lines (pass 2) make the merged VLAN its untagged VLAN,
            # and every target that writes a port from those lines
            # writes it so; an output written from the VLANs' lists
            # (AOS-S) wrote `untagged` and `tagged` under one VLAN.
            # The lists say what the port's lines say.
            on_both = _on_both_lists(existing) - on_both_before
            made_both = [p for p in existing.untagged_ports if p in on_both]
            if made_both:
                taken_off = set(made_both)
                existing.tagged_ports = [
                    p for p in existing.tagged_ports if p not in taken_off
                ]
                result.warnings.append(_untagged_and_tagged_warning(new_id, made_both))
        else:
            kept.append(v)
            by_target_id[new_id] = v
    intent.vlans = kept

    # ------------------------------------------------------------------
    # Pass 2 — update every VLAN-referring field on interfaces.
    # ------------------------------------------------------------------
    names_before = {iface.name for iface in intent.interfaces}
    pools_before = {pool._name for pool in intent.dhcp_servers}
    routes_before = {(r.vrf, r.destination) for r in intent.static_routes}
    # The tag each sub-interface had, where the map gives it another.
    old_tags: dict[int, int] = {}
    for iface in intent.interfaces:
        # Access VLAN
        if iface.access_vlan is not None:
            if iface.access_vlan in drops:
                result.warnings.append(
                    f"vlan_rename: interface {iface.name!r} was access VLAN "
                    f"{iface.access_vlan} which was dropped — interface "
                    f"detached from VLAN"
                )
                iface.access_vlan = None
            elif iface.access_vlan in renames:
                iface.access_vlan = renames[iface.access_vlan]

        # Native VLAN
        #
        # Whether the trunk carried it is asked first, of the fields
        # as the source stated them: the native VLAN is rewritten
        # here and the list further down, and the answer is wanted
        # again when both are done.
        native_before = iface.trunk_native_vlan
        carried_before = trunk_untagged_vlan(
            iface.trunk_allowed_vlans, native_before,
        )
        if iface.trunk_native_vlan is not None:
            if iface.trunk_native_vlan in drops:
                # A list of every id is left as it stands (below),
                # so the port still allows the id that was dropped.
                # "Cleared" alone reads as "no longer carried".  The
                # pass does not know the target, so the words say
                # what holds for any output that writes the port as
                # a trunk of every VLAN, and no more.
                still_held = (
                    f"; the port allows every VLAN, and an output that "
                    f"writes it as a trunk of every VLAN still allows "
                    f"VLAN {iface.trunk_native_vlan}"
                    if is_every_vlan(iface.trunk_allowed_vlans) else ""
                )
                result.warnings.append(
                    f"vlan_rename: interface {iface.name!r} had native VLAN "
                    f"{iface.trunk_native_vlan} which was dropped — "
                    f"native VLAN cleared{still_held}"
                )
                iface.trunk_native_vlan = None
            elif iface.trunk_native_vlan in renames:
                iface.trunk_native_vlan = renames[iface.trunk_native_vlan]

        # Voice VLAN
        if iface.voice_vlan is not None:
            if iface.voice_vlan in drops:
                result.warnings.append(
                    f"vlan_rename: interface {iface.name!r} had voice VLAN "
                    f"{iface.voice_vlan} which was dropped — voice VLAN cleared"
                )
                iface.voice_vlan = None
            elif iface.voice_vlan in renames:
                iface.voice_vlan = renames[iface.voice_vlan]

        # (#5) 802.1Q tag on a routed (L3) sub-interface.  A stale tag
        # renders ``encapsulation dot1Q <old>`` on the renumbered VLAN —
        # L3 dead on deploy.  Rewrite like access_vlan.  The inner tag
        # of a Q-in-Q sub-interface is a customer's tag inside this
        # VLAN, not a VLAN of the device: a map does not move it.  One
        # whose VLAN is dropped goes with it (pass 2b).
        if iface.dot1q_vlan in renames:
            old_tags[id(iface)] = iface.dot1q_vlan
            iface.dot1q_vlan = renames[iface.dot1q_vlan]

        # Trunk allowed list — remove drops, rename renames, dedupe.
        #
        # A list of every id is the statement "every VLAN", not 4,094
        # VLANs: it is the same statement after one of them is
        # renumbered or dropped, and it is left as it stands.
        # Rewritten id by id it loses the id that moved or went: a
        # trunk that said ``all`` came out as ``1-99,101-4094``, and
        # so would every trunk of a config that states no list --
        # every VLAN, on four platforms -- for one edit in the VLAN
        # pane.
        if iface.trunk_allowed_vlans and not is_every_vlan(
            iface.trunk_allowed_vlans
        ):
            new_list: list[int] = []
            seen: set[int] = set()
            gone: list[int] = []
            allowed_before = iface.trunk_allowed_vlans
            for vid in iface.trunk_allowed_vlans:
                if vid in drops:
                    gone.append(vid)
                    continue
                new_vid = renames.get(vid, vid)
                if new_vid not in seen:
                    seen.add(new_vid)
                    new_list.append(new_vid)
            iface.trunk_allowed_vlans = new_list
            if not new_list and its_list_is_a_trunks(iface.switchport_mode):
                # Every VLAN the trunk allowed was dropped.  An empty
                # list is a trunk that allows NO VLAN, and that is
                # what every target is now told -- so the operator is
                # told as well.  So for a port that negotiates a
                # trunk, whose list is what it carries as one.
                result.warnings.append(_emptied_trunk_warning(
                    iface.name, gone, negotiates=iface.switchport_mode != "trunk",
                ))
            # A native VLAN the port stated and did not carry, which
            # the map has brought into the port's list.  The list is
            # what a trunk carries, so the port would now carry that
            # VLAN untagged.  (Only a list that was rewritten can
            # come to hold it: a list of every VLAN held the native
            # VLAN before.  Whatever the port's mode: its trunk lines
            # say what it carries when it is a trunk.)
            native_after = iface.trunk_native_vlan
            if (
                native_before is not None
                and carried_before is None
                and trunk_untagged_vlan(new_list, native_after) is not None
            ):
                # The ids of the list as it stood that the map puts
                # on the native VLAN's id: there is one, or the new
                # list would not hold it.
                landed = [
                    vid for vid in allowed_before
                    if vid not in drops
                    and renames.get(vid, vid) == native_after
                ]
                merged = next(
                    (vid for vid in landed if vid in source_ids), None,
                )
                if merged is None and (
                    len(allowed_before) <= TRUNK_ALLOWED_SPECIFICITY_BOUND
                ):
                    # A list this short names VLANs, with or without
                    # a record: it is how a parser reads a trunk's,
                    # and a port in another mode gets no record from
                    # its trunk lines.
                    merged = landed[0]
                if merged is not None:
                    # A VLAN the list names, which the port carried
                    # tagged: the map has made the two one.  Cleared,
                    # the port states no native VLAN and the merged
                    # VLAN stays tagged.
                    result.warnings.append(_merged_native_warning(
                        iface.name, native_before, native_after, merged,
                    ))
                    iface.trunk_native_vlan = None
                else:
                    # A number a longer list covered and no VLAN had:
                    # nothing was merged.  The native VLAN's id comes
                    # out of the NEW list, so the port states it and
                    # does not carry it, as before the map.
                    iface.trunk_allowed_vlans = [
                        vid for vid in new_list if vid != native_after
                    ]
                    result.warnings.append(_number_only_warning(
                        iface.name, native_before, native_after, landed[0],
                    ))

    # ------------------------------------------------------------------
    # Pass 2b — a VLAN's routed interface goes with its VLAN (#18), and
    # so does a sub-interface the target names by its tag.
    # ------------------------------------------------------------------
    _move_their_interfaces(
        intent, renames, drops, interface_name, result, old_tags, named_by_tag,
        unnamed,
    )

    # ------------------------------------------------------------------
    # Pass 3 — VXLAN VNI records carry a vlan_id that must track the rename.
    # ------------------------------------------------------------------
    # intent.py documents that CanonicalVxlan.vlan_id stays in sync with
    # CanonicalVlan.id.  cisco_nxos render unions vni vlan_ids into the
    # emitted VLAN list, so a stale vlan_id resurrects the OLD VLAN with the
    # vn-segment bound to it — a rename/drop that skips this leaves a broken
    # overlay.  Rename in place; drop the whole VNI record with a warning.
    if intent.vxlan_vnis:
        kept_vnis: list = []
        for vx in intent.vxlan_vnis:
            if vx.vlan_id in drops:
                result.warnings.append(
                    f"vlan_rename: VXLAN VNI {vx.vni} mapped to VLAN "
                    f"{vx.vlan_id} which was dropped — VNI mapping removed"
                )
                continue
            if vx.vlan_id in renames:
                vx.vlan_id = renames[vx.vlan_id]
            kept_vnis.append(vx)
        intent.vxlan_vnis = kept_vnis

    # ------------------------------------------------------------------
    # Pass 4 — a VLAN's EVPN instance goes with its VLAN.
    # ------------------------------------------------------------------
    # The ``vlan <id>`` block of an EOS ``router bgp`` is an instance that
    # is called after its VLAN, or ``VLAN<id>``: left under that name, the
    # instance of VLAN 100 was written for a VLAN 100 that is VLAN 200 now.
    kept_instances = {
        vid: ri for vid, ri in evpn_instances if vid not in renames and vid not in drops
    }
    gone: list[object] = []
    for vid, instance in evpn_instances:
        if vid in drops:
            why = "which was dropped"
        elif vid not in renames:
            continue
        elif renames[vid] in kept_instances:
            why = f"merged into VLAN {renames[vid]}, which has an instance of its own"
        else:
            kept_instances[renames[vid]] = instance
            continue
        gone.append(instance)
        result.warnings.append(
            f"vlan_rename: EVPN instance {instance.name!r} is of VLAN {vid}, "
            f"{why} — its route distinguisher and route targets removed"
        )
    if gone:
        taken_out = {id(instance) for instance in gone}
        intent.routing_instances = [
            ri for ri in intent.routing_instances if id(ri) not in taken_out
        ]
    # Named again only where the name no longer says which VLAN: made of
    # the old id, or of a VLAN that was merged into one of another name.
    still_said = {id(ri) for vid, ri in vlan_instances(intent) if kept_instances.get(vid) is ri}
    name_vlan_instances(
        intent, {vid: ri for vid, ri in kept_instances.items() if id(ri) not in still_said},
    )

    renamed = {was for was, now in result.interfaces.items() if was != now}
    if interface_name is not None:
        # One with an address and nothing else is on its VLAN's record,
        # and no interface of the tree has its name.
        renamed |= {interface_name(vid) for vid in (*result.applied, *result.dropped)} - names_before
    went = (result.taken, result.taken_with_left_out)
    result.warnings.extend(take_out_lines_of_moved_vlans(
        intent,
        ids={*result.applied, *result.dropped, *old_tags.values(), *result.gone.values()},
        names=vlan_names_before - {v.name for v in intent.vlans},
        interfaces=renamed | (names_before - {iface.name for iface in intent.interfaces}),
        routes=routes_before - {(r.vrf, r.destination) for r in intent.static_routes},
        networks={n for taken in went for n in taken.lost_dhcp_pools}
        - {pool.network for pool in intent.dhcp_servers},
        pools=pools_before - {pool._name for pool in intent.dhcp_servers},
    ))

    logger.debug(
        "translate_vlan_ids: exit applied=%d dropped=%d warnings=%d",
        len(result.applied),
        len(result.dropped),
        len(result.warnings),
    )
    return result


def _emptied_trunk_warning(
    name: str, gone: list[int], *, negotiates: bool = False,
) -> str:
    """The warning for a trunk whose every allowed VLAN was dropped,
    or a port that *negotiates* a trunk (whose list is what it carries
    as one).

    Names the first few ids and counts the rest: a trunk can list
    thousands.
    """
    shown = ", ".join(str(vid) for vid in gone[:8])
    if len(gone) == 1:
        what = f"VLAN {shown} which was dropped"
    elif len(gone) <= 8:
        what = f"VLANs {shown} which were dropped"
    else:
        what = f"VLANs {shown} and {len(gone) - 8} more which were dropped"
    what_it_is = "negotiates a trunk" if negotiates else "is a trunk"
    return (
        f"vlan_rename: interface {name!r} {what_it_is} that allowed only "
        f"{what} — the trunk now allows no VLAN"
    )


def _merged_native_warning(
    name: str, before: int, after: int, tagged: int,
) -> str:
    """The warning for a port whose native VLAN was outside its
    allowed list and is merged by the map with a VLAN of the list.

    *before* and *after* are the native VLAN's id on either side of
    the map, and *tagged* is a VLAN that the list names (a VLAN of
    the config, or an id of a short list), by its id before the
    map, which the map puts on the same
    id.  *before* and *after* are one id where the map moved that
    VLAN onto the native VLAN and not the other way.
    """
    if before == after:
        how = (
            f"the map merges VLAN {tagged}, which the trunk carries "
            f"tagged, into it"
        )
    else:
        how = (
            f"the map merges it into VLAN {after}, which the trunk "
            f"carries tagged"
        )
    return (
        f"vlan_rename: interface {name!r} had native VLAN {before} "
        f"outside its allowed list, and {how} — native VLAN cleared"
    )


def _number_only_warning(
    name: str, before: int, after: int, number: int,
) -> str:
    """The warning for a port whose native VLAN was outside its
    allowed list and is given, by the map, an id the list named only
    as a number: no VLAN of the config had it.

    *before* and *after* are the native VLAN's id on either side of
    the map, and *number* is the id of the list, before the map, that
    the map puts on *after*.  It is *after* itself where the list
    named the new id, and another id where the map moved a number of
    the list onto the native VLAN's.

    Nothing was merged and no VLAN was carried tagged under that
    number: the warning says neither.
    """
    nothing_had = (
        "which the list named only as a number no VLAN of the "
        "config had"
    )
    if number == after:
        how = f"the map gives it the id {after}, {nothing_had}"
    elif before == after:
        how = f"the map gives its id to {number}, {nothing_had}"
    else:
        how = (
            f"the map gives it the id {after} and gives the same id "
            f"to {number}, {nothing_had}"
        )
    return (
        f"vlan_rename: interface {name!r} had native VLAN {before} "
        f"outside its allowed list, and {how} — {after} is taken out "
        f"of the list, and the trunk does not carry native VLAN {after}"
    )


def _on_both_lists(vlan) -> set[str]:
    """The ports *vlan* lists both untagged and tagged."""
    return set(vlan.untagged_ports) & set(vlan.tagged_ports)


#: How many port names a warning of a merge names before it counts the
#: rest.
_NAMED_PORTS = 8


def _untagged_and_tagged_warning(vid: int, ports: list[str]) -> str:
    """The warning for the ports a merge put on both lists of VLAN
    *vid*, which are taken off its tagged list, in the order of its
    untagged list."""
    named = ", ".join(repr(p) for p in ports[:_NAMED_PORTS])
    more = len(ports) - _NAMED_PORTS
    if more > 0:
        named += f" and {more} more"
    return (
        f"vlan_rename: VLAN {vid} was untagged on {named} in one of the "
        f"VLANs merged into it and tagged in another; it is the port's "
        f"untagged VLAN, as the port's own lines now say, and the port "
        f"is taken off its tagged list"
    )


def _give_vlans_their_interfaces(
    intent: CanonicalIntent,
    renames: dict[int, int],
    drops: set[int],
    interface_name: Callable[[int], str] | None,
) -> set[int]:
    """Give each VLAN of *intent* that has an address and no interface
    its interface (in place), where the map drops it, or makes it one
    with another VLAN that has one.

    A Junos ``irb`` unit of which the config says nothing but an address
    is on its VLAN's record alone, for the renderer to make an interface
    of.  Merged with a VLAN that has an interface there would be none to
    compare that with, and the renderer, finding one, made no other: the
    address was in no line of the output.  Dropped with its VLAN it went
    with nothing said.

    The addresses of the interface the other one has go on its VLAN's
    record too, as :func:`~.transforms.project_svi_to_vlan` puts them: a
    renderer that writes the addresses of the record where there are any
    (AOS-S) wrote those of one VLAN of the two.

    Returns:
        The ``id()`` of each interface made for a target that has no
        name for one: :func:`_move_their_interfaces` gives it another's
        name, or takes it out again."""
    ends: dict[int, list[int]] = {}
    for vlan in intent.vlans:
        if vlan.id not in drops:
            ends.setdefault(renames.get(vlan.id, vlan.id), []).append(vlan.id)
    merged = [ids for ids in ends.values() if len(ids) > 1]
    if not merged and not drops:
        return set()
    have = vlans_with_an_interface(intent)
    wanted = {vid for ids in merged if have.intersection(ids) for vid in ids} - have
    wanted |= drops - have
    vlans = [vlan for vlan in intent.vlans if vlan.id in wanted and vlan.ipv4_addresses]
    if not vlans:
        return set()
    by_id = {vlan.id: vlan for vlan in intent.vlans}
    beside = {vid for ids in merged if wanted.intersection(ids) for vid in ids}
    for iface in intent.interfaces:
        vlan_id = its_vlan(iface)
        if vlan_id in beside and vlan_id in by_id and not iface.vrf:
            of_it = by_id[vlan_id]
            of_it.ipv4_addresses = _one_primary(
                of_it.ipv4_addresses, [a.model_copy() for a in iface.ipv4_addresses],
            )
    made = synthesize_svis_from_vlan_l3(
        intent.model_copy(update={"vlans": vlans}),
        lambda vlan_id: (interface_name and interface_name(vlan_id)) or f"Vlan{vlan_id}",
    )
    for vlan, svi in zip(vlans, made, strict=True):
        svi.interface_type = "ianaift:l3ipvlan"
        svi._of_vlan = vlan.id
        intent.interfaces.append(svi)
    return {
        id(svi) for vlan, svi in zip(vlans, made, strict=True)
        if vlan.id not in drops and not (interface_name and interface_name(vlan.id))
    }


def _out_of_service(vlan) -> tuple[bool, bool]:
    """How the source has *vlan* out of service: suspended, shut."""
    return vlan._suspended, vlan._shut


def _merge_vlan(dest, src, *, into_src: bool = False) -> None:
    """Merge *src* into *dest* in-place (union port lists, concat
    SVI addresses, preserve dest's name/description if set).

    *into_src*: *src* is the VLAN that has the id already, and *dest*
    the one the map moved onto it, met first.  The VLAN is still *src*:
    its name, its description, whether it is in service and the order of
    its addresses, the first of which is the primary one, stand."""
    existing_tagged = set(dest.tagged_ports)
    for p in src.tagged_ports:
        if p not in existing_tagged:
            existing_tagged.add(p)
            dest.tagged_ports.append(p)

    existing_untagged = set(dest.untagged_ports)
    for p in src.untagged_ports:
        if p not in existing_untagged:
            existing_untagged.add(p)
            dest.untagged_ports.append(p)

    if into_src:
        dest._suspended, dest._shut = _out_of_service(src)
        dest._renumbered = False
        dest.ipv4_addresses = _one_primary(src.ipv4_addresses, dest.ipv4_addresses)
    else:
        dest.ipv4_addresses = _one_primary(dest.ipv4_addresses, src.ipv4_addresses)

    # Preserve dest's name if it has one; otherwise take src's.
    if src.name and (into_src or not dest.name):
        dest.name = src.name
    if src.description and (into_src or not dest.description):
        dest.description = src.description


def _one_primary(
    own: list[CanonicalIPv4Address], merged: list[CanonicalIPv4Address],
) -> list[CanonicalIPv4Address]:
    """The IPv4 addresses of an interface or a VLAN, *own*, with those of
    one merged into it that it does not have: each a secondary address
    beside one of its own, which keeps the primary one it had."""
    held = {(a.ip, a.prefix_length) for a in own}
    more = [a for a in merged if (a.ip, a.prefix_length) not in held]
    if own:
        for address in more:
            address.is_secondary = True
    return [*own, *more]


def _move_their_interfaces(
    intent: CanonicalIntent,
    renames: dict[int, int],
    drops: set[int],
    interface_name: Callable[[int], str] | None,
    result: VlanRenameResult,
    old_tags: dict[int, int] | None = None,
    named_by_tag: bool = False,
    unnamed: Collection[int] = (),
) -> None:
    """Take each VLAN's routed interface where the map takes the VLAN
    (in place), and everything that refers to it.

    And each sub-interface: with a VLAN that is dropped it goes, as the
    VLAN's interface does.  Renumbered, on its own port: a port carries a tag once,
    so two the map gives one tag are one interface, as two VLAN
    interfaces are.  Where the target names it by its tag it is renamed
    too: left as ``eth1.20`` with its tag moved to 99, a VyOS ``vif 20``
    carried VLAN 20 and the output had no VLAN 99.

    Every interface is read before one is changed, and every name is
    rewritten in one pass: renamed one after the other, two VLANs that
    swap ids had both interfaces joined into one, and in a chain
    (10 to 20, 20 to 30) the address of VLAN 10 was on both.

    Args:
        intent: The tree, its VLANs renumbered already.
        renames: Old id to new id.
        drops: The ids of the VLANs dropped.
        interface_name: As :func:`translate_vlan_ids`.
        result: Gets the warnings, :attr:`VlanRenameResult.interfaces`,
            :attr:`VlanRenameResult.taken` and what is said of a
            sub-interface left out.
        old_tags: The tag each sub-interface had whose tag the map
            moved, by the ``id()`` of its record.
        named_by_tag: As :func:`translate_vlan_ids`.
        unnamed: The ``id()`` of each interface that was made for the map
            and has no name on the target
            (:func:`_give_vlans_their_interfaces`).
    """
    old_tags = old_tags or {}
    # Each VLAN interface by the id its VLAN has now ("" is no port), and
    # each sub-interface by its port and the tag, or the two tags, it has
    # now.
    by_new_id: dict[
        tuple[str, int, int | None], list[tuple[int, CanonicalInterface]]
    ] = {}
    _drop_their_interfaces(intent, drops, old_tags, result)
    result.warnings.extend(
        _went_with_its_vlan(iface, vlan_id)
        for vlan_id, iface in renumber_what_was_left_out(intent, renames, drops)
    )
    for iface in intent.interfaces:
        if iface.dot1q_vlan is not None:
            old_tag, inner = old_tags.get(id(iface), iface.dot1q_vlan), iface.dot1q_inner_vlan
            if not named_by_tag:
                port = _port_it_is_on(iface)
            elif inner is None:
                port = _port_it_is_a_tag_of(iface.name, old_tag)
            else:
                continue
            if port:
                by_new_id.setdefault((port, iface.dot1q_vlan, inner), []).append((old_tag, iface))
            elif not named_by_tag:
                continue
            elif id(iface) in old_tags and not _port_it_is_a_tag_of(iface.name, iface.dot1q_vlan):
                result.warnings.append(
                    f"vlan_rename: sub-interface {iface.name!r} keeps its name "
                    f"though its VLAN is renumbered {old_tag}->{iface.dot1q_vlan}: "
                    f"the name was not made of its tag, and an entry of the "
                    f"port map that gave it stands before the VLAN map"
                )
            continue
        vlan_id = its_vlan(iface)
        if vlan_id is None:
            continue
        by_new_id.setdefault(
            ("", renames.get(vlan_id, vlan_id), None), [],
        ).append((vlan_id, iface))

    moves: dict[str, str] = {}
    ids: dict[str, tuple[int, int]] = {}
    joined: list[tuple[int, int, CanonicalInterface, CanonicalInterface]] = []
    apart: dict[str, tuple[int, int, CanonicalInterface]] = {}
    for (port, new_id, _), group in by_new_id.items():
        if all(old_id == new_id for old_id, _ in group):
            continue
        # The interface of the VLAN the others are merged into, or the
        # first where that VLAN had none.
        kept_id, kept = next((pair for pair in group if pair[0] == new_id), group[0])
        for old_id, iface in group:
            if old_id != kept_id:
                if iface.vrf != kept.vrf:
                    # Merged, its networks would be in another routing
                    # table than the source has them in.
                    apart[iface.name] = (old_id, new_id, kept)
                else:
                    joined.append((old_id, new_id, kept, iface))
                continue
            # Two interfaces of ONE VLAN are the config's own, and stay.
            if port:
                name = f"{port}.{new_id}" if named_by_tag else iface.name
            else:
                iface._of_vlan = new_id
                called = _called_as(iface, group, unnamed)
                name = _name_of_its_vlan(called, old_id, new_id, interface_name)
            if name != iface.name:
                moves[iface.name] = name
                ids[iface.name] = (old_id, new_id)
    _leave_out(intent, apart, moves, result)
    absorbed = {id(iface) for _, _, _, iface in joined}
    # One made for a target with no name for it, that got no other's: its
    # addresses are on the VLAN's record, as they were.
    absorbed.update(
        id(iface) for iface in intent.interfaces
        if id(iface) in unnamed and iface.name not in moves
    )
    intent.interfaces = [i for i in intent.interfaces if id(i) not in absorbed]
    units = {i.name for i in intent.interfaces if i.dot1q_vlan is not None}
    _give_way(moves, {iface.name for iface in intent.interfaces}, units, result)
    result.warnings.extend(
        f"vlan_rename: {_kind(old_name, units)} renamed {old_name!r}->{name!r} to "
        f"track the VLAN {ids[old_name][0]}->{ids[old_name][1]} rename"
        for old_name, name in moves.items() if ids[old_name][0] != ids[old_name][1]
    )
    off: dict[int, set[tuple[str, int]]] = {}
    for old_id, new_id, kept, iface in joined:
        name = moves.get(kept.name, kept.name)
        left, lost, not_taken = _merge_interface(kept, iface)
        if lost:
            result.lost_in_merge.append(row_that_holds_the_job(
                f"vlan {old_id}->{new_id}: {iface.name} is merged into {name}, "
                f"and this is lost: {'; '.join(lost)}"
            ))
        if not_taken and iface.dot1q_vlan is None:
            off.setdefault(new_id, set()).update(not_taken)
        what = "SVI" if iface.dot1q_vlan is None else "sub-interface"
        result.warnings.append(
            f"vlan_rename: {what} {iface.name!r} merged into "
            + (f"existing {name!r}" if name != iface.name else f"that of VLAN {new_id}")
            + f" (VLAN {old_id}->{new_id} rename)"
            + (f"; not carried over from it: {', '.join(left)}" if left else "")
        )
        moves[iface.name] = name
    _take_off_the_vlans(intent, off)
    result.interfaces.update(moves)
    if moves:
        rewrite_port_names(
            intent, lambda name: moves.get(name, name), units=False, merged=moves,
        )


def _drop_their_interfaces(
    intent: CanonicalIntent,
    drops: set[int],
    old_tags: dict[int, int],
    result: VlanRenameResult,
) -> None:
    """Take out of *intent* the interface of each VLAN of *drops*, and
    each sub-interface with its tag, with what refers to them (in place).
    The output cannot show what is not in it, so what each had is said.

    Args:
        intent: The tree.
        drops: The ids of the VLANs dropped.
        old_tags: As :func:`_move_their_interfaces`: a sub-interface the
            same map moves ONTO a dropped VLAN's id is not that VLAN's.
        result: Gets the warnings, :attr:`VlanRenameResult.gone`,
            :attr:`VlanRenameResult.interfaces` and
            :attr:`VlanRenameResult.taken`.
    """
    if not drops:
        return
    out: list[CanonicalInterface] = []
    for iface in intent.interfaces:
        tagged = iface.dot1q_vlan is not None
        vlan_id = old_tags.get(id(iface), iface.dot1q_vlan) if tagged else its_vlan(iface)
        if vlan_id not in drops:
            continue
        out.append(iface)
        result.gone[iface.name] = vlan_id
        result.warnings.append(_went_with_its_vlan(iface, vlan_id))
        if iface.dot1q_native:
            result.warnings.append(
                f"vlan_rename: {iface.name!r} had the UNTAGGED traffic of its "
                f"port, as VLAN {vlan_id}: no interface of the output has it now"
            )
    if not out:
        return
    _strip_dropped_ports(intent, set(result.gone), result.taken)
    result.interfaces.update(dict.fromkeys(result.gone))
    _say_what_is_not_reached(intent, out, "an interface that went with its VLAN", result)


def _went_with_its_vlan(iface: CanonicalInterface, vlan_id: int) -> str:
    """The warning for *iface*, which went with VLAN *vlan_id*."""
    had = _what_it_had(iface)
    return (
        f"vlan_rename: {'sub-interface' if iface.dot1q_vlan is not None else 'SVI interface'} "
        f"{iface.name!r}{f' of VRF {iface.vrf}' if iface.vrf else ''} removed "
        f"because VLAN {vlan_id} was dropped"
        + (f", and with it {the_first(had)}" if had else "")
    )


def _what_it_had(iface: CanonicalInterface) -> list[str]:
    """What the hosts of a network reach *iface* by, each in words."""
    had = []
    for address in (*iface.ipv4_addresses, *iface.ipv6_addresses):
        had.append(f"{address.ip}/{address.prefix_length}")
        if address.virtual_gateway_address:
            had.append(f"virtual gateway {address.virtual_gateway_address}")
    if iface.dhcp_client:
        had.append("its address from DHCP")
    if iface.dhcp_client_v6:
        had.append("the IPv6 address it asks for")
    had.extend(
        f"{group.mode.upper()} group {group.group_id}"
        + (f" ({', '.join(virtual)})" if (virtual := [
            *group.virtual_ips, *group.virtual_ipv6s,
        ][:NAMED_BEFORE_A_COUNT]) else "")
        for group in iface.vrrp_groups
    )
    return had


def _called_as(
    kept: CanonicalInterface,
    group: Sequence[tuple[int, CanonicalInterface]],
    unnamed: Collection[int],
) -> str:
    """The name *kept* has: its own, or, where it is *unnamed*, that of
    the first interface of *group* that is merged into it and has one."""
    if id(kept) not in unnamed:
        return kept.name
    return next(
        (i.name for _, i in group if id(i) not in unnamed and i.vrf == kept.vrf), kept.name,
    )


def _port_it_is_on(iface: CanonicalInterface) -> str:
    """The port the sub-interface *iface* is on: the one the config
    states, or the one its name says; ``""`` where nothing does."""
    split = split_unit(iface.name)
    return iface.vlan_parent or (split[0] if split is not None else "")


def _port_it_is_a_tag_of(name: str, tag: int) -> str:
    """The port of *name* where *name* is ``<port>.<tag>``; else ``""``."""
    split = split_unit(name)
    return split[0] if split is not None and split[1] == str(tag) else ""


def _kind(name: str, units: set[str]) -> str:
    """What a warning calls the interface *name*; *units* are the names
    of the sub-interfaces."""
    return "sub-interface" if name in units else "SVI interface"


def _leave_out(
    intent: CanonicalIntent,
    apart: dict[str, tuple[int, int, CanonicalInterface]],
    moves: dict[str, str],
    result: VlanRenameResult,
) -> None:
    """Take out of *intent* each interface of *apart* (in place): the map
    made its VLAN one with that of an interface in another routing table.
    Merged, the networks of one would be in the other's table, which the
    source keeps apart; and a VLAN has one interface, as a port carries a
    tag once, so the target has one of the two.

    Args:
        intent: The tree.
        apart: Its name to the VLAN it had, the one the map gives it, and
            the interface that has that VLAN in the output.
        moves: The names given so far, for the words.
        result: Gets the rows and what went with each.
    """
    if not apart:
        return
    out = [i for i in intent.interfaces if i.name in apart]
    off: dict[int, set[tuple[str, int]]] = {}
    for iface in out:
        old_id, new_id, kept = apart[iface.name]
        table, stays = _table(iface.vrf), moves.get(kept.name, kept.name)
        if iface.dot1q_vlan is None:
            off.setdefault(new_id, set()).update(_held(iface))
            row = (
                f"vlan {old_id}->{new_id}: {iface.name} ({table}) is left out with "
                f"its addresses -- VLAN {new_id} has one interface, {stays} "
                f"({_table(kept.vrf)}), and the two are in different routing tables; "
                f"the ports of VLAN {old_id} are in VLAN {new_id} now, and the "
                f"gateway they had in {table} is gone"
            )
        else:
            row = (
                f"vlan {old_id}->{new_id}: sub-interface {iface.name} ({table}) "
                f"is left out with its addresses -- {stays} "
                f"({_table(kept.vrf)}) has VLAN {new_id} on that port, where a VLAN is "
                f"one interface, and the two are in different routing tables"
            )
        result.left_out.append(row_that_holds_the_job(row))
        result.interfaces[iface.name] = None
    _strip_dropped_ports(intent, set(apart), result.taken_with_left_out)
    _take_off_the_vlans(intent, off)
    _say_what_is_not_reached(intent, out, "an interface left out", result)


def _say_what_is_not_reached(
    intent: CanonicalIntent,
    out: list[CanonicalInterface],
    went: str,
    result: VlanRenameResult,
) -> None:
    """Warn of the static routes whose next hop was on a network of *out*
    (:func:`_next_hops_not_reached`); *went* is what the line calls one."""
    unreached = _next_hops_not_reached(intent, out)
    if unreached:
        result.warnings.append(
            f"vlan_rename: {len(unreached)} static route(s) are not removed, though "
            f"their next hop was on the network of {went} and no other "
            f"interface is on it: {the_first(unreached)}"
        )


def _held(iface: CanonicalInterface) -> set[tuple[str, int]]:
    """The IPv4 addresses of *iface*, each with its prefix length."""
    return {(a.ip, a.prefix_length) for a in iface.ipv4_addresses}


def _take_off_the_vlans(
    intent: CanonicalIntent, off: dict[int, set[tuple[str, int]]],
) -> None:
    """Take addresses off the records of VLANs (in place): *off* has
    them by the id of the VLAN.

    A VLAN holds the addresses of its interface as well, and the records
    of two VLANs made one hold those of both.  A target writes a VLAN's
    address from there where it states one in the VLAN (AOS-S), so an
    address left out with its interface would be in the output after all.
    One that another interface of the VLAN has stays: two routing tables
    can use one address."""
    if not off:
        return
    has: dict[int, set[tuple[str, int]]] = {}
    for iface in intent.interfaces:
        vlan_id = its_vlan(iface)
        if vlan_id in off:
            has.setdefault(vlan_id, set()).update(_held(iface))
    for vlan in intent.vlans:
        gone = off.get(vlan.id, set()) - has.get(vlan.id, set())
        if not gone:
            continue
        left = [a for a in vlan.ipv4_addresses if (a.ip, a.prefix_length) not in gone]
        if left and all(a.is_secondary for a in left):
            left[0].is_secondary = False
        vlan.ipv4_addresses = left


def _next_hops_not_reached(
    intent: CanonicalIntent, out: list[CanonicalInterface],
) -> list[str]:
    """Each static route of *intent* that names a next hop and no
    interface, where the next hop was on a network of an interface of
    *out*, which is no longer in the tree, and is on none of an interface
    that is, in the route's own routing table: in words.

    The route may still be good -- a next hop can be reached through
    another route -- so it stays, and is said."""
    were, are = _networks(out), _networks(intent.interfaces)
    unreached = []
    for route in intent.static_routes:
        if route.interface or not route.gateway:
            continue
        try:
            hop = ipaddress.ip_address(route.gateway)
        except ValueError:
            continue
        if _is_on(hop, were.get(route.vrf)) and not _is_on(hop, are.get(route.vrf)):
            unreached.append(f"{route.destination} ({_table(route.vrf)}, next hop {route.gateway})")
    return unreached


#: The networks of a routing table: the prefix lengths in it by IP
#: version, and each network by its version, prefix length and number.
_Networks = tuple[dict[int, set[int]], set[tuple[int, int, int]]]


def _networks(interfaces: list[CanonicalInterface]) -> dict[str, _Networks]:
    """The networks the addresses of *interfaces* are on, by VRF: made to
    be asked by prefix length, of which there are few, and not network by
    network."""
    found: dict[str, _Networks] = {}
    for iface in interfaces:
        for address in (*iface.ipv4_addresses, *iface.ipv6_addresses):
            try:
                ip = ipaddress.ip_address(address.ip)
            except ValueError:
                continue
            length = address.prefix_length
            if not 0 <= length <= ip.max_prefixlen:
                continue
            lengths, numbers = found.setdefault(iface.vrf, ({}, set()))
            lengths.setdefault(ip.version, set()).add(length)
            numbers.add((ip.version, length, int(ip) >> (ip.max_prefixlen - length)))
    return found


def _is_on(
    hop: ipaddress.IPv4Address | ipaddress.IPv6Address, networks: _Networks | None,
) -> bool:
    """Whether *hop* is on one of *networks*."""
    if networks is None:
        return False
    lengths, numbers = networks
    return any(
        (hop.version, length, int(hop) >> (hop.max_prefixlen - length)) in numbers
        for length in lengths.get(hop.version, ())
    )


def _table(vrf: str) -> str:
    """The routing table of an interface, in words."""
    return f"VRF {vrf}" if vrf else "the global table"


def _name_of_its_vlan(
    name: str, old_id: int, new_id: int, interface_name: Callable[[int], str] | None,
) -> str:
    """*name*, the interface of VLAN *old_id*, for that VLAN renumbered
    *new_id*: the target's own name for it where *name* is that, any
    spelling of ``Vlan<N>`` with the new id in it (``vlan.<N>`` of the
    older Junos grammar too), and otherwise *name*, which says no VLAN."""
    if interface_name is not None and name and name == interface_name(old_id):
        return interface_name(new_id)
    if vlan_of_interface(name) == old_id or name == f"vlan.{old_id}":
        return f"{name.rstrip('0123456789')}{new_id}"
    return name


def _give_way(
    moves: dict[str, str], names: set[str], units: set[str], result: VlanRenameResult,
) -> None:
    """Take out of *moves* each rename whose new name is another
    interface's (in place), with a warning.

    A name says a VLAN only where the platform makes it (EOS
    ``Vlan30``).  On RouterOS ``vlan30`` can be the interface of VLAN 40,
    and the interface of VLAN 10, renumbered 30, then keeps its own
    name; the one that was to have THAT name keeps its own in turn.
    *units* are the names of the sub-interfaces, for the words."""
    wants = {new: old for old, new in moves.items()}
    standing = [name for name in names if name in wants and name not in moves]
    while standing:
        name = standing.pop()
        old = wants.pop(name, None)
        if old is None:
            continue
        del moves[old]
        result.warnings.append(
            f"vlan_rename: {_kind(old, units)} {old!r} keeps its name, since "
            f"another interface is called {name!r}"
        )
        standing.append(old)


#: What an interface of a VLAN states beside its addresses, its VRRP
#: groups and whether it is up, with the words for one that is merged
#: into an interface that does not state the same.
_SAID_WHEN_LEFT = (
    ("description", "the description"),
    ("mtu", "MTU {}"),
    ("ip_mtu", "IP MTU {}"),
    ("ipv6_mtu", "IPv6 MTU {}"),
    ("vlan_parent", "its port {}"),
)


def _merge_interface(
    dest: CanonicalInterface, src: CanonicalInterface,
) -> tuple[list[str], list[str], set[tuple[str, int]]]:
    """Merge *src* into *dest*, two interfaces of one VLAN in one routing
    table (in place): the addresses *dest* does not have, each IPv4 one a
    secondary address beside one of *dest*'s own, and the VRRP groups
    whose number *dest* does not use.  *dest*'s other settings stand.

    An interface has its IPv4 address from DHCP or states it, so of one
    that asks and one that states, *dest* keeps its own way.

    Returns:
        What *src* states that *dest* does not have now, in words; of it,
        what holds the job, since the hosts of the VLAN lose the address
        they use, or an address goes in or out of service; and the IPv4
        addresses of *src* that *dest* did not take.
    """
    left: list[str] = []
    lost: list[str] = []
    not_taken: set[tuple[str, int]] = set()
    if src.dhcp_client and not dest.dhcp_client:
        if dest.ipv4_addresses:
            lost.append("its address from DHCP")
        else:
            dest.dhcp_client = True
    elif dest.dhcp_client and not src.dhcp_client and src.ipv4_addresses:
        lost.append("its IPv4 addresses, since the other has its address from DHCP")
        not_taken = _held(src)
    if not not_taken:
        dest.ipv4_addresses = _one_primary(dest.ipv4_addresses, src.ipv4_addresses)
    held = {(a.ip, a.prefix_length) for a in dest.ipv6_addresses}
    dest.ipv6_addresses.extend(
        a for a in src.ipv6_addresses if (a.ip, a.prefix_length) not in held
    )
    if not dest.dhcp_client_v6:
        dest.dhcp_client_v6 = src.dhcp_client_v6
    elif src.dhcp_client_v6 not in ("", dest.dhcp_client_v6):
        lost.append("the way it has its IPv6 address")
    if src.dot1q_native != dest.dot1q_native:
        lost.append(
            "that it has the untagged frames of its port" if src.dot1q_native
            else "that its frames are tagged"
        )
    if not dest.description:
        dest.description = src.description
    for field, words in _SAID_WHEN_LEFT:
        value = getattr(src, field)
        if value not in (None, "", False, getattr(dest, field)):
            left.append(words.format(value))
    if src.enabled != dest.enabled:
        # With no address of its own, nothing of it was in service.
        in_use = src.dhcp_client or src.dhcp_client_v6 or src.ipv4_addresses or src.ipv6_addresses
        (lost if in_use else left).append(
            "that it is up" if src.enabled else "that it is shut down"
        )
    used = {group.group_id for group in dest.vrrp_groups}
    for group in src.vrrp_groups:
        if group.group_id in used:
            lost.append(f"{group.mode.upper()} group {group.group_id}")
        else:
            dest.vrrp_groups.append(group)
    return [*left, *lost], lost, not_taken


def build_vlan_rename_transform(
    rename_map: dict[int, int | None] | None = None,
    *,
    interface_name: Callable[[int], str] | None = None,
    named_by_tag: bool = False,
) -> tuple[Callable[[CanonicalIntent], CanonicalIntent], VlanRenameResult]:
    """Return a pipeline-compatible transform + a result accumulator.

    Pattern mirrors :func:`build_port_rename_transform`.  The pipeline
    applies the transform to the parsed canonical tree; the returned
    ``VlanRenameResult`` is populated as a side-effect and can be
    attached to the :class:`MigrationJob` after the pipeline run.

    Args:
        rename_map: As accepted by :func:`translate_vlan_ids`.
        interface_name: As accepted by :func:`translate_vlan_ids`.
        named_by_tag: As accepted by :func:`translate_vlan_ids`.

    Returns:
        Tuple of ``(transform_fn, result)``.  The transform returns
        the same ``intent`` it was given (mutation is in-place); the
        result fills with per-VLAN outcomes as the transform runs.
    """
    result = VlanRenameResult()

    def _transform(intent: CanonicalIntent) -> CanonicalIntent:
        outcome = translate_vlan_ids(
            intent, rename_map=rename_map, interface_name=interface_name,
            named_by_tag=named_by_tag,
        )
        # Copy outcome fields into the shared result so the caller can
        # inspect them after the pipeline completes.  Transforms are
        # supposed to return the (possibly mutated) tree; the result
        # is side-channel state.
        result.applied.update(outcome.applied)
        result.dropped.extend(outcome.dropped)
        result.warnings.extend(outcome.warnings)
        result.interfaces.update(outcome.interfaces)
        result.gone.update(outcome.gone)
        result.taken.add(outcome.taken)
        result.left_out.extend(outcome.left_out)
        result.taken_with_left_out.add(outcome.taken_with_left_out)
        result.lost_in_merge.extend(outcome.lost_in_merge)
        return intent

    return _transform, result
