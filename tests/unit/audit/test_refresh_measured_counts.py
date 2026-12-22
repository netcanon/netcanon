"""Unit tests for ``tools/refresh_measured_counts.py``.

The script writes the counts a pair's notes give from a run of the
mesh; the cross-mesh guard (``tests/integration/test_cross_mesh_ci_guard.py``)
holds the committed YAMLs to its own run.  These pin how the script
writes: the digits and nothing else, a sentence that is untrue whatever
its numbers named and left as it was, and a sentence it cannot place
refused; and how many counts of cells each pair's notes give that no
sentence it reads holds.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[3]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, _ROOT / rel)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


tool = _load("refresh_measured_counts", "tools/refresh_measured_counts.py")


_YAML = (
    "meta:\r\n"
    "  certainty: medium\r\n"
    "per_field_expectation:\r\n"
    "  ntp_servers:\r\n"
    "    disposition: lossy\r\n"
    "    reason: >\r\n"
    "      A server the target cannot take is left out.  Measured over 6\r\n"
    "      cells: drifted on 2, preserved on 1, both sides empty on 3.\r\n"
    '  "vlans[].name":\r\n'
    "    disposition: unsupported\r\n"
    "    reason: >\r\n"
    "      NOT EXERCISED BY THIS CORPUS -- all 6 cells are empty on both\r\n"
    "      sides, so this disposition is not measured.\r\n"
)

_WHOLE = (
    "per_field_expectation:\r\n"
    '  "interfaces[].mtu":\r\n'
    "    disposition: good\r\n"
    "    note: >\r\n"
    "      Preserved on 3 of 8 cells. On 2 further cells the whole\r\n"
    "      `interfaces` list drifted at once (records added or dropped).\r\n"
)


def _run(**fields: dict[str, int]) -> dict[tuple[str, str, str], Counter]:
    return {("a_src", "b_tgt", f): Counter(c) for f, c in fields.items()}


def _refresh(text, live):
    return tool.refresh_text(text, "a_src", "b_tgt", live)


def test_only_the_digits_change():
    live = _run(
        ntp_servers={"drifted": 0, "preserved": 3, "trivially_preserved": 7},
        **{"vlans[].name": {"trivially_preserved": 10}},
    )
    new, moved, false = _refresh(_YAML, live)
    assert false == []
    assert moved == [
        "a_src__b_tgt ntp_servers: (6, 2, 1, 3) -> (10, 0, 3, 7)",
        "a_src__b_tgt vlans[].name: (6,) -> (10,)",
    ]
    assert new == (
        _YAML.replace("over 6\r\n", "over 10\r\n")
        .replace("drifted on 2, preserved on 1, both sides empty on 3",
                 "drifted on 0, preserved on 3, both sides empty on 7")
        .replace("all 6 cells", "all 10 cells")
    )


def test_a_text_that_agrees_is_left_as_it_is():
    live = _run(
        ntp_servers={"drifted": 2, "preserved": 1, "trivially_preserved": 3},
        **{"vlans[].name": {"trivially_preserved": 6}},
    )
    assert _refresh(_YAML, live) == (_YAML, [], [])


def test_every_cell_empty_is_not_rewritten_when_a_cell_is_not():
    live = _run(
        ntp_servers={"drifted": 2, "preserved": 1, "trivially_preserved": 3},
        **{"vlans[].name": {"preserved": 1, "trivially_preserved": 7}},
    )
    assert _refresh(_YAML, live) == (_YAML, [], [
        "a_src__b_tgt vlans[].name: 'all empty' says (6,); the run has 8"
        " cells, drifted on 0 (0 of the whole list), preserved on 1, both"
        " sides empty on 7"
    ])


def test_a_drift_of_the_whole_list_takes_its_numbers_and_its_word():
    live = _run(**{"interfaces[].mtu": {
        "drifted": 1, "STRUCTURAL_ONLY": 1, "preserved": 4,
        "trivially_preserved": 3,
    }})
    new, moved, false = _refresh(_WHOLE, live)
    assert false == []
    assert moved == ["a_src__b_tgt interfaces[].mtu: (3, 8, 2) -> (4, 8, 1)"]
    assert new == _WHOLE.replace(
        "Preserved on 3 of 8 cells. On 2 further cells",
        "Preserved on 4 of 8 cells. On 1 further cell",
    )


def test_the_noun_after_a_number_agrees_with_it():
    """"1 cell", "10 cells" -- but not before a plural verb, where "all 1
    cells are" stays as it is written."""
    text = (
        _YAML.replace("over 6\r\n      cells:", "over 1\r\n      cell:")
        .replace("drifted on 2, preserved on 1, both sides empty on 3",
                 "drifted on 0, preserved on 1, both sides empty on 0")
        .replace("all 6 cells", "all 1 cells")
    )
    live = _run(
        ntp_servers={"preserved": 4, "trivially_preserved": 6},
        **{"vlans[].name": {"trivially_preserved": 1}},
    )
    new, moved, false = _refresh(text, live)
    assert false == []
    assert moved == ["a_src__b_tgt ntp_servers: (1, 0, 1, 0) -> (10, 0, 4, 6)"]
    assert "Measured over 10\r\n      cells: drifted on 0, preserved on 4" in new
    assert "all 1 cells are empty" in new
    live = _run(
        ntp_servers={"preserved": 1},
        **{"vlans[].name": {"trivially_preserved": 1}},
    )
    stale = text.replace("over 1\r\n      cell:", "over 1\r\n      cells:")
    new, moved, false = _refresh(stale, live)
    assert (new, false) == (text, [])
    assert moved == ["a_src__b_tgt ntp_servers: 'cells' -> 'cell'"]


