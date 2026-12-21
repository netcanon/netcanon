"""A group applied below the top gives its level what it holds there.

``set interfaces ge-0/0/1 apply-groups G`` gives ``ge-0/0/1`` what the
group ``G`` holds under ``interfaces ge-0/0/1`` -- written out, or under
a pattern that matches the word (``interfaces <*>``).  Up to 0.8.2 the
statement was a row and the group gave nothing.

Juniper, on applying groups: "Groups listed in nested apply-groups
statements take priority over groups in outer statements"; "Values
specified at the specific hierarchy level override values inherited
from the configuration group"; and in one list "The configuration data
in the first group takes priority".  Juniper's one example below the
top writes the level's whole path in the group (``groups one protocols
bgp group <*a*>`` applied at ``protocols bgp group abcd``): its
``preference`` comes from ``<*a*>``, the first item, over the group's
own ``abcd``.  What each config here gives each port is typed by hand
beside it.

See also ``test_a_group_wildcard_is_no_name.py`` and
``test_groups_and_deletes.py``.
"""

from __future__ import annotations

import pytest

import netcanon.migration.codecs  # noqa: F401  (registers the codecs)
from netcanon.migration.codecs.juniper_junos.group_wildcards import DEEPEST
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan

PORTS = (
    "set interfaces ge-0/0/1 unit 0 family inet address 10.1.1.1/24\n"
    "set interfaces ge-0/0/2 unit 0 family inet address 10.1.2.1/24\n"
)


def _parse(text: str):
    return get_codec("juniper_junos").parse(text)


def _given(text: str) -> dict[str, tuple[int | None, str]]:
    return {i.name: (i.mtu, i.description) for i in _parse(text).interfaces}


def test_juniper_s_example_on_a_port() -> None:
    """Juniper's example, on an interface: every item of the group that
    matches the level gives, and where two give one value the first
    item's is kept -- the patterns ahead of the name written out."""
    text = (
        "set groups G interfaces <*/1> description first\n"
        "set groups G interfaces <ge-*> mtu 9014\n"
        "set groups G interfaces <ge-*> description second\n"
        "set groups G interfaces ge-0/0/1 mtu 1614\n"
        "set groups G interfaces ge-0/0/1 description third\n"
        "set interfaces ge-0/0/1 apply-groups G\n" + PORTS
    )
    # mtu 9014 less its 14-byte header; ge-0/0/2 is not given the group.
    assert _given(text) == {"ge-0/0/1": (9000, "first"), "ge-0/0/2": (None, "")}
    assert _parse(text).dropped_tier3_sections == []


def test_only_what_the_group_holds_under_the_level() -> None:
    text = (
        "set groups G interfaces ge-0/0/1 mtu 9014\n"
        "set groups G interfaces ge-0/0/2 mtu 9014\n"
        "set groups G system host-name from-g\n"
        "set interfaces ge-0/0/1 apply-groups G\n" + PORTS
    )
    assert _given(text) == {"ge-0/0/1": (9000, ""), "ge-0/0/2": (None, "")}
    assert _parse(text).hostname == ""


def test_a_group_below_over_the_top_s_and_the_level_s_own_over_both() -> None:
    text = (
        "set groups TOP interfaces <*> mtu 1514\n"
        "set groups LOW interfaces <*> mtu 9014\n"
        "set apply-groups TOP\n"
        "set interfaces ge-0/0/1 apply-groups LOW\n"
        "set interfaces ge-0/0/3 apply-groups LOW\n"
        "set interfaces ge-0/0/3 mtu 1614\n" + PORTS
    )
    assert _given(text) == {
        "ge-0/0/1": (9000, ""), "ge-0/0/2": (1500, ""), "ge-0/0/3": (1600, ""),
    }


@pytest.mark.parametrize("inner_first", [False, True], ids=["outer line first", "inner line first"])
def test_an_inner_level_over_an_outer_one(inner_first: bool) -> None:
    outer = "set interfaces apply-groups OUT\n"
    inner = "set interfaces ge-0/0/1 apply-groups IN\n"
    text = (
        "set groups OUT interfaces <*> mtu 1514\n"
        "set groups IN interfaces <*> mtu 9014\n"
        + (inner + outer if inner_first else outer + inner) + PORTS
    )
    assert _given(text) == {"ge-0/0/1": (9000, ""), "ge-0/0/2": (1500, "")}


