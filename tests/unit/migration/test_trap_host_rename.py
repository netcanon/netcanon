"""
The SNMP trap-host rename pane: the orchestrator
(:mod:`netcanon.migration.canonical.trap_host_names`), the transform
the pipeline builds from ``snmp_trap_host_rename_map``
(:func:`~netcanon.services.migration_pipeline.server_rename_overrides`),
and the request and job fields that carry it.

A trap host is not one record but every record at an address -- traps
and informs, a v2c community and a v3 user -- and each record is sent a
secret: a community, or the keys of the user it names.  So an entry
moves every record at its address with all the rest of it, two
addresses made one keep both sets of records (only a record the same in
every field is written once), and addresses are compared in their
canonical form.  Every entry applies at once, from the source: a swap
swaps and a chain is not followed.  The map is refused, by counts, for
an entry onto its own address, for two keys of one address and for a
target that is no IP address.  No community and no passphrase is on the
job but in ``rendered``, where the target writes it today, nor in any
line the pipeline logs.
"""

from __future__ import annotations

import json
import logging

import pytest
from pydantic import ValidationError

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPCommunity,
    CanonicalSNMPTrapHost,
    CanonicalSNMPv3User,
)
from netcanon.migration.canonical.trap_host_names import (
    build_trap_host_rename_transform,
    canonical_address,
    is_trap_host_target,
    map_problems,
    translate_trap_hosts,
    trap_host_addresses,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import (
    SERVER_RENAME_MAP_MAX,
    MigrationJob,
    MigrationPlanRequest,
)
from netcanon.services.migration_pipeline import (
    run_plan_with_checked_names,
    server_rename_overrides,
)

pytestmark = pytest.mark.unit

_LISTS = ("snmp_trap_host_renames", "snmp_trap_host_drops", "source_snmp_trap_hosts")


def _host(address: str, community: str = "", **rest) -> CanonicalSNMPTrapHost:
    return CanonicalSNMPTrapHost(address=address, community=community, **rest)


def _tree(*hosts: CanonicalSNMPTrapHost, communities: tuple[str, ...] = ("FakeRead1",)) -> CanonicalIntent:
    return CanonicalIntent(snmp=CanonicalSNMP(
        communities=[CanonicalSNMPCommunity(community=c) for c in communities],
        trap_hosts=list(hosts),
    ))


def _addresses(tree: CanonicalIntent) -> list[str]:
    return [host.address for host in tree.snmp.trap_hosts]


class TestCanonicalAddress:
    @pytest.mark.parametrize(("text", "canonical"), [
        ("010.000.000.001", "10.0.0.1"),
        ("10.0.0.1", "10.0.0.1"),
        ("2001:0DB8:0000:0000:0000:0000:0000:0001", "2001:db8::1"),
        ("2001:db8:0:0::1", "2001:db8::1"),
        ("TRAPS.Example.NET", "traps.example.net"),
        # Not an address: no octet past 255, no three-part dotted form.
        ("999.1.1.1", "999.1.1.1"),
        ("1.2.3", "1.2.3"),
    ])
    def test_one_address_however_it_is_spelled(self, text: str, canonical: str) -> None:
        assert canonical_address(text) == canonical

    @pytest.mark.parametrize("value", ["192.0.2.1", "2001:db8::1", "fe80::1%eth0"])
    def test_a_target_is_an_ip_address(self, value: str) -> None:
        assert is_trap_host_target(value)

    @pytest.mark.parametrize("value", ["traps.example.net", "010.0.0.1", "999.1.1.1", "1.2.3", None, 7])
    def test_a_target_that_is_no_ip_address(self, value) -> None:
        assert not is_trap_host_target(value)


class TestTranslateTrapHosts:
    def test_a_rename_moves_every_record_at_the_address_with_the_rest_of_it(self) -> None:
        tree = _tree(
            _host("192.0.2.1", "FakeTrapA"),
            _host("192.0.2.9", "FakeTrapB"),
            _host("192.0.2.1", "FakeTrapA", notification="inform"),
            _host("192.0.2.1", v3_user="fakeUser", security_level="priv"),
        )
        result = translate_trap_hosts(tree, {"192.0.2.1": "198.51.100.1"})
        assert [h.model_dump() for h in tree.snmp.trap_hosts] == [
            _host("198.51.100.1", "FakeTrapA").model_dump(),
            _host("192.0.2.9", "FakeTrapB").model_dump(),
            _host("198.51.100.1", "FakeTrapA", notification="inform").model_dump(),
            _host("198.51.100.1", v3_user="fakeUser", security_level="priv").model_dump(),
        ]
        assert result.applied == {"192.0.2.1": "198.51.100.1"}
        assert result.dropped == []

    def test_the_parsers_records_are_not_changed_under_another_holder(self) -> None:
        record = _host("192.0.2.1", "FakeTrapA")
        tree = _tree(record)
        translate_trap_hosts(tree, {"192.0.2.1": "198.51.100.1"})
        assert record.address == "192.0.2.1"
        assert _addresses(tree) == ["198.51.100.1"]

    def test_a_drop_leaves_out_every_record_at_the_address(self) -> None:
        tree = _tree(
            _host("192.0.2.1", "FakeTrapA"),
            _host("192.0.2.2", "FakeTrapA"),
            _host("192.0.2.1", v3_user="fakeUser", security_level="auth"),
        )
        result = translate_trap_hosts(tree, {"192.0.2.1": None})
        assert _addresses(tree) == ["192.0.2.2"]
        assert result.dropped == ["192.0.2.1"] and result.applied == {}
        assert result.warnings == []

    @pytest.mark.parametrize(("config", "key"), [
        ("010.000.000.005", "10.0.0.5"),
        ("10.0.0.5", "010.000.000.005"),
        ("2001:0db8:0000:0000:0000:0000:0000:0162", "2001:db8::162"),
        ("2001:DB8::162", "2001:db8:0:0:0:0:0:162"),
    ])
    def test_an_entry_finds_the_address_however_the_config_spells_it(self, config: str, key: str) -> None:
        tree = _tree(_host(config, "FakeTrapA"), _host("192.0.2.9", "FakeTrapA"))
        result = translate_trap_hosts(tree, {key: "192.0.2.77"})
        assert _addresses(tree) == ["192.0.2.77", "192.0.2.9"]
        # The job names the source as the config spells it.
        assert result.applied == {config: "192.0.2.77"}

    def test_a_drop_finds_the_address_however_the_config_spells_it(self) -> None:
        tree = _tree(_host("2001:0DB8::0001", "FakeTrapA"), _host("192.0.2.9", "FakeTrapA"))
        result = translate_trap_hosts(tree, {"2001:db8::1": None})
        assert _addresses(tree) == ["192.0.2.9"]
        assert result.dropped == ["2001:0DB8::0001"]

    def test_the_pane_lists_each_address_once_as_the_config_first_spells_it(self) -> None:
        tree = _tree(
            _host("2001:DB8::1", "FakeTrapA"),
            _host("192.0.2.9", "FakeTrapA"),
            _host("2001:db8:0::1", "FakeTrapA", notification="inform"),
        )
        assert trap_host_addresses(tree) == ["2001:DB8::1", "192.0.2.9"]
        assert trap_host_addresses(CanonicalIntent()) == []

    def test_a_host_given_by_a_name_is_no_row_and_passes_through_untouched(self) -> None:
        tree = _tree(
            _host("Traps.Example.Net", "FakeTrapA"),
            _host("192.0.2.1", "FakeTrapB"),
            _host("999.1.1.1", "FakeTrapC"),
        )
        assert trap_host_addresses(tree) == ["192.0.2.1"]
        result = translate_trap_hosts(tree, {
            "traps.example.net": None, "999.1.1.1": "192.0.2.6", "192.0.2.1": "192.0.2.5",
        })
        assert _addresses(tree) == ["Traps.Example.Net", "192.0.2.5", "999.1.1.1"]
        assert result.applied == {"192.0.2.1": "192.0.2.5"}
        assert result.dropped == []
        for key in ("traps.example.net", "999.1.1.1"):
            assert (
                f"snmp_trap_host_rename: {key!r} is no IP address: only a trap host given by "
                "its address is renamed or dropped -- skipped"
            ) in result.warnings

    def test_a_swap_swaps(self) -> None:
        tree = _tree(_host("192.0.2.1", "FakeTrapA"), _host("192.0.2.2", "FakeTrapB"))
        result = translate_trap_hosts(tree, {"192.0.2.1": "192.0.2.2", "192.0.2.2": "192.0.2.1"})
        assert [(h.address, h.community) for h in tree.snmp.trap_hosts] == [
            ("192.0.2.2", "FakeTrapA"), ("192.0.2.1", "FakeTrapB"),
        ]
        assert not any("are now one address" in w for w in result.warnings)

    def test_a_chain_is_not_followed(self) -> None:
        """``{a: b, b: c}``: a's records go to b and b's to c.  An entry
        reads the list as the source has it, never what another entry
        made of it."""
        tree = _tree(_host("192.0.2.1", "FakeTrapA"), _host("192.0.2.2", "FakeTrapB"))
        translate_trap_hosts(tree, {"192.0.2.1": "192.0.2.2", "192.0.2.2": "192.0.2.3"})
        assert [(h.address, h.community) for h in tree.snmp.trap_hosts] == [
            ("192.0.2.2", "FakeTrapA"), ("192.0.2.3", "FakeTrapB"),
        ]

    def test_two_made_one_keep_the_records_of_both(self) -> None:
        tree = _tree(
            _host("192.0.2.1", "FakeTrapA"),
            _host("192.0.2.2", "FakeTrapB"),
            _host("192.0.2.2", v3_user="fakeUser", security_level="priv"),
        )
        result = translate_trap_hosts(tree, {"192.0.2.2": "192.0.2.1"})
        assert [(h.address, h.community, h.v3_user) for h in tree.snmp.trap_hosts] == [
            ("192.0.2.1", "FakeTrapA", ""),
            ("192.0.2.1", "FakeTrapB", ""),
            ("192.0.2.1", "", "fakeUser"),
        ]
        assert not any("are now one address" in w for w in result.warnings)

    def test_a_record_the_same_in_every_field_is_written_once_and_said(self) -> None:
        tree = _tree(
            _host("192.0.2.1", "FakeTrapA"),
            _host("2001:db8::2", "FakeTrapA"),
            _host("2001:db8::2", "FakeTrapA", notification="inform"),
        )
        result = translate_trap_hosts(tree, {"2001:db8::2": "192.0.2.1"})
        assert [(h.address, h.notification) for h in tree.snmp.trap_hosts] == [
            ("192.0.2.1", "trap"), ("192.0.2.1", "inform"),
        ]
        assert result.warnings.count(
            "snmp_trap_host_rename: '192.0.2.1' and '2001:db8::2' are now one address, "
            "'192.0.2.1'; a host they were sent the same way is written once"
        ) == 1

    def test_a_target_spelled_otherwise_is_still_one_address(self) -> None:
        tree = _tree(_host("2001:db8::1", "FakeTrapA"), _host("192.0.2.2", "FakeTrapA"))
        translate_trap_hosts(tree, {"192.0.2.2": "2001:DB8:0:0::1"})
        assert _addresses(tree) == ["2001:db8::1"]

    def test_a_host_the_config_states_twice_stays_twice(self) -> None:
        tree = _tree(_host("192.0.2.1", "FakeTrapA"), _host("192.0.2.1", "FakeTrapA"))
        result = translate_trap_hosts(tree, {"192.0.2.1": "192.0.2.5"})
        assert _addresses(tree) == ["192.0.2.5", "192.0.2.5"]
        assert not any("are now one address" in w for w in result.warnings)

    def test_an_entry_that_does_nothing_is_said(self) -> None:
        tree = _tree(_host("192.0.2.1", "FakeTrapA"))
        result = translate_trap_hosts(tree, {
            "192.0.2.99": "192.0.2.5",
            "192.0.2.1": "192.0.2.1",
            "": None,
        })
        assert _addresses(tree) == ["192.0.2.1"]
        assert result.warnings == [
            "snmp_trap_host_rename: '192.0.2.99' is no SNMP trap host of the config -- skipped",
            "snmp_trap_host_rename: '192.0.2.1' is renamed to itself -- skipped",
            "snmp_trap_host_rename: source '' is empty or not a string",
        ]

    def test_two_keys_for_one_address_take_the_first(self) -> None:
        tree = _tree(_host("192.0.2.1", "FakeTrapA"))
        result = translate_trap_hosts(tree, {"192.0.2.1": "192.0.2.5", "192.000.002.001": None})
        assert _addresses(tree) == ["192.0.2.5"]
        assert result.applied == {"192.0.2.1": "192.0.2.5"}
        assert result.dropped == []
        assert (
            "snmp_trap_host_rename: '192.000.002.001' names an address an earlier entry names -- skipped"
        ) in result.warnings

    @pytest.mark.parametrize("rename_map", [None, {}])
    def test_no_entry_changes_nothing(self, rename_map) -> None:
        tree = _tree(_host("192.0.2.1", "FakeTrapA"))
        before = tree.model_dump()
        result = translate_trap_hosts(tree, rename_map)
        assert tree.model_dump() == before
        assert (result.applied, result.dropped, result.warnings) == ({}, [], [])

    def test_a_tree_with_no_snmp(self) -> None:
        tree = CanonicalIntent()
        result = translate_trap_hosts(tree, {"192.0.2.1": "192.0.2.5"})
        assert tree.snmp is None
        assert result.warnings == [
            "snmp_trap_host_rename: '192.0.2.1' is no SNMP trap host of the config -- skipped"
        ]

    def test_the_transform_says_what_its_last_run_did(self) -> None:
        transform, result = build_trap_host_rename_transform({"192.0.2.1": None})
        transform(_tree(_host("192.0.2.1", "FakeTrapA")))
        transform(_tree(_host("192.0.2.1", "FakeTrapA")))
        assert result.dropped == ["192.0.2.1"]


class TestWhatTheWarningsSay:
    """A moved address is said once, by its two addresses, and nothing
    of what it is sent: no community, no user, no length."""

    def test_a_moved_address_is_said_once_by_its_two_addresses(self) -> None:
        tree = _tree(
            _host("192.0.2.1", "FakeTrapSecretA"),
            _host("192.0.2.1", "FakeTrapSecretA", notification="inform"),
            _host("192.0.2.2", v3_user="fakeUserName", security_level="priv"),
        )
        result = translate_trap_hosts(tree, {"192.0.2.1": "198.51.100.1", "192.0.2.2": "198.51.100.2"})
        assert result.warnings == [
            "snmp_trap_host_rename: the SNMP trap host '192.0.2.1' is now '198.51.100.1' and is "
            "sent what it was sent: the receiver at '198.51.100.1' has to accept the same "
            "community or user",
            "snmp_trap_host_rename: the SNMP trap host '192.0.2.2' is now '198.51.100.2' and is "
            "sent what it was sent: the receiver at '198.51.100.2' has to accept the same "
            "community or user",
        ]
        text = " ".join(result.warnings)
        for word in ("FakeTrapSecretA", "fakeUserName", str(len("FakeTrapSecretA"))):
            assert word not in text

    def test_a_host_sent_the_first_community_is_said_too(self) -> None:
        tree = _tree(_host("192.0.2.1"), communities=("FakeRead1",))
        assert len(translate_trap_hosts(tree, {"192.0.2.1": "192.0.2.5"}).warnings) == 1

    def test_a_host_that_is_sent_no_secret_moves_without_a_word(self) -> None:
        tree = _tree(_host("192.0.2.1"), communities=())
        assert translate_trap_hosts(tree, {"192.0.2.1": "192.0.2.5"}).warnings == []


class TestAV3HostKeepsItsUser:
    def test_the_binding_and_the_users_are_as_they_were(self) -> None:
        user = CanonicalSNMPv3User(
            name="fakeUser", group="fakeGroup", auth_protocol="sha",
            auth_passphrase="FakeAuthPass1", priv_protocol="aes128", priv_passphrase="FakePrivPass2",
        )
        tree = _tree(_host("192.0.2.1", v3_user="fakeUser", security_level="priv"))
        tree.snmp.v3_users = [user]
        before = [u.model_dump() for u in tree.snmp.v3_users]
        result = translate_trap_hosts(tree, {"192.0.2.1": "198.51.100.1"})
        (host,) = tree.snmp.trap_hosts
        assert (host.address, host.v3_user, host.security_level, host.community) == (
            "198.51.100.1", "fakeUser", "priv", "",
        )
        assert [u.model_dump() for u in tree.snmp.v3_users] == before
        for secret in ("FakeAuthPass1", "FakePrivPass2"):
            assert secret not in json.dumps(result.warnings)


class TestTheRequestsMap:
    def _request(self, **maps) -> MigrationPlanRequest:
        return MigrationPlanRequest(source="cisco_iosxe_cli", target="juniper_junos", raw_text="x", **maps)

    def test_null_is_not_engaged_and_an_empty_map_is(self) -> None:
        assert self._request().snmp_trap_host_rename_map is None
        assert self._request(snmp_trap_host_rename_map={}).snmp_trap_host_rename_map == {}

    def test_a_rename_and_a_drop_are_taken(self) -> None:
        body = self._request(snmp_trap_host_rename_map={
            "192.0.2.1": "2001:db8::1", "010.000.000.002": None, "2001:0DB8::3": "192.0.2.3",
        })
        assert body.snmp_trap_host_rename_map == {
            "192.0.2.1": "2001:db8::1", "010.000.000.002": None, "2001:0DB8::3": "192.0.2.3",
        }

    @pytest.mark.parametrize(("bad", "counts"), [
        ({"2001:db8::1": "2001:DB8:0::1"}, (1, 0, 0)),
        ({"192.0.2.1": "192.0.2.1"}, (1, 0, 0)),
        ({"192.0.2.1": "192.0.2.5", "192.000.002.001": "192.0.2.6"}, (0, 1, 0)),
        ({"2001:db8::1": "192.0.2.9", "2001:DB8::1": None}, (0, 1, 0)),
        ({"192.0.2.1": "traps.example.net"}, (0, 0, 1)),
        ({"192.0.2.1": "999.1.1.1"}, (0, 0, 1)),
        ({"192.0.2.1": "010.0.0.1"}, (0, 0, 1)),
        ({"traps.example.net": "192.0.2.3"}, (0, 0, 1)),
        ({"999.1.1.1": None}, (0, 0, 1)),
        ({"traps.example.net": "trap2.example.net"}, (0, 0, 2)),
    ])
    def test_a_map_that_says_two_things_of_one_receiver_is_refused_by_counts(self, bad, counts) -> None:
        assert map_problems(bad) == counts
        with pytest.raises(ValidationError) as caught:
            self._request(snmp_trap_host_rename_map=bad)
        (error,) = caught.value.errors()
        to_itself, named_twice, no_address = counts
        assert (
            f"this one has {to_itself} entry(ies) onto their own address, {named_twice} key(s) "
            f"for an address another key names and {no_address} key(s) or target(s) that are no "
            "IP address"
        ) in error["msg"]
        # Counts, never a value of the map.
        for text in (*bad, *(v for v in bad.values() if v)):
            assert text not in error["msg"]

    @pytest.mark.parametrize("bad", [
        {"192.0.2.1 ": "192.0.2.2"},
        {"192.0.2.1": "a\nusername x privilege 15"},
        {"192.0.2.1": ""},
        {"": None},
    ])
    def test_a_key_or_target_that_is_no_host_is_refused_as_on_the_server_panes(self, bad) -> None:
        with pytest.raises(ValidationError) as caught:
            self._request(snmp_trap_host_rename_map=bad)
        (error,) = caught.value.errors()
        assert "must be an IPv4 or IPv6 address or a host name" in error["msg"]
        assert "username" not in error["msg"]

    def test_a_map_past_the_limit_is_refused(self) -> None:
        too_many = {f"192.0.{i // 250}.{i % 250 + 1}": None for i in range(SERVER_RENAME_MAP_MAX + 1)}
        with pytest.raises(ValidationError) as caught:
            self._request(snmp_trap_host_rename_map=too_many)
        assert f"at most {SERVER_RENAME_MAP_MAX} entries" in str(caught.value)
        at_the_limit = dict(list(too_many.items())[:SERVER_RENAME_MAP_MAX])
        assert len(self._request(snmp_trap_host_rename_map=at_the_limit).snmp_trap_host_rename_map) == (
            SERVER_RENAME_MAP_MAX
        )


_IOSXE = """hostname r1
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

#: The secrets of the text above: the read community, the two trap
#: communities, and the keys of the user a v3 host is bound to.
_SEEDED = (
    "fakeReadCommunity", "FakeTrapCommunityA", "FakeTrapCommunityB",
    "FakeAuthPassphrase1", "FakePrivPassphrase2",
)

#: The fields a read community is on, before this pane and apart from
#: it: the rows of the SNMP-community rename pane, which is keyed by the
#: community string.  A trap host's community is not one of its rows.
_THE_COMMUNITY_PANES_ROWS = ("source_snmp_community", "source_snmp_communities")


def _outside_rendered(job: MigrationJob, seeded: str) -> str:
    """The job's JSON but ``rendered``, and but the community pane's
    rows where *seeded* is the read community."""
    answer = job.model_dump(mode="json")
    answer.pop("rendered")
    if seeded == "fakeReadCommunity":
        for key in _THE_COMMUNITY_PANES_ROWS:
            assert answer.pop(key) in ("fakeReadCommunity", ["fakeReadCommunity"])
    return json.dumps(answer)

_RENAMES = {"192.0.2.161": "198.51.100.161", "192.0.2.162": "2001:db8::162", "192.0.2.163": "198.51.100.163"}


def _job(target: str, rename_map: dict[str, str | None] | None) -> MigrationJob:
    src, tgt = get_codec("cisco_iosxe_cli"), get_codec(target)
    servers = server_rename_overrides(snmp_trap_host_rename_map=rename_map)
    return servers.attach(run_plan_with_checked_names(src, tgt, _IOSXE, transforms=servers.transforms))


class TestTheJob:
    def test_a_job_made_before_the_pane_loads_as_it_was(self) -> None:
        stored = _job("juniper_junos", None).model_dump(mode="json")
        for key in _LISTS:
            stored.pop(key)
        loaded = MigrationJob.model_validate(stored)
        dumped = loaded.model_dump(mode="json")
        for key in _LISTS:
            assert not dumped.pop(key)
        assert dumped == stored

    def test_no_map_renders_what_it_rendered_before(self) -> None:
        src, tgt = get_codec("cisco_iosxe_cli"), get_codec("arista_eos")
        before = run_plan_with_checked_names(src, tgt, _IOSXE).model_dump(mode="json")
        after = _job("arista_eos", None).model_dump(mode="json")
        assert after.pop("source_snmp_trap_hosts") == ["192.0.2.161", "192.0.2.162", "192.0.2.163"]
        before.pop("source_snmp_trap_hosts")
        for job in (before, after):
            job.pop("id")
            for stamp in [key for key in job if key.endswith("_at")]:
                job.pop(stamp)
        assert after == before

    def test_an_empty_map_engages_and_changes_nothing(self) -> None:
        bare = run_plan_with_checked_names(get_codec("cisco_iosxe_cli"), get_codec("arista_eos"), _IOSXE)
        job = _job("arista_eos", {})
        assert job.rendered == bare.rendered
        assert job.snmp_trap_host_renames == {} and job.snmp_trap_host_drops == []

    def test_a_rename_and_a_drop_reach_the_output(self) -> None:
        job = _job("arista_eos", {"192.0.2.161": "198.51.100.161", "192.0.2.162": None})
        assert job.snmp_trap_host_renames == {"192.0.2.161": "198.51.100.161"}
        assert job.snmp_trap_host_drops == ["192.0.2.162"]
        assert job.source_snmp_trap_hosts == ["192.0.2.161", "192.0.2.162", "192.0.2.163"]
        hosts = [line for line in (job.rendered or "").splitlines() if line.startswith("snmp-server host ")]
        assert "snmp-server host 198.51.100.161 version 2c FakeTrapCommunityA" in hosts
        assert "snmp-server host 198.51.100.161 informs version 2c FakeTrapCommunityA" in hosts
        assert not any("192.0.2.161" in line or "192.0.2.162" in line for line in hosts)

    @pytest.mark.parametrize("target", sorted(list_public_codecs()))
    def test_no_secret_is_on_the_job_but_where_the_target_writes_it(self, target: str, caplog) -> None:
        """Every community, and the keys of the user a v3 host is bound
        to, is in ``rendered`` as often as the target writes it with no
        pane -- a rename moves an address, not a secret -- and on no
        other field of the job, nor in any line logged."""
        bare = run_plan_with_checked_names(get_codec("cisco_iosxe_cli"), get_codec(target), _IOSXE)
        caplog.set_level(logging.DEBUG)
        job = _job(target, _RENAMES)
        rendered = job.rendered or ""
        for seeded in _SEEDED:
            assert seeded not in _outside_rendered(job, seeded), (target, seeded)
            assert seeded not in caplog.text, (target, seeded)
            assert rendered.count(seeded) == (bare.rendered or "").count(seeded), (target, seeded)
        assert job.snmp_trap_host_renames == _RENAMES

    def test_a_drop_takes_no_secret_anywhere_else(self, caplog) -> None:
        caplog.set_level(logging.DEBUG)
        job = _job("arista_eos", {"192.0.2.162": None, "192.0.2.163": None})
        assert "FakeTrapCommunityB" not in (job.rendered or "")
        for seeded in _SEEDED:
            assert seeded not in _outside_rendered(job, seeded)
            assert seeded not in caplog.text


class TestEveryTargetWritesATrapHost:
    """The pane's amber banner reads the target's declaration; the
    declaration is held to what the renderer writes, both ways: a codec
    that stops writing trap hosts has to say so, and one that says so
    and writes them fails too.  A comment about a host writes none.
    The host is sent a community the switch has: one that only the host
    has is a comment on five targets."""

    @pytest.mark.parametrize("name", sorted(list_public_codecs()))
    def test_the_declaration_is_what_the_render_writes(self, name: str) -> None:
        codec = get_codec(name)
        text = codec.render(_tree(_host("192.0.2.171", "FakeRead1")))
        written = any(
            "192.0.2.171" in line and not line.strip().startswith(("!", "#", ";", "<!--", "/*"))
            for line in text.splitlines()
        )
        declared = "snmp_trap_hosts" in codec.unsupported_rename_categories
        assert declared is not written, (name, written)

    def test_opnsense_alone_says_it_writes_none(self) -> None:
        assert {
            name for name in list_public_codecs()
            if "snmp_trap_hosts" in get_codec(name).unsupported_rename_categories
        } == {"opnsense"}
