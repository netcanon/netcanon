"""An applied group keeps its lines when a routed unit goes by its VLAN's number.

Between two Junos configs the body of an applied group is written back,
with the statements no reader takes.  The parser gives a routed unit the
number of the VLAN that names it in ``l3-interface``: with ``vlan-id 101``
and ``l3-interface irb.5``, unit 5 is ``irb.101``.  It took every group's
body out when it did so, and ``authentication-order`` was in no output, in
a job that said ``completed``.

What is held here: every line of every group is in the output, and only
the unit's number in it is another; what cannot be said with the new
number is left out and counted in a row.  Each line is typed twice, as
the source has it and as the output should: no test asks the function
that rewrites them.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

JUNOS = get_codec("juniper_junos")

#: VLAN 101, whose interface is unit 5.
_BASE = """\
set vlans users vlan-id 101
set vlans users l3-interface irb.5
set interfaces irb unit 5 family inet address 192.0.2.1/24
set apply-groups G
"""

#: Lines of a group that have nothing to do with the unit.
_OTHER = [
    "system authentication-order radius",
    "system services ssh root-login deny",
    "interfaces ge-0/0/1 speed 1g",
]


def _job(text: str, vlans: dict[int, int | None] | None = None) -> MigrationJob:
    return run_plan_with_checked_names(
        JUNOS, JUNOS, text, port_rename_map={}, vlan_rename_map=vlans,
    )


def _in_group(lines: list[str], group: str = "G") -> str:
    return "".join(f"set groups {group} {line}\n" for line in lines)


def _group(job: MigrationJob, group: str = "G") -> list[str]:
    """The lines of *group* in the output, read as text."""
    start = f"set groups {group} "
    return [
        line.removeprefix(start) for line in (job.rendered or "").splitlines()
        if line.startswith(start)
    ]


def _rows(job: MigrationJob, start: str = "groups ") -> list[str]:
    return [row for row in job.dropped_tier3_sections if row.startswith(start)]


@pytest.mark.parametrize(("source", "output"), [
    ("interfaces irb unit 5 bandwidth 1g", "interfaces irb unit 101 bandwidth 1g"),
    ("vlans users l3-interface irb.5", "vlans users l3-interface irb.101"),
    ("protocols ospf area 0.0.0.0 interface irb.5 passive",
     "protocols ospf area 0.0.0.0 interface irb.101 passive"),
    ("routing-options static route 198.51.100.0/24 next-hop irb.5",
     "routing-options static route 198.51.100.0/24 next-hop irb.101"),
    ("system services dhcp-local-server group g interface irb.5",
     "system services dhcp-local-server group g interface irb.101"),
    ("security zones security-zone trust interfaces irb.5",
     "security zones security-zone trust interfaces irb.101"),
    ("firewall family inet filter F term T from interface irb.5",
     "firewall family inet filter F term T from interface irb.101"),
    # Not the unit: another unit, another device's unit 5, a text, a pattern.
    ("interfaces irb unit 50 bandwidth 1g", "interfaces irb unit 50 bandwidth 1g"),
    ("interfaces ge-0/0/2 unit 5 bandwidth 1g", "interfaces ge-0/0/2 unit 5 bandwidth 1g"),
    ("interfaces ge-0/0/2 description irb.5", "interfaces ge-0/0/2 description irb.5"),
    ("interfaces irb unit <*> bandwidth 1g", "interfaces irb unit <*> bandwidth 1g"),
])
def test_a_line_has_the_number_the_unit_goes_by(source: str, output: str) -> None:
    job = _job(_BASE + _in_group([*_OTHER, source]))
    assert _group(job) == [*_OTHER, output]
    assert "set apply-groups G" in (job.rendered or "").splitlines()
    assert _rows(job) == []


def test_the_unit_is_in_the_group_alone() -> None:
    """The group is the only place that has the unit's ``bandwidth``: the
    output has it once."""
    base = _BASE.replace("set interfaces irb unit 5 family inet address 192.0.2.1/24\n", "")
    job = _job(base + _in_group([
        "interfaces irb unit 5 family inet address 192.0.2.1/24",
        "interfaces irb unit 5 bandwidth 1g",
    ]))
    output = job.rendered or ""
    assert output.count("bandwidth 1g") == 1
    assert "set groups G interfaces irb unit 101 bandwidth 1g" in output.splitlines()
    assert "irb.5" not in output
    assert "irb unit 5 " not in output


def test_two_units_that_take_one_anothers_number() -> None:
    job = _job(
        "set vlans a vlan-id 20\nset vlans a l3-interface irb.10\n"
        "set vlans b vlan-id 10\nset vlans b l3-interface irb.20\n"
        "set interfaces irb unit 10 family inet address 192.0.2.1/24\n"
        "set interfaces irb unit 20 family inet address 198.51.100.1/24\n"
        "set apply-groups G\n"
        + _in_group([
            "interfaces irb unit 10 bandwidth 1g", "interfaces irb unit 20 bandwidth 2g",
            "protocols ospf area 0 interface irb.10", "protocols ospf area 1 interface irb.20",
        ]),
    )
    assert _group(job) == [
        "interfaces irb unit 20 bandwidth 1g", "interfaces irb unit 10 bandwidth 2g",
        "protocols ospf area 0 interface irb.20", "protocols ospf area 1 interface irb.10",
    ]


def test_the_older_grammars_unit() -> None:
    job = _job(
        "set vlans users vlan-id 101\nset vlans users l3-interface vlan.5\n"
        "set interfaces vlan unit 5 family inet address 192.0.2.1/24\nset apply-groups G\n"
        + _in_group(["interfaces vlan unit 5 bandwidth 1g",
                     "protocols ospf area 0 interface vlan.5"]),
    )
    assert _group(job) == [
        "interfaces vlan unit 101 bandwidth 1g", "protocols ospf area 0 interface vlan.101",
    ]


def test_a_unit_two_groups_state() -> None:
    """One of them names it in a filter's condition, which follows it too."""
    job = _job(
        _BASE + "set apply-groups H\n"
        + _in_group(["interfaces irb unit 5 bandwidth 1g"])
        + _in_group([
            "interfaces irb unit 5 family inet mtu 1400",
            "firewall family inet filter F term T from interface irb.5",
            "firewall family inet filter F term T then discard",
        ], "H"),
    )
    assert _group(job) == ["interfaces irb unit 101 bandwidth 1g"]
    assert _group(job, "H") == [
        "interfaces irb unit 101 family inet mtu 1400",
        "firewall family inet filter F term T from interface irb.101",
        "firewall family inet filter F term T then discard",
    ]
    assert _rows(job) == []


