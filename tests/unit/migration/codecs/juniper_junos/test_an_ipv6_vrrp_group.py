"""A Junos IPv6 VRRP group is read, and written where Junos takes one.

Juniper documents IPv6 VRRP as a ``vrrp-inet6-group`` under a ``family
inet6 address``.  Up to 0.8.1 the parser read none of it -- the group
was in no tree, no row named it, and every job said ``completed``, Junos
to Junos included -- and the renderer wrote a group's IPv6 virtual
addresses as ``virtual-inet6-address`` in its IPv4 group, a line
Juniper documents nowhere.  The groups, rows and lines below are typed
by hand.
"""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalVRRPGroup,
)
from netcanon.migration.codecs.juniper_junos import parse as junos_parse
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan, run_plan_with_checked_names

pytestmark = pytest.mark.unit

JUNOS = "juniper_junos"
_V6 = "set interfaces ge-0/0/1 unit 0 family inet6 address 2001:db8::2/64 vrrp-inet6-group 7"
_IRB4 = "set interfaces irb unit 100 family inet address 10.1.0.2/24 vrrp-group 1"
_IRB6 = "set interfaces irb unit 100 family inet6 address 2001:db8:1::2/64 vrrp-inet6-group 1"

_GROUPS = [
    "set system host-name r1",
    "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.2/24",
    f"{_V6} virtual-inet6-address 2001:db8::1",
    f"{_V6} virtual-link-local-address fe80::7",
    f"{_V6} priority 200",
    f"{_V6} no-preempt",
    f"{_V6} accept-data",
    f"{_V6} inet6-advertise-interval 3000",
    f"{_V6} track interface ge-0/0/2 priority-cost 20",
    f"{_IRB4} virtual-address 10.1.0.1",
    f"{_IRB6} virtual-inet6-address 2001:db8:1::1",
    "set vlans v100 vlan-id 100",
    "set vlans v100 l3-interface irb.100",
]

#: (interface, id, IPv4 virtual IPs, IPv6 virtual IPs, priority,
#: preempt, interval, tracked), as the lines above state them.
_READ = [
    ("ge-0/0/1", 7, [], ["2001:db8::1", "fe80::7"], 200, False, 3, ["ge-0/0/2"]),
    ("irb.100", 1, ["10.1.0.1"], ["2001:db8:1::1"], 100, True, 1, []),
]

#: The group lines of the Junos output of the lines above.
_WRITTEN = [
    f"{_V6} virtual-inet6-address 2001:db8::1",
    f"{_V6} virtual-link-local-address fe80::7",
    f"{_V6} priority 200",
    f"{_V6} no-preempt",
    f"{_V6} inet6-advertise-interval 3000",
    f"{_V6} track interface ge-0/0/2",
    f"{_IRB4} virtual-address 10.1.0.1",
    f"{_IRB4} preempt",
    f"{_IRB6} virtual-inet6-address 2001:db8:1::1",
    f"{_IRB6} preempt",
]


def _config(*lines: str) -> str:
    return "\n".join([*lines, ""])


def _groups(tree: CanonicalIntent) -> list[tuple]:
    return [
        (
            iface.name, g.group_id, g.virtual_ips, g.virtual_ipv6s, g.priority,
            g.preempt, g.advertisement_interval, g.track_interfaces,
        )
        for iface in tree.interfaces
        for g in iface.vrrp_groups
    ]


def _check_read(text: str, rows: tuple[str, ...] = ()) -> None:
    tree = get_codec(JUNOS).parse(text)
    assert _groups(tree) == _READ
    assert [r for r in tree.dropped_tier3_sections if "vrrp" in r] == list(rows)


def _check_written(rendered: str) -> None:
    assert [line for line in rendered.splitlines() if "vrrp" in line] == _WRITTEN


#: The row of the group's ``priority-cost``, which the tree does not
#: hold.  The output writes the tracked interface with no cost, so it
#: has no such row.
_COST = (
    "interfaces ge-0/0/1 vrrp-inet6-group 7: a track interface "
    "priority-cost -- the tree holds what a group tracks and not by how "
    "much, so the interface is tracked and the cost is not translated"
)


class TestRead:
    def test_each_statement_is_read_into_the_group_of_its_id(self) -> None:
        _check_read(_config(*_GROUPS), (_COST,))


