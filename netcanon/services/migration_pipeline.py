"""
Translator pipeline orchestrator — load-bearing migration engine.

This module is THE migration orchestrator: every code path that turns
a parsed source-vendor canonical tree into a rendered target-vendor
config funnels through one of the public functions defined
here.  API routes (``netcanon.api.routes.migration``), the desktop
UI's preview/plan endpoints, integration tests, and dozens of unit
tests all bind directly to these signatures.

Public surface (the first three signatures are frozen — see Hard
Rules below).  Those three differ only in how much per-pane override
plumbing they pre-compose ahead of caller-supplied transforms;
the capture-first transform installed by
:func:`run_plan_with_overrides` (described further down) lets the
UI's rename modal pre-populate source-side enumerations even
before any rename engages.

  * :func:`run_plan` — minimal pipeline: parse → caller-supplied
    transforms → validate → render.  No per-pane override knowledge;
    callers compose their own transform list.

  * :func:`run_plan_with_rename` — legacy wrapper that engages the
    port-name rename pipeline unconditionally.  Preserved as a thin
    forward to :func:`run_plan_with_overrides` so existing callers
    (the UI's ``POST /plan`` route, integration tests, e2e suite,
    sample code in this repo's README) keep working with their
    original parameter shape.  New code should target
    :func:`run_plan_with_overrides` directly.

  * :func:`run_plan_with_overrides` — the main entry for per-pane
    override flows.  Composes the five rename categories in a fixed
    order ahead of any caller-supplied transforms, threads results
    back onto the :class:`MigrationJob`, and snapshots source-side
    enumerations for the UI's rename modal via the capture-first
    transform (see below).

  * :func:`run_plan_with_checked_names` — :func:`run_plan_with_overrides`,
    and then a look at what the port translator made of the names
    in the finished run.  A job in which two source names ended on
    one name of the output, a name was dropped with no entry of the
    map saying so, or a name the translator could not read was left
    as the source config has it where that is a foreign name on
    the target, is ``partial``, and says which on
    ``MigrationJob.fused_ports``, ``.unresolved_ports`` and
    ``.untranslated_ports`` -- and a sub-interface sent with no tag on
    ``.untagged_units``, and a port a RouterOS output does not find by
    its hardware on ``.unbound_ports``.  What every plan endpoint runs when
    the request declares no devices.  Its signature is not one of
    the three frozen ones.

  * :func:`run_plan_with_models` — the model-aware entry.  Takes the
    port inventory of the source device and of the target device,
    pairs the ports the config uses by POSITION, and forwards the
    resulting rename map (under any operator overrides) to
    :func:`run_plan_with_overrides`.  It then checks the finished
    run for two source ports on one target name, drops any name
    nobody decided that caused one, and records the outcome on
    ``MigrationJob.port_mapping_plan``.  For a target that finds a
    port by a factory name (RouterOS) it also sets that name on every
    port it can account for, and reads the output back for the line
    that uses it.  Its signature is not one of the three frozen ones.

Per-pane override categories supported on :func:`run_plan_with_overrides`
(all SHIPPED):

  1. ``port_rename_map`` — physical / logical interface-name rewrites
     (Cisco ``Gi1/0/24`` → Aruba ``1/24``, etc.).
  2. ``vlan_rename_map`` — VLAN-ID rewrites + drops + collision merge.
  3. ``local_user_rename_map`` — local admin user-name rewrites + drops.
  4. ``snmp_community_rename_map`` — v1/v2c community string rewrite or
     clear (single-slot scalar; uses dict shape for API symmetry).
  5. ``snmpv3_user_rename_map`` — SNMPv3 USM securityName rewrites +
     drops.  Auth / priv keys + group + engine_id follow the renamed
     record; first-wins on collisions.

Four more categories came after those signatures were frozen, and
join through the ``transforms`` every entry point takes rather than
as parameters: :func:`server_rename_overrides` builds them from
``ntp_server_rename_map``, ``dns_server_rename_map``,
``syslog_server_rename_map`` and ``radius_server_rename_map`` (a
rewrite or a drop of a host in ``ntp_servers`` / ``dns_servers`` /
``syslog_servers``, or of a RADIUS server's ``host``, its secret and
ports kept), and its ``attach`` puts ``source_ntp_servers`` /
``source_dns_servers`` / ``source_syslog_servers`` /
``source_radius_servers`` (hosts only) and the renames, drops and
warnings on the job.  The API's
:func:`~netcanon.api.routes._migration_helpers.run_translation` does
both for every plan endpoint.

Sentinel semantics (uniform across all five categories):

  * ``rename_map is None`` — pane is NOT engaged; the corresponding
    canonical orchestrator never runs.  Result fields on the
    :class:`MigrationJob` stay at their defaults.
  * ``rename_map == {}`` — pane IS engaged with auto-heuristic only.
    The orchestrator runs, captures the source enumeration, and
    applies any built-in heuristics (e.g. port_names cross-vendor
    classifier → formatter bridge) but the operator has not pinned
    any explicit rewrite.  The UI sends ``{}`` when the operator
    has selected a target profile but not yet customised any row.
  * ``rename_map == {src: tgt}`` — explicit rewrite.  Operator
    overrides win over any heuristic.
  * ``rename_map == {src: None}`` — explicit drop.  Entry is removed
    from the canonical tree (with cascading reference cleanup as
    appropriate per category).

Capture-first transform (load-bearing for the rename modal):

The first transform inserted by :func:`run_plan_with_overrides`
unconditionally snapshots the post-parse canonical tree's
enumerations and stashes them onto the :class:`MigrationJob` as:

  * ``source_vlans`` — VLAN IDs as parsed.
  * ``source_local_users`` — local-user names as parsed.
  * ``source_snmp_communities`` — SNMP community strings, in the
    tree's order (empty when the source had no SNMP block or no
    community), and ``source_snmp_community``, the first of them.
  * ``source_snmpv3_users`` — SNMPv3 USM user names as parsed.
  * ``source_hostname`` — canonical hostname (drives the modal's
    localStorage ack key).
  * ``source_ports`` — hardware port names as parsed, including
    ports no rename touches (``port_renames`` records only names
    that changed).
  * ``source_other_names`` — every other name the config uses
    where a port name goes: a LAG, a VLAN interface, a loopback,
    a tunnel, and a reference that names no interface at all.
    With ``source_ports`` it is every name the port translator
    rewrites, so a rename modal can draw a row for a name that
    no rename changed and no warning quotes.

These fields are populated even when no overrides are engaged
because the Tier-3 rename modal needs to enumerate every entity the
operator could rewrite or drop, and localStorage persistence keys
must stay stable across page reloads.

Hard Rules (AGENTS.md, repeated here for proximity):

  * NEVER change the signatures of :func:`run_plan`,
    :func:`run_plan_with_rename`, or :func:`run_plan_with_overrides`.
    API routes and dozens of tests depend on the exact parameter
    shape, and ``tests/unit/migration/test_pipeline_signature_freeze.py``
    pins it.  A new rename category is a new function that builds
    transforms for the ``transforms`` parameter, as
    :func:`server_rename_overrides` does.
  * NEW pipeline behaviour goes on a NEW public function, not an
    existing one.

No I/O.  One thing outside the arguments decides a result: the limits
in force (:mod:`netcanon.migration.limits`).  A caller opens a scope to
choose them; without one the standard limits apply.  A config that
asks for more than they allow, or a request that runs past its
deadline in a parser, comes back as a ``failed`` job whose ``error``
begins ``refused:`` and whose ``refusal`` carries the same as data.
"""

from __future__ import annotations

import ipaddress
import logging
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from ..logging_config import keep_exception_messages_out
from ..migration._disabled_accounts import without_disabled_accounts
from ..migration._filters_in_use import filters_lost, is_a_filter_row
from ..migration._login_servers import login_servers_row
from ..migration._one_line import (
    one_line_each,
    said,
    said_of_a_control_character,
    secrets_left_out,
    text_only_each,
)
from ..migration._roles import with_admins_only_where_the_role_is_one
from ..migration._said import rows_while_rendering, said_while_rendering
from ..migration._snmp_clients import restricted_communities_said
from ..migration._tier3_detection import (
    holds_the_job,
    is_left_out_row,
    is_no_command_row,
    missing_line_said,
)
from ..migration._user_secrets import weak_hash_warnings
from ..migration._vlan_labels import vlan_labels_as_names
from ..migration._vlan_parents import vlan_parents_lost
from ..migration.codecs._both_layers import note_what_is_no_port, rows_of_ports_in_both_layers
from ..migration.codecs._lost_clients import rows_of_clients_left_out
from ..migration.codecs._lost_statements import rows_of_what_is_lost
from ..migration.codecs._vlan_service import rows_of_vlans_left_in_service
from ..migration.codecs.base import CodecBase, ParseError, RenderError
from ..migration.codecs.juniper_junos.management_instance import rows_of_ports_it_may_move
from ..migration.limits import LimitExceeded
from ..models.migration import (
    MigrationJob,
    MigrationJobStatus,
    Refusal,
    TransformSpec,
)
from ..models.port_inventory import Inventory, MappingPlan
from .migration_validate import (
    check_class_compat,
    check_scope_advisory,
    validate_against,
)

# A codec that crashes in run_plan can raise with a line of the config
# in its message; the traceback is logged with its frames and types,
# and the message goes to the client in the job's error alone.
logger = keep_exception_messages_out(logging.getLogger(__name__))


#: A transform is any callable that accepts a tree and returns a new
#: tree.  Callers pass already-bound callables directly; ``TransformSpec``
#: records what was applied for round-trip / replay purposes but is not
#: resolved against a registry by this module — the API and UI layers
#: own their own transform-name resolution.
TransformCallable = Callable[[Any], Any]


def _input_not_recognized(raw_text: str, tree: Any, job: MigrationJob) -> bool:
    """True when *non-trivial* input parsed to an empty canonical tree.

    This is the **whole-input-rejection** silent-success surface (blind
    audit ``65f9c01`` T0-2, the output-side half of the silent-loss
    meta-finding): a permissive ``parse()`` returns an empty intent for
    input it doesn't understand (wrong source vendor, garbage, a config
    in a format this codec can't read), the validator then walks nothing,
    severity stays ``ok``, and the job would otherwise reach ``completed``
    with a banner-only render and zero warnings.  The web UI already flags
    this (``migrate.html`` ``isEmptyCompleted`` → parse-failure banner),
    but the backend ``MigrationJob.status`` — and therefore the HTTP /
    automation contract (``X-Netcanon-Job-Status``) — stayed ``completed``,
    so a CI gate that only checks status saw a green light for a translation
    that produced nothing.  This lifts the UI's signal to the pipeline.

    Gated tightly so a legitimate translation is never mislabelled:

      * the input must be **non-trivial** (non-whitespace) — an empty
        submission is vacuously empty, not a rejection (and most codecs
        raise ``ParseError`` on empty input anyway, never reaching here);
      * the validator must have recognized **zero** paths — any supported
        / lossy / unsupported path means the parse understood something,
        so a tiny-but-valid config (e.g. just ``hostname R1``) is safe;
      * **no Tier-3 sections were detected** — an all-Tier-3 config (e.g.
        a firewall-only ruleset) already carries its own honest "detected
        in source but not translated" signal via
        ``dropped_tier3_sections``, so it is a *recognized* (if
        untranslatable) input, not a rejection.  A row that names a
        statement the parser LEFT OUT (``inactive: ...``, see
        ``_tier3_detection.is_left_out_row``) is not such a section: the
        Junos parser names a deactivated path whether or not any handler
        would have read a line under it, so ``hello world`` / ``set foo
        bar`` / ``deactivate foo`` had a row and was ``completed`` with
        nothing in it.  Nor is the row that counts lines that begin with
        no command the parser knows (``_tier3_detection.is_no_command_row``,
        the OS10, EOS, NX-OS, AOS-CX, IOS XR, AOS-S and IOS-XE CLI
        parsers', the RouterOS parser's for lines in no menu, the
        FortiOS parser's for statements in no config block, made by
        ``_tier3_detection.no_block_row``, and for ``next`` and ``end``
        lines that close nothing, made by
        ``_tier3_detection.closes_nothing_row``, the VyOS parser's for
        lines in no configuration node, made by
        ``_tier3_detection.no_node_row``, and the Junos parser's for
        lines in no hierarchy level, made by
        ``_tier3_detection.no_level_row``), nor the OS10 parser's row
        for indented lines in no stanza, made by
        ``_tier3_detection.in_no_stanza_row``: any text that is not a
        config gives it.

    Mirrors the UI's ``isEmptyCompleted`` zero-path test, plus the Tier-3
    exemption so the backend signal is at least as precise as the banner.

    Only applies to a real :class:`CanonicalIntent` tree: the internal
    ``mock`` reference codec and ad-hoc test stubs return a plain ``dict``
    by design (a deliberate no-op parse, not a parse that "recognized
    nothing"), so they are never flagged — same non-canonical guard the
    port-name orchestrator uses.
    """
    # Lazy import — mirrors translate_port_names' non-canonical guard and
    # avoids any import-time coupling from this codec-agnostic orchestrator.
    from ..migration.canonical.intent import CanonicalIntent

    if not isinstance(tree, CanonicalIntent):
        return False
    if not (raw_text or "").strip():
        return False
    if not all(
        is_left_out_row(label) or is_no_command_row(label)
        for label in job.dropped_tier3_sections
    ):
        return False
    report = job.validation
    if report is None:
        return False
    return not (
        report.supported_paths
        or report.lossy_paths
        or report.unsupported_paths
    )


def _hold(job: MigrationJob, message: str) -> None:
    """Make the finished *job* ``partial`` for the reason *message*, or
    say it beside the reason it is ``partial`` for already."""
    if job.status == MigrationJobStatus.completed:
        job.status = MigrationJobStatus.partial
        job.error = message
    else:
        job.error = f"{job.error} {message}" if job.error else message


