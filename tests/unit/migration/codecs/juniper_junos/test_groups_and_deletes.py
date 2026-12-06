"""What a Junos ``delete`` line takes out, and what a configuration
group gives when the config applies it nowhere, or below the top.

* ``delete <path>`` removes "the statement and all its subordinate
  statements and identifiers" (Juniper's CLI guide) from what the
  lines BEFORE it stated; a ``set`` after it states it again.  The
  parser read no ``delete`` line, and every deleted statement was
  translated.
* A ``wildcard`` command acts on the statements a pattern or a range
  matches; the text is refused in words.
* A group no ``apply-groups`` names is applied nowhere.  It was dropped
  and nothing said so; it is one left-out row (a path, never a value).
* An ``apply-groups`` below the top level is not applied there: a row
  names its path.  Read as a statement, ``set interfaces apply-groups
  G`` was an interface called ``apply-groups`` on every target.
  ``apply-groups-except`` keeps its level from a group applied at the
  top, and the group's statements under it are not given to it.

What each line means is typed out by hand beside it; the output of
every public codec is read for the address a deleted port had and for
the word ``apply-groups``; and each check is handed the defect it is
for.
"""

from __future__ import annotations

import functools
import re
from pathlib import Path

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.codecs.base import ParseError
from netcanon.migration.codecs.juniper_junos import parse as junos_parse
from netcanon.migration.codecs.juniper_junos.parse import read_intent
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

PUBLIC = list_public_codecs()
JUNOS_INPUTS = Path(__file__).resolve().parents[4] / "fixtures" / "real" / "junos"

_UNAPPLIED = (
    " (a configuration group no apply-groups statement names, which the "
    "source applies nowhere; not translated)"
)
_INACTIVE = " (deactivated in the source; not translated)"

ONE = "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24"
TWO = "set interfaces ge-0/0/2 unit 0 family inet address 198.51.100.5/30"


def _config(*lines: str) -> str:
    return "\n".join(lines) + "\n"


def _parse(*lines: str):
    return get_codec("juniper_junos").parse(_config(*lines))


def _addresses(tree) -> set[str]:
    return {address.ip for iface in tree.interfaces for address in iface.ipv4_addresses}


def _port(tree, name: str):
    return next((iface for iface in tree.interfaces if iface.name == name), None)


@functools.cache
def _plan(text: str, target: str) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec(target), text, port_rename_map={},
    )


def _lines_with(text: str, word: str) -> list[str]:
    """The lines of *text* in which *word* stands as a word of its own."""
    alone = re.compile(r"(?<![\w./:-])" + re.escape(word) + r"(?![\w./:-])")
    return [line.strip() for line in text.splitlines() if alone.search(line)]


# ---------------------------------------------------------------------------
# delete
# ---------------------------------------------------------------------------

#: Each text, and the addresses of the interfaces it leaves in force.
DELETES: dict[str, tuple[tuple[str, ...], set[str]]] = {
    "a port": ((ONE, TWO, "delete interfaces ge-0/0/1"), {"198.51.100.5"}),
    "a unit": ((ONE, TWO, "delete interfaces ge-0/0/1 unit 0"), {"198.51.100.5"}),
    "the address itself": (
        (ONE, TWO, "delete interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24"),
        {"198.51.100.5"},
    ),
    "every port": ((ONE, TWO, "delete interfaces"), set()),
    "everything": ((ONE, TWO, "delete"), set()),
    # A delete takes only what the lines BEFORE it stated.
    "before the set": (("delete interfaces ge-0/0/1", ONE, TWO), {"192.0.2.1", "198.51.100.5"}),
    "between two sets": (
        (ONE, "delete", TWO), {"198.51.100.5"},
    ),
    "set again": (
        (ONE, TWO, "delete interfaces ge-0/0/1",
         "set interfaces ge-0/0/1 unit 0 family inet address 203.0.113.9/24"),
        {"203.0.113.9", "198.51.100.5"},
    ),
    # By whole words: ``ge-0/0/1`` is not the beginning of ``ge-0/0/10``.
    "by whole words": (
        ("set interfaces ge-0/0/10 unit 0 family inet address 192.0.2.10/24", TWO,
         "delete interfaces ge-0/0/1"),
        {"192.0.2.10", "198.51.100.5"},
    ),
    "a path that is not there": ((ONE, TWO, "delete interfaces ge-0/0/9"), {"192.0.2.1", "198.51.100.5"}),
    "from a list": (
        ("set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24",
         "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.2/24", TWO,
         "delete interfaces ge-0/0/1 unit 0 family inet address [ 192.0.2.1/24 192.0.2.2/24 ]"),
        {"198.51.100.5"},
    ),
}


