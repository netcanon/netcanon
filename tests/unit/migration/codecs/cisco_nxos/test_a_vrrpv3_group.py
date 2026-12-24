"""NX-OS writes a VRRP group of version 3 in its ``vrrpv3`` form, and
reads the form back.

What the form takes is Cisco's, typed here by hand rather than taken
from the renderer (Nexus 9000 NX-OS Unicast Routing Configuration
Guide, Release 10.6(x), "Configure VRRPv3"; the command reference of
Release 10.1(x) for the ranges):

* ``feature vrrpv3``, then ``vrrpv3 <1-255> address-family ipv4`` under
  the interface;
* ``address <ip> primary``, then ``address <ip> secondary`` for each
  address after it;
* a ``priority`` from 1 to 254; ``preempt`` and ``no preempt``, both
  written, as no page read says what a group does with neither;
* ``timers advertise`` from 100 to 40950 milliseconds;
* no authentication: Cisco gives it for version 2 alone;
* ``shutdown`` in the group's mode.  ``no shutdown`` is written with no
  comment line; that form is inferred from NX-OS's ``no`` convention and
  was not seen in a printed running-config;
* "When VRRPv3 is in use, VRRPv2 is unavailable": the switch is written
  in one version, the one most of its groups state, 3 where as many
  state each, 2 where none states one (OS10's rule for its own switch);
* one first-hop redundancy protocol an interface.

A group whose block states neither ``shutdown`` nor ``no shutdown`` is
read as in force: Cisco's version 3 examples configure a group with
neither and show it running.  An explicit ``shutdown`` is left out and
said.  Up to 0.8.2 every such group was written as HSRP, and the parser
read no ``vrrpv3`` block at all.
"""

from __future__ import annotations

import re
from typing import Any

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.codecs.cisco_nxos import render as nxos_render
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from tests.unit.migration.codecs.cisco_nxos.test_a_vrrp_group_stays_vrrp import (
    _block,
    _group,
    _opened,
    _read_back,
    _reviews,
    _run,
    _tree,
)

pytestmark = pytest.mark.unit

NXOS = get_codec("cisco_nxos")
COMPLETED = MigrationJobStatus.completed
PARTIAL = MigrationJobStatus.partial

#: The header of a version 3 group of IPv4 addresses, as Cisco gives it.
_V3_HEADER = re.compile(r"  vrrpv3 (\d+) address-family ipv4")


def _opened_v3(block: list[str]) -> list[str]:
    """The group numbers *block* opens a ``vrrpv3`` group of IPv4
    addresses with."""
    return [m.group(1) for line in block if (m := _V3_HEADER.fullmatch(line))]


def _features(job: Any) -> set[str]:
    return {line for line in job.rendered.splitlines() if line.startswith("feature vrrp")}


class TestTheForm:
    def test_a_group_is_written_in_ciscos_order_and_read_back(self) -> None:
        job = _run(_tree([_group(
            version=3, priority=120, preempt=False, advertisement_interval=3,
            virtual_ips=["198.51.100.1", "198.51.100.3"],
        )]))
        assert job.status is COMPLETED, job.warnings
        assert _features(job) == {"feature vrrpv3"}
        assert "hsrp" not in job.rendered
        block = _block(job.rendered, "Ethernet1/1")
        assert block[block.index("  vrrpv3 5 address-family ipv4"):] == [
            "  vrrpv3 5 address-family ipv4",
            "    address 198.51.100.1 primary",
            "    address 198.51.100.3 secondary",
            "    priority 120",
            "    no preempt",
            "    timers advertise 3000",
            "    no shutdown",
        ]
        assert _read_back(job) == [
            (5, "vrrp", 3, 120, False, "", 3, ["198.51.100.1", "198.51.100.3"]),
        ]

    def test_a_default_is_not_written_and_preempt_is(self) -> None:
        job = _run(_tree([_group(version=3)]))
        assert job.status is COMPLETED, job.warnings
        block = _block(job.rendered, "Ethernet1/1")
        assert block[block.index("  vrrpv3 5 address-family ipv4"):] == [
            "  vrrpv3 5 address-family ipv4",
            "    address 198.51.100.1 primary",
            "    preempt",
            "    no shutdown",
        ]
        assert _read_back(job) == [(5, "vrrp", 3, 100, True, "", 1, ["198.51.100.1"])]

    def test_the_longest_interval_the_form_takes_is_written(self) -> None:
        job = _run(_tree([_group(version=3, advertisement_interval=40)]))
        assert job.status is COMPLETED, job.warnings
        assert "    timers advertise 40000" in _block(job.rendered, "Ethernet1/1")
        assert [row[6] for row in _read_back(job)] == [40]


