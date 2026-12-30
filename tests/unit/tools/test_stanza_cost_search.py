"""The stanza-count search: how it cuts a capture, and that it can find what it is for.

``tools/stanza_cost_search.py`` looks for parse work that grows faster
than the NUMBER of a config's stanzas, by writing each line and block
of every capture many times over.  It takes minutes and is run by hand;
what it found is pinned in ``tests/unit/test_untrusted_text_cost.py``.
A search that cannot find anything passes on every tree, so this pins
the two things it stands on: the units it cuts, and that a reader which
looks through what it has made is reported while one that finds by key
is not -- and the same for two kinds of line grown together.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path
from xml.sax.handler import ContentHandler

import pytest
from defusedxml import ElementTree
from defusedxml import sax as defused_sax

from netcanon.migration.codecs.registry import get_codec, list_public_codecs

pytestmark = pytest.mark.unit

_PATH = Path(__file__).resolve().parents[3] / "tools" / "stanza_cost_search.py"
_spec = importlib.util.spec_from_file_location("stanza_cost_search", _PATH)
assert _spec is not None and _spec.loader is not None
tool = importlib.util.module_from_spec(_spec)
sys.modules["stanza_cost_search"] = tool
_spec.loader.exec_module(tool)

SAMPLE = """hostname sw
!
interface Ethernet1
   description uplink
   switchport access vlan 10
!
interface Ethernet2
   description uplink
   switchport access vlan 20
!
ip route 10.1.0.0/16 192.0.2.1
ip route 10.2.0.0/16 192.0.2.1
"""


class _CountedClock:
    """A stand-in for the tool's ``time``: ``perf_counter`` reads the
    work counted into it so far, times *unit* seconds.  The tool's own
    ``_seconds`` then times a reading as it always does, and a reading
    is the work counted between its two reads of the clock -- what the
    reader did while it was timed, and nothing the machine did."""

    def __init__(self, unit: float) -> None:
        self.unit = unit
        self.work = 0

    def perf_counter(self) -> float:
        return self.work * self.unit


class TestTheUnitsOfACapture:
    def test_each_line_and_each_block_once_per_shape(self) -> None:
        lines, spans = tool.units(SAMPLE)
        cut = ["\n".join(lines[first:end]) for first, end in spans]
        assert cut == [
            "hostname sw",
            "!",
            "interface Ethernet1",
            # A block takes the line that closes it.
            "interface Ethernet1\n   description uplink\n   switchport access vlan 10\n!",
            "   description uplink",
            "   switchport access vlan 10",
            # ``Ethernet2`` and the second route differ from the first
            # only in their numbers: the same units.
            "ip route 10.1.0.0/16 192.0.2.1",
        ]

    def test_a_block_too_long_to_be_a_stanza_is_not_a_unit(self) -> None:
        text = "router bgp 1\n" + "".join(f"   neighbor 192.0.2.{n} remote-as 2\n" for n in range(80))
        _lines, spans = tool.units(text)
        assert all(end - first == 1 for first, end in spans)

    def test_an_xml_block_takes_its_closing_tag(self) -> None:
        lines, spans = tool.units("<a>\n  <b>\n    <c>1</c>\n  </b>\n</a>\n")
        assert "  <b>\n    <c>1</c>\n  </b>" in ["\n".join(lines[first:end]) for first, end in spans]


class TestAUnitWrittenAgain:
    LINES, SPANS = tool.units(SAMPLE)
    BLOCK = (2, 6)

    def test_identically(self) -> None:
        text = tool.written_again(self.LINES, self.BLOCK, 3, "A")
        assert text.count("interface Ethernet1\n") == 3 and text.count("switchport access vlan 10") == 3
        assert text.startswith("hostname sw\n!\ninterface Ethernet1") and "interface Ethernet2" in text

    def test_with_a_counter_in_its_first_line(self) -> None:
        text = tool.written_again(self.LINES, self.BLOCK, 3, "B")
        assert [f"interface Ethernet{n}\n" in text for n in (1, 2, 3)] == [True, True, True]
        assert text.count("switchport access vlan 10") == 3

    def test_with_a_counter_in_every_line_that_has_a_number(self) -> None:
        text = tool.written_again(self.LINES, self.BLOCK, 3, "C")
        # The counter under the first line starts again after 250, so
        # that a value with a range (a VLAN id) stays inside it.
        assert [f"switchport access vlan {n + 1}" in text for n in (1, 2, 3)] == [True, True, True]
        assert text.count("description uplink") == 4

    def test_with_the_lines_that_have_a_number_left_out(self) -> None:
        text = tool.written_again(self.LINES, self.BLOCK, 3, "D")
        assert text.split("\n")[2:11] == [
            "interface Ethernet1", "   description uplink", "!",
            "interface Ethernet2", "   description uplink", "!",
            "interface Ethernet3", "   description uplink", "!",
        ]
        # Ethernet2's own stanza, after the unit, is as it was.
        assert text.count("switchport access vlan") == 1

    def test_the_variants_of_a_line_and_of_a_block(self) -> None:
        assert tool._variants(["route 1"]) == ("A", "B")
        assert tool._variants(["interface Ethernet1", "   description uplink", "!"]) == ("A", "B", "C")
        assert tool._variants(["interface Ethernet1", "   vlan 10", "!"]) == ("A", "B", "C", "D")

    def test_a_line_with_no_number_gets_one_after_its_last_word(self) -> None:
        lines = ["set system login user ops class operator"]
        assert tool.written_again(lines, (0, 1), 2, "B").split("\n") == [
            "set system login user ops class operator1", "set system login user ops class operator2",
        ]

    def test_a_counter_that_would_end_a_range_takes_the_ranges_place(self) -> None:
        # Four NX-OS ``vlan <list>`` lines were flagged when the counter
        # was a range's end: ``20-<n>`` asks for more ids each line, so
        # the ids asked for grew with the square of the count, which is
        # the size of the ask (counted by ``limits.charge``), not a
        # handler's cost.  A range's place keeps one record a line.
        assert tool.written_again(["vlan 1,10,20-30"], (0, 1), 2, "B").split("\n") == [
            "vlan 1,10,1", "vlan 1,10,2",
        ]
        assert tool._numbered("vlan 1-2,10,20,30,1001-1002", 7) == "vlan 1-2,10,20,30,7"
        assert tool._numbered("interface ethernet1/1-48", 5) == "interface ethernet1/5"
        # A minus that follows no number is not a range.
        assert tool._numbered("ip route 0.0.0.0/0 -3", 4) == "ip route 0.0.0.0/0 -4"
        assert tool._numbered("vlan 10", 4, 250) == "vlan 5"


#: XML as the two XML codecs' inputs have it: an opening tag with an
#: attribute, names that hold a digit, a block inside a block, and
#: elements on one line that hold a number and that hold none, with an
#: attribute and without.
XML = """<config>
  <native xmlns="urn:example:native">
    <hostname>r1</hostname>
    <descr lang="en">uplink</descr>
    <interfaces>
      <opt1 uuid="a-1">
        <if>em1</if>
        <ipaddrv6>track6</ipaddrv6>
        <subnet scope="v4">24</subnet>
        <enable/>
      </opt1>
    </interfaces>
  </native>
</config>
"""


def _committed_xml(codec: str) -> list[tuple[str, str]]:
    """Every committed input of *codec* that is XML as given."""
    texts = []
    for path, text in tool.captures()[codec]:
        try:
            ElementTree.fromstring(text)
        except ElementTree.ParseError:
            continue
        texts.append((path, text))
    assert texts
    return texts


class TestAnXmlUnitWrittenAgain:
    """A copy of XML is XML.  Numbered as text, the last number of a line
    was in an attribute or a closing tag's name, and the copy left a tag
    without the other: the parser refused the text before it read a
    record."""

    LINES, _SPANS = tool.units(XML)

    def _copies(self, first: int, end: int, variant: str, count: int = 2) -> list[str]:
        text = tool.written_again(self.LINES, (first, end), count, variant)
        ElementTree.fromstring(text)
        lines = text.split("\n")
        return lines[first:first + (len(lines) - len(self.LINES)) + (end - first)]

    def test_a_block_takes_a_new_name_in_both_its_tags(self) -> None:
        """The opening tag's attribute is left as it is: ``native``
        becomes ``native1``, not ``urn:example:native1``."""
        copies = self._copies(1, 13, "B")
        assert [line.strip() for line in copies if "native" in line] == [
            '<native1 xmlns="urn:example:native">', "</native1>",
            '<native2 xmlns="urn:example:native">', "</native2>",
        ]

    def test_a_name_that_holds_a_number_takes_the_counter_in_both_its_tags(self) -> None:
        """``opt1`` becomes ``opt2`` in its opening and closing tags, and
        the attribute's number is left as it is."""
        copies = self._copies(5, 11, "B", 3)
        assert [line.strip() for line in copies if "opt" in line] == [
            '<opt1 uuid="a-1">', "</opt1>", '<opt2 uuid="a-1">', "</opt2>", '<opt3 uuid="a-1">', "</opt3>",
        ]

    def test_an_element_on_one_line_keeps_its_name_and_has_its_text_numbered(self) -> None:
        assert [line.strip() for line in self._copies(7, 8, "B")] == [
            "<ipaddrv6>track1</ipaddrv6>", "<ipaddrv6>track2</ipaddrv6>",
        ]
        assert [line.strip() for line in self._copies(3, 4, "B")] == [
            '<descr lang="en">uplink1</descr>', '<descr lang="en">uplink2</descr>',
        ]

    def test_under_a_block_c_numbers_only_the_text_of_an_element_on_one_line(self) -> None:
        """Under ``interfaces``, the ``opt1`` tags hold a number and are
        left as they are; the elements on one line under it have their
        text numbered."""
        copies = self._copies(4, 12, "C", 1)
        assert [line.strip() for line in copies] == [
            "<interfaces1>", '<opt1 uuid="a-1">', "<if>em2</if>", "<ipaddrv6>track2</ipaddrv6>",
            '<subnet scope="v4">2</subnet>', "<enable/>", "</opt1>", "</interfaces1>",
        ]

    def test_under_a_block_d_leaves_out_only_an_element_on_one_line(self) -> None:
        copies = self._copies(4, 12, "D", 1)
        assert [line.strip() for line in copies] == [
            "<interfaces1>", '<opt1 uuid="a-1">', "<enable/>", "</opt1>", "</interfaces1>",
        ]

    def test_c_d_and_k_are_for_a_block_an_element_of_which_holds_a_number_in_its_text(self) -> None:
        """Under a block, a number in a nested tag's name or an attribute
        is not numbered: ``C`` and ``D`` would write ``B`` again, and
        ``K`` would write ``A``."""
        assert tool._variants(["<a>", "  <opt1>", "  </opt1>", "</a>"]) == ("A", "B")
        assert tool._variants(["<a>", '  <b uuid="1"/>', "</a>"]) == ("A", "B")
        assert tool._variants(["<a>", "  <b>x1</b>", "</a>"]) == ("A", "B", "C", "D", "K")
        # A block that is not XML is as it was.
        assert tool._variants(["vlan 10", "  name ten"]) == ("A", "B", "C")

    def test_k_keeps_the_name_and_numbers_the_text_under_it_without_a_cycle(self) -> None:
        """Entries of a list that share one name are told apart by what
        they hold, and no two may hold the same: ``C`` numbers in a
        cycle of 250, ``K`` does not."""
        unit = self.LINES[5:11]
        assert [line.strip() for line in tool._copy(unit, 300, "K")] == [
            '<opt1 uuid="a-1">', "<if>em300</if>", "<ipaddrv6>track300</ipaddrv6>",
            '<subnet scope="v4">300</subnet>', "<enable/>", "</opt1>",
        ]
        assert [line.strip() for line in tool._copy(unit, 300, "C")][1:4] == [
            "<if>em51</if>", "<ipaddrv6>track51</ipaddrv6>", '<subnet scope="v4">51</subnet>',
        ]
        copies = self._copies(5, 11, "K", 2)
        assert [line.strip() for line in copies if "opt" in line] == [
            '<opt1 uuid="a-1">', "</opt1>", '<opt1 uuid="a-1">', "</opt1>",
        ]

    def test_every_copy_of_this_text_is_xml(self) -> None:
        spans = self._SPANS
        # Three blocks and six elements on one line, the empty one
        # among them; not the document's element, and no tag alone.
        assert [self.LINES[first].strip().split(">")[0] for first, _end in spans] == [
            '<native xmlns="urn:example:native"', "<hostname", '<descr lang="en"', "<interfaces",
            '<opt1 uuid="a-1"', "<if", "<ipaddrv6", '<subnet scope="v4"', "<enable/",
        ]
        for span in spans:
            for variant in tool._variants(self.LINES[span[0]:span[1]]):
                ElementTree.fromstring(tool.written_again(self.LINES, span, 3, variant))

    @pytest.mark.parametrize("codec", ["opnsense", "cisco_iosxe"])
    def test_every_copy_of_the_committed_xml_is_xml(self, codec: str) -> None:
        """Every copy of every unit of every committed input of the two
        XML codecs that is XML as given.  Numbered as text, at three
        copies, 408 of the 676 copies of an element on one line of the
        OPNsense inputs, and 85 of the 804 copies of a block, were not
        XML."""
        refused: list[tuple[str, int, str]] = []
        for path, text in _committed_xml(codec):
            lines, spans = tool.units(text)
            for span in spans:
                for variant in tool._variants(lines[span[0]:span[1]]):
                    try:
                        ElementTree.fromstring(tool.written_again(lines, span, 3, variant))
                    except ElementTree.ParseError:
                        refused.append((Path(path).name, span[0] + 1, variant))
        assert refused == []

    @pytest.mark.parametrize("codec", ["opnsense", "cisco_iosxe"])
    def test_every_unit_of_the_committed_xml_has_a_copy_the_parser_reads(self, codec: str) -> None:
        """A unit no copy of which the parser reads is searched by
        nothing: the search times a refusal.  Cut by indentation, every
        line was a unit, a tag alone on its line, the document's
        element and a line of a comment among them, and 432 of the
        1,754 units of the OPNsense inputs had no such copy, and 78 of
        the 299 of NETCONF."""
        parser = get_codec(codec)
        nothing: list[tuple[str, int]] = []
        units = 0
        for path, text in _committed_xml(codec):
            lines, spans = tool.units(text)
            units += len(spans)
            for span in spans:
                if not any(
                    _reads(parser, tool.written_again(lines, span, 3, variant))
                    for variant in tool._variants(lines[span[0]:span[1]])
                ):
                    nothing.append((Path(path).name, span[0] + 1))
        assert units
        assert nothing == []

    @pytest.mark.parametrize("codec", ["opnsense", "cisco_iosxe"])
    def test_the_units_of_the_committed_xml_are_what_a_parser_of_xml_says(self, codec: str) -> None:
        """Held to a reader of its own: the elements and the lines of
        text an XML parser reports, by where it says each tag is."""
        differ: list[tuple[str, list[tuple[int, int]], list[tuple[int, int]]]] = []
        for path, text in _committed_xml(codec):
            lines = text.split("\n")
            expected = _elements_and_text_lines(text)
            found = set(tool._xml_spans(lines))
            if found != expected:
                differ.append((Path(path).name, sorted(found - expected)[:5], sorted(expected - found)[:5]))
        assert differ == []


