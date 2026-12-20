"""
The NTP-, DNS-, syslog- and RADIUS-server rename panes: the
orchestrator (:mod:`netcanon.migration.canonical.server_names`), the
transforms the pipeline builds from the four maps
(:func:`~netcanon.services.migration_pipeline.server_rename_overrides`),
and the request and job fields that carry them.

What the request may hold is checked where it is read: a map is
bounded, and each key and target is an address or a host name, since
each is written into a config line.  A request with none of the maps
renders what it rendered before the panes existed, and a job made
before them loads as it was, with the twelve lists empty.  A RADIUS
server keeps its shared secret through a rename, and no secret is on
the job but in the output, where the target takes it.
"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from netcanon.migration.canonical.intent import (
    CanonicalDHCPPool,
    CanonicalIntent,
    CanonicalRADIUSServer,
)
from netcanon.migration.canonical.server_names import (
    build_server_rename_transform,
    translate_servers,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import (
    SERVER_RENAME_MAP_MAX,
    MigrationJob,
    MigrationPlanRequest,
)
from netcanon.models.validators import is_server_host
from netcanon.services.migration_pipeline import (
    run_plan_with_checked_names,
    server_rename_overrides,
)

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

_JOB_LISTS = (
    "ntp_server_renames", "ntp_server_drops", "source_ntp_servers",
    "dns_server_renames", "dns_server_drops", "source_dns_servers",
    "syslog_server_renames", "syslog_server_drops", "source_syslog_servers",
    "radius_server_renames", "radius_server_drops", "source_radius_servers",
)


def _tree(
    ntp: list[str] | None = None,
    dns: list[str] | None = None,
    syslog: list[str] | None = None,
    radius: list[CanonicalRADIUSServer] | None = None,
) -> CanonicalIntent:
    return CanonicalIntent(
        ntp_servers=list(ntp or []),
        dns_servers=list(dns or []),
        syslog_servers=list(syslog or []),
        radius_servers=list(radius or []),
    )


class TestTranslateServers:
    def test_a_rename_keeps_its_place(self) -> None:
        tree = _tree(ntp=["a.example", "b.example", "c.example"])
        result = translate_servers(tree, "ntp", {"b.example": "192.0.2.7"})
        assert tree.ntp_servers == ["a.example", "192.0.2.7", "c.example"]
        assert result.applied == {"b.example": "192.0.2.7"}
        assert result.dropped == [] and result.warnings == []

    def test_a_drop_leaves_the_host_out(self) -> None:
        tree = _tree(dns=["192.0.2.53", "192.0.2.54"])
        result = translate_servers(tree, "dns", {"192.0.2.53": None})
        assert tree.dns_servers == ["192.0.2.54"]
        assert result.dropped == ["192.0.2.53"] and result.applied == {}

    def test_every_entry_applies_at_once(self) -> None:
        """Two servers can trade hosts: an entry reads the list as the
        source has it, not as an earlier entry left it."""
        tree = _tree(ntp=["192.0.2.1", "192.0.2.2"])
        result = translate_servers(tree, "ntp", {"192.0.2.1": "192.0.2.2", "192.0.2.2": "192.0.2.1"})
        assert tree.ntp_servers == ["192.0.2.2", "192.0.2.1"]
        assert result.warnings == []

    def test_two_made_one_are_written_once_where_the_first_stands(self) -> None:
        tree = _tree(ntp=["192.0.2.1", "192.0.2.9", "192.0.2.2"])
        result = translate_servers(tree, "ntp", {"192.0.2.2": "192.0.2.1"})
        assert tree.ntp_servers == ["192.0.2.1", "192.0.2.9"]
        assert result.applied == {"192.0.2.2": "192.0.2.1"}
        assert result.warnings == [
            "ntp_server_rename: '192.0.2.1' and '192.0.2.2' are now one server, '192.0.2.1'"
        ]

    def test_a_host_the_source_states_twice_stays_twice(self) -> None:
        """Not an entry's doing: no entry renames it, or one renames
        both, and the list keeps the shape the source gave it."""
        tree = _tree(ntp=["192.0.2.1", "192.0.2.1"])
        assert translate_servers(tree, "ntp", {"192.0.2.1": "192.0.2.1"}).warnings == []
        assert tree.ntp_servers == ["192.0.2.1", "192.0.2.1"]
        result = translate_servers(tree, "ntp", {"192.0.2.1": "ntp.example"})
        assert tree.ntp_servers == ["ntp.example", "ntp.example"]
        assert result.warnings == []

    def test_an_entry_for_no_server_of_the_config_is_said(self) -> None:
        tree = _tree(ntp=["192.0.2.1"])
        result = translate_servers(tree, "ntp", {"192.0.2.99": "192.0.2.2"})
        assert tree.ntp_servers == ["192.0.2.1"]
        assert result.warnings == [
            "ntp_server_rename: '192.0.2.99' is no NTP server of the config -- skipped"
        ]

    def test_the_two_lists_are_apart(self) -> None:
        """An NTP map touches no resolver, a DNS map no time server."""
        tree = _tree(ntp=["192.0.2.1"], dns=["192.0.2.1"])
        translate_servers(tree, "ntp", {"192.0.2.1": None})
        assert tree.ntp_servers == [] and tree.dns_servers == ["192.0.2.1"]

    def test_a_dhcp_pool_keeps_its_own_servers_and_is_named(self) -> None:
        tree = _tree(dns=["192.0.2.53"])
        tree.dhcp_servers = [
            CanonicalDHCPPool(interface="vlan10", dns_servers=["192.0.2.53"]),
            CanonicalDHCPPool(interface="vlan20", dns_servers=["198.51.100.1"]),
        ]
        result = translate_servers(tree, "dns", {"192.0.2.53": "198.51.100.53"})
        assert tree.dns_servers == ["198.51.100.53"]
        assert tree.dhcp_servers[0].dns_servers == ["192.0.2.53"]
        assert result.warnings == [
            "dns_server_rename: the DHCP pool on 'vlan10' still gives its clients "
            "'192.0.2.53': a pool's servers are its own"
        ]

    @pytest.mark.parametrize("rename_map", [None, {}])
    def test_no_entry_changes_nothing(self, rename_map) -> None:
        tree = _tree(ntp=["192.0.2.1"], dns=["192.0.2.53"])
        before = tree.model_dump()
        result = translate_servers(tree, "ntp", rename_map)
        assert tree.model_dump() == before
        assert (result.applied, result.dropped, result.warnings) == ({}, [], [])

    def test_the_transform_says_what_its_last_run_did(self) -> None:
        """The model path may translate twice: the result is the last
        run's, not the sum of both."""
        transform, result = build_server_rename_transform("ntp", {"192.0.2.1": None})
        transform(_tree(ntp=["192.0.2.1"]))
        transform(_tree(ntp=["192.0.2.1"]))
        assert result.dropped == ["192.0.2.1"]