def run_plan(
    source: CodecBase,
    target: CodecBase,
    raw_text: str,
    transforms: list[TransformCallable] | None = None,
    transform_specs: list[TransformSpec] | None = None,
    force: bool = False,
) -> MigrationJob:
    """Execute parse → transform → validate → render against *raw_text*.

    Returns a fully-populated :class:`MigrationJob` regardless of
    outcome — successful runs reach ``completed``; any stage failure
    moves the job to ``failed`` with the error captured in ``.error``.
    A run that rendered is ``partial`` instead when the validation
    report blocks, when nothing of the input was recognised, when a
    secret was left out for the characters it holds, or when the
    target's :meth:`~netcanon.migration.codecs.base.CodecBase.render_warnings`
    says it leaves a record out or writes it otherwise than it
    stands, or its renderer writes a review line for what it leaves
    out or writes otherwise
    (:func:`netcanon.migration._said.said_while_rendering`);
    ``.error`` then says why.
    A config that asks for more than the limits in force allow is a
    ``failed`` job too, with ``.refusal`` set and an ``.error`` that
    begins ``refused:`` (:mod:`netcanon.migration.limits`).

    Cross-device-class guard:
        Before parsing, :func:`check_class_compat` is called.  If the
        source and target adapters declare disjoint ``device_classes``
        (e.g. ``switch`` vs ``firewall``) the job immediately fails
        with ``error`` describing the mismatch.  Callers can pass
        ``force=True`` to skip the guard — deliberately cross-class
        experiments are legit, but the default refuses them because
        the resulting render is almost always nonsense.

    Args:
        source: Adapter used to parse the input.
        target: Adapter used to render the output.
        raw_text: Raw config text from *source*.  In Phase 1+ this
            slot is fed by the existing collectors layer, matching
            the backup engine's design.
        transforms: Ordered list of callables to apply between parse
            and validate.  Defaults to an empty list.
        transform_specs: Serialisable record of what was applied,
            stored on the ``MigrationJob``.  Expected to correspond
            1:1 with *transforms*; callers that care about
            reproducibility should pass both.
        force: Skip the cross-device-class guard.  Default ``False``.

    Returns:
        A :class:`MigrationJob` in a terminal state.
    """
    job = MigrationJob(
        source_codec=source.name,
        target_codec=target.name,
        transforms=transform_specs or [],
    )

    logger.debug(
        "run_plan %s: entry %s → %s (raw=%d bytes, transforms=%d, force=%s)",
        job.id[:8],
        source.name,
        target.name,
        len(raw_text),
        len(transforms or []),
        force,
    )

    # Stage 0 — device-class compatibility guard.  Runs BEFORE parse
    # so a mismatched pair fails instantly without spending any
    # collector or parser time.
    class_compat = check_class_compat(source, target)
    if not class_compat.compatible and not force:
        job.status = MigrationJobStatus.failed
        job.error = (
            "Device-class guard refused migration: "
            + " ".join(class_compat.reasons)
            + " Pass force=True to override (NOT recommended)."
        )
        job.completed_at = datetime.now(UTC)
        # WARNING rather than ERROR — the guard working as designed
        # isn't a system fault; operator may have legitimately made
        # a picker mistake the UI surfaces back to them.  Logs give
        # ops a breadcrumb when customer tickets reference "my
        # translation refused" without detail.
        logger.warning(
            "run_plan %s: device-class guard refused %s → %s: %s",
            job.id[:8], source.name, target.name,
            " ".join(class_compat.reasons),
        )
        return job

    # Stage 0b — scope advisory.  A NOTICE, not a gate: it never refuses and
    # never changes job.status.  Kept separate from the guard above because
    # that function's `warn` severity is already claimed by "an adapter
    # declared no device_classes", which is a different statement entirely.
    scope_advisory = check_scope_advisory(source, target)
    if scope_advisory is not None:
        job.scope_advisories.extend(scope_advisory.reasons)

    # The secrets left out for holding a line break or a control
    # character (Stage 3), which hold the job `partial`.
    secrets: list[str] = []
    # What the target leaves out or writes otherwise (Stage 5),
    # which holds the job `partial` too.
    target_said: list[str] = []
    try:
        # Stage 2 — parse
        job.status = MigrationJobStatus.parsing
        logger.debug("run_plan %s: stage=parse", job.id[:8])
        tree = source.parse(raw_text)
        # An account the source holds disabled is left out, with a row,
        # unless the target writes it back disabled: before anything
        # below reads the tree (`netcanon.migration._disabled_accounts`).
        tree = without_disabled_accounts(tree, target.writes_disabled_user)
        # An account whose role limits it is no administrator of another
        # platform, whatever level is beside the role
        # (`netcanon.migration._roles`).
        tree = with_admins_only_where_the_role_is_one(tree, target)
        # Surface parser-detected Tier-3 stanza headers onto the job so
        # the migrate page's "Detected in source but not translated"
        # banner can render.  Notification-only — never read by render
        # or transforms (the field is a list[str] of human-readable
        # labels, not canonical config data).
        job.dropped_tier3_sections = list(
            getattr(tree, "dropped_tier3_sections", []) or []
        )
        # A target whose VLAN has only a name is given a VLAN's label
        # as its name where the name is only an interface's -- an
        # interface of the tree as it was parsed, read here: the port
        # translator (a transform) renames that interface, and the name
        # then matches nothing (``_vlan_labels``).  The label is moved
        # after the transforms, since the translator finds the VLAN of a
        # VLAN device by the name the parser gave the VLAN, which is the
        # device's (OPNsense ``vlan0.5`` of tag 10 is VLAN 10).
        parsed_names = frozenset(
            getattr(iface, "name", "") for iface in getattr(tree, "interfaces", ())
        )

        note_what_is_no_port(
            getattr(tree, "interfaces", ()), lambda name: source.classify_port_name(name).kind,
        )

        # Stage 3 — transforms
        job.status = MigrationJobStatus.transforming
        logger.debug(
            "run_plan %s: stage=transform (%d transform(s))",
            job.id[:8], len(transforms or []),
        )
        for fn in transforms or []:
            tree = fn(tree)
        if getattr(target, "vlans_have_only_a_name", False):
            tree = vlan_labels_as_names(tree, interface_names=parsed_names)
        # Every value on one line, said where: a renderer puts a value
        # into its line as it stands, so the text after a line break
        # is a command of its own.  After the transforms, which put an
        # operator's values into the tree (`netcanon.migration._one_line`).
        # A secret first: with a space in it, it is another secret, so
        # one that holds a break or a control character is left out.
        secrets = secrets_left_out(tree)
        job.warnings.extend(secrets)
        job.warnings.extend(said(where) for where in one_line_each(tree))
        # And with no control character, which a terminal acts on.
        job.warnings.extend(
            said_of_a_control_character(where) for where in text_only_each(tree)
        )
        # Two accounts merged by a rename are disabled where one is, with
        # one password of the two, which the target may not take: such an
        # account is left out as the others were, and its row is the job's.
        gated = without_disabled_accounts(tree, target.writes_disabled_user)
        if gated is not tree:
            tree = gated
            job.dropped_tier3_sections = list(tree.dropped_tier3_sections)
        # What only the source's applied groups state is lost where the
        # target does not write their lines back.
        job.dropped_tier3_sections.extend(
            rows_of_what_is_lost(tree, lambda settled: target.statements_of_the_groups(settled))
        )
        # An interface that takes its address from the network has none
        # where the target writes no client for it.  A tree that is not
        # the canonical one has no interfaces to ask about.
        job.dropped_tier3_sections.extend(
            rows_of_clients_left_out(getattr(tree, "interfaces", ()), target.clients_left_out)
        )
        # A management port of Junos that a statement may move to another
        # routing table, and it is not known whether it does.
        job.dropped_tier3_sections.extend(rows_of_ports_it_may_move(
            getattr(tree, "interfaces", ()), getattr(tree, "source_vendor", ""), target.name,
        ))
        # A port that states a switched port and a routed one is written
        # as both.  After every map: one that drops the port settles it.
        in_both_layers = rows_of_ports_in_both_layers(
            getattr(tree, "interfaces", ()), getattr(tree, "routing_instances", ()), source.name,
        )
        job.dropped_tier3_sections.extend(in_both_layers)
        # A VLAN the source has out of service forwards in the output of a
        # target that has no form for it.
        left_in_service: list[str] = []
        if not getattr(target, "writes_vlans_out_of_service", False):
            left_in_service = rows_of_vlans_left_in_service(getattr(tree, "vlans", ()))
            job.dropped_tier3_sections.extend(left_in_service)
        # A server that says who can log in and is in no output.
        login_servers = login_servers_row(
            job.dropped_tier3_sections, getattr(tree, "_of_no_login_server", ()),
        )
        job.dropped_tier3_sections.extend(login_servers)

        # Stage 4 — validate
        job.status = MigrationJobStatus.validating
        logger.debug("run_plan %s: stage=validate", job.id[:8])
        # Pass the source adapter so the validator can walk adapter-
        # specific tree shapes via ``CodecBase.iter_xpaths``.
        job.validation = validate_against(tree, target, source=source)

        # Stage 5 — render
        job.status = MigrationJobStatus.rendering
        logger.debug("run_plan %s: stage=render", job.id[:8])
        # What the target leaves out for a reason of its own, said as
        # the job's warnings (an AOS-S switch holds one manager and one
        # operator account): the renderer itself returns text only.
        # And each SNMP community the target leaves out because the
        # source lets only the hosts it lists query it
        # (`netcanon.migration._snmp_clients`), whatever the codec's own
        # warnings ask.  And each parent of a VLAN interface the target
        # has no form for, where no port carries the VLAN either
        # (`netcanon.migration._vlan_parents`).
        target_said = [
            *target.render_warnings(tree),
            *restricted_communities_said(tree, target.writes_snmp_clients_of),
            *vlan_parents_lost(tree, target),
        ]
        job.warnings.extend(target_said)
        # And what the renderer decides line by line -- a value the
        # target does not read as one value, a VRRP group of another
        # protocol, a trunk it has no word for: each review line it
        # writes for a loss is said as it is made.
        # The rows are the parents it took for VLANs (`codecs._chosen_parents`).
        with said_while_rendering() as rewritten, rows_while_rendering() as parents_taken:
            job.rendered = target.render(tree)
        job.warnings.extend(rewritten)
        job.dropped_tier3_sections.extend(parents_taken)
        target_said = [*target_said, *rewritten]
        # And each account the output carries with an MD5 crypt
        # password: a weak hash, to be reset on the device.  Read from
        # the output, which is the only place that says the account
        # was carried (`netcanon.migration._user_secrets`).  A warning
        # and not a status: the account is written as the source
        # states it, so it is not in ``target_said``, which holds the
        # job ``partial`` for a record left out or written otherwise.
        job.warnings.extend(weak_hash_warnings(
            getattr(tree, "local_users", None) or [],
            job.rendered,
            target.local_user_target_label or target.name,
        ))
        # And what the target has to say of an output that lost nothing.
        # A warning and not a status, as above.
        job.warnings.extend(target.notices(tree))

    except LimitExceeded as exc:
        # Not a fault and not a parse failure: the config was read and
        # is more than this server is set to take.  The words say what
        # was large, how large and the limit; ``refusal`` is the same
        # as data.  (Never "parse failed": the migrate page offers
        # "did you mean another vendor?" for that beginning.)
        job.status = MigrationJobStatus.failed
        job.error = f"refused: {exc}"
        job.refusal = Refusal(**exc.as_dict())
        # A refusal at render comes after validation, whose report has
        # a path for every membership: megabytes about a config that
        # was not translated.  The answer to "too large" is small.
        job.validation = None
        # Counts and the names of limits only.  What the refusal
        # quotes from the config (a range, a port name) goes to the
        # client and never to a log.
        logger.warning(
            "run_plan %s: refused %s -> %s in stage %s: %s limit of the "
            "%s limits (asked %s, limit %s, counted over %d)",
            job.id[:8], source.name, target.name, exc.stage or "none",
            exc.kind, exc.profile, exc.asked, exc.cap, exc.lists,
        )
    except ParseError as exc:
        job.status = MigrationJobStatus.failed
        job.error = f"parse failed: {exc}"
        logger.exception(
            "run_plan %s: parse failed for %s → %s",
            job.id[:8], source.name, target.name,
        )
    except RenderError as exc:
        job.status = MigrationJobStatus.failed
        job.error = f"render failed: {exc}"
        logger.exception(
            "run_plan %s: render failed for %s → %s",
            job.id[:8], source.name, target.name,
        )
    except Exception as exc:
        # Preserve the stage the job was in at the moment of failure —
        # ``job.status`` holds the in-progress enum when the exception
        # fires, so capture it BEFORE reassigning to ``failed``.
        failing_stage = job.status.value
        job.status = MigrationJobStatus.failed
        job.error = f"unexpected error in stage {failing_stage}: {exc}"
        logger.exception(
            "run_plan %s: unexpected error in stage=%s for %s → %s",
            job.id[:8], failing_stage, source.name, target.name,
        )
    else:
        # Terminal success: three-way outcome — completed when the
        # render is safe to deploy, partial when the target adapter
        # reports a block-level lossy / unsupported path that survived
        # the run.
        if job.validation and job.validation.severity == "block":
            # Tree was rendered but the target can't faithfully consume
            # it.  Still a terminal state, but clearly flagged.
            job.status = MigrationJobStatus.partial
            job.error = (
                "Render completed but target adapter reported unsupported "
                "or error-level lossy paths — output may not be safe to "
                "deploy as-is."
            )
        elif _input_not_recognized(raw_text, tree, job):
            # Whole-input rejection (audit 65f9c01 T0-2): non-trivial
            # input parsed to an empty tree — the source vendor almost
            # certainly doesn't match the input.  Surfacing this as
            # `partial` (not `completed`) makes the API / automation
            # contract honest, matching the UI's empty-result banner.
            job.status = MigrationJobStatus.partial
            missing = missing_line_said(job.dropped_tier3_sections)
            job.error = (
                f"Nothing was translated: {missing}. Nothing else was "
                "recognized: if the text is not a config of the source "
                "vendor chosen, choose the vendor it is from."
            ) if missing else (
                "No source constructs were recognized: the input is "
                "non-empty but parsed to an empty configuration (0 "
                "supported / lossy / unsupported paths) and rendered only "
                "a bare scaffold. The selected source vendor most likely "
                "does not match the input format — treat this as a failed "
                "translation, not a clean result."
            )
            if job.dropped_tier3_sections and not missing:
                # Every row names statements that were left out.  The
                # rows are not counted here: one row may stand for
                # several statements, and the last for all the rest.
                job.error += (
                    " All that was read is statements the source held "
                    "and did not run; they are listed, and nothing else "
                    "was recognized."
                )
        else:
            job.status = MigrationJobStatus.completed
        if target_said:
            # A record the target leaves out, or writes otherwise
            # than the source states it, is in no validation
            # report: the report is made from the tree, before the
            # renderer decides.  A warning is not a status.
            message = (
                f"The target left out {len(target_said)} record(s), or "
                "wrote them otherwise than the source states them, "
                "for a reason of its own; the job's warnings name "
                "each."
            )
            _hold(job, message)
        if secrets:
            # A secret left out is a loss the output does not show.
            message = (
                f"{len(secrets)} secret(s) held a line break or a control "
                "character and were left out with what they compose; the "
                "job's warnings name each place."
            )
            _hold(job, message)
        held = sum(map(holds_the_job, job.dropped_tier3_sections)) - sum(
            map(len, (left_in_service, in_both_layers, login_servers))
        ) - (guessed := sum(map(holds_the_job, parents_taken))) - (
            filters := sum(map(is_a_filter_row, filter(holds_the_job, job.dropped_tier3_sections)))
        )
        if held:
            # Ports, addresses or routes a parser left out, or addresses that are
            # written where the source does not have them: the tree has
            # nothing the validation report could list, and a row is not a status.
            _hold(job, (
                "The output does not hold every interface, every interface's "
                "addresses or every static route as the source has them; "
                f"{held} row(s) of what was not translated say what is "
                "missing, and why."
            ))
        if filters:
            _hold(job, filters_lost(filters))
        if left_in_service:
            _hold(job, (
                "The source has VLANs out of service that the output does not; "
                f"{len(left_in_service)} row(s) of what was not translated name them."
            ))
        if in_both_layers:
            _hold(job, (
                "The source sets a port up both as a switched and as a routed port; "
                f"{len(in_both_layers)} row(s) of what was not translated name each."
            ))
        if guessed:
            _hold(job, (
                "The output has VLANs on a port the source does not tag them on; "
                "a row of what was not translated names the port and the VLANs."
            ))
        if login_servers:
            _hold(job, (
                "The source asks login servers (RADIUS, TACACS+ or LDAP) that the "
                "output does not have; a row of what was not translated names the statements."
            ))

    job.completed_at = datetime.now(UTC)
    logger.debug(
        "run_plan %s: terminal status=%s (rendered=%d bytes, "
        "validation=%s)",
        job.id[:8],
        job.status.value,
        len(job.rendered or ""),
        job.validation.severity if job.validation else "n/a",
    )
    return job


def run_plan_with_overrides(  # noqa: C901
    source: CodecBase,
    target: CodecBase,
    raw_text: str,
    port_rename_map: dict[str, str | None] | None = None,
    vlan_rename_map: dict[int, int | None] | None = None,
    local_user_rename_map: dict[str, str | None] | None = None,
    snmp_community_rename_map: dict[str, str | None] | None = None,
    snmpv3_user_rename_map: dict[str, str | None] | None = None,
    transforms: list[TransformCallable] | None = None,
    transform_specs: list[TransformSpec] | None = None,
    force: bool = False,
) -> MigrationJob:
    """Extended pipeline with user-override support for multiple
    canonical categories.

    Shared engine for every per-pane override surface (ports, VLANs,
    local_users, snmp_community, snmpv3_user — all shipped).  Each
    per-pane API endpoint in :mod:`netcanon.api.routes.migration`
    reaches this function with its category's override map and the
    request's port map populated; the other categories' params
    default to None (no-op).  It is reached through
    :func:`run_plan_with_checked_names`, or :func:`run_plan_with_models`
    when the request declares both devices: this function's own
    status says nothing of what the port translator did, and those
    two read the finished run for it.

    Current category support:
      * ``port_rename_map`` — see
        :func:`netcanon.migration.canonical.port_names.build_port_rename_transform`.
      * ``vlan_rename_map`` — see
        :func:`netcanon.migration.canonical.vlan_names.build_vlan_rename_transform`.
      * ``local_user_rename_map`` — see
        :func:`netcanon.migration.canonical.local_user_names.build_local_user_rename_transform`.
      * ``snmp_community_rename_map`` — see
        :func:`netcanon.migration.canonical.snmp_names.build_snmp_community_rename_transform`.
      * ``snmpv3_user_rename_map`` — see
        :func:`netcanon.migration.canonical.snmpv3_user_names.build_snmpv3_user_rename_transform`.

    Planned future-commit categories: see
    `docs/v0.2.0-planning/` for the active backlog of additional
    per-pane override surfaces (NTP / DNS / syslog / RADIUS / SNMP
    trap-host).  Listing inline here drifts every release; the
    planning folder is the canonical source.

    Cross-device-class guard + validate stage are unchanged from
    :func:`run_plan`; this function composes the override transforms
    AHEAD of any caller-supplied transforms so overrides are the
    first thing that happens to the parsed tree.

    Frozen-signatures rule: this signature is one of the three the
    freeze guard pins
    (``tests/unit/migration/test_pipeline_signature_freeze.py``),
    with :func:`run_plan` and :func:`run_plan_with_rename`.  A new
    override category is one more optional parameter with default
    None — backwards compatible for every caller, and a deliberate
    edit of that guard in the same change.  Any other behaviour goes
    on a new function.

    Args:
        source: Source codec.
        target: Target codec.
        raw_text: Source-vendor config text.
        port_rename_map: Optional source-name → target-name override
            map.  Entries win over the auto-heuristic.  ``{}`` engages
            the auto-heuristic with no explicit overrides (what the UI
            sends when the operator opened a rename pane but customised
            nothing, and what ``POST /plan`` passes by default so a plain
            translation renders native target-vendor names).  ``None``
            does NOT run the port-name translator at all — verbatim
            source names, the legacy :func:`run_plan` behaviour (see the
            ``if port_rename_map is not None`` guard below).
        vlan_rename_map: Optional source_vlan_id → target_vlan_id
            override map.  Same None-vs-{} sentinel semantics as
            ``port_rename_map``.  Entries with ``None`` values drop
            the VLAN entirely + detach every referring interface.
            Collisions (two source IDs → same target ID) trigger
            merge-by-union of port memberships.  A VLAN's routed
            interface moves, is merged or is dropped with it, under the
            name the target has for it, and so does a sub-interface on
            a target that names one by its tag
            (``translate_vlan_ids``).
        local_user_rename_map: Optional source_name → target_name
            override map for :class:`CanonicalLocalUser.name`.
            Same None-vs-{} sentinel semantics.  ``None`` values
            drop the user entirely.  Collisions merge on highest
            privilege_level with the role beside it + first-wins hash.
        snmp_community_rename_map: Optional source_community →
            target_community override map for the string of each
            of :attr:`CanonicalSNMP.communities`.  ``None`` value
            leaves that community out.
        snmpv3_user_rename_map: Optional source_name → target_name
            override map for :attr:`CanonicalSNMPv3User.name`
            (USM securityName).  Fifth per-pane category.  ``None``
            values drop the user entirely; collisions merge on
            first-wins.  Auth / priv keys + group + engine_id
            follow the renamed record; keys are never combined
            across users.
        transforms: Additional transforms applied AFTER all override
            transforms.
        transform_specs: Serialisable transform record.
        force: Skip the cross-device-class guard.

    Returns:
        :class:`MigrationJob` with ``rendered`` on success.  Per-
        category outcome fields are populated when their override
        was engaged:
          * ``port_renames`` / ``port_drops`` / ``warnings`` when
            ``port_rename_map is not None``.
          * ``vlan_renames`` / ``vlan_drops`` / ``warnings`` when
            ``vlan_rename_map is not None``.
          * ``local_user_renames`` / ``local_user_drops`` /
            ``warnings`` when ``local_user_rename_map is not None``.
          * ``snmp_community_renames`` / ``snmp_community_drops`` /
            ``warnings`` when
            ``snmp_community_rename_map is not None``.
          * ``snmpv3_user_renames`` / ``snmpv3_user_drops`` /
            ``warnings`` when ``snmpv3_user_rename_map is not None``.

        Capture-only fields always populate (all are needed by
        the Tier-3 rename modal even when no overrides engaged):
          * ``source_vlans`` — VLAN IDs as parsed from source
            config, before any rewrites.
          * ``source_local_users`` — local-user names as parsed
            from source config, before any rewrites.
          * ``source_snmp_communities`` — the community strings
            from source config, in order, before any rewrites, and
            ``source_snmp_community``, the first of them.  Empty
            when the source config has no SNMP block or a bare
            SNMP block without a community configured.
          * ``source_snmpv3_users`` — SNMPv3 USM user names as
            parsed from source config, before any rewrites.  Empty
            list when the source config had v1/v2c only.
          * ``source_hostname`` — canonical hostname, feeds the
            modal's localStorage ack key.
          * ``source_ports`` — hardware port names the source config
            references, whether or not any rename touched them, as
            far as the source codec can tell a port from a logical
            interface (see ``collect_hardware_port_names``).
          * ``source_other_names`` — the names
            ``collect_port_names`` finds that ``source_ports`` does
            not hold, in first-seen order.
    """
    # Lazy imports to avoid circular dependency at module import time
    # (these modules import CodecBase; this module imports CodecBase).
    from ..migration.canonical.intent import CanonicalIntent
    from ..migration.canonical.local_user_names import (
        build_local_user_rename_transform,
    )
    from ..migration.canonical.port_names import (
        _own_name,
        build_port_rename_transform,
        collect_hardware_port_names,
        collect_port_names,
        stated_sub_interfaces,
    )
    from ..migration.canonical.snmp_names import (
        build_snmp_community_rename_transform,
    )
    from ..migration.canonical.snmpv3_user_names import (
        build_snmpv3_user_rename_transform,
    )
    from ..migration.canonical.vlan_names import build_vlan_rename_transform
    from ..migration.port_mapping import what_went_lines

    # Summarise which categories the caller opted into BEFORE any
    # transforms run so a subsequent failure has a breadcrumb for
    # "what was the operator actually trying to do?".  None = not
    # engaged; {} = engaged with auto-heuristic only; {k: v, ...} =
    # explicit overrides.
    engaged_categories: dict[str, int | str] = {}
    if port_rename_map is not None:
        engaged_categories["port"] = len(port_rename_map) or "auto"
    if vlan_rename_map is not None:
        engaged_categories["vlan"] = len(vlan_rename_map) or "auto"
    if local_user_rename_map is not None:
        engaged_categories["local_user"] = (
            len(local_user_rename_map) or "auto"
        )
    if snmp_community_rename_map is not None:
        engaged_categories["snmp_community"] = (
            len(snmp_community_rename_map) or "auto"
        )
    if snmpv3_user_rename_map is not None:
        engaged_categories["snmpv3_user"] = (
            len(snmpv3_user_rename_map) or "auto"
        )
    logger.debug(
        "run_plan_with_overrides: %s → %s engaged=%s",
        source.name, target.name,
        engaged_categories or "none (capture-only)",
    )

    override_transforms: list[TransformCallable] = []
    rename_result = None
    vlan_result = None
    local_user_result = None
    snmp_result = None
    snmpv3_user_result = None

    # Capture-first transform — snapshots the post-parse canonical
    # tree's VLAN IDs + local-user names + hostname for the UI's
    # rename modal BEFORE any user overrides rewrite them.  The
    # result flows back onto the job via source_* fields so each
    # rename pane can enumerate every entity the operator could
    # rewrite/drop, and so localStorage persistence keys stay
    # stable across page reloads.
    captured: dict[str, Any] = {
        "vlan_ids": [],
        "local_user_names": [],
        "hostname": "",
        "snmp_communities": [],
        "snmpv3_user_names": [],
        "ports": [],
        "other_names": [],
    }

    def _capture_source_shape(tree: Any) -> Any:
        # Duck-typed access — mock adapters produce plain dicts that
        # don't have ``.vlans``; canonical trees do.  Either way we
        # fall through with empty defaults rather than crashing.
        vlans = getattr(tree, "vlans", None) or []
        captured["vlan_ids"] = [getattr(v, "id", None) for v in vlans]
        captured["vlan_ids"] = [i for i in captured["vlan_ids"] if i is not None]
        users = getattr(tree, "local_users", None) or []
        captured["local_user_names"] = [
            getattr(u, "name", "") for u in users
        ]
        captured["local_user_names"] = [
            n for n in captured["local_user_names"] if n
        ]
        captured["hostname"] = getattr(tree, "hostname", "") or ""
        snmp = getattr(tree, "snmp", None)
        captured["snmp_communities"] = [
            c.community
            for c in (getattr(snmp, "communities", []) or [])
            if getattr(c, "community", "")
        ] if snmp is not None else []
        # SNMPv3 user names — drives the v3 rename pane's
        # enumeration.  Empty list when source had v1/v2c only
        # or no SNMP block at all.
        v3 = (
            getattr(snmp, "v3_users", []) or []
        ) if snmp is not None else []
        captured["snmpv3_user_names"] = [
            getattr(u, "name", "") for u in v3
        ]
        captured["snmpv3_user_names"] = [
            n for n in captured["snmpv3_user_names"] if n
        ]
        # Hardware port names -- every one, including a port that will
        # keep its name (which `port_renames` never records).  Only a
        # real canonical tree has the structure to enumerate.
        if isinstance(tree, CanonicalIntent):
            captured["ports"] = collect_hardware_port_names(
                tree, classify=getattr(source, "classify_port_name", None),
                fold=not getattr(source, "port_names_case_sensitive", False),
            )
            # And every other name the translator rewrites: between
            # two configs of one codec no rename changes one and no
            # warning quotes one, so nothing else on the job says
            # the config has it.
            hardware = set(captured["ports"])
            captured["other_names"] = [
                name for name in collect_port_names(tree) if name not in hardware
            ]
            # Each interface's own addresses, before any entry
            # renames or drops it: what an entry the output does
            # not show is found by (_entries_not_shown).
            own: dict[str, set[str]] = {}
            for iface in tree.interfaces:
                if iface.name:
                    own.setdefault(iface.name, set()).update(
                        _addresses_of(iface),
                    )
            captured["addresses"] = {
                name: held for name, held in own.items() if held
            }
            captured["stated_units"] = {
                name: port for name, (port, _unit) in stated_sub_interfaces(tree).items()
            }
        return tree

    override_transforms.append(_capture_source_shape)

    # Port-rename category.  Engaged when the caller explicitly opts
    # in by passing a dict (even an empty one).  None means "don't
    # run the translator at all" — legacy run_plan behaviour.
    if port_rename_map is not None:
        rename_transform, rename_result = build_port_rename_transform(
            source, target, rename_map=port_rename_map
        )
        override_transforms.append(rename_transform)

    # VLAN-rename category.  Same None-vs-dict sentinel semantics.
    # Runs AFTER port rename so port-name rewrites don't have to
    # worry about VLAN-ID references still changing underneath them.
    if vlan_rename_map is not None:
        vlan_transform, vlan_result = build_vlan_rename_transform(
            rename_map=vlan_rename_map,
            interface_name=lambda vlan_id: _own_name(target, vlan_id),
            named_by_tag=getattr(target, "units_are_named_by_their_tag", False),
        )
        override_transforms.append(vlan_transform)

    # Local-user-rename category.  Same None-vs-dict sentinel.
    # Ordering is independent of ports/VLANs — usernames don't
    # reference either — so this can run at any point.  Placing
    # it last in the override chain keeps the ordering invariant
    # documented in the docstring stable (ports → vlans → users).
    if local_user_rename_map is not None:
        local_user_transform, local_user_result = (
            build_local_user_rename_transform(
                rename_map=local_user_rename_map,
            )
        )
        override_transforms.append(local_user_transform)

    # SNMP-community rename category.  Same None-vs-dict sentinel.
    # Like local-users, independent of the other categories — SNMP
    # config doesn't reference ports or VLANs or users.  Ordering
    # invariant: ports → vlans → users → snmp_community → snmpv3_user.
    if snmp_community_rename_map is not None:
        snmp_transform, snmp_result = (
            build_snmp_community_rename_transform(
                rename_map=snmp_community_rename_map,
            )
        )
        override_transforms.append(snmp_transform)

    # SNMPv3 user-name rename category.  Independent of every other
    # category — v3 users don't reference ports / VLANs / local
    # users / community.  Placed last in the override chain
    # (consistent extension point — future ntp_server_rename_map
    # etc. append here).
    if snmpv3_user_rename_map is not None:
        snmpv3_user_transform, snmpv3_user_result = (
            build_snmpv3_user_rename_transform(
                rename_map=snmpv3_user_rename_map,
            )
        )
        override_transforms.append(snmpv3_user_transform)

    combined_transforms = override_transforms + list(transforms or [])

    job = run_plan(
        source=source,
        target=target,
        raw_text=raw_text,
        transforms=combined_transforms,
        transform_specs=transform_specs,
        force=force,
    )

    # Attach per-category outcomes AFTER run_plan so the job carries
    # what actually happened even when a later stage (validate/render)
    # failed — operators want to see the override decisions that led
    # up to the failure.
    if rename_result is not None:
        if rename_result.applied:
            job.port_renames = dict(rename_result.applied)
        if rename_result.warnings:
            # Extend rather than replace — future stages might push
            # warnings of their own.
            job.warnings.extend(rename_result.warnings)
        if rename_result.dropped:
            job.port_drops = list(rename_result.dropped)
        # Not a field of the job: whichever entry reads the finished
        # run decides what a name left as it was means for the status.
        # A name the config only refers to (a route's interface, a
        # pool's) is one as much as a name it configures: either way
        # the output has it under the source's name.
        job._untranslated = [
            *rename_result.untranslated,
            *rename_result.untranslated_references,
        ]
        # Nor are the units it sent after their port with no tag.
        job._untagged = dict(rename_result.untagged)
        job._gave_way = list(rename_result.gave_way)
        # Nor is a VLAN interface under a name of no VLAN: an entry the
        # output does not show (:func:`_entries_not_shown`).
        job._of_no_vlan = dict(rename_result.of_no_vlan)
        job._of_another_vlan = dict(rename_result.of_another_vlan)
        job._off_their_vlan = list(rename_result.off_their_vlan)
        # Nor is what went with the names dropped: the plan says it
        # where devices are declared, the job's warnings where not.
        job._taken_with_drops = rename_result.taken

    if vlan_result is not None:
        if vlan_result.applied:
            job.vlan_renames = dict(vlan_result.applied)
        if vlan_result.warnings:
            job.warnings.extend(vlan_result.warnings)
        if vlan_result.dropped:
            job.vlan_drops = list(vlan_result.dropped)
        # What the dropped VLANs' interfaces took with them, which the
        # output cannot show.
        job.warnings.extend(what_went_lines(
            "vlan_rename", dropped="VLAN's interface", **vlan_result.taken.model_dump(),
        ))
        # A name an entry of the port map gave to one of them is in no
        # line of the output either: the VLAN map is applied after it.
        # Unquoted: the page reads a quoted name as a row of its table.
        job.warnings.extend(
            f"vlan_rename: the entry {name} -> {value.strip()} of the port map was "
            f"not used: VLAN {vlan_result.gone[value.strip()]} is dropped, and the "
            f"interface with it"
            for name, value in (port_rename_map or {}).items()
            if isinstance(value, str) and value.strip() in vlan_result.gone
        )
        # An interface whose VLAN the map made one with that of an
        # interface in another routing table is not in the output, and
        # nothing else says so where a program looks.  Nor for one that
        # was merged and lost what its hosts reach it by.
        job.dropped_tier3_sections.extend(vlan_result.left_out)
        job.dropped_tier3_sections.extend(vlan_result.lost_in_merge)
        job.warnings.extend(what_went_lines(
            "vlan_rename", dropped="interface",
            **vlan_result.taken_with_left_out.model_dump(),
        ))
        if vlan_result.left_out and job.rendered is not None:
            _hold(job, (
                f"{len(vlan_result.left_out)} interface(s) are left out: the "
                "VLAN map made their VLAN one with that of an interface in "
                "another routing table. The rows of what was not translated "
                "name them."
            ))
        if vlan_result.lost_in_merge and job.rendered is not None:
            _hold(job, (
                f"{len(vlan_result.lost_in_merge)} interface(s) that the VLAN "
                "map merged into another did not keep all they had. The rows "
                "of what was not translated say what is lost."
            ))
        # And where the map took each VLAN interface: ``port_renames``
        # says where the port translator did, before it.
        job._vlan_interfaces = dict(vlan_result.interfaces)

    if local_user_result is not None:
        if local_user_result.applied:
            job.local_user_renames = dict(local_user_result.applied)
        if local_user_result.warnings:
            job.warnings.extend(local_user_result.warnings)
        if local_user_result.dropped:
            job.local_user_drops = list(local_user_result.dropped)

    if snmp_result is not None:
        if snmp_result.applied:
            job.snmp_community_renames = dict(snmp_result.applied)
        if snmp_result.warnings:
            job.warnings.extend(snmp_result.warnings)
        if snmp_result.dropped:
            job.snmp_community_drops = list(snmp_result.dropped)

    if snmpv3_user_result is not None:
        if snmpv3_user_result.applied:
            job.snmpv3_user_renames = dict(snmpv3_user_result.applied)
        if snmpv3_user_result.warnings:
            job.warnings.extend(snmpv3_user_result.warnings)
        if snmpv3_user_result.dropped:
            job.snmpv3_user_drops = list(snmpv3_user_result.dropped)

    # Source-shape fields — ALWAYS populated when the capture ran
    # (which it did, unconditionally).  Empty lists are fine —
    # the UI handles that by showing each pane's empty state.
    job.source_vlans = list(captured.get("vlan_ids", []))
    job.source_local_users = list(captured.get("local_user_names", []))
    job.source_snmp_communities = list(captured.get("snmp_communities", []))
    job.source_snmp_community = (
        job.source_snmp_communities[0] if job.source_snmp_communities else ""
    )
    job.source_snmpv3_users = list(captured.get("snmpv3_user_names", []))
    job.source_hostname = captured.get("hostname", "") or ""
    job.source_ports = list(captured.get("ports", []))
    job.source_other_names = list(captured.get("other_names", []))
    job._stated_units = dict(captured.get("stated_units", {}))
    job._source_addresses = dict(captured.get("addresses", {}))

    # Post-run DEBUG summary — mirrors the per-category outcome
    # fields the UI will read.  Useful for post-hoc debugging when
    # a customer says "my rename didn't fire": the debug log shows
    # whether the override transform ran AND how many entries
    # actually applied.
    logger.debug(
        "run_plan_with_overrides %s: %s → %s captured "
        "vlans=%d users=%d snmp=%d v3_users=%d hostname=%r | applied "
        "ports=%d vlans=%d users=%d snmp=%d v3=%d | drops "
        "ports=%d vlans=%d users=%d snmp=%d v3=%d",
        job.id[:8],
        source.name, target.name,
        len(job.source_vlans),
        len(job.source_local_users),
        len(job.source_snmp_communities),
        len(job.source_snmpv3_users),
        job.source_hostname,
        len(job.port_renames),
        len(job.vlan_renames),
        len(job.local_user_renames),
        len(job.snmp_community_renames),
        len(job.snmpv3_user_renames),
        len(job.port_drops),
        len(job.vlan_drops),
        len(job.local_user_drops),
        len(job.snmp_community_drops),
        len(job.snmpv3_user_drops),
    )
    return job


