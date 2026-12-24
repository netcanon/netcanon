# Netcanon — Contributor Directives

These directives govern all development in this repository.  Follow them in
every session without being asked.

**Project orientation:** if this is your first read, also skim
[`README.md`](README.md) for the quickstart and
[`ARCHITECTURE.md`](ARCHITECTURE.md) for the 4-layer design.
[`CHANGELOG.md`](CHANGELOG.md) is the authoritative current-state
shipping log; [`translator-plans.txt`](translator-plans.txt) is the
slower-changing architectural sketch (most R / GAP / Phase items
now `[SHIPPED]`).  [`tests/fixtures/real/RESULTS.md`](tests/fixtures/real/RESULTS.md)
tracks per-codec certification state.

---

## Two concerns, one FastAPI app

Netcanon handles two independent (but co-hosted) concerns:

1. **Backup** — `netcanon/collectors/` + `netcanon/api/routes/backups.py`.
   Pulls raw `running-config` (or vendor equivalent) from devices over
   SSH (Netmiko or Paramiko) and stores in `configs/<host>.<ext>`.  Mocked in
   tests at a single entry point: `get_collector`.
2. **Migration** — `netcanon/migration/`.  Translates a stored backup
   from one vendor's native config to another through a shared
   `CanonicalIntent` tree.  Per-vendor codecs under
   `netcanon/migration/codecs/` — see
   [`netcanon/migration/codecs/README.md`](netcanon/migration/codecs/README.md)
   for authorship guide.

A change to one concern rarely touches the other.  When in doubt about
where code belongs, ask: "does this fetch bytes off a device?" → backup.
"Does this translate canonical representation?" → migration.

---

## Parallel Platform Development

Netcanon ships on two platforms.  Both must always be kept at feature parity.

| Platform | Package | Entry point |
|----------|---------|-------------|
| Web (browser) | `netcanon/` | `uvicorn netcanon.main:app` |
| Desktop (Windows) | `netcanon_desktop/` | `python -m netcanon_desktop` |

**Distribution variants — NOT separate platforms.**  Docker
(`registry.gitlab.com/netcanon/netcanon`, signed, + the
`docker.io/netcanon/netcanon` mirror; `ghcr.io/netcanon/netcanon`
carries releases up to 0.7.7), `pip install netcanon`, and the Windows MSI are
all distribution methods, not platforms.  Docker and pip both produce
a **web-platform** install (the container's entrypoint is
`netcanon serve`, which starts uvicorn on `netcanon.main:app` — the same
application as host-installed web; under the `small` config limits
`netcanon serve` also asks the system to end connections nobody reads,
which a server started as `uvicorn netcanon.main:app` does not have);
the MSI produces a **desktop-platform** install.  None of them require
their own parity test row; a feature that lands on the web platform
automatically reaches Docker + pip users on the next release tag.
The doc-sync table below has a "packaging / distribution workflow
changes" row covering edits to `Dockerfile`, the publish workflows,
and the supply-chain attestation surfaces.

**Rule:** whenever a functional feature is added or changed on one platform, the
equivalent must be implemented on the other platform in the same commit (or the
same branch, if it spans multiple commits).  Never leave one platform behind.

This applies to:
- New API endpoints
- New UI pages or views
- New device definition schema fields
- New collector strategies
- New storage backends
- New application settings that affect behaviour

---

## Platform-Specific Exceptions

The following are intentionally platform-specific and do **not** require
cross-platform equivalents:

**Desktop only**
- System tray icon (Show / Preferences… / Open configs folder / Quit menu)
- MSI installer, Start Menu shortcut, taskbar pinning
- Embedded WebView window management (hide-to-tray on close, restore on show)
- Native window chrome (title bar, window icon via `.ico`)
- `setup_desktop.py` build script and `netcanon_desktop/` package
- **Open in text editor** (`config-open-btn`, `POST /api/v1/configs/{filename}/open`) —
  calls `os.startfile()` on the local filesystem.  Only meaningful when the server runs
  on the same machine as the user.  Enabled via `Settings.open_in_editor = True` in
  `netcanon_desktop/settings.py`.  The web platform equivalent is the existing
  **View** button (`config-view-link`) which renders the file in the browser.
- **Preferences dialog** (`netcanon_desktop/preferences_dialog.py`) — operator-
  configurable paths (configs / definitions / data dir), embedded-server port,
  the config size limit (the twin of `NETCANON_CONFIG_LIMITS`), the backup
  jobs kept on disk (the twin of `NETCANON_MAX_DISK_JOBS`), and toggles.
  Persisted to `%APPDATA%\Netcanon\preferences.json`.  Equivalent
  to the web platform's `NETCANON_*` env-var / `.env` configuration surface;
  desktop operators have no shell-level knob, so the dialog is the equivalent
  affordance.  PySide6 widgets carry `setObjectName()` IDs following the
  `pref-dialog-<field>-<action>` convention (the desktop equivalent of
  `data-testid` since Qt has no native test-id attribute).
- **Single-instance enforcement** (`netcanon_desktop/single_instance.py`) —
  Windows named mutex (`Global\NetcanonSingleInstance_v1`) refuses to launch a
  second copy.  Without this guard the duplicate process fails to bind the
  embedded server's TCP port and surfaces as a confusing fatal-error MessageBox;
  the friendly "already running" hint is much more discoverable.  No-op on
  non-Windows platforms.

**Web only**
- Interactive Swagger API docs at `/docs` — the web browser opens this freely;
  it is accessible from the desktop too but not surfaced in the desktop UI
- `--host` / `--port` flags for public network binding — the desktop always
  binds on `127.0.0.1` with a fixed internal port and is never exposed on LAN

**Deliberately omitted (preventive)**

The following are explicitly OUT OF SCOPE for the desktop platform.  They
are listed here so a future contributor doesn't add them speculatively
without an explicit product decision to reverse the call:

- **Telemetry / usage analytics** — no phone-home, no opt-in tracking.
  The desktop is a single-user local utility; analytics would add no
  product value and would surprise privacy-conscious operators.
- **Auto-update** — updates are delivered via fresh MSI download +
  reinstall.  Auto-update would require a code-signing infrastructure
  and persistent background scheduler we deliberately don't ship.
- **File associations** — no `.cfg` → Netcanon handler.  Operators
  open files via the in-app **View** / **Open in editor** affordances
  rather than from File Explorer.
- **Crash reporting** — fatal errors surface via MessageBoxW and the
  log file under `%APPDATA%\Netcanon\netcanon.log`; users can attach
  the log to a bug report.  No automatic crash uploads.

---

## Feature Parity Checklist

When adding a feature, verify all of the following before committing:

- [ ] `netcanon/` — new route, service logic, or model implemented
- [ ] `netcanon/templates/` — new template has `data-testid` on every
      interactive element (buttons, inputs, links, table rows)
- [ ] `netcanon_desktop/` — any new server behaviour is exercised through
      the embedded server (pure UI pages require no extra desktop work)
- [ ] `tests/unit/` — pure-function tests cover new logic
- [ ] `tests/integration/` — API-level tests cover new endpoints
- [ ] `tests/e2e/` — Playwright tests cover new UI flows (web platform)
- [ ] `tests/desktop/` — new desktop behaviour (`netcanon_desktop/`,
      `setup_desktop.py`) mocked and tested.  Server behaviour is
      tested in `tests/integration/`: the embedded server serves the
      same app, and `test_installed_layout_desktop.py` starts it as
      installed.  A file the installed app reads at run time goes in
      the build script's `include_files`, which that test lays out

---

## Documentation Sync Checklist

Code and docs drift silently — the only reliable defence is to treat
docs as part of the definition of "done".  When you change something,
update its documentation in the SAME commit, not a follow-up.  The
mapping below is concrete; audit every applicable row before you run
`git commit`.