def _reads(parser: object, text: str) -> bool:
    """Whether *parser* reads *text* to a tree."""
    try:
        parser.parse(text)  # type: ignore[attr-defined]
    except Exception:  # every refusal, whatever its kind, is no tree
        return False
    return True


class _Tags(ContentHandler):
    """Where an XML parser says each tag and each piece of text is:
    ``(event, line, column)``, the line counted from 1."""

    def __init__(self) -> None:
        super().__init__()
        self.events: list[tuple[str, int, int]] = []

    def setDocumentLocator(self, locator) -> None:
        self._at = locator

    def _where(self, event: str) -> None:
        self.events.append((event, self._at.getLineNumber(), self._at.getColumnNumber()))

    def startElement(self, name, attrs) -> None:
        self._where("start")

    def endElement(self, name) -> None:
        self._where("end")

    def characters(self, content) -> None:
        if content.strip():
            self._where("text")


def _elements_and_text_lines(text: str) -> set[tuple[int, int]]:
    """The ``(first, end)`` lines of every element of *text* but the
    document's own whose opening tag has nothing but white space before
    it on its line and whose closing tag (or the empty element itself)
    nothing after it; and of every line that holds text and no tag, nor
    a ``<`` or a ``>`` of any markup.  Read from an XML parser's report
    of where each tag is, not from the tool's scan of the lines."""
    lines = text.split("\n")
    tags = _Tags()
    defused_sax.parseString(text.encode("utf-8"), tags)
    spans: set[tuple[int, int]] = set()
    opened: list[tuple[int, int]] = []
    with_a_tag = {line for event, line, _column in tags.events if event != "text"}
    previous = ("", 0, 0)
    for event, line, column in tags.events:
        here = lines[line - 1]
        if event == "start":
            opened.append((line, column))
        elif event == "end":
            first, at = opened.pop()
            if here[column:column + 2] == "</":
                ends = here.index(">", column) + 1
            else:
                # An empty element: the parser says it ends where its
                # tag does.
                assert previous[0] == "start"
                ends = column
            if opened and not lines[first - 1][:at].strip() and not here[ends:].strip():
                spans.add((first - 1, line))
        elif line not in with_a_tag and "<" not in here and ">" not in here:
            spans.add((line - 1, line))
        previous = (event, line, column)
    return spans


class TestXmlIsCutIntoItsElements:
    """A text of XML is cut by its tags, not its indentation.  Cut by
    indentation, every line was a unit -- a tag alone on its line, the
    document's own element, a line of a comment -- and no copy of those
    was a text the parser read."""

    @staticmethod
    def _units(text: str) -> list[str]:
        lines, spans = tool.units(text)
        return ["|".join(line.strip() for line in lines[first:end]) for first, end in spans]

    def test_an_element_whose_children_are_not_indented_is_one_unit(self) -> None:
        assert self._units("<r>\n<a>\n<b>1</b>\n<c/>\n</a>\n</r>\n") == [
            "<a>|<b>1</b>|<c/>|</a>", "<b>1</b>", "<c/>",
        ]

    def test_no_comment_and_no_tag_in_one_is_a_unit(self) -> None:
        """Nor a tag in a CDATA section, whose element is one."""
        text = (
            "<r>\n  <!-- a comment\n  <x>1</x> -->\n  <d><![CDATA[<y>]]></d>\n"
            "  <e>2</e> <!-- after -->\n  <f>3</f>\n</r>\n"
        )
        assert self._units(text) == ["<d><![CDATA[<y>]]></d>", "<f>3</f>"]
        lines, spans = tool.units(text)
        for span in spans:
            ElementTree.fromstring(tool.written_again(lines, span, 3, "B"))

    def test_a_text_over_lines_is_one_element_and_each_of_its_lines_a_unit(self) -> None:
        text = "<r>\n  <descr>first\nsecond 7\n</descr>\n</r>\n"
        assert self._units(text) == ["<descr>first|second 7|</descr>", "second 7"]
        lines, spans = tool.units(text)
        assert tool.written_again(lines, spans[0], 2, "B").split("\n")[1:7] == [
            "  <descr1>first", "second 7", "</descr1>", "  <descr2>first", "second 7", "</descr2>",
        ]
        for span in spans:
            for variant in tool._variants(lines[span[0]:span[1]]):
                ElementTree.fromstring(tool.written_again(lines, span, 3, variant))

    def test_an_element_that_shares_its_line_is_no_unit(self) -> None:
        """Written again, its line would carry the other element with it,
        or leave it behind with a tag of its own."""
        assert self._units("<r>\n  <a>1</a><b>2</b>\n  <c>3</c> <d/>\n  x <e/>\n</r>\n") == []

    def test_an_element_on_one_line_that_holds_another_is_renamed_in_both_its_tags(self) -> None:
        text = "<r>\n  <x><y>1</y></x>\n</r>\n"
        lines, spans = tool.units(text)
        assert spans == [(1, 2)]
        assert tool._variants(lines[1:2]) == ("A", "B")
        assert tool.written_again(lines, (1, 2), 2, "B").split("\n")[1:3] == [
            "  <x1><y>1</y></x1>", "  <x2><y>1</y></x2>",
        ]

    def test_the_documents_element_is_no_unit(self) -> None:
        assert self._units('<?xml version="1.0"?>\n<r>\n  <a>1</a>\n</r>\n') == ["<a>1</a>"]
        assert self._units("<r><a>1</a></r>\n") == []

    def test_the_reader_of_its_own_says_the_same_on_these_texts(self) -> None:
        """The parser's report agrees with the shapes above, so a
        difference on the committed inputs is the tool's."""
        for text in (
            "<r>\n<a>\n<b>1</b>\n<c/>\n</a>\n</r>\n",
            "<r>\n  <descr>first\nsecond 7\n</descr>\n</r>\n",
            "<r>\n  <a>1</a><b>2</b>\n  <c>3</c> <d/>\n  x <e/>\n</r>\n",
            "<r>\n  <x><y>1</y></x>\n</r>\n",
            XML,
        ):
            assert _elements_and_text_lines(text) == set(tool._xml_spans(text.split("\n")))


