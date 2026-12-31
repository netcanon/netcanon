"""
Which ports a Junos ``interface-range`` gives its statements to.

A ``member-range`` was not read, so a port the config names only there
was in no output, and one the range disables could come up; and a
``member`` with a wildcard became an interface of that name
(``ge-0/0/*``), which no device has.  What each form means is typed
here by hand, from Juniper's pages on interface ranges.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.canonical.intent import CanonicalIntent
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.limits import LimitExceeded
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_HEAD = "set system host-name fakeHost\n"
_A = "set interfaces interface-range fakeRange "


def _parse(*lines: str) -> CanonicalIntent:
    return get_codec("juniper_junos").parse(_HEAD + "\n".join(lines) + "\n")


def _rows(intent: CanonicalIntent) -> list[str]:
    return [row for row in intent.dropped_tier3_sections if row.startswith("interfaces interface-range")]


@pytest.mark.parametrize(("lines", "ports"), [
    (["member-range ge-0/0/1 to ge-0/0/4"], ["ge-0/0/1", "ge-0/0/2", "ge-0/0/3", "ge-0/0/4"]),
    (["member-range xe-1/2/9 to xe-1/2/11"], ["xe-1/2/9", "xe-1/2/10", "xe-1/2/11"]),
    (["member-range ge-0/0/7 to ge-0/0/7"], ["ge-0/0/7"]),
    # Two forms in one range, and a port in both: each port once.
    (["member-range ge-0/0/1 to ge-0/0/2", "member ge-0/0/2", "member ge-0/0/8"],
     ["ge-0/0/1", "ge-0/0/2", "ge-0/0/8"]),
    # The vendor's own two forms with square brackets.
    (['member "et-0/[1-3]/0"'], ["et-0/1/0", "et-0/2/0", "et-0/3/0"]),
    (['member "et-0/[1,2,5]/3"'], ["et-0/1/3", "et-0/2/3", "et-0/5/3"]),
    (['member "ge-[0-1]/0/[1,3-4]"'],
     ["ge-0/0/1", "ge-0/0/3", "ge-0/0/4", "ge-1/0/1", "ge-1/0/3", "ge-1/0/4"]),
    # A port and its unit 0 are one port.
    (["member ge-0/0/1", "member ge-0/0/1.0"], ["ge-0/0/1"]),
    (["member-range ge-0/0/1.0 to ge-0/0/2.0"], ["ge-0/0/1", "ge-0/0/2"]),
    # A member that is no port of the four numbers keeps its name.
    (["member ae3"], ["ae3"]),
])
def test_each_form_names_its_ports(lines: list[str], ports: list[str]) -> None:
    intent = _parse(*(_A + line for line in (*lines, "description fakeText")))
    assert sorted(i.name for i in intent.interfaces) == sorted(ports)
    assert {i.description for i in intent.interfaces} == {"fakeText"}
    assert _rows(intent) == []


@pytest.mark.parametrize("codec", list_public_codecs())
def test_a_port_that_is_off_through_its_range_is_off_on_every_target(codec: str) -> None:
    """Also a port nothing but the range names: a port that comes up by
    itself is worse than one that is missing."""
    lines = (
        "member-range ge-0/0/1 to ge-0/0/2", 'member "ge-0/0/[5-6]"', "disable", "description fakeText",
    )
    target = get_codec(codec)
    job = run_plan_with_checked_names(
        get_codec("juniper_junos"), target, _HEAD + "".join(f"{_A}{line}\n" for line in lines),
        port_rename_map={},
    )
    back = [i for i in target.parse(job.rendered).interfaces if i.description == "fakeText"]
    assert len(back) == 4
    assert [i.enabled for i in back] == [False] * 4
    # And in the text, by the words of each target.
    off = len(re.findall(r"^\s*(?:shutdown|disable|set status down)\s*$|disabled=yes", job.rendered, re.M))
    off += job.rendered.count("<enabled>false</enabled>") + job.rendered.count("AUTO-RANGE-1 disable") * 4
    if codec == "opnsense":  # off is an interface with no <enable>
        off = 0 if "<enable>" in job.rendered else 4
    assert off == 4


def test_a_range_across_slots_is_its_ends_and_the_ports_the_config_names() -> None:
    """How many ports a slot has is the device's to say.  "Between" goes
    by the numbers: port 9 is before port 46, and port 10 of slot 1 is
    after its port 2.  A port only another range names is named, and one
    with nothing but a tagged unit."""
    intent = _parse(
        _A + "member-range ge-0/0/46 to ge-1/0/2", _A + "description fakeText",
        "set interfaces interface-range other member-range ge-0/0/45 to ge-0/0/47",
        "set interfaces ge-1/0/1 unit 5 vlan-id 5",
        "set interfaces ge-0/0/9 mtu 1600", "set interfaces ge-1/0/10 mtu 1600",
        "set interfaces xe-0/0/47 mtu 1600",
    )
    assert sorted(i.name for i in intent.interfaces if i.description == "fakeText") == [
        "ge-0/0/46", "ge-0/0/47", "ge-1/0/1", "ge-1/0/2",
    ]
    assert _rows(intent) == [
        "interfaces interface-range fakeRange: a member-range goes over more than one slot or PIC, "
        "and the config does not say how many ports each has; it is given to its two ends and to the "
        "ports between that have a statement under interfaces, are in another interface-range or are "
        "in a routing instance, and any other is missing; the job is partial for this",
    ]


def test_a_port_only_a_routing_instance_names_is_off_with_its_range() -> None:
    """It has a record in the tree, and came out switched on."""
    intent = _parse(
        _A + "member-range ge-0/0/46 to ge-1/0/3", _A + "disable",
        "set routing-instances fakeVrf instance-type vrf",
        "set routing-instances fakeVrf interface ge-1/0/1.0",
        "set routing-instances fakeVrf interface ge-1/0/2.5",
    )
    assert {i.name: i.enabled for i in intent.interfaces} == {
        "ge-0/0/46": False, "ge-1/0/1": False, "ge-1/0/2": False, "ge-1/0/2.5": False, "ge-1/0/3": False,
    }
    assert [i.name for i in intent.interfaces if i.vrf] == ["ge-1/0/1", "ge-1/0/2.5"]


_SHUT = (
    ".  The range switches its ports off (disable): shut the ports that are not in the output "
    "by hand on the target"
)


_HELD = "; the job is partial for this"
_NOT_ALL_NAMED = [
    'member "ge-0/0/*"', "member-range ge-0/0/4 to ge-0/0/1", "member-range ge-0/0/46 to ge-1/0/2",
]


@pytest.mark.parametrize("line", _NOT_ALL_NAMED)
def test_a_range_that_switches_off_ports_it_cannot_name_says_so(line: str) -> None:
    """Those ports keep the target's own default, which is often up."""
    [on] = _rows(_parse(_A + line, _A + "mtu 9000"))
    [off] = _rows(_parse(_A + line, _A + "mtu 9000", _A + "disable"))
    assert off == on.removesuffix(_HELD) + _SHUT + _HELD