def test_a_drift_of_the_fields_own_is_not_the_whole_lists():
    """One of the two drifted cells is the field's own value: the sentence
    is untrue whatever its numbers."""
    live = _run(**{"interfaces[].mtu": {
        "drifted": 2, "STRUCTURAL_ONLY": 1, "preserved": 3,
        "trivially_preserved": 3,
    }})
    new, moved, false = _refresh(_WHOLE, live)
    assert (new, moved) == (_WHOLE, [])
    assert false == [
        "a_src__b_tgt interfaces[].mtu: 'further cells' says (3, 8, 2); the"
        " run has 8 cells, drifted on 2 (1 of the whole list), preserved on 3,"
        " both sides empty on 3"
    ]


def test_a_list_the_field_is_not_in_is_untrue():
    text = _WHOLE.replace("`interfaces`", "`vlans`")
    live = _run(**{"interfaces[].mtu": {
        "drifted": 2, "STRUCTURAL_ONLY": 2, "preserved": 3,
        "trivially_preserved": 3,
    }})
    new, moved, false = _refresh(text, live)
    assert (new, moved, len(false)) == (text, [], 1)


def test_no_cell_drifts_of_a_field_that_drifts_is_untrue():
    text = _WHOLE.replace(
        "Preserved on 3 of 8 cells. On 2 further cells the whole\r\n"
        "      `interfaces` list drifted at once (records added or dropped).",
        "Preserved on 8 of 8 cells; no cell drifts.",
    )
    live = _run(**{"interfaces[].mtu": {
        "drifted": 1, "STRUCTURAL_ONLY": 1, "preserved": 7,
    }})
    new, moved, false = _refresh(text, live)
    assert (new, moved) == (text, [])
    assert len(false) == 1
    assert "'no cell drifts' says (8, 8)" in false[0]


def test_on_the_other_leaves_no_cell_empty():
    text = _WHOLE.replace("On 2 further cells", "On the other 5")
    live = _run(**{"interfaces[].mtu": {
        "drifted": 4, "STRUCTURAL_ONLY": 4, "preserved": 3,
        "trivially_preserved": 1,
    }})
    new, moved, false = _refresh(text, live)
    assert (new, moved, len(false)) == (text, [], 1)
    live = _run(**{"interfaces[].mtu": {
        "drifted": 4, "STRUCTURAL_ONLY": 4, "preserved": 4,
    }})
    new, moved, false = _refresh(text, live)
    assert false == []
    assert moved == ["a_src__b_tgt interfaces[].mtu: (3, 8, 5) -> (4, 8, 4)"]