@pytest.mark.parametrize("line", [
    "interfaces irb unit 101 bandwidth 1g",
    "interfaces irb unit 101 family inet address 203.0.113.1/24",
    "protocols ospf area 0 interface irb.101",
])
def test_the_number_is_taken_by_a_unit_the_group_alone_states(line: str) -> None:
    """Unit 101 is no VLAN's, and VLAN 101's interface goes by its number:
    the two are not made one."""
    job = _job(_BASE + _in_group([*_OTHER, "interfaces irb unit 5 bandwidth 2g", line]))
    assert _group(job) == [*_OTHER, "interfaces irb unit 101 bandwidth 2g"]
    assert "203.0.113.1" not in (job.rendered or "")
    (row,) = _rows(job)
    assert row.startswith("groups G (1 line(s)): ")
    (left_out,) = [r for r in job.dropped_tier3_sections if r.startswith("interfaces irb.101:")]
    assert "it is not translated" in left_out


def test_a_condition_on_a_unit_left_out_takes_its_group() -> None:
    """With the line the term would match VLAN 101's interface, and without
    it, everything."""
    job = _job(_BASE + _in_group([
        *_OTHER,
        "firewall family inet filter F term T from interface irb.101",
        "firewall family inet filter F term T then accept",
    ]))
    assert _group(job) == []
    assert "apply-groups" not in (job.rendered or "")
    (row,) = _rows(job)
    assert row.startswith("groups G: a condition ")
    assert "no line of the group is written back" in row