@pytest.mark.parametrize("case", sorted(DELETES))
def test_a_delete_takes_what_came_before_it(case: str) -> None:
    lines, kept = DELETES[case]
    tree = _parse(*lines)
    assert _addresses(tree) == kept
    assert tree.dropped_tier3_sections == []


def test_a_leaf_and_a_quoted_value() -> None:
    tree = _parse(
        "set system host-name r1",
        'set interfaces ge-0/0/2 description "two words"', "set interfaces ge-0/0/2 mtu 9000", TWO,
        'delete interfaces ge-0/0/2 description "two words"', "delete interfaces ge-0/0/2 mtu",
        "delete system host-name",
    )
    port = _port(tree, "ge-0/0/2")
    assert port is not None and port.description == "" and port.mtu is None
    assert tree.hostname == ""


def test_a_delete_takes_a_deactivation_with_it() -> None:
    """Deleted, a statement is gone and its mark with it: stated again,
    it is in force.  A deactivation after the delete stands, and one
    over a path the delete is under is untouched."""
    again = "set interfaces ge-0/0/1 unit 0 family inet address 203.0.113.9/24"
    tree = _parse(ONE, TWO, "deactivate interfaces ge-0/0/1", "delete interfaces ge-0/0/1", again)
    assert _addresses(tree) == {"203.0.113.9", "198.51.100.5"}
    assert tree.dropped_tier3_sections == []

    tree = _parse(ONE, TWO, "delete interfaces ge-0/0/1", again, "deactivate interfaces ge-0/0/1")
    assert _addresses(tree) == {"198.51.100.5"}
    assert tree.dropped_tier3_sections == ["inactive: interfaces ge-0/0/1" + _INACTIVE]

    tree = _parse(ONE, TWO, "deactivate interfaces ge-0/0/1", "delete interfaces ge-0/0/1 unit 0 family inet")
    assert _addresses(tree) == {"198.51.100.5"}
    assert tree.dropped_tier3_sections == []


def test_a_deleted_line_is_not_in_the_text_the_detector_reads() -> None:
    """Read, a deleted firewall filter was a Tier-3 row."""
    text = _config("set firewall family inet filter F term t then accept", TWO, "delete firewall")
    tree, read = read_intent(text)
    assert tree.dropped_tier3_sections == []
    assert "firewall" not in read.replace("delete firewall", "")
    assert get_codec("juniper_junos").parse(text).dropped_tier3_sections == []


def test_a_deleted_group_is_not_applied() -> None:
    text = _config(
        "set system host-name r1",
        "set groups G interfaces ge-0/0/3 mtu 9000", "set apply-groups G", TWO,
        "delete groups G",
    )
    tree = get_codec("juniper_junos").parse(text)
    assert tree.apply_groups == [] and tree.group_content == {}
    assert _port(tree, "ge-0/0/3") is None
    assert _lines_with(_plan(text, "juniper_junos").rendered, "G") == []


def test_a_group_whose_apply_groups_is_deleted_is_unapplied() -> None:
    tree = _parse(
        "set groups G interfaces ge-0/0/3 mtu 9000", "set apply-groups G", TWO,
        "delete apply-groups G",
    )
    assert _port(tree, "ge-0/0/3") is None
    assert tree.dropped_tier3_sections == ["unapplied: groups G" + _UNAPPLIED]


@pytest.mark.parametrize("target", PUBLIC)
def test_onto_every_codec_a_deleted_port_is_nowhere(target: str) -> None:
    job = _plan(_config("set system host-name r1", ONE, TWO, "delete interfaces ge-0/0/1"), target)
    assert job.rendered, job.error
    assert "198.51.100.5" in job.rendered
    assert "192.0.2.1" not in job.rendered