def _entries(**notes: str) -> str:
    return "per_field_expectation:\r\n" + "".join(
        f'  "{field}":\r\n    disposition: good\r\n    note: >\r\n      {note}\r\n'
        for field, note in notes.items()
    )


_ONE_COUNT = _entries(**{
    "hostname": "Preserved on 6 of 8 cells.",
    "snmp.contact": "Preserved on all 2 populated cells.",
    "snmp.location": "Drifts on 2 of 8 cells.",
    "snmp.v3_users": "Drifted on 2 committed cells that populate it.",
    "dns_servers": "Empty on all 8 cells.",
    "ntp_servers": "Not populated on this pair (0 of 8 cells).",
})


def test_a_sentence_of_one_count_takes_the_runs_numbers():
    """And its noun, and the verb after it, agree with the number."""
    live = _run(**{
        "hostname": {"preserved": 7, "trivially_preserved": 2},
        "snmp.contact": {"preserved": 3, "trivially_preserved": 6},
        "snmp.location": {"drifted": 1, "preserved": 2, "trivially_preserved": 6},
        "snmp.v3_users": {"drifted": 1, "trivially_preserved": 8},
        "dns_servers": {"trivially_preserved": 9},
        "ntp_servers": {"trivially_preserved": 9},
    })
    new, moved, false = _refresh(_ONE_COUNT, live)
    assert false == []
    assert len(moved) == 6
    assert new == (
        _ONE_COUNT.replace("6 of 8", "7 of 9")
        .replace("all 2 populated", "all 3 populated")
        .replace("Drifts on 2 of 8", "Drifts on 1 of 9")
        .replace("2 committed cells that populate", "1 committed cell that populates")
        .replace("all 8 cells", "all 9 cells")
        .replace("(0 of 8 cells)", "(0 of 9 cells)")
    )


@pytest.mark.parametrize(
    ("note", "counts"),
    [
        # "preserved" of a field preserved on none, "drifts" of one that
        # drifts on none, and "all" of a field some cell does not share.
        ("Preserved on 6 of 8 cells.", {"drifted": 8}),
        ("Drifts on 2 of 8 cells.", {"preserved": 8}),
        ("Preserved on all 8 cells.", {"drifted": 1, "preserved": 7}),
        ("Drifts on all 8 cells.", {"drifted": 7, "trivially_preserved": 1}),
        ("Empty on all 8 cells.", {"drifted": 1, "STRUCTURAL_ONLY": 1,
                                   "trivially_preserved": 7}),
        ("Preserved on all 2 populated cells.", {"drifted": 1, "preserved": 2,
                                                 "trivially_preserved": 5}),
        ("Drifted on 2 committed cells that populate it.",
         {"drifted": 2, "preserved": 1, "trivially_preserved": 5}),
        # "On all N cells <clause>" of a field preserved and drifted both.
        ("Preserved on all 2 cells that carry it.",
         {"drifted": 1, "preserved": 2, "trivially_preserved": 5}),
        ("Drifts on all 2 cells with bundles.",
         {"drifted": 2, "preserved": 1, "trivially_preserved": 5}),
    ],
)
def test_a_sentence_of_one_count_untrue_whatever_its_numbers_is_named(note, counts):
    text = _entries(**{"interfaces[].mtu": note})
    new, moved, false = _refresh(text, _run(**{"interfaces[].mtu": counts}))
    assert (new, moved, len(false)) == (text, [], 1)


