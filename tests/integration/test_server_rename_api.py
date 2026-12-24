"""
``POST /api/v1/migration/plan/ntp``, ``/plan/dns``, ``/plan/syslog``,
``/plan/radius`` and ``/plan/snmp_trap_hosts`` -- the NTP-, DNS-,
syslog-, RADIUS-server and SNMP trap-host rename panes -- and the five
maps on every plan endpoint.

The maps join the pipeline as transforms built in ``run_translation``
(the entry points' signatures are frozen), so what is checked here is
the wiring: each endpoint takes the maps through the same handler as
the other panes, with the same limits; a map that is no list of hosts
is a 422 with a reason, never a job; and a request with none of them is
answered with the job it was answered with before the panes existed.
A RADIUS server's shared secret, a trap host's community and the
passphrases of the user a v3 trap host is sent as are on no field of
the answer but ``rendered`` and in no line the server logs.
"""

from __future__ import annotations

import json
import logging

import pytest

from netcanon.api.routes import _migration_helpers
from netcanon.models.migration import SERVER_RENAME_MAP_MAX

_IOSXE = """hostname r1
!
ip name-server 192.0.2.53 192.0.2.54
ntp server 192.0.2.1
ntp server 192.0.2.2
logging host 192.0.2.81
logging host 192.0.2.82
!
interface GigabitEthernet1/0/1
 ip address 192.0.2.10 255.255.255.0
!
end
"""

_BODY = {"source": "cisco_iosxe_cli", "target": "juniper_junos", "raw_text": _IOSXE}

_EVERY_PLAN_PATH = [
    "/plan", "/plan/ports", "/plan/vlans", "/plan/local_users",
    "/plan/snmp", "/plan/snmpv3", "/plan/ntp", "/plan/dns", "/plan/syslog", "/plan/radius",
    "/plan/snmp_trap_hosts", "/render",
]


def _lines(job: dict, word: str) -> list[str]:
    return [line for line in (job.get("rendered") or "").splitlines() if word in line]


