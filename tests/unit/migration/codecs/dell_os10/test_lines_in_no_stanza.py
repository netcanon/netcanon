"""An OS10 line indented under no stanza is said, never dropped in silence.

The OS10 readers read a stanza's lines under its header, and a line in
column 0 ends the stanza, a ``!`` among them.  Four committed inputs
print an indented ``vrrp-group`` and its ``virtual-address`` after the
``!`` that ends an ``interface Vlan`` stanza, a policy-map's ``class``
lines after the ``!`` that ends it, and single lines after others.  No
reader took them, and nothing said so: those inputs' VRRP groups were
in no record and no row.

Whether the switch runs such a line in the mode the lines above it
opened is not established, so the lines are not read.  ONE row counts
them (``dell_os10.parse._rows_for_lines_in_no_stanza``, made by
``_tier3_detection.in_no_stanza_row``), and names the first line of
each of the first runs by its number, and by its first word where the
parser lists that word as one of the OS10 grammar -- never another
word, which can be anything that was pasted.  The row is no sign that
the text was a config.

The check reads the text by hand, here, and holds the row to it; it is
handed the parser with the row taken out, and with a row that counts
wrong, and has to fail.  The lines it counts are shown to be read by
nothing: each is taken out of the text, and the tree does not change.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration._tier3_detection import (
    IN_NO_STANZA_RUNS_SHOWN,
    in_no_stanza_row,
    is_no_command_row,
)
from netcanon.migration.codecs.dell_os10 import parse as os10_parse
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_vlan_members_reach_the_output import CAPTURES

pytestmark = pytest.mark.unit

OS10_CAPTURES = [path for codec, _, path in CAPTURES if codec == "dell_os10"]

#: Words of a session, which hold nothing to translate: not counted, as
#: in column 0 (``test_what_no_reader_takes.py``).
SESSION = frozenset({"configure", "end", "exit", "write"})

#: The words of the row, after the lines and where they are.
_ONE = (
    ": whether the device runs it in the mode the lines above it opened "
    "is not established; not translated"
)
_MANY = (
    ": whether the device runs them in the mode the lines above them opened "
    "is not established; not translated"
)

#: The row each committed input gives, typed by hand from its text; an
#: input not here gives none.  Each of the four holds, under a ``!``:
#: three ``class`` lines of a policy-map, a ``vrrp-group`` and its
#: ``virtual-address``, and an ``lldp``, an ``ip``, a ``clock`` and a
#: ``clear`` line, each alone (an ``end`` and a ``write`` line are
#: words of a session).  Its indented ``interface range`` header is a
#: header, and its lines are read (``test_interface_range.py``).
ROWS = {
    "dellgeos_S5212F-TOR1-Advanced.cfg": (
        "9 lines indented under no stanza this parser reads (line 49 class, "
        "line 101 vrrp-group, line 145 lldp, line 147 ip, line 151 clock, "
        "and 1 more run)" + _MANY
    ),
    "dellgeos_S5212F-TOR2-Advanced.cfg": (
        "9 lines indented under no stanza this parser reads (line 49 class, "
        "line 101 vrrp-group, line 145 lldp, line 147 ip, line 151 clock, "
        "and 1 more run)" + _MANY
    ),
    "dellgeos_S5212F-TOR1-Universal.cfg": (
        "9 lines indented under no stanza this parser reads (line 49 class, "
        "line 103 vrrp-group, line 171 lldp, line 173 ip, line 177 clock, "
        "and 1 more run)" + _MANY
    ),
    "dellgeos_S5212F-TOR2-Universal.cfg": (
        "9 lines indented under no stanza this parser reads (line 49 class, "
        "line 103 vrrp-group, line 171 lldp, line 173 ip, line 177 clock, "
        "and 1 more run)" + _MANY
    ),
}

_KIND = "indented under no stanza this parser reads"
_ROW = re.compile(
    r"\A(?:a line|(?P<count>[0-9]+) lines) indented under no stanza this parser reads"
    r" \((?P<where>[^()]*)\): whether"
)

#: A config with a VRRP group under a ``!`` and one in its stanza.
CONFIG = (
    "hostname tor1\n"                      # 1
    "!\n"                                  # 2
    "interface vlan700\n"                  # 3
    " no shutdown\n"                       # 4
    " ip address 192.0.2.2/24\n"           # 5
    "!\n"                                  # 6
    " vrrp-group 123\n"                    # 7
    " virtual-address 192.0.2.1\n"         # 8
    "!\n"                                  # 9
    "interface vlan711\n"                  # 10
    " no shutdown\n"                       # 11
    " ip address 198.51.100.2/24\n"        # 12
    " vrrp-group 11\n"                     # 13
    "  virtual-address 198.51.100.1\n"     # 14
    "!\n"                                  # 15
)


def _parse(text: str):
    return get_codec("dell_os10").parse(text)


def _rows(text: str) -> list[str]:
    return [row for row in _parse(text).dropped_tier3_sections if _KIND in row]


def _runs_by_hand(text: str) -> list[list[int]]:
    """The runs of lines in no stanza, by their numbers, read here: each
    indented line that begins with a letter and is no word of a
    session, under a ``!`` in column 0 or before the first line in
    column 0.  A run is the lines under one such line.  An indented
    ``interface range`` header is a header (the parser reads it as
    one).  Only the banners are emptied first, by the parser's own
    function: a banner is text (``test_a_banner_is_text.py``)."""
    runs: list[list[int]] = []
    under = "!"
    fresh = True
    for number, line in enumerate(os10_parse.without_banner_bodies(text).splitlines(), start=1):
        words = line.split()
        if line and not line[0].isspace():
            under, fresh = line, True
            continue
        if len(words) > 1 and words[0].lower() == "interface" and words[1].lower() == "range":
            under, fresh = "interface range", True
            continue
        if not words or not under.startswith("!"):
            continue
        if not words[0][0].isalpha() or words[0].lower() in SESSION:
            continue
        if fresh:
            runs.append([])
            fresh = False
        runs[-1].append(number)
    return runs


def _check_the_row(text: str) -> None:
    """The text's row of this kind counts every line in no stanza, names
    the first line of each of the first runs and counts the rest, and
    shows no word that is not the first word of the line it names."""
    rows = _rows(text)
    runs = _runs_by_hand(text)
    if not runs:
        assert rows == []
        return
    assert len(rows) == 1, rows
    match = _ROW.match(rows[0])
    assert match, rows[0]
    count = sum(len(run) for run in runs)
    assert int(match["count"] or 1) == count
    assert rows[0].endswith(_ONE if count == 1 else _MANY)
    parts = match["where"].split(", ")
    rest = len(runs) - IN_NO_STANZA_RUNS_SHOWN
    if rest > 0:
        assert parts.pop() == f"and {rest} more run{'s' if rest > 1 else ''}"
    shown = runs[:IN_NO_STANZA_RUNS_SHOWN]
    assert [int(part.split()[1]) for part in parts] == [run[0] for run in shown]
    lines = text.splitlines()
    for part in parts:
        words = part.split()
        if len(words) == 3:
            assert words[2] == lines[int(words[1]) - 1].split()[0].lower(), part
    assert is_no_command_row(rows[0])


def _tree_without_rows(text: str) -> dict:
    tree = _parse(text).model_dump(mode="json")
    tree.pop("dropped_tier3_sections")
    return tree


def test_each_committed_input_gives_the_row_typed_here() -> None:
    """Over the committed OS10 inputs the rows of this kind are the ones
    typed here, and each is the row the text read by hand gives."""
    assert {path.name for path in OS10_CAPTURES} >= set(ROWS)
    for path in OS10_CAPTURES:
        text = path.read_text(encoding="utf-8")
        assert _rows(text) == ([ROWS[path.name]] if path.name in ROWS else []), path.name
        _check_the_row(text)


def test_the_lines_counted_are_read_by_nothing() -> None:
    """Each line the row counts, taken out of the text, leaves the tree
    as it was: no reader takes it.  A line a reader takes does not."""
    for path in OS10_CAPTURES:
        if path.name not in ROWS:
            continue
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines(keepends=True)
        before = _tree_without_rows(text)
        for number in (n for run in _runs_by_hand(text) for n in run):
            without = [*lines[: number - 1], "\n", *lines[number:]]
            assert _tree_without_rows("".join(without)) == before, (path.name, number)
    read = CONFIG.splitlines(keepends=True)
    assert _tree_without_rows("".join([*read[:11], "\n", *read[12:]])) != _tree_without_rows(CONFIG)


def test_a_vrrp_group_under_a_bang_is_said_and_one_in_its_stanza_is_read() -> None:
    """A group after the ``!`` that ends its interface's stanza is in the
    row, and nothing of it is in the tree; a group in its stanza is read."""
    tree = _parse(CONFIG)
    groups = {i.name: [g.group_id for g in i.vrrp_groups] for i in tree.interfaces}
    assert groups == {"vlan700": [], "vlan711": [11]}
    assert _rows(CONFIG) == [
        "2 lines indented under no stanza this parser reads (line 7 vrrp-group)" + _MANY
    ]
    _check_the_row(CONFIG)


def test_a_row_shows_no_value() -> None:
    """A word the parser does not list is not shown, and nothing after a
    first word is; the lines are not read."""
    text = (
        "hostname tor1\n"                                     # 1
        "!\n"                                                 # 2
        " fakeword fakeSecret\n"                              # 3
        "!\n"                                                 # 4
        " username admin password fakePass role sysadmin\n"   # 5
        " vrrp-group 77\n"                                    # 6
    )
    tree = _parse(text)
    assert tree.local_users == []
    (row,) = _rows(text)
    assert row == (
        "3 lines indented under no stanza this parser reads (line 3, line 5 username)" + _MANY
    )
    assert "fake" not in row.lower() and "admin" not in row and "77" not in row
    _check_the_row(text)


def test_a_line_before_the_first_line_in_column_0_is_in_no_stanza() -> None:
    """An indented line before any line in column 0 is counted too."""
    text = " vrrp-group 5\nhostname tor1\n"
    assert _rows(text) == [
        "a line indented under no stanza this parser reads (line 1 vrrp-group)" + _ONE
    ]
    _check_the_row(text)


def test_session_words_and_comments_are_not_counted() -> None:
    """A word of a session and a line that begins with no letter hold
    nothing to translate, as in column 0, and a line in a stanza is in
    its stanza."""
    text = "hostname tor1\n!\n end\n write memory\n ! a note\n!\ninterface vlan10\n no shutdown\n"
    assert _rows(text) == []
    _check_the_row(text)


def test_the_range_header_is_said_once() -> None:
    """An indented ``interface range`` header after a ``!`` is a header:
    its lines are read onto each port it names, and are no line in no
    stanza."""
    text = (
        "hostname tor1\n"
        "!\n"
        " interface range ethernet 1/1/1-1/1/2\n"
        " description uplinks\n"
        " switchport access vlan 10\n"
        "!\n"
    )
    assert _rows(text) == []
    names = {i.name.lower() for i in _parse(text).interfaces}
    assert {"ethernet1/1/1", "ethernet1/1/2"} <= names
    _check_the_row(text)


def test_a_banner_body_is_not_counted() -> None:
    """A banner is text: a ``!`` in its body and an indented line after
    it are no line of the config, and are not counted."""
    text = (
        "hostname tor1\n"
        "banner motd ^C\n"
        "Welcome\n"
        "!\n"
        " vrrp-group 5\n"
        " virtual-address 192.0.2.1\n"
        "^C\n"
        "!\n"
        "interface vlan10\n"
        " no shutdown\n"
        "!\n"
    )
    assert _rows(text) == []
    _check_the_row(text)


def test_the_banner_is_what_keeps_it_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the banner's body left in the text, the same lines are
    counted: the test above is about the banner."""
    text = "hostname tor1\nbanner motd ^C\nWelcome\n!\n vrrp-group 5\n^C\n!\n"
    monkeypatch.setattr(os10_parse, "without_banner_bodies", lambda raw: raw)
    assert _rows(text) == [
        "a line indented under no stanza this parser reads (line 5 vrrp-group)" + _ONE
    ]


