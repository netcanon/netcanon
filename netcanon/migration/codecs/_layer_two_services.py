"""
Layer 2 services on a port, which the tree has no place for: IOS-XE
``service instance`` and ``xconnect``, IOS XR ``l2transport``.

A port with one of them forwards frames and is not a routed port.  Its
record in the tree is that of a routed port, since that is what the lines
that are read say.  Up to 0.9.0 nothing said so: the service was in no
output and in no row, and a job could say ``completed``.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from .._tier3_detection import row_that_holds_the_job
from ..limits import ticked
from ._helpers import a_few_named, shown_name
from ._one_interface import one_interface


@dataclass(frozen=True)
class LayerTwoWords:
    """How a platform puts a port into a layer 2 service.

    Attributes:
        on_the_port: What a line of the port's own body opens, by the
            words it begins with, in lower case, and how many words after
            them tell one service of the port from another.
        on_the_header: The words that do so behind the port's name.
        without: For each of the words, what the output has instead.
    """

    on_the_port: Mapping[tuple[str, ...], int]
    without: Mapping[str, str]
    on_the_header: frozenset[str] = frozenset()


@dataclass
class _Services:
    """The services one word opens in a config."""

    #: Whether each is shut, by its port and what tells it from the
    #: port's others.
    shut: dict[tuple[str, ...], bool] = field(default_factory=dict)
    #: The name of each port, as its first header has it.
    ports: dict[str, str] = field(default_factory=dict)


def _opened_by(
    line: str, table: LayerTwoWords,
) -> tuple[str, tuple[str, ...]] | None:
    """The word of the table a line of a port's own body begins with, and
    what tells the service from the port's others."""
    words = line.split()
    for opens, more in table.on_the_port.items():
        end = len(opens)
        if tuple(map(str.lower, words[:end])) == opens:
            # ``service instance trunk 10 ethernet``: the word is no name.
            return " ".join(opens), tuple(w for w in words[end:] if w.lower() != "trunk")[:more]
    return None


def layer_two_rows(
    raw: str,
    header: Callable[[str], re.Match[str] | None],
    name: Callable[[re.Match[str]], str],
    table: LayerTwoWords,
) -> list[str]:
    """A row for each word of *table* the config has on a port; each holds
    the job.

    A stanza ends at the next line that is not indented.  Its own lines
    are at the indent of its first one; a line indented deeper is one of
    the service it stands in, and a ``shutdown`` there shuts the service
    and not the port.

    Args:
        raw: The config, as the interface reader is given it.
        header: What matches the line that opens an interface's stanza.
        name: The interface a match of *header* names.
        table: The words of the platform.
    """
    found: dict[str, _Services] = {}
    port = ""
    indent: int | None = None
    #: The service the lines of a depth are of: the one on the header, for
    #: the port's own, and the one opened last, for those below it.
    of_the_port: list[tuple[_Services, tuple[str, ...]]] = []
    of_the_line: tuple[_Services, tuple[str, ...]] | None = None

    def _open(word: str, which: tuple[str, ...]) -> tuple[_Services, tuple[str, ...]]:
        services = found.setdefault(word, _Services())
        key = (one_interface(port), *which)
        services.shut.setdefault(key, False)
        services.ports.setdefault(key[0], port)
        return services, key

    for line in ticked(raw.splitlines()):
        match = header(line)
        if match is not None:
            port, indent = name(match), None
            of_the_port = [
                _open(word, ()) for word in map(str.lower, line.split())
                if word in table.on_the_header
            ]
            continue
        if not line[:1].isspace():
            port = "" if line else port
            continue
        statement = line.strip().lower()
        if not port or not statement or statement.startswith("!"):
            continue
        depth = len(line) - len(line.lstrip())
        indent = depth if indent is None else indent
        if depth <= indent:
            opened = _opened_by(statement, table)
            of_the_line = _open(*opened) if opened else None
        if statement in ("shutdown", "no shutdown"):
            here = of_the_port if depth <= indent else [of_the_line] if of_the_line else []
            for services, key in here:
                services.shut[key] = statement == "shutdown"
    return [
        row_that_holds_the_job(_row(word, services, table.without[word]))
        for word, services in found.items()
    ]


def _row(word: str, services: _Services, without: str) -> str:
    """The row for the services *word* opens.  It shows a few names of
    ports and no word more of the config."""
    ports: Sequence[str] = [shown_name(port) for port in services.ports.values()]
    shut = sum(services.shut.values())
    return (
        f"{word}: {len(services.shut)} on {len(ports)} interface(s) ({a_few_named(ports)})"
        f"{f', {shut} of them shut' if shut else ''}: {without}"
    )
