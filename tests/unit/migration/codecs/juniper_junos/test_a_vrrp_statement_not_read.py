"""A Junos ``vrrp-group`` statement the parser does not read is named.

Under ``family inet`` the parser read the statements of a ``vrrp-group``
it knows and dropped the rest -- ``preempt hold-time``,
``fast-interval``, ``track route``, a priority that is not a number --
with no row, in a job that said ``completed``.  The ``vrrp-inet6-group``
reader already named such a statement; the IPv4 one now names it the
same way (``_a_vrrp_statement_read``), and the group is translated
without it.  A ``fast-interval`` -- how Junos states the interval under
``protocols vrrp version-3``, in milliseconds (Juniper's "Configuring
VRRP") -- is read where it is whole seconds, the tree's unit, and is a
row of its own where it is not.  The lines and rows below are typed by
hand.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.juniper_junos import parse as junos_parse
from netcanon.migration.codecs.registry import get_codec

pytestmark = pytest.mark.unit

JUNOS = "juniper_junos"
_PREFIX = "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.2/24"
_G = f"{_PREFIX} vrrp-group 7"
_VIP = f"{_G} virtual-address 192.0.2.1"

_UNREAD = (
    "interfaces ge-0/0/1 vrrp-group 7: a statement of another kind -- "
    "not read, so the group is translated without it"
)
_NOT_WHOLE = (
    "interfaces ge-0/0/1 vrrp-group 7: a fast-interval that is not whole "
    "seconds -- the tree holds seconds, so the group is translated without it"
)


def _config(*lines: str) -> str:
    return "\n".join(["set system host-name r1", *lines]) + "\n"


def _vrrp_rows(text: str) -> list[str]:
    tree = get_codec(JUNOS).parse(text)
    return [r for r in tree.dropped_tier3_sections if "vrrp" in r]


def _group(text: str):
    tree = get_codec(JUNOS).parse(text)
    (group,) = [g for i in tree.interfaces for g in i.vrrp_groups]
    return group


class TestNamed:
    @pytest.mark.parametrize("statement", [
        "fast-interval fast",
        "fast-interval 2000 3",
        "preempt hold-time 30",
        "priority high",
        "priority 300",
        "advertise-interval 256",
        "track route 10.0.0.0/8 routing-instance default priority-cost 20",
        "track priority-hold-time 30",
        "track interface ge-0/0/2 priority-cost",
        # Juniper's range for a cost is 1 through 254.
        "track interface ge-0/0/2 priority-cost 0",
        "track interface ge-0/0/2 priority-cost 255",
        "virtual-link-local-address fe80::7",
    ])
    def test_a_statement_not_read_is_a_row(self, statement: str) -> None:
        assert _vrrp_rows(_config(_VIP, f"{_G} {statement}")) == [_UNREAD]

    @pytest.mark.parametrize("milliseconds", ["100", "1500", "0"])
    def test_a_fast_interval_that_is_not_whole_seconds_is_a_row(self, milliseconds: str) -> None:
        text = _config(_VIP, f"{_G} fast-interval {milliseconds}")
        assert _vrrp_rows(text) == [_NOT_WHOLE]
        assert _group(text).advertisement_interval == 1

    def test_the_group_is_read_without_it(self) -> None:
        group = _group(_config(_VIP, f"{_G} priority 300", f"{_G} preempt hold-time 30"))
        assert (group.virtual_ips, group.priority, group.preempt) == (
            ["192.0.2.1"], 100, True,
        )

    def test_an_id_that_is_not_a_number_is_a_row_that_quotes_it_not(self) -> None:
        assert _vrrp_rows(_config(f"{_PREFIX} vrrp-group seven priority 120")) == [
            "interfaces ge-0/0/1 vrrp-group: an id that is not one of 0 "
            "through 255 -- the group is not read",
        ]

    def test_a_row_names_a_few_groups_and_counts_the_rest(self) -> None:
        lines = [f"{_PREFIX} vrrp-group {gid} preempt hold-time 30" for gid in range(1, 6)]
        assert _vrrp_rows(_config(*lines)) == [
            "interfaces ge-0/0/1 vrrp-group 1, ge-0/0/1 vrrp-group 2, "
            "ge-0/0/1 vrrp-group 3 and 2 more: a statement of another kind "
            "-- not read, so the group is translated without it",
        ]

    @pytest.mark.parametrize(("statement", "rows", "interval"), [
        ("preempt { hold-time 30; }", [_UNREAD], 1),
        ("fast-interval 100;", [_NOT_WHOLE], 1),
        ("fast-interval 2000;", [], 2),
    ], ids=["hold-time", "fast-interval-100", "fast-interval-2000"])
    def test_the_block_form_is_named_the_same(
        self, statement: str, rows: list[str], interval: int,
    ) -> None:
        text = (
            "system { host-name r1; }\n"
            "interfaces {\n"
            "    ge-0/0/1 {\n"
            "        unit 0 {\n"
            "            family inet {\n"
            "                address 192.0.2.2/24 {\n"
            "                    vrrp-group 7 {\n"
            "                        virtual-address 192.0.2.1;\n"
            f"                        {statement}\n"
            "                    }\n"
            "                }\n"
            "            }\n"
            "        }\n"
            "    }\n"
            "}\n"
        )
        assert _vrrp_rows(text) == rows
        assert _group(text).advertisement_interval == interval


class TestRead:
    def test_each_statement_read_is_no_row(self) -> None:
        text = _config(
            _VIP,
            f"{_G} priority 200",
            f"{_G} no-preempt",
            f"{_G} accept-data",
            f"{_G} advertise-interval 3",
            f"{_G} track interface ge-0/0/2",
            f'{_G} description "uplink to core"',
            f"{_G} authentication-type md5",
            f'{_G} authentication-key "$9$fake$hash"',
        )
        assert _vrrp_rows(text) == []
        group = _group(text)
        assert (
            group.virtual_ips, group.priority, group.preempt,
            group.advertisement_interval, group.track_interfaces,
            group.description, group.authentication,
        ) == (
            ["192.0.2.1"], 200, False, 3, ["ge-0/0/2"],
            "uplink to core", "junos:md5:$9$fake$hash",
        )

    @pytest.mark.parametrize(("milliseconds", "seconds"), [
        ("1000", 1), ("2000", 2), ("40000", 40),
    ])
    def test_a_fast_interval_of_whole_seconds_is_read(self, milliseconds: str, seconds: int) -> None:
        text = _config(_VIP, f"{_G} fast-interval {milliseconds}")
        assert _vrrp_rows(text) == []
        assert _group(text).advertisement_interval == seconds

    def test_a_priority_cost_is_held(self) -> None:
        text = _config(_VIP, f"{_G} track interface ge-0/0/2 priority-cost 20")
        assert _vrrp_rows(text) == []
        assert _group(text).track_decrements == {"ge-0/0/2": 20}


class TestTheChecksCanFail:
    def test_a_parser_that_reads_every_statement_names_nothing(self, monkeypatch) -> None:
        monkeypatch.setattr(junos_parse, "_a_vrrp_statement_read", lambda words: True)
        assert _vrrp_rows(_config(_VIP, f"{_G} fast-interval 100")) == []

    def test_a_parser_that_reads_no_fast_interval_is_seen(self, monkeypatch) -> None:
        monkeypatch.setattr(junos_parse, "_fast_interval_seconds", lambda words: None)
        text = _config(_VIP, f"{_G} fast-interval 2000")
        assert (_vrrp_rows(text), _group(text).advertisement_interval) == ([_NOT_WHOLE], 1)
