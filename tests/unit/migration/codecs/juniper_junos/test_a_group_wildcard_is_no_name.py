"""A configuration group's wildcard is given to the names it matches.

``set groups G interfaces <ge-*> mtu 9000`` gives an MTU to every
interface the config states whose name matches ``ge-*``.  Up to 0.8.1
the parser read ``<ge-*>`` as a name: an interface called ``<ge-*>``,
written onto every target, and what the group gave went to no port.

Juniper, "Using Wildcards with Configuration Groups": a pattern is "enclosed
in angle brackets"; it matches "existing statements in the
configuration"; and "the first item encountered in the configuration
that matches is used" -- in its example every matching group gives, and
"The preference value from <*a*> overrides the preference in <*b*>".
What each config here gives each port is typed by hand beside it, and
each target's output is read as text for the pattern.

See also ``test_groups_and_deletes.py``.
"""

from __future__ import annotations

import pytest

import netcanon.migration.codecs  # noqa: F401  (registers the codecs)
from netcanon.migration.codecs.juniper_junos.group_wildcards import (
    DEEPEST,
    LONGEST,
    Pattern,
    read_pattern,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan

TEXT = (
    "set system host-name r1\n"
    "set groups G interfaces <ge-*> mtu 9014\n"
    "set groups G interfaces <*> description from-group\n"
    "set groups G interfaces <xe-0/0/[0-1]> unit <*> family inet mtu 1400\n"
    "set apply-groups G\n"
    "set interfaces ge-0/0/1 unit 0 family inet address 10.1.1.1/24\n"
    "set interfaces ge-0/0/2 description own\n"
    "set interfaces xe-0/0/1 unit 0 family inet address 10.2.2.1/24\n"
    "set interfaces xe-0/0/5 unit 0 family inet address 10.3.3.1/24\n"
    "set interfaces interface-range R member ge-0/0/9\n"
)

#: name -> (mtu, ip_mtu, description), typed by hand: the MTU is the
#: payload (``mtu 9014`` less its 14-byte header); ``ge-0/0/2`` keeps
#: its own description; ``xe-0/0/5`` is outside ``[0-1]``; the range
#: member is stated by no ``interfaces <name>`` line, and gets nothing.
GIVEN = {
    "ge-0/0/1": (9000, None, "from-group"),
    "ge-0/0/2": (9000, None, "own"),
    "ge-0/0/9": (None, None, ""),
    "xe-0/0/1": (None, 1400, "from-group"),
    "xe-0/0/5": (None, None, "from-group"),
}

#: The words of the patterns, as an output might hold them.
_PATTERN_WORDS = ("<ge-*>", "<*>", "<xe-0/0/[0-1]>", "&lt;*&gt;", "&lt;ge-*&gt;", "ge-*")


def _parse(text: str):
    return get_codec("juniper_junos").parse(text)


def _given(text: str) -> dict[str, tuple[int | None, int | None, str]]:
    return {i.name: (i.mtu, i.ip_mtu, i.description) for i in _parse(text).interfaces}


def test_a_wildcard_is_given_to_the_names_it_matches() -> None:
    assert _given(TEXT) == GIVEN
    assert _parse(TEXT).dropped_tier3_sections == []


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
def test_no_target_writes_the_pattern_as_a_name(target: str) -> None:
    """A Junos output writes the group back as it was (its ``set groups``
    lines), and no other line holds a pattern; no other output holds one
    at all."""
    job = run_plan(get_codec("juniper_junos"), get_codec(target), TEXT)
    out = job.rendered or ""
    assert out, (target, job.error)
    lines = out.splitlines()
    if target == "juniper_junos":
        lines = [ln for ln in lines if not ln.startswith("set groups ")]
    held = [ln for ln in lines if any(word in ln for word in _PATTERN_WORDS)]
    assert held == [], (target, held)


def test_the_first_item_wins_and_the_top_level_over_both() -> None:
    """Both items give; where they give one value, the one the group
    names first is kept, and a value the top level states over both."""
    def text(first: str, second: str) -> str:
        return (
            "set system host-name r1\n"
            f"set groups G interfaces {first}\n"
            f"set groups G interfaces {second}\n"
            "set apply-groups G\n"
            "set interfaces ge-0/0/1 unit 0 family inet address 10.1.1.1/24\n"
            "set interfaces ge-0/0/2 mtu 1614\n"
        )
    jumbo, small = "<ge-*> mtu 9014", "<*> mtu 1514"
    assert _given(text(jumbo, small))["ge-0/0/1"][0] == 9000
    assert _given(text(small, jumbo))["ge-0/0/1"][0] == 1500
    assert _given(text(jumbo, small))["ge-0/0/2"][0] == 1600
    # Two items that give different statements both give.
    both = _given(text("<ge-*> mtu 9014", "<*> description d"))["ge-0/0/1"]
    assert both == (9000, None, "d")


def test_a_name_written_out_in_the_group_is_an_item_too() -> None:
    """The group names ``ge-0/0/1`` before its pattern: the name's MTU is
    kept, and the pattern's description given as well."""
    text = (
        "set system host-name r1\n"
        "set groups G interfaces ge-0/0/1 mtu 1614\n"
        "set groups G interfaces <*> mtu 9014\n"
        "set groups G interfaces <*> description d\n"
        "set apply-groups G\n"
        "set interfaces ge-0/0/1 unit 0 family inet address 10.1.1.1/24\n"
    )
    assert _given(text)["ge-0/0/1"] == (1600, None, "d")


def test_a_group_that_is_not_applied_gives_nothing() -> None:
    text = TEXT.replace("set apply-groups G\n", "")
    assert {name: given[0] for name, given in _given(text).items()} == dict.fromkeys(GIVEN)


def test_a_deactivated_interface_is_not_a_name_it_matches() -> None:
    text = TEXT + "deactivate interfaces ge-0/0/1\n"
    assert "ge-0/0/1" not in _given(text)
    assert _given(text)["ge-0/0/2"][0] == 9000


def test_the_form_the_device_prints() -> None:
    """The hierarchical form gives what its ``display set`` form gives."""
    blocks = (
        "system {\n    host-name r1;\n}\n"
        "groups {\n    G {\n        interfaces {\n"
        "            <ge-*> {\n                mtu 9014;\n            }\n"
        "            \"<xe-0/0/[0-1]>\" {\n                unit <*> {\n"
        "                    family inet {\n                        mtu 1400;\n"
        "                    }\n                }\n            }\n"
        "        }\n    }\n}\n"
        "apply-groups G;\n"
        "interfaces {\n    ge-0/0/1 {\n        unit 0 {\n            family inet {\n"
        "                address 10.1.1.1/24;\n            }\n        }\n    }\n"
        "    xe-0/0/1 {\n        unit 0 {\n            family inet {\n"
        "                address 10.2.2.1/24;\n            }\n        }\n    }\n}\n"
    )
    flat = (
        "set system host-name r1\n"
        "set groups G interfaces <ge-*> mtu 9014\n"
        "set groups G interfaces <xe-0/0/[0-1]> unit <*> family inet mtu 1400\n"
        "set apply-groups G\n"
        "set interfaces ge-0/0/1 unit 0 family inet address 10.1.1.1/24\n"
        "set interfaces xe-0/0/1 unit 0 family inet address 10.2.2.1/24\n"
    )
    assert _given(blocks) == _given(flat) == {
        "ge-0/0/1": (9000, None, ""), "xe-0/0/1": (None, 1400, ""),
    }


def test_a_pattern_not_read_is_a_row_and_gives_nothing() -> None:
    text = (
        "set system host-name r1\n"
        "set groups G interfaces <ge-[0-1> mtu 9014\n"
        "set apply-groups G\n"
        "set interfaces ge-0/0/1 unit 0 family inet address 10.1.1.1/24\n"
    )
    tree = _parse(text)
    assert [i.name for i in tree.interfaces] == ["ge-0/0/1"]
    assert tree.interfaces[0].mtu is None
    assert tree.dropped_tier3_sections == ["set groups G interfaces <ge-[0-1>"]


def test_a_pattern_too_deep_is_a_row() -> None:
    """A pattern :data:`DEEPEST` words or more into its statement is a
    row; one less deep is read."""
    base = "set interfaces ge-0/0/1 unit 0 family inet address 10.1.1.1/24"
    deep = "interfaces ge-0/0/1 unit 0 family inet address 10.1.1.1/24 vrrp-group <*>"
    shallow = "interfaces ge-0/0/1 unit 0 family inet address <*>"
    assert deep.split().index("<*>") >= DEEPEST > shallow.split().index("<*>")

    def text(group: str) -> str:
        return f"set system host-name r1\nset groups G {group} x\nset apply-groups G\n{base}\n"
    assert "set groups G " + deep in _parse(text(deep)).dropped_tier3_sections
    assert not any("<*>" in str(row) for row in _parse(text(shallow)).dropped_tier3_sections)


def test_a_name_only_a_group_states_is_a_row() -> None:
    """Whether the device matches a name that another group gives is not
    established: such a name gets nothing, and the pattern is a row."""
    text = (
        "set system host-name r1\n"
        "set groups H interfaces ge-0/0/7 description h\n"
        "set groups G interfaces <*> mtu 9014\n"
        "set apply-groups H\n"
        "set apply-groups G\n"
        "set interfaces ge-0/0/1 unit 0 family inet address 10.1.1.1/24\n"
    )
    tree = _parse(text)
    assert _given(text) == {"ge-0/0/1": (9000, None, ""), "ge-0/0/7": (None, None, "h")}
    assert tree.dropped_tier3_sections == ["set groups G interfaces <*>"]


@pytest.mark.parametrize(
    ("word", "name", "matches"),
    [
        ("<*>", "ge-0/0/1", True),
        ("<*>", "", True),
        ("<ge-*>", "ge-0/0/1", True),
        ("<ge-*>", "xe-0/0/1", False),
        ("<ge-*>", "GE-0/0/1", False),
        ("<*-0/0/1>", "ge-0/0/1", True),
        ("<ge-0/0/?>", "ge-0/0/1", True),
        ("<ge-0/0/?>", "ge-0/0/10", False),
        ("<ge-0/0/[1-3]>", "ge-0/0/2", True),
        ("<ge-0/0/[1-3]>", "ge-0/0/4", False),
        ("<ge-0/0/[!1-3]>", "ge-0/0/4", True),
        ("<ge-0/0/[!1-3]>", "ge-0/0/2", False),
        ("<[gx]e-*>", "xe-0/0/0", True),
        ("<[]x]>", "]", True),
        ("<*a*>", "abcd", True),
        ("<*b*>", "acd", False),
        ("<a*b*c>", "a" * 200 + "b" + "x" * 200, False),
    ],
)
def test_a_pattern_reads_as_the_shell_does(word: str, name: str, matches: bool) -> None:
    pattern = read_pattern(word)
    assert pattern is not None
    assert pattern.matches(name) is matches


def test_what_is_not_read() -> None:
    assert read_pattern("<ge-[0-1>") is None
    assert read_pattern("<" + "a" * (LONGEST - 1) + ">") is None
    assert isinstance(read_pattern("<" + "a" * (LONGEST - 2) + ">"), Pattern)
