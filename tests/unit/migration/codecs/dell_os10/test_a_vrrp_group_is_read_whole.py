"""What an OS10 ``vrrp-group`` states is read, or named in a row.

Dell's OS10 user guide gives a group ``virtual-address``, ``priority``,
``preempt``, ``advertise-interval`` (1 to 255 seconds, or ``centisecs`` in
steps of 25), ``track`` and, while the switch runs VRRP version 2,
``authentication-type simple-text`` (typed ``authentication simple-text``
in its examples).  An IPv6 group is a ``vrrp-ipv6-group`` of its own.

Up to 0.8.2 the first of them that no reader took closed the group: the
lines after it were read by nobody, so a group whose ``track`` line stood
before its ``priority`` line had priority 100 on every target, and no row
or comment said so.
"""

from __future__ import annotations

from itertools import permutations

import pytest

from netcanon.migration.canonical.intent import CanonicalVRRPGroup
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_KEY = "fakeKey1"


def _config(*statements: str, after: str = "") -> str:
    return (
        "! Version 10.5.4.3\n!\nhostname r1\n!\n"
        "interface vlan20\n no shutdown\n ip address 192.0.2.2/24\n !\n"
        " vrrp-group 5\n"
        + "".join(f"  {line}\n" for line in statements)
        + after
        + "!\n"
    )


def _read(text: str) -> tuple[list[CanonicalVRRPGroup], list[str]]:
    tree = get_codec("dell_os10").parse(text)
    (vlan,) = [iface for iface in tree.interfaces if iface.name == "vlan20"]
    return vlan.vrrp_groups, tree.dropped_tier3_sections


class TestNoStatementEndsTheGroup:
    @pytest.mark.parametrize("order", list(permutations((
        "track 10 priority-cost 60", "priority 150", "virtual-address 192.0.2.1", "no preempt",
    ))))
    def test_what_follows_an_unread_line_is_read(self, order: tuple[str, ...]) -> None:
        (group,), rows = _read(_config(*order))
        assert (group.priority, group.virtual_ips, group.preempt) == (150, ["192.0.2.1"], False)
        assert rows == ["vrrp track: vlan20 group 5 -- the priority tracking is not translated"]

    def test_a_comment_line_ends_no_group(self) -> None:
        (group,), rows = _read(_config("virtual-address 192.0.2.1", "! note", "priority 150"))
        assert (group.priority, rows) == (150, [])

    def test_a_word_of_the_interface_ends_it(self) -> None:
        """``priority-flow-control`` is the interface's, and what follows
        it is not the group's."""
        (group,), _rows = _read(_config(
            "virtual-address 192.0.2.1", after=" priority-flow-control mode on\n priority 150\n",
        ))
        assert group.priority == 100

    def test_two_groups_keep_their_own(self) -> None:
        groups, rows = _read(_config(
            "track 10", "priority 150", "virtual-address 192.0.2.1",
            after=" !\n vrrp-group 6\n  priority 90\n  virtual-address 192.0.2.6\n",
        ))
        assert [(g.group_id, g.priority, g.virtual_ips) for g in groups] == [
            (5, 150, ["192.0.2.1"]), (6, 90, ["192.0.2.6"]),
        ]
        assert len(rows) == 1


