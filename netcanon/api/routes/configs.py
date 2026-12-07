"""
``/api/v1/configs`` routes.

Endpoints:

    GET    /api/v1/configs/
        → List every stored configuration file as
          :class:`ConfigRecord` metadata, newest first.
    GET    /api/v1/configs/{filename}
        → Return the raw text of a stored config (``text/plain``).
    DELETE /api/v1/configs/{filename}
        → Remove a stored config from the storage backend.
    POST   /api/v1/configs/diff
        → Diff two stored configs by filename and return a
          :class:`DiffReport`.  Used by the UI's compare view.
    POST   /api/v1/configs/prune
        → Select the stored configs a retention rule does not keep
          (:class:`ConfigPruneRequest`) and, unless the request is a
          dry run, delete them.  A dry run is the default.
    POST   /api/v1/configs/{filename}/open
        → Desktop-only: open a stored config in the OS default text
          editor via :func:`os.startfile`.  Gated behind
          ``Settings.open_in_editor`` and the
          :data:`_OPEN_ALLOWED_EXTENSIONS` allowlist.  No-op /
          unavailable on the web platform.

Provides read, delete, prune, diff, and (when enabled) open-in-editor access
to configuration files stored by the backup engine.  Files are served
as plain text so clients can diff, display, or parse them without an
extra encoding step.
"""

from __future__ import annotations

import logging
import sys
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse

from ...models.backup import ConfigRecord
from ...models.diff import DiffReport, DiffRequest
from ...models.prune import ConfigPruneRequest, ConfigPruneResult
from ...services.config_prune import prune_configs as run_prune
from ...services.diff import compute_diff
from ...storage.base import BaseConfigStore
from ..deps import get_storage

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/configs", tags=["configs"])

# Extensions permitted for the open-in-editor feature.
_OPEN_ALLOWED_EXTENSIONS = frozenset({".cfg", ".conf", ".txt", ".xml", ".log"})

#: Shared OpenAPI error declaration (API-C4) so the generated schema and
#: clients see the 404 surface, not just the auto ``[2xx, 422]``.
_CONFIG_404: dict[int | str, dict] = {
    404: {"description": "The named config file does not exist."}
}


@router.get(
    "/",
    response_model=list[ConfigRecord],
    summary="List stored configuration files",
)
def list_configs(
    storage: BaseConfigStore = Depends(get_storage),
) -> list[ConfigRecord]:
    """Return metadata for all stored configuration files, newest first."""
    configs = storage.list_configs()
    logger.debug("Listed %d stored config(s)", len(configs))
    return configs


@router.get(
    "/{filename}",
    response_class=PlainTextResponse,
    summary="Retrieve the text of a stored configuration",
    responses=_CONFIG_404,
)
def get_config(
    filename: str,
    storage: BaseConfigStore = Depends(get_storage),
) -> str:
    """Return the raw text content of the named config file.

    Args:
        filename: Bare filename as returned by the list endpoint
            (e.g. ``Cisco_192-168-1-1_20260414_120000.cfg``).

    Raises:
        HTTPException 404: If the file does not exist.
    """
    try:
        content = storage.get_content(filename)
        logger.debug("Served config %r (%d bytes)", filename, len(content))
        return content
    except FileNotFoundError as exc:
        logger.warning("Config not found: %r", filename)
        raise HTTPException(
            status_code=404, detail=f"Config not found: {filename!r}"
        ) from exc


@router.delete(
    "/{filename}",
    status_code=204,
    summary="Delete a stored configuration file",
    responses=_CONFIG_404,
)
def delete_config(
    filename: str,
    storage: BaseConfigStore = Depends(get_storage),
) -> None:
    """Permanently delete the named config file.

    Args:
        filename: Bare filename as returned by the list endpoint.

    Raises:
        HTTPException 404: If the file does not exist.
    """
    try:
        storage.delete(filename)
        logger.info("Deleted config %r", filename)
    except FileNotFoundError as exc:
        logger.warning("Delete requested for missing config: %r", filename)
        raise HTTPException(
            status_code=404, detail=f"Config not found: {filename!r}"
        ) from exc