| If you change / add … | Then touch … |
|---|---|
| A new interactive HTML element (button, input, link, row, `<select>`, `<option>` inside a form) | `tests/testid_reference.md` — document the new `data-testid` in the appropriate page section.  **Self-check:** run `grep -r 'data-testid="<new-id>"' tests/testid_reference.md` before committing; if it returns nothing, you haven't done the update. |
| A new Jinja partial (`templates/_partials/<name>.js`) | The file-level comment block in the parent template (e.g. `migrate.html`'s "Contents map" comment) **and** the "Template organisation" section of `ARCHITECTURE.md` if the partial introduces a new pattern |
| A new file under `netcanon/templates/` with a non-`.html` extension OR in a new subdirectory not covered by the existing globs | `pyproject.toml` `[tool.setuptools.package-data]` — extend the `netcanon = [...]` list with a glob covering the new pattern (e.g. `templates/_partials/*.js`, `templates/_components/*.svg`).  Editable installs (`pip install -e`) hide this because they import from the source tree directly; production wheels do not.  Missing template files in the wheel result in `jinja2.exceptions.TemplateNotFound` 500-on-render at runtime — the bug that broke v0.1.0-rc1 / rc2.  The CI `docker-build-smoke` job catches dashboard-rendering regressions of this class but only for the dashboard page; if your new pattern only affects a different page, also add a smoke-test step that visits that page. |
| A new codec under `netcanon/migration/codecs/<vendor>/` | `netcanon/migration/codecs/README.md` — update the "Shape of a codec" codec count + wire-format table; add the vendor to `ARCHITECTURE.md` if it's a new wire-format class.  And state `port_names_case_sensitive` in the codec's own class body (there is no safe default; see the Hard Rule on port names) — `test_the_codecs_say_which_they_are` in `tests/unit/migration/test_run_plan_with_models.py` fails for a public codec that leaves it to the base class.  Set `ports_keep_a_factory_name = True` ONLY if its parser records a factory name beside a port's own; every other codec leaves it to the base class (`test_the_flag_is_what_the_captures_show` in `tests/unit/migration/test_port_name_universe.py` fails for a codec whose captures and flag disagree).  And say what a trunk that states no allowed list carries on the platform: a row in `TRUNK_THAT_STATES_NO_LIST` (`netcanon/migration/codecs/_helpers.py`), which the parser fills an unstated list from — through `TrunksByName`, which keeps what an interface states by its name, so that a stanza met twice is one interface and only a port that SAYS it is a trunk is given the default — or — if the platform has no allowed list, or the parser reads none — the codec's name and the reason in `NO_ALLOWED_LIST` in `tests/unit/migration/test_a_trunk_says_none_nothing_or_all.py`.  `test_each_codec_is_in_the_table_or_named` fails for a public codec that is in neither (see the Hard Rule on "not stated").  And say what its interface `mtu` counts beyond the payload: a row in `MTU_BEYOND_THE_PAYLOAD` (`codecs/_helpers.py`), with the vendor's sentence in `docs/vendor-references/cisco_iosxe_cli_to_juniper_junos/mtu.md`, or the codec's name and reason in `NO_INTERFACE_MTU` in `tests/unit/migration/test_an_mtu_counts_the_payload.py`, which fails for a public codec that is in neither (see the Hard Rule on what a number counts).  And say what it does with an IP MTU of its own (`ip_mtu`): reads and writes its statement, writes it as its one `mtu` (`one_mtu_written`), or is named in `_SAID_LOST` in `tests/unit/migration/test_an_ip_mtu_of_its_own.py` with its matrix saying so -- that test fails for a public codec that is in none.  And say whether its VLAN has only a name: `vlans_have_only_a_name = True` where the platform writes one label for a VLAN, so that a label the tree holds as a VLAN's description is written as its name (`_vlan_labels.py`), or the codec's name and the reason in `NOT_NAME_ONLY` in `tests/unit/migration/test_a_vlan_label_is_its_name.py` -- `test_each_public_codec_is_a_target_or_named` fails for a public codec that is in neither.  And say what distance a static route that states none is at on the platform: a row in `ROUTE_THAT_STATES_NO_DISTANCE` (`netcanon/migration/_route_distances.py`) with the vendor's sentence beside it, `NOT_ESTABLISHED` where no vendor page states it, or the codec's name and reason in `NO_DISTANCE` in `tests/unit/migration/test_a_route_keeps_its_distance.py` -- `test_each_codec_is_in_the_table_or_named` there fails for a public codec that is in neither.  And say what a VRRP group that states no version runs: a row in `VRRP_VERSION_NOT_STATED` (`codecs/_helpers.py`) with the vendor's sentence above it, `None` where no vendor page that could be read states it, or -- where its parser makes no VRRP group -- the codec's name and reason in `NOT_IN_THE_TABLE` in `tests/unit/migration/test_vrrp_version_not_stated.py`, which fails for a public codec that is in neither.  A codec that declares the `vendor_id` of another is one PLATFORM with it: a name the port translator leaves between the two is taken for the platform's own and holds no job.  `test_which_codecs_are_one_platform` in `tests/unit/migration/test_run_plan_checked_names.py` pins the pairs and fails for a new one until it is added there |
| A new module inside an existing codec (e.g. `port_names.py`, `vlan_heuristics.py`, `_svi_absorption.py`) | `netcanon/migration/codecs/README.md` "Shape of a codec" section (its module tree) if the pattern is worth propagating to other codecs |
| A new target-profile YAML under `netcanon/definitions/library/target_profiles/` | (1) Per-profile unit test in `tests/unit/migration/test_target_profile_shipped.py` asserting exact port-name list + count (regression guard against copy-paste mistakes).  (2) Provenance per [`docs/adding-a-target-profile.md`](docs/adding-a-target-profile.md) §4: `deployment_state` whenever `stacking` is set, `evidence` + `evidence_ref`, and the key added to the pinned set for its grade in `tests/unit/migration/test_target_profile_evidence.py` — `CAPTURE_MODEL_MARKER` (with a line only a capture of that model contains), `EXPECTED_VENDOR_DOC_GRADED`, or `KNOWN_DOUBTFUL`.  The sets are compared for equality with what the YAMLs declare, so a graded profile that skips this fails CI |
| A new or changed model-family YAML under `netcanon/definitions/library/model_families/` (a family, a model, a mode, a module) | Per [`docs/adding-a-device-model.md`](docs/adding-a-device-model.md): (1) the hand-typed `(access names, uplink names)` entry for every model × mode × module combination in `EXPECTED_INVENTORIES` in `tests/unit/migration/test_device_models_shipped.py` — the test fails for any shipped combination that is not pinned; (2) each part number in `EXPECTED_PART_NUMBERS`, and a part graded `inferred` in `KNOWN_INFERRED_PARTS`, in the same file; (3) a `captures:` claim if a committed capture of that exact model exists AND names every port of it, mirrored whole in `EXPECTED_CLAIMS` and listed in `PROVEN_CAPTURE_CLAIMS` in `netcanon/migration/device_models.py` — a claim not in that list grants nothing (never grade a part `capture`; the schema refuses it); (4) the pair in `PROFILE_AGREES_WITH` if a flat target profile describes the same device.  Port groups go in port-NUMBER order, not left-to-right on the faceplate.  Write every `ref` so it stands on its own — it is served to API clients, who cannot read a legend in a YAML comment |
| A new deployment detector in `_detectors()` (`netcanon/migration/deployment_detect.py`), or a change to one | The detector lives beside the vendor's codec (`deployment_detect.py`) and reads what a config STATES — part numbers, member ids, modules — never a model inferred from port names.  It reads text nobody vouches for: anchor every pattern to a line, bound what it takes, apply none to a fragment another matched unless that fragment is itself bounded, and say in the notes what was left out or chosen — a few member numbers and a count, never every one.  A detection with no members puts the REASON first in its notes: a proposal with no deployment shows its first note as why.  Name the vendor's codec in `_CODEC_OF` in `tests/unit/migration/test_deployment_detect.py` — the tests that walk every detector (the cross-check against that vendor's capture claims, the text made to be slow, the factory-name guard) fail until it is there.  Tests in that module over every stanza form the vendor documents and over the committed captures; the "what the lines do not prove" notes; no MAC or serial in the evidence lines.  `docs/CAPABILITIES.md` § G names the vendors detection reads; `SECURITY.md` "Input Validation — Device Declarations" lists the detector's file |
| A new naming rule in `_naming_rules()` (`netcanon/migration/device_models.py`), or a change to one | The rule itself lives beside the vendor's codec; give it the set of roles it can name (a role it cannot name is refused at load).  Tests against the vendor's own printed examples, including one whose member number is not 1, in `tests/unit/migration/test_device_models.py`; `ARCHITECTURE.md` "Device models and inventories" if the rule introduces a new idea (a lane, a per-group prefix) |
| A new place that turns a token into many entries (a range, a keyword for "every", a platform default that stands for a list, a product of two lists), or a new loop over config lines, in any module under `netcanon/migration/` | Charge it before the entries are made (`limits.charge`) and put the loop through `limits.ticked` -- the Hard Rule on counting has the three parts.  A `range(...)`, a slice of `VLAN_IDS` or a `vlan_id_run(...)` under `codecs/` goes in `RUNS_OF_ENTRIES` in `tests/unit/migration/test_limits.py` with its answer; a text that is refused BEFORE it is made goes in that module's `WIDE` (for a VLAN id list) or gets a test beside the others; `netcanon/migration/codecs/README.md` "Adding a codec" step 4 |
| A new limit, a changed number, or a new kind in `netcanon/migration/limits.py` | The tables in [`SECURITY.md`](SECURITY.md) "Input Validation — Config Text" and [`docs/CAPABILITIES.md`](docs/CAPABILITIES.md) § H (`tests/unit/test_limits_docs_truth.py` fails until they agree); [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) "The job says `refused:`" for a new kind; `Refusal.limit` in `netcanon/models/migration.py`; and for `small`, a measurement in a container shaped like a demo instance, recorded in [`docs/demo-plan/07-budget.md`](docs/demo-plan/07-budget.md) |
| A new handler that takes config text (a `raw_text` body field, an upload) | Open the SERVER's scope with the server's setting and the request's answer (`with server_scope(request_limits(request), answer=request_answer(request)):`) -- it takes the request's turn where the limits say how many work at once -- and answer a `LimitExceeded` in words, the one raised where the scope is opened included (the request did not get a turn: `refusal_as_http`, or the job `run_translation` makes); add the path to `READS_CONFIG_TEXT` in `_migration_helpers.py` -- a request is counted by its method and path when its headers arrive, before its body is read, and a handler that is not there has every body read first -- and to `TAKES_CONFIG_TEXT` in `tests/integration/test_config_limits_api.py`, which finds such handlers by what they take and fails until the new one is there, is counted at its arrival, takes its turn and answers "busy" in words.  A handler that returns a job returns `job_answer(job, response)`, never the job |
| A new job-running migration handler in `netcanon/api/routes/migration.py` | Dispatch through `_migration_helpers.run_translation`, never the pipeline directly, and add the path to the parametrised endpoint tests in `tests/integration/test_migration_models_api.py` (`test_every_plan_endpoint_renders_the_same_port_names`, `test_the_operators_port_map_applies_on_every_plan_endpoint`, `test_acknowledged_drops_clear_partial_on_every_plan_endpoint`, and — by adding it to `_PLAN_PATHS` — the tests of a request that declares no devices: `TestPortNamesWithNoDevices`, `TestABlankTarget`, `TestForceOnEveryPlanEndpoint`) — otherwise the same request body renders different port names, or stays `partial` after the operator has decided every port, depending on which endpoint it is posted to.  The first of those alone cannot see it: it posts no port map.  A handler passes its own category map and nothing for ports: `run_translation` takes the port map from the body on every endpoint, since an entry there is what settles a job that is `partial` for its port names.  A blank target in that map is refused where the request is read (`MigrationPlanRequest`), so a new endpoint that takes another body has to refuse it too |
| A target-profile gains `modules:` (migrates to module-variant shape) | Add its `{vendor}/{model}` key to the canonical allowlist at `tests/fixtures/module_variants.py`.  Both the unit-tier and integration-tier tests import from there; a CI-guard (`test_module_variant_allowlist_shared_with_integration_tier`) enforces the single-source invariant so no manual sync is required. |
| A new canonical field on `CanonicalIntent` / `CanonicalInterface` / etc. | `docs/adding-a-canonical-field.md` — the MTU wire-through is the reference worked example.  A field that holds a PORT NAME also goes in `_swept_names` (see the Hard Rule on port names), and — where the config only REFERS to an interface there, as a route does — in `_only_referred_to` in `netcanon/migration/canonical/port_names.py`.  A name the translator cannot read holds the job in either place; left out of that function, the field's names are taken for names the config configures, and a unit of one sent with no tag is listed as well, which is the side that says more.  And a field the walker yields needs a probe in `PROBES` in `tests/unit/migration/test_a_supported_path_is_written.py` (`test_the_probes_hold_every_walkable_path` fails until it has one), its record in that module's `OWNER`, and — on every codec whose render does not write it — a line in that codec's `_NOT_RENDERED` or `_DROPPED` (see the Hard Rule on what a matrix calls supported) |
| A new route, endpoint, or public function in a module whose top-of-file docstring enumerates contents (e.g. `netcanon/api/routes/migration.py`, `netcanon/services/migration_pipeline.py`) | The module docstring itself — if it lists endpoints / phases / public surface, your addition changes that list.  "Phase 2 *will* add …" comments become lies the instant Phase 2 lands.  Module docstrings that describe *intent* rather than *inventory* are unaffected. |
| A new hard rule / cross-cutting invariant surfaced by a bug | This file (`AGENTS.md`) — add to the "Hard Rules (Never Break)" section the rule's statement and what checks it, last (`Check:`, the tests by path, or "no automated check" in those words).  When there is more to say than a few lines -- the failure that made the rule, what hid it, its corollaries -- that goes on a page of its own under [`docs/hard-rules/`](docs/hard-rules/README.md), linked from the rule (`History:`).  What a later bug teaches about an existing rule goes on its page.  `tests/unit/test_the_rules_link_their_history.py` checks every link and every path a `Check:` names, that every rule ends with a `Check:`, that each page states what its rule states, and that a rule with no page stays short |
| A codec is promoted to `best_effort` or `certified` | `tests/fixtures/real/RESULTS.md` — update the coverage matrix and certification decision; ARCHITECTURE.md's cert paragraph intentionally defers to RESULTS.md as source of truth |
| A new real-capture fixture under `tests/fixtures/real/<vendor>/` | (1) `tests/fixtures/real/NOTICE.md` — provenance + attribution row; (2) `tests/fixtures/real/RESULTS.md` — per-codec coverage matrix row + Summary table count refresh; (3) `tests/fixtures/real/WANTED.md` — "Current corpus snapshot" count if the new fixture changes it (`tests/unit/test_fixture_counts_docs_truth.py` fails until these two counts and the NOTICE.md row agree with the directory); (4) `docs/vendors/<vendor>.md` — fixtures-section enumeration (if the new fixture exercises a notable grammar surface — e.g. a new VRRP form, a new EVPN type, the first MSI-build example); (5) the pinned table `_MOVES` in `tests/unit/migration/test_run_plan_checked_names.py` when a job of the new capture, onto any codec, is `partial` for its port names where the validation report alone would have passed it, and `_STANDS` beside it when the translator leaves a name of the capture that is not listed because it is the target's own — the test fails with the numbers it found; for `_STANDS`, read the line of the output the name is on before changing the table.  Item (4) is here because fixtures have landed in NOTICE/RESULTS without reaching their vendor page. |
| A new pytest marker in `pyproject.toml` (`[tool.pytest.ini_options] markers = [...]`) or a new conftest fixture that meaningfully changes how a whole test tier runs | `tests/README.md` — the markers table and/or the "Running Tests" section.  Markers without doc entries are invisible to contributors running `pytest -m <name>`. |
| A file-tree listing or "contents map" in any doc (`ARCHITECTURE.md` partial inventories, `definitions.html` header comment, sub-README directory trees) | Either update the listing in the same commit as the new file, OR convert the listing to a pointer ("see `netcanon/templates/_partials/` for the current set").  Exhaustive inventories that enumerate every file become a maintenance tax — prefer one-line pointers unless the enumeration carries load-bearing explanation. |
| A fourth or subsequent commit shipping pieces of the *same* new conceptual subsystem (e.g. target profiles, module variants, per-pane overrides, cross-mesh validation) | `ARCHITECTURE.md` — at the Nth commit of a thematic series, ask: "does the architecture doc have a section describing this concept, or only the piecemeal mechanics?"  If the concept is absent, add a short section in that same commit.  N is a judgement call but 3-5 commits is the rough threshold. |
| A function gains a new parameter or changes return shape | Its docstring (Google-style sections for Args / Returns / Raises) |
| A pipeline-stage signature (anywhere in `migration_pipeline.py`) | **DON'T.**  These are frozen (see Hard Rules).  Add a NEW function instead; the module docstring tracks which are frozen |
| The module-variant schema gets a new field on `TargetProfile` / `TargetModule` | The class docstring in `netcanon/migration/target_profiles.py` — it includes a worked YAML example that must stay accurate |
| In-file references like "see commit abc1234" in a partial or module comment | Fine to include for load-bearing rationale; don't rely on them for discoverability — put the same info in a nearby README if other contributors need it |
| A new CSS colour added to `base.html` (or any template's `<style>` block) | Use `var(--token)` referencing the theme-token set at the top of `base.html`'s `<style>` block.  Add a new token to BOTH the `:root` (light) and `[data-theme="dark"]` (dark) blocks if no existing token fits — a new raw hex that only works in light mode WILL look wrong in dark mode.  Text in a feedback colour takes a `--feedback-*-text` token, never the raw `--badge-*-fg` (`tests/unit/test_text_on_a_tint.py` fails for one).  See ARCHITECTURE.md "Theming (unified design language)" for the rules that keep the pattern robust |
| A capability-matrix change on a codec (xpath flips between supported / lossy / unsupported) | The matching expectation YAML under `tests/fixtures/cross_vendor_expectations/` for every pair the codec participates in, AND a regen commit for `CROSS_MESH_RESULTS.md` + `PHASE4_RECONCILIATION.md` + `latest.json` (run `python tools/run_full_mesh.py --matrix` followed by `python tools/run_phase4_reconciliation.py --write-baseline` — the `--write-baseline` flag is REQUIRED to overwrite the committed `latest.json` + `PHASE4_RECONCILIATION.md`; a bare run writes only the gitignored timestamped archive so inspecting drift never silently moves the ratchet), and `python tools/refresh_measured_counts.py --write` where a pair's note gives a count the run has moved (`test_the_counts_a_pairs_notes_give_are_the_runs` fails until it is run; a sentence it names as untrue whatever its numbers is rewritten by hand, and the reason of each count whose drifted cells move to or from 0 is read again).  A path the render stops writing goes in the codec's `_NOT_RENDERED` or `_DROPPED` (`tests/unit/migration/test_a_supported_path_is_written.py` fails until it is there), and a path it starts to write comes out of them by hand (the test asks nothing of a path not called supported); a pin in its `KNOWN_OPEN` that a change mends fails until it is taken out |
| A user-facing feature ships or changes (new codec, capability-matrix delta, sanitization rule, CLI subcommand, HTTP endpoint, supported-vendor list change, UI behaviour change) | The operator-facing docs that describe it: per-vendor page under [`docs/vendors/<vendor>.md`](docs/vendors/) (if vendor-specific), [`docs/CAPABILITIES.md`](docs/CAPABILITIES.md) (if capability-matrix delta), [`BUG_REPORTING.md`](BUG_REPORTING.md) (if the sanitiser / submission flow changes), [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) (if a new failure mode), [`docs/HOW_WE_TEST.md`](docs/HOW_WE_TEST.md) (if a new test layer or audit category).  Operator-facing prose drifts faster than code; "the docs lied to me" is the failure mode this row prevents and the matrix-honesty discipline depends on |
| A new variance class added to `tools/run_phase4_reconciliation.py` | `ARCHITECTURE.md` "Cross-mesh fidelity audit harness" subsection — the bullet list of variance classes is exhaustive, not illustrative; missing entries become drift |
| A new backup-side device definition under `netcanon/definitions/library/<vendor>/<os>/<ver>.yaml` | Per-vendor unit definition test under `tests/unit/definitions/` and per-vendor integration test (each pinning schema, probe regexes, codec round-trip; the integration test also asks the API for the definition by its key).  No desktop test: the embedded server serves the same app, and `tests/desktop/test_installed_layout_desktop.py` serves every shipped definition from the installed layout.  See BD-Aruba (`7b3d7ed`) / BD-Junos (`271f196`) / BD-Arista (`a5441b9`) for the recipe; the desktop tests those commits added are retired |
| Render-side codec changes touching field xpaths the matrix declares as `supported` | After landing the code change, regen the cross-mesh artefacts (`CROSS_MESH_RESULTS.md` + `PHASE4_RECONCILIATION.md`) in a separate commit so the diff narrates "codec change" → "matrix delta" cleanly |
| A codec change affects translation behaviour for a pair covered by [`tools/demo.py`](tools/demo.py) (current pairs: `cisco_iosxe_cli` ↔ `juniper_junos`, `fortigate_cli` ↔ `mikrotik_routeros`, `aruba_aoss` ↔ `arista_eos`, `cisco_nxos` ↔ `dell_os10`) | Re-run `python tools/demo.py --pair <affected>` to verify the embedded synthetic config still translates cleanly.  If the rendered output's *shape* changed (added / dropped / reformatted lines that operators see), update the embedded source in `netcanon/tools/demo.py` to match what the codec now models, and update the paired walkthrough at [`docs/walkthroughs/<source>_to_<target>.md`](docs/walkthroughs/) — specifically the "What Netcanon does for you", "Tier-3 boundary", and "Manual review checklist" sections.  Operators reading the walkthrough should see what's new, what's gone, and what they should re-verify on devices already migrated under the previous wave's behaviour.  `TestTheWalkthroughExcerpts` in `tests/unit/tools/test_demo.py` holds every block a walkthrough shows to its scenario's printout (one under "Actual demo output:" as printed, any other an excerpt of one section, a line that begins `...` for lines left out), so a change that moves the printout fails until the blocks follow; the prose around them is still read by hand |
| A new codec ships that opens a narratively-distinct translation pair (different paradigm, different scope, or different operator workflow vs the existing four scenarios) | Add a new scenario to `netcanon/tools/demo.py` (`SCENARIOS` dict) AND a paired walkthrough at `docs/walkthroughs/<source>_to_<target>.md` in the same wave.  Update [`docs/walkthroughs/README.md`](docs/walkthroughs/README.md)'s table.  The 30-second "show me what this does" path Phase 4 established only stays valuable if the demo set keeps pace with the codec set |
| A change to the canonical model (`netcanon/migration/canonical/intent.py`) that adds a field demos *should* exercise | Update at least one `netcanon/tools/demo.py` scenario's embedded synthetic config to include the new field, so the demo output visibly shows the new translation surface.  Without this, operators running the demo see translations that look like they did before the canonical-field landed — the "show me what's new" surface goes stale |
| A demo-scenario change alters the rendered OUTPUT of `demo --pair cisco__junos` or `demo --pair aruba__arista` (the two landing-page hero pairs) | Regenerate the hero panes in [`site/index.html`](site/index.html) from the real command output AND re-author `site/og.png` as a crop of the default pane with the Tier-3 banner visible.  The landing page prints "this pane is the unedited output of" above a reproduce command — that sentence is only true while the panes track the scenarios.  `TestTheLandingPagePanes` in `tests/unit/tools/test_demo.py` holds each pane -- its input, its output, its advisories and its Tier-3 list -- to what `netcanon demo` prints from the source tree, so a change that moves the printout fails until the panes follow.  Whether the released image prints the same is asked at every product tag, by the release leg's `printed-commands` job: it runs the page's commands against the image that tag has just published, with the page of the same tag's tree (`tests/unit/test_printed_commands_job.py` holds the job to the page's own text, so a new command on the page fails there until the job runs it).  It reports and gates nothing, and it does not see a page published from another tree: before publishing one between two releases, run the printed commands against the released image |
| A packaging / distribution workflow change (`Dockerfile`, `.dockerignore`, `.gitlab-ci.yml` (the release pipeline), base-image bump, action-version bump, registry namespace change, signing / SBOM / attestation surface change, **new supply-chain integrity control such as a scanner, signing tool, allowlist, or workflow-hardening control**) | (1) [`SECURITY.md`](SECURITY.md) — verify every item in its own [§ "Updating This Document"](SECURITY.md#updating-this-document) trigger list: new dependency with security relevance → Dependency Supply Chain table; new untrusted-input handling → Input Validation section; new redaction category → Sanitiser section; new supply-chain integrity control → Supply-Chain Integrity section + Distribution channels sub-table.  Round-tripping SECURITY.md after release is the most common drift class — the v0.1.2 audit (`docs/docs-audit/2026-05-21/`) found 3 of 7 triggers met without SECURITY.md being updated.  (2) [`docs/IDENTITY.md`](docs/IDENTITY.md) "Distribution surfaces" table — every registry / namespace change has to update this canonical inventory.  (3) [`README.md`](README.md) Install section — Docker / pip / MSI examples have to match what the release pipeline actually publishes.  (4) If the change adds a NEW Python version to the matrix in `.github/workflows/ci.yml`, also add the matching `Programming Language :: Python :: X.Y` classifier in `pyproject.toml` so package metadata is consistent with what's tested.  (5) [`ARCHITECTURE.md`](ARCHITECTURE.md) Evolution roadmap "What's shipped" — add a release-anchored bullet when the change ships as part of a tagged release.  Distribution variants (Docker / pip / MSI) are not separate platforms (see "Parallel Platform Development" above), but their publish surface is operator-trust-load-bearing and drifts faster than the platform code itself |
| A new job in `.github/workflows/ci.yml`, `zizmor.yml` or `pii-guard.yml`, or a new step there that runs Docker, Trivy or zizmor | Set the job's `runs-on` through the repository variable, never a literal label: the general form is `${{ fromJSON(vars.NETCANON_RUNS_ON || '"ubuntu-latest"') }}`, a job that runs Docker uses `NETCANON_DOCKER_RUNS_ON`, and a short job listed in `_LIGHT_JOBS` uses `NETCANON_LIGHT_RUNS_ON` (copy each expression from `tests/unit/test_ci_runs_on.py`, which holds them).  An action that runs Docker goes in `_RUNS_DOCKER` there; `test_every_job_asks_through_its_variable` fails for a job that asks any other way.  Trivy is run in CI only where `tests/unit/test_ci_trivy_setup.py` says (`test_no_other_ci_job_runs_trivy_action`), and the zizmor action only where `tests/unit/test_ci_zizmor_inputs.py` says (`test_no_other_workflow_runs_zizmor_action`).  [`CONTRIBUTING.md`](CONTRIBUTING.md) names the variables for someone who runs the workflows on a copy of the repository |
| Cutting a new release | **Tag, push, approve.**  A `v*` or `demo-v*` tag starts the GitLab.com release pipeline, which waits at its first job, `approve`, until the project's Owner plays it by hand -- never an agent; nothing is gated, built or published before then (see [`SECURITY.md`](SECURITY.md) "One approval before a release pipeline runs").  No manual `pyproject.toml` version bump required — `setuptools_scm` derives the package version from the git tag automatically (`v0.1.0-rc5` → package version `0.1.0rc5` per PEP 440 normalization).  The release pipeline passes the version it reads from the tag into the Docker builder stage as a `SETUPTOOLS_SCM_PRETEND_VERSION_FOR_NETCANON` build-arg so the container build doesn't need `.git/` in its context, and builds the wheel and sdist the same way.  If a CI checkout step is added that runs `pip install -e .` or `python -m build` and reads the version from git, it MUST fetch the tag history (`fetch-depth: 0` on a GitHub checkout) — default shallow checkouts have no tags and setuptools_scm will fall back to `0.0.0`, which is a misleading silent-degradation rather than a loud failure.  The auto-generated `netcanon/_version.py` file is gitignored — never commit it.  **One release leg**: the GitLab.com pipeline (`.gitlab-ci.yml`) publishes only while that project's `RELEASE_LEG` variable is `on`, and every job of it needs `gate`.  GitHub holds a mirror and publishes nothing: no workflow there may grant itself a write permission or read a secret beyond the PII guard's (`test_no_github_workflow_can_publish`), so a tag the mirror carries starts nothing there.  `tests/unit/test_release_leg.py` fails for a GitLab job without `gate` and for a GitHub workflow that could publish.  The same module holds a new GitLab job to more: its name is not a word GitLab reads as a keyword (`_NOT_A_JOB_NAME` — a job called `image` or `variables` is read as configuration, and the pipeline is created with no job in it), every image it names is pinned by digest, it carries the release runner's tag, and a signing tool it uses is pinned |
| A new wave of GitHub Code Scanning / Dependabot / secret-scanning alerts arrives (e.g. new scanner enabled, scanner version bump surfaces newly-covered rules, > 10 new alerts since last triage, pre-release gate) | Run a triage cycle per [`docs/security-triage/README.md`](docs/security-triage/README.md).  The process is dated-folder scaffolded so verdicts are reproducible: snapshot → cluster → parallel read-only agents → orchestrator synthesis → dismissals applied via `gh api` with `dismissed_reason` + `dismissed_comment`.  For one-off alerts arriving during normal development, fix or dismiss inline — don't spin up the full process.  Always set a free-text `dismissed_comment` so the next reader sees *why*; "won't fix" alone is opaque six months later |
| A sustained run of substantive change waves has landed (security cycle, codec wave, canonical-model expansion) or > 1 quarter has passed since the last hygiene pass, OR a release is being prepared and the "did the docs keep up" question is live | Run a documentation hygiene audit per [`docs/docs-audit/README.md`](docs/docs-audit/README.md).  Same scaffolding shape as `docs/security-triage/`: snapshot → 6-cluster taxonomy (interlinking / user-docs / developer-docs / codec-docstrings / platform-docstrings / tests-changelog) → parallel read-only Opus 4.7 1M agents → orchestrator synthesis → Stage 2 fix execution commit-by-commit.  Cluster labels are stable across runs so future-you searching for "the codec-docstring audit pattern" finds prior investigations under the same name.  For one-off doc updates landing alongside their code change, just use the rows in this Documentation Sync Checklist — don't spin up the full process |
| A new redaction category lands in `netcanon/tools/sanitize.py` (a new canonical field added to `_SubstitutionTable` + matching `sanitize_intent` walk) | (1) [`SECURITY.md`](SECURITY.md) § "Sanitiser (Bug-Reporting Workflow)" — list the new category in the redaction-rule table; (2) [`BUG_REPORTING.md`](BUG_REPORTING.md) § "What gets sanitised" — operator-facing rule list + per-category counter scheme; (3) [`docs/CAPABILITIES.md`](docs/CAPABILITIES.md) if the category exposes a new sanitised surface operators see in the migrate-page banners.  This row exists because SECURITY.md's own "Updating This Document" trigger list demands it but the round-trip through SECURITY.md is brittle — contributors find this row in the doc-sync table first |
| A new shared transform under `netcanon/migration/canonical/transforms.py` (e.g. `project_svi_to_vlan`, `_natural_port_sort_key`) | (1) [`netcanon/migration/codecs/README.md`](netcanon/migration/codecs/README.md) "Cross-codec shared utilities" — every codec that consumes the transform should be greppable from one place; (2) [`ARCHITECTURE.md`](ARCHITECTURE.md) "Cross-cutting render-time policies" — add a one-paragraph entry if the transform introduces a new policy class (rather than a per-codec utility).  Pattern: this row exists because transforms.py additions have shipped in Wave 7c + Wave 10γ-3 with codecs/README updates but no doc-sync row demanding it; the next addition shouldn't need maintainer memory to keep the chain intact |
| A new top-level migration-package sibling at `netcanon/migration/_*.py` (e.g. `_user_secrets.py`, `_naming.py`, `_tier3_detection.py`) | (1) [`ARCHITECTURE.md`](ARCHITECTURE.md) "Cross-cutting render-time policies" — add a one-paragraph entry naming the new sibling + its rationale; (2) [`netcanon/migration/codecs/README.md`](netcanon/migration/codecs/README.md) "Cross-codec shared utilities" if codecs consume the new sibling.  List `netcanon/migration/_*.py` for the current set; each has, or needs, its paragraph there |
| A codec gains an entry in `unsupported_rename_categories` (a Tier-2 category that the codec's parse + render don't yet round-trip end-to-end, surfacing as a per-pane-overrides banner for that codec as target) | (1) [`ARCHITECTURE.md`](ARCHITECTURE.md) "Per-pane overrides" § "Current state" — list the codec + category + reason (parse doesn't capture / render doesn't emit / both); (2) The codec's own `__init__.py` or `codec.py` module docstring — note the limitation so contributors reading the codec see it without round-tripping through ARCHITECTURE.md.  The 2026-05-21 audit caught OPNsense + Cisco IOS-XE NETCONF declaring `{"snmpv3"}` while ARCHITECTURE.md claimed every codec was empty post-Option-A; this row exists so the next addition doesn't repeat the drift |
| A new fixture-research catalogue lands at `docs/fixture-research-<year>/` or a substantial WANTED.md update marks new shipped / closed items | (1) [`README.md`](README.md) "What's next" section — pointer to the catalogue if it's load-bearing for the v0.X.Y backlog; (2) [`docs/RELEASE_PLAN.md`](docs/RELEASE_PLAN.md) Status block — mark items shipped that have actually shipped (don't carry "Next: v0.1.0 final" forward after v0.1.1 / v0.1.2 / etc. tag).  Low-priority row: typically the v0.X.Y-planning folder is the source of truth and updates land via cluster-C dev-doc audits |

Rule of thumb: if a future contributor could plausibly search for the
thing you just added and not find its rationale, there's a doc gap
to close.

---

## Cross-reference discipline

Every doc in `tests/`, `docs/`, and top-level `*.md` should open with
(or end with) a "See also" line pointing to its two or three closest
peers.  Concretely:

* `tests/README.md` → `testid_reference.md`, `fixtures/real/RESULTS.md`,
  `fixtures/real/NOTICE.md`
* `ARCHITECTURE.md` → `netcanon/definitions/library/README.md`,
  `netcanon/migration/codecs/README.md`,
  `netcanon/migration/canonical/README.md`,
  `tests/fixtures/real/RESULTS.md`
* `README.md` → `ARCHITECTURE.md`, `AGENTS.md`, `tests/README.md`

A contributor who lands on one doc should be one hop from the others.
When you add a new sibling doc, add the reciprocal link in the
existing peers in the same commit — one-way cross-references rot
faster than numbers do.

---

## Code Organisation

See [`tests/README.md`](tests/README.md) for the full test-tier
layout (sub-trees under `tests/unit/` for `audit/`, `api/`,
`definitions/`, `migration/`, `tools/`, plus the integration / e2e /
desktop tiers) and the top-level repo tree
(`netcanon/`, `netcanon_desktop/`, `netcanon/definitions/library/target_profiles/`,
`tools/`).  Top-level orientation lives in
[`README.md`](README.md)'s "Layout" section.

---

## Selectors

All interactive HTML elements **must** carry `data-testid` attributes.  E2E
tests use these exclusively — never CSS classes or element structure.  See
`tests/testid_reference.md` for the full inventory.

---

## Hard Rules (Never Break)

Each rule is its statement and what checks it.  A rule with a history --
the failure that made it, what hid that failure, the corollaries found
since -- links its page under [`docs/hard-rules/`](docs/hard-rules/README.md),
where that history was moved word for word.  Read a rule's page before
you change what the rule guards, and add what a later bug teaches about
a rule to its page, not here.

- **Never** add a feature to one platform without adding it to the other
  (unless explicitly listed under Platform-Specific Exceptions above).
  Check: no automated check; the Feature Parity Checklist above is the procedure.
- **Never** use `terminal length 0` for Cisco paging.  Use space-injection
  via `connection.cisco_more_paging: true` in the YAML definition.
  Check: `tests/unit/definitions/test_every_definition_pages_by_the_rule.py`
  reads every shipped definition: no Cisco definition sends `terminal
  length`, and each IOS or IOS-XE one sets the flag.  The per-definition
  tests pin their own, and `tests/integration/test_definitions_api.py`
  reads the shipped IOS-XE definition as the server serves it.
- **Never** commit real credentials, device IPs, or secrets.
  Check: `.github/workflows/secret-scan.yml` for secrets, and
  `.github/workflows/pii-guard.yml` with `.github/scripts/pii_guard.py` for
  the maintainer's identifiers and the deployment names it is given; for a
  device IP it is not given there is no automated check.
- **Never** skip `data-testid` attributes on new interactive template elements.
  Check: no automated check; `tests/testid_reference.md` is the inventory.
- **Never** author a `type_key` containing `_` or `.` in a device-definition
  YAML.  These characters are the separators the file-store filename grammar
  uses (`{type_key}_{safe_host}_{ts}.{ext}`), so an underscore or dot inside
  `type_key` makes the filename parse mathematically ambiguous (the lazy
  `.+?` would absorb only the leading token, mis-locating the file on
  `resolve_path`).  Use a single-token CamelCase vendor key like `Cisco`,
  `Aruba`, `Juniper`.  Enforced by `DeviceDefinition.type_key_filename_safe`
  at load time and by the file-store regex at parse time — both BD-Aruba
  and BD-Arista independently rediscovered this trap before the validator
  existed (commit `ba72502`), which is why the rule lives here now.
  Check: `tests/unit/test_schema.py` (the validator) and
  `tests/unit/test_storage.py` (the filename round trip).
- **Never** land a code change without updating the docs it renders stale.
  The "Documentation Sync Checklist" above is concrete — if a row applies
  to your change, touch the listed doc in the same commit.  Follow-up
  doc-only commits are acceptable for retroactive audits of pre-existing
  drift (e.g. the audit that added this rule), NOT for fresh code that
  shipped without its docs.  Stale docs are a bug; they just don't crash
  loud enough to be caught by CI, which is why the discipline has to live
  in the workflow.
  Check: no automated check of the rule as a whole; a row of the checklist
  that has a test names it.
- **Never** hard-code a count, LOC figure, or test tally in prose
  documentation (`README.md`, `ARCHITECTURE.md`, sub-READMEs) unless the
  same commit adds a CI or test guard that keeps the number honest.
  Use qualitative phrasing ("the largest template in the app", "dozens
  of target profiles across six vendors") or link to the authoritative
  source (`pytest --collect-only`, the file itself, `RESULTS.md`).
  Numbers in *test assertions* fail loudly and are fine; numbers in
  *prose* rot silently.  Retroactive purge of existing stale numbers is
  encouraged — removal counts as fixing.  Archival records in
  `CHANGELOG.md` (as-of-this-commit pass counts, historical LOC deltas)
  are exempt — they're timestamps, not current-state claims.
  Check: no automated check.
- **Never** patch `ConnectHandler` or `paramiko.SSHClient` directly in tests —
  patch `netcanon.api.routes.backups.get_collector` instead (the single
  factory used by the backup route).
  Check: `tests/unit/test_device_clients_are_not_patched.py` reads every
  Python file under `tests/` and fails for a patch of either name, by
  `patch`, `patch.object`, `monkeypatch.setattr`, `setattr` or an
  assignment; a target built when the test runs is not seen.
- **Never** assert on the POST `/api/v1/backups` response body for final job
  state — it always returns `pending` (the job runs in the background).  Since
  #27 the job runs on a dedicated executor (`backup_runner.submit_backup_job`),
  NOT synchronously before the response — even under `TestClient` — so do not
  assume it has finished the instant the POST returns.  **Poll** `GET /{id}`
  until the status is terminal (`completed`/`partial`/`failed`): use the
  `wait_for_job(client, job_id)` helper in `tests/conftest.py` (the integration
  `client` fixture applies it automatically after a backups POST).
  Check: `tests/unit/test_wait_for_job.py`, for the helper; nothing looks for
  an assertion on the POST body, and of that there is no automated check.
- **Never** change the signatures of the existing pipeline-stage functions
  in `netcanon/services/migration_pipeline.py`.  API routes and dozens of
  tests depend on their exact shape.  Later phases add NEW public
  functions; existing stages stay frozen.  See the module docstring.
  Check: `tests/unit/migration/test_pipeline_signature_freeze.py`.
- **Never** commit real credential hashes to test fixtures.  Synthetic
  hashes in test input should LOOK like real hashes but be obviously
  fake (e.g. `$9$fake$hash`, `ENC fakeEncodedHash==`).  Third-party
  real captures from published repos are OK — their hashes are already
  public.  See `tests/fixtures/real/NOTICE.md` for provenance conventions.
  Check: no automated check; a scan cannot tell a published third-party
  hash from a real one.
- **Never** ship a user-facing feature or capability change without
  updating the operator-facing docs that describe it.  The doc-sync
  table's "user-facing feature ships or changes" row enumerates the
  targets: `docs/vendors/<vendor>.md`, `docs/CAPABILITIES.md`,
  `BUG_REPORTING.md`, `docs/TROUBLESHOOTING.md`, `docs/HOW_WE_TEST.md`.
  Touch every one that's affected in the same commit / wave as the
  feature — operator-facing prose drifts faster than code, and
  "the docs lied to me" is what differentiates Netcanon's
  matrix-honesty discipline from the over-claiming alternatives in
  this space.
  Check: no automated check.
- **Never** let a failable step sit between publishing an artifact and
  signing it.
  Check: `tests/unit/test_docker_publish_signing_window.py`.
  History: [`docs/hard-rules/signing-window.md`](docs/hard-rules/signing-window.md).
- **Never** let an unrecognised secret classify as plaintext.
  Check: `tests/unit/migration/test_secret_fail_open.py`,
  `tests/unit/migration/test_a_typed_password_is_not_a_hash.py`,
  `tests/unit/tools/test_sanitize_keeps_a_secrets_kind.py`,
  `tests/unit/migration/test_an_account_with_no_password.py`.
  History: [`docs/hard-rules/unrecognised-secret.md`](docs/hard-rules/unrecognised-secret.md).
- **Never** re-emit a credential that is SALTED TO ITS SOURCE DEVICE.
  Check: `tests/unit/migration/test_usm_key_provenance.py`,
  `tests/unit/migration/test_*_snmpv3_key_gate.py`.
  History: [`docs/hard-rules/salted-credential.md`](docs/hard-rules/salted-credential.md).
- **Never** assume a credential surface is gated because its NEIGHBOURS are.
  Check: `tests/unit/migration/test_radius_secret_portability.py`,
  `tests/unit/migration/test_a_vrrp_key_is_carried_as_typed.py`,
  `tests/unit/migration/test_a_radius_key_says_its_form.py`,
  `tests/unit/migration/test_a_row_holds_no_secret.py`,
  `tests/unit/migration/test_a_trap_host_has_no_invented_community.py`,
  `tests/unit/migration/test_a_trap_host_keeps_its_community.py`.
  History: [`docs/hard-rules/credential-surfaces.md`](docs/hard-rules/credential-surfaces.md).
- **Never** write a local user's role from another platform's config.
  Check: `tests/unit/migration/test_a_role_is_the_platforms_own.py`,
  `tests/unit/migration/test_an_administrator_has_every_right.py`.
  History: [`docs/hard-rules/local-user-role.md`](docs/hard-rules/local-user-role.md).
- **Never** put a value of the tree into a comment that a terminator
  ends without breaking the terminator in it.
  Check: `tests/unit/migration/test_a_value_stays_in_its_comment.py`.
  History: [`docs/hard-rules/value-in-a-comment.md`](docs/hard-rules/value-in-a-comment.md).
- **Never** hand text nobody vouches for to code whose cost you have not
  measured.
  Check: `tests/unit/migration/test_a_pattern_reads_one_line.py`,
  `tests/unit/test_untrusted_text_cost.py`,
  `tests/unit/migration/test_redos_hardening.py`,
  `tests/unit/migration/test_parse_quadratic_scan_perf.py`; by hand,
  `tools/stanza_cost_search.py`.
  History: [`docs/hard-rules/untrusted-text-cost.md`](docs/hard-rules/untrusted-text-cost.md).
- **Never** turn a few bytes of a config into many entries without
  counting them first, never loop over a config's lines without looking
  at the deadline, and never catch broadly between the two and their
  caller.
  Check: `tests/unit/migration/test_limits.py`,
  `tests/integration/test_config_limits_api.py`,
  `tests/unit/test_limits_docs_truth.py`.
  History: [`docs/hard-rules/count-before-expanding.md`](docs/hard-rules/count-before-expanding.md).
- **Never** express a CI tool version as a RANGE and call it pinned, and
  never repeat that version in a second file.  CI installs fresh on every
  run and pip resolves to the newest match, so a range silently adopts
  releases: `ruff>=0.15,<0.16` took 0.15.18 through 0.15.22 with no PR and
  no review (#442).  Pin exactly, in the manifest Renovate watches
  (`pyproject.toml` — a pin buried in a workflow `run:` block is invisible
  to it and freezes the tool instead), and have the workflow DERIVE the
  value rather than restate it — a duplicated constraint is what makes a
  dependency-bump PR inert, since the gate and the declared dependency can
  disagree with nothing noticing.
  Check: `tests/unit/test_ruff_pin_is_exact.py`.
- **Never** author or change a codec's `device_classes[0]` without applying
  the scope test.
  Check: `tests/unit/migration/test_scope_boundary.py`.
  History: [`docs/hard-rules/primary-device-class.md`](docs/hard-rules/primary-device-class.md).
- **Never** take a target-profile port id from `format_port_identity`, a
  sibling model, or recall.
  Check: `tests/unit/migration/test_target_profile_evidence.py`,
  `tests/unit/migration/test_device_models_shipped.py`.
  History: [`docs/hard-rules/port-ids-from-evidence.md`](docs/hard-rules/port-ids-from-evidence.md).
- **Never** leave a port name to the name-shape translator without
  checking what it made of it.
  Check: `tests/unit/migration/test_units_follow_their_port.py`,
  `tests/unit/migration/test_a_loopback_is_a_unit_of_lo0.py`,
  `tests/unit/migration/test_a_review_line_holds_the_job.py`,
  `tests/unit/migration/test_run_plan_checked_names.py`,
  `tests/unit/migration/test_port_name_universe.py`,
  `tests/unit/migration/test_run_plan_with_models.py`.
  History: [`docs/hard-rules/port-names-after-translation.md`](docs/hard-rules/port-names-after-translation.md).
- **Never** write a target's word for "everything" for a list that is
  not everything.
  Check: `tests/unit/migration/test_a_vlan_left_out_stays_out.py`.
  History: [`docs/hard-rules/everything-means-everything.md`](docs/hard-rules/everything-means-everything.md).
- **Never** translate a statement the source device holds and does not
  run, and never read a form of a platform's config you do not parse as
  an empty config.
  Check:
  `tests/unit/migration/codecs/juniper_junos/test_two_forms_one_tree.py`,
  `tests/unit/migration/codecs/juniper_junos/test_statements_left_out.py`,
  `tests/unit/migration/codecs/aruba_aoss/test_where_a_stanza_ends.py`,
  `tests/unit/migration/test_cisco_iosxr_indentation.py`,
  `tests/unit/migration/test_a_flat_text_is_refused.py`,
  `tests/unit/migration/test_arista_eos_indentation.py`,
  `tests/unit/migration/test_a_banner_is_text.py`.
  History: [`docs/hard-rules/statements-not-in-force.md`](docs/hard-rules/statements-not-in-force.md).
- **Never** let one value stand for "not stated".
  Check: `tests/unit/migration/test_limits.py`,
  `tests/unit/migration/test_a_trunk_says_none_nothing_or_all.py`,
  `tests/unit/migration/test_a_vlan_drop_and_a_trunks_list.py`,
  `tests/unit/migration/test_the_trunk_that_names_a_vlan.py`.
  History: [`docs/hard-rules/not-stated.md`](docs/hard-rules/not-stated.md).
- **Never** let two fields of the tree hold one fact each in its own
  platform's way.
  Check: `tests/unit/migration/test_the_list_holds_the_native_vlan.py`.
  History: [`docs/hard-rules/native-vlan-and-the-list.md`](docs/hard-rules/native-vlan-and-the-list.md).
- **Never** let one canonical value stand for two things the device at
  the other end of the wire must be.
  Check: `tests/unit/migration/test_a_bond_needs_of_its_peer.py`.
  History: [`docs/hard-rules/one-value-two-things.md`](docs/hard-rules/one-value-two-things.md).
- **Never** write a line in the form another vendor has for it, and
  never take our own parser's word that a form is the platform's.
  Check: `tests/unit/migration/test_a_line_form_is_the_vendors.py`,
  `tests/unit/migration/test_a_supported_path_is_written.py`.
  History: [`docs/hard-rules/the-vendors-own-form.md`](docs/hard-rules/the-vendors-own-form.md).
- **Never** put a word of the config where a port name goes, and never
  make an interface record for a name the config configures nothing
  under.
  Check: `tests/unit/migration/test_a_word_is_not_a_name.py`.
  History: [`docs/hard-rules/a-word-is-not-a-name.md`](docs/hard-rules/a-word-is-not-a-name.md).
- **Never** leave a port the config names with no record of its own.
  Check: `tests/unit/migration/test_vlan_members_reach_the_output.py`,
  `tests/unit/migration/test_a_lag_member_has_a_record.py`,
  `tests/unit/migration/codecs/aruba_aoss/test_no_stanza_for_enable_alone.py`.
  History: [`docs/hard-rules/every-named-port-has-a-record.md`](docs/hard-rules/every-named-port-has-a-record.md).
- **Never** let a name the device holds once be two records of the
  tree.
  Check: `tests/unit/migration/test_a_vrf_stated_twice.py`,
  `tests/unit/migration/test_an_entry_stated_twice.py`.
  History: [`docs/hard-rules/one-name-one-record.md`](docs/hard-rules/one-name-one-record.md).
- **Never** let the audit pass over a field because "the target decides
  it".
  Check: `tests/unit/migration/test_one_primary_address.py`,
  `tests/unit/audit/test_run_full_mesh.py`.
  History: [`docs/hard-rules/the-target-decides.md`](docs/hard-rules/the-target-decides.md).
- **Never** write a value of the tree on more than one line.
  Check: `tests/unit/migration/test_a_quote_closes_on_its_line.py`,
  `tests/unit/migration/test_a_value_is_one_line.py`,
  `tests/unit/migration/codecs/fortigate_cli/test_a_quoted_value_is_text.py`,
  `tests/unit/migration/test_a_value_holds_no_control_character.py`.
  History: [`docs/hard-rules/one-line-per-value.md`](docs/hard-rules/one-line-per-value.md).
- **Never** write a value of the tree where the target reads it as
  more than a value.
  Check:
  `tests/unit/migration/codecs/mikrotik_routeros/test_a_value_is_not_code.py`.
  History: [`docs/hard-rules/a-value-is-not-code.md`](docs/hard-rules/a-value-is-not-code.md).
- **Never** write a credential where one value goes unless it IS one
  value there.
  Check: `tests/unit/migration/test_a_secret_is_one_value.py`,
  `tests/unit/migration/test_a_name_is_one_word.py`.
  History: [`docs/hard-rules/a-credential-is-one-value.md`](docs/hard-rules/a-credential-is-one-value.md).
- **Never** fill a slot of the target's grammar with what the slot
  does not take.
  Check: `tests/unit/migration/test_a_route_that_discards.py`,
  `tests/unit/migration/codecs/aruba_aoss/test_a_route_the_switch_takes.py`,
  `tests/unit/migration/codecs/vyos/test_a_bond_and_its_units.py`.
  History: [`docs/hard-rules/what-a-slot-takes.md`](docs/hard-rules/what-a-slot-takes.md).
- **Never** read a statement for its first value.
  Check: `tests/unit/migration/test_a_tag_statement_is_read_whole.py`,
  `tests/unit/migration/codecs/fortigate_cli/test_every_quoted_value_is_escaped.py`.
  History: [`docs/hard-rules/read-a-statement-whole.md`](docs/hard-rules/read-a-statement-whole.md).
- **Never** copy a number from one platform's config into another's
  without asking what it COUNTS on each.
  Check: `tests/unit/migration/test_an_mtu_counts_the_payload.py`,
  `tests/unit/migration/test_an_ip_mtu_of_its_own.py`,
  `tests/unit/migration/test_an_ipv6_mtu_of_its_own.py`.
  History: [`docs/hard-rules/what-a-number-counts.md`](docs/hard-rules/what-a-number-counts.md).
- **Never** let a capability matrix call a path `supported` that the
  codec does not write.
  Check: `tests/unit/migration/test_a_supported_path_is_written.py`.
  History: [`docs/hard-rules/supported-means-written.md`](docs/hard-rules/supported-means-written.md).
- **Never** push to an online / public repository (GitHub, GitLab,
  Bitbucket, GHCR, Docker Hub, PyPI, or any other off-machine
  destination — including private repos that may later go public,
  including container images and PyPI distributions) without first
  explicitly reviewing the diff for PII and identifying network
  information.  Scope of review:
  * **Operator personal data** — emails, names, geographic
    identifiers in author / committer metadata; banner / comment /
    description text; hostname patterns tied to the operator
    (`<operator-id>-fortigate`, `<operator-domain>.lan`).
  * **Real-world network identifiers** — public WAN IPs, real
    device hostnames, real MAC addresses, real serial numbers,
    internal-domain references.
  * **Encrypted secrets and key material** — `ENC <base64>` blobs,
    `$9$` / `$5$` / `$6$` / `$2y$` hashes, SSH public/private keys,
    certificate chains.  These are **operator-traceable even when
    encrypted** — never assume "encrypted" = safe to publish.
  * **Accidentally-tracked operator backups** under `configs/` /
    `devices/` / `schedules/` / `jobs/` (gitignore is not
    retroactive — files added before the ignore rule landed stay
    tracked).
  * **Narrative-exposure** — docs / CHANGELOG / NOTICE prose that
    describes what was sanitised by *naming* the real value
    (`real WAN IP <X> replaced with...`).  The sanitisation
    narrative itself must not leak the value it claims to redact.

  Sanitise via the Phase 4.5 helper (`netcanon sanitize` or
  `POST /api/v1/sanitize`) where the operator-data shape applies;
  hand-redact narrative / metadata refs the helper doesn't cover;
  use `git filter-repo` to scrub history when a secret has already
  been committed (Phase 1 wave is the reference workflow — see the
  `[Unreleased]` CHANGELOG entry for the four-pass recipe).

  After sanitisation, **judge whether a test re-run is warranted**:
  if the changes touched code or fixtures the test suite exercises,
  re-run the affected tier (`pytest tests/unit` for code-only
  changes; `pytest tests/integration` if API surface is touched;
  full suite for substantive changes).  Sanitisation edits can
  break tests in subtle ways (renamed fields, redacted-marker
  introduction in narrative-asserting tests).  Always verify
  rather than assume.
  Check: `.github/workflows/pii-guard.yml` and
  `.github/workflows/secret-scan.yml` for what a scan sees; for the rest of
  the list above there is no automated check.

---

## Ultracode runs (multi-agent reviews)

Multi-agent reviews, audits, and research follow netcanon's two-stage process:
**read-only agents each write one report into `docs/reviews/<UTC-date>-<slug>/`
→ the main thread reconciles into a synthesis + fix-plan and is the sole actor
that verifies and commits.** The full process, run-folder convention, seed
template, cluster taxonomy, and dispatch heuristics live in
[`docs/agent-workflow.md`](docs/agent-workflow.md) (the
[`docs/security-triage/`](docs/security-triage/) and
[`docs/docs-audit/`](docs/docs-audit/) processes are worked instances).

**Ultracode runs use the reusable file-per-agent blackboard runner**
([`.claude/workflows/blackboard.js`](.claude/workflows/blackboard.js), via the
`Workflow` tool with `scriptPath: .claude/workflows/blackboard.js`) — never
hand-rolled. Each agent writes ONE long-form report under the run dir, reads
peers' reports for cross-phase comms, and returns only a short pointer/summary;
the main thread writes the `00-blackboard.md` seed up front and the
`99-synthesis.md` reconciliation after, then actuates under the Hard Rules
above and the actuation rules of `docs/agent-workflow.md` (pseudonym identity,
explicit staging, the [proof bar](docs/agent-workflow.md#stage-2-actuation--netcanon-rules), confirm-before-merge). The runner bakes the read-only contract in so it can't
drift. See [`docs/agent-workflow.md`](docs/agent-workflow.md) § Ultracode runs.

---

## See also

- [`README.md`](README.md) — project orientation and quickstart
- [`ARCHITECTURE.md`](ARCHITECTURE.md) — four-layer design and migration pipeline
- [`docs/CAPABILITIES.md`](docs/CAPABILITIES.md) — operator-facing capabilities + known limitations (cross-referenced against in-app limitation messages)
- [`docs/RELEASE_PLAN.md`](docs/RELEASE_PLAN.md) — the plan the project went public by, kept as a record; [`CHANGELOG.md`](CHANGELOG.md) is the current shipping log
- [`docs/METHODOLOGY.md`](docs/METHODOLOGY.md) — distilled matrix-honesty discipline (the patterns this project operates under, with worked-example citations into the live tree); portable to other projects
- [`docs/hard-rules/`](docs/hard-rules/README.md) — each Hard Rule's history (the failure that made it, what hid it, its corollaries), one page per rule, linked from the rule
- [`docs/templates/`](docs/templates/) — starter scaffolding (AGENTS.md / ARCHITECTURE.md / CHANGELOG.md / CAPABILITIES.md / RELEASE_PLAN.md / SECURITY.md / CONTRIBUTING.md + GitHub issue forms) for cloning the methodology into a new project; future-extractable to a standalone repo
- [`docs/IDENTITY.md`](docs/IDENTITY.md) — project identity surfaces (tagline, GitHub repo description, GitHub Topics list, logo design brief); update when any of those surfaces change
- [`docs/COMPARISON.md`](docs/COMPARISON.md) — positioning vs adjacent tools (Batfish, Capirca/Aerleon, NAPALM, Netmiko/Nornir, NetBox/Nautobot, ciscoconfparse) — what we compete with, what we complement, what we won't do
- [`docs/vendors/`](docs/vendors/) — per-vendor "what works for me?" pages (one per vendor family); update the relevant page when a codec's capability changes
- [`docs/walkthroughs/`](docs/walkthroughs/) — narrative walkthroughs of real-world migration scenarios (Cisco→Junos, FortiGate→MikroTik, Aruba→Arista, NX-OS→OS10); paired 1:1 with scenarios in `tools/demo.py`
- [`docs/HOW_WE_TEST.md`](docs/HOW_WE_TEST.md) — operator-facing narrative of the cross-mesh audit + 8-class variance taxonomy; update if a new test layer or audit category lands
- [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) — diagnostic flowchart for "my translation didn't go cleanly" (Tier-3 vs Lossy vs CODEC_BUG)
- [`BUG_REPORTING.md`](BUG_REPORTING.md) — operator-facing fixture-submission + bug-report workflow (sanitise → verify → submit); references the Phase 4.5 sanitiser
- [`docs/agent-workflow.md`](docs/agent-workflow.md) — the binding multi-agent / ultracode process (read-only agents → orchestrator synthesis → main-thread actuation) + the reusable `.claude/workflows/blackboard.js` runner; security-triage and docs-audit are worked instances
- [`docs/security-triage/`](docs/security-triage/) — process + per-run evidence trail for triaging Code Scanning / Dependabot / secret-scanning alert waves; cluster taxonomy + read-only Stage-1 agents + orchestrator-applied dismissals
- [`docs/docs-audit/`](docs/docs-audit/) — sister process to security-triage applied to documentation hygiene; 6-cluster taxonomy (interlinking / user-docs / developer-docs / codec-docstrings / platform-docstrings / tests-changelog); read-only Stage-1 Opus 4.7 1M agents + orchestrator-executed Stage-2 fixes
- [`tests/README.md`](tests/README.md) — test-suite layout and mocking strategy
