"""
The Windows installer's layout: laid out as the build script says, and
started as the installed application starts.

``setup_desktop.py`` tells cx_Freeze which files go where in the
install directory, and the installed application reads them from
there: ``desktop_settings()``, when ``sys.frozen`` is set, looks for
the device library in ``definitions/`` beside the executable and keeps
what it writes under ``%APPDATA%\\Netcanon``.  The MSI is built only
for a release (and that job is parked), and no test read the build
script: a script that put the library somewhere the application does
not look would have shipped an installer that does not start, and the
first to see it would have been an operator.

This module runs the build script with a stand-in for cx_Freeze that
records what the script hands it (so cx_Freeze need not be installed),
copies each ``include_files`` entry to where the script says, sets
``sys.frozen`` and ``sys.executable`` as the installed executable has
them, and starts the embedded server on what ``desktop_settings()``
then returns, with the arguments ``DesktopApp`` gives it.  What the
server answers is compared with the shipped library read by other
code, from the source tree.

What it cannot see: the modules cx_Freeze copies.  The application
still runs from the source tree, so a package-data file cx_Freeze
leaves out of ``lib/`` is not found missing here, and the pages are
rendered from the source templates.  The templates entry is held to
the directory the page code reads instead.  Nor does it build an MSI:
the shortcut is checked against the executable's name, not clicked.
"""
from __future__ import annotations

import json
import logging
import os
import runpy
import shutil
import socket
import sys
import time
import types
import urllib.request
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

import pytest

import netcanon
from netcanon.api.routes import ui
from netcanon.config import Settings
from netcanon.definitions import LIBRARY_DIR
from netcanon.definitions.loader import DefinitionLoader
from netcanon.main import create_app
from netcanon.migration.device_models import load_model_families_dir
from netcanon.migration.target_profiles import load_profiles_dir
from netcanon_desktop.server import ServerThread
from netcanon_desktop.settings import desktop_settings
from tests.conftest import FakeCollector

pytestmark = pytest.mark.desktop

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILD_SCRIPT = REPO_ROOT / "setup_desktop.py"
CAPTURE_2930F = (
    REPO_ROOT / "tests/fixtures/real/aruba_aoss/hpe_community_2930f_wc1607_intervlan.cfg"
).read_text(encoding="utf-8")
#: What the stand-in collector returns for a backup.
BACKUP_TEXT = "set system host-name layout-check\n"
#: The pages the desktop window can show.
PAGES = ("/", "/jobs", "/schedules", "/configs", "/devices", "/definitions", "/migrate", "/sanitize")


# ---------------------------------------------------------------------------
# The build script, run with a stand-in for cx_Freeze
# ---------------------------------------------------------------------------


@dataclass
class _Build:
    """What ``setup_desktop.py`` handed cx_Freeze."""

    options: dict
    executables: list[dict]

    @property
    def include_files(self) -> list[tuple[str, str]]:
        return [tuple(entry) for entry in self.options["build_exe"]["include_files"]]

    @property
    def target_name(self) -> str:
        (executable,) = self.executables
        return executable["target_name"]


def _run_build_script() -> _Build:
    calls: dict = {"setup": [], "executables": []}

    def setup(**kwargs: object) -> None:
        calls["setup"].append(kwargs)

    class Executable:
        def __init__(self, *args: object, **kwargs: object) -> None:
            assert not args, "the build script names every Executable argument"
            calls["executables"].append(kwargs)

    stand_in = types.ModuleType("cx_Freeze")
    stand_in.setup = setup
    stand_in.Executable = Executable
    with (
        patch.dict(sys.modules, {"cx_Freeze": stand_in}),
        # The icon is drawn with Pillow into a temporary file; neither
        # is the layout's business.
        patch("netcanon_desktop.icons.write_ico", return_value=Path("netcanon.ico")),
        patch.object(sys, "argv", [str(BUILD_SCRIPT), "bdist_msi"]),
    ):
        runpy.run_path(str(BUILD_SCRIPT), run_name="__main__")
    (kwargs,) = calls["setup"]
    return _Build(options=kwargs["options"], executables=calls["executables"])


def _files(root: Path) -> list[str]:
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


# ---------------------------------------------------------------------------
# An install directory, and the application started from it
# ---------------------------------------------------------------------------


@dataclass
class _Installed:
    build: _Build
    install: Path
    appdata: Path
    settings: Settings
    laid_out: list[str]


