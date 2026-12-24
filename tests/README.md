# Netcanon Test Suite

Four-layer test infrastructure: **unit → integration → E2E → desktop**,
plus `tests/demo/` (the public demo's own checks, run on every pull
request in one leg of the test matrix, and when a release is
published) and `tests/support/`
(helpers shared between tiers).

## Layout

```
tests/
├── conftest.py              Root fixtures (FakeCollector, test_settings, test_app)
├── fixtures/
│   ├── module_variants.py   Canonical module-variant allowlist shared with integration tier
│   ├── target_profiles/     Synthetic target profiles (never shipped), whose grade and caveat the tests know
│   ├── synthetic/<vendor>/  Hand-crafted minimal configs per vendor (parser-feature focus)
│   ├── real/<vendor>/       Real-capture corpus + RESULTS.md + NOTICE.md + CROSS_MESH_RESULTS.md
│   ├── refused/<vendor>/    Real captures their own codec refuses, kept as the evidence (in no corpus walk)
│   └── cross_vendor_expectations/  Phase 3 mechanical-drift expectation tables
├── unit/                    Pure-function tests, no I/O
│   ├── test_schema.py       Pydantic schema validation (incl. type_key filename-safety)
│   ├── test_loader.py       DefinitionLoader (file parsing, priority resolution)
│   ├── test_storage.py      FileConfigStore (save / list / get / delete + canonical type_key round-trips)
│   ├── test_models.py       BackupJob, DeviceCredentials, etc.
│   ├── definitions/         Per-vendor device-definition YAML lock-in tests
│   ├── tools/               Audit-harness scripts (run_full_mesh, run_phase4_reconciliation)
│   ├── api/                 API helper unit tests
│   ├── audit/               Reconciler-internal unit tests
│   └── migration/           Codec + canonical-layer unit tests
│       └── codecs/          Per-vendor codec deep-dive units, one directory per codec
├── integration/             API-level tests via FastAPI TestClient
│   ├── conftest.py          TestClient fixture with mocked get_collector
│   ├── test_definitions_api.py
│   ├── test_configs_api.py
│   ├── test_backups_api.py
│   ├── test_backups_<vendor>.py   Per-vendor backup wiring smoke tests
│   ├── test_migration_api.py
│   ├── test_migration_target_profiles_api.py
│   ├── test_device_profiles_api.py
│   ├── test_schedules_api.py
│   └── …                    (etc. — see tests/integration/ for the full set)
├── e2e/                     Full browser tests via Playwright
│   ├── conftest.py          Live Uvicorn server + Playwright base_url
│   ├── helpers.py           Page-object helpers (NavBar, BackupFormPage, …)
│   └── test_*.py            One module per page or flow
└── desktop/                 Desktop-shell unit tests (no display required)
    ├── conftest.py          mock_pyside6, mock_pystray, mock_generate_tray_image fixtures
    ├── test_app.py          DesktopApp orchestration and startup order
    ├── test_server.py       ServerThread (real Uvicorn on a free port)
    ├── test_tray.py         TrayIcon construction, callbacks, stop()
    ├── test_window.py       WebViewWindow lifecycle and _handle_close()
    ├── test_settings.py     Path resolution in frozen vs. dev mode
    ├── test_installed_layout_desktop.py  The installer's file layout, started as installed
    └── …                    (etc. — see tests/desktop/ for the full set)
```

## Running Tests

```bash
# All unit + integration (fast, no browser required)
pytest -m "not e2e"

# Unit tests only (by path: not every unit module carries the
# ``unit`` marker, so ``-m unit`` would leave some out)
pytest tests/unit -v

# Integration tests only
pytest tests/integration -m integration -v

# E2E tests (requires Playwright browsers installed)
playwright install chromium
pytest tests/e2e -m e2e -v

# Desktop tests (no display needed — PySide6/pystray mocked; the one test
# of real widgets runs Qt offscreen in a process of its own)
pytest tests/desktop/ -v

# Demo tier (the public demo's warden, bundle and documents).  CI runs
# it on Python 3.14 only; run it after touching README.md, site/,
# frontend/, deploy/ or docs/DEMO_WHITEPAPER.md
pytest tests/demo -q

# Full suite with coverage
pytest --cov=netcanon --cov-report=term-missing

# Parallel execution (unit + integration only — E2E is session-scoped).
# Name the number of workers: each one loads the whole product, and
# ``-n auto`` starts one per core, which on a machine with many cores
# asks for more memory than the run needs.
pytest -m "not e2e" -n 2
```

