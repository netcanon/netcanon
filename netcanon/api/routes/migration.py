"""
``/api/v1/migration`` routes.

Read-only introspection:

    GET  /api/v1/migration/adapters
        → list of CodecInfo (one entry per registered adapter)

    GET  /api/v1/migration/adapters/{name}/capabilities
        → the full CapabilityMatrix

Translation pipeline entries:

    POST /api/v1/migration/plan
        → everything-at-once entry.  Accepts a MigrationPlanRequest
          with any combination of per-category override maps
          (``port_rename_map``, ``vlan_rename_map``,
          ``local_user_rename_map``, ``snmp_community_rename_map``,
          ``snmpv3_user_rename_map``, ``ntp_server_rename_map``,
          ``dns_server_rename_map``, ``syslog_server_rename_map``,
          ``radius_server_rename_map``, ``snmp_trap_host_rename_map``);
          engages the rename-aware
          pipeline when any is present or when a target_profile is
          selected.  Positional port mapping engages when the body
          declares both devices (see "Device models" below).

    POST /api/v1/migration/plan/ports
        → per-pane override endpoint for port-name rewrites
          (introduced P2C1).  Dispatches to run_plan_with_overrides
          with only port_rename_map engaged.

    POST /api/v1/migration/plan/vlans
        → per-pane override endpoint for VLAN-ID rewrites
          (introduced P2C2).  Dispatches to run_plan_with_overrides
          with only vlan_rename_map engaged.  Drop via None value +
          collision merge-by-union.  See the endpoint's own
          docstring for full semantics.

    POST /api/v1/migration/plan/local_users
        → per-pane override endpoint for local-user name rewrites
          (introduced P2C4).  Dispatches to run_plan_with_overrides
          with only local_user_rename_map engaged.  Drop via None
          value; collision merge keeps highest privilege_level with
          the role beside it + first-wins hashed_password.

    POST /api/v1/migration/plan/snmp
        → per-pane override endpoint for SNMP community-name
          rewrites (introduced P2C5).  Dispatches to
          run_plan_with_overrides with only snmp_community_rename_map
          engaged.  Effectively single-entry rename (CanonicalSNMP
          holds one community string); drop via None value clears
          the community and render paths omit the SNMP block.
          v1/v2c only — SNMPv3 users have their own endpoint.

    POST /api/v1/migration/plan/snmpv3
        → per-pane override endpoint for SNMPv3 USM user-name
          rewrites (introduced P2C6).  Dispatches to
          run_plan_with_overrides with only snmpv3_user_rename_map
          engaged.  Rename is identity-only: auth / priv keys +
          group + engine_id follow the renamed record.  Drop via
          None value removes the user entirely.  Collisions merge
          on first-wins.  Auth + priv passphrases are NEVER combined
          across users (different crypto keys per securityName is
          the whole point of USM).

    POST /api/v1/migration/plan/ntp
    POST /api/v1/migration/plan/dns
    POST /api/v1/migration/plan/syslog
    POST /api/v1/migration/plan/radius
        → per-pane override endpoints for the NTP, DNS, syslog and
          RADIUS server lists: a rewrite or a drop of a host, in its
          place in the list (a RADIUS server keeps its secret and
          ports).  They join the pipeline as transforms built by
          server_rename_overrides (the three entry points' signatures
          are frozen), through run_translation like every pane.

    POST /api/v1/migration/plan/snmp_trap_hosts
        → per-pane override endpoint for the addresses the device
          sends SNMP notifications to: every record at an address is
          moved or left out, with its community, user, level and kind.
          Addresses are compared in canonical form, every entry
          applies at once from the source, and two addresses made one
          keep the records of both.  Built by server_rename_overrides
          too, through run_translation.

    POST /api/v1/migration/render
        → current alias of /plan, retained for API symmetry and a
          future split (see TestRenderEndpoint lock-in tests).

Auto-detection:

    POST /api/v1/migration/detect
        → probe raw config prefix against every registered codec's
          ``probe()`` classifier; returns ranked DetectCandidates
          for UI suggestion.

Target profiles (for the Tier-3 rename modal's dropdown population):

    GET  /api/v1/migration/target-profiles
        → list all loaded profiles (vendor/model)
    GET  /api/v1/migration/target-profiles/{vendor}/{model}
        → one profile, including module-variants when declared

Device models (model-to-model port mapping):

    GET  /api/v1/migration/model-families[?vendor=<vendor_id>]
        → the loaded model families: models, modes, module bays.
          No port names — those depend on the deployment.
    POST /api/v1/migration/inventory
        → compile one device declaration (a deployment from a model
          family, or a target-profile key) to its port inventory:
          every port by its real name, with role, position and
          evidence grade.
    POST /api/v1/migration/detect-deployment
        → read the source device out of the config itself: the
          part numbers, modules and stacking state it states,
          resolved against the model families and checked against
          the port names the config uses.  A proposal to confirm,
          with the hardware lines it was read from, each as far as
          its part number; never applied by itself.  A device the
          request declares (``deployment`` or ``profile``) is
          checked against the same port names (``declared``).

Declaring both devices on a plan request — ``source_deployment`` or
``source_profile``, with ``target_deployment`` or ``target_profile`` —
makes every plan endpoint pair ports by POSITION between the two
(:func:`~netcanon.services.migration_pipeline.run_plan_with_models`)
instead of guessing from name shape, and puts the pairing on
``MigrationJob.port_mapping_plan``.  ``target_profile`` on its own
stays advisory; ``target_deployment`` on its own is a 422.  All seven
job-running handlers dispatch through
:func:`._migration_helpers.run_translation`, so the same body renders
the same port names whichever of them it is posted to.

Every handler here that reads config text -- the seven that return a
job, ``/detect`` and ``/detect-deployment`` -- works inside the
server's scope (:func:`~netcanon.migration.limits.server_scope`):
the limits this server is set to, one deadline for the request, and,
where those limits say how many requests work at once, the request's
turn, which it keeps until its answer has gone out.  A request that
did not get one -- or got it after a wait, and too late to finish --
is answered as a refusal: a ``failed`` job whose ``refusal.limit``
is ``at_once``, a note from ``/detect-deployment``, 503 with
``Retry-After`` from ``/detect``.

Under such limits the application also counts a request to any of
the nine when its headers arrive, before it reads the body
(``_migration_helpers.AnswerSent``).  While as many are in flight
as may work and wait, one more is answered 503 with ``Retry-After``
at once, by the application and not by a handler here, whichever
of the nine it was sent to; and a request whose body has not
arrived inside the time a request may take is answered 408.

Where an entry above says a handler "dispatches to
run_plan_with_overrides" with only its own map engaged, that is the
path of a request that does not declare its devices, reached through
``run_plan_with_checked_names``: the same pipeline, and then a look at
the finished run for port names left unsettled (two source names on
one name of the output; a name dropped with no entry saying so; a
name the translator could not read, left as the source config has
it; a sub-interface sent with its port to another vendor with no
802.1Q tag), which make the job ``partial`` and are listed on
``MigrationJob.fused_ports``, ``.unresolved_ports``,
``.untranslated_ports`` and ``.untagged_units``.  A request that declares its devices goes to
``run_plan_with_models`` with the same category map.  Either way the
body's own ``port_rename_map`` is applied — on every endpoint, the
per-pane ones included: it is what settles such a job, so no URL sets
it aside.  A blank target in that map is refused with a 422 on every
one of them (``MigrationPlanRequest``): a value is a name, or
``null`` to drop.

The job-running POST endpoints accept the same
:class:`MigrationPlanRequest` body (input mode is raw_text XOR
source_filename) and return a :class:`MigrationJob`.  Future per-pane
categories
(``radius``, ``snmp_trap_hosts``, ...) will extend the endpoint set
by adding siblings under ``/plan/<category>`` per the pattern
established by /plan/ports, /plan/vlans, /plan/local_users, and
/plan/snmp.

Deploy-time endpoints (``/deploy`` and associated MigrationJob
persistence analogous to ``FileJobStore``) are not yet shipped and
remain on the roadmap — see ``translator-plans.txt``.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from ...migration.codecs.registry import get_codec
from ...migration.deployment_detect import propose_deployment, unread_proposal
from ...migration.device_models import FamilyDef
from ...migration.limits import LimitExceeded, server_scope
from ...migration.target_profiles import TargetProfile
from ...models.migration import (
    CapabilityMatrix,
    CodecInfo,
    MigrationJob,
    MigrationPlanRequest,
)
from ...models.port_inventory import DeploymentProposal, DeploymentSpec, Inventory
from ...services.migration_detect import DetectCandidate, detect_codec
from ...storage.base import BaseConfigStore
from ..deps import get_storage
from ._migration_helpers import (
    build_codec_info_list,
    compile_declared_device,
    get_model_families,
    get_target_profiles,
    job_answer,
    refusal_as_http,
    request_answer,
    request_has_overrides_or_profile,
    request_limits,
    resolve_adapter_or_422,
    resolve_input_text,
    run_translation,
)


class MigrationDetectRequest(BaseModel):
    """Body for ``POST /api/v1/migration/detect``.

    Exactly one of ``raw_text`` / ``source_filename`` is required,
    mirroring :class:`MigrationPlanRequest`.  Keeps the UI's two
    input modes (paste vs. stored-config) on a single endpoint.
    """

    # Cap the pasted-config body at 10 MB, matching MigrationPlanRequest —
    # otherwise /detect buffers an unbounded body while /plan is capped
    # (SEC-10 DoS-surface parity).
    raw_text: str | None = Field(default=None, max_length=10_000_000)
    source_filename: str | None = None
    min_confidence: int = Field(default=1, ge=0, le=100)


class DeploymentDetectRequest(BaseModel):
    """Body for ``POST /api/v1/migration/detect-deployment``.

    Exactly one of ``raw_text`` / ``source_filename`` is required,
    as on a plan request.
    """

    source: str
    """Registered source codec name.  Its vendor selects the detector
    and the model families a part number is looked up in."""

    # The same cap as MigrationPlanRequest: this endpoint parses the
    # text too.
    raw_text: str | None = Field(default=None, max_length=10_000_000)
    source_filename: str | None = None

    deployment: DeploymentSpec | None = None
    """A source device the operator declared, to be checked against
    the port names the config uses as a proposal is: the answer's
    ``declared``.  At most one of this and ``profile``."""

    profile: str | None = None
    """``vendor/model`` key of a flat target profile, declared as the
    source device and checked as ``deployment`` is."""

    module: str | None = None
    """Module SKU within ``profile``, as ``POST /inventory`` takes it."""


class InventoryRequest(BaseModel):
    """Body for ``POST /api/v1/migration/inventory``.

    Exactly one of ``deployment`` / ``profile`` is required.
    """

    codec: str
    """Registered codec name.  Its vendor is the vendor of the device."""

    deployment: DeploymentSpec | None = None
    """Model(s), fitted modules and mode, from a model family."""

    profile: str | None = None
    """``vendor/model`` key of a flat target profile."""

    module: str | None = None
    """Module SKU within ``profile``, in any case.  Absent selects the
    profile's default module, ``""`` states that none is fitted, and
    a SKU the profile does not list is a 422."""


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/migration", tags=["migration"])


# What the application answers, before any handler here runs, to a request
# that reads config text on a server whose limits say how many requests work
# at once (under ``small``: one).  See ``_migration_helpers.AnswerSent``.
_NO_PLACE_RESPONSES: dict[int | str, dict] = {
    408: {
        "description": (
            "The request's body had not arrived inside the time a request "
            "may take.  Only on a server whose limits say how many requests "
            "work at once."
        ),
    },
    503: {
        "description": (
            "The server works on a set number of requests at once, and as "
            "many were in flight as may work and wait.  Nothing of this "
            "request was read; send it again (`Retry-After`)."
        ),
    },
}

# The same, for an endpoint whose answer holds a config: a late one is
# refused before it starts.
_LATE_RESPONSES: dict[int | str, dict] = {
    **_NO_PLACE_RESPONSES,
    413: {
        "description": (
            "The request had passed the time it may take before its answer "
            "began.  Only on a server whose limits say how many requests "
            "work at once.  (A config past a size limit is a `failed` job, "
            "with `refusal`.)"
        ),
    },
    503: {
        "description": (
            "The server works on a set number of requests at once, and as "
            "many were in flight as may work and wait -- nothing of this "
            "request was read -- or this one got its turn too late to be "
            "answered in the time it may take.  Send it again "
            "(`Retry-After`)."
        ),
    },
}

# Automation contract (audit f92e97a #7, e5b77d7 #8): every job-running POST
# endpoint sets the ``X-Netcanon-Job-Status`` response header to the job
# disposition so a naive CI gate that only reads the HTTP status can still
# distinguish a non-success -- these endpoints always return 200 with the job
# body.  Declaring the header on the 200 response (not only setting it at
# runtime) makes it visible in the OpenAPI schema and generated clients.
# Shared so all seven job-running handlers stay in lock-step; FastAPI merges
# this 200 entry with the response_model-derived body schema.
#
# Each handler RETURNS ``job_answer(job, response)`` -- the job written to
# JSON a piece at a time -- and not the job: left to the framework, a large
# job's answer costs several times its size to make.  ``response_model``
# stays declared, for the schema; the bytes are the ones the framework would
# have sent.
_JOB_STATUS_RESPONSES: dict[int | str, dict] = {
    200: {
        "headers": {
            "X-Netcanon-Job-Status": {
                "description": (
                    "Job disposition: completed / partial / failed. Mirrors "
                    "``MigrationJob.status`` so an automation gate reading only "
                    "the HTTP status can still detect a non-success."
                ),
                "schema": {
                    "type": "string",
                    "enum": ["completed", "partial", "failed"],
                },
            },
        },
    },
    404: {"description": "source_filename does not exist"},
    422: {
        "description": (
            "Invalid adapter name, input specification or device declaration"
        ),
    },
    **_LATE_RESPONSES,
}


@router.get(
    "/adapters",
    response_model=list[CodecInfo],
    summary="List registered migration codecs",
)
def list_migration_adapters(request: Request) -> list[CodecInfo]:
    """Return one ``CodecInfo`` per registered codec.

    Each entry includes the linked vendor's ``display_name`` (resolved
    from ``app.state.vendors``) so the UI can group codecs by vendor
    without a second round-trip.
    """
    vendors = getattr(request.app.state, "vendors", {})
    return build_codec_info_list(vendors)


@router.get(
    "/adapters/{name}/capabilities",
    response_model=CapabilityMatrix,
    summary="Get the capability matrix for a migration adapter",
    responses={404: {"description": "No adapter registered under that name"}},
)
def get_codec_capabilities(name: str) -> CapabilityMatrix:
    """Return the full :class:`CapabilityMatrix` for *name*.

    Raises:
        HTTPException 404: If no adapter is registered under *name*.
    """
    try:
        adapter = get_codec(name)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return adapter.capabilities


@router.post(
    "/plan",
    response_model=MigrationJob,
    summary="Parse + validate a config against a target adapter",
    responses=_JOB_STATUS_RESPONSES,
)
def plan_migration(
    body: MigrationPlanRequest,
    request: Request,
    response: Response,
    storage: BaseConfigStore = Depends(get_storage),
) -> Response:
    """Run the translator pipeline for *body* and return the job.

    Stages executed: class-guard → parse → (transforms) → validate →
    render.  Per-pane override transforms (port / VLAN / local_user /
    SNMP community / SNMPv3 user) are dispatched through
    :func:`._migration_helpers.run_translation` to
    :func:`run_plan_with_overrides`.  When the body carries any
    override map or a ``target_profile``, every supplied category is
    threaded; when it carries none the endpoint STILL engages the auto
    port-name heuristic (``port_rename_map={}``) so a plain translation
    renders native target-vendor interface names
    (``GigabitEthernet1/0/1`` -> ``ge-1/0/1``) instead of leaving
    source names verbatim.  Free-form caller-supplied transform lists are not
    accepted on this endpoint — per-pane categories cover the shipped
    rewrite surface.

    The endpoint ALWAYS returns the ``MigrationJob`` — callers should
    inspect ``job.status``:

    * ``completed`` — every stage ran, validation severity is ``ok``
      or ``warn``, rendered output is in ``job.rendered``.
    * ``partial``  — rendered output exists but it is not a clean
      success, for one or more of these reasons, which ``job.error``
      states: validation severity is ``block`` (target can't
      faithfully consume the tree); the input was non-empty yet
      parsed to an empty configuration (0 recognized paths,
      banner-only render — the source vendor most likely doesn't
      match the input); or the port names are not settled (see the
      next two paragraphs).  Review before deploying; an automation
      gate should treat ``partial`` as a non-success.
    * ``failed``   — a stage raised; ``job.error`` has the summary.
      One kind of failure is not a fault: ``job.refusal`` is set, and
      ``job.error`` begins ``refused:``, when the config asks for more
      than this server's limits allow or the request ran out of time
      (``NETCANON_CONFIG_LIMITS``).  The words name what was large,
      how large, and the limit.  ``refusal.limit`` is ``at_once``
      when the server works on a set number of requests at once and
      this one did not get a turn in the time it may take: nothing
      of the config was read, and the same request can be sent
      again.

    **Port names, with no devices declared.**  Every name is
    translated by its shape, and the finished run is then read for
    what that left unsettled: a name of the output that more than
    one source name ended on (``fused_ports``: the config of two
    interfaces is written as one); a name that was dropped because
    the target has no name for it -- a hardware port, or a logical
    name such as a loopback, a tunnel or a hardware switch
    (``unresolved_ports``); a name the translator could not read
    as any kind of port, which is left as the source config has it
    (``untranslated_ports``); and a sub-interface that went with its
    port to another vendor with no 802.1Q tag, none being read for
    it (``untagged_units``, each with the name it has in the
    output).  The job is ``partial`` while any of the four is not
    empty.  An entry in ``port_rename_map`` settles
    a name: a name of its own for all but one of the names that
    share one; for a dropped name a target name, or ``null`` to say
    it is to be dropped; for a name left as it was the name it is to
    have -- its own, where that is right on the target -- or
    ``null``; for a unit with no tag the name it is to have (the
    one it went to, once its VLAN is set by hand), or ``null``.  Two
    entries that point at one name are reported like any other two,
    and a blank target is a 422.  Declaring both devices decides the
    hardware ports among these names and no others: with both
    declared the same four are read for the names the pairing does
    not decide, and listed on the job the same way; a unit with no
    tag that the pairing accounts for is listed by the plan instead
    (``port_mapping_plan.untagged_units``).

    **Declared devices.**  When the body says which device the config
    came from and which it is going to (``source_deployment`` or
    ``source_profile``, with ``target_deployment`` or
    ``target_profile``), ports are paired by position between the two
    instead of being guessed from the shape of their names, and the
    job carries ``port_mapping_plan``.  Such a job is ``partial``
    while ``port_mapping_plan.unresolved_ports`` or ``.fused`` is not
    empty, or when ``.applied`` is ``false``.  An entry in
    ``port_rename_map`` is the operator deciding that port.  A source
    declared without a target, or a ``target_deployment`` without a
    source, is a 422.  ``POST /migration/inventory`` shows the port
    names a declaration produces.

    Use ``force=true`` in the request body to override the stage-0
    device-class guard for deliberate cross-class experiments.
    """
    source = resolve_adapter_or_422(body.source, side="source")
    target = resolve_adapter_or_422(body.target, side="target")
    raw_text = resolve_input_text(body, storage)
    # Route to the FULL multi-category pipeline when the caller
    # supplied ANY per-category override map OR a target profile
    # selection (target-profile alone means "run auto-heuristic +
    # return diagnostics the UI can render").  Callers that supply
    # none of these STILL get auto port-name translation (else branch).
    if request_has_overrides_or_profile(body):
        # Dispatch directly to run_plan_with_overrides so EVERY
        # category map threads through — run_plan_with_rename is
        # signature-frozen and only accepts port_rename_map, so
        # calling it here would silently drop VLAN / local-user /
        # SNMP overrides posted in the same body.
        job = run_translation(
            request, body, source, target, raw_text,
            # The port map is run_translation's to pass: the body's own,
            # or {} (auto port-name translation ENGAGED) when the caller
            # sent none -- the v0.3.2 auto-translate-by-default contract.
            # None would DISENGAGE the translator entirely (see
            # run_plan_with_overrides: `if port_rename_map is not None`),
            # so a request carrying only a non-port override (e.g. a
            # vlan_rename_map) would silently render verbatim
            # source-vendor interface names: the VLAN ids renumbered,
            # and every port still called what the source calls it.
            # target_profile does not gate this: auto translation is
            # the default for every non-port-map request.
            vlan_rename_map=body.vlan_rename_map,
            local_user_rename_map=body.local_user_rename_map,
            snmp_community_rename_map=body.snmp_community_rename_map,
            snmpv3_user_rename_map=body.snmpv3_user_rename_map,
            ntp_server_rename_map=body.ntp_server_rename_map,
            dns_server_rename_map=body.dns_server_rename_map,
            syslog_server_rename_map=body.syslog_server_rename_map,
            radius_server_rename_map=body.radius_server_rename_map,
            snmp_trap_host_rename_map=body.snmp_trap_host_rename_map,
            force=body.force,
        )
    else:
        # No override map and no target profile, but STILL engage the
        # auto port-name heuristic so a plain translation renders
        # native target-vendor interface names (GigabitEthernet1/0/1
        # -> ge-1/0/1) rather than leaving source-vendor names
        # verbatim.  run_translation passes port_rename_map={} for it
        # (auto-only); the other per-pane categories stay disengaged
        # (None) so a bare request only rewrites port names.
        job = run_translation(
            request, body, source, target, raw_text, force=body.force,
        )
    logger.info(
        "Migration plan %s: %s -> %s = %s",
        job.id[:8],
        body.source,
        body.target,
        job.status.value,
    )
    # Automation contract: surface the job disposition in a response
    # header so a naive CI gate that only checks the HTTP status can
    # still distinguish completed / partial / failed (the endpoint
    # always returns 200 with the job body — see the docstring).
    response.headers["X-Netcanon-Job-Status"] = job.status.value
    return job_answer(job, response)


@router.post(
    "/plan/ports",
    response_model=MigrationJob,
    summary="Per-pane override endpoint: port-name renames",
    responses=_JOB_STATUS_RESPONSES,
)
def plan_migration_ports(
    body: MigrationPlanRequest,
    request: Request,
    response: Response,
    storage: BaseConfigStore = Depends(get_storage),
) -> Response:
    """Port-rename-only entry into the migration pipeline.

    First concrete per-pane override endpoint.  Establishes the
    pattern that subsequent category endpoints (``/plan/vlans``,
    ``/plan/snmp``, ``/plan/local_users``, ``/plan/snmpv3``)
    will follow: each accepts the same :class:`MigrationPlanRequest`
    body and dispatches (through :func:`._migration_helpers.run_translation`) to
    :func:`run_plan_with_overrides` with only its category's override
    map populated.

    Semantically equivalent to ``POST /plan`` when the request body
    carries a ``port_rename_map``.  The distinction is purely
    organisational — routing by URL rather than by body-field
    presence makes the UI's pane-switch behaviour explicit and lets
    operators observe which override category fired via server
    logs / network-tab inspection.  ``POST /plan`` stays as the
    "everything at once" entry; per-pane endpoints let the client
    post only the category that changed.

    Ignores other override maps if the body carries them — a
    hypothetical future client posting ``vlan_rename_map`` to
    ``/plan/ports`` would see the VLAN map silently dropped.
    Discipline of posting to the right URL is part of the contract.
    """
    source = resolve_adapter_or_422(body.source, side="source")
    target = resolve_adapter_or_422(body.target, side="target")
    raw_text = resolve_input_text(body, storage)
    # Always engage the rename-aware pipeline from this endpoint —
    # hitting /plan/ports signals clear intent even when the map is
    # empty ({} = "auto-heuristic only, please").  run_translation
    # passes the body's port map, as it does for every handler.
    job = run_translation(
        request, body, source, target, raw_text,
        force=body.force,
    )
    logger.info(
        "Migration plan/ports %s: %s -> %s = %s",
        job.id[:8],
        body.source,
        body.target,
        job.status.value,
    )
    # Automation contract: per-pane endpoints run the same pipeline as
    # /plan and can yield partial/failed, so they must surface the job
    # disposition in the response header too (audit f92e97a #7).
    response.headers["X-Netcanon-Job-Status"] = job.status.value
    return job_answer(job, response)


@router.post(
    "/plan/vlans",
    response_model=MigrationJob,
    summary="Per-pane override endpoint: VLAN ID renames",
    responses=_JOB_STATUS_RESPONSES,
)
def plan_migration_vlans(
    body: MigrationPlanRequest,
    request: Request,
    response: Response,
    storage: BaseConfigStore = Depends(get_storage),
) -> Response:
    """VLAN-rename-only entry into the migration pipeline.

    Second concrete per-pane override endpoint (ports was the first,
    see ``POST /plan/ports``).  Accepts the same
    :class:`MigrationPlanRequest` body and
    dispatches (through :func:`._migration_helpers.run_translation`) to
    :func:`run_plan_with_overrides` with only ``vlan_rename_map``
    populated.

    VLAN mapping is an integer → integer rewrite applied across the
    canonical tree (``CanonicalVlan.id``, ``access_vlan``,
    ``trunk_allowed_vlans``, ``trunk_native_vlan``, ``voice_vlan``).
    ``None`` as a map value drops the VLAN entirely and detaches any
    interface that was assigned to it — operator gets per-affected-
    interface warnings in :attr:`MigrationJob.warnings`.

    Collision semantics: when two source IDs map to the same target
    ID (or when an operator maps a VLAN to an ID that already exists
    in the tree), the canonical VLAN entries are merged by union
    (tagged/untagged port lists) and SVI-address concatenation.
    Merge events emit warnings so the operator notices.

    Ignores other override maps if the body carries them — hitting
    ``/plan/vlans`` applies the VLAN category only.  Use
    ``POST /plan`` for multi-category overrides in a single call.

    One map is the exception to the last paragraph: the body's
    ``port_rename_map`` is applied here as on ``/plan``, whether or
    not devices are declared.  The job's status depends on it -- a
    port the translator dropped, or two names it put on one, hold
    the job ``partial`` until an entry decides them -- so it cannot
    be set aside by the URL (see
    :func:`._migration_helpers.run_translation`).  With both devices
    declared the ports are paired by position here too, and the map
    is the operator's edits to that pairing.
    """
    source = resolve_adapter_or_422(body.source, side="source")
    target = resolve_adapter_or_422(body.target, side="target")
    raw_text = resolve_input_text(body, storage)
    job = run_translation(
        request, body, source, target, raw_text,
        # Port names: run_translation applies the body's own port map
        # on every endpoint (none posted: every name by its shape).
        vlan_rename_map=body.vlan_rename_map or {},
        force=body.force,
    )
    logger.info(
        "Migration plan/vlans %s: %s -> %s = %s",
        job.id[:8],
        body.source,
        body.target,
        job.status.value,
    )
    response.headers["X-Netcanon-Job-Status"] = job.status.value  # audit f92e97a #7
    return job_answer(job, response)


@router.post(
    "/plan/local_users",
    response_model=MigrationJob,
    summary="Per-pane override endpoint: local-user renames",
    responses=_JOB_STATUS_RESPONSES,
)
def plan_migration_local_users(
    body: MigrationPlanRequest,
    request: Request,
    response: Response,
    storage: BaseConfigStore = Depends(get_storage),
) -> Response:
    """Local-user-rename-only entry into the migration pipeline.

    Third concrete per-pane override endpoint (ports + vlans came
    first, see ``POST /plan/ports`` and ``POST /plan/vlans``).
    Accepts the same :class:`MigrationPlanRequest` body and
    dispatches (through :func:`._migration_helpers.run_translation`) to
    :func:`run_plan_with_overrides` with only
    ``local_user_rename_map`` populated.

    Local-user rename is a string → string rewrite applied to
    :attr:`CanonicalLocalUser.name` across ``intent.local_users``.
    ``None`` as a map value drops the user entirely; the rest of
    the account (privilege level, role, hashed password) follows
    the user — or disappears with them.

    Collision semantics: when two source names map to the same
    target name (or when an operator maps a user to a name that
    already exists in the tree), the user entries are merged on a
    best-effort basis — highest privilege_level wins with the role
    beside it (at one level, the first non-empty role), first
    hashed_password wins (hashes aren't composable).  Merge events
    emit warnings so the operator notices.

    Explicitly NOT in scope:
        * Rewriting usernames inside Tier-3 raw_sections (ACL
          text, AAA rules) — those pass through verbatim.
        * Changing privilege levels / roles — the rename map is
          strictly name-to-name.

    Ignores other override maps if the body carries them — hitting
    ``/plan/local_users`` applies the local-users category only.
    Use ``POST /plan`` for multi-category overrides in a single
    call.

    One map is the exception to the last paragraph: the body's
    ``port_rename_map`` is applied here as on ``/plan``, whether or
    not devices are declared.  The job's status depends on it -- a
    port the translator dropped, or two names it put on one, hold
    the job ``partial`` until an entry decides them -- so it cannot
    be set aside by the URL (see
    :func:`._migration_helpers.run_translation`).  With both devices
    declared the ports are paired by position here too, and the map
    is the operator's edits to that pairing.
    """
    source = resolve_adapter_or_422(body.source, side="source")
    target = resolve_adapter_or_422(body.target, side="target")
    raw_text = resolve_input_text(body, storage)
    job = run_translation(
        request, body, source, target, raw_text,
        # Port names: run_translation applies the body's own port map
        # on every endpoint (none posted: every name by its shape).
        local_user_rename_map=body.local_user_rename_map or {},
        force=body.force,
    )
    logger.info(
        "Migration plan/local_users %s: %s -> %s = %s",
        job.id[:8],
        body.source,
        body.target,
        job.status.value,
    )
    response.headers["X-Netcanon-Job-Status"] = job.status.value  # audit f92e97a #7
    return job_answer(job, response)


@router.post(
    "/plan/snmp",
    response_model=MigrationJob,
    summary="Per-pane override endpoint: SNMP community rename",
    responses=_JOB_STATUS_RESPONSES,
)
def plan_migration_snmp(
    body: MigrationPlanRequest,
    request: Request,
    response: Response,
    storage: BaseConfigStore = Depends(get_storage),
) -> Response:
    """SNMP-community-rename-only entry into the migration pipeline.

    Fourth concrete per-pane override endpoint (ports + vlans +
    local_users came first).  Accepts the same
    :class:`MigrationPlanRequest` body and
    dispatches (through :func:`._migration_helpers.run_translation`) to
    :func:`run_plan_with_overrides` with only
    ``snmp_community_rename_map`` populated.

    SNMP-community rename is a string → string rewrite applied to
    the string of each of :attr:`CanonicalSNMP.communities`; what a
    community allows stays as it was.  A trap host sent a community
    is sent its new string; one sent a community the device does not
    state (a trap community only) keeps it, as no entry names it.
    ``None`` as a map value leaves that community out (a trap host
    sent it is then sent the first community left), and an entry that
    would give two communities one string is not applied (a warning
    says so).

    Explicitly NOT in scope:
        * SNMPv3 users.  :class:`CanonicalSNMP` models v1/v2c only
          (community, location, contact, trap_hosts).  Adding v3
          user-based security is a canonical-schema change — see
          ``docs/adding-a-canonical-field.md``.
        * Trap-host rename.  The ``trap_hosts`` list is a distinct
          rename surface with its own endpoint
          (``/plan/snmp_trap_hosts``, ``snmp_trap_host_rename_map``).
        * Location / contact.  These are sysadmin metadata edited
          per-device in a CMDB, not identity fields — migrations
          carry them through unchanged by design.

    Ignores other override maps if the body carries them — hitting
    ``/plan/snmp`` applies the SNMP category only.  Use
    ``POST /plan`` for multi-category overrides in a single call.

    One map is the exception to the last paragraph: the body's
    ``port_rename_map`` is applied here as on ``/plan``, whether or
    not devices are declared.  The job's status depends on it -- a
    port the translator dropped, or two names it put on one, hold
    the job ``partial`` until an entry decides them -- so it cannot
    be set aside by the URL (see
    :func:`._migration_helpers.run_translation`).  With both devices
    declared the ports are paired by position here too, and the map
    is the operator's edits to that pairing.
    """
    source = resolve_adapter_or_422(body.source, side="source")
    target = resolve_adapter_or_422(body.target, side="target")
    raw_text = resolve_input_text(body, storage)
    job = run_translation(
        request, body, source, target, raw_text,
        # Port names: run_translation applies the body's own port map
        # on every endpoint (none posted: every name by its shape).
        snmp_community_rename_map=body.snmp_community_rename_map or {},
        force=body.force,
    )
    logger.info(
        "Migration plan/snmp %s: %s -> %s = %s",
        job.id[:8],
        body.source,
        body.target,
        job.status.value,
    )
    response.headers["X-Netcanon-Job-Status"] = job.status.value  # audit f92e97a #7
    return job_answer(job, response)


@router.post(
    "/plan/snmpv3",
    response_model=MigrationJob,
    summary="Per-pane override endpoint: SNMPv3 USM user rename",
    responses=_JOB_STATUS_RESPONSES,
)
def plan_migration_snmpv3(
    body: MigrationPlanRequest,
    request: Request,
    response: Response,
    storage: BaseConfigStore = Depends(get_storage),
) -> Response:
    """SNMPv3-user-rename-only entry into the migration pipeline.

    Fifth concrete per-pane override endpoint after
    ``/plan/ports``, ``/plan/vlans``, ``/plan/local_users``, and
    ``/plan/snmp``.  Accepts the same :class:`MigrationPlanRequest`
    body and dispatches (through :func:`._migration_helpers.run_translation`) to
    :func:`run_plan_with_overrides` with only
    ``snmpv3_user_rename_map`` populated.

    SNMPv3 user rename is a string → string rewrite applied to
    :attr:`CanonicalSNMPv3User.name` (the USM securityName).  The
    user's auth protocol + passphrase + priv protocol + passphrase
    + group + engine_id stay with the renamed record — rename is
    an identity-only operation, not a re-key.

    Cross-vendor note: SNMPv3 auth / priv passphrases are salted
    with vendor-specific constants.  Same-vendor round-trip is
    lossless (the hash passes through verbatim); cross-vendor
    migration typically requires re-keying on the target device.
    The canonical tree carries the source's hash verbatim so the
    loss is visible to the operator.

    Explicitly NOT in scope:

        * SNMP v1/v2c community rename.  Use ``/plan/snmp`` for
          that — the two surfaces are orthogonal (v2c community
          is a shared-secret string, v3 user is an identity).
        * Trap-host / auth-key / priv-key rename.  Trap hosts are
          a list surface with their own endpoint
          (``/plan/snmp_trap_hosts``); auth / priv keys are not
          identity fields — rewriting them silently would break
          device-side crypto state.

    Ignores other override maps if the body carries them — hitting
    ``/plan/snmpv3`` applies the SNMPv3-user category only.

    One map is the exception to the last paragraph: the body's
    ``port_rename_map`` is applied here as on ``/plan``, whether or
    not devices are declared.  The job's status depends on it -- a
    port the translator dropped, or two names it put on one, hold
    the job ``partial`` until an entry decides them -- so it cannot
    be set aside by the URL (see
    :func:`._migration_helpers.run_translation`).  With both devices
    declared the ports are paired by position here too, and the map
    is the operator's edits to that pairing.
    """
    source = resolve_adapter_or_422(body.source, side="source")
    target = resolve_adapter_or_422(body.target, side="target")
    raw_text = resolve_input_text(body, storage)
    job = run_translation(
        request, body, source, target, raw_text,
        # Port names: run_translation applies the body's own port map
        # on every endpoint (none posted: every name by its shape).
        snmpv3_user_rename_map=body.snmpv3_user_rename_map or {},
        force=body.force,
    )
    logger.info(
        "Migration plan/snmpv3 %s: %s -> %s = %s",
        job.id[:8],
        body.source,
        body.target,
        job.status.value,
    )
    response.headers["X-Netcanon-Job-Status"] = job.status.value  # audit f92e97a #7
    return job_answer(job, response)


@router.post(
    "/render",
    response_model=MigrationJob,
    summary="Alias of /plan — included for API symmetry and future split",
    responses=_JOB_STATUS_RESPONSES,
)
def render_migration(
    body: MigrationPlanRequest,
    request: Request,
    response: Response,
    storage: BaseConfigStore = Depends(get_storage),
) -> Response:
    """Currently an alias for :func:`plan_migration`.

    Kept as a separate route so Phase 2 can split plan (no render
    side-effects) from render (snapshots target pre-deploy, emits a
    diff URL) without another API rev.  For now both do the same
    thing — ``MigrationJob.rendered`` is populated in both cases
    because the pipeline runs all stages unless it fails.  The
    ``response`` is threaded through so the X-Netcanon-Job-Status
    header is set here too.
    """
    return plan_migration(body, request, response, storage)


@router.post(
    "/plan/ntp",
    response_model=MigrationJob,
    summary="Per-pane override endpoint: NTP-server rename",
    responses=_JOB_STATUS_RESPONSES,
)
def plan_migration_ntp(
    body: MigrationPlanRequest,
    request: Request,
    response: Response,
    storage: BaseConfigStore = Depends(get_storage),
) -> Response:
    """NTP-server-rename-only entry into the migration pipeline.

    Dispatches through :func:`._migration_helpers.run_translation` with
    only ``ntp_server_rename_map`` engaged (``{}`` when the body
    carries none): a rewrite or a drop of a host in
    :attr:`CanonicalIntent.ntp_servers`, in its place in the list
    (:mod:`netcanon.migration.canonical.server_names`).  The job carries
    ``source_ntp_servers`` (the rows of the pane), ``ntp_server_renames``
    and ``ntp_server_drops``; an entry that names no server of the
    config, and two servers made one, are said in its warnings.

    Every other category map the body carries is set aside, as on the
    other panes, except the port map: ``run_translation`` applies the
    body's own on every endpoint, since a job's status depends on what
    was decided about its ports.
    """
    source = resolve_adapter_or_422(body.source, side="source")
    target = resolve_adapter_or_422(body.target, side="target")
    raw_text = resolve_input_text(body, storage)
    job = run_translation(
        request, body, source, target, raw_text,
        ntp_server_rename_map=body.ntp_server_rename_map or {},
        force=body.force,
    )
    logger.info(
        "Migration plan/ntp %s: %s -> %s = %s",
        job.id[:8],
        body.source,
        body.target,
        job.status.value,
    )
    response.headers["X-Netcanon-Job-Status"] = job.status.value
    return job_answer(job, response)


@router.post(
    "/plan/dns",
    response_model=MigrationJob,
    summary="Per-pane override endpoint: DNS-server rename",
    responses=_JOB_STATUS_RESPONSES,
)
def plan_migration_dns(
    body: MigrationPlanRequest,
    request: Request,
    response: Response,
    storage: BaseConfigStore = Depends(get_storage),
) -> Response:
    """DNS-server-rename-only entry into the migration pipeline.

    Dispatches through :func:`._migration_helpers.run_translation` with
    only ``dns_server_rename_map`` engaged (``{}`` when the body
    carries none): a rewrite or a drop of a host in
    :attr:`CanonicalIntent.dns_servers`, in its place in the list
    (:mod:`netcanon.migration.canonical.server_names`).  The job carries
    ``source_dns_servers`` (the rows of the pane), ``dns_server_renames``
    and ``dns_server_drops``; an entry that names no server of the
    config, and two servers made one, are said in its warnings.

    Every other category map the body carries is set aside, as on the
    other panes, except the port map: ``run_translation`` applies the
    body's own on every endpoint, since a job's status depends on what
    was decided about its ports.
    """
    source = resolve_adapter_or_422(body.source, side="source")
    target = resolve_adapter_or_422(body.target, side="target")
    raw_text = resolve_input_text(body, storage)
    job = run_translation(
        request, body, source, target, raw_text,
        dns_server_rename_map=body.dns_server_rename_map or {},
        force=body.force,
    )
    logger.info(
        "Migration plan/dns %s: %s -> %s = %s",
        job.id[:8],
        body.source,
        body.target,
        job.status.value,
    )
    response.headers["X-Netcanon-Job-Status"] = job.status.value
    return job_answer(job, response)


@router.post(
    "/plan/syslog",
    response_model=MigrationJob,
    summary="Per-pane override endpoint: syslog-server rename",
    responses=_JOB_STATUS_RESPONSES,
)
def plan_migration_syslog(
    body: MigrationPlanRequest,
    request: Request,
    response: Response,
    storage: BaseConfigStore = Depends(get_storage),
) -> Response:
    """Syslog-server-rename-only entry into the migration pipeline.

    Dispatches through :func:`._migration_helpers.run_translation` with
    only ``syslog_server_rename_map`` engaged (``{}`` when the body
    carries none): a rewrite or a drop of a host in
    :attr:`CanonicalIntent.syslog_servers`, in its place in the list
    (:mod:`netcanon.migration.canonical.server_names`).  The job carries
    ``source_syslog_servers`` (the rows of the pane),
    ``syslog_server_renames`` and ``syslog_server_drops``; an entry that
    names no server of the config, and two servers made one, are said
    in its warnings.

    Every other category map the body carries is set aside, as on the
    other panes, except the port map: ``run_translation`` applies the
    body's own on every endpoint, since a job's status depends on what
    was decided about its ports.
    """
    source = resolve_adapter_or_422(body.source, side="source")
    target = resolve_adapter_or_422(body.target, side="target")
    raw_text = resolve_input_text(body, storage)
    job = run_translation(
        request, body, source, target, raw_text,
        syslog_server_rename_map=body.syslog_server_rename_map or {},
        force=body.force,
    )
    logger.info(
        "Migration plan/syslog %s: %s -> %s = %s",
        job.id[:8],
        body.source,
        body.target,
        job.status.value,
    )
    response.headers["X-Netcanon-Job-Status"] = job.status.value
    return job_answer(job, response)


@router.post(
    "/plan/radius",
    response_model=MigrationJob,
    summary="Per-pane override endpoint: RADIUS-server rename",
    responses=_JOB_STATUS_RESPONSES,
)
def plan_migration_radius(
    body: MigrationPlanRequest,
    request: Request,
    response: Response,
    storage: BaseConfigStore = Depends(get_storage),
) -> Response:
    """RADIUS-server-rename-only entry into the migration pipeline.

    Dispatches through :func:`._migration_helpers.run_translation` with
    only ``radius_server_rename_map`` engaged (``{}`` when the body
    carries none): a rewrite or a drop of the ``host`` of a record of
    :attr:`CanonicalIntent.radius_servers`, in its place in the list
    (:mod:`netcanon.migration.canonical.server_names`).  A renamed
    server keeps its shared secret and ports, and a warning names the
    two hosts; whether the secret is written is the RADIUS policy's,
    which a rename does not change.  The job carries
    ``source_radius_servers`` (the hosts: the rows of the pane),
    ``radius_server_renames`` and ``radius_server_drops``, and never a
    secret outside :attr:`MigrationJob.rendered`.

    Every other category map the body carries is set aside, as on the
    other panes, except the port map: ``run_translation`` applies the
    body's own on every endpoint, since a job's status depends on what
    was decided about its ports.
    """
    source = resolve_adapter_or_422(body.source, side="source")
    target = resolve_adapter_or_422(body.target, side="target")
    raw_text = resolve_input_text(body, storage)
    job = run_translation(
        request, body, source, target, raw_text,
        radius_server_rename_map=body.radius_server_rename_map or {},
        force=body.force,
    )
    logger.info(
        "Migration plan/radius %s: %s -> %s = %s",
        job.id[:8],
        body.source,
        body.target,
        job.status.value,
    )
    response.headers["X-Netcanon-Job-Status"] = job.status.value
    return job_answer(job, response)


@router.post(
    "/plan/snmp_trap_hosts",
    response_model=MigrationJob,
    summary="Per-pane override endpoint: SNMP trap-host rename",
    responses=_JOB_STATUS_RESPONSES,
)
def plan_migration_snmp_trap_hosts(
    body: MigrationPlanRequest,
    request: Request,
    response: Response,
    storage: BaseConfigStore = Depends(get_storage),
) -> Response:
    """SNMP-trap-host-rename-only entry into the migration pipeline.

    Dispatches through :func:`._migration_helpers.run_translation` with
    only ``snmp_trap_host_rename_map`` engaged (``{}`` when the body
    carries none): a rewrite or a drop of the ``address`` of the
    records of :attr:`CanonicalSNMP.trap_hosts`
    (:mod:`netcanon.migration.canonical.trap_host_names`).  Every record
    at an address moves with its community, its v3 user and level and
    its kind, and a warning names the two addresses; two addresses made
    one keep the records of both, and only a record the same in every
    field is written once.  Addresses are compared in canonical form,
    and every entry applies at once, from the source.  The job carries
    ``source_snmp_trap_hosts`` (the addresses: the rows of the pane),
    ``snmp_trap_host_renames`` and ``snmp_trap_host_drops``, and never a
    community or a key outside :attr:`MigrationJob.rendered`.

    Every other category map the body carries is set aside, as on the
    other panes, except the port map: ``run_translation`` applies the
    body's own on every endpoint, since a job's status depends on what
    was decided about its ports.
    """
    source = resolve_adapter_or_422(body.source, side="source")
    target = resolve_adapter_or_422(body.target, side="target")
    raw_text = resolve_input_text(body, storage)
    job = run_translation(
        request, body, source, target, raw_text,
        snmp_trap_host_rename_map=body.snmp_trap_host_rename_map or {},
        force=body.force,
    )
    logger.info(
        "Migration plan/snmp_trap_hosts %s: %s -> %s = %s",
        job.id[:8],
        body.source,
        body.target,
        job.status.value,
    )
    response.headers["X-Netcanon-Job-Status"] = job.status.value
    return job_answer(job, response)


@router.post(
    "/detect",
    response_model=list[DetectCandidate],
    summary="Auto-detect compatible source codecs for a raw config",
    responses={
        404: {"description": "source_filename does not exist"},
        408: _NO_PLACE_RESPONSES[408],
        413: {"description": "Reading the text ran past the request's time limit"},
        422: {"description": "Invalid input specification"},
        503: {
            "description": (
                "The server works on a set number of requests at once and "
                "this one did not get a turn in the time it may take, or "
                "got it too late to finish, or as many were in flight "
                "already as may work and wait; send it again "
                "(`Retry-After`)"
            ),
        },
    },
)
def detect_source_codec(
    body: MigrationDetectRequest,
    request: Request,
    storage: BaseConfigStore = Depends(get_storage),
) -> list[DetectCandidate]:
    """Return a ranked list of codecs that can plausibly parse the input.

    Each candidate includes a confidence score (0-100) and a short
    reason.  The UI uses this to pre-select the source codec when
    the user pastes text or picks a stored config, eliminating the
    "which format is this?" step for known vendors.

    Exactly one of ``raw_text`` / ``source_filename`` must be set —
    same contract as ``/plan``.  Pass ``min_confidence`` to drop
    weak matches (default 1 keeps everything that scored).

    An empty list means no codec recognised the input.
    """
    has_text = body.raw_text is not None
    has_file = body.source_filename is not None
    if has_text == has_file:
        raise HTTPException(
            status_code=422,
            detail=(
                "Exactly one of `raw_text` or `source_filename` is required."
            ),
        )
    if has_text:
        raw = body.raw_text or ""
    else:
        try:
            raw = storage.get_content(body.source_filename or "")
        except FileNotFoundError as exc:
            raise HTTPException(
                status_code=404,
                detail=f"source_filename not found: {body.source_filename!r}",
            ) from exc
    # Under the server's limits, as everything that reads config text
    # is.  A probe reads a bounded window and makes nothing, so the
    # limits that can be met here are the request's time, and its
    # turn where the server works on a set number at once.
    try:
        with server_scope(request_limits(request), answer=request_answer(request)):
            return detect_codec(raw, min_confidence=body.min_confidence)
    except LimitExceeded as exc:
        raise refusal_as_http(exc) from exc


# ---------------------------------------------------------------------------
# Target profiles (Tier 3 port-rename UI)
# ---------------------------------------------------------------------------


@router.get(
    "/target-profiles",
    response_model=list[TargetProfile],
    summary="List target-device profiles for the rename modal",
)
def list_target_profiles(
    request: Request,
) -> list[TargetProfile]:
    """Return every loaded target profile.

    Profiles drive the Tier 3 port-rename UI's dropdown options and
    collision-detection logic.  See
    :mod:`netcanon.migration.target_profiles` for the YAML schema
    and :file:`definitions/target_profiles/*.yaml` for examples.

    The list may be empty if no profiles are defined — the UI falls
    back to free-form target-name entry in that case.
    """
    profiles = get_target_profiles(request)
    return list(profiles.values())


@router.get(
    "/target-profiles/{vendor}/{model}",
    response_model=TargetProfile,
    summary="Fetch a single target profile by vendor/model key",
    responses={404: {"description": "profile not found"}},
)
def get_target_profile(
    vendor: str,
    model: str,
    request: Request,
) -> TargetProfile:
    """Return a single target profile by its ``vendor/model`` key."""
    profiles = get_target_profiles(request)
    key = f"{vendor}/{model}"
    if key not in profiles:
        raise HTTPException(
            status_code=404,
            detail=f"target profile not found: {key!r}",
        )
    return profiles[key]


# ---------------------------------------------------------------------------
# Device-model families and inventories (model-to-model port mapping)
# ---------------------------------------------------------------------------


@router.get(
    "/model-families",
    response_model=list[FamilyDef],
    summary="List device-model families",
)
def list_model_families(
    request: Request,
    vendor: str | None = None,
) -> list[FamilyDef]:
    """Return the loaded device-model families.

    A family is a set of models that share a naming rule, deployment
    modes and modules — what a client needs to build a "which device
    is this?" picker: the models (with their part numbers and module
    bays), the modes (with the member-id range, where names carry
    one) and the modules.  It does NOT contain port names; those
    depend on the mode, the member ids and the fitted modules, and
    come from ``POST /migration/inventory``.

    Args:
        vendor: Return only families of this vendor id (the
            ``vendor_id`` of a codec, as ``GET /migration/adapters``
            reports it).
    """
    families = get_model_families(request).families.values()
    return [f for f in families if vendor is None or f.vendor == vendor]


@router.post(
    "/inventory",
    response_model=Inventory,
    summary="Compile a device declaration to its port inventory",
    responses={422: {"description": "Invalid codec or device declaration"}},
)
def compile_inventory(body: InventoryRequest, request: Request) -> Inventory:
    """Return the ports a declared device has, by their real names.

    The same declaration a plan request carries as
    ``source_deployment`` / ``target_deployment`` (or as a profile
    key) — compiled on its own, so a client can show the names before
    any config is translated, and offer them as override choices.

    The response says what was resolved as well as what was asked: the
    model key a part number resolved to, the mode (and whether it was
    defaulted), each member's id and modules, every port with its
    role, position and its own evidence grade, and the caveats that
    apply.  Port names are computed here, by the same naming rule the
    translation uses; a client must not re-derive them.
    """
    codec = resolve_adapter_or_422(body.codec, side="device")
    if (body.deployment is None) == (body.profile is None):
        raise HTTPException(
            status_code=422,
            detail="Exactly one of `deployment` or `profile` is required.",
        )
    return compile_declared_device(
        "", codec, body.deployment, body.profile, body.module,
        get_target_profiles(request), get_model_families(request),
    )


@router.post(
    "/detect-deployment",
    response_model=DeploymentProposal,
    summary="Propose the source device from the config itself",
    responses={
        404: {"description": "source_filename does not exist"},
        422: {"description": "Invalid codec or input specification"},
        **_NO_PLACE_RESPONSES,
    },
)
def detect_source_deployment(
    body: DeploymentDetectRequest,
    request: Request,
    storage: BaseConfigStore = Depends(get_storage),
) -> DeploymentProposal:
    """Read which device a config says it came from.

    A ``show running-config`` often states its own hardware — the
    chassis part number, the modules it is provisioned for, whether it
    is stacked.
    This reads those lines, resolves them against the model families,
    and returns a ``deployment`` ready to send back as a plan
    request's ``source_deployment``, so an operator confirms the
    source device instead of typing it.

    It is a proposal, and says how far to trust it:

    * ``evidence`` — the hardware lines it was read from, each as far
      as its part number (a member line's MAC address comes after
      that and is not read);
    * ``notes`` — what those lines can and cannot show (a member or
      module line states what the device is PROVISIONED for, not what
      is fitted), and why no deployment was proposed when none was;
    * ``missing_ports`` / ``consistent`` — the check against the
      config: port names it uses that the proposed device does not
      have (``missing_ports`` is capped; ``missing_port_count`` is
      the whole number).  A module the config does not state is one
      cause.  ``consistent`` is ``null`` when there was nothing to
      check: nothing was proposed, the text could not be parsed, it
      asks for more than this server's limits allow (the last of
      ``notes`` then says what was large and the limit), or it names
      no port.

    On a server that works on a set number of requests at once, a
    request that did not get a turn in the time it may take is
    answered with nothing proposed and one note, which says the
    server was busy and to send it again.  (One that arrives while
    as many are in flight as may work and wait is answered 503 by
    the application, before this handler runs.)

    ``deployment`` is ``null`` unless every device the config names is
    a model of one family, in a mode that is not in doubt, and the
    result compiles: so also when the config does not state its
    device, when no model family describes a part number it states
    (``unknown_parts``), when its members belong to different
    families, when what it states does not compile (a module the bay
    does not take, a member number out of range, too many members),
    and when the vendor's configurations state no model, or no
    detector exists for the vendor yet.  The first of
    ``notes`` says which.  That is a 200, not an error: "the config does not say" is an
    answer.  Nothing is translated and nothing is stored.

    A request that declares a source device -- ``deployment``, or a
    target profile's key as ``profile`` (with ``module``), as ``POST
    /inventory`` takes them -- has it checked against the same port
    names, whatever was proposed: ``declared`` says, as ``missing_ports``
    and ``consistent`` do for the proposal, with notes of its own.  So
    a device chosen by hand is checked before a plan is asked for, as
    one read from the config is.  A declaration that does not compile
    is a 422, as on ``/inventory``; ``declared`` is ``null`` when the
    request declares none.
    """
    codec = resolve_adapter_or_422(body.source, side="source")
    declared = None
    if body.deployment is not None and body.profile is not None:
        raise HTTPException(
            status_code=422,
            detail="At most one of `deployment` or `profile` may be declared.",
        )
    if body.deployment is not None or body.profile is not None:
        # Compiled before any of the text is read: a declaration that
        # does not compile is the request's error, not the config's.
        declared = compile_declared_device(
            "", codec, body.deployment, body.profile, body.module,
            get_target_profiles(request), get_model_families(request),
        )
    raw_text = resolve_input_text(body, storage)
    try:
        with server_scope(request_limits(request), answer=request_answer(request)):
            return propose_deployment(
                codec, raw_text, get_model_families(request), declared,
            )
    except LimitExceeded as exc:
        # propose_deployment answers a refusal of the text itself.  What
        # reaches here was raised where the scope is opened: the request
        # did not get a turn.  An answer, as everything here is.
        return unread_proposal(codec, exc, declared=declared is not None)