@router.post(
    "/{filename}/open",
    status_code=204,
    summary="Open a stored configuration in the OS default text editor",
    responses={
        400: {
            "description": (
                "The file's extension is not on the open-in-editor allow-list."
            )
        },
        403: {"description": "Open-in-editor is disabled on this server."},
        **_CONFIG_404,
        500: {"description": "The OS refused to open the file."},
        501: {
            "description": (
                "This platform has no OS default-editor helper available."
            )
        },
    },
)
def open_config(
    filename: str,
    request: Request,
    storage: BaseConfigStore = Depends(get_storage),
) -> None:
    """Open the named config file in the OS default application.

    Uses ``os.startfile()`` (Windows) or ``xdg-open`` / ``open`` on Linux /
    macOS.  Only available when ``settings.open_in_editor`` is ``True``
    (enabled by the desktop application; disabled for remote web deployments).

    Args:
        filename: Bare filename as returned by the list endpoint.

    Raises:
        HTTPException 400: If the file's extension is not on the allow-list.
        HTTPException 403: If ``open_in_editor`` is disabled in settings.
        HTTPException 404: If the file does not exist.
        HTTPException 501: If the platform does not support ``os.startfile``.
        HTTPException 500: If the OS refuses to open the file.
    """
    settings = request.app.state.settings
    if not settings.open_in_editor:
        raise HTTPException(
            status_code=403,
            detail=(
                "Open-in-editor is disabled on this server.  Enable it by "
                "setting NETCANON_OPEN_IN_EDITOR=true (or open_in_editor=true "
                "in your .env file) and restarting.  Only enable when the "
                "server runs on the same machine as the operator — remote "
                "deployments should leave this off."
            ),
        )

    # Extension whitelist — only open known config file types.
    ext = Path(filename).suffix.lower() or "(no extension)"
    if ext not in _OPEN_ALLOWED_EXTENSIONS:
        allowed = ", ".join(sorted(_OPEN_ALLOWED_EXTENSIONS))
        raise HTTPException(
            status_code=400,
            detail=(
                f"Cannot open {filename!r} in the editor: file type "
                f"{ext!r} is not on the allowed list.  Allowed types: "
                f"{allowed}."
            ),
        )

    try:
        path = storage.resolve_path(filename)
    except FileNotFoundError as exc:
        logger.warning("Open requested for missing config: %r", filename)
        raise HTTPException(
            status_code=404, detail=f"Config not found: {filename!r}"
        ) from exc

    try:
        if sys.platform == "win32":
            import os
            os.startfile(str(path))
        elif sys.platform == "darwin":
            import subprocess
            subprocess.run(["open", str(path)], check=True)
        else:
            import subprocess
            subprocess.run(["xdg-open", str(path)], check=True)
        logger.info("Opened config %r in default editor", filename)
    except FileNotFoundError as exc:
        # subprocess couldn't find the "open"/"xdg-open" helper — a platform
        # capability gap, not a server fault, so 501 like the os.startfile
        # NotImplementedError branch below (review #47a).  The config path
        # itself was already resolved (404s above) so this is not a missing file.
        logger.warning(
            "OS open helper missing while opening config %r: %s", filename, exc
        )
        raise HTTPException(
            status_code=501,
            detail=(
                f"No OS default-editor helper is available on this platform "
                f"({sys.platform!r}).  Use the download link to fetch the file "
                f"instead."
            ),
        ) from exc
    except NotImplementedError as exc:
        # os.startfile is Windows-only; the linux/darwin branches above use
        # subprocess so this typically fires only on exotic platforms.
        raise HTTPException(
            status_code=501,
            detail=(
                f"Cannot open files in the OS default editor on this "
                f"platform ({sys.platform!r}).  Use the download link to "
                f"fetch the file instead."
            ),
        ) from exc
    except Exception as exc:
        # Full exception detail is logged server-side (exc_info=True).
        # Don't echo raw OS exception text to the HTTP client — operator
        # can't act on it and it leaks internal paths.
        logger.error("Failed to open config %r: %s", filename, exc, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=(
                f"The OS refused to open {filename!r} in the default "
                f"editor.  Check the server log for the underlying error."
            ),
        ) from exc


# ---------------------------------------------------------------------------
# Diff endpoint (Tier 1 — textual line diff)
# ---------------------------------------------------------------------------


def _resolve_record(
    records_by_name: dict[str, ConfigRecord], filename: str, side: str
) -> ConfigRecord:
    """Find the ``ConfigRecord`` for *filename* in a pre-built index or 404.

    The config list is authoritative — ``resolve_path`` only proves the
    bytes exist on disk, but the metadata (``device_type``,
    ``file_extension``) is what the compatibility check relies on.  A
    missing entry here means the filename was never produced by the
    backup engine, so a 404 is honest.

    Takes a ``{filename: record}`` index (built once per request) rather
    than re-listing the store, so a two-sided diff does a single storage
    walk instead of one per side (blind-audit 276eaeb T0-5).

    Args:
        records_by_name: ``{filename: ConfigRecord}`` built once from
            ``storage.list_configs()`` — the authoritative inventory.
        filename: Bare filename as returned by the list endpoint.
        side: Either ``"left"`` or ``"right"``; surfaced verbatim in
            the 404 detail so the client can highlight the offending
            field in the diff form.

    Returns:
        The matching ``ConfigRecord``.

    Raises:
        HTTPException 404: If no record's ``filename`` matches.
    """
    record = records_by_name.get(filename)
    if record is None:
        raise HTTPException(
            status_code=404,
            detail=f"{side.capitalize()} config not found: {filename!r}",
        )
    return record


