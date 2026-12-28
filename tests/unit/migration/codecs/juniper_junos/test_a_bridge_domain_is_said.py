"""A Junos bridge domain connects interfaces, and no output does: a row
names the domain and the interfaces, and the job is ``partial``.

The statements are those of Juniper's MX examples (``bridge-domains``
at ``[edit]`` and in a virtual switch; ``family bridge`` with
``interface-mode`` and ``vlan-id`` or ``vlan-id-list``).  No committed
input has one, so every text here is typed.
"""

from __future__ import annotations

import pytest

from netcanon.migration._tier3_detection import LEFT_OUT_ROWS_SHOWN
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_NAMED = (
    "set interfaces ge-0/0/1 unit 10 encapsulation vlan-bridge\n"
    "set interfaces ge-0/0/1 unit 10 vlan-id 10\n"
    "set bridge-domains BD10 domain-type bridge\n"
    "set bridge-domains BD10 vlan-id 10\n"
    "set bridge-domains BD10 interface ge-0/0/1.10\n"
    "set bridge-domains BD10 interface ae1.10\n"
)
_ACCESS = (
    "set interfaces ge-0/0/1 unit 0 family bridge interface-mode access\n"
    "set interfaces ge-0/0/1 unit 0 family bridge vlan-id 10\n"
)
_TRUNK = (
    "set interfaces ge-0/0/2 unit 0 family bridge interface-mode trunk\n"
    "set interfaces ge-0/0/2 unit 0 family bridge vlan-id-list 10-20\n"
)


def _rows(text: str) -> list[str]:
    """The rows that hold a job for a bridge domain."""
    tree = get_codec("juniper_junos").parse(f"set system host-name r1\n{text}")
    return [
        row for row in tree.dropped_tier3_sections
        if row.endswith("the job is partial for this") and "bridge" in row
    ]


def _status(text: str, target: str = "arista_eos") -> str:
    return run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec(target),
        f"set system host-name r1\n{text}", port_rename_map={},
    ).status.value


def test_a_domain_that_names_its_interfaces() -> None:
    (row,) = _rows(_NAMED)
    assert row.startswith("set bridge-domains BD10: it connects ge-0/0/1.10, ae1.10, ")


def test_two_domains_are_two_rows() -> None:
    rows = _rows(_NAMED + "set bridge-domains BD20 interface ge-0/0/3.0\n")
    assert [row.split(":")[0] for row in rows] == ["set bridge-domains BD10", "set bridge-domains BD20"]
    assert "ge-0/0/3.0" not in rows[0]


def test_a_domain_of_a_virtual_switch() -> None:
    """Of one name in two instances: two domains."""
    rows = _rows(
        "set routing-instances VS1 instance-type virtual-switch\n"
        "set routing-instances VS1 bridge-domains BD interface ge-0/0/1.10\n"
        "set routing-instances VS2 bridge-domains BD interface ge-0/0/2.10\n"
    )
    assert [row.split(",")[0] for row in rows] == [
        "set bridge-domains BD of routing instance VS1: it connects ge-0/0/1.10",
        "set bridge-domains BD of routing instance VS2: it connects ge-0/0/2.10",
    ]


def test_units_that_join_by_their_vlans() -> None:
    (row,) = _rows(_ACCESS + _TRUNK)
    assert row.startswith("interfaces ge-0/0/1.0, ge-0/0/2.0: family bridge puts a unit into ")


def test_the_form_with_braces() -> None:
    text = (
        "bridge-domains {\n    BD10 {\n        vlan-id 10;\n"
        "        interface ge-0/0/1.10;\n        interface ae1.10;\n    }\n}\n"
    )
    rows = get_codec("juniper_junos").parse(text).dropped_tier3_sections
    assert any(row.startswith("set bridge-domains BD10: it connects ge-0/0/1.10, ae1.10, ") for row in rows)


def test_a_group_that_is_applied_and_one_that_is_not() -> None:
    line = "set groups G bridge-domains BD10 interface ge-0/0/1.10\n"
    assert len(_rows(f"{line}set apply-groups G\n")) == 1
    assert _rows(line) == []


@pytest.mark.parametrize("text", [
    "set bridge-domains BD10 vlan-id 10\n",
    "set bridge-domains BD10 routing-interface irb.10\n",
    f"{_NAMED}deactivate bridge-domains BD10\n",
    f"{_NAMED}delete bridge-domains\n",
    f"{_ACCESS}set interfaces ge-0/0/1 disable\n",
    f"{_ACCESS}set interfaces ge-0/0/1 unit 0 disable\n",
    f"{_ACCESS}deactivate interfaces ge-0/0/1\n",
    "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24\n",
    "set interfaces ge-0/0/1 unit 0 family ethernet-switching vlan members v10\nset vlans v10 vlan-id 10\n",
])
def test_what_says_nothing(text: str) -> None:
    assert _rows(text) == []


@pytest.mark.parametrize("target", list_public_codecs())
@pytest.mark.parametrize("text", [_NAMED, _ACCESS + _TRUNK], ids=["named", "by VLAN"])
def test_the_job_is_partial_onto_every_target(text: str, target: str) -> None:
    assert _status(text, target) == "partial"


def test_the_job_of_a_config_without_one() -> None:
    """The other side: what is partial above is partial for its row."""
    assert _status("set interfaces ge-0/0/1 description a\n") == "completed"


def test_a_domains_name_is_in_no_other_row() -> None:
    """The level has a row, and an operator's word is not in it."""
    rows = get_codec("juniper_junos").parse(
        "set system host-name r1\nset bridge-domains blue vlan-id 10\n"
    ).dropped_tier3_sections
    assert rows == ["set bridge-domains"]