@pytest.mark.parametrize(
    "note",
    [
        "Preserved on 3 of 5 cells that carry an SNMP block.",
        "Drifts on 2 of 5 cells which carry data for this field.",
        "Empty on all 3 cells carrying access VLANs.",
    ],
)
def test_a_count_of_some_cells_is_not_read(note):
    text = _entries(**{"interfaces[].mtu": note})
    live = _run(**{"interfaces[].mtu": {"drifted": 1, "preserved": 2,
                                        "trivially_preserved": 9}})
    assert _refresh(text, live) == (text, [], [])


def test_a_clause_after_all_n_cells_is_read_as_the_populated_cells():
    """"On all N cells that ..." takes the number of cells the field is
    populated on, whatever the clause says they carry."""
    text = _entries(**{
        "interfaces[].ipv6_addresses": "Preserved on all 4 cells that carry IPv6.",
        "interfaces[].lag_member_of": "Drifts on all 3 cells with bundles.",
    })
    live = _run(**{
        "interfaces[].ipv6_addresses": {"preserved": 3, "trivially_preserved": 6},
        "interfaces[].lag_member_of": {"drifted": 4, "trivially_preserved": 5},
    })
    new, moved, false = _refresh(text, live)
    assert false == []
    assert len(moved) == 2
    assert new == (
        text.replace("all 4 cells that", "all 3 cells that")
        .replace("all 3 cells with", "all 4 cells with")
    )


def test_a_comment_is_not_read_and_an_issue_number_is_no_comment():
    text = _entries(
        hostname="Kept since\r\n      #461 made it so.  Preserved on 6 of 8 cells."
    )
    text += "  # Preserved on 6 of 8 cells, as a comment.\r\n"
    live = _run(hostname={"preserved": 7, "trivially_preserved": 2})
    new, moved, false = _refresh(text, live)
    assert false == []
    assert new == text.replace("so.  Preserved on 6 of 8", "so.  Preserved on 7 of 9")


def test_no_two_sentences_of_the_committed_yamls_overlap():
    """The kinds keep apart: a sentence of one is never read as another."""
    for path in sorted(tool._EXPECTATIONS_DIR.glob("*.yaml")):
        tool._sentences(path.read_text(encoding="utf-8"))


def test_a_field_the_run_has_no_cell_of_is_refused():
    live = _run(ntp_servers={"trivially_preserved": 6})
    with pytest.raises(ValueError, match=r"vlans\[\]\.name: the run has no cell"):
        _refresh(_YAML, live)


def test_a_disposition_the_sentence_has_no_word_for_is_refused():
    with pytest.raises(ValueError, match="missing"):
        tool.run_numbers(Counter({"preserved": 1, "missing": 1}))


def test_the_guard_reads_the_same_kinds_of_sentence():
    """The guard writes its patterns out for itself; it must still know
    every kind of sentence this script writes, and no other."""
    guard = _load(
        "cross_mesh_ci_guard_kinds", "tests/integration/test_cross_mesh_ci_guard.py"
    )
    assert set(guard._COUNT_SENTENCES) == {shape.name for shape in tool.SHAPES}


def test_every_measured_over_sentence_is_read():
    """Every "Measured over" in the YAMLs is a sentence the script reads.

    A sentence written another way would be neither refreshed nor held by
    the guard.  The ones that give another kind of count ("Measured over
    the committed inputs: 15 accounts on 8 cells", in a note or in a
    comment of the file) are not of this form.
    """
    measured = next(s for s in tool.SHAPES if s.name == "measured").pattern
    another_kind = re.compile(r"Measured over[\s#]+the\b")
    unread = []
    for path in sorted(tool._EXPECTATIONS_DIR.glob("*.yaml")):
        text = path.read_text(encoding="utf-8")
        starts = {m.start() for m in measured.finditer(text)}
        i = text.find("Measured over")
        while i >= 0:
            if i not in starts and not another_kind.match(text, i):
                unread.append((path.name, text[i:i + 60].split("\n")[0]))
            i = text.find("Measured over", i + 1)
    assert unread == []


