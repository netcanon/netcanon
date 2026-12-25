"""The indented text of an XML output, written from the elements.

``cisco_iosxe`` (NETCONF) and ``opnsense`` build their output as
``xml.etree`` elements.  The text is what ``xml.dom.minidom`` writes
(``toprettyxml`` with two spaces, as Python 3.13 and later escape) for
those elements serialised and read again, less its declaration and its
blank lines -- written from the elements themselves, so that the output
is built once.  A record that nothing looks at again is kept as its text,
which is smaller than its elements.

* :func:`xml_text` writes it, a run of pieces at a time, and holds what
  it has written to the limit on the output's length and to the
  request's deadline as it goes.
* :func:`count_ahead` counts what a record will take, when its elements
  are made: a renderer calls it for each record it writes, so that an
  output past the limit is refused while it is built, and not when it is
  whole.  It counts too little rather than too much (a record's
  elements, not those round it), so that no output that fits is refused.
  :func:`counted` does it for a loop that writes a record a turn.
* :func:`settle` keeps a record as its text from then on, in its place
  in the output; :func:`counted`, and :func:`count_ahead` with *last*,
  do it for what they count.

Held to minidom by ``tests/unit/migration/codecs/test_xml_text.py`` and
``tests/unit/migration/codecs/opnsense/test_pretty_print.py``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from functools import lru_cache
from typing import TypeVar, cast
from xml.etree import ElementTree as ET
from xml.parsers import expat

from .. import limits

_T = TypeVar("_T")

#: How many pieces are joined at a time, and how many where records
#: that are kept as text, each many pieces long, are among them.
_RUN = 4096
_RUN_OF_RECORDS = 64

#: The longest text a record is kept as.  A longer one keeps its element,
#: with its parts as they are: joined, they would be there twice.
_RECORD_MAX = 65_536

_NO_PREFIXES: Mapping[str, str] = {}


class _Settled:
    """The tag of an element that holds its record as text, with the
    namespaces the record's tags use, for the element round it that
    declares them."""

    __slots__ = ("namespaces",)

    def __init__(self, namespaces: frozenset[str]) -> None:
        self.namespaces = namespaces


#: One tag for each set of namespaces, not one a record.
_settled = lru_cache(maxsize=64)(_Settled)


def xml_text(root: ET.Element, prefixes: Mapping[str, str] = _NO_PREFIXES) -> str:
    """The text of *root*, indented by two spaces a level.

    Args:
        root: The outermost element.
        prefixes: The prefix of each namespace a tag names as
            ``{namespace}tag``; ``""`` for a default namespace.  Each one
            in use is declared on the outermost element that has such a
            tag, as ``ElementTree.tostring`` declares it.

    A record kept as its text (:func:`settle`) gives it up as it is
    written, so *root* is written once.

    Raises:
        LimitExceeded: The text passes the limit in force, or the
            deadline has passed.
        ExpatError: The text is not well-formed XML (a character XML
            has no form for, a comment that holds ``--``).
    """
    reader = expat.ParserCreate()
    pieces: list[str] = []
    runs: list[str] = []
    length = 0

    def join() -> None:
        # Called where the last piece ends a line, so a run is whole lines.
        nonlocal length
        run = "".join(pieces)
        pieces.clear()
        reader.Parse(run, False)
        lines = limits.ticked(run.splitlines())
        run = "".join(f"{line}\n" for line in lines if line.strip())
        runs.append(run)
        length += len(run)
        limits.written_so_far(length)

    _write(root, "", pieces, prefixes, False, join)
    join()
    reader.Parse("", True)
    return "".join(runs)


def count_ahead(
    element: ET.Element, depth: int, prefixes: Mapping[str, str] = _NO_PREFIXES,
    last: bool = False,
) -> None:
    """Count the text *element* will take, *depth* levels below the
    outermost one, before the output is written.  Call it once for a
    record, and for no element inside one that is counted.  *last* says
    that nothing looks at the element or adds to it any more, so it is
    kept as that text (:func:`settle`).

    Raises:
        LimitExceeded: What is counted so far passes the limit in force,
            or the deadline has passed.
    """
    pieces: list[str] = []
    _write(element, "  " * depth, pieces, prefixes, True, None)
    limits.text_ahead(sum(map(len, pieces)))
    if last:
        _hold(element, pieces)


def settle(
    element: ET.Element, depth: int, prefixes: Mapping[str, str] = _NO_PREFIXES,
) -> None:
    """Keep *element*, *depth* levels below the outermost one, as its
    text.  It stays where it is in the output; nothing can be found in
    it or added to it any more.  Its text is not counted here: this is
    for a record whose parts were counted as they were made.

    An element round it declares the namespaces its tags use, so one
    that is the outermost of its namespace is not settled.
    """
    pieces: list[str] = []
    _write(element, "  " * depth, pieces, prefixes, True, None)
    _hold(element, pieces)


def _hold(element: ET.Element, pieces: list[str]) -> None:
    """Make *element* hold *pieces*, the text of it, and nothing else --
    where it is more than one value (which takes no more than its text)
    and no longer than :data:`_RECORD_MAX`."""
    if len(element) == 0 or sum(map(len, pieces)) > _RECORD_MAX:
        return
    tag, tail = _settled(frozenset(_namespaces(element))), element.tail
    element.clear()
    element.tag, element.text, element.tail = tag, "".join(pieces), tail  # type: ignore[assignment]


def counted(
    records: Iterable[_T], parent: ET.Element | list[ET.Element], depth: int,
) -> Iterator[_T]:
    """*records*, one at a time, for a loop that writes each under
    *parent*: when the loop comes back for the next one, each element
    the last one added to *parent* is counted (:func:`count_ahead`),
    *depth* levels below the outermost, and kept as its text: the loop
    and what follows it may not look into one again.  A record that
    wrote nothing is a look at the deadline like any other
    (:func:`..limits.ticked`)."""
    for record in limits.ticked(records):
        held = len(parent)
        yield record
        for element in parent[held:]:
            count_ahead(element, depth, last=True)


def _as_read(data: str) -> str:
    """Character data as expat reads it back: a line ends in a line feed."""
    return data.replace("\r\n", "\n").replace("\r", "\n")


def _escaped(data: str) -> str:
    return data.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _escaped_value(value: str) -> str:
    return (
        _escaped(value).replace('"', "&quot;").replace("\r", "&#13;")
        .replace("\n", "&#10;").replace("\t", "&#9;")
    )


def _name(tag: str, prefixes: Mapping[str, str]) -> str:
    """*tag* as it is written: ``{namespace}tag`` with its prefix."""
    if tag[0] != "{":
        return tag
    namespace, _, local = tag[1:].partition("}")
    prefix = prefixes[namespace]
    return f"{prefix}:{local}" if prefix else local


def _namespaces(element: ET.Element) -> set[str]:
    """The namespaces the tags of *element* and below use."""
    used: set[str] = set()
    for node in element.iter():
        if isinstance(node.tag, _Settled):
            used |= node.tag.namespaces
        elif isinstance(node.tag, str) and node.tag[0] == "{":
            used.add(node.tag[1:].partition("}")[0])
    return used


def _declarations(element: ET.Element, prefixes: Mapping[str, str]) -> str:
    """The namespaces the tags of *element* and below use, declared, in
    the order of their prefixes."""
    used = _namespaces(element)
    return "".join(
        f' xmlns{":" if prefix else ""}{prefix}="{_escaped_value(namespace)}"'
        for prefix, namespace in sorted((prefixes[n], n) for n in used)
    )


def _write(
    element: ET.Element, indent: str, out: list[str], prefixes: Mapping[str, str],
    declared: bool, join: Callable[[], None] | None,
) -> None:
    """One element as minidom's ``Element.writexml`` writes it: its
    children are its text, each child element or comment, and the text
    after each (its tail), as the elements read again hold them.

    *declared* says whether an element round this one declares the
    namespaces; *join* is called when enough pieces are in *out*."""
    if element.tag is ET.Comment:
        out.append(f"{indent}<!--{_as_read(str(element.text))}-->\n")
        return
    if isinstance(element.tag, _Settled):
        out.append(cast(str, element.text))
        if join is not None:
            # The output itself: the text is not there twice.
            element.text = None
        return
    name = _name(element.tag, prefixes)
    out.append(f"{indent}<{name}")
    if not declared and element.tag[0] == "{":
        out.append(_declarations(element, prefixes))
        declared = True
    for key, value in element.items():
        out.append(f' {key}="{_escaped_value(value)}"')
    nodes: list[ET.Element | str] = []
    if element.text:
        nodes.append(_as_read(element.text))
    for child in element:
        nodes.append(child)
        if child.tail:
            nodes.append(_as_read(child.tail))
    if not nodes:
        out.append("/>\n")
        return
    out.append(">")
    if len(nodes) == 1 and isinstance(nodes[0], str):
        out.append(_escaped(nodes[0]))
    else:
        out.append("\n")
        inner = indent + "  "
        for node in nodes:
            if isinstance(node, str):
                out.append(_escaped(f"{inner}{node}\n"))
                continue
            _write(node, inner, out, prefixes, declared, join)
            if join is not None and len(out) > (
                _RUN_OF_RECORDS if isinstance(node.tag, _Settled) else _RUN
            ):
                join()
        out.append(indent)
    out.append(f"</{name}>\n")