class TestTheSearchFindsAnXmlRecord:
    """A reader that parses the text as XML, as both XML codecs do, and
    looks, for each interface, through the names of those before it.
    Its records are an element with an attribute: copied as text, every
    copy was refused, and the search found nothing."""

    FLOOR = 0.005
    UNIT = 2e-6
    TEXT = (
        '<opnsense>\n  <interfaces>\n    <opt1 uuid="a-1">\n      <if>em1</if>\n    </opt1>\n'
        "  </interfaces>\n</opnsense>\n"
    )

    @staticmethod
    def _looks_through_the_interfaces_by_name(text: str) -> int:
        """A unit for each line, and for each interface one for each
        name it is compared with: up to its own where it is in the list,
        every one where it is not.  A text that is not XML is read to
        no record."""
        lines = text.split("\n")
        try:
            root = ElementTree.fromstring(text)
        except ElementTree.ParseError:
            return len(lines)
        interfaces = root.find("interfaces")
        made: dict[str, int] = {}
        work = len(lines)
        for child in [] if interfaces is None else list(interfaces):
            work += 1 + (made[child.tag] + 1 if child.tag in made else len(made))
            made.setdefault(child.tag, len(made))
        return work

    def test_each_copy_of_the_record_with_a_counter_is_reported(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """``A`` writes one name again, which finds itself first: quick.
        ``B``, ``C`` and ``D`` each give the copy a name of its own."""
        monkeypatch.setattr(tool, "_seconds", lambda read, text: read(text) * self.UNIT)
        found = list(
            tool.search(self._looks_through_the_interfaces_by_name, [("x", self.TEXT)], small=400, floor=self.FLOOR),
        )
        assert {(f.variant, f.first_line, f.lines) for f in found} == {("B", 3, 3), ("C", 3, 3), ("D", 3, 3)}

    VLANS = "<opnsense>\n  <vlans>\n    <vlan>\n      <tag>7</tag>\n    </vlan>\n  </vlans>\n</opnsense>\n"

    @staticmethod
    def _looks_through_the_tags_of_the_vlans(text: str) -> int:
        """A unit for each line, and for each ``vlan`` one for each tag it
        is compared with: up to its own where it is in the list, every
        one where it is not.  An element of another name is no VLAN."""
        lines = text.split("\n")
        try:
            root = ElementTree.fromstring(text)
        except ElementTree.ParseError:
            return len(lines)
        vlans = root.find("vlans")
        seen: dict[str, int] = {}
        work = len(lines)
        for vlan in [] if vlans is None else vlans.findall("vlan"):
            tag = vlan.findtext("tag", "")
            work += 1 + (seen[tag] + 1 if tag in seen else len(seen))
            seen.setdefault(tag, len(seen))
        return work

    def test_entries_that_share_a_name_are_found_by_k_alone(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A renamed copy is no ``vlan``, and ``A`` writes one tag again,
        which finds itself first: only ``K`` makes VLANs of one name with
        tags of their own."""
        monkeypatch.setattr(tool, "_seconds", lambda read, text: read(text) * self.UNIT)
        found = list(
            tool.search(self._looks_through_the_tags_of_the_vlans, [("x", self.VLANS)], small=400, floor=self.FLOOR),
        )
        assert {(f.variant, f.first_line, f.lines) for f in found} == {("K", 3, 3)}


def _routes(count: int) -> str:
    return "\n".join(f"route {n}" for n in range(count)) + "\n"


class TestTheSearchFindsWhatItIsFor:
    """On readers made for it, at sizes that take a moment and not
    minutes.  The text is one line; the search writes it again.

    The floor is set low for them: a reader that really looks through
    its list is quick at these sizes, and quicker on a faster machine.
    """

    TEXTS = [("sample", "route 0\n")]
    FLOOR = 0.005

    @staticmethod
    def _reads_its_list_for_every_line(text: str) -> None:
        made: list[str] = []
        for line in text.split("\n"):
            if not any(earlier == line for earlier in made):
                made.append(line)

    @staticmethod
    def _finds_by_key(text: str) -> None:
        made: dict[str, str] = {}
        for line in text.split("\n"):
            made.setdefault(line, line)

    @staticmethod
    def _work_of_reading_its_list(text: str) -> int:
        """The work of :meth:`_reads_its_list_for_every_line`, counted:
        a unit for each line, and one for each line of the list it is
        compared with -- up to the one it is where it is in the list,
        every one where it is not."""
        made: dict[str, int] = {}
        work = 0
        for line in text.split("\n"):
            work += 1 + (made[line] + 1 if line in made else len(made))
            made.setdefault(line, len(made))
        return work

    #: The work of the list reader on ``route 0`` written with a counter
    #: *n* times: the k-th line is compared with the k - 1 before it, and
    #: the empty line after them with all *n*.
    @staticmethod
    def _work_with_a_counter(n: int) -> int:
        return n * (n + 1) // 2 + n + 1

    def test_a_reader_that_looks_through_what_it_made_is_reported(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The reader's work is counted, not timed, as in the test after
        this one: on a shared machine one stalled reading of the
        smaller text hid the growth."""
        unit = 2e-6
        monkeypatch.setattr(tool, "_seconds", lambda read, text: read(text) * unit)
        found = list(tool.search(self._work_of_reading_its_list, self.TEXTS, small=400, floor=self.FLOOR))
        assert {(f.variant, f.first_line, f.lines) for f in found} == {("B", 1, 1)}
        (finding,) = found
        assert finding.seconds == pytest.approx(
            tuple(self._work_with_a_counter(n) * unit for n in (400, 1600, 6400)),
        )
        # Written identically, each line is found first in the list:
        # read above the floor, and left out because it grows as the
        # count does.
        lines, _spans = tool.units("route 0\n")
        low, high = (
            self._work_of_reading_its_list(tool.written_again(lines, (0, 1), n, "A")) * unit
            for n in (400, 1600)
        )
        assert high > self.FLOOR
        assert high == pytest.approx(4 * low, rel=0.01)

    def test_the_same_lines_written_identically_are_not(self) -> None:
        """Every line finds itself first in the list: variant A is
        quick for this reader, and only the counter makes it slow."""
        found = list(tool.search(self._reads_its_list_for_every_line, self.TEXTS, small=400, floor=self.FLOOR))
        assert "A" not in {finding.variant for finding in found}

    def test_a_reader_that_looks_through_the_records_that_lack_a_number_is_reported(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Records that each state a number are quick; records that
        state none are gathered in a list, and the list is asked once a
        record.  Only ``D`` writes such records: the VyOS VXLAN devices
        that state no VNI, which no capture has.

        The reader's work is counted, not timed: each line it reads,
        and each name the list is compared with, is a unit.  On a
        shared machine a reading of a few milliseconds took another
        process's turn often enough to hide the growth, and the tests
        above read the search's own clock."""
        unit = 2e-6

        def reads_the_list_of_records_with_no_number(text: str) -> int:
            lines = text.split("\n")
            if text.count("{") != text.count("}"):
                return len(lines)
            has_a_number: dict[str, bool] = {}
            record = ""
            for line in lines:
                if line.startswith("dev"):
                    record = line
                    has_a_number[record] = False
                elif record and any(c.isdigit() for c in line):
                    has_a_number[record] = True
            lacking = [name for name, has in has_a_number.items() if not has]
            # ``name not in lacking`` for each record: the names before
            # it where it is in the list, every name where it is not.
            place = {name: number for number, name in enumerate(lacking)}
            return len(lines) + sum(
                place[name] + 1 if name in place else len(lacking) for name in has_a_number
            )

        monkeypatch.setattr(tool, "_seconds", lambda read, text: read(text) * unit)
        text = "dev 0 {\n  vni 5\n  name x\n}\n"
        reader = reads_the_list_of_records_with_no_number
        found = list(tool.search(reader, [("sample", text)], small=400, floor=self.FLOOR))
        assert {(f.variant, f.first_line, f.lines) for f in found} == {("D", 1, 4)}
        # Each of the n records is asked after, the k-th with k names
        # before it, and each is three lines.
        (finding,) = found
        assert finding.seconds == pytest.approx(
            tuple((n * (n + 1) // 2 + 3 * n + 1) * unit for n in (400, 1600, 6400)),
        )
        # The records that state a number are read above the floor too,
        # and are left out because they grow as the count does.
        lines, _spans = tool.units(text)
        low, high = (
            reader(tool.written_again(lines, (0, 4), n, "B")) * unit
            for n in (400, 1600)
        )
        assert high > self.FLOOR
        assert high == pytest.approx(4 * low, rel=0.01)

    def test_a_reader_that_finds_by_key_is_not(self) -> None:
        assert list(tool.search(self._finds_by_key, self.TEXTS, small=400, floor=self.FLOOR)) == []

    def test_a_step_that_does_not_go_on_is_not_reported(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Work that is the square of the count up to a limit and then
        no more -- a list that stops growing, a range that is clamped --
        is steep once and then level.  It is not what this looks for.

        The reader's work is counted, not timed.  Its first step, from
        the shorter text to the longer, is steep and is read twice; only
        the third reading, read once, leaves it out: on the machine's
        clock one stall of that reading could fail the test."""
        unit = 2e-6
        readings: list[float] = []

        def counted(read: object, text: str) -> float:
            readings.append(read(text) * unit)  # type: ignore[operator]
            return readings[-1]

        monkeypatch.setattr(tool, "_seconds", counted)

        def square_of_the_first_lines(text: str) -> int:
            return self._work_of_reading_its_list("\n".join(text.split("\n")[:1600]))

        assert list(tool.search(square_of_the_first_lines, self.TEXTS, small=400, floor=self.FLOOR)) == []
        # Written identically (A), the line grows four times and is not
        # read again.  Written with a counter (B), it grows 15.9 times,
        # twice, and then not at all: the first 1600 lines are the whole
        # work of the two longer texts.
        first = self._work_with_a_counter(400)
        level = 1600 * 1601 // 2
        assert readings == pytest.approx(
            [u * unit for u in (801, 3199, first, level, first, level, level)],
        )

    def test_one_stalled_reading_is_not_a_finding(self) -> None:
        """The machine stalls.  A unit is read a second time before it
        is reported, and the quicker reading is the one judged.  Here
        the first reading of the larger text is made slow and no
        longer text is read after it (``longest=0``), so that the
        second reading is all that stands between a stall and a
        finding."""
        import time

        seen: set[int] = set()

        def stalls_once(text: str) -> None:
            if len(text) > 8_000 and len(text) not in seen:
                seen.add(len(text))
                time.sleep(0.25)

        assert list(tool.search(stalls_once, self.TEXTS, small=400, floor=0.02, longest=0.0)) == []
        seen.clear()

        def always_slow(text: str) -> None:
            if len(text) > 8_000:
                time.sleep(0.25)

        assert len(list(tool.search(always_slow, self.TEXTS, small=400, floor=0.02, longest=0.0))) == 2

    def test_a_reader_that_raises_is_timed_all_the_same(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A codec may refuse a text after working on it: the time it
        took is what is read.  The tool's ``_seconds`` -- which catches
        the refusal and reads the clock after it -- still runs, and its
        clock is a stand-in that reads the work counted into it, not
        time: on the machine's clock one stalled reading of the smaller
        text hid the growth."""
        unit = 2e-6
        clock = _CountedClock(unit)
        monkeypatch.setattr(tool, "time", clock)

        def refuses(text: str) -> None:
            clock.work += self._work_of_reading_its_list(text)
            raise ValueError("no")

        found = list(tool.search(refuses, self.TEXTS, small=400, floor=self.FLOOR))
        assert {(f.variant, f.first_line, f.lines) for f in found} == {("B", 1, 1)}
        (finding,) = found
        assert finding.seconds == pytest.approx(
            tuple(self._work_with_a_counter(n) * unit for n in (400, 1600, 6400)),
        )


#: An SNMPv3 view, a group that reads it, and a user of the group.
SNMPV3 = """hostname r1
!
snmp-server view V iso included
snmp-server group G v3 priv read V
snmp-server user u1 G v3 auth sha fakeAuthWord1
! a comment
"""


class TestTheKindsOfACapture:
    def test_a_path_of_its_first_words_with_their_numbers_taken_out(self) -> None:
        _lines, tree = tool.kinds(SNMPV3)
        assert tree[("snmp-server",)] == {"view": (2, 3), "group": (3, 4), "user": (4, 5)}
        assert tree[("snmp-server", "user", "u0")] == {"G": (4, 5)}
        # A comment, and the line that closes a stanza, are no kind.
        assert {path[0] for path in tree} == {"hostname", "snmp-server"}

    def test_a_kind_that_opens_a_block_is_the_block(self) -> None:
        _lines, tree = tool.kinds(SAMPLE)
        assert tree[("interface",)] == {"Ethernet0": (2, 6)}

    def test_a_set_form_is_paths_that_begin_with_set(self) -> None:
        _lines, tree = tool.kinds(
            "set system host-name j1\n"
            "set snmp v3 usm local-engine user u1 authentication-sha authentication-key fakekey1\n"
            "set snmp v3 vacm security-to-group security-model usm security-name u1 group G\n"
            "# a comment\n"
        )
        assert tree[("set", "snmp", "v0")] == {"usm": (1, 2), "vacm": (2, 3)}
        assert tree[("set",)] == {"system": (0, 1), "snmp": (1, 2)}
        assert {path[0] for path in tree} == {"set"}

    def test_a_routeros_section_begins_the_path_of_each_line_after_it(self) -> None:
        _lines, tree = tool.kinds(
            "/ip pool\nadd name=pool1 ranges=10.0.0.2-10.0.0.9\n"
            "/ip dhcp-server network\nadd address=10.0.0.0/24 gateway=10.0.0.1\n"
        )
        assert tree[("ip",)] == {"pool": (1, 2), "dhcp-server": (3, 4)}

    def test_two_kinds_whose_paths_agree_and_then_part_are_a_pair(self) -> None:
        _lines, pairs, unpaired = tool.pairs_of_kinds(SNMPV3)
        assert pairs == [
            (("snmp-server", "view", "group"), (2, 3), (3, 4)),
            (("snmp-server", "view", "user"), (2, 3), (4, 5)),
            (("snmp-server", "group", "user"), (3, 4), (4, 5)),
        ]
        assert unpaired == []

    def test_past_the_most_kinds_after_one_path_they_are_counted_not_paired(self) -> None:
        text = "".join(f"logging level facility{letter} 5\n" for letter in "abcdefghijklmno")
        _lines, pairs, unpaired = tool.pairs_of_kinds(text)
        assert len(pairs) == tool._MOST_BRANCHES * (tool._MOST_BRANCHES - 1) // 2
        assert unpaired == [("logging", "level", f"facility{letter}") for letter in "mno"]

    def test_the_kinds_the_snmpv3_cost_was_measured_on_are_a_pair(self) -> None:
        """The committed input the SNMPv3 users' cost was measured on
        (see ``test_untrusted_text_cost.py``) is reached: its view and its
        users are a pair."""
        text = (_PATH.parents[1] / "tests" / "fixtures" / "synthetic" / "cisco_iosxe_cli" / "kitchen_sink.txt")
        _lines, pairs, _unpaired = tool.pairs_of_kinds(text.read_text(encoding="utf-8"))
        assert ("snmp-server", "view", "user") in {key for key, _first, _second in pairs}

    def test_a_config_written_all_in_braces_gives_no_pair(self) -> None:
        """Its kinds are inside blocks, which the top-level pairs do not
        reach: the pairs inside a block do, when asked for (below)."""
        text = "interfaces {\n    ethernet eth0 {\n        description one\n    }\n}\nservice {\n    ssh {\n    }\n}\n"
        assert tool.pairs_of_kinds(text)[1] == []

    def test_two_kinds_written_together(self) -> None:
        lines, _tree = tool.kinds(SNMPV3)
        text = tool.written_together(lines, (2, 3), (4, 5), 3, "AB")
        assert text.count("snmp-server view V iso included\n") == 3
        assert [f"fakeAuthWord{n}\n" in text for n in (1, 2, 3)] == [True, True, True]
        assert text.count("snmp-server group G") == 1 and text.startswith("hostname r1\n!\n")


#: Two kinds that share no first word, inside one block.
BGP = """hostname r1
!
router bgp 65000
   neighbor 10.0.0.1 remote-as 65001
   vrf A
      rd 1:1
   vlan 10
      rd 1:10
!
"""


class TestTheKindsInsideABlock:
    def test_kinds_one_step_in_need_not_share_a_first_word(self) -> None:
        _lines, pairs, unpaired = tool.pairs_in_blocks(BGP)
        assert pairs == [
            (("router", "bgp", "0", "|", "neighbor", "vrf"), (3, 4), (4, 6)),
            (("router", "bgp", "0", "|", "neighbor", "vlan"), (3, 4), (6, 8)),
            (("router", "bgp", "0", "|", "vrf", "vlan"), (4, 6), (6, 8)),
        ]
        assert unpaired == []

    def test_a_config_written_all_in_braces_gives_pairs_inside_its_blocks(self) -> None:
        text = "interfaces {\n    ethernet eth0 {\n        description one\n        address 10.0.0.1/24\n    }\n}\n"
        _lines, pairs, _unpaired = tool.pairs_in_blocks(text)
        assert pairs == [(("ethernet", "eth0", "{", "|", "description", "address"), (2, 3), (3, 4))]

    def test_an_xml_element_is_its_name(self) -> None:
        text = (
            "<opnsense>\n  <interfaces>\n    <lan>\n      <if>em0</if>\n    </lan>\n"
            "    <wan>\n      <if>em1</if>\n    </wan>\n  </interfaces>\n</opnsense>\n"
        )
        _lines, pairs, _unpaired = tool.pairs_in_blocks(text)
        assert pairs == [(("interfaces", "|", "lan", "wan"), (2, 5), (5, 8))]

    def test_a_word_that_closes_a_block_is_no_kind(self) -> None:
        text = 'vlan 10\n   name "ten"\n   untagged 1-4\n   exit\n'
        _lines, pairs, _unpaired = tool.pairs_in_blocks(text)
        assert [key for key, _first, _second in pairs] == [("vlan", "0", "|", "name", "untagged")]

    def test_a_pair_is_given_once_by_the_first_block_of_its_shape(self) -> None:
        _lines, pairs, _unpaired = tool.pairs_in_blocks(SAMPLE)
        assert pairs == [
            (("interface", "Ethernet0", "|", "description", "switchport"), (3, 4), (4, 5)),
        ]

    def test_past_the_most_kinds_inside_a_block_they_are_counted_not_paired(self) -> None:
        text = "edit 1\n" + "".join(f"    set option{letter} 5\n" for letter in "abcdefghij") + "next\n"
        _lines, pairs, unpaired = tool.pairs_in_blocks(text)
        assert len(pairs) == tool._MOST_IN_BLOCK * (tool._MOST_IN_BLOCK - 1) // 2
        assert unpaired == [("edit", "0", "|", "set", f"option{letter}") for letter in "ij"]

    def test_the_units_of_a_capture_are_as_they_were(self) -> None:
        """The end of a unit is a function of its own now; the units
        the search grows one at a time are those it grew before."""
        lines, spans = tool.units(BGP)
        assert spans == [(0, 1), (1, 2), (2, 3), (2, 9), (3, 4), (4, 5), (4, 6), (5, 6), (6, 7), (6, 8)]
        assert lines[8] == "!"


class TestTheSearchFindsTwoKindsThatGrowTogether:
    """A handler that looks, for each line of one kind, through what the
    lines of another made: either kind written many times alone is
    quick, and the two together cost their product.

    The readers' work is counted, not timed: each line read is a unit,
    and so is each view a user looks at.  On a shared machine the clock
    read the pair at 1.82 times the growth the search asks for, and the
    readers that are quick below the floor, where nothing is judged.
    Counted, every reading here is above the floor, so what is left out
    is left out for growing as the count does.  (The SNMPv3 test below
    runs the parser and counts its work its own way.)"""

    TEXTS = [("sample", "hostname r1\nsnmp-server view V\nsnmp-server user u1 G\n")]
    FLOOR = 0.005
    #: The seconds one unit of work stands for, in the readings below.
    UNIT = 5e-6

    @pytest.fixture(autouse=True)
    def _work_is_the_clock(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(tool, "_seconds", lambda read, text: read(text) * self.UNIT)

    @staticmethod
    def _looks_through_the_views_for_every_user(text: str) -> int:
        """A unit a line, and for each user, one for each view made
        before it."""
        views: list[str] = []
        lines = text.split("\n")
        looked = 0
        for line in lines:
            if line.startswith("snmp-server view "):
                views.append(line)
            elif line.startswith("snmp-server user "):
                looked += len(views)
        return len(lines) + looked

    @staticmethod
    def _counts_the_views_once(text: str) -> int:
        """A unit a line: the views are counted as they come."""
        return len(text.split("\n"))

    @staticmethod
    def _looks_through_the_users_for_every_view(text: str) -> int:
        """The same the other way round: a unit a line, and for each
        view, one for each user made before it."""
        users = looked = 0
        lines = text.split("\n")
        for line in lines:
            if line.startswith("snmp-server user "):
                users += 1
            elif line.startswith("snmp-server view "):
                looked += users
        return len(lines) + looked

    def _reading(self, reader: object, count: int, variants: str) -> float:
        """*reader*'s reading of the view and the user written together
        *count* times, as *variants* says."""
        lines = self.TEXTS[0][1].split("\n")
        return reader(tool.written_together(lines, (1, 2), (2, 3), count, variants)) * self.UNIT  # type: ignore[operator]

    def test_either_kind_alone_is_not_reported(self) -> None:
        reader = self._looks_through_the_views_for_every_user
        assert list(tool.search(reader, self.TEXTS, small=200, floor=self.FLOOR)) == []
        # Many views and one user, or one view and many users: n + 3
        # lines and n looks, above the floor and growing as the count does.
        lines = self.TEXTS[0][1].split("\n")
        for span in ((1, 2), (2, 3)):
            low, high = (reader(tool.written_again(lines, span, n, "B")) * self.UNIT for n in (200, 800))
            assert (low, high) == pytest.approx(((2 * 200 + 3) * self.UNIT, (2 * 800 + 3) * self.UNIT))
            assert high > self.FLOOR

    def test_the_two_together_are(self) -> None:
        reader = self._looks_through_the_views_for_every_user
        found = list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR))
        assert {(f.variant, f.first_line, f.with_line) for f in found} == {
            ("B+B", 2, 3), ("A+B", 2, 3), ("B+A", 2, 3),
        }
        # Each of the n users looks at the n views, written the same
        # or each with a counter: n * n + 2n + 2 units.
        for finding in found:
            assert finding.seconds == pytest.approx(
                tuple((n * n + 2 * n + 2) * self.UNIT for n in (200, 800, 3200)),
            )
        assert "with line 3" in str(found[0])

    def test_a_reader_that_counts_once_is_not(self) -> None:
        tally: dict[str, int] = {}
        found = tool.search_pairs(self._counts_the_views_once, self.TEXTS, small=200, floor=self.FLOOR, tally=tally)
        assert list(found) == []
        assert tally == {"pairs": 1, "unpaired": 0}
        # Read above the floor, and growing as the count does.
        low, high = (self._reading(self._counts_the_views_once, n, "BB") for n in (200, 800))
        assert (low, high) == pytest.approx(((2 * 200 + 2) * self.UNIT, (2 * 800 + 2) * self.UNIT))
        assert high > self.FLOOR

    def test_a_reader_that_looks_the_other_way_is_found_in_turn(self) -> None:
        """Written in one run, the views first, no view is read after a
        user, so the reader looks through nothing and grows as the count
        does; written in turn, each view looks through the users before
        it."""
        reader = self._looks_through_the_users_for_every_view
        assert list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR)) == []
        tally: dict[str, int] = {}
        found = list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, tally=tally, order="turn"))
        assert {(f.variant, f.first_line, f.with_line) for f in found} == {("B+B in turn", 2, 3)}
        assert tally == {"pairs": 1, "unpaired": 0}
        # 2n + 2 lines, and view i looks through the i - 1 users before it.
        (finding,) = found
        assert finding.seconds == pytest.approx(
            tuple((n * (n - 1) // 2 + 2 * n + 2) * self.UNIT for n in (200, 800, 3200)),
        )

    def test_both_orders_find_a_reader_that_looks_back(self) -> None:
        reader = self._looks_through_the_views_for_every_user
        found = list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, order="both"))
        assert {f.variant for f in found} == {"B+B", "A+B", "B+A", "B+B in turn"}
        (turn,) = (f for f in found if f.variant == "B+B in turn")
        # User i looks through the i views before it.
        assert turn.seconds == pytest.approx(
            tuple((n * (n + 1) // 2 + 2 * n + 2) * self.UNIT for n in (200, 800, 3200)),
        )

    APART = (
        "/system identity\nset name=r1\n/ip pool\nadd name=p1 ranges=10.0.0.2-10.0.0.9\n"
        "add name=p2 ranges=10.0.1.2-10.0.1.9\n/ip dhcp-server network\nadd address=10.0.0.0/24 gateway=10.0.0.1\n"
        "/ip dns\nset servers=10.0.0.53\n"
    )

    def test_two_kinds_in_two_sections_are_each_written_in_their_own(self) -> None:
        """A pool and a DHCP network: each copy follows its own section
        line, so the RouterOS parser reads the text written in turn as
        the tree of the same lines written in one run -- and not the
        pools as DHCP networks, nor the second pool, which follows the
        copies, as one."""
        from netcanon.migration.codecs.registry import get_codec

        read: list[str] = []
        tally: dict[str, int] = {}
        found = tool.search_pairs(
            lambda text: read.append(text) or 0, [("ros", self.APART)], small=3, floor=self.FLOOR, tally=tally,
            order="turn",
        )
        assert list(found) == []
        assert tally == {"pairs": 3, "unpaired": 0}
        lines = self.APART.split("\n")
        pool, network = (3, 4), (6, 7)
        in_turn = tool.written_in_turn(lines, pool, network, 3, ("/ip pool", "/ip dhcp-server network"))
        assert in_turn in read
        codec = get_codec("mikrotik_routeros")
        in_one_run = tool.written_together(lines, pool, network, 3, "BB")
        assert codec.parse(in_turn).model_dump() == codec.parse(in_one_run).model_dump()
        assert codec.parse(in_turn).model_dump() != codec.parse(
            tool.written_in_turn(lines, pool, network, 3),
        ).model_dump()

    @pytest.mark.parametrize(
        "text",
        [
            "/ip pool\nadd name=p1 ranges=10.0.0.2-10.0.0.9\n/ip dhcp-server network add address=10.0.9.0/24\n"
            "add address=10.0.0.0/24 gateway=10.0.0.1\n",
            "ip foo\n/ip pool\nadd name=p1 ranges=10.0.0.2-10.0.0.9\n",
        ],
        ids=["a command on the section line", "the earlier in no section"],
    )
    def test_two_kinds_that_cannot_be_put_back_in_their_sections_are_not_written_in_turn(self, text: str) -> None:
        read: list[str] = []
        tally: dict[str, int] = {}
        found = tool.search_pairs(
            lambda text: read.append(text) or 0, [("ros", text)], small=200, floor=self.FLOOR, tally=tally,
            order="turn",
        )
        assert list(found) == []
        assert read == []
        assert tally == {"pairs": 1, "unpaired": 0, "not in turn": 1}

    def test_two_kinds_of_one_section_need_no_section_line(self) -> None:
        together = "/ip pool\nadd name=p1 ranges=10.0.0.2-10.0.0.9\nset 0 comment=x\n"
        read: list[str] = []
        tally: dict[str, int] = {}
        found = tool.search_pairs(
            lambda text: read.append(text) or 0, [("ros", together)], small=200, floor=self.FLOOR, tally=tally,
            order="turn",
        )
        assert list(found) == []
        assert tally == {"pairs": 1, "unpaired": 0}
        assert read[0] == tool.written_in_turn(together.split("\n"), (1, 2), (2, 3), 200)

    def test_the_snmpv3_users_handler_with_its_fix_taken_out(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The IOS-XE CLI parser once worked out, for each SNMPv3 user,
        whether its group restricts it by walking every line of the
        group's views again: the product of the users and the view's
        lines, found by measuring and pinned in
        ``test_untrusted_text_cost.py``.  With the walk put back, the
        search finds it -- the view's line written again beside users
        with a counter -- and with the parser as it is, nothing.  At a
        thousand of each, as the search grows a pair: on the clock, at
        fewer, the cost of reading each line hides the product.  The
        longest reading is not taken, to keep the test short.

        The parser runs, and its work is counted, not timed: each line
        of the text is a unit, and so is each entry of a view that is
        read to ask whether the view holds every object.  The view of
        the sample holds every object, so such a walk reads all of its
        entries.  On a shared machine the clock read this at 1.49 times
        the growth the search asks for, and asked three times."""
        from netcanon.migration.codecs import _helpers
        from netcanon.migration.codecs.registry import get_codec

        unit = 2e-5
        work = [0]
        walk = _helpers.V3Groups._every_object

        def walked(groups: _helpers.V3Groups, view: str) -> bool:
            work[0] += len(groups._views.get(view, ()))
            return walk(groups, view)

        def counted(read: object, text: str) -> float:
            work[0] = len(text.split("\n"))
            read(text)  # type: ignore[operator]
            return work[0] * unit

        monkeypatch.setattr(_helpers.V3Groups, "_every_object", walked)
        monkeypatch.setattr(tool, "_seconds", counted)
        read = get_codec("cisco_iosxe_cli").parse
        texts = [("snmpv3", SNMPV3)]
        lines, _tree = tool.kinds(SNMPV3)

        def view_and_users(count: int) -> str:
            return tool.written_together(lines, (2, 3), (4, 5), count, "AB")

        # As it is, the view is read once: n entries beside 2n + 5
        # lines, read above the floor and growing as the count does.
        assert tool._judged(read, view_and_users, 1000, 0.08, 6.5, 0.5) is None
        low, high = (counted(read, view_and_users(n)) for n in (1000, 4000))
        assert (low, high) == pytest.approx(((3 * 1000 + 5) * unit, (3 * 4000 + 5) * unit))
        assert high > 0.08

        class _AgainForEachUser:
            """The groups that restrict, worked out again for each user
            that is asked about."""

            def __init__(self, groups: _helpers.V3Groups) -> None:
                self.groups = groups

            def __contains__(self, group: object) -> bool:
                views = self.groups._named.get(group, set())
                return group in self.groups._other or not all(self.groups._every_object(v) for v in views)

        monkeypatch.setattr(_helpers.V3Groups, "_restricting", lambda self: _AgainForEachUser(self))
        found = list(tool.search_pairs(read, texts, small=1000, longest=0.5))
        by_pair = {(f.variant, f.first_line, f.with_line): f for f in found}
        assert ("A+B", 3, 5) in by_pair
        # Each of the n users reads the n entries of the view again.
        assert by_pair[("A+B", 3, 5)].seconds == pytest.approx(
            ((1000 * 1000 + 2 * 1000 + 5) * unit, (4000 * 4000 + 2 * 4000 + 5) * unit, None),
        )


class TestTheSearchFindsTwoKindsInsideABlock:
    """A handler that looks, for each VRF of a BGP block, through the
    neighbours that block has made: the two kinds share no first
    word, so no top-level pair has them, and either alone is quick.
    The neighbour comes first in the sample, so it is the neighbours
    that a VRF read after them looks through: a reader that looked
    the other way would find nothing made yet, written in place."""

    TEXTS = [("bgp", BGP)]
    FLOOR = 0.005
    #: The seconds one comparison stands for, in the readings below.
    UNIT = 1e-7

    @staticmethod
    def _looks_through_the_neighbors_for_every_vrf(text: str) -> int:
        """The comparisons such a handler makes, for each VRF, with every
        neighbour made before it: counted, not made."""
        neighbors = looked = 0
        for line in text.split("\n"):
            if line.startswith("   neighbor "):
                neighbors += 1
            elif line.startswith("   vrf "):
                looked += neighbors
        return looked

    @staticmethod
    def _looks_through_the_vrfs_for_every_neighbor(text: str) -> int:
        """The same the other way round: for each neighbour, every VRF
        made before it."""
        vrfs = looked = 0
        for line in text.split("\n"):
            if line.startswith("   vrf "):
                vrfs += 1
            elif line.startswith("   neighbor "):
                looked += vrfs
        return looked

    @pytest.fixture(autouse=True)
    def _work_is_the_clock(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Each reading the search takes is the comparisons the reader
        counted, times :attr:`UNIT`.

        Read by the clock, the smaller reading of the pair was about
        0.6 ms, the larger cleared the floor less than twice over, and
        the first search in a new process found nothing: on a shared
        runner a reading that short is whatever the other processes
        leave of it.  What is tested here is which texts the search
        writes inside a block and how it judges what it reads; the
        clock is read on real work by the classes above."""
        monkeypatch.setattr(tool, "_seconds", lambda read, text: read(text) * self.UNIT)

    def test_the_top_level_pairs_do_not_reach_it(self) -> None:
        reader = self._looks_through_the_neighbors_for_every_vrf
        tally: dict[str, int] = {}
        assert list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, tally=tally)) == []
        assert tally.get("pairs", 0) == 0

    def test_the_pairs_inside_a_block_do(self) -> None:
        reader = self._looks_through_the_neighbors_for_every_vrf
        tally: dict[str, int] = {}
        found = list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, tally=tally, inside=True))
        assert tally["pairs"] == 3
        assert {(f.variant, f.first_line, f.with_line) for f in found} == {("B+B", 4, 5)}
        # 200, 800 and 3200 of each kind, every VRF looking through
        # every neighbour.  The other two pairs grow one kind against a
        # single line of the other, which is linear, and are not
        # reported.
        (finding,) = found
        assert finding.seconds == pytest.approx(tuple(count * count * self.UNIT for count in (200, 800, 3200)))

    def test_a_reader_that_looks_the_other_way_is_not_reached(self) -> None:
        """Pinned, as the tool's "What this is not" says: by default each
        kind's copies are written in one run, the neighbours first, so
        no neighbour is read after a VRF of the pair.  A default that
        writes them in turn fails this until the pin is taken out."""
        reader = self._looks_through_the_vrfs_for_every_neighbor
        tally: dict[str, int] = {}
        assert list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, tally=tally, inside=True)) == []
        assert tally["pairs"] == 3

    def test_written_in_turn_it_is(self) -> None:
        reader = self._looks_through_the_vrfs_for_every_neighbor
        tally: dict[str, int] = {}
        found = list(
            tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, tally=tally, inside=True, order="turn"),
        )
        assert tally == {"pairs": 3, "unpaired": 0}
        assert {(f.variant, f.first_line, f.with_line) for f in found} == {("B+B in turn", 4, 5)}
        # Neighbour i looks through the i - 1 VRFs before it.  Written
        # in turn with a VLAN, no VRF is copied, and the one VRF there
        # is follows the neighbours.
        (finding,) = found
        assert finding.seconds == pytest.approx(tuple(n * (n - 1) // 2 * self.UNIT for n in (200, 800, 3200)))

    def test_both_orders_find_a_reader_that_looks_back(self) -> None:
        reader = self._looks_through_the_neighbors_for_every_vrf
        found = list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, inside=True, order="both"))
        assert {(f.variant, f.first_line, f.with_line) for f in found} == {("B+B", 4, 5), ("B+B in turn", 4, 5)}
        (turn,) = (f for f in found if f.variant == "B+B in turn")
        # VRF i looks through the i neighbours before it.
        assert turn.seconds == pytest.approx(tuple(n * (n + 1) // 2 * self.UNIT for n in (200, 800, 3200)))


#: Two top-level stanzas whose first words differ: no path is shared,
#: and neither is inside the other.
STANZAS = """hostname r1
!
interface Ethernet0
   description uplink
!
vlan 10
   name ten
!
"""


class TestTheStanzasApart:
    def test_two_stanzas_whose_first_words_differ_are_a_pair(self) -> None:
        _lines, pairs, unpaired = tool.pairs_apart(STANZAS)
        assert pairs == [(("apart", "interface", "vlan"), (2, 5), (5, 8))]
        assert unpaired == []

    def test_the_key_is_the_two_words_in_the_order_of_the_alphabet(self) -> None:
        """So that a text with the kinds the other way round is the same
        pair, grown once; its spans are still in the order of the text."""
        text = "vlan 10\n   name ten\n!\ninterface Ethernet0\n   description uplink\n!\n"
        _lines, pairs, _unpaired = tool.pairs_apart(text)
        assert pairs == [(("apart", "interface", "vlan"), (0, 3), (3, 6))]

    def test_a_line_is_no_stanza_and_one_first_word_is_one_kind(self) -> None:
        """A line with nothing under it (``hostname``, ``ip route``) is
        no stanza, and two ``interface`` stanzas are one kind: where
        their paths part is the top-level pairs' to grow."""
        assert tool.pairs_apart(SAMPLE)[1:] == ([], [])

    def test_a_block_inside_another_is_not_at_the_top(self) -> None:
        """The ``vrf`` and ``vlan`` blocks under ``router bgp`` are the
        pairs inside a block, not stanzas apart."""
        assert tool.pairs_apart(BGP)[1:] == ([], [])

    def test_a_config_written_all_in_braces_gives_its_top_level_blocks(self) -> None:
        text = "interfaces {\n    ethernet eth0 {\n        description one\n    }\n}\nservice {\n    ssh {\n    }\n}\n"
        _lines, pairs, _unpaired = tool.pairs_apart(text)
        assert pairs == [(("apart", "interfaces", "service"), (0, 5), (5, 9))]

    def test_a_block_too_long_to_be_a_stanza_is_none(self) -> None:
        text = (
            "router ospf 1\n" + "   network 10.0.0.0\n" * tool._LONGEST_BLOCK + "!\n"
            "interface Ethernet0\n   description one\n!\n"
        )
        assert tool.pairs_apart(text)[1:] == ([], [])

    def test_past_the_most_kinds_of_stanza_they_are_counted_not_paired(self) -> None:
        text = "".join(f"kind{letter} 1\n   set 1\n" for letter in "abcdefghijkl")
        _lines, pairs, unpaired = tool.pairs_apart(text)
        assert len(pairs) == tool._MOST_APART * (tool._MOST_APART - 1) // 2
        assert unpaired == [("apart", f"kind{letter}") for letter in "kl"]


class TestTheSearchFindsTwoStanzasApart:
    """A handler that looks, for each VLAN stanza, through the interface
    stanzas the config has made: the two share no path and neither is
    inside the other, so neither the top-level pairs nor the pairs
    inside a block have them, and either alone is quick."""

    TEXTS = [("stanzas", STANZAS)]
    FLOOR = 0.005
    #: The seconds one comparison stands for, in the readings below.
    UNIT = 1e-7

    @staticmethod
    def _looks_through_the_interfaces_for_every_vlan(text: str) -> int:
        """The comparisons such a handler makes, for each VLAN, with every
        interface made before it: counted, not made."""
        interfaces = looked = 0
        for line in text.split("\n"):
            if line.startswith("interface "):
                interfaces += 1
            elif line.startswith("vlan "):
                looked += interfaces
        return looked

    @staticmethod
    def _looks_through_the_vlans_for_every_interface(text: str) -> int:
        """The same the other way round: for each interface, every VLAN
        made before it."""
        vlans = looked = 0
        for line in text.split("\n"):
            if line.startswith("vlan "):
                vlans += 1
            elif line.startswith("interface "):
                looked += vlans
        return looked

    @staticmethod
    def _reads_each_line_once(text: str) -> int:
        """A hundred comparisons a line, and no more: work that grows as
        the text does."""
        return 100 * len(text.split("\n"))

    @pytest.fixture(autouse=True)
    def _work_is_the_clock(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Each reading the search takes is the comparisons the reader
        counted, times :attr:`UNIT`, as for the pairs inside a block:
        what is tested here is which texts the search writes and how it
        judges what it reads."""
        monkeypatch.setattr(tool, "_seconds", lambda read, text: read(text) * self.UNIT)

    def test_the_other_pairs_do_not_reach_it(self) -> None:
        reader = self._looks_through_the_interfaces_for_every_vlan
        for inside in (False, True):
            tally: dict[str, int] = {}
            found = list(
                tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, tally=tally, inside=inside),
            )
            assert (found, tally.get("pairs", 0)) == ([], 0)

    def test_the_stanzas_apart_do(self) -> None:
        reader = self._looks_through_the_interfaces_for_every_vlan
        tally: dict[str, int] = {}
        found = list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, tally=tally, apart=True))
        assert tally == {"pairs": 1, "unpaired": 0}
        assert {(f.variant, f.first_line, f.with_line) for f in found} == {("B+B", 3, 6)}
        # 200, 800 and 3200 of each kind, every VLAN looking through
        # every interface.
        (finding,) = found
        assert finding.seconds == pytest.approx(tuple(count * count * self.UNIT for count in (200, 800, 3200)))

    def test_work_that_grows_as_the_text_does_is_not_reported(self) -> None:
        """Its larger reading clears the floor; it grows four times, not
        sixteen."""
        tally: dict[str, int] = {}
        found = list(
            tool.search_pairs(
                self._reads_each_line_once, self.TEXTS, small=200, floor=self.FLOOR, tally=tally, apart=True,
            ),
        )
        assert (found, tally["pairs"]) == ([], 1)

    def test_a_reader_that_looks_the_other_way_is_reached_in_turn(self) -> None:
        """Written in one run, the interfaces first, no interface is read
        after a VLAN of the pair; written in turn, interface i looks
        through the i - 1 VLANs before it."""
        reader = self._looks_through_the_vlans_for_every_interface
        assert list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, apart=True)) == []
        tally: dict[str, int] = {}
        found = list(
            tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, tally=tally, apart=True, order="turn"),
        )
        assert tally == {"pairs": 1, "unpaired": 0}
        assert {(f.variant, f.first_line, f.with_line) for f in found} == {("B+B in turn", 3, 6)}
        (finding,) = found
        assert finding.seconds == pytest.approx(tuple(n * (n - 1) // 2 * self.UNIT for n in (200, 800, 3200)))

    def test_inside_a_block_and_apart_are_not_asked_together(self) -> None:
        reader = self._reads_each_line_once
        with pytest.raises(ValueError, match="one at a time"):
            list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, inside=True, apart=True))


def _section(header: str, record: list[str]) -> list[str]:
    """A section of a config in braces: *header*, one record, and more
    lines than a stanza has, so that no way but the records in two
    sections grows its record with another section's."""
    return [f"{header} {{", *(f"    {line}" for line in record), *["    traceoptions;"] * tool._LONGEST_BLOCK, "}"]


#: Two sections, each with one record: the interfaces and the VLANs of
#: a config in braces.
SECTIONS = "\n".join([
    *_section("interfaces", ["ge-0/0/0 {", "    description uplink;", "}"]),
    *_section("vlans", ["v10 {", "    vlan-id 10;", "}"]),
    "",
])
#: Where the record of each section is in :data:`SECTIONS`.
INTERFACE = (1, 4)
VLAN = (tool._LONGEST_BLOCK + 6, tool._LONGEST_BLOCK + 9)


class TestTheRecordsInTwoSections:
    def test_two_sections_are_a_pair_of_their_first_records(self) -> None:
        lines, pairs, unpaired = tool.pairs_across(SECTIONS)
        assert pairs == [(("across", "interfaces {", "vlans {"), INTERFACE, VLAN)]
        assert (lines[INTERFACE[0]].strip(), lines[VLAN[0]].strip()) == ("ge-0/0/0 {", "v10 {")
        assert unpaired == []

    def test_the_key_is_the_two_sections_in_the_order_of_the_alphabet(self) -> None:
        """So that a text with the sections the other way round is the
        same pair, grown once; its spans are still in the order of the
        text."""
        text = (
            "vlans {\n    v10 {\n        vlan-id 10;\n    }\n}\n"
            "interfaces {\n    ge-0/0/0 {\n        disable;\n    }\n}\n"
        )
        _lines, pairs, _unpaired = tool.pairs_across(text)
        assert pairs == [(("across", "interfaces {", "vlans {"), (1, 4), (6, 9))]

    def test_a_block_of_lines_alone_is_no_section(self) -> None:
        """An ``interface`` stanza holds lines, not records: what grows
        with it is the stanzas apart's, or the top-level pairs'."""
        assert tool.pairs_across(SAMPLE)[1:] == ([], [])

    def test_one_section_is_no_pair(self) -> None:
        """``router bgp`` holds two records, a ``vrf`` and a ``vlan``:
        those are the pairs inside a block."""
        assert tool.pairs_across(BGP)[1:] == ([], [])

    def test_a_record_inside_the_other_is_not_paired(self) -> None:
        """``ge-0/0/0`` is a record of ``interfaces`` and a section of
        its own, holding ``unit 0``: the two records overlap."""
        text = "interfaces {\n    ge-0/0/0 {\n        unit 0 {\n            family inet;\n        }\n    }\n}\n"
        _lines, pairs, unpaired = tool.pairs_across(text)
        assert (pairs, unpaired) == ([], [])

    def test_the_first_section_of_a_kind_is_the_kinds(self) -> None:
        """Two ``interfaces`` sections are one kind: the second gives
        no pair with the first, and the VLANs are paired with the
        first's record."""
        record = ["ge-0/0/0 {", "    disable;", "}"]
        text = "\n".join([
            *_section("interfaces", record),
            *_section("interfaces", record),
            *_section("vlans", ["v10 {", "    vlan-id 10;", "}"]),
            "",
        ])
        lines, pairs, unpaired = tool.pairs_across(text)
        vlan = lines.index("    v10 {")
        assert pairs == [(("across", "interfaces {", "vlans {"), INTERFACE, (vlan, vlan + 3))]
        assert unpaired == []

    def test_a_record_too_long_is_none(self) -> None:
        # A line longer than the longest stanza.
        long = ["ge-0/0/0 {", *["    disable;"] * (tool._LONGEST_BLOCK - 1), "}"]
        text = "\n".join([*_section("interfaces", long), *_section("vlans", ["v10 {", "    vlan-id 10;", "}"]), ""])
        assert tool.pairs_across(text)[1:] == ([], [])
        # The same record a line shorter, as long as the longest stanza,
        # is one.
        short = long[:1] + long[2:]
        assert len(short) == tool._LONGEST_BLOCK
        text = "\n".join([*_section("interfaces", short), *_section("vlans", ["v10 {", "    vlan-id 10;", "}"]), ""])
        assert len(tool.pairs_across(text)[1]) == 1

    def test_past_the_most_sections_those_that_hold_the_fewest_are_counted(self) -> None:
        """Section ``kind<letter>`` holds as many records as its place
        in the alphabet: the two that hold the fewest, ``kinda`` and
        ``kindb``, are the ones past the ten."""
        letters = "abcdefghijkl"
        text = "".join(
            f"kind{letter} {{\n" + "    record 1 {\n        set 1;\n    }\n" * (place + 1) + "}\n"
            for place, letter in enumerate(letters)
        )
        _lines, pairs, unpaired = tool.pairs_across(text)
        assert len(pairs) == tool._MOST_ACROSS * (tool._MOST_ACROSS - 1) // 2
        assert unpaired == [("across", "kindb {"), ("across", "kinda {")]
        assert {word for key, _first, _second in pairs for word in key[1:]} == {
            f"kind{letter} {{" for letter in letters[2:]
        }


class TestTheSearchFindsTwoRecordsInTwoSections:
    """A handler that looks, for each VLAN of a config in braces,
    through the interfaces the config has made: the two are records of
    two sections, each too long to be a stanza, so no other way of
    pairing grows them together, and either alone is quick."""

    TEXTS = [("sections", SECTIONS)]
    FLOOR = 0.005
    #: The seconds one comparison stands for, in the readings below.
    UNIT = 1e-7

    @staticmethod
    def _looks_through_the_interfaces_for_every_vlan(text: str) -> int:
        """The comparisons such a handler makes, for each VLAN, with
        every interface made before it: counted, not made."""
        section = ""
        interfaces = looked = 0
        for line in text.split("\n"):
            if line and not line[0].isspace():
                section = line.split()[0]
            elif line.startswith("    ") and not line.startswith("     ") and line.endswith("{"):
                if section == "interfaces":
                    interfaces += 1
                elif section == "vlans":
                    looked += interfaces
        return looked

    @staticmethod
    def _reads_each_line_once(text: str) -> int:
        """A hundred comparisons a line, and no more: work that grows as
        the text does."""
        return 100 * len(text.split("\n"))

    @pytest.fixture(autouse=True)
    def _work_is_the_clock(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Each reading the search takes is the comparisons the reader
        counted, times :attr:`UNIT`, as for the stanzas apart."""
        monkeypatch.setattr(tool, "_seconds", lambda read, text: read(text) * self.UNIT)

    def test_the_other_pairs_do_not_reach_it(self) -> None:
        reader = self._looks_through_the_interfaces_for_every_vlan
        for way in ({}, {"inside": True}, {"apart": True}):
            assert list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, **way)) == []

    def test_the_records_in_two_sections_do(self) -> None:
        reader = self._looks_through_the_interfaces_for_every_vlan
        tally: dict[str, int] = {}
        found = list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, tally=tally, across=True))
        assert tally == {"pairs": 1, "unpaired": 0}
        assert {(f.variant, f.first_line, f.with_line) for f in found} == {("B+B", INTERFACE[0] + 1, VLAN[0] + 1)}
        # 200, 800 and 3200 of each record, every VLAN looking through
        # every interface.
        (finding,) = found
        assert finding.seconds == pytest.approx(tuple(count * count * self.UNIT for count in (200, 800, 3200)))

    def test_work_that_grows_as_the_text_does_is_not_reported(self) -> None:
        tally: dict[str, int] = {}
        found = list(
            tool.search_pairs(
                self._reads_each_line_once, self.TEXTS, small=200, floor=self.FLOOR, tally=tally, across=True,
            ),
        )
        assert (found, tally["pairs"]) == ([], 1)

    def test_two_ways_of_pairing_are_not_asked_together(self) -> None:
        reader = self._reads_each_line_once
        for way in ({"inside": True}, {"apart": True}):
            with pytest.raises(ValueError, match="one at a time"):
                list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, across=True, **way))

    @staticmethod
    def _looks_through_the_vlans_for_every_interface(text: str) -> int:
        """The comparisons a handler makes that looks, for each
        interface, through every VLAN made before it."""
        section = ""
        vlans = looked = 0
        for line in text.split("\n"):
            if line and not line[0].isspace():
                section = line.split()[0]
            elif line.startswith("    ") and not line.startswith("     ") and line.endswith("{"):
                if section == "vlans":
                    vlans += 1
                elif section == "interfaces":
                    looked += vlans
        return looked

    def test_a_reader_that_looks_the_other_way_is_reached_in_turn(self) -> None:
        """Written in one run, the interfaces first, no interface is read
        after a VLAN of the pair; written in turn, each copy in its own
        section written again, interface i looks through the i - 1 VLANs
        before it."""
        reader = self._looks_through_the_vlans_for_every_interface
        assert list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, across=True)) == []
        tally: dict[str, int] = {}
        found = list(
            tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, tally=tally, across=True, order="turn"),
        )
        assert tally == {"pairs": 1, "unpaired": 0}
        assert {(f.variant, f.first_line, f.with_line) for f in found} == {
            ("B+B in turn", INTERFACE[0] + 1, VLAN[0] + 1),
        }
        (finding,) = found
        assert finding.seconds == pytest.approx(tuple(n * (n - 1) // 2 * self.UNIT for n in (200, 800, 3200)))

    def test_both_orders_reach_the_reader_that_looks_back(self) -> None:
        """Every VLAN looks through every interface made before it: in
        one run, all of them; in turn, the i of the pairs before it."""
        reader = self._looks_through_the_interfaces_for_every_vlan
        found = list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, across=True, order="both"))
        assert {f.variant: f.seconds for f in found} == {
            "B+B": pytest.approx(tuple(n * n * self.UNIT for n in (200, 800, 3200))),
            "B+B in turn": pytest.approx(tuple(n * (n + 1) // 2 * self.UNIT for n in (200, 800, 3200))),
        }


class TestTwoRecordsWrittenInTurn:
    """Each copy is written in its own section: the sections are left
    and entered again between the copies."""

    NESTED = [
        "config {",
        "    interfaces {",
        "        ge-0 {",
        "            mtu 1;",
        "        }",
        "    }",
        "    vlans {",
        "        v7 {",
        "            id 7;",
        "        }",
        "    }",
        "}",
        "",
    ]

    def test_each_copy_in_its_own_section_inside_the_one_they_share(self) -> None:
        """``config`` holds both sections and is not left; the lines
        between the two records follow the run, and the text after the
        later record is as it was."""
        text = tool.written_across_in_turn(self.NESTED, (2, 5), (7, 10), 2)
        assert text.split("\n") == [
            "config {",
            "    interfaces {",
            "        ge-1 {", "            mtu 1;", "        }",
            "    }", "    vlans {",
            "        v1 {", "            id 7;", "        }",
            "    }", "    interfaces {",
            "        ge-2 {", "            mtu 1;", "        }",
            "    }", "    vlans {",
            "        v2 {", "            id 7;", "        }",
            "    }", "    interfaces {",
            "    }", "    vlans {",
            "    }",
            "}",
            "",
        ]

    def test_the_sections_are_left_innermost_first_and_entered_outermost_first(self) -> None:
        lines = [
            "a {", "    b {", "        r1 {", "            x;", "        }", "    }", "}",
            "c {", "    d {", "        r2 {", "            y;", "        }", "    }", "}",
        ]
        assert tool._leave_and_enter(lines, (2, 5), (9, 12)) == (
            ["    }", "}", "c {", "    d {"],
            ["    }", "}", "a {", "    b {"],
        )

    def test_a_section_with_no_closing_line_is_left_by_writing_the_other(self) -> None:
        """A block that ends where the indentation does has no line that
        closes it: the other section's first line is what leaves it."""
        lines = ["sec1", "    rec 1", "        x 1", "sec2", "    rec 2", "        y 2", ""]
        assert tool._leave_and_enter(lines, (1, 3), (4, 6)) == (["sec2"], ["sec1"])
        assert tool.written_across_in_turn(lines, (1, 3), (4, 6), 2).split("\n") == [
            "sec1",
            "    rec 1", "        x 1", "sec2", "    rec 1", "        y 2", "sec1",
            "    rec 2", "        x 1", "sec2", "    rec 2", "        y 2", "sec1",
            "sec2",
            "",
        ]

    def test_a_copy_of_xml_is_written_in_its_own_element(self) -> None:
        lines = [
            "<c>", "  <interfaces>", "    <lan>", "      <if>em0</if>", "    </lan>", "  </interfaces>",
            "  <vlans>", "    <vlan>", "      <tag>7</tag>", "    </vlan>", "  </vlans>", "</c>",
        ]
        text = tool.written_across_in_turn(lines, (2, 5), (7, 10), 2)
        assert text.split("\n")[2:18] == [
            "    <lan1>", "      <if>em0</if>", "    </lan1>", "  </interfaces>", "  <vlans>",
            "    <vlan1>", "      <tag>7</tag>", "    </vlan1>", "  </vlans>", "  <interfaces>",
            "    <lan2>", "      <if>em0</if>", "    </lan2>", "  </interfaces>", "  <vlans>",
            "    <vlan2>",
        ]
        ElementTree.fromstring(text)


#: A stanza and a line of another first word: the interface, and the
#: route that names it.
ROUTED = """interface Ethernet0
   description uplink
!
ip route 10.0.0.0/8 Ethernet0
"""


class TestALineBesideAKindOfAnotherFirstWord:
    def test_a_line_and_a_stanza_of_another_first_word_are_a_pair(self) -> None:
        _lines, pairs, unpaired = tool.pairs_with_a_line(ROUTED)
        assert pairs == [(("with a line", "interface", "ip route"), (0, 3), (3, 4))]
        assert unpaired == []

    def test_the_key_is_the_two_kinds_in_the_order_of_the_alphabet(self) -> None:
        """So that a text with the kinds the other way round is the same
        pair, grown once; its spans are still in the order of the text."""
        text = "ip route 10.0.0.0/8 Ethernet0\ninterface Ethernet0\n   description uplink\n!\n"
        _lines, pairs, _unpaired = tool.pairs_with_a_line(text)
        assert pairs == [(("with a line", "interface", "ip route"), (0, 1), (1, 4))]

    def test_two_stanzas_are_the_stanzas_aparts(self) -> None:
        """``interface`` and ``vlan`` are two stanzas: only the line,
        ``hostname``, is paired here, with each."""
        _lines, pairs, unpaired = tool.pairs_with_a_line(STANZAS)
        assert [key for key, _first, _second in pairs] == [
            ("with a line", "hostname", "interface"),
            ("with a line", "hostname", "vlan"),
        ]
        assert unpaired == []

    def test_one_first_word_is_the_top_level_pairs(self) -> None:
        """Two kinds of ``ip``, a line and a line or a line and a
        stanza, are paired where their paths part."""
        text = (
            "ip route 10.0.0.0/8 192.0.2.1\nip name-server 192.0.2.53\n"
            "ip dhcp pool LAN\n   network 10.0.0.0/24\n!\n"
        )
        assert tool.pairs_with_a_line(text)[1:] == ([], [])

    def test_a_line_that_closes_the_block_above_is_that_blocks(self) -> None:
        """IOS XR ``end-policy`` ends the ``route-policy`` it closes: it
        is no kind of its own, which would overlap the block."""
        text = "route-policy PASS\n  pass\nend-policy\nhostname r1\n"
        _lines, pairs, unpaired = tool.pairs_with_a_line(text)
        assert pairs == [(("with a line", "hostname", "route-policy PASS"), (0, 3), (3, 4))]
        assert unpaired == []

    def test_a_routeros_line_continued_is_one_line_and_its_section_begins_its_kind(self) -> None:
        """Each line is written on two, with a backslash: they are lines,
        not two stanzas, and their kinds part at the section's first
        word."""
        text = (
            "/interface vlan\nadd interface=bridge name=vlan10 \\\n    vlan-id=10\n"
            "/ip address\nadd address=192.0.2.1/24 \\\n    interface=vlan10\n"
        )
        _lines, pairs, unpaired = tool.pairs_with_a_line(text)
        assert pairs == [(("with a line", "interface vlan add", "ip address add"), (1, 3), (4, 6))]
        assert unpaired == []

    def test_a_kind_ends_at_a_word_that_holds_a_quote_or_a_bracket(self) -> None:
        """``hostname "core"`` is a ``hostname`` and ``set [ find ... ]``
        a ``set``, whatever they name."""
        text = 'hostname "core"\n/interface ethernet\nset [ find default-name=ether1 ] name=wan\n'
        _lines, pairs, _unpaired = tool.pairs_with_a_line(text)
        assert [key for key, _first, _second in pairs] == [("with a line", "hostname", "interface ethernet set")]

    def test_a_block_too_long_is_none_and_its_last_line_is_its_own(self) -> None:
        """A ``route-policy`` a line longer than a stanza is no kind, and
        the ``end-policy`` that closes it is none either; a line
        shorter, it is one."""
        def text(passes: int) -> str:
            return "route-policy LONG\n" + "  pass\n" * passes + "end-policy\nhostname r1\n"

        assert tool.pairs_with_a_line(text(tool._LONGEST_BLOCK - 1))[1:] == ([], [])
        _lines, pairs, _unpaired = tool.pairs_with_a_line(text(tool._LONGEST_BLOCK - 2))
        assert [key for key, _first, _second in pairs] == [("with a line", "hostname", "route-policy LONG")]

    def test_past_the_most_kinds_those_that_hold_the_fewest_are_counted(self) -> None:
        """Kind ``kind<letter>`` holds as many lines as its place in the
        alphabet: the two that hold the fewest, ``kinda`` and ``kindb``,
        are the ones past the ten."""
        letters = "abcdefghijkl"
        text = "".join(
            f"kind{letter} {number}\n" for place, letter in enumerate(letters) for number in range(place + 1)
        )
        _lines, pairs, unpaired = tool.pairs_with_a_line(text)
        assert len(pairs) == tool._MOST_WITH_A_LINE * (tool._MOST_WITH_A_LINE - 1) // 2
        assert unpaired == [("with a line", "kindb"), ("with a line", "kinda")]
        assert {word for key, _first, _second in pairs for word in key[1:]} == {
            f"kind{letter}" for letter in letters[2:]
        }


class TestTheSearchFindsALineBesideAKindOfAnotherFirstWord:
    """A handler that looks, for each route, through the interfaces the
    config has made: a line and a stanza that share no first word, so no
    other way of pairing grows them together, and either alone is
    quick."""

    TEXTS = [("routed", ROUTED)]
    FLOOR = 0.005
    #: The seconds one comparison stands for, in the readings below.
    UNIT = 1e-7

    @staticmethod
    def _looks_through_the_interfaces_for_every_route(text: str) -> int:
        """The comparisons such a handler makes, for each route, with
        every interface made before it: counted, not made."""
        interfaces = looked = 0
        for line in text.split("\n"):
            if line.startswith("interface "):
                interfaces += 1
            elif line.startswith("ip route "):
                looked += interfaces
        return looked

    @staticmethod
    def _looks_through_the_routes_for_every_interface(text: str) -> int:
        """The same the other way round: for each interface, every route
        made before it."""
        routes = looked = 0
        for line in text.split("\n"):
            if line.startswith("ip route "):
                routes += 1
            elif line.startswith("interface "):
                looked += routes
        return looked

    @staticmethod
    def _reads_each_line_once(text: str) -> int:
        """A hundred comparisons a line, and no more: work that grows as
        the text does."""
        return 100 * len(text.split("\n"))

    @pytest.fixture(autouse=True)
    def _work_is_the_clock(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Each reading the search takes is the comparisons the reader
        counted, times :attr:`UNIT`, as for the stanzas apart."""
        monkeypatch.setattr(tool, "_seconds", lambda read, text: read(text) * self.UNIT)

    def test_the_other_pairs_do_not_reach_it(self) -> None:
        reader = self._looks_through_the_interfaces_for_every_route
        for way in ({}, {"inside": True}, {"apart": True}, {"across": True}):
            assert list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, **way)) == []

    def test_a_line_beside_a_kind_of_another_first_word_does(self) -> None:
        reader = self._looks_through_the_interfaces_for_every_route
        tally: dict[str, int] = {}
        found = list(
            tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, tally=tally, with_a_line=True),
        )
        assert tally == {"pairs": 1, "unpaired": 0}
        assert {(f.variant, f.first_line, f.with_line) for f in found} == {("B+B", 1, 4)}
        # 200, 800 and 3200 of each kind, every route looking through
        # every interface.
        (finding,) = found
        assert finding.seconds == pytest.approx(tuple(count * count * self.UNIT for count in (200, 800, 3200)))

    def test_work_that_grows_as_the_text_does_is_not_reported(self) -> None:
        tally: dict[str, int] = {}
        found = list(
            tool.search_pairs(
                self._reads_each_line_once, self.TEXTS, small=200, floor=self.FLOOR, tally=tally, with_a_line=True,
            ),
        )
        assert (found, tally["pairs"]) == ([], 1)

    def test_a_reader_that_looks_the_other_way_is_reached_in_turn(self) -> None:
        """Written in one run, the interfaces first, no interface is read
        after a route of the pair; written in turn, interface i looks
        through the i - 1 routes before it."""
        reader = self._looks_through_the_routes_for_every_interface
        assert list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, with_a_line=True)) == []
        tally: dict[str, int] = {}
        found = list(
            tool.search_pairs(
                reader, self.TEXTS, small=200, floor=self.FLOOR, tally=tally, with_a_line=True, order="turn",
            ),
        )
        assert tally == {"pairs": 1, "unpaired": 0}
        assert {(f.variant, f.first_line, f.with_line) for f in found} == {("B+B in turn", 1, 4)}
        (finding,) = found
        assert finding.seconds == pytest.approx(tuple(n * (n - 1) // 2 * self.UNIT for n in (200, 800, 3200)))

    def test_two_ways_of_pairing_are_not_asked_together(self) -> None:
        reader = self._reads_each_line_once
        for way in ({"inside": True}, {"apart": True}, {"across": True}):
            with pytest.raises(ValueError, match="one at a time"):
                list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR, with_a_line=True, **way))


class TestTheCapturesItReads:
    def test_every_public_codec_has_one(self) -> None:
        """A codec with no capture is a codec the search passes without
        having read a line for it."""
        found = tool.captures()
        assert set(list_public_codecs()) <= set(found)
        assert all(texts == sorted(texts, key=lambda item: len(item[1])) for texts in found.values())


class TestTheTranslationsItReads:
    """Beside a codec's captures, every other codec's, translated onto
    it: lines in its grammar for what another platform states."""

    FLAT_IOSXE = "hostname r\ninterface GigabitEthernet1\nip address 10.0.0.1 255.255.255.0\n"

    def test_every_other_codecs_captures_onto_one(self) -> None:
        texts = tool.translated("vyos", {
            "arista_eos": [("a.cfg", SAMPLE)],
            "vyos": [("v.cfg", "set system host-name v\n")],
        })
        assert [label for label, _text in texts] == ["a.cfg onto vyos"]
        (_label, text), = texts
        assert "host-name sw" in text
        assert "route 10.1.0.0/16 {" in text

    def test_a_capture_whose_job_fails_is_left_out(self) -> None:
        """An IOS-XE text with no indentation is refused in words: no
        job, so no text to grow."""
        assert tool.translated("vyos", {"cisco_iosxe_cli": [("flat.cfg", self.FLAT_IOSXE)]}) == []

    def test_a_shape_a_capture_gave_is_not_grown_again(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A unit is grown once, wherever its shape is first met: the
        captures come first, so a translation adds only the shapes they
        lack, and a finding names the text the unit was taken from.

        The reader's work is counted, not timed, as in
        :class:`TestTheSearchFindsWhatItIsFor`: on the machine's clock
        one stalled reading of a smaller text hid the growth."""
        unit = 2e-6
        monkeypatch.setattr(tool, "_seconds", lambda read, text: read(text) * unit)
        texts = [("own", "route 0\n"), ("a.cfg onto c", "route 3\nvxlan 1\n")]
        found = list(tool.search(
            TestTheSearchFindsWhatItIsFor._work_of_reading_its_list, texts,
            small=400, floor=TestTheSearchFindsWhatItIsFor.FLOOR,
        ))
        assert {(f.capture, f.first_line, f.variant) for f in found} == {("own", 1, "B"), ("a.cfg onto c", 2, "B")}


class TestTheRendererItTimes:
    """``--stage render`` times a codec's ``render`` on the tree its
    ``parse`` makes, and the parse is not timed."""

    class _Codec:
        """A parse that makes one record a line, and a render made to
        order."""

        def __init__(self, render, parse=None) -> None:  # type: ignore[no-untyped-def]
            self.render = render
            self.parse = parse or (lambda text: text.split("\n"))

    @staticmethod
    def _looks_through_what_it_wrote(records: list[str]) -> str:
        written: list[str] = []
        for record in records:
            if not any(earlier == record for earlier in written):
                written.append(record)
        return "\n".join(written)

    def test_a_renderer_that_looks_through_what_it_wrote_is_reported(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The work is counted into a clock that stands in for the
        tool's, not timed: the parse counts a thousand units a record,
        and the render what it compares, so a reading holds the parse
        only if the search timed it.  On the machine's clock one
        stalled reading of the smaller text hid the growth."""
        unit = 2e-6
        clock = _CountedClock(unit)
        monkeypatch.setattr(tool, "time", clock)
        counted = TestTheSearchFindsWhatItIsFor._work_of_reading_its_list

        def parse(text: str) -> list[str]:
            records = text.split("\n")
            clock.work += 1000 * len(records)
            return records

        def render(records: list[str]) -> str:
            clock.work += counted("\n".join(records))
            return ""

        read = tool.Rendered(self._Codec(render, parse=parse))
        found = list(tool.search(read, TestTheSearchFindsWhatItIsFor.TEXTS, small=400, floor=0.005))
        assert {(f.variant, f.first_line) for f in found} == {("B", 1)}
        (finding,) = found
        assert finding.seconds == pytest.approx(
            tuple(TestTheSearchFindsWhatItIsFor._work_with_a_counter(n) * unit for n in (400, 1600, 6400)),
        )

    def test_a_renderer_that_writes_once_is_not(self) -> None:
        read = tool.Rendered(self._Codec(lambda records: "\n".join(records)))
        assert list(tool.search(read, TestTheSearchFindsWhatItIsFor.TEXTS, small=400, floor=0.005)) == []

    def test_the_parse_is_not_timed(self) -> None:
        """A parse that is slow, before a render that is quick, is
        not the render's cost: it is the parse search's."""
        slow_parse = tool.Rendered(self._Codec(
            lambda records: "\n".join(records),
            parse=lambda text: (TestTheSearchFindsWhatItIsFor._reads_its_list_for_every_line(text), [])[1],
        ))
        assert list(tool.search(slow_parse, TestTheSearchFindsWhatItIsFor.TEXTS, small=400, floor=0.005)) == []

    def test_a_text_the_parser_refuses_takes_no_time(self) -> None:
        def refuses(text: str) -> None:
            raise ValueError("no")

        read = tool.Rendered(self._Codec(self._looks_through_what_it_wrote, parse=refuses))
        assert tool._seconds(read, "route 0\n") == 0.0

    def test_a_codec_is_rendered_from_its_own_parse(self) -> None:
        from netcanon.migration.codecs.registry import get_codec

        read = tool.Rendered(get_codec("arista_eos"))
        tree = read.prepare(SAMPLE)
        assert "hostname sw" in read(tree)


class TestATranslationItTimes:
    """``--stage plan`` times a job from the codec searched onto another,
    after the parse: the target is handed the tree the SOURCE's parser
    makes, which its own parser may never make."""

    #: Static routes, in the source's grammar: the search writes the
    #: route again with a counter in its last number, the interface's.
    #: (As the last number of an address it leaves no address past 255,
    #: and the parser reads no such route.)
    TEXTS = [("sample", "hostname sw\nip route 10.1.0.0/16 Ethernet1\n")]

    @staticmethod
    def _looks_through_the_routes(tree: object, work: list[int]) -> str:
        """For each route, every line written so far until one is the
        same: the comparisons such a renderer makes are counted into
        *work*, not made."""
        written: dict[str, int] = {}
        for route in tree.static_routes:  # type: ignore[attr-defined]
            line = f"{route.destination} {route.gateway} {route.interface}"
            if line in written:
                work[0] += written[line] + 1
            else:
                work[0] += len(written)
                written[line] = len(written)
        return "\n".join(written)

    @staticmethod
    def _writes_once(tree: object, work: list[int]) -> str:
        lines = [
            f"{route.destination} {route.gateway} {route.interface}"
            for route in tree.static_routes  # type: ignore[attr-defined]
        ]
        work[0] += len(lines)
        return "\n".join(lines)

    @staticmethod
    def _work_is_the_clock(
        monkeypatch: pytest.MonkeyPatch, render: object, unit: float,
    ) -> list[float]:
        """Put *render* in place of the Junos renderer, and make each of
        the search's readings the work it counted, times *unit* seconds;
        the readings are returned as they are made.

        Read by the clock, the first of the tests below failed on a
        shared runner.  Four times the routes is sixteen times the
        renderer's comparisons, but the job's own work -- the
        translation, the checks, the lines around the routes -- grows
        with the routes alone, and held the job's time to about eight
        times (measured at 400 and 1600 routes), beside the 6.5 the
        search asks for: a busy runner read it under 6.5 three times
        running.  What is tested here is that the routes the search
        writes reach the target's renderer through the job, and how the
        search judges what it reads; that it reads the job's time with
        the parse left out is ``test_the_parse_is_not_timed``'s."""
        from netcanon.migration.codecs.juniper_junos.codec import JunosCodec

        work = [0]
        readings: list[float] = []

        def rendered(_codec: object, tree: object) -> str:
            return render(tree, work)  # type: ignore[operator]

        def counted(read: tool.Planned, text: str) -> float:
            prepared = read.prepare(text)
            work[0] = 0
            read(prepared)
            readings.append(work[0] * unit)
            return readings[-1]

        monkeypatch.setattr(JunosCodec, "render", rendered)
        monkeypatch.setattr(tool, "_seconds", counted)
        return readings

    def test_the_job_is_onto_the_target_from_the_sources_tree(self) -> None:
        read = tool.Planned("arista_eos", "juniper_junos")
        job = read(read.prepare(SAMPLE))
        assert "set system host-name sw" in job.rendered.splitlines()

    def test_the_parse_is_not_timed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The job is handed the tree :meth:`prepare` made: the
        source's parse is not called again where the time is read."""
        from netcanon.migration.codecs.arista_eos.codec import AristaEOSCodec

        read = tool.Planned("arista_eos", "juniper_junos")
        prepared = read.prepare(SAMPLE)

        def parsed_again(_codec: object, _text: str) -> None:
            raise AssertionError("the source was parsed where the job is timed")

        monkeypatch.setattr(AristaEOSCodec, "parse", parsed_again)
        assert read(prepared).status.value == "completed"

    def test_a_target_renderer_that_looks_through_what_it_wrote_is_reported(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._work_is_the_clock(monkeypatch, self._looks_through_the_routes, 1e-6)
        read = tool.Planned("arista_eos", "juniper_junos")
        found = list(tool.search(read, self.TEXTS, small=400, floor=0.005))
        assert [(finding.variant, finding.first_line) for finding in found] == [("B", 2)]
        # Each of the 400, 1600 and 6400 routes reached the renderer.
        low, high, top = found[0].seconds
        assert (low, high, top) == pytest.approx(
            tuple(count * (count - 1) / 2 * 1e-6 for count in (400, 1600, 6400)),
        )

    def test_one_that_writes_once_is_not(self, monkeypatch: pytest.MonkeyPatch) -> None:
        readings = self._work_is_the_clock(monkeypatch, self._writes_once, 1e-4)
        read = tool.Planned("arista_eos", "juniper_junos")
        assert list(tool.search(read, self.TEXTS, small=400, floor=0.005)) == []
        # Not for want of work: the reading of 1600 routes passed the
        # floor, and it grew as the routes did.
        assert 1600 * 1e-4 in readings
        assert 400 * 1e-4 in readings

    def test_a_job_onto_each_target_is_searched_and_named(self, monkeypatch: pytest.MonkeyPatch) -> None:
        searched: list[tuple[str, str, str]] = []

        def search(read, texts, *, codec, **_kwargs):  # type: ignore[no-untyped-def]
            searched.append((codec, read.source, read.target))
            return iter(())

        monkeypatch.setattr(tool, "search", search)
        job = ("arista_eos", 400, 400, 0.08, 6.5, "one", False, "plan", ("juniper_junos", "vyos"), "run", (1, 1))
        name, _own, found, said = tool._one_codec(job)
        assert (name, found) == ("arista_eos", [])
        assert searched == [
            ("arista_eos onto juniper_junos", "arista_eos", "juniper_junos"),
            ("arista_eos onto vyos", "arista_eos", "vyos"),
        ]
        assert said == ", a job onto 2 codec(s) timed after the parse" + tool.Share(job).said()

    def test_the_order_reaches_each_search_of_two_kinds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Each of them, the records in two sections included."""
        asked: list[tuple[bool, bool, bool, bool, str]] = []

        def search_pairs(  # type: ignore[no-untyped-def]
            read, texts, *, inside=False, apart=False, across=False, with_a_line=False, order="run", **_kwargs,
        ):
            asked.append((inside, apart, across, with_a_line, order))
            if not inside and not apart and not across and not with_a_line:
                _kwargs["tally"]["not in turn"] = 2
            return iter(())

        monkeypatch.setattr(tool, "search", lambda *_args, **_kwargs: iter(()))
        monkeypatch.setattr(tool, "search_pairs", search_pairs)
        job = ("arista_eos", 400, 400, 0.08, 6.5, "all", False, "parse", (), "turn", (1, 1))
        _name, _own, _found, said = tool._one_codec(job)
        assert asked == [
            (False, False, False, False, "turn"),
            (True, False, False, False, "turn"),
            (False, True, False, False, "turn"),
            (False, False, True, False, "turn"),
            (False, False, False, True, "turn"),
        ]
        assert said.count("not written in turn") == 1
        assert ", 2 not written in turn (a RouterOS section line with a command, or none)" in said
        assert "in one run" not in said
        assert said.endswith(
            f"past the {tool._MOST_WITH_A_LINE} that hold the most units not paired" + tool.Share(job).said()
        )

    def test_the_stanzas_apart_alone_are_searched_and_said(self, monkeypatch: pytest.MonkeyPatch) -> None:
        asked: list[tuple[bool, bool, str]] = []

        def search_pairs(read, texts, *, inside=False, apart=False, order="run", **kwargs):  # type: ignore[no-untyped-def]
            asked.append((inside, apart, order))
            kwargs["tally"].update(pairs=3, unpaired=2)
            return iter(())

        def search(*_args, **_kwargs):  # type: ignore[no-untyped-def]
            raise AssertionError("one unit at a time was not asked for")

        monkeypatch.setattr(tool, "search", search)
        monkeypatch.setattr(tool, "search_pairs", search_pairs)
        job = ("arista_eos", 400, 400, 0.08, 6.5, "apart", False, "parse", (), "run", (1, 1))
        _name, _own, _found, said = tool._one_codec(job)
        assert asked == [(False, True, "run")]
        assert said == (
            f"; 3 pair(s) of top-level stanzas apart grown together, "
            f"2 kind(s) of stanza past the first {tool._MOST_APART} not paired"
        ) + tool.Share(job).said()

    def test_the_records_in_two_sections_alone_are_searched_and_said(self, monkeypatch: pytest.MonkeyPatch) -> None:
        asked: list[tuple[bool, bool, bool, str]] = []

        def search_pairs(read, texts, *, inside=False, apart=False, across=False, order="run", **kwargs):  # type: ignore[no-untyped-def]
            asked.append((inside, apart, across, order))
            kwargs["tally"].update(pairs=4, unpaired=1)
            return iter(())

        def search(*_args, **_kwargs):  # type: ignore[no-untyped-def]
            raise AssertionError("one unit at a time was not asked for")

        monkeypatch.setattr(tool, "search", search)
        monkeypatch.setattr(tool, "search_pairs", search_pairs)
        job = ("arista_eos", 400, 400, 0.08, 6.5, "across", False, "parse", (), "turn", (1, 1))
        _name, _own, _found, said = tool._one_codec(job)
        assert asked == [(False, False, True, "turn")]
        assert said == (
            f"; 4 pair(s) of records in two sections grown together, "
            f"1 section(s) past the {tool._MOST_ACROSS} that hold the most records not paired"
        ) + tool.Share(job).said()

    def test_a_line_beside_a_kind_alone_is_searched_and_said(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """In the order asked for, and with the pairs it did not write in
        turn."""
        asked: list[tuple[bool, bool, bool, bool, str]] = []

        def search_pairs(  # type: ignore[no-untyped-def]
            read, texts, *, inside=False, apart=False, across=False, with_a_line=False, order="run", **kwargs,
        ):
            asked.append((inside, apart, across, with_a_line, order))
            kwargs["tally"].update({"pairs": 5, "unpaired": 3, "not in turn": 1})
            return iter(())

        def search(*_args, **_kwargs):  # type: ignore[no-untyped-def]
            raise AssertionError("one unit at a time was not asked for")

        monkeypatch.setattr(tool, "search", search)
        monkeypatch.setattr(tool, "search_pairs", search_pairs)
        job = ("arista_eos", 400, 400, 0.08, 6.5, "lines", False, "parse", (), "turn", (1, 1))
        _name, _own, _found, said = tool._one_codec(job)
        assert asked == [(False, False, False, True, "turn")]
        assert said == (
            f"; 5 pair(s) with a top-level line grown together, "
            f"3 kind(s) past the {tool._MOST_WITH_A_LINE} that hold the most units not paired"
            ", 1 not written in turn (a RouterOS section line with a command, or none)"
        ) + tool.Share(job).said()

    def test_a_unit_written_in_turn_with_its_section_lines(self) -> None:
        lines = ["/a", "x 1", "/b", "y 1", "z", ""]
        assert tool.written_in_turn(lines, (1, 2), (3, 4), 2, ("/a", "/b")).split("\n") == [
            "/a", "/a", "x 1", "/b", "y 1", "/a", "x 2", "/b", "y 2", "/a", "/b", "z", "",
        ]
        assert tool.written_in_turn(["a", "x 1", "mid", "y 1", "z"], (1, 2), (3, 4), 2).split("\n") == [
            "a", "x 1", "y 1", "x 2", "y 2", "mid", "z",
        ]

    def test_an_order_it_does_not_know_is_refused(self) -> None:
        with pytest.raises(SystemExit):
            tool.main(["--order", "sideways"])

    def test_onto_is_refused_for_another_stage(self) -> None:
        with pytest.raises(SystemExit):
            tool.main(["--stage", "render", "--onto", "vyos"])

    def test_a_target_that_is_no_codec_is_refused(self, capsys: pytest.CaptureFixture[str]) -> None:
        """Every job onto it would fail at once, and a job that fails
        is quick: the search would find nothing and say so."""
        with pytest.raises(SystemExit):
            tool.main(["--stage", "plan", "--onto", "junos"])
        assert "not a public codec: junos" in capsys.readouterr().err


class TestAPartOfASearch:
    """The parts of a search make each reading of the whole one once,
    and say so in a way that shows it: the same list, and how many of it
    each made.  Every reading here is of a text kept by a stand-in for
    the parse, which takes no time by the tool's clock: nothing is slow,
    and each reading of the search is two texts."""

    TEXTS = [
        ("a.cfg", SAMPLE),
        ("b.cfg", (
            "vlan 10\n   name users\nvlan 20\n   name voice\nsnmp-server view all\nsnmp-server user one\n"
            "router bgp 65001\n   neighbor 192.0.2.1\n      description one\n   vrf A\n      rd 1:1\n"
            "router ospf 1\n   area 0\n      stub\n   area 1\n      nssa\n"
        )),
    ]
    PARTS = 3

    @pytest.fixture(autouse=True)
    def _one_small_codec(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(tool, "captures", lambda: {"arista_eos": self.TEXTS})
        monkeypatch.setattr(tool, "time", _CountedClock(1.0))

    @staticmethod
    def _job(part: tuple[int, int], kinds: str = "all", small: int = 2) -> tuple:
        return ("arista_eos", small, small, 0.08, 6.5, kinds, False, "parse", (), "both", part)

    def _read(
        self, monkeypatch: pytest.MonkeyPatch, job: tuple, skip: frozenset[str] = frozenset(),
    ) -> tuple[list[str], str]:
        """The texts *job* reads, in their order, and what it says."""
        texts: list[str] = []
        monkeypatch.setattr(type(get_codec("arista_eos")), "parse", lambda _codec, text: texts.append(text))
        _name, own, found, said = tool._one_codec(job, skip)
        assert (own, found) == (len(self.TEXTS), [])
        return texts, said

    @staticmethod
    def _counts(said: str) -> tuple[int, int, str]:
        """How many readings it made, of how many, and which list."""
        stated = re.search(r"([0-9]+) of ([0-9]+) reading\(s\) made, list ([0-9a-f]{16})$", said)
        assert stated is not None, said
        return int(stated[1]), int(stated[2]), stated[3]

    @pytest.mark.parametrize("kinds", ["one", "two", "inside", "apart", "across", "lines", "all"])
    def test_the_parts_make_each_reading_of_the_whole_once(
        self, monkeypatch: pytest.MonkeyPatch, kinds: str,
    ) -> None:
        whole, said = self._read(monkeypatch, self._job((1, 1), kinds))
        made, every, listed = self._counts(said)
        assert made == every and len(whole) == 2 * every
        assert re.search(r"part [0-9]+ of", said) is None
        parts = [
            self._read(monkeypatch, self._job((k, self.PARTS), kinds)) for k in range(1, self.PARTS + 1)
        ]
        assert sorted(text for texts, _said in parts for text in texts) == sorted(whole)
        counted = [self._counts(said) for _texts, said in parts]
        assert [2 * made for made, _every, _list in counted] == [len(texts) for texts, _said in parts]
        assert sum(made for made, _every, _list in counted) == every
        assert {(of, which) for _made, of, which in counted} == {(every, listed)}
        assert [f"; part {k} of {self.PARTS}, " in said for k, (_texts, said) in enumerate(parts, 1)] == [True] * 3

    def test_each_part_has_readings_of_every_way(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A part is every second reading, not half of the texts: no part
        is left with one kind of reading, or with none."""
        for k in (1, 2):
            for kinds in ("one", "two", "inside", "apart", "across", "lines"):
                texts, _said = self._read(monkeypatch, self._job((k, 2), kinds))
                assert texts, f"part {k} of 2 makes no reading of the kind {kinds!r}"

    def test_a_count_reads_nothing_and_says_the_list(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _whole, said = self._read(monkeypatch, self._job((1, 1)))
        _made, every, listed = self._counts(said)
        texts, said = self._read(monkeypatch, self._job((0, 1)))
        assert texts == []
        assert self._counts(said) == (0, every, listed)

    def test_a_unit_passed_over_is_of_the_list(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A process that ended in a unit is started again past it: the
        list it says is still the list of the search."""
        whole, said = self._read(monkeypatch, self._job((1, 1)))
        again, said_again = self._read(monkeypatch, self._job((1, 1)), frozenset({"a.cfg|1|0|A"}))
        assert said_again == said
        assert len(again) == len(whole) - 2

    def test_another_setting_or_another_capture_is_another_list(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def listed(job: tuple) -> str:
            return self._counts(self._read(monkeypatch, job)[1])[2]

        first = listed(self._job((0, 1)))
        assert listed(self._job((0, 1), small=4)) != first
        assert listed(self._job((0, 1), kinds="both")) != first
        other = [self.TEXTS[0], ("b.cfg", self.TEXTS[1][1].replace("name voice", "name guest"))]
        monkeypatch.setattr(tool, "captures", lambda: {"arista_eos": other})
        assert listed(self._job((0, 1))) != first

    @pytest.mark.parametrize(("argv", "part"), [
        ([], (1, 1)),
        (["--part", "2/8"], (2, 8)),
        (["--part", "8/8"], (8, 8)),
        (["--count"], (0, 1)),
    ])
    def test_the_part_asked_for_is_the_jobs(
        self, monkeypatch: pytest.MonkeyPatch, argv: list[str], part: tuple[int, int],
    ) -> None:
        asked: list[tuple] = []

        def run(jobs, _workers, _megabytes):  # type: ignore[no-untyped-def]
            asked.extend(jobs)
            return iter(())

        monkeypatch.setattr(tool, "_run", run)
        assert tool.main(["--codec", "vyos", "--codec", "arista_eos", *argv]) == 0
        assert [(job[0], job[-1]) for job in asked] == [("vyos", part), ("arista_eos", part)]

    @pytest.mark.parametrize("argv", [
        ["--part", "0/8"], ["--part", "9/8"], ["--part", "1/0"], ["--part", "2"], ["--part", "-1/8"],
        ["--part", "a/b"], ["--part", "1/8", "--count"],
    ])
    def test_what_is_no_part_is_refused(self, argv: list[str]) -> None:
        with pytest.raises(SystemExit):
            tool.main(["--codec", "vyos", *argv])


class TestAUnitThatNeedsTooMuchMemory:
    """No limit bounds the memory a renderer takes, so a unit whose
    reading needs more than its process may hold is a finding, and the
    search goes on past it."""

    HERE = tool.Finding(
        codec="c", capture="a.cfg", first_line=3, lines=1, variant="B", unit="route 0", seconds=(0.0, 0.0, None),
    )

    @staticmethod
    def _needs_too_much(text: str) -> None:
        if len(text) > 5_000:
            raise MemoryError

    def test_it_is_a_finding_with_its_step_and_its_size(self) -> None:
        told: list = []
        found = tool._judge(
            self._needs_too_much, lambda count: "route 0\n" * count, self.HERE,
            400, 0.08, 6.5, 6.0, frozenset(), told.append,
        )
        assert told == [self.HERE]
        assert found is not None
        assert found.ran_out == "ran out of memory at 1,600 unit(s), on a text of 12,800 characters"
        assert found.ran_out in str(found)

    def test_a_text_that_cannot_be_made_is_said_so(self) -> None:
        def make(count: int) -> str:
            if count > 400:
                raise MemoryError
            return "route 0\n" * count

        found = tool._judge(len, make, self.HERE, 400, 0.08, 6.5, 6.0, frozenset(), None)
        assert found is not None
        assert found.ran_out == "ran out of memory at 1,600 unit(s), before its text was made"

    def test_a_unit_passed_over_is_not_read(self) -> None:
        told: list = []
        assert tool._judge(
            self._needs_too_much, lambda count: "route 0\n" * count, self.HERE,
            400, 0.08, 6.5, 6.0, frozenset({self.HERE.key}), told.append,
        ) is None
        assert told == []

    def test_the_search_goes_on_past_it(self) -> None:
        found = list(tool.search(self._needs_too_much, [("a.cfg", "route 0\nroute 1\n")], small=400))
        assert found and all(f.ran_out for f in found)
        assert {f.variant for f in found} == set(tool._variants(["route 0"]))

    def test_a_memory_error_is_not_taken_for_a_refusal(self) -> None:
        """A reading's own exception is the codec refusing the text,
        and timed all the same; a ``MemoryError`` is not."""
        def refuses(text: str) -> None:
            raise MemoryError

        with pytest.raises(MemoryError):
            tool._seconds(refuses, "route 0")
        with pytest.raises(MemoryError):
            tool._seconds(tool.Rendered(TestTheRendererItTimes._Codec(len, parse=refuses)), "route 0")

    @pytest.mark.parametrize(("megabytes", "said"), [(400, "refused"), (20, "held")])
    def test_a_capped_process_is_refused_past_its_cap(self, megabytes: int, said: str) -> None:
        code = (
            "import sys\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import stanza_cost_search\n"
            "stanza_cost_search.cap_this_process(200)\n"
            "try:\n"
            "    held = bytearray(int(sys.argv[2]) * 2**20)\n"
            "except MemoryError:\n"
            "    print('refused')\n"
            "else:\n"
            "    print('held')\n"
        )
        done = subprocess.run(
            [sys.executable, "-I", "-c", code, str(_PATH.parent), str(megabytes)],
            capture_output=True, text=True, timeout=60, check=True,
        )
        assert done.stdout.strip() == said


class TestAProcessThatEndsInAUnit:
    """A process can end in a unit rather than raise; it is started
    again past that unit, which is reported."""

    JOB = ("fake", 500, 1000, 0.08, 6.5, "one", False, "parse", (), "run", (1, 1))

    def test_it_is_started_again_past_the_unit(self) -> None:
        from tests.unit.tools import _ends_in_a_unit

        ((name, own, found, said),) = list(tool._run([self.JOB], 1, None, work=_ends_in_a_unit.work))
        assert (name, own, said) == ("fake", 1, ", passed over")
        (finding,) = found
        assert finding.key == _ends_in_a_unit.KEY
        assert finding.ran_out == "its process ended (exit code 3) reading it"

    def test_one_that_ends_before_a_unit_ends_the_search(self) -> None:
        from tests.unit.tools import _ends_in_a_unit

        with pytest.raises(RuntimeError, match="before it read a unit"):
            list(tool._run([self.JOB], 1, None, work=_ends_in_a_unit.ends_at_once))