@pytest.fixture(scope="module")
def installed(tmp_path_factory: pytest.TempPathFactory) -> _Installed:
    """The install directory the build script describes, and the
    settings the installed application starts with."""
    build = _run_build_script()
    root = tmp_path_factory.mktemp("msi")
    install = root / "Program Files" / "Netcanon"
    install.mkdir(parents=True)
    for source, target in build.include_files:
        source_path = Path(source)
        assert source_path.exists(), f"the build script ships {source_path}, which does not exist"
        assert source_path.resolve().is_relative_to(REPO_ROOT), f"{source_path} is outside the repository"
        destination = install / target
        assert destination.resolve().is_relative_to(install.resolve()), f"{target} is outside the install directory"
        if source_path.is_dir():
            shutil.copytree(source_path, destination)
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source_path, destination)
    appdata = root / "AppData" / "Roaming"
    appdata.mkdir(parents=True)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    # The port is the one setting a test cannot leave at its default;
    # it reaches the settings the way an operator's does.
    (appdata / "Netcanon").mkdir()
    (appdata / "Netcanon" / "preferences.json").write_text(json.dumps({"port": port}), encoding="utf-8")
    laid_out = _files(install)
    with (
        patch.object(sys, "frozen", True, create=True),
        patch.object(sys, "executable", str(install / build.target_name)),
        patch.dict(os.environ, {"APPDATA": str(appdata)}),
    ):
        settings = desktop_settings()
    return _Installed(build=build, install=install, appdata=appdata, settings=settings, laid_out=laid_out)