One unit module is slower than its neighbours on purpose:
`tests/unit/test_untrusted_text_cost.py` reads the clock.  It builds a
text for every regex the product holds and times every codec's `probe`
and `parse` on a capture with a run put into it, to find code whose
cost grows faster than its input.  It takes tens of seconds, and far
longer when it fails, because what it has then found is slow.  It is
built not to flake: a reading is the CPU time the test's own thread
had, not time on the wall (on a shared runner the wall clock put
another process's turn into one reading and not the next, and took a
linear parse for a defect); each is the best of several; a text that
looks slow is read again; and a step that still looks steep has to be
steep at another size too before anything is called slow.  So a
failure there is something to look at before it is retried.  The longer
search for the same thing — every line and block of every capture
written many times over, and two kinds of line written many times
over together — is not a test: `python
tools/stanza_cost_search.py` takes minutes and is run by hand when a
parser's handler changes (`tests/unit/tools/test_stanza_cost_search.py`
pins that it can find what it is for).

Two of its checks read no clock.  `TestNoListIsLookedThroughThenAddedTo`
in the same module reads the source for a list that one function both
looks through and adds to (`if x not in lst: lst.append(x)`); a new one
fails until it is mended (`Uniques`, or a set kept beside the list) or
entered in that module's `LOOKED_THROUGH` with the bound that makes it
harmless.  And `tests/unit/migration/test_projection_makes_what_is_kept.py`
counts memory, in bytes, with `tracemalloc`: what a VLAN id on a port
and a port on a VLAN may cost while a config is parsed, and what a
trunk that states no allowed list — every VLAN, on some platforms —
costs in the tree that is kept.  Those
ceilings are several times what is measured, so one that fails means
an entry has come to cost several times what it did.

### A skip is pinned

A test that skips fails nothing, so a fixture folder that goes missing
would leave the run green with less of the product under test.  Two
things stop that.  A parametrised test over a list that came back empty
fails at collection (`empty_parameter_set_mark` in `pyproject.toml`); a
table that is meant to reach empty is read in a loop, not as a
parameter.  And the test job of `ci.yml` (unit and integration) and the
GitLab pipeline (unit) run with `--pin-skips=<tier>`, which compares
every skip with `tests/allowed_skips.py`, by module and reason, and
fails on a new reason or a count that moved either way.  The publish
workflows under `.github/workflows/` do not pass it.

A skip that is meant goes in that table in the commit that adds it, and
one that is mended comes out in the commit that mends it.  The option
is for a whole tier on Linux: a partial run, or a run on Windows, skips
other things and does not pass it.  Guarded by
`tests/unit/test_skip_pin.py`.

## Test Isolation

| Layer       | Isolation mechanism |
|-------------|---------------------|
| Unit        | `pytest tmp_path` — fresh tmp dir per test |
| Integration | `create_app(test_settings)` factory — independent in-memory state per test |
| E2E         | Session-scoped live server; function-scoped Playwright `page` |
| Desktop     | `sys.modules` injection — PySide6, pystray, and Pillow mocked per test; the real-widget test of the Preferences dialog runs in a process of its own |

One thing is shared across a session: an app a test starts takes the
shipped target profiles and model families from one read of them
(`_shipped_loads_read_once` in `tests/conftest.py`), each app a deep
copy of it, where it would read the same YAML again at every start.
Only a load whose files are byte for byte the shipped ones is taken
from that read: a profile directory a test has added a file to, and an
operator's own `model_families/`, are read as they stand.  The
loaders' own tests reach the loaders themselves: a test that looks a
loader up on its module when it runs, as the model-family tests do,
takes `inspect.unwrap` of it.

