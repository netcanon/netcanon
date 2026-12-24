"""NX-OS writes a VRRP group's IPv6 virtual addresses in a ``vrrpv3``
group of IPv6 addresses where the switch is written to version 3, and
reads the group back.

What the form takes is Cisco's, typed here by hand rather than taken
from the renderer:

* ``vrrpv3 <1-255> address-family ipv6`` under the interface, beside
  the group's ``address-family ipv4`` block where it has IPv4 addresses
  too (Nexus 9000 NX-OS Unicast Routing Configuration Guide, Release
  10.6(x), "Configure VRRPv3");
* "For VRRPv3 IPv6 configurations, link local is the primary address"
  (Cisco's NX-API REST SDK guide, Release 10.6(x), "Configuring
  VRRPv3"), so a group none of whose IPv6 addresses is link-local is
  not written in this form, and no link-local address is made up;
* the command reference (Releases 10.2(x) and 10.5(x), "A Commands")
  gives two address statements in the mode, ``address <ipv6_addr>
  primary`` and ``address <ipv6_addr>``; the guide gives ``address
  ip-address [ primary | secondary ]`` for either family, and the
  NX-API guide's example writes each global address with no word after
  it.  The renderer writes the link-local address ``primary`` first and
  every other one bare, in the group's order: the one form every source
  takes.  The parser reads all three;
* version 2 takes no IPv6 address, and "When VRRPv3 is in use, VRRPv2
  is unavailable" (the guide): where the switch is written to version 2
  (the version most of its groups state, 2 where none states one), a
  group with an IPv6 address is written as HSRP, and a review line says
  why.

No printed running-config of such a group was seen.
"""

from __future__ import annotations

import re
from typing import Any

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.codecs.cisco_nxos import render as nxos_render
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.codecs.cisco_nxos.test_a_vrrp_group_stays_vrrp import (
    _block,
    _group,
    _opened,
    _reviews,
    _run,
    _tree,
)

pytestmark = pytest.mark.unit

NXOS = get_codec("cisco_nxos")
COMPLETED = MigrationJobStatus.completed
PARTIAL = MigrationJobStatus.partial

#: The header of a version 3 group of either family, as Cisco gives it.
_V3_HEADER = re.compile(r"  vrrpv3 (\d+) address-family (ipv4|ipv6)")

#: What the review line of a group with no link-local address cites.
_NO_LINK_LOCAL = "link local is the primary address"


def _opened_v3(block: list[str]) -> list[tuple[str, str]]:
    """``(group number, family)`` for each ``vrrpv3`` block *block*
    opens."""
    return [(m.group(1), m.group(2)) for line in block if (m := _V3_HEADER.fullmatch(line))]


def _family(block: list[str], gid: int, family: str) -> list[str]:
    """The lines of the ``vrrpv3 <gid> address-family <family>`` block
    in *block*, its header first."""
    start = block.index(f"  vrrpv3 {gid} address-family {family}")
    lines = [block[start]]
    for line in block[start + 1:]:
        if not line.startswith("    "):
            break
        lines.append(line)
    return lines


def _features(job: Any) -> set[str]:
    return {line for line in job.rendered.splitlines() if line.startswith(("feature vrrp", "feature hsrp"))}


def _read_back(rendered: str) -> list[tuple[Any, ...]]:
    return [
        (g.group_id, g.mode, g.vrrp_version, g.priority, g.preempt, g.advertisement_interval,
         g.virtual_ips, g.virtual_ipv6s)
        for iface in NXOS.parse(rendered).interfaces
        for g in iface.vrrp_groups
    ]


def _rows(text: str) -> list[str]:
    return [str(r) for r in NXOS.parse(text).dropped_tier3_sections]