@pytest.mark.parametrize(("listed", "mtu"), [("[ A B ]", 9000), ("[ B A ]", 1500)])
def test_in_one_list_the_first_group(listed: str, mtu: int) -> None:
    text = (
        "set groups A interfaces <*> mtu 9014\n"
        "set groups B interfaces <*> mtu 1514\n"
        f"set interfaces ge-0/0/1 apply-groups {listed}\n" + PORTS
    )
    assert _given(text)["ge-0/0/1"] == (mtu, "")


def test_apply_groups_except_keeps_a_level_from_it() -> None:
    text = (
        "set groups G interfaces <*> mtu 9014\n"
        "set interfaces apply-groups G\n"
        "set interfaces ge-0/0/2 apply-groups-except G\n" + PORTS
    )
    assert _given(text) == {"ge-0/0/1": (9000, ""), "ge-0/0/2": (None, "")}


def test_a_pattern_below_the_level_is_matched_too() -> None:
    """``unit <*>`` under the level matches the units the config states
    there."""
    text = (
        "set groups G interfaces <*> unit <*> family inet mtu 1400\n"
        "set interfaces ge-0/0/1 apply-groups G\n" + PORTS
    )
    ip_mtu = {i.name: i.ip_mtu for i in _parse(text).interfaces}
    assert ip_mtu == {"ge-0/0/1": 1400, "ge-0/0/2": None}


def test_a_group_that_holds_nothing_or_a_level_too_deep_is_a_row() -> None:
    absent = _parse("set interfaces ge-0/0/1 apply-groups NONE\n" + PORTS)
    assert absent.dropped_tier3_sections == ["set interfaces ge-0/0/1 apply-groups"]
    level = "interfaces ge-0/0/1 unit 0 family inet address 10.1.1.1/24 vrrp-group 1"
    assert len(level.split()) >= DEEPEST
    deep = _parse(
        "set groups G interfaces <*> mtu 9014\n"
        f"set {level} apply-groups G\n" + PORTS
    )
    assert deep.dropped_tier3_sections == [f"set {level} apply-groups"]
    assert {i.name: i.mtu for i in deep.interfaces} == {"ge-0/0/1": None, "ge-0/0/2": None}


@pytest.mark.parametrize("line", [
    "deactivate interfaces ge-0/0/1 apply-groups G",
    "deactivate interfaces ge-0/0/1 apply-groups",
    "delete interfaces ge-0/0/1 apply-groups",
])
def test_a_statement_deactivated_or_deleted_gives_nothing(line: str) -> None:
    text = (
        "set groups G interfaces <*> mtu 9014\n"
        "set interfaces ge-0/0/1 apply-groups G\n" + PORTS + line + "\n"
    )
    assert _given(text) == {"ge-0/0/1": (None, ""), "ge-0/0/2": (None, "")}


def test_what_no_reader_takes_of_what_it_gives_is_a_row() -> None:
    tree = _parse(
        "set groups G system services ssh\n"
        "set system apply-groups G\n" + PORTS
    )
    assert tree.dropped_tier3_sections == ["set system services ssh"]


def test_the_form_the_device_prints() -> None:
    blocks = (
        "groups {\n    G {\n        interfaces {\n"
        "            <*> {\n                mtu 9014;\n            }\n"
        "        }\n    }\n}\n"
        "interfaces {\n    ge-0/0/1 {\n        apply-groups G;\n"
        "        unit 0 {\n            family inet {\n"
        "                address 10.1.1.1/24;\n            }\n        }\n    }\n"
        "    ge-0/0/2 {\n        unit 0 {\n            family inet {\n"
        "                address 10.1.2.1/24;\n            }\n        }\n    }\n}\n"
    )
    flat = (
        "set groups G interfaces <*> mtu 9014\n"
        "set interfaces ge-0/0/1 apply-groups G\n" + PORTS
    )
    assert _given(blocks) == _given(flat) == {"ge-0/0/1": (9000, ""), "ge-0/0/2": (None, "")}


_TEXT = (
    "set system host-name r1\n"
    "set groups G interfaces <*> mtu 9014\n"
    "set groups G interfaces <*> description from-g\n"
    "set interfaces ge-0/0/1 apply-groups G\n" + PORTS
)


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
def test_every_target_writes_what_the_group_gave(target: str) -> None:
    """No output holds the statement or a pattern, and every output
    holds what the group gave the port."""
    job = run_plan(get_codec("juniper_junos"), get_codec(target), _TEXT)
    out = job.rendered or ""
    assert out, (target, job.error)
    held = [ln for ln in out.splitlines() if "apply-groups" in ln or "<*>" in ln or "&lt;*" in ln]
    assert held == [], (target, held)
    assert "from-g" in out, target
