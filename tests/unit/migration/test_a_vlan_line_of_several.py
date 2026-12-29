"""A ``vlan`` line that names several VLANs declares each of them.

``vlan 20-22,30`` opens the stanza of four VLANs, and what stands below it
is said of each.  EOS and AOS-CX read no VLAN from such a line, IOS-XE the
first of it, and NX-OS dropped the name below it, in jobs that said
``completed``.  What each text declares is written out by hand here.
"""

from __future__ import annotations

import random
import re
from dataclasses import replace

import pytest

from netcanon.migration import limits as L
from netcanon.migration.codecs._vlan_stanzas import VLAN_LIST_RE, VlanStanzas
from netcanon.migration.codecs.base import ParseError
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

#: A config of each source with a place for its ``vlan`` lines, and an
#: access port of VLAN 21.
SOURCES = {
    "arista_eos": (
        "hostname sw1\n!\n{vlans}!\n"
        "interface Ethernet5\n   switchport access vlan 21\n!\nend\n"
    ),
    "cisco_iosxe_cli": (
        "hostname sw1\n!\n{vlans}!\n"
        "interface GigabitEthernet1/0/5\n switchport mode access\n"
        " switchport access vlan 21\n!\nend\n"
    ),
    "cisco_nxos": (
        "hostname sw1\n{vlans}\n"
        "interface Ethernet1/5\n  switchport\n  switchport access vlan 21\n"
    ),
    "aruba_aoscx": (
        "!Version ArubaOS-CX FL.10.13.1000\nhostname sw1\n{vlans}"
        "interface 1/1/5\n    no shutdown\n    no routing\n    vlan access 21\n"
    ),
}

every_source = pytest.mark.parametrize("source", sorted(SOURCES))


def _text(source: str, vlans: str) -> str:
    return SOURCES[source].format(vlans=vlans)


def _named(source: str, vlans: str) -> dict[int, str]:
    """Id to name of the VLANs *vlans* declares; one record an id."""
    records = get_codec(source).parse(_text(source, vlans)).vlans
    found = {vlan.id: vlan.name for vlan in records}
    assert len(found) == len(records), "a VLAN has two records"
    return found


def _job(source: str, vlans: str, target: str = "juniper_junos") -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), _text(source, vlans), port_rename_map={},
    )


def _list_rows(job: MigrationJob) -> list[str]:
    return [row for row in job.dropped_tier3_sections if "`vlan <list>`" in row]


@every_source
@pytest.mark.parametrize(
    ("vlans", "expected"),
    [
        ("vlan 21-23,30\n", {21: "", 22: "", 23: "", 30: ""}),
        ("vlan 21,30\n", {21: "", 30: ""}),
        ("vlan 21, 22 , 24 - 25\n", {21: "", 22: "", 24: "", 25: ""}),
        ("VLAN 21-22\n", {21: "", 22: ""}),
        ("vlan 21,21,20-22\n", {20: "", 21: "", 22: ""}),
        ("vlan 21-22\n   name staff\n", {21: "staff", 22: "staff"}),
        # A later stanza says something of the VLANs it names alone.
        ("vlan 20-22\n   name staff\nvlan 21\n   name lab\n", {20: "staff", 21: "lab", 22: "staff"}),
        ("vlan 21\n   name lab\nvlan 20-22\n   name staff\n", {20: "staff", 21: "staff", 22: "staff"}),
        # And one that names nothing takes no name away.
        ("vlan 21\n   name lab\nvlan 20-22\n", {20: "", 21: "lab", 22: ""}),
        ("vlan 20-22\n   name staff\nvlan 21\n", {20: "staff", 21: "staff", 22: "staff"}),
    ],
)
def test_each_vlan_of_the_line_is_declared(source: str, vlans: str, expected: dict[int, str]) -> None:
    assert _named(source, vlans) == expected
    job = _job(source, vlans, "cisco_iosxe_cli")
    assert not _list_rows(job)


