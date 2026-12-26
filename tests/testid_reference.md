# `data-testid` Reference

Every interactive HTML element in the Netcanon templates carries a
`data-testid` attribute.  E2E tests use these attributes exclusively — never
CSS class names or element structure — so UI refactoring does not break tests.

## Navigation (`base.html`)

| `data-testid`      | Element | Notes |
|--------------------|---------|-------|
| `nav`              | `<nav>` | Top navigation bar |
| `nav-brand`        | `<a>`   | "Netcanon" brand link — navigates to `/` |
| `nav-home`         | `<a>`   | Link to `/`; has `class="active"` and `aria-current="page"` on Dashboard |
| `nav-jobs`         | `<a>`   | Link to `/jobs`; active on Jobs page |
| `nav-schedules`    | `<a>`   | Link to `/schedules`; active on Schedules page |
| `nav-configs`      | `<a>`   | Link to `/configs`; active on Configs page |
| `nav-devices`      | `<a>`   | Link to `/devices`; active on Devices page |
| `nav-definitions`  | `<a>`   | Link to `/definitions`; active on Definitions page |
| `nav-api-docs`     | `<a>`   | Link to `/docs` |
| `skip-link`        | `<a>`   | "Skip to main content" link to `#main`; the first element of every page (class `sr-only skip-link`) |
| `kbd-cheatsheet-open-btn` | `<button>` | Right-rail `?` nav button; opens the keyboard-shortcut cheatsheet modal.  Sits before the palette picker and theme toggle |
| `nav-palette` | `<details>` | Right-rail palette-picker disclosure (popover); holds the vendored `<nc-theme-picker compact>`.  Sits between `kbd-cheatsheet-open-btn` and `nav-theme-toggle`; dismissed on outside-click/Escape by `_partials/palette-popover.js` |
| `nav-palette-summary` | `<summary>` | The 🎨 button that opens/closes the palette popover |
| `nav-theme-picker` | `<nc-theme-picker>` | Vendored 10-swatch colour-palette control (`_vendor/theme-picker.js`); picking a swatch calls `NcTheme.set(theme, null)` → sets `<html data-nc-theme>` and persists `localStorage["nc-theme"]`, reapplied on load by the vendored boot |
| `nav-theme-toggle` | `<button>` | Right-aligned sun/moon toggle; calls `NcTheme.set(null, mode)` (vendored `_vendor/theme-picker.js`) to flip `<html data-nc-mode>` between `light`/`dark`, persisted to `localStorage["nc-mode"]` and mirrored one-way into the legacy `localStorage["netcanon.theme.v1"]` for the self-contained `/docs` page.  `aria-label` and `aria-pressed` live-update to reflect the ACTION (next-state), not the current state |
| `toast`            | `<div>` | Fixed-position toast notification; hidden by default.  A message only: `pointer-events:none`, so it never takes a click meant for what it lies over |

### Keyboard shortcut cheatsheet modal (`base.html`)

Global modal rendered on every page that extends `base.html`.  Opened
by the `?` keypress (when no text input is focused) or by clicking
`kbd-cheatsheet-open-btn`.  Hidden by default (CSS `display:none`).

| `data-testid`                              | Element  | Notes |
|--------------------------------------------|----------|-------|
| `kbd-cheatsheet`                           | `<div>`  | Outer modal backdrop; `role="dialog"`.  Click outside the inner box closes |
| `kbd-cheatsheet-title`                     | `<span>` | Header title "Keyboard shortcuts" |
| `kbd-cheatsheet-close`                     | `<button>` | Close button (✕) in the header.  Receives focus when the modal opens |
| `kbd-cheatsheet-body`                      | `<div>`  | Scrollable body containing the shortcut sections |
| `kbd-cheatsheet-section-global`            | `<h3>`   | "Global" section heading; covers `?` and `Esc` |
| `kbd-cheatsheet-section-config-viewer`     | `<h3>`   | "Config viewer (search box)" section; covers `Enter`, `Shift+Enter`, `Esc` |
| `kbd-cheatsheet-section-diff`              | `<h3>`   | "Diff page (focused collapsed marker)" section; covers `Enter`, `Space` |
| `kbd-cheatsheet-section-configs`           | `<h3>`   | "Configs page" section; covers `Esc` (compare-picker close) |

## Dashboard (`index.html`)

### Backup form

| `data-testid`           | Element | Notes |
|-------------------------|---------|-------|
| `backup-form-section`   | `<section>` | Wraps the entire backup form |
| `backup-form`           | `<form>` | The form element itself |
| `device-list`           | `<div>` | Container for all device entry rows |
| `device-entry`          | `<div>` | One device row (cloned when adding devices) |
| `device-profile-select` | `<select>` | "Device Profile" picker — first option is ``— new device —`` for ad-hoc; subsequent options pre-fill the row from a persisted `DeviceProfile`.  Option elements carry `data-type-key`, `data-host`, `data-port`, `data-username` for client-side pre-fill |
| `device-type-select`    | `<select>` | Device type dropdown; options carry `data-needs-enable` |
| `device-host-input`     | `<input>` | Host / IP field |
| `device-port-input`     | `<input type="number">` | SSH port (inside collapsed `<details>`; default 22) |
| `device-username-input` | `<input>` | Username field |
| `device-password-input` | `<input type="password">` | Password field |
| `device-enable-input`   | `<input type="password">` | Enable password; hidden when `data-needs-enable="false"` |
| `remove-device-btn`     | `<button>` | Remove this device row; hidden when only one row exists |
| `add-device-btn`        | `<button>` | Add a new device row |
| `device-profile-name-input` | `<input>` | "Save as device profile" — optional free-text name.  When populated, the backup route creates/updates a persisted `DeviceProfile` alongside running the backup |
| `submit-backup-btn`     | `<button type="submit">` | Start the backup job; disabled while job is in flight |

### Job status / results (now driven by the global Job progress panel)

The inline "banner" on the dashboard was replaced by a global floating
progress panel defined in `base.html` — see the **Job progress panel**
section below.  Legacy `job-id-display` / `job-status-display` testids
are still exposed on the panel for backward compatibility with existing
E2E tests and helpers.

| `data-testid`          | Element | Notes |
|------------------------|---------|-------|
| `job-id-display`       | `<strong>` | First 8 chars of job UUID + "…" in the panel header |
| `job-status-display`   | `<span>` | Aggregated job status: `pending` / `running` / `completed` / `partial` / `failed`; hidden visually but readable for tests |

### Recent jobs table

| `data-testid`         | Element | Notes |
|-----------------------|---------|-------|
| `recent-jobs-section` | `<section>` | Wraps table + heading |
| `jobs-table`          | `<table>` | Always in DOM; `display:none` until first job exists |
| `job-row`             | `<tr>` | One row per job; also has `data-job-id` |
| `job-id-text`         | `<td>` | First 8 chars of job UUID + "…" (plain text, no link) |
| `job-status`          | `<span>` | Badge showing job status |
| `job-success-count`   | `<td>` | `success / total` |
| `job-created`         | `<td>` | Creation time (localised by JS); also has `data-utc` |
| `no-jobs-msg`         | `<p>` | Shown when no jobs exist; hidden by JS when first row injected |

## Configs page (`configs.html`)

| `data-testid`              | Element | Notes |
|----------------------------|---------|-------|
| `configs-table`            | `<table>` | Visible when configs exist |
| `config-row`               | `<tr>` | One row per config; also has `data-filename` |
| `config-filename`          | `<td>` | Filename (plain text) |
| `config-translated-badge`  | `<span>` | Inside `config-filename`, only for a translation's output saved from the Migrate page (`translated_from` set); its title names the source adapter |
| `config-device-type`       | `<td>` | Device type |
| `config-host`              | `<td>` | Source device host |
| `config-timestamp`         | `<td>` | Capture time (localised by JS); also has `data-utc` |
| `config-size`              | `<td>` | Human-readable file size |
| `config-view-link`         | `<button>` | Opens config content in the shared modal viewer via `viewConfig()` |
| `config-download-btn`      | `<button>` | Triggers browser file download via `downloadConfig()` (WebView-safe blob approach) |
| `config-open-btn`          | `<button>` | Opens file in OS default editor via `POST …/open`; **only rendered when `open_in_editor=True`** (desktop app) |
| `config-delete-btn`        | `<button>` | Shows inline confirm — does NOT call `confirm()` |
| `config-delete-confirm-btn`| `<button>` | "Yes" — confirms deletion |
| `config-delete-cancel-btn` | `<button>` | "No" — cancels and restores Delete button |
| `no-configs-msg`           | `<p>` | Shown when no configs exist |
| `config-compare-btn`       | `<button>` | Opens the compare target-picker for that row; carries `data-filename`, `data-type-key`, `data-ext` |

### Clean up old configs (panel on `/configs`, `POST /api/v1/configs/prune`)

Rendered only when configs exist.  Preview is a dry run; Delete posts the
rule last previewed, and any change to the rule after a preview hides it.

| `data-testid`                 | Element | Notes |
|-------------------------------|---------|-------|
| `prune-panel`                 | `<details>` | Collapsed by default |
| `prune-toggle`                | `<summary>` | "Clean up old configs" |
| `prune-keep-newest`           | `<input type=number>` | `keep_newest`: keep this many of each device's newest |
| `prune-keep-days`             | `<input type=number>` | `keep_days`: keep every config from the last this-many days |
| `prune-device-type`           | `<select>` | `device_type`; blank = every device type |
| `prune-device-type-any`       | `<option>` | "Every device type" (value blank) |
| `prune-device-type-option`    | `<option>` | One per device type on the page |
| `prune-host`                  | `<select>` | `host`; blank = every host |
| `prune-host-any`              | `<option>` | "Every host" (value blank) |
| `prune-host-option`           | `<option>` | One per host on the page |
| `prune-preview-btn`           | `<button>` | Posts the rule with `dry_run: true` |
| `prune-result`                | `<div>` | Hidden until a preview or a delete answers |
| `prune-summary`               | `<p>` | What the rule keeps and selects, or what was deleted |
| `prune-selected-list`         | `<ul>` | The selected filenames (after a delete: those that could not be deleted) |
| `prune-selected-item`         | `<li>` | One filename |
| `prune-delete-btn`            | `<button>` | "Delete N configs"; shown only after a preview that selected something |

### Compare target picker (modal on `/configs`)

Lightweight picker opened by `config-compare-btn`.  By default lists only
configs with matching `type_key` + `file_extension` (the compat anchors);
the "Show cross-vendor" toggle reveals the rest, dimmed.  Picking an
option navigates to `/configs/{source}/vs/{target}` (adding `?force=true`
for cross-vendor picks).

| `data-testid`                        | Element    | Notes |
|--------------------------------------|------------|-------|
| `compare-picker`                     | `<div>`    | Outer modal, `role="dialog"`, `aria-modal="true"` |
| `compare-picker-title`               | `<span>`   | "Compare {filename} with…" |
| `compare-picker-body`                | `<div>`    | Scrollable list of options |
| `compare-picker-show-all`            | `<input type="checkbox">` | Reveals cross-vendor options |
| `compare-picker-close`               | `<button>` | × — closes the modal |
| `compare-picker-empty`               | `<p>`      | Shown when no compatible options exist and cross-vendor is hidden |
| `compare-option`                     | `<a>`      | Compatible option (same `type_key` + ext); carries `data-filename` |
| `compare-option-cross-vendor`        | `<a>`      | Dimmed cross-vendor option; href includes `?force=true` |

### Diff page (`/configs/{left}/vs/{right}`)

Deep-linkable textual line-diff view.  The compatibility banner encodes
its severity via `data-severity="ok"|"warn"|"block"`.  Diff lines carry
`data-kind="equal"|"add"|"remove"` and `data-left-no` / `data-right-no`.

**Directional paradigm.** The URL's `left` is labelled "from" (the
starting point); `right` is "to" (the destination).  `+N` / `-M` in the
stats strip mean "added / removed going from the left file to the right
file".  The labels are temporally neutral — you might be comparing two
old configs, or yesterday's vs today's; the diff's direction holds either
way.  The "Reverse direction" button swaps the two.

| `data-testid`                     | Element    | Notes |
|-----------------------------------|------------|-------|
| `diff-back-link`                  | `<a>`      | ← Configs |
| `diff-from-label`                 | `<span>`   | "FROM" badge next to the left chip |
| `diff-left-filename`              | `<span>`   | Left file chip (monospace) — the "from" file |
| `diff-to-label`                   | `<span>`   | "TO" badge next to the right chip |
| `diff-right-filename`             | `<span>`   | Right file chip (monospace) — the "to" file |
| `diff-reverse-btn`                | `<a>`      | ⇋ Reverse direction — swaps FROM/TO by navigating to the URL with the two filenames swapped |
| `diff-compatibility-banner`       | `<div>`    | Carries `data-severity`; text + reasons |
| `diff-force-override-btn`         | `<a>`      | "Compare anyway" — only rendered for block + force=false |
| `diff-stats-added`                | `<span>`   | "+N" |
| `diff-stats-removed`              | `<span>`   | "−M" |
| `diff-stats-equal`                | `<span>`   | "N equal" |
| `diff-body`                       | `<div>`    | Dark container for the diff; carries `data-file-extension` for the syntax highlighter |
| `diff-line`                       | `<div>`    | One per diff line; carries `data-kind`, `data-left-no`, `data-right-no` |
| `diff-line-number-left`           | `<span>`   | Left-side line number (empty for `add`) |
| `diff-line-number-right`          | `<span>`   | Right-side line number (empty for `remove`) |
| `diff-line-marker`                | `<span>`   | `+`, `−`, or space |
| `diff-line-text`                  | `<span>`   | Line body; post-render, gets `.tok-*` syntax spans via `_cvRenderHighlighted` |
| `diff-line-collapsed`             | `<button>` | Expandable marker for a folded run of equal context; carries `data-count` (hidden line count) and `aria-expanded="false"`. Click / Enter / Space swaps in the hidden lines and removes the marker |
| `diff-collapsed-template`         | `<template>` | Immediate sibling of each `diff-line-collapsed` holding the hidden diff-line rows; content is inert until the marker is clicked |

