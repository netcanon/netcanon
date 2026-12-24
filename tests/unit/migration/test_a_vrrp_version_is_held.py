"""A VRRP group's version is held where its source states it, and written
where the target has a form for it.

Version 2 (RFC 3768) and version 3 (RFC 5798) are different packets, and
a router of version 3 takes a router of version 2 into its group only
where it is told to (RFC 5798, 8.4).  Up to 0.8.2 the tree held no
version: an OS10 `vrrp version 3` was a row of the parse, and a RouterOS
output ran its own default, version 3, for a group whose source ran
version 2.

Read: OS10 `vrrp version 2|3` (the switch's, held on each group of the
config); an IOS-XE `vrrp <id> address-family` block (version 3 alone;
one that states `vrrpv2` is held with none, and said); RouterOS
`version=` (and `v3-protocol=ipv6`, which only version 3 has); FortiOS
`set version 2|3`; Junos `protocols vrrp version-3`; EOS `vrrp <id>
ipv4 version 2|3`.  A group that states none runs its platform's own
where a vendor page says what that is (`test_vrrp_version_not_stated.py`).

Written: OS10 `vrrp version N`, once, as most groups state it, a group
of the other version said; RouterOS `version=N`; IOS-XE version 3, for
a group of version 3; FortiOS `set version N`; Junos `protocols vrrp
version-3`, as most groups state it; EOS `vrrp <id> ipv4 version 3`, for
a group of version 3 that has an IPv4 address.  A group of version 3
with a key is not written onto RouterOS (but from RouterOS 7, as its
device runs it) or IOS-XE, where version 3 has no key, and says so; nor
a group of version 2 with an IPv6 address onto RouterOS.  A group of no
version is written as it was.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalVRRPGroup,
)
from netcanon.migration.codecs.cisco_iosxe_cli import render as iosxe_render
from netcanon.migration.codecs.mikrotik_routeros import render as routeros_render
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
#: The two committed OS10 configurations that state `vrrp version 3`.
TOR = [
    _FIXTURES / "real" / "dell_os10" / f"azsupport_TOR{n}_Sample.cfg" for n in (1, 2)
]
#: An OS10 tree of :data:`STORED_FROM` stored by the code as it was
#: before the field (dev ``3f64fbc1``).
STORED = _FIXTURES / "stored_trees" / "dell_os10_vrrp_groups_3f64fbc1.json"
STORED_FROM = (
    "hostname tor1\n!\nvrrp version 3\n!\n"
    "interface vlan20\n no shutdown\n ip address 10.20.0.2/24\n"
    " vrrp-group 20\n  priority 120\n  virtual-address 10.20.0.1\n!\n"
    "interface vlan30\n no shutdown\n ip address 10.30.0.2/24\n"
    " vrrp-group 30\n  virtual-address 10.30.0.1\n!\n"
)
PATH = "/interfaces/interface/vrrp-groups/group/vrrp-version"
#: The codecs that write a VRRP version, and declare the path supported.
WRITES = {"cisco_iosxe_cli", "dell_os10", "fortigate_cli", "mikrotik_routeros"}
#: The codecs that write a stated version 3, and declare the path lossy
#: for the case they cannot write, which is given.
WRITES_3: dict[str, str] = {
    "arista_eos": "a group of version 2 that has an IPv6 address: EOS runs those addresses in version 3",
    "juniper_junos": (
        "a group of version 2: Junos runs one version for the device, and what it runs "
        "without version-3 is not established"
    ),
}
KEY = "plain:fakeKey"


def _versions(tree: CanonicalIntent) -> list[int | None]:
    return [g.vrrp_version for i in tree.interfaces for g in i.vrrp_groups]


def _tree(*groups: CanonicalVRRPGroup, source: str = "dell_os10") -> CanonicalIntent:
    """Each group on a routed port of its own."""
    interfaces = [
        CanonicalInterface(
            name=f"Ethernet{n}", enabled=True,
            ipv4_addresses=[CanonicalIPv4Address(ip=f"10.{n}.0.2", prefix_length=24)],
            vrrp_groups=[group],
        )
        for n, group in enumerate(groups, start=1)
    ]
    return CanonicalIntent(hostname="r1", interfaces=interfaces, source_vendor=source)


def _group(gid: int, **fields) -> CanonicalVRRPGroup:
    fields.setdefault("virtual_ips", [f"10.{gid}.0.1"])
    return CanonicalVRRPGroup(group_id=gid, **fields)


def _os10_vlan(vid: int) -> str:
    return (
        f"interface vlan{vid}\n no shutdown\n ip address 10.{vid}.0.2/24\n"
        f" vrrp-group {vid}\n  virtual-address 10.{vid}.0.1\n!\n"
    )


class TestOS10:
    codec = get_codec("dell_os10")

    @pytest.mark.parametrize("path", TOR, ids=lambda p: p.stem)
    def test_each_group_of_a_committed_config_holds_its_version(self, path: Path) -> None:
        tree = self.codec.parse(path.read_text(encoding="utf-8"))
        assert _versions(tree) and set(_versions(tree)) == {3}
        assert "vrrp version" not in tree.dropped_tier3_sections

    def test_the_last_line_the_switch_takes_is_its_version(self) -> None:
        tree = self.codec.parse("vrrp version 2\nvrrp version 3\n" + _os10_vlan(20))
        assert _versions(tree) == [3]

    def test_a_version_os10_does_not_have_is_a_row(self) -> None:
        tree = self.codec.parse("vrrp version 7\n" + _os10_vlan(20))
        assert _versions(tree) == [None]
        assert "vrrp version" in tree.dropped_tier3_sections

    def test_the_version_is_written_once_as_most_groups_state_it(self) -> None:
        out = self.codec.render(_tree(
            _group(1, vrrp_version=3), _group(2, vrrp_version=3), _group(3, vrrp_version=2),
        ))
        assert out.count("vrrp version") == 1
        assert "vrrp version 3\n" in out
        said = [line for line in out.splitlines() if "review" in line and "VRRP version" in line]
        assert len(said) == 1 and "version 2 for the group" in said[0], said

    def test_a_group_that_states_none_writes_no_version(self) -> None:
        out = self.codec.render(_tree(_group(1), _group(2)))
        assert "vrrp version" not in out


class TestRouterOS:
    codec = get_codec("mikrotik_routeros")
    TEXT = (
        "/interface vrrp\n"
        "add interface=ether1 name=vrrp1 vrid=1 version=2\n"
        "add interface=ether1 name=vrrp2 vrid=2 v3-protocol=ipv6\n"
        "add interface=ether1 name=vrrp3 vrid=3\n"
        "add interface=ether1 name=vrrp4 vrid=4 version=3\n"
        "/ip address\n"
        "add address=10.0.0.2/24 interface=ether1\n"
        "add address=10.0.0.1/24 interface=vrrp1\n"
        "add address=10.0.0.3/24 interface=vrrp3\n"
        "add address=10.0.0.4/24 interface=vrrp4\n"
        "/ipv6 address\n"
        "add address=2001:db8::1/64 interface=vrrp2\n"
    )

    def test_the_version_is_read(self) -> None:
        tree = self.codec.parse(self.TEXT)
        held = {g.group_id: g.vrrp_version for i in tree.interfaces for g in i.vrrp_groups}
        assert held == {1: 2, 2: 3, 3: None, 4: 3}

    def test_the_version_is_written_and_read_back(self) -> None:
        out = self.codec.render(self.codec.parse(self.TEXT))
        adds = [line for line in out.splitlines() if " vrid=" in line]
        assert any(line.endswith("vrid=1 version=2") for line in adds), adds
        assert any("vrid=2 version=3 v3-protocol=ipv6" in line for line in adds), adds
        assert any(line.endswith("vrid=3") for line in adds), adds
        held = {g.group_id: g.vrrp_version for i in self.codec.parse(out).interfaces
                for g in i.vrrp_groups}
        assert held == {1: 2, 2: 3, 3: None, 4: 3}

    def test_a_keyed_group_is_written_as_it_was_whether_it_states_2_or_none(self) -> None:
        none = self.codec.render(_tree(_group(5, authentication=KEY)))
        two = self.codec.render(_tree(_group(5, authentication=KEY, vrrp_version=2)))
        assert none == two
        assert " vrid=5 version=2 authentication=simple password=" in none

    def test_a_group_stated_3_with_a_key_is_not_written(self) -> None:
        out = self.codec.render(_tree(_group(5, authentication=KEY, vrrp_version=3)))
        assert " vrid=5" not in out
        assert "10.5.0.1" not in out
        assert "fakeKey" not in out
        said = [line for line in out.splitlines() if "review" in line and "group 5" in line]
        assert len(said) == 1, out
        assert "version 3 and a key" in said[0]
        assert "version 2 alone" in said[0]
        assert "no effect on the wire" in said[0]
        assert "without the key if that is meant" in said[0]

    def test_a_group_stated_2_with_an_ipv6_address_is_not_written(self) -> None:
        out = self.codec.render(_tree(_group(
            5, virtual_ips=[], virtual_ipv6s=["2001:db8:5::1"], vrrp_version=2,
        )))
        assert " vrid=5" not in out
        said = [line for line in out.splitlines() if "review" in line and "group 5" in line]
        assert len(said) == 1 and "version 2 and an IPv6" in said[0], out


class TestIOSXE:
    codec = get_codec("cisco_iosxe_cli")

    def _parse(self, body: str, head: str = "fhrp version vrrp v3\n!\n") -> CanonicalIntent:
        return self.codec.parse(
            "hostname r1\n!\n" + head
            + "interface GigabitEthernet1\n ip address 10.0.0.2 255.255.255.0\n"
            + body + "!\nend\n"
        )

    def test_a_block_is_version_3(self) -> None:
        tree = self._parse(" vrrp 5 address-family ipv4\n  address 10.0.0.1 primary\n  exit-vrrp\n")
        assert _versions(tree) == [3]
        assert not [row for row in tree.dropped_tier3_sections if "fhrp" in row]

    def test_a_block_that_answers_version_2_holds_none_and_says_so(self) -> None:
        tree = self._parse(
            " vrrp 5 address-family ipv4\n  address 10.0.0.1 primary\n  vrrpv2\n  exit-vrrp\n"
        )
        assert _versions(tree) == [None]
        assert [row for row in tree.dropped_tier3_sections if "vrrpv2" in row]

    def test_the_line_of_version_3_with_no_group_to_hold_it_is_a_row(self) -> None:
        tree = self._parse("")
        assert "fhrp version vrrp v3" in tree.dropped_tier3_sections

    def test_a_group_stated_3_is_written_in_version_3(self) -> None:
        out = self.codec.render(_tree(_group(1, vrrp_version=3), _group(2, vrrp_version=3)))
        assert "fhrp version vrrp v3\n" in out
        assert " vrrp 1 address-family ipv4\n" in out
        assert "review" not in out
        assert _versions(self.codec.parse(out)) == [3, 3]

    def test_a_group_stated_2_beside_version_3_is_named(self) -> None:
        out = self.codec.render(_tree(_group(1, vrrp_version=3), _group(2, vrrp_version=2)))
        said = [line for line in out.splitlines() if "review" in line and "version 3" in line]
        assert len(said) == 1, out
        assert "Ethernet2 vrrp 2" in said[0]

    def test_a_group_stated_3_with_a_key_is_not_written(self) -> None:
        out = self.codec.render(_tree(_group(1, vrrp_version=3, authentication=KEY)))
        assert "fhrp version vrrp v3" not in out
        assert not [line for line in out.splitlines() if line.startswith(" vrrp 1 ")], out
        assert "fakeKey" not in out
        said = [line for line in out.splitlines() if "review" in line and "vrrp 1" in line]
        assert len(said) == 1 and "version 3 and has a key" in said[0], out
        assert "no effect on the wire" in said[0], out
        assert "without the key if that is meant" in said[0], out

    def test_a_group_that_states_none_is_the_classic_form(self) -> None:
        out = self.codec.render(_tree(_group(1), _group(2, authentication=KEY)))
        assert "fhrp version" not in out
        assert " vrrp 1 ip 10.1.0.1\n" in out


class TestThroughThePipeline:
    @pytest.mark.parametrize("target", sorted(list_public_codecs()))
    def test_a_stated_version_is_written_or_said(self, target: str) -> None:
        job = run_plan(get_codec("dell_os10"), get_codec(target), TOR[0].read_text(encoding="utf-8"))
        assert job.rendered is not None, job.error
        lossy = {p.path for p in job.validation.lossy_paths}
        unsupported = {p.path for p in job.validation.unsupported_paths}
        if target in WRITES:
            assert PATH not in lossy | unsupported
            assert set(_versions(get_codec(target).parse(job.rendered))) == {3}
        elif target in WRITES_3:
            assert PATH in lossy
            assert set(_versions(get_codec(target).parse(job.rendered))) == {3}
        else:
            assert PATH in lossy | unsupported


class TestTheChecksCanFail:
    def test_a_routeros_renderer_that_writes_the_keyed_group(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            routeros_render, "_a_version_routeros_cannot_key",
            lambda group, interface, **_: "",
        )
        with pytest.raises(AssertionError):
            TestRouterOS().test_a_group_stated_3_with_a_key_is_not_written()

    def test_an_iosxe_renderer_that_writes_the_keyed_group(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(iosxe_render, "_a_key_version_3_cannot_hold", lambda group: False)
        with pytest.raises(AssertionError):
            TestIOSXE().test_a_group_stated_3_with_a_key_is_not_written()

    def test_an_iosxe_renderer_that_writes_no_version(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(iosxe_render, "_needs_vrrp_version_3", lambda tree: False)
        with pytest.raises(AssertionError):
            TestIOSXE().test_a_group_stated_3_is_written_in_version_3()


def test_a_tree_stored_before_the_field_loads_with_none() -> None:
    data = json.loads(STORED.read_text(encoding="utf-8"))
    groups = [g for i in data["interfaces"] for g in i["vrrp_groups"]]
    assert len(groups) == 2 and not any("vrrp_version" in g for g in groups)
    assert "vrrp version" in data["dropped_tier3_sections"]
    tree = CanonicalIntent.model_validate(data)
    assert _versions(tree) == [None, None]
    assert _versions(get_codec("dell_os10").parse(STORED_FROM)) == [3, 3]


def test_a_reader_that_does_not_know_the_field_takes_the_tree() -> None:
    """A tree written with the field is read by code that does not know
    it, as this code reads one with a key it does not know: the models
    ignore an unknown key (pydantic's default), and do not refuse it."""
    for model in (CanonicalIntent, CanonicalInterface, CanonicalVRRPGroup):
        assert model.model_config.get("extra", "ignore") == "ignore", model
    data = get_codec("dell_os10").parse(STORED_FROM).model_dump(mode="json")
    data["interfaces"][0]["vrrp_groups"][0]["a_field_of_a_later_release"] = 1
    assert _versions(CanonicalIntent.model_validate(data)) == [3, 3]