@pytest.mark.parametrize("source", ["arista_eos", "cisco_iosxe_cli", "cisco_nxos"])
@pytest.mark.parametrize("name", ["", "   name staff\n"])
def test_one_id_no_switch_has_fails_the_parse(source: str, name: str) -> None:
    """With a name below it or none: NX-OS said nothing of one with none.
    (AOS-CX has a row for the line, ``test_what_no_reader_takes.py``.)"""
    with pytest.raises(ParseError):
        get_codec(source).parse(_text(source, "vlan 5000\n" + name))


def test_the_description_below_the_line_is_each_vlans() -> None:
    tree = get_codec("aruba_aoscx").parse(
        _text("aruba_aoscx", "vlan 21-22\n    name staff\n    description third floor\n"),
    )
    assert [(v.id, v.name, v.description) for v in tree.vlans] == [
        (21, "staff", "third floor"), (22, "staff", "third floor"),
    ]


@every_source
def test_the_vlans_are_in_the_output(source: str) -> None:
    """Every VLAN of the line is in a Junos output, and the port is in
    its own; no port names VLAN 22 or 30, so only the line declares
    them."""
    job = _job(source, "vlan 21-22,30\n")
    assert job.status.value == "completed", (job.error, job.warnings)
    declared = dict(re.findall(r"^set vlans (\S+) vlan-id (\d+)$", job.rendered or "", re.MULTILINE))
    assert sorted(declared.values()) == ["21", "22", "30"]
    members = re.findall(r"^set interfaces \S+ unit 0 .*vlan members (\S+)$", job.rendered or "", re.MULTILINE)
    assert [declared[name] for name in members] == ["21"]


@every_source
@pytest.mark.parametrize(
    ("vlans", "expected"),
    [
        ("vlan 24-22\n", {21}),            # a range that runs backwards
        ("vlan 0,22\n", {21, 22}),
        ("vlan 22,4095\n", {21, 22}),
        ("vlan 4093-4096\n", {21, 4093, 4094}),
        ("vlan 22,\n", {21, 22}),
        ("vlan 22,,23\n", {21, 22, 23}),
        ("vlan 22-\n", {21}),
        ("vlan 22,fakeword\n", {21, 22}),
        ("vlan 22,23 fakeword\n", {21, 22}),
        ("vlan 22,\u0662\u0663\n", {21, 22}),
        ("vlan 22,1-99999999999999\n", {21, 22}),
    ],
)
def test_a_part_that_is_no_vlan_holds_the_job(source: str, vlans: str, expected: set[int]) -> None:
    """The rest of the list is read, one row counts the parts that are
    not, and shows nothing of the text."""
    tree = get_codec(source).parse(_text(source, vlans))
    assert {vlan.id for vlan in tree.vlans} == expected
    job = _job(source, vlans, "arista_eos")
    assert job.status.value == "partial"
    rows = _list_rows(job)
    assert len(rows) == 1 and rows[0].startswith("vlan: 1 part(s) of"), rows
    assert "fake" not in rows[0]
    # The same config without the line is not held.
    assert _job(source, "vlan 22\n", "arista_eos").status.value == "completed"


@every_source
def test_the_parts_are_counted_in_one_row(source: str) -> None:
    job = _job(source, "vlan 4095,4096,22\nvlan 0-3,9-8\n", "arista_eos")
    assert [row.split(" part(s)")[0] for row in _list_rows(job)] == ["vlan: 4"]


@every_source
@pytest.mark.parametrize(
    "line",
    [
        "vlan internal order ascending range 1006-1199",
        "vlan internal allocation policy ascending",
        "vlan configuration 22,23",
        "vlan 22 vni 10022-10023",
        "vlan access-map 22,23",
    ],
)
def test_another_statement_is_no_list(source: str, line: str) -> None:
    assert VLAN_LIST_RE.match(line) is None
    assert 23 not in _named(source, line + "\n")
    assert not {1006, 1199} & set(_named(source, line + "\n"))


@every_source
def test_a_line_below_another_stanza_is_not_the_lists(source: str) -> None:
    """The stanza ends where the next line in column 0 begins."""
    assert _named(source, "vlan 21-22\nhostname sw2\n   name fake\n") == {21: "", 22: ""}