def _pane_job_fields(category: str) -> tuple[str, str, str]:
    """The job's ``(source list, renames, drops)`` fields of a server
    pane's *category*: ``source_<c>_servers`` and the like for the
    servers, and the SNMP trap hosts' own names for them."""
    if category == "snmp_trap_hosts":
        return "source_snmp_trap_hosts", "snmp_trap_host_renames", "snmp_trap_host_drops"
    return f"source_{category}_servers", f"{category}_server_renames", f"{category}_server_drops"


class ServerOverrides:
    """The NTP-, DNS-, syslog-, RADIUS-server and SNMP trap-host panes
    of one request: the transforms that apply them, and :meth:`attach`,
    which puts what they did on the job.

    Built by :func:`server_rename_overrides`.  The categories came
    after the three entry points' signatures were frozen, so they do
    not join :func:`run_plan_with_overrides` as parameters: a caller
    hands :attr:`transforms` to the ``transforms`` every entry point
    already takes, and calls :meth:`attach` on the job it gets back.
    """

    def __init__(self, transforms: list[TransformCallable], captured: dict[str, list[str]],
                 results: dict[str, Any]) -> None:
        self.transforms = transforms
        self._captured = captured
        self._results = results

    def attach(self, job: MigrationJob) -> MigrationJob:
        """Put the source lists, the renames, the drops and the
        warnings of the last run on *job*, and return it.

        The source lists are put on every job that ran the transforms,
        engaged or not: a pane lists the servers before the operator
        has named one.  A job refused before its transforms ran keeps
        its empty defaults.
        """
        for category, servers in self._captured.items():
            setattr(job, _pane_job_fields(category)[0], list(servers))
        for category, result in self._results.items():
            _, renames, drops = _pane_job_fields(category)
            if result.applied:
                setattr(job, renames, dict(result.applied))
            if result.dropped:
                setattr(job, drops, list(result.dropped))
            job.warnings.extend(result.warnings)
        return job


def server_rename_overrides(
    ntp_server_rename_map: dict[str, str | None] | None = None,
    dns_server_rename_map: dict[str, str | None] | None = None,
    syslog_server_rename_map: dict[str, str | None] | None = None,
    radius_server_rename_map: dict[str, str | None] | None = None,
    snmp_trap_host_rename_map: dict[str, str | None] | None = None,
) -> ServerOverrides:
    """The NTP-, DNS-, syslog-, RADIUS-server and SNMP trap-host rename
    panes, as transforms.

    Sentinels as on every pane: ``None`` -- the category is not
    engaged and its list is only read; ``{}`` -- engaged, and nothing
    is renamed (a host has no heuristic); ``{src: tgt}`` and
    ``{src: None}`` -- a rename and a drop
    (:mod:`netcanon.migration.canonical.server_names`; the trap hosts
    by :mod:`netcanon.migration.canonical.trap_host_names`, which
    compares addresses in their canonical form and keeps every record
    of two addresses made one).

    The first transform reads every list before any is changed
    (``source_ntp_servers``, ``source_dns_servers``,
    ``source_syslog_servers``, ``source_radius_servers``,
    ``source_snmp_trap_hosts``), and of a RADIUS server or a trap host
    it reads the address and nothing else: no secret reaches the job
    by this way.  The transforms change nothing else,
    so a request with none of the maps renders as it did before the
    panes existed.

    Args:
        ntp_server_rename_map: ``{source: target | None}`` or ``None``.
        dns_server_rename_map: ``{source: target | None}`` or ``None``.
        syslog_server_rename_map: ``{source: target | None}`` or ``None``.
        radius_server_rename_map: ``{source_host: target_host | None}``
            or ``None``.
        snmp_trap_host_rename_map: ``{source_address: target_address |
            None}`` or ``None``.

    Returns:
        :class:`ServerOverrides`; pass its ``transforms`` to an entry
        point and call its ``attach`` on the job.
    """
    from ..migration.canonical.server_names import (
        SERVER_FIELDS,
        build_server_rename_transform,
        server_hosts,
    )
    from ..migration.canonical.trap_host_names import (
        build_trap_host_rename_transform,
        trap_host_addresses,
    )

    captured: dict[str, list[str]] = {}

    def capture(tree: Any) -> Any:
        # A transform may run twice for one request (the model path
        # translates again after it moves a clash): read afresh.
        for category in SERVER_FIELDS:
            captured[category] = server_hosts(tree, category)
        captured["snmp_trap_hosts"] = trap_host_addresses(tree)
        return tree

    transforms: list[TransformCallable] = [capture]
    results: dict[str, Any] = {}
    for category, rename_map in (
        ("ntp", ntp_server_rename_map),
        ("dns", dns_server_rename_map),
        ("syslog", syslog_server_rename_map),
        ("radius", radius_server_rename_map),
    ):
        if rename_map is None:
            continue
        transform, result = build_server_rename_transform(category, rename_map)
        transforms.append(transform)
        results[category] = result
    if snmp_trap_host_rename_map is not None:
        transform, result = build_trap_host_rename_transform(snmp_trap_host_rename_map)
        transforms.append(transform)
        results["snmp_trap_hosts"] = result
    return ServerOverrides(transforms, captured, results)


def run_plan_with_rename(
    source: CodecBase,
    target: CodecBase,
    raw_text: str,
    port_rename_map: dict[str, str | None] | None = None,
    transforms: list[TransformCallable] | None = None,
    transform_specs: list[TransformSpec] | None = None,
    force: bool = False,
) -> MigrationJob:
    """Port-rename-specific pipeline entry (legacy signature).

    Thin compatibility wrapper around :func:`run_plan_with_overrides`
    preserved so existing callers (the UI's ``POST /api/v1/migration/plan``
    path, integration tests, e2e suite, sample code in this repo's
    README) keep working unchanged.  New code should prefer
    :func:`run_plan_with_overrides` directly.

    Signature-frozen per AGENTS.md: dozens of tests and the main
    migration API route depend on the exact parameter shape.  Any
    parameter additions needed for multi-category overrides go on
    :func:`run_plan_with_overrides`, not here.

    See :func:`run_plan_with_overrides` for the canonical
    documentation of what port_rename_map does.

    Behaviour-preservation note: pre-P2C1 ``run_plan_with_rename``
    ALWAYS engaged the rename pipeline, regardless of whether the
    caller passed a rename map.  The new engine distinguishes
    ``None`` (don't engage) from ``{}`` (engage with no overrides);
    this wrapper normalises ``None`` → ``{}`` so existing callers
    (tests, the UI's ``POST /plan`` handler) keep getting the
    rename-aware behaviour they were written against.
    """
    return run_plan_with_overrides(
        source=source,
        target=target,
        raw_text=raw_text,
        port_rename_map=port_rename_map if port_rename_map is not None else {},
        transforms=transforms,
        transform_specs=transform_specs,
        force=force,
    )


def _shared_final_names(
    job: MigrationJob,
    rendered: Mapping[str, int],
    fold_source: bool,
    fold_target: bool,
    source: CodecBase | None = None,
) -> dict[str, list[str]]:
    """Names of the output that more than one source name ended on,
    each with those names, read from the finished run.

    Every name the port translator rewrites is looked at, logical
    ones included: with no device declared there is no pairing whose
    ports alone need protecting, and two loopbacks on one loopback
    are two interfaces written as one just the same.  Names are
    compared as each platform compares them
    (:func:`~netcanon.migration.port_mapping.fused_targets`).

    One thing that shares a name is not a second interface.  Junos
    refers to an interface with its unit, so a line names ``lo0.0``
    where the interface is configured as ``lo0``; the two are one
    interface, and end on one name on every target.  A name that is
    unit 0 of another name of its group is therefore left out of the
    group -- but never so far that the group has fewer names than the
    tree that was rendered has interfaces under the shared name: a
    tree that holds unit 0 as an interface of its own beside its port
    has two interfaces there, and they are counted.  (A VyOS ``vif 0``
    was one; it is left out now, 0 being no VLAN id.)
    A unit other than 0 is always counted: ``lo0.2`` is the loopback
    of a routing instance, and on ``Loopback0`` beside ``lo0`` it is
    two interfaces in one.

    A unit is on its port, whether or not the config has a line for
    the port (:func:`_ports_units_are_on`): a sub-interface of port 1
    beside an addressed port 0 that both end on ``Ethernet1`` is port
    1's VLAN on port 0, though ``Ethernet1.100`` is a name of its own.

    Nothing else is set aside, and nothing else needs to be.  A VLAN
    interface on a target that writes one from its VLAN (AOS-S) keeps
    its own name in the tree and shares it with nothing; a name the
    translator dropped reached no name at all.

    Args:
        job: The finished run.
        rendered: For each interface name of the tree that was
            rendered, compared as the target compares names, how many
            interfaces the tree holds under it.
        fold_source: Source names compare without regard to case.
        fold_target: Target names do.
        source: The source codec, whose classifier says which ports
            carry units (:func:`_carries_units`).
    """
    from ..migration.canonical.port_names import split_unit
    from ..migration.port_mapping import fused_targets, name_key

    names = [*job.source_ports, *job.source_other_names]
    renames = dict(job.port_renames)
    for port, on in _ports_units_are_on(
        names, job.port_renames, job.port_drops, fold_source, job._stated_units,
        source=source,
    ).items():
        names.append(port)
        if on != port:
            renames[port] = on
    shared: dict[str, list[str]] = {}
    groups = fused_targets(
        names, renames, job.port_drops,
        fold_source=fold_source, fold_target=fold_target,
    )
    for final, sources in groups.items():
        present = {name_key(name, fold_source) for name in sources}
        # Names beyond the interfaces the output has under this name:
        # only so many can be a second way of writing one of them.
        spare = len(sources) - rendered.get(name_key(final, fold_target), 0)
        counted: list[str] = []
        for name in sources:
            split = split_unit(name)
            if (
                spare > 0 and split is not None and not split[1].strip("0")
                and name_key(split[0], fold_source) in present
            ):
                spare -= 1
                continue
            counted.append(name)
        if len(counted) > 1:
            shared[final] = counted
    return shared


def _carries_units(codec: CodecBase, name: str) -> bool:
    """*codec*'s classifier reads *name* as a port that carries
    sub-interfaces (``UNIT_PARENT_KINDS``: a physical port, a breakout
    lane, an aggregate).  A classifier that cannot read it, or fails
    on it, says no: a Junos ``irb`` or ``vlan`` is the carrier of VLAN
    interfaces, and ``irb.100`` a unit of no port."""
    from ..migration.canonical.port_names import UNIT_PARENT_KINDS

    return _classified_kind(codec, name) in UNIT_PARENT_KINDS


def _port_of_unit(name: str, stated: Mapping[str, str]) -> str | None:
    """The source port the unit *name* rides on, or None if it is no
    unit: the port its config states (*stated*,
    ``MigrationJob._stated_units``), or else the port part of its
    name -- an OPNsense ``vlan0.10`` whose ``<if>`` is ``ixl0`` is on
    ``ixl0``, an IOS XR ``TenGigE0/0/0/1.100`` on ``TenGigE0/0/0/1``."""
    from ..migration.canonical.port_names import split_unit

    if name in stated:
        return stated[name]
    split = split_unit(name)
    return None if split is None else split[0]


def _ports_units_are_on(
    names: Iterable[str],
    port_renames: Mapping[str, str],
    port_drops: Iterable[str],
    fold_source: bool,
    stated: Mapping[str, str] | None = None,
    *,
    source: CodecBase | None = None,
) -> dict[str, str]:
    """For each unit among *names* whose port is not among them, the
    port and the name of the output the unit's move put it on.

    A unit goes where its port goes, so a unit is on a port of the
    output whether or not the config states the port.  Where it does
    not, the port is in no list of names and nothing compared it with
    the others: an IOS XR port 0 with an address beside a
    sub-interface of port 1 came out on EOS as ``Ethernet1`` and
    ``Ethernet1.100`` -- port 1's VLAN on port 0 -- in a job that said
    ``completed``.  The port a unit is on is the port part of its new
    name.  A unit whose new name is no unit (unit 0 written as its
    port) names no port of the output, and none is given for it; nor
    is one for a unit that was dropped.  A unit's own port is the one
    its config states, where it states one (:func:`_port_of_unit`).
    With *source*, a port is given only where it is one that carries
    units (:func:`_carries_units`): Junos ``irb.100`` and ``vlan.5``
    are VLAN interfaces, and both are ``vlan0.<tag>`` on OPNsense,
    which is no port.

    Args:
        names: The source names the check looks at.
        port_renames: ``MigrationJob.port_renames``.
        port_drops: ``MigrationJob.port_drops``.
        fold_source: Source names compare without regard to case.
        stated: ``MigrationJob._stated_units``.
        source: The source codec.  Where no list of the source's ports
            is given -- with no devices declared -- its classifier is
            what says a name is a port.

    Returns:
        ``{port: the port it is on}``, in the order the units are
        given; a port that kept its name is on itself.
    """
    from ..migration.canonical.port_names import split_unit
    from ..migration.port_mapping import name_key

    stated = stated or {}
    known = {name_key(name, fold_source) for name in names}
    dropped = set(port_drops)
    ports: dict[str, str] = {}
    for name in names:
        port = _port_of_unit(name, stated)
        if name in dropped or port is None:
            continue
        key = name_key(port, fold_source)
        on = split_unit(port_renames.get(name, name))
        if key in known or on is None:
            continue
        if source is not None and not _carries_units(source, port):
            continue
        known.add(key)
        ports[port] = on[0]
    return ports


def _with_the_ports_of_units(
    used: list[str], own_names: Iterable[str], fold_source: bool,
    stated: Mapping[str, str],
) -> list[str]:
    """*used*, with the port of each unit in it put before the unit,
    where the port is one of *own_names* and not already in *used*.

    A sub-interface is on its port, so a config that has a unit of a
    port uses the port, whether or not it has a line for the port
    itself.  Without one the port was in no list the pairing is made
    for: the unit was a name off the inventory, left to the name-shape
    translator, and an IOS XR unit of port 1 beside an addressed port
    0 came out on the port 0 was paired to.  Counted as used, the port
    is paired and the unit follows it, as it does when the port has a
    line.  Only a port of the declared source is added: the port part
    of ``lo0.2`` is no hardware.

    Args:
        used: The hardware names the config uses
            (:func:`~netcanon.migration.canonical.port_names.collect_hardware_port_names`).
        own_names: The ports of the declared source, as the config
            names them.
        fold_source: Source names compare without regard to case.
        stated: Each unit whose config states its port, with the port
            (:func:`_port_of_unit`).

    Returns:
        A new list; the port is spelled as the unit's name, or its
        config, spells it.
    """
    from ..migration.port_mapping import name_key

    own = {name_key(name, fold_source) for name in own_names}
    have = {name_key(name, fold_source) for name in used}
    out: list[str] = []
    for name in used:
        port = _port_of_unit(name, stated)
        if port is not None:
            key = name_key(port, fold_source)
            if key in own and key not in have:
                have.add(key)
                out.append(port)
        out.append(name)
    return out


