"""An IOS-XE VRRPv3 group's block is the group's, every line of it.

Under ``fhrp version vrrp v3`` a group is a block: ``vrrp <id>
address-family {ipv4|ipv6}``, the group's statements indented under it,
then ``exit-vrrp`` (Cisco's VRRPv3 configuration guides and its TAC
example: ``address <ip> primary``, ``priority``, ``timers advertise``
in milliseconds, ``track <object> decrement <n>``, ``vrrpv2``).  The
parser read the header and not the block: each group came out with no
address, and the block's ``description`` and ``shutdown`` were read as
the INTERFACE's -- its description replaced and the interface down on
every target -- in a job that said nothing of it.

Now every line of the block is the group's:

* the addresses (the primary first), priority, preemption, the
  group's description, an interval of whole seconds and the tracked
  objects, with their decrements, are read;
* a family under ``shutdown`` backs up none of its addresses: they are
  left out, and a left-out row says so (a group shut in every family
  it has is not in the tree at all);
* a preempt delay, an interval that is not whole seconds, a setting
  the two families of one group state differently, and any other
  statement are said in a row, by keyword, never by value;
* the group is version 3, the form's own (``vrrp_version``); one that
  states ``vrrpv2`` as well is held with no version, and a row says so
  (``test_a_vrrp_version_is_held.py``).

As a target the codec writes the same block where a group has an IPv6
virtual address: IOS-XE has IPv6 groups in version 3 alone, whose
primary address is link-local, and the version is the device's, so
every VRRP group of such an output is a block.  Up to 0.8.2 the
address was written ``vrrp <id> ipv6 <address>``, which no Cisco page
found has.

What each group holds, each row and each written block are typed by
hand.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalVRRPGroup,
)
from netcanon.migration.codecs.cisco_iosxe_cli import parse as iosxe_parse
from netcanon.migration.codecs.cisco_iosxe_cli import render as iosxe_render
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

IOSXE = "cisco_iosxe_cli"

TEXT = """\
hostname r1
!
fhrp version vrrp v3
!
track 1 interface GigabitEthernet1/0/2 line-protocol
!
interface GigabitEthernet1/0/1
 no switchport
 description uplink-a
 vrrp 10 address-family ipv4
  address 10.0.0.1 primary
  address 10.0.0.9 secondary
  priority 120
  preempt delay minimum 30
  description vrrp-group-ten
  timers advertise 3000
  track 1 decrement 20
 exit-vrrp
 vrrp 11 address-family ipv6
  address FE80::1 primary
  address 2001:DB8::1/64
  timers advertise 150
 exit-vrrp
 vrrp 12 address-family ipv4
  address 10.0.0.12 primary
  description shut-group
  shutdown
 exit-vrrp
 vrrp 13 address-family ipv4
  address 10.0.0.13 primary
  shutdown
 exit-vrrp
 vrrp 13 address-family ipv6
  address FE80::13 primary
 exit-vrrp
 vrrp 14 address-family ipv4
  address 10.0.0.14 primary
  priority 110
  "fakeKeyNotReal"
 exit-vrrp
 vrrp 14 address-family ipv6
  address FE80::14 primary
  priority 90
 exit-vrrp
 ip address 10.0.0.2 255.255.255.0
 ipv6 address 2001:DB8::2/64
!
interface GigabitEthernet1/0/2
 no switchport
 ip address 10.0.2.2 255.255.255.0
 vrrp 20 address-family ipv4
  address 10.0.2.1 primary
 description second