class TestTheForm:
    def test_the_link_local_address_is_primary_and_the_rest_bare_in_the_groups_order(self) -> None:
        job = _run(_tree([_group(
            version=3, virtual_ips=[], virtual_ipv6s=["2001:db8::1", "fe80::1", "2001:db8::2"],
        )]))
        assert job.status is COMPLETED, job.warnings
        assert _features(job) == {"feature vrrpv3"}
        block = _block(job.rendered, "Ethernet1/1")
        assert _opened_v3(block) == [("5", "ipv6")] and _opened(block, "hsrp") == []
        assert _family(block, 5, "ipv6") == [
            "  vrrpv3 5 address-family ipv6",
            "    address fe80::1 primary",
            "    address 2001:db8::1",
            "    address 2001:db8::2",
            "    preempt",
            "    no shutdown",
        ]
        # Read back the primary address first, then the others in order.
        assert _read_back(job.rendered) == [
            (5, "vrrp", 3, 100, True, 1, [], ["fe80::1", "2001:db8::1", "2001:db8::2"]),
        ]

    def test_a_group_of_both_families_states_its_settings_in_each(self) -> None:
        job = _run(_tree([_group(
            version=3, priority=120, preempt=False, advertisement_interval=3,
            virtual_ips=["198.51.100.1"], virtual_ipv6s=["fe80::5", "2001:db8::5"],
        )]))
        assert job.status is COMPLETED, job.warnings
        block = _block(job.rendered, "Ethernet1/1")
        assert _opened_v3(block) == [("5", "ipv4"), ("5", "ipv6")]
        assert block[block.index("  vrrpv3 5 address-family ipv4"):] == [
            "  vrrpv3 5 address-family ipv4",
            "    address 198.51.100.1 primary",
            "    priority 120",
            "    no preempt",
            "    timers advertise 3000",
            "    no shutdown",
            "  vrrpv3 5 address-family ipv6",
            "    address fe80::5 primary",
            "    address 2001:db8::5",
            "    priority 120",
            "    no preempt",
            "    timers advertise 3000",
            "    no shutdown",
        ]
        assert _read_back(job.rendered) == [
            (5, "vrrp", 3, 120, False, 3, ["198.51.100.1"], ["fe80::5", "2001:db8::5"]),
        ]
        assert not [r for r in _rows(job.rendered) if r.startswith("vrrpv3")]

    @pytest.mark.parametrize(("fields", "said", "unwritten"), [
        ({"priority": 255}, "priority 255 is not written", r"    priority \d+"),
        ({"advertisement_interval": 41}, "advertisement interval of 41 seconds", r"    timers advertise \d+"),
        ({"authentication": "md5:s3cretkey"}, "key is not written", r"    authentication .*"),
    ])
    def test_what_the_form_does_not_take_is_said_once(
        self, fields: dict[str, Any], said: str, unwritten: str,
    ) -> None:
        job = _run(_tree([_group(
            version=3, virtual_ips=["198.51.100.1"], virtual_ipv6s=["fe80::5"], **fields,
        )]))
        block = _block(job.rendered, "Ethernet1/1")
        assert _opened_v3(block) == [("5", "ipv4"), ("5", "ipv6")]
        assert not any(re.fullmatch(unwritten, line) for line in block), block
        reviews = _reviews(job)
        assert len(reviews) == 1 and said in reviews[0], reviews
        assert "s3cretkey" not in job.rendered
        assert job.status is PARTIAL


