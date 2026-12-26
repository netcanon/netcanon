"""
Pydantic models for the translator / migration engine.

Types used by the adapter contract, capability matrix, validation
report, and the ``MigrationJob`` lifecycle.  No I/O.  (The
originally-planned libyang schema layer was not adopted — the canonical
tree is the Pydantic model in
``netcanon/migration/canonical/intent.py``.)

All severity fields use the same three-step convention introduced by
``CompatibilityReport`` in ``netcanon.models.diff``:

    ok    — safe to proceed, no user action needed
    warn  — proceed with awareness (lossy or partial)
    block — the strongest signal.  In the migration pipeline the render
            still runs and the job is flagged ``partial``: the target
            can't faithfully consume the tree, so the unsupported paths
            are simply absent from the rendered output.  ``block`` does
            not abort the run, and nothing "clears" it — the ``partial``
            status plus the ``ValidationReport`` are the honest record of
            what was dropped, which the caller reviews before deploying.
            (``force`` is unrelated: it only skips the separate
            cross-device-class guard.)
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, PrivateAttr, field_validator

from .port_inventory import DeploymentSpec, MappingPlan
from .validators import is_server_host

#: The most entries a server rename map (NTP, DNS, syslog, RADIUS) may hold.  A
#: config states a handful of servers; the bound keeps the request
#: and the job's echo of it small whatever a client sends.
SERVER_RENAME_MAP_MAX = 256

# ---------------------------------------------------------------------------
# DeviceClass — coarse category of the target network function
# ---------------------------------------------------------------------------


class DeviceClass(str, Enum):
    """Coarse-grained device category an adapter targets.

    Used by ``check_class_compat`` to block obviously-nonsensical
    migrations (e.g. trying to render a Layer-2 switch config through
    a WAN router adapter).

    Taxonomy is deliberately flat — matrix-style "a device can fulfil
    multiple roles" captures the real world (L3 switches route AND
    switch; UTM appliances firewall AND do WAF).  Each adapter
    declares zero or more classes; compatibility is a non-empty
    intersection.  An adapter that declares no classes is "uncommitted"
    and the pipeline flags it as a ``warn`` rather than a block, so
    experimental adapters can be developed without immediately
    wiring up class declarations.

    Add new values sparingly; every value should represent a category
    where the *primary* feature surface is meaningfully different from
    every other category — not a vendor distinction.
    """

    #: L2 forwarding plane: VLANs, spanning-tree, MAC learning.
    #: Includes dumb switches and smart-but-L2-only devices.
    switch = "switch"

    #: L3 routing: OSPF, BGP, VRFs, MPLS, static routes.
    #: L3 switches declare BOTH ``switch`` and ``router``.
    router = "router"

    #: Stateful policy enforcement: rules, NAT, IPS/IDS.
    firewall = "firewall"

    #: Traffic distribution: F5, NetScaler, HAProxy appliances.
    load_balancer = "load_balancer"

    #: Wireless LAN controller (Aruba, Cisco WLC, Meraki MX).
    wireless_controller = "wireless_controller"

    #: Lightweight access points — usually controller-managed.
    access_point = "access_point"

    #: Web application firewall — distinct enough from a L3/4
    #: firewall that mapping between them is almost always lossy.
    waf = "waf"


# ---------------------------------------------------------------------------
# Capability-matrix leaf types
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Vendor declaration
# ---------------------------------------------------------------------------


class VendorInfo(BaseModel):
    """Declarative vendor identity loaded from YAML at startup.

    A vendor is NOT code — it's a small struct that groups codecs,
    provides UX labels, and carries defaults for device-class
    declarations.  Codecs link to their vendor via
    ``CapabilityMatrix.vendor_id``.

    Attributes:
        id: Unique identifier matching ``CapabilityMatrix.vendor_id``
            on each codec.  Stable across releases.  Lowercase,
            underscored (e.g. ``cisco_iosxe``).
        display_name: Human-readable label for the UI (e.g.
            ``"Cisco IOS-XE"``).
        device_classes: Default device classes for codecs that inherit
            from this vendor.  Individual codecs can override.
        default_timeout: SSH/transport timeout in seconds.
            Informational for Phase R7 (transports); carried here
            so vendor YAML is the single source of truth.
        notes: Free-text for the definitions page / tooltip.
    """

    id: str
    display_name: str
    device_classes: list[DeviceClass] = Field(default_factory=list)
    default_timeout: int = 30
    notes: str = ""


class LossyPath(BaseModel):
    """A YANG path the target adapter can partially represent.

    A lossy conversion is permitted but surfaces a warning in the
    ``ValidationReport`` so the caller can decide whether the fidelity
    loss is acceptable.

    Attributes:
        path: YANG xpath expression (adapter-scoped interpretation — see
            ``CapabilityMatrix.classify``).
        reason: Human-readable explanation of what's lost.
        severity: ``warn`` (default) surfaces a warning and the report
            stays ``warn``; ``error`` escalates the report to ``block``,
            which flags the rendered job ``partial``.  Neither aborts the
            render, and ``force`` does not downgrade a ``block`` — it only
            skips the cross-device-class guard.  A ``block`` is the honest
            "this render is partial" signal, not an error to suppress.
    """

    path: str
    reason: str
    severity: Literal["warn", "error"] = "warn"


class UnsupportedPath(BaseModel):
    """A YANG path the target adapter cannot emit at all.

    Presence of any unsupported path in a tree forces the
    ``ValidationReport`` severity to ``block``, which flags the rendered
    job ``partial``: the target adapter simply omits the path from its
    output (it has no way to emit it).  This is deliberate "declare what
    you drop" honesty — the ``partial`` status + report tell the caller
    exactly what was lost.  There is no auto-strip step (and ``force``
    does not apply — it only skips the cross-device-class guard); the
    caller reviews the report before deploying.
    """

    path: str
    reason: str | None = None


# ---------------------------------------------------------------------------
# CapabilityMatrix
# ---------------------------------------------------------------------------


class CapabilityMatrix(BaseModel):
    """Declarative statement of what an adapter can round-trip.

    Loaded at adapter registration time from the adapter's
    ``capabilities.yaml`` (Phase 1+) or hand-constructed in code
    (Phase 0).  The pipeline's validate stage walks a tree's xpaths
    and classifies each against this matrix.

    Attributes:
        adapter: Adapter name (matches ``CodecBase.name``).
        vendor_id: Vendor identifier (e.g. ``"cisco_iosxe"``,
            ``"opnsense"``) — links to vendor YAML loaded at startup.
            Empty for codecs that don't yet declare a vendor binding.
        version_range: PEP 440 / SemVer range this matrix applies to.
        device_classes: Device categories this codec targets.  Used
            for cross-class guard — see
            :func:`netcanon.services.migration_validate.check_class_compat`.
            Declaring zero classes means "uncommitted" and produces
            a warn-level banner rather than a block.
        supported: xpath patterns the adapter round-trips cleanly.
        lossy: xpath patterns that survive with known caveats.
        unsupported: xpath patterns the adapter cannot emit.

    See ``classify`` for the resolution rules when a path is present in
    more than one list (which would be a configuration bug — this code
    treats ``unsupported`` as the strictest rule and uses it to decide).
    """

    adapter: str  # codec name (kept as "adapter" in JSON for back-compat)
    vendor_id: str = ""  # e.g. "cisco_iosxe", "opnsense" — links to vendor YAML (R2)
    version_range: str = "*"
    #: Device categories this codec targets.  Used for cross-class
    #: guard — see ``netcanon.services.migration_validate.check_class_compat``.
    #: Declaring zero classes means "uncommitted" and produces a warn-
    #: level banner rather than a block.
    device_classes: list[DeviceClass] = Field(default_factory=list)
    supported: list[str] = Field(default_factory=list)
    lossy: list[LossyPath] = Field(default_factory=list)
    unsupported: list[UnsupportedPath] = Field(default_factory=list)

    def classify(
        self, xpath: str
    ) -> Literal["supported", "lossy", "unsupported"]:
        """Classify a single xpath against this matrix.

        Resolution order (strictest wins so contributors can't
        accidentally mark a dangerous path as supported):

            1. ``unsupported`` wins if the path is listed there.
            2. ``lossy`` wins next.
            3. ``supported`` — either explicit or implicit (any path
               not otherwise classified is assumed supported for
               adapters that choose to declare only the exceptions).

        Matching is exact string equality.  This is deliberate: the
        canonical-tree walker (``_walk_canonical`` in
        :mod:`netcanon.migration.codecs.cisco_iosxe_cli.codec`) and the
        per-codec matrices share one granular hyphenated xpath
        vocabulary, so an exact lookup reaches every declaration without
        glob/prefix machinery.  A declared path that no walker yields is
        simply unreachable by live validation — the registry-wide
        honesty parity test guards against that drift.  (An earlier
        docstring promised glob/prefix matching "in Phase 1"; it was
        never built and is not needed under the shared-vocabulary
        design — see the 2026-06 architecture review.)
        """
        for up in self.unsupported:
            if up.path == xpath:
                return "unsupported"
        for lp in self.lossy:
            if lp.path == xpath:
                return "lossy"
        # Explicit supported list OR implicit default.
        return "supported"


# ---------------------------------------------------------------------------
# Validation + diff report types
# ---------------------------------------------------------------------------


class XPathDelta(BaseModel):
    """A single semantic difference between two YANG trees.

    Phase 0 ships this shape but the tree-diff engine that populates
    it lands in Phase 1 alongside the first non-mock adapter.

    Attributes:
        xpath: The path that changed.
        kind: ``added`` — present in target, absent in source;
              ``removed`` — present in source, absent in target;
              ``changed`` — present in both but the value differs.
        severity: Informational by default; adapters may raise
            severity for risky structural changes like ACL reordering.
        detail: Free-text explanation.
    """

    xpath: str
    kind: Literal["added", "removed", "changed"]
    severity: Literal["info", "warn", "error"] = "info"
    detail: str | None = None


class ValidationReport(BaseModel):
    """Result of validating a source tree against a target's capabilities.

    Shape mirrors ``CompatibilityReport`` in ``netcanon.models.diff``
    (``compatible`` bool + ``severity`` + ``reasons``) so UI code can
    render both with the same banner component.

    Attributes:
        compatible: ``True`` iff ``severity != "block"``.
        severity: Aggregate severity across all classified xpaths.
        supported_paths: xpaths that round-trip cleanly.
        lossy_paths: xpaths that survive with warnings.
        unsupported_paths: xpaths the target cannot emit.
        reasons: High-level one-liners for the UI banner.
    """

    compatible: bool
    severity: Literal["ok", "warn", "block"]
    supported_paths: list[str] = Field(default_factory=list)
    lossy_paths: list[LossyPath] = Field(default_factory=list)
    unsupported_paths: list[UnsupportedPath] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Transforms + migration job lifecycle
# ---------------------------------------------------------------------------


class TransformSpec(BaseModel):
    """A single transform to run between parse and validate.

    Transforms are declarative — name + args — so they can serialise
    into a ``MigrationJob`` and be persisted alongside it.  The
    ``netcanon.migration.transforms`` registry resolves ``name`` to a
    callable at run time.

    Attributes:
        name: Registered transform name (e.g. ``rename_interfaces``).
        args: Keyword arguments passed to the transform.
    """

    name: str
    args: dict[str, Any] = Field(default_factory=dict)


class MigrationJobStatus(str, Enum):
    """Lifecycle states of a ``MigrationJob``.

    Stages map 1:1 onto the pipeline (see ``translator-plans.txt`` §7).
    Terminal states follow the same three-way convention adopted for
    ``BackupJob`` — ``completed`` / ``partial`` / ``failed``.  The
    ``awaiting_approval`` pause exists so a user can review the
    validation report + render output before deploy commits anything.
    """

    pending = "pending"
    parsing = "parsing"
    transforming = "transforming"
    validating = "validating"
    rendering = "rendering"
    diffing = "diffing"
    awaiting_approval = "awaiting_approval"
    snapshotting = "snapshotting"
    deploying = "deploying"
    completed = "completed"
    partial = "partial"
    failed = "failed"


class Refusal(BaseModel):
    """Why a job was refused: the config asks for more than the server's
    limits allow, the request ran out of time, or the server was busy
    with other requests for as long as this one may take
    (:mod:`netcanon.migration.limits`).

    The job is ``failed`` and its ``error`` says the same in words.  A
    client that has to tell "too large for this server" from "could
    not be read", or either from "busy: send it again", reads this,
    not the words.

    Attributes:
        limit: Which limit: ``vlan_ids``, ``memberships``, ``ports``,
            ``interfaces``, ``routes``, ``copies``, ``words``, ``text``,
            ``seconds``, or ``at_once`` -- the server works on a set
            number of requests at once, and this one did not get a
            turn inside the time it may take.  Nothing of its config
            was read; the same request can be sent again.
        what: That limit in words.
        asked: How many the config asked for when counting stopped;
            for ``seconds``, how long the request had run; for
            ``at_once``, how many requests were at work or waiting,
            this one among them.
        exact: Whether ``asked`` is the whole number.  ``False`` for a
            count made before the entries were: at least this many.
        cap: The limit.
        stage: ``parse`` or ``render``; ``""`` outside both.
        codec: The codec whose stage it was.
        profile: The name of the limits in force (``standard``, ...).
        how_to_raise: What allows more, for the reader of this job.
    """

    limit: Literal[
        "vlan_ids", "memberships", "ports", "interfaces", "routes", "copies",
        "words", "text", "seconds", "at_once",
    ]
    what: str
    asked: int | float
    exact: bool
    cap: int | float
    stage: Literal["parse", "render", ""] = ""
    codec: str = ""
    profile: str = ""
    how_to_raise: str = ""


class MigrationJob(BaseModel):
    """An in-progress or completed migration.

    Phase 0 exposes the shape but the orchestration that advances a
    job through its stages lands in Phase 2 alongside the API routes.
    For now jobs are transient objects produced by the pipeline
    service's ``run_plan`` helper.

    Attributes:
        id: UUID4 string, generated at creation.
        status: Current lifecycle state.
        source_codec: Name of the adapter used to parse input.
        target_codec: Name of the adapter used to render output.
        transforms: Ordered list of transforms applied between
            parse and validate.
        created_at: UTC time of creation.
        completed_at: UTC time of terminal state; ``None`` while running.
        validation: Populated after the validate stage completes.
        rendered: Populated after the render stage completes.
        error: Human-readable error summary on terminal-fail states.
        warnings: Non-fatal advisories from the pipeline.  Populated
            by ``run_plan_with_rename`` when the cross-vendor port-
            name translator leaves interfaces unmapped or surfaces
            complexity-cases (breakout / hw-aggregate / loopback-in-
            AOS-S-style scenarios).  Empty on a fully clean run.
        port_renames: Source→target port-name rewrites applied during
            :func:`run_plan_with_rename`.  Surfaced in the UI's
            "Interface translation" panel so operators can see exactly
            which names changed (and, in Tier 3, override them).
            Keys are source names; values are target names.
            Unchanged names are not included.
        port_drops: Source names the operator explicitly marked
            "don't render" via the Tier 3 rename modal.  Every
            reference to these names was stripped from the canonical
            tree before render; the rendered output does not contain
            the corresponding interface stanzas.  Populated by
            ``run_plan_with_rename`` from entries in
            :attr:`MigrationPlanRequest.port_rename_map` whose value
            was ``None``.
        vlan_renames: Source VLAN ID → target VLAN ID rewrites
            applied during :func:`run_plan_with_overrides` when the
            caller supplied a ``vlan_rename_map``.  Parallels
            :attr:`port_renames` for the VLAN-mapping per-pane
            override in the Tier-3 modal.  Keys and values are both
            integers 1-4094.  Unchanged VLAN IDs are not included —
            only actual rewrites.  Empty dict when the caller didn't
            pass a ``vlan_rename_map`` at all.
        vlan_drops: VLAN IDs the operator explicitly marked "don't
            render" via ``None`` values in the rename map.  The
            canonical tree had every reference to these IDs stripped
            before render — :class:`CanonicalVlan` entry removed,
            ``access_vlan`` detached, ``trunk_allowed_vlans``
            entries removed, ``trunk_native_vlan`` / ``voice_vlan``
            cleared on affected interfaces, and the VLAN's routed
            interface and each sub-interface with its tag removed
            with what names them.  A trunk left with no
            entry allows no VLAN and is rendered so, with a warning
            in :attr:`warnings`; a list of every id (every VLAN) is
            left as it is.
        source_vlans: Source-tree VLAN IDs captured post-parse, pre-
            transform.  Lets the Tier-3 rename modal's VLAN pane
            enumerate every VLAN the operator could rewrite or drop —
            without this field the UI has no way to surface VLANs
            that the operator hasn't already touched.  Populated by
            :func:`run_plan_with_overrides` via a capture transform
            that runs ahead of any user-supplied overrides; empty on
            legacy :func:`run_plan` calls that bypass the overrides
            engine.
        source_hostname: Canonical hostname captured post-parse.
            Feeds the Tier-3 rename modal's localStorage persistence
            key so a given (source_codec, target_codec, hostname)
            triple has its own override memory — moving between
            devices doesn't clobber saved overrides for the previous
            one.  Empty when the source config didn't declare a
            hostname.
        local_user_renames: Source→target local-user-name rewrites
            applied during :func:`run_plan_with_overrides` when the
            caller supplied a ``local_user_rename_map``.  Third per-
            pane category after ``port_renames`` + ``vlan_renames``.
            Keys are source usernames; values are target usernames.
            Unchanged names are not included — only actual rewrites.
        local_user_drops: Local-user names the operator explicitly
            marked "don't render" via ``None`` values in the rename
            map.  The :class:`CanonicalLocalUser` entry was removed
            from ``intent.local_users`` before render.
        source_local_users: Source-tree local-user names captured
            post-parse, pre-transform.  Lets the Tier-3 rename
            modal's local-users pane enumerate every user the
            operator could rename or drop — parallel to
            ``source_vlans`` for the VLAN pane.  Populated by
            :func:`run_plan_with_overrides` via the same capture
            transform.  Empty on legacy :func:`run_plan` calls.
        snmp_community_renames: Source→target SNMP community-name
            rewrites applied during :func:`run_plan_with_overrides`
            when the caller supplied a ``snmp_community_rename_map``.
            Fourth per-pane category after ``port_renames`` /
            ``vlan_renames`` / ``local_user_renames``.  One entry
            for each community rewritten.  Unchanged communities →
            empty dict.
            :class:`CanonicalSNMP` models v1/v2c only; SNMPv3 users
            are NOT in scope for this map (see
            :mod:`netcanon.migration.canonical.snmp_names`).
        snmp_community_drops: SNMP community names the operator
            explicitly left out via a ``None`` value in the rename
            map, one for each community left out.
        source_snmp_communities: Source-tree SNMP community strings
            captured post-parse, pre-transform, in the tree's order.
        source_snmp_community: The first of
            ``source_snmp_communities``, kept for clients that read
            one community: the one trap hosts are sent their traps
            with.  Captured post-parse, pre-transform.  Lets the Tier-3
            rename modal's SNMP pane show the current community
            value so the operator can rewrite knowingly.  Empty
            when the source config had no SNMP block or a bare
            SNMP block without a community configured.
        snmpv3_user_renames: Source→target SNMPv3 user-name rewrites
            applied during :func:`run_plan_with_overrides` when the
            caller supplied a ``snmpv3_user_rename_map``.  Fifth per-
            pane category after ``port_renames`` / ``vlan_renames`` /
            ``local_user_renames`` / ``snmp_community_renames``.
            Rename is by USM securityName identity — auth / priv
            keys + group / engine_id follow the renamed record.
            Keys are source usernames; values are target usernames.
            Unchanged names are not included.
        snmpv3_user_drops: SNMPv3 user names the operator explicitly
            marked "don't render" via ``None`` values in the rename
            map.  The corresponding :class:`CanonicalSNMPv3User`
            records were removed from ``intent.snmp.v3_users``
            before render.
        source_snmpv3_users: Source-tree SNMPv3 user names captured
            post-parse, pre-transform.  Lets the Tier-3 rename
            modal's SNMPv3 pane enumerate every v3 user the operator
            could rename or drop — parallel to
            ``source_local_users`` for the local-admin pane.
            Populated by :func:`run_plan_with_overrides` via the
            capture transform.  Empty list when source config had
            v1/v2c only.
        source_ports: Hardware port names the source config
            references, in first-seen order, captured post-parse
            and pre-transform -- whether or not a rename touched
            them (:attr:`port_renames` holds only names that
            changed).  See the field's own comment for what counts
            as a hardware port.
        source_other_names: Every other name the source config
            uses in a place the port translator rewrites, in
            first-seen order: a LAG, a VLAN interface, a loopback,
            a tunnel, and a reference that names no interface (a
            route to ``Null0``, a VTEP source address).  With
            ``source_ports`` it is the names the config uses where
            a port name goes.  A ``port_rename_map`` key outside
            both has an effect in two cases: a port the config
            names only through a sub-interface of it, whose entry
            moves or drops that unit; and, where the source
            platform's names have no letter case, another spelling
            of a name in the lists.  Lets the rename
            modal's ports pane draw a row for a name that no
            rename changed and no warning quotes -- which, between
            two configs of one codec, is all of them.  Populated
            by :func:`run_plan_with_overrides` via the capture
            transform.
        fused_ports: Names of the output that more than one source
            name ended on, each with those source names.  The job is
            ``partial`` while it is not empty.  With both devices
            declared, a name a paired hardware port ended on is in
            ``port_mapping_plan.fused`` instead; the rest are here.
        unresolved_ports: Names of the source config that were
            dropped from the output because the target has no name
            for them -- a hardware port, or a logical name such as a
            loopback or a tunnel -- or because another interface has
            the name there (a comment line of the output says what such
            a one held), and that no entry of
            ``port_rename_map`` names.  The job is ``partial`` while
            it is not empty.  With both devices declared, a name the
            pairing accounts for is in
            ``port_mapping_plan.unresolved_ports`` instead; the rest
            are here.
        untranslated_ports: Names of the source config that the port
            translator could not read as any kind of port and left
            under the name the source config has for them, that
            are a foreign name on the target, and that no entry of
            ``port_rename_map`` names.  Not a name the target itself
            writes for the same kind of thing (the ``Vlan20`` of an
            AOS-S VLAN's address, on EOS), and none between two
            codecs of one platform.  The job is ``partial`` while
            it is not empty.  With both devices declared, a name the
            pairing accounts for is said by the plan instead; the
            rest are here.
        untagged_units: Sub-interfaces of the source config that went
            with their port to another vendor with no 802.1Q tag --
            the tree held none for them -- and that no entry of
            ``port_rename_map`` names, each with the name it has in
            the output.  The job is ``partial`` while it is not
            empty.  With both devices declared, a unit the pairing
            accounts for is in ``port_mapping_plan.untagged_units``
            instead; the rest are here.
        unbound_ports: Hardware ports of the source config that the
            output, read back with the target's own parser, does not
            look up by the port's hardware, each with the name it has
            in the output.  Asked only of a target that finds a port
            by the name its device gave it (RouterOS), where no
            devices are declared; with both declared,
            ``port_mapping_plan.unbound_ports`` says it.  The job is
            ``partial`` while it is not empty.
        unshown_entries: Entries of ``port_rename_map`` the output,
            read back with the target's own parser, does not show:
            an interface an entry dropped is still there, or one it
            renamed is under another name or under two, each with
            what the output has instead.  The job is ``partial``
            while it is not empty.
        dropped_tier3_sections: Tier-3 stanza headers detected in
            the source bytes that the codec parser deliberately
            drops (firewall rules, NAT, QoS, route-maps, IPsec,
            etc.).  Surfaced from
            :attr:`CanonicalIntent.dropped_tier3_sections` post-
            parse so the migrate page can render a "Detected in
            source but not translated" banner.  Never read by any
            render-side code or transform.  A row that ends ``the job
            is partial for this`` names interfaces that the output
            does not hold, or whose addresses it does not hold, as
            the source has them, and makes the job ``partial``
            (``_tier3_detection.row_that_holds_the_job``); no other
            row does.  The pipeline adds such a row for each
            interface whose VLAN a VLAN map made one with that of an
            interface in another routing table, which is left out, and
            for each it merged into another that lost what its hosts
            use.
            A parser may also list a statement it read and left out
            on purpose (a Junos statement the source had
            deactivated, an IOS XR stanza held for an interface the
            router does not have, an IOS XR or EOS sub-interface that
            states no tag): a row that begins ``inactive: ``,
            ``delete: ``, ``preconfigure: `` or ``untagged: `` is one,
            and is not a section
            (``_tier3_detection.is_left_out_row``).  And a
            parser may add a section of its own: an ``interface
            range`` or ``interface breakout`` header in a text
            read as IOS-XE or IOS XR, an OPNsense DHCP pool left
            out because its zone has no device, an OPNsense VLAN
            kept with no device and so without its parent.
            See also ``scope_advisories``, which reports the TARGET
            platform rather than the source.
            Populated by every codec's ``parse()``; see
            :mod:`netcanon.migration._tier3_detection` for the per-
            vendor detectors.
    """

    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    status: MigrationJobStatus = MigrationJobStatus.pending
    source_codec: str
    target_codec: str
    transforms: list[TransformSpec] = Field(default_factory=list)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC)
    )
    completed_at: datetime | None = None
    validation: ValidationReport | None = None
    rendered: str | None = None
    error: str | None = None

    #: Set when the job was REFUSED: the config asks for more than this
    #: server's limits allow, or the request ran out of time.  ``status``
    #: is then ``failed`` and ``error`` begins ``refused:``.  ``None`` on
    #: every other job.
    refusal: Refusal | None = None

    #: Non-fatal advisories from the pipeline.  Populated by
    #: ``run_plan_with_rename`` when the cross-vendor port-name
    #: translator leaves interfaces unmapped or surfaces
    #: complexity-cases (breakout / hw-aggregate / loopback-in-
    #: AOS-S-style scenarios).  Empty on a fully clean run.
    warnings: list[str] = Field(default_factory=list)

    #: Source→target port-name rewrites applied during
    #: :func:`run_plan_with_rename`.  Surfaced in the UI's
    #: "Interface translation" panel so operators can see exactly
    #: which names changed (and, in Tier 3, override them).  Keys
    #: are source names; values are target names.  Unchanged names
    #: are not included.
    port_renames: dict[str, str] = Field(default_factory=dict)

    #: Source names the operator explicitly marked "don't render" via
    #: the Tier 3 rename modal.  Every reference to these names was
    #: stripped from the canonical tree before render; the rendered
    #: output does not contain the corresponding interface stanzas.
    #: Populated by ``run_plan_with_rename`` from entries in
    #: :attr:`MigrationPlanRequest.port_rename_map` whose value was
    #: ``None``.
    port_drops: list[str] = Field(default_factory=list)

    #: Source VLAN ID → target VLAN ID rewrites applied during
    #: :func:`run_plan_with_overrides` when the caller supplied a
    #: ``vlan_rename_map``.  Parallels :attr:`port_renames` for the
    #: VLAN-mapping per-pane override in the Tier-3 modal.  Keys
    #: and values are both integers 1-4094.  Unchanged VLAN IDs are
    #: not included — only actual rewrites.  Empty dict when the
    #: caller didn't pass a ``vlan_rename_map`` at all.
    vlan_renames: dict[int, int] = Field(default_factory=dict)

    #: VLAN IDs the operator explicitly marked "don't render" via
    #: ``None`` values in the rename map.  The canonical tree had
    #: every reference to these IDs stripped before render —
    #: ``CanonicalVlan`` entry removed, ``access_vlan``
    #: detached, ``trunk_allowed_vlans`` entries removed,
    #: ``trunk_native_vlan`` / ``voice_vlan`` cleared on affected
    #: interfaces.  A trunk left with no entry allows no VLAN and is
    #: rendered so, with a warning; a list of every id (every VLAN)
    #: is left as it is.
    vlan_drops: list[int] = Field(default_factory=list)

    #: Source-tree VLAN IDs captured post-parse, pre-transform.
    #: Lets the Tier-3 rename modal's VLAN pane enumerate every
    #: VLAN the operator could rewrite or drop — without this field
    #: the UI has no way to surface VLANs that the operator hasn't
    #: already touched.  Populated by
    #: :func:`run_plan_with_overrides` via a capture transform that
    #: runs ahead of any user-supplied overrides; empty on legacy
    #: :func:`run_plan` calls that bypass the overrides engine.
    source_vlans: list[int] = Field(default_factory=list)

    #: Canonical hostname captured post-parse.  Feeds the Tier-3
    #: rename modal's localStorage persistence key so a given
    #: (source_codec, target_codec, hostname) triple has its own
    #: override memory — moving between devices doesn't clobber
    #: saved overrides for the previous one.  Empty when the source
    #: config didn't declare a hostname.
    source_hostname: str = ""

    #: Source→target local-user-name rewrites applied during
    #: :func:`run_plan_with_overrides` when the caller supplied a
    #: ``local_user_rename_map``.  Third per-pane category after
    #: ``port_renames`` + ``vlan_renames``.  Keys are source
    #: usernames; values are target usernames.  Unchanged names
    #: are not included — only actual rewrites.
    local_user_renames: dict[str, str] = Field(default_factory=dict)

    #: Local-user names the operator explicitly marked "don't
    #: render" via ``None`` values in the rename map.  The
    #: ``CanonicalLocalUser`` entry was removed from
    #: ``intent.local_users`` before render.
    local_user_drops: list[str] = Field(default_factory=list)

    #: Source-tree local-user names captured post-parse, pre-
    #: transform.  Lets the Tier-3 rename modal's local-users pane
    #: enumerate every user the operator could rename or drop —
    #: parallel to ``source_vlans`` for the VLAN pane.  Populated
    #: by :func:`run_plan_with_overrides` via the same capture
    #: transform.  Empty on legacy :func:`run_plan` calls.
    source_local_users: list[str] = Field(default_factory=list)

    #: Source→target SNMP community-name rewrites applied during
    #: :func:`run_plan_with_overrides` when the caller supplied a
    #: ``snmp_community_rename_map``.  Fourth per-pane category
    #: after ``port_renames`` / ``vlan_renames`` / ``local_user_renames``.
    #: One entry for each community rewritten.  Unchanged
    #: communities → empty dict.
    #: CanonicalSNMP models v1/v2c only; SNMPv3 users are NOT in
    #: scope for this map (see :mod:`netcanon.migration.canonical.snmp_names`).
    snmp_community_renames: dict[str, str] = Field(default_factory=dict)

    #: SNMP community names the operator explicitly left out via a
    #: ``None`` value in the rename map, one for each.
    snmp_community_drops: list[str] = Field(default_factory=list)

    #: Source-tree SNMP community string captured post-parse, pre-
    #: transform.  Lets the Tier-3 rename modal's SNMP pane show
    #: the current community value so the operator can rewrite
    #: knowingly.  Empty when the source config had no SNMP block
    #: or a bare SNMP block without a community configured.  The
    #: first of :attr:`source_snmp_communities`, kept for clients that
    #: read one community.
    source_snmp_community: str = ""

    #: Every source-tree SNMP community string, in the tree's order,
    #: captured post-parse, pre-transform: the rows of the rename
    #: modal's SNMP pane.  Empty as :attr:`source_snmp_community` is.
    source_snmp_communities: list[str] = Field(default_factory=list)

    #: Source→target SNMPv3 user-name rewrites applied during
    #: :func:`run_plan_with_overrides` when the caller supplied a
    #: ``snmpv3_user_rename_map``.  Fifth per-pane category after
    #: ``port_renames`` / ``vlan_renames`` / ``local_user_renames``
    #: / ``snmp_community_renames``.  Rename is by USM securityName
    #: identity — auth / priv keys + group / engine_id follow the
    #: renamed record.  Keys are source usernames; values are target
    #: usernames.  Unchanged names are not included.
    snmpv3_user_renames: dict[str, str] = Field(default_factory=dict)

    #: SNMPv3 user names the operator explicitly marked "don't
    #: render" via ``None`` values in the rename map.  The
    #: corresponding :class:`CanonicalSNMPv3User` records were
    #: removed from ``intent.snmp.v3_users`` before render.
    snmpv3_user_drops: list[str] = Field(default_factory=list)

    #: Source-tree SNMPv3 user names captured post-parse, pre-
    #: transform.  Lets the Tier-3 rename modal's SNMPv3 pane
    #: enumerate every v3 user the operator could rename or drop —
    #: parallel to ``source_local_users`` for the local-admin pane.
    #: Populated by :func:`run_plan_with_overrides` via the capture
    #: transform.  Empty list when source config had v1/v2c only.
    source_snmpv3_users: list[str] = Field(default_factory=list)

    #: Source→target NTP-server rewrites applied when the request
    #: carried an ``ntp_server_rename_map``
    #: (:mod:`netcanon.migration.canonical.server_names`).  One entry
    #: for each server rewritten; empty on a job made before the pane
    #: existed, and on one whose request engaged no NTP map.
    ntp_server_renames: dict[str, str] = Field(default_factory=dict)

    #: NTP servers left out by a ``None`` entry, in the config's order.
    ntp_server_drops: list[str] = Field(default_factory=list)

    #: The NTP servers the source config states, read before any
    #: rename, in its order: the rows of the rename modal's NTP pane.
    #: Filled on every job of a plan endpoint, engaged or not.
    source_ntp_servers: list[str] = Field(default_factory=list)

    #: Source→target DNS-server rewrites, as :attr:`ntp_server_renames`
    #: for ``dns_server_rename_map``.  The device's own resolvers only:
    #: a DHCP pool's servers are the pool's, and a warning names a pool
    #: that still gives its clients a server the map moved.
    dns_server_renames: dict[str, str] = Field(default_factory=dict)

    #: DNS servers left out by a ``None`` entry, in the config's order.
    dns_server_drops: list[str] = Field(default_factory=list)

    #: The DNS servers the source config states, read before any
    #: rename, in its order: the rows of the rename modal's DNS pane.
    source_dns_servers: list[str] = Field(default_factory=list)

    #: Source→target syslog-server rewrites, as
    #: :attr:`ntp_server_renames` for ``syslog_server_rename_map``.
    syslog_server_renames: dict[str, str] = Field(default_factory=dict)

    #: Syslog servers left out by a ``None`` entry, in the config's order.
    syslog_server_drops: list[str] = Field(default_factory=list)

    #: The syslog servers the source config states, read before any
    #: rename, in its order: the rows of the rename modal's syslog pane.
    source_syslog_servers: list[str] = Field(default_factory=list)

    #: Source→target RADIUS-server host rewrites, as
    #: :attr:`ntp_server_renames` for ``radius_server_rename_map``.
    #: Hosts only: a server's shared secret is never on the job but
    #: in :attr:`rendered`, where the target takes it.
    radius_server_renames: dict[str, str] = Field(default_factory=dict)

    #: RADIUS servers left out by a ``None`` entry, by host, in the
    #: config's order.
    radius_server_drops: list[str] = Field(default_factory=list)

    #: The hosts of the RADIUS servers the source config states, read
    #: before any rename, in its order: the rows of the rename modal's
    #: RADIUS pane.  The host and nothing else of a server.
    source_radius_servers: list[str] = Field(default_factory=list)

    #: Source->target SNMP trap-host address rewrites applied when the
    #: request carried a ``snmp_trap_host_rename_map``
    #: (:mod:`netcanon.migration.canonical.trap_host_names`), keyed by
    #: each address as the source config spells it.  Addresses only: a
    #: community or a v3 user's keys are never on the job but in
    #: :attr:`rendered`, where the target takes them.
    snmp_trap_host_renames: dict[str, str] = Field(default_factory=dict)

    #: SNMP trap-host addresses left out by a ``None`` entry, in the
    #: config's order (every record at such an address is left out).
    snmp_trap_host_drops: list[str] = Field(default_factory=list)

    #: The addresses the source config sends SNMP notifications to,
    #: each once, read before any rename, in its order: the rows of the
    #: rename modal's trap-host pane.  The address and nothing else of
    #: a trap host; a host the config gives by a name is not listed, and
    #: passes through untouched.
    source_snmp_trap_hosts: list[str] = Field(default_factory=list)

    #: Hardware port names the source config references, in first-seen
    #: order, captured post-parse and pre-transform.  An interface
    #: stanza, a VLAN's membership list and a LAG's member list count;
    #: a name only a static route, a DHCP pool, a VRRP track list or a
    #: VTEP source mentions counts when the source codec recognises it
    #: as a port (a route to ``Null0`` names no port).  A LAG name is
    #: left out, and so is a name the source codec marks or classifies
    #: as an SVI, loopback, bridge, tunnel or other logical interface
    #: — as far as that codec can tell: a sub-interface, and a
    #: pseudo-interface the codec's classifier does not know, is
    #: still listed.
    #:
    #: These are the names the CONFIG uses.  On RouterOS a port an
    #: operator named is listed by that name and not by its factory
    #: name: it is the one every other line refers to, and the key an
    #: entry of ``port_rename_map`` carries.  (A name the codec reads
    #: as a LAG or a loopback is left out even when it is a port's; a
    #: declared device pairs such a port all the same, and
    #: ``port_mapping_plan.pairings`` lists it.)
    #:
    #: :attr:`port_renames` holds only names that CHANGED, so on a
    #: translation from a codec to itself it is empty unless an entry
    #: of ``port_rename_map``, or a declared device, moved one.  The rename
    #: modal's ports pane lists every name here that nothing else gave
    #: a row, and its capacity banner counts them.  Populated by
    #: :func:`run_plan_with_overrides` via the capture transform.
    source_ports: list[str] = Field(default_factory=list)

    #: Every other name the source config uses in a place the port
    #: translator rewrites, in first-seen order: what
    #: ``collect_port_names`` finds that :attr:`source_ports` does
    #: not hold.  A LAG, a VLAN interface, a loopback, a tunnel, a
    #: bridge -- and a reference that names no interface at all: a
    #: static route to ``Null0`` or to the keyword ``dhcp``, the
    #: NAME of a DHCP pool (the EOS parser keeps one where the
    #: pool's interface goes), a VRRP track OBJECT number, a VTEP
    #: source address.  The translator sweeps those fields without
    #: asking what they hold, so an entry of ``port_rename_map``
    #: keyed by any name here is recorded, and applied where the
    #: name is an interface the target writes by that name.  Where
    #: it is not, the job lists the entry in :attr:`port_renames`
    #: or :attr:`port_drops` and the output does not show it: a
    #: VLAN interface on a target that writes one from the VLAN
    #: (AOS-S by the VLAN's id; OS10, EOS, IOS-XE CLI and RouterOS
    #: beside the renamed one), a dropped loopback that a VXLAN
    #: source line still names.
    #:
    #: Between two configs of one codec a name nobody mapped stands:
    #: no rename changes it and no warning quotes it, so without
    #: this field nothing on the job says the config has a LAG at
    #: all.  The rename modal's ports pane draws a row, in a section
    #: of its own, for every name here that nothing else gave one.
    #: The capacity banner does not count them: they are not ports
    #: of any device.  Populated by :func:`run_plan_with_overrides`
    #: via the capture transform; empty on a bare :func:`run_plan`.
    source_other_names: list[str] = Field(default_factory=list)

    #: Names of the output that more than one source name ended on,
    #: each with those names (:func:`run_plan_with_checked_names`, and
    #: with both devices declared :func:`run_plan_with_models`, for the
    #: names its pairing leaves to the translator).  Read from the finished
    #: run over every name the port translator rewrites -- a LAG or a
    #: loopback as much as a port -- and compared as the two platforms
    #: compare names.  Whoever decided the names: two entries of
    #: ``port_rename_map`` that point at one name are here as well.
    #: Unit 0 of an interface beside the interface (a Junos reference
    #: to ``lo0.0`` where the interface is ``lo0``) is one interface
    #: and is not listed.  Named and shaped as
    #: :attr:`MappingPlan.fused` is, which carries the same fact, by its
    #: own rule, for a name a paired hardware port ended on: such a name
    #: is not here as well, so that no name has two accounts that could
    #: differ.
    fused_ports: dict[str, list[str]] = Field(
        default_factory=dict,
        description=(
            "Names of the output that more than one source name ended on, "
            "each with those source names: the config of two interfaces is "
            "written as one; the job is partial while it is not empty.  "
            "To settle one, give "
            "all but one of its source names a name of their own in "
            "port_rename_map, or null to drop them.  Declaring both devices "
            "settles a name only where a hardware port (source_ports) is "
            "among its source names: two loopbacks on one loopback are not "
            "told apart by a device.  With both devices declared, a name a "
            "paired hardware port ended on is in port_mapping_plan.fused "
            "instead; the rest are here.  A name is whatever text "
            "the config has where a port name goes: escape it before showing "
            "it."
        ),
    )

    #: Names of the source config that the port translator dropped
    #: -- the target has no name for them -- and that no entry of
    #: ``port_rename_map`` names, in the order :attr:`port_drops`
    #: lists them (:func:`run_plan_with_checked_names`, and with both
    #: devices declared :func:`run_plan_with_models`, for the names its
    #: pairing leaves to the translator).  A hardware port (a management
    #: port on a platform with none, a breakout lane) and a logical
    #: name alike (a loopback, a tunnel, a FortiGate hardware switch
    #: that holds the LAN address): :attr:`source_ports` says which
    #: are hardware ports.  A unit dropped with its port is listed
    #: with it, unless an entry dropped the port.  Not here: a VLAN
    #: interface a target writes from its VLAN stanza, which is not
    #: dropped at all.  Named as :attr:`MappingPlan.unresolved_ports`
    #: is, which holds the names of the pairing that need a decision
    #: when devices are declared; a name there is not here as well,
    #: for the reason given at :attr:`fused_ports`.
    unresolved_ports: list[str] = Field(
        default_factory=list,
        description=(
            "Names of the source config that were dropped from the output "
            "because the target has no name for them, or because another "
            "interface has the name there, and that no entry of "
            "port_rename_map names: a hardware port, or a logical name such "
            "as a loopback, a tunnel or a hardware switch (source_ports says "
            "which are hardware ports); the job is partial while it is not "
            "empty.  To settle "
            "one, give it an entry in port_rename_map: a target name, or "
            "null to say it is to be dropped.  With both devices declared, a "
            "name the pairing accounts for is in "
            "port_mapping_plan.unresolved_ports instead; the rest are here.  "
            "Escape a name before showing it."
        ),
    )

    #: Names of the source config that the port translator could not
    #: read as any kind of port and so left under the name the source
    #: config has for them (its "could not classify ... left verbatim"
    #: warning), and that no entry of ``port_rename_map`` names, in
    #: the order the translator met them
    #: (:func:`run_plan_with_checked_names`, and with both devices
    #: declared :func:`run_plan_with_models`, for the names its pairing
    #: leaves to the translator: a port it pairs, and a name in
    #: :attr:`MappingPlan.unresolved_ports`, are the plan's).  A source vendor's name in another
    #: vendor's config: an IOS ``GigabitEthernet1``, an OPNsense
    #: ``igc0``, a RouterOS interface an operator named -- and a name
    #: that is no interface at all where the config has it in a place
    #: a port name goes (a route to ``Null0``).  Kept apart from
    #: :attr:`unresolved_ports` because what to do differs: a dropped
    #: name is not in the output, and this one is, under a name
    #: nobody chose for the target.  An entry for the name settles it:
    #: another name, ``None``, or the name ITSELF, which is how an
    #: operator says it is right as it is.  Never filled between two
    #: configs of one codec, where no name is classified.
    #:
    #: Not every name the translator left is listed.  Between two
    #: codecs of one platform (IOS-XE as CLI text and over NETCONF)
    #: a name is the platform's own.  And across platforms a name is
    #: not listed where the target itself writes that very name for
    #: the kind of thing the source config says it is -- a VLAN's
    #: interface, a loopback, an aggregate, a tunnel; never a
    #: hardware port, and never to or from a platform whose
    #: interface names are free text.  The ``Vlan20`` an AOS-S
    #: VLAN's address is carried on is ``interface Vlan20`` on EOS,
    #: IOS-XE and NX-OS: nothing is under a foreign name there.  The
    #: translator's warning line names every name it left, listed
    #: here or not.
    untranslated_ports: list[str] = Field(
        default_factory=list,
        description=(
            "Names of the source config that the port translator could not "
            "read as any kind of port, that are therefore left under the "
            "name the source config has for them, and that no entry of "
            "port_rename_map names.  Whatever the output has of such a name "
            "is under a name of the source vendor.  A name the translator "
            "left is not listed where it is no foreign name: between two "
            "codecs of one platform, and where the target itself writes "
            "that very name for the same kind of logical interface (the "
            "Vlan20 of an AOS-S VLAN's address, on EOS, IOS-XE or NX-OS).  "
            "A hardware port is always listed.  Filled when the two codecs "
            "differ; the job is partial while it is not empty.  To settle "
            "one, give it an "
            "entry in port_rename_map: the name it is to have on the target "
            "-- its own name, if that is right there -- or null to drop it.  "
            "With both devices declared, a name the pairing accounts for "
            "(a port it pairs, or one in port_mapping_plan.unresolved_ports) "
            "is said by the plan instead; the rest are here.  Escape a name "
            "before showing it."
        ),
    )

    #: Sub-interfaces of the source config that the port translator
    #: sent after their port to another vendor although the tree holds
    #: no 802.1Q tag for them (``PortRenameResult.untagged``), and that
    #: no entry of ``port_rename_map`` names: source name to the name
    #: each has in the output, in the order the translator met them
    #: (:func:`run_plan_with_checked_names`, and with both devices
    #: declared :func:`run_plan_with_models`, for the units its pairing
    #: leaves to the translator).  A unit's tag is a field and not part
    #: of its name, so the output has an interface of that name and
    #: nothing that says which VLAN it carried: the source config
    #: states none, or its parser read none from the line that states
    #: one.  There is no tag for the validation report to list, so
    #: without this the job said ``completed`` over a warning line.
    #: Named as :attr:`MappingPlan.untagged_units` is, which says the
    #: same of a unit of a paired port; a name there is not here as
    #: well, for the reason given at :attr:`fused_ports`.  An entry for
    #: the unit settles it: the name it is to have (the one it has, once
    #: its VLAN is set on the target) or ``None``.  Never filled between
    #: two configs of one codec, where a unit is written as the tree
    #: holds it.
    untagged_units: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "Sub-interfaces of the source config that went with their port "
            "to another vendor with no 802.1Q tag -- none was read for them "
            "from the source config, so the output says nothing of the VLAN "
            "each carried -- and that no entry of port_rename_map names, "
            "each with the name it has in the output; the job is partial "
            "while it is not empty.  To settle one, look its VLAN id up in "
            "the source, set it on the target, and give the unit an entry in "
            "port_rename_map: the name it is to have (the one it has, if "
            "that is right) or null to drop it.  Declaring both devices "
            "does not settle one.  With both devices declared, a unit the "
            "pairing accounts for is in port_mapping_plan.untagged_units "
            "instead; the rest are here.  Filled when the two codecs "
            "differ.  Escape a name before showing it."
        ),
    )

    #: Hardware ports of the source config that the output does not
    #: look up by their hardware, each with the name it has in the
    #: output (:func:`run_plan_with_checked_names`, which reads the
    #: output back with the target's own parser).  Asked only of a
    #: target whose ports keep a factory name beside their own
    #: (``CodecBase.ports_keep_a_factory_name``: RouterOS), where a
    #: line finds a port by the name the device gave it: a port the
    #: output writes under another name with no such line is one no
    #: device has.  The RouterOS renderer writes no Ethernet line for a
    #: name that reads as a bridge, a LAG or a VLAN interface
    #: (``bridge1``, ``bond1``; ``vlan5`` is made a VLAN interface on
    #: another port), and looks up a name that is no factory name by
    #: that name (``WAN``, or the ``qsfpplus48`` made of Junos
    #: ``et-0/0/48``).  Named as :attr:`MappingPlan.unbound_ports` is,
    #: which says it where both devices are declared: such a job is
    #: made by :func:`run_plan_with_models`, and this field stays
    #: empty.  An entry for the port settles it where it names the
    #: port as the target device names it, or is ``None``.
    #: Never filled for a name that stands between two configs of one
    #: platform: the output has it as the input had it.
    unbound_ports: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "Hardware ports of the source config that the output does not "
            "look up by the port's hardware, each with the name it has in "
            "the output.  Asked only of a target that finds a port by the "
            "name its device gave it (RouterOS): a port written under any "
            "other name with no line that finds it so is a port no device "
            "has (a name that reads as a bridge, a LAG or a VLAN interface "
            "gets no Ethernet line; any other name is looked up by itself).  "
            "The job is partial while it is not empty.  To settle one, give "
            "the port an entry in port_rename_map: the name the target "
            "device gives that port, or null to drop it.  Filled where no "
            "devices are declared; with both declared, "
            "port_mapping_plan.unbound_ports says it instead.  Escape a "
            "name before showing it."
        ),
    )

    unshown_entries: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "Entries of port_rename_map the output does not show, each "
            "with what the output has instead: read back with the "
            "target's own parser, an interface an entry dropped is "
            "still there (by an address it held alone, or by its name), "
            "or one an entry renamed is under another name or under "
            "two.  A target writes such an interface from something the "
            "entry does not change, such as its VLAN.  Or an entry gave "
            "a VLAN interface a name that is no VLAN's interface on the "
            "target, which has a name of its own for it, or that is the "
            "interface of a VLAN the output does not have.  The job is "
            "partial while it is not empty.  To settle one, remove the "
            "entry, or make the change where the target takes the "
            "interface from (a VLAN interface moves with its VLAN: "
            "vlan_rename_map).  Escape a name before showing it."
        ),
    )

    #: What the port translator reported leaving under its source
    #: name (``PortRenameResult.untranslated``, then
    #: ``.untranslated_references``), handed from
    #: :func:`run_plan_with_overrides` to whichever entry reads the
    #: finished run.  Not a field: it is not serialised and not in
    #: the schema.  :attr:`untranslated_ports` is what a client reads.
    _untranslated: list[str] = PrivateAttr(default_factory=list)

    #: What the port translator reported sending after its port with
    #: no 802.1Q tag (``PortRenameResult.untagged``), handed over the
    #: same way.  :attr:`untagged_units` is what a client reads.
    _untagged: dict[str, str] = PrivateAttr(default_factory=dict)

    #: The names left out because another interface has them in the
    #: output (``PortRenameResult.gave_way``), handed over the same
    #: way.  :attr:`unresolved_ports` is what a client reads.
    _gave_way: list[str] = PrivateAttr(default_factory=list)

    #: VLAN interfaces an entry gave a name that is no VLAN's
    #: interface on the target, with their VLAN
    #: (``PortRenameResult.of_no_vlan``), handed over the same way:
    #: each is an entry the output does not show
    #: (:attr:`unshown_entries`).
    _of_no_vlan: dict[str, int] = PrivateAttr(default_factory=dict)

    #: VLAN interfaces an entry gave the name of another VLAN's, with
    #: that VLAN (``PortRenameResult.of_another_vlan``), handed over the
    #: same way: where the output has no such VLAN, the entry is one of
    #: :attr:`unshown_entries` too.
    _of_another_vlan: dict[str, int] = PrivateAttr(default_factory=dict)

    #: VLAN interfaces an entry gave the name of another interface
    #: (``PortRenameResult.off_their_vlan``), handed over the same way:
    #: the old name in the output is then the VLAN's own declaration.
    _off_their_vlan: list[str] = PrivateAttr(default_factory=list)

    #: VLAN interfaces the VLAN map gave another name with their VLAN,
    #: and sub-interfaces it gave another with their tag
    #: (``VlanRenameResult.interfaces``), by the name the port
    #: translator left each under; ``None`` for one that went with a
    #: dropped VLAN or was left out.  Handed over the same way: what a name of the
    #: source config ended on is read through this.
    _vlan_interfaces: dict[str, str | None] = PrivateAttr(default_factory=dict)

    #: What went with the names the port translator dropped
    #: (``PortRenameResult.taken``), handed over the same way and said
    #: as warning lines where no devices are declared
    #: (:func:`run_plan_with_checked_names`); with both devices the
    #: plan says it.  ``None`` where the translator did not run.
    _taken_with_drops: Any = PrivateAttr(default=None)

    #: Each sub-interface of the source whose config states the port
    #: it rides on apart from its name, with that port
    #: (``stated_sub_interfaces``): an OPNsense ``vlan0.10`` is on
    #: the ``ixl0`` its ``<if>`` names, not on a ``vlan0``.  Handed
    #: over the same way, to whichever entry asks which port a unit
    #: is on.
    _stated_units: dict[str, str] = PrivateAttr(default_factory=dict)

    #: Each interface of the source config with the addresses it
    #: holds, recorded before any entry renames or drops it, handed
    #: over the same way: an entry the output does not show is
    #: found by them (:attr:`unshown_entries`).
    _source_addresses: dict[str, set[str]] = PrivateAttr(default_factory=dict)

    #: The positional port pairing made when the request declared both
    #: device models (:func:`run_plan_with_models`): every pair, every
    #: source port that had no place on the target, every name that is
    #: not a port of the declared source, what each declaration
    #: resolved to, and how the run came out (``unresolved_ports``,
    #: ``displaced``, ``fused``, ``landed_off_target``,
    #: ``stale_next_hops``).  ``None`` when no models were
    #: declared, and also when they were but the job did not render —
    #: a parse failure or a refused device-class pair.  Structured so
    #: a client never has to parse :attr:`warnings` for it.
    port_mapping_plan: MappingPlan | None = None

    #: Tier-3 stanza headers detected in the source bytes that the
    #: codec parser deliberately drops (firewall rules, NAT, QoS,
    #: route-maps, IPsec, etc.).  Surfaced from
    #: :attr:`CanonicalIntent.dropped_tier3_sections` post-parse so the
    #: migrate page can render a "Detected in source but not
    #: translated" banner.  Never read by any render-side code or
    #: transform; a row a parser made with ``row_that_holds_the_job``
    #: makes the job ``partial``.  Populated by every codec's
    #: ``parse()``; see :mod:`netcanon.migration._tier3_detection` for
    #: the per-vendor detectors -- and for the rows that are not
    #: sections: a statement a parser read and left out on purpose is
    #: listed here too (``inactive: <path> ...``), and a client that
    #: counts sections tells the two apart with ``is_left_out_row``.
    dropped_tier3_sections: list[str] = Field(default_factory=list)

    #: Scope notices about the TARGET platform, as opposed to
    #: :attr:`dropped_tier3_sections` which reports the SOURCE.  Populated by
    #: ``run_plan`` from :func:`netcanon.services.migration_validate
    #: .check_scope_advisory` when translating into a firewall-primary
    #: platform, where Netcanon emits no policy plane and nothing else on the
    #: page would say so.  Notification surface only — never read by render-
    #: side code.  Empty for every switch/router target.
    scope_advisories: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Adapter info (for list/GET endpoints)
# ---------------------------------------------------------------------------


class MigrationPlanRequest(BaseModel):
    """Request body for ``POST /api/v1/migration/plan`` and ``/render``.

    Callers supply the input config text one of two ways:

    * ``raw_text`` — inline content.  Use for ad-hoc experimentation
      (``curl``-able).
    * ``source_filename`` — name of an existing stored config, loaded
      by the route from ``FileConfigStore``.  Use when the input is
      already the output of a backup job.

    Exactly one of the two MUST be set — the endpoint returns 422 if
    both or neither are provided.

    Attributes:
        source: Registered name of the adapter that parses input
            (e.g. ``"cisco_iosxe"``).
        target: Registered name of the adapter that renders output.
        raw_text: Inline config text.  Mutually exclusive with
            ``source_filename``.
        source_filename: Name of a stored config to load.
        force: Skip the stage-0 cross-device-class guard.  Does NOT clear
            a validation ``block`` — unsupported / error-level paths still
            flag the job ``partial``.  Default ``False``.
    """

    source: str
    target: str
    # Bound the inline-paste path: even the largest real single-device
    # config is well under a few MB, so a 10M-char cap rejects abusive
    # bodies (a defence-in-depth complement to the VLAN-range clamp)
    # without turning away any legitimate config.  The validator below
    # still enforces exactly-one-of with ``source_filename``.
    raw_text: str | None = Field(default=None, max_length=10_000_000)
    source_filename: str | None = None
    force: bool = False
    port_rename_map: dict[str, str | None] | None = None
    """Optional per-port target-name override map.  When provided, the
    pipeline runs the Tier 2 port-name translator with these entries
    taking precedence over the auto-heuristic.  Used by the Tier 3 UI
    rename modal.

    Note (API-6): omitting this map does NOT disable port-name
    translation on the ``/plan`` route.  Since v0.3.2 the route defaults
    an absent map to ``{}`` (auto-translate-by-default), so a request with
    no ``port_rename_map`` still gets auto port-name translation.  The
    ``None``-disengages-the-translator behaviour is a property of the
    lower-level ``run_plan_with_overrides`` function, not the API route.

    A key is the name the config uses for the port.  Where the source
    platform's names have no letter case (every vendor but FortiOS and
    RouterOS), a key in another letter case is taken for that name,
    when the config writes the name one way and that spelling has no
    entry of its own.

    Entry value semantics:

    * ``str`` — use this name as the target-side port name verbatim
      (user override wins over the auto-heuristic).
    * ``None`` (``null`` in JSON) — DROP the interface from the
      canonical tree before render.  Every reference to the source
      name disappears: the interface stanza, VLAN tagged/untagged
      lists, LAG membership, static-route egress, DHCP pool
      interface.  Used when an operator decides a source interface
      has no target representation and should be stripped rather
      than mapped (e.g. Cisco ``AppGigabitEthernet1/0/1``
      app-hosting bridge, loopbacks that can't be ported, unused
      physical ports).
    * key NOT in map — run the auto-heuristic (classify + format).

    A value is a name or ``None``.  A blank one -- ``""``, only
    white space, or only characters that draw nothing (control and
    format characters, such as a zero-width space) -- is refused
    with a 422: it is not a way to drop a port, and taken as a name
    it wrote an interface with no name anyone can see.

    Every plan endpoint applies this map, the per-pane ones included,
    and an entry is also the operator DECIDING that name.  With no
    devices declared -- and with both, for every name the pairing
    does not decide -- a job is ``partial`` while two source names end
    on one name of the output (:attr:`MigrationJob.fused_ports`), a
    name the translator dropped has no entry
    (:attr:`MigrationJob.unresolved_ports`), or a name it could not
    read was left as the source config has it, where that is no
    name of the target's
    (:attr:`MigrationJob.untranslated_ports`).  A name of its own
    settles each -- for a name left as it was, that may be the name
    itself -- and so does ``None`` for one that is to go.
    """

    target_profile: str | None = None
    """Optional target-device profile key (``vendor/model`` form, e.g.
    ``aruba_aoss/2930F-48G-PoEP``).

    On its own it is advisory: the rename modal uses it to drive
    dropdown options and validate port ids against the target
    device's known port set, and rendering is unaffected.

    Sent together with a declared source (:attr:`source_deployment`
    or :attr:`source_profile`) and no :attr:`target_deployment`, it
    is the declared TARGET device: its port list is paired by
    position and its ids are what gets rendered."""

    target_module: str | None = None
    """Optional module SKU within :attr:`target_profile` (e.g.
    ``NM-8X``, ``NM-2Q``, ``JL083A``).  Used when the selected profile
    declares module variants (chassis + swappable uplink module) —
    tells the rename modal which of the module's uplink port-ids to
    offer in the target-name dropdown.

    Advisory when :attr:`target_profile` is.  When the profile is the
    declared target device it selects which module's ports are part
    of the target inventory: absent takes the profile's default
    module, ``""`` states that none is fitted, and a SKU the profile
    does not list is a 422.  Ignored when :attr:`target_deployment`
    is sent."""

    source_deployment: DeploymentSpec | None = None
    """The device the config came FROM: model(s), fitted modules and
    deployment mode (see
    :class:`~netcanon.models.port_inventory.DeploymentSpec`).  A model
    is one of ``GET /migration/model-families`` for the source codec's
    vendor.

    Declaring the source — with this field or :attr:`source_profile` —
    together with a target (:attr:`target_deployment` or
    :attr:`target_profile`) is what engages positional port mapping:
    ports are then paired by position between the two declared
    devices instead of being guessed from the shape of their names,
    and the response carries
    :attr:`MigrationJob.port_mapping_plan`.  :attr:`port_rename_map`
    entries still win over the pairing, on every plan endpoint.
    Mutually exclusive with :attr:`source_profile` (a 422)."""

    source_profile: str | None = None
    """The source device as a flat target-profile key
    (``vendor/model``), for a model no family describes yet.  The
    profile is read as one device in the single state it documents.
    Mutually exclusive with :attr:`source_deployment`."""

    source_module: str | None = None
    """Module SKU within :attr:`source_profile`, in any case.  Absent
    takes the profile's default module, ``""`` states that none is
    fitted, and a SKU the profile does not list is a 422.  Never
    advisory: it decides which ports the source device has.  Needs
    :attr:`source_profile`."""

    target_deployment: DeploymentSpec | None = None
    """The device the config is going TO, in the same form as
    :attr:`source_deployment`.  Takes precedence over
    :attr:`target_profile` when both are sent.  Sent without a
    source declaration it is refused (422): unlike a bare
    ``target_profile`` it can only be half a declaration."""

    local_user_rename_map: dict[str, str | None] | None = None
    """Optional source-username → target-username override map.
    Third per-pane surface after :attr:`port_rename_map` and
    :attr:`vlan_rename_map`.

    Entry value semantics:

    * ``str`` — rewrite the user's ``name`` across the canonical
      tree.
    * ``None`` — DROP the user entirely from
      :attr:`CanonicalIntent.local_users`.
    * key NOT in map — user passes through unchanged.

    Collision semantics (two source names mapped to the same
    target, or a target name that already exists): merge into a
    single user with the higher ``privilege_level``, the first
    non-empty ``role``, and the first ``hashed_password``.

    Backwards-compatible: callers that don't set this get the
    legacy behaviour (usernames unchanged).  Callers that set it
    to ``{}`` opt into the rename-aware pipeline with no
    explicit overrides."""

    vlan_rename_map: dict[int, int | None] | None = None
    """Optional VLAN ID → target VLAN ID override map.  Parallel
    surface to :attr:`port_rename_map` for the VLAN-mapping per-pane
    override in the Tier-3 modal.

    Entry value semantics:

    * ``int`` — rewrite this VLAN's ID to the target ID across the
      canonical tree (the ``CanonicalVlan`` itself + every
      ``access_vlan`` / ``trunk_native_vlan`` / ``voice_vlan`` /
      ``trunk_allowed_vlans`` reference).
    * ``None`` — DROP the VLAN entirely.  Every reference is
      stripped; interfaces whose ``access_vlan`` was this ID get
      detached (``access_vlan = None``, switchport_mode unchanged
      — operator typically wants to re-assign manually afterwards).
    * key NOT in map — VLAN passes through unchanged.

    IDs outside 1-4094 trigger warnings and are skipped (the entry
    is discarded before any tree mutation).  Mapping multiple
    source IDs to the same target ID triggers a merge: port lists
    are unioned, SVI addresses concatenated.  Mapping to an ID
    that already exists in the source tree also merges.

    Backwards-compatible: callers that don't set this get the
    legacy behaviour (VLAN IDs pass through unchanged).  Callers
    that set it to ``{}`` opt into the VLAN-rename pipeline with
    no explicit overrides (useful when the UI wants to surface
    "no VLAN overrides applied" in the response shape)."""

    snmp_community_rename_map: dict[str, str | None] | None = None
    """Optional SNMP-community rename map.  Fourth per-pane surface
    after :attr:`port_rename_map` / :attr:`vlan_rename_map` /
    :attr:`local_user_rename_map`.  Only affects
    the string of each of :attr:`CanonicalSNMP.communities`
    (v1/v2c); SNMPv3 user
    identities have their own :attr:`snmpv3_user_rename_map`.

    Entry value semantics:

    * ``str`` — rewrite the community with this string as key to
      this value.
    * ``None`` — leave that community out.
    * key NOT matching a community → advisory-only warning; no
      rewrite happens.

    Every entry applies at once, so two communities can trade
    strings; an entry that would give two communities one string is
    not applied, and a warning says so.

    Backwards-compatible: callers that don't set this get the
    legacy behaviour (community unchanged).  Callers that set it
    to ``{}`` opt into the SNMP-rename pipeline with no explicit
    overrides (useful for surfacing "no SNMP overrides applied"
    in the response shape)."""

    snmpv3_user_rename_map: dict[str, str | None] | None = None
    """Optional SNMPv3 USM user-name rename map.  Fifth per-pane
    surface after ports / vlans / local_users / snmp_community.
    Operates on :attr:`CanonicalSNMP.v3_users` — the list of
    USM users populated by every codec with a documented v3
    grammar (Arista EOS, Aruba AOS-S, FortiGate CLI, MikroTik
    RouterOS, Juniper Junos) plus the Cisco IOS-XE CLI parse-
    only codec.  OPNsense and the Cisco IOS-XE NETCONF codec
    list ``/snmp/v3-user`` as unsupported on their capability
    matrices — rename overrides against those sources / targets
    produce the standard Unsupported-path banner.

    Entry value semantics:

    * ``str`` — rewrite the user's ``name`` (securityName) to
      this value.  Auth / priv / group / engine_id stay with
      the renamed record.
    * ``None`` — drop the user entirely from the canonical tree.
    * key NOT matching any user name → advisory-only warning.

    Collisions (two source names mapped to the same target, or
    a target that already exists) merge on FIRST-WINS — later
    records silently drop with a warning.  Auth / priv keys are
    NEVER combined across users (different crypto keys per
    securityName is the whole point of USM).

    Backwards-compatible: callers that don't set this get the
    legacy behaviour (v3 users pass through unchanged).  Callers
    that set it to ``{}`` opt into the SNMPv3-rename pipeline
    with no explicit overrides."""

    ntp_server_rename_map: dict[str, str | None] | None = None
    """Optional NTP-server rename map: a rewrite or a drop of a host
    in :attr:`CanonicalIntent.ntp_servers`, in its place in the list.

    * ``str`` -- the server written as the key is written as this.
    * ``None`` -- the server is left out.
    * a key that is no server of the config -- a warning, nothing else.

    ``None`` (the default) does not engage the category: the job is
    what it was before the pane existed, with ``source_ntp_servers``
    filled.  ``{}`` engages it and renames nothing.  Two entries onto
    one host make one server of two, where the first stood, and a
    warning says so.  Every key and every target is an IPv4 or IPv6
    address or a host name (:func:`~netcanon.models.validators.is_server_host`),
    and a map holds at most :data:`SERVER_RENAME_MAP_MAX` entries: any
    other map is refused with a 422 that says which rule it broke."""

    dns_server_rename_map: dict[str, str | None] | None = None
    """Optional DNS-server rename map, as :attr:`ntp_server_rename_map`
    for :attr:`CanonicalIntent.dns_servers`, the device's own
    resolvers.  A DHCP pool's servers are not rewritten; a warning
    names a pool that still gives its clients a server the map
    moved."""

    syslog_server_rename_map: dict[str, str | None] | None = None
    """Optional syslog-server rename map, as :attr:`ntp_server_rename_map`
    for :attr:`CanonicalIntent.syslog_servers`, the hosts the device
    sends its log to."""

    radius_server_rename_map: dict[str, str | None] | None = None
    """Optional RADIUS-server rename map, as :attr:`ntp_server_rename_map`
    for the ``host`` of each :attr:`CanonicalIntent.radius_servers`
    record.  Keys and targets are hosts and nothing else: a server's
    shared secret and ports stay with it, and go to the new host.  Of
    two servers made one, the first is kept whole and a warning says
    so."""

    snmp_trap_host_rename_map: dict[str, str | None] | None = None
    """Optional SNMP trap-host rename map, as :attr:`ntp_server_rename_map`
    for the ``address`` of each record of
    :attr:`CanonicalSNMP.trap_hosts`.  An entry moves every record at
    its address, each with its community, user, level and kind; a
    ``None`` target leaves them all out.  Two addresses made one keep
    every record of both, and only a record the same in every field as
    one already there is written once.  Addresses are compared in
    their canonical form (an IPv4 address with leading zeros, an IPv6
    address written out or compressed), and every entry applies at
    once, from the source: ``{a: b, b: a}`` swaps two receivers.  Only
    a trap host given by an IP address is renamed or dropped: a record
    whose address is a host name passes through untouched.  On top of
    the checks of the server maps, a map is refused with a 422 for an
    entry onto its own address, for two keys that name one address (an
    address both renamed and dropped among them), and for a key or a
    target that is no IPv4 or IPv6 address: not every target takes a
    host name as a trap receiver."""

    @field_validator(
        "ntp_server_rename_map", "dns_server_rename_map", "syslog_server_rename_map",
        "radius_server_rename_map", "snmp_trap_host_rename_map",
    )
    @classmethod
    def _servers_are_hosts(cls, value: Any) -> Any:
        """A server rename map is bounded and holds hosts only.  Its
        values are written into config lines, so each key and target
        must be an address or a host name of the characters such a
        name has; a ``None`` target is a drop.  The message names the
        rule and the count, never a value: what was sent is the
        client's to read in its own request."""
        if value is None:
            return value
        if len(value) > SERVER_RENAME_MAP_MAX:
            raise ValueError(
                f"a server rename map holds at most {SERVER_RENAME_MAP_MAX} "
                f"entries; this one holds {len(value)}"
            )
        bad_keys = sum(1 for key in value if not is_server_host(key))
        bad_targets = sum(
            1 for name in value.values() if name is not None and not is_server_host(name)
        )
        if bad_keys or bad_targets:
            raise ValueError(
                f"every key and target of a server rename map must be an IPv4 "
                f"or IPv6 address or a host name of at most 253 characters "
                f"(letters, digits, '.', '-', ':', '%', '_'); this one has "
                f"{bad_keys} key(s) and {bad_targets} target(s) that are not"
            )
        return value

    @field_validator("snmp_trap_host_rename_map")
    @classmethod
    def _trap_hosts_name_each_address_once(cls, value: Any) -> Any:
        """A trap-host map names each address once, moves it elsewhere
        and moves it to an IP address
        (:func:`~netcanon.migration.canonical.trap_host_names.map_problems`),
        compared in canonical form: a rename onto its own address, or
        two keys for one address, says two things of one receiver.  Runs
        after the host checks above; the message gives counts only."""
        if not value:
            return value
        from ..migration.canonical.trap_host_names import map_problems

        to_itself, named_twice, no_address = map_problems(value)
        if to_itself or named_twice or no_address:
            raise ValueError(
                f"a trap-host rename map moves each address once, to another "
                f"IPv4 or IPv6 address (compared in canonical form: leading "
                f"zeros, IPv6 compression and letter case do not make two); "
                f"this one has {to_itself} entry(ies) onto their own address, "
                f"{named_twice} key(s) for an address another key names and "
                f"{no_address} key(s) or target(s) that are no IP address"
            )
        return value

    @field_validator(
        "port_rename_map", "local_user_rename_map",
        "snmp_community_rename_map", "snmpv3_user_rename_map",
    )
    @classmethod
    def _names_are_text(cls, value: Any) -> Any:
        """A name in a rename map has to be text that can be written
        back.  A lone UTF-16 surrogate (sent as the JSON escape
        ``"\\ud800"``) is valid JSON and a valid ``str`` and cannot be
        encoded as UTF-8: a job that echoes it -- in ``port_renames``,
        or on the mapping plan -- could not be serialised, and the
        request was a 500.  A field validator echoes this map only,
        never the pasted config."""
        for key, name in (value or {}).items():
            for text in (key, name):
                if not isinstance(text, str):
                    continue
                try:
                    text.encode("utf-8")
                except UnicodeEncodeError:
                    raise ValueError(
                        "a name in a rename map must be valid Unicode text"
                    ) from None
        return value

    @field_validator("port_rename_map")
    @classmethod
    def _a_target_is_a_name_or_null(cls, value: Any) -> Any:
        """A blank target is no name and no decision.  ``{"mgmt0":
        ""}`` was written into the output as an interface with no
        name, and -- being an entry -- cleared the ``partial`` a
        dropped port holds a job in.  So was a target that draws
        nothing: a zero-width space, a NUL, a byte-order mark
        (:func:`~netcanon.migration.canonical.port_names.names_a_target`,
        the one rule the translator applies too).  Refused here,
        where every plan endpoint reads the map, with what to send
        instead.  Runs after :meth:`_names_are_text`, so a key that
        cannot be written back is reported as that; the error names
        the keys, which the check above has shown can be.  It names
        a few of them and cuts each short: the message is not to
        grow with what was sent."""
        # Imported here: that package loads this module.
        from ..migration.canonical.port_names import names_a_target

        blank = sorted(
            key for key, name in (value or {}).items()
            if isinstance(name, str) and not names_a_target(name)
        )
        if blank:
            # A few keys, each cut short: enough to find the entry.
            listed = ", ".join(
                repr(key if len(key) <= 60 else key[:57] + "...") for key in blank[:5]
            )
            more = f" and {len(blank) - 5} more" if len(blank) > 5 else ""
            raise ValueError(
                f"a target name in port_rename_map must not be blank "
                f"({listed}{more}): give the port a name, or null to drop it"
            )
        return value

    # Which declarations may be combined is checked where they are
    # read (``resolve_port_inventories`` in the routes' helpers), not
    # by a validator here: a model-level pydantic error echoes the
    # whole request body, the pasted config included, in its 422.

    @property
    def declares_source_device(self) -> bool:
        """The request says which device the config came from."""
        return self.source_deployment is not None or self.source_profile is not None

    @property
    def declares_target_device(self) -> bool:
        """The request says which device the config is going to."""
        return self.target_deployment is not None or self.target_profile is not None


