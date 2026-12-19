"""
Root pytest fixtures shared across all test layers.

Automatically imported by pytest for every test module.  Function-scoped
fixtures (the default) give each test a completely isolated environment:
fresh tmp directories, a new ``FileConfigStore``, and a new ``FastAPI``
application instance created via the ``create_app(settings)`` factory.

Session-scoped resources for the live-server E2E layer live in
``tests/e2e/conftest.py`` so they don't slow down unit and integration runs.
"""
from __future__ import annotations

import copy
import functools
import hashlib
import textwrap
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from netcanon.collectors.base import BaseCollector
from netcanon.config import Settings
from netcanon.definitions import LIBRARY_DIR
from netcanon.definitions.schema import DeviceDefinition
from netcanon.models.device import DeviceTarget
from tests.skip_pin import pytest_addoption, pytest_configure  # noqa: F401  (hooks of this conftest)

# ---------------------------------------------------------------------------
# Canned YAML strings written to tmp directories
# ---------------------------------------------------------------------------

CISCO_YAML = textwrap.dedent("""\
    vendor: Cisco
    os: IOS-XE
    type_key: Cisco
    priority: 10
    file_extension: cfg
    connection:
      needs_enable: true
      cisco_more_paging: true
      opnsense_shell_menu: false
    commands:
      pre: []
      config: "show running-config"
      post: []
    prompts:
      trailing:
        - '^\\S+[#>]\\s*$'
    collector:
      strategy: netmiko
      netmiko_device_type: cisco_xe
    notes: Cisco IOS-XE test definition.
""")

OPNSENSE_YAML = textwrap.dedent("""\
    vendor: OPNsense
    os: OPNsense
    type_key: OPNsense
    priority: 10
    file_extension: xml
    connection:
      needs_enable: false
      cisco_more_paging: false
      opnsense_shell_menu: true
    commands:
      pre: []
      config: "cat /conf/config.xml"
      post:
        - "exit"
    prompts:
      trailing:
        - '^root@\\S+:.*[#$]\\s*$'
    collector:
      strategy: paramiko_shell
    notes: OPNsense test definition.
""")


# ---------------------------------------------------------------------------
# Canned SSH output
# ---------------------------------------------------------------------------

CISCO_FAKE_OUTPUT = (
    "Building configuration...\n\n"
    "Current configuration : 1234 bytes\n"
    "!\nversion 17.9\nhostname Router\n!\nend\n"
)
OPNSENSE_FAKE_OUTPUT = (
    '<?xml version="1.0"?>\n'
    "<opnsense><version>25.1</version></opnsense>\n"
)


# ---------------------------------------------------------------------------
# Backup-job polling helper (#27)
# ---------------------------------------------------------------------------

#: Terminal backup-job statuses — a job in one of these has finished running.
TERMINAL_JOB_STATUSES = frozenset({"completed", "partial", "failed"})


def wait_for_job(client, job_id: str, *, timeout: float = 10.0, poll: float = 0.01):
    """Poll ``GET /api/v1/backups/{job_id}`` until the job reaches a terminal
    state, and return that terminal job JSON.

    Since #27, backup dispatch runs on a dedicated background
    ``ThreadPoolExecutor`` (``backup_runner.submit_backup_job``) rather than
    FastAPI ``BackgroundTasks``, so a ``POST /api/v1/backups`` returns while
    the job is still ``pending`` — it is no longer executed synchronously
    before the next request under ``TestClient``.  Any test that needs the
    terminal job state (or a side effect of the run, e.g. the stored config
    file) must wait for completion first.  Mocked collectors finish in
    milliseconds, so this returns almost immediately; ``timeout`` is only a
    backstop against a genuinely stuck job.

    The integration ``client`` fixture applies this automatically after a
    successful backups POST; call it explicitly only when you build your own
    ``TestClient`` (custom collector / settings).

    Args:
        client: A ``TestClient`` (or anything with ``.get(url)`` returning an
            object exposing ``.status_code`` and ``.json()``).
        job_id: The job id from the POST response body.
        timeout: Seconds to wait before raising ``AssertionError``.
        poll: Seconds between polls.

    Raises:
        AssertionError: The job did not reach a terminal state in *timeout*.
    """
    deadline = time.monotonic() + timeout
    last_status: str | None = None
    while True:
        resp = client.get(f"/api/v1/backups/{job_id}")
        if resp.status_code == 200:
            body = resp.json()
            last_status = body.get("status")
            if last_status in TERMINAL_JOB_STATUSES:
                return body
        if time.monotonic() >= deadline:
            raise AssertionError(
                f"job {job_id!r} did not reach a terminal state within "
                f"{timeout}s (last status: {last_status or 'not found'})"
            )
        time.sleep(poll)