## Job progress panel (`base.html` — global, persistent)

Floating bottom-right widget rendered on every page.  Receives job updates
via `startJobProgress(jobId)` and survives full page reloads — the active
job ID is stored in `localStorage["netcanon.activeJob"]`.  The panel
dispatches `CustomEvent`s on `document` that page-level code can listen for:

| Event                          | Detail              | When |
|--------------------------------|---------------------|------|
| `netcanon:job-started`        | `{ jobId }`         | `startJobProgress()` called |
| `netcanon:job-progress`       | `{ job }`           | Each poll tick |
| `netcanon:job-complete`       | `{ job }`           | Job reached terminal state |
| `netcanon:job-dismissed`      | `{ jobId }`         | User clicked dismiss OR manual clear |

### Per-device status SOP (values of `data-status` on a device row)

| value     | meaning                                            | icon  |
|-----------|----------------------------------------------------|-------|
| `queued`  | in the job but collector not yet called             | ○     |
| `running` | collector actively working on this device          | ⟳     |
| `success` | config saved to disk (terminal)                    | ✓     |
| `failed`  | error caught (terminal)                            | ✗     |

### Testids

| `data-testid`                    | Element    | Notes |
|----------------------------------|------------|-------|
| `job-progress-panel`             | `<div>`    | Outer panel; `aria-live="polite"`, `role="region"`. Also carries `data-job-status` attr for tests |
| `job-progress-header`            | `<div>`    | Clickable; toggles `job-progress-body` |
| `job-progress-summary`           | `<span>`   | "N/M complete — running: X — queued: Y" or final counts |
| `job-progress-toggle`            | `<span>`   | Chevron; gains `.open` when expanded |
| `job-progress-body`              | `<div>`    | Scrollable container for per-device rows |
| `job-progress-device-row`        | `<div>`    | One per device; carries `data-host`, `data-status` |
| `job-progress-device-status`     | `<span>`   | Status icon span with `.jp-icon-<status>` class |
| `job-progress-device-host`       | `<span>`   | "{device_type} {host}" label |
| `job-progress-device-duration`   | `<span>`   | "N.Ns" once device reaches terminal state |
| `job-progress-device-error`      | `<div>`    | Only rendered when `data-status="failed"`; truncated error with `title` |
| `job-progress-footer`            | `<div>`    | Appears only after job reaches terminal state |
| `job-progress-view-link`         | `<a>`      | Deep link to `/jobs?job=<full-job-id>#<full-job-id>`: the query picks the page that holds the job, the fragment opens its card |
| `job-progress-dismiss`           | `<button>` | Hides panel AND clears the localStorage key |

## Config viewer modal (`base.html` — global)

Injected at the bottom of every page and opened by `viewConfig(filename)` (called
by every `config-view-link`, `job-config-view-link`, or `device-config-view-link`
button).  Carries in-modal search + syntax highlighting.

| `data-testid`                     | Element    | Notes |
|-----------------------------------|------------|-------|
| `config-viewer`                   | `<div>`    | Outer modal container; `display:none` when closed. `role="dialog"`, `aria-modal="true"` |
| `config-viewer-title`             | `<span>`   | Filename of the config currently displayed |
| `config-viewer-content`           | `<pre>`    | Rendered config with `.tok-*` syntax-highlight spans and `<mark>` search highlights |
| `config-viewer-search`            | `<input>`  | Incremental search input; Enter = next match, Shift+Enter = prev, Escape = clear / close |
| `config-viewer-search-count`      | `<span>`   | Live match counter: empty / "N / M" / "No matches" (aria-live="polite") |
| `config-viewer-search-prev`       | `<button>` | Jump to previous match (wraps); disabled when no matches |
| `config-viewer-search-next`       | `<button>` | Jump to next match (wraps); disabled when no matches |
| `config-viewer-close`             | `<button>` | `×` — closes the modal |

Syntax-highlight CSS classes applied by the tokenizer (not `data-testid`s but
useful for E2E assertions):

| Class          | Meaning |
|----------------|---------|
| `tok-comment`  | `!` / `#` comment lines (cfg) or `<!-- … -->` blocks (xml) |
| `tok-keyword`  | Vendor-agnostic keywords: `interface`, `hostname`, `ip`, `set`, `config`, … |
| `tok-string`   | Double-quoted strings |
| `tok-ip`       | IPv4 address (optionally with CIDR suffix) |
| `tok-number`   | Bare numeric token (non-IP) |
| `tok-tag`      | XML tag name (`<foo`, `</foo`) |
| `tok-attr`     | XML attribute name |

## Definitions page (`definitions.html`)

The page exposes four sections — one `section-*` testid per container.

### Section 1 — Backup-side device definitions

| `data-testid`          | Element | Notes |
|------------------------|---------|-------|
| `section-device-definitions`       | `<section>` | Wraps backup-side definitions section |
| `section-device-definitions-count` | `<span>` | Count badge in the section header |
| `def-reload-btn`       | `<button>` | POSTs to `/api/v1/definitions/reload`; reloads page on success |
| `definitions-table`    | `<table>` | Visible when definitions are loaded |
| `definition-row`       | `<tr>` | One row per definition; also has `data-type-key` |
| `def-type-key`         | `<td>` | Type key cell |
| `def-vendor`           | `<td>` | Vendor name |
| `def-os`               | `<td>` | OS name |
| `def-strategy`         | `<td>` | Human-readable collection method (e.g. "SSH (Netmiko)") + optional device-type sub-line |
| `def-ext`              | `<td>` | File extension |
| `def-priority`         | `<td>` | Priority value |
| `def-notes`            | `<td>` | Notes truncated at 120 chars; full text in `title` tooltip |
| `no-definitions-msg`   | `<p>` | Shown when no definitions are loaded |

### Section 2 — Version / model overlays

| `data-testid`          | Element | Notes |
|------------------------|---------|-------|
| `section-overlays`        | `<section>` | Wraps the overlays section (always rendered; shows empty-state copy when zero overlays loaded) |
| `section-overlays-count`  | `<span>` | Count badge in the section header (renders `0` when no overlays loaded) |
| `no-overlays-msg`         | `<p>` | Empty-state message; shown in place of `overlays-table` when zero overlays loaded |
| `overlays-table`          | `<table>` | Table of all loaded overlays; only present when ≥1 overlay loaded |
| `overlay-row`             | `<tr>` | One row per overlay; also has `data-type-key`, `data-os-version`, `data-model` |
| `overlay-os-version`      | `<td>` | OS version pin (or em-dash if absent) |
| `overlay-model`           | `<td>` | Model pin (or em-dash if absent) |

### Section 3 — Migration target profiles

| `data-testid`          | Element | Notes |
|------------------------|---------|-------|
| `section-target-profiles`       | `<section>` | Wraps the target-profiles browsing section |
| `section-target-profiles-count` | `<span>` | Total profile count badge |
| `defs-profile-filter`           | `<input type="search">` | Live client-side filter over vendor + model + display name |
| `defs-profile-filter-count`     | `<span>` | "N matches" live count while filter is active (empty when blank) |
| `profile-vendor-group`          | `<details>` | Outer collapsible per vendor; `data-vendor` carries the vendor key |
| `profile-vendor-name`           | `<span>` | Vendor label inside the group summary |
| `target-profile-row`            | `<details>` | One collapsible per model; carries `data-vendor`, `data-model`, `data-haystack` (pre-lowercased for filter match) |
| `profile-display-name`          | `<span>` | Human-readable model label inside the profile summary |
| `profile-module-count`          | `<span>` | "N module variant(s)" hint in the summary (absent when profile has no modules) |
| `profile-deployment-state`      | `<dd>`   | Which single deployment state the profile's port ids describe (e.g. "standalone (VSF disabled)").  Absent when the profile declares none |
| `profile-evidence`              | `<dd>`   | Evidence grade for the port names; `data-evidence` is `capture` / `vendor-doc` / `inferred` (followed by `evidence_ref` when set) or `ungraded`.  Absent only for a profile that lists no ports.  The grade is also in the row's `data-haystack`, so the filter box finds `inferred` |
| `profile-caveat`                | `<dd>`   | Operator-visible caveat text.  Absent when the profile has none |
| `profile-base-ports-heading`    | `<div>` | Sub-heading for the chassis-fixed port chip list |
| `profile-base-ports`            | `<div>` | Port-chip container for the base ports |
| `profile-modules-heading`       | `<div>` | Sub-heading for the modules section (absent when profile has no modules) |
| `profile-module`                | `<div>` | One module card; `data-sku` carries the module SKU |
| `profile-module-sku`            | `<span>` | SKU label inside the module card |
| `profile-module-ports`          | `<div>` | Port-chip container for this module's uplinks |
| `no-target-profiles-msg`        | `<p>` | Empty-state message when no profiles are loaded |

### Section 4 — Migration vendors + codec capabilities

| `data-testid`          | Element | Notes |
|------------------------|---------|-------|
| `section-vendors`       | `<section>` | Wraps the vendors section |
| `section-vendors-count` | `<span>` | Vendor count badge |
| `vendor-row`            | `<details>` | One collapsible per vendor; `data-vendor-id` carries the vendor ID |
| `vendor-display-name`   | `<span>` | Human-readable vendor name in the summary |
| `vendor-id`             | `<code>` | Stable vendor ID (e.g. `cisco_iosxe`) |
| `vendor-codecs-table`   | `<table>` | Nested table of codecs registered under this vendor |
| `vendor-codec-row`      | `<tr>` | One codec row; `data-codec-name` carries the codec name |
| `codec-name`            | `<code>` | Codec identifier (matches `CodecBase.name`) |
| `codec-direction`       | `<span class="defs-pill">` | Pill: `parse_only` / `render_only` / `bidirectional` |
| `codec-certainty`       | `<span class="defs-pill defs-pill-<tier>">` | Pill: `certified` / `best_effort` / `experimental` |
| `codec-caps-counts`     | `<td>` | Capability-matrix counts cell wrapping the three chips below |
| `codec-caps-chip-supported`   | `<button>` | Clickable count chip `✓ N` for supported xpaths.  Click expands a detail row showing the full path list.  `disabled` when `N == 0` |
| `codec-caps-chip-lossy`       | `<button>` | Clickable count chip `⚠ N` for lossy xpaths.  Click expands a detail row showing each path + reason + severity (`warn` / `error`) |
| `codec-caps-chip-unsupported` | `<button>` | Clickable count chip `✗ N` for unsupported xpaths.  Click expands a detail row showing each path + reason |
| `codec-caps-detail-row`       | `<tr>` | Dynamically-inserted row that drops in beneath a `vendor-codec-row` when a chip is clicked.  `data-codec-name` matches the parent codec; `data-bucket` is `supported` / `lossy` / `unsupported` |
| `codec-caps-detail-list-supported`  | `<ul>` | Inside the detail row when bucket=supported.  Two-column grid: path, blank reason cell |
| `codec-caps-detail-list-lossy`      | `<ul>` | Inside the detail row when bucket=lossy.  Two-column grid: path, severity-tagged reason |
| `codec-caps-detail-list-unsupported`| `<ul>` | Inside the detail row when bucket=unsupported.  Two-column grid: path, severity-tagged reason |

## Jobs page (`jobs.html`)

| `data-testid`             | Element | Notes |
|---------------------------|---------|-------|
| `jobs-refresh-btn`        | `<button>` | Reloads the page (`window.location.reload()`); the list does not update by itself |
| `no-jobs-msg`             | `<p>`   | Shown when no jobs exist |
| `jobs-older-on-disk`      | `<p>`   | How many more job records are kept on disk than the page lists (the page lists the jobs held in memory); only when there are more |
| `jobs-browse-recorded-link` | `<a>` | Inside `jobs-older-on-disk`: `/jobs?recorded=1`, every job recorded on disk |
| `jobs-recorded-note`      | `<p>`   | Shown on `/jobs?recorded=1`: the page lists every job recorded on disk, the most recently written first |
| `jobs-in-memory-link`     | `<a>`   | Inside `jobs-recorded-note`: back to `/jobs`, the jobs held in memory |
| `jobs-pager-top` / `jobs-pager-bottom` | `<nav>` | The pager above and below the cards; only when there is more than one page (50 jobs a page) |
| `jobs-page-status-top` / `-bottom` | `<span>` | "Jobs 51–100 of 230 · page 2 of 5" |
| `jobs-page-newer-top` / `-bottom` | `<a>` | `/jobs?page=<n-1>`; absent on the first page |
| `jobs-page-older-top` / `-bottom` | `<a>` | `/jobs?page=<n+1>`; absent on the last page |
| `job-card`                | `<div>` | One collapsible card per job; also has `data-job-id` and `id="job-{full-id}"` for anchor linking |
| `job-card-header`         | `<div>` | Disclosure header row (`role="button"`, focusable, `aria-expanded`); click or Enter/Space calls `toggleJob()` to expand/collapse body |
| `job-id-text`             | `<span>`| First 8 chars of job UUID + "…" |
| `job-status`              | `<span>`| Status badge (`pending`, `running`, `completed`, `partial`, `failed`) |
| `job-success-count`       | `<span>`| `success / total` with ✓ (all-success), ⚠ (partial) or ✗ (all-fail) indicator |
| `job-created`             | `<span>`| Creation timestamp (localised by JS); also has `data-utc` |
| `job-duration`            | `<span>`| Total job duration in seconds; absent until job completes |
| `job-trigger`             | `<span>`| Schedule name (with calendar icon) or "Manual" for ad-hoc runs |
| `job-card-body`           | `<div>` | Expanded body; hidden by default |
| `job-result-row`          | `<tr>`  | One row per device result |
| `job-result-type`         | `<td>`  | Device type key |
| `job-result-host`         | `<td>`  | Device host / IP |
| `job-result-status`       | `<span>`| Per-device status badge |
| `job-result-file`         | `<td>`  | Config file cell — contains view/download/(open) links on success, or error message on failure |
| `job-config-view-link`    | `<a>`   | Navigates to `/configs#{filename}` — lands on Configs page, highlights the row, and auto-opens the viewer modal |
| `job-config-download-btn` | `<button>` | Triggers browser file download via `downloadConfig()` (WebView-safe blob approach) |
| `job-config-open-btn`     | `<button>` | Opens file in OS default editor; **only rendered when `open_in_editor=True`** (desktop app) |
| `job-result-error`        | `<span>`| Error text (≤100 chars, full text in `title` tooltip); shown when no config file exists |
| `job-result-duration`     | `<td>`  | Per-device duration in seconds |

