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
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalVRRPGroup,
)
from netcanon.migration.codecs._helpers import VRRP_VERSION_NOT_STATED
from netcanon.migration.codecs.arista_eos import parse as eos_parse
from netcanon.migration.codecs.arista_eos import render as eos_render
from netcanon.migration.codecs.cisco_iosxe import codec as netconf_codec
from netcanon.migration.codecs.cisco_iosxe_cli import parse as iosxe_parse
from netcanon.migration.codecs.juniper_junos import render as junos_render
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan
from tests.unit.migration.codecs.cisco_iosxe.test_vrrp import DOC as NETCONF_DOC
from tests.unit.migration.codecs.cisco_iosxe.test_vrrp import _address, _doc, _group
from tests.unit.migration.test_opnsense import _CARP_MIN

#: The table, typed from the vendor pages its comment cites: IOS-XE 2
#: for a group of the classic form ("By default, the VRRP version is set
#: to version 2."), NX-OS 2 (``no feature vrrp`` removes "the VRRPv2
#: configuration"), RouterOS 7 3 ("Which VRRP version to use. Default:
#: `3`."), EOS 2 for a group of IPv4 (Arista's EOS User Manual,
#: 4.37.1F, "VRRP and VARP": VRRPv2 unless ``vrrp <id> ipv4 version 3``
#: is stated), and no default established for the others.
EXPECTED: dict[str, int | None] = {
    "arista_eos": 2,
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


#: An IOS-XE group of a VRRPv3 block: version 3.
IOS_V3 = (
    "hostname r1\nfhrp version vrrp v3\n!\ninterface GigabitEthernet1\n"
    " ip address 10.0.0.2 255.255.255.0\n"
    " vrrp 1 address-family ipv4\n  address 10.0.0.1 primary\n exit-vrrp\n!\n"
)
VERSION_3 = "set protocols vrrp version-3"


def _fortios_groups(*versions: int | None) -> str:
    """One FortiOS port a group: group *n* on ``port<n>``, stating the
    version given (none for None)."""
    body = ""
    for n, version in enumerate(versions, start=1):
        stated = f"                set version {version}\n" if version else ""
        body += (
            f'    edit "port{n}"\n'
            f"        set ip 10.0.{n}.2 255.255.255.0\n"
            "        config vrrp\n"
            f"            edit {n}\n"
            f"                set vrip 10.0.{n}.1\n"
            f"{stated}"
            "            next\n"
            "        end\n"
            "    next\n"
        )
    return "config system interface\n" + body + "end\n"


def _said(rendered: str) -> list[str]:
    return [ln for ln in rendered.splitlines() if ln.startswith("# review:") and "VRRP version" in ln]


class TestJunosAsTarget:
    """Junos turns VRRP version 3 on for every group of the device
    (``set protocols vrrp version-3``), so one version is written for
    all of them: version 3 where as many groups state 3 as state 2 or
    more, no statement otherwise.  A group the output gives another
    version than its source states -- or version 3 where its source
    states none -- is said in a review line, and the job is
    ``partial``.  Up to 0.8.2 no version was written: a group of
    version 3 ran Junos's default, which is not established, and
    ``version-3`` was lost from Junos to Junos."""

    codec = get_codec("juniper_junos")

    def _job(self, source: str, text: str):
        job = run_plan(get_codec(source), self.codec, text)
        assert job.rendered is not None, job.error
        return job

    def test_a_group_of_3_is_written_with_version_3_and_read_back(self) -> None:
        job = self._job("cisco_iosxe_cli", IOS_V3)
        assert VERSION_3 in job.rendered.splitlines()
        assert "review" not in job.rendered
        assert job.status == MigrationJobStatus.completed
        assert _versions(self.codec.parse(job.rendered)) == [3]

    def test_version_3_goes_from_junos_to_junos(self) -> None:
        out = self.codec.render(self.codec.parse(JUNOS + VERSION_3 + "\n"))
        assert out.splitlines().count(VERSION_3) == 1
        assert _versions(self.codec.parse(out)) == [3, 3]

    def test_groups_of_2_and_of_none_are_written_as_before(self) -> None:
        job = self._job("fortigate_cli", _fortios_groups(2, None))
        assert VERSION_3 not in job.rendered
        assert not _said(job.rendered)
        assert job.status == MigrationJobStatus.completed
        lossy = [p.path for p in job.validation.lossy_paths]
        assert "/interfaces/interface/vrrp-groups/group/vrrp-version" in lossy

    def test_as_many_groups_of_3_as_of_2_write_version_3_and_the_group_of_2_is_said(self) -> None:
        job = self._job("fortigate_cli", _fortios_groups(3, 2))
        assert VERSION_3 in job.rendered.splitlines()
        said = _said(job.rendered)
        assert len(said) == 1 and "states VRRP version 2 for group 2" in said[0], said
        assert job.status == MigrationJobStatus.partial
        assert [w for w in job.warnings if "VRRP version 2 for group 2" in w]
        assert _versions(self.codec.parse(job.rendered)) == [3, 3]

    def test_more_groups_of_2_write_no_version_and_the_group_of_3_is_said(self) -> None:
        job = self._job("fortigate_cli", _fortios_groups(2, 2, 3))
        assert VERSION_3 not in job.rendered
        said = _said(job.rendered)
        assert len(said) == 1 and "states VRRP version 3 for group 3" in said[0], said
        assert job.status == MigrationJobStatus.partial
        assert _versions(self.codec.parse(job.rendered)) == [None, None, None]

    def test_a_group_of_none_beside_a_group_of_3_is_said(self) -> None:
        job = self._job("fortigate_cli", _fortios_groups(3, None))
        assert VERSION_3 in job.rendered.splitlines()
        said = _said(job.rendered)
        assert len(said) == 1 and "states no VRRP version for group 2" in said[0], said
        assert job.status == MigrationJobStatus.partial

    def test_a_key_is_not_written_under_version_3(self) -> None:
        """Version 3 has no authentication (RFC 5798): a key written
        under it would read as a key in force.  (A RouterOS 7 group runs
        version 3 with its key, as the device does; FortiOS keeps no
        key in the tree.)"""
        job = self._job("mikrotik_routeros", ROS7_KEYED)
        assert VERSION_3 in job.rendered.splitlines()
        assert "fakeKey1" not in job.rendered and "authentication-key" not in job.rendered
        assert [ln for ln in job.rendered.splitlines() if ln.startswith("# review:") and "without its key" in ln]
        assert job.status == MigrationJobStatus.partial

    def test_a_key_is_written_without_version_3(self) -> None:
        group = "set interfaces ge-0/0/1 unit 0 family inet address 10.0.0.2/24 vrrp-group 1"
        keyed = JUNOS + f"{group} authentication-type simple\n" + f'{group} authentication-key "fakeKey1"\n'
        out = self.codec.render(self.codec.parse(keyed))
        assert VERSION_3 not in out
        assert "authentication-key" in out
        assert "without its key" not in out

    @staticmethod
    def _v3_timer(milliseconds: int) -> str:
        """:data:`IOS_V3` with ``timers advertise``, which a VRRPv3 block
        states in milliseconds."""
        return IOS_V3.replace(" exit-vrrp\n", f"  timers advertise {milliseconds}\n exit-vrrp\n")

    @staticmethod
    def _intervals(rendered: str) -> list[str]:
        """The ``set`` lines that state an interval (a review line names
        ``fast-interval`` too)."""
        return [
            ln for ln in rendered.splitlines()
            if ln.startswith("set ") and ("advertise-interval" in ln or "fast-interval" in ln)
        ]

    def test_an_interval_under_version_3_is_written_as_fast_interval_and_read_back(self) -> None:
        """Juniper's "Configuring VRRP": once version 3 is on,
        ``advertise-interval`` does not set the interval, and
        ``fast-interval`` does, in milliseconds."""
        job = self._job("cisco_iosxe_cli", self._v3_timer(3000))
        assert VERSION_3 in job.rendered.splitlines()
        (line,) = self._intervals(job.rendered)
        assert line.endswith(" vrrp-group 1 fast-interval 3000"), line
        assert "review" not in job.rendered
        assert job.status == MigrationJobStatus.completed
        (group,) = [g for i in self.codec.parse(job.rendered).interfaces for g in i.vrrp_groups]
        assert (group.vrrp_version, group.advertisement_interval) == (3, 3)

    @pytest.mark.parametrize("source", ["cisco_iosxe_cli", "juniper_junos"])
    def test_the_default_interval_under_version_3_has_no_line_and_reads_back(self, source: str) -> None:
        """One second is ``fast-interval``'s default (Juniper's statement
        page), so it is not written, as ``advertise-interval``'s is not,
        and the output reads back as one second."""
        group = "set interfaces ge-0/0/1 unit 0 family inet address 10.0.0.2/24 vrrp-group 1"
        text = {
            "cisco_iosxe_cli": self._v3_timer(1000),
            "juniper_junos": JUNOS + VERSION_3 + "\n" + f"{group} fast-interval 1000\n",
        }[source]
        job = self._job(source, text)
        assert VERSION_3 in job.rendered.splitlines()
        assert self._intervals(job.rendered) == []
        assert "review" not in job.rendered
        assert job.status == MigrationJobStatus.completed
        groups = [g for i in self.codec.parse(job.rendered).interfaces for g in i.vrrp_groups]
        assert {(g.vrrp_version, g.advertisement_interval) for g in groups} == {(3, 1)}

    def test_a_fast_interval_goes_from_junos_to_junos(self) -> None:
        group = "set interfaces ge-0/0/1 unit 0 family inet address 10.0.0.2/24 vrrp-group 1"
        out = self.codec.render(self.codec.parse(JUNOS + VERSION_3 + "\n" + f"{group} fast-interval 2000\n"))
        assert self._intervals(out) == [f"{group} fast-interval 2000"]

    def test_an_interval_longer_than_version_3_takes_is_said(self) -> None:
        """``fast-interval`` takes at most 40,950 milliseconds under
        version 3, so 45 seconds has no line, and a review line says
        so."""
        job = self._job("cisco_iosxe_cli", self._v3_timer(45000))
        assert VERSION_3 in job.rendered.splitlines()
        assert self._intervals(job.rendered) == []
        why = (
            "vrrp-group 1 is written without its advertisement interval of 45 "
            "seconds: the output states protocols vrrp version-3, where Junos "
            "sets it with fast-interval, at most 40,950 milliseconds"
        )
        said = [ln for ln in job.rendered.splitlines() if ln.startswith("# review:") and "interval" in ln]
        assert said == [f"# review: {why}"], said
        assert job.status == MigrationJobStatus.partial
        assert [w for w in job.warnings if why in w]

    def test_an_interval_without_version_3_is_written_in_seconds(self) -> None:
        group = "set interfaces ge-0/0/1 unit 0 family inet address 10.0.0.2/24 vrrp-group 1"
        out = self.codec.render(self.codec.parse(JUNOS + f"{group} advertise-interval 3\n"))
        assert VERSION_3 not in out
        assert self._intervals(out) == [f"{group} advertise-interval 3"]

    def test_a_renderer_that_writes_seconds_under_version_3_is_caught(self, monkeypatch: pytest.MonkeyPatch) -> None:
        real = junos_render._vrrp_interval_lines
        monkeypatch.setattr(
            junos_render, "_vrrp_interval_lines",
            lambda path, group, version_3, where: real(path, group, False, where),
        )
        with pytest.raises(AssertionError):
            self.test_an_interval_under_version_3_is_written_as_fast_interval_and_read_back()

    def test_a_renderer_that_writes_the_default_is_caught(self, monkeypatch: pytest.MonkeyPatch) -> None:
        real = junos_render._vrrp_interval_lines
        monkeypatch.setattr(
            junos_render, "_vrrp_interval_lines",
            lambda path, group, version_3, where: (
                real(path, group, version_3, where) or [f"{path} fast-interval 1000"]
            ),
        )
        with pytest.raises(AssertionError):
            self.test_the_default_interval_under_version_3_has_no_line_and_reads_back("juniper_junos")

    def test_a_renderer_that_writes_past_the_range_is_caught(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(junos_render, "_LONGEST_FAST_INTERVAL", 255)
        with pytest.raises(AssertionError):
            self.test_an_interval_longer_than_version_3_takes_is_said()

    def test_a_renderer_that_writes_no_version_is_caught(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(junos_render, "_vrrp_version_3", lambda tree: False)
        with pytest.raises(AssertionError):
            self.test_a_group_of_3_is_written_with_version_3_and_read_back()

    def test_a_renderer_that_says_nothing_is_caught(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(junos_render, "_say_vrrp_version", lambda *args: None)
        with pytest.raises(AssertionError):
            self.test_as_many_groups_of_3_as_of_2_write_version_3_and_the_group_of_2_is_said()

    def test_a_renderer_that_writes_the_key_is_caught(self, monkeypatch: pytest.MonkeyPatch) -> None:
        real = junos_render._emit_vrrp_groups_for_address
        monkeypatch.setattr(
            junos_render, "_emit_vrrp_groups_for_address",
            lambda out, parent, unit, addr, groups, version_3=False: real(out, parent, unit, addr, groups),
        )
        with pytest.raises(AssertionError):
            self.test_a_key_is_not_written_under_version_3()


#: An element of one of Cisco's own IOS-XE models: the document saying it
#: is IOS-XE's.  OpenConfig alone does not say it -- the codec's probe
#: takes any OpenConfig document, whoever printed it.
IOSXE_NATIVE = '<native xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-native"/>'
#: The same, of an IOS XR model: not IOS-XE's.
IOSXR_NATIVE = '<host-names xmlns="http://cisco.com/ns/yang/Cisco-IOS-XR-shellutil-cfg"/>'

#: A group of IPv4 alone, and a group of IPv6 whose virtual addresses
#: are a link-local one and a global one.
V4_GROUP = _address("10.1.0.2", 24, _group("20", "<virtual-address>10.1.0.1</virtual-address>"))
V6_GROUP = _address(
    "2001:db8::2", 64,
    _group("10", "<virtual-address>fe80::1</virtual-address>", "<virtual-address>2001:db8::1</virtual-address>"),
)


def _with(element: str, doc: str) -> str:
    return doc.replace("</data>", element + "</data>")


def _two_ports(first: str, second: str) -> str:
    """A document of ``GigabitEthernet1``, whose IPv4 addresses are
    *first*, and ``GigabitEthernet2``, whose IPv6 addresses are
    *second*."""
    one = _doc(v4=first)
    two = _doc(v6=second).replace("GigabitEthernet1", "GigabitEthernet2")
    port = two.split("<interface>", 1)[1].rsplit("</interface>", 1)[0]
    return one.replace("</interfaces>", f"<interface>{port}</interface></interfaces>")


class TestIOSXENetconf:
    """OpenConfig's VRRP group has no version, and IOS-XE runs one for
    the whole device: "VRRPv3 supports IPv4 and IPv6 address families
    while VRRPv2 only supports IPv4 addresses", and "When VRRPv3 is in
    use, VRRPv2 is unavailable" (Cisco's Network Services configuration
    guide, IOS XE 17.x, "VRRPv3 Protocol Support").  So a document that
    says it is IOS-XE's and holds a group of IPv6 is version 3 for every
    group, those of IPv4 alone included; any other document keeps the
    row, None."""

    codec = get_codec("cisco_iosxe")

    def test_a_group_of_ipv6_alone_is_3(self) -> None:
        assert _versions(self.codec.parse(_with(IOSXE_NATIVE, _doc(v6=V6_GROUP)))) == [3]

    def test_a_group_of_both_families_is_3_and_so_is_the_group_beside_it(self) -> None:
        """:data:`NETCONF_DOC`: group 10 of both families, group 20 of
        IPv4 alone."""
        assert _versions(self.codec.parse(_with(IOSXE_NATIVE, NETCONF_DOC))) == [3, 3]

    def test_a_group_of_ipv4_on_another_port_is_3(self) -> None:
        tree = self.codec.parse(_with(IOSXE_NATIVE, _two_ports(V4_GROUP, V6_GROUP)))
        assert [(i.name, _versions_of(i)) for i in tree.interfaces if i.vrrp_groups] == [
            ("GigabitEthernet1", [3]), ("GigabitEthernet2", [3]),
        ]

    def test_a_group_of_ipv6_whose_address_is_not_read_is_one_all_the_same(self) -> None:
        """What makes the device run version 3 is the group, not the
        address this codec reads of it."""
        v6 = _address("2001:db8::2", 64, _group("10", "<virtual-address>not-an-address</virtual-address>"))
        tree = self.codec.parse(_with(IOSXE_NATIVE, _doc(v4=V4_GROUP, v6=v6)))
        assert _versions(tree) == [3, 3]

    def test_a_document_of_groups_of_ipv4_alone_keeps_the_row(self) -> None:
        assert _versions(self.codec.parse(_with(IOSXE_NATIVE, _doc(v4=V4_GROUP)))) == [None]

    @pytest.mark.parametrize("element", ["", IOSXR_NATIVE], ids=["openconfig-alone", "ios-xr-model"])
    def test_a_document_that_does_not_say_it_is_iosxe_keeps_the_row(self, element: str) -> None:
        """The probe takes any OpenConfig document, whoever printed it,
        and Cisco's rule is IOS-XE's."""
        assert _versions(self.codec.parse(_with(element, _two_ports(V4_GROUP, V6_GROUP)))) == [None, None]

    def test_a_parser_that_does_not_fill_is_caught(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(netconf_codec, "_every_vrrp_group_version_3", lambda intent: None)
        with pytest.raises(AssertionError):
            self.test_a_group_of_ipv4_on_another_port_is_3()

    def test_a_parser_that_fills_any_openconfig_document_is_caught(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(netconf_codec, "_says_it_is_iosxe", lambda root: True)
        with pytest.raises(AssertionError):
            self.test_a_document_that_does_not_say_it_is_iosxe_keeps_the_row("")

    def test_onto_nxos_both_groups_are_vrrpv3_and_read_back(self) -> None:
        """Up to 0.8.2 the group of IPv4 was written in NX-OS's version 2
        form under a comment line, and the group of IPv6 as HSRP with its
        addresses left out."""
        nxos = get_codec("cisco_nxos")
        job = run_plan(self.codec, nxos, _with(IOSXE_NATIVE, _two_ports(V4_GROUP, V6_GROUP)))
        assert job.rendered is not None, job.error
        lines = job.rendered.splitlines()
        assert "feature vrrpv3" in lines
        assert "  vrrpv3 20 address-family ipv4" in lines
        assert "  vrrpv3 10 address-family ipv6" in lines
        assert "hsrp" not in job.rendered and "review:" not in job.rendered
        tree = nxos.parse(job.rendered)
        assert [(i.name, _versions_of(i)) for i in tree.interfaces if i.vrrp_groups] == [
            ("GigabitEthernet1", [3]), ("GigabitEthernet2", [3]),
        ]
        assert sorted(g.virtual_ipv6s for i in tree.interfaces for g in i.vrrp_groups) == [
            [], ["fe80::1", "2001:db8::1"],
        ]

    def test_onto_nxos_a_group_of_ipv6_with_no_link_local_address_is_said(self) -> None:
        """NX-OS's vrrpv3 group of IPv6 takes a link-local address as its
        primary: the group is written as HSRP and the job says it.  The
        group of IPv4 is version 3 all the same -- its device ran none of
        version 2."""
        nxos = get_codec("cisco_nxos")
        v6 = _address("2001:db8::2", 64, _group("10", "<virtual-address>2001:db8::1</virtual-address>"))
        job = run_plan(self.codec, nxos, _with(IOSXE_NATIVE, _two_ports(V4_GROUP, v6)))
        assert job.rendered is not None, job.error
        lines = job.rendered.splitlines()
        assert "  vrrpv3 20 address-family ipv4" in lines and "  hsrp 10" in lines
        assert [ln for ln in lines if "review:" in ln and "link-local" in ln]
        assert job.status == MigrationJobStatus.partial
        assert _versions(nxos.parse(job.rendered)) == [3]

    @pytest.mark.parametrize(
        "target", ["cisco_iosxe_cli", "dell_os10", "fortigate_cli", "mikrotik_routeros"],
    )
    def test_the_group_of_ipv4_is_written_as_version_3_where_the_target_states_one(self, target: str) -> None:
        codec = get_codec(target)
        job = run_plan(self.codec, codec, _with(IOSXE_NATIVE, _two_ports(V4_GROUP, V6_GROUP)))
        assert job.rendered is not None, job.error
        back = {g.group_id: g.vrrp_version for i in codec.parse(job.rendered).interfaces for g in i.vrrp_groups}
        assert back[20] == 3, back


def _versions_of(iface) -> list[int | None]:
    return [g.vrrp_version for g in iface.vrrp_groups if g.mode == "vrrp"]


# ---------------------------------------------------------------------------
# EOS: ``vrrp <id> ipv4 version 2|3``
# ---------------------------------------------------------------------------

#: The line of Arista's EOS User Manual, 4.37.1F, "VRRP and VARP", for
#: the version of a group's IPv4 addresses, typed from its syntax
#: (``vrrp <group> ipv4 version <2|3>``), as the parser reads it in an
#: interface and the renderer writes it.
EOS_V3_LINE = "   vrrp 1 ipv4 version 3"
EOS = UNSTATED["arista_eos"]
EOS_V3 = EOS.replace("   vrrp 1 ipv4 10.0.0.1\n", "   vrrp 1 ipv4 10.0.0.1\n" + EOS_V3_LINE + "\n")
#: A group of IPv6 addresses alone, which EOS runs in version 3: "IPv6
#: version is not configurable as it only supports version 3".
EOS_V6 = "hostname sw\n!\ninterface Vlan10\n   ipv6 address 2001:db8::2/64\n   vrrp 1 ipv6 2001:db8::1\n!\n"
EOS_BOTH = EOS.replace("   vrrp 1 ipv4 10.0.0.1\n", "   vrrp 1 ipv4 10.0.0.1\n   vrrp 1 ipv6 2001:db8::1\n")
EOS_KEY = "plain:fakeKey"

#: NX-OS's ``vrrpv3`` group of IPv4: version 3.
NXOS_V3 = NXOS_VRRP.replace("feature vrrp\n", "feature vrrpv3\n").replace(
    "  vrrp 10\n    address 10.0.0.1\n", "  vrrpv3 10 address-family ipv4\n    address 10.0.0.1 primary\n",
)

#: A text of each codec whose parser holds a VRRP version, each group of
#: it version 3 (an IOS-XE NETCONF document: by its group of IPv6).
STATES_3: dict[str, str] = {
    "arista_eos": EOS_V3,
    "cisco_iosxe": _with(IOSXE_NATIVE, _two_ports(V4_GROUP, V6_GROUP)),
    "cisco_iosxe_cli": IOS_V3,
    "cisco_nxos": NXOS_V3,
    "dell_os10": UNSTATED["dell_os10"].replace("hostname tor1\n!\n", "hostname tor1\n!\nvrrp version 3\n!\n"),
    "fortigate_cli": _fortios("set version 3"),
    "juniper_junos": JUNOS + VERSION_3 + "\n",
    "mikrotik_routeros": ROS7,
}

#: The codecs of the table whose parser holds no version of a group, with
#: the reason.
STATES_NONE: dict[str, str] = {
    "aruba_aoscx": "the parser reads no VRRP version",
    "aruba_aoss": "the parser reads no VRRP version",
    "opnsense": "a CARP group has no VRRP version, and no OPNsense page describes its vrrp mode",
}


def test_each_codec_that_holds_a_version_is_a_source_of_version_3() -> None:
    assert set(STATES_3) | set(STATES_NONE) == set(EXPECTED)
    assert not set(STATES_3) & set(STATES_NONE)
    for codec in STATES_3:
        assert set(_versions(get_codec(codec).parse(STATES_3[codec]))) == {3}, codec


def _eos_tree(*groups: CanonicalVRRPGroup) -> CanonicalIntent:
    """Each group on a routed port of its own."""
    return CanonicalIntent(hostname="r1", source_vendor="dell_os10", interfaces=[
        CanonicalInterface(
            name=f"Ethernet{n}", enabled=True,
            ipv4_addresses=[CanonicalIPv4Address(ip=f"10.{n}.0.2", prefix_length=24)],
            vrrp_groups=[group],
        )
        for n, group in enumerate(groups, start=1)
    ])


def _eos_group(gid: int, **fields) -> CanonicalVRRPGroup:
    fields.setdefault("virtual_ips", [f"10.{gid}.0.1"])
    return CanonicalVRRPGroup(group_id=gid, mode="vrrp", **fields)


def _version_lines(rendered: str) -> list[str]:
    return [ln for ln in rendered.splitlines() if " ipv4 version " in ln and "review" not in ln]


class TestEOS:
    """EOS states the version of a group's IPv4 addresses (``vrrp <id>
    ipv4 version 2|3``, version 2 where none is stated) and runs its IPv6
    addresses in version 3 alone.  Up to 0.8.2 the line was a row of the
    parse, and a group held no version."""

    codec = get_codec("arista_eos")

    def test_the_line_of_the_manual_is_read(self) -> None:
        tree = self.codec.parse(EOS_V3)
        assert _versions(tree) == [3]
        assert not [row for row in tree.dropped_tier3_sections if "vrrp" in str(row)]

    def test_version_2_is_read(self) -> None:
        assert _versions(self.codec.parse(EOS_V3.replace("version 3", "version 2"))) == [2]

    def test_the_no_form_goes_back_to_2(self) -> None:
        text = EOS_V3.replace(EOS_V3_LINE + "\n", EOS_V3_LINE + "\n   no vrrp 1 ipv4 version\n")
        assert _versions(self.codec.parse(text)) == [2]

    def test_a_version_eos_does_not_have_is_a_row(self) -> None:
        tree = self.codec.parse(EOS_V3.replace("version 3", "version 4"))
        assert _versions(tree) == [2]
        rows = [str(row) for row in tree.dropped_tier3_sections if "Vlan10 vrrp 1" in str(row)]
        assert len(rows) == 1 and "of another kind" in rows[0], rows

    @pytest.mark.parametrize("stated", ["", "   vrrp 1 ipv4 version 2\n"], ids=["none", "2"])
    def test_a_group_of_ipv6_alone_is_3(self, stated: str) -> None:
        text = EOS_V6.replace("   vrrp 1 ipv6", stated + "   vrrp 1 ipv6")
        assert _versions(self.codec.parse(text)) == [3]

    def test_a_group_of_both_families_holds_the_version_of_its_ipv4_addresses(self) -> None:
        """A known limitation: the tree holds one version for a group,
        and the switch runs the group's IPv6 addresses in version 3 all
        the same."""
        assert _versions(self.codec.parse(EOS_BOTH)) == [2]
        both_v3 = EOS_BOTH.replace("   vrrp 1 ipv6", EOS_V3_LINE + "\n   vrrp 1 ipv6")
        assert _versions(self.codec.parse(both_v3)) == [3]

    def test_a_parser_that_gives_no_default_is_caught(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(eos_parse, "_vrrp_versions_settled", lambda interfaces: None)
        with pytest.raises(AssertionError):
            test_each_parser_applies_its_row("arista_eos")
        with pytest.raises(AssertionError):
            self.test_a_group_of_ipv6_alone_is_3("")


class TestEOSAsTarget:
    """A group of version 3 that has an IPv4 address is written ``vrrp
    <id> ipv4 version 3``; a group of version 2, of none, or of IPv6
    addresses alone has no line, and the parser reads back what EOS runs.
    A group EOS runs in version 3 is written without its key, under a
    comment line: VRRP version 3 has no authentication (RFC 5798), and
    EOS gives ``peer authentication`` to version 2 alone."""

    codec = get_codec("arista_eos")

    def test_a_group_of_3_is_written_with_the_line_and_read_back(self) -> None:
        out = self.codec.render(_eos_tree(_eos_group(1, vrrp_version=3)))
        assert _version_lines(out) == [EOS_V3_LINE]
        assert "review" not in out
        assert _versions(self.codec.parse(out)) == [3]

    def test_groups_of_2_and_of_none_have_no_line_and_read_back_2(self) -> None:
        out = self.codec.render(_eos_tree(_eos_group(1, vrrp_version=2), _eos_group(2)))
        assert _version_lines(out) == []
        assert _versions(self.codec.parse(out)) == [2, 2]

    def test_a_group_of_ipv6_alone_has_no_line_and_reads_back_3(self) -> None:
        out = self.codec.render(_eos_tree(
            _eos_group(1, virtual_ips=[], virtual_ipv6s=["2001:db8:1::1"], vrrp_version=3),
        ))
        assert "   vrrp 1 ipv6 2001:db8:1::1" in out.splitlines()
        assert _version_lines(out) == []
        assert _versions(self.codec.parse(out)) == [3]

    def test_version_3_goes_from_eos_to_eos(self) -> None:
        out = self.codec.render(self.codec.parse(EOS_V3))
        assert _version_lines(out) == [EOS_V3_LINE]
        assert _versions(self.codec.parse(out)) == [3]

    @pytest.mark.parametrize("source", sorted(STATES_3))
    def test_version_3_goes_from_each_source_that_states_one(self, source: str) -> None:
        job = run_plan(get_codec(source), self.codec, STATES_3[source])
        assert job.rendered is not None, job.error
        back = self.codec.parse(job.rendered)
        assert _versions(back) and set(_versions(back)) == {3}, job.rendered
        of_ipv4 = [g for i in back.interfaces for g in i.vrrp_groups if g.virtual_ips]
        assert of_ipv4, job.rendered
        assert len(_version_lines(job.rendered)) == len(of_ipv4), job.rendered

    def test_a_key_is_not_written_for_version_3(self) -> None:
        out = self.codec.render(_eos_tree(_eos_group(1, vrrp_version=3, authentication=EOS_KEY)))
        assert "fakeKey" not in out and "peer authentication" not in out
        said = [ln for ln in out.splitlines() if "review" in ln and "without its key" in ln]
        assert len(said) == 1 and "vrrp 1" in said[0] and "version 3" in said[0], out
        assert _version_lines(out) == [EOS_V3_LINE]

    def test_a_key_is_not_written_for_a_group_of_ipv6_alone(self) -> None:
        out = self.codec.render(_eos_tree(
            _eos_group(1, virtual_ips=[], virtual_ipv6s=["2001:db8:1::1"], authentication=EOS_KEY),
        ))
        assert "fakeKey" not in out
        assert [ln for ln in out.splitlines() if "review" in ln and "without its key" in ln], out

    def test_a_key_is_written_for_version_2(self) -> None:
        out = self.codec.render(_eos_tree(_eos_group(1, vrrp_version=2, authentication=EOS_KEY)))
        assert "   vrrp 1 peer authentication text fakeKey" in out.splitlines()
        assert "without its key" not in out

    def test_a_keyed_group_of_3_holds_the_job(self) -> None:
        job = run_plan(get_codec("mikrotik_routeros"), self.codec, ROS7_KEYED)
        assert job.rendered is not None, job.error
        assert "fakeKey1" not in job.rendered
        assert [w for w in job.warnings if "without its key" in w], job.warnings
        assert job.status == MigrationJobStatus.partial

    def test_a_renderer_that_writes_no_line_is_caught(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(eos_render, "_vrrp_version_line", lambda group: [])
        with pytest.raises(AssertionError):
            self.test_a_group_of_3_is_written_with_the_line_and_read_back()

    def test_a_renderer_that_writes_the_line_for_ipv6_alone_is_caught(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            eos_render, "_vrrp_version_line",
            lambda group: [f"   vrrp {group.group_id} ipv4 version 3"] if group.vrrp_version == 3 else [],
        )
        with pytest.raises(AssertionError):
            self.test_a_group_of_ipv6_alone_has_no_line_and_reads_back_3()

    def test_a_renderer_that_writes_the_key_is_caught(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(eos_render, "_runs_version_3", lambda group: False)
        with pytest.raises(AssertionError):
            self.test_a_key_is_not_written_for_version_3()
        with pytest.raises(AssertionError):
            self.test_a_key_is_not_written_for_a_group_of_ipv6_alone()


#: An EOS config of a group of IPv4 addresses, one of IPv6 addresses
#: alone and one of both, none stating a version: EOS runs the first in
#: version 2, the second in version 3, and the IPv4 addresses of the
#: third in version 2 and its IPv6 addresses in version 3.
EOS_FAMILIES = (
    "hostname eos1\n!\n"
    "interface Vlan10\n   ip address 10.0.10.1/24\n   vrrp 10 ipv4 10.0.10.254\n!\n"
    "interface Vlan20\n   ipv6 address 2001:db8:20::1/64\n   vrrp 20 ipv6 2001:db8:20::fe\n!\n"
    "interface Vlan30\n   ip address 10.0.30.1/24\n   ipv6 address 2001:db8:30::1/64\n"
    "   vrrp 30 ipv4 10.0.30.254\n   vrrp 30 ipv6 2001:db8:30::fe\n!\n"
    "end\n"
)

#: What each target that reads a group's version makes of EOS_FAMILIES,
#: typed from the outputs the change was measured on (up to 0.8.2 the
#: groups held no version): the job's status, each interface's groups'
#: versions as the target's parser reads the output back, lines the
#: output holds, and text it must not hold.
#:
#: * RouterOS writes ``version=2`` where it wrote none (RouterOS 7 runs
#:   version 3 where nothing is said), and leaves the group of both
#:   families out under the line that names it, since a group of version
#:   2 has no IPv6 address; up to 0.8.2 that group was written in
#:   version 3 and the job said ``completed``.
#: * Junos, OS10, IOS-XE and FortiOS count the groups' versions: a line
#:   says which group runs the other version.
#: * NX-OS no longer says the source states no version.
FROM_EOS: dict[str, tuple[MigrationJobStatus, dict[str, list[int | None]], tuple[str, ...], tuple[str, ...]]] = {
    "arista_eos": (
        MigrationJobStatus.completed,
        {"Vlan10": [2], "Vlan20": [3], "Vlan30": [2]},
        (),
        (" ipv4 version ",),
    ),
    "mikrotik_routeros": (
        MigrationJobStatus.partial,
        {"Vlan10": [2], "Vlan20": [3]},
        (
            "add interface=Vlan10 name=vrrp10 vrid=10 version=2",
            "add interface=Vlan20 name=vrrp20 vrid=20 version=3 v3-protocol=ipv6",
            "# review: VRRP group 30 of 'Vlan30' is not written: its source states VRRP version 2 and an "
            "IPv6 virtual address, and version 2 has no IPv6 address",
        ),
        ("vrid=30",),
    ),
    "juniper_junos": (
        MigrationJobStatus.partial,
        {"Vlan10": [None], "Vlan20": [None], "Vlan30": [None]},
        (
            "# review: the source states VRRP version 3 for group 20; the output does not state protocols "
            "vrrp version-3, as more groups here state 2 than 3, and Junos runs one version for every "
            "group -- a router of the group that runs version 3 does not peer with it",
        ),
        ("set protocols vrrp version-3",),
    ),
    "dell_os10": (
        MigrationJobStatus.partial,
        {"vlan10": [2], "vlan20": [2], "vlan30": [2]},
        (
            "vrrp version 2",
            "! review: the source states VRRP version 3 for the group, and the switch is written to "
            "version 2: OS10 has one VRRP version for the whole switch, written as the version most of "
            "the groups here state, so the other routers of this group have to run version 2 too",
        ),
        (),
    ),
    "cisco_iosxe_cli": (
        MigrationJobStatus.partial,
        {"Vlan10": [3], "Vlan30": [3]},
        (
            "fhrp version vrrp v3",
            "! review: every VRRP group here is version 3: the source states version 3 for a group, and "
            "IOS-XE has one version for the whole device, so the other routers of each IPv4 group have to "
            "run version 3 too; the source states version 2 for Vlan10 vrrp 10, Vlan30 vrrp 30",
        ),
        (),
    ),
    "cisco_nxos": (
        MigrationJobStatus.partial,
        {"Vlan10": [2], "Vlan20": [None], "Vlan30": [None]},
        (),
        ("the source states no VRRP version",),
    ),
    "fortigate_cli": (
        MigrationJobStatus.partial,
        {"Vlan10": [2], "Vlan20": [None], "Vlan30": [2]},
        (
            "# review: the group runs VRRP version 3, and FortiOS's config vrrp6 is written with no "
            "version: its other routers must run the version FortiOS runs",
        ),
        (),
    ),
}


class TestEOSAsSource:
    """A group from EOS holds the version EOS runs it in, so each target
    that writes a version writes that one, or says the group runs
    another.  Each target's output is pinned whole for the lines that
    moved, and each pin is shown to depend on the default."""

    codec = get_codec("arista_eos")

    def test_each_target_that_reads_a_version_is_named(self) -> None:
        assert set(FROM_EOS) <= set(list_public_codecs())

    @pytest.mark.parametrize("target", sorted(FROM_EOS))
    def test_what_each_target_makes_of_the_groups(self, target: str) -> None:
        status, versions, lines, absent = FROM_EOS[target]
        codec = get_codec(target)
        job = run_plan(self.codec, codec, EOS_FAMILIES)
        assert job.rendered is not None, job.error
        back = {i.name: [g.vrrp_version for g in i.vrrp_groups] for i in codec.parse(job.rendered).interfaces
                if i.vrrp_groups}
        assert back == versions, job.rendered
        written = {ln.strip() for ln in job.rendered.splitlines()}
        assert [ln for ln in lines if ln not in written] == [], job.rendered
        assert [text for text in absent if text in job.rendered] == [], job.rendered
        assert job.status == status, (job.status, job.warnings)

    @pytest.mark.parametrize("target", sorted(FROM_EOS))
    def test_a_parser_that_gives_no_default_fails_each_pin(
        self, target: str, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(eos_parse, "_vrrp_versions_settled", lambda interfaces: None)
        with pytest.raises(AssertionError):
            self.test_what_each_target_makes_of_the_groups(target)