## Mocking Strategy

SSH collection is mocked at a **single entry point**: `get_collector` in
`netcanon.api.routes.backups`.  This function is the sole factory that
maps a definition's strategy to a concrete collector instance.

- **Integration tests**: `unittest.mock.patch` in the `client` fixture
  (function-scoped, reapplied per test).
- **E2E tests**: `unittest.mock.patch` context manager wrapping the entire
  Uvicorn server lifetime (session-scoped, active for all E2E tests).

No test patches `ConnectHandler` or `paramiko.SSHClient` directly.

## Adding Tests

1. **Unit**: add a `test_*.py` file under `tests/unit/`.  Decorate with
   `pytestmark = pytest.mark.unit`.  Avoid any I/O beyond `tmp_path`.

2. **Integration**: add a `test_*.py` file under `tests/integration/`.
   Use the `client` fixture — it provides a `TestClient` with SSH mocked.

3. **E2E**: add a `test_*.py` file under `tests/e2e/`.  Use the `page`
   fixture from pytest-playwright and helpers from `tests/e2e/helpers.py`.
   All selectors should use `data-testid` attributes.  A test of what
   an operator SEES reads what was painted, not a class name or a
   computed style: `tests/e2e/drawn.py` reads an element's background
   from a screenshot, turns a theme token into the colour it paints,
   and gives the contrast of the two (the theme's badge backgrounds are
   translucent, so a tint over a tint is not the colour either was
   asked for).  A bar down an element's edge and a ring round it are
   read from the pixels there as well (`painted_bar`, `painted_ring`):
   a `box-shadow` no pixels wide has a computed colour all the same.
   An element the page draws again while it is read is found and
   measured again, and one that never has a box fails in words
   (`tests/e2e/test_drawn.py`).  After an Apply, wait for the row
   drawn from the plan (its `data-plan-state`) before reading it.
   Read an ink on the element that holds the words, not on the box
   they are in.  It also holds the two helpers for the rename table's
   override lists, whose port options are made when a list is first
   used.  Synthetic definitions a test needs -- an `inferred` profile,
   a model family whose every string is markup -- live under
   `tests/fixtures/target_profiles/` and `tests/fixtures/model_families/`
   and are copied into the tier's definitions directory.

4. **Desktop**: add a `test_*.py` file under `tests/desktop/` for the
   desktop's own code (`netcanon_desktop/`, `setup_desktop.py`); a
   server behaviour is tested in `tests/integration/`, since the
   embedded server serves the same app and
   `test_installed_layout_desktop.py` starts it as installed.  Use the
   `mock_pyside6`, `mock_pystray`, and `mock_generate_tray_image` fixtures
   from `tests/desktop/conftest.py` to keep tests headless and fast.
   A test of real Qt widgets runs them in a process of its own, under
   the offscreen platform, as `test_preferences_dialog_real_qt.py`
   does: the mocks replace PySide6 in `sys.modules`, and a
   `QApplication` is one per process.

### Config limits in tests

A parse that opens no limits scope runs under the `standard` config
limits (`netcanon/migration/limits.py`), in a test as anywhere else.
Two things follow.

* **A test of COST asks for the `no_config_limits` fixture**
  (`tests/conftest.py`).  Such a test builds texts no device has —
  forty thousand ports on one LAG — and the limits refuse some of them;
  a refused text is read quickly whatever the code behind it costs, so
  the test would pass on code that is slow.  `tests/unit/test_untrusted_text_cost.py`
  uses it for every test, and treats a reading that is refused all the
  same as an error.
* **A test of the limits says which limits**: `with
  limits_scope("small"):`, or a `Limits` of its own made with
  `dataclasses.replace` — a few thousand entries are enough to pass a
  limit of a few thousand, and nothing has to be large.
* **`limits_scope` never waits; `server_scope` can.**  Under `small` a
  server works on one request at a time, and the place is the
  PROCESS's: a test that holds it (a thread inside
  `server_scope("small")`) makes every `small` server in that test
  process wait, which is how the tests of "busy" work.  Such a test
  lets go in a `finally`, shows waiting with an event and never a
  sleep, and ends with `limits.in_flight() == (0, 0)`.
