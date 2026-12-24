"""A VRRP group that states no version runs its platform's own, where a
vendor page says what that is.

Version 2 (RFC 3768) and version 3 (RFC 5798) are different packets.  A
group whose config states no version runs the platform's default, which
is a fact about the SOURCE, and only its parser knows it: the "not
stated" of the contributor rules, for a VRRP group as for a trunk.  So
each parser puts its platform's value from one table,
``VRRP_VERSION_NOT_STATED`` (``netcanon/migration/codecs/_helpers.py``),
and a renderer leaves a version out only where its own parser reads the
same value back.  ``None`` is "not established": no vendor page that
could be read says it, and the group is left with no version -- never
another platform's default.

The table is held to values typed here by hand (``EXPECTED``), each
parser to its row on a text of its own grammar whose group states no
version, and each stated form a renderer writes to its parser.  A
public codec is in the table, or is named here with its reason.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.canonical.intent import CanonicalIntent
from netcanon.migration.codecs._helpers import VRRP_VERSION_NOT_STATED
from netcanon.migration.codecs.cisco_iosxe_cli import parse as iosxe_parse
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan
from tests.unit.migration.codecs.cisco_iosxe.test_vrrp import DOC as NETCONF_DOC
from tests.unit.migration.test_opnsense import _CARP_MIN

#: The table, typed from the vendor pages its comment cites: IOS-XE 2
#: for a group of the classic form ("By default, the VRRP version is set
#: to version 2."), NX-OS 2 (``no feature vrrp`` removes "the VRRPv2
#: configuration"), RouterOS 7 3 ("Which VRRP version to use. Default:
#: `3`."), and no default established for the others.
EXPECTED: dict[str, int | None] = {
    "arista_eos": None,
    "aruba_aoscx": None,
    "aruba_aoss": None,
    "cisco_iosxe": None,
    "cisco_iosxe_cli": 2,
    "cisco_nxos": 2,
    "dell_os10": None,
    "fortigate_cli": None,
    "juniper_junos": None,
    "mikrotik_routeros": 3,
    "opnsense": None,
}

#: The public codecs that are not in the table, with the reason.
NOT_IN_THE_TABLE: dict[str, str] = {
    "cisco_iosxr": "the parser makes no VRRP group",
    "vyos": "the parser makes no VRRP group",
}

_CODECS = Path(__file__).resolve().parents[3] / "netcanon" / "migration" / "codecs"

IOS = (
    "hostname r1\n!\ninterface GigabitEthernet1\n"
    " ip address 10.0.0.2 255.255.255.0\n vrrp 1 ip 10.0.0.1\n!\n"
)
ROS7 = (
    "# 2026-01-01 00:00:00 by RouterOS 7.18.2\n"
    "/interface vrrp\n"
    "add interface=ether2 name=vrrp1 vrid=1 priority=120\n"
    "/ip address\n"
    "add address=10.0.0.2/24 interface=ether2\n"
    "add address=10.0.0.1/32 interface=vrrp1\n"
)
ROS7_KEYED = ROS7.replace(
    "add interface=ether2 name=vrrp1",
    "add authentication=simple interface=ether2 name=vrrp1 password=fakeKey1",
)
JUNOS = (
    "set version 20.4R3\n"
    "set interfaces ge-0/0/1 unit 0 family inet address 10.0.0.2/24 vrrp-group 1 virtual-address 10.0.0.1\n"
    "set interfaces ge-0/0/2 unit 0 family inet address 10.0.1.2/24 vrrp-group 2 virtual-address 10.0.1.1\n"
)


def _fortios(*settings: str) -> str:
    lines = "".join(f"                {s}\n" for s in settings)
    return (
        "config system interface\n"
        '    edit "port1"\n'
        "        set ip 10.0.0.2 255.255.255.0\n"
        "        config vrrp\n"
        "            edit 1\n"
        "                set vrip 10.0.0.1\n"
        f"{lines}"
        "            next\n"
        "        end\n"
        "    next\n"
        "end\n"
    )


#: A group of NX-OS's ``vrrp`` form (Cisco's Nexus 9000 Unicast Routing
#: guide, Release 10.6(x), "Configure VRRP").
NXOS_VRRP = (
    "feature vrrp\n!\ninterface Vlan10\n  no shutdown\n  ip address 10.0.0.2/24\n"
    "  vrrp 10\n    address 10.0.0.1\n    no shutdown\n!\n"
)

#: A text of each codec of the table whose VRRP group states no version.
UNSTATED: dict[str, str] = {
    "arista_eos": "hostname sw\n!\ninterface Vlan10\n   ip address 10.0.0.2/24\n   vrrp 1 ipv4 10.0.0.1\n!\n",
    "aruba_aoscx": (
        "hostname sw\nrouter vrrp enable\ninterface vlan 10\n    ip address 10.0.0.2/24\n"
        "    vrrp 1 address-family ipv4\n        address 10.0.0.1 primary\n        no shutdown\n"
        "        exit\n"
    ),
    "aruba_aoss": (
        'hostname "sw"\nrouter vrrp\n   ipv4 enable\n   exit\nvlan 10\n   name "v10"\n'
        "   ip address 10.0.0.2 255.255.255.0\n   vrrp vrid 1\n      virtual-ip-address 10.0.0.1\n"
        "      enable\n      exit\n   exit\n"
    ),
    "cisco_iosxe": NETCONF_DOC,
    "cisco_iosxe_cli": IOS,
    "dell_os10": (
        "hostname tor1\n!\ninterface vlan20\n no shutdown\n ip address 10.20.0.2/24\n"
        " vrrp-group 20\n  virtual-address 10.20.0.1\n!\n"
    ),
    "fortigate_cli": _fortios(),
    "juniper_junos": JUNOS,
    "mikrotik_routeros": ROS7,
    "opnsense": _CARP_MIN.replace("<mode>carp</mode>", "<mode>vrrp</mode>"),
    "cisco_nxos": NXOS_VRRP,
}


def _versions(tree: CanonicalIntent) -> list[int | None]:
    return [g.vrrp_version for i in tree.interfaces for g in i.vrrp_groups if g.mode == "vrrp"]


def _unstated_versions(codec: str) -> list[int | None]:
    versions = _versions(get_codec(codec).parse(UNSTATED[codec]))
    assert versions, f"{codec}: the text makes no VRRP group"
    return versions


def test_the_table_is_the_one_typed_here() -> None:
    assert VRRP_VERSION_NOT_STATED == EXPECTED


def test_each_codec_is_in_the_table_or_named() -> None:
    """A parser that makes a VRRP group has to say what a group that
    states no version runs.  A new codec is in the table, or is named
    here with its reason."""
    public = set(list_public_codecs())
    assert set(VRRP_VERSION_NOT_STATED) | set(NOT_IN_THE_TABLE) == public, (
        "say what a VRRP group that states no version runs on this platform "
        "(VRRP_VERSION_NOT_STATED in codecs/_helpers.py), or name it in NOT_IN_THE_TABLE with the reason"
    )
    assert not set(VRRP_VERSION_NOT_STATED) & set(NOT_IN_THE_TABLE)
    assert all(NOT_IN_THE_TABLE.values())


@pytest.mark.parametrize("codec", sorted(NOT_IN_THE_TABLE))
def test_the_codecs_named_make_no_vrrp_group(codec: str) -> None:
    """What the reason claims, read from the source: no module of the
    codec names a VRRP group."""
    sources = sorted((_CODECS / codec).glob("*.py"))
    assert sources
    for source in sources:
        text = source.read_text(encoding="utf-8")
        assert "vrrp_groups" not in text and "CanonicalVRRPGroup" not in text, source.name


@pytest.mark.parametrize("codec", sorted(EXPECTED))
def test_each_parser_applies_its_row(codec: str) -> None:
    assert set(_unstated_versions(codec)) == {EXPECTED[codec]}


def test_a_parser_that_does_not_apply_its_row_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(iosxe_parse, "_vrrp_version_of", lambda group, classic: None)
    with pytest.raises(AssertionError):
        test_each_parser_applies_its_row("cisco_iosxe_cli")


class TestNXOS:
    """NX-OS's ``vrrp`` group is version 2, and its ``vrrpv3 <N>
    address-family ipv4`` group version 3; the renderer writes the switch
    in one version, the one most groups state."""

    codec = get_codec("cisco_nxos")

    def test_a_group_of_2_is_written_with_no_version_and_read_back(self) -> None:
        out = self.codec.render(self.codec.parse(NXOS_VRRP))
        assert "  vrrp 10\n" in out and "review:" not in out
        assert _versions(self.codec.parse(out)) == [2]

    def test_a_group_of_no_version_is_written_as_2_and_said(self) -> None:
        job = run_plan(get_codec("juniper_junos"), self.codec, JUNOS)
        assert "  vrrp " in job.rendered
        reviews = [w for w in job.warnings if w.startswith("Review:")]
        assert len(reviews) == 2, reviews
        assert all("states no VRRP version" in r for r in reviews), reviews
        assert _versions(self.codec.parse(job.rendered)) == [2, 2]

    def test_a_group_of_3_is_written_as_vrrpv3_and_read_back(self) -> None:
        """Up to 0.8.2 such a group was written as HSRP."""
        text = "fhrp version vrrp v3\n" + IOS.replace(
            " vrrp 1 ip 10.0.0.1\n",
            " vrrp 1 address-family ipv4\n  address 10.0.0.1 primary\n exit-vrrp\n",
        )
        job = run_plan(get_codec("cisco_iosxe_cli"), self.codec, text)
        lines = job.rendered.splitlines()
        assert "feature vrrpv3" in lines and "  vrrpv3 1 address-family ipv4" in lines
        assert "  hsrp " not in job.rendered and "  vrrp " not in job.rendered
        assert "review:" not in job.rendered
        assert _versions(self.codec.parse(job.rendered)) == [3]

    def test_a_vrrpv3_group_is_read_as_3(self) -> None:
        text = NXOS_VRRP.replace("feature vrrp\n", "feature vrrpv3\n").replace(
            "  vrrp 10\n    address 10.0.0.1\n",
            "  vrrpv3 10 address-family ipv4\n    address 10.0.0.1 primary\n",
        )
        tree = self.codec.parse(text)
        assert _versions(tree) == [3]
        assert not [r for r in tree.dropped_tier3_sections if r.startswith("vrrpv3")]
        # Its ``no shutdown`` is the group's, not the interface's.
        assert tree.interfaces[0].enabled is True

    def test_a_vrrpv3_group_of_ipv6_addresses_is_read_as_3(self) -> None:
        text = NXOS_VRRP.replace("feature vrrp\n", "feature vrrpv3\n").replace(
            "  vrrp 10\n    address 10.0.0.1\n",
            "  vrrpv3 10 address-family ipv6\n    address fe80::1 primary\n",
        )
        tree = self.codec.parse(text)
        assert _versions(tree) == [3]
        assert [g.virtual_ipv6s for g in tree.interfaces[0].vrrp_groups] == [["fe80::1"]]
        assert not [r for r in tree.dropped_tier3_sections if r.startswith("vrrpv3")]

    def test_a_shut_vrrpv3_group_of_ipv6_addresses_is_left_out_and_said(self) -> None:
        text = NXOS_VRRP.replace(
            "  vrrp 10\n    address 10.0.0.1\n    no shutdown\n",
            "  vrrpv3 10 address-family ipv6\n    address fe80::1 primary\n    shutdown\n",
        )
        tree = self.codec.parse(text)
        assert _versions(tree) == []
        rows = [str(r) for r in tree.dropped_tier3_sections if is_left_out_row(str(r))]
        assert len(rows) == 1 and "vrrpv3 10 address-family ipv6" in rows[0], rows
        assert not any("fe80::1" in str(r) for r in tree.dropped_tier3_sections)
        # Its ``shutdown`` is the group's, not the interface's.
        assert tree.interfaces[0].enabled is True


class TestIOSXE:
    codec = get_codec("cisco_iosxe_cli")

    def test_a_classic_group_under_fhrp_version_3_has_none(self) -> None:
        """``fhrp version vrrp v3`` turns version 3 on; what a group of the
        classic form then runs no page read says."""
        assert _versions(self.codec.parse("fhrp version vrrp v3\n" + IOS)) == [None]

    def test_a_classic_group_with_an_ipv6_address_has_none(self) -> None:
        text = IOS.replace(" vrrp 1 ip 10.0.0.1\n", " vrrp 1 ip 10.0.0.1\n vrrp 1 ipv6 2001:db8::1\n")
        assert _versions(self.codec.parse(text)) == [None]

    def test_a_block_is_version_3(self) -> None:
        text = IOS.replace(
            " vrrp 1 ip 10.0.0.1\n",
            " vrrp 1 address-family ipv4\n  address 10.0.0.1 primary\n exit-vrrp\n",
        )
        assert _versions(self.codec.parse("fhrp version vrrp v3\n" + text)) == [3]

    def test_a_classic_group_of_2_is_read_back(self) -> None:
        tree = self.codec.parse(IOS)
        assert _versions(self.codec.parse(self.codec.render(tree))) == [2]


class TestRouterOS:
    codec = get_codec("mikrotik_routeros")

    @pytest.mark.parametrize(
        ("header", "version"),
        [
            ("# 2026-01-01 00:00:00 by RouterOS 7.18.2\n", 3),
            ("# jan/01/2026 00:00:00 by RouterOS 6.48.6\n", None),
            ("", None),
        ],
        ids=["7", "6", "none"],
    )
    def test_the_default_is_routeros_7s(self, header: str, version: int | None) -> None:
        text = header + ROS7.split("\n", 1)[1]
        assert _versions(self.codec.parse(text)) == [version]

    def test_an_output_of_7_from_7_writes_no_version_and_reads_3_back(self) -> None:
        out = self.codec.render(self.codec.parse(ROS7))
        assert "version=" not in out
        assert _versions(self.codec.parse(out)) == [3]

    @pytest.mark.parametrize(
        ("source", "text", "version"),
        [("cisco_iosxe_cli", IOS, 2), ("mikrotik_routeros", ROS7, 3)],
    )
    def test_a_version_from_another_codec_is_written(self, source: str, text: str, version: int) -> None:
        job = run_plan(get_codec(source), self.codec, text)
        assert job.rendered is not None, job.error
        if source != "mikrotik_routeros":
            assert f" version={version}" in job.rendered
        assert _versions(self.codec.parse(job.rendered)) == [version]

    def test_a_group_of_7_with_a_key_is_written_from_7_as_its_device_runs_it(self) -> None:
        """The group the device runs: the words of its source line, in
        the renderer's fixed order -- the key, no ``version=`` -- and
        nothing said."""
        out = self.codec.render(self.codec.parse(ROS7_KEYED))
        line = next(ln for ln in out.splitlines() if ln.startswith("add ") and "vrid=1" in ln)
        source = next(ln for ln in ROS7_KEYED.splitlines() if ln.startswith("add ") and "vrid=1" in ln)
        assert sorted(line.split()) == sorted(source.split())
        assert "authentication=simple" in line and "password=fakeKey1" in line
        assert "version=" not in line
        assert "review" not in out
        tree = self.codec.parse(out)
        assert _versions(tree) == [3]
        assert [g.authentication for i in tree.interfaces for g in i.vrrp_groups] != [None]

    def test_a_group_of_7_with_a_key_is_held_onto_another_codec(self) -> None:
        job = run_plan(self.codec, get_codec("cisco_iosxe_cli"), ROS7_KEYED)
        assert job.rendered is not None, job.error
        said = [ln for ln in job.rendered.splitlines() if "review:" in ln and "vrrp 1" in ln]
        assert len(said) == 1
        assert "its source runs VRRP version 3 (RouterOS 7's default) and has a key" in said[0]
        assert "fakeKey1" not in job.rendered


class TestFortiOS:
    codec = get_codec("fortigate_cli")

    @pytest.mark.parametrize("version", [2, 3])
    def test_a_stated_version_is_read_and_written(self, version: int) -> None:
        tree = self.codec.parse(_fortios(f"set version {version}"))
        assert _versions(tree) == [version]
        out = self.codec.render(tree)
        assert f"set version {version}" in out
        assert _versions(self.codec.parse(out)) == [version]

    def test_another_version_is_said(self) -> None:
        tree = self.codec.parse(_fortios("set version 5"))
        assert _versions(tree) == [None]
        assert [row for row in tree.dropped_tier3_sections if "neither 2 nor 3" in row]

    def test_a_version_from_another_codec_is_written(self) -> None:
        job = run_plan(get_codec("cisco_iosxe_cli"), self.codec, IOS)
        assert job.rendered is not None, job.error
        assert "set version 2" in job.rendered
        assert _versions(self.codec.parse(job.rendered)) == [2]


class TestJunos:
    codec = get_codec("juniper_junos")

    def test_version_3_is_every_groups(self) -> None:
        assert _versions(self.codec.parse(JUNOS + "set protocols vrrp version-3\n")) == [3, 3]

    def test_version_3_is_not_a_row(self) -> None:
        tree = self.codec.parse(JUNOS + "set protocols vrrp version-3\n")
        assert not [row for row in tree.dropped_tier3_sections if "vrrp" in row]