def test_the_row_is_bounded() -> None:
    """Any number of runs is one row: the first runs are named and the
    rest counted."""
    text = "hostname tor1\n" + "".join(f"!\n vrrp-group {n + 1}\n" for n in range(1000))
    rows = _rows(text)
    assert rows == [
        "1000 lines indented under no stanza this parser reads (line 3 vrrp-group, "
        "line 5 vrrp-group, line 7 vrrp-group, line 9 vrrp-group, line 11 vrrp-group, "
        "and 995 more runs)" + _MANY
    ]
    _check_the_row(text)


def test_the_row_is_no_sign_of_a_config() -> None:
    """Text that is no config, given as OS10, is said to be none, as it
    was before the row: any text with an indented line gives it."""
    garbage = "!\n lorem ipsum\n dolor sit\n"
    job = run_plan_with_checked_names(
        get_codec("dell_os10"), get_codec("cisco_iosxe_cli"), garbage, port_rename_map={},
    )
    assert job.dropped_tier3_sections == [
        "2 lines indented under no stanza this parser reads (line 2)" + _MANY
    ]
    assert job.status is MigrationJobStatus.partial
    assert job.error and "recognized" in job.error.lower()


def test_the_row_is_known_by_its_form() -> None:
    """Each shape of the row is known by its form; a row that names more
    runs than are shown, or has more after it, is not."""
    shapes = [
        in_no_stanza_row(1, [(7, "")], 0),
        in_no_stanza_row(3, [(1, "class"), (4, "")], 0),
        in_no_stanza_row(2, [(2, "vrrp-group")], 1),
        in_no_stanza_row(40, [(n, "ip") for n in range(1, IN_NO_STANZA_RUNS_SHOWN + 1)], 7),
    ]
    for row in shapes:
        assert is_no_command_row(row), row
    too_many = in_no_stanza_row(9, [(n, "") for n in range(1, IN_NO_STANZA_RUNS_SHOWN + 2)], 0)
    assert not is_no_command_row(too_many)
    assert not is_no_command_row(shapes[0] + " and more")
    assert not is_no_command_row("vrrp-group")


def test_the_check_fails_without_the_row(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the row taken out, the check fails."""
    monkeypatch.setattr(os10_parse, "_rows_for_lines_in_no_stanza", lambda raw: [])
    with pytest.raises(AssertionError):
        _check_the_row(CONFIG)


def test_the_check_fails_for_a_row_that_counts_wrong(monkeypatch: pytest.MonkeyPatch) -> None:
    """With a row that counts one line more, the check fails."""
    made = os10_parse.in_no_stanza_row
    monkeypatch.setattr(
        os10_parse, "in_no_stanza_row", lambda count, runs, more: made(count + 1, runs, more)
    )
    with pytest.raises(AssertionError):
        _check_the_row(CONFIG)