def _with_where_units_put_their_ports(
    every: list[str], used: list[str], job: MigrationJob, fold_source: bool,
) -> tuple[list[str], dict[str, str], list[str]]:
    """The names, renames and drops of a finished run, with each port
    the config has no line for and uses for its units
    (:func:`_with_the_ports_of_units`).

    The run keeps a record only of what the tree holds, and such a
    port is not in it: a plan settled from the record alone would
    report it kept under its source name while its units went with
    it, and would not see that an entry sent another port onto the
    port its units are on -- port 1's VLAN on port 0, in a job that
    said ``completed``.  Such a port is where its units are
    (:func:`_ports_units_are_on`), and is dropped when every unit of
    it was.

    Args:
        every: Every name the config references
            (:func:`~netcanon.migration.canonical.port_names.collect_port_names`).
        used: The hardware names the plan was made for.
        job: The finished run.
        fold_source: Source names compare without regard to case.

    Returns:
        ``(names, port_renames, port_drops)``: *every* and the job's
        own, each with those ports added.
    """
    from ..migration.port_mapping import name_key

    have = {name_key(name, fold_source) for name in every}
    unstated = [name for name in used if name_key(name, fold_source) not in have]
    renames = dict(job.port_renames)
    drops = list(job.port_drops)
    if not unstated:
        return list(every), renames, drops
    on = {
        name_key(port, fold_source): where
        for port, where in _ports_units_are_on(
            every, job.port_renames, job.port_drops, fold_source, job._stated_units,
        ).items()
    }
    units: dict[str, list[str]] = {}
    for name in every:
        port = _port_of_unit(name, job._stated_units)
        if port is not None:
            units.setdefault(name_key(port, fold_source), []).append(name)
    gone = set(job.port_drops)
    for port in unstated:
        key = name_key(port, fold_source)
        where = on.get(key)
        if where is not None:
            if where != port:
                renames[port] = where
        elif units.get(key) and all(unit in gone for unit in units[key]):
            drops.append(port)
    return [*every, *unstated], renames, drops


def _undecided_drops(
    job: MigrationJob,
    port_rename_map: Mapping[str, str | None],
    fold_source: bool,
) -> list[str]:
    """Names the finished run dropped that no entry of the
    operator's map decided, in the order the job lists them.

    The translator drops a name the target has no name for -- a
    breakout lane, a management port on a platform with none, and
    just the same a loopback, a tunnel or a FortiGate hardware
    switch -- and a unit with the port it is a unit of.  A logical
    name counts as a port does: what was configured on it is not in
    the output, and a hardware switch that holds the LAN address is
    as much of a loss as any port.  An entry for a name -- a target,
    or ``None`` -- is the operator deciding it.  So is an entry that
    drops a port, for the units of that port: they go where it goes,
    and it went by their word.  A key in another letter case is
    taken for the name the config uses, by the rule the translator
    itself applies
    (:func:`~netcanon.migration.canonical.port_names.key_by_the_configs_spelling`),
    and an entry with a blank target is none, as it is none to the
    translator
    (:func:`~netcanon.migration.canonical.port_names.names_a_target`).

    What a target absorbs is not here, because it was not dropped: a
    VLAN interface on a target that writes one from its VLAN stanza
    keeps its name in the tree, and its address is in the output.
    """
    from ..migration.canonical.port_names import (
        key_by_the_configs_spelling,
        names_a_target,
        split_unit,
    )
    from ..migration.port_mapping import name_key

    decided: dict[str, str | None] = {
        key: value for key, value in port_rename_map.items()
        if isinstance(key, str) and key.strip() and names_a_target(value)
    }
    if fold_source:
        key_by_the_configs_spelling(
            decided, [*job.source_ports, *job.source_other_names],
        )
    dropped_by_entry = {
        name_key(key, fold_source) for key, value in decided.items() if value is None
    }

    def went_with_its_port(name: str) -> bool:
        split = split_unit(name)
        return split is not None and name_key(split[0], fold_source) in dropped_by_entry

    return [
        name for name in job.port_drops
        if name not in decided and not went_with_its_port(name)
    ]


#: What a parser read an interface to BE, where the config says so
#: itself and the thing is no hardware port: a VLAN's address, a
#: loopback, an aggregate, a tunnel.  Keyed by the canonical
#: ``interface_type``, valued by the kind a classifier gives a name
#: of that sort.  A hardware port is deliberately not here: which
#: port of another device a port is, is what a declared device
#: answers, and no reading of a name does.
_KIND_BY_TYPE: dict[str, str] = {
    "ianaift:l3ipvlan": "svi",
    "ianaift:softwareLoopback": "loopback",
    "ianaift:ieee8023adLag": "lag",
    "ianaift:tunnel": "tunnel",
}


def _kind_read(iface: Any) -> str:
    """The kind the source parser read *iface* to be from the config
    around it, or ``""``: the role it marked from context
    (``CanonicalInterface.kind``) before the type it gave."""
    return getattr(iface, "kind", "") or _KIND_BY_TYPE.get(
        getattr(iface, "interface_type", ""), "",
    )


def _interface_counter(
    rendered: Counter[str],
    kinds: dict[str, set[str]],
    fold_target: bool,
    addresses: dict[str, set[str]] | None = None,
    tagged: set[str] | None = None,
) -> TransformCallable:
    """A transform that fills *rendered* and *kinds* from the tree it
    is handed, and hands the tree on as it was.

    Put last among a run's transforms, what it reads is the tree
    handed to the renderer: for each interface name, compared as the
    target compares names, how many interfaces the tree holds under
    it (*rendered*, for :func:`_shared_final_names`), and what the
    source parser read the interfaces of each name as written to be
    (*kinds*, for :func:`_left_under_a_source_name`).  Given
    *addresses*, the addresses each name's interfaces hold as well
    (:func:`_fused_in_the_output`).  Given *tagged*, the names, as the
    target compares them, of the interfaces that carry an 802.1Q tag
    (:func:`_not_found_by_hardware`).  All are emptied first, so that a
    run made again leaves what IT rendered.
    """
    from ..migration.port_mapping import name_key

    def count_interfaces(tree: Any) -> Any:
        rendered.clear()
        kinds.clear()
        if addresses is not None:
            addresses.clear()
        if tagged is not None:
            tagged.clear()
        for iface in getattr(tree, "interfaces", None) or []:
            name = getattr(iface, "name", None)
            if isinstance(name, str):
                rendered[name_key(name, fold_target)] += 1
                if tagged is not None and getattr(iface, "dot1q_vlan", None) is not None:
                    tagged.add(name_key(name, fold_target))
                kinds.setdefault(name, set()).add(_kind_read(iface))
                if addresses is not None:
                    held = _addresses_of(iface)
                    if held:
                        addresses.setdefault(name, set()).update(held)
        return tree

    return count_interfaces


def _addresses_of(iface: Any) -> set[str]:
    """The addresses *iface* holds, IPv4 and IPv6, each written one
    way (``2001:DB8::1`` and ``2001:db8:0::1`` are one address), so
    that the tree's and the parsed output's can be compared."""
    held: set[str] = set()
    for field in ("ipv4_addresses", "ipv6_addresses"):
        for record in getattr(iface, field, None) or []:
            ip = getattr(record, "ip", None)
            if not isinstance(ip, str) or not ip.strip():
                continue
            try:
                held.add(str(ipaddress.ip_address(ip.strip())))
            except ValueError:
                held.add(ip.strip().casefold())
    return held


#: No read-back was made yet (:func:`_read_the_output`); ``None`` is
#: one that was tried and failed.
_NOT_READ: Any = object()


def _read_the_output(target: CodecBase, job: MigrationJob, said: str) -> Any:
    """The rendered output of *job* read back with *target*'s own
    parser, or ``None`` where it could not be.  A refusal by the
    limits is said in the job's warnings, prefixed *said*, with its
    reason: the translation is done and stands, and what was refused
    is reading it back."""
    try:
        return target.parse(job.rendered or "")
    except LimitExceeded as exc:
        job.warnings.append(
            f"{said}: the output was not read back with the target codec: {exc}"
        )
        return None
    except Exception:
        return None


def _read_once_if_asked(
    target: CodecBase,
    job: MigrationJob,
    hardware: Mapping[str, str],
    expected: Mapping[str, str],
    addresses: Mapping[str, Iterable[str]],
    fold_target: bool,
) -> Any:
    """The output of *job* read back once, for the two questions of
    :func:`run_plan_with_models` that need it -- which port no line
    looks up by its hardware (:func:`_unbound_hardware`, asked where
    *hardware* or *expected* names a port), and which interface carries
    the addresses of two (:func:`_fused_in_the_output`, asked where two
    names hold an address of their own) -- or ``_NOT_READ`` where
    neither is asked.  ``None``: it could not be read
    (:func:`_read_the_output`)."""
    if hardware or expected or len(set(_owned_addresses(addresses, fold_target).values())) > 1:
        return _read_the_output(target, job, "port mapping")
    return _NOT_READ


def _owned_addresses(
    addresses: Mapping[str, Iterable[str]], fold_target: bool,
) -> dict[str, str]:
    """Each address that ONE name of the tree holds, to that name as
    the target compares names.  An address held under two names says
    which interface it came from no more than the same address in two
    routing instances does."""
    from ..migration.port_mapping import name_key

    holders: dict[str, set[str]] = {}
    for name, held in addresses.items():
        for ip in held:
            holders.setdefault(ip, set()).add(name_key(name, fold_target))
    return {ip: next(iter(keys)) for ip, keys in holders.items() if len(keys) == 1}


def _fused_in_the_output(
    job: MigrationJob,
    target: CodecBase,
    addresses: Mapping[str, Iterable[str]],
    fold_source: bool,
    fold_target: bool,
    read: Any = _NOT_READ,
) -> dict[str, list[str]]:
    """Interfaces of the OUTPUT that carry the addresses of two names
    of the tree that was rendered, each with the source names that
    ended on those names, read from the output itself.

    :func:`_shared_final_names` compares the NAMES the run wrote, as
    each platform compares them: letter case and the space around a
    name.  A target reads more names as one than that.  Junos takes
    ``ge-1/0/1.0`` for unit 0 of ``ge-1/0/1``, which is where it
    writes the address of the port itself, and EOS reads ``Ethernet
    1`` as ``Ethernet1``: an entry that sent a second port to either
    wrote two interfaces as one, in a job that said ``completed``
    with ``fused_ports`` empty.  No rule here says which names a
    target reads as one; the output is parsed again with the target's
    own parser, and an interface it gives back holding the addresses
    of two names of the tree is two interfaces written as one.

    An address counts only where ONE name of the tree holds it
    (:func:`_owned_addresses`).  The check sees what an address shows
    and no more: two interfaces with no address on one name are not
    seen here, and a target that reads two names as one where its
    parser does not (IOS-XE reads ``Gi1/0/1`` as ``GigabitEthernet1/0/1``,
    and its parser keeps the two apart) is not seen at all.  Where a
    parser loses part of a name a device keeps, two names it reads as
    one are listed, which holds a job that need not be held: the safe
    side.

    Args:
        job: The finished run.
        target: The target codec, whose parser reads the output.
        addresses: Each interface name of the tree that was rendered,
            to the addresses its interfaces hold
            (:func:`_interface_counter`).
        fold_source: Source names compare without regard to case.
        fold_target: Target names do.
        read: The output as the target's parser read it, where the
            caller has read it already (``None``: it could not be);
            read here otherwise.

    Returns:
        The name of each such interface as the target's parser gives
        it back, to the source names that ended on it, in the order
        the job lists source names; ``{}`` where no two names of the
        tree hold an address.  A read-back that failed is said in the
        job's warnings, and finds nothing.
    """
    from ..migration.port_mapping import name_key

    owner = _owned_addresses(addresses, fold_target)
    if len(set(owner.values())) < 2:
        return {}
    if read is _NOT_READ:
        read = _read_the_output(target, job, "port names")
    if read is None:
        job.warnings.append(
            "port names: the output could not be read back with the target "
            "codec, so no interface of it was looked at for the addresses of "
            "two interfaces"
        )
        return {}
    gone = set(job.port_drops)
    # Each source name that reached the output, with the name it
    # ended on, as the target compares names.
    ended = [
        (name, name_key(on, fold_target))
        for name in dict.fromkeys([*job.source_ports, *job.source_other_names])
        if name not in gone and (on := _ended_on(job, name)) is not None
    ]
    reached = {key for _, key in ended}
    shown = {name_key(name, fold_target): name for name in addresses}
    # Each name of the output to its source names, kept in order with
    # no name twice (a dict's keys, not a list looked through).
    found: dict[str, dict[str, None]] = {}
    for iface in getattr(read, "interfaces", None) or []:
        keys = {owner[ip] for ip in _addresses_of(iface) if ip in owner}
        if len(keys) < 2:
            continue
        names = [name for name, key in ended if key in keys]
        # A name of the tree no source name ended on (a transform made
        # it) is named as the tree has it.
        names += [shown[key] for key in sorted(keys) if key not in reached]
        found.setdefault(iface.name, {}).update(dict.fromkeys(names))
    return {name: list(sources) for name, sources in found.items()}


def _ended_on(job: MigrationJob, name: str) -> str | None:
    """The name *name* of the source config has in the output: the one
    the port translator gave it (``MigrationJob.port_renames``), and
    where that is the interface of a VLAN the map renumbered, the one it
    got with its VLAN; ``None`` where it went with a dropped VLAN."""
    given = job.port_renames.get(name, name)
    return job._vlan_interfaces.get(given, given)


def _lenient(name: str) -> str:
    """A name as two readings of one interface compare: no white
    space, no letter case, and unit 0 as the interface itself (Junos
    reads the address of ``ge-0/0/1`` on ``ge-0/0/1.0``)."""
    key = "".join(name.split()).casefold()
    return key[:-2] if key.endswith(".0") else key


def _entries_not_shown(
    job: MigrationJob,
    target: CodecBase,
    operator_map: Mapping[str, str | None] | None,
    fold_source: bool,
    fold_target: bool,
    read: Any = _NOT_READ,
) -> tuple[dict[str, str], Any]:
    """Entries of *operator_map* the output does not show, read from
    the output itself, and the output as read.

    An entry renames or drops a name of the source config, the tree
    is changed as it says, and the job lists it in ``port_renames``
    or ``port_drops``.  The output does not always show it.  A target
    that writes an interface from something the entry does not change
    writes it all the same: EOS, OS10 and RouterOS write a VLAN
    interface from the VLAN, so a renamed one was written under both
    names and a dropped one came back (an entry that drops one takes
    its addresses off the VLAN now, ``port_names._take_off_their_vlans``,
    and one that renames it leaves it the interface of its VLAN,
    ``port_names._keep_their_vlans``); AOS-S writes a VLAN's address
    in its ``vlan`` stanza, by its id, and the output did not change
    by a byte; EOS and NX-OS wrote a VXLAN source line that still
    named a dropped loopback.  Each such job said ``completed``.

    Read back with the target's own parser, an entry is not shown
    where:

    * it drops a name, and an interface of the output carries an
      address that name held alone in the source.  Its name alone
      is no sign: on RouterOS a VLAN interface IS the VLAN, and is
      written for the VLAN with the dropped address gone;
    * it gives a VLAN interface a name the target reads as no
      interface it has, where the target has its own name for the
      interface of a VLAN (``MigrationJob._of_no_vlan``): ``interface
      users`` of an EOS output holds the address of VLAN 10 and is
      the interface of no VLAN;
    * it gives a VLAN interface the name of another VLAN's, and no VLAN
      of the job ends on that id (``MigrationJob._of_another_vlan``):
      ``interface Vlan30`` with no VLAN 30 is down, and VLAN 10 has no
      interface;
    * it renames a name, and the addresses that name held alone are
      on more than one interface of the output, or on one whose name
      is not the entry's, or the output still names it under its old
      name -- an interface or a reference, what
      :func:`~netcanon.migration.canonical.port_names.collect_port_names`
      finds -- and no other source name ended there.  A VLAN interface
      put on a port is not held for the interface alone: OS10 and
      RouterOS declare VLAN 10 by one of that name
      (``MigrationJob._off_their_vlan``).  A sub-interface
      on one interface of another name is not held: a target may
      write a unit in its own form (AOS-S: VLAN <tag>, tagged on its
      port, which the job says).  Names are
      compared as two readings of one interface compare
      (:func:`_lenient`): RouterOS writes ``Vlan10`` as ``vlan10``,
      and renamed ``vlan20`` it wrote a VLAN interface for VLAN 20
      with the address on it, ``vlan10`` beside it for the VLAN.

    The source's addresses are each interface's own, recorded before
    the rename (``MigrationJob._source_addresses``); an address two
    names hold says which interface it came from no more than it does
    in :func:`_fused_in_the_output`.  What an address does not show is
    not seen here: an interface with no address of its own.  A parser
    that reads a name otherwise than it was written, beyond white
    space, case and unit 0, holds a job that need not be held: the
    safe side.

    Args:
        job: The finished run.
        target: The target codec, whose parser reads the output.
        operator_map: The port map as it was applied: each key a name
            of the source config, each value a name or ``None``.
        fold_source: Source names compare without regard to case.
        fold_target: Target names do.
        read: The output as the target's parser read it, where the
            caller has read it already; read here otherwise, and only
            where an entry names an interface of the source config.

    Returns:
        Each such entry's source name, with what the output has
        instead; ``{}`` where there is none.  And the output as read:
        ``_NOT_READ`` where it was not, ``None`` where it could not
        be, which is said in the job's warnings.
    """
    from ..migration.canonical.port_names import (
        _own_name,
        collect_port_names,
        names_a_target,
    )
    from ..migration.port_mapping import name_key

    held = job._source_addresses
    if not operator_map or not held:
        return {}, read
    by_key = {name_key(name, fold_source): name for name in held}
    entries: dict[str, str | None] = {}
    for key, value in operator_map.items():
        name = by_key.get(name_key(key, fold_source))
        # A blank value is no entry: the translator sets it aside.
        if name is not None and names_a_target(value):
            entries[name] = value.strip() if isinstance(value, str) else None
    if not entries:
        return {}, read
    if read is _NOT_READ:
        read = _read_the_output(target, job, "port names")
    if read is None:
        job.warnings.append(
            "port names: the output could not be read back with the target "
            "codec, so no entry of port_rename_map was looked for in it"
        )
        return {}, read
    owner = _owned_addresses(held, fold_source)
    carriers: dict[str, set[str]] = {}
    for iface in getattr(read, "interfaces", None) or []:
        for ip in _addresses_of(iface):
            if ip in owner:
                carriers.setdefault(owner[ip], set()).add(iface.name)
    named = {_lenient(name) for name in collect_port_names(read)}
    referred = named if not job._off_their_vlan else {
        _lenient(name)
        for name in collect_port_names(read.model_copy(update={"interfaces": []}))
    }
    gone = set(job.port_drops)
    # Each name of the output a source name ended on, to the source
    # names that ended there.
    ended: dict[str, set[str]] = {}
    for name in dict.fromkeys([*job.source_ports, *job.source_other_names, *held]):
        if name not in gone and (on_there := _ended_on(job, name)) is not None:
            ended.setdefault(_lenient(on_there), set()).add(name)
    # The VLANs the output has, by the id each ended on.
    vlans = {
        job.vlan_renames.get(vlan_id, vlan_id)
        for vlan_id in job.source_vlans if vlan_id not in job.vlan_drops
    }

    def now(vlan_id: int) -> int:
        return job.vlan_renames.get(vlan_id, vlan_id)

    found: dict[str, str] = {}
    for name, value in entries.items():
        on = sorted(carriers.get(name_key(name, fold_source), ()))
        if value is not None:
            # An entry is applied before the VLAN map, which can give the
            # interface another name with its VLAN, or take it away.
            if value in job._vlan_interfaces and job._vlan_interfaces[value] is None:
                continue
            value = job._vlan_interfaces.get(value) or value
        if value is None:
            if on:
                found[name] = (
                    f"dropped, and its address is on {', '.join(on)} in the output"
                )
            continue
        old = _lenient(name)
        still_named = (
            old != _lenient(value)
            and old in (referred if name in job._off_their_vlan else named)
            and not (ended.get(old, set()) - {name})
        )
        if len(on) > 1:
            found[name] = (
                f"renamed {value}, and its address is on {', '.join(on)} "
                f"in the output"
            )
        elif (
            on and _lenient(on[0]) != _lenient(value)
            # A unit goes where its port goes, and a target may write
            # it in its own form: AOS-S makes VLAN <tag> of a routed
            # sub-interface, tagged on its port, and says so.  Junos
            # ``irb.100`` is written as a unit and is VLAN 100's
            # interface.
            and (
                name in job._of_no_vlan
                or _port_of_unit(name, job._stated_units) is None
            )
        ):
            found[name] = (
                f"renamed {value}, and its address is on {on[0]} in the output"
            )
        elif name in job._of_no_vlan and (
            own := _own_name(target, now(job._of_no_vlan[name]))
        ):
            found[name] = (
                f"renamed {value}, which is no VLAN's interface on {target.name}; "
                f"the interface of VLAN {now(job._of_no_vlan[name])} is {own} there"
            )
        elif name in job._of_another_vlan and now(job._of_another_vlan[name]) not in vlans:
            found[name] = (
                f"renamed {value}, the interface of VLAN "
                f"{now(job._of_another_vlan[name])}, which this config does not have; "
                f"to give the VLAN another id, renumber it (vlan_rename_map)"
            )
        elif still_named:
            found[name] = f"renamed {value}, and the output still has it under its old name"
    return found, read