@pytest.mark.parametrize("line", _NOT_ALL_NAMED)
def test_a_job_is_partial_for_ports_the_output_does_not_have(line: str) -> None:
    """The name with the wildcard held it before, onto every other
    vendor, as a name nothing could read."""
    source = get_codec("juniper_junos")

    def job(text: str, codec: str) -> MigrationJob:
        return run_plan_with_checked_names(source, get_codec(codec), _HEAD + text, port_rename_map={})
    for codec in ("arista_eos", "juniper_junos"):
        held = job(f"{_A}{line}\n{_A}mtu 9000\n", codec)
        assert held.status.value == "partial"
        assert held.error is not None and held.error.startswith(
            "The output does not hold every interface, every interface's addresses or every static route "
            "as the source has them; 1 row(s) of what was not translated say what is missing, and why."
        )
        # A range that states nothing loses nothing.
        assert _rows(source.parse(f"{_HEAD}{_A}{line}\n")) == []
        assert job(f"{_A}{line}\n", codec).status.value == "completed"
        # Nor is a port lost with a range that has none.
        assert job(f"{_A}mtu 9000\n", codec).status.value == "completed"


def test_a_range_that_switches_off_has_a_row_apart() -> None:
    rows = _rows(_parse(*(
        f"set interfaces interface-range {name} {line}" for name in ("one", "two")
        for line in ('member "ge-0/0/*"', "mtu 9000", *(["disable"] if name == "two" else []))
    )))
    assert [row.partition(":")[0] for row in rows] == [
        "interfaces interface-range one", "interfaces interface-range two",
    ]
    assert [_SHUT in row for row in rows] == [False, True]


