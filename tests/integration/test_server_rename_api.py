"""
``POST /api/v1/migration/plan/ntp``, ``/plan/dns``, ``/plan/syslog`` and
``/plan/radius`` -- the NTP-, DNS-, syslog- and RADIUS-server rename
panes -- and the four maps on every plan endpoint.

The maps join the pipeline as transforms built in ``run_translation``
(the entry points' signatures are frozen), so what is checked here is
the wiring: each endpoint takes the maps through the same handler as
the other panes, with the same limits; a map that is no list of hosts
is a 422 with a reason, never a job; and a request with none of them is
answered with the job it was answered with before the panes existed.
A RADIUS server's shared secret is on no field of the answer but
``rendered`` and in no line the server logs.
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
    "/render",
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
    @pytest.mark.parametrize("path", ["/plan", "/plan/ntp", "/plan/dns", "/plan/syslog", "/plan/radius"])
    @pytest.mark.parametrize(
        "field", [
            "ntp_server_rename_map", "dns_server_rename_map", "syslog_server_rename_map",
            "radius_server_rename_map",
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

    @pytest.mark.parametrize("path", ["/plan", "/plan/ntp", "/plan/dns", "/plan/syslog", "/plan/radius"])
    @pytest.mark.parametrize(
        "field", ["ntp_server_rename_map", "syslog_server_rename_map", "radius_server_rename_map"],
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

    def test_the_targets_that_write_no_radius_server_say_so(self, client) -> None:
        adapters = {a["name"]: a for a in client.get("/api/v1/migration/adapters").json()}
        says = {name for name, a in adapters.items() if "radius" in a["unsupported_rename_categories"]}
        assert says == {
            "aruba_aoscx", "cisco_iosxe", "cisco_iosxr", "cisco_nxos", "dell_os10", "juniper_junos",
            "vyos",
        }
