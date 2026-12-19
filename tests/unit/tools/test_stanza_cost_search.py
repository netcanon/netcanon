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
import sys
from pathlib import Path

import pytest

from netcanon.migration.codecs.registry import list_public_codecs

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

    def test_a_reader_that_looks_through_what_it_made_is_reported(self) -> None:
        # Asked up to three times: one stalled reading of the smaller
        # text hides a steep one, which is the safe way round for the
        # search and the wrong way round for this test.
        for _attempt in range(3):
            found = list(tool.search(self._reads_its_list_for_every_line, self.TEXTS, small=400, floor=self.FLOOR))
            if found:
                break
        (finding,) = found
        assert (finding.variant, finding.first_line, finding.lines) == ("B", 1, 1)
        low, high, top = finding.seconds
        assert top is not None and top > high > low

    def test_the_same_lines_written_identically_are_not(self) -> None:
        """Every line finds itself first in the list: variant A is
        quick for this reader, and only the counter makes it slow."""
        found = list(tool.search(self._reads_its_list_for_every_line, self.TEXTS, small=400, floor=self.FLOOR))
        assert "A" not in {finding.variant for finding in found}

    def test_a_reader_that_looks_through_the_records_that_lack_a_number_is_reported(self) -> None:
        """Records that each state a number are quick; records that
        state none are gathered in a list, and the list is asked once a
        record.  Only ``D`` writes such records: the VyOS VXLAN devices
        that state no VNI, which no capture has."""

        def reads_the_list_of_records_with_no_number(text: str) -> None:
            if text.count("{") != text.count("}"):
                return
            has_a_number: dict[str, bool] = {}
            record = ""
            for line in text.split("\n"):
                if line.startswith("dev"):
                    record = line
                    has_a_number[record] = False
                elif record and any(c.isdigit() for c in line):
                    has_a_number[record] = True
            lacking = [name for name, has in has_a_number.items() if not has]
            _ = [name for name in has_a_number if name not in lacking]

        texts = [("sample", "dev 0 {\n  vni 5\n  name x\n}\n")]
        for _attempt in range(3):
            found = list(tool.search(reads_the_list_of_records_with_no_number, texts, small=400, floor=self.FLOOR))
            if found:
                break
        assert {(f.variant, f.first_line, f.lines) for f in found} == {("D", 1, 4)}

    def test_a_reader_that_finds_by_key_is_not(self) -> None:
        assert list(tool.search(self._finds_by_key, self.TEXTS, small=400, floor=self.FLOOR)) == []

    def test_a_step_that_does_not_go_on_is_not_reported(self) -> None:
        """Work that is the square of the count up to a limit and then
        no more -- a list that stops growing, a range that is clamped --
        is steep once and then level.  It is not what this looks for."""

        def square_of_the_first_lines(text: str) -> None:
            self._reads_its_list_for_every_line("\n".join(text.split("\n")[:1600]))

        assert list(tool.search(square_of_the_first_lines, self.TEXTS, small=400, floor=self.FLOOR)) == []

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

    def test_a_reader_that_raises_is_timed_all_the_same(self) -> None:
        def refuses(text: str) -> None:
            self._reads_its_list_for_every_line(text)
            raise ValueError("no")

        for _attempt in range(3):
            if list(tool.search(refuses, self.TEXTS, small=400, floor=self.FLOOR)):
                return
        raise AssertionError("a slow reader that raises was not reported")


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
        """Its kinds are inside blocks, which the pairs do not reach: a
        limit the tool's docstring states."""
        text = "interfaces {\n    ethernet eth0 {\n        description one\n    }\n}\nservice {\n    ssh {\n    }\n}\n"
        assert tool.pairs_of_kinds(text)[1] == []

    def test_two_kinds_written_together(self) -> None:
        lines, _tree = tool.kinds(SNMPV3)
        text = tool.written_together(lines, (2, 3), (4, 5), 3, "AB")
        assert text.count("snmp-server view V iso included\n") == 3
        assert [f"fakeAuthWord{n}\n" in text for n in (1, 2, 3)] == [True, True, True]
        assert text.count("snmp-server group G") == 1 and text.startswith("hostname r1\n!\n")