#: What the form does not take, each with the words of the line that
#: says so, and a line that must not be written for it.
_NOT_TAKEN = {
    "a priority of 255": ({"priority": 255}, "priority 255 is not written", r"    priority \d+"),
    "an interval of 41 seconds": (
        {"advertisement_interval": 41}, "advertisement interval of 41 seconds",
        r"    timers advertise \d+",
    ),
    "a text key": ({"authentication": "plain:s3cretkey"}, "key is not written", r"    authentication .*"),
    "an MD5 key": ({"authentication": "md5:s3cretkey"}, "key is not written", r"    authentication .*"),
}


class TestWhatTheFormDoesNotTake:
    @pytest.mark.parametrize("case", sorted(_NOT_TAKEN))
    def test_it_is_said_and_not_written(self, case: str) -> None:
        fields, said, unwritten = _NOT_TAKEN[case]
        job = _run(_tree([_group(version=3, **fields)]))
        block = _block(job.rendered, "Ethernet1/1")
        assert _opened_v3(block) == ["5"] and _opened(block, "hsrp") == []
        assert not any(re.fullmatch(unwritten, line) for line in block), block
        reviews = _reviews(job)
        assert len(reviews) == 1 and said in reviews[0], reviews
        assert reviews[0].startswith("Review: interface Ethernet1/1, vrrpv3 5 -- ")
        assert job.status is PARTIAL

    @pytest.mark.parametrize("scheme", ["plain", "md5"])
    def test_a_key_is_in_no_line_and_no_warning(self, scheme: str) -> None:
        job = _run(_tree([_group(version=3, authentication=f"{scheme}:s3cretkey")]))
        assert "s3cretkey" not in job.rendered
        assert not any("s3cretkey" in w for w in job.warnings)


class TestTheSwitchVersion:
    def test_a_group_that_states_no_version_is_written_as_3_and_said(self) -> None:
        job = _run(_tree([_group(5, version=3), _group(6, version=None, virtual_ips=["198.51.100.3"])]))
        assert _features(job) == {"feature vrrpv3"}
        assert _opened_v3(_block(job.rendered, "Ethernet1/1")) == ["5", "6"]
        reviews = _reviews(job)
        assert len(reviews) == 1, reviews
        assert reviews[0].startswith("Review: interface Ethernet1/1, vrrpv3 6 -- ")
        assert "states no VRRP version" in reviews[0] and "vrrpv3 form" in reviews[0]
        assert job.status is PARTIAL

    def test_as_many_of_each_version_is_written_as_3(self) -> None:
        job = _run(_tree([_group(5, version=2)], [_group(9, n=2, version=3)]))
        assert _features(job) == {"feature vrrpv3"}
        first, second = _block(job.rendered, "Ethernet1/1"), _block(job.rendered, "Ethernet1/2")
        assert (_opened_v3(first), _opened(first, "vrrp")) == (["5"], [])
        assert (_opened_v3(second), _opened(second, "vrrp")) == (["9"], [])
        reviews = _reviews(job)
        assert len(reviews) == 1, reviews
        assert reviews[0].startswith("Review: interface Ethernet1/1, vrrpv3 5 -- ")
        assert "states VRRP version 2 for the group, and the switch is written to version 3" in reviews[0]
        assert job.status is PARTIAL

    def test_the_version_most_groups_state_is_written(self) -> None:
        job = _run(_tree(
            [_group(5, version=2), _group(6, version=2, virtual_ips=["198.51.100.3"])],
            [_group(9, n=2, version=3)],
        ))
        assert _features(job) == {"feature vrrp"}
        second = _block(job.rendered, "Ethernet1/2")
        assert (_opened(second, "vrrp"), _opened_v3(second)) == (["9"], [])
        reviews = _reviews(job)
        assert len(reviews) == 1, reviews
        assert reviews[0].startswith("Review: interface Ethernet1/2, vrrp 9 -- ")
        assert "states VRRP version 3 for the group, and the switch is written to version 2" in reviews[0]
        assert job.status is PARTIAL

    def test_a_group_written_as_hsrp_does_not_count(self) -> None:
        """The second interface's groups go to HSRP with the IPv6 one, and
        the group of version 3 among them runs no VRRP: the switch is the
        first interface's version, 2, and its group is not said."""
        job = _run(_tree(
            [_group(5, version=2)],
            [_group(9, n=2, version=3), _group(10, n=2, virtual_ips=[], virtual_ipv6s=["2001:db8::9"])],
        ))
        assert _features(job) == {"feature vrrp"}
        first, second = _block(job.rendered, "Ethernet1/1"), _block(job.rendered, "Ethernet1/2")
        assert _opened(first, "vrrp") == ["5"]
        assert (_opened(second, "hsrp"), _opened_v3(second)) == (["9", "10"], [])
        assert not [r for r in _reviews(job) if r.startswith("Review: interface Ethernet1/1,")]


