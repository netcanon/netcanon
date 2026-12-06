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
  objects are read;
* a family under ``shutdown`` backs up none of its addresses: they are
  left out, and a left-out row says so (a group shut in every family
  it has is not in the tree at all);
* a preempt delay, an interval that is not whole seconds, a setting
  the two families of one group state differently, and any other
  statement are said in a row, by keyword, never by value.

What each group holds and each row are typed by hand.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.codecs.cisco_iosxe_cli import parse as iosxe_parse
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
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
        "description": "vrrp-group-ten",
    },
    ("GigabitEthernet1/0/1", 11): {
        "group_id": 11,
        "virtual_ipv6s": ["FE80::1", "2001:DB8::1"],
    },
    ("GigabitEthernet1/0/1", 13): {
        "group_id": 13,
        "virtual_ipv6s": ["FE80::13"],
    },
    ("GigabitEthernet1/0/1", 14): {
        "group_id": 14,
        "virtual_ips": ["10.0.0.14"],
        "virtual_ipv6s": ["FE80::14"],
        "priority": 110,
    },
    ("GigabitEthernet1/0/2", 20): {
        "group_id": 20,
        "virtual_ips": ["10.0.2.1"],
    },
}

#: The rows of the blocks, in the order the parser gives them.
ROWS = [
    "interface vrrp track ... decrement: 1 group(s) (GigabitEthernet1/0/1 "
    "vrrp 10) track by a decrement the tree does not hold: what is tracked "
    "is translated, the decrement is not",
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
            "  vrrpv2\n"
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
            "group_id": 1, "virtual_ipv6s": ["FE80::1"],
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


class TestTheChecksCanFail:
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