#: A count of the cells of one run, in a reference's title or the file's
#: comments: "(6 fixture cells)", "# Measured: 1 fixture cell, 0 render
#: errors, 0 re-parse errors.", "# Dispositions: {'good': 21, ...}".  The
#: script does not refresh them and the guard does not read them, so each
#: one was the count of the run the file was written from.  A line break
#: and the "#" of the next comment line may come between two words.
_A_PAST_RUNS_COUNT = re.compile(
    r"\d+(?:\s|\n#)+fixture(?:\s|\n#)+cells?\b"
    r"|\d+(?:\s|\n#)+(?:render|re-parse)(?:\s|\n#)+errors?\b"
    r"|Dispositions:\s*\{"
)


def test_no_title_or_comment_counts_the_cells_of_one_run():
    """The counts the files keep are the ones the script writes and the
    guard holds to the run; none other is written beside them."""
    found = []
    for path in sorted(tool._EXPECTATIONS_DIR.glob("*.yaml")):
        text = path.read_text(encoding="utf-8")
        found += [(path.name, m.group(0)) for m in _A_PAST_RUNS_COUNT.finditer(text)]
    assert found == []


@pytest.mark.parametrize(
    "text",
    [
        '      title: "VyOS -> OPNsense: measured canonical surface (13 fixture cells)"\n',
        "# Measured: 1 fixture cell, 0 render errors, 0 re-parse errors.\n",
        "# Dispositions: {'unsupported': 7, 'good': 21}\n",
        "# a pass over the committed corpus (6 fixture\n# cells, 0 render errors)\n",
    ],
)
def test_a_past_runs_count_is_found(text):
    assert _A_PAST_RUNS_COUNT.search(text)