@pytest.mark.parametrize("line", [
    "member-range ge-0/0/4 to ge-0/0/1", "member-range ge-0/0/1 to xe-0/0/4", "member-range ge-0/0/1",
    "member-range ge-0/0/1 to ge-0/0/4 ge-0/0/9", "member-range ae0 to ae3",
    "member-range xe-0/0/1:0 to xe-0/0/1:3", "member-range ge-0/0/1 to ge-0/0/99999", "member-range",
])
def test_what_is_no_range_of_ports_is_given_to_none_and_said(line: str) -> None:
    intent = _parse(_A + line, _A + "description fakeText")
    assert intent.interfaces == []
    assert _rows(intent) == [
        "interfaces interface-range fakeRange: a member-range that does not go up from one port to "
        "another of the same type (<type>-<slot>/<pic>/<port>) is given to no port"
        "; the job is partial for this",
    ]


@pytest.mark.parametrize("member", [
    "ge-0/0/*", "ge-*/*/*", "<ge-*>", "ge-0/0/?", "ge-0/0/[4-1]", "ge-0/0/[1-]", "ge-0/0/[]", "et-5/[0-5]/*",
])
def test_a_wildcard_is_no_interface(member: str) -> None:
    """The name of a wildcard was an interface of the output."""
    intent = _parse(f'{_A}member "{member}"', _A + "member ge-0/0/3", _A + "description fakeText")
    assert [i.name for i in intent.interfaces] == ["ge-0/0/3"]
    assert _rows(intent) == [
        "interfaces interface-range fakeRange: a member that is a wildcard, other than numbers in "
        "square brackets, stands for as many ports as the platform has; it is given to no port"
        "; the job is partial for this",
    ]


def test_a_range_with_no_member_is_said_where_it_holds_something() -> None:
    assert _rows(_parse(_A + "mtu 9000")) == [
        "interfaces interface-range fakeRange: no member is stated, so what it holds is given to no port",
    ]
    assert _rows(_parse("set interfaces interface-range fakeRange")) == []


def test_a_row_names_a_few_ranges() -> None:
    [row] = _rows(_parse(*(f"set interfaces interface-range r{n} mtu 9000" for n in range(50))))
    assert "r0, r1, r2" in row and len(row) < 200


def test_the_range_defined_first_wins() -> None:
    """Of two ranges of the top level the first; one of the top level
    before a group's; a group's before a group applied after it.  The
    port's own statement before all."""
    def of(*lines: str) -> str:
        [port] = _parse(*lines).interfaces
        return port.description

    def stated(where: str, name: str) -> list[str]:
        return [
            f"{where} interfaces interface-range {name} member-range ge-0/0/1 to ge-0/0/1",
            f"{where} interfaces interface-range {name} description {name}",
        ]
    top = [*stated("set", "zz"), *stated("set", "aa")]
    groups = [
        *stated("set groups G", "gg"), *stated("set groups H", "hh"),
        "set apply-groups H", "set apply-groups G",
    ]
    assert of(*top) == "zz"
    assert of(*groups, *top) == "zz"
    assert of(*groups) == "hh"
    assert of(*groups, *top, "set interfaces ge-0/0/1 description own") == "own"


@pytest.mark.parametrize("lines", [
    ["member-range ge-0/0/0 to ge-0/0/9999"],
    ['member "ge-[0-9999]/[0-9999]/[0-9999]"'],
    [f"member-range ge-{slot}/0/0 to ge-{slot}/0/999" for slot in range(9)],
])
def test_the_ports_are_counted_before_one_is_made(lines: list[str]) -> None:
    with pytest.raises(LimitExceeded) as refused:
        _parse(*(_A + line for line in lines))
    assert refused.value.kind == "ports"


def test_a_port_map_reaches_a_port_only_the_range_names() -> None:
    job = run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec("arista_eos"),
        f"{_HEAD}{_A}member-range ge-0/0/1 to ge-0/0/2\n{_A}description fakeText\n",
        port_rename_map={"ge-0/0/1": "Ethernet40"},
    )
    assert sorted(re.findall(r"^interface (\S+)", job.rendered, re.M)) == ["Ethernet2", "Ethernet40"]


def test_from_junos_to_junos_the_ports_stand_and_no_wildcard_does() -> None:
    codec = get_codec("juniper_junos")
    job = run_plan_with_checked_names(
        codec, codec,
        f'{_HEAD}{_A}member-range ge-0/0/1 to ge-0/0/2\n{_A}member "ge-1/0/*"\n{_A}mtu 9014\n',
        port_rename_map={},
    )
    assert "*" not in job.rendered
    assert [(i.name, i.mtu) for i in codec.parse(job.rendered).interfaces] == [
        ("ge-0/0/1", 9000), ("ge-0/0/2", 9000),
    ]
