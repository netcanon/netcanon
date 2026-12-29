"""A VLAN the source has out of service is out of service in the output, or
the job says that it is not.

``state suspend`` (EOS, IOS-XE, NX-OS) and ``shutdown`` (AOS-CX, IOS-XE,
NX-OS) under a ``vlan`` line stop the VLAN's traffic.  No parser read
either, and the VLAN forwarded in every output, in jobs that said
``completed``.  The lines each output has are written out by hand here, and
read from its text by a reader of this module.
"""

from __future__ import annotations

import random
import re

import pytest

from netcanon.migration.codecs._vlan_service import (
    ServiceForms,
    rows_of_vlans_left_in_service,
    stated,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from netcanon.tools.sanitize import sanitize_text

_HEADS = {
    "arista_eos": "hostname sw1\n!\n",
    "cisco_iosxe_cli": "version 17.9\nhostname sw1\n!\n",
    "cisco_nxos": "hostname sw1\n",
    "aruba_aoscx": "!Version ArubaOS-CX FL.10.13.1000\nhostname sw1\n",
}
_SUSPEND, _SHUT = "state suspend", "shutdown"
#: The words each source has for it.
_WORDS = {
    "arista_eos": [_SUSPEND],
    "cisco_iosxe_cli": [_SUSPEND, _SHUT],
    "cisco_nxos": [_SUSPEND, _SHUT],
    "aruba_aoscx": [_SHUT],
}
_FORMS = [(source, word) for source, words in _WORDS.items() for word in words]
_NO_FORM = sorted(set(list_public_codecs()) - set(_WORDS))


def _job(source: str, target: str, body: str, vlan_map=None) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), _HEADS[source] + body,
        port_rename_map={}, vlan_rename_map=vlan_map or {},
    )


def _off(rendered: str) -> dict[int, list[str]]:
    """Id to the words an output takes the VLAN out of service with: the
    lines under each ``vlan`` line, up to the next line in column 0."""
    found: dict[int, list[str]] = {}
    here: list[int] = []
    for line in rendered.splitlines():
        if line and not line[0].isspace():
            header = re.fullmatch(r"vlan ([0-9]+)", line)
            here = [int(header[1])] if header else []
        elif line.strip() in (_SUSPEND, _SHUT):
            for vid in here:
                found.setdefault(vid, []).append(line.strip())
    return found


def _rows(job: MigrationJob) -> list[str]:
    return [row for row in job.dropped_tier3_sections if "out of service" in row]


def _review(job: MigrationJob) -> list[str]:
    return [line for line in job.rendered.splitlines() if "-- review: out of service" in line]


@pytest.mark.parametrize(("line", "note"), [
    ("state suspend", ("_suspended", True)),
    ("  State  Suspend ", ("_suspended", True)),
    ("state active", ("_suspended", False)),
    ("no state", ("_suspended", False)),
    ("no state suspend", ("_suspended", False)),
    ("default state", ("_suspended", False)),
    ("shutdown", ("_shut", True)),
    ("no shutdown", ("_shut", False)),
    ("default shutdown", ("_shut", False)),
    ("name shutdown", None),
    ("name state suspend", None),
    ("description shutdown", None),
    ("shutdown now", None),
    ("state suspend now", None),
    ("no shutdown now", None),
    ("state", None),
    ("", None),
])
def test_what_a_line_says(line, note):
    assert stated(line) == note


#: Source word for VLAN 20 -> what each target with a form has under it.
_WRITTEN = {
    ("arista_eos", _SUSPEND): {
        "arista_eos": [_SUSPEND], "cisco_iosxe_cli": [_SUSPEND],
        "cisco_nxos": [_SUSPEND], "aruba_aoscx": [_SHUT],
    },
    ("cisco_iosxe_cli", _SUSPEND): {
        "arista_eos": [_SUSPEND], "cisco_iosxe_cli": [_SUSPEND],
        "cisco_nxos": [_SUSPEND], "aruba_aoscx": [_SHUT],
    },
    ("cisco_iosxe_cli", _SHUT): {
        "arista_eos": [_SUSPEND], "cisco_iosxe_cli": [_SHUT],
        "cisco_nxos": [_SHUT], "aruba_aoscx": [_SHUT],
    },
    ("cisco_nxos", _SUSPEND): {
        "arista_eos": [_SUSPEND], "cisco_iosxe_cli": [_SUSPEND],
        "cisco_nxos": [_SUSPEND], "aruba_aoscx": [_SHUT],
    },
    ("cisco_nxos", _SHUT): {
        "arista_eos": [_SUSPEND], "cisco_iosxe_cli": [_SHUT],
        "cisco_nxos": [_SHUT], "aruba_aoscx": [_SHUT],
    },
    ("aruba_aoscx", _SHUT): {
        "arista_eos": [_SUSPEND], "cisco_iosxe_cli": [_SHUT],
        "cisco_nxos": [_SHUT], "aruba_aoscx": [_SHUT],
    },
}


