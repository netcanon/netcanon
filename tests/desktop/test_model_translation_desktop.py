"""
Desktop smoke test — the embedded server does model-to-model port
mapping exactly as the web platform does.

Device-model families are data and the mapping is server logic, so the
desktop platform needs no code of its own.  What it does need is for
the embedded ``ServerThread`` to load the families at startup, serve
them, compile an inventory, read the source device out of a config and
run a plan with both devices declared.
This proves each, so a change that wires the feature into the web
app only (a lifespan step the desktop build skips, say) fails on the
desktop tier and not only on the web tier.

Complements ``tests/integration/test_migration_models_api.py``
(TestClient).
"""

from __future__ import annotations

import json
import logging
import shutil
import socket
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

import pytest

from netcanon.config import Settings
from netcanon.definitions import LIBRARY_DIR
from netcanon.main import create_app
from netcanon_desktop.server import ServerThread
from tests.conftest import FakeCollector

pytestmark = pytest.mark.desktop

REPO_ROOT = Path(__file__).resolve().parents[2]
CAPTURE_2930F = (
    REPO_ROOT / "tests/fixtures/real/aruba_aoss/hpe_community_2930f_wc1607_intervlan.cfg"
).read_text(encoding="utf-8")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _settings(tmp_path: Path) -> Settings:
    # The whole shipped library, as the MSI lays it out next to the
    # executable: device definitions, target profiles and model
    # families under one definitions directory.
    defs = tmp_path / "definitions"
    shutil.copytree(LIBRARY_DIR, defs)
    configs_dir = tmp_path / "configs"
    configs_dir.mkdir()
    return Settings(
        definitions_dir=defs, configs_dir=configs_dir, backup_concurrency=1,
    )


def _get(port: int, path: str) -> object:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as resp:
        assert resp.status == 200, path
        return json.loads(resp.read().decode("utf-8"))


def _get_text(port: int, path: str) -> str:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as resp:
        assert resp.status == 200, path
        return resp.read().decode("utf-8")


def _post(port: int, path: str, body: dict) -> object:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as resp:
        assert resp.status == 200, path
        return json.loads(resp.read().decode("utf-8"))


def _post_job(port: int, path: str, body: dict) -> tuple[str, dict]:
    """POST a plan request; return the job disposition the response
    header carries, and the job."""
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as resp:
        assert resp.status == 200, path
        return resp.headers["X-Netcanon-Job-Status"], json.loads(resp.read().decode("utf-8"))


def _post_raw(port: int, path: str, body: bytes) -> tuple[int, object]:
    """POST bytes as they are; return the status and the decoded body,
    whatever the status."""
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


_EOS_ONE_ROUTED_PORT = """hostname sw
!
interface Ethernet1
   no switchport
   ip address 192.0.2.1/24
!
end
"""

#: An OPNsense lagg.  Its members are NICs assigned to nothing (OPNsense
#: adds no other to a lagg): the config has an interface for ``lagg0``
#: and none for ``igb0`` or ``igb1``, and the parser gives each a
#: record of its own.
_OPNSENSE_LAGG = """<?xml version="1.0"?>
<opnsense>
  <system>
    <hostname>fw</hostname>
  </system>
  <interfaces>
    <lan>
      <if>lagg0</if>
      <enable>1</enable>
      <ipaddr>10.0.0.2</ipaddr>
      <subnet>24</subnet>
    </lan>
  </interfaces>
  <laggs>
    <lagg>
      <members>igb0,igb1</members>
      <laggif>lagg0</laggif>
      <proto>lacp</proto>
    </lagg>
  </laggs>
</opnsense>
"""

#: An AOS-S config with no ``interface`` stanza: every port is named
#: by a VLAN's list or by the ``trunk`` line alone.
_AOSS_NO_STANZA = """; JL259A Configuration Editor; Created on release #WC.16.11.0003
hostname "sw"
trunk 1-2 trk1 lacp
vlan 1
   name "DEFAULT_VLAN"
   no untagged 3-5
   exit
vlan 10
   name "users"
   untagged 3-4
   exit
vlan 20
   name "voice"
   untagged 5
   tagged 4,Trk1
   exit
"""


def _stanzas_of(rendered: str) -> dict[str, list[str]]:
    """``interface`` header -> the indented lines under it."""
    out: dict[str, list[str]] = {}
    name = None
    for line in rendered.splitlines():
        if line.startswith("interface "):
            name = line[len("interface "):].strip()
            out[name] = []
        elif name is not None and line[:1] in (" ", "\t"):
            out[name].append(line.strip())
        else:
            name = None
    return out


