"""Where a FortiOS block and entry end, and a text that stops inside one.

A FortiOS configuration is ``config`` blocks, a table's entries each an
``edit`` that ``next`` ends, and a block ended by ``end`` (Fortinet's
Administration Guide, "Command syntax": ``next`` saves the entry and
goes back to the table, ``end`` saves the entry and the table and
leaves it).  The parser kept a stack of what is open, and three lines
lost what was in it with nothing said:

* a text that stops inside an ``edit`` -- a paste cut short -- had that
  entry dropped, and the job said what the rest of the text said;
* an ``end`` with an entry open closed the block and dropped the entry,
  where FortiOS keeps it;
* a ``next`` with a block innermost and no entry open in it -- a stray
  one inside ``config ipv6`` of an interface -- closed the entry under
  that block, and every entry after it in the table was read as a
  statement in no block.

Now ``end`` keeps the entry it closes; a ``next`` or ``end`` that
closes nothing is counted where it is, in a row that shows nothing of
the text, and the entries after it are read; and a text that stops
inside a block is refused in words that name the line of the block at
the top that is open, as is an ``edit`` opened inside an entry no
``next`` has ended -- a text that lost a line, whose lines after it no
reading can place.

The tests hold the parser's blocks to a reader of the block structure
written here, over hand-made texts and every committed FortiOS input,
and cut each committed input inside each of its entries: the cut text
is refused, naming the line the reader says.  Each check is handed a
reading with the defect it is for, and has to fail.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from netcanon.migration._tier3_detection import is_no_command_row
from netcanon.migration.codecs.base import ParseError
from netcanon.migration.codecs.fortigate_cli import parse as fg_parse
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_vlan_members_reach_the_output import CAPTURES

pytestmark = pytest.mark.unit

FORTIOS_CAPTURES = [path for codec, _, path in CAPTURES if codec == "fortigate_cli"]

#: The row that counts the lines that close nothing, in its two forms.
ONE_CLOSING_NOTHING = "a next or end line that closes nothing open (line {first})"
MANY_CLOSING_NOTHING = (
    "{count} next or end lines that close nothing open (the first is line {first})"
)

#: The two sentences of a refusal, with what this test knows of them:
#: each names a line and quotes nothing of the text.
UNENDED = (
    "fortigate_cli: line {line} opens a block that no later line ends, "
    "so the text stops inside it"
)
ENTRY_IN_AN_ENTRY = (
    "fortigate_cli: line {line} opens an entry (`edit`) inside an entry "
    "that no `next` has ended."
)


# ---------------------------------------------------------------------------
# A reader of the block structure, written here
# ---------------------------------------------------------------------------


def _statements(text: str) -> Iterator[tuple[int, str]]:
    """Each statement of *text* -- its first line, stripped -- with the
    number of that line; a comment, an empty line and the lines a quoted
    value carries on to passed over.

    A quote a backslash escapes is no quote, and a line with an odd
    number of the others opens a value, or ends the one that is open.
    """
    in_value = False
    for number, line in enumerate(text.splitlines(), start=1):
        odd = re.sub(r"\\.", "", line).count('"') % 2 == 1
        if in_value:
            in_value = not odd
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        in_value = odd
        yield number, stripped


@dataclass
class _Node:
    """A block (``config``) or an entry (``edit``) this reader met."""

    kind: str
    line: int
    entries: list[_Node] = field(default_factory=list)
    blocks: list[_Node] = field(default_factory=list)
    #: The line that closed it.
    end: int = 0


@dataclass
class _Structure:
    """What this reader makes of a text: the blocks at the top, the
    lines that close nothing, and the line a refusal names (``open``:
    the text stops inside a block; ``entry``: an entry in an entry)."""

    blocks: list[_Node]
    closing_nothing: list[int]
    refused: tuple[str, int] | None
    #: The ``end`` line of each block inside an entry, after its last
    #: statement: where a stray ``next`` is put.
    nested_ends: list[int]


def _structure(text: str) -> _Structure:
    """The blocks and entries of *text*, as this reader reads them.

    ``config`` and a path opens a block; inside a block, ``edit`` and an
    id opens an entry, and inside an entry an ``edit`` is refused.
    ``next`` ends the entry that is innermost; ``end`` ends the entry
    open in the innermost block, and the block.  A ``next`` with no
    entry innermost and an ``end`` with nothing open close nothing.  A
    text that ends with a block open is refused, naming the block at
    the top.
    """
    top: list[_Node] = []
    stack: list[_Node] = []
    closing: list[int] = []
    nested_ends: list[int] = []

    def close(number: int) -> None:
        node = stack.pop()
        node.end = number
        if node.kind == "edit":
            stack[-1].entries.append(node)
        elif stack:
            stack[-1].blocks.append(node)
            if stack[-1].kind == "edit":
                nested_ends.append(number)
        else:
            top.append(node)

    for number, statement in _statements(text):
        words = statement.split()
        if statement == "end" and stack:
            if stack[-1].kind == "edit":
                close(number)
            close(number)
        elif statement == "next" and stack and stack[-1].kind == "edit":
            close(number)
        elif statement in ("end", "next"):
            closing.append(number)
        elif words[0].lower() == "config" and len(words) > 1:
            stack.append(_Node("config", number))
        elif stack and words[0].lower() == "edit" and len(words) > 1:
            if stack[-1].kind == "edit":
                return _Structure(top, closing, ("entry", number), nested_ends)
            stack.append(_Node("edit", number))
    refused = ("open", stack[0].line) if stack else None
    return _Structure(top, closing, refused, nested_ends)


Shape = tuple[object, ...]


def _shape(node: _Node) -> Shape:
    """A block of this reader as a comparable tuple: its line, the
    blocks inside each of its entries, and the blocks inside it."""
    return (
        node.line,
        tuple(tuple(_shape(b) for b in entry.blocks) for entry in node.entries),
        tuple(_shape(b) for b in node.blocks),
    )


def _parsed_shape(block: fg_parse._ConfigBlock) -> Shape:
    """A block of the parser as :func:`_shape` gives one of this
    reader's."""
    return (
        block.line,
        tuple(tuple(_parsed_shape(b) for b in entry.sub_blocks) for entry in block.edits),
        tuple(_parsed_shape(b) for b in block.sub_blocks),
    )


