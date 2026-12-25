"""The OPNsense output is written from the tree as minidom wrote it.

The renderer wrote the tree, read it again into a
``xml.dom.minidom`` DOM and pretty-printed that.  With static routes
written, a config of tens of thousands of routes made that DOM a
hundred megabytes for a moment, where every other target renders the
same tree in ten.  The text is now written from the tree itself; these
tests hold it to minidom's, which is the oracle (another
implementation): on a tree of every shape the renderer makes or could
make, and on the render of every committed input of every public codec
onto OPNsense.

minidom before Python 3.13 writes a quote in text as ``&quot;`` and a
line feed, a carriage return or a tab in an attribute as it stands; the
writer follows 3.13 and later.  There the comparison is exact.  Before
3.13 it reads those four escapes alike on both sides
(:func:`_read_alike`), the cases that differ are written out by hand
for every version, and the output of every committed input is parsed
again, which a quote left bare in an attribute would fail.
"""

from __future__ import annotations

import sys
from pathlib import Path
from xml.dom.minidom import parseString
from xml.etree import ElementTree as ET
from xml.parsers.expat import ExpatError

import pytest

from netcanon.migration._one_line import one_line_each
from netcanon.migration.codecs import _xml_text as X
from netcanon.migration.codecs._xml_text import xml_text
from netcanon.migration.codecs.opnsense import render as R
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.fixture_dirs import DIR_TO_CODEC_NAME

FIXTURES = Path(__file__).resolve().parents[4] / "fixtures"
PUBLIC = set(list_public_codecs())

_BEFORE_3_13 = sys.version_info < (3, 13)


def _read_alike(text: str) -> str:
    """*text* as it stands from Python 3.13; before it, with the escapes
    on which minidom's versions differ read back, and broken into lines
    as :func:`_minidom` breaks them (a carriage return read back from an
    attribute ends a line there, as minidom's own did)."""
    if not _BEFORE_3_13:
        return text
    for escape, char in (("&quot;", '"'), ("&#9;", "\t"), ("&#10;", "\n"), ("&#13;", "\r")):
        text = text.replace(escape, char)
    return "\n".join(line for line in text.splitlines() if line.strip()) + "\n"


def _minidom(root: ET.Element) -> str:
    """What the renderer wrote when it wrote it by way of minidom."""
    pretty = parseString(ET.tostring(root, encoding="unicode")).toprettyxml(indent="  ")
    lines = pretty.splitlines()
    if lines and lines[0].startswith("<?xml"):
        lines = lines[1:]
    return "\n".join(line for line in lines if line.strip()) + "\n"


def _every_shape() -> ET.Element:
    root = ET.Element("opnsense")
    ET.SubElement(root, "empty")
    ET.SubElement(root, "blank").text = ""
    ET.SubElement(root, "spaces").text = "   "
    ET.SubElement(root, "text").text = 'a & b < c > d "e" \'f\' é ✓'
    attrs = ET.SubElement(root, "attrs", {"b": 'x "y" & <z>', "a": "1"})
    attrs.text = "v"
    tabs = ET.SubElement(root, "tabs", {"t": "a\tb", "n": "a\nb", "r": "a\rb"})
    ET.SubElement(tabs, "child")
    nested = ET.SubElement(root, "nested")
    nested.append(ET.Comment(" review: a comment & <its> text "))
    deeper = ET.SubElement(nested, "deeper")
    ET.SubElement(deeper, "leaf").text = "1"
    ET.SubElement(deeper, "leaf").text = "2"
    mixed = ET.SubElement(root, "mixed")
    mixed.text = "before"
    one = ET.SubElement(mixed, "one")
    one.tail = "between"
    two = ET.SubElement(mixed, "two")
    two.tail = "  "
    ends = ET.SubElement(root, "ends")
    ends.text = "a\r\nb\rc"
    root.append(ET.Comment("last"))
    return root


def _quiet_shapes() -> ET.Element:
    """The shapes on which every minidom agrees."""
    root = _every_shape()
    root.remove(root.find("tabs"))
    root.find("text").text = "a & b < c > d 'f' é ✓"
    return root


class TestHeldToMinidom:
    def test_every_version_agrees_on_the_quiet_shapes(self) -> None:
        root = _quiet_shapes()
        assert xml_text(root) == _minidom(root)

    def test_every_shape(self) -> None:
        root = _every_shape()
        assert _read_alike(xml_text(root)) == _read_alike(_minidom(root))

    def test_the_cases_minidom_wrote_otherwise_before_3_13(self) -> None:
        root = ET.Element("r")
        ET.SubElement(root, "q").text = 'say "hi"'
        ET.SubElement(root, "a", {"v": "a\tb\nc\rd\"e"})
        assert xml_text(root) == (
            "<r>\n"
            '  <q>say "hi"</q>\n'
            '  <a v="a&#9;b&#10;c&#13;d&quot;e"/>\n'
            "</r>\n"
        )

    def test_a_tree_that_is_not_xml_fails_as_it_did(self) -> None:
        root = ET.Element("r")
        ET.SubElement(root, "bad").text = "a\x01b"
        with pytest.raises(ExpatError):
            xml_text(root)
        root = ET.Element("r")
        root.append(ET.Comment("a -- b"))
        with pytest.raises(ExpatError):
            xml_text(root)

    def test_the_check_can_fail(self) -> None:
        """An indentation of one space is seen."""
        root = _quiet_shapes()
        assert xml_text(root).replace("\n  ", "\n ") != _minidom(root)
        root = _every_shape()
        assert _read_alike(xml_text(root).replace("\n  ", "\n ")) != _read_alike(
            _minidom(root)
        )


def _inputs() -> list[tuple[str, Path]]:
    found = []
    for top in ("real", "synthetic"):
        for path in sorted(p for p in (FIXTURES / top).rglob("*") if p.is_file()):
            if path.suffix.lower() in {".md", ".json", ".yaml", ".yml", ".py"}:
                continue
            label = path.relative_to(FIXTURES).parts[1]
            codec = DIR_TO_CODEC_NAME.get(label, label)
            if label == "cisco_iosxe" and path.suffix.lower() == ".xml":
                codec = "cisco_iosxe"
            if codec in PUBLIC:
                found.append((codec, path))
    return found


INPUTS = _inputs()


@pytest.mark.parametrize(
    ("codec", "path"), INPUTS, ids=[p.relative_to(FIXTURES).as_posix() for _, p in INPUTS],
)
def test_every_committed_input_onto_opnsense_is_written_as_minidom_wrote_it(
    codec: str, path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    trees: list[ET.Element] = []
    written = R.xml_text

    def keep(root: ET.Element) -> str:
        trees.append(root)
        return written(root)

    monkeypatch.setattr(R, "xml_text", keep)
    # The elements as they are made: a record is kept as its text.
    monkeypatch.setattr(X, "_hold", lambda element, pieces: None)
    tree = get_codec(codec).parse(path.read_text(encoding="utf-8", errors="replace"))
    one_line_each(tree)   # as the pipeline does before a render
    get_codec("opnsense").render(tree)
    assert len(trees) == 1
    text = written(trees[0])
    assert _read_alike(text) == _read_alike(_minidom(trees[0]))
    ET.fromstring(text)
    monkeypatch.undo()
    assert get_codec("opnsense").render(tree) == text


def test_the_inputs_are_found() -> None:
    assert len({codec for codec, _ in INPUTS}) >= 10