class TestServerHost:
    @pytest.mark.parametrize("host", [
        "192.0.2.1", "2001:db8::1", "fe80::1%eth0", "ntp.example.net", "time-a",
    ])
    def test_an_address_or_a_host_name(self, host: str) -> None:
        assert is_server_host(host)

    @pytest.mark.parametrize("host", [
        "", " 192.0.2.1", "192.0.2.1 ", "a b", "a\nb", "a\x00b", "a\u200bb",
        "a;b", "'a'", "a" * 254, "-bad.example", 7, None,
    ])
    def test_anything_else(self, host) -> None:
        assert not is_server_host(host)


class TestTheRequestsMaps:
    def _request(self, **maps) -> MigrationPlanRequest:
        return MigrationPlanRequest(source="cisco_iosxe_cli", target="juniper_junos", raw_text="x", **maps)

    def test_null_is_not_engaged_and_an_empty_map_is(self) -> None:
        assert self._request().ntp_server_rename_map is None
        assert self._request(ntp_server_rename_map={}).ntp_server_rename_map == {}

    @pytest.mark.parametrize(
        "field", [
            "ntp_server_rename_map", "dns_server_rename_map", "syslog_server_rename_map",
            "radius_server_rename_map",
        ],
    )
    def test_a_rename_and_a_drop_are_taken(self, field: str) -> None:
        body = self._request(**{field: {"192.0.2.1": "ntp.example", "192.0.2.2": None}})
        assert getattr(body, field) == {"192.0.2.1": "ntp.example", "192.0.2.2": None}

    @pytest.mark.parametrize(
        "field", [
            "ntp_server_rename_map", "dns_server_rename_map", "syslog_server_rename_map",
            "radius_server_rename_map",
        ],
    )
    @pytest.mark.parametrize("bad", [
        {"192.0.2.1 ": "192.0.2.2"},
        {"192.0.2.1": "a\nusername x privilege 15"},
        {"192.0.2.1": ""},
        {"192.0.2.1": "x" * 254},
        {"": None},
    ])
    def test_a_key_or_target_that_is_no_host_is_refused(self, field: str, bad: dict) -> None:
        with pytest.raises(ValidationError) as caught:
            self._request(**{field: bad})
        (error,) = caught.value.errors()
        assert "must be an IPv4 or IPv6 address or a host name" in error["msg"]
        # The sentence names the rule and the counts, never a value.
        assert "username" not in error["msg"]

    def test_a_map_past_the_limit_is_refused(self) -> None:
        too_many = {f"h{i}.example": None for i in range(SERVER_RENAME_MAP_MAX + 1)}
        with pytest.raises(ValidationError) as caught:
            self._request(dns_server_rename_map=too_many)
        assert f"at most {SERVER_RENAME_MAP_MAX} entries" in str(caught.value)
        at_the_limit = dict(list(too_many.items())[:SERVER_RENAME_MAP_MAX])
        assert len(self._request(dns_server_rename_map=at_the_limit).dns_server_rename_map) == (
            SERVER_RENAME_MAP_MAX
        )