#: How many counts of cells each pair's notes give in words of their
#: own (:func:`unread_counts`): a count that no sentence the script reads
#: holds, which nothing compares with a run.  Measured on the files as
#: they stood when this table was added.  Compared for equality, so that
#: a new one fails here, and so does one taken out until its number is
#: lowered.  Write a new count as a sentence the script reads; a number
#: raised here is a line of the diff for whoever reads it.
_UNREAD_COUNTS = {
    "arista_eos__aruba_aoscx": 3,
    "arista_eos__aruba_aoss": 1,
    "arista_eos__cisco_iosxr": 1,
    "arista_eos__cisco_nxos": 3,
    "arista_eos__dell_os10": 8,
    "arista_eos__fortigate_cli": 2,
    "arista_eos__juniper_junos": 1,
    "arista_eos__mikrotik_routeros": 2,
    "arista_eos__opnsense": 3,
    "arista_eos__vyos": 8,
    "aruba_aoscx__arista_eos": 4,
    "aruba_aoscx__aruba_aoss": 16,
    "aruba_aoscx__cisco_iosxe": 16,
    "aruba_aoscx__cisco_iosxe_cli": 5,
    "aruba_aoscx__cisco_iosxr": 9,
    "aruba_aoscx__cisco_nxos": 9,
    "aruba_aoscx__dell_os10": 8,
    "aruba_aoscx__fortigate_cli": 20,
    "aruba_aoscx__juniper_junos": 7,
    "aruba_aoscx__mikrotik_routeros": 10,
    "aruba_aoscx__opnsense": 16,
    "aruba_aoscx__vyos": 12,
    "aruba_aoss__arista_eos": 1,
    "aruba_aoss__aruba_aoscx": 8,
    "aruba_aoss__cisco_iosxe_cli": 1,
    "aruba_aoss__cisco_iosxr": 5,
    "aruba_aoss__cisco_nxos": 6,
    "aruba_aoss__dell_os10": 9,
    "aruba_aoss__fortigate_cli": 1,
    "aruba_aoss__juniper_junos": 5,
    "aruba_aoss__mikrotik_routeros": 1,
    "aruba_aoss__opnsense": 3,
    "aruba_aoss__vyos": 8,
    "cisco_iosxe__cisco_nxos": 1,
    "cisco_iosxe_cli__aruba_aoscx": 11,
    "cisco_iosxe_cli__aruba_aoss": 1,
    "cisco_iosxe_cli__cisco_iosxr": 5,
    "cisco_iosxe_cli__cisco_nxos": 12,
    "cisco_iosxe_cli__fortigate_cli": 1,
    "cisco_iosxe_cli__mikrotik_routeros": 1,
    "cisco_iosxe_cli__opnsense": 2,
    "cisco_iosxe_cli__vyos": 6,
    "cisco_iosxr__arista_eos": 6,
    "cisco_iosxr__aruba_aoscx": 4,
    "cisco_iosxr__aruba_aoss": 7,
    "cisco_iosxr__cisco_iosxe": 12,
    "cisco_iosxr__cisco_iosxe_cli": 11,
    "cisco_iosxr__cisco_nxos": 20,
    "cisco_iosxr__dell_os10": 2,
    "cisco_iosxr__fortigate_cli": 10,
    "cisco_iosxr__juniper_junos": 9,
    "cisco_iosxr__mikrotik_routeros": 17,
    "cisco_iosxr__opnsense": 9,
    "cisco_iosxr__vyos": 8,
    "cisco_nxos__arista_eos": 8,
    "cisco_nxos__aruba_aoscx": 12,
    "cisco_nxos__aruba_aoss": 12,
    "cisco_nxos__cisco_iosxe": 21,
    "cisco_nxos__cisco_iosxe_cli": 10,
    "cisco_nxos__cisco_iosxr": 15,
    "cisco_nxos__dell_os10": 6,
    "cisco_nxos__fortigate_cli": 12,
    "cisco_nxos__juniper_junos": 7,
    "cisco_nxos__mikrotik_routeros": 10,
    "cisco_nxos__opnsense": 15,
    "cisco_nxos__vyos": 12,
    "dell_os10__arista_eos": 2,
    "dell_os10__aruba_aoscx": 3,
    "dell_os10__aruba_aoss": 7,
    "dell_os10__cisco_iosxe": 6,
    "dell_os10__cisco_iosxe_cli": 1,
    "dell_os10__cisco_nxos": 1,
    "dell_os10__fortigate_cli": 10,
    "dell_os10__juniper_junos": 2,
    "dell_os10__mikrotik_routeros": 7,
    "dell_os10__opnsense": 6,
    "dell_os10__vyos": 4,
    "fortigate_cli__arista_eos": 1,
    "fortigate_cli__aruba_aoscx": 7,
    "fortigate_cli__aruba_aoss": 1,
    "fortigate_cli__cisco_iosxe_cli": 1,
    "fortigate_cli__cisco_iosxr": 4,
    "fortigate_cli__cisco_nxos": 14,
    "fortigate_cli__dell_os10": 3,
    "fortigate_cli__juniper_junos": 1,
    "fortigate_cli__mikrotik_routeros": 1,
    "fortigate_cli__opnsense": 1,
    "fortigate_cli__vyos": 10,
    "juniper_junos__arista_eos": 2,
    "juniper_junos__aruba_aoscx": 12,
    "juniper_junos__aruba_aoss": 1,
    "juniper_junos__cisco_iosxe": 1,
    "juniper_junos__cisco_iosxe_cli": 1,
    "juniper_junos__cisco_iosxr": 12,
    "juniper_junos__cisco_nxos": 24,
    "juniper_junos__dell_os10": 5,
    "juniper_junos__fortigate_cli": 2,
    "juniper_junos__mikrotik_routeros": 2,
    "juniper_junos__opnsense": 2,
    "juniper_junos__vyos": 15,
    "mikrotik_routeros__arista_eos": 2,
    "mikrotik_routeros__aruba_aoscx": 3,
    "mikrotik_routeros__aruba_aoss": 1,
    "mikrotik_routeros__cisco_iosxe_cli": 2,
    "mikrotik_routeros__cisco_iosxr": 7,
    "mikrotik_routeros__cisco_nxos": 5,
    "mikrotik_routeros__dell_os10": 4,
    "mikrotik_routeros__fortigate_cli": 2,
    "mikrotik_routeros__juniper_junos": 1,
    "mikrotik_routeros__opnsense": 1,
    "mikrotik_routeros__vyos": 9,
    "opnsense__arista_eos": 1,
    "opnsense__aruba_aoscx": 14,
    "opnsense__aruba_aoss": 1,
    "opnsense__cisco_iosxe_cli": 1,
    "opnsense__cisco_iosxr": 7,
    "opnsense__cisco_nxos": 9,
    "opnsense__dell_os10": 2,
    "opnsense__fortigate_cli": 1,
    "opnsense__juniper_junos": 1,
    "opnsense__mikrotik_routeros": 1,
    "opnsense__vyos": 7,
    "vyos__arista_eos": 13,
    "vyos__aruba_aoscx": 7,
    "vyos__aruba_aoss": 5,
    "vyos__cisco_iosxe": 19,
    "vyos__cisco_iosxe_cli": 10,
    "vyos__cisco_iosxr": 7,
    "vyos__cisco_nxos": 11,
    "vyos__dell_os10": 1,
    "vyos__fortigate_cli": 7,
    "vyos__juniper_junos": 12,
    "vyos__mikrotik_routeros": 6,
    "vyos__opnsense": 6,
}