#: A row of each kind, for the group of the line it is from.
_UNREAD = (
    "interfaces ge-0/0/1 vrrp-inet6-group 7: a statement of another kind "
    "-- not read, so the group is translated without it"
)
_INTERVAL = (
    "interfaces ge-0/0/1 vrrp-inet6-group 7: an inet6-advertise-interval "
    "that is not whole seconds -- the tree holds seconds, so the group is "
    "translated without it"
)
_NO_ID = (
    "interfaces ge-0/0/1 vrrp-inet6-group: an id that is not one of 0 "
    "through 255 -- the group is not read"
)
_DIFFERS = (
    "interfaces irb.100 vrrp-inet6-group 1: a priority, preemption, "
    "interval or tracking other than the vrrp-group of the same id states "
    "-- the tree holds one group for both, translated with the vrrp-group's"
)
_PREFIX = "set interfaces ge-0/0/1 unit 0 family inet6 address 2001:db8::2/64"


class TestRows:
    @pytest.mark.parametrize(("lines", "row"), [
        ([f"{_V6} fast-interval 100"], _UNREAD),
        ([f"{_V6} preempt hold-time 30"], _UNREAD),
        ([f"{_V6} priority 300"], _UNREAD),
        ([f"{_V6} authentication-type md5"], _UNREAD),
        ([f"{_V6} track interface ge-0/0/2 priority-cost"], _UNREAD),
        ([f"{_V6} inet6-advertise-interval 1500"], _INTERVAL),
        ([f"{_V6} inet6-advertise-interval 0"], _INTERVAL),
        ([f"{_PREFIX} vrrp-inet6-group 256 priority 1"], _NO_ID),
        ([f"{_PREFIX} vrrp-inet6-group \u0663 priority 1"], _NO_ID),
        ([f"{_IRB4} priority 120", f"{_IRB6} priority 150"], _DIFFERS),
        ([f"{_IRB4} priority 120", f"{_IRB6} virtual-inet6-address 2001:db8:1::1"], _DIFFERS),
    ])
    def test_what_is_not_read_is_named(self, lines: list[str], row: str) -> None:
        tree = get_codec(JUNOS).parse(_config("set system host-name r1", *lines))
        assert [r for r in tree.dropped_tier3_sections if "vrrp" in r] == [row]

    def test_the_same_settings_under_both_families_are_no_row(self) -> None:
        tree = get_codec(JUNOS).parse(_config(
            "set system host-name r1",
            f"{_IRB4} priority 120", f"{_IRB6} priority 120",
        ))
        assert [r for r in tree.dropped_tier3_sections if "vrrp" in r] == []

    def test_a_row_names_a_few_groups_and_counts_the_rest(self) -> None:
        lines = [
            f"{_PREFIX} vrrp-inet6-group {gid} fast-interval 100"
            for gid in range(1, 6)
        ]
        tree = get_codec(JUNOS).parse(_config("set system host-name r1", *lines))
        assert [r for r in tree.dropped_tier3_sections if "vrrp" in r] == [
            "interfaces ge-0/0/1 vrrp-inet6-group 1, ge-0/0/1 vrrp-inet6-group "
            "2, ge-0/0/1 vrrp-inet6-group 3 and 2 more: a statement of another "
            "kind -- not read, so the group is translated without it",
        ]


class TestJunosToJunos:
    def test_the_group_is_written_under_its_ipv6_address(self) -> None:
        job = run_plan_with_checked_names(
            get_codec(JUNOS), get_codec(JUNOS), _config(*_GROUPS), port_rename_map={},
        )
        _check_written(job.rendered)
        assert job.status is MigrationJobStatus.completed

    def test_what_is_written_is_read_back_the_same(self) -> None:
        job = run_plan_with_checked_names(
            get_codec(JUNOS), get_codec(JUNOS), _config(*_GROUPS), port_rename_map={},
        )
        _check_read(job.rendered)


#: The public codecs whose output has no IPv6 virtual address of a
#: group; each job's report names the field lossy or unsupported.
_NOT_WRITTEN = {
    "aruba_aoscx", "aruba_aoss", "cisco_iosxr", "cisco_nxos", "dell_os10",
    "opnsense", "vyos",
}
_FIELD = "/interfaces/interface/vrrp-groups/group/virtual-ipv6s"


class TestEveryCodec:
    def test_the_address_is_in_the_output_or_the_report_names_it(self) -> None:
        absent = set()
        for target in list_public_codecs():
            job = run_plan_with_checked_names(
                get_codec(JUNOS), get_codec(target),
                _config(
                    "set system host-name r1",
                    "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.2/24",
                    f"{_V6} virtual-inet6-address 2001:db8::1",
                ),
                port_rename_map={},
            )
            if "2001:db8::1" in job.rendered:
                continue
            absent.add(target)
            report = job.validation.model_dump()
            named = {
                entry["path"]
                for entry in report["lossy_paths"] + report["unsupported_paths"]
            }
            assert _FIELD in named, target
        assert absent == _NOT_WRITTEN