!
end
"""

#: What each group holds, beside the defaults.
GROUPS = {
    ("GigabitEthernet1/0/1", 10): {
        "group_id": 10,
        "virtual_ips": ["10.0.0.1", "10.0.0.9"],
        "priority": 120,
        "advertisement_interval": 3,
        "track_interfaces": ["GigabitEthernet1/0/2"],
        "track_decrements": {"GigabitEthernet1/0/2": 20},
        "description": "vrrp-group-ten",
        "vrrp_version": 3,
    },
    ("GigabitEthernet1/0/1", 11): {
        "group_id": 11,
        "virtual_ipv6s": ["FE80::1", "2001:DB8::1"],
        "vrrp_version": 3,
    },
    ("GigabitEthernet1/0/1", 13): {
        "group_id": 13,
        "virtual_ipv6s": ["FE80::13"],
        "vrrp_version": 3,
    },
    ("GigabitEthernet1/0/1", 14): {
        "group_id": 14,
        "virtual_ips": ["10.0.0.14"],
        "virtual_ipv6s": ["FE80::14"],
        "priority": 110,
        "vrrp_version": 3,
    },
    ("GigabitEthernet1/0/2", 20): {
        "group_id": 20,
        "virtual_ips": ["10.0.2.1"],
        "vrrp_version": 3,
    },
}

#: The rows of the blocks, in the order the parser gives them.
ROWS = [
    "vrrp address-family preempt delay: GigabitEthernet1/0/1 vrrp 10 -- "
    "the delay is not translated; the group preempts at once",
    "vrrp address-family address prefix: GigabitEthernet1/0/1 vrrp 11 -- "
    "the prefix length of a virtual IPv6 address is not translated; the "
    "address is",
    "vrrp address-family timers advertise: GigabitEthernet1/0/1 vrrp 11 -- "
    "an interval that is not whole seconds is not translated; the group is "
    "translated with the default of 1 second",
    "vrrp address-family a statement: GigabitEthernet1/0/1 vrrp 14 -- "
    "not translated",
    "vrrp address-family priority: GigabitEthernet1/0/1 vrrp 14 -- the ipv4 "
    "and ipv6 families of the group state it differently; the tree holds "
    "one group, with the first",
    "disabled: interface GigabitEthernet1/0/1 vrrp 12 address-family ipv4 "
    "(a VRRP instance the source holds disabled, so it backs up no address; "
    "not translated)",
    "disabled: interface GigabitEthernet1/0/1 vrrp 13 address-family ipv4 "
    "(a VRRP instance the source holds disabled, so it backs up no address; "
    "not translated)",
]

#: The blocks IOS-XE is written for the groups of the first interface:
#: the priority of group 14 is the ipv4 family's, as the tree holds it,
#: and what a row says is not translated is not in them.
WRITTEN = """\
 vrrp 10 address-family ipv4
  address 10.0.0.1 primary
  address 10.0.0.9 secondary
  priority 120
  description vrrp-group-ten
  timers advertise 3000
  track 1 decrement 20
 exit-vrrp
 vrrp 11 address-family ipv6
  address FE80::1 primary
  address 2001:DB8::1/64
 exit-vrrp
 vrrp 13 address-family ipv6
  address FE80::13 primary
 exit-vrrp
 vrrp 14 address-family ipv4
  address 10.0.0.14 primary
  priority 110
 exit-vrrp
 vrrp 14 address-family ipv6
  address FE80::14 primary
  priority 110
 exit-vrrp