class CodecInfo(BaseModel):
    """Summary surfaced by ``GET /api/v1/migration/adapters``.

    Lightweight on purpose — the full ``CapabilityMatrix`` lives at
    ``GET /api/v1/migration/adapters/{name}/capabilities``.  Exposes
    ``device_classes`` so UIs can filter the target-picker to
    compatible adapters before the user commits (same idea as the
    config-diff Compare picker's same-``type_key`` filter), and
    ``input_format`` so the /migrate UI can set a matching
    placeholder + compatible stored-config list.

    Attributes:
        input_format: Short catalogue tag from
            :data:`netcanon.migration.codecs.base.INPUT_FORMATS`
            describing what the adapter's ``parse()`` expects.
    """

    name: str
    vendor_id: str = ""
    vendor_display_name: str = ""
    version_range: str
    device_classes: list[DeviceClass] = Field(default_factory=list)
    input_format: str = "unknown"
    direction: str = "bidirectional"
    certainty: str = "experimental"
    canonical_model: str = "openconfig-lite"
    supported_count: int
    lossy_count: int
    unsupported_count: int

    # UI-metadata fields (R5 follow-up — UI Metadata Migration session).
    # These replace the client-side FORMAT_CATALOGUE that previously
    # duplicated codec metadata in migrate.html.  Each codec class is
    # the single source of truth for its own presentation strings.
    description: str = ""
    sample_input: str = ""
    output_extension: str = ""

    # Categories the codec's parse+render path doesn't currently
    # round-trip.  UI shows a per-pane compatibility banner when
    # the TARGET codec's list includes the active category.
    # Values come from :attr:`CodecBase.unsupported_rename_categories`.
    # Empty list (default) = codec handles every category.
    unsupported_rename_categories: list[str] = Field(default_factory=list)