class TestThePanes:
    def test_ntp_renames_and_drops(self, client) -> None:
        resp = client.post("/api/v1/migration/plan/ntp", json={
            **_BODY, "ntp_server_rename_map": {"192.0.2.1": "ntp.example.net", "192.0.2.2": None},
        })
        assert resp.status_code == 200
        job = resp.json()
        assert resp.headers["X-Netcanon-Job-Status"] == job["status"] == "completed"
        assert job["ntp_server_renames"] == {"192.0.2.1": "ntp.example.net"}
        assert job["ntp_server_drops"] == ["192.0.2.2"]
        assert job["source_ntp_servers"] == ["192.0.2.1", "192.0.2.2"]
        assert _lines(job, "ntp server") == ["set system ntp server ntp.example.net"]
        # The other list is not this pane's.
        assert job["dns_server_renames"] == {} and job["dns_server_drops"] == []
        assert _lines(job, "name-server") == [
            "set system name-server 192.0.2.53", "set system name-server 192.0.2.54",
        ]

    def test_dns_makes_two_one_and_says_so(self, client) -> None:
        resp = client.post("/api/v1/migration/plan/dns", json={
            **_BODY, "dns_server_rename_map": {"192.0.2.54": "192.0.2.53"},
        })
        job = resp.json()
        assert job["dns_server_renames"] == {"192.0.2.54": "192.0.2.53"}
        assert _lines(job, "name-server") == ["set system name-server 192.0.2.53"]
        assert (
            "dns_server_rename: '192.0.2.53' and '192.0.2.54' are now one server, '192.0.2.53'"
            in job["warnings"]
        )

    def test_dns_drops(self, client) -> None:
        resp = client.post("/api/v1/migration/plan/dns", json={
            **_BODY, "dns_server_rename_map": {"192.0.2.54": None},
        })
        assert resp.status_code == 200
        job = resp.json()
        assert job["dns_server_drops"] == ["192.0.2.54"]
        assert job["source_dns_servers"] == ["192.0.2.53", "192.0.2.54"]
        assert _lines(job, "name-server") == ["set system name-server 192.0.2.53"]

    def test_syslog_renames_and_drops(self, client) -> None:
        resp = client.post("/api/v1/migration/plan/syslog", json={
            **_BODY, "syslog_server_rename_map": {"192.0.2.81": "logs.example.net", "192.0.2.82": None},
        })
        assert resp.status_code == 200
        job = resp.json()
        assert resp.headers["X-Netcanon-Job-Status"] == job["status"] == "completed"
        assert job["syslog_server_renames"] == {"192.0.2.81": "logs.example.net"}
        assert job["syslog_server_drops"] == ["192.0.2.82"]
        assert job["source_syslog_servers"] == ["192.0.2.81", "192.0.2.82"]
        assert _lines(job, "syslog host") == ["set system syslog host logs.example.net any any"]
        # The other two lists are not this pane's.
        assert job["ntp_server_renames"] == {} and job["dns_server_drops"] == []
        assert len(_lines(job, "ntp server")) == 2

    def test_a_pane_with_no_map_engages_and_changes_nothing(self, client) -> None:
        pane = client.post("/api/v1/migration/plan/ntp", json=_BODY).json()
        plain = client.post("/api/v1/migration/plan", json=_BODY).json()
        assert pane["rendered"] == plain["rendered"]
        assert pane["ntp_server_renames"] == {} and pane["ntp_server_drops"] == []

    def test_a_pane_sets_the_other_panes_maps_aside(self, client) -> None:
        job = client.post("/api/v1/migration/plan/ntp", json={
            **_BODY, "dns_server_rename_map": {"192.0.2.53": None},
        }).json()
        assert job["dns_server_drops"] == []
        assert len(_lines(job, "name-server")) == 2

    def test_plan_takes_the_three_maps(self, client) -> None:
        job = client.post("/api/v1/migration/plan", json={
            **_BODY,
            "ntp_server_rename_map": {"192.0.2.2": None},
            "dns_server_rename_map": {"192.0.2.53": "2001:db8::53"},
            "syslog_server_rename_map": {"192.0.2.82": "192.0.2.81"},
        }).json()
        assert job["ntp_server_drops"] == ["192.0.2.2"]
        assert job["dns_server_renames"] == {"192.0.2.53": "2001:db8::53"}
        assert _lines(job, "syslog host") == ["set system syslog host 192.0.2.81 any any"]
        assert _lines(job, "name-server")[0] == "set system name-server 2001:db8::53"

    @pytest.mark.parametrize("path", _EVERY_PLAN_PATH)
    def test_every_plan_endpoint_lists_the_source_servers(self, client, path: str) -> None:
        job = client.post(f"/api/v1/migration{path}", json=_BODY).json()
        assert job["source_ntp_servers"] == ["192.0.2.1", "192.0.2.2"]
        assert job["source_dns_servers"] == ["192.0.2.53", "192.0.2.54"]
        assert job["source_syslog_servers"] == ["192.0.2.81", "192.0.2.82"]

    def test_the_migrate_page_has_each_panes_rail_and_pane(self, client) -> None:
        resp = client.get("/migrate")
        assert resp.status_code == 200
        for pane in ("ntp", "dns", "syslog", "radius", "snmp-trap-hosts"):
            assert f'data-testid="migrate-rename-rail-{pane}"' in resp.text, pane
            assert f'data-testid="migrate-rename-{pane}-pane"' in resp.text, pane


_IOSXE_RADIUS = """hostname r1
!
radius-server host 192.0.2.77 auth-port 1645 acct-port 1646 key PlainRadiusSecretOne
radius-server host 192.0.2.78 key 7 0FAKE7RADIUSBLOB22
!
interface GigabitEthernet1/0/1
 ip address 192.0.2.10 255.255.255.0
!
end
"""

#: The shared secrets of the text above: one as typed, one in IOS-XE's
#: own type 7.
_SEEDED = ("PlainRadiusSecretOne", "0FAKE7RADIUSBLOB22")