class TestTheJob:
    def test_a_job_made_before_the_panes_loads_as_it_was(self) -> None:
        """A job a client kept from before: its JSON has none of the twelve
        lists, and it loads with each empty and the rest unchanged."""
        src, tgt = get_codec("cisco_iosxe_cli"), get_codec("juniper_junos")
        stored = run_plan_with_checked_names(src, tgt, _IOSXE).model_dump(mode="json")
        for key in _JOB_LISTS:
            stored.pop(key)
        loaded = MigrationJob.model_validate(stored)
        dumped = loaded.model_dump(mode="json")
        for key in _JOB_LISTS:
            assert not dumped.pop(key)
        assert dumped == stored

    def test_neither_map_renders_what_it_rendered_before(self) -> None:
        """The transforms with no map read the three lists and change
        nothing: the job is the job of the pipeline without them, with
        the three source lists filled."""
        src, tgt = get_codec("cisco_iosxe_cli"), get_codec("juniper_junos")
        before = run_plan_with_checked_names(src, tgt, _IOSXE).model_dump(mode="json")
        servers = server_rename_overrides()
        after = servers.attach(
            run_plan_with_checked_names(src, tgt, _IOSXE, transforms=servers.transforms)
        ).model_dump(mode="json")
        assert after.pop("source_ntp_servers") == ["192.0.2.1", "192.0.2.2"]
        assert after.pop("source_dns_servers") == ["192.0.2.53", "192.0.2.54"]
        assert after.pop("source_syslog_servers") == ["192.0.2.81", "192.0.2.82"]
        before.pop("source_ntp_servers")
        before.pop("source_dns_servers")
        before.pop("source_syslog_servers")
        for job in (before, after):
            job.pop("id")
            for stamp in [key for key in job if key.endswith("_at")]:
                job.pop(stamp)
        assert after == before

    def test_an_empty_map_engages_and_changes_nothing(self) -> None:
        src, tgt = get_codec("cisco_iosxe_cli"), get_codec("juniper_junos")
        bare = run_plan_with_checked_names(src, tgt, _IOSXE)
        servers = server_rename_overrides({}, {}, {}, {})
        job = servers.attach(run_plan_with_checked_names(src, tgt, _IOSXE, transforms=servers.transforms))
        assert job.rendered == bare.rendered
        assert job.ntp_server_renames == {} and job.dns_server_drops == []
        assert job.syslog_server_renames == {} and job.syslog_server_drops == []
        assert job.radius_server_renames == {} and job.radius_server_drops == []

    def test_a_syslog_rename_and_a_drop_reach_the_output(self) -> None:
        src, tgt = get_codec("cisco_iosxe_cli"), get_codec("juniper_junos")
        servers = server_rename_overrides(
            syslog_server_rename_map={"192.0.2.81": "logs.example.net", "192.0.2.82": None},
        )
        job = servers.attach(run_plan_with_checked_names(src, tgt, _IOSXE, transforms=servers.transforms))
        assert job.syslog_server_renames == {"192.0.2.81": "logs.example.net"}
        assert job.syslog_server_drops == ["192.0.2.82"]
        assert job.source_syslog_servers == ["192.0.2.81", "192.0.2.82"]
        lines = (job.rendered or "").splitlines()
        assert [line for line in lines if "syslog host" in line] == [
            "set system syslog host logs.example.net any any",
        ]
        # The other two lists are left as they were.
        assert job.ntp_server_renames == {} and job.dns_server_drops == []
        assert "set system ntp server 192.0.2.2" in lines

    def test_a_rename_and_a_drop_reach_the_output(self) -> None:
        src, tgt = get_codec("cisco_iosxe_cli"), get_codec("juniper_junos")
        servers = server_rename_overrides(
            {"192.0.2.1": "ntp.example.net", "192.0.2.2": None},
            {"192.0.2.54": "192.0.2.53"},
        )
        job = servers.attach(run_plan_with_checked_names(src, tgt, _IOSXE, transforms=servers.transforms))
        assert job.ntp_server_renames == {"192.0.2.1": "ntp.example.net"}
        assert job.ntp_server_drops == ["192.0.2.2"]
        assert job.dns_server_renames == {"192.0.2.54": "192.0.2.53"}
        assert job.source_ntp_servers == ["192.0.2.1", "192.0.2.2"]
        lines = (job.rendered or "").splitlines()
        assert "set system ntp server ntp.example.net" in lines
        assert not any("192.0.2.2" in line for line in lines if "ntp" in line)
        assert [line for line in lines if "name-server" in line] == ["set system name-server 192.0.2.53"]
        assert (
            "dns_server_rename: '192.0.2.53' and '192.0.2.54' are now one server, '192.0.2.53'"
            in job.warnings
        )