def _closing_counted(lines: list[int]) -> list[str]:
    """The row the lines that close nothing are counted in."""
    if not lines:
        return []
    if len(lines) == 1:
        return [ONE_CLOSING_NOTHING.format(first=lines[0])]
    return [MANY_CLOSING_NOTHING.format(count=len(lines), first=lines[0])]


def _check_the_blocks(
    text: str, read: Callable[[str], fg_parse._Blocks] = fg_parse._read_blocks,
) -> None:
    """The parser's blocks and entries are this reader's, and so are
    the lines it counts as closing nothing; a text this reader refuses
    the parser refuses, in the same words, at the same line."""
    expected = _structure(text)
    if expected.refused is not None:
        kind, line = expected.refused
        with pytest.raises(ParseError) as raised:
            read(text)
        sentence = UNENDED if kind == "open" else ENTRY_IN_AN_ENTRY
        assert str(raised.value).startswith(sentence.format(line=line)), str(raised.value)
        assert raised.value.path == f"line {line}"
        assert raised.value.snippet == ""
        return
    blocks = read(text)
    assert [_parsed_shape(b) for b in blocks.blocks] == [_shape(n) for n in expected.blocks]
    assert blocks.closing_nothing == len(expected.closing_nothing)
    assert blocks.first_closing_nothing == (expected.closing_nothing or [0])[0]


