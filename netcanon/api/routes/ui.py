"""
Server-rendered UI routes (Jinja2 HTML pages).

Every ``GET /<page>`` endpoint that returns an ``HTMLResponse`` lives
here.  Extracted from ``main.py`` to keep the application factory
under ~120 lines and give each page a grep-friendly home.

All routes are registered on a single ``APIRouter`` with
``include_in_schema=False`` so they don't pollute the OpenAPI spec.

The Swagger UI wrapper at ``/docs`` lives in the sibling
``docs`` module (it's a rendered HTML page even though it wraps an
API surface).
"""

from __future__ import annotations

import heapq
import json
import logging
import math
from collections import defaultdict
from http import HTTPStatus
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from ...logging_config import keep_exception_messages_out

# An unhandled error can be a codec's crash on a request's config
# text, raised after run_plan's own net (run_translation lets it
# through): its traceback is logged with no exception's message.
logger = keep_exception_messages_out(logging.getLogger(__name__))

_TEMPLATES_DIR = Path(__file__).resolve().parent.parent.parent / "templates"

router = APIRouter(include_in_schema=False)


# ---------------------------------------------------------------------------
# Template helpers
# ---------------------------------------------------------------------------

_templates = Jinja2Templates(directory=_TEMPLATES_DIR)


def _format_interval(minutes: int) -> str:
    """Render a schedule interval as a human-readable phrase.

    Registered as the ``format_interval`` Jinja global so templates
    rendering schedule rows don't have to repeat the unit conversion
    inline.  Picks the largest whole-unit phrasing that fits — 90
    minutes is rendered as ``Every 1 hour`` (truncating, not rounding),
    matching the calendar-style "every <n> <unit>s" convention users
    expect for cron-like recurrence.

    Args:
        minutes: Schedule interval, in minutes.  Must be positive.

    Returns:
        A phrase of the form ``"Every N <unit>"`` with the unit chosen
        from ``min`` / ``hour(s)`` / ``day(s)`` / ``week(s)`` based on
        the largest whole division that fits.
    """
    if minutes < 60:
        return f"Every {minutes} min"
    if minutes < 1440:
        h = minutes // 60
        return f"Every {h} hour{'s' if h != 1 else ''}"
    if minutes < 10080:
        d = minutes // 1440
        return f"Every {d} day{'s' if d != 1 else ''}"
    w = minutes // 10080
    return f"Every {w} week{'s' if w != 1 else ''}"


_templates.env.globals["format_interval"] = _format_interval


# ---------------------------------------------------------------------------
# Error pages (404 / 500)
# ---------------------------------------------------------------------------
#
# A mistyped URL or an uncaught server error used to drop the operator
# onto a raw JSON body (``{"detail":"Not Found"}``) with no nav and no
# theme.  These handlers render a themed ``error.html`` (extends
# ``base.html``) for *browser* navigations while preserving the JSON
# contract for the API surface and programmatic clients.

_ERROR_MESSAGES = {
    404: (
        "We couldn't find that page. It may have moved, or the link "
        "was mistyped."
    ),
    500: (
        "Something went wrong on our end. The error has been logged; "
        "try again, or head back to the dashboard."
    ),
}
_DEFAULT_ERROR_MESSAGE = "An unexpected error occurred."


def _wants_html(request: Request) -> bool:
    """True when the themed error page (not JSON) is the right response.

    Browser navigations to a non-API path send ``Accept: text/html``;
    they get the page.  Anything under ``/api/`` — and any programmatic
    client whose ``Accept`` is ``*/*`` or ``application/json`` (incl.
    the test harness's default) — keeps the JSON ``{"detail": ...}``
    contract untouched.
    """
    if request.url.path.startswith("/api/"):
        return False
    return "text/html" in request.headers.get("accept", "")


def _status_phrase(status_code: int) -> str:
    """Human phrase for an HTTP status (``404`` → ``"Not Found"``)."""
    try:
        return HTTPStatus(status_code).phrase
    except ValueError:
        return "Error"


def _render_error_page(request: Request, status_code: int) -> Response:
    return _templates.TemplateResponse(
        request,
        "error.html",
        {
            "status_code": status_code,
            "status_text": _status_phrase(status_code),
            "message": _ERROR_MESSAGES.get(status_code, _DEFAULT_ERROR_MESSAGE),
        },
        status_code=status_code,
    )