"""

#: The addresses of the families under ``shutdown``.
SHUT_ADDRESSES = ["10.0.0.12", "10.0.0.13"]

#: The targets that write no VRRP group (their matrices say so).
WRITES_NO_VRRP = {"aruba_aoscx", "cisco_iosxr", "vyos"}

#: The targets that write no group on a routed port and say so in a
#: comment line of the output: AOS-S puts VRRP in a VLAN, and the
#: OPNsense renderer writes CARP only.
SAYS_IT_IS_NOT_WRITTEN = {"aruba_aoss", "opnsense"}


def _vrrp_rows(rows: list[str]) -> list[str]:
    return [r for r in rows if "vrrp" in r]


def _groups(text: str) -> dict[tuple[str, int], dict]:
    tree = get_codec(IOSXE).parse(text)
    return {
        (iface.name, group.group_id): group.model_dump(exclude_defaults=True)
        for iface in tree.interfaces for group in iface.vrrp_groups
    }


def _interfaces(text: str) -> dict[str, tuple[str, bool]]:
    tree = get_codec(IOSXE).parse(text)
    return {iface.name: (iface.description, iface.enabled) for iface in tree.interfaces}


class TestTheParser:
    def test_each_group_holds_what_its_block_states(self) -> None:
        assert _groups(TEXT) == GROUPS

    def test_no_line_of_a_block_is_the_interfaces(self) -> None:
        assert _interfaces(TEXT) == {
            "GigabitEthernet1/0/1": ("uplink-a", True),
            "GigabitEthernet1/0/2": ("second", True),
        }

    def test_what_is_not_held_is_said(self) -> None:
        rows = get_codec(IOSXE).parse(TEXT).dropped_tier3_sections
        assert _vrrp_rows(rows) == ROWS

    def test_a_shut_family_is_a_left_out_row(self) -> None:
        rows = _vrrp_rows(get_codec(IOSXE).parse(TEXT).dropped_tier3_sections)
        assert [r for r in rows if is_left_out_row(r)] == [
            r for r in ROWS if r.startswith("disabled: ")
        ]

    def test_no_row_shows_a_value(self) -> None:
        for row in _vrrp_rows(get_codec(IOSXE).parse(TEXT).dropped_tier3_sections):
            assert "fakeKeyNotReal" not in row
            assert not re.search(r"\b\d+\.\d+\.\d+\.\d+\b", row)
            assert "shut-group" not in row

    def test_a_block_of_lines_read_says_nothing(self) -> None:
        text = (
            "interface Vlan10\n"
            " ip address 192.0.2.2 255.255.255.0\n"
            " vrrp 1 address-family ipv4\n"
            "  address 192.0.2.1 primary\n"
            "  priority 120\n"
            "  no preempt\n"
            "  timers advertise 2000\n"
            "  ! a comment\n"
            " exit\n"
            " description after-the-block\n"
            "!\n"
        )
        assert _vrrp_rows(get_codec(IOSXE).parse(text).dropped_tier3_sections) == []
        assert _groups(text) == {("Vlan10", 1): {
            "group_id": 1,
            "virtual_ips": ["192.0.2.1"],
            "priority": 120,
            "preempt": False,
            "advertisement_interval": 2,
            "vrrp_version": 3,
        }}
        assert _interfaces(text) == {"Vlan10": ("after-the-block", True)}

    def test_a_block_that_is_opened_again_keeps_what_it_held(self) -> None:
        text = (
            "interface Vlan10\n"
            " ip address 192.0.2.2 255.255.255.0\n"
            " vrrp 1 address-family ipv4\n"
            "  address 192.0.2.1 primary\n"
            " exit-vrrp\n"
            " vrrp 1 address-family ipv4\n"
            "  address 192.0.2.3 secondary\n"
            "  shutdown\n"
            " exit-vrrp\n"
            " vrrp 1 address-family ipv6\n"
            "  address FE80::1 primary\n"
            " exit-vrrp\n"
            "!\n"
        )
        assert _groups(text) == {("Vlan10", 1): {
            "group_id": 1, "virtual_ipv6s": ["FE80::1"], "vrrp_version": 3,
        }}


class TestThroughThePipeline:
    @pytest.mark.parametrize("target", list_public_codecs())
    def test_the_job_says_it_and_keeps_the_interface(self, target: str) -> None:
        job = run_plan_with_checked_names(
            get_codec(IOSXE), get_codec(target), TEXT, port_rename_map={},
        )
        for row in ROWS:
            assert row in job.dropped_tier3_sections, (target, row)
        for address in SHUT_ADDRESSES:
            assert not re.search(
                rf"(?<![\d.]){re.escape(address)}(?![\d.])", job.rendered,
            ), (target, address)
        live = re.search(r"(?<![\d.])10\.0\.0\.1(?![\d.])", job.rendered) is not None
        assert live is (target not in WRITES_NO_VRRP | SAYS_IT_IS_NOT_WRITTEN), target
        if target in SAYS_IT_IS_NOT_WRITTEN:
            assert any("VRRP group 10 is not written" in w for w in job.warnings), target
        back = get_codec(target).parse(job.rendered)
        holder = [
            iface for iface in back.interfaces
            if any(a.ip == "10.0.0.2" for a in iface.ipv4_addresses)
        ]
        assert len(holder) == 1, target
        assert holder[0].enabled, target
        assert holder[0].description != "vrrp-group-ten", target

    def test_the_output_of_ios_xe_holds_the_same_groups(self) -> None:
        job = run_plan_with_checked_names(
            get_codec(IOSXE), get_codec(IOSXE), TEXT, port_rename_map={},
        )
        assert _groups(job.rendered) == GROUPS
        assert _interfaces(job.rendered) == _interfaces(TEXT)


def _vrrp_lines(rendered: str) -> list[str]:
    """The lines of *rendered* that are of VRRP: a ``vrrp`` line of an
    interface, a block's lines and its end, and what is said of them."""
    return [
        line for line in rendered.splitlines()
        if re.match(r"  \S| exit-vrrp| (no )?vrrp |fhrp | ! (review: )?vrrp ", line)
    ]


