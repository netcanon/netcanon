"""An XML config is read as ``defusedxml.ElementTree.fromstring`` reads it.

The one difference (:mod:`netcanon.migration.codecs._xml_read`): the
white space between two tags, which no parser takes for a value, is one
space.
"""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring

from netcanon.migration.codecs._xml_read import read_xml
from netcanon.migration.codecs.cisco_iosxe import codec as iosxe
from netcanon.migration.codecs.opnsense import parse as opnsense
from netcanon.migration.codecs.registry import get_codec

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
#: One file is a terminal's log with the config in it.
INPUTS = sorted(
    path for top in ("real", "synthetic") for path in (FIXTURES / top).rglob("*.xml")
    if path.read_bytes().lstrip()[:1] == b"<"
)


def _as_read(element: ET.Element, *, gaps: bool) -> list[object]:
    """Everything *element* holds; with *gaps*, blank text beside an
    element as one space."""
    def text(value: str | None, beside: bool) -> str | None:
        return " " if gaps and beside and value and value.isspace() else value

    return [
        element.tag, dict(element.attrib), text(element.text, len(element) > 0),
        text(element.tail, True), [_as_read(child, gaps=gaps) for child in element],
    ]


@pytest.mark.parametrize("path", INPUTS, ids=[p.relative_to(FIXTURES).as_posix() for p in INPUTS])
def test_every_committed_input(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    read = read_xml(text)
    assert _as_read(read, gaps=False) == _as_read(fromstring(text), gaps=True)
    gaps = {id(e.tail) for e in read.iter() if e.tail and e.tail.isspace()}
    assert len(gaps) == 1   # one string for all of them


def test_the_inputs_are_found() -> None:
    assert len(INPUTS) >= 3


@pytest.mark.parametrize("text", [
    "<a/>",
    "<a></a>",
    "<a>  </a>",                                  # a blank value
    "<a>\n  <b> \t </b>\n  <c>v</c>\n</a>",
    "<a> x <b/> y <c> z </c> </a>",               # text beside elements
    "<a>one<!-- a comment -->two</a>",
    "<a> <!-- a comment --> </a>",
    "<a>\n <!-- a comment -->\n <b>1</b></a>",
    "<a><b> &amp; </b> &lt; </a>",
    "<a><b><![CDATA[ <c> ]]></b><?do this?></a>",
    '<a xmlns="urn:one" xmlns:t="urn:two"><t:b t:c="1" d="2"/></a>',
    "<a>\u00a0<b>\u00a0</b></a>",
])
def test_every_shape(text: str) -> None:
    assert _as_read(read_xml(text), gaps=False) == _as_read(fromstring(text), gaps=True)


NETCONF = """<config xmlns="urn:ietf:params:xml:ns:netconf:base:1.0">
  <interfaces xmlns="http://openconfig.net/yang/interfaces">
    <interface>
      <name>Loopback1</name>
      <config>
        <name>Loopback1</name>
        <description>     </description>
      </config>
    </interface>
  </interfaces>
</config>
"""
CONFIG_XML = """<opnsense>
  <interfaces>
    <lan>
      <if>em0</if>
      <descr>     </descr>
      <ipaddr>192.0.2.1</ipaddr>
      <subnet>24</subnet>
    </lan>
  </interfaces>
</opnsense>
"""


@pytest.mark.parametrize(("codec", "text", "kept"), [
    ("cisco_iosxe", NETCONF, "     "),
    ("opnsense", CONFIG_XML, ""),      # this parser strips a description
])
def test_a_description_of_spaces_is_read_as_before(
    codec: str, text: str, kept: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    tree = get_codec(codec).parse(text)
    assert [i.description for i in tree.interfaces] == [kept]
    module = iosxe if codec == "cisco_iosxe" else opnsense
    monkeypatch.setattr(module, "read_xml", fromstring)
    assert get_codec(codec).parse(text) == tree


@pytest.mark.parametrize("path", INPUTS, ids=[p.relative_to(FIXTURES).as_posix() for p in INPUTS])
def test_every_committed_input_is_the_same_tree(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    codec = "opnsense" if "opnsense" in path.parts else "cisco_iosxe"
    text = path.read_text(encoding="utf-8")
    tree = get_codec(codec).parse(text)
    monkeypatch.setattr(iosxe if codec == "cisco_iosxe" else opnsense, "read_xml", fromstring)
    assert get_codec(codec).parse(text) == tree


def test_a_blank_value_is_not_a_gap() -> None:
    root = read_xml("<a>\n    <b>    </b>\n    <c/>\n</a>")
    assert root.findtext("b") == "    "
    assert root.text == " " and root[0].tail == " " and root[1].tail == " "


@pytest.mark.parametrize("text", ["", "<a>", "<a></b>", "<a/><b/>", "a", "<a>\x01</a>"])
def test_what_is_not_xml_is_an_error(text: str) -> None:
    with pytest.raises(ET.ParseError) as wanted:
        fromstring(text)
    with pytest.raises(ET.ParseError) as caught:
        read_xml(text)
    assert str(caught.value) == str(wanted.value)


@pytest.mark.parametrize("declared", ['"text"', 'SYSTEM "file:///etc/passwd"'])
def test_an_entity_is_refused(declared: str) -> None:
    with pytest.raises(DefusedXmlException):
        read_xml(f"<!DOCTYPE a [<!ENTITY e {declared}>]><a>&e;</a>")