def _finite(value: Any) -> Any:
    """*value* with every ``NaN`` / ``Infinity`` float replaced by its
    text, at any depth."""
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {key: _finite(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_finite(item) for item in value]
    return value


def register_exception_handlers(app: FastAPI) -> None:
    """Wire the themed 404/500 handlers, and the handler for a
    request that fails validation, onto *app*.

    Called from ``create_app`` after the routers are mounted.  Lives
    here (not in ``main.py``) so it can reuse this module's configured
    ``Jinja2Templates`` instance and its registered globals.

    Starlette re-raises an unhandled error after its handler has
    answered, and uvicorn logs it on ``uvicorn.error`` with its
    traceback.  That logger is given the filter this module's own has,
    so the error's message (which can quote a request's config) is in
    neither log.  It is uvicorn's logger, so every traceback uvicorn
    logs with its exception attached is written without its messages.
    A failed start is not one of them: Starlette writes that traceback
    out as text, and uvicorn logs the text as it is -- it holds what
    the start read (the device definitions), and no request's config.
    """
    keep_exception_messages_out(logging.getLogger("uvicorn.error"))

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> Response:
        if _wants_html(request):
            return _render_error_page(request, exc.status_code)
        # Preserve FastAPI's default JSON shape for the API surface.
        return JSONResponse(
            {"detail": exc.detail},
            status_code=exc.status_code,
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> Response:
        # The same body FastAPI builds by default, ASCII-escaped.  Its
        # own handler echoes the offending input and then encodes the
        # response as UTF-8; a lone surrogate in that input (which is
        # valid JSON: "\ud800") cannot be encoded, and the 422 became
        # a 500 with a traceback in the log.  Escaped, any input can be
        # sent back, and for every request that was a 422 before the
        # body parses to exactly the same JSON.
        #
        # One more thing the JSON parser takes on the way in and JSON
        # does not have on the way out: NaN and Infinity.  They are
        # echoed as text, so the body is always strict JSON (a browser's
        # JSON.parse refuses a bare NaN).
        body = json.dumps(
            {"detail": _finite(jsonable_encoder(exc.errors()))},
            ensure_ascii=True, allow_nan=False, separators=(",", ":"),
        )
        return Response(body, status_code=422, media_type="application/json")

    @app.exception_handler(Exception)
    async def _unhandled_exception_handler(
        request: Request, exc: Exception
    ) -> Response:
        # The traceback is logged here (with the request path) and again
        # by the framework when it re-raises, on ``uvicorn.error``; we
        # never echo it to the client.  Neither log has its message
        # (see register_exception_handlers).
        logger.exception("Unhandled error serving %s", request.url.path)
        if _wants_html(request):
            return _render_error_page(request, 500)
        return JSONResponse(
            {"detail": "Internal Server Error"}, status_code=500
        )


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------


@router.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    """Dashboard: recent jobs summary and backup form."""
    jobs = heapq.nlargest(
        10,
        request.app.state.jobs.values(),
        key=lambda j: j.created_at,
    )
    return _templates.TemplateResponse(
        request,
        "index.html",
        {
            "active_page": "home",
            "definitions": request.app.state.definitions,
            "recent_jobs": jobs,
            "device_profiles": sorted(
                request.app.state.device_profiles.values(), key=lambda p: p.name
            ),
        },
    )


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------


#: How many job cards one page of ``/jobs`` shows.
JOBS_PER_PAGE = 50


@router.get("/jobs", response_class=HTMLResponse)
def jobs_page(
    request: Request,
    page: int = Query(1, ge=1),
    job: str | None = Query(None, max_length=64),
    recorded: bool = Query(False),
) -> HTMLResponse:
    """Job history, newest first, :data:`JOBS_PER_PAGE` jobs a page.

    Lists the jobs held in memory (``max_memory_jobs``); how many more
    are recorded on disk is said on the page, with a link to *recorded*.
    A page past the last shows the last.

    Args:
        request: The incoming request.
        page: Which page to show, from 1.
        job: The id of a job held in memory: its page is shown in place
            of *page*.  The dashboard's progress panel and the schedules
            page link to a job this way, with the id in the fragment as
            well so the page opens its card.  An id that is not held is
            ignored, and the page says so.
        recorded: List every job recorded on disk, the most recently
            written first, in place of the jobs held in memory; only the
            page shown is read from disk.  *job* is not looked for there.
    """
    registry = request.app.state.jobs
    if recorded:
        total = registry.total_disk_count()
        pages = max(1, math.ceil(total / JOBS_PER_PAGE))
        page = min(page, pages)
        start = (page - 1) * JOBS_PER_PAGE
        shown, total = registry.recorded_page(start, JOBS_PER_PAGE)
        return _templates.TemplateResponse(
            request,
            "jobs.html",
            {
                "active_page": "jobs",
                "jobs": shown,
                "job_count": total,
                "recorded": total,
                "recorded_mode": True,
                "page": page,
                "pages": max(1, math.ceil(total / JOBS_PER_PAGE)),
                "first": start + 1,
                "last": start + len(shown),
                "open_in_editor": request.app.state.settings.open_in_editor,
            },
        )
    jobs = sorted(registry.values(), key=lambda j: j.created_at, reverse=True)
    pages = max(1, math.ceil(len(jobs) / JOBS_PER_PAGE))
    if job is not None:
        index = next((i for i, j in enumerate(jobs) if j.id == job), None)
        if index is not None:
            page = index // JOBS_PER_PAGE + 1
    page = min(page, pages)
    start = (page - 1) * JOBS_PER_PAGE
    shown = jobs[start:start + JOBS_PER_PAGE]
    return _templates.TemplateResponse(
        request,
        "jobs.html",
        {
            "active_page": "jobs",
            "jobs": shown,
            "job_count": len(jobs),
            "recorded": registry.total_disk_count(),
            "recorded_mode": False,
            "page": page,
            "pages": pages,
            "first": start + 1,
            "last": start + len(shown),
            "open_in_editor": request.app.state.settings.open_in_editor,
        },
    )


# ---------------------------------------------------------------------------
# Schedules
# ---------------------------------------------------------------------------


@router.get("/schedules", response_class=HTMLResponse)
def schedules_page(request: Request) -> HTMLResponse:
    """Schedule manager: create and manage recurring backup schedules."""
    schedules = sorted(
        request.app.state.schedules.values(),
        key=lambda s: s.created_at,
        reverse=True,
    )
    return _templates.TemplateResponse(
        request,
        "schedules.html",
        {
            "active_page": "schedules",
            "schedules": schedules,
            "definitions": request.app.state.definitions,
            "device_profiles": sorted(
                request.app.state.device_profiles.values(), key=lambda p: p.name
            ),
        },
    )


# ---------------------------------------------------------------------------
# Configs
# ---------------------------------------------------------------------------


@router.get("/configs", response_class=HTMLResponse)
def configs_page(request: Request) -> HTMLResponse:
    """Config browser: list and delete stored configuration files."""
    configs = request.app.state.storage.list_configs()
    return _templates.TemplateResponse(
        request,
        "configs.html",
        {
            "active_page": "configs",
            "configs": configs,
            "open_in_editor": request.app.state.settings.open_in_editor,
        },
    )


# ---------------------------------------------------------------------------
# Config diff
# ---------------------------------------------------------------------------


@router.get("/configs/{left}/vs/{right}", response_class=HTMLResponse)
def diff_page(
    left: str, right: str, request: Request, force: bool = False
) -> HTMLResponse:
    """Render a line-level textual diff between two stored configs.

    Path params double as a deep-linkable URL — copying the address
    bar reproduces the exact comparison.  The ``force`` query flag
    (``?force=true``) carries the same semantics as the API: it
    overrides an incompatible ``type_key`` / extension block and
    causes the template to surface a red banner above the diff.

    Unlike the API, this view never returns 404 or 422 — we always
    render the page so the user sees WHY the diff was blocked and
    can click the "Compare anyway" override button if appropriate.
    """
    from ...models.diff import DiffReport
    from ...services.diff import check_compatibility, compute_diff, fold_context

    storage = request.app.state.storage
    records_by_name = {r.filename: r for r in storage.list_configs()}
    left_rec = records_by_name.get(left)
    right_rec = records_by_name.get(right)

    # Error view: one or both filenames unknown.
    if left_rec is None or right_rec is None:
        missing = [
            name
            for name, rec in (("left", left_rec), ("right", right_rec))
            if rec is None
        ]
        return _templates.TemplateResponse(
            request,
            "diff.html",
            {
                "active_page": "configs",
                "left_filename": left,
                "right_filename": right,
                "error": f"Config(s) not found: {', '.join(missing)}",
                "force": force,
                "report": None,
            },
            status_code=404,
        )

    compat = check_compatibility(left_rec, right_rec)
    if not compat.compatible and not force:
        return _templates.TemplateResponse(
            request,
            "diff.html",
            {
                "active_page": "configs",
                "left_filename": left,
                "right_filename": right,
                "left": left_rec,
                "right": right_rec,
                "compatibility": compat,
                "force": False,
                "report": None,
            },
        )

    # CONC-9: a config deleted between the list_configs() resolution above and
    # this read is a TOCTOU — raise 404 (rendered as the themed error page by
    # the StarletteHTTPException handler) instead of a raw FileNotFoundError 500.
    try:
        left_text = storage.get_content(left)
        right_text = storage.get_content(right)
    except FileNotFoundError as exc:
        raise StarletteHTTPException(
            status_code=404, detail=f"Config not found: {exc}"
        ) from exc
    report: DiffReport = compute_diff(
        left_rec, left_text, right_rec, right_text, force=force
    )
    groups = fold_context(report.lines, context=3)
    return _templates.TemplateResponse(
        request,
        "diff.html",
        {
            "active_page": "configs",
            "left_filename": left,
            "right_filename": right,
            "left": left_rec,
            "right": right_rec,
            "compatibility": report.compatibility,
            "force": force,
            "report": report,
            "groups": groups,
        },
    )


# ---------------------------------------------------------------------------
# Devices
# ---------------------------------------------------------------------------


@router.get("/devices", response_class=HTMLResponse)
def devices_page(request: Request) -> HTMLResponse:
    """Device profile manager: create and manage persistent device profiles."""
    profiles = sorted(
        request.app.state.device_profiles.values(),
        key=lambda p: p.created_at,
        reverse=True,
    )
    configs = request.app.state.storage.list_configs()
    configs_by_profile: dict[str, list] = defaultdict(list)
    for c in configs:
        if c.device_profile_id:
            configs_by_profile[c.device_profile_id].append(c)
    _CRED_FIELDS = {"password", "enable_password"}
    profiles_safe = {
        p.id: {k: v for k, v in p.model_dump(mode="json").items() if k not in _CRED_FIELDS}
        for p in profiles
    }
    return _templates.TemplateResponse(
        request,
        "devices.html",
        {
            "active_page": "devices",
            "device_profiles": profiles,
            "profiles_safe": profiles_safe,
            "definitions": request.app.state.definitions,
            "configs_by_profile": dict(configs_by_profile),
        },
    )


# ---------------------------------------------------------------------------
# Definitions
# ---------------------------------------------------------------------------


@router.get("/definitions", response_class=HTMLResponse)
def definitions_page(request: Request) -> HTMLResponse:
    """Definition browser: surfaces every Netcanon data-source the
    user cares about.  Four sections:

    1. **Backup device definitions** (family-base) — the legacy view:
       what vendor YAMLs the backup layer recognises (``Cisco``,
       ``Fortigate`` etc.).  Excludes overlays.
    2. **Version / model overlays** — the extra variants loaded
       alongside family bases (e.g. ``Cisco 17.12`` version-pin).
       Explains the "loaded more than there are top-level rows" split.
    3. **Migration target profiles** — the hardware-aware profiles
       under ``definitions/target_profiles/``: per-model port
       layouts, module variants (NM-8X etc.), stacking caps,
       VLAN/user limits.  Previously only reachable through the
       Tier-3 rename modal's dropdown.
    4. **Vendors + codec capabilities** — the migration vendors
       with their shipped codecs (direction, certainty tier,
       device classes).
    """
    state = request.app.state
    defs = sorted(state.definitions.values(), key=lambda d: d.type_key)

    # Overlays: loaded variants that have os_version OR model set
    # (the loader filters these out of load_all but keeps them in
    # _variants for priority-resolve).  Absence-guarded for tests
    # that mount a bare app.
    overlays = []
    loader = getattr(state, "definition_loader", None)
    if loader is not None:
        for variant in getattr(loader, "_variants", []):
            if variant.os_version is not None or variant.model is not None:
                overlays.append(variant)
    overlays.sort(key=lambda d: (d.type_key, d.os_version or "", d.model or ""))

    # Target profiles — group by vendor for readable rendering.
    target_profiles = getattr(state, "target_profiles", {}) or {}
    profiles_by_vendor: dict[str, list] = {}
    for profile in target_profiles.values():
        profiles_by_vendor.setdefault(profile.vendor, []).append(profile)
    for vendor_key in profiles_by_vendor:
        profiles_by_vendor[vendor_key].sort(key=lambda p: p.model.lower())
    # Stable vendor order for the outer <details> blocks.
    profiles_by_vendor_sorted = sorted(profiles_by_vendor.items())

    # Vendors + their codec summaries.  Pull codec classes from the
    # registry so the view lists what the app actually exposes today
    # (no stale YAML entries without a codec).
    from ...migration.codecs.registry import _REGISTRY as _CODEC_REGISTRY

    vendors_dict = getattr(state, "vendors", {}) or {}
    vendor_rows = []
    for vendor_id in sorted(vendors_dict.keys()):
        vendor = vendors_dict[vendor_id]
        # Find codecs whose vendor_id matches this vendor.  Class-
        # level capability attribute drives the certainty tier +
        # direction fields; we surface those without instantiating.
        codecs: list[dict] = []
        for codec_name, codec_cls in sorted(_CODEC_REGISTRY.items()):
            # vendor_id comes from the CapabilityMatrix; access
            # without instantiating by inspecting the _CAPS
            # ClassVar.  Fall through gracefully if a codec doesn't
            # declare one (defensive — all shipped codecs do).
            caps = getattr(codec_cls, "_CAPS", None)
            if caps is None or getattr(caps, "vendor_id", "") != vendor_id:
                continue
            codecs.append({
                "name": codec_name,
                "direction": getattr(codec_cls, "direction", ""),
                "certainty": getattr(codec_cls, "certainty", ""),
                "input_format": getattr(codec_cls, "input_format", ""),
                "supported_count": len(getattr(caps, "supported", []) or []),
                "lossy_count": len(getattr(caps, "lossy", []) or []),
                "unsupported_count": len(getattr(caps, "unsupported", []) or []),
            })
        vendor_rows.append({
            "info": vendor,
            "codecs": codecs,
        })

    return _templates.TemplateResponse(
        request,
        "definitions.html",
        {
            "active_page": "definitions",
            "definitions": defs,
            "overlays": overlays,
            "profiles_by_vendor": profiles_by_vendor_sorted,
            "target_profile_count": len(target_profiles),
            "vendor_rows": vendor_rows,
        },
    )


# ---------------------------------------------------------------------------
# Migrate (translator workbench)
# ---------------------------------------------------------------------------


@router.get("/migrate", response_class=HTMLResponse)
def migrate_page(request: Request) -> HTMLResponse:
    """Translator workbench: pick source + target adapters, paste or
    select a config, submit to ``POST /api/v1/migration/plan``, and
    review the validation report + rendered output in-page.
    """
    configs = request.app.state.storage.list_configs()
    return _templates.TemplateResponse(
        request,
        "migrate.html",
        {
            "active_page": "migrate",
            "configs": configs,
        },
    )


# ---------------------------------------------------------------------------
# Sanitize (PII redaction page)
# ---------------------------------------------------------------------------


@router.get("/sanitize", response_class=HTMLResponse)
def sanitize_page(request: Request) -> HTMLResponse:
    """Sanitize workbench: pick source vendor, paste or select a
    config, submit to ``POST /api/v1/sanitize``, and review the
    redaction audit + sanitized output in-page.

    Phase-3 Round-6 deliverable: closes the audit-flagged HIGH-severity
    "sanitize is API-only" feature-discovery gap before v0.1.0 launch.
    Mirrors the migrate page's input-mode pattern (paste raw / pick
    stored) so operators familiar with one surface immediately
    understand the other.
    """
    configs = request.app.state.storage.list_configs()
    return _templates.TemplateResponse(
        request,
        "sanitize.html",
        {
            "active_page": "sanitize",
            "configs": configs,
        },
    )


# NOTE: A second ``/health`` handler used to live here returning per-
# resource counts (definitions / schedules / profiles / jobs).  It was
# dead code — ``health_router`` is registered first in ``main.py``
# (see ``app.include_router(health_router.router)``) so its minimal
# ``{"status":"ok","version":...}`` handler always won.  Removed in R8
# along with the registry refactor; if operators want per-resource
# counts in the future, add them as a separate ``/diagnostics``
# endpoint rather than reviving the shadow.