def test_a_filter_that_went_with_its_group_can_still_be_applied() -> None:
    """Another group applies it by its name: that line stands, and the row
    says that the output can name what it does not define."""
    applied = "interfaces ge-0/0/1 unit 0 family inet filter input F"
    job = _job(
        _BASE + "set apply-groups H\n"
        + _in_group([
            "firewall family inet filter F term T from interface irb.101",
            "firewall family inet filter F term T then discard",
        ])
        + _in_group([applied], "H"),
    )
    assert _group(job) == []
    assert _group(job, "H") == [applied]
    (row,) = _rows(job)
    assert row.endswith("; a filter or policy it defined can still be named elsewhere")


@pytest.mark.parametrize("line", [
    "system services dhcp-local-server group g interface irb.5 upto irb.9",
    "system services dhcp-local-server group g interface irb.3 upto irb.7",
    # Unit 101 comes to be in it.
    "system services dhcp-local-server group g interface irb.100 upto irb.110",
])
def test_a_range_with_a_renumbered_unit_goes_whole(line: str) -> None:
    job = _job(_BASE + _in_group([*_OTHER, line]))
    assert _group(job) == _OTHER
    (row,) = _rows(job)
    assert row.startswith("groups G: a range of interfaces ")
    assert "for the units that keep their number as well" in row


def test_a_range_with_no_renumbered_unit_stands() -> None:
    line = "system services dhcp-local-server group g interface irb.200 upto irb.210"
    job = _job(_BASE + _in_group([line]))
    assert _group(job) == [line]
    assert _rows(job) == []


def test_a_group_with_no_line_left_is_applied_by_none() -> None:
    job = _job(
        _BASE + "set apply-groups H\n" + _in_group([*_OTHER, "apply-groups H"])
        + _in_group(["interfaces irb unit 101 bandwidth 1g"], "H"),
    )
    assert _group(job) == _OTHER
    applied = [
        line for line in (job.rendered or "").splitlines() if "apply-groups" in line
    ]
    assert applied == ["set apply-groups G"]


def test_a_row_shows_nothing_of_a_line() -> None:
    job = _job(_BASE + _in_group([
        "interfaces irb unit 101 family inet address 203.0.113.1/24 vrrp-group 1 "
        "authentication-key fakeKey",
    ]))
    assert "fakeKey" not in "\n".join([*job.dropped_tier3_sections, *job.warnings])
    assert "fakeKey" not in (job.rendered or "")


def test_many_groups_are_one_row() -> None:
    names = [f"G{n}" for n in range(40)]
    job = _job(
        _BASE.replace("set apply-groups G\n", "")
        + "".join(
            f"set apply-groups {name}\n"
            + _in_group([*_OTHER, "interfaces irb unit 101 bandwidth 1g"], name)
            for name in names
        ),
    )
    (row,) = _rows(job)
    assert "G0 (1 line(s))" in row
    assert " more" in row
    assert "G39" not in row


def test_the_output_is_read_as_the_same_config() -> None:
    """The groups of the output are those of its own parse, and nothing in
    it is renumbered again."""
    job = _job(_BASE + _in_group([
        *_OTHER, "interfaces irb unit 5 bandwidth 1g",
        "routing-options static route 198.51.100.0/24 next-hop irb.5",
    ]))
    first = JUNOS.parse(job.rendered or "")
    second = JUNOS.parse(JUNOS.render(first))
    assert first.group_content == second.group_content
    assert [i.name for i in first.interfaces] == [i.name for i in second.interfaces]
    assert not [r for r in first.dropped_tier3_sections if "->" in r]


def test_a_vlan_map_finds_the_unit_by_its_new_number() -> None:
    """The map moves VLAN 101, and its lines go as any moved VLAN's do."""
    job = _job(
        _BASE + _in_group([*_OTHER, "interfaces irb unit 5 bandwidth 1g",
                           "protocols ospf area 0 interface irb.5"]),
        {101: 300},
    )
    assert _group(job) == _OTHER
    assert "irb.300" in (job.rendered or "")
    assert "irb.101" not in (job.rendered or "")
    assert [w for w in job.warnings if "2 line(s) of the apply-group G" in w]