@functools.cache
def _committed(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Texts typed here
# ---------------------------------------------------------------------------

#: A stray ``next`` inside an interface's ``config ipv6``, which FortiOS
#: ends with ``end``; the interface after it.
STRAY_NEXT = "\n".join((
    "config system interface",  # 1
    '    edit "port1"',
    "        set ip 192.0.2.1 255.255.255.0",
    "        config ipv6",
    "            set ip6-address 2001:db8::1/64",  # 5
    "        next",
    "        end",
    "    next",
    '    edit "port2"',
    "        set ip 198.51.100.1 255.255.255.0",  # 10
    "    next",
    "end",
    "",
))

#: An ``end`` with an entry open, which keeps the entry.
END_IN_AN_ENTRY = "\n".join((
    "config system interface",
    '    edit "port1"',
    "        set ip 192.0.2.1 255.255.255.0",
    "end",
    "config router static",  # 5
    "    edit 1",
    "        set gateway 192.0.2.254",
    '        set device "port1"',
    "end",
    "",
))

#: Texts typed here, each with what a check of it is about.
TYPED = {
    "stray next": STRAY_NEXT,
    "end in an entry": END_IN_AN_ENTRY,
    "next and end at the top": "next\nconfig system global\nend\nend\nnext\n",
    "next in a block with no table": (
        'config system global\n    set hostname "edge1"\nnext\n    set timezone "UTC"\nend\n'
    ),
    "cut inside an entry": 'config system interface\n    edit "port1"\n        set ip 192.0.2.1 255.255.255.0\n',
    "cut inside a nested block": (
        "config system global\nend\n"
        'config system interface\n    edit "port1"\n        config ipv6\n'
    ),
    "lost end": (
        "config system global\n"
        'config system interface\n    edit "port1"\n    next\nend\n'
    ),
    "entry in an entry": (
        'config system interface\n    edit "port1"\n    edit "port2"\n    next\nend\n'
    ),
}


@pytest.mark.parametrize("text", list(TYPED.values()), ids=list(TYPED))
def test_the_blocks_typed_here_are_the_readers(text: str) -> None:
    _check_the_blocks(text)


def test_a_stray_next_closes_nothing_and_the_entries_after_it_are_read() -> None:
    """The ``next`` at line 6 closes nothing: it is counted there, and
    ``port2`` is read.  Up to this change it ended ``port1`` and
    ``port2`` was a statement in no block."""
    tree = get_codec("fortigate_cli").parse(STRAY_NEXT)
    by_name = {iface.name: iface for iface in tree.interfaces}
    assert sorted(by_name) == ["port1", "port2"]
    assert [a.ip for a in by_name["port2"].ipv4_addresses] == ["198.51.100.1"]
    assert tree.dropped_tier3_sections == [ONE_CLOSING_NOTHING.format(first=6)]


def test_an_end_keeps_the_entry_it_closes() -> None:
    """An ``end`` with an entry open saves the entry, as FortiOS's
    description of the command says: the interface and the route are
    read, and nothing is said."""
    tree = get_codec("fortigate_cli").parse(END_IN_AN_ENTRY)
    assert [iface.name for iface in tree.interfaces] == ["port1"]
    assert [route.gateway for route in tree.static_routes] == ["192.0.2.254"]
    assert tree.dropped_tier3_sections == []


def test_a_next_and_an_end_that_close_nothing_are_counted() -> None:
    """At the top, and in a block with no table, each is counted, and
    the block is read."""
    rows = get_codec("fortigate_cli").parse(TYPED["next and end at the top"]).dropped_tier3_sections
    assert rows == [MANY_CLOSING_NOTHING.format(count=3, first=1)]
    tree = get_codec("fortigate_cli").parse(TYPED["next in a block with no table"])
    assert tree.hostname == "edge1"
    assert tree.dropped_tier3_sections[-1] == ONE_CLOSING_NOTHING.format(first=3)


def test_the_row_is_no_sign_of_a_config() -> None:
    """The row counts lines and shows none of them; like the row of the
    statements in no block, it is no sign that the text was a config."""
    assert is_no_command_row(ONE_CLOSING_NOTHING.format(first=6))
    assert is_no_command_row(MANY_CLOSING_NOTHING.format(count=3, first=1))
    assert not is_no_command_row(ONE_CLOSING_NOTHING.format(first=6) + " and more")


@pytest.mark.parametrize(
    ("name", "line"),
    [("cut inside an entry", 1), ("cut inside a nested block", 3), ("lost end", 1)],
)
def test_a_text_that_stops_inside_a_block_is_refused_in_words(name: str, line: int) -> None:
    """Refused, naming the line of the block at the top that is open,
    and quoting nothing of the text.  A lost ``end`` is found here too:
    every block after it was read into the block it left open."""
    with pytest.raises(ParseError) as raised:
        get_codec("fortigate_cli").parse(TYPED[name])
    message = str(raised.value)
    assert message.startswith(UNENDED.format(line=line)), message
    assert "port1" not in message
    assert raised.value.snippet == ""


def test_an_entry_in_an_entry_is_refused_in_words() -> None:
    with pytest.raises(ParseError) as raised:
        get_codec("fortigate_cli").parse(TYPED["entry in an entry"])
    assert str(raised.value).startswith(ENTRY_IN_AN_ENTRY.format(line=3))
    assert "port" not in str(raised.value)


def test_a_job_of_a_text_cut_short_fails_in_words() -> None:
    """The job fails with the sentence, and writes nothing."""
    job = run_plan_with_checked_names(
        get_codec("fortigate_cli"), get_codec("juniper_junos"),
        TYPED["cut inside an entry"], port_rename_map={},
    )
    assert job.status is MigrationJobStatus.failed
    assert "opens a block that no later line ends" in (job.error or "")
    assert "port1" not in (job.error or "")
    assert not job.rendered


# ---------------------------------------------------------------------------
# The committed inputs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path", FORTIOS_CAPTURES, ids=[f"committed-{n}" for n in range(len(FORTIOS_CAPTURES))],
)
def test_the_committed_blocks_are_the_readers(path: Path) -> None:
    """Every block and entry of each committed input is where this
    reader puts it, and none of them is refused: a FortiGate prints
    every block ended."""
    text = _committed(path)
    assert _structure(text).refused is None
    _check_the_blocks(text)