class _Gives:
    """A source that gives *tree* for any text."""

    def __init__(self, tree: CanonicalIntent) -> None:
        self._codec = get_codec("cisco_iosxe_cli")
        self._tree = tree

    def __getattr__(self, name: str):
        return getattr(self._codec, name)

    def parse(self, text: str) -> CanonicalIntent:
        return self._tree.model_copy(deep=True)


def _v6(ip: str) -> CanonicalIPv6Address:
    return CanonicalIPv6Address(ip=ip, prefix_length=64)


_CANNOT = CanonicalIntent(hostname="r2", interfaces=[
    CanonicalInterface(
        name="ge-0/0/3", ipv6_addresses=[_v6("2001:db8:3::2")],
        vrrp_groups=[CanonicalVRRPGroup(
            group_id=3, virtual_ipv6s=["2001:db8:3::1", "fe80::3", "fe80::4"],
            advertisement_interval=60, authentication="md5:fakeKey",
        )],
    ),
    CanonicalInterface(
        name="ge-0/0/4",
        ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.4", prefix_length=24)],
        vrrp_groups=[CanonicalVRRPGroup(
            group_id=4, virtual_ips=["192.0.2.1"], virtual_ipv6s=["2001:db8:4::1"],
        )],
    ),
])

#: The review lines of the Junos output of ``_CANNOT``.
_REVIEWS = [
    "# review: vrrp-inet6-group 3 takes one virtual link-local address, so "
    "fe80::4 is not written",
    "# review: vrrp-inet6-group 3 is written without its advertisement "
    "interval of 60 seconds: Junos takes at most 40 for an IPv6 group",
    "# review: vrrp-inet6-group 3 is written without its authentication: "
    "Juniper documents VRRP authentication for IPv4 groups only",
    "# review: the IPv6 virtual addresses of VRRP group 4 are not written: "
    "Junos states them in a vrrp-inet6-group under an IPv6 address of the "
    "unit, and the unit has none",
]


class TestWhatAnIPv6GroupCannotCarry:
    def test_each_is_a_review_line_that_holds_the_job(self) -> None:
        job = run_plan(_Gives(_CANNOT), get_codec(JUNOS), "x\n")
        assert [
            line for line in job.rendered.splitlines() if line.startswith("# review:")
        ] == _REVIEWS
        assert job.status is MigrationJobStatus.partial
        assert sum(w.startswith("Review: interfaces ge-0/0/") for w in job.warnings) == 4

    def test_the_rest_of_the_group_is_written(self) -> None:
        job = run_plan(_Gives(_CANNOT), get_codec(JUNOS), "x\n")
        prefix = (
            "set interfaces ge-0/0/3 unit 0 family inet6 address 2001:db8:3::2/64 "
            "vrrp-inet6-group 3"
        )
        assert [
            line for line in job.rendered.splitlines() if line.startswith(prefix)
        ] == [
            f"{prefix} virtual-inet6-address 2001:db8:3::1",
            f"{prefix} virtual-link-local-address fe80::3",
            f"{prefix} preempt",
        ]


class TestTheChecksCanFail:
    def test_a_parser_that_reads_no_group_fails(self, monkeypatch) -> None:
        monkeypatch.setattr(
            junos_parse, "_apply_vrrp6_group_sub", lambda *args, **kwargs: None,
        )
        with pytest.raises(AssertionError):
            _check_read(_config(*_GROUPS))

    def test_a_parser_that_names_nothing_fails(self, monkeypatch) -> None:
        monkeypatch.setattr(junos_parse, "_vrrp6_rows", lambda found: [])
        tree = get_codec(JUNOS).parse(_config(
            "set system host-name r1", f"{_V6} fast-interval 100",
        ))
        assert [r for r in tree.dropped_tier3_sections if "vrrp" in r] == []

    def test_the_old_line_fails(self) -> None:
        old = [
            line.replace(
                "family inet6 address 2001:db8:1::2/64 vrrp-inet6-group 1",
                "family inet address 10.1.0.2/24 vrrp-group 1",
            )
            for line in _WRITTEN
        ]
        with pytest.raises(AssertionError):
            _check_written("\n".join(old))