def test_every_word_of_every_source_is_in_the_table():
    assert sorted(_WRITTEN) == sorted(_FORMS)


@pytest.mark.parametrize("target", sorted(_WORDS))
@pytest.mark.parametrize(("source", "word"), _FORMS)
def test_a_target_with_a_form_writes_it(source, word, target):
    job = _job(source, target, f"vlan 20\n    name A\n    {word}\nvlan 30\n    name B\n")
    assert job.status.value == "completed", job.error
    assert _off(job.rendered) == {20: _WRITTEN[source, word][target]}
    again = {v.id: (v.name, v._suspended, v._shut) for v in get_codec(target).parse(job.rendered).vlans}
    assert again[20][0] == "A" and any(again[20][1:])
    assert again[30] == ("B", False, False)


@pytest.mark.parametrize("target", _NO_FORM)
@pytest.mark.parametrize(("source", "word"), _FORMS)
def test_a_target_with_none_has_a_row_that_holds_the_job(source, word, target):
    job = _job(source, target, f"vlan 20\n    {word}\nvlan 30\n")
    assert _rows(job) == [
        f"vlan 20: out of service on the source (`{word}`), which is not translated: where the "
        "output has the VLAN it is in service; take it out of service by hand; the job is "
        "partial for this"
    ]
    assert job.status.value == "partial"
    assert "1 row(s) of what was not translated name them." in job.error
    assert "does not hold every interface" not in job.error
    assert not _rows(_job(source, target, "vlan 20\nvlan 30\n"))


@pytest.mark.parametrize("target", ["dell_os10", "aruba_aoss", "mikrotik_routeros"])
def test_only_that_row_makes_the_job_partial(target):
    assert _job("arista_eos", target, "vlan 20\n").status.value == "completed"


# -- two settings ----------------------------------------------------------

@pytest.mark.parametrize("source", ["cisco_iosxe_cli", "cisco_nxos"])
@pytest.mark.parametrize(("lines", "left"), [
    ([_SUSPEND, _SHUT], [_SUSPEND, _SHUT]),
    ([_SHUT, _SUSPEND], [_SUSPEND, _SHUT]),
    ([_SUSPEND, _SHUT, "no shutdown"], [_SUSPEND]),
    ([_SUSPEND, _SHUT, "state active"], [_SHUT]),
    ([_SUSPEND, "no shutdown"], [_SUSPEND]),
    ([_SHUT, "state active"], [_SHUT]),
    ([_SUSPEND, "state active"], []),
    ([_SHUT, "no shutdown"], []),
])
@pytest.mark.parametrize("met_again", [False, True])
def test_taking_one_back_does_not_lift_the_other(source, lines, left, met_again):
    between = "vlan 30\nvlan 20\n" if met_again else ""
    body = "vlan 20\n" + between.join(f"  {line}\n" for line in lines) + "vlan 30\n"
    job = _job(source, source, body)
    assert _off(job.rendered) == ({20: left} if left else {})
    row = _rows(_job(source, "dell_os10", body))
    assert len(row) == bool(left)
    if left:
        assert "(`" + "`, `".join(left) + "`)" in row[0]


def test_a_line_that_names_several_vlans():
    for source, word in _FORMS:
        job = _job(source, source, f"vlan 20-22,30\n    {word}\nvlan 21\n    no {word}\n")
        assert _off(job.rendered) == {20: [word], 22: [word], 30: [word]}, source


def test_a_line_outside_a_stanza_is_no_vlans():
    """Nor is an interface's ``shutdown``, or a name that has the words."""
    for source, word in _FORMS:
        port = {"aruba_aoscx": "1/1/5", "cisco_iosxe_cli": "GigabitEthernet1/0/5"}.get(
            source, "Ethernet1/5")
        job = _job(source, "dell_os10", (
            f"vlan 20\n    name {word}\ninterface {port}\n    shutdown\n    {word}\n"
        ))
        assert not _rows(job), source


# -- ids a platform is not known to take it for ----------------------------