#: A block that is closed, put ahead of each cut: the block a refusal
#: names is the one that is open, on line 3.
CLOSED_AHEAD = ["config system global", "end"]


def _cuts(text: str) -> Iterator[str]:
    """Each ``edit`` line of *text*, as a text cut after it: a block
    that is closed, the ``config`` line of the block at the top the
    ``edit`` is in, and the lines of that block's part -- an entry, or
    a block in it -- that holds the ``edit``, up to and with it.

    A cut leaves out the block's other parts and the rest of the text,
    each of them closed where it is
    (``test_the_committed_blocks_are_the_readers``): taken whole, each of
    the inputs' thousands of cuts was a read of a text the length of the
    input, and the test took more than a minute.  The text cut whole is
    read at the first and the last ``edit`` line of each input."""
    lines = text.splitlines()
    for block in _structure(text).blocks:
        for part in sorted([*block.entries, *block.blocks], key=lambda node: node.line):
            piece = lines[part.line - 1: part.end]
            for number, statement in _statements("\n".join(piece)):
                if statement.split()[0].lower() == "edit":
                    yield "\n".join([*CLOSED_AHEAD, lines[block.line - 1], *piece[:number]]) + "\n"


def _check_a_cut_is_refused(text: str) -> None:
    """*text* is refused, naming the line this reader says is open."""
    refused = _structure(text).refused
    assert refused is not None and refused[0] == "open", refused
    with pytest.raises(ParseError) as raised:
        get_codec("fortigate_cli").parse(text)
    assert str(raised.value).startswith(UNENDED.format(line=refused[1])), str(raised.value)
    assert raised.value.snippet == ""


@pytest.mark.parametrize(
    "path", FORTIOS_CAPTURES, ids=[f"committed-{n}" for n in range(len(FORTIOS_CAPTURES))],
)
def test_a_committed_input_cut_inside_each_entry_is_refused(path: Path) -> None:
    """Cut after each of its ``edit`` lines, each committed input is
    refused, naming the line of the block that is open: line 3 of each
    cut of :func:`_cuts`, and the input's own line where it is cut
    whole."""
    text = _committed(path)
    cuts = 0
    for cut in _cuts(text):
        assert _structure(cut).refused == ("open", 3)
        _check_a_cut_is_refused(cut)
        cuts += 1
    edits = [number for number, statement in _statements(text) if statement.split()[0].lower() == "edit"]
    assert cuts == len(edits)
    lines = text.splitlines()
    for at in (edits[0], edits[-1]):
        _check_a_cut_is_refused("\n".join(lines[:at]) + "\n")