_RADIUS_BODY = {"source": "cisco_iosxe_cli", "target": "arista_eos", "raw_text": _IOSXE_RADIUS}


class TestTheRadiusPane:
    """``POST /plan/radius``: a RADIUS server is renamed by its host and
    keeps its shared secret and ports.  No secret is on the answer but
    in ``rendered``, where the target takes it, nor in any line the
    server logs."""

    def test_a_rename_and_a_drop(self, client) -> None:
        resp = client.post("/api/v1/migration/plan/radius", json={
            **_RADIUS_BODY,
            "radius_server_rename_map": {"192.0.2.77": "radius.example.net", "192.0.2.78": None},
        })
        assert resp.status_code == 200
        job = resp.json()
        assert resp.headers["X-Netcanon-Job-Status"] == job["status"]
        assert job["radius_server_renames"] == {"192.0.2.77": "radius.example.net"}
        assert job["radius_server_drops"] == ["192.0.2.78"]
        assert job["source_radius_servers"] == ["192.0.2.77", "192.0.2.78"]
        (line,) = _lines(job, "radius-server host")
        assert line.startswith("radius-server host radius.example.net auth-port 1645 acct-port 1646 ")
        assert (
            "radius_server_rename: the RADIUS server '192.0.2.77' is now 'radius.example.net' "
            "and keeps its shared secret: the server at 'radius.example.net' has to hold the same one"
        ) in job["warnings"]

    @pytest.mark.parametrize("path", ["/plan/radius", "/plan"])
    @pytest.mark.parametrize("target", ["arista_eos", "juniper_junos"])
    def test_no_secret_on_the_answer_or_in_the_log(self, client, caplog, path, target) -> None:
        caplog.set_level(logging.DEBUG)
        resp = client.post(f"/api/v1/migration{path}", json={
            **_RADIUS_BODY, "target": target,
            "radius_server_rename_map": {"192.0.2.77": "radius.example.net", "192.0.2.78": "192.0.2.79"},
        })
        assert resp.status_code == 200
        answer = resp.json()
        rendered = answer.pop("rendered") or ""
        for seeded in _SEEDED:
            assert seeded not in json.dumps(answer), (path, target)
            assert seeded not in str(resp.headers), (path, target)
            assert seeded not in caplog.text, (path, target)
        # The type 7 blob is withheld from both targets; the secret typed
        # as plaintext is written once where the target takes it (EOS),
        # and not at all where the target writes no RADIUS server.
        assert _SEEDED[1] not in rendered
        assert rendered.count(_SEEDED[0]) == (1 if target == "arista_eos" else 0)

    @pytest.mark.parametrize("path", _EVERY_PLAN_PATH)
    def test_every_plan_endpoint_lists_the_hosts(self, client, path: str) -> None:
        job = client.post(f"/api/v1/migration{path}", json=_RADIUS_BODY).json()
        assert job["source_radius_servers"] == ["192.0.2.77", "192.0.2.78"]

    def test_the_pane_sets_the_other_maps_aside(self, client) -> None:
        job = client.post("/api/v1/migration/plan/ntp", json={
            **_RADIUS_BODY, "radius_server_rename_map": {"192.0.2.77": None},
        }).json()
        assert job["radius_server_drops"] == []
        # Both servers are written: the one whose secret EOS cannot
        # take keyless, with a comment line for the operator after it.
        hosts = [line for line in _lines(job, "radius-server host")
                 if line.startswith("radius-server host ")]
        assert hosts[0].startswith("radius-server host 192.0.2.77 ")
        assert hosts[1] == "radius-server host 192.0.2.78"
        assert len(hosts) == 2


_IOSXE_TRAPS = """hostname r1
!
snmp-server community fakeReadCommunity RO
snmp-server group fakeGroup v3 priv
snmp-server user fakeTrapUser fakeGroup v3 auth sha FakeAuthPassphrase1 priv aes 128 FakePrivPassphrase2
snmp-server host 192.0.2.161 version 2c FakeTrapCommunityA
snmp-server host 192.0.2.161 informs version 2c FakeTrapCommunityA
snmp-server host 192.0.2.162 version 2c FakeTrapCommunityB
snmp-server host 192.0.2.163 version 3 priv fakeTrapUser
!
interface GigabitEthernet1/0/1
 ip address 192.0.2.10 255.255.255.0
!
end
"""