def _rendered(*groups: CanonicalVRRPGroup, source_vendor: str = "") -> str:
    """The IOS-XE output for *groups* on one interface that has an
    address of both families."""
    return get_codec(IOSXE).render(CanonicalIntent(
        source_vendor=source_vendor,
        interfaces=[CanonicalInterface(
            name="GigabitEthernet1/0/1",
            ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.2", prefix_length=24)],
            ipv6_addresses=[CanonicalIPv6Address(ip="2001:db8::2", prefix_length=64)],
            vrrp_groups=list(groups),
        )],
    ))


class TestTheRenderer:
    def test_every_group_is_a_block_of_version_3(self) -> None:
        job = run_plan_with_checked_names(
            get_codec(IOSXE), get_codec(IOSXE), TEXT, port_rename_map={},
        )
        lines = job.rendered.splitlines()
        assert lines.count("fhrp version vrrp v3") == 1
        assert lines.index("fhrp version vrrp v3") < lines.index(
            "interface GigabitEthernet1/0/1",
        )
        assert WRITTEN in job.rendered
        # No line of the other form, on either interface.
        assert not re.search(r"^ (no )?vrrp \d+ (?!address-family )", job.rendered, re.MULTILINE)
        assert " vrrp 20 address-family ipv4\n  address 10.0.2.1 primary\n exit-vrrp\n" in job.rendered

    def test_groups_of_ipv4_alone_keep_the_form_of_a_line_a_statement(self) -> None:
        rendered = _rendered(CanonicalVRRPGroup(
            group_id=7, virtual_ips=["192.0.2.1"], priority=110,
        ))
        assert _vrrp_lines(rendered) == [
            " vrrp 7 ip 192.0.2.1", " vrrp 7 priority 110", " vrrp 7 preempt",
        ]

    def test_a_group_with_no_link_local_address_is_said_and_not_written(self) -> None:
        """Cisco: such a group needs one to operate.  Nothing else asks
        for version 3, so the IPv4 group keeps its form."""
        rendered = _rendered(
            CanonicalVRRPGroup(group_id=7, virtual_ips=["192.0.2.1"], virtual_ipv6s=["2001:db8::1"]),
            CanonicalVRRPGroup(group_id=8, virtual_ipv6s=["2001:db8::8"], priority=120),
        )
        why = (
            "is not written: an IPv6 group of IOS-XE needs a link-local virtual "
            "address, and the source states none"
        )
        assert _vrrp_lines(rendered) == [
            f" ! review: vrrp 7: the IPv6 virtual address 2001:db8::1 {why}",
            " vrrp 7 ip 192.0.2.1", " vrrp 7 preempt",
            f" ! review: vrrp 8: the IPv6 virtual address 2001:db8::8 {why}",
        ]

    def test_what_version_3_cannot_state_is_said(self) -> None:
        rendered = _rendered(
            CanonicalVRRPGroup(
                group_id=9,
                virtual_ipv6s=["2001:db8::9", "fe80::9", "fe80::a", "2001:db8:1::9"],
                preempt=False, advertisement_interval=41, authentication="md5:zzFakeKey",
            ),
            CanonicalVRRPGroup(group_id=10, priority=120),
        )
        assert "zzFakeKey" not in rendered
        assert _vrrp_lines(rendered) == [
            "fhrp version vrrp v3",
            " ! review: vrrp 9: the IPv6 virtual address fe80::a is not written: a "
            "group has one link-local virtual address",
            " ! review: vrrp 9: the IPv6 virtual address 2001:db8:1::9 is not "
            "written: IOS-XE takes it with a prefix length, and no IPv6 address of "
            "the interface is in its subnet",
            " ! review: vrrp 9: an interval of 41 seconds is past the 40 version 3 "
            "of VRRP can state; not written, so the group advertises every second",
            " ! vrrp 9 authentication -- review: version 3 of VRRP has no "
            "authentication, so the group is written with none",
            " vrrp 9 address-family ipv6",
            "  address fe80::9 primary",
            "  address 2001:db8::9/64",
            "  no preempt",
            " exit-vrrp",
            " ! review: vrrp 10 has no virtual address, so it is not written",
        ]

    @pytest.mark.parametrize(("source", "said"), [
        ("cisco_iosxe", False), ("juniper_junos", True), ("", True),
    ])
    def test_the_other_routers_of_an_ipv4_group_are_named(self, source: str, said: bool) -> None:
        """An IPv4 group of another platform may run version 2, and the
        two versions do not speak to each other."""
        six = CanonicalVRRPGroup(group_id=9, virtual_ipv6s=["fe80::9"])
        line = "! review: every VRRP group here is version 3"
        assert line not in _rendered(six, source_vendor=source)
        four = CanonicalVRRPGroup(group_id=7, virtual_ips=["192.0.2.1"])
        assert (line in _rendered(six, four, source_vendor=source)) is said

    def test_an_hsrp_group_asks_for_no_version_of_vrrp(self) -> None:
        rendered = _rendered(CanonicalVRRPGroup(
            group_id=9, mode="hsrp", virtual_ipv6s=["fe80::9"],
        ))
        assert "fhrp" not in rendered
        assert " standby 9 ipv6 fe80::9\n" in rendered

    def test_a_job_that_leaves_an_address_out_is_partial(self) -> None:
        text = (
            "set interfaces ge-0/0/0 unit 0 family inet6 address 2001:db8::2/64 "
            "vrrp-inet6-group 7 virtual-inet6-address 2001:db8::1\n"
        )
        job = run_plan_with_checked_names(
            get_codec("juniper_junos"), get_codec(IOSXE), text, port_rename_map={},
        )
        assert job.status is MigrationJobStatus.partial
        assert any("needs a link-local virtual address" in w for w in job.warnings)
        with_one = text + text.replace("inet6-address 2001:db8::1", "link-local-address fe80::7")
        job = run_plan_with_checked_names(
            get_codec("juniper_junos"), get_codec(IOSXE), with_one, port_rename_map={},
        )
        assert (
            " vrrp 7 address-family ipv6\n  address fe80::7 primary\n"
            "  address 2001:db8::1/64\n exit-vrrp\n"
        ) in job.rendered


