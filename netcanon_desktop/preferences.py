"""
Desktop-only preferences — operator-configurable settings persisted
to ``%APPDATA%\\Netcanon\\preferences.json``.

The web platform configures equivalent values via ``NETCANON_*`` env
vars or ``.env`` files.  Desktop operators have no shell-level config
surface; this model is their equivalent.

When a field is ``None``, ``desktop_settings()`` falls back to the frozen-
mode default.  Operators set values via the Preferences dialog
(``preferences_dialog.py``).

Persistence rules:

* Corruption is non-fatal — ``load()`` swallows JSON / schema errors and
  returns factory defaults so the desktop never refuses to start because
  of a botched preferences file.  The operator can reopen the dialog
  and re-save to repair.
* Path values are serialised as strings (``model_dump(mode="json")``)
  so the JSON file is human-readable / editable.
* The schema is intentionally permissive — every field is Optional —
  so adding a new preference in a later release does not invalidate
  older preferences.json files.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class DesktopPreferences(BaseModel):
    """Operator-configurable desktop preferences.

    Each path field is Optional with a ``None`` default meaning "use the
    desktop-platform default" (the values returned by
    ``netcanon_desktop.settings.desktop_settings()`` for the current
    frozen-vs-dev mode).  The non-Optional fields ``port``,
    ``open_in_editor``, ``open_browser_on_start`` and ``config_limits``
    carry direct factory defaults.

    Attributes:
        configs_dir: Override for the directory storing captured config
            files.  ``None`` → use the platform default
            (``%APPDATA%\\Netcanon\\configs\\`` when frozen).
        definitions_dir: Override for the YAML device-definitions tree.
            ``None`` → use the platform default (next to the EXE when
            frozen, repo root when dev).
        data_dir: Override for the data-root directory holding the
            ``jobs/``, ``schedules/`` and ``devices/`` JSON stores.
            ``None`` → fall back to ``Settings.effective_data_dir``
            which derives from ``configs_dir.parent``.
        port: TCP port the embedded Uvicorn server binds on the
            loopback interface.  Restricted to the unprivileged range
            (1024–65535).  Changes only take effect on the next start.
        open_in_editor: Whether the "Open in editor" UI surface
            (``POST /api/v1/configs/{filename}/open``) is enabled.
            Defaults True for desktop because the server runs locally.
        open_browser_on_start: Reserved for a future feature — open
            the system browser to the embedded server URL on launch
            instead of (or in addition to) the WebView window.  Not
            currently wired; preserved here so the schema is forward-
            compatible.
        config_limits: How much one config may expand to and how long
            one translation may take: the name of one of the sets of
            limits in ``netcanon.migration.limits``.  The desktop twin
            of the web platform's ``NETCANON_CONFIG_LIMITS``, with the
            same default (``standard``).  The dialog offers
            ``standard``, ``large`` and ``unlimited``; ``small`` -- the
            public demo's, and the only one under which the embedded
            server works on one request at a time -- is a value this
            model takes, so that a
            file edited by hand is honoured, and one the dialog shows
            only when it is the stored value.  Takes effect on the
            next start.
        max_disk_jobs: How many backup-job records the embedded server
            keeps on disk, or ``None`` (the default) to keep every one.
            The desktop twin of the web platform's
            ``NETCANON_MAX_DISK_JOBS``: past it, the finished jobs whose
            records changed longest ago are removed when a new job is
            recorded and when the server starts.  Takes effect on the
            next start.
    """

    configs_dir: Path | None = None
    definitions_dir: Path | None = None
    data_dir: Path | None = None
    port: int = Field(default=8765, ge=1024, le=65535)
    open_in_editor: bool = True
    open_browser_on_start: bool = False
    config_limits: Literal["small", "standard", "large", "unlimited"] = "standard"
    max_disk_jobs: int | None = Field(default=None, ge=1, le=2**31 - 1)

    @classmethod
    def load(cls, path: Path) -> DesktopPreferences:
        """Load preferences from a JSON file.

        Returns factory defaults when the file does not exist OR fails
        to parse / validate.  Preferences are non-essential application
        state; the desktop must never fail to start because of
        preferences-file corruption.

        Args:
            path: Absolute path to the JSON preferences file.

        Returns:
            A ``DesktopPreferences`` instance — never raises.
        """
        if not path.exists():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls(**data)
        except Exception:
            # Corrupted or schema-mismatched file — return defaults.
            # Operator will see frozen-mode defaults; they can re-save
            # via the Preferences dialog to repair the file.
            return cls()

    def save(self, path: Path) -> None:
        """Write preferences to a JSON file.

        Creates parent directories as needed.  ``Path`` values are
        serialised as strings via ``model_dump(mode="json")`` so the
        resulting file is straightforward to inspect and hand-edit.

        Args:
            path: Absolute path to write to.  Existing contents are
                replaced wholesale.
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        # mode="json" + default=str ensures Path objects survive the
        # round-trip through json.dumps as plain strings.
        data = self.model_dump(mode="json", exclude_none=False)
        path.write_text(
            json.dumps(data, indent=2, default=str), encoding="utf-8"
        )
