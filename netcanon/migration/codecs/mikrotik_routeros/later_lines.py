"""What the later lines of a RouterOS menu do to the records before them.

An export states a record whole, on its ``add`` line.  A script, or a
text put together by hand, adds a record and changes it further down:
``set ops group=read``, ``disable ops``, ``remove [ find name=ops ]``.
Read by its ``add`` lines alone, such a text gives the target the record
as it was before the change.  :func:`settle` applies the lines in order,
so that the last value stands, and gives back the records as they end.

A line selects its records by name (``ops``, ``ops,joe``,
``numbers=ops``), by a search (``[ find name=ops ]``, ``[ find ]`` for
all of them) or by number (MikroTik, "Command Line Interface": the
numbers ``print`` gives, anew each time).  A number is a place in a list
that holds the router's own records as well, so the text does not say
which record it is.  Such a line, and one whose search is not read here,
is given back as :class:`Unsettled`, and the caller decides what it may
have meant: a line that may LIMIT a record must not be passed over.

Such a text is typed, so a word may be cut short: "if it is not
ambiguous, the console accepts it as a full name" (the same page).
A menu that is one record, as ``/snmp`` is, has no selector:
:func:`stated` reads a line of it.
Only a plain name that no record has says nothing of the text's
records.  Anything else in its place, and any line that holds one of
the commands in a form not read here, is unsettled too.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import NamedTuple

from ...limits import ticked

#: One name of a selector: quoted, or a bare word.
_A_NAME = re.compile(r'"(?:\\.|[^"\\])*+"|[^\s,="\[\]]++')

#: A selector that is a search: ``[ find ... ]``, and what it asks (group 1).
_A_SEARCH = re.compile(r'\[[^\S\n]*+find\b((?:"(?:\\.|[^"\\])*+"|[^"\]])*+)\]')

#: One ``key=value`` of a search, and the blanks after it.
_A_CONDITION = re.compile(r'(?<![\w-])([\w-]++)=("(?:\\.|[^"\\])*+"|[^\s"]++)(?:\s++|$)')

#: A name as RouterOS takes one without quotes.
_PLAIN_NAME = re.compile(r"[\w.#@-]++")

#: The commands that change a record, and those that say nothing of one.
_CHANGES = frozenset({"set", "disable", "enable", "remove"})
_OTHERS = frozenset({"comment", "export", "find", "get", "move", "print"})
_COMMANDS = _CHANGES | _OTHERS | {"add", "edit"}

_NOT_READ = "a form that is not read"
_WORDS = re.compile(r"[a-z]++")


def begins_a_command(word: str) -> bool:
    """Whether *word* is a command or one cut short."""
    return any(command.startswith(word) for command in _COMMANDS)


def _command_of(line: str) -> str | None:
    """The command *line* gives, whole or cut short: ``""`` where it
    changes no record, ``None`` where it may and is not read."""
    word = line.split(None, 1)[0] if line else ""
    if word in _COMMANDS:
        return {"edit": None}.get(word, "" if word in _OTHERS else word)
    meant = {command for command in _COMMANDS if command.startswith(word)} if word else _OTHERS
    if meant:
        if meant <= _OTHERS:
            return ""
        # One or two letters may begin a menu's name as well.
        return _command_of(min(meant)) if len(meant) == 1 and len(word) > 2 else None
    held = any(
        len(word) > 2 and any(command.startswith(word) for command in _CHANGES | {"edit"})
        for word in set(_WORDS.findall(line.lower()))
    )
    return None if held else ""


def _key_of(word: str, keys: Iterable[str]) -> str:
    """The one of *keys* that *word* is or begins, or ``""``."""
    if word in keys:
        return word
    meant = [key for key in keys if key.startswith(word)]
    return meant[0] if len(meant) == 1 else ""


def stated(
    line: str, parse_kv: Callable[[str], dict[str, str]],
    keys: frozenset[str], open_at: Mapping[str, str],
) -> tuple[dict[str, str], set[str]]:
    """What a *line* of a menu that is one record says of it.

    Args:
        line: The line, without the menu's path.
        parse_kv: The parser's reader of ``key=value`` words.
        keys: What a line can state.  A key cut short is read as the one
            it begins.
        open_at: Those of *keys* that can limit the record, each with
            the value that does not.

    Returns:
        The values the line states, and those of *open_at* that it may
        limit in a form that is not read.  A line that holds no word of
        one limits none, whatever its form.
    """
    command = _command_of(line)
    if command not in ("set", None):
        return {}, set()
    rest = line.partition(" ")[2] if command else line
    values, words = {}, set()
    for word, value in parse_kv(rest).items():
        key = _key_of(word, keys)
        if key:
            values[key] = value
        else:
            words.add(word.lower())
    left = _A_CONDITION.sub(" ", rest).lower()
    words.update(word for word in _WORDS.findall(left) if len(word) > 2)
    limited = {
        key for key, value in open_at.items()
        if "$" in left or any(key.startswith(word) for word in words)
        or (command is None and values.get(key, value) != value)
    }
    return (values if command else {}), limited


@dataclass(frozen=True)
class Unsettled:
    """A line that changes records the text does not tell.

    Attributes:
        command: ``set``, ``disable``, ``enable`` or ``remove``, or
            ``""`` where what the line does is not read.
        values: What a ``set`` states.
        by: How it selects, in words for a row; no name of the text.
        before: The line can change the records whose number is below
            this one: those added before it.
    """

    command: str
    values: Mapping[str, str]
    by: str
    before: int

    def said(self, what: str) -> str:
        """The line in words for a row, *what* being its record."""
        does = f"`{self.command}` selects its {what} by" if self.command else "line is in"
        return f"a later {does} {self.by}, so the text does not say which {what} it limits"


class Settled(NamedTuple):
    """What :func:`settle` read.

    Attributes:
        records: The records by number, in the order they were added (a
            shipped one first).
        unsettled: The lines that could not be tied to a record.
        told: The records whose name a line of the text gives: those it
            added, renamed, or selected by it.  A shipped record that is
            not here has a name the text does not show.
    """

    records: dict[int, dict[str, str]]
    unsettled: list[Unsettled]
    told: set[int]


def settle(
    lines: Iterable[str],
    parse_kv: Callable[[str], dict[str, str]],
    *,
    shipped: Iterable[Mapping[str, str]] = (),
    keys: Iterable[str],
    defaults: Mapping[str, str | None],
    shipped_is_0: bool = False,
) -> Settled:
    """The records of a menu once every line of it has been applied.

    Args:
        lines: The menu's lines, in order, without its path.
        parse_kv: The parser's reader of ``key=value`` words.
        shipped: Records the router has before the first line.
        keys: What a line can state of a record.  A key cut short is
            read as the one it begins.
        defaults: The keys a search may ask after besides ``name``, with
            what a record holds that does not state one (``None``: not
            known).  A search for another key is not settled: one value
            can be written in two ways (``10.0.0.1``, ``10.0.0.1/32``).
        shipped_is_0: The first shipped record heads the router's list,
            so the number 0 is that record for as long as it is there.

    Returns:
        The records as they end.  A plain name no record has is the
        router's own or a mistake: it changes nothing of the text's.
    """
    menu = _Menu(parse_kv, frozenset(keys), defaults, {"0"} if shipped_is_0 else set())
    for record in shipped:
        menu.add(dict(record))
    menu.told.clear()
    for line in ticked(lines):
        menu.read(line.strip())
    return Settled(menu.records, menu.unsettled, menu.told)


class _Menu:
    """The records so far, and where each name is among them."""

    def __init__(
        self, parse_kv: Callable[[str], dict[str, str]], keys: frozenset[str],
        defaults: Mapping[str, str | None], numbers: set[str],
    ) -> None:
        self.records: dict[int, dict[str, str]] = {}
        self.unsettled: list[Unsettled] = []
        self.told: set[int] = set()
        #: Numbers that are a record's whatever else the router holds.
        self._numbers = numbers
        self._parse_kv = parse_kv
        self._keys = keys
        self._defaults = defaults
        self._by_name: dict[str, dict[int, None]] = {}
        self._next = 0
        #: Names a line gave to a record that could not be told.
        self._given_unseen: set[str] = set()
        #: Every name a record has had, by the name in one letter case.
        self._had: dict[str, set[str]] = {}
        #: How many more records the searches may look at.  One line can
        #: ask after every record, so the work is held to the number of
        #: lines; a line past it is not settled.
        self._looks = 10_000

    def add(self, record: dict[str, str]) -> None:
        self.records[self._next] = record
        self._call(self._next, record.get("name", ""))
        self._next += 1
        self._looks += 16

    def _call(self, number: int, name: str) -> None:
        self.told.add(number)
        self._by_name.setdefault(name, {})[number] = None
        self._had.setdefault(name.casefold(), set()).add(name)

    def read(self, line: str) -> None:
        command = _command_of(line)
        rest = line.partition(" ")[2].strip()
        if command == "add":
            stated = self._parse_kv(rest)
            self.add({self._key(key) or key: value for key, value in stated.items()})
        elif command is None:
            self.unsettled.append(Unsettled("", {}, _NOT_READ, self._next))
        elif command:
            chosen, by, rest = self._select(rest)
            values = self._pairs(rest.strip())
            if values is None or (values and command != "set"):
                command, values, by = "", {}, _NOT_READ
                chosen = []
            if by:
                self.unsettled.append(Unsettled(command, values, by, self._next))
                if values.get("name"):
                    self._given_unseen.add(values["name"])
            for number in chosen:
                self._change(number, command, values)

    def _change(self, number: int, command: str, values: Mapping[str, str]) -> None:
        record = self.records[number]
        if command == "remove":
            del self.records[number]
            del self._by_name[record.get("name", "")][number]
        elif command == "set":
            if "name" in values:
                del self._by_name[record.get("name", "")][number]
                self._call(number, values["name"])
            record.update(values)
        else:
            record["disabled"] = "yes" if command == "disable" else "no"

    def _key(self, word: str) -> str:
        return _key_of(word, self._keys)

    def _pairs(self, text: str) -> dict[str, str] | None:
        """The ``key=value`` words of *text*, or ``None`` where it holds
        anything else or a key that is not known."""
        pairs, at = {}, 0
        while (one := _A_CONDITION.match(text, at)) is not None:
            key = self._key(one.group(1))
            if not key:
                return None
            pairs[key] = self._plain(one.group(2))
            at = one.end()
        return pairs if at == len(text) else None

    def _select(self, rest: str) -> tuple[list[int], str, str]:
        """The records *rest* begins by naming, why they cannot be told
        (or ``""``), and what follows the selector."""
        search = _A_SEARCH.match(rest)
        if search:
            chosen, by = self._search(search.group(1).strip())
            return chosen, by, rest[search.end():]
        rest = rest.removeprefix("numbers=")
        names, at = [], 0
        while (name := _A_NAME.match(rest, at)) is not None:
            names.append(name.group())
            at = name.end()
            if not rest.startswith(",", at):
                break
            at += 1
        if not names or (at < len(rest) and not rest[at].isspace()):
            return [], _NOT_READ, rest
        chosen: dict[int, None] = {}
        by = ""
        for name in names:
            found, why = self._named(name)
            chosen.update(found)
            by = by or why
        return list(chosen), by, rest[at:]

    def _named(self, word: str) -> tuple[dict[int, None], str]:
        """The records of one name of a selector, and why it cannot be told."""
        if word in self._numbers and int(word) in self.records:
            return {int(word): None}, ""
        if word.replace("-", "").isdigit():
            return {}, "number"
        quoted = word[0] == '"'
        name = self._plain(word)
        found, by = self._called(name)
        # A quoted text can hold a variable; bare, anything but a name is
        # one, or a part of a script.
        if not found and ("$" in word if quoted else not _PLAIN_NAME.fullmatch(word)):
            return {}, _NOT_READ
        return found, by

    def _called(self, name: str) -> tuple[dict[int, None], str]:
        """The records called *name*, and why they cannot be told.

        No page says whether the router tells ``Ops`` from ``ops``, so a
        name that differs from a record's in its letter case alone is
        not tied to it, and not passed over.
        """
        found = self._by_name.get(name, {})
        if name in self._given_unseen:
            return dict(found), "a name a line gave to a record by number or search"
        if name not in self._had.get(name.casefold(), {name}):
            return {}, "a name in another letter case"
        self.told.update(found)
        return self._looked_at(found)

    def _search(self, asked: str) -> tuple[list[int], str]:
        """The records a search finds, and why it cannot be told."""
        conditions = self._pairs(asked.removeprefix("where").strip())
        if conditions is None or not conditions.keys() <= {"name", *self._defaults}:
            return [], "a search that is not read"
        among, by = (
            self._called(conditions["name"]) if "name" in conditions
            else self._looked_at(self.records)
        )
        chosen = []
        for number in among:
            record = self.records[number]
            held = {key: record.get(key, self._defaults.get(key)) for key in conditions}
            if held == conditions:
                chosen.append(number)
            elif not all(self._differ(key, held[key], conditions[key]) for key in held
                         if held[key] != conditions[key]):
                return [], "a search that is not read"
        return chosen, by

    def _differ(self, key: str, held: str | None, asked: str) -> bool:
        """Whether two values of *key* that are written otherwise are two:
        not where one is unknown, where the letter case alone parts them,
        or where ``yes`` may be written ``true``."""
        words = {held, asked}
        return held is not None and held.casefold() != asked.casefold() and (
            self._defaults.get(key) not in ("yes", "no") or words == {"yes", "no"}
        )

    def _looked_at(self, found: Mapping[int, object]) -> tuple[dict[int, None], str]:
        """*found*, if so many records may still be looked at."""
        self._looks -= len(found)
        if self._looks < 0:
            return {}, "a search that is not read"
        return dict.fromkeys(found), ""

    def _plain(self, word: str) -> str:
        """*word* without its quotes and escapes."""
        return self._parse_kv(f"x={word}").get("x", "")
