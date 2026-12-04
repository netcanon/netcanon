"""
Canonical SNMP community-name rename orchestrator.

Fourth per-pane override category after port_names.py (physical +
logical interface naming), vlan_names.py (VLAN-ID rewrite), and
local_user_names.py (user-name rewrite).  Where the first three
operate on LIST-like canonical surfaces (``interfaces``, ``vlans``,
``local_users``), the SNMP canonical surface is narrower —
:class:`CanonicalIntent.snmp` is a single :class:`CanonicalSNMP`
object, not a list.  The rename operation touches ONLY the string
of each of its ``communities``; what a community allows stays.

Why community-only:

  * **Community rename is the dominant operator use case.**  Every
    migration ticket I've seen touches the community string
    (``public`` on old device → ``monitoring-ro`` on new device
    matching monitoring-platform convention).
  * **Location / contact are metadata, not identities.**  Operators
    edit sysLocation and sysContact per-device in their CMDB; the
    migration tool keeping them unchanged is correct.
  * **Trap-host rename is a list-surface problem** (N trap hosts).
    Deferred to a follow-up commit — the orchestrator API + pane UI
    can grow a parallel ``trap_host_rename_map`` field in the same
    shape as the local-user rename map.  A host's own community is
    the community's string, and moves with a community rename.

Rename-map shape (``dict[str, str | None]``):

  * ``{src: tgt}`` where ``tgt`` is a non-empty str → rewrite the
    community whose string is ``src`` to ``tgt``.
  * ``{src: None}`` → leave the community whose string is ``src`` out.
  * key NOT in map → community passes through unchanged.
  * map is empty / None → no-op.

The dict shape keeps symmetry with the other three orchestrators:
the pipeline param is always ``dict[T, T | None] | None``, the
None-vs-empty-dict sentinel semantics are universal, and the UI
sends a ``dict[str, str]`` over the wire identically per pane.

Intentionally NOT in scope for this orchestrator:

  * **SNMPv3 users.**  CanonicalSNMP does not model v3's
    user-based security (securityName / auth protocol / priv
    protocol / engineId).  Adding v3 support is a canonical-schema
    change; see ``docs/adding-a-canonical-field.md`` for the
    worked-example procedure.  Today's community rename only
    affects SNMPv1/v2c sysNAME (the community string).
  * **Trap hosts.**  See above.
  * **Location / contact.**  See above.

Collisions:

  * An entry that would give two communities one string is not
    applied, and a warning says so: the two may differ in what they
    allow.  Entries whose source matches no community produce
    warnings (same policy as local-user rename when the source name
    doesn't exist in the tree).
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from .intent import CanonicalIntent, CanonicalSNMP

logger = logging.getLogger(__name__)


class SnmpRenameResult(BaseModel):
    """Outcome of :func:`translate_snmp_community`.

    Mirrors :class:`PortRenameResult` / :class:`VlanRenameResult` /
    :class:`LocalUserRenameResult` — exposed so the UI can show
    exactly what changed, what was cleared, and which override
    entries produced warnings.

    ``applied`` holds one entry per community that was rewritten.
    """

    applied: dict[str, str] = Field(default_factory=dict)
    """Map of source_community → target_community for the rewrite
    that happened.  Empty when no rename engaged or when the rename
    was a clear (no-op plus drop, not rename)."""

    dropped: list[str] = Field(default_factory=list)
    """Source community names the operator explicitly cleared (map
    value was ``None``), in the tree's order."""

    warnings: list[str] = Field(default_factory=list)
    """Per-entry advisories — typically "source community name X
    does not match the parsed config (current is Y)" when an
    operator's override map doesn't agree with the tree they
    intended to override."""


