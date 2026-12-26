"""Which interfaces the later lines of a RouterOS text shut.

An export states ``disabled=yes`` on the line of the interface, and the
parser of each menu reads it there.  A text that is typed says it further
down: ``disable ether5``, ``set wan disabled=yes``, in the interface's own
menu or in ``/interface``, which holds them all.  :func:`shut_by_later_lines`
goes through those lines in order, once the whole text has been read, so
that the last one stands.

Only the state is taken from them.  A name is looked up as an interface's
name, then as its factory name.  ``set ether1 name=wan`` makes two
interfaces of one port in the tree, so a name a port has had stays its name
here, and a line that shuts one of them shuts both.

A line that may shut an interface and does not say which one is counted:
nothing is shut on its word, for that could cut the new device off, and a
row asks the reader to look (:func:`may_be_shut_row`).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from ...canonical.intent import CanonicalInterface
from ...limits import ticked
from .later_lines import _A_CONDITION, _A_NAME, _A_SEARCH, _command_of
from .port_names import is_factory_port_name

_PORT = "/interface ethernet"
_VRRP = "/interface vrrp"
#: The menu of every interface, and those whose records the parser reads.
_ALL = "/interface"
_MENUS = frozenset({
    _ALL, _PORT, _VRRP, "/interface vlan", "/interface bridge", "/interface bonding",
    "/interface gre", "/interface eoip", "/interface ipip",
})
#: A menu of one kind of interface (`/interface list` is one of names).
_A_KIND_RE = re.compile(r"/interface (?!list$)[\w-]+")
_WORDS = re.compile(r"[a-z]++")


@dataclass
class _Interface:
    """An interface the text names: its menu (``""`` where no line of the
    text says), whether a later line shut it (``None``: none did), and
    whether one removed it, after which only an ``add`` makes it again."""

    menu: str = ""
    shut: bool | None = None
    removed: bool = False


def may_be_shut_row(count: int) -> str:
    """The row for *count* lines that may shut an interface no one can tell."""
    return (
        f"/interface: {count} later line(s) may shut a port and do not say which in "
        "a form that is read; a port that was shut on the source may be open in the "
        "output; check the ports before you connect them; not translated"
    )


def says_state_only(line: str, parse_kv: Callable[[str], dict[str, str]]) -> bool:
    """Whether *line* of ``/interface`` states no more than what
    :func:`shut_by_later_lines` takes, so that no other row is owed."""
    command = _command_of(line)
    return command in ("disable", "enable") or (
        command == "set" and parse_kv(line).keys() == {"disabled"}
    )


def shut_by_later_lines(
    sections: Iterable[tuple[str, list[str]]],
    interfaces: dict[str, CanonicalInterface],
    vrrp: dict[str, dict[str, Any]],
    parse_kv: Callable[[str], dict[str, str]],
) -> int:
    """Set the state the last line gives, in place.

    Args:
        sections: The text's lines by menu, in order.
        interfaces: What the parser made of them, by name.  A factory port
            that only such a line names is added to it, shut: without it
            the port would be in no output and no row.
        vrrp: The VRRP instances by name, each with ``disabled``.  One
            that a line removed has ``removed`` as well: the source holds
            it no more, and nothing is to say that it does.
        parse_kv: The parser's reader of ``key=value`` words.

    Returns:
        How many lines may shut an interface that cannot be told.
    """
    text = _Text(interfaces, parse_kv)
    for menu, lines in sections:
        if menu in _MENUS:
            for line in ticked(lines):
                text.read(menu, line.strip())
        elif _A_KIND_RE.fullmatch(menu):
            for line in ticked(lines):
                if line.startswith("add"):
                    text.add(menu, parse_kv(line))
    for name, interface in interfaces.items():
        one = text.by_factory_name.get(interface.default_name) or text.by_name.get(name)
        if one is not None and one.shut is not None:
            interface.enabled = not one.shut
    for name, instance in vrrp.items():
        one = text.by_name.get(name)
        if one is not None and one.shut is not None:
            instance["disabled"] = one.shut
            instance["removed"] = one.removed
    for name in text.shut_unseen:
        if text.by_name[name].shut and name not in interfaces:
            interfaces[name] = CanonicalInterface(
                name=name, default_name=name, enabled=False,
                interface_type="ianaift:ethernetCsmacd",
            )
    return text.untold


class _Text:
    """The interfaces of the text, and each by its names."""

    def __init__(
        self, interfaces: Mapping[str, CanonicalInterface],
        parse_kv: Callable[[str], dict[str, str]],
    ) -> None:
        self.by_name: dict[str, _Interface] = {}
        self.by_factory_name: dict[str, _Interface] = {}
        #: Factory names that only a later line gives.
        self.shut_unseen: dict[str, None] = {}
        self.untold = 0
        #: Names a line gave to an interface that could not be told: which
        #: other name that one has is not known.
        self._given_unseen: set[str] = set()
        self._parse_kv = parse_kv
        self._all: list[_Interface] = []
        #: How many more interfaces a line for all of them may look at:
        #: one line can name every one, so the work is held to the size of
        #: the text.  A line past it is counted as one that cannot be told.
        self._looks = 100_000
        for interface in interfaces.values():
            name = interface.default_name or interface.name
            one = self.by_name.get(name) or self._new("")
            self.by_name[name] = one
            if interface.default_name:
                one.menu = _PORT
                self.by_factory_name[name] = one
        # A port renamed by a search for its factory name has its new name
        # from the start; where that is another's factory name, the lines
        # that rename the two are read in order.
        for interface in interfaces.values():
            if interface.default_name:
                self.by_name.setdefault(
                    interface.name, self.by_factory_name[interface.default_name],
                )

    def _new(self, menu: str) -> _Interface:
        one = _Interface(menu)
        self._all.append(one)
        return one

    def add(self, menu: str, stated: Mapping[str, str]) -> None:
        """An ``add`` line: an interface of *menu*, as it is stated."""
        name = stated.get("name", "")
        if not name:
            return
        one = self.by_name.get(name)
        if one is None or one.menu not in ("", menu):
            one = self.by_name[name] = self._new(menu)
        one.menu = menu
        if one.shut is not None:
            one.shut = stated.get("disabled", "").lower() in ("yes", "true")
            one.removed = False

    def read(self, menu: str, line: str) -> None:
        command = _command_of(line)
        if command == "add":
            self.add(menu, self._parse_kv(line))
        elif command is None:
            self.untold += self._may_shut(line)
            self._given_unseen.add(self._parse_kv(line).get("name", ""))
        elif command:
            chosen, rest = self._select(menu, line.partition(" ")[2].strip())
            if command == "set":
                stated = self._parse_kv(rest)
                shut = {"yes": True, "true": True, "no": False, "false": False}.get(
                    stated.get("disabled", "").lower(),
                )
                if shut is None:
                    self.untold += self._may_shut(rest)
                if stated.get("name"):
                    if chosen is not None and len(chosen) == 1:
                        self.by_name[stated["name"]] = chosen[0]
                    else:
                        self._given_unseen.add(stated["name"])
            else:
                # An interface that is removed carries no more than one
                # that is shut.
                shut = command != "enable"
            if shut is not None and chosen is None:
                self.untold += shut
            elif shut is not None:
                for one in chosen or ():
                    one.removed = one.removed or command == "remove"
                    one.shut = shut or one.removed

    def _may_shut(self, line: str) -> bool:
        """Whether *line*, which is not read, holds a word that shuts an
        interface, or a variable that may be one."""
        for key, value in self._parse_kv(line).items():
            if "disabled".startswith(key.lower()) and value.lower() not in ("no", "false"):
                return True
        left = _A_CONDITION.sub(" ", line).lower()
        words = _WORDS.findall(left)
        return "$" in left or any(
            (len(word) > 2 or at == 0)
            and ("disabled".startswith(word) or "remove".startswith(word))
            for at, word in enumerate(words)
        )

    def _select(self, menu: str, rest: str) -> tuple[list[_Interface] | None, str]:
        """The interfaces *rest* begins by naming, ``None`` where one of
        them cannot be told, and what follows."""
        search = _A_SEARCH.match(rest)
        if search:
            asked = search.group(1).strip().removeprefix("where").strip()
            return self._search(menu, asked), rest[search.end():]
        rest = rest.removeprefix("numbers=")
        chosen: list[_Interface] | None = []
        at = 0
        while (name := _A_NAME.match(rest, at)) is not None:
            one = self._named(menu, name.group())
            if one is None:
                chosen = None
            elif chosen is not None and self._is_of(one, menu):
                chosen.append(one)
            at = name.end()
            if not rest.startswith(",", at):
                break
            at += 1
        if at == 0 or (at < len(rest) and not rest[at].isspace()):
            return None, rest
        return chosen, rest[at:]

    @staticmethod
    def _is_of(one: _Interface, menu: str) -> bool:
        return menu == _ALL or one.menu == menu or (menu == _PORT and not one.menu)

    def _search(self, menu: str, asked: str) -> list[_Interface] | None:
        if not asked:
            self._looks -= len(self._all)
            if self._looks < 0:
                return None
            return [one for one in self._all if self._is_of(one, menu)]
        condition = _A_CONDITION.fullmatch(asked)
        if condition is None or condition.group(1) not in ("name", "default-name"):
            return None
        one = self._named(menu, condition.group(2), factory=condition.group(1) != "name")
        return None if one is None else [one] if self._is_of(one, menu) else []

    def _named(self, menu: str, word: str, *, factory: bool = False) -> _Interface | None:
        """The interface called *word*, or ``None`` where the text has
        none: a number, a script's word, or a name it does not show.  A
        factory port no other line names is one of the text's from here."""
        name = self._parse_kv(f"x={word}").get("x", "")
        if name in self._given_unseen:
            return None
        one = self.by_factory_name.get(name) if factory else None
        one = one or self.by_name.get(name) or self.by_factory_name.get(name)
        if one is None and menu in (_ALL, _PORT) and is_factory_port_name(name):
            one = self.by_name[name] = self.by_factory_name[name] = self._new(_PORT)
            self.shut_unseen[name] = None
        return one