class TestTheBannerSaysWhatTheTargetWrites:
    """A target that declares the category shows the pane's amber
    banner: overrides there reach no line of the output.  The
    declaration is held to what the renderer writes, both ways, so
    that a codec that learns to write the servers drops its banner
    and one that stops writing them gains it."""

    @pytest.mark.parametrize("name", sorted(list_public_codecs()))
    def test_the_declaration_is_what_the_render_writes(self, name: str) -> None:
        codec = get_codec(name)
        text = codec.render(_tree(
            ntp=["192.0.2.71"], dns=["192.0.2.73"], syslog=["192.0.2.75"],
            radius=[CanonicalRADIUSServer(host="192.0.2.77")],
        ))
        writes = {
            "ntp": "192.0.2.71" in text,
            "dns": "192.0.2.73" in text,
            "syslog": "192.0.2.75" in text,
            "radius": "192.0.2.77" in text,
        }
        for category, written in writes.items():
            declared = category in codec.unsupported_rename_categories
            assert declared is not written, (name, category, written)

    @pytest.mark.parametrize("name", sorted(list_public_codecs()))
    def test_radius_is_declared_where_the_codec_says_it_writes_none(self, name: str) -> None:
        """The banner and the RADIUS policy read two flags of one
        fact: the pane's declaration and ``writes_radius_servers``."""
        codec = get_codec(name)
        assert ("radius" in codec.unsupported_rename_categories) is not codec.writes_radius_servers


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

