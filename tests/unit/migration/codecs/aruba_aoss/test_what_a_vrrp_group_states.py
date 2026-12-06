"""What an AOS-S VRRP group states and the tree does not hold is said.

AOS-S nests a VRRP group in a VLAN (``vlan <id>`` then ``vrrp vrid
<n>``).  The parser reads the group's virtual address, priority,
``owner`` / ``backup``, preemption and plaintext authentication.  Up to
0.8.1 every other line of the group's body (an advertisement interval,
a preempt delay, a tracked port, another kind of authentication) was
skipped with nothing said, and a group whose body ended ``disable`` was
translated as running.

Now:

* each other line is said in a row of the job by its command word,
  with a few groups named and the rest counted, and no value;
* a group whose last ``enable`` or ``disable`` is ``disable`` is not
  in force on the switch: it is left out, and said in a left-out row;
* a group that states neither is translated, and a row says that
  whether the switch runs it is not established (the AOS-S renderer
  writes ``enable`` for every group, so its own output has no such
  row).

The rows are typed by hand.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.codecs.aruba_aoss import parse as aoss_parse
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

AOSS = "aruba_aoss"

TEXT = """hostname "sw"
router vrrp
   ipv4 enable
   exit
vlan 10
   name "a"
   ip address 192.0.2.2 255.255.255.0
   vrrp vrid 1
      virtual-ip-address 192.0.2.1
      priority 120
      advertise-interval 3
      preempt-delay-time 30
      authentication mode md5 "fakeKeyNotReal"
      enable
      exit
   vrrp vrid 2
      virtual-ip-address 192.0.2.5
      disable
      exit
   vrrp vrid 3
      virtual-ip-address 192.0.2.6
      exit
   exit
vlan 20
   name "b"
   ip address 198.51.100.2 255.255.255.0
   vrrp vrid 4
      virtual-ip-address 198.51.100.1
      enable
      disable
      exit
   vrrp vrid 5
      virtual-ip-address 198.51.100.7
      disable
      enable
      advertise-interval 2
      exit
   exit