## Error page (`error.html`)

| `data-testid`       | Element | Notes |
|---------------------|---------|-------|
| `error-page`        | `<div>` | Container of the error page |
| `error-status-code` | `<div>` | The HTTP status code |
| `error-home-link`   | `<a>`   | "Back to Dashboard" link to `/` |

## Schedules page (`schedules.html`)

### New schedule form

| `data-testid`                  | Element | Notes |
|-------------------------------|---------|-------|
| `new-schedule-section`         | `<section>` | Wraps the new schedule form |
| `schedule-form`                | `<form>` | The form element |
| `sched-name-input`             | `<input>` | Schedule name |
| `sched-interval-select`        | `<select>` | Preset interval: 1h / 6h / 12h / 24h (default) / 7d / Custom |
| `sched-custom-interval-input`  | `<input type="number">` | Custom interval in minutes; shown only when "Custom…" is selected |
| `sched-keep-newest-input`      | `<input type="number">` | Retention: keep this many of each device's newest configs that this schedule saved.  Empty with `sched-keep-days-input` empty: no rule, every config is kept.  Bounds are `MAX_KEEP_NEWEST` in `netcanon/models/prune.py` |
| `sched-keep-days-input`        | `<input type="number">` | Retention: keep every config this schedule saved in the last this-many days.  Bounds are `MAX_KEEP_DAYS` in `netcanon/models/prune.py` |
| `sched-submit-btn`             | `<button type="submit">` | Create schedule; disabled while request is in flight |

> **Inline-device-list subsection removed** — the `sched-device-*`
> rows (`sched-device-list`, `sched-device-entry`,
> `sched-device-{type,host,username,password,enable,port}-input`,
> `sched-remove-device-btn`, `sched-add-device-btn`) documented an
> earlier schedule-form shape that included an inline device-entry
> list.  The current schedule form picks devices via the target
> grids documented under "Target pickers" below, not an inline list.
> Removed 2026-05-21 (docs-audit Stage 2 Commit 16).

### Target pickers (device-type × specific-profile)

Flanking the inline device list, the schedule form exposes two
checkbox grids that let the operator back up "all profiles of
these types" OR "these specific profiles" (or both — inclusive
union).  Empty-state messages render when no device profiles
exist yet.

| `data-testid`                  | Element | Notes |
|-------------------------------|---------|-------|
| `sched-type-keys-section`      | `<div>` | Wraps the type-key checkbox grid — one checkbox per loaded device definition |
| `sched-type-key-checkbox`      | `<input type="checkbox">` | One per `type_key`; `value` carries the definition key; checked types get every matching `DeviceProfile` in the resulting schedule |
| `sched-devices-section`        | `<div>` | Wraps the specific-profile checkbox grid — one checkbox per persisted `DeviceProfile` |
| `sched-device-checkbox`        | `<input type="checkbox">` | One per saved profile; `value` carries the profile UUID; checked profiles get included in the schedule regardless of `type_key` selection |
| `no-profiles-for-sched-msg`    | `<p>` | Empty-state — shown inside `sched-devices-section` when no `DeviceProfile` records exist yet.  Links to `/devices` for the user to add one |

### Existing schedules table

| `data-testid`                  | Element | Notes |
|-------------------------------|---------|-------|
| `schedules-section`            | `<section>` | Wraps the schedules table |
| `no-schedules-msg`             | `<p>`   | Shown when no schedules exist |
| `schedules-table`              | `<table>` | Schedules table |
| `schedule-row`                 | `<tr>`  | One row per schedule; also has `data-schedule-id` |
| `schedule-name`                | `<td>`  | Schedule name (bold) with short UUID below |
| `schedule-interval`            | `<td>`  | Human-readable interval (e.g. "Every 24 hours") |
| `schedule-retention`           | `<span>` | What the schedule keeps of its own configs: `5 newest a device`, `the last 30 days`, the two joined by `, and `, or `every config` (no rule) |
| `schedule-retention-edit-btn` | `<button>` | "Edit" beside the rule; opens the inline editor, filled from its `data-keep-newest` / `data-keep-days` |
| `schedule-retention-editor`   | `<span>` | The inline editor; hidden until Edit is pressed |
| `schedule-retention-newest-input` | `<input type=number>` | `keep_newest`; empty = not part of the rule |
| `schedule-retention-days-input` | `<input type=number>` | `keep_days`; empty = not part of the rule |
| `schedule-retention-save-btn` | `<button>` | `PUT /api/v1/schedules/{id}/retention`; both fields empty sends `null` (keep every config); reloads page |
| `schedule-retention-cancel-btn` | `<button>` | Closes the editor and restores Edit |
| `schedule-toggle-btn`          | `<button>` | Styled badge; click to toggle enabled/disabled; reloads page |
| `schedule-next-run`            | `<td>`  | Next scheduled run (localised by JS); also has `data-utc` |
| `schedule-last-run`            | `<td>`  | Last run timestamp (localised by JS); "Never" when never run; also has `data-utc` |
| `schedule-last-job`            | `<td>`  | Link to last job card (`/jobs?job={full-id}#{full-id}`, shows first 8 chars); "—" if none |
| `schedule-delete-btn`          | `<button>` | Shows inline confirm — does NOT call `confirm()` |
| `schedule-delete-confirm-btn`  | `<button>` | "Yes" — confirms deletion |
| `schedule-delete-cancel-btn`   | `<button>` | "No" — cancels and restores Delete button |

## Devices page (`devices.html`)

### New device profile form

| `data-testid`              | Element | Notes |
|----------------------------|---------|-------|
| `new-device-section`       | `<section>` | Wraps the new profile form |
| `device-form`              | `<form>` | The form element |
| `device-name-input`        | `<input>` | Profile name |
| `device-type-select`       | `<select>` | Device type dropdown; options carry `data-needs-enable` |
| `device-host-input`        | `<input>` | Host / IP field |
| `device-username-input`    | `<input>` | Username field |
| `device-password-input`    | `<input type="password">` | Password field |
| `device-enable-input`      | `<input type="password">` | Enable password; hidden when `data-needs-enable="false"` |
| `device-notes-input`       | `<input>` | Optional notes |
| `device-port-input`        | `<input type="number">` | SSH port (inside collapsed `<details>`; default 22) |
| `device-os-version-input`  | `<input>` | Optional OS-version pin (e.g. ``17.12``).  Layered-definitions overlay selector — when set, the backup pipeline's `DefinitionLoader.resolve()` picks a matching overlay YAML instead of the family base.  Inside a collapsed `<details>` labelled "Pin" |
| `device-model-input`       | `<input>` | Optional hardware-model pin (e.g. ``C9300-48P``).  Same overlay-selection semantics as ``device-os-version-input`` — rarely needed since backup CLI behaviour almost never varies by model |
| `device-submit-btn`        | `<button type="submit">` | Create device profile |

### Existing device profile cards

| `data-testid`                  | Element | Notes |
|-------------------------------|---------|-------|
| `devices-section`              | `<section>` | Wraps all device cards |
| `no-devices-msg`               | `<p>` | Shown when no profiles exist |
| `device-card`                  | `<div>` | One collapsible card per profile; also has `data-device-id` and `data-profile` (JSON) |
| `device-card-header`           | `<div>` | Disclosure header (`role="button"`, focusable, `aria-expanded`); click or Enter/Space calls `toggleDevice()` to show/hide config history |
| `device-name`                  | `<strong>` | Profile name |
| `device-type`                  | `<span>` | Type key badge |
| `device-host`                  | `<span>` | Host / IP |
| `device-run-btn`               | `<button>` | Triggers an immediate backup for this profile |
| `device-edit-btn`              | `<button>` | Shows/hides the inline edit panel |
| `device-delete-btn`            | `<button>` | Shows inline confirm — does NOT call `confirm()` |
| `device-confirm-<id>`          | `<span>` | Inline confirm container revealed by `device-delete-btn`; `<id>` is the device profile UUID. Wraps the Yes/No buttons below |
| `device-delete-confirm-btn`    | `<button>` | "Yes" — confirms deletion |
| `device-delete-cancel-btn`     | `<button>` | "No" — cancels and restores Delete button |
| `device-card-body`             | `<div>` | Config history table; hidden by default |
| `device-config-row`            | `<tr>` | One row per config backup |
| `device-config-file`           | `<td>` | Config filename (monospace) |
| `device-config-timestamp`      | `<td>` | Capture time (localised by JS); also has `data-utc` |
| `device-config-size`           | `<td>` | Human-readable file size |
| `device-config-view-link`      | `<button>` | Opens config content in the shared modal viewer via `viewConfig()` |
| `device-config-download-btn`   | `<button>` | Triggers browser file download via `downloadConfig()` (WebView-safe blob approach) |

### Inline edit panel

| `data-testid`                  | Element | Notes |
|-------------------------------|---------|-------|
| `device-edit-panel`            | `<div>` | Inline edit form; hidden by default; also has `data-device-id` |
| `device-edit-form`             | `<form>` | Edit form element |
| `device-edit-name-input`       | `<input>` | Profile name |
| `device-edit-type-select`      | `<select>` | Device type dropdown |
| `device-edit-host-input`       | `<input>` | Host / IP |
| `device-edit-username-input`   | `<input>` | Username |
| `device-edit-password-input`   | `<input type="password">` | New password; leave blank to keep existing |
| `device-edit-enable-input`     | `<input type="password">` | New enable password; leave blank to keep existing |
| `device-edit-notes-input`      | `<input>` | Notes |
| `device-edit-port-input`       | `<input type="number">` | SSH port (inside collapsed `<details>`) |
| `device-edit-os-version-input` | `<input>` | Edit the OS-version pin.  Inside a collapsed `<details>` labelled "Pin"; the `<details>` is auto-opened when the profile already has a pin set.  Blank = "keep existing" (same pattern as ``enable_password`` / ``notes``) |
| `device-edit-model-input`      | `<input>` | Edit the model pin |
| `device-edit-detected-facts`   | `<div>` | Read-only panel shown only when ``profile.detected_facts`` is non-null.  Populated by a server-side probe on a previous backup (P1C3 wiring); operators cross-reference against their pinned OS-version / model above.  Contents are per-fact child spans; not editable |
| `device-edit-detected-fact-<key>` | `<div>` | One per-fact display row inside ``device-edit-detected-facts``.  ``<key>`` is the fact key with underscores converted to hyphens (e.g. ``device-edit-detected-fact-os-version``, ``device-edit-detected-fact-firmware-build``, ``device-edit-detected-fact-probe-timestamp``) |
| `device-edit-save-btn`         | `<button type="submit">` | Save changes |
| `device-edit-cancel-btn`       | `<button type="button">` | Cancel and close edit panel |

## Playwright Selector Patterns

```python
# Single element by testid
page.locator('[data-testid="backup-form"]')

# Row with a specific attribute value
page.locator('[data-testid="definition-row"][data-type-key="Cisco"]')

# First device entry's host input
page.locator('[data-testid="device-entry"]').first.locator('[data-testid="device-host-input"]')

# All definition rows
page.locator('[data-testid="definition-row"]').all()

# Inline delete confirm flow
page.locator('[data-testid="config-delete-btn"]').first.click()
page.locator('[data-testid="config-delete-confirm-btn"]').click()
```

## Migrate page (`/migrate`)

Translator workbench.  Pick a source and target adapter, paste or pick a
config, submit to `POST /api/v1/migration/plan`, review the validation
banner + rendered output in-place.  Reuses the config viewer's syntax-
highlight palette (via `_cvRenderHighlighted` from `base.html`) and the
diff page's banner severity palette (`diff-banner-*` / `mig-banner-*`).

### Shipped testids (Phase 2, part 1 — form + results)