class TestTheInterval:
    @pytest.mark.parametrize(("stated", "seconds"), [
        ("3", 3), ("1", 1), ("255", 255), ("centisecs 100", 1), ("centisecs 300", 3),
    ])
    def test_whole_seconds_are_read(self, stated: str, seconds: int) -> None:
        (group,), rows = _read(_config(f"advertise-interval {stated}", "priority 150"))
        assert (group.advertisement_interval, group.priority, rows) == (seconds, 150, [])

    @pytest.mark.parametrize("stated", [
        "centisecs 25", "centisecs 150", "0", "256", "9" * 40, "", "3 4", "centisecs", "seconds 3",
    ])
    def test_another_is_a_row(self, stated: str) -> None:
        (group,), rows = _read(_config(f"advertise-interval {stated}", "priority 150"))
        assert (group.advertisement_interval, group.priority) == (1, 150)
        assert rows == [
            "vrrp advertise-interval: vlan20 group 5 -- the interval is not "
            "translated: the group advertises every second",
        ]

    def test_it_is_written_and_read_back(self) -> None:
        os10 = get_codec("dell_os10")
        text = _config("virtual-address 192.0.2.1", "priority 150", "advertise-interval 3")
        out = run_plan_with_checked_names(os10, os10, text, port_rename_map={}).rendered
        assert "\n  advertise-interval 3\n" in out
        assert _read(out) == _read(text)

    def test_the_default_is_not_written(self) -> None:
        os10 = get_codec("dell_os10")
        text = _config("virtual-address 192.0.2.1")
        assert "advertise-interval" not in run_plan_with_checked_names(
            os10, os10, text, port_rename_map={},
        ).rendered

    def test_another_vendor_is_given_it(self) -> None:
        job = run_plan_with_checked_names(
            get_codec("dell_os10"), get_codec("juniper_junos"),
            _config("virtual-address 192.0.2.1", "advertise-interval 3"), port_rename_map={},
        )
        assert "vrrp-group 5 advertise-interval 3" in job.rendered

    def test_one_os10_does_not_take_is_a_comment(self) -> None:
        os10 = get_codec("dell_os10")
        tree = os10.parse(_config("virtual-address 192.0.2.1"))
        (vlan,) = [iface for iface in tree.interfaces if iface.vrrp_groups]
        vlan.vrrp_groups[0].advertisement_interval = 300
        out = os10.render(tree)
        assert "  ! review: the group advertises every 300 seconds, which is not written" in out
        assert "\n  advertise-interval" not in out


class TestARowForEach:
    @pytest.mark.parametrize(("statement", "kind"), [
        (f"authentication simple-text {_KEY}", "authentication"),
        (f"authentication-type simple-text {_KEY}", "authentication"),
        ("track 10", "track"),
        ("priority high", "priority"),
        ("preempt delay 5", "another statement"),
        ("no track 10", "another statement"),
    ])
    def test_a_statement_not_read_is_named(self, statement: str, kind: str) -> None:
        (group,), rows = _read(_config(statement, "virtual-address 192.0.2.1", "priority 150"))
        assert (group.priority, group.virtual_ips, group.authentication) == (150, ["192.0.2.1"], "")
        (row,) = rows
        assert row.startswith(f"vrrp {kind}: vlan20 group 5 -- ")
        assert _KEY not in row

    def test_an_ipv6_group_is_named_and_not_mixed_in(self) -> None:
        """Its ``priority`` and ``virtual-address`` are not those of the
        IPv4 group above it."""
        groups, rows = _read(_config(
            "virtual-address 192.0.2.1", "priority 150",
            after=" !\n vrrp-ipv6-group 7\n  priority 90\n  virtual-address 2001:db8::1\n",
        ))
        assert [(g.group_id, g.priority, g.virtual_ips) for g in groups] == [(5, 150, ["192.0.2.1"])]
        assert rows == ["vrrp ipv6 group: vlan20 group 7 -- the IPv6 group is not translated"]

    def test_a_long_number_is_no_group(self) -> None:
        text = _config("virtual-address 192.0.2.1", after=f" vrrp-group {'9' * 40}\n  priority 90\n")
        groups, rows = _read(text)
        assert [(g.group_id, g.priority) for g in groups] == [(5, 100)]
        assert rows == ["vrrp a group number above 4095: vlan20 -- the statement is not read"]

    @pytest.mark.parametrize("target", sorted(list_public_codecs()))
    def test_the_key_is_nowhere(self, target: str) -> None:
        job = run_plan_with_checked_names(
            get_codec("dell_os10"), get_codec(target),
            _config("virtual-address 192.0.2.1", f"authentication simple-text {_KEY}"),
            port_rename_map={},
        )
        assert _KEY not in job.model_dump_json()
        assert any(row.startswith("vrrp authentication: ") for row in job.dropped_tier3_sections)