def _with_groups(
    fused: dict[str, list[str]],
    found: Mapping[str, list[str]],
    *covered: Mapping[str, list[str]],
) -> dict[str, list[str]]:
    """*fused*, with each group of *found* that no group of *fused* or
    of *covered* already holds every name of -- one account, and no
    name said twice for one fusion.  A group under a name *fused*
    already has adds its names to that group."""
    held = [set(names) for names in fused.values()]
    for groups in covered:
        held += [set(names) for names in groups.values()]
    for name, names in found.items():
        if any(set(names) <= group for group in held):
            continue
        # The group's names after those it had, none twice, made once.
        fused[name] = list(dict.fromkeys([*fused.get(name, []), *names]))
        held.append(set(fused[name]))
    return fused


def _one_platform(source: CodecBase, target: CodecBase) -> bool:
    """*source* and *target* are codecs of ONE platform: two wire
    formats of one operating system (IOS-XE as CLI text and over
    NETCONF).  Each codec declares its platform as
    ``capabilities.vendor_id`` -- the ``id`` of a file under
    ``netcanon/migration/vendors/`` -- and two that declare the same
    one write the same interface names."""
    ours = getattr(getattr(source, "capabilities", None), "vendor_id", "")
    theirs = getattr(getattr(target, "capabilities", None), "vendor_id", "")
    return bool(ours) and ours == theirs


def _the_targets_own(
    name: str, kinds: Iterable[str], source: CodecBase, target: CodecBase,
) -> bool:
    """*name* was left as the source config has it, and is all the
    same the name the target itself writes for what the source config
    says it is.

    An AOS-S VLAN's address is carried on an interface its parser
    names ``Vlan20``.  The AOS-S classifier does not read that name,
    so the translator leaves it -- and on EOS, IOS-XE and NX-OS
    ``interface Vlan20`` is exactly what that interface is called.
    Nothing is under a foreign name there, and there is nothing for
    an operator to settle.

    All of these have to hold:

    * neither platform lets an operator choose interface names as
      free text (``port_names_case_sensitive``).  On such a TARGET
      any string "reads", and a port under a foreign name is a port
      no line finds.  On such a SOURCE the name is whatever was
      typed: a RouterOS VLAN interface called ``vlan100`` may carry
      VLAN 20, and on a target where ``vlan100`` IS the interface of
      VLAN 100 its address would be on the wrong one;
    * the tree that was rendered holds the name as one kind of thing,
      read by the source parser from the config around it (*kinds*,
      :func:`_kind_read`), and that kind is one of
      :data:`_KIND_BY_TYPE` -- never a hardware port;
    * the name is not a unit of another name (``<port>.<unit>``): it
      says which port it is on, and what that port is called on the
      target is not this name's to vouch for;
    * the target's classifier reads the name as that same kind; and
    * the target's formatter writes that identity back as the very
      same text.  A classifier is lenient about what it reads
      (``vlan20`` on a platform that prints ``Vlan20``); only the
      spelling the target writes itself is known to be its own.

    Args:
        name: A name the translator reported it left as it was.
        kinds: What the rendered tree's interfaces of that exact name
            were read to be.
        source: Source codec.
        target: Target codec.
    """
    from ..migration.canonical.port_names import split_unit

    if source.port_names_case_sensitive or target.port_names_case_sensitive:
        return False
    read = set(kinds)
    if len(read) != 1 or not read.issubset(_KIND_BY_TYPE.values()):
        return False
    if split_unit(name) is not None:
        return False
    try:
        ident = target.classify_port_name(name)
        if ident is None or ident.kind not in read:
            return False
        return target.format_port_identity(ident) == name
    except Exception:
        # A per-vendor classifier or formatter, on a string from a
        # pasted config.  "Could not read it" is "not its own".
        return False


def _left_under_a_source_name(
    untranslated: Iterable[str],
    kinds: Mapping[str, Iterable[str]],
    source: CodecBase,
    target: CodecBase,
) -> list[str]:
    """Of the names the translator left as the source config has
    them, the ones that are a SOURCE vendor's name on the target, in
    the translator's order.

    The translator reports every name it could not classify; what
    that means for the job is decided here.  Between two codecs of
    one platform (:func:`_one_platform`) such a name is the
    platform's own and none is listed.  Across platforms a name the
    target writes itself for the same kind of thing
    (:func:`_the_targets_own`) is not listed either.  Everything
    else is.
    """
    if _one_platform(source, target):
        return []
    return [
        name for name in untranslated
        if not _the_targets_own(name, kinds.get(name, ()), source, target)
    ]


def _not_found_by_hardware(
    job: MigrationJob,
    source: CodecBase,
    target: CodecBase,
    rendered: Mapping[str, int],
    listed: set[str],
    fold_target: bool,
    tagged: Collection[str] = frozenset(),
) -> dict[str, str]:
    """Hardware ports of the source config that the output does not
    look up by their hardware, each with the name it has in the
    output.

    Asked only of a target whose ports keep a factory name beside
    their own (``CodecBase.ports_keep_a_factory_name``: RouterOS).
    There a line finds a port by the name the device gave it
    (``set [ find default-name=ether1 ] name=WAN``), and a port
    written under any other name with no such line is a port the
    device does not have: the RouterOS renderer writes no Ethernet
    line for a name that reads as a bridge, a LAG or a VLAN interface
    (``bridge1``, ``bond1``, ``vlan5``: the last is made a VLAN
    interface on another port), and looks up a name that is no
    factory name by that name (``WAN``, or the ``qsfpplus48`` the
    translator makes of Junos ``et-0/0/48``), which matches no port of
    a device as it ships.  Which is which is not re-derived here: the
    output is read back with the target's own parser, which gives an
    interface its factory name (``default_name``) from such a line or
    from a name that is one, and a port is confirmed by an interface
    under the name it ended on that has one -- or by a
    name the output only refers to (a VLAN's parent, a LAG's member)
    that the target calls a factory name
    (``CodecBase.is_factory_port_name``) and no line gave another
    name: the device has a port under it as it ships.

    A port is asked about where the tree handed to the renderer has an
    interface under the name it ended on (*rendered*), or the output
    uses that name.  Not asked: a sub-interface (it is written on its
    port and has no hardware of its own), an interface that carries an
    802.1Q tag in the tree handed to the renderer (*tagged*: an
    OPNsense VLAN device named ``vlan01`` is written as a VLAN
    interface on its parent, not looked up), a port an entry or the
    translator dropped, a name already listed for another reason
    (*listed*), and a name that stands between two configs of one
    platform, which the output has as the input had it.  Where the
    output cannot be read back, every port asked about is returned,
    confirmed by nothing.  An entry's name that holds a line break is
    judged as the output has it, each run of breaks a space (the
    one-line pass, :mod:`netcanon.migration._one_line`).  A name the
    target's parser does not give back whole (a comma, an ``@`` or a
    ``%`` in a list it cuts there) is asked about only where the tree
    has an interface under it; with both devices declared, the pairing's
    check reads such a name by its pieces (:func:`_unbound_hardware`).

    Args:
        job: The finished run.
        source: Source codec.
        target: Target codec.
        rendered: The interfaces of the tree handed to the renderer,
            by name as the target compares names.
        listed: Names the job lists already: fused, dropped or left.
        fold_target: Whether the target folds letter case.
        tagged: The names, as the target compares them, of the tree's
            interfaces that carry an 802.1Q tag.

    Returns:
        Source name to the name each has in the output, in the order
        of ``job.source_ports``; empty where the target keeps no
        factory name.
    """
    if not getattr(target, "ports_keep_a_factory_name", False):
        return {}
    from ..migration._one_line import _A_RUN as breaks
    from ..migration.canonical.port_names import collect_port_names, split_unit
    from ..migration.port_mapping import name_key

    renames = job.port_renames or {}
    gone = set(job.port_drops or ())
    stands = _one_platform(source, target)
    asked: dict[str, str] = {}
    for name in job.source_ports:
        if name in gone or name in listed or split_unit(name) is not None:
            continue
        final = renames.get(name, name)
        if stands and final == name:
            continue
        if name_key(final, fold_target) in tagged:
            continue
        asked[name] = breaks.sub(" ", final)
    if not asked:
        return {}
    read_back = _read_the_output(target, job, "port names")
    if read_back is None:
        return asked
    try:
        interfaces = getattr(read_back, "interfaces", None) or []
        found = {
            name_key(iface.name, fold_target)
            for iface in interfaces if iface.default_name
        }
        # A port a line gave another name is not under its factory
        # name any more.
        renamed_away = {
            name_key(iface.default_name, fold_target)
            for iface in interfaces
            if iface.default_name
            and name_key(iface.default_name, fold_target)
            != name_key(iface.name, fold_target)
        }
        referred = collect_port_names(read_back)
        used = {name_key(name, fold_target) for name in referred}
        found.update(
            name_key(name, fold_target) for name in referred
            if target.is_factory_port_name(name)
            and name_key(name, fold_target) not in renamed_away
        )
    except LimitExceeded as exc:
        job.warnings.append(
            f"port names: the output was not read back with the target codec: {exc}"
        )
        return asked
    except Exception:
        return asked
    return {
        name: final for name, final in asked.items()
        if name_key(final, fold_target) not in found
        and (
            rendered.get(name_key(final, fold_target), 0) > 0
            or name_key(final, fold_target) in used
        )
    }


def _names_message(
    fused: Mapping[str, list[str]],
    dropped: list[str],
    untranslated: list[str],
    hardware: Iterable[str] = (),
    *,
    devices_known: bool = True,
    untagged: Mapping[str, str] | None = None,
    unbound: Mapping[str, str] | None = None,
    unshown: Mapping[str, str] | None = None,
    gave_way: Collection[str] = (),
) -> str:
    """The sentence a job's ``error`` carries when the port translator
    left names unsettled, or ``""``.

    Each kind in words of its own, counted, and then what settles
    it; which names is on the job as data (``fused_ports``,
    ``unresolved_ports``, ``untranslated_ports``,
    ``untagged_units``, ``unbound_ports``).  With no devices
    declared that is every name the translator placed; with both
    declared, the names the pairing does not decide
    (:func:`_names_the_pairing_leaves`), and the devices are not
    offered (*devices_known* false).

    Declaring both devices is offered only where it would settle
    something that is listed.  The pairing is of hardware ports: it
    gives each a port of its own, and does nothing for two loopbacks
    on one loopback, for two sub-interfaces of ONE port that share a
    name (onto VyOS, where a sub-interface is named by its tag, two
    units with one tag), or for a tunnel the target has no form for -- a job
    with both devices declared renders those the same and is held for
    them as this one is, so sending an operator there for them would
    send them to the same entries by a longer road.  Where some of what is
    listed is a hardware port and some is not, the sentence says
    which the devices decide.  And an offer needs something to
    choose: where no device is described for the source's vendor
    or for the target's, the devices are not offered at all.

    Args:
        fused: ``MigrationJob.fused_ports``.
        dropped: ``MigrationJob.unresolved_ports``.
        untranslated: ``MigrationJob.untranslated_ports``.
        hardware: ``MigrationJob.source_ports`` -- which of the
            names are hardware ports.
        devices_known: A device can be declared of the source's
            vendor and of the target's -- and is not yet: false where
            both are declared already.
        untagged: ``MigrationJob.untagged_units``.  The pairing does
            not settle one: a unit goes where its port goes either way,
            and no device says which VLAN it carried.
        unbound: ``MigrationJob.unbound_ports``.  Counted among the
            names that need an entry either way: whether a pairing
            settles one depends on its name -- the pairing gives the
            port its hardware, and the renderer still writes no line
            for a name the target reads as another kind of interface
            (``bridge1``) -- so the devices are never offered for one
            alone.
        unshown: ``MigrationJob.unshown_entries``.  Not settled by
            an entry, being one: the entry goes, or the change is
            made where the target takes the interface from.
        gave_way: Of *dropped*, the names left out because another
            interface has them in the output
            (``PortRenameResult.gave_way``), which the target has a
            form for.
    """
    from ..migration.canonical.port_names import split_unit

    untagged = untagged or {}
    ports = set(hardware)

    def paired_apart(names: list[str]) -> bool:
        """The pairing would give each of *names* a name of its
        own: one of them is a hardware port, and no two are units of
        one port -- a unit goes where its port goes, so two units of
        one port go to one port, whether or not the config has a
        line for the port itself."""
        on = [(split_unit(name) or (name,))[0] for name in names]
        return bool(ports.intersection(names)) and len(set(on)) == len(on)

    said: list[str] = []
    settled_by: list[str] = []
    if fused:
        said.append(
            f"{len(fused)} name(s) in the output received more than one "
            f"source name, so the config of two interfaces is written as one."
        )
        settled_by.append(
            "a name of its own, or null, for all but one of the names "
            "that share one"
        )
    dropped_ports = [
        name for name in dropped if name in ports and name not in gave_way
    ]
    beside = [name for name in dropped if name in gave_way]
    dropped_others = [
        name for name in dropped if name not in ports and name not in beside
    ]
    if dropped_ports:
        said.append(
            f"{len(dropped_ports)} port(s) the target has no name for were "
            f"dropped from the output."
        )
    if dropped_others:
        said.append(
            f"{len(dropped_others)} other name(s) the target has no form for "
            f"(such as a loopback, a tunnel or a hardware switch) were "
            f"dropped from the output."
        )
    if beside:
        said.append(
            f"{len(beside)} other name(s) were left out because another "
            f"interface has the name in the output; a comment line there "
            f"says what each held."
        )
    if dropped:
        settled_by.append(
            "a target name for a dropped name, or null to say it is to go"
        )
    if untranslated:
        # "Whatever the output has of them": a renderer may write no
        # line for such a name at all, and the sentence is not to say
        # of the output what is only true of the tree.
        said.append(
            f"{len(untranslated)} name(s) could not be read as any kind of "
            f"port: whatever the output has of them is under the name the "
            f"source config has for them, which the target may not accept."
        )
        settled_by.append(
            "for a name left as it was, the name it is to have on the "
            "target (its own, if that is right there) or null"
        )
    if untagged:
        said.append(
            f"{len(untagged)} sub-interface(s) went with their port with no "
            f"802.1Q tag: none was read for them from the source config, so "
            f"the output says nothing of the VLAN each carried."
        )
        settled_by.append(
            "for a sub-interface sent with no tag, once its VLAN is set on "
            "the target, the name it is to have (the one it has, if that is "
            "right) or null"
        )
    if unbound:
        said.append(
            f"{len(unbound)} port(s) are written under a name no line of the "
            f"output finds the port by: the target finds a port by the name "
            f"its device gives it, and the output configures a port no "
            f"device has under this one."
        )
        settled_by.append(
            "for such a port, the name the target device gives it, or null"
        )
    if not said and not unshown:
        return ""
    if settled_by:
        said.append(
            "An entry in port_rename_map settles each: "
            + "; ".join(settled_by) + "."
        )
    if unshown:
        said.append(
            f"{len(unshown)} entry(ies) of port_rename_map are not what "
            f"the output shows: read back with the target codec, it still "
            f"has an interface an entry dropped, or has one an entry "
            f"renamed under another name or under two, or an entry gave a "
            f"VLAN interface the name of no interface of a VLAN the output "
            f"has.  Remove such an entry, give the interface a name the "
            f"target has for one, or make the change where the target "
            f"takes the interface from: a VLAN interface "
            f"moves with its VLAN (vlan_rename_map)."
        )
    # What a pair of declared devices would decide, and what it would not.
    for_devices = devices_known and (
        any(paired_apart(names) for names in fused.values())
        or bool(dropped_ports)
        or bool(ports.intersection(untranslated))
    )
    beyond_devices = (
        any(not paired_apart(names) for names in fused.values())
        or bool(dropped_others)
        or bool(beside)
        or any(name not in ports for name in untranslated)
        or bool(untagged)
        or bool(unbound)
        or bool(unshown)
    )
    if for_devices and beyond_devices:
        said.append(
            "Declaring both devices pairs the hardware ports among these by "
            "position; the other names need an entry either way."
        )
    elif for_devices:
        said.append("Or declare both devices, to pair ports by position.")
    return "Port names are not settled: " + " ".join(said)


def run_plan_with_checked_names(
    source: CodecBase,
    target: CodecBase,
    raw_text: str,
    port_rename_map: dict[str, str | None] | None = None,
    vlan_rename_map: dict[int, int | None] | None = None,
    local_user_rename_map: dict[str, str | None] | None = None,
    snmp_community_rename_map: dict[str, str | None] | None = None,
    snmpv3_user_rename_map: dict[str, str | None] | None = None,
    transforms: list[TransformCallable] | None = None,
    transform_specs: list[TransformSpec] | None = None,
    force: bool = False,
    *,
    devices_known: bool = True,
) -> MigrationJob:
    """:func:`run_plan_with_overrides`, and then a look at what the
    port translator made of the names, read from the finished run.

    A warning is not a status.  The translator says in a warning line
    that two source names ended on one name, that it dropped a name
    the target has none for, or that it could not read a name and
    left it as it was, and :func:`run_plan_with_overrides` leaves the
    status to the validation report alone: such a job said
    ``completed``.  Here the status asks what became of every name
    the translator had to place, with no devices declared:

    * **two source names on one name of the output** -- any two, a
      LAG or a loopback as much as a port, whoever decided it: an
      entry of *port_rename_map* that sends two names to one name on
      purpose is reported as well, since two interfaces are one
      either way.  Unit 0 of an interface beside the interface is
      one interface and is not counted, and a unit is on its port,
      whether or not the config has a line for the port
      (:func:`_shared_final_names`);
    * **a name the translator dropped** that no entry of
      *port_rename_map* names: a hardware port, or a logical name --
      a loopback, a tunnel, a hardware switch -- the target has no
      form for (:func:`_undecided_drops`); or
    * **a name the translator could not read**, and so left under
      the name the source config has for it
      (``PortRenameResult.untranslated``) -- or under which it only
      REFERS to an interface: a static route's or a DHCP pool's
      interface, a VRRP track entry, a VXLAN source
      (``PortRenameResult.untranslated_references``).  Nobody chose
      that name for the target, and whatever the output has of it is
      under a name of the source vendor: ``ip route ... Serial5/0:2``
      from IOS-XE is a route out of ``Serial5/0:2`` on EOS, which has
      no such interface.  No entry names such a name: one
      that has an entry never reaches the classifier.  Not every
      name the translator left is one of these
      (:func:`_left_under_a_source_name`): between two codecs of
      one platform the name is the platform's own, and a name the
      target itself writes for the same kind of thing -- the
      ``Vlan20`` an AOS-S VLAN's address is carried on, on a target
      whose VLAN interfaces are called that -- is under no foreign
      name.  The translator's warning line is there all the same; or
    * **a sub-interface sent after its port with no 802.1Q tag**
      (``PortRenameResult.untagged``): the tree holds none for it --
      the source config states none, or its parser read none -- so
      the output has an interface of that name and nothing that says
      which VLAN it carried.  There is no tag for the validation
      report to list, and with devices declared the plan holds such a
      unit (``MappingPlan.untagged_units``); with none, it was a
      warning line in a job that said ``completed``; or
    * **a port the output does not find by its hardware**
      (:func:`_not_found_by_hardware`), on a target that finds a port
      by the name its device gives it (RouterOS,
      ``ports_keep_a_factory_name``): a port written under a name that
      reads as a bridge, a LAG or a VLAN interface has no Ethernet
      line, and one under a name no device gives a port, with no
      factory name recorded, is looked up by that name -- a port no
      device has.  Read from the output with the target's own parser.
      With devices declared the plan lists such a port
      (``MappingPlan.unbound_ports``).
    * **an entry of *port_rename_map* the output does not show**
      (:func:`_entries_not_shown`): read back with the target's own
      parser, an interface an entry dropped still carries an address
      it alone held, or one an entry renamed is under its old name
      as well, or under another -- a VLAN interface its target
      writes from the VLAN.  Not settled by another entry: the entry
      goes, or the change is made where the target takes the
      interface from.  So with devices declared.

    Such a job is ``partial``, ``job.error`` says so, and the names
    are on the job as data: ``fused_ports``, ``unresolved_ports``,
    ``untranslated_ports``, ``untagged_units``, ``unbound_ports`` and
    ``unshown_entries``.
    A job already ``partial`` for
    another reason has the sentence appended.  It is settled by
    entries of *port_rename_map*: a name of its own for one of two
    names that share one; for a dropped name a target name or
    ``None``, which is the operator saying it is to go; and for a
    name left as it was the name it is to have -- the name ITSELF,
    where it is right on the target as it stands -- or ``None``; and
    for a unit sent with no tag, once its VLAN is set on the target,
    the name it is to have or ``None``; and for a port not found by
    its hardware, the name the target device gives it, or ``None``.  A
    blank target is not an entry
    (:func:`~netcanon.migration.canonical.port_names.names_a_target`).

    What a target absorbs by design holds nothing: a VLAN interface
    on a target that writes one from its VLAN stanza is neither
    dropped nor left for want of a name.  Nor does anything between
    two configs of one codec that an entry did not cause: no name is
    classified there, and each stands.

    With both devices declared :func:`run_plan_with_models` asks a
    question of its own about hardware ports, which the pairing
    decides, and asks this one of every name the pairing does not
    (:func:`_names_the_pairing_leaves`).

    **What went with a dropped name is said.**  The translator
    removes a static route out of a name it drops, a DHCP pool on it,
    a VRRP track entry of it, a VXLAN source that is it and its place
    in a LAG; the job lists the name, and the output cannot show what
    is not in it.  A warning line says each kind, from the
    translator's own record (``PortRenameResult.taken``), in the
    plan's words (:func:`~netcanon.migration.port_mapping.what_went_lines`),
    for an operator's drop as for the translator's.  It is a warning
    and not a status: a name the translator dropped holds the job
    already, and one an entry dropped was the operator's to decide.

    Nothing is renamed or dropped here.  The output is the one
    :func:`run_plan_with_overrides` rendered, and every other field
    of the job is as that function left it.

    With ``port_rename_map=None`` the translator does not run, no
    name changes, and nothing is asked: the job is that function's,
    untouched.  So is a job that did not render.

    New function, per the frozen-signatures rule: the three older
    entries are unchanged.

    Args:
        source: Source codec.
        target: Target codec.
        raw_text: Source-vendor config text.
        port_rename_map: As :func:`run_plan_with_overrides`; an entry
            is also the operator deciding that name.
        vlan_rename_map: As :func:`run_plan_with_overrides`.
        local_user_rename_map: As :func:`run_plan_with_overrides`.
        snmp_community_rename_map: As :func:`run_plan_with_overrides`.
        snmpv3_user_rename_map: As :func:`run_plan_with_overrides`.
        transforms: Applied after every override transform.
        transform_specs: Serialisable transform record.
        force: Skip the cross-device-class guard.
        devices_known: A device can be declared of the source's
            vendor and of the target's.  Where not, the sentence
            offers no devices (:func:`_names_message`); the API
            asks its registries
            (:func:`~netcanon.api.routes._migration_helpers.run_translation`).

    Returns:
        The :class:`MigrationJob` of :func:`run_plan_with_overrides`,
        with ``fused_ports``, ``unresolved_ports``,
        ``untranslated_ports`` and ``untagged_units`` filled, and its
        status and ``error`` changed as above, where the run left port
        names unsettled.
    """
    from ..migration.port_mapping import what_went_lines

    if port_rename_map is None:
        return run_plan_with_overrides(
            source=source,
            target=target,
            raw_text=raw_text,
            port_rename_map=None,
            vlan_rename_map=vlan_rename_map,
            local_user_rename_map=local_user_rename_map,
            snmp_community_rename_map=snmp_community_rename_map,
            snmpv3_user_rename_map=snmpv3_user_rename_map,
            transforms=transforms,
            transform_specs=transform_specs,
            force=force,
        )

    # Whether letter case is part of a name is a fact about each
    # platform, and each codec states it.  Read, not defaulted.
    fold_source = not source.port_names_case_sensitive
    fold_target = not target.port_names_case_sensitive
    # The interfaces of the tree that is rendered, by name: what the
    # output has under a name, as against what was sent there.
    rendered: Counter[str] = Counter()
    # ... and what the source parser read each to be, by the name as
    # written: a name left as it was is under that name here.
    kinds: dict[str, set[str]] = {}
    # ... and the addresses each name holds, to find in the output.
    addresses: dict[str, set[str]] = {}
    # ... and the names whose interface carries an 802.1Q tag.
    tagged: set[str] = set()
    count_interfaces = _interface_counter(
        rendered, kinds, fold_target, addresses, tagged,
    )

    job = run_plan_with_overrides(
        source=source,
        target=target,
        raw_text=raw_text,
        port_rename_map=port_rename_map,
        vlan_rename_map=vlan_rename_map,
        local_user_rename_map=local_user_rename_map,
        snmp_community_rename_map=snmp_community_rename_map,
        snmpv3_user_rename_map=snmpv3_user_rename_map,
        # Last, so that what is counted is the tree handed to the
        # renderer.
        transforms=[*(transforms or []), count_interfaces],
        transform_specs=transform_specs,
        force=force,
    )
    if job.rendered is None:
        return job

    if job._taken_with_drops is not None:
        job.warnings.extend(what_went_lines(
            "port_rename", dropped="interface",
            **job._taken_with_drops.model_dump(),
        ))

    # An entry the output does not show, read from the output; read
    # once for this and for the next.
    unshown, read = _entries_not_shown(
        job, target, port_rename_map, fold_source, fold_target,
    )
    fused = _shared_final_names(job, rendered, fold_source, fold_target, source)
    # And two names the TARGET reads as one, which no comparison of
    # names here can say: read from the output.
    fused = _with_groups(fused, _fused_in_the_output(
        job, target, addresses, fold_source, fold_target, read=read,
    ))
    dropped = _undecided_drops(job, port_rename_map, fold_source)
    # The translator lists a name only where no entry decided it.
    # Of those, the ones that are a foreign name on this target.
    untranslated = _left_under_a_source_name(
        job._untranslated, kinds, source, target,
    )
    # The translator lists a unit only where no entry named it.
    untagged = dict(job._untagged)
    # And a port the output does not find by its hardware, where the
    # target finds a port so: read from the output, entry or none.
    listed = {*dropped, *untranslated}
    for group in fused.values():
        listed.update(group)
    unbound = _not_found_by_hardware(
        job, source, target, rendered, listed, fold_target, tagged,
    )
    message = _names_message(
        fused, dropped, untranslated, job.source_ports,
        devices_known=devices_known, untagged=untagged, unbound=unbound,
        unshown=unshown, gave_way=job._gave_way,
    )
    if not message:
        return job
    job.unshown_entries = unshown
    job.fused_ports = fused
    job.unresolved_ports = dropped
    job.untranslated_ports = untranslated
    job.untagged_units = untagged
    job.unbound_ports = unbound
    if job.status == MigrationJobStatus.completed:
        job.status = MigrationJobStatus.partial
        job.error = message
    elif job.status == MigrationJobStatus.partial:
        # Already partial for another reason (validation, usually).
        # Say this as well rather than leave it to the warnings.
        job.error = f"{job.error} {message}" if job.error else message
    logger.debug(
        "run_plan_with_checked_names %s: %s → %s fused=%d unresolved=%d "
        "untranslated=%d untagged=%d unbound=%d",
        job.id[:8], source.name, target.name, len(fused), len(dropped),
        len(untranslated), len(untagged), len(unbound),
    )
    return job