| `data-testid`                         | Element    | Notes |
|---------------------------------------|------------|-------|
| `nav-migrate`                         | `<a>`      | Top-nav link, `active` when on `/migrate` |
| `migrate-form`                        | `<form>`   | Outer form; submit triggers `POST /plan` |
| `migrate-source-select`               | `<select>` | Source adapter; populated from `GET /adapters` |
| `migrate-target-select`               | `<select>` | Target adapter |
| `migrate-adapter-info`                | `<div>`    | Info strip: device-class chips + supported/lossy/unsupported counts for both adapters |
| `migrate-class-hint`                  | `<div>`    | Warning row rendered ONLY when source + target classes are disjoint (the class-guard would block) |
| `migrate-input-mode`                  | `<div>`    | Radio-group container |
| `migrate-input-mode-raw`              | `<input type="radio">` | Radio: paste raw text |
| `migrate-input-mode-filename`         | `<input type="radio">` | Radio: pick a stored config |
| `migrate-raw-wrap`                    | `<div>`    | Wrapper around the textarea; hidden when filename mode is active |
| `migrate-raw-input`                   | `<textarea>` | Config text input |
| `migrate-filename-wrap`               | `<div>`    | Wrapper around the stored-config dropdown |
| `migrate-filename-select`             | `<select>` | Options are existing ConfigRecord filenames |
| `migrate-force-checkbox`              | `<input type="checkbox">` | `force=true` skips the class guard |
| `migrate-submit-btn`                  | `<button type="submit">` | Runs the pipeline |
| `migrate-format-hint`                 | `<div>`    | Banner explaining what `parse()` expects for the picked source adapter; carries `data-input-format` attribute |
| `migrate-load-sample-btn`             | `<button>` | Populates the textarea with a known-good sample for the source adapter |
| `migrate-filename-compat-warn`        | `<div>`    | Visible only when the picked stored config's extension is unlikely to parse under the source adapter's `input_format` |
| `migrate-path-entry`                  | `<div>`    | One row inside any `migrate-paths-*` bucket; duplicate paths coalesce into a single entry with an `×N` count chip |
| `migrate-result`                      | `<div>`    | Hidden container for everything below; revealed after first result |
| `migrate-earlier-result`              | `<div role="status">` | Not interactive.  Shown when a request failed and an earlier result is still on the page: it says the result below is not the failed request's.  Until a request succeeds the copy, download and save buttons are disabled, and `migrate-rename-open-btn` too when it was a new translation that failed (after a failed Apply the rename window stays usable) |
| `migrate-status-summary`              | `<div>`    | "Job {id}… — status: completed/partial/failed" |
| `migrate-compatibility-banner`        | `<div>`    | Severity-coloured banner mirroring `ValidationReport.severity`.  When the job has an `error` it is red and holds the error, whole — including a refusal for size or time, which begins `refused:` and is NOT followed by the "Did you mean" offer (that is for an error that begins `parse failed`) |
| `migrate-parse-failure-detect-suggest` | `<button>` | Appended to the compatibility banner in two cases: (1) `/plan` returned `parse failed`, OR (2) `/plan` returned `completed` but validation report is fully empty (zero supported + lossy + unsupported paths — Round-4.2 defense-in-depth for permissive parsers that silently accept wrong-vendor input).  In both cases the helper calls `/detect` and only renders the button if a top candidate is found whose codec differs from the source the operator just submitted.  Carries `data-suggested-codec` with the auto-detected codec name.  Click swaps the source dropdown to the suggestion AND (if the operator's original target matched their original source — round-trip translation intent) also swaps the target to the suggestion, then re-submits the form (one-click recovery).  Cross-vendor intent (target ≠ original source) is preserved — only source is swapped.  Silent absence when detect returns empty / errors / matches the already-picked codec. |
| `migrate-tier3-banner`                | `<div>`    | Notification banner — visible iff `MigrationJob.dropped_tier3_sections` is non-empty.  Surfaces source-side stanza headers the parser deliberately drops (ACLs, NAT, QoS, route-maps, IPsec, etc), and the statements a parser read and left out on purpose (a Junos statement the source had deactivated).  Headed "Tier-3 sections detected in source" when it holds a section, "Statements the source held and did not run" when it holds only the other kind.  See `netcanon/migration/_tier3_detection.py` |
| `migrate-tier3-count`                 | `<strong>` | Count of the SECTIONS in the Tier-3 banner — rows that begin `inactive: `, `delete: `, `preconfigure: `, `untagged: `, `disabled: `, `incomplete: `, `shutdown: ` or `unapplied: ` are not counted.  Absent when the banner holds no section |
| `migrate-tier3-inactive-note`         | `<span>`   | In the banner only when a row begins `inactive: `, `delete: `, `preconfigure: `, `untagged: `, `disabled: `, `incomplete: `, `shutdown: ` or `unapplied: ` (a statement the source held and did not run, left out of the translation).  One sentence a kind that is there: for `inactive: ` and `delete: ` what such a row is, and that it is not something to apply by hand; for `preconfigure: ` what it is, and that it is written on the target by hand only if the target is to hold configuration for the same hardware; for `untagged: ` that it is written by hand, with a tag, only if it is to carry traffic; for `disabled: ` and `incomplete: ` (an AOS-S DHCP pool its switch does not serve) that neither served anything, and is written by hand only if the target is to serve it; for `disabled: ip route ` and `disabled: ipv6 route ` (a RouterOS route held `disabled=yes`, an IOS-XE route of distance 255) that the source does not install it, and that it is written by hand only if it is to be in force on the target; for `shutdown: ` (an AOS-CX `interface vxlan` that is down) that it carried none of its VNIs, and is written by hand only if the overlay is to carry traffic on the target; for `unapplied: ` (a Junos configuration group no `apply-groups` statement names) that the source applied it nowhere, and that what it holds is written by hand only if it is to be in force on the target.  The row that counts the rows past those listed (`disabled: ... (N more ...)`) brings no sentence: the rows listed before it bring theirs |
| `migrate-tier3-section-N`             | `<li>`     | One row per detected stanza header or statement left out, indexed `N=0..len-1` over both kinds.  Children are `<code>` elements with the literal label |
| `migrate-scope-advisory-banner`       | `<div>`    | Notification banner — visible iff `MigrationJob.scope_advisories` is non-empty.  Reports the TARGET platform (the Tier-3 banner above reports the source): fires when translating into a firewall-primary platform, whose policy plane is never emitted.  See `check_scope_advisory` in `netcanon/services/migration_validate.py` |
| `migrate-scope-advisory-N`            | `<li>`     | One row per advisory reason, indexed `N=0..len-1`.  Plain escaped text, no `<code>` children |
| `migrate-stats`                       | `<div>`    | Supported/lossy/unsupported path counts |
| `migrate-stat-supported`              | `<strong>` | Count number |
| `migrate-stat-lossy`                  | `<strong>` | Count number |
| `migrate-stat-unsupported`            | `<strong>` | Count number |
| `migrate-output-section`              | `<div>`    | Wrapper for the rendered-output block |
| `migrate-output`                      | `<pre>`    | Syntax-highlighted rendered text (`.tok-*` spans) |
| `migrate-copy-output-btn`             | `<button>` | Copies the plain rendered text to clipboard |
| `migrate-paths-section`               | `<div>`    | Expandable validation-details `<details>` |
| `migrate-paths-summary`               | `<summary>` | "Validation details (supported / lossy / unsupported paths)" — the line that opens and closes the section; a Tab stop |
| `migrate-paths-supported`             | `<div>`    | Path list for supported bucket |
| `migrate-paths-supported-count`       | `<span>`   | Count next to the heading |
| `migrate-paths-lossy`                 | `<div>`    | Path list for lossy bucket |
| `migrate-paths-lossy-count`           | `<span>`   | Count |
| `migrate-paths-unsupported`           | `<div>`    | Path list for unsupported bucket |
| `migrate-paths-unsupported-count`     | `<span>`   | Count |

### Auto-detection (R5 — source codec suggestion)

| `data-testid`                         | Element    | Notes |
|---------------------------------------|------------|-------|
| `migrate-detect-banner`               | `<div>`    | Shown after `POST /api/v1/migration/detect` returns a candidate.  Carries `data-detected-codec` + `data-detected-confidence` attrs.  Green when the user has already picked the detected codec; blue when a switch is offered |
| `migrate-detect-use-btn`              | `<button>` | "Use this source" — clicking sets `migrate-source-select` to the detected codec.  Only rendered when the currently-selected source differs from the detected one |
| `migrate-detect-pick-not-recognised` | `<div>` | Appended to the detection banner when the operator's chosen source codec is absent from the candidate list entirely, i.e. that codec's own probe declined the text.  Saying nothing there reads as tacit approval |

### Rendered-output actions

| `data-testid`                         | Element    | Notes |
|---------------------------------------|------------|-------|
| `migrate-download-output-btn`         | `<button>` | Downloads the rendered text as a file (uses the extension from the target codec's `output_extension`) |
| `migrate-save-output-btn`             | `<button>` | "Save as stored config": shows `migrate-save-output-form` |
| `migrate-save-output-form`            | `<div>`    | The host input and the Save / Cancel buttons; hidden until `migrate-save-output-btn` is pressed and again after each new translation |
| `migrate-save-host-input`             | `<input>`  | The host of the device the output is for |
| `migrate-save-confirm-btn`            | `<button>` | `POST /api/v1/configs/` with the job's output, its source and target adapters and the host |
| `migrate-save-cancel-btn`             | `<button>` | Hides the form; nothing is saved |
| `migrate-save-result`                 | `<p>`      | After a save: "Saved as" and `migrate-save-config-link` |
| `migrate-save-config-link`            | `<a>`      | `/configs#<filename>`: the Configs page with the saved config's row picked out |
| `migrate-output-review-note`          | `<p>`      | The "Review before applying" note above the rendered output |

### Validation-details headings

Inside each `migrate-paths-<bucket>` container:

| `data-testid`                         | Element    | Notes |
|---------------------------------------|------------|-------|
| `migrate-paths-supported-heading`     | `<h4>` / `<summary>` | Heading for the supported-paths bucket |
| `migrate-paths-lossy-heading`         | `<h4>` / `<summary>` | Heading for the lossy-paths bucket |
| `migrate-paths-unsupported-heading`   | `<h4>` / `<summary>` | Heading for the unsupported-paths bucket |

### Tier-3 rename modal

Interactive port-name override surface opened from the migration
result banner.  Its JS lives in partials that migrate.html pulls in
via Jinja `{% include %}`: `_partials/rename-table.js` (the per-kind
expandable sections), `_partials/rename-panel.js` (preview + summary,
and what holds the Apply button), `_partials/rename-apply.js` (Apply
itself), `_partials/fit-check.js` (the hardware-capacity banner),
`_partials/classify.js` (the shared `_guessKind` / `_looksLikeUplink`
classifiers), and `_partials/device-models.js` (the device pickers and
the port plan).  The table is rebuilt whenever the user changes an
override, a drop, or a selector; the control that had the focus has
it again afterwards.

The modal does not block the page.  A translation submitted from the
form behind it while it is open redraws all of it from the new job.

**Open / trigger:**

| `data-testid`                         | Element    | Notes |
|---------------------------------------|------------|-------|
| `migrate-rename-open-btn`             | `<button>` | "Interface rename" — opens the modal; shown when the result has something for any pane: a port rename, a warning, a source VLAN, local user or SNMP community, a hardware port the config uses (`source_ports`), or a name it uses that is no port (`source_other_names`) |
| `migrate-rename-badge-count`          | `<span>`   | Small badge on the open button showing the job's warning count; hidden at zero |

**Modal chrome:**

| `data-testid`                         | Element    | Notes |
|---------------------------------------|------------|-------|
| `migrate-rename-modal`                | `<div>`    | Outer modal container; `role="dialog"`. Has `open` class when visible; CSS `transform: translateX(-50%)` flips to absolute positioning during drag |
| `migrate-rename-modal-header`         | `<div>`    | Drag handle; `mousedown` on header starts the modal drag. Buttons inside the header are excluded from the drag hit region |
| `migrate-rename-modal-close`          | `<button>` | × — closes without applying |
| `migrate-rename-modal-reset`          | `<button>` | "Reset all" — wipes every override map and re-renders.  Declared devices stay |
| `migrate-rename-apply-btn`            | `<button>` | "Apply & regenerate" — re-POSTs to `/api/v1/migration/plan` with `port_rename_map` and the device declarations.  Disabled while an Apply is out, and while it is held: two rows end on one target name (in any pane).  One exception: while the next Apply would ask for a pairing by position that is not the one on screen, only a collision an entry of the operator's takes part in holds it — two of the server's own renames on one name are what the pairing mends.  With no devices declared for the job on screen, rows that are as the job was made hold it only where the job lists them as written as one interface (`fused_ports`): a Junos `lo0.0` beside `lo0` shows one auto name on two rows and holds nothing.  Rows given one name in the fields since are in no job yet, and hold it.  Its `title` says why it is held |
| `migrate-rename-apply-why`            | `<span>`   | Beside Apply, visible only while it is held: "Apply is held: <why>."  `role="status"` |
| `migrate-rename-cancel-btn`           | `<button>` | "Cancel" — closes the modal |
| `migrate-rename-status`               | `<span>`   | Inline status line, written only by `setRenameStatus`: "Applied. Rendered output refreshed.", "Applied. N port names still need your decision.", "Applied. Ports were NOT paired by position — see above.", "Applied. No port was paired by position — see above.", "Applied. The mapping reports something that has to be put right — see above.", "Applied. Port names are still not settled — see above." (the line after Apply is read from `migrate-rename-plan`'s `data-outcome`), and why an Apply did not happen — "Not applied — the server refused the request: <the server's words>", "... the server did not answer (<why>).", "... the server did not answer in 120 seconds.", "... the server's answer could not be read (<why>).", "... the translation failed: <error>" (each with `data-state="failed"`, drawn in the error ink — the toast that also says it is gone in four seconds), "N decisions recorded — Apply to confirm.", "Restored prior overrides (...)" (followed, where entries kept for the host name are for names this config has no row for, by "N kept for this host name are for a name this config does not have, and were left out."), "All overrides cleared."  A line stays until the next is written or the operator changes something in the modal: an `input` or `change` anywhere in it, a "drop" button of any pane ("keep this name" and the second "drop" of a ports row among them), or a button inside `migrate-rename-modal-top` (the device rows, the notes, the strip) empties it and removes `data-state` — before the pressed control's own handler runs, so a line that control writes ("N decisions recorded") stands.  The rail, Apply, Cancel, Reset all and the close button do not |
| `migrate-rename-modal-top`            | `<div>`    | Everything above the table — the device rows, both notes, the plan strip, the fit-check banner, the profile notice.  It scrolls by itself (at most 45% of the viewport's height), so that a long stack cannot push the table or the footer out of the modal; the table below keeps a floor of a few rows |

**Three-stage target-profile selector** (vendor → model → module).
The module dropdown is hidden for legacy profiles and surfaces only
when the picked profile declares `modules:` in its YAML:

| `data-testid`                         | Element    | Notes |
|---------------------------------------|------------|-------|
| `migrate-rename-target-vendor-select` | `<select>` | Stage 1 — vendor family |
| `migrate-rename-target-model-select`  | `<select>` | Stage 2 — chassis model; cascades to reset the module dropdown.  Where the vendor has model families its flat profiles are in an `<optgroup>` labelled "Profiles — one fixed port list", after the families' own groups; a vendor with none lists its profiles directly |
| `migrate-rename-target-module-select` | `<select>` | Stage 3 — swappable uplink module (NM-8X, NM-2Q, JL083A, …); hidden when `profile.modules == {}` |
| `migrate-rename-target-profile-group` | `<span>`   | Wrapper around the three vendor / model / module dropdowns — hidden (`display:none`) when active rail category is not `ports`, since profile data drives only the ports pane's dropdown-vs-freetext rows and the fit-check banner |

**Per-kind row table** (driven by `_RENAME_KIND_ORDER` in
migrate.html):

| `data-testid`                         | Element    | Notes |
|---------------------------------------|------------|-------|
| `migrate-rename-table-pane`           | `<div>`    | Left pane holding the kind sections and the empty-state message |
| `migrate-rename-sections`             | `<div>`    | Container the renderer clears and rebuilds on each call |
| `migrate-rename-section-<kind>`       | `<details>`| One per non-empty kind, in this order: `<kind>` is one of `physical`, `breakout`, `lag`, `svi`, `loopback`, `tunnel`, `hw_aggregate`, `mgmt`, `virtual`, `unknown`, `other`.  `other` ("Other names in the config") holds the names the job lists in `source_other_names` — a LAG, a VLAN interface, a loopback — that no rename, warning or plan gave a row of a kind before it |
| `migrate-rename-section-summary-<kind>` | `<summary>` | The section's header: its label, row count, and warning / collision / decision counts.  A section the operator opened stays open across a redraw; one they closed stays closed unless a row in it collides or needs a decision |
| `migrate-rename-row-<source>`         | `<tr>`     | One per port; `<source>` is the literal source-side port name (e.g. `GigabitEthernet1/0/1`).  **Forward slashes and dots are preserved verbatim** in the attribute value — do not URL-encode or escape.  CSS classes `has-warning` / `has-collision` / `has-override` / `has-drop` / `has-auto-drop` / `needs-decision` / `has-block` (a flag of the row holds the job) / `has-offtarget` (the operator's entry is a name the declared target does not list) signal row state.  Rows come from the job's port renames, its warnings, a port plan, every hardware port the config uses (`source_ports`) and every other name it uses where a port name goes (`source_other_names`) — one whose name goes through unchanged reads "(unchanged)".  A name has ONE row, from the first of those that names it.  The rail's ports count is the number of these rows |
| `migrate-rename-source-<source>`      | `<td>`     | The row's first cell: the source name.  A name of any length wraps |
| `migrate-rename-auto-<source>`        | `<td>`     | The row's auto target: the name, "(unchanged)", "(auto-dropped — won't render)", "(kept as it is, by your own entry)" for a name with no mapping that the operator kept verbatim, "(no mapping — needs override)", or "(left under its source name)" for a name the job lists in `untranslated_ports`.  Under a port plan a name the plan could not pair has `migrate-rename-plan-state-<source>` in this place instead |
| `migrate-rename-override-<source>`    | `<select>` or `<input>` | Target-name dropdown when a target device is selected; free-form input when not.  The dropdown's first option is "(auto: X)" / "(auto-dropped)" / "(left under its source name)", then "(custom: X — ...)" for an entry that is not a port of the target, "Keep verbatim (X)" on a row the server dropped or "Keep this name (X)" on one left under its source name (value `__KEEP__`), and "Drop".  It is at least `11rem` wide, so that a port name can be read on the closed list.  A port's name typed on the closed list chooses that port: the table is redrawn when the typing has stopped (about a second) or the list is left, not at each key.  **Its target-port options are added when the list is first used** — on focus, or on the press that opens it — so a test focuses it before reading or choosing an option (`tests/e2e/drawn.py`: `override_options`, `choose_override`).  The free-form input changes the map, the preview and the summary on every key; the table is redrawn when the field is left |
| `migrate-rename-drop-<source>`        | `<button>` | Inline link beside free-form inputs (a button drawn as a link: Tab reaches it, Enter and Space press it).  Text cycles "drop" / "un-drop" / "keep verbatim" based on the row's drop state |
| `migrate-rename-keep-<source>`        | `<button>` | "keep this name" (a button drawn as a link, as "drop" beside it is: Tab reaches it, Enter and Space press it) — on a row the job left under its source name (`untranslated_ports`) that has no entry yet: records the name itself as its target, which is the operator saying it is right on the target as it stands.  Beside the free-form input and its "drop" link; absent on any other row, and once the row has an entry.  A row with a list of target ports has the list's "Keep this name (X)" entry for the same.  On a row the job sent with its port with no 802.1Q tag (`untagged_units`) and that has no entry yet it reads "keep where it went" instead, and records the name the unit has in the output (`title` "Say that its VLAN is set on the target, and that X is its name there").  A unit is no port of a device, so its row has a field and this link whatever device is chosen.  It is gone once pressed, and the focus is then on the row's `migrate-rename-drop-<source>` |
| `migrate-rename-ack-drop-<source>`    | `<button>` | "drop" — a second link (a button, as the first is), beside "keep verbatim", on a row the server dropped: records the drop as the operator's own decision (`null` in the port map), which is what settles a job that is `partial` for a dropped name.  Absent on any other row; a row with a list of target ports has the list's "Drop" entry for the same.  It is gone once pressed, and the focus is then on the row's `migrate-rename-drop-<source>`, which says "un-drop" |
| `migrate-rename-collision-<source>`   | `<span>`   | ⛔ marker on a row that shares its target with another; `title` names the others.  Under a port plan: any rows that end on one target ("Collides with: ...").  With no devices declared the job's own account decides for the rows it was made with: the rows it lists under one name in `fused_ports` are marked (`title` "Written as one interface (X) with: ...") whether or not their targets are one string here (`Trk1` and `trk1` on a platform with no letter case), and rows it does not list are not, though they show one auto name (a Junos `lo0.0` beside `lo0`) — for as long as each row's entry is the one the job was made with.  Rows of which one was changed in the modal since, and that end on one target, are marked "Collides with: ..." |
| `migrate-rename-table-empty`          | `<div>`    | Empty-state message when the job has no port rename, no port warning and no hardware port |

**Device pickers and the port plan** (ports pane only; rendered by
`_partials/device-models.js`).  The operator declares the device the
config came from and the device it is going to; Apply then sends both
declarations and the job comes back with `port_mapping_plan`.
`<side>` is `source` or `target`; `<rank>` is a stack member's
position, counted from 0:

| `data-testid`                         | Element    | Notes |
|---------------------------------------|------------|-------|
| `migrate-rename-devices`              | `<div>`    | Wrapper around the source-device row and the target group |
| `migrate-device-source`               | `<div>`    | The source-device row (`role="group"`, named "Source device").  Hidden when the active rail category is not `ports` |
| `migrate-device-source-model-select`  | `<select>` | The source device.  Values: `""` (not declared), `fam:<family>:<model>` for a model from a model family, `profile:<model>` for a flat profile.  Lists only the SOURCE codec's vendor; disabled when that vendor has neither.  Pre-filled from `POST /migration/detect-deployment` unless the operator has chosen in it for this text — "(not declared)" is a choice.  Choosing another model of the same family keeps the stack |
| `migrate-device-source-module-select` | `<select>` | Module of a source PROFILE; hidden unless the profile declares `modules:` |
| `migrate-device-source-mode-select`, `migrate-device-target-mode-select` | `<select>` | Deployment mode of a family model (`standalone`, `stacked`, `vsf`, ...).  Hidden for a profile and when nothing is declared.  A mode in which a device stands alone sets the other members aside; a stacking mode brings them back |
| `migrate-device-source-members`, `migrate-device-target-members` | `<span>` | Container the per-member controls are rebuilt into |
| `migrate-device-<side>-members-fold`  | `<details>`| Present for a stack of more than four members: the member lines, folded.  Open once the operator has opened it or added a member |
| `migrate-device-<side>-members-fold-summary` | `<summary>` | "10 stack members (1–10)" |
| `migrate-device-<side>-member-<rank>` | `<span>`   | One stack member's controls (`role="group"`, named by side and member number) |
| `migrate-device-<side>-member-<rank>-model` | `<select>` | Model of a member.  Present for `<rank>` 1 and up only: the first member's model is the device select itself |
| `migrate-device-<side>-member-<rank>-id` | `<input>` | Stack member number (`type="number"`, with the mode's `min` / `max`).  Present only in a mode that numbers its members.  What it holds is what is sent — the server says what is wrong with a number; left blank, the server picks one and it is written into the field |
| `migrate-device-<side>-member-<rank>-bay-<bay>` | `<select>` | Module in bay `<bay>`.  Values: `__unstated__` (the default; the bay is counted as empty and the note says so), `__empty__` (stated: nothing fitted), or a module SKU |
| `migrate-device-<side>-member-<rank>-remove` | `<button>` | Removes that member (`<rank>` 1 and up) |
| `migrate-device-source-add-member`, `migrate-device-target-add-member` | `<button>` | "+ stack member" -- a copy of the first member with the lowest free member number.  Hidden in a mode with no members and when the stack is full |
| `migrate-device-source-note`, `migrate-device-target-note` | `<div>` | What the declaration compiled to.  `data-evidence` is the grade of its port names (`capture` / `vendor-doc` / `inferred` / `ungraded`).  `data-state` is `checking` (a preview is in flight), `unchecked` (the preview could not be fetched), `invalid` (the server refused the declaration), or absent.  CSS class `notice-warn` when the names are unverified, a bay is unstated, the config disagrees with the device, a proposal could not be checked against the config, the device could not be previewed, or the config could not be asked; `notice-block` when the server refused the declaration.  The target note is absent for a flat profile, which keeps `migrate-rename-profile-notice` |
| `migrate-device-<side>-note-device`   | `<span>`   | The device in words (model, modules, member, mode).  A stack is said by runs of like members: "6 × <model> as members 1–6" |
| `migrate-device-<side>-note-ports`    | `<span>`   | "52 ports: 1/1 ... 1/A4" -- the count and the first and last port name |
| `migrate-device-<side>-note-evidence` | `<span>`   | Human wording of the evidence grade |
| `migrate-device-source-note-order`    | `<span>`   | Present for a source flat profile: its port order is the profile's list order |
| `migrate-device-<side>-note-unstated` | `<span>`   | Present when a bay was left unstated; names each by its member's number |
| `migrate-device-<side>-note-caveats`  | `<details>`| The device's caveats, collapsed; its header is `...-note-caveats-summary` |
| `migrate-device-<side>-note-checking` | `<span>`   | "<Side> device: checking …" while the preview is in flight |
| `migrate-device-<side>-note-unchecked` | `<span>`  | The preview could not be fetched (no answer in 20 seconds, a network failure, an answer that is no verdict).  Not a judgement of the device: Apply sends it as declared |
| `migrate-device-<side>-note-error`    | `<span>`   | Why the server refused the declaration (its words) |
| `migrate-device-<side>-note-restored` | `<span>`   | Present while the declaration on that side was put back from before the page loaded: "Kept from before this page was loaded (chosen 5m ago)".  The page keeps what the operator chose -- the target device by source codec, target codec and host name, a source chosen or edited by hand by source codec and host name -- in `localStorage` under `netcanon.device-decl.v1:…`; a source read from the config is read from it again.  Gone once that side is chosen or edited |
| `migrate-device-source-note-read-from` | `<details>` | The config lines the source device was read from, each as far as its part number.  Present while the declaration is the detected one; its header is `...-note-read-from-summary` |
| `migrate-device-source-note-inconsistent` | `<span>` | Port names the config uses that the source device does not have -- the device read from the config, or one chosen or edited by hand (the server's `declared` answer) -- how many (`missing_port_count`) and the first eight |
| `migrate-device-source-note-config-checking` | `<span>` | "Checking it against the port names the config uses …" while a source chosen or edited by hand is being checked (`POST /api/v1/migration/detect-deployment` with the declaration) |
| `migrate-device-source-note-consistent` | `<span>` | A source chosen or edited by hand that has every port name the config uses: "Every port name the config uses (N) is a port of this device" |
| `migrate-device-source-note-not-checked` | `<span>` | A source chosen or edited by hand that could not be checked against the port names the config uses: no job yet, no answer (the reason in brackets), or an answer that checked nothing (its notes follow) |
| `migrate-device-source-note-check-note-<i>` | `<span>` | A note from the server's check of a source chosen or edited by hand, one per note: why nothing was checked, or what the names it found missing may mean |
| `migrate-device-source-note-detect-note-<i>` | `<span>` | A note from detection, one per note the server sent: what a provisioning line does not prove, what the reading left out, that the proposal could not be checked against the config, or — when nothing was proposed and nothing is declared — why (the reason first; a part no model family describes is named there) |
| `migrate-device-source-note-config-says` | `<span>` | Shown when the declaration is not the detected one: what the config states |
| `migrate-device-source-use-detected`  | `<button>` | "use it" -- declares the detected device.  Absent when the page cannot declare it |
| `migrate-device-source-note-families-missing` | `<span>` | The config states a device and the page cannot declare it: the model families did not load (said as soon as the request fails, in a modal that is open; they are asked for again when the modal next opens), or hold no such model |
| `migrate-device-source-note-detecting` | `<span>` | "Reading the source device from the config …" while the question is out |
| `migrate-device-source-note-detect-failed` | `<span>` | The config could not be asked what device it is (with why: the server's status, a network failure, or "no answer from the server in 20 seconds"); asked again when the modal next opens |
| `migrate-device-source-note-no-models` | `<span>` | No family and no profile exists for the source codec's vendor |
| `migrate-device-source-note-unknown-parts` | `<span>` | With a device declared by hand: the config names a part no model family describes |
| `migrate-rename-plan`                 | `<div>`    | Where the mapping by position stands.  With a plan on screen that the declared devices made, `data-state` is the job's: `ok`, `warn` (a name needs a decision, or a route still names a port that moved), `block` (a target port was given two sources, or a port is not found by its hardware in the output), or `unapplied` (the server could not pair).  Otherwise it is what the next Apply will do: `ready` (a pair will be sent), `incomplete` (no pair: one side is missing, the target is another vendor's, or no model is known for the source vendor), `checking`, `invalid` (the server refused a declaration; it is sent and will be refused again), `unchecked` (a preview could not be fetched; the pair is sent), `held` (two of the operator's own entries share a target), `cleared` (the devices were cleared).  `data-stale="true"` while the table below is a plan made with other devices.  `data-outcome`, which the footer's line after Apply is read from: `paired`, `nothing-paired` (both devices declared and no port the config uses is a port of the source device — drawn `warn`), `blocked`, `not-paired` (the server could not pair), `unpaired-names` (a target device with no source device, and names in the output the target does not have — the hint is then drawn as a warning), `unsettled` (no pair of devices, and the job on screen lists names in `fused_ports`, `unresolved_ports` or `untranslated_ports`); absent otherwise.  Under a plan the declared devices made, the job's own names (what it says of the names the pairing does not decide, in those three fields) count as well: `block` where two of them ended on one name, `warn` where one was dropped or left under its source name.  With no device declared and no plan it is hidden unless the job is `partial` for its port names: then `data-state` is `unsettled`, and it is drawn `block` where two source names ended on one name and `warn` where only names that were dropped, or left under their source name, wait for a decision.  With one device declared the same is said ahead of the hint, and the strip is drawn no weaker than that.  `aria-live="polite"`: it is drawn aside at every summary and its content replaced only when that differs from what is there, so a key typed in a row does not have it read out again — and an element inside it (`migrate-rename-plan-accept`, the report) is the same element until the strip says something else |
| `migrate-rename-names-title`          | `<strong>` | "Port names are not settled" — heads what a job made with no pairing says of its own port names.  Present while no pair of devices goes out with the next Apply, or under a plan the server could not pair, and the job on screen lists a name in `fused_ports`, `unresolved_ports`, `untranslated_ports`, `untagged_units`, `unbound_ports` or `unshown_entries`.  Under a plan that paired ports the strip has the plan's title, and the chips below stand under it |
| `migrate-rename-names-fused`          | `<span>`   | "N name(s) of the output given more than one source name" (`fused_ports`); absent at zero.  Also under a plan that paired ports, for the names the pairing does not decide |
| `migrate-rename-names-dropped`        | `<span>`   | "N port(s) dropped: the target has no name for it/them" where every one is a hardware port (`source_ports`), "N name(s) dropped: ..." where a loopback, a tunnel or the like is among them (`unresolved_ports`); absent at zero |
| `migrate-rename-names-left`           | `<span>`   | "N name(s) left under its/their source name: not read as any kind of port" (`untranslated_ports`); absent at zero.  Drawn as a warning chip.  Like `-fused` and `-dropped`, also under a plan that paired ports |
| `migrate-rename-names-untagged`       | `<span>`   | "N sub-interface(s) sent with its/their port with no 802.1Q tag: none was read from the source config" (`untagged_units`, a job made with no devices declared); absent at zero.  Drawn as a warning chip.  With devices declared the plan lists such a unit itself (`migrate-rename-plan-state-<source>`) |
| `migrate-rename-names-unbound`        | `<span>`   | "N port(s) not found by its/their hardware in the output" (`unbound_ports`, a job made with no devices declared onto RouterOS, which finds a port by the name its device gives it); absent at zero.  Drawn as a blocking chip.  With devices declared the plan says it (`migrate-rename-plan-unbound`) |
| `migrate-rename-names-unshown`        | `<span>`   | "N entry/entries the output does not show" (`unshown_entries`: an entry of the operator's that the output, read back with the target's own parser, does not show -- such as a VLAN interface given a name that is the interface of no VLAN of the output); absent at zero.  Drawn as a blocking chip, with devices declared or none |
| `migrate-rename-names-pending`        | `<span>`   | "N need(s) your decision" while a name that was dropped, left under its source name, or sent with its port with no tag, has no entry in the modal, then "N decision(s) recorded — Apply to confirm"; absent with neither.  Not under a plan that paired ports: `migrate-rename-plan-pending` counts these names there |
| `migrate-rename-names-accept`         | `<button>` | "Accept the drops" — records `null` for every dropped name still undecided, and nothing for a name left under its source name or a unit sent with no tag: those are decided row by row (`migrate-rename-keep-<source>`).  Absent when no dropped name is undecided.  Apply confirms it.  As with "Accept as shown", the record is not kept across a page load and is forgotten when Apply is pressed with both devices declared; a row changed by hand afterwards is the operator's own |
| `migrate-rename-names-how`            | `<span>`   | What settles it: a target of their own for all but one of the rows that share a name, a target or a drop for each dropped name, a target, the name itself or a drop for each name left as it is, its VLAN set by hand and then the name it went to, a target or a drop for each unit sent with no tag, then Apply.  "— or choose both devices to pair ports by position" only where every name listed is, or shares a name with, a hardware port; where some are not, it says that the devices pair the hardware ports and the other names need a decision either way; where none is, the devices are not mentioned.  Nor are they where the source or the target vendor has no device to choose (no model family and no profile), nor where both are declared: under a plan it ends "Then Apply." |
| `migrate-rename-plan-title`           | `<strong>` | The strip's heading once a plan is on screen: "Ports paired by position", or "No port was paired by position" |
| `migrate-rename-plan-hint`            | `<span>`   | What the next Apply will do, while there is no current plan.  With one device chosen it offers the other ("Choose the target device to pair ports by position.") — unless the job on screen lists names and none of them is a hardware port, when it says that choosing the other device "pairs hardware ports by position: that settles none of the names above, none of which is a hardware port"; and with a source device chosen and no device known for the target vendor, "No device model is known for the target vendor yet, so ports cannot be paired by position." |
| `migrate-rename-plan-unapplied`       | `<span>`   | Why no pairing was made |
| `migrate-rename-plan-paired`          | `<span>`   | "N paired" -- used ports that stand where the plan paired them |
| `migrate-rename-plan-your-moves`      | `<span>`   | "N paired port(s) sent elsewhere by your own entries"; absent at zero |
| `migrate-rename-plan-your-drops`      | `<span>`   | "N paired port(s) dropped by your own entries"; absent at zero |
| `migrate-rename-plan-members`         | `<span>`   | "member 3 → member 2" -- a stack member the pairing put on a member of another number where neither number is declared on the other side (members pair in the order they are listed); absent when there is none |
| `migrate-rename-plan-crossed`         | `<span>`   | "crossed: member 2 → member 1; member 1 → member 2" -- members put beside a member of their own number instead of on it (the same members listed in another order); amber, holds nothing; absent when there is none, and for a member every used port of which the operator placed themselves |
| `migrate-rename-plan-unplaced`        | `<span>`   | "N with no place on the target" -- dropped for want of one; absent at zero |
| `migrate-rename-plan-your-places`     | `<span>`   | "N given a place by your own entries" -- ports the plan could not place; absent at zero |
| `migrate-rename-plan-off-inventory`   | `<span>`   | "N not on the source device"; absent at zero |
| `migrate-rename-plan-displaced`       | `<span>`   | "N displaced"; absent at zero |
| `migrate-rename-plan-landed`          | `<span>`   | "N on a port the target does not have" -- logical names given a port-shaped name the target lacks; absent at zero |
| `migrate-rename-plan-off-target`      | `<span>`   | "N on a name the target does not list, by your own entries"; absent at zero |
| `migrate-rename-plan-slower`          | `<span>`   | "N on a slower port"; absent at zero |
| `migrate-rename-plan-poe-lost`        | `<span>`   | "N PoE port(s) on a port without PoE"; absent at zero |
| `migrate-rename-plan-fused`           | `<span>`   | Target ports given more than one source; absent at zero |
| `migrate-rename-plan-unbound`         | `<span>`   | "N not found by its/their hardware in the output" -- a RouterOS target writes no Ethernet line for a port whose name reads as a VLAN, a bridge or a LAG; only another name clears it; absent at zero |
| `migrate-rename-plan-stale-routes`    | `<span>`   | "N route(s) still name a port that moved" -- cleared by correcting the route in the output, or by entries that keep the names it uses; absent at zero |
| `migrate-rename-plan-pending`         | `<span>`   | "N need your decision", or "N decision(s) recorded -- Apply to confirm" once the operator has decided them in the modal.  Counts the plan's undecided names and the job's own names the pairing does not decide that were dropped, left under their source name, or sent with their port with no tag.  The strip stays `warn` until the job that comes back needs none |
| `migrate-rename-plan-unsent`          | `<span>`   | "your entries changed since this mapping was made -- Apply to see the result"; present while the override map is not the one the job on screen was made with |
| `migrate-rename-plan-accept`          | `<button>` | "Accept as shown" -- records the outcome on screen as the operator's decision for every undecided name (a dropped port stays dropped, a kept one stays where it landed), the job's dropped names among them; never a name left under its source name, which is decided on its own row.  Absent while only such names wait.  Apply confirms it.  The record is for this pairing: it is forgotten when Apply is pressed with other devices declared, and is not kept across a page load; a row changed by hand afterwards is the operator's own |
| `migrate-rename-plan-report`          | `<details>`| The plan's own warning lines, in the server's words; open while the strip is not `ok`, then as the operator leaves it.  Its header is `migrate-rename-plan-report-summary` |
| `migrate-rename-plan-state-<source>`  | `<td>`     | In a port's row, in place of an auto target: what the plan did with a name it could not pair.  For a sub-interface that went with its port and that the plan does not vouch for: "moved with its port to X", and why it is not vouched for (no 802.1Q tag was read for it; it is spelt in another letter case than its port, or is a unit of a unit).  For a name the operator's own entry decided: "sent to X by your own entry", "kept as it is by your own entry" or "dropped by your own entry" |
| `migrate-rename-why-<source>`         | `<td>`     | The "Position" column, present while a plan is on screen: the role and position that decided the pairing ("uplink 1").  For a source of more than one member, the member's NUMBER too ("uplink 1 · member 2"), and where that member went when it is another number or none ("· member 3 → member 2", "· member 3 → no member") -- unless the operator's own entry sent the port elsewhere |
| `migrate-rename-flag-<source>-<i>`    | `<span>`   | A flag in that cell.  `data-level` is `info` (a remark: the port's name in the device model, where its hardware is, where the operator's entry sent it), `warn` (a loss: a slower target port, no PoE, dropped by the operator's entry) or `block` (no line of the output finds the port) |
| `migrate-rename-decision-<source>`    | `<span>`   | "?" marker on a row whose port still needs the operator's decision; the row carries CSS class `needs-decision`.  Under a port plan: a name in the plan's `unresolved_ports`.  With no devices declared: a name in the job's own `unresolved_ports` (dropped because the target has no name for it; `title` "Needs your decision: ...") or `untranslated_ports` (`title` "Left under its source name: give it a target, keep it if it is right on the target, or drop it"), or a key of `untagged_units` (`title` "Sent with its port with no 802.1Q tag: set its VLAN on the target, then keep where it went, give it a target, or drop it"; its auto-target cell reads "X (with its port, no 802.1Q tag: set its VLAN on the target)") |
| `migrate-rename-unshown-<source>`     | `<span>`   | ⛔ marker on a row whose entry the job lists in `unshown_entries`, while the entry is the one the job was made with ("The output does not show this entry: <what it has instead> — remove it, or make the change where the target takes the interface from"); the row carries CSS class `has-block` |
| `migrate-rename-block-<source>`       | `<span>`   | ⛔ marker on a row with a `block` flag, or, with no devices declared, on a row whose port the job lists in `unbound_ports` while its entry is the one the job was made with ("no line of the output finds this port (<name>) — give it the name the target device gives it"); the row carries CSS class `has-block` |
| `migrate-rename-offtarget-<source>`   | `<span>`   | ⚠ marker on a row whose operator entry is a name the declared target does not list; the row carries CSS class `has-offtarget` |
| `migrate-rename-section-decisions-<kind>` | `<span>` | "N need a decision" chip on a kind section's header.  (Named so that no row's id can be it: a row's mark is `migrate-rename-decision-<port>`, and a port can be called `count-mgmt`) |

A row drawn from a port plan also carries `data-plan-state`
(`paired` / `unplaced` / `off-inventory` / `displaced` / `follows` /
`landed-off-target`).
With a model family available for the target codec's vendor,
`migrate-rename-target-model-select` lists the family's models as
well, with values of the form `fam:<family>:<model>`; choosing one
hides the profile module select and shows the target mode and member
controls above.  A target device belongs to the target codec it was
chosen for: a translation to another codec starts with none.

**Supplementary panels:**

| `data-testid`                         | Element    | Notes |
|---------------------------------------|------------|-------|
| `migrate-rename-preview-pane`         | `<div>`    | Right pane holding the output preview |
| `migrate-rename-preview`              | `<pre>`    | Client-side approximation of the target output with user overrides applied via whole-word replacement; informational only — the Apply button re-runs the server-side render for the authoritative result |
| `migrate-rename-summary`              | `<span>`   | Inline summary at the right of the toolbar: "N auto / M override / K drops / W ⚠ / C collisions".  A collision holds Apply (see `migrate-rename-apply-btn` for the one exception) |
| `migrate-rename-summary-vlans`        | `<span>`   | Nested sub-summary inside `migrate-rename-summary` — "VLAN: A auto / B overrides / C drops".  Only present when any VLAN-category state exists (server-applied rewrites or user overrides/drops); absent from port-only sessions |
| `migrate-rename-fitcheck`             | `<div>`    | Hardware fit-check banner.  CSS class `fit-ok` / `fit-warn` / `fit-block` encodes overall state.  Hidden while a port plan is on screen: `migrate-rename-plan` then answers the same question by port name |
| `migrate-fitcheck-kind-<kind>`        | `<span>`   | Per-kind count line ("access: 24 / 24"); `<kind>` is one of `physical`, `uplink`, `mgmt` — **closed enumeration** as of this writing (fit-check.js hardcodes the list in `KIND_ORDER`).  Adding a new kind requires touching both the partial and this doc |
| `migrate-fitcheck-module-note`        | `<span>`   | "(module: NM-8X)" suffix on the banner when a module SKU is selected; omitted for legacy profiles |
| `migrate-rename-profile-notice`       | `<div>`    | Target-profile provenance notice under the fit-check banner (ports pane only).  Hidden when no profile is selected.  CSS class `notice-warn` only when the grade is `inferred` (a caveat on a verified profile is guidance, not an alarm); `data-evidence` is the grade (`capture` / `vendor-doc` / `inferred`) or `ungraded`, and is absent while hidden |
| `migrate-rename-profile-notice-state` | `<span>`   | "Port names describe: <deployment_state>" — present only when the profile declares one |
| `migrate-rename-profile-notice-evidence` | `<span>` | Human wording of the evidence grade, or "Port names not yet graded" for a profile that declares none |
| `migrate-rename-offprofile-<source>`  | `<span>`   | ⚠ marker on a ports-pane row whose auto-translated target is not a port the selected profile lists; the row carries CSS class `has-offprofile`.  Absent once the operator overrides or drops the row, and whenever no profile is selected |
| `migrate-rename-section-offprofile-<kind>` | `<span>` | "N not on profile" chip on a kind section's header, present only when that section has off-profile rows |
| `migrate-rename-profile-notice-caveat` | `<span>`  | The profile's caveat text — present only when the profile has one |

**Left-rail category nav + VLAN pane** (P2C3 — per-category override
surfaces under a shared left-rail navigation):

| `data-testid`                         | Element    | Notes |
|---------------------------------------|------------|-------|
| `migrate-rename-rail`                 | `<nav>`    | Left rail — vertical list of category buttons.  `aria-label="Rename modal categories"` |
| `migrate-rename-rail-ports`           | `<button>` | Activates the Ports category pane.  Carries `data-category="ports"` and `active` CSS class when selected |
| `migrate-rename-rail-ports-count`     | `<span>`   | Row-count badge on the Ports rail button (applied + warned rows, plus the names a port plan reports, ports that go through unchanged, and the names that are no port) |
| `migrate-rename-rail-vlans`           | `<button>` | Activates the VLANs category pane.  `data-category="vlans"` |
| `migrate-rename-rail-vlans-count`     | `<span>`   | Row-count badge on the VLANs rail button (source_vlans.length) |
| `migrate-rename-ports-pane`           | `<div>`    | Ports category pane wrapper — holds the per-kind rename sections.  `active` CSS class when visible |
| `migrate-rename-vlans-pane`           | `<div>`    | VLANs category pane wrapper.  `active` CSS class when visible |
| `migrate-rename-vlans-empty`          | `<div>`    | Empty-state message when the source config declared no VLANs |
| `migrate-rename-vlans-sections`       | `<div>`    | Container the VLAN pane renderer clears and rebuilds on each call |
| `migrate-rename-vlans-drop-note`      | `<p>`      | What dropping a VLAN takes with it (its interface, the sub-interfaces with its tag, their addresses, routes and DHCP pools), above the table: said before the choice |
| `migrate-rename-vlans-table`          | `<table>`  | The single VLAN rewrite table — no per-kind sections, since VLAN IDs don't have a physical taxonomy |
| `migrate-rename-vlan-row-<id>`        | `<tr>`     | One per source VLAN; `<id>` is the literal integer source VLAN ID (e.g. `10`, `4094`).  CSS classes `has-override` / `has-drop` / `has-auto-drop` / `has-collision` signal row state |
| `migrate-rename-vlan-override-<id>`   | `<input>`  | Integer target-ID input.  `type="number"` with `min=1 max=4094`; blank = accept auto default.  A number that is no VLAN id (out of range, not a whole number) is not sent and takes the place of any earlier entry for that VLAN: the field goes on showing it with `aria-invalid="true"` and the title "Not a VLAN id (1-4094): nothing is sent for VLAN <id>", also after the table is redrawn.  The map, the preview and the summary change on every key; the table is redrawn when the field is left |
| `migrate-rename-vlan-drop-<id>`       | `<button>` | Inline drop / un-drop / keep-verbatim link beside the override input — same three-state logic as port rows |
| `migrate-rename-rail-local-users`     | `<button>` | Activates the Local Users category pane.  `data-category="local_users"` |
| `migrate-rename-rail-local-users-count` | `<span>` | Row-count badge on the Local Users rail button (source_local_users.length) |
| `migrate-rename-local-users-pane`     | `<div>`    | Local-users category pane wrapper.  `active` CSS class when visible |
| `migrate-rename-local-users-empty`    | `<div>`    | Empty-state message when the source config declared no local users |
| `migrate-rename-local-users-sections` | `<div>`    | Container the local-users pane renderer clears and rebuilds on each call |
| `migrate-rename-local-users-table`    | `<table>`  | The single local-user rewrite table — no per-kind sections (users are uncategorised strings) |
| `migrate-rename-local-user-row-<username>` | `<tr>` | One per source local user; `<username>` is the literal source username (alphanumerics, hyphens, etc. preserved verbatim).  CSS classes `has-override` / `has-drop` / `has-auto-drop` / `has-collision` signal row state |
| `migrate-rename-local-user-override-<username>` | `<input>` | Free-text target-username input.  `type="text"`; blank = accept auto default / keep unchanged.  Non-empty value triggers a rename on Apply.  As in every pane, the table is redrawn when the field is left, not on every key, and the control that had the focus has it again afterwards |
| `migrate-rename-local-user-drop-<username>` | `<button>` | Inline drop / un-drop / keep-verbatim link — same three-state logic as port + VLAN rows |
| `migrate-rename-summary-local-users`  | `<span>`   | Nested sub-summary inside `migrate-rename-summary` — "Users: A auto / B overrides / C drops".  Only present when any local-user-category state exists |
| `migrate-rename-local-users-compat`   | `<div>`    | Amber target-codec compatibility banner inside the local-users pane.  Shows when the active target codec's `unsupported_rename_categories` list includes `local_users`.  Warns the operator that rename overrides will apply to the canonical tree but won't reach rendered output until the codec's Tier-2 parse+render path ships |
| `migrate-rename-vlans-fitcheck`       | `<div>`    | Per-pane fit-check banner inside the VLANs pane.  Shows when the active target profile declares `max_vlans`.  Three CSS states: hidden (no profile / no limit), `mig-banner-ok` (source count ≤ limit), `mig-banner-block` (source count > limit) |
| `migrate-rename-local-users-fitcheck` | `<div>`    | Per-pane fit-check banner inside the local-users pane.  Same three-state contract as the VLAN banner, driven by target profile's `max_local_users` field |
| `migrate-rename-rail-snmp`            | `<button>` | Activates the SNMP category pane.  `data-category="snmp"`.  Fourth per-pane category (P2C5) |
| `migrate-rename-rail-snmp-count`      | `<span>`   | Row-count badge on the SNMP rail button.  Shows how many v1/v2c communities the source config declared |
| `migrate-rename-snmp-pane`            | `<div>`    | SNMP category pane wrapper.  `active` CSS class when visible |
| `migrate-rename-snmp-empty`           | `<div>`    | Empty-state message when the source config has no SNMP block or a bare block without a community configured |
| `migrate-rename-snmp-sections`        | `<div>`    | Container the SNMP pane renderer clears and rebuilds on each call.  Holds the community-rename table |
| `migrate-rename-snmp-table`           | `<table>`  | The SNMP community rewrite table: one data row per community, in the tree's order |
| `migrate-rename-snmp-community-row-{n}` | `<tr>`   | One community-rename row; `{n}` is the community's position, from 0 (the first is the one trap hosts are sent their traps with).  The suffix is a position, never the community string, which is a secret.  CSS classes `has-override` / `has-drop` / `has-auto-drop` / `has-collision` signal row state |
| `migrate-rename-snmp-community-override-{n}` | `<input>` | Free-text new-community input of row `{n}`.  `type="text"`; blank = keep current / accept auto.  Non-empty value triggers a rename on Apply |
| `migrate-rename-snmp-community-drop-{n}` | `<button>` | Inline clear / un-clear / keep-verbatim link of row `{n}`.  "clear" leaves that community out of the output |
| `migrate-rename-summary-snmp`         | `<span>`   | Nested sub-summary inside `migrate-rename-summary` — "SNMP: A auto / B overrides / C clears".  Only present when any SNMP-category state exists |
| `migrate-rename-snmp-compat`          | `<div>`    | Amber target-codec compatibility banner inside the SNMP pane.  Shows when the active target codec's `unsupported_rename_categories` list includes `snmp`.  Mirrors the local-users pane's banner pattern |
| `migrate-rename-rail-snmpv3`          | `<button>` | Activates the SNMPv3 category pane.  `data-category="snmpv3"`.  Fifth per-pane category (P2C6) |
| `migrate-rename-rail-snmpv3-count`    | `<span>`   | Row-count badge on the SNMPv3 rail button.  Shows source USM user count — list-oriented surface, parallel to local_users |
| `migrate-rename-snmpv3-pane`          | `<div>`    | SNMPv3 category pane wrapper.  `active` CSS class when visible |
| `migrate-rename-snmpv3-empty`         | `<div>`    | Empty-state message when the source config has no SNMPv3 users (v1/v2c-only source, or no SNMP block at all) |
| `migrate-rename-snmpv3-sections`      | `<div>`    | Container the SNMPv3 pane renderer clears and rebuilds.  Holds the per-user rename table |
| `migrate-rename-snmpv3-table`         | `<table>`  | The SNMPv3 USM user rewrite table — structural sibling of `migrate-rename-local-users-table` (list-oriented, one row per user) |
| `migrate-rename-snmpv3-user-row-<name>` | `<tr>`   | One per source SNMPv3 user; `<name>` is the literal USM securityName.  CSS classes `has-override` / `has-drop` / `has-auto-drop` / `has-collision` signal row state |
| `migrate-rename-snmpv3-user-override-<name>` | `<input>` | Free-text target-securityName input.  `type="text"`; blank = keep unchanged; non-empty = rename on Apply.  Auth / priv / group / engine_id follow the renamed record |
| `migrate-rename-snmpv3-user-drop-<name>` | `<button>` | Inline drop / un-drop / keep-verbatim link — three-state logic parallel to the local-users pane |
| `migrate-rename-summary-snmpv3`       | `<span>`   | Nested sub-summary inside `migrate-rename-summary` — "SNMPv3: A auto / B overrides / C drops".  Only present when any v3-category state exists |
| `migrate-rename-snmpv3-compat`        | `<div>`    | Amber target-codec compatibility banner inside the SNMPv3 pane.  Shows when the active target codec's `unsupported_rename_categories` list includes `snmpv3` (OPNsense, Cisco IOS-XE NETCONF stub) |
| `migrate-rename-rail-ntp`             | `<button>` | Activates the NTP-server category pane.  `data-category="ntp"`.  Sixth per-pane category |
| `migrate-rename-rail-ntp-count`       | `<span>`   | Row-count badge on the NTP rail button: the source config's NTP servers, each host once |
| `migrate-rename-ntp-pane`             | `<div>`    | NTP-server category pane wrapper.  `active` CSS class when visible |
| `migrate-rename-ntp-empty`            | `<div>`    | Empty-state message when the source config states no NTP server |
| `migrate-rename-ntp-sections`         | `<div>`    | Container the server pane renderer (`_partials/server-rename-table.js`) clears and rebuilds |
| `migrate-rename-ntp-table`            | `<table>`  | The NTP-server rewrite table: one row per source host, in the config's order (the device's preference, not sorted) |
| `migrate-rename-ntp-server-row-<host>` | `<tr>`    | One per source NTP server; `<host>` is the address or name as the config writes it.  CSS classes `has-override` / `has-drop` / `has-collision` (two hosts that become one server) |
| `migrate-rename-ntp-server-override-<host>` | `<input>` | Target address or host name.  Blank = keep; text that is no address or host name is not sent, and the field is marked `aria-invalid` |
| `migrate-rename-ntp-server-drop-<host>` | `<button>` | Inline drop / un-drop link.  A drop leaves the host out of the list |
| `migrate-rename-ntp-server-merge-<host>` | `<span>` | Advisory in the warn column: this host and another become one server, written once where the first stands.  Does not hold Apply |
| `migrate-rename-summary-ntp`          | `<span>`   | Nested sub-summary inside `migrate-rename-summary` — "NTP: A overrides / B drops".  Only when the operator has an entry |
| `migrate-rename-ntp-compat`           | `<div>`    | Amber target-codec compatibility banner inside the NTP pane.  Shows when the target codec's `unsupported_rename_categories` includes `ntp` (Cisco IOS-XE NETCONF stub) |
| `migrate-rename-rail-dns`             | `<button>` | Activates the DNS-server category pane.  `data-category="dns"`.  Seventh per-pane category |
| `migrate-rename-rail-dns-count`       | `<span>`   | Row-count badge on the DNS rail button: the source config's DNS servers, each host once |
| `migrate-rename-dns-pane`             | `<div>`    | DNS-server category pane wrapper.  `active` CSS class when visible |
| `migrate-rename-dns-empty`            | `<div>`    | Empty-state message when the source config states no DNS server |
| `migrate-rename-dns-sections`         | `<div>`    | Container the server pane renderer (`_partials/server-rename-table.js`) clears and rebuilds |
| `migrate-rename-dns-table`            | `<table>`  | The DNS-server rewrite table: one row per source host, in the config's order (the device's preference, not sorted) |
| `migrate-rename-dns-server-row-<host>` | `<tr>`    | One per source DNS server; `<host>` is the address or name as the config writes it.  CSS classes `has-override` / `has-drop` / `has-collision` (two hosts that become one server) |
| `migrate-rename-dns-server-override-<host>` | `<input>` | Target address or host name.  Blank = keep; text that is no address or host name is not sent, and the field is marked `aria-invalid` |
| `migrate-rename-dns-server-drop-<host>` | `<button>` | Inline drop / un-drop link.  A drop leaves the host out of the list |
| `migrate-rename-dns-server-merge-<host>` | `<span>` | Advisory in the warn column: this host and another become one server, written once where the first stands.  Does not hold Apply |
| `migrate-rename-summary-dns`          | `<span>`   | Nested sub-summary inside `migrate-rename-summary` — "DNS: A overrides / B drops".  Only when the operator has an entry |
| `migrate-rename-dns-compat`           | `<div>`    | Amber target-codec compatibility banner inside the DNS pane.  Shows when the target codec's `unsupported_rename_categories` includes `dns` (Cisco IOS-XE NETCONF stub) |
| `migrate-rename-rail-syslog`          | `<button>` | Activates the syslog-server category pane.  `data-category="syslog"`.  Eighth per-pane category |
| `migrate-rename-rail-syslog-count`    | `<span>`   | Row-count badge on the syslog rail button: the source config's syslog servers, each host once |
| `migrate-rename-syslog-pane`          | `<div>`    | Syslog-server category pane wrapper.  `active` CSS class when visible |
| `migrate-rename-syslog-empty`         | `<div>`    | Empty-state message when the source config states no syslog server |
| `migrate-rename-syslog-sections`      | `<div>`    | Container the server pane renderer (`_partials/server-rename-table.js`) clears and rebuilds |
| `migrate-rename-syslog-table`         | `<table>`  | The syslog-server rewrite table: one row per source host, in the config's order |
| `migrate-rename-syslog-server-row-<host>` | `<tr>` | One per source syslog server; `<host>` is the address or name as the config writes it.  CSS classes `has-override` / `has-drop` / `has-collision` (two hosts that become one server) |
| `migrate-rename-syslog-server-override-<host>` | `<input>` | Target address or host name.  Blank = keep; text that is no address or host name is not sent, and the field is marked `aria-invalid` |
| `migrate-rename-syslog-server-drop-<host>` | `<button>` | Inline drop / un-drop link.  A drop leaves the host out of the list |
| `migrate-rename-syslog-server-merge-<host>` | `<span>` | Advisory in the warn column: this host and another become one server, written once where the first stands.  Does not hold Apply |
| `migrate-rename-summary-syslog`       | `<span>`   | Nested sub-summary inside `migrate-rename-summary` — "Syslog: A overrides / B drops".  Only when the operator has an entry |
| `migrate-rename-rail-radius`          | `<button>` | Activates the RADIUS-server category pane.  `data-category="radius"`.  Ninth per-pane category |
| `migrate-rename-rail-radius-count`    | `<span>`   | Row-count badge on the RADIUS rail button: the source config's RADIUS servers, each host once |
| `migrate-rename-radius-pane`          | `<div>`    | RADIUS-server category pane wrapper.  `active` CSS class when visible |
| `migrate-rename-radius-note`          | `<div>`    | Standing note in the RADIUS pane: a renamed server keeps its shared secret, so the server at the new host has to hold the same one |
| `migrate-rename-radius-empty`         | `<div>`    | Empty-state message when the source config states no RADIUS server |
| `migrate-rename-radius-sections`      | `<div>`    | Container the server pane renderer (`_partials/server-rename-table.js`) clears and rebuilds |
| `migrate-rename-radius-table`         | `<table>`  | The RADIUS-server rewrite table: one row per source host, in the config's order.  Hosts only: no secret reaches the page |
| `migrate-rename-radius-server-row-<host>` | `<tr>` | One per source RADIUS server; `<host>` is the address or name as the config writes it.  CSS classes as on the syslog rows |
| `migrate-rename-radius-server-override-<host>` | `<input>` | Target address or host name.  Blank = keep; text that is no address or host name is not sent, and the field is marked `aria-invalid` |
| `migrate-rename-radius-server-drop-<host>` | `<button>` | Inline drop / un-drop link.  A drop leaves the server out, its secret with it |
| `migrate-rename-radius-server-merge-<host>` | `<span>` | Advisory in the warn column: this host and another become one server, written once where the first stands, with the first one's shared secret and ports.  Does not hold Apply |
| `migrate-rename-summary-radius`       | `<span>`   | Nested sub-summary inside `migrate-rename-summary` — "RADIUS: A overrides / B drops".  Only when the operator has an entry |
| `migrate-rename-radius-compat`        | `<div>`    | Amber target-codec compatibility banner inside the RADIUS pane.  Shows when the target codec's `unsupported_rename_categories` includes `radius` (a target that writes no RADIUS server) |
| `migrate-rename-syslog-compat`        | `<div>`    | Amber target-codec compatibility banner inside the syslog pane.  Shows when the target codec's `unsupported_rename_categories` includes `syslog` (AOS-CX, Cisco IOS-XE NETCONF stub, FortiOS, OPNsense, RouterOS and VyOS: none of them writes a syslog server) |
| `migrate-rename-rail-snmp-trap-hosts` | `<button>` | Activates the SNMP trap-host category pane.  `data-category="snmp_trap_hosts"`.  Tenth per-pane category |
| `migrate-rename-rail-snmp-trap-hosts-count` | `<span>` | Row-count badge on the trap-host rail button: the addresses the source config sends SNMP notifications to, each once |
| `migrate-rename-snmp-trap-hosts-pane` | `<div>`    | SNMP trap-host category pane wrapper.  `active` CSS class when visible |
| `migrate-rename-snmp-trap-hosts-note` | `<div>`    | Standing note in the trap-host pane: a moved address is sent what it was sent (its community or SNMPv3 user), so the receiver at the new address has to accept the same |
| `migrate-rename-snmp-trap-hosts-empty` | `<div>`   | Empty-state message when the source config sends no SNMP notification to a host |
| `migrate-rename-snmp-trap-hosts-sections` | `<div>` | Container the server pane renderer (`_partials/server-rename-table.js`) clears and rebuilds |
| `migrate-rename-snmp-trap-hosts-table` | `<table>` | The trap-host rewrite table: one row per source address, in the config's order.  Addresses only: no community or SNMPv3 secret reaches the page |
| `migrate-rename-snmp-trap-hosts-host-row-<address>` | `<tr>` | One per source trap-host address, as the config writes it (each address once: traps and informs, a community and a user at one address are one row).  CSS classes as on the syslog rows |
| `migrate-rename-snmp-trap-hosts-host-override-<address>` | `<input>` | Target IPv4 or IPv6 address.  Blank, or the row's own address spelled otherwise (leading zeros, IPv6 compression, letter case), = keep and is not sent; text that is no IP address (a host name included) is not sent, and the field is marked `aria-invalid` |
| `migrate-rename-snmp-trap-hosts-host-drop-<address>` | `<button>` | Inline drop / un-drop link.  A drop leaves out every record at the address |
| `migrate-rename-snmp-trap-hosts-host-merge-<address>` | `<span>` | Advisory in the warn column: this address and another become one, compared as the server compares them; every record of each is sent there, and a record the same in every way is written once.  Does not hold Apply |
| `migrate-rename-summary-snmp-trap-hosts` | `<span>` | Nested sub-summary inside `migrate-rename-summary` — "Trap hosts: A overrides / B drops".  Only when the operator has an entry |
| `migrate-rename-snmp-trap-hosts-compat` | `<div>`  | Amber target-codec compatibility banner inside the trap-host pane.  Shows when the target codec's `unsupported_rename_categories` includes `snmp_trap_hosts`: today OPNsense, whose SNMP plugin has no setting for a trap host |

### RESERVED for Phase 2 (transforms + deploy)

> **Aspirational — not yet shipped.**  The testids in the table below are
> reserved names for the upcoming Phase 2 work (transforms wizard, semantic
> delta banner, deploy confirmation flow).  None of these testids exist in
> any template today.  Searching the `netcanon/templates/` tree for any of
> them will return zero hits — that is expected.
>
> They are listed here so the Phase 2 implementation lands with stable
> selectors that match the rest of the migrate-page naming convention.  Do
> not write E2E tests against these names until the corresponding template
> elements exist; the tests will fail.

| `data-testid` (planned)               | Purpose |
|---------------------------------------|---------|
| `migrate-transforms-list`             | Container for applied transforms |
| `migrate-add-transform-btn`           | Open transform wizard |
| `migrate-semantic-delta-banner`       | Summary of `XPathDelta` list above the textual diff |
| `migrate-semantic-delta-item`         | One row per `XPathDelta` |
| `migrate-deploy-btn`                  | Initiate deploy (disabled while validation is blocked) |
| `migrate-confirm-deploy-btn`          | Inline "Yes, deploy now" confirmation |

Note: the rendered-output review step reuses the existing `/configs/{L}/vs/{R}`
diff page — no `migrate-diff-viewer` testid is needed.

---

## Sanitize page (`/sanitize`)

PII-redaction workbench.  Pick a source vendor, paste or select a stored
config, submit to `POST /api/v1/sanitize`.  The page makes the sanitize
call **twice, in turn** when dry-run is unchecked — first with
`dry_run=true` for the audit table, and when that has answered with
`dry_run=false` for the sanitized text — so the operator sees both views
from one submit.  Never both at once: each is a whole parse and render
of the same config (`tests/e2e/test_config_limits_e2e.py` reads the
order of the requests the page makes).
When dry-run is checked, only the audit fires and the output section
hides.  Mirrors the migrate page's input-mode pattern; testid prefix
is `sanitize-` everywhere.

### Form + result testids

| `data-testid`                       | Element     | Notes |
|-------------------------------------|-------------|-------|
| `nav-sanitize`                      | `<a>`       | Top-nav link, `active` when on `/sanitize` |
| `sanitize-safety-note`              | `<div>`     | Static safety-banner note rendered above the form; explains that the sanitiser strips PII before the payload is composed for a bug report.  Class `san-banner-info` |
| `sanitize-form`                     | `<form>`    | Outer form; submit triggers the dual-fetch flow described above |
| `sanitize-source-select`            | `<select>`  | Source vendor; populated client-side via `GET /api/v1/migration/adapters` (shared with migrate page) |
| `sanitize-input-mode`               | `<div>`     | Radio-group container |
| `sanitize-input-mode-raw`           | `<input type="radio">` | Radio: paste raw text |
| `sanitize-input-mode-filename`      | `<input type="radio">` | Radio: pick a stored config |
| `sanitize-raw-wrap`                 | `<div>`     | Wrapper around the textarea; hidden when filename mode is active |
| `sanitize-raw-input`                | `<textarea>` | Config text input — synthesised as a multipart File on submit (matches migrate.html's pattern) |
| `sanitize-filename-wrap`            | `<div>`     | Wrapper around the stored-config dropdown |
| `sanitize-filename-select`          | `<select>`  | Options are existing ConfigRecord filenames |
| `sanitize-dry-run-checkbox`         | `<input type="checkbox">` | When checked, only the audit fires (no sanitized output rendered) |
| `sanitize-submit-btn`               | `<button type="submit">` | Runs the sanitization |
| `sanitize-refusal`                  | `<div role="alert">` | Not interactive.  Hidden until the server answers 413 — an upload over the byte cap, or a config past a config size limit (`NETCANON_CONFIG_LIMITS`) — or 503: a server set to work on one config at a time was busy with another for as long as a request may wait.  Holds the server's sentence (what was large, how large, the limit; or that it was busy, and to send it again) and stays until the next submit; every other failure is a `toast`.  Class `san-banner-refused` |
| `sanitize-result`                   | `<div>`     | Hidden container for everything below; revealed after first result |
| `sanitize-earlier-result`           | `<div role="status">` | Not interactive.  Shown when a request failed and an earlier result is still on the page; `sanitize-copy-btn` and `sanitize-download-btn` are disabled until a request succeeds |
| `sanitize-status-summary`           | `<div>`     | "Sanitized in {ms}ms — N redaction(s) applied" |
| `sanitize-stats`                    | `<div>`     | Per-category counter strip; contains one `sanitize-counter-{category}` `<span>` per category present |
| `sanitize-counter-{category}`       | `<span>`    | Per-category counter (e.g. `sanitize-counter-ipv4-public`).  Renders the operator-readable label + count.  Categories: `hostname`, `domain`, `ipv4-public`, `interface-description`, `local-user-hash`, `snmp-community`, `snmpv3-auth`, `snmpv3-priv`, `radius-shared-secret`, `tier3-stripped` |
| `sanitize-output-section`           | `<section>` | Wrapper for the rendered-output block; hidden when dry-run is checked |
| `sanitize-output`                   | `<pre>`     | Sanitized config text |
| `sanitize-copy-btn`                 | `<button>`  | Copies the sanitized text to the clipboard |
| `sanitize-download-btn`             | `<button>`  | Downloads the sanitized text as a file; filename derives from the source filename (with `.sanitized` injected) or `<source_vendor>.sanitized.<ts>.txt` for raw-paste |
| `sanitize-audit-section`            | `<section>` | Wrapper for the substitution audit `<details>` |
| `sanitize-audit-count`              | `<span>`    | "N redactions" chip in the audit summary line |
| `sanitize-audit-table`              | `<table>`   | Per-row breakdown: category, field, original, redacted |
| `sanitize-audit-row`                | `<tr>`      | One per substitution; also carries `data-category` attribute |

### Why dual-fetch on submit

The sanitize API returns one of two shapes depending on `dry_run` —
`text/plain` (sanitized config) or `application/json` (substitution
audit).  Operators consistently want both views: *what changed* AND
*the final text*.  Round-6 Phase-3 chose two fetches on one submit
(Option B in the design doc) over a single API call + audit-only
trade-off so the operator never has to submit twice for the
common case.  The two were first sent at once; they are sent in
turn, because two at once hold the config in memory twice over.

---

## See also

- [`README.md`](README.md) — test-suite layout, markers, mocking strategy
- [`../ARCHITECTURE.md`](../ARCHITECTURE.md) — four-layer design and template organisation
- [`../AGENTS.md`](../AGENTS.md) — selectors discipline (every interactive element carries a `data-testid`)