def translate_snmp_community(
    intent: CanonicalIntent,
    rename_map: dict[str, str | None] | None = None,
) -> SnmpRenameResult:
    """Apply *rename_map* to each of ``intent.snmp.communities``
    in-place and return a summary.

    Every entry is applied at once, so that two communities can trade
    names.  An entry that would give two communities one string is not
    applied: the two may differ in what they allow, and on most targets
    the second line would change the first.

    Edge cases:

    * ``intent.snmp is None`` — source config had no SNMP block.
      No-op; empty result returned.  An over-eager operator rename
      map produces a warning so the UI can surface "your rename
      applied to a field the source didn't define".
    * An entry whose source names no community of the tree — the
      rename is a no-op for it, and a warning says so.
    * A trap host that names a community of its own goes with it: a
      rename moves the host's string too.  A community dropped while
      trap hosts are sent it (the first is sent to every host that
      names none) — those hosts now go with the first community left,
      and a warning says so.

    Args:
        intent: Canonical tree to mutate in-place.
        rename_map: ``{source_community: target_community | None}``.
            Empty dict / None → no-op.  Value of None leaves that
            community out.

    Returns:
        :class:`SnmpRenameResult` summarising the change.
    """
    from .intent import CanonicalIntent  # isinstance guard

    # Entry log — uniform across all four per-pane orchestrators.
    communities = []
    if isinstance(intent, CanonicalIntent) and intent.snmp is not None:
        communities = intent.snmp.communities
    # A community is a shared secret — log only how many there are,
    # never a value (CodeQL py/clear-text-logging-sensitive-data),
    # matching the count-only convention of the sibling orchestrators.
    logger.debug(
        "translate_snmp_community: entry rename_map=%s communities=%d",
        "None" if rename_map is None
        else f"{len(rename_map)}-entry dict",
        len(communities),
    )

    result = SnmpRenameResult()

    # Defensive no-op when called against a non-canonical tree
    # (mock adapters produce plain dicts for testing) — mirrors
    # the guard pattern used by the three sibling orchestrators.
    if not isinstance(intent, CanonicalIntent):
        return result

    if not rename_map:
        return result

    # Normalise + validate the map.  Invalid entries produce
    # warnings and are discarded before any tree mutation.
    valid_map: dict[str, str | None] = {}
    for src, tgt in rename_map.items():
        if not isinstance(src, str) or not src.strip():
            result.warnings.append(
                f"snmp_community_rename: source name {src!r} is "
                f"empty or not a string"
            )
            continue
        if tgt is None:
            valid_map[src] = None
            continue
        if not isinstance(tgt, str) or not tgt.strip():
            result.warnings.append(
                f"snmp_community_rename: target name {tgt!r} for "
                f"source {src!r} is empty or not a string"
            )
            continue
        valid_map[src] = tgt

    if not valid_map:
        return result

    # Source tree has no SNMP block at all — nothing to rename.
    if intent.snmp is None:
        result.warnings.append(
            "snmp_community_rename: source config has no SNMP block; "
            "override is a no-op"
        )
        return result

    present = {c.community for c in communities}
    active: dict[str, str | None] = {}
    for src, tgt in valid_map.items():
        if src not in present:
            # Do NOT interpolate a parsed community value: these warnings
            # surface to the operator (SnmpRenameResult.warnings) and land
            # in logs — a community is a shared secret.  Name the source
            # key (operator-supplied) only.
            result.warnings.append(
                f"snmp_community_rename: source name {src!r} does not "
                f"match a parsed community — rewrite skipped"
            )
            continue
        active[src] = tgt

    # An entry that gives two communities one string is set aside.  Set
    # aside, it gives its community back its own string, which another
    # entry may move a community onto: that entry is set aside in turn.
    # Each string of the outcome is counted once and each entry is set
    # aside at most once, so a config of many communities and a map of
    # many entries cost one pass each, never one for each pair (the
    # communities are config text nobody vouches for).
    counts: Counter[str] = Counter()
    for c in communities:
        name = active.get(c.community, c.community)
        if name is not None:
            counts[name] += 1
    onto: dict[str, list[str]] = {}
    for src, tgt in active.items():
        if tgt is not None and tgt != src:
            onto.setdefault(tgt, []).append(src)
    taken_twice = [name for name in onto if counts[name] > 1]
    while taken_twice:
        name = taken_twice.pop()
        for src in onto.pop(name, ()):
            result.warnings.append(
                f"snmp_community_rename: {src!r} → {name!r} would "
                f"give two communities one string — rewrite skipped"
            )
            del active[src]
            counts[name] -= 1
            counts[src] += 1
            if counts[src] > 1 and src in onto:
                taken_twice.append(src)

    if not active:
        return result

    first = communities[0].community if communities else None
    renamed = []
    for c in communities:
        if c.community not in active:
            renamed.append(c)
            continue
        tgt = active[c.community]
        if tgt is None:
            result.dropped.append(c.community)
            continue
        result.applied[c.community] = tgt
        renamed.append(c.model_copy(update={"community": tgt}))
    intent.snmp.communities = renamed
    if _move_the_trap_hosts(intent.snmp, active, first) and renamed:
        result.warnings.append(
            "snmp_community_rename: a community dropped was one the "
            "trap hosts are sent their traps with; they are now sent them "
            "with the first community left"
        )

    logger.debug(
        "translate_snmp_community: exit applied=%d dropped=%d "
        "warnings=%d",
        len(result.applied),
        len(result.dropped),
        len(result.warnings),
    )
    return result