def _names_the_pairing_leaves(
    job: MigrationJob,
    plan: MappingPlan,
    used: Iterable[str],
    merged: Mapping[str, str | None],
    rendered: Mapping[str, int],
    kinds: Mapping[str, Iterable[str]],
    source: CodecBase,
    target: CodecBase,
    fold_source: bool,
    fold_target: bool,
    in_output: Mapping[str, list[str]] | None = None,
) -> tuple[dict[str, list[str]], list[str], list[str], dict[str, str]]:
    """With both devices declared, what the port translator left
    unsettled among the names the pairing does not decide: names of
    the output that two of them ended on, names it dropped, names it
    left under the source's name, and units it sent after their port
    with no 802.1Q tag.

    And interfaces of the output that carry the addresses of two
    (*in_output*, :func:`_fused_in_the_output`), hardware ports
    among them: the pairing compares names, and a target that reads
    two names as one (``ge-1/0/1.0`` and ``ge-1/0/1`` on Junos) puts
    two ports on one where no two names are alike.  A group the plan
    already lists (``plan.fused``) is left to the plan.

    The pairing decides hardware ports -- it gives each a port of the
    target or drops it, and the plan says so (``fused``,
    ``unresolved_ports``) -- and checks what the translator made of a
    logical name only where that touches a port: a name on a port
    another name has, or on a port of the target.  Every other name
    went to the translator and nothing asked what became of it.  Two
    Junos VLAN interfaces (``irb.100``, ``vlan.100``) on one EOS
    ``Vlan100``, a FortiGate aggregate
    called ``LAG_CORE`` written as it stands into a Junos config, a
    tunnel the target has no form for: each said ``completed`` with
    devices declared, where the same request with none said
    ``partial``.  Here the same three questions
    :func:`run_plan_with_checked_names` asks are asked of those
    names, with the same helpers, and anything the plan already
    lists is left to the plan, so that no name is in both accounts:
    a hardware port the config uses, the names the plan holds
    (``unresolved_ports``) and the names the run was given an entry
    for -- the pairing's, a displaced name's, the operator's.  Where
    no pairing was made at all, every name went by its shape, and
    hardware ports are asked about as well.

    A unit sent with no tag is in the plan's account where the plan
    made one -- it is a name of no declared port, and stays in
    ``unresolved_ports`` until an entry names it -- and here only
    where no pairing was made: there it was a warning line in a job
    that said ``completed``.

    Args:
        job: The finished run.
        plan: The settled pairing.
        used: The hardware ports the config uses.
        merged: The map the run was given: a key is a decided name.
        rendered: As :func:`_shared_final_names`.
        kinds: As :func:`_left_under_a_source_name`.
        source: Source codec.
        target: Target codec.
        fold_source: Source names compare without regard to case.
        fold_target: Target names do.
        in_output: As :func:`_fused_in_the_output`; none if not given.

    Returns:
        ``(fused, dropped, untranslated, untagged)``, as the job's
        ``fused_ports``, ``unresolved_ports``, ``untranslated_ports``
        and ``untagged_units``.
    """
    from ..migration.port_mapping import name_key

    ports = {name_key(name, fold_source) for name in used} if plan.applied else set()
    the_plans = ports | {name_key(name, fold_source) for name in plan.unresolved_ports}

    def left_to_the_translator(name: str) -> bool:
        return name_key(name, fold_source) not in the_plans

    shared = _shared_final_names(job, rendered, fold_source, fold_target, source)
    fused = {
        final: names
        for final, names in shared.items()
        if not any(name_key(name, fold_source) in ports for name in names)
    }
    # A name-level group with a port in it is the plan's, listed or
    # not; one only the output shows is listed here.
    fused = _with_groups(fused, in_output or {}, plan.fused, shared)
    dropped = [
        name for name in _undecided_drops(job, merged, fold_source)
        if left_to_the_translator(name)
    ]
    untranslated = [
        name for name in _left_under_a_source_name(
            job._untranslated, kinds, source, target,
        )
        if left_to_the_translator(name)
    ]
    untagged = {
        name: where for name, where in job._untagged.items()
        if left_to_the_translator(name)
    }
    return fused, dropped, untranslated, untagged


def _sub_interface_followers(
    plan: MappingPlan,
    operator_map: dict[str, str | None],
    names: dict[str, str | None],
    stated: dict[str, tuple[str, int]] | None = None,
) -> dict[str, str | None]:
    """Explicit entries that make a sub-interface follow its parent port.

    ``ge-0/0/0.54`` is not a port of any inventory; its parent is.
    Between two configs of the same codec the unit suffix means the
    same thing on both sides, so where the parent goes the
    sub-interface goes too — and where the parent is dropped, so is
    it.  The translator sends a unit after a port an entry moved by a
    rule of its own (``translate_port_names``); the entry is written
    here as well so that the plan can say which names followed
    (``sub_interfaces``) from what was decided, before any run.
    Across vendors there is no entry to write beforehand -- the name
    a unit takes is the translator's -- and what followed is read
    from the finished run (:func:`_units_that_followed`).

    The parent's target is the operator's when they named the parent,
    else the name the pairing gives it on the target (*names*) —
    which for a port that keeps an operator's own name is that name,
    not the hardware it moved to.

    A sub-interface whose config states its port apart from its name
    (*stated*: RouterOS ``gn-mgmt`` on ``ether3``) keeps its name, as
    the translator keeps it between two configs of one codec, and
    goes where its port goes by the reference to the port.

    Args:
        plan: The pairing; its off-inventory names are the candidates.
        operator_map: The operator's own entries, as applied.
        names: Source port to the name it has on the target, as the
            pairing (and any pinned label) decided.
        stated: Each sub-interface whose config states its port,
            with the port and its unit -- its tag, or the inner tag of
            one that matches two
            (:func:`~netcanon.migration.canonical.port_names.stated_sub_interfaces`);
            none if not given.

    Returns:
        A rename-map entry for each sub-interface that follows its
        parent: the parent's target with the unit (or, for one whose
        config states its port, its own name), or ``None`` where the
        parent is dropped.
    """
    stated = stated or {}
    followers: dict[str, str | None] = {}
    for name in plan.off_inventory:
        if name in stated:
            parent = stated[name][0]
            if parent in operator_map:
                target = operator_map[parent]
            elif parent in names:
                target = names[parent]
            else:
                continue
            followers[name] = name if target else None
            continue
        parent, dot, unit = name.rpartition(".")
        # A unit suffix is a number.  A RouterOS port an operator named
        # ``ether1.backup`` is not a sub-interface of ``ether1``.
        if not (dot and unit.isdigit()):
            continue
        if parent in operator_map:
            target = operator_map[parent]
        elif parent in names:
            target = names[parent]
        else:
            continue
        followers[name] = f"{target}.{unit}" if target else None
    return followers


def _units_that_followed(
    plan: MappingPlan,
    operator_map: dict[str, str | None],
    names: dict[str, str | None],
    job: MigrationJob,
    stated: dict[str, tuple[str, int]] | None = None,
    tags: dict[str, int] | None = None,
    named_by_tag: bool = False,
    largest_unit: int | None = None,
) -> dict[str, str | None]:
    """Sub-interfaces the translator sent after their port, across
    vendors, read from the finished run.

    Between two configs of one codec :func:`_sub_interface_followers`
    writes an entry for each beforehand.  Across vendors the
    translator makes a unit follow its port by its own rule
    (``translate_port_names``), and which ones went is a fact about
    the run: a name it read as something else (a RouterOS VLAN
    interface named ``ether1.55``) did not.

    Args:
        plan: The pairing; its off-inventory names are the candidates.
        operator_map: The operator's own entries, as applied.  A unit
            they named is theirs, and has not "followed".
        names: Source port to its name on the target, as given to
            the run.
        job: The finished run.
        stated: Each sub-interface whose config states its port apart
            from its name, with the port and its unit: the translator
            sends it after its port named by its TAG -- the inner tag
            of one that matches two -- not by a unit its name does not
            have (RouterOS ``gn-mgmt`` on ``ether3``, tag 84, goes to
            ``Ethernet3.84``).  None if not given.
        tags: The tag each tagged interface is named by where it
            goes by its tag (``unit_tags``).  A unit
            numbered 0 that carries one goes named by it (``.0`` is
            the port itself everywhere but on Junos), and so does a
            unit numbered above *largest_unit*, and every unit with
            one onto a target that names a sub-interface by its tag
            (*named_by_tag*), as the translator sends them
            (``goes_by_its_tag``).  None if not given.
        named_by_tag: Whether the target names a sub-interface by its
            tag (``CodecBase.units_are_named_by_their_tag``).
        largest_unit: The highest unit the target numbers
            (``CodecBase.largest_unit``), or None.

    Returns:
        Each unit that is where its port is, with the name it has
        there -- or ``None`` where it went with a dropped port.
        Whether the unit took an 802.1Q tag with it is not asked
        here; the caller sets one that did not apart
        (``MappingPlan.untagged_units``).
    """
    from ..migration.canonical.port_names import goes_by_its_tag, split_unit

    gone = set(job.port_drops)
    followed: dict[str, str | None] = {}
    stated = stated or {}
    tags = tags or {}
    for name in plan.off_inventory:
        if name in stated:
            port, tag = stated[name]
            split: tuple[str, str] | None = (port, str(tag))
        else:
            split = split_unit(name)
        if split is None or name in operator_map:
            continue
        port, unit = split
        if port not in operator_map and port not in names:
            continue
        if name in gone:
            if port in gone:
                followed[name] = None
            continue
        if name in tags and name not in stated and goes_by_its_tag(
            unit, same_codec=False, named_by_tag=named_by_tag, largest_unit=largest_unit,
        ):
            unit = str(tags[name])
        on = job.port_renames.get(port)
        if on is None:
            # A port the config has no line for is in no record of the
            # run (_with_the_ports_of_units): it is where it was given.
            given = names.get(port)
            on = given if isinstance(given, str) else port
        where = f"{on}.{unit}"
        if job.port_renames.get(name, name) == where:
            followed[name] = where
    return followed


def _undecided_clashes(
    every: list[str],
    used: list[str],
    merged: dict[str, str | None],
    job: MigrationJob,
    target_names: list[str],
    source_names: list[str] | None = None,
    fold_source: bool = True,
    fold_target: bool = True,
    hardware: dict[str, str] | None = None,
) -> list[str]:
    """Names nobody decided that the finished run put somewhere they
    must not be.

    Two cases, both read from the run rather than predicted:

    * a name ended on a target that another name also ended on, and at
      least one of them is a hardware port the config uses.  Every
      member the pairing or the operator decided stays; the undecided
      ones lose.  Where NONE was decided, one keeps the name — a port
      of the declared source if there is one, else a hardware port,
      else the first — because the clash is among names the
      translator alone placed, and deleting all of them would lose a
      port whose place was good.
    * a LOGICAL name (an aggregate, say) ended on a port of the
      declared target.  Nothing may share that name with it yet, but a
      physical port of the target is not where an aggregate belongs.

    Args:
        every: Every name the config references.
        used: The hardware ports among them.
        merged: The map the run was given: a key is a decided name.
        job: The finished run.
        target_names: The ports of the declared target.
        source_names: The ports of the declared source, as the config
            names them.
        fold_source: Source names compare without regard to case.
        fold_target: Target names do.
        hardware: Which hardware each name's port is looked up by in
            the output, on a target that keeps a factory name beside a
            port's own (RouterOS).  Two names on one piece of
            hardware clash although they share no name.
    """
    from ..migration.port_mapping import fused_targets, name_key

    ports = set(used)
    own = set(source_names or ())
    losers: set[str] = set()
    clashes = list(fused_targets(
        every, job.port_renames, job.port_drops, involving=used,
        fold_source=fold_source, fold_target=fold_target,
    ).values())
    if hardware:
        clashes.extend(fused_targets(
            every, {**job.port_renames, **hardware}, job.port_drops,
            involving=used, fold_source=fold_source, fold_target=fold_target,
        ).values())
    for names in clashes:
        undecided = [name for name in names if name not in merged]
        if len(undecided) == len(names):
            # The declared device's own port before a name the device
            # does not list, whichever the config wrote first.
            keeper = next(
                (n for n in undecided if n in own),
                next((n for n in undecided if n in ports), undecided[0]),
            )
            undecided = [name for name in undecided if name != keeper]
        losers.update(undecided)
    gone = set(job.port_drops)
    on_target = {name_key(name, fold_target) for name in target_names}
    for name in every:
        if name in ports or name in merged or name in gone:
            continue
        if name_key(job.port_renames.get(name, name), fold_target) in on_target:
            losers.add(name)
    return sorted(losers)


def _says_it_left_out(left_out: list[tuple[str, str]]) -> TransformCallable:
    """A transform that hands the comment lines of *left_out* to the
    tree that is rendered.  The list is read when the transform runs:
    it is filled between the first translation and the second."""
    def transform(intent: Any) -> Any:
        if left_out:
            intent._left_out.extend(left_out)
        return intent

    return transform


def _names_the_target_device(inventory: Inventory) -> TransformCallable:
    """A transform that notes the ports of the declared target device on
    the tree that is rendered (``CanonicalIntent._ports_of_target``),
    each with its switch's model and without a management port."""
    models = {member.rank: member.model for member in inventory.members}
    ports = {
        port.name.lower(): models.get(port.member_rank or 0, "")
        for port in inventory.ports if port.role != "mgmt"
    }

    def transform(intent: Any) -> Any:
        intent._ports_of_target = dict(ports)
        return intent

    return transform


def _classified_kind(codec: CodecBase, name: str) -> str | None:
    """The kind *codec*'s classifier reads *name* as, or ``None`` where
    it reads none or fails on it: a question about a name is a courtesy
    to the plan, and must not be able to fail the job."""
    classify = getattr(codec, "classify_port_name", None)
    try:
        identity = classify(name) if classify is not None else None
    except Exception:
        return None
    return identity.kind if identity is not None else None


def _reads_as_a_port(codec: CodecBase, name: str) -> bool:
    """*codec*'s classifier reads *name* as a hardware port
    (:func:`_classified_kind`)."""
    from ..migration.canonical.port_names import HARDWARE_PORT_KINDS

    return _classified_kind(codec, name) in HARDWARE_PORT_KINDS


def _unlisted_landings(
    every: list[str],
    used: list[str],
    merged: dict[str, str | None],
    job: MigrationJob,
    source: CodecBase,
    target: CodecBase,
    target_names: list[str],
    fold_target: bool,
) -> dict[str, str]:
    """Logical names nobody decided that the run put on a PORT the
    declared target does not list.

    The complement of the second case of :func:`_undecided_clashes`.
    A VLAN interface a source codec reads as a port (FortiGate ``DMZ``
    as a physical port, ``MGMT`` as the management port) was formatted
    as one for the target (``GigabitEthernet0/1``; ``em1``; the
    ``oobm`` block).  The translator goes by what the config states
    now, and this reads the finished run for a name that still got
    there.  If the target device has that port the name is displaced;
    if it has not, nothing collides — and the interface's config is on
    a port the device does not have, in a job that reported success.
    Not dropped (nothing shares the name); listed, and the job asks
    for a decision.

    It lists too much in one case that is known: a VLAN interface that
    follows its parent port (OPNsense ``vlan0.10`` onto Junos
    ``xe-0/0/0.10``) is where it belongs, and is listed because no
    device lists its ports' sub-interfaces.

    A name counts when the result reads as a hardware port to the
    TARGET codec, or when the SOURCE codec read the name itself as
    one: a target's own form for a management port need not read back
    as anything (AOS-S ``oobm``).  A LAG, an SVI or a loopback that
    was given the target's own form for one is where it belongs.

    Args:
        every: Every name the config references.
        used: The hardware ports among them — not logical names, and
            reported as off-inventory when the model lacks them.
        merged: The map the run was given: a key is a decided name.
        job: The finished run.
        source: Source codec.
        target: Target codec.
        target_names: The ports of the declared target.
        fold_target: Target names compare without regard to case.
    """
    from ..migration.port_mapping import name_key

    ports = set(used)
    on_target = {name_key(name, fold_target) for name in target_names}
    found: dict[str, str] = {}
    for name in every:
        if name in ports or name in merged:
            continue
        # ``port_renames`` holds only names that changed, and none
        # that was dropped.
        final = job.port_renames.get(name)
        if not final or name_key(final, fold_target) in on_target:
            continue
        if _reads_as_a_port(target, final) or _reads_as_a_port(source, name):
            found[name] = final
    return found