@every_source
def test_the_lines_below_belong_to_the_stanza_they_stand_in(source: str) -> None:
    """A ``vlan`` line between two interfaces ends the first, and the
    second ends it: a port's line below it is the port's, and a ``name``
    below a port is no VLAN's."""
    port = {
        "arista_eos": "interface Ethernet{n}\n", "cisco_iosxe_cli": "interface GigabitEthernet1/0/{n}\n",
        "cisco_nxos": "interface Ethernet1/{n}\n", "aruba_aoscx": "interface 1/1/{n}\n",
    }[source]
    text = (
        port.format(n=7) + "   description uplink\n"
        "vlan 21-22\n   name staff\n   description of-the-vlan\n"
        + port.format(n=8) + "   name fake\n"
    )
    tree = get_codec(source).parse(_text(source, text))
    assert {vlan.id: vlan.name for vlan in tree.vlans} == {21: "staff", 22: "staff"}
    assert [i.description for i in tree.interfaces if i.name.endswith("7")] == ["uplink"]


@every_source
def test_a_line_that_is_read_has_no_row(source: str) -> None:
    before = get_codec(source).parse(_text(source, "vlan 21\n")).dropped_tier3_sections
    assert get_codec(source).parse(_text(source, "vlan 21-22, 30\n")).dropped_tier3_sections == before


@every_source
def test_its_stanza_with_no_indentation_is_refused(source: str) -> None:
    """As the stanza of one VLAN is: a text that lost its indentation is
    not read as VLANs without their names."""
    for header in ("vlan 21", "vlan 21-22,30", "vlan 21-22, 30"):
        with pytest.raises(ParseError, match="indentation"):
            get_codec(source).parse(f"hostname sw1\n{header}\nname staff\n")


@every_source
def test_the_list_is_counted_before_it_is_made(source: str) -> None:
    """At the limit it is read; one past it, it is refused, and the
    count says the VLANs were not made first (``exact`` is the mark of a
    count of the finished tree)."""
    allowed = replace(L.STANDARD, vlan_ids=100)
    with L.limits_scope(allowed):
        tree = get_codec(source).parse(_text(source, "vlan 101-200\n"))
    assert {vlan.id for vlan in tree.vlans} == {21, *range(101, 201)}
    with L.limits_scope(allowed), pytest.raises(L.LimitExceeded) as refused:
        get_codec(source).parse(_text(source, "vlan 100-200\n"))
    assert (refused.value.kind, refused.value.exact) == ("vlan_ids", False)


def test_a_name_line_is_not_written_to_every_vlan() -> None:
    """What a stanza states is put on its VLANs once, at its end, so many
    ``name`` lines below a line of every VLAN are no product of the two."""
    written = 0

    class Counted(VlanStanzas):
        def close(self) -> None:
            nonlocal written
            written += len(self._open) if self._stated else 0
            super().close()

    vlans = Counted()
    assert vlans.opens_several("vlan 1-4094")
    for n in range(2_000):
        vlans.says("name", f"n{n}")
    vlans.close()
    assert written == 4_094
    assert {vlan.name for vlan in vlans.vlans} == {"n1999"}


@every_source
@pytest.mark.parametrize("seed", range(12))
def test_any_stanzas_give_what_is_said_last(source: str, seed: int) -> None:
    """Stanzas of one VLAN and of several, with and without a name, in any
    order: each VLAN has the last name said of it."""
    rng = random.Random(seed)
    lines: list[str] = []
    expected: dict[int, str] = {}
    for n in range(rng.randint(2, 8)):
        parts = []
        for _ in range(rng.randint(1, 3)):
            low = rng.randint(21, 40)
            high = min(low + rng.choice((0, 0, 1, 4)), 44)
            parts.append((low, high))
        lines.append("vlan " + ",".join(str(a) if a == b else f"{a}-{b}" for a, b in parts))
        ids = [vid for a, b in parts for vid in range(a, b + 1)]
        for vid in ids:
            expected.setdefault(vid, "")
        if rng.random() < 0.6:
            lines.append(f"   name n{n}")
            expected.update(dict.fromkeys(ids, f"n{n}"))
    expected.setdefault(21, "")
    assert _named(source, "\n".join(lines) + "\n") == expected