class AutoWaitTestClient(TestClient):
    """``TestClient`` that waits for each backup job it creates to finish.

    #27 moved backup dispatch off FastAPI ``BackgroundTasks`` (which
    ``TestClient`` ran synchronously before the next request) onto a
    dedicated background executor, so a ``POST /api/v1/backups`` now returns
    while the job is still ``pending``.  This subclass polls the created job
    to a terminal state right after a successful backups POST, restoring the
    pre-#27 "the job has finished by the next request" timing the existing
    tests were written against — without each test needing an explicit
    :func:`wait_for_job` call.  The response returned is the original
    (``pending``) POST body, so a test asserting the POST itself is
    ``pending`` still passes; only the *timing* is restored.

    Use this in place of ``TestClient`` for any client that POSTs backups and
    then reads the job / its side effects.  Do NOT use it for a client whose
    job is deliberately held non-terminal (e.g. the runner is stubbed so the
    job stays ``pending``) — the post-POST poll would then hit its timeout.
    """

    def post(self, url, *args, **kwargs):
        resp = super().post(url, *args, **kwargs)
        # Only a successful create against the backups *collection* endpoint
        # spawns a job to wait on (not GET /{id}, not a 422/400 rejection,
        # not a POST to some other resource).
        # Match on the URL PATH only (T9): a POST carrying a query string
        # (`/api/v1/backups?x=1`) or a full URL would otherwise fail the
        # endswith and silently skip the wait, leaving tests reading a frozen
        # `pending` snapshot.  No current caller does either, but the path-parse
        # makes the trigger robust to one.
        if resp.status_code == 202 and urlsplit(url).path.rstrip("/").endswith("/api/v1/backups"):
            try:
                job_id = resp.json().get("id")
            except Exception:  # non-JSON / unexpected body — nothing to wait on
                job_id = None
            if job_id:
                wait_for_job(self, job_id)
        return resp


# ---------------------------------------------------------------------------
# FakeCollector — drop-in for real SSH, used by integration and E2E tests
# ---------------------------------------------------------------------------


class FakeCollector(BaseCollector):
    """Synchronous collector that returns canned output without SSH.

    Pass a custom *output* string to tailor the fake response; the default
    is a minimal Cisco running-config snippet suitable for most tests.

    This class is defined here (not in a helper module) so it is importable
    from ``conftest`` without extra sys.path manipulation.
    """

    def __init__(self, output: str = CISCO_FAKE_OUTPUT) -> None:
        self._output = output

    def collect(
        self,
        device: DeviceTarget,
        definition: DeviceDefinition,
    ) -> str:
        """Return the canned output regardless of device or definition."""
        return self._output


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _yaml_contents(directory: Path) -> tuple[tuple[str, str], ...] | None:
    """Each ``*.yaml`` file of *directory* by name and digest, or
    ``None`` where the directory is not there."""
    if not directory.is_dir():
        return None
    return tuple(
        (path.name, hashlib.sha256(path.read_bytes()).hexdigest())
        for path in sorted(directory.glob("*.yaml"))
    )