#: The trap communities and the v3 user's passphrases of the text above.
#: The read community is apart: the SNMP-community pane lists it on the
#: job by design (its rows are communities), and that is pinned below.
_TRAP_SEEDED = ("FakeTrapCommunityA", "FakeTrapCommunityB", "FakeAuthPassphrase1", "FakePrivPassphrase2")

_TRAP_BODY = {"source": "cisco_iosxe_cli", "target": "arista_eos", "raw_text": _IOSXE_TRAPS}


class TestTheTrapHostPane:
    """``POST /plan/snmp_trap_hosts``: a trap host is moved or dropped by
    its address, every record at the address with it, each sent what it
    was sent; the job lists addresses only."""

    def test_a_rename_and_a_drop(self, client) -> None:
        resp = client.post("/api/v1/migration/plan/snmp_trap_hosts", json={
            **_TRAP_BODY,
            "snmp_trap_host_rename_map": {"192.0.2.161": "2001:db8::161", "192.0.2.162": None},
        })
        assert resp.status_code == 200
        job = resp.json()
        assert job["snmp_trap_host_renames"] == {"192.0.2.161": "2001:db8::161"}
        assert job["snmp_trap_host_drops"] == ["192.0.2.162"]
        assert job["source_snmp_trap_hosts"] == ["192.0.2.161", "192.0.2.162", "192.0.2.163"]
        hosts = _lines(job, "snmp-server host")
        assert not [line for line in hosts if "192.0.2.161" in line or "192.0.2.162" in line]
        assert sum(line.startswith("snmp-server host 2001:db8::161 ") for line in hosts) == 2
        assert "snmp-server host 2001:db8::161 version 2c FakeTrapCommunityA" in hosts
        assert (
            "snmp_trap_host_rename: the SNMP trap host '192.0.2.161' is now '2001:db8::161' "
            "and is sent what it was sent: the receiver at '2001:db8::161' has to accept "
            "the same community or user"
        ) in job["warnings"]

    @pytest.mark.parametrize("path", ["/plan/snmp_trap_hosts", "/plan"])
    @pytest.mark.parametrize("target", ["arista_eos", "juniper_junos"])
    def test_no_secret_on_the_answer_or_in_the_log(self, client, caplog, path, target) -> None:
        caplog.set_level(logging.DEBUG)
        renames = {"192.0.2.161": "198.51.100.161", "192.0.2.162": "2001:db8::162",
                   "192.0.2.163": "198.51.100.163"}
        bare = client.post("/api/v1/migration/plan", json={**_TRAP_BODY, "target": target}).json()
        caplog.clear()
        resp = client.post(f"/api/v1/migration{path}", json={
            **_TRAP_BODY, "target": target, "snmp_trap_host_rename_map": renames,
        })
        assert resp.status_code == 200
        answer = resp.json()
        rendered = answer.pop("rendered") or ""
        # The SNMP-community pane's own rows hold the read community.
        assert answer.pop("source_snmp_community") == "fakeReadCommunity"
        assert answer.pop("source_snmp_communities") == ["fakeReadCommunity"]
        for seeded in (*_TRAP_SEEDED, "fakeReadCommunity"):
            assert seeded not in json.dumps(answer), (path, target, seeded)
            assert seeded not in str(resp.headers), (path, target, seeded)
            assert seeded not in caplog.text, (path, target, seeded)
            # Written where the target writes it today, as often as with
            # no map at all.
            assert rendered.count(seeded) == (bare["rendered"] or "").count(seeded), seeded

    @pytest.mark.parametrize("path", _EVERY_PLAN_PATH)
    def test_every_plan_endpoint_lists_the_addresses(self, client, path: str) -> None:
        job = client.post(f"/api/v1/migration{path}", json=_TRAP_BODY).json()
        assert job["source_snmp_trap_hosts"] == ["192.0.2.161", "192.0.2.162", "192.0.2.163"]

    def test_the_pane_sets_the_other_maps_aside(self, client) -> None:
        job = client.post("/api/v1/migration/plan/ntp", json={
            **_TRAP_BODY, "snmp_trap_host_rename_map": {"192.0.2.161": None},
        }).json()
        assert job["snmp_trap_host_drops"] == []
        assert any(line.startswith("snmp-server host 192.0.2.161 ") for line in _lines(job, "snmp-server host"))

    @pytest.mark.parametrize("bad, counts", [
        # Its own address, and no address as Python reads one: both.
        ({"192.0.2.161": "192.000.002.161"}, (1, 0, 1)),
        ({"2001:DB8::1": "2001:db8:0::1"}, (1, 0, 0)),
        ({"192.0.2.161": "192.0.2.161"}, (1, 0, 0)),
        ({"192.0.2.161": "198.51.100.1", "192.000.2.161": None}, (0, 1, 0)),
        ({"192.0.2.161": "traps.example.net"}, (0, 0, 1)),
        ({"192.0.2.161": "010.0.0.1"}, (0, 0, 1)),
        ({"traps.example.net": "198.51.100.1"}, (0, 0, 1)),
    ])
    @pytest.mark.parametrize("path", ["/plan/snmp_trap_hosts", "/plan", "/plan/ntp"])
    def test_a_map_the_pane_refuses_is_counted_not_quoted(self, client, path, bad, counts) -> None:
        resp = client.post(f"/api/v1/migration{path}", json={
            **_TRAP_BODY, "snmp_trap_host_rename_map": bad,
        })
        assert resp.status_code == 422
        (error,) = resp.json()["detail"]
        assert error["loc"][-1] == "snmp_trap_host_rename_map"
        to_itself, named_twice, no_address = counts
        assert (
            f"this one has {to_itself} entry(ies) onto their own address, {named_twice} key(s) "
            f"for an address another key names and {no_address} key(s) or target(s) that are no "
            "IP address"
        ) in error["msg"]
        for key, value in bad.items():
            assert key not in error["msg"]
            assert value is None or value not in error["msg"]


