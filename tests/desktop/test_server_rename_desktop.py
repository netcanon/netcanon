"""
Desktop smoke test — the NTP-, DNS-, syslog-, RADIUS-server and SNMP
trap-host rename panes through the embedded server, as the web platform
serves them.

The panes are server logic and a page of the migrate view, so the
desktop platform needs no code of its own.  This proves the embedded
``ServerThread`` serves the five endpoints, applies a map, refuses a
map that is no list of hosts with a 422 (and a trap-host map that
renames an address onto itself), keeps a RADIUS server's shared secret
and a trap host's community off every field of the answer but
``rendered``, and serves the migrate page with the five rail buttons.

Complements ``tests/integration/test_server_rename_api.py``
(TestClient).
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

import pytest

from netcanon.config import Settings
from netcanon.main import create_app
from netcanon_desktop.server import ServerThread
from tests.conftest import FakeCollector

pytestmark = pytest.mark.desktop

_IOSXE = """hostname r1
!
ip name-server 192.0.2.53 192.0.2.54
ntp server 192.0.2.1
ntp server 192.0.2.2
logging host 192.0.2.81
radius-server host 192.0.2.77 key PlainRadiusSecretOne
snmp-server host 192.0.2.161 version 2c FakeTrapCommunityA
!
interface GigabitEthernet1/0/1
 ip address 192.0.2.10 255.255.255.0
!
end
"""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _post(port: int, path: str, body: dict) -> tuple[int, dict]:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _get_text(port: int, path: str) -> str:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as resp:
        assert resp.status == 200, path
        return resp.read().decode("utf-8")


class TestServerPanesServedByEmbeddedServer:
    def test_the_panes_apply_a_map_and_refuse_a_bad_one(self, tmp_path: Path) -> None:
        configs_dir = tmp_path / "configs"
        configs_dir.mkdir()
        app = create_app(Settings(configs_dir=configs_dir, backup_concurrency=1))
        port = _free_port()
        body = {"source": "cisco_iosxe_cli", "target": "juniper_junos", "raw_text": _IOSXE}
        with patch(
            "netcanon.api.routes.backups.get_collector",
            return_value=FakeCollector(output="! noop\n"),
        ):
            server = ServerThread(app, port=port, log_level="critical")
            server.start()
            try:
                server.wait_ready(timeout=10.0)
                ntp = _post(port, "/api/v1/migration/plan/ntp", {
                    **body, "ntp_server_rename_map": {"192.0.2.1": "ntp.example.net", "192.0.2.2": None},
                })
                dns = _post(port, "/api/v1/migration/plan/dns", {
                    **body, "dns_server_rename_map": {"192.0.2.54": None},
                })
                syslog = _post(port, "/api/v1/migration/plan/syslog", {
                    **body, "syslog_server_rename_map": {"192.0.2.81": "logs.example.net"},
                })
                radius = _post(port, "/api/v1/migration/plan/radius", {
                    **body, "target": "arista_eos",
                    "radius_server_rename_map": {"192.0.2.77": "radius.example.net"},
                })
                trap = _post(port, "/api/v1/migration/plan/snmp_trap_hosts", {
                    **body, "target": "arista_eos",
                    "snmp_trap_host_rename_map": {"192.0.2.161": "2001:db8::161"},
                })
                refused = _post(port, "/api/v1/migration/plan/ntp", {
                    **body, "ntp_server_rename_map": {"192.0.2.1": "a\nb"},
                })
                onto_itself = _post(port, "/api/v1/migration/plan/snmp_trap_hosts", {
                    **body, "snmp_trap_host_rename_map": {"192.0.2.161": "192.0.2.161"},
                })
                page = _get_text(port, "/migrate")
            finally:
                server.stop()
                server.join(timeout=5.0)

        status, job = ntp
        assert status == 200
        assert job["ntp_server_renames"] == {"192.0.2.1": "ntp.example.net"}
        assert job["ntp_server_drops"] == ["192.0.2.2"]
        assert "set system ntp server ntp.example.net" in job["rendered"].splitlines()

        status, job = dns
        assert status == 200
        assert job["dns_server_drops"] == ["192.0.2.54"]
        assert job["source_dns_servers"] == ["192.0.2.53", "192.0.2.54"]

        status, job = syslog
        assert status == 200
        assert job["syslog_server_renames"] == {"192.0.2.81": "logs.example.net"}
        assert "set system syslog host logs.example.net any any" in job["rendered"].splitlines()

        status, job = radius
        assert status == 200
        assert job["radius_server_renames"] == {"192.0.2.77": "radius.example.net"}
        assert job["source_radius_servers"] == ["192.0.2.77"]
        rendered = job.pop("rendered")
        assert "radius-server host radius.example.net" in rendered
        assert "PlainRadiusSecretOne" not in json.dumps(job)

        status, job = trap
        assert status == 200
        assert job["snmp_trap_host_renames"] == {"192.0.2.161": "2001:db8::161"}
        assert job["source_snmp_trap_hosts"] == ["192.0.2.161"]
        rendered = job.pop("rendered")
        assert "snmp-server host 2001:db8::161 version 2c FakeTrapCommunityA" in rendered.splitlines()
        assert "FakeTrapCommunityA" not in json.dumps(job)

        status, answer = refused
        assert status == 422
        assert "must be an IPv4 or IPv6 address or a host name" in answer["detail"][0]["msg"]

        status, answer = onto_itself
        assert status == 422
        assert "1 entry(ies) onto their own address" in answer["detail"][0]["msg"]

        for testid in ("migrate-rename-rail-ntp", "migrate-rename-rail-dns",
                       "migrate-rename-rail-syslog", "migrate-rename-ntp-pane",
                       "migrate-rename-dns-pane", "migrate-rename-syslog-pane",
                       "migrate-rename-rail-radius", "migrate-rename-radius-pane",
                       "migrate-rename-rail-snmp-trap-hosts",
                       "migrate-rename-snmp-trap-hosts-pane"):
            assert f'data-testid="{testid}"' in page