def test_the_rows_are_bounded() -> None:
    more = 7
    rows = _rows("".join(
        f"set bridge-domains BD{n} interface ge-0/0/1.{n}\n" for n in range(LEFT_OUT_ROWS_SHOWN + more)
    ))
    assert len(rows) == LEFT_OUT_ROWS_SHOWN + 1
    assert f"{more} more bridge(s)" in rows[-1]


def test_a_name_that_is_no_name_is_not_shown() -> None:
    (row,) = _rows('set bridge-domains "<b>x</b>" interface ge-0/0/1.10\n')
    assert "<b>" not in row
    assert "(a name not shown)" in row


def _addresses(text: str) -> dict[str, str]:
    """By interface, its first address, of a config with an ``irb``."""
    tree = get_codec("juniper_junos").parse(
        "set system host-name r1\n"
        "set interfaces irb unit 5 family inet address 192.0.2.1/24\n"
        "set interfaces irb unit 6 family inet address 198.51.100.1/24\n" + text
    )
    return {i.name: i.ipv4_addresses[0].ip for i in tree.interfaces if i.ipv4_addresses}


@pytest.mark.parametrize(("text", "expected"), [
    ("", {"irb.5": "192.0.2.1", "irb.6": "198.51.100.1"}),
    # The domain's number is its VLAN's; the unit's is any.
    ("set bridge-domains A vlan-id 10\nset bridge-domains A routing-interface irb.5\n",
     {"irb.6": "198.51.100.1", "irb.10": "192.0.2.1"}),
    ("set bridge-domains A routing-interface irb.5\nset bridge-domains A vlan-id 10\n",
     {"irb.6": "198.51.100.1", "irb.10": "192.0.2.1"}),
    # Two that take each other's.
    ("set bridge-domains A vlan-id 6\nset bridge-domains A routing-interface irb.5\n"
     "set bridge-domains B vlan-id 5\nset bridge-domains B routing-interface irb.6\n",
     {"irb.5": "198.51.100.1", "irb.6": "192.0.2.1"}),
    # One of a virtual switch.
    ("set routing-instances VS bridge-domains A vlan-id 10\n"
     "set routing-instances VS bridge-domains A routing-interface irb.5\n",
     {"irb.6": "198.51.100.1", "irb.10": "192.0.2.1"}),
    # A domain with no number says nothing of the unit's.
    ("set bridge-domains A vlan-id none\nset bridge-domains A routing-interface irb.5\n",
     {"irb.5": "192.0.2.1", "irb.6": "198.51.100.1"}),
])
def test_a_routed_unit_goes_by_its_domains_vlan(text: str, expected: dict[str, str]) -> None:
    assert _addresses(text) == expected


def test_the_row_says_which_unit_moved() -> None:
    text = (
        "set system host-name r1\nset interfaces irb unit 5 family inet address 192.0.2.1/24\n"
        "set bridge-domains A vlan-id 10\nset bridge-domains A routing-interface irb.5\n"
    )
    job = run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec("arista_eos"), text, port_rename_map={},
    )
    assert "interface Vlan10\n" in job.rendered
    assert "Vlan5" not in job.rendered
    (row,) = [r for r in job.dropped_tier3_sections if "irb.5 -> irb.10" in r]
    assert "`routing-interface`" in row


def _two_domains(first: str, second: str, one: int, other: int, second_vlan: int = 10) -> str:
    """Two bridge domains, the first of VLAN 10, each with a routed unit."""
    return (
        "set system host-name r1\n"
        f"set interfaces irb unit {one} family inet address 192.0.2.1/24\n"
        f"set interfaces irb unit {other} family inet address 198.51.100.1/24\n"
        f"set {first} vlan-id 10\nset {first} routing-interface irb.{one}\n"
        f"set {second} vlan-id {second_vlan}\nset {second} routing-interface irb.{other}\n"
    )


_VS1 = "routing-instances VS1 bridge-domains A"
_VS2 = "routing-instances VS2 bridge-domains B"


@pytest.mark.parametrize("target", ["arista_eos", "juniper_junos"])
@pytest.mark.parametrize(("first", "second", "one", "other"), [
    (_VS1, _VS2, 5, 6),
    ("bridge-domains A", _VS2, 10, 11),
    (_VS2, "bridge-domains A", 11, 10),
], ids=["two virtual switches", "the router's first", "the router's second"])
def test_two_domains_of_one_number(first: str, second: str, one: int, other: int, target: str) -> None:
    """An output has one VLAN 10: the second unit's address is in none,
    so its row says why and the job is ``partial``."""
    job = run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec(target),
        _two_domains(first, second, one, other), port_rename_map={},
    )
    assert job.status.value == "partial"
    assert "192.0.2.1" in job.rendered
    assert "198.51.100.1" not in job.rendered
    (row,) = [r for r in job.dropped_tier3_sections if r.startswith(f"interfaces irb.{other}: ")]
    assert "the unit's VLAN has the number of another VLAN" in row
    assert "of no VLAN" not in row
    assert row.endswith("the job is partial for this")


def test_two_domains_of_two_numbers() -> None:
    """The other side: both addresses are in the output, and no row
    holds the job."""
    job = run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec("arista_eos"),
        _two_domains(_VS1, _VS2, 5, 6, second_vlan=20), port_rename_map={},
    )
    assert job.status.value == "completed"
    assert "interface Vlan10\n   ip address 192.0.2.1/24" in job.rendered
    assert "interface Vlan20\n   ip address 198.51.100.1/24" in job.rendered
