"""Read an XML config as elements.

``cisco_iosxe`` (NETCONF) and ``opnsense`` read their input here, which
is text nobody vouches for.  The reader is ``defusedxml``'s, which
refuses an entity bomb (billion laughs, quadratic blowup) and an
external entity (XXE); ``xml.etree``'s own expands internal entities by
default (seen on Python 3.14.4), so a small file could hold a worker.
See docs/security-triage/2026-05-21/01-investigation-A.md, alerts #14
and #15.  A parser reads its input with nothing else: ``ET`` there is
for what it looks up and writes.

What is built is what ``defusedxml.ElementTree.fromstring`` builds, with one
difference: white space that stands between two tags, the line breaks
and indentation of a printed config, is one space however long it was.
Such a run is a string of its own on every element, and is no value.  A
blank text with no element beside it (``<descr>  </descr>``) is a value
and stays as it is.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from xml.etree import ElementTree as ET

from defusedxml.ElementTree import XMLParser

if TYPE_CHECKING:
    from collections.abc import Mapping


class _Builder:
    """An ``ET.TreeBuilder`` that is given each text when what stands
    after it says whether it is a value.  A comment is left out, and the
    text on its two sides is one, as ``ET.TreeBuilder`` leaves it."""

    def __init__(self) -> None:
        self._tree = ET.TreeBuilder()
        self._text: list[str] = []
        # Whether the last tag opened an element that is still open.
        self._in_a_leaf = False

    def data(self, data: str) -> None:
        self._text.append(data)

    def _flush(self, value: bool) -> None:
        if self._text:
            text = "".join(self._text)
            self._text.clear()
            self._tree.data(text if value or not text.isspace() else " ")

    def start(self, tag: str, attrs: Mapping[str, str]) -> Any:
        self._flush(False)
        self._in_a_leaf = True
        return self._tree.start(tag, dict(attrs))

    def end(self, tag: str) -> Any:
        self._flush(self._in_a_leaf)
        self._in_a_leaf = False
        return self._tree.end(tag)

    def close(self) -> ET.Element:
        return self._tree.close()


def read_xml(text: str) -> ET.Element:
    """The outermost element of *text*.

    Raises:
        DefusedXmlException: The text declares an entity.
        ET.ParseError: The text is not well-formed XML.
    """
    parser = XMLParser(target=_Builder())
    parser.feed(text)
    root: ET.Element = parser.close()
    return root