* **A place is the process's too** (`limits.places()`): under `small`
  the application counts a request that reads config text when its
  headers arrive.  A test fills the places with
  `limits.Answer().arrived("small")` and gives each back with
  `.sent()` in a `finally`; one that needs a client which stalls,
  leaves or does not read speaks to a real server over a socket
  (`_on_a_socket` in `tests/integration/test_config_limits_api.py`)
  or plays the server itself (`_Wire`, same module), and ends with
  `limits.places() == 0`.

Where the limits themselves are tested: `tests/unit/migration/test_limits.py`
(the mechanism, each limit, the measured texts, the deadline, and three
rules read from the source), `tests/unit/test_limits_docs_truth.py`
(every number a document prints), `tests/integration/test_config_limits_api.py`
(the refusal on every HTTP surface; every handler that takes config
text; one request at a time under `small`; a request counted before
its body is read; an answer nobody reads; the proofs of
`deploy/VERIFY.md`, run from that file),
`tests/integration/test_job_answer.py` (a job's answer, written a piece
at a time, is the framework's byte for byte), `tests/unit/test_cli.py`
(the command line),
`tests/desktop/test_config_limits_desktop.py` and
`test_preferences_dialog.py` (the preference, the control, the embedded
server) and `tests/e2e/test_config_limits_e2e.py` (the sentence as the
migrate and sanitise pages paint it).

## Markers

| Marker        | Meaning |
|---------------|---------|
| `unit`        | Pure-function tests, no I/O |
| `integration` | API-level tests using `TestClient`, no real SSH |
| `e2e`         | Full browser tests via Playwright against a live server |
| `desktop`     | Desktop-shell tests (PySide6 / pystray mocked, but for one module that drives the real Preferences dialog offscreen).  Deselect with `-m "not desktop"`. |
| `demo_live`   | Ephemeral-demo proofs that need a running demo stack and a real Docker daemon.  Skipped unless `NETCANON_DEMO_SMOKE=1`, so they never run in PR CI — see [`tests/demo/test_live_stack_smoke.py`](demo/test_live_stack_smoke.py). |
| `cross_mesh`  | Cross-codec translation matrix tests (category × source × target).  Keep them fast as the matrix grows: a slow case belongs in a Layer A per-codec unit test (no gate times them; `pytest -m cross_mesh --durations=10` shows the slowest).  See [`tests/unit/migration/test_cross_mesh_overrides.py`](unit/migration/test_cross_mesh_overrides.py). |

## See also

| Concern | See |
|---|---|
| Every interactive HTML element's `data-testid` | [`testid_reference.md`](testid_reference.md) — canonical E2E selector inventory |
| Real-capture fixture provenance + licensing | [`fixtures/real/NOTICE.md`](fixtures/real/NOTICE.md) |
| Codec certification state + coverage matrix | [`fixtures/real/RESULTS.md`](fixtures/real/RESULTS.md) |
| Cross-mesh fidelity reconciliation (Phase 4) | [`fixtures/real/PHASE4_RECONCILIATION.md`](fixtures/real/PHASE4_RECONCILIATION.md) |
| Operator-spotted cross-vendor bugs | [`fixtures/real/user_smoke_findings.md`](fixtures/real/user_smoke_findings.md) |
| Codec authoring (how to add a new vendor) | [`../netcanon/migration/codecs/README.md`](../netcanon/migration/codecs/README.md) |
| Device-definition + target-profile schema | [`../netcanon/definitions/library/README.md`](../netcanon/definitions/library/README.md) |
| Project orientation + quickstart | [`../README.md`](../README.md) |
| Contributor rules + hard rules | [`../AGENTS.md`](../AGENTS.md) |
| Phase 4b fix-task prompt drafts | [`fixtures/real/phase4_spawn_tasks.md`](fixtures/real/phase4_spawn_tasks.md) |