class _Warnings(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(f"{record.name}: {record.getMessage()}")


@dataclass
class _Running:
    port: int
    warnings: list[str]


@pytest.fixture(scope="module")
def running(installed: _Installed) -> Iterator[_Running]:
    """The embedded server of the installed application, started with
    the arguments ``DesktopApp`` gives it (its log level aside)."""
    settings = installed.settings
    caught = _Warnings()
    logger = logging.getLogger("netcanon.migration.device_models")
    with ExitStack() as stack:
        stack.enter_context(patch(
            "netcanon.api.routes.backups.get_collector", return_value=FakeCollector(output=BACKUP_TEXT),
        ))
        logger.addHandler(caught)
        stack.callback(logger.removeHandler, caught)
        server = ServerThread(
            app=create_app(settings),
            host=settings.host,
            port=settings.port,
            log_level="critical",
            config_limits=settings.config_limits,
        )
        server.start()
        stack.callback(server.join, timeout=5.0)
        stack.callback(server.stop)
        server.wait_ready(timeout=10.0)
        yield _Running(port=settings.port, warnings=caught.messages)


def _get(port: int, path: str) -> bytes:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as resp:
        assert resp.status == 200, path
        return resp.read()


def _post(port: int, path: str, body: dict) -> dict:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as resp:
        assert resp.status in (200, 202), path
        return json.loads(resp.read().decode("utf-8"))


def _backup(port: int) -> dict:
    """A backup of one device, run to its end (the response to the POST
    is always ``pending``)."""
    job = _post(port, "/api/v1/backups/", {"devices": [{
        "type_key": "Juniper", "host": "192.0.2.10",
        "credentials": {"username": "admin", "password": "fake-test-password"},
    }]})
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        job = json.loads(_get(port, f"/api/v1/backups/{job['id']}"))
        if job["status"] in ("completed", "partial", "failed"):
            return job
        time.sleep(0.1)
    raise AssertionError(f"the backup did not finish: {job['status']}")


def _declared_plan(port: int) -> dict:
    return _post(port, "/api/v1/migration/plan", {
        "source": "aruba_aoss", "target": "aruba_aoss", "raw_text": CAPTURE_2930F,
        "source_deployment": {"mode": "standalone", "members": [{"model": "JL260A"}]},
        "target_deployment": {"mode": "stacked", "members": [{"model": "JL322A", "modules": {"A": "JL083A"}}]},
    })


# ---------------------------------------------------------------------------
# The layout
# ---------------------------------------------------------------------------


class TestTheLayout:
    def test_the_library_is_where_the_application_looks(self, installed: _Installed) -> None:
        definitions = installed.settings.definitions_dir
        assert definitions == installed.install / "definitions", definitions
        assert definitions.is_dir(), (
            "the installed application looks for the device library in "
            "definitions/ beside the executable, and the build script puts nothing there"
        )
        assert _files(definitions) == _files(LIBRARY_DIR)

    def test_what_it_writes_goes_under_appdata(self, installed: _Installed) -> None:
        assert installed.settings.configs_dir == installed.appdata / "Netcanon" / "configs"
        assert installed.settings.effective_data_dir == installed.appdata / "Netcanon"

    def test_the_templates_go_where_the_pages_read_them(self, installed: _Installed) -> None:
        # cx_Freeze puts the packages under lib/; the page code reads
        # the templates from the package's own directory.
        package = Path(netcanon.__file__).resolve().parent
        read_from = ui._TEMPLATES_DIR
        assert read_from == package / "templates"
        expected = (str(read_from), f"lib/{read_from.relative_to(package.parent).as_posix()}")
        entries = [(str(Path(s).resolve()), t) for s, t in installed.build.include_files]
        assert expected in entries, entries
        assert _files(installed.install / expected[1]) == _files(read_from)

    def test_the_notices_ship_beside_the_executable(self, installed: _Installed) -> None:
        # The MSI redistributes LGPL binaries; their notices go with it.
        for name, source in (("LICENSE.txt", "LICENSE"), ("THIRD-PARTY-NOTICES.txt", "THIRD-PARTY-NOTICES.txt")):
            assert (installed.install / name).read_bytes() == (REPO_ROOT / source).read_bytes(), name

    def test_the_shortcut_starts_the_executable(self, installed: _Installed) -> None:
        (executable,) = installed.build.executables
        entry_point = (REPO_ROOT / executable["script"]).resolve()
        assert entry_point == (REPO_ROOT / "netcanon_desktop" / "__main__.py").resolve()
        shortcuts = installed.build.options["bdist_msi"]["data"]["Shortcut"]
        assert shortcuts, "the installer makes no shortcut"
        for row in shortcuts:
            assert row[4] == f"[TARGETDIR]{installed.build.target_name}", row


# ---------------------------------------------------------------------------
# The application started from it
# ---------------------------------------------------------------------------


class TestTheInstalledApplication:
    def test_every_shipped_definition_is_served(self, running: _Running) -> None:
        shipped = sorted(DefinitionLoader(LIBRARY_DIR).load_all())
        assert shipped, "the source tree ships no device definition"
        listed = json.loads(_get(running.port, "/api/v1/definitions/"))
        assert sorted(d["type_key"] for d in listed) == shipped
        for type_key in shipped:
            assert json.loads(_get(running.port, f"/api/v1/definitions/{type_key}"))["type_key"] == type_key

    def test_every_shipped_target_profile_is_served(self, running: _Running) -> None:
        shipped = sorted(load_profiles_dir(LIBRARY_DIR / "target_profiles"))
        assert shipped, "the source tree ships no target profile"
        profiles = json.loads(_get(running.port, "/api/v1/migration/target-profiles"))
        assert sorted(f"{p['vendor']}/{p['model']}" for p in profiles) == shipped
        for profile in profiles:
            for field in ("deployment_state", "evidence", "evidence_ref", "caveat"):
                assert field in profile, (profile["vendor"], profile["model"], field)

    def test_the_shipped_families_load_once_and_quietly(self, running: _Running) -> None:
        shipped = sorted(load_model_families_dir(LIBRARY_DIR / "model_families").families)
        assert shipped, "the source tree ships no model family"
        families = json.loads(_get(running.port, "/api/v1/migration/model-families"))
        assert sorted(f"{f['vendor']}/{f['family']}" for f in families) == shipped
        # The library beside the executable is a copy of the one in the
        # package: the copy must be taken for the same families, not
        # refused as a second set, one warning a family at every start.
        assert running.warnings == []

    def test_the_pages_render(self, running: _Running) -> None:
        for page in PAGES:
            assert b"data-testid=" in _get(running.port, page), page

    def test_a_declared_plan_pairs_the_ports(self, running: _Running) -> None:
        job = _declared_plan(running.port)
        assert job["status"] != "failed", job.get("error")
        assert len(job["port_mapping_plan"]["pairings"]) == 52
        assert job["port_renames"]["49"] == "1/A1"

    def test_a_backup_is_kept_under_appdata(self, installed: _Installed, running: _Running) -> None:
        before = set(_files(installed.settings.configs_dir))
        job = _backup(running.port)
        assert job["status"] == "completed", job
        (stored,) = set(_files(installed.settings.configs_dir)) - before
        assert Path(stored).name.startswith("Juniper_"), stored
        assert (installed.settings.configs_dir / stored).read_text(encoding="utf-8") == BACKUP_TEXT

    def test_the_install_directory_is_only_read(self, installed: _Installed, running: _Running) -> None:
        # An MSI installs under Program Files, which the operator
        # cannot write to: whatever the application writes there fails
        # on the installed copy and nowhere else.
        _backup(running.port)
        _declared_plan(running.port)
        _get(running.port, "/configs")
        assert _files(installed.install) == installed.laid_out