def _move_the_trap_hosts(
    snmp: CanonicalSNMP, active: dict[str, str | None], first: str | None,
) -> bool:
    """Move each trap host with the community it names, in place.

    A trap host that names a community of its own names it by its
    string: a rename moves it with the community, and a host whose
    community was left out names none, and is sent the first that is
    left, as a host that names none is.  A community the device does
    not have (one a host is only sent) is no entry's to rename.

    Args:
        snmp: The tree's SNMP block, its communities already renamed.
        active: The entries applied, ``{source: target | None}``.
        first: The string of the first community before the rename, or
            ``None`` where there was none.

    Returns:
        Whether a host is now sent another community than it was: its
        own was left out, or the first was and a host names none.
    """
    moved = False
    for host in snmp.trap_hosts:
        if host.community in active:
            target = active[host.community]
            if target is None:
                host.community = ""
                moved = True
            else:
                host.community = target
    first_dropped = first is not None and active.get(first, first) is None
    # A host sent SNMPv3 notifications as a user names no community and
    # is sent none, so the first going does not move it.
    return moved or (
        first_dropped and any(
            not host.community and not host.v3_user
            for host in snmp.trap_hosts
        )
    )


def build_snmp_community_rename_transform(
    rename_map: dict[str, str | None] | None = None,
) -> tuple[
    Callable[[CanonicalIntent], CanonicalIntent],
    SnmpRenameResult,
]:
    """Return a pipeline-compatible transform + a result accumulator.

    Pattern mirrors :func:`build_port_rename_transform` /
    :func:`build_vlan_rename_transform` /
    :func:`build_local_user_rename_transform`.  The pipeline applies
    the transform to the parsed canonical tree; the returned
    :class:`SnmpRenameResult` is populated as a side-effect and
    attached to the :class:`MigrationJob` after the pipeline run.

    Args:
        rename_map: As accepted by :func:`translate_snmp_community`.

    Returns:
        Tuple of ``(transform_fn, result)``.  The transform returns
        the same ``intent`` it was given (mutation is in-place).
    """
    result = SnmpRenameResult()

    def _transform(intent: CanonicalIntent) -> CanonicalIntent:
        outcome = translate_snmp_community(
            intent, rename_map=rename_map,
        )
        result.applied.update(outcome.applied)
        result.dropped.extend(outcome.dropped)
        result.warnings.extend(outcome.warnings)
        return intent

    return _transform, result