class TestNoMapIsAsBefore:
    """With neither map, every endpoint answers with the job it gave
    before the panes existed: the same request is posted with the
    server transforms taken out of ``run_translation`` altogether, and
    the two jobs are compared field by field, the three new source lists
    and what differs between any two runs (the id, the times) apart."""

    @staticmethod
    def _without_server_panes(monkeypatch) -> None:
        class _Nothing:
            transforms: list = []

            @staticmethod
            def attach(job):
                return job

        monkeypatch.setattr(_migration_helpers, "server_rename_overrides", lambda *a: _Nothing())

    @staticmethod
    def _comparable(job: dict) -> dict:
        job = dict(job)
        job.pop("id")
        for key in [key for key in job if key.endswith("_at")]:
            job.pop(key)
        job.pop("source_ntp_servers")
        job.pop("source_dns_servers")
        job.pop("source_syslog_servers")
        job.pop("source_radius_servers")
        job.pop("source_snmp_trap_hosts")
        return job

    @pytest.mark.parametrize("path", ["/plan", "/plan/snmp", "/plan/ports"])
    def test_the_same_job(self, client, monkeypatch, path: str) -> None:
        body = {**_BODY, "snmp_community_rename_map": {}}
        now = client.post(f"/api/v1/migration{path}", json=body).json()
        self._without_server_panes(monkeypatch)
        before = client.post(f"/api/v1/migration{path}", json=body).json()
        assert before["source_ntp_servers"] == [] and before["source_syslog_servers"] == []
        assert self._comparable(now) == self._comparable(before)
        assert now["rendered"] == before["rendered"]