@pytest.fixture(autouse=True, scope="session")
def _shipped_loads_read_once():
    """Every app a test starts reads the shipped target profiles and
    model families from a copy of one read, not from YAML again.

    An app reads both when it starts (``netcanon.main``), and the
    tests start hundreds: about half a second each, the same files
    every time.  Only a load whose files are byte for byte the shipped
    ones is taken from the copy: a directory a test has added a file
    to, or changed one in, or an operator's own ``model_families/``,
    is read as it stands.  Each app gets a deep copy, so that no test
    sees what another changed.  What is replaced is the name on each
    loader's module, which ``netcanon.main`` looks up when an app
    starts.  A test module that imports a loader binds the loader
    itself, before the session begins; one that looks a loader up on
    its module when a test runs would be given the copy, and read
    nothing, so it takes ``inspect.unwrap`` of the name, which is the
    loader (``test_device_models.py`` does, for each of its tests).
    """
    from netcanon.migration import device_models, target_profiles

    read_profiles = target_profiles.load_profiles_dir
    read_families = device_models.load_model_families
    shipped_profiles = _yaml_contents(LIBRARY_DIR / "target_profiles")
    shipped_families = (LIBRARY_DIR / "model_families").resolve()
    kept: dict[str, object] = {}

    @functools.wraps(read_profiles)
    def profiles(directory: Path):
        if _yaml_contents(directory) != shipped_profiles:
            return read_profiles(directory)
        if "profiles" not in kept:
            kept["profiles"] = read_profiles(directory)
        return copy.deepcopy(kept["profiles"])

    @functools.wraps(read_families)
    def families(definitions_dir: Path):
        own = definitions_dir / "model_families"
        if own.exists() and own.resolve() != shipped_families:
            return read_families(definitions_dir)
        if "families" not in kept:
            kept["families"] = read_families(definitions_dir)
        return copy.deepcopy(kept["families"])

    patch = pytest.MonkeyPatch()
    patch.setattr(target_profiles, "load_profiles_dir", profiles)
    patch.setattr(device_models, "load_model_families", families)
    yield
    patch.undo()


@pytest.fixture()
def sample_definitions_dir(tmp_path: Path) -> Path:
    """Tmp directory populated with two valid YAML definition files.

    Creates the following layout::

        <tmp>/
          definitions/
            cisco/cisco.yaml        (Cisco IOS-XE, strategy=netmiko)
            opnsense/opnsense.yaml  (OPNsense, strategy=paramiko_shell)

    Returns the ``definitions/`` path — pass this to ``Settings.definitions_dir``.
    """
    defs_dir = tmp_path / "definitions"
    (defs_dir / "cisco").mkdir(parents=True)
    (defs_dir / "cisco" / "cisco.yaml").write_text(CISCO_YAML, encoding="utf-8")
    (defs_dir / "opnsense").mkdir()
    (defs_dir / "opnsense" / "opnsense.yaml").write_text(OPNSENSE_YAML, encoding="utf-8")
    # Copy real target profiles in so integration tests can exercise
    # the Tier 3 port-rename UI backend.  Profiles are declarative
    # YAML — no test-specific variant is needed; shipping them under
    # definitions/target_profiles/ is the exact same data the app
    # loads in production.
    repo_profiles = LIBRARY_DIR / "target_profiles"
    if repo_profiles.is_dir():
        import shutil
        shutil.copytree(repo_profiles, defs_dir / "target_profiles")
    return defs_dir


@pytest.fixture()
def unverified_profile_installed(sample_definitions_dir: Path) -> Path:
    """Add the synthetic ``evidence: inferred`` profile to this test's registry.

    No shipped target profile is graded ``inferred``, so the path that
    shows an operator "these port names are not verified" would
    otherwise have nothing to exercise it.  Apply with
    ``@pytest.mark.usefixtures("unverified_profile_installed")`` rather
    than as an argument: marker fixtures are set up before argument
    fixtures, and the file has to be in place before the ``client``
    fixture runs the app lifespan that loads the directory.

    Returns the installed path.
    """
    import shutil

    from tests.fixtures.target_profiles import UNVERIFIED_PROFILE_YAML

    dest = sample_definitions_dir / "target_profiles" / UNVERIFIED_PROFILE_YAML.name
    shutil.copyfile(UNVERIFIED_PROFILE_YAML, dest)
    return dest


@pytest.fixture()
def test_settings(sample_definitions_dir: Path, tmp_path: Path) -> Settings:
    """``Settings`` instance wired to test-only tmp directories.

    * ``definitions_dir``   → ``<tmp>/definitions/`` (two test definitions)
    * ``configs_dir``       → ``<tmp>/configs/``      (empty initially)
    * ``backup_concurrency`` → ``1`` — tests default to serial execution
      so device status transitions are deterministic and ordering-sensitive
      assertions stay stable.  Override per-test via
      ``test_settings.model_copy(update={"backup_concurrency": N})`` when
      you explicitly want to exercise the thread pool.
    """
    configs_dir = tmp_path / "configs"
    configs_dir.mkdir()
    return Settings(
        definitions_dir=sample_definitions_dir,
        configs_dir=configs_dir,
        backup_concurrency=1,
    )