"""

#: The groups the tree holds: the disabled ones (2 and 4) are not.
GROUPS = {
    ("Vlan10", 1): ["192.0.2.1"],
    ("Vlan10", 3): ["192.0.2.6"],
    ("Vlan20", 5): ["198.51.100.7"],
}

#: The virtual addresses of the groups the switch holds disabled.
DISABLED_VIPS = ("192.0.2.5", "198.51.100.1")

ROWS = [
    "disabled: vlan 10 vrrp vrid 2 (a VRRP instance the source holds "
    "disabled, so it backs up no address; not translated)",
    "disabled: vlan 20 vrrp vrid 4 (a VRRP instance the source holds "
    "disabled, so it backs up no address; not translated)",
    "vrrp vrid ... advertise-interval: 2 group(s) (vlan 10 vrrp vrid 1, "
    "vlan 20 vrrp vrid 5) state a line the tree does not hold; not "
    "translated",
    "vrrp vrid ... preempt-delay-time: 1 group(s) (vlan 10 vrrp vrid 1) "
    "state a line the tree does not hold; not translated",
    "vrrp vrid ... authentication: 1 group(s) (vlan 10 vrrp vrid 1) state "
    "a line the tree does not hold; not translated",
    "vrrp vrid ... with no enable: 1 group(s) (vlan 10 vrrp vrid 3) state "
    "neither enable nor disable; whether the source runs such a group is "
    "not established, and each is translated as running",
]


def _vrrp_rows(rows: list[str]) -> list[str]:
    return [r for r in rows if "vrrp vrid" in r]


def _groups(text: str) -> dict[tuple[str, int], list[str]]:
    tree = get_codec(AOSS).parse(text)
    return {
        (iface.name, group.group_id): group.virtual_ips
        for iface in tree.interfaces for group in iface.vrrp_groups
    }


class TestTheParser:
    def test_the_groups_in_force_are_read(self) -> None:
        assert _groups(TEXT) == GROUPS

    def test_what_is_not_held_is_said(self) -> None:
        rows = get_codec(AOSS).parse(TEXT).dropped_tier3_sections
        assert _vrrp_rows(rows) == ROWS

    def test_a_disabled_group_is_a_left_out_row(self) -> None:
        rows = _vrrp_rows(get_codec(AOSS).parse(TEXT).dropped_tier3_sections)
        assert [r for r in rows if is_left_out_row(r)] == ROWS[:2]

    def test_no_row_shows_a_value(self) -> None:
        for row in _vrrp_rows(get_codec(AOSS).parse(TEXT).dropped_tier3_sections):
            assert "fakeKeyNotReal" not in row
            assert not re.search(r"\b\d+\.\d+\.\d+\.\d+\b", row)

    def test_a_line_that_begins_with_no_word_is_counted_not_shown(self) -> None:
        text = TEXT.replace("      preempt-delay-time 30\n", '      "fakeKeyNotReal"\n')
        rows = _vrrp_rows(get_codec(AOSS).parse(text).dropped_tier3_sections)
        assert (
            "vrrp vrid ... a line: 1 group(s) (vlan 10 vrrp vrid 1) state a "
            "line the tree does not hold; not translated"
        ) in rows
        assert not [r for r in rows if "fakeKeyNotReal" in r]

    def test_a_group_of_enable_and_lines_read_says_nothing(self) -> None:
        text = (
            "router vrrp\n"
            "   ipv4 enable\n"
            "   exit\n"
            "vlan 10\n"
            "   ip address 192.0.2.2 255.255.255.0\n"
            "   vrrp vrid 1\n"
            "      virtual-ip-address 192.0.2.1\n"
            "      priority 120\n"
            "      preempt\n"
            "      enable\n"
            "      exit\n"
            "   exit\n"
        )
        assert _vrrp_rows(get_codec(AOSS).parse(text).dropped_tier3_sections) == []
        assert _groups(text) == {("Vlan10", 1): ["192.0.2.1"]}


class TestThroughThePipeline:
    @pytest.mark.parametrize("target", list_public_codecs())
    def test_the_job_says_it_and_writes_no_disabled_group(self, target: str) -> None:
        job = run_plan_with_checked_names(
            get_codec(AOSS), get_codec(target), TEXT, port_rename_map={},
        )
        for row in ROWS:
            assert row in job.dropped_tier3_sections, (target, row)
        for vip in DISABLED_VIPS:
            assert not re.search(rf"(?<![\d.]){re.escape(vip)}(?![\d.])", job.rendered), (
                target, vip,
            )

    def test_the_output_of_aos_s_states_enable_and_says_nothing(self) -> None:
        """The AOS-S renderer writes ``enable`` for every group it
        writes, so what it wrote is read with no VRRP row."""
        job = run_plan_with_checked_names(
            get_codec(AOSS), get_codec(AOSS), TEXT, port_rename_map={},
        )
        again = get_codec(AOSS).parse(job.rendered)
        assert _vrrp_rows(again.dropped_tier3_sections) == []
        assert _groups(job.rendered) == GROUPS


class TestTheChecksCanFail:
    def test_a_parser_that_says_no_line(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(aoss_parse._VrrpBody, "unread", lambda self, stripped, where: None)
        with pytest.raises(AssertionError):
            TestTheParser().test_what_is_not_held_is_said()

    def test_a_parser_that_keeps_a_disabled_group(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(aoss_parse._VrrpBody, "left_out_here", lambda self, where: False)
        with pytest.raises(AssertionError):
            TestTheParser().test_the_groups_in_force_are_read()
        with pytest.raises(AssertionError):
            TestThroughThePipeline().test_the_job_says_it_and_writes_no_disabled_group(
                "arista_eos",
            )

    def test_a_parser_that_takes_the_first_word_not_the_last(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        real = aoss_parse._VrrpBody.ended

        def first_word(self: aoss_parse._VrrpBody, where: str, state: str) -> None:
            real(self, where, "disable" if where.endswith("vrid 5") else state)

        monkeypatch.setattr(aoss_parse._VrrpBody, "ended", first_word)
        with pytest.raises(AssertionError):
            TestTheParser().test_the_groups_in_force_are_read()