#: Target, VLAN id -> the words it has for a source that states either;
#: ``None``: none, and a review line.
@pytest.mark.parametrize(("target", "vid", "suspended", "shut"), [
    ("arista_eos", 1, None, None),
    ("arista_eos", 2, _SUSPEND, _SUSPEND),
    ("arista_eos", 4094, _SUSPEND, _SUSPEND),
    ("aruba_aoscx", 1, None, None),
    ("aruba_aoscx", 2, _SHUT, _SHUT),
    ("aruba_aoscx", 4094, _SHUT, _SHUT),
    ("cisco_iosxe_cli", 1, None, None),
    ("cisco_iosxe_cli", 2, _SUSPEND, _SHUT),
    ("cisco_iosxe_cli", 1001, _SUSPEND, _SHUT),
    ("cisco_iosxe_cli", 1002, None, None),
    ("cisco_iosxe_cli", 1005, None, None),
    ("cisco_iosxe_cli", 1006, _SUSPEND, _SUSPEND),
    ("cisco_iosxe_cli", 4094, _SUSPEND, _SUSPEND),
    ("cisco_nxos", 1, None, None),
    ("cisco_nxos", 2, _SUSPEND, _SHUT),
    ("cisco_nxos", 1001, _SUSPEND, _SHUT),
    ("cisco_nxos", 1002, None, None),
    ("cisco_nxos", 4094, None, None),
])
def test_an_id_the_platform_is_not_known_to_take(target, vid, suspended, shut):
    for word, written in ((_SUSPEND, suspended), (_SHUT, shut)):
        source = next(s for s in _WORDS if word in _WORDS[s] and s != target)
        job = _job(source, target, f"vlan {vid}\n    {word}\nvlan 20\n")
        assert _off(job.rendered) == ({vid: [written]} if written else {})
        lines = _review(job)
        assert [line.split(" -- ")[0] for line in lines] == ([] if written else [f"! vlan {vid}"])
        assert job.status.value == ("completed" if written else "partial"), job.error
        assert [w for w in job.warnings if w.startswith(f"Review: vlan {vid} -- ")] == (
            [] if written else [f"Review: {lines[0][2:].replace('review: ', '')}."]
        )


@pytest.mark.parametrize(("source", "vid"), [
    ("aruba_aoscx", 1), ("cisco_nxos", 2000), ("arista_eos", 1), ("cisco_iosxe_cli", 1003),
])
def test_a_platforms_own_line_stays(source, vid):
    for word in _WORDS[source]:
        job = _job(source, source, f"vlan {vid}\n    {word}\n")
        assert _off(job.rendered) == {vid: [word]}
        assert not _review(job) and job.status.value == "completed"


def test_a_line_is_not_its_own_for_an_id_a_map_gave_it():
    job = _job("cisco_iosxe_cli", "cisco_iosxe_cli", "vlan 20\n shutdown\n", {20: 1006})
    assert _off(job.rendered) == {1006: [_SUSPEND]}
    job = _job("aruba_aoscx", "aruba_aoscx", "vlan 20\n    shutdown\n", {20: 1})
    assert _off(job.rendered) == {}
    assert len(_review(job)) == 1 and job.status.value == "partial"


def test_it_is_its_own_for_the_vlan_that_has_the_id():
    job = _job("cisco_iosxe_cli", "cisco_iosxe_cli", "vlan 20\nvlan 1002\n shutdown\n", {20: 1002})
    assert _off(job.rendered) == {1002: [_SHUT]} and not _review(job)


# -- IOS: `shutdown vlan <id>` ---------------------------------------------

@pytest.mark.parametrize(("body", "off"), [
    ("vlan 20\n!\nshutdown vlan 20\n", {20: [_SHUT]}),
    ("shutdown vlan 20\nvlan 20\n name A\n", {20: [_SHUT]}),
    ("shutdown vlan 40\n", {40: [_SHUT]}),
    ("vlan 20\n shutdown\nno shutdown vlan 20\n", {}),
    ("vlan 20\n state suspend\nno shutdown vlan 20\n", {20: [_SUSPEND]}),
    ("vlan 20\n!\nshutdown vlan 20 now\n", {}),
    ("vlan 20\n!\nshutdown vlan 5000\n", {}),
])
def test_the_global_form(body, off):
    assert _off(_job("cisco_iosxe_cli", "cisco_iosxe_cli", body).rendered) == off


def test_taking_back_one_that_is_not_there_makes_no_vlan():
    tree = get_codec("cisco_iosxe_cli").parse("hostname s\nno shutdown vlan 40\nshutdown vlan 0\n")
    assert not tree.vlans