def test_the_check_sees_a_delete_that_is_not_applied(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the deletes read and not applied, the deleted address is in
    the output, and the check above fails."""
    monkeypatch.setattr(junos_parse._Deletes, "after", lambda _self, _words: -1)
    job = run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec("arista_eos"),
        _config("set system host-name r1", ONE, TWO, "delete interfaces ge-0/0/1"), port_rename_map={},
    )
    assert "192.0.2.1" in job.rendered


#: Deleted paths, each with the number of the line that deleted it.
_DELETED = {
    ("interfaces",): 3,
    ("interfaces", "ge-0/0/1"): 9,
    ("interfaces", "ge-0/0/1", "unit", "0"): 5,
    ("system", "login"): 2,
}


def _asked(deletes) -> None:
    # The latest line over every path the statement is under.
    assert deletes.after(["interfaces", "ge-0/0/1", "unit", "0", "family"]) == 9
    assert deletes.after(["interfaces", "ge-0/0/2", "mtu", "9000"]) == 3
    assert deletes.after(["interfaces"]) == 3
    assert deletes.after(["interfaces", "ge-0/0/10"]) == 3
    assert deletes.after(["system", "login", "user", "u1"]) == 2
    assert deletes.after(["system"]) == -1
    assert deletes.after(["vlans", "interfaces"]) == -1
    assert deletes.after([]) == -1


def _deletes(paths: dict[tuple[str, ...], int]):
    deletes = junos_parse._Deletes()
    for path, number in paths.items():
        deletes.add(path, number)
    return deletes


def test_the_deletes_asked_directly() -> None:
    assert not junos_parse._Deletes()
    _asked(_deletes(_DELETED))
    # A delete with no path is every statement's.
    everything = _deletes({**_DELETED, (): 7})
    assert everything.after(["system"]) == 7
    assert everything.after(["interfaces", "ge-0/0/1"]) == 9
    assert everything.after(["interfaces", "ge-0/0/2"]) == 7


def test_two_paths_on_one_number(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every path folds to one number here: a path is compared word for
    word before it is believed, the longest first."""
    monkeypatch.setattr(junos_parse, "hash", lambda _folded: 7, raising=False)
    _asked(_deletes(_DELETED))


def test_a_path_is_added_before_any_is_asked() -> None:
    deletes = _deletes(_DELETED)
    deletes.after(["interfaces"])
    with pytest.raises(RuntimeError):
        deletes.add(("vlans",), 10)


def test_a_statement_under_many_paths_is_compared_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Under a thousand nested deleted paths, a statement is compared
    with the longest, not with each: compared with each, a text of such
    statements cost the square of their words."""
    depth = 1000
    words = [f"w{n}" for n in range(depth)]
    deletes = _deletes({tuple(words[:n]): n for n in range(1, depth + 1)})
    compared = []
    real_tuple = tuple

    def counting_tuple(items=()):
        made = real_tuple(items)
        compared.append(len(made))
        return made

    deletes.after(["x"])  # Indexed first, out of the count.
    monkeypatch.setattr(junos_parse, "tuple", counting_tuple, raising=False)
    assert deletes.after([*words, "leaf"]) == depth
    assert sum(compared) <= depth + 1


@pytest.mark.parametrize(
    "line",
    ["wildcard delete interfaces ge-0/0/[0-9]+", "wildcard range set interfaces ge-0/0/[1-4] disable", "wildcard"],
)
def test_a_wildcard_command_is_refused_in_words(line: str) -> None:
    with pytest.raises(ParseError) as refused:
        _parse("set system host-name r1", TWO, line)
    message = str(refused.value)
    assert "line 3 is a `wildcard` command" in message
    # It names the line and quotes nothing of the text.
    assert "ge-0/0/" not in message and "r1" not in message


@pytest.mark.parametrize(
    ("line", "command"),
    [
        ("rename interfaces ge-0/0/2 to ge-0/0/7", "rename"),
        ("copy interfaces ge-0/0/2 to ge-0/0/7", "copy"),
        ("replace pattern ge-0/0/2 with ge-0/0/7", "replace"),
        ("insert policy-options policy-statement P term B before term A", "insert"),
        ("rename", "rename"),
    ],
)
def test_a_command_that_changes_what_was_stated_is_refused_in_words(line: str, command: str) -> None:
    with pytest.raises(ParseError) as refused:
        _parse("set system host-name r1", TWO, line)
    message = str(refused.value)
    assert f"line 3 is a `{command}` command" in message
    # It names the line and quotes nothing of the text.
    assert "ge-0/0/" not in message and "r1" not in message


@pytest.mark.parametrize("line", [
    "set interfaces ge-0/0/2 description rename",
    "set system login message \"copy this\"",
    "set policy-options policy-statement insert term A then accept",
])
def test_the_words_inside_a_statement_are_not_commands(line: str) -> None:
    _parse("set system host-name r1", TWO, line)


# ---------------------------------------------------------------------------
# A group no apply-groups names
# ---------------------------------------------------------------------------


def test_each_unapplied_group_is_one_row_in_the_order_of_the_text() -> None:
    tree = _parse(
        "set system host-name r1",
        "set groups LATER interfaces ge-0/0/4 mtu 9000",
        "set groups LATER interfaces ge-0/0/5 mtu 9000",
        "set groups USED interfaces ge-0/0/6 mtu 9000",
        TWO,
        "set groups FIRST interfaces ge-0/0/7 mtu 9000",
        "set apply-groups USED",
        "deactivate interfaces ge-0/0/2",
    )
    assert tree.dropped_tier3_sections == [
        "unapplied: groups LATER" + _UNAPPLIED,
        "inactive: interfaces ge-0/0/2" + _INACTIVE,
        "unapplied: groups FIRST" + _UNAPPLIED,
    ]
    assert [iface.name for iface in tree.interfaces] == ["ge-0/0/6"]
    assert all(is_left_out_row(row) for row in tree.dropped_tier3_sections)


def test_an_empty_group_has_no_row() -> None:
    """``set groups G`` alone holds nothing: nothing is left out."""
    assert _parse("set groups G", TWO).dropped_tier3_sections == []


def test_a_group_applied_below_the_top_is_not_called_unapplied() -> None:
    tree = _parse(
        "set groups G interfaces ge-0/0/2 mtu 9000", TWO, "set interfaces ge-0/0/2 apply-groups G",
    )
    assert tree.dropped_tier3_sections == []
    assert _port(tree, "ge-0/0/2").mtu is not None


@pytest.mark.parametrize(
    ("lines", "row"),
    [
        (("set apply-groups G", "deactivate apply-groups"), "inactive: apply-groups"),
        (("set apply-groups [ H G ]", "deactivate apply-groups G"), "inactive: apply-groups G"),
        (
            ("set interfaces ge-0/0/2 apply-groups G", "deactivate interfaces ge-0/0/2 apply-groups"),
            "inactive: interfaces ge-0/0/2 apply-groups",
        ),
    ],
    ids=["the statement", "one name of a list", "below the top"],
)
def test_a_group_a_deactivated_apply_groups_names_is_said_once(lines: tuple[str, ...], row: str) -> None:
    """A deactivated ``apply-groups`` takes its groups out of force, and
    its row says so: a statement names the group, so it is not called a
    group no statement names as well."""
    tree = _parse("set groups G interfaces ge-0/0/3 mtu 9000", "set groups H system host-name r2", TWO, *lines)
    assert _port(tree, "ge-0/0/3") is None
    assert [r for r in tree.dropped_tier3_sections if r.startswith("unapplied: groups G ")] == []
    assert row + _INACTIVE in tree.dropped_tier3_sections


def test_the_groups_of_a_clusters_nodes_are_in_force_and_not_read() -> None:
    """``${node}`` applies ``node0`` on one node and ``node1`` on the
    other: neither is applied nowhere, and neither is translated."""
    tree = _parse(
        "set groups node0 system host-name fw-a",
        "set groups node1 system host-name fw-b",
        "set groups SPARE interfaces ge-0/0/3 mtu 9000",
        'set apply-groups "${node}"',
        TWO,
    )
    assert tree.dropped_tier3_sections == [
        "unapplied: groups SPARE" + _UNAPPLIED, "set groups node0", "set groups node1",
    ]
    assert tree.hostname == ""


@pytest.mark.parametrize("applied", ['"${node}"', "MISSING"])
def test_a_junos_target_is_given_no_apply_groups_for_a_group_it_is_not_given(applied: str) -> None:
    text = _config(
        "set groups node0 system host-name fw-a",
        "set groups node1 system host-name fw-b",
        "set groups G interfaces ge-0/0/2 mtu 9014",
        f"set apply-groups {applied}",
        "set apply-groups G",
        TWO,
    )
    assert _parse(text).apply_groups == ["G"]
    job = _plan(text, "juniper_junos")
    assert job.rendered, job.error
    applied_lines = [ln for ln in job.rendered.splitlines() if ln.startswith("set apply-groups")]
    assert applied_lines == ["set apply-groups G"]
    assert "set groups G interfaces ge-0/0/2 mtu 9014" in job.rendered


def test_the_renderer_writes_no_apply_groups_beside_no_body() -> None:
    tree = _parse(_config("set groups G interfaces ge-0/0/2 mtu 9014", "set apply-groups G"))
    tree.apply_groups = ["${node}", "G", "MISSING"]
    out = get_codec("juniper_junos").render(tree)
    assert [ln for ln in out.splitlines() if "apply-groups" in ln] == ["set apply-groups G"]


def test_a_config_of_only_an_unapplied_group_is_not_completed() -> None:
    job = _plan(_config("set groups G interfaces ge-0/0/3 mtu 9000"), "arista_eos")
    assert job.status.value == "partial"
    assert job.error is not None and "statements the source held and did not run" in job.error


#: The committed Junos inputs that have a group no apply-groups names
#: with a statement in it, and how many.  Every other has none.
COMMITTED_UNAPPLIED = {
    "buraglio_netlab_junos184.set": 1,
    "jnprautomate_mnha_vsrx_a_junos.set": 1,
}


def test_the_committed_inputs() -> None:
    found = {}
    for path in sorted(JUNOS_INPUTS.rglob("*")):
        if not path.is_file() or path.suffix in (".md", ".json", ".yaml", ".yml"):
            continue
        try:
            tree = get_codec("juniper_junos").parse(path.read_text(encoding="utf-8", errors="replace"))
        except ParseError:
            continue
        unapplied = sum(row.startswith("unapplied: groups ") for row in tree.dropped_tier3_sections)
        if unapplied:
            found[path.name] = unapplied
    assert found == COMMITTED_UNAPPLIED


# ---------------------------------------------------------------------------
# apply-groups below the top
# ---------------------------------------------------------------------------

#: Each statement below the top, and what the group it names gives
#: there -- ``G`` holds ``interfaces ge-0/0/3 mtu 9000``, ``H``
#: ``system host-name r2``: the tree's interfaces and its host name.  A
#: group gives a level what it holds under the level's path, and
#: nothing else.
BELOW: dict[str, tuple[list[str], str]] = {
    "set interfaces apply-groups G": (["ge-0/0/2", "ge-0/0/3"], ""),
    "set interfaces ge-0/0/2 apply-groups G": (["ge-0/0/2"], ""),
    "set interfaces ge-0/0/2 unit 0 apply-groups G": (["ge-0/0/2"], ""),
    "set interfaces ge-0/0/2 apply-groups [ G H ]": (["ge-0/0/2"], ""),
    "set vlans apply-groups G": (["ge-0/0/2"], ""),
    "set routing-instances apply-groups G": (["ge-0/0/2"], ""),
    "set system apply-groups G": (["ge-0/0/2"], ""),
    "set system apply-groups H": (["ge-0/0/2"], "r2"),
}


@pytest.mark.parametrize("line", sorted(BELOW))
def test_apply_groups_below_the_top_gives_its_level_and_no_row(line: str) -> None:
    tree = _parse("set groups G interfaces ge-0/0/3 mtu 9000", "set groups H system host-name r2", TWO, line)
    names, hostname = BELOW[line]
    assert sorted(iface.name for iface in tree.interfaces) == names
    assert tree.vlans == [] and tree.routing_instances == []
    assert tree.hostname == hostname
    # The group the statement does not name is applied nowhere.
    assert [r for r in tree.dropped_tier3_sections if not r.startswith("unapplied: ")] == []


def test_apply_groups_except_below_the_top_is_a_row() -> None:
    tree = _parse(
        "set groups G interfaces ge-0/0/3 mtu 9000", TWO, "set interfaces ge-0/0/2 apply-groups-except G",
    )
    assert "set interfaces ge-0/0/2 apply-groups-except" in tree.dropped_tier3_sections
    assert [iface.name for iface in tree.interfaces] == ["ge-0/0/2"]


def test_in_a_groups_body_as_well() -> None:
    tree = _parse(
        "set groups G interfaces apply-groups H",
        "set groups G interfaces ge-0/0/2 apply-groups H",
        "set groups G interfaces ge-0/0/2 mtu 9000",
        "set groups H interfaces ge-0/0/3 mtu 9000",
        "set apply-groups G", TWO,
    )
    assert [iface.name for iface in tree.interfaces] == ["ge-0/0/2"]
    assert tree.dropped_tier3_sections == ["set interfaces apply-groups", "set interfaces ge-0/0/2 apply-groups"]


def test_an_except_in_a_groups_body_keeps_nothing_and_is_a_row() -> None:
    """Juniper's pages do not say whether ``apply-groups-except``
    inside a group's body takes effect, so it is not read: a row where
    the group is applied, and the group it names still gives the level
    what it holds."""
    tree = _parse(
        "set groups G interfaces ge-0/0/2 apply-groups-except H",
        "set groups H interfaces <*> description from-h",
        "set apply-groups G", "set apply-groups H", TWO,
    )
    assert "set interfaces ge-0/0/2 apply-groups-except" in tree.dropped_tier3_sections
    assert _port(tree, "ge-0/0/2").description == "from-h"


def test_a_value_that_is_the_word_is_a_value() -> None:
    tree = _parse(TWO, "set interfaces ge-0/0/2 description apply-groups")
    assert _port(tree, "ge-0/0/2").description == "apply-groups"
    assert tree.dropped_tier3_sections == []


def test_apply_groups_except_keeps_its_level_from_the_group() -> None:
    tree = _parse(
        "set groups G interfaces ge-0/0/1 mtu 9000",
        "set groups G interfaces ge-0/0/2 mtu 9000",
        "set apply-groups G",
        ONE, TWO,
        "set interfaces ge-0/0/1 apply-groups-except G",
    )
    assert _port(tree, "ge-0/0/1").mtu is None
    assert _port(tree, "ge-0/0/2").mtu is not None
    assert tree.dropped_tier3_sections == ["set interfaces ge-0/0/1 apply-groups-except"]


def test_the_check_sees_a_level_given_the_group_it_is_kept_from(monkeypatch: pytest.MonkeyPatch) -> None:
    real = junos_parse._Paths
    monkeypatch.setattr(junos_parse, "_Paths", lambda _paths: real(()))
    tree = _parse(
        "set groups G interfaces ge-0/0/1 mtu 9000", "set apply-groups G", ONE,
        "set interfaces ge-0/0/1 apply-groups-except G",
    )
    assert _port(tree, "ge-0/0/1").mtu is not None


_NESTED_TEXT = _config(
    "set system host-name r1",
    "set groups G interfaces ge-0/0/3 mtu 9000",
    "set interfaces apply-groups G",
    "set vlans apply-groups G",
    "set routing-instances apply-groups G",
    TWO,
)


@pytest.mark.parametrize("target", PUBLIC)
def test_onto_every_codec_nothing_is_called_apply_groups(target: str) -> None:
    job = _plan(_NESTED_TEXT, target)
    assert job.rendered, job.error
    assert "198.51.100.5" in job.rendered
    assert _lines_with(job.rendered, "apply-groups") == []


def test_the_check_sees_an_interface_called_apply_groups(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(junos_parse, "_applied_below", lambda _tokens: None)
    job = run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec("arista_eos"), _NESTED_TEXT, port_rename_map={},
    )
    assert _lines_with(job.rendered, "apply-groups")