#: An NX-OS interface the config shuts, with a group of version 3 in
#: force, one that is shut, one that states neither, and one of IPv6
#: addresses alone, which is read as the group's IPv6 virtual address;
#: addresses from the ranges kept for documentation.
_TEXT = """hostname r1
feature vrrpv3
interface Ethernet1/1
  no switchport
  ip address 192.0.2.2/24
  shutdown
  vrrpv3 1 address-family ipv4
    address 192.0.2.1 primary
    address 192.0.2.5 secondary
    priority 120
    preempt delay minimum 30
    no shutdown
  vrrpv3 2 address-family ipv4
    address 192.0.2.3
    shutdown
  vrrpv3 3 address-family ipv4
    address 192.0.2.4
    no preempt
    timers advertise 1500
  vrrpv3 4 address-family ipv6
    address fe80::1 primary
"""


def _rows(text: str) -> list[str]:
    return [str(r) for r in NXOS.parse(text).dropped_tier3_sections]


def _one_group(statement: str) -> str:
    return (
        "hostname r1\nfeature vrrpv3\ninterface Ethernet1/1\n  no switchport\n"
        "  ip address 192.0.2.2/24\n  vrrpv3 1 address-family ipv4\n"
        f"    address 192.0.2.1 primary\n    {statement}\n"
    )


class TestTheParser:
    def test_the_groups_in_force_are_read_and_the_interface_keeps_its_shutdown(self) -> None:
        (iface,) = NXOS.parse(_TEXT).interfaces
        assert iface.enabled is False
        assert [
            (g.group_id, g.mode, g.vrrp_version, g.priority, g.preempt, g.advertisement_interval, g.virtual_ips,
             g.virtual_ipv6s)
            for g in iface.vrrp_groups
        ] == [
            (1, "vrrp", 3, 120, True, 1, ["192.0.2.1", "192.0.2.5"], []),
            (3, "vrrp", 3, 100, False, 1, ["192.0.2.4"], []),
            (4, "vrrp", 3, 100, True, 1, [], ["fe80::1"]),
        ]

    def test_a_shut_group_is_left_out_in_a_row_with_no_value(self) -> None:
        rows = _rows(_TEXT)
        left_out = [r for r in rows if is_left_out_row(r)]
        assert len(left_out) == 1 and "vrrpv3 2" in left_out[0], rows
        assert not any("192.0.2.3" in r for r in rows)

    def test_what_is_not_read_is_said_with_no_value(self) -> None:
        rows = _rows(_TEXT)
        for kind in ("vrrpv3 preempt delay:", "vrrpv3 timers advertise:"):
            assert any(r.startswith(kind) for r in rows), (kind, rows)
        assert not any("fe80::1" in r or "1500" in r for r in rows)

    @pytest.mark.parametrize(("milliseconds", "seconds", "row"), [
        ("1000", 1, None), ("3000", 3, None), ("40000", 40, None),
        # In the range, and no whole second: read as the default.
        ("1500", 1, "vrrpv3 timers advertise:"),
        ("100", 1, "vrrpv3 timers advertise:"),
        ("40950", 1, "vrrpv3 timers advertise:"),
        # Outside the range: a statement NX-OS does not take.
        ("41000", 1, "vrrpv3 another statement:"),
        ("50", 1, "vrrpv3 another statement:"),
    ])
    def test_an_interval_is_read_where_it_is_whole_seconds(
        self, milliseconds: str, seconds: int, row: str | None,
    ) -> None:
        text = _one_group(f"timers advertise {milliseconds}")
        (group,) = NXOS.parse(text).interfaces[0].vrrp_groups
        said = [r for r in _rows(text) if r.startswith("vrrpv3 ")]
        assert group.advertisement_interval == seconds
        assert [r.split(" -- ")[0].split(": ")[0] + ":" for r in said] == ([row] if row else [])

    def test_a_group_number_of_both_versions_reads_the_first_block(self) -> None:
        text = (
            "hostname r1\nfeature vrrpv3\ninterface Ethernet1/1\n  no switchport\n"
            "  ip address 192.0.2.2/24\n  vrrpv3 3 address-family ipv4\n"
            "    address 192.0.2.4 primary\n  vrrp 3\n    address 192.0.2.7\n    priority 200\n"
        )
        (iface,) = NXOS.parse(text).interfaces
        assert [(g.group_id, g.vrrp_version, g.priority, g.virtual_ips) for g in iface.vrrp_groups] == [
            (3, 3, 100, ["192.0.2.4"]),
        ]
        rows = _rows(text)
        assert any(r.startswith("vrrp a group number of both versions:") for r in rows), rows
        assert not any("192.0.2.7" in r for r in rows)

    def test_a_group_statement_is_not_the_interfaces(self) -> None:
        (iface,) = NXOS.parse(_one_group("shutdown")).interfaces
        assert iface.enabled is True and iface.vrrp_groups == []


class TestTheCheckCanFail:
    def test_the_header_reader_sees_a_group_written_in_the_other_form(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(nxos_render, "_switch_vrrp_version", lambda interfaces: 2)
        job = _run(_tree([_group(version=3)]))
        block = _block(job.rendered, "Ethernet1/1")
        assert (_opened_v3(block), _opened(block, "vrrp")) == ([], ["5"])
        assert _features(job) == {"feature vrrp"}