class TestTheChecksCanFail:
    def test_a_renderer_that_writes_the_other_form(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(iosxe_render, "_needs_vrrp_version_3", lambda tree: False)
        with pytest.raises((AssertionError, ValueError)):
            TestTheRenderer().test_every_group_is_a_block_of_version_3()
        with pytest.raises(AssertionError):
            TestThroughThePipeline().test_the_output_of_ios_xe_holds_the_same_groups()

    def test_a_parser_that_reads_no_block(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(iosxe_parse, "_vrrp_af_body", lambda line, current: False)
        with pytest.raises(AssertionError):
            TestTheParser().test_each_group_holds_what_its_block_states()
        with pytest.raises(AssertionError):
            TestTheParser().test_no_line_of_a_block_is_the_interfaces()
        with pytest.raises(AssertionError):
            TestThroughThePipeline().test_the_job_says_it_and_keeps_the_interface(
                "arista_eos",
            )

    def test_a_parser_that_keeps_a_shut_family(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(iosxe_parse, "_shut_families_left_out", lambda scratch: None)
        with pytest.raises(AssertionError):
            TestTheParser().test_each_group_holds_what_its_block_states()
        with pytest.raises(AssertionError):
            TestThroughThePipeline().test_the_job_says_it_and_keeps_the_interface(
                "juniper_junos",
            )

    def test_a_parser_that_says_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(iosxe_parse._VrrpBlocks, "rows", lambda self: [])
        with pytest.raises(AssertionError):
            TestTheParser().test_what_is_not_held_is_said()