class TestWhereTheFormDoesNotHoldIt:
    def test_a_group_with_no_link_local_address_is_hsrp_and_said(self) -> None:
        job = _run(_tree(
            [_group(5, version=3, virtual_ips=[], virtual_ipv6s=["2001:db8::1"])],
            [_group(9, n=2, version=3)],
        ))
        assert _features(job) == {"feature vrrpv3", "feature hsrp"}
        first, second = _block(job.rendered, "Ethernet1/1"), _block(job.rendered, "Ethernet1/2")
        assert (_opened(first, "hsrp"), _opened_v3(first)) == (["5"], [])
        assert _opened_v3(second) == [("9", "ipv4")]
        reviews = _reviews(job)
        assert [r.split(" -- ")[0] for r in reviews] == [
            "Review: interface Ethernet1/1, hsrp 5", "Review: interface Ethernet1/1, hsrp 5",
        ], reviews
        assert _NO_LINK_LOCAL in reviews[0] and "hsrp ipv6 group" in reviews[1]
        assert "2001:db8::1" not in job.rendered
        assert job.status is PARTIAL

    def test_a_group_on_a_switch_of_version_2_is_hsrp_and_said(self) -> None:
        job = _run(_tree(
            [_group(5, version=2), _group(6, version=2, virtual_ips=["198.51.100.3"])],
            [_group(9, n=2, version=3, virtual_ips=[], virtual_ipv6s=["fe80::9"])],
        ))
        assert _features(job) == {"feature vrrp", "feature hsrp"}
        second = _block(job.rendered, "Ethernet1/2")
        assert (_opened(second, "hsrp"), _opened_v3(second), _opened(second, "vrrp")) == (["9"], [], [])
        reviews = [r for r in _reviews(job) if r.startswith("Review: interface Ethernet1/2,")]
        assert len(reviews) == 2, reviews
        assert "takes no IPv6 virtual address, and the switch is written to version 2" in reviews[0]
        assert "fe80::9" not in job.rendered
        assert job.status is PARTIAL

    def test_a_group_that_states_no_version_is_on_a_switch_of_version_2(self) -> None:
        """A group that states no version does not decide the switch's
        version, as for an IPv4 group: alone, the switch is version 2,
        and the group is HSRP."""
        job = _run(_tree([_group(version=None, virtual_ips=[], virtual_ipv6s=["fe80::5"])]))
        block = _block(job.rendered, "Ethernet1/1")
        assert (_opened(block, "hsrp"), _opened_v3(block)) == (["5"], [])
        assert "switch is written to version 2" in _reviews(job)[0]
        assert job.status is PARTIAL


#: An NX-OS interface with a group of both families, its IPv6 addresses
#: in each form the parser reads; addresses from the documentation
#: ranges.
_TEXT = """hostname r1
feature vrrpv3
interface Ethernet1/1
  no switchport
  ip address 192.0.2.2/24
  ipv6 address 2001:db8::2/64
  vrrpv3 7 address-family ipv4
    address 192.0.2.1 primary
    priority 120
  vrrpv3 7 address-family ipv6
    address 2001:db8::7
    address fe80::7 primary
    address 2001:db8::8 secondary
    priority 120
"""


def _one_family(*statements: str, v4: tuple[str, ...] | None = None) -> str:
    """An interface whose group 7 has an IPv6 family of *statements*,
    and an IPv4 family of *v4* where it is given."""
    text = (
        "hostname r1\nfeature vrrpv3\ninterface Ethernet1/1\n  no switchport\n"
        "  ip address 192.0.2.2/24\n"
    )
    if v4 is not None:
        text += "  vrrpv3 7 address-family ipv4\n" + "".join(f"    {s}\n" for s in v4)
    return text + "  vrrpv3 7 address-family ipv6\n" + "".join(f"    {s}\n" for s in statements)


def _groups(text: str) -> list[tuple[Any, ...]]:
    return [
        (g.group_id, g.vrrp_version, g.priority, g.virtual_ips, g.virtual_ipv6s)
        for iface in NXOS.parse(text).interfaces for g in iface.vrrp_groups
    ]