def _stale_next_hops(
    tree: Any,
    job: MigrationJob,
    same_codec: bool,
    positions: dict[str, str | None],
) -> list[str]:
    """Destinations of static routes whose next hop still names a
    source port the run moved or dropped.

    The translator rewrites a ``gateway`` that is exactly the name of
    an interface of the tree (and, between two configs of one codec,
    such a name with a unit), and removes the route when that
    interface is dropped.  Across vendors it writes such a next hop,
    and a Junos unit 0 of an interface (``next-hop et-0/0/24.0``), as
    a route out of the interface
    (:func:`~netcanon.migration.canonical.port_names.interface_next_hop`).
    What it leaves as written: across vendors a unit the config gives
    no interface record of its own (``et-0/0/24.7`` beside an
    ``et-0/0/24`` with no unit 7), a list of gateways held in one
    route (no parser makes one now: a RouterOS
    ``gateway=ether1,ether2`` is a route a gateway, each of which
    follows its port) — and a next hop that names a port of the
    declared source the config gives no interface record, which the
    translator cannot know is a port.  Read here from the parsed
    source tree, the finished run and the pairing, so the plan can
    say it.

    A list that names the same ports after the run as before — its own
    two members exchanged — is still right, and is not listed.

    Args:
        tree: The parsed source tree.
        job: The finished run.
        same_codec: Source and target are one codec.
        positions: For every port of the declared source, by the name
            the config uses: the target port it is paired with, or
            ``None`` where it has no place.
    """
    from ..migration.canonical.port_names import interface_next_hop, route_port_reference

    named = {iface.name for iface in tree.interfaces}
    gone = set(job.port_drops)

    def now(name: str) -> str | None:
        """Where the port *name* is after the run; ``None`` if gone."""
        if name in named:
            return None if name in gone else job.port_renames.get(name, name)
        return positions.get(name, name)

    stale: list[str] = []
    for route in tree.static_routes:
        if not route.gateway or (route.interface and route.interface in gone):
            continue
        # Across vendors, written as a route out of the interface it
        # names, under that interface's new name -- or removed with it.
        if not same_codec and interface_next_hop(route, named) is not None:
            continue
        reference = route_port_reference(route, named)
        if reference is not None:
            port, unit = reference
            # Followed, or removed with its port -- except a unit hop
            # across vendors, which is rewritten only on a drop.
            if port in gone or same_codec or not unit:
                continue
            if now(port) != port:
                stale.append(route.destination)
            continue
        hops: list[str] = []
        for hop in route.gateway.split(","):
            hop = hop.partition("@")[0].strip()
            port, dot, unit = hop.rpartition(".")
            candidates = [hop, port] if dot and unit.isdigit() else [hop]
            hops.extend(
                name for name in candidates
                if name in named or name in positions
            )
        # A hop that went is ``None`` there, which no hop is: one
        # comparison covers "moved" and "gone".
        if hops and {now(name) for name in hops} != set(hops):
            stale.append(route.destination)
    return stale


def _management_form(source: CodecBase, target: CodecBase, name: str) -> str:
    """The name the ordinary translation gives a management port
    called *name* on the target (``oobm`` on AOS-S), or ``""`` when
    the target has no form for one or the name cannot be read."""
    try:
        identity = source.classify_port_name(name)
        if identity is None or identity.kind == "unknown":
            return ""
        identity = identity.model_copy(update={"kind": "mgmt"})
        return target.format_port_identity(identity) or ""
    except Exception:
        # Naming a form is a courtesy to the report; it must not be
        # able to fail the job.
        return ""


def _read_operator_map(
    port_rename_map: dict[str, str | None] | None,
    target_names: list[str],
    fold_target: bool,
) -> tuple[dict[str, str | None], list[str]]:
    """The operator's port map as it will be applied, and the keys of
    the entries that were set aside.

    A target is stripped, and -- where another letter case cannot be
    another interface on the target platform (it has no case, or it
    names every interface itself in lower case) -- re-spelt the way
    the declared target spells that port, so ``1/a1`` cannot be passed
    off as a second port beside ``1/A1``.  Where an operator chooses
    interface names as free text (FortiOS, RouterOS) a name is taken
    as typed: ``DMZ`` beside a port ``dmz`` is the operator's own
    interface, not a misspelling of the port.

    An entry whose target is blank, or is neither text nor ``None``,
    decides nothing and is set aside: passed on, a blank would render a
    port with no name and a non-text value would replace the pairing's
    entry with nothing.  Blank is what the translator calls blank
    (:func:`~netcanon.migration.canonical.port_names.names_a_target`):
    a target that draws nothing, such as a zero-width space, as much
    as an empty one.  (The API's model refuses both; a direct caller
    can send either.)
    """
    from ..migration.canonical.port_names import names_a_target
    from ..migration.port_mapping import name_key

    spelt: dict[str, list[str]] = {}
    if fold_target:
        for name in target_names:
            spelt.setdefault(name_key(name), []).append(name)
    operator_map: dict[str, str | None] = {}
    ignored: list[str] = []
    for key, value in (port_rename_map or {}).items():
        if value is None:
            operator_map[key] = None
            continue
        if not isinstance(value, str) or not names_a_target(value):
            ignored.append(key)
            continue
        text = value.strip()
        same = spelt.get(name_key(text), [])
        operator_map[key] = same[0] if len(same) == 1 else text
    return operator_map, ignored


def _taken_with_dropped_ports(
    tree: Any, port_drops: list[str],
) -> tuple[set[str], dict[str, list[str]]]:
    """What the ports a run dropped took with them.

    The translator removes a route or a DHCP pool that names a dropped
    port, a dropped member from its LAG, a VRRP track entry, a VTEP
    source and a tunnel's source; the job reports only the port.  Read
    here from the parsed SOURCE tree and the job's drop list, so the
    plan can say it.

    Returns:
        The dropped names, and the outcome lists keyed as
        :func:`settle_plan` takes them.
    """
    from ..migration.canonical.port_names import route_port_reference

    dropped = set(port_drops)
    named = {iface.name for iface in tree.interfaces}
    emptied_lags: list[str] = []
    shrunk_lags: list[str] = []
    # The interfaces that say they belong to each LAG, read once.  Asked
    # of every interface for every LAG, a config of thousands of each
    # cost their product.
    belongs: dict[str, set[str]] = {}
    for iface in tree.interfaces:
        if iface.lag_member_of:
            belongs.setdefault(iface.lag_member_of, set()).add(iface.name)
    for lag in tree.lags:
        members = {member for member in lag.members if member}
        if lag.name:
            members.update(belongs.get(lag.name, ()))
        lost = members & dropped
        if members and lost == members:
            emptied_lags.append(lag.name)
        elif lost:
            shrunk_lags.append(lag.name)

    def route_lost(route: Any) -> bool:
        if route.interface and route.interface in dropped:
            return True
        # A next hop that is an interface name, not an address.
        reference = route_port_reference(route, named)
        return reference is not None and reference[0] in dropped

    return dropped, {
        "emptied_lags": emptied_lags,
        "shrunk_lags": shrunk_lags,
        "lost_routes": [
            route.destination for route in tree.static_routes if route_lost(route)
        ],
        "lost_dhcp_pools": [
            pool.network or pool.interface for pool in tree.dhcp_servers
            if pool.interface and pool.interface in dropped
        ],
        "lost_tracking": sorted({
            iface.name for iface in tree.interfaces
            if iface.name not in dropped and any(
                tracked in dropped
                for group in iface.vrrp_groups
                for tracked in group.track_interfaces
            )
        }),
        "lost_vtep_sources": sorted({
            vx.source_interface for vx in tree.vxlan_vnis
            if vx.source_interface and vx.source_interface in dropped
        }),
        "lost_tunnel_sources": sorted({
            iface.name for iface in tree.interfaces
            if iface.name not in dropped
            and iface.tunnel_source_interface in dropped
        }),
    }


def _key_by_the_configs_name(
    operator_map: dict[str, str | None],
    plan: MappingPlan,
    every: list[str],
    ignored: list[str],
    fold_source: bool,
) -> list[str]:
    """Re-key, in place, an operator's entry that names a port some
    other way than the config does: in another letter case, where the
    source platform's names have none, or by its FACTORY name where
    the config has a name of its own for the port.

    The key of an entry is the name the config uses.  On a platform
    without letter case ``1/a1`` is the port the config calls
    ``1/A1`` (:func:`~netcanon.migration.canonical.port_names.
    key_by_the_configs_spelling`, the rule the translator applies).
    It is applied HERE as well, before the operator's entries are
    merged with the pairing's: the pairing has an entry of its own for
    every port it placed, under the config's spelling, and merged
    first that entry is the one the translator finds -- the
    operator's was then "ignored", a requested drop was not made, and
    where it was applied the plan still called the port undecided.

    A RouterOS port
    the operator called ``core-a`` is ``core-a`` there — but the
    device model, which an operator may be reading, lists ``ether2``.
    With devices declared the plan knows which port that is
    (``labelled_ports``), so ``{"ether2": ...}`` is taken for
    ``core-a`` rather than ignored: ignored, a requested drop was not
    made and the job still reported success.

    Only where it cannot be read two ways: the key is not itself a
    name the config uses, and the port has no real entry under its
    own name.  Otherwise the entry is left as it is, and the
    translator says it matched nothing.  An entry that was set aside
    for a blank target is re-keyed the same way, so that it is still
    reported, once.  A blank entry beside a real one for the same
    port decided nothing and is nobody's: the real one stands, and
    nothing is said to have been ignored.

    Args:
        operator_map: The operator's entries, as applied; re-keyed in
            place.
        plan: The pairing, whose ``labelled_ports`` says which port a
            factory name is.
        every: Every name the config references.
        ignored: Keys of the entries that were set aside; re-keyed in
            place.
        fold_source: The source platform's names have no letter case.

    Returns:
        A line for each entry set aside because another spelling of
        a name the config writes in more than one letter case has the
        entry that stands -- the translator, handed the merged map,
        never sees it -- for the job's warnings.
    """
    from ..migration.canonical.port_names import (
        key_by_the_configs_spelling,
        single_spellings,
    )

    present = set(every)
    said: list[str] = []
    if fold_source:
        said = [
            f"port_rename: source port {key!r} is another spelling of "
            f"{stands!r}, which has an entry of its own; entry ignored"
            for key, stands in key_by_the_configs_spelling(operator_map, every)
        ]
        one_way = single_spellings(every)
        for index, key in enumerate(ignored):
            name = one_way.get(key.casefold())
            if key not in present and name is not None and name not in operator_map:
                ignored[index] = name
    by_factory = {factory: name for name, factory in plan.labelled_ports.items()}
    for key in [key for key in operator_map if key not in present]:
        name = by_factory.get(key)
        if name is not None and name not in operator_map:
            operator_map[name] = operator_map.pop(key)
    for index, key in enumerate(ignored):
        name = by_factory.get(key)
        if key not in present and name is not None and name not in operator_map:
            ignored[index] = name
    ignored[:] = list(dict.fromkeys(key for key in ignored if key not in operator_map))
    return said


def _management_forms(
    plan: MappingPlan,
    source: CodecBase,
    target: CodecBase,
    operator_map: dict[str, str | None],
    fold_target: bool,
) -> dict[str, str]:
    """For each used management port the target model has no place
    for, the form the ordinary translation gives one on this target.

    An override that names that form in another spelling is re-spelt,
    in place, in *operator_map*: ``OOBM`` is ``oobm``, and a renderer
    matches the form exactly.

    Args:
        plan: The pairing; its unplaced management ports are read.
        source: Source codec.
        target: Target codec.
        operator_map: The operator's entries, as applied; re-spelt in
            place.
        fold_target: Target names compare without regard to case.

    Returns:
        Source management port to the form the target gives one
        (``""`` where it has none).
    """
    from ..migration.port_mapping import name_key

    forms = {
        port.source: _management_form(
            source, target, plan.labelled_ports.get(port.source, port.source),
        )
        for port in plan.unplaced if port.used and port.role == "mgmt"
    }
    for key, form in forms.items():
        value = operator_map.get(key)
        if (
            isinstance(value, str) and form
            and name_key(value, fold_target) == name_key(form, fold_target)
        ):
            operator_map[key] = form
    return forms


def _hardware_binder(
    plan: MappingPlan,
    factory_of: dict[str, str],
    own_names: list[str],
    sent: dict[str, str | None],
    target_names: list[str],
    fold_target: bool,
    same_codec: bool,
    hardware: dict[str, str],
) -> TransformCallable:
    """A transform that sets, on every port the mapping can account
    for, the factory name the target finds it by — and records it in
    *hardware*.

    For a target that looks a port up by a factory name beside the
    port's own (``CodecBase.ports_keep_a_factory_name``).  Runs after
    the port translator, which renames and never touches the field.

    Which port of the SOURCE an interface of the translated tree is:
    the one whose factory name it still carries, where the source
    config recorded one; else the port of the declared source whose
    name the map sent to this interface's name.  The second matters as
    much as the first — a RouterOS config states a factory name only
    on a port it has an ``/interface ethernet`` line for, and another
    vendor's config states none.

    Where that port then is: a port whose name in the output is a
    port of the declared target IS that port.  A port under any other
    name — one an operator gave it, in the source config or in their
    map — is on the hardware its pairing gave it.  A port nobody
    placed stays on the hardware it had, between two configs of one
    codec; from another vendor it had none this target knows.

    Args:
        plan: The pairing.
        factory_of: The name the source config uses for a port, to
            the port's factory name, where the config states one.
            Empty unless the source codec records factory names.
        own_names: The ports of the declared source, as the config
            names them.
        sent: The rename map of the run (source name to target name,
            ``None`` for a drop).
        target_names: The ports of the declared target.
        fold_target: Target names compare without regard to case.
        same_codec: Source and target are one codec.
        hardware: Filled on each run: the name the SOURCE config uses
            for a port, to the factory name the port ended with.
    """
    from ..migration.port_mapping import name_key

    pair_of = {pairing.source: pairing.target for pairing in plan.used_pairings}
    source_of = {factory: name for name, factory in factory_of.items()}
    spelt = {name_key(name, fold_target): name for name in target_names}
    own = set(own_names)

    def bind_hardware(moved: Any) -> Any:
        hardware.clear()
        # A port that carries no factory name is found by where the
        # map sent its name.
        arrived: dict[str, str] = {}
        for name, final in sent.items():
            if isinstance(final, str) and name in own and name not in factory_of:
                arrived.setdefault(final, name)
        for iface in getattr(moved, "interfaces", None) or []:
            factory = getattr(iface, "default_name", "")
            was = source_of.get(factory, "") if factory else arrived.get(iface.name, "")
            if not was:
                continue
            port = spelt.get(name_key(iface.name, fold_target))
            if port is None:
                port = pair_of.get(was)
            if port is None and not factory and same_codec:
                # Nobody placed it, and its own name is its factory
                # name: it stays on that hardware.
                port = was
            if port is not None:
                iface.default_name = port
            if iface.default_name:
                hardware[was] = iface.default_name
        return moved

    return bind_hardware


def _unbound_hardware(
    target: CodecBase,
    job: MigrationJob,
    hardware: dict[str, str],
    expected: dict[str, str],
    every: list[str],
    read_back: Any = _NOT_READ,
) -> tuple[list[str], bool]:
    """Ports the output does not look up by the hardware the mapping
    put them on.

    *hardware* is what :func:`_hardware_binder` wrote on the tree.
    Whether the renderer then wrote a line that finds the port by it
    is the renderer's affair: the RouterOS one writes no Ethernet line
    for an interface whose name reads as a VLAN, a bridge, a LAG or a
    loopback, whatever factory name the interface carries.  So the
    output is read back with the target's own parser, and none of the
    renderer's rules is re-derived here.

    A port is confirmed by ITS OWN line: an interface of the output
    under the port's name that is looked up by the port's hardware --
    and by no list that names it cutting the name (below: a LAG
    member with a line of its own is still named in ``slaves=``).
    That another interface is looked up by the same hardware says
    nothing for this port.  Two allowances, both for what a parser
    cannot give back: where several names ended on one name the
    parser keeps one of their lines, so a line under that name that
    looks up the hardware of ONE of them counts for each; and where
    the parser reads a name back otherwise than it was written (a
    line break in it), a line looked up by the port's hardware under
    a name NO name of the job ended on counts.

    *expected* is the other half.  A port the config names only as a
    LAG member or in a route has no interface, so the binder had
    nothing to write a factory name on and the renderer no line to
    write.  Under the name of the target port it was paired with it
    needs none.  Under any other name it is looked up by nothing, and
    that matters where the output USES the name.  An allowance
    applies there too, and to a port with a line of its own: the
    RouterOS parser cuts a member list (``slaves=``) at each comma,
    and a next hop (``gateway=``) at a comma, an ``@`` (a routing
    table) and a ``%`` (an interface after an address), so a name
    holding one of them is not given back whole.  It is judged by
    each piece that each list's cutting makes of it: where the
    output names a piece, the name was written into a list that
    cut it.  A name none of whose pieces the parser gives back as a
    name, or that has a line break in it, is NOT caught: ``@a`` or
    ``x@a`` as a next hop is a gateway resolved in the routing table
    ``a``, and the parser leaves a route of a table other than
    ``main`` out; the entry of a port with no line of its own is then
    listed off-target only.  White space and a double quote are
    no longer among them: the renderer writes each list as one
    string where it holds any character outside a bare value, and
    the parser reads the string back whole.

    Args:
        target: The target codec.
        job: The finished run.
        hardware: The name the source config uses for a port, to the
            factory name the binder gave it.
        expected: Placed ports the binder recorded nothing for, whose
            name in the output is not a port of the target: source
            name to the target port each was paired with.
        every: Every name the config references.
        read_back: The output as the target's parser read it, where
            the caller has read it already (``None``: it could not
            be, :func:`_read_the_output`); read here otherwise.

    Returns:
        The keys of *hardware* that no line of their own looks up by
        that hardware, then the keys of *expected* whose name the
        output uses; and whether the output could be read back at all
        (``False``: every key of both is returned, confirmed by
        nothing).
    """
    if not hardware and not expected:
        return [], True
    from ..migration.canonical.port_names import collect_port_names

    renames = job.port_renames or {}
    gone = set(job.port_drops or ())

    def final(name: str) -> str:
        return renames.get(name, name)

    if read_back is _NOT_READ:
        read_back = _read_the_output(target, job, "port mapping")
    if read_back is None:
        return [*hardware, *expected], False
    # The name an interface has in the output -> the factory names it
    # is looked up by; and every name the output refers to.
    looked_up: dict[str, set[str]] = {}
    try:
        for iface in getattr(read_back, "interfaces", None) or []:
            if iface.default_name:
                looked_up.setdefault(iface.name, set()).add(iface.default_name)
        used = set(collect_port_names(read_back))
        # A next hop can name an interface too, and is not in that
        # list.  (After an address -- ``10.0.5.2%WAN`` -- the parser
        # gives the name as the route's interface, which is.)
        hops: set[str] = set()
        for route in getattr(read_back, "static_routes", None) or []:
            hops.update(
                hop.partition("@")[0].strip() for hop in (route.gateway or "").split(",")
            )
            if route.interface:
                hops.add(route.interface)
        used |= hops
    except LimitExceeded as exc:
        # The translation is done and stands; what was refused is
        # reading it back.  Say that, and why.
        job.warnings.append(
            f"port mapping: the output was not read back with the target codec: {exc}"
        )
        return [*hardware, *expected], False
    except Exception:
        return [*hardware, *expected], False

    ends = Counter(final(name) for name in {*every, *hardware} if name not in gone)
    # The hardware of every recorded port, by the name the port ended on.
    on: dict[str, set[str]] = {}
    for name, where in hardware.items():
        on.setdefault(final(name), set()).add(where)
    holders: dict[str, set[str]] = {}
    for shown, factories in looked_up.items():
        for factory in factories:
            holders.setdefault(factory, set()).add(shown)

    def bound(name: str, where: str) -> bool:
        mine = final(name)
        if where in looked_up.get(mine, ()):
            return True
        # The line under a shared name has to look one of the sharers
        # up.  A parser can report a factory name it never read (the
        # RouterOS one gives ``ether1.10`` itself as one), and that is
        # no line.
        if ends[mine] > 1 and looked_up.get(mine, set()) & on.get(mine, set()):
            return True
        return any(not ends[shown] for shown in holders.get(where, ()))

    def cut_in_a_list(name: str) -> bool:
        # The parser cuts every list at each comma, and a next hop at
        # an ``@`` and a ``%`` as well: a name that holds one is given
        # back in pieces.  Judged by every piece of each cutting, not
        # the first alone -- ``a%b,c`` in ``slaves=`` is ``a%b`` and
        # ``c``, and ``,a`` is ``a`` -- and a next hop's pieces are
        # looked for among the next hops: ``x@y`` is whole in
        # ``slaves=``, whatever ``x`` is (see the docstring for what
        # this does not catch).
        for cuts, read in ((",", used), (",@%", hops)):
            pieces = [name]
            for ch in cuts:
                pieces = [piece for part in pieces for piece in part.split(ch)]
            if len(pieces) > 1 and any(piece in read for piece in pieces if piece):
                return True
        return False

    def refers_to(name: str) -> bool:
        return name in used or cut_in_a_list(name)

    # A port its own line finds is no less lost to a list that cuts its
    # name: ``set [ find default-name=sfp-sfpplus1 ] name="my,port"``
    # beside ``slaves="my,port,sfp-sfpplus2"``, a LAG of a member ``my``.
    unbound = [
        name for name, where in hardware.items()
        if not bound(name, where) or cut_in_a_list(final(name))
    ]
    unbound.extend(name for name in expected if refers_to(final(name)))
    return unbound, True