@pytest.mark.parametrize(("source", "word"), _FORMS)
def test_a_sanitised_config_keeps_it(source, word):
    text = _HEADS[source] + f"vlan 20\n    {word}\nvlan 30\n"
    assert _off(sanitize_text(text, source).sanitized_text) == {20: [word]}


def test_two_vlans_of_one_name_on_junos():
    """The VLAN's other name and its state are two lines that both hold."""
    job = _job("arista_eos", "juniper_junos", "vlan 20\n name A\n state suspend\nvlan 30\n name A\n")
    assert "set vlans VLAN-20 vlan-id 20" in job.rendered
    assert "each of them is VLAN-<its id> here" in " ".join(job.warnings)
    assert [row.split(":")[0] for row in _rows(job)] == ["vlan 20"]


# -- a VLAN map ------------------------------------------------------------

def test_a_dropped_vlan_has_no_row():
    assert not _rows(_job("arista_eos", "dell_os10", "vlan 20\n state suspend\nvlan 30\n", {20: None}))


def test_a_renumbered_vlan_is_named_by_its_new_id():
    row, = _rows(_job("arista_eos", "dell_os10", "vlan 20\n state suspend\n", {20: 40}))
    assert row.startswith("vlan 40: ")


@pytest.mark.parametrize(("body", "vlan_map", "off"), [
    # The VLAN that has the id keeps its state, met first or last.
    ("vlan 20\n state suspend\nvlan 30\n", {20: 30}, False),
    ("vlan 20\nvlan 30\n state suspend\n", {20: 30}, True),
    ("vlan 30\n state suspend\nvlan 40\n", {40: 30}, True),
    ("vlan 30\nvlan 40\n state suspend\n", {40: 30}, False),
    # Neither has it: the first.
    ("vlan 20\n state suspend\nvlan 30\n", {20: 50, 30: 50}, True),
])
def test_two_vlans_made_one(body, vlan_map, off):
    job = _job("arista_eos", "arista_eos", body, vlan_map)
    assert bool(_off(job.rendered)) == off
    said = [w for w in job.warnings if "out of service and another is not" in w]
    assert len(said) == 1
    assert (" is out of service in the output; check it" in said[0]) == off
    same = body.replace("\nvlan", "\n state suspend\nvlan").replace(" state suspend\n state", " state")
    if not same.endswith("suspend\n"):
        same += " state suspend\n"
    job = _job("arista_eos", "arista_eos", same, vlan_map)
    assert len(_off(job.rendered)) == 1
    assert not [w for w in job.warnings if "another is not" in w]


# -- bounds, and every answer at once --------------------------------------

def test_the_rows_and_the_lines_are_bounded():
    vlans = get_codec("arista_eos").parse(
        "hostname s\n!\nvlan 1000-1299\n   state suspend\n!\nend\n").vlans
    rows = rows_of_vlans_left_in_service(vlans)
    assert len(rows) == 201 and "100 more VLANs" in rows[-1]
    assert all(row.endswith("the job is partial for this") for row in rows)
    lines = ServiceForms("aruba_aoscx", "X", {_SHUT: ((1, 2),)}).left_in(vlans, "")
    assert len(lines) == 201 and lines[-1].startswith("100 more VLANs -- review: ")


def test_any_config_onto_any_target():
    """Each VLAN that is out of service on the source is so in the output or
    is named, and no other one is either."""
    pick = random.Random(20261229)
    asked = 0
    for _ in range(150):
        source = pick.choice(sorted(_WORDS))
        state: dict[int, set[str]] = {}
        body = ""
        for _ in range(pick.randint(1, 6)):
            vid = pick.choice([1, 2, 20, 30, 1001, 1002, 1005, 1006, 2000, 4094])
            body += f"vlan {vid}\n"
            held = state.setdefault(vid, set())
            for _ in range(pick.randint(0, 3)):
                word = pick.choice(_WORDS[source])
                back = pick.random() < 0.4
                (held.discard if back else held.add)(word)
                body += f"    {'no ' if back else ''}{word}\n"
        target = pick.choice(list_public_codecs())
        job = _job(source, target, body)
        off = {vid for vid, held in state.items() if held}
        written = set(_off(job.rendered)) if target in _WORDS else set()
        named = {int(re.match(r"vlan ([0-9]+)", row)[1]) for row in _rows(job)}
        named |= {int(re.search(r"vlan ([0-9]+)", line)[1]) for line in _review(job)}
        assert written | named == off and not written & named, (source, target, body)
        assert not named or job.status.value == "partial"
        asked += len(off)
    assert asked > 100