class TestTheParser:
    @pytest.mark.parametrize(("statement", "address"), [
        ("address fe80::7 primary", "fe80::7"),
        ("address 2001:db8::7", "2001:db8::7"),
        ("address 2001:db8::7 secondary", "2001:db8::7"),
    ])
    def test_each_address_form_is_the_groups_address(self, statement: str, address: str) -> None:
        text = _one_family(statement)
        assert _groups(text) == [(7, 3, 100, [], [address])]
        assert not [r for r in _rows(text) if r.startswith("vrrpv3")]

    def test_the_primary_address_is_first_and_the_others_in_their_order(self) -> None:
        assert _groups(_TEXT) == [
            (7, 3, 120, ["192.0.2.1"], ["fe80::7", "2001:db8::7", "2001:db8::8"]),
        ]
        assert not [r for r in _rows(_TEXT) if r.startswith("vrrpv3")]

    @pytest.mark.parametrize("statement", [
        "address 192.0.2.9",
        "address fe80::7%Vlan10 primary",
        "address 2001:db8::7/64",
        "address 2001:db8::7 tertiary",
    ])
    def test_an_address_the_mode_does_not_take_is_said_with_no_value(self, statement: str) -> None:
        text = _one_family("address fe80::7 primary", statement)
        assert _groups(text) == [(7, 3, 100, [], ["fe80::7"])]
        rows = [r for r in _rows(text) if r.startswith("vrrpv3")]
        assert [r.split(":")[0] for r in rows] == ["vrrpv3 address"], rows
        assert not any(value in r for r in rows for value in ("192.0.2.9", "2001:db8::7", "Vlan10"))

    def test_an_ipv6_address_in_the_ipv4_family_is_said(self) -> None:
        text = _one_family("address fe80::7 primary", v4=("address 2001:db8::9",))
        assert [r.split(":")[0] for r in _rows(text) if r.startswith("vrrpv3")] == ["vrrpv3 address"]

    def test_settings_the_two_families_state_differently_are_said_and_the_ipv4_familys_read(self) -> None:
        text = _one_family(
            "address fe80::7 primary", "priority 110", "no preempt",
            v4=("address 192.0.2.1 primary", "priority 120"),
        )
        assert _groups(text) == [(7, 3, 120, ["192.0.2.1"], ["fe80::7"])]
        (group,) = NXOS.parse(text).interfaces[0].vrrp_groups
        assert group.preempt is True
        rows = [r for r in _rows(text) if r.startswith("vrrpv3")]
        assert [r.split(":")[0] for r in rows] == ["vrrpv3 ipv6 settings"], rows
        assert not any("110" in r for r in rows)

    def test_a_shut_ipv6_family_is_left_out_and_said(self) -> None:
        text = _one_family("address fe80::7 primary", "shutdown", v4=("address 192.0.2.1 primary",))
        assert _groups(text) == [(7, 3, 100, ["192.0.2.1"], [])]
        left_out = [r for r in _rows(text) if is_left_out_row(r)]
        assert len(left_out) == 1 and "vrrpv3 7 address-family ipv6" in left_out[0], left_out
        assert not any("fe80::7" in r for r in _rows(text))

    def test_a_shut_ipv4_family_leaves_the_ipv6_family_and_its_settings(self) -> None:
        text = _one_family(
            "address fe80::7 primary", "priority 110",
            v4=("address 192.0.2.1 primary", "priority 120", "shutdown"),
        )
        assert _groups(text) == [(7, 3, 110, [], ["fe80::7"])]
        left_out = [r for r in _rows(text) if is_left_out_row(r)]
        assert len(left_out) == 1 and "vrrpv3 7 address-family ipv4" in left_out[0], left_out
        assert not [r for r in _rows(text) if r.startswith("vrrpv3 ipv6 settings")]

    def test_a_group_number_of_version_2_takes_no_ipv6_family(self) -> None:
        text = (
            "hostname r1\nfeature vrrp\ninterface Ethernet1/1\n  no switchport\n"
            "  ip address 192.0.2.2/24\n  vrrp 7\n    address 192.0.2.1\n    no shutdown\n"
            "  vrrpv3 7 address-family ipv6\n    address fe80::7 primary\n"
        )
        assert _groups(text) == [(7, 2, 100, ["192.0.2.1"], [])]
        assert any(r.startswith("vrrpv3 a group number of both versions:") for r in _rows(text))