def _mapping_message(plan: MappingPlan, dropped: set[str]) -> str:
    """The sentence a job's ``error`` carries when the port mapping
    leaves something to decide, or ``""``."""
    if not plan.applied:
        reason = plan.warnings[0].removeprefix("port mapping: ") if plan.warnings else ""
        return f"Port mapping was not made: {reason}." if reason else (
            "Port mapping was not made."
        )
    sentences: list[str] = []
    if plan.unresolved_ports:
        sentence = (
            f"{len(plan.unresolved_ports)} name(s) in the source "
            f"config need a decision: a port with no place on the "
            f"target device, a management port the target model "
            f"lists no place for, a name that is not a port of the "
            f"declared source device, or a name that was displaced "
            f"or given a port the target does not list."
        )
        if dropped.intersection(plan.unresolved_ports):
            sentence += " Unplaced ports were dropped from the output."
        sentences.append(sentence)
    if plan.fused:
        sentences.append(
            f"{len(plan.fused)} target port(s) received more than "
            f"one source port."
        )
    if sentences:
        sentences.append("Review the port mapping and map or drop each one.")
    if plan.stale_next_hops:
        sentences.append(
            f"{len(plan.stale_next_hops)} static route(s) still name, "
            f"as next hop, an interface that has another name in the "
            f"output, or is not in it; correct them by hand."
        )
    if plan.unbound_ports:
        sentences.append(
            f"{len(plan.unbound_ports)} port(s) are not looked up by "
            f"their hardware in the output; give each a port of the "
            f"target, or - where the config has an interface for it - "
            f"another name."
        )
    return "Port mapping is incomplete: " + " ".join(sentences) if sentences else ""


def run_plan_with_models(
    source: CodecBase,
    target: CodecBase,
    raw_text: str,
    source_inventory: Inventory,
    target_inventory: Inventory,
    port_rename_map: dict[str, str | None] | None = None,
    vlan_rename_map: dict[int, int | None] | None = None,
    local_user_rename_map: dict[str, str | None] | None = None,
    snmp_community_rename_map: dict[str, str | None] | None = None,
    snmpv3_user_rename_map: dict[str, str | None] | None = None,
    transforms: list[TransformCallable] | None = None,
    transform_specs: list[TransformSpec] | None = None,
    force: bool = False,
) -> MigrationJob:
    """Model-aware pipeline entry: pair ports by position, then translate.

    The name-shape translator cannot know that the 49th port of one
    switch is the first uplink of another.  Given the inventory of
    each device (see :mod:`netcanon.migration.device_models`), this
    function pairs the ports the source config uses with the target's
    by position (:func:`~netcanon.migration.port_mapping.plan_port_mapping`),
    merges the operator's own overrides over that pairing, and runs
    :func:`run_plan_with_overrides` with the result.  The translator
    applies an explicit rename entry ahead of its own guess, so the
    pairing reaches the output as an ordinary rename map.

    What the pairing decides:

    * a used source port with a position on the target is renamed to
      the target port there;
    * a used access or uplink port with NO position on the target is
      dropped from the output and listed in ``job.port_drops`` — never
      left under its old name, which on a same-vendor pair could be
      the name another port was just mapped to;
    * a sub-interface (``ge-0/0/0.54``) follows its parent port, and
      is dropped with it: between two configs of the same codec by an
      entry made here, across vendors by the translator's own rule
      for a unit, read back from the run.  Either way it is recorded
      in ``port_mapping_plan.sub_interfaces`` -- unless, across
      vendors, the parsed source holds no 802.1Q tag for it (its
      platform's parser reads none, or did not read the line, or
      the config states none).
      The output then has an interface of that name with no tag,
      which nothing else in the job would say: the unit is recorded
      in ``untagged_units`` instead and still asks for a decision.
      So does a unit the plan does not take for a unit of its port
      (typed in another letter case than the port, or a unit of a
      unit): the run shows it went where its port went, and it is
      recorded in ``unvouched_units``.

    What it leaves to the name-shape translator, and then checks:

    * an unplaced management port, a name the config uses that is not
      a port of the declared source (off-inventory), and every logical
      name — a LAG, an SVI, a loopback.  Between two configs of one
      codec the translator leaves such a name as it is written;
      across vendors it gives it the target's form.  Either can be a
      port the pairing gave to something else —
      the same fusion, by another door.  So the finished run is
      inspected, over EVERY name the config references and not only
      the hardware ones: where two names ended on one target, or a
      logical name ended on a port of the target, every name that
      neither the pairing nor the operator decided is dropped (it is
      **displaced**) and the translation is run once more.  Where no
      name in a clash was decided, one keeps the name.  A logical name
      that was given a port-shaped name the target does NOT list
      collides with nothing and is not dropped; it is listed
      (``landed_off_target``) and asks for a decision.  The translator
      is its own oracle here; none of its rules is re-derived.

    **A port with two names.**  RouterOS keeps a port's factory name
    (``ether2``) beside the name an operator gave it (``core-a``), and
    every other line of the config uses the second.  The factory name
    is the hardware and is what a device model lists; the translator,
    which is shared with every translation, never touches it.  It is
    handled here, where the target device is known:

    * the port is found in the source model by its factory name and
      is known everywhere else — in the plan, in the job's lists, as
      the key of an operator's entry — by the name the config uses
      (``port_mapping_plan.labelled_ports``);
    * onto another vendor, where a port has one name, that name
      becomes the port it was paired with;
    * between two RouterOS configs the port keeps the operator's
      name.

    **A target that finds a port by a factory name**
    (``CodecBase.ports_keep_a_factory_name``; RouterOS) is given one
    for every port the mapping placed that the config has an
    interface for, whatever vendor the config came from and whether
    or not the source config stated one (:func:`_hardware_binder`).
    A placed port with no interface -- a LAG member, a route's
    interface -- has no line to carry one; it needs none under the
    target port's name, and is reported if an entry names it
    (:func:`_unbound_hardware`).  An operator's entry whose target is
    a port of the declared target moves the port there; one whose
    target is not gives the port that NAME and changes nothing about
    its hardware.  Only a declared target can tell the two apart —
    ``sfp1`` is a port of one RouterOS model and a short name for
    ``sfp-sfpplus1`` on another — which is why a request that
    declares no devices never moves a factory name.  Where the
    hardware ended is read back from the tree that was rendered
    (``port_mapping_plan.target_hardware``), two ports on one piece
    of hardware are a clash although they share no name, and the
    rendered OUTPUT is read back for the line that looks each port up
    (:func:`_unbound_hardware`, ``port_mapping_plan.unbound_ports``).
    A config that looks two interfaces up by one factory name is not
    paired at all.

    An entry in *port_rename_map* replaces the plan's entry for that
    port, whatever the plan decided.  An entry keyed by the factory
    name of a port the config calls something else is taken for that
    port.  Where another letter case cannot be another interface on
    the target platform (``port_names_case_sensitive`` is false: it
    has no case, or it names every interface itself in lower case)
    the target is read as the declared target device spells it —
    ``1/a1`` and `` 1/A1`` are the port ``1/A1``; elsewhere it is
    stripped and taken as typed.  An entry with a blank target is set aside: it would
    render a port with no name, and decides nothing.  Where the
    operator's own entries point two ports at one target name, that is
    done as they asked and reported (``port_mapping_plan.fused``).  An
    entry for a name that is not a hardware port of the source is
    reported as off the target device (``off_target``) only where the
    name it gives reads as a hardware port to the target:
    ``{"LAG_CORE": "ae0"}`` onto an EX4300 is where an aggregate
    belongs, and ``ge-0/0/99`` is a port the device does not have.

    Status.  A job that would have been ``completed`` is ``partial``,
    with ``job.error`` saying why, when

    * a used port was dropped, was off-inventory, was displaced, or is
      a management port kept although the target lists none, or a
      logical name landed on a port the target does not list — and
      the operator's map does not name it.  An entry for the port (a
      target, or an explicit ``None``) is them deciding it;
    * a target port received more than one source port, whoever
      decided it;
    * a static route still names, as next hop, an interface that
      has another name in the output, or is not in it
      (``stale_next_hops``);
    * a port is looked up by its hardware nowhere in the output
      (``unbound_ports``); or
    * no pairing could be made at all (one side lists no ports), so
      every name went by name shape although devices were declared; or
    * the translator left a name the pairing does not decide -- a
      loopback, a tunnel, a VLAN interface, an aggregate -- unsettled
      as :func:`run_plan_with_checked_names` reads it: two of them on
      one name of the output, one dropped, or one left under its
      source name as a foreign name on the target, and no entry names
      it (:func:`_names_the_pairing_leaves`).  Those names are on the
      job (``fused_ports``, ``unresolved_ports``,
      ``untranslated_ports``) and not on the plan, which keeps the
      hardware ports: no name is in both.

    A job that is already ``partial`` for another reason keeps its
    status and has the same sentence appended to ``job.error``.  The
    detail is on the plan as fields — ``unresolved_ports``,
    ``displaced``, ``fused``, ``off_target``, ``landed_off_target``,
    ``stale_next_hops``, ``unbound_ports``, ``sub_interfaces``,
    ``untagged_units``, ``unvouched_units``, and what a dropped port
    took with it (``emptied_lags``, ``shrunk_lags``, ``lost_routes``,
    ``lost_dhcp_pools``, ``lost_tracking``, ``lost_vtep_sources``,
    ``lost_tunnel_sources``) — so no client has to read it out of prose.

    The source is parsed here first, to learn which ports it uses, and
    again inside :func:`run_plan_with_overrides` — a third time when a
    name is displaced.  If that first parse fails, or yields something
    that is not a canonical tree, no pairing is attempted and the
    canonical failure is produced by the code that already produces
    it.  Reading the port names out of the tree cannot fail the job: a
    name a classifier cannot read is kept as it is.

    New function, per the frozen-signatures rule: the three older
    entries are unchanged.

    Args:
        source: Source codec.
        target: Target codec.
        raw_text: Source-vendor config text.
        source_inventory: The device the config came from.
        target_inventory: The device it is going to.
        port_rename_map: Operator overrides; they win over the pairing.
            Keyed by the name the CONFIG uses for a port.
        vlan_rename_map: As :func:`run_plan_with_overrides`.
        local_user_rename_map: As :func:`run_plan_with_overrides`.
        snmp_community_rename_map: As :func:`run_plan_with_overrides`.
        snmpv3_user_rename_map: As :func:`run_plan_with_overrides`.
        transforms: Applied after every override transform.
        transform_specs: Serialisable transform record.
        force: Skip the cross-device-class guard.

    Returns:
        The :class:`MigrationJob`, with ``port_mapping_plan`` set when
        a pairing was attempted and the output was rendered.  It is
        ``None`` when the source did not parse to a canonical tree or
        the job did not render (a parse failure, a refused device-class
        pair), whatever was declared.
    """
    from ..migration.canonical.intent import CanonicalIntent
    from ..migration.canonical.port_names import (
        collect_hardware_port_names,
        collect_port_names,
        factory_names,
        left_out_for_the_targets_ports,
        stated_sub_interfaces,
        unit_tags,
    )
    from ..migration.port_mapping import name_key, plan_port_mapping, settle_plan

    target_names = target_inventory.names()
    # Whether letter case is part of a name is a fact about each
    # platform, and each codec states it.
    # Read, not defaulted: there is no safe default for it.
    fold_source = not source.port_names_case_sensitive
    fold_target = not target.port_names_case_sensitive
    # A factory name is one codec's own way of saying which hardware a
    # port is.  Only a target of the same codec can write "this
    # hardware, under that name"; on any other the name IS the port.
    same_codec = source.name == target.name

    operator_map, ignored = _read_operator_map(
        port_rename_map, target_names, fold_target,
    )

    plan = None
    used: list[str] = []
    every: list[str] = []
    followers: dict[str, str | None] = {}
    # Entries set aside for another spelling of one name, as lines.
    spellings_aside: list[str] = []
    # The name the config uses for a port -> its factory name, for
    # every port that has one.
    factory_of: dict[str, str] = {}
    # The ports of the declared source, as the config names them.
    own_names: list[str] = source_inventory.names()
    try:
        tree = source.parse(raw_text)
    except LimitExceeded:
        # Refused, not unreadable.  run_plan meets the same limit
        # below -- a count is the same on every parse of one text, and
        # a request that is out of time does not start another stage
        # -- and makes the refused job of it.
        tree = None
    except Exception:
        # Not reported here: run_plan parses again below and turns the
        # same failure into the failed job it has always produced.
        tree = None
    if isinstance(tree, CanonicalIntent):
        every = collect_port_names(tree)
        # A port the operator named is found in the model by its
        # factory name, and known everywhere else by theirs; and one
        # factory name on two interfaces is a port that was renamed,
        # beside a line that still uses its old name.  Read the one
        # way a deployment proposal reads them too.
        factory = factory_names(tree)
        factory_of = factory.factory_of
        known_as = factory.known_as
        own_names = [known_as.get(name, name) for name in own_names]
        # A port of the declared source counts as used when the config
        # names it, whatever the codec's classifier makes of the name;
        # only a name OUTSIDE the inventory can be set aside as
        # "positively not hardware" (a loopback, a tunnel, an SVI).
        used = _with_the_ports_of_units(
            collect_hardware_port_names(
                tree,
                classify=getattr(source, "classify_port_name", None),
                always=own_names,
                fold=fold_source,
            ),
            own_names, fold_source,
            {name: port for name, (port, _unit) in stated_sub_interfaces(tree).items()},
        )
        plan = plan_port_mapping(
            source_inventory, target_inventory, used, known_as=known_as,
            one_hardware=factory.looked_up_twice,
        )
        # An operator may key an entry by another letter case of a
        # name, or by the factory name of a port the config calls
        # something else.  The entry is taken for the port it means,
        # before it is merged with the pairing's own.
        spellings_aside = _key_by_the_configs_name(
            operator_map, plan, every, ignored, fold_source,
        )

    paired = plan is not None and plan.applied
    keeps_names = paired and same_codec
    merged: dict[str, str | None] = dict(plan.rename_map) if plan else {}
    forms: dict[str, str] = {}
    if plan is not None and keeps_names:
        on_target = {name_key(name, fold_target) for name in target_names}
        for name in plan.labelled_ports:
            # Its hardware moves (see _hardware_binder).  The name the
            # rest of the config refers to it by stays, and is pinned
            # so that name shape cannot re-decide it -- unless that
            # name is itself a port of the target, where it could only
            # be THAT port: then the port takes its paired port's
            # name, like any other.
            if (
                isinstance(merged.get(name), str)
                and name_key(name, fold_target) not in on_target
            ):
                merged[name] = name
        followers = _sub_interface_followers(
            plan, operator_map, merged, stated_sub_interfaces(tree),
        )
    if plan is not None and paired:
        forms = _management_forms(plan, source, target, operator_map, fold_target)
    merged.update(followers)
    merged.update(operator_map)

    # Where each port's hardware ended, by the name the source config
    # uses for the port.  Filled from the tree that is rendered, so it
    # is what happened and not what was intended.
    hardware: dict[str, str] = {}
    binders: list[TransformCallable] = []
    if plan is not None and paired and getattr(target, "ports_keep_a_factory_name", False):
        # Whatever vendor the config came from: the plan knows which
        # port of the target each paired port is on, and this target
        # finds a port by that and by nothing else.
        binders.append(_hardware_binder(
            plan, factory_of, own_names, merged,
            target_names, fold_target, same_codec, hardware,
        ))

    # The interfaces of the tree that is rendered, by name, and what
    # the source parser read each to be: what the names the pairing
    # does not decide are asked against (_names_the_pairing_leaves).
    rendered: Counter[str] = Counter()
    kinds: dict[str, set[str]] = {}
    # ... and the addresses each name holds (_fused_in_the_output).
    addresses: dict[str, set[str]] = {}
    count_interfaces = _interface_counter(rendered, kinds, fold_target, addresses)

    # What is left out of the output for a port of the target device,
    # for the comment line that says what it held.
    left_out: list[tuple[str, str]] = []

    def translate(port_map: dict[str, str | None]) -> MigrationJob:
        return run_plan_with_overrides(
            source=source,
            target=target,
            raw_text=raw_text,
            port_rename_map=port_map,
            vlan_rename_map=vlan_rename_map,
            local_user_rename_map=local_user_rename_map,
            snmp_community_rename_map=snmp_community_rename_map,
            snmpv3_user_rename_map=snmpv3_user_rename_map,
            # Last, so that what is counted is the tree handed to the
            # renderer.
            transforms=[
                *binders, *(transforms or []), _says_it_left_out(left_out),
                _names_the_target_device(target_inventory), count_interfaces,
            ],
            transform_specs=transform_specs,
            force=force,
        )

    job = translate(merged)
    if plan is None or job.rendered is None:
        return job

    # The plan decides paired and unplaced data ports.  Every other
    # name went to the name-shape translator, whose answer nobody has
    # checked against the targets the plan assigned.  Ask the run.
    displaced: list[str] = []
    landings: dict[str, str] = {}
    stale: list[str] = []
    if plan.applied:
        displaced = _undecided_clashes(
            every, used, merged, job, target_names,
            source_names=own_names,
            fold_source=fold_source, fold_target=fold_target,
            hardware=dict(hardware),
        )
        if displaced:
            merged.update(dict.fromkeys(displaced))
            left_out.extend(left_out_for_the_targets_ports(tree, source, displaced))
            job = translate(merged)
            if job.rendered is None:
                return job
        landings = _unlisted_landings(
            every, used, merged, job, source, target, target_names, fold_target,
        )
        positions: dict[str, str | None] = {p.source: p.target for p in plan.pairings}
        positions.update({p.source: None for p in plan.unplaced})
        stale = _stale_next_hops(tree, job, same_codec, positions)

    untagged: dict[str, str] = {}
    if plan.applied and not same_codec:
        # Read from the run, after any displacement: what the plan
        # says of a unit is what happened to it.
        tagged = {
            iface.name for iface in tree.interfaces if iface.dot1q_vlan is not None
        }
        for name, where in _units_that_followed(
            plan, operator_map, merged, job, stated_sub_interfaces(tree),
            tags=unit_tags(
                tree, named_by_tag=getattr(target, "units_are_named_by_their_tag", False),
            ),
            named_by_tag=getattr(target, "units_are_named_by_their_tag", False),
            largest_unit=getattr(target, "largest_unit", None),
        ).items():
            if where is None or name in tagged:
                followers[name] = where
            else:
                # It went with its port, and the tree holds no 802.1Q
                # tag to go with it: the output has an interface of
                # that name and nothing that says which VLAN it is.
                # It stays among the names that need a decision.
                untagged[name] = where

    dropped, taken = _taken_with_dropped_ports(tree, job.port_drops)
    # A port used only for its units is in no record of the run.
    run_names, run_renames, run_drops = _with_where_units_put_their_ports(
        every, used, job, fold_source,
    )

    # Where the binder put a port is what the TREE says; whether a line
    # of the output finds the port there is asked of the output.  And
    # the binder walks interfaces, while the pairing is over every port
    # the config uses: a placed port with no interface (a LAG member, a
    # route's interface) under a name that is no port of the target is
    # handed over too.
    expected: dict[str, str] = {}
    if binders:
        listed = {name_key(name, fold_target) for name in target_names}
        gone = set(job.port_drops)
        for pairing in plan.used_pairings:
            landed = run_renames.get(pairing.source, pairing.source)
            if (
                pairing.source not in gone and pairing.source not in hardware
                and name_key(landed, fold_target) not in listed
            ):
                expected[pairing.source] = pairing.target
    output = _read_once_if_asked(target, job, hardware, expected, addresses, fold_target)
    unbound, read_back = _unbound_hardware(
        target, job, hardware, expected, every, read_back=output,
    )

    settle_plan(
        plan,
        operator_map=operator_map,
        used_names=used,
        every_name=run_names,
        port_renames=run_renames,
        port_drops=run_drops,
        target_names=target_names,
        displaced=displaced,
        sub_interfaces={
            name: where for name, where in followers.items()
            if name not in operator_map
        },
        untagged_units=untagged,
        ignored_overrides=ignored,
        **taken,
        management_forms=forms,
        fold_source=fold_source,
        fold_target=fold_target,
        target_hardware={
            **{name: where for name, where in expected.items() if name in unbound},
            **hardware,
        },
        landed_off_target=landings,
        stale_next_hops=stale,
        units=same_codec,
        unbound=unbound,
        by_factory_name=bool(binders),
        reads_as_a_port=lambda name: _reads_as_a_port(target, name),
    )
    job.port_mapping_plan = plan
    if not read_back:
        # On the plan as well as on the job: a client that reads only
        # the plan must not take every port for one with a naming
        # problem.
        plan.warnings.append(
            "port mapping: the output could not be read back with the target "
            "codec, so no port could be confirmed as looked up by its hardware; "
            "every port is listed for that reason, whatever its name"
        )
    job.warnings.extend(plan.warnings)
    job.warnings.extend(spellings_aside)

    # An entry the output does not show, read from the output.
    unshown, output = _entries_not_shown(
        job, target, operator_map, fold_source, fold_target, output,
    )
    # And what the translator made of the names the pairing does not
    # decide: a logical name is as lost, or as foreign, as a port.
    fused_names, dropped_names, left_names, untagged_names = (
        _names_the_pairing_leaves(
            job, plan, used, merged, rendered, kinds, source, target,
            fold_source, fold_target,
            in_output=_fused_in_the_output(
                job, target, addresses, fold_source, fold_target, read=output,
            ),
        )
    )
    names = _names_message(
        fused_names, dropped_names, left_names, job.source_ports,
        devices_known=False, untagged=untagged_names, unshown=unshown,
        gave_way=job._gave_way,
    )
    if names:
        job.unshown_entries = unshown
        job.fused_ports = fused_names
        job.unresolved_ports = dropped_names
        job.untranslated_ports = left_names
        job.untagged_units = untagged_names

    message = " ".join(
        part for part in (_mapping_message(plan, dropped), names) if part
    )
    if message:
        if job.status == MigrationJobStatus.completed:
            job.status = MigrationJobStatus.partial
            job.error = message
        elif job.status == MigrationJobStatus.partial:
            # Already partial for another reason (validation, usually).
            # Say this as well rather than leave it to the warnings.
            job.error = f"{job.error} {message}" if job.error else message
    logger.debug(
        "run_plan_with_models %s: paired=%d unplaced=%d off_inventory=%d "
        "overridden=%d displaced=%d fused=%d unresolved=%d",
        job.id[:8],
        len(plan.used_pairings), len(plan.used_unplaced),
        len(plan.off_inventory), len(plan.overridden),
        len(plan.displaced), len(plan.fused), len(plan.unresolved_ports),
    )
    return job