@pytest.fixture()
def test_app(test_settings: Settings):
    """Fresh ``FastAPI`` application instance created from *test_settings*.

    Each test that requests this fixture gets an independent application with
    its own in-memory job registry and its own ``FileConfigStore``.
    """
    from netcanon.main import create_app

    return create_app(test_settings)


@pytest.fixture()
def fake_collector() -> FakeCollector:
    """A ``FakeCollector`` returning the default Cisco canned output."""
    return FakeCollector()


# ---------------------------------------------------------------------------
# Config limits off — for the tests that measure what code COSTS.
# ---------------------------------------------------------------------------


@pytest.fixture()
def no_config_limits():
    """Run the test with no limit on what a config may make.

    A parse that opens no scope runs under the standard limits
    (``netcanon.migration.limits``), and a test of COST builds texts
    no device has: forty thousand ports on one LAG, to see that the
    lines of one record do not cost their square.  The limits refuse
    such a text, and a refused text is quick -- so a cost test would
    pass on code that is slow, having timed the refusal.  Under this
    fixture nothing is refused for size.  The deadline stays in force,
    an hour away, so that the parsers' loops look at the clock as they
    do on a request and what is timed is the code a request runs.
    """
    from dataclasses import replace

    from netcanon.migration.limits import UNLIMITED, limits_scope

    with limits_scope(replace(UNLIMITED, name="uncounted", seconds=3600.0)):
        yield


# ---------------------------------------------------------------------------
# Keyring mock — autouse so every test gets a working keyring backend.
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _mock_keyring(monkeypatch):
    """Mock ``keyring.get_password`` / ``set_password`` for every test.

    Why this fixture exists:

    * On Windows (the maintainer's host) `keyring` resolves to Windows
      Credential Manager automatically — tests pass without setup.
    * On Ubuntu CI runners (no GUI, no SecretService daemon) `keyring`
      falls back to the ``fail`` backend that raises
      :class:`keyring.errors.NoKeyringError` on every call.  Tests that
      touch credential storage (e.g. via
      :func:`netcanon.security.credentials.encrypt`) blow up.

    The fix: per-test mock with an in-memory dict.  Tests get isolation
    (each starts with empty storage) plus deterministic cross-platform
    behaviour (no host-keyring dependency).

    Tests that explicitly want to verify keyring behaviour (e.g.
    ``tests/unit/test_credentials.py``) supply their own per-class
    autouse fixtures that take precedence in their narrower scope.

    Also resets ``netcanon.security.credentials._fernet`` between
    tests so a key generated in one test doesn't bleed into the next
    via the lazy global cache.
    """
    import keyring

    storage: dict[tuple[str, str], str | None] = {}

    def _fake_get_password(service: str, username: str) -> str | None:
        return storage.get((service, username))

    def _fake_set_password(service: str, username: str, password: str) -> None:
        storage[(service, username)] = password

    monkeypatch.setattr(keyring, "get_password", _fake_get_password)
    monkeypatch.setattr(keyring, "set_password", _fake_set_password)

    # If the maintainer has NETCANON_FERNET_KEY exported in their shell
    # (e.g. they're testing container behaviour locally), unset it for
    # the duration of each test so the mocked keyring above is what
    # tests actually exercise.  Tests that explicitly want to verify
    # the env-var-priority tier set the var themselves via monkeypatch
    # (see ``tests/unit/test_credentials.py::TestEnvVarKey``).
    monkeypatch.delenv("NETCANON_FERNET_KEY", raising=False)

    # Reset the lazy ``_fernet`` cache so each test re-derives a key
    # from the (mocked) keyring rather than carrying state across tests.
    try:
        from netcanon.security import credentials as _creds
        monkeypatch.setattr(_creds, "_fernet", None)
    except ImportError:
        # Module not available in some test layers; skip silently.
        pass