class TestFromOneConfigToAnother:
    def test_nxos_to_nxos_writes_the_group_back(self) -> None:
        job = run_plan_with_checked_names(NXOS, NXOS, _TEXT, port_rename_map={})
        assert job.status is COMPLETED, job.warnings
        block = _block(job.rendered, "Ethernet1/1")
        assert _family(block, 7, "ipv6") == [
            "  vrrpv3 7 address-family ipv6",
            "    address fe80::7 primary",
            "    address 2001:db8::7",
            "    address 2001:db8::8",
            "    priority 120",
            "    preempt",
            "    no shutdown",
        ]
        assert _groups(job.rendered) == _groups(_TEXT)

    def test_an_iosxe_group_of_version_3_is_written_in_the_form(self) -> None:
        """IOS-XE's VRRPv3 block states version 3, and keeps each
        address's letters as they are written."""
        text = (
            "hostname r1\n!\nfhrp version vrrp v3\n!\ninterface GigabitEthernet1/0/1\n"
            " no switchport\n ip address 10.0.0.2 255.255.255.0\n ipv6 address 2001:DB8::2/64\n"
            " vrrp 11 address-family ipv6\n  address FE80::1 primary\n  address 2001:DB8::1\n"
            " exit-vrrp\n!\nend\n"
        )
        job = run_plan_with_checked_names(
            get_codec("cisco_iosxe_cli"), NXOS, text, port_rename_map={"GigabitEthernet1/0/1": "Ethernet1/1"},
        )
        block = _block(job.rendered, "Ethernet1/1")
        assert _opened(block, "hsrp") == []
        assert _family(block, 11, "ipv6")[:3] == [
            "  vrrpv3 11 address-family ipv6",
            "    address FE80::1 primary",
            "    address 2001:DB8::1",
        ]
        assert [g[4] for g in _groups(job.rendered)] == [["FE80::1", "2001:DB8::1"]]
        assert not [r for r in _reviews(job) if "vrrpv3 11" in r or "hsrp 11" in r]

    def test_an_aoscx_group_states_no_version_and_is_hsrp(self) -> None:
        """AOS-CX states no VRRP version on a group: the switch is
        version 2, and the group is HSRP, said."""
        text = "\n".join([
            "!Version ArubaOS-CX FL.10.13.1000", "hostname sw1", "router vrrp enable", "vlan 102",
            "interface vlan102", "    ip address 10.2.0.2/16", "    ipv6 address 2001:db8:2::2/64",
            "    vrrp 12 address-family ipv6", "        address 2001:db8:2::1",
            "        address fe80::1 primary", "        no shutdown", "        exit", "",
        ])
        job = run_plan_with_checked_names(get_codec("aruba_aoscx"), NXOS, text, port_rename_map={})
        block = _block(job.rendered, "Vlan102")
        assert (_opened(block, "hsrp"), _opened_v3(block)) == (["12"], [])
        assert any("switch is written to version 2" in r for r in _reviews(job))


class TestTheCheckCanFail:
    """Each check, handed what it is for: a renderer that takes every
    address for link-local writes a global address ``primary``, and
    writes a group with no link-local address in the form."""

    def test_the_order_check_sees_a_global_primary(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(nxos_render, "_is_link_local_v6", lambda address: True)
        job = _run(_tree([_group(
            version=3, virtual_ips=[], virtual_ipv6s=["2001:db8::1", "fe80::1", "2001:db8::2"],
        )]))
        assert _family(_block(job.rendered, "Ethernet1/1"), 5, "ipv6")[1:4] != [
            "    address fe80::1 primary",
            "    address 2001:db8::1",
            "    address 2001:db8::2",
        ]

    def test_the_hsrp_check_sees_a_group_with_no_link_local_address_written_in_the_form(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(nxos_render, "_is_link_local_v6", lambda address: True)
        job = _run(_tree(
            [_group(5, version=3, virtual_ips=[], virtual_ipv6s=["2001:db8::1"])],
            [_group(9, n=2, version=3)],
        ))
        first = _block(job.rendered, "Ethernet1/1")
        assert (_opened(first, "hsrp"), _opened_v3(first)) != (["5"], [])
        assert not any(_NO_LINK_LOCAL in r for r in _reviews(job))