@pytest.mark.parametrize(
    "path", FORTIOS_CAPTURES, ids=[f"committed-{n}" for n in range(len(FORTIOS_CAPTURES))],
)
def test_a_stray_next_in_a_committed_input_loses_nothing(path: Path) -> None:
    """A ``next`` put before the ``end`` of the first block inside an
    entry closes nothing: the tree is what it was, and the line is
    counted where it was put."""
    text = _committed(path)
    structure = _structure(text)
    if not structure.nested_ends:
        pytest.skip("no block inside an entry")
    at = structure.nested_ends[0]
    lines = text.splitlines()
    changed = "\n".join([*lines[: at - 1], "next", *lines[at - 1:]]) + "\n"
    _check_the_blocks(changed)
    codec = get_codec("fortigate_cli")
    whole, with_next = codec.parse(text), codec.parse(changed)
    assert with_next.model_dump(exclude={"dropped_tier3_sections"}) == whole.model_dump(
        exclude={"dropped_tier3_sections"},
    )
    assert ONE_CLOSING_NOTHING.format(first=at) in with_next.dropped_tier3_sections
    kept = [row for row in whole.dropped_tier3_sections if not is_no_command_row(row)]
    assert [row for row in with_next.dropped_tier3_sections if not is_no_command_row(row)] == kept


# ---------------------------------------------------------------------------
# The checks can fail
# ---------------------------------------------------------------------------


def test_the_check_fails_for_an_entry_dropped() -> None:
    """A reading that drops the last entry of each block fails the
    check."""
    def dropping(raw: str) -> fg_parse._Blocks:
        read = fg_parse._read_blocks(raw)
        for block in read.blocks:
            del block.edits[-1:]
        return read

    with pytest.raises(AssertionError):
        _check_the_blocks(END_IN_AN_ENTRY, dropping)


def test_the_check_fails_for_a_block_dropped() -> None:
    def dropping(raw: str) -> fg_parse._Blocks:
        read = fg_parse._read_blocks(raw)
        return read._replace(blocks=read.blocks[:-1])

    with pytest.raises(AssertionError):
        _check_the_blocks(END_IN_AN_ENTRY, dropping)


def test_the_check_fails_for_a_block_put_in_the_wrong_place() -> None:
    """A block inside an entry read as a block of the table fails the
    check."""
    def moving(raw: str) -> fg_parse._Blocks:
        read = fg_parse._read_blocks(raw)
        for block in read.blocks:
            for entry in block.edits:
                block.sub_blocks.extend(entry.sub_blocks)
                entry.sub_blocks.clear()
        return read

    with pytest.raises(AssertionError):
        _check_the_blocks(STRAY_NEXT, moving)


def test_the_check_fails_for_a_line_left_uncounted() -> None:
    def uncounting(raw: str) -> fg_parse._Blocks:
        return fg_parse._read_blocks(raw)._replace(closing_nothing=0)

    with pytest.raises(AssertionError):
        _check_the_blocks(STRAY_NEXT, uncounting)


def test_the_check_fails_for_a_cut_text_read() -> None:
    """A reading that takes a cut text as it is, with no refusal, fails
    the check."""
    def rescuing(raw: str) -> fg_parse._Blocks:
        try:
            return fg_parse._read_blocks(raw)
        except ParseError:
            return fg_parse._Blocks([], 0, 0)

    with pytest.raises(pytest.fail.Exception):
        _check_the_blocks(TYPED["cut inside an entry"], rescuing)


def test_the_cut_check_fails_for_a_cut_text_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the parser reading a cut text as it is, the check of a cut
    of a committed input fails."""
    real = fg_parse._read_blocks

    def rescuing(raw: str) -> fg_parse._Blocks:
        try:
            return real(raw)
        except ParseError:
            return fg_parse._Blocks([], 0, 0)

    monkeypatch.setattr(fg_parse, "_read_blocks", rescuing)
    cut = next(_cuts(_committed(FORTIOS_CAPTURES[0])))
    with pytest.raises(pytest.fail.Exception):
        _check_a_cut_is_refused(cut)


def test_the_check_fails_for_another_line_named() -> None:
    """A refusal that names another line fails the check: here, the
    block at the top that a lost ``end`` left open is line 1, not the
    block read into it."""
    def naming_the_last(raw: str) -> fg_parse._Blocks:
        try:
            return fg_parse._read_blocks(raw)
        except ParseError as error:
            raise ParseError(
                str(error).replace("line 1 ", "line 2 "), path="line 2", snippet="",
            ) from error

    with pytest.raises(AssertionError):
        _check_the_blocks(TYPED["lost end"], naming_the_last)