class TestTheSearchFindsTwoKindsThatGrowTogether:
    """A handler that looks, for each line of one kind, through what the
    lines of another made: either kind written many times alone is
    quick, and the two together cost their product."""

    TEXTS = [("sample", "hostname r1\nsnmp-server view V\nsnmp-server user u1 G\n")]
    FLOOR = 0.005

    @staticmethod
    def _looks_through_the_views_for_every_user(text: str) -> None:
        views: list[str] = []
        for line in text.split("\n"):
            if line.startswith("snmp-server view "):
                views.append(line)
            elif line.startswith("snmp-server user "):
                _ = [view for view in views if view]

    @staticmethod
    def _counts_the_views_once(text: str) -> None:
        views = 0
        for line in text.split("\n"):
            views += line.startswith("snmp-server view ")
            if line.startswith("snmp-server user "):
                _ = views

    def test_either_kind_alone_is_not_reported(self) -> None:
        reader = self._looks_through_the_views_for_every_user
        assert list(tool.search(reader, self.TEXTS, small=200, floor=self.FLOOR)) == []

    def test_the_two_together_are(self) -> None:
        reader = self._looks_through_the_views_for_every_user
        # Asked up to three times, as above.
        for _attempt in range(3):
            found = list(tool.search_pairs(reader, self.TEXTS, small=200, floor=self.FLOOR))
            if len(found) == 3:
                break
        assert {(f.variant, f.first_line, f.with_line) for f in found} == {
            ("B+B", 2, 3), ("A+B", 2, 3), ("B+A", 2, 3),
        }
        assert all(f.seconds[2] is not None and f.seconds[2] > f.seconds[1] for f in found)
        assert "with line 3" in str(found[0])

    def test_a_reader_that_counts_once_is_not(self) -> None:
        tally: dict[str, int] = {}
        found = tool.search_pairs(self._counts_the_views_once, self.TEXTS, small=200, floor=self.FLOOR, tally=tally)
        assert list(found) == []
        assert tally == {"pairs": 1, "unpaired": 0}

    def test_the_snmpv3_users_handler_with_its_fix_taken_out(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The IOS-XE CLI parser once worked out, for each SNMPv3 user,
        whether its group restricts it by walking every line of the
        group's views again: the product of the users and the view's
        lines, found by measuring and pinned in
        ``test_untrusted_text_cost.py``.  With the walk put back, the
        search finds it -- the view's line written again beside users
        with a counter -- and with the parser as it is, nothing.  At a
        thousand of each, as the search grows a pair: at fewer, the
        cost of reading each line hides the product.  The longest
        reading is not taken, to keep the test short."""
        from netcanon.migration.codecs import _helpers
        from netcanon.migration.codecs.registry import get_codec

        read = get_codec("cisco_iosxe_cli").parse
        texts = [("snmpv3", SNMPV3)]
        lines, _tree = tool.kinds(SNMPV3)

        def view_and_users(count: int) -> str:
            return tool.written_together(lines, (2, 3), (4, 5), count, "AB")

        assert tool._judged(read, view_and_users, 1000, 0.08, 6.5, 0.5) is None

        class _AgainForEachUser:
            """The groups that restrict, worked out again for each user
            that is asked about."""

            def __init__(self, groups: _helpers.V3Groups) -> None:
                self.groups = groups

            def __contains__(self, group: object) -> bool:
                views = self.groups._named.get(group, set())
                return group in self.groups._other or not all(self.groups._every_object(v) for v in views)

        monkeypatch.setattr(_helpers.V3Groups, "_restricting", lambda self: _AgainForEachUser(self))
        for _attempt in range(3):
            found = list(tool.search_pairs(read, texts, small=1000, longest=0.5))
            if found:
                break
        assert ("A+B", 3, 5) in {(f.variant, f.first_line, f.with_line) for f in found}


class TestTheCapturesItReads:
    def test_every_public_codec_has_one(self) -> None:
        """A codec with no capture is a codec the search passes without
        having read a line for it."""
        found = tool.captures()
        assert set(list_public_codecs()) <= set(found)
        assert all(texts == sorted(texts, key=lambda item: len(item[1])) for texts in found.values())