@router.post(
    "/prune",
    response_model=ConfigPruneResult,
    summary="Delete the stored configs a retention rule does not keep",
)
def prune_configs(
    body: ConfigPruneRequest,
    storage: BaseConfigStore = Depends(get_storage),
) -> ConfigPruneResult:
    """Select the stored configs *body*'s rule does not keep, and delete
    them unless the request is a dry run.

    A device is a ``device_type`` and a host.  A config is kept when it is
    one of its device's ``keep_newest`` newest or is younger than
    ``keep_days`` days, and the newest config of each device is always
    kept.  ``device_type`` and ``host`` narrow the rule to one kind of
    device or one host.  ``dry_run`` defaults to ``true``: the answer lists
    what a real run would delete and nothing is deleted.  A deleted
    config's sidecar metadata goes with it, as on ``DELETE``.

    Args:
        body: The retention rule.

    Returns:
        What the rule selected and, unless it was a dry run, what was
        deleted, what was already gone and what could not be deleted.

    Raises:
        HTTPException 422: The rule gives neither ``keep_newest`` nor
            ``keep_days``, or a value is out of range.
    """
    return run_prune(storage, body, datetime.now(UTC))


@router.post(
    "/diff",
    response_model=DiffReport,
    summary="Diff two stored configuration files",
    responses={
        404: {"description": "Either referenced config file does not exist"},
        422: {
            "description": (
                "Configs are incompatible for textual diff "
                "(different device_type or file_extension). "
                "Pass ``force=true`` to override."
            )
        },
    },
)
def diff_configs(
    body: DiffRequest,
    storage: BaseConfigStore = Depends(get_storage),
) -> DiffReport:
    """Return a line-level textual diff between two stored configurations.

    Compatibility is checked first — two configs are only diffed freely
    when their ``type_key`` (``device_type``) and file extension match.
    Mismatches produce HTTP 422 unless the caller sets ``force=true`` in
    the request body, in which case the diff is still computed and the
    response's ``compatibility.severity`` is ``block`` so the UI can
    render a warning banner.

    Args:
        body: Request payload with ``left``, ``right``, an optional
            ``force`` flag, and an optional ``context`` fold control
            (omit for the full line-by-line report; set to an int to
            collapse cold equal runs — see :class:`DiffRequest`).

    Raises:
        HTTPException 404: If either filename is not known to the store.
        HTTPException 422: If the two configs are incompatible and
            ``force`` is not set.
    """
    # Index the store once and resolve both sides from it — a two-sided
    # diff used to call list_configs() per side (a full storage walk x2);
    # mirrors ui.py's single-walk diff_page (blind-audit 276eaeb T0-5).
    records_by_name = {r.filename: r for r in storage.list_configs()}
    left_rec = _resolve_record(records_by_name, body.left, side="left")
    right_rec = _resolve_record(records_by_name, body.right, side="right")

    # Short-circuit the expensive read if we're going to reject anyway.
    from ...services.diff import check_compatibility

    compat = check_compatibility(left_rec, right_rec)
    if not compat.compatible and not body.force:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Configs are incompatible for textual diff.",
                "reasons": compat.reasons,
                "hint": "Pass force=true to override (cross-vendor diffs are noisy).",
            },
        )

    # CONC-9: a config deleted between the list_configs() snapshot above and
    # this read is a TOCTOU — surface it as 404 (matching the single-config
    # routes' FileNotFoundError handling) rather than letting the raw
    # FileNotFoundError fall through to the global handler as a 500.
    try:
        left_text = storage.get_content(body.left)
        right_text = storage.get_content(body.right)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=404, detail=f"Config not found: {exc}"
        ) from exc
    report = compute_diff(
        left_rec, left_text, right_rec, right_text, force=body.force
    )

    # Opt-in fold (audit 276eaeb #18): when the caller passes `context`,
    # drop equal lines that are more than `context` lines from any change
    # so a diff of two large near-identical configs doesn't serialise tens
    # of thousands of unchanged lines.  Default (context=None) is the full
    # report, unchanged.  The `equal` stat still reflects the full diff; a
    # `collapsed` stat records how many equal lines were omitted.
    if body.context is not None:
        from ...services.diff import fold_context

        groups = fold_context(report.lines, context=body.context)
        visible = [
            line for g in groups if g.kind != "collapsed" for line in g.lines
        ]
        collapsed = sum(len(g.lines) for g in groups if g.kind == "collapsed")
        report = report.model_copy(
            update={"lines": visible, "stats": {**report.stats, "collapsed": collapsed}}
        )

    logger.info(
        "Diff %s vs %s: +%d / -%d (compat=%s, force=%s)",
        body.left,
        body.right,
        report.stats["added"],
        report.stats["removed"],
        report.compatibility.severity,
        body.force,
    )
    return report