class TestABadMapIsRefused:
    @pytest.mark.parametrize("path", ["/plan", "/plan/ntp", "/plan/dns", "/plan/syslog", "/plan/radius",
                                      "/plan/snmp_trap_hosts"])
    @pytest.mark.parametrize(
        "field", [
            "ntp_server_rename_map", "dns_server_rename_map", "syslog_server_rename_map",
            "radius_server_rename_map", "snmp_trap_host_rename_map",
        ],
    )
    @pytest.mark.parametrize("bad", [
        {"192.0.2.1": "ntp.example\nusername x privilege 15"},
        {"192.0.2.1 ": "192.0.2.9"},
        {"192.0.2.1": "a b"},
        {"192.0.2.1": "x" * 254},
        {"192.0.2.1": ""},
    ])
    def test_a_target_or_key_that_is_no_host(self, client, path, field, bad) -> None:
        resp = client.post(f"/api/v1/migration{path}", json={**_BODY, field: bad})
        assert resp.status_code == 422
        (error,) = resp.json()["detail"]
        assert error["loc"][-1] == field
        assert "must be an IPv4 or IPv6 address or a host name" in error["msg"]

    @pytest.mark.parametrize("path", ["/plan", "/plan/ntp", "/plan/dns", "/plan/syslog", "/plan/radius",
                                      "/plan/snmp_trap_hosts"])
    @pytest.mark.parametrize(
        "field", [
            "ntp_server_rename_map", "syslog_server_rename_map", "radius_server_rename_map",
            "snmp_trap_host_rename_map",
        ],
    )
    def test_a_map_past_the_limit(self, client, path: str, field: str) -> None:
        too_many = {f"h{i}.example": None for i in range(SERVER_RENAME_MAP_MAX + 1)}
        resp = client.post(f"/api/v1/migration{path}", json={**_BODY, field: too_many})
        assert resp.status_code == 422
        assert f"at most {SERVER_RENAME_MAP_MAX} entries" in resp.json()["detail"][0]["msg"]

    def test_a_map_at_the_limit_is_a_job(self, client) -> None:
        at_limit = {f"h{i}.example": None for i in range(SERVER_RENAME_MAP_MAX)}
        resp = client.post("/api/v1/migration/plan/ntp", json={**_BODY, "ntp_server_rename_map": at_limit})
        assert resp.status_code == 200
        # None of the entries names a server of the config: each is said.
        job = resp.json()
        assert sum("is no NTP server of the config" in w for w in job["warnings"]) == SERVER_RENAME_MAP_MAX


class TestTheTargetSaysItWritesNone:
    def test_iosxe_netconf_declares_both(self, client) -> None:
        adapters = {a["name"]: a for a in client.get("/api/v1/migration/adapters").json()}
        assert {"ntp", "dns"} <= set(adapters["cisco_iosxe"]["unsupported_rename_categories"])
        assert not {"ntp", "dns"} & set(adapters["cisco_iosxe_cli"]["unsupported_rename_categories"])

    def test_the_targets_that_write_no_syslog_server_say_so(self, client) -> None:
        adapters = {a["name"]: a for a in client.get("/api/v1/migration/adapters").json()}
        says = {name for name, a in adapters.items() if "syslog" in a["unsupported_rename_categories"]}
        assert says == {
            "aruba_aoscx", "cisco_iosxe", "fortigate_cli", "mikrotik_routeros", "opnsense", "vyos",
        }

    def test_the_target_that_writes_no_trap_host_says_so(self, client) -> None:
        adapters = {a["name"]: a for a in client.get("/api/v1/migration/adapters").json()}
        says = {name for name, a in adapters.items()
                if "snmp_trap_hosts" in a["unsupported_rename_categories"]}
        assert says == {"opnsense"}

    def test_the_targets_that_write_no_radius_server_say_so(self, client) -> None:
        adapters = {a["name"]: a for a in client.get("/api/v1/migration/adapters").json()}
        says = {name for name, a in adapters.items() if "radius" in a["unsupported_rename_categories"]}
        assert says == {
            "aruba_aoscx", "cisco_iosxe", "cisco_iosxr", "cisco_nxos", "dell_os10", "juniper_junos",
            "vyos",
        }