#: The two shared secrets the source above states: one as typed, one
#: in IOS-XE's own type 7, which only an IOS-XE output takes.
_PLAIN = "PlainRadiusSecretOne"
_TYPE7 = "0FAKE7RADIUSBLOB22"

_MOVED_TO_A_NAME = (
    "radius_server_rename: the RADIUS server '192.0.2.77' is now "
    "'radius.example.net' and keeps its shared secret: the server at "
    "'radius.example.net' has to hold the same one"
)


def _radius_job(target: str, rename_map: dict[str, str | None] | None) -> MigrationJob:
    servers = server_rename_overrides(radius_server_rename_map=rename_map)
    return servers.attach(run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec(target), _IOSXE_RADIUS,
        transforms=servers.transforms,
    ))


class TestRadiusServers:
    """A RADIUS server is a record, renamed by its host: its shared
    secret and ports go with it, and whether the secret is written is
    the RADIUS policy's, which reads the value and where it came from,
    never the host."""

    def test_a_rename_moves_the_host_and_keeps_the_rest(self) -> None:
        parsed = CanonicalRADIUSServer(
            host="192.0.2.77", key=_PLAIN, auth_port=1645, acct_port=1646,
        )
        tree = CanonicalIntent(radius_servers=[parsed])
        result = translate_servers(tree, "radius", {"192.0.2.77": "radius.example.net"})
        (moved,) = tree.radius_servers
        assert moved.model_dump() == {
            "host": "radius.example.net", "key": _PLAIN, "auth_port": 1645, "acct_port": 1646,
        }
        # A copy: the record the parser made is not changed under
        # anything else that holds it.
        assert parsed.host == "192.0.2.77"
        assert result.applied == {"192.0.2.77": "radius.example.net"}
        assert result.dropped == []
        assert result.warnings == [_MOVED_TO_A_NAME]

    @pytest.mark.parametrize("stored", [
        _PLAIN,
        f"iosxe:7 {_TYPE7}",
        "fortios:ENC FakeEncodedRadiusBlob==",
        "a:b",
    ])
    def test_the_warning_names_the_two_hosts_and_nothing_of_the_secret(self, stored: str) -> None:
        """The same sentence whatever the secret is: not its value,
        its length or the form it was stored in."""
        tree = CanonicalIntent(radius_servers=[CanonicalRADIUSServer(host="192.0.2.77", key=stored)])
        result = translate_servers(tree, "radius", {"192.0.2.77": "radius.example.net"})
        assert result.warnings == [_MOVED_TO_A_NAME]
        assert tree.radius_servers[0].key == stored

    def test_a_server_with_no_secret_moves_without_a_word(self) -> None:
        tree = CanonicalIntent(radius_servers=[CanonicalRADIUSServer(host="192.0.2.77")])
        result = translate_servers(tree, "radius", {"192.0.2.77": "192.0.2.79"})
        assert tree.radius_servers[0].host == "192.0.2.79"
        assert result.warnings == []

    def test_two_made_one_keep_the_first_whole(self) -> None:
        tree = CanonicalIntent(radius_servers=[
            CanonicalRADIUSServer(host="192.0.2.77", key=_PLAIN),
            CanonicalRADIUSServer(host="192.0.2.78", key="PlainRadiusSecretTwo", auth_port=1645),
        ])
        result = translate_servers(tree, "radius", {"192.0.2.78": "192.0.2.77"})
        assert [s.model_dump() for s in tree.radius_servers] == [
            {"host": "192.0.2.77", "key": _PLAIN, "auth_port": 1812, "acct_port": 1813},
        ]
        assert result.warnings == [
            "radius_server_rename: '192.0.2.77' and '192.0.2.78' are now one server, "
            "'192.0.2.77': the first's shared secret and ports are kept, the other's "
            "are not written"
        ]

    def test_a_drop_takes_the_secret_with_it(self) -> None:
        tree = CanonicalIntent(radius_servers=[
            CanonicalRADIUSServer(host="192.0.2.77", key=_PLAIN),
            CanonicalRADIUSServer(host="192.0.2.78"),
        ])
        result = translate_servers(tree, "radius", {"192.0.2.77": None})
        assert [s.host for s in tree.radius_servers] == ["192.0.2.78"]
        assert result.dropped == ["192.0.2.77"] and result.warnings == []

    def test_an_entry_for_no_server_of_the_config_is_said(self) -> None:
        tree = CanonicalIntent(radius_servers=[CanonicalRADIUSServer(host="192.0.2.77")])
        result = translate_servers(tree, "radius", {"192.0.2.99": "192.0.2.2"})
        assert result.warnings == [
            "radius_server_rename: '192.0.2.99' is no RADIUS server of the config -- skipped"
        ]

    def test_the_job_lists_the_hosts_and_nothing_else(self) -> None:
        job = _radius_job("arista_eos", {"192.0.2.77": "radius.example.net", "192.0.2.78": None})
        assert job.source_radius_servers == ["192.0.2.77", "192.0.2.78"]
        assert job.radius_server_renames == {"192.0.2.77": "radius.example.net"}
        assert job.radius_server_drops == ["192.0.2.78"]
        assert _MOVED_TO_A_NAME in job.warnings

    @pytest.mark.parametrize("target", sorted(list_public_codecs()))
    def test_no_secret_is_on_the_job_but_where_the_target_takes_it(self, target: str) -> None:
        """Every list, warning and echo of the job is free of both
        secrets.  The output the operator downloads holds the secret
        typed as plaintext once, on a target that writes RADIUS servers
        (each of them takes a plaintext secret), and the type 7 blob
        only on IOS-XE itself; on any other target the blob is in no
        line, and a target that writes no RADIUS server holds neither."""
        job = _radius_job(target, {"192.0.2.77": "radius.example.net", "192.0.2.78": "192.0.2.79"})
        dumped = job.model_dump(mode="json")
        rendered = dumped.pop("rendered") or ""
        on_the_job = json.dumps(dumped)
        assert _PLAIN not in on_the_job and _TYPE7 not in on_the_job, target
        writes = "radius" not in get_codec(target).unsupported_rename_categories
        assert rendered.count(_PLAIN) == (1 if writes else 0), target
        assert rendered.count(_TYPE7) == (1 if target == "cisco_iosxe_cli" else 0), target

    def test_a_rename_leaves_the_policys_decision_as_it_was(self) -> None:
        """The type 7 blob is withheld from EOS before a rename and
        after it, and the plaintext secret is written both times: the
        output is the one without a map, with the new hosts in place of
        the old."""
        bare = _radius_job("arista_eos", None)
        moved = _radius_job("arista_eos", {"192.0.2.77": "radius.example.net", "192.0.2.78": "192.0.2.79"})
        assert _TYPE7 not in (moved.rendered or "")
        assert moved.rendered == (bare.rendered or "").replace(
            "192.0.2.77", "radius.example.net",
        ).replace("192.0.2.78", "192.0.2.79")
        review = [
            line for line in (moved.rendered or "").splitlines()
            if "review:" in line and "radius-server host" in line
        ]
        assert len(review) == 1 and "192.0.2.79" in review[0]
        withheld = [w for w in moved.warnings if "192.0.2.79" in w and "radius_server_rename" not in w]
        assert withheld and not any(_TYPE7 in w for w in moved.warnings)