class TestModelTranslationServedByEmbeddedServer:
    def test_families_inventory_and_a_declared_plan(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture,
    ) -> None:
        caplog.set_level(logging.WARNING, logger="netcanon.migration.device_models")
        app = create_app(_settings(tmp_path))
        port = _free_port()
        target = {
            "mode": "stacked",
            "members": [{"model": "JL322A", "modules": {"A": "JL083A"}}],
        }
        with patch(
            "netcanon.api.routes.backups.get_collector",
            return_value=FakeCollector(output="! noop\n"),
        ):
            server = ServerThread(app, port=port, log_level="critical")
            server.start()
            try:
                server.wait_ready(timeout=10.0)
                families = _get(port, "/api/v1/migration/model-families")
                migrate_page = _get_text(port, "/migrate")
                inventory = _post(port, "/api/v1/migration/inventory", {
                    "codec": "aruba_aoss", "deployment": target,
                })
                proposal = _post(port, "/api/v1/migration/detect-deployment", {
                    "source": "aruba_aoss", "raw_text": CAPTURE_2930F,
                })
                unstated = _post(port, "/api/v1/migration/detect-deployment", {
                    "source": "aruba_aoss", "raw_text": 'hostname "sw"\n',
                })
                # A source device chosen by hand, checked as the
                # proposal is: the 24-port model, against a 48-port
                # config.
                declared = _post(port, "/api/v1/migration/detect-deployment", {
                    "source": "aruba_aoss", "raw_text": CAPTURE_2930F,
                    "deployment": {
                        "mode": "standalone", "members": [{"model": "2930F-24G-4SFP"}],
                    },
                })["declared"]
                job = _post(port, "/api/v1/migration/plan", {
                    "source": "aruba_aoss",
                    "target": "aruba_aoss",
                    "raw_text": CAPTURE_2930F,
                    "source_deployment": {
                        "mode": "standalone", "members": [{"model": "JL260A"}],
                    },
                    "target_deployment": target,
                })
            finally:
                server.stop()
                server.join(timeout=5.0)

        # The shipped families are loaded.  The definitions directory
        # here IS a copy of the library, as on an installed desktop:
        # the copy must be recognised as the same families, not
        # refused as a conflicting second set -- which would show as
        # one warning per family at every start.
        keys = [f"{f['vendor']}/{f['family']}" for f in families]
        assert "aruba_aoss/2930F" in keys and "aruba_aoss/2930M" in keys
        loader_warnings = [
            record.getMessage() for record in caplog.records
            if record.name == "netcanon.migration.device_models"
        ]
        assert not loader_warnings, loader_warnings

        # An inventory is compiled on the server, by the naming rule.
        names = [p["name"] for p in inventory["ports"]]
        assert names[0] == "1/1" and names[-1] == "1/A4"

        # The source device is read out of the config itself.
        assert proposal["deployment"] == {
            "mode": "standalone",
            "members": [{"model": "2930F-48G-4SFP", "id": None, "modules": {}}],
        }
        assert proposal["consistent"] is True
        assert (proposal["used_port_count"], proposal["missing_port_count"]) == (52, 0)
        assert proposal["notes"] == []
        # With nothing proposed nothing was checked, and the first note
        # is the reason.
        assert unstated["deployment"] is None and unstated["consistent"] is None
        assert "does not say which device" in unstated["notes"][0]
        # The declared device: ports 1 to 28, and the config uses more.
        assert proposal["declared"] is None
        assert declared["consistent"] is False and declared["used_port_count"] == 52
        assert declared["missing_port_count"] == len(declared["missing_ports"]) > 0
        assert all(int(name) > 28 for name in declared["missing_ports"])

        # A plan with both devices declared pairs ports by position.
        # It is ``partial`` for the manager account alone, which holds
        # no password in this printout and which AOS-S does not write.
        assert job["status"] == "partial"
        assert job["error"] == (
            "The target left out 1 record(s), or wrote them otherwise than "
            "the source states them, for a reason of its own; the job's "
            "warnings name each."
        )
        assert job["port_renames"]["49"] == "1/A1"
        assert len(job["port_mapping_plan"]["pairings"]) == 52
        assert "untagged 1/48,1/A1-1/A4" in job["rendered"]

        # The desktop window shows the same page as the browser: the
        # device pickers and the port-plan strip are in it, with the
        # script that drives them (a partial missing from the tree is a
        # template error here; one missing from a built wheel or MSI is
        # not something this test can see -- the Docker smoke job asks a
        # built image for this page).
        for testid in (
            "migrate-device-source-model-select",
            "migrate-device-target-mode-select",
            "migrate-device-source-note",
            "migrate-rename-plan",
            # The region above the table that scrolls by itself, and
            # the line that says why Apply is held.
            "migrate-rename-modal-top",
            "migrate-rename-apply-why",
        ):
            assert f'data-testid="{testid}"' in migrate_page, testid
        for function in (
            "function renderPortPlan", "function applyDeviceDeclarations",
            "function detectSourceDevice", "function forgetAcceptedDecisions",
            "function rebuildRenameTableSoon", "function refreshRenameModal",
        ):
            assert function in migrate_page, function

    def test_other_names_and_a_unit_with_no_tag(self, tmp_path: Path) -> None:
        """Two things a job says, through the embedded server: the
        names of the config that are no hardware port, which the
        page draws a row for, and a sub-interface that moved with
        its port and took no tag with it.  And the page the desktop
        window shows reads the first and has a section for it."""
        app = create_app(_settings(tmp_path))
        port = _free_port()
        lag = (
            "; JL260A Configuration Editor; Created on release #WC.16.07.0002\n"
            'hostname "sw"\ntrunk 51-52 trk1 lacp\n'
            "vlan 1\n   untagged 1-50\n   tagged Trk1\n   exit\n"
        )
        unit = "\n".join([
            "!Version ArubaOS-CX FL.10.10.1010", "hostname r1", "!",
            "interface 1/1/1", "    no shutdown", "    routing",
            "interface 1/1/1.54", "    no shutdown",
            "    ip address 10.54.0.1/24", "",
        ])
        with patch(
            "netcanon.api.routes.backups.get_collector",
            return_value=FakeCollector(output="! noop\n"),
        ):
            server = ServerThread(app, port=port, log_level="critical")
            server.start()
            try:
                server.wait_ready(timeout=10.0)
                migrate_page = _get_text(port, "/migrate")
                same = _post(port, "/api/v1/migration/plan", {
                    "source": "aruba_aoss", "target": "aruba_aoss", "raw_text": lag,
                })
                renamed = _post(port, "/api/v1/migration/plan", {
                    "source": "aruba_aoss", "target": "aruba_aoss", "raw_text": lag,
                    "port_rename_map": {"trk1": "trk7"},
                })
                moved = _post(port, "/api/v1/migration/plan", {
                    "source": "aruba_aoscx", "target": "arista_eos", "raw_text": unit,
                    "source_profile": "aruba_aoscx/6300M-48G-PoE4-SFP56",
                    "target_profile": "arista_eos/DCS-7050SX-64",
                })
                other_case = _post(port, "/api/v1/migration/plan", {
                    "source": "cisco_iosxe_cli", "target": "arista_eos",
                    "raw_text": "\n".join([
                        "!", "version 17.9", "hostname r1", "!",
                        "interface GigabitEthernet1/0/1", " description PARENT", "!",
                        "interface gigabitethernet1/0/1.54", " encapsulation dot1Q 54",
                        " ip address 10.54.0.1 255.255.255.0", "!", "end", "",
                    ]),
                    "source_profile": "cisco_iosxe/C9300-24P",
                    "target_profile": "arista_eos/DCS-7050SX-64",
                })
            finally:
                server.stop()
                server.join(timeout=5.0)

        assert same["port_renames"] == {} and same["source_other_names"] == ["trk1"]
        assert renamed["port_renames"] == {"trk1": "trk7"}
        assert "trunk 51-52 trk7 lacp" in renamed["rendered"]

        plan = moved["port_mapping_plan"]
        assert plan["untagged_units"] == {"1/1/1.54": "Ethernet1.54"}
        assert plan["unresolved_ports"] == ["1/1/1.54"] and moved["status"] == "partial"

        # A unit typed in another letter case than its port moved
        # with it too; the plan does not vouch for it, and says so
        # in a field the page reads for the row's text.
        plan = other_case["port_mapping_plan"]
        assert plan["unvouched_units"] == {"gigabitethernet1/0/1.54": "Ethernet1.54"}
        assert plan["unresolved_ports"] == ["gigabitethernet1/0/1.54"]
        assert other_case["status"] == "partial"

        for needed in (
            "_lastJob.source_other_names", "'Other names in the config'",
            "hasOtherNames", "plan.untagged_units", "plan.unvouched_units",
            "'moved with its port to '",
        ):
            assert needed in migrate_page, needed

    def test_no_devices_says_what_the_run_did(self, tmp_path: Path) -> None:
        """A warning is not a status, through the embedded server.
        With no devices declared, a job in which two source names
        ended on one name and a port was dropped is ``partial``, says
        which as data, and is settled by entries of the port map --
        on a category pane as on ``/plan``.  And the page the desktop
        window shows has the strip that says so, the marks, and the
        link that acknowledges a drop."""
        app = create_app(_settings(tmp_path))
        port = _free_port()
        body = {
            "source": "juniper_junos", "target": "cisco_iosxe_cli",
            "raw_text": "\n".join([
                "set system host-name r1",
                "set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24",
                "set interfaces lo0 unit 0 family inet address 192.0.2.1/32",
                # An ``irb`` and a ``vlan`` unit of one VLAN: both are
                # ``Vlan100`` on IOS-XE.
                "set interfaces irb unit 100 family inet address 192.0.2.65/26",
                "set interfaces vlan unit 100 family inet address 192.0.2.2/32",
                "set interfaces fxp0 unit 0 family inet address 198.51.100.9/24",
                "",
            ]),
        }
        decided = {**body, "port_rename_map": {"vlan.100": "Loopback2", "fxp0": None}}
        # A name the translator cannot read (the port of a virtual
        # router, which has no slot) and a tunnel AOS-S has no form
        # for: left as the source has it, and dropped.
        unread = {
            "source": "cisco_iosxe_cli", "target": "aruba_aoss",
            "raw_text": "\n".join([
                "!", "version 17.9", "hostname r1", "!",
                "interface GigabitEthernet1/0/1", " description one", "!",
                "interface GigabitEthernet1", " description two", "!",
                "interface Tunnel7", " ip address 10.77.0.1 255.255.255.0", "!",
                "end", "",
            ]),
        }
        kept = {**unread, "port_rename_map": {"GigabitEthernet1": "24", "Tunnel7": None}}
        # A sub-interface that states no tag goes with its port and
        # none: held for it, and settled by an entry for the unit.
        untagged = {
            "source": "dell_os10", "target": "arista_eos",
            "raw_text": "\n".join([
                "! Version 10.5.4.0", "!", "hostname r1", "!",
                "interface ethernet1/1/1", " no shutdown", " no switchport", "!",
                "interface ethernet1/1/1.54", " no shutdown",
                " ip address 10.54.0.1/24", "!", "",
            ]),
        }
        unit_kept = {**untagged, "port_rename_map": {"ethernet1/1/1.54": "Ethernet1.54"}}
        with patch(
            "netcanon.api.routes.backups.get_collector",
            return_value=FakeCollector(output="! noop\n"),
        ):
            server = ServerThread(app, port=port, log_level="critical")
            server.start()
            try:
                server.wait_ready(timeout=10.0)
                migrate_page = _get_text(port, "/migrate")
                said, job = _post_job(port, "/api/v1/migration/plan", body)
                pane_said, pane = _post_job(port, "/api/v1/migration/plan/vlans", body)
                settled_said, settled = _post_job(port, "/api/v1/migration/plan", decided)
                pane_settled_said, pane_settled = _post_job(
                    port, "/api/v1/migration/plan/snmp", decided,
                )
                unread_said, unread_job = _post_job(port, "/api/v1/migration/plan", unread)
                kept_said, kept_job = _post_job(port, "/api/v1/migration/plan/ports", kept)
                untagged_said, untagged_job = _post_job(
                    port, "/api/v1/migration/plan", untagged,
                )
                unit_kept_said, unit_kept_job = _post_job(
                    port, "/api/v1/migration/plan/vlans", unit_kept,
                )
                blank_status, blank = _post_raw(
                    port, "/api/v1/migration/plan",
                    b'{"source":"aruba_aoss","target":"aruba_aoss","raw_text":"x",'
                    b'"port_rename_map":{"1":""}}',
                )
                unseen_status, unseen = _post_raw(
                    port, "/api/v1/migration/plan",
                    b'{"source":"aruba_aoss","target":"aruba_aoss","raw_text":"x",'
                    b'"port_rename_map":{"1":"\\u200b"}}',
                )
            finally:
                server.stop()
                server.join(timeout=5.0)

        assert unread_said == "partial"
        assert unread_job["untranslated_ports"] == ["GigabitEthernet1"]
        assert unread_job["unresolved_ports"] == ["Tunnel7"]
        assert unread_job["fused_ports"] == {}
        assert kept_said == "completed" and kept_job["error"] is None
        assert (kept_job["untranslated_ports"], kept_job["unresolved_ports"]) == ([], [])
        assert untagged_said == "partial"
        assert untagged_job["untagged_units"] == {"ethernet1/1/1.54": "Ethernet1.54"}
        assert untagged_job["error"].startswith(
            "Port names are not settled: 1 sub-interface(s) went with their "
            "port with no 802.1Q tag"
        )
        assert unit_kept_said == "completed" and unit_kept_job["error"] is None
        assert unit_kept_job["untagged_units"] == {}
        assert "interface Ethernet1.54" in unit_kept_job["rendered"]
        assert blank_status == 422
        assert blank["detail"][0]["loc"] == ["body", "port_rename_map"]
        assert "must not be blank ('1')" in blank["detail"][0]["msg"]
        # A target that draws nothing -- a zero-width space -- is blank.
        assert unseen_status == 422
        assert "must not be blank ('1')" in unseen["detail"][0]["msg"]

        for header, answer in ((said, job), (pane_said, pane)):
            assert header == "partial" and answer["status"] == "partial"
            assert answer["fused_ports"] == {"Vlan100": ["irb.100", "vlan.100"]}
            assert answer["unresolved_ports"] == ["fxp0"]
            assert answer["error"].startswith(
                "Port names are not settled: 1 name(s) in the output received "
                "more than one source name"
            )
            assert answer["port_mapping_plan"] is None
        for header, answer in ((settled_said, settled), (pane_settled_said, pane_settled)):
            assert header == "completed" and answer["status"] == "completed"
            assert (answer["fused_ports"], answer["unresolved_ports"]) == ({}, [])
            assert answer["error"] is None and answer["port_drops"] == ["fxp0"]
            assert "interface Loopback2" in answer["rendered"]

        for needed in (
            "function jobNamesNotSettled", "'Port names are not settled'",
            "'migrate-rename-names-fused'", "'migrate-rename-names-accept'",
            "'migrate-rename-ack-drop-'", "outcome === 'unsettled'",
            # A name left under its source name: its chip, its row's
            # link, and the job's account deciding what holds Apply.
            "'migrate-rename-names-left'", "'migrate-rename-keep-'",
            "'(left under its source name)'", "function jobFusedRows",
            "function portRowAsSent", "job.untranslated_ports",
            # A unit sent with no tag: its chip, its row's link.
            "job.untagged_units", "'migrate-rename-names-untagged'",
            "'keep where it went'",
        ):
            assert needed in migrate_page, needed

    def test_a_port_not_found_by_its_hardware(self, tmp_path: Path) -> None:
        """RouterOS finds a port by the name its device gives it,
        through the embedded server.  With no devices declared, Junos
        ``et-0/0/48`` is ``qsfpplus48``, a name no MikroTik device gives
        a port: the job lists it and is ``partial``, an entry that names
        the hardware settles it, and the page draws it."""
        app = create_app(_settings(tmp_path))
        port = _free_port()
        body = {
            "source": "juniper_junos", "target": "mikrotik_routeros",
            "raw_text": (
                "set system host-name r1\n"
                "set interfaces et-0/0/48 unit 0 family inet address 192.0.2.1/24\n"
            ),
        }
        settled = {**body, "port_rename_map": {"et-0/0/48": "qsfpplus1-1"}}
        with patch(
            "netcanon.api.routes.backups.get_collector",
            return_value=FakeCollector(output="! noop\n"),
        ):
            server = ServerThread(app, port=port, log_level="critical")
            server.start()
            try:
                server.wait_ready(timeout=10.0)
                migrate_page = _get_text(port, "/migrate")
                said, job = _post_job(port, "/api/v1/migration/plan", body)
                settled_said, settled_job = _post_job(
                    port, "/api/v1/migration/plan/ports", settled,
                )
            finally:
                server.stop()
                server.join(timeout=5.0)

        assert said == "partial" and job["unbound_ports"] == {"et-0/0/48": "qsfpplus48"}
        assert "no line of the output finds the port by" in job["error"]
        assert settled_said == "completed" and settled_job["unbound_ports"] == {}
        assert "find default-name=qsfpplus1-1" in settled_job["rendered"]
        for needed in (
            "job.unbound_ports", "'migrate-rename-names-unbound'",
            "jobOpen.unboundTo",
        ):
            assert needed in migrate_page, needed

    def test_an_entry_the_output_does_not_show(self, tmp_path: Path) -> None:
        """Through the embedded server, an entry that gives a VLAN
        interface the name of one of a VLAN there is not holds the job,
        and the page has what draws it."""
        app = create_app(_settings(tmp_path))
        port = _free_port()
        body = {
            "source": "cisco_iosxe_cli", "target": "arista_eos",
            "raw_text": (
                "hostname r1\nvlan 10\n!\ninterface Vlan10\n"
                " ip address 10.10.0.1 255.255.255.0\n!\n"
            ),
            "port_rename_map": {"Vlan10": "Vlan20"},
        }
        kept = {**body, "port_rename_map": {"Vlan10": None}}
        with patch(
            "netcanon.api.routes.backups.get_collector",
            return_value=FakeCollector(output="! noop\n"),
        ):
            server = ServerThread(app, port=port, log_level="critical")
            server.start()
            try:
                server.wait_ready(timeout=10.0)
                migrate_page = _get_text(port, "/migrate")
                said, job = _post_job(port, "/api/v1/migration/plan/ports", body)
                kept_said, kept_job = _post_job(port, "/api/v1/migration/plan/ports", kept)
            finally:
                server.stop()
                server.join(timeout=5.0)

        assert said == "partial" and list(job["unshown_entries"]) == ["Vlan10"]
        assert "are not what the output shows" in job["error"]
        assert kept_said == "completed" and kept_job["unshown_entries"] == {}
        for needed in (
            "job.unshown_entries", "'migrate-rename-names-unshown'",
            "jobOpen.unshownTo", "'migrate-rename-unshown-'",
        ):
            assert needed in migrate_page, needed

    def test_with_both_devices_the_names_no_pairing_decides(self, tmp_path: Path) -> None:
        """The pairing decides hardware ports.  Through the embedded
        server, two VLAN interfaces on one and an aggregate left under
        its source name hold a job with both devices declared, as
        they do with none, and an entry settles each.  And the page
        draws them beside the plan's own account."""
        app = create_app(_settings(tmp_path))
        port = _free_port()
        two_on_one = {
            "source": "juniper_junos", "target": "arista_eos",
            "source_profile": "juniper_junos/EX4300-48T",
            "target_profile": "arista_eos/DCS-7050SX-64",
            "raw_text": "\n".join([
                "set system host-name r1",
                "set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24",
                "set interfaces irb unit 100 family inet address 192.0.2.65/26",
                "set interfaces vlan unit 100 family inet address 192.0.2.2/32",
                "",
            ]),
        }
        one_dropped = {**two_on_one, "port_rename_map": {"vlan.100": None}}
        left = {
            "source": "fortigate_cli", "target": "juniper_junos",
            "source_profile": "fortigate/60F",
            "target_profile": "juniper_junos/EX4300-48T",
            "raw_text": "\n".join([
                "config system interface",
                '    edit "internal1"', "        set type physical", "    next",
                '    edit "internal2"', "        set type physical", "    next",
                '    edit "LAG_CORE"',
                "        set ip 192.168.1.1 255.255.255.0",
                "        set type aggregate",
                '        set member "internal1" "internal2"',
                "    next",
                "end", "",
            ]),
        }
        named = {**left, "port_rename_map": {"LAG_CORE": "ae0"}}
        with patch(
            "netcanon.api.routes.backups.get_collector",
            return_value=FakeCollector(output="! noop\n"),
        ):
            server = ServerThread(app, port=port, log_level="critical")
            server.start()
            try:
                server.wait_ready(timeout=10.0)
                migrate_page = _get_text(port, "/migrate")
                fused_said, fused = _post_job(port, "/api/v1/migration/plan", two_on_one)
                dropped_said, dropped = _post_job(port, "/api/v1/migration/plan/ports", one_dropped)
                left_said, left_job = _post_job(port, "/api/v1/migration/plan", left)
                named_said, named_job = _post_job(port, "/api/v1/migration/plan", named)
            finally:
                server.stop()
                server.join(timeout=5.0)

        assert fused_said == "partial"
        assert fused["port_mapping_plan"]["applied"]
        assert fused["port_mapping_plan"]["fused"] == {}
        assert fused["fused_ports"] == {"Vlan100": ["irb.100", "vlan.100"]}
        assert dropped_said == "completed" and dropped["fused_ports"] == {}
        assert left_said == "partial"
        assert left_job["untranslated_ports"] == ["LAG_CORE"]
        assert left_job["port_mapping_plan"]["unresolved_ports"] == []
        # The entry the job asked for is not reported as off the device.
        assert named_said == "completed" and named_job["untranslated_ports"] == []
        assert named_job["port_mapping_plan"]["off_target"] == []
        assert "set interfaces ae0 unit 0 family inet address 192.168.1.1/24" in (
            named_job["rendered"].splitlines()
        )
        for needed in (
            "function _namesChips", "function _namesHow", "namesUnsettled",
            "(plan && plan.fused) || {}",
        ):
            assert needed in migrate_page, needed

    def test_a_stack_on_both_sides(self, tmp_path: Path) -> None:
        """Two members declared for the source AND for the target,
        through the embedded server: the members pair in the order
        listed, and a member whose number changes is said."""
        app = create_app(_settings(tmp_path))
        port = _free_port()
        # Not a capture: no committed capture names a port of a second
        # member.  The names are the ones the family's VSF mode gives.
        fabric = (
            "; hpStack_WC Configuration Editor; Created on release #WC.16.07.0002\n"
            'hostname "fabric"\n'
            "trunk 1/49,3/49 trk1 lacp\n"
            'interface 3/1\n   name "desk-b"\n   exit\n'
            'vlan 10\n   name "users"\n   untagged 1/1-1/10,3/1-3/4\n'
            "   tagged Trk1,3/50\n   exit\n"
        )
        body = {
            "source": "aruba_aoss", "target": "aruba_aoss", "raw_text": fabric,
            "source_deployment": {
                "mode": "vsf",
                "members": [{"model": "JL260A", "id": 1}, {"model": "JL260A", "id": 3}],
            },
            "target_deployment": {
                "mode": "stacked",
                "members": [
                    {"model": "JL322A", "id": 1, "modules": {"A": "JL083A"}},
                    {"model": "JL322A", "id": 2, "modules": {"A": "JL083A"}},
                ],
            },
        }
        short = {
            **body,
            "target_deployment": {
                "mode": "stacked",
                "members": [{"model": "JL322A", "id": 1, "modules": {"A": "JL083A"}}],
            },
        }
        with patch(
            "netcanon.api.routes.backups.get_collector",
            return_value=FakeCollector(output="! noop\n"),
        ):
            server = ServerThread(app, port=port, log_level="critical")
            server.start()
            try:
                server.wait_ready(timeout=10.0)
                job = _post(port, "/api/v1/migration/plan", body)
                partial = _post(port, "/api/v1/migration/plan", short)
            finally:
                server.stop()
                server.join(timeout=5.0)

        assert job["status"] == "completed"
        assert {k: v for k, v in job["port_renames"].items() if "/" in k} == {
            "1/49": "1/A1", "3/1": "2/1", "3/2": "2/2", "3/3": "2/3", "3/4": "2/4",
            "3/49": "2/A1", "3/50": "2/A2",
        }
        lines = [line.strip() for line in job["rendered"].splitlines()]
        assert "trunk 1/A1,2/A1 trk1 lacp" in lines
        assert lines[lines.index("interface 2/1") + 1] == 'name "desk-b"'
        assert not [line for line in lines if "3/" in line]
        plan = job["port_mapping_plan"]
        assert [m["member_id"] for m in plan["source"]["members"]] == [1, 3]
        assert [m["member_id"] for m in plan["target"]["members"]] == [1, 2]
        (line,) = [w for w in job["warnings"] if w.startswith("port mapping:")]
        assert line.endswith("source member 3 with target member 2")

        # One member short on the target: the second member's ports are
        # dropped and the job is not a success.
        assert partial["status"] == "partial"
        assert sorted(partial["port_drops"]) == ["3/1", "3/2", "3/3", "3/4", "3/49", "3/50"]
        assert {p["reason"] for p in partial["port_mapping_plan"]["unplaced"] if p["used"]} == {
            "no-member",
        }
        assert "trunk 1/A1 trk1 lacp" in partial["rendered"]

    def test_the_finished_run_is_checked_and_a_bad_body_is_a_422(
        self, tmp_path: Path,
    ) -> None:
        """Two things the server does after the pairing, through the
        embedded server: an override typed in another case is read
        as the port it names -- here a port the pairing already gave
        away, so the job is ``partial`` and says which target
        received two ports -- and a body that cannot be echoed as
        UTF-8 is refused with a 422, not a 500."""
        app = create_app(_settings(tmp_path))
        port = _free_port()
        declared = {
            "source": "aruba_aoss",
            "target": "aruba_aoss",
            "raw_text": CAPTURE_2930F,
            "source_deployment": {
                "mode": "standalone", "members": [{"model": "JL260A"}],
            },
            "target_deployment": {
                "mode": "stacked",
                "members": [{"model": "JL322A", "modules": {"A": "JL083A"}}],
            },
            "port_rename_map": {"52": " 1/a1"},
        }
        with patch(
            "netcanon.api.routes.backups.get_collector",
            return_value=FakeCollector(output="! noop\n"),
        ):
            server = ServerThread(app, port=port, log_level="critical")
            server.start()
            try:
                server.wait_ready(timeout=10.0)
                job = _post(port, "/api/v1/migration/plan", declared)
                status, refused = _post_raw(
                    port, "/api/v1/migration/plan",
                    b'{"source":"aruba_aoss","target":"aruba_aoss","raw_text":"x",'
                    b'"source_deployment":{"members":[{"model":"JL\\ud800"}]}}',
                )
            finally:
                server.stop()
                server.join(timeout=5.0)

        plan = job["port_mapping_plan"]
        assert job["port_renames"]["52"] == "1/A1"
        assert plan["fused"] == {"1/A1": ["49", "52"]}
        assert plan["overridden"] == ["52"] and plan["off_target"] == []
        assert job["status"] == "partial"
        assert "received more than one source port" in job["error"]

        assert status == 422
        assert refused["detail"][0]["type"] == "string_unicode"

    def test_a_ports_hardware_stays_or_moves_and_a_bad_map_name_is_a_422(
        self, tmp_path: Path,
    ) -> None:
        """Server behaviour a client of the embedded server sees, on
        RouterOS, where a port has a factory name beside its own:
        without devices an entry NAMES the port (the output finds it
        by the factory name it always had); with both devices declared
        the hardware moves, a port the operator named keeps that name,
        and the plan says where its hardware is.  And a name in a
        rename map that cannot be written back is a 422."""
        app = create_app(_settings(tmp_path))
        port = _free_port()
        routeros = (
            "/interface ethernet\n"
            'set [ find default-name=ether1 ] comment="wan"\n'
            'set [ find default-name=ether2 ] name=core-a comment="core A"\n'
            "/ip address\n"
            "add address=192.0.2.2/30 interface=ether1\n"
            "add address=10.0.0.1/24 interface=core-a\n"
        )
        base = {
            "source": "mikrotik_routeros", "target": "mikrotik_routeros", "raw_text": routeros,
        }
        with patch(
            "netcanon.api.routes.backups.get_collector",
            return_value=FakeCollector(output="! noop\n"),
        ):
            server = ServerThread(app, port=port, log_level="critical")
            server.start()
            try:
                server.wait_ready(timeout=10.0)
                named = _post(port, "/api/v1/migration/plan", {
                    **base, "port_rename_map": {"ether1": "WAN"},
                })
                moved = _post(port, "/api/v1/migration/plan", {
                    **base,
                    "source_profile": "mikrotik_routeros/CRS310-8G+2S+",
                    "target_profile": "mikrotik_routeros/CCR2004-1G-12S+2XS",
                })
                # From another vendor too: a named port is found by the
                # hardware it was paired with, not by its name.
                foreign = _post(port, "/api/v1/migration/plan", {
                    "source": "arista_eos", "target": "mikrotik_routeros",
                    "raw_text": (
                        "hostname sw\n!\ninterface Ethernet1\n   no switchport\n"
                        "   ip address 192.0.2.1/24\n!\nend\n"
                    ),
                    "source_profile": "arista_eos/DCS-7050SX-64",
                    "target_profile": "mikrotik_routeros/CCR2004-1G-12S+2XS",
                    "port_rename_map": {"Ethernet1": "WAN"},
                })
                # ...and a name RouterOS writes no line for is reported,
                # not said to be on the hardware.
                unbound = _post(port, "/api/v1/migration/plan", {
                    "source": "arista_eos", "target": "mikrotik_routeros",
                    "raw_text": _EOS_ONE_ROUTED_PORT,
                    "source_profile": "arista_eos/DCS-7050SX-64",
                    "target_profile": "mikrotik_routeros/CCR2004-1G-12S+2XS",
                    "port_rename_map": {"Ethernet1": "bridge-uplink"},
                })
                # ...while a member of an OPNsense lagg, a NIC assigned
                # to nothing, has a record of its own: named by an
                # entry, it is looked up by the hardware it was paired
                # with.
                loose = _post(port, "/api/v1/migration/plan", {
                    "source": "opnsense", "target": "mikrotik_routeros",
                    "raw_text": _OPNSENSE_LAGG,
                    "source_profile": "opnsense/Protectli-FW4B-IGB",
                    "target_profile": "mikrotik_routeros/CCR2004-1G-12S+2XS",
                    "port_rename_map": {"igb0": "up-a"},
                })
                # An AOS-S port has no stanza either unless it has a
                # setting of its own, and its parser gives it a record:
                # a trunk member an entry names is found by its hardware,
                listed = _post(port, "/api/v1/migration/plan", {
                    "source": "aruba_aoss", "target": "mikrotik_routeros",
                    "raw_text": _AOSS_NO_STANZA,
                    "source_deployment": {
                        "mode": "standalone", "members": [{"model": "JL259A"}],
                    },
                    "target_profile": "mikrotik_routeros/CCR2004-1G-12S+2XS",
                    "port_rename_map": {"1": "up-a"},
                })
                # and with no devices declared every port a VLAN lists
                # is in the output of a port-centric target, on its VLANs.
                switch = _post(port, "/api/v1/migration/plan", {
                    "source": "aruba_aoss", "target": "cisco_nxos",
                    "raw_text": _AOSS_NO_STANZA,
                })
                status, refused = _post_raw(
                    port, "/api/v1/migration/plan",
                    b'{"source":"aruba_aoss","target":"aruba_aoss","raw_text":"x",'
                    b'"port_rename_map":{"1":"\\ud800"}}',
                )
            finally:
                server.stop()
                server.join(timeout=5.0)

        assert 'set [ find default-name=ether1 ] name=WAN comment="wan"' in named["rendered"]
        assert named["port_mapping_plan"] is None

        plan = moved["port_mapping_plan"]
        assert 'set [ find default-name=sfp-sfpplus1 ] comment="wan"' in moved["rendered"]
        assert 'set [ find default-name=sfp-sfpplus2 ] name=core-a' in moved["rendered"]
        assert plan["labelled_ports"] == {"core-a": "ether2"}
        assert plan["target_hardware"] == {"core-a": "sfp-sfpplus2"}
        assert moved["status"] == "completed"

        assert "set [ find default-name=sfp-sfpplus1 ] name=WAN" in foreign["rendered"]
        assert foreign["port_mapping_plan"]["target_hardware"] == {"Ethernet1": "sfp-sfpplus1"}

        assert "default-name=sfp-sfpplus1" not in unbound["rendered"]
        assert unbound["port_mapping_plan"]["unbound_ports"] == {"Ethernet1": "sfp-sfpplus1"}
        assert unbound["status"] == "partial"

        assert "set [ find default-name=sfp-sfpplus1 ] name=up-a disabled=no" in loose["rendered"]
        assert "slaves=up-a,sfp-sfpplus2" in loose["rendered"]
        assert loose["port_mapping_plan"]["unbound_ports"] == {}
        assert loose["port_mapping_plan"]["target_hardware"] == {"igb0": "sfp-sfpplus1"}
        assert loose["status"] == "completed"

        assert "set [ find default-name=sfp-sfpplus1 ] name=up-a" in listed["rendered"]
        assert "slaves=up-a,sfp-sfpplus2" in listed["rendered"]
        assert listed["port_mapping_plan"]["unbound_ports"] == {}
        assert listed["port_mapping_plan"]["target_hardware"] == {"1": "sfp-sfpplus1"}

        names = switch["port_renames"]
        stanzas = _stanzas_of(switch["rendered"])
        assert stanzas[names["3"]] == ["no shutdown", "switchport access vlan 10"]
        # Untagged in VLAN 10 and tagged in VLAN 20: the allowed line
        # names both, so the native VLAN is one the trunk carries.
        assert stanzas[names["4"]] == [
            "no shutdown", "switchport mode trunk", "switchport trunk native vlan 10",
            "switchport trunk allowed vlan 10,20",
        ]
        assert stanzas[names["5"]] == ["no shutdown", "switchport access vlan 20"]
        assert "channel-group 1 mode active" in stanzas[names["1"]]
        assert "channel-group 1 mode active" in stanzas[names["2"]]
        assert switch["status"] == "completed"

        assert status == 422
        assert refused["detail"][0]["loc"] == ["body", "port_rename_map"]