def test_no_note_gives_a_new_count_of_cells_in_words_of_its_own():
    measured = {}
    listed = {}
    for path in sorted(tool._EXPECTATIONS_DIR.glob("*.yaml")):
        found = tool.unread_counts(path.read_text(encoding="utf-8"))
        if found:
            measured[path.stem] = len(found)
            listed[path.stem] = found
    rose = {
        pair: (n, _UNREAD_COUNTS.get(pair, 0))
        for pair, n in measured.items()
        if n > _UNREAD_COUNTS.get(pair, 0)
    }
    assert not rose, (
        "a note gives a count of cells that the script does not read, and"
        " nothing would say when a run moved it; write it as a sentence the"
        " script lists (pair: (counts now, pinned)): "
        + "; ".join(
            f"{pair} {counts}: {listed[pair]}" for pair, counts in sorted(rose.items())
        )
    )
    fell = {
        pair: (measured.get(pair, 0), pinned)
        for pair, pinned in _UNREAD_COUNTS.items()
        if measured.get(pair, 0) < pinned
    }
    assert not fell, f"lower the pins in _UNREAD_COUNTS (pair: (counts now, pinned)): {fell}"


def test_a_count_of_cells_in_words_of_its_own_is_found():
    text = _entries(**{
        "vlans[].name": (
            "STRUCTURAL_ONLY on the 4 cells with a VLAN and trivially empty"
            " on the\r\n      other 8."
        ),
        "interfaces[].mtu": "On 2 of 5 cells that carry data the list grows.",
        "hostname": "On those 7 populated cells it drifts; on 1 cell it does not.",
    })
    assert tool.unread_counts(text) == [
        ("vlans[].name", "4 cells"),
        ("interfaces[].mtu", "5 cells"),
        ("hostname", "7 populated cells"),
        ("hostname", "1 cell"),
    ]


@pytest.mark.parametrize(
    "note",
    [
        "Measured over 12 cells: drifted on 4, preserved on 0, both sides\r\n"
        "      empty on 8.",
        "Preserved on 5 of 8 cells; no cell drifts.",
        "Preserved on all 5 cells that populate it.",
        "Drifts on 2 of the 5 populated cells.",
        "Up to 0.8.2 a second cell arrived with no hostname.",
        "None of the 4 inputs has one.",
    ],
)
def test_a_count_the_script_reads_or_no_count_of_cells_is_not_found(note):
    assert tool.unread_counts(_entries(hostname=note)) == []


def test_a_count_of_cells_on_a_comment_line_is_not_found():
    text = _entries(hostname="Kept.") + "  # On 4 cells, as a comment.\r\n"
    assert tool.unread_counts(text) == []
