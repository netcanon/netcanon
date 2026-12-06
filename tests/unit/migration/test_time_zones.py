"""A device's time zone, read and written by its name in the tz database.

``CanonicalIntent.timezone`` was a field no codec read or wrote: every
codec declared ``/system/timezone`` unsupported, and the zone of every
committed input that states one was in no output.  The codecs of
``WIRED`` now read the zone their platform states and write it in
their own grammar (:mod:`netcanon.migration._time_zones`); the others
still declare the path unsupported, so a job onto them from a config
that states a zone is ``partial`` and says why.

Each form below is typed by hand with the name the tree holds, and each
target's line with the text a reader of the test's own finds in the
output.  Neither side is the oracle for the other: the reader does not
ask the codec, and the forms do not ask the module.  The zone of every
committed input of a wired codec is read back from every wired codec.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration import _time_zones as tz
from netcanon.migration.canonical.intent import CanonicalIntent
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.fixture_dirs import DIR_TO_CODEC_NAME
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_PUBLIC = list_public_codecs()
_REAL = Path(__file__).resolve().parents[2] / "fixtures" / "real"
_NOT_A_CAPTURE = {".md", ".json", ".yaml", ".yml", ".py"}
_PATH = "/system/timezone"

#: The codecs that read and write a zone.  Compared for equality with
#: what the capability matrices declare.
WIRED = frozenset({
    "arista_eos", "aruba_aoscx", "aruba_aoss", "cisco_iosxe", "cisco_iosxe_cli",
    "cisco_iosxr", "cisco_nxos", "dell_os10",
    "fortigate_cli", "juniper_junos", "mikrotik_routeros", "opnsense",
    "vyos",
})

#: The wired codecs that state a zone as an offset from UTC and take no
#: name: they read and write UTC and the ``Etc/GMT`` names, and are
#: given any other name as a review line that holds the job.
OFFSETS_ONLY = frozenset({
    "aruba_aoss", "cisco_iosxe", "cisco_iosxe_cli", "cisco_nxos",
})

#: How each of those writes the review line for a name it does not
#: take: its comment mark, the command, and the mark of the review
#: (in an XML comment no ``--`` is written).
_REVIEWED = {
    "aruba_aoss": "; time timezone -- review:",
    "cisco_iosxe": "<!-- clock timezone - - review:",
    "cisco_iosxe_cli": "! clock timezone -- review:",
    "cisco_nxos": "! clock timezone -- review:",
}


# --------------------------------------------------------------------------
# The name, by its shape.
# --------------------------------------------------------------------------

#: written -> the tree's name, typed by hand.
NAMES = {
    "Europe/Berlin": "Europe/Berlin",
    "America/Argentina/Buenos_Aires": "America/Argentina/Buenos_Aires",
    "America/Port-au-Prince": "America/Port-au-Prince",
    "US/Pacific": "US/Pacific",
    "Etc/GMT+5": "Etc/GMT+5",
    "Etc/GMT-14": "Etc/GMT-14",
    "Etc/GMT+12": "Etc/GMT+12",
    "Etc/GMT": "Etc/GMT",
    "UTC": "UTC",
    "Etc/UTC": "UTC",
    "Etc/UCT": "UTC",
    "Universal": "UTC",
    "Zulu": "UTC",
    "GMT": "GMT",
    "EST5EDT": "EST5EDT",
    "WET": "WET",
    "NZ-CHAT": "NZ-CHAT",
}

#: Values that are not a name of the tz database, by their shape.
NOT_NAMES = [
    "", "PDT", "CEST", "04", "manual", "utc", "europe/berlin",
    "Europe Berlin", 'Europe/"Berlin"', "Europe/", "Europe/Berlin/a/b",
    "Mars/Olympus", "Etc/GMT+13", "Etc/GMT-15", "Etc/Foo",
    "Europe/Berlin\n", "Europe/Berlin;", "Europe/" + "a" * 70,
]


@pytest.mark.parametrize("written", sorted(NAMES))
def test_a_name_of_the_database_is_read(written: str) -> None:
    assert tz.zone_name(written) == NAMES[written]


@pytest.mark.parametrize("written", NOT_NAMES)
def test_any_other_value_is_not(written: str) -> None:
    assert tz.zone_name(written) is None


#: AOS-CX's lower case -> the tree's name, typed by hand: names whose
#: case no rule gives back among them.
AOSCX_NAMES = {
    "america/los_angeles": "America/Los_Angeles",
    "america/argentina/buenos_aires": "America/Argentina/Buenos_Aires",
    "america/port-au-prince": "America/Port-au-Prince",
    "africa/dar_es_salaam": "Africa/Dar_es_Salaam",
    "antarctica/dumontdurville": "Antarctica/DumontDUrville",
    "antarctica/mcmurdo": "Antarctica/McMurdo",
    "australia/nsw": "Australia/NSW",
    "us/pacific": "US/Pacific",
    "us/east-indiana": "US/East-Indiana",
    "etc/gmt+5": "Etc/GMT+5",
    "etc/gmt-14": "Etc/GMT-14",
    "etc/utc": "UTC",
    "utc": "UTC",
    "zulu": "UTC",
    "est5edt": "EST5EDT",
    "nz-chat": "NZ-CHAT",
    "gb-eire": "GB-Eire",
    "cet": "CET",
    # A value with a capital letter is read as it stands.
    "Europe/Berlin": "Europe/Berlin",
}

#: AOS-CX values that are not a name of the tz database.
AOSCX_NOT_NAMES = [
    "", "pdt", "cest", "europe berlin", "europe/", "mars/olympus",
    "etc/gmt+13", "etc/foo", "europe/berlin/a/b", "europe/" + "a" * 70,
]


@pytest.mark.parametrize("written", sorted(AOSCX_NAMES))
def test_an_aoscx_name_is_given_back_its_case(written: str) -> None:
    assert tz.aoscx_zone(written) == AOSCX_NAMES[written]


@pytest.mark.parametrize("written", AOSCX_NOT_NAMES)
def test_any_other_aoscx_value_is_not(written: str) -> None:
    assert tz.aoscx_zone(written) is None


def test_every_name_of_the_database_is_given_back_its_case() -> None:
    """The rule and the names held whole, against the tz database of
    the machine that runs the test (the ``tzdata`` package of the dev
    extras, or the system's): every name the module reads by its shape
    is read back from its lower case, and every name held whole is a
    name of the database."""
    import zoneinfo

    names = zoneinfo.available_timezones()
    assert names, "no tz database here: install the dev extras (tzdata)"
    asked = 0
    for name in sorted(names):
        tree_name = tz.zone_name(name)
        if tree_name is None:
            continue
        assert tz.aoscx_zone(name.lower()) == tree_name, name
        asked += 1
    assert asked
    assert names >= tz.MIXED_CASE_ZONES
    assert tz.aoscx_written("America/Port-au-Prince") == "america/port-au-prince"


#: Junos's own forms -> the tree's name: GMT and an offset is the
#: database's Etc/GMT of the same sign, from -14 to +12.
JUNOS_NAMES = {
    "GMT+5": "Etc/GMT+5",
    "GMT-05": "Etc/GMT-5",
    "GMT-14": "Etc/GMT-14",
    "GMT+12": "Etc/GMT+12",
    "GMT+0": "GMT+0",
    "GMT-0": "GMT-0",
    "GMT": "GMT",
    "Europe/Berlin": "Europe/Berlin",
    "UTC": "UTC",
}
JUNOS_NOT_NAMES = ["GMT+13", "GMT-15", "GMT+100", "GMT5", "PDT", "WEST"]


@pytest.mark.parametrize("written", sorted(JUNOS_NAMES))
def test_a_junos_offset_is_the_database_s_own(written: str) -> None:
    assert tz.junos_zone(written) == JUNOS_NAMES[written]


@pytest.mark.parametrize("written", JUNOS_NOT_NAMES)
def test_an_offset_junos_does_not_take_is_not_read(written: str) -> None:
    assert tz.junos_zone(written) is None


@pytest.mark.parametrize(("name", "written"), [
    ("Etc/GMT+5", "GMT+5"), ("Etc/GMT-14", "GMT-14"), ("Etc/GMT", "Etc/GMT"),
    ("Europe/Berlin", "Europe/Berlin"), ("UTC", "UTC"),
])
def test_junos_writes_an_offset_as_its_own(name: str, written: str) -> None:
    assert tz.junos_written(name) == written
    assert tz.junos_zone(written) == name


#: An offset as ``clock timezone <label> <hours> <minutes>`` writes it
#: (hours east of UTC) -> the tree's name, typed by hand: the database's
#: Etc names have the other sign, and run from Etc/GMT-14 to Etc/GMT+12.
OFFSETS = {
    ("-5", "0"): "Etc/GMT+5",
    ("-05", "00"): "Etc/GMT+5",
    ("5", "0"): "Etc/GMT-5",
    ("+5", "0"): "Etc/GMT-5",
    ("14", "0"): "Etc/GMT-14",
    ("-12", "0"): "Etc/GMT+12",
    ("0", "0"): "UTC",
    ("-0", "0"): "UTC",
}
#: Offsets no name of the database is: minutes, hours past the Etc
#: names, and text that is no number.
NOT_OFFSETS = [
    ("5", "30"), ("-3", "30"), ("15", "0"), ("-13", "0"), ("23", "0"),
    ("5", "60"), ("five", "0"), ("5", ""), ("", "0"), ("100", "0"), ("5", "000"),
]


@pytest.mark.parametrize(("hours", "minutes"), sorted(OFFSETS))
def test_an_offset_is_the_database_s_etc_name(hours: str, minutes: str) -> None:
    assert tz.offset_zone(hours, minutes) == OFFSETS[(hours, minutes)]


@pytest.mark.parametrize(("hours", "minutes"), NOT_OFFSETS)
def test_an_offset_no_name_holds_is_not_read(hours: str, minutes: str) -> None:
    assert tz.offset_zone(hours, minutes) is None


@pytest.mark.parametrize(("name", "hours"), [
    ("UTC", 0), ("Etc/GMT+5", -5), ("Etc/GMT-14", 14), ("Etc/GMT+12", -12),
    ("Europe/Berlin", None), ("GMT", None), ("Etc/GMT", None), ("Etc/GMT+0", None),
    ("Etc/GMT+13", None), ("EST", None),
])
def test_the_offset_of_a_name(name: str, hours: int | None) -> None:
    assert tz.utc_offset_of(name) == hours
    if hours is not None:
        assert tz.offset_zone(str(hours), "0") == name


@pytest.mark.parametrize(("name", "written"), [
    ("UTC", "Etc/UTC"), ("Europe/Berlin", "Europe/Berlin"), ("GMT", "GMT"),
])
def test_opnsense_writes_utc_as_its_default(name: str, written: str) -> None:
    assert tz.opnsense_written(name) == written
    assert tz.zone_name(written) == name


# --------------------------------------------------------------------------
# Each source's forms, typed by hand.
# --------------------------------------------------------------------------

_JUNOS_SET = "set system host-name r1\nset system time-zone {}\n"
_JUNOS_BLOCK = "system {{\n    host-name r1;\n    time-zone {};\n}}\n"
_VYOS_BLOCK = "system {{\n    host-name r1\n    time-zone {}\n}}\n"
_VYOS_SET = "set system host-name r1\nset system time-zone {}\n"
_OPN = (
    "<?xml version=\"1.0\"?>\n<opnsense>\n  <system>\n"
    "    <hostname>r1</hostname>\n    <timezone>{}</timezone>\n"
    "  </system>\n</opnsense>\n"
)
_ROS = (
    "/system identity\nset name=r1\n/system clock\n"
    "set time-zone-autodetect=no time-zone-name={}\n"
)
_FGT = (
    "config system global\n    set hostname \"r1\"\n"
    "    set timezone {}\nend\n"
)
_EOS = "hostname r1\n!\nclock timezone {}\n!\n"
_AOSCX = "hostname r1\nclock timezone {}\n"
_OS10 = "hostname r1\nclock timezone {}\n!\n"
_IOS = "hostname r1\n!\nclock timezone {}\n!\n"
_SUMMER = "clock summer-time EDT recurring\n"
_AOSS = 'hostname "r1"\ntime timezone {}\n'
#: A NETCONF document of one interface and the native ``clock``
#: container, whose body is the format's argument.
_XE = (
    '<data xmlns="urn:ietf:params:xml:ns:netconf:base:1.0">'
    '<interfaces xmlns="http://openconfig.net/yang/interfaces">'
    "<interface><name>GigabitEthernet1</name>"
    "<config><name>GigabitEthernet1</name></config></interface>"
    "</interfaces>"
    '<native xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-native">'
    "<clock>{}</clock></native></data>"
)


def _xe_zone(label: str, hours: str, minutes: str | None = None) -> str:
    """A native ``<timezone>`` of *label*, *hours* and *minutes*."""
    body = f"<zone>{label}</zone><hours>{hours}</hours>"
    if minutes is not None:
        body += f"<minutes>{minutes}</minutes>"
    return f"<timezone>{body}</timezone>"


_XE_SUMMER = "<summer-time><zone>EDT</zone><recurring/></summer-time>"
_DAYLIGHT = "time daylight-time-rule continental-us-and-canada\n"

#: (codec, the text, the tree's name).
SOURCES = [
    ("juniper_junos", _JUNOS_SET.format("Europe/Berlin"), "Europe/Berlin"),
    ("juniper_junos", _JUNOS_SET.format('"America/New_York"'), "America/New_York"),
    ("juniper_junos", _JUNOS_SET.format("GMT+5"), "Etc/GMT+5"),
    ("juniper_junos", _JUNOS_BLOCK.format("Europe/Berlin"), "Europe/Berlin"),
    ("juniper_junos", _JUNOS_SET.format("UTC"), "UTC"),
    ("vyos", _VYOS_BLOCK.format('"Europe/Berlin"'), "Europe/Berlin"),
    ("vyos", _VYOS_BLOCK.format("UTC"), "UTC"),
    ("vyos", _VYOS_SET.format("Europe/Berlin"), "Europe/Berlin"),
    ("opnsense", _OPN.format("Europe/Berlin"), "Europe/Berlin"),
    ("opnsense", _OPN.format("Etc/UTC"), "UTC"),
    ("mikrotik_routeros", _ROS.format("Europe/Berlin"), "Europe/Berlin"),
    ("mikrotik_routeros", _ROS.format("UTC"), "UTC"),
    ("fortigate_cli", _FGT.format('"Europe/Berlin"'), "Europe/Berlin"),
    ("fortigate_cli", _FGT.format('"UTC"'), "UTC"),
    ("arista_eos", _EOS.format("Europe/Berlin"), "Europe/Berlin"),
    ("arista_eos", _EOS.format("US/Pacific"), "US/Pacific"),
    ("arista_eos", _EOS.format("UTC"), "UTC"),
    ("dell_os10", _OS10.format("standard-timezone Europe/Berlin"), "Europe/Berlin"),
    ("dell_os10", _OS10.format("EST -5 0"), "Etc/GMT+5"),
    ("dell_os10", _OS10.format("UTC 0 0"), "UTC"),
    ("dell_os10", _OS10.format("GMT 0 0"), "UTC"),
    ("dell_os10", _OS10.format("standard-timezone Etc/UTC"), "UTC"),
    ("cisco_iosxe_cli", _IOS.format("EST -5 0"), "Etc/GMT+5"),
    ("cisco_iosxe_cli", _IOS.format("EST -5"), "Etc/GMT+5"),
    ("cisco_iosxe_cli", _IOS.format("UTC 0 0"), "UTC"),
    ("cisco_iosxe_cli", _IOS.format("NZST 12 0"), "Etc/GMT-12"),
    ("cisco_nxos", _IOS.format("EST -5 0"), "Etc/GMT+5"),
    ("cisco_nxos", _IOS.format("UTC 0 0"), "UTC"),
    # IOS-XE over NETCONF: the native leaves, the label not read (a
    # label with a space in it included).
    ("cisco_iosxe", _XE.format(_xe_zone("UTC", "0", "0")), "UTC"),
    ("cisco_iosxe", _XE.format(_xe_zone("NZST", "12", "0")), "Etc/GMT-12"),
    ("cisco_iosxe", _XE.format(_xe_zone("Central European", "1", "0")), "Etc/GMT-1"),
    ("cisco_iosxe", _XE.format(_xe_zone("EST", "-5")), "Etc/GMT+5"),
    ("cisco_iosxe", _XE.format(_xe_zone("EST", "-5", "0")), "Etc/GMT+5"),
    # IOS XR 7.x: a label and a region; 32-bit IOS XR: an offset.
    ("cisco_iosxr", _IOS.format("CET Europe/Berlin"), "Europe/Berlin"),
    ("cisco_iosxr", _IOS.format("IST Asia/Calcutta"), "Asia/Calcutta"),
    ("cisco_iosxr", _IOS.format("PST8PDT PST8PDT"), "PST8PDT"),
    ("cisco_iosxr", _IOS.format("UTC UTC"), "UTC"),
    ("cisco_iosxr", _IOS.format("PST -8"), "Etc/GMT+8"),
    ("cisco_iosxr", _IOS.format("EST -5 0"), "Etc/GMT+5"),
    ("cisco_iosxr", _IOS.format("UTC 0"), "UTC"),
    ("aruba_aoscx", _AOSCX.format("europe/berlin"), "Europe/Berlin"),
    ("aruba_aoscx", _AOSCX.format("america/los_angeles"), "America/Los_Angeles"),
    ("aruba_aoscx", _AOSCX.format("us/pacific"), "US/Pacific"),
    ("aruba_aoscx", _AOSCX.format("america/port-au-prince"), "America/Port-au-Prince"),
    ("aruba_aoscx", _AOSCX.format("etc/gmt+5"), "Etc/GMT+5"),
    ("aruba_aoscx", _AOSCX.format("utc"), "UTC"),
    ("aruba_aoss", _AOSS.format("-300"), "Etc/GMT+5"),
    ("aruba_aoss", _AOSS.format("0"), "UTC"),
    ("aruba_aoss", _AOSS.format("720"), "Etc/GMT-12"),
    ("aruba_aoss", _AOSS.format("+60"), "Etc/GMT-1"),
]


def _ids(rows: list) -> list[str]:
    return [f"{r[0]}-{i}" for i, r in enumerate(rows)]


def _zone_rows(tree: CanonicalIntent) -> list[str]:
    return [
        r for r in tree.dropped_tier3_sections
        if "time zone" in r or "time-zone-autodetect" in r
    ]


@pytest.mark.parametrize(("codec", "text", "name"), SOURCES, ids=_ids(SOURCES))
def test_each_source_reads_its_zone(codec: str, text: str, name: str) -> None:
    tree = get_codec(codec).parse(text)
    assert tree.timezone == name
    assert _zone_rows(tree) == []


#: (codec, a text that states a zone in a form not read, a word of the
#: row): the tree holds no zone, and one row says so.
UNREAD = [
    ("juniper_junos", _JUNOS_SET.format("PDT"), "nor GMT and an offset Junos takes"),
    ("juniper_junos", _JUNOS_SET.format("GMT+13"), "nor GMT and an offset Junos takes"),
    ("vyos", _VYOS_BLOCK.format("PDT"), "not a name of the tz database"),
    ("opnsense", _OPN.format("Mars/Olympus"), "not a name of the tz database"),
    ("mikrotik_routeros", _ROS.format("manual"), "/system clock manual"),
    ("mikrotik_routeros", _ROS.format("PDT"), "not a name of the tz database"),
    ("fortigate_cli", _FGT.format("04"), "before FortiOS 7.4.2"),
    ("fortigate_cli", _FGT.format('"Mars/Olympus"'), "not a name of the tz database"),
    ("arista_eos", _EOS.format("PDT"), "not a name of the tz database"),
    ("dell_os10", _OS10.format("IST 5 30"), "an offset the tz database has no name for"),
    ("dell_os10", _OS10.format("X 15 0"), "an offset the tz database has no name for"),
    ("dell_os10", _OS10.format("standard-timezone PDT"), "not a name of the tz database"),
    ("dell_os10", _OS10.format("PDT"), "not a form this parser reads"),
    ("cisco_iosxe_cli", _IOS.format("IST 5 30"), "an offset the tz database has no name for"),
    ("cisco_iosxe_cli", _IOS.format("X 15 0"), "an offset the tz database has no name for"),
    ("cisco_iosxe_cli", _IOS.format("PDT"), "not a form this parser reads"),
    ("cisco_iosxe_cli", _IOS.format("EST -5 0") + _SUMMER, "a summer-time rule"),
    ("cisco_iosxe_cli", _SUMMER + _IOS.format("UTC 0 0"), "a summer-time rule"),
    ("cisco_nxos", _IOS.format("IST 5 30"), "an offset the tz database has no name for"),
    ("cisco_nxos", _IOS.format("EST -5"), "not a form this parser reads"),
    ("cisco_nxos", _IOS.format("EST -5 0") + _SUMMER, "a summer-time rule"),
    ("cisco_iosxe", _XE.format(_xe_zone("IST", "5", "30")),
     "an offset the tz database has no name for"),
    ("cisco_iosxe", _XE.format(_xe_zone("X", "15", "0")),
     "an offset the tz database has no name for"),
    ("cisco_iosxe", _XE.format(_xe_zone("EST", "five")), "not a form this parser reads"),
    ("cisco_iosxe", _XE.format("<timezone><zone>EST</zone></timezone>"),
     "not a form this parser reads"),
    ("cisco_iosxe", _XE.format(
        "<timezone><zone>EST</zone><offset>-</offset><hours>5</hours></timezone>",
    ), "not a form this parser reads"),
    ("cisco_iosxe", _XE.format(_xe_zone("EST", "-5", "0") + _XE_SUMMER),
     "a summer-time rule"),
    ("cisco_iosxr", _IOS.format("X Mars/Olympus"), "not a name of the tz database"),
    ("cisco_iosxr", _IOS.format("NST -3 30"), "an offset the tz database has no name for"),
    ("cisco_iosxr", _IOS.format("PDT"), "not a form this parser reads"),
    ("cisco_iosxr", _IOS.format("PST -8") + _SUMMER, "a summer-time rule"),
    ("aruba_aoscx", _AOSCX.format("pdt"), "not a name of the tz database"),
    ("aruba_aoscx", _AOSCX.format("mars/olympus"), "not a name of the tz database"),
    ("aruba_aoss", _AOSS.format("330"), "an offset the tz database has no name for"),
    ("aruba_aoss", _AOSS.format("900"), "an offset the tz database has no name for"),
    ("aruba_aoss", _AOSS.format("PDT"), "not a form this parser reads"),
    ("aruba_aoss", _AOSS.format("-300") + _DAYLIGHT, "a daylight-time rule"),
    ("aruba_aoss", _DAYLIGHT + _AOSS.format("0"), "a daylight-time rule"),
]


@pytest.mark.parametrize(("codec", "text", "word"), UNREAD, ids=_ids(UNREAD))
def test_a_form_not_read_is_said(codec: str, text: str, word: str) -> None:
    tree = get_codec(codec).parse(text)
    assert tree.timezone == ""
    rows = _zone_rows(tree)
    assert len(rows) == 1, rows
    assert word in rows[0]
    assert rows[0].endswith("-- the time zone is not translated")
    # The row names the path; it quotes nothing of the value.
    for value in ("PDT", "GMT+13", "Mars", "04"):
        assert value not in rows[0]


@pytest.mark.parametrize(("codec", "text", "word"), UNREAD, ids=_ids(UNREAD))
def test_a_form_not_read_reaches_no_output(codec: str, text: str, word: str) -> None:
    for target in sorted(WIRED):
        job = run_plan_with_checked_names(
            get_codec(codec), get_codec(target), text, port_rename_map={},
        )
        assert _READERS[target](job.rendered or "") is None, target


def test_the_last_line_wins() -> None:
    junos = get_codec("juniper_junos")
    tree = junos.parse(_JUNOS_SET.format("Europe/Berlin") + "set system time-zone PDT\n")
    assert tree.timezone == "" and len(_zone_rows(tree)) == 1
    tree = junos.parse(_JUNOS_SET.format("PDT") + "set system time-zone Europe/Berlin\n")
    assert tree.timezone == "Europe/Berlin" and _zone_rows(tree) == []
    eos = get_codec("arista_eos")
    tree = eos.parse(_EOS.format("Europe/Berlin") + "clock timezone PDT\n")
    assert tree.timezone == "" and len(_zone_rows(tree)) == 1
    tree = eos.parse(_EOS.format("PDT") + "clock timezone Europe/Berlin\n")
    assert tree.timezone == "Europe/Berlin" and _zone_rows(tree) == []
    os10 = get_codec("dell_os10")
    tree = os10.parse(_OS10.format("EST -5 0") + "clock timezone IST 5 30\n")
    assert tree.timezone == "" and len(_zone_rows(tree)) == 1
    tree = os10.parse(_OS10.format("IST 5 30") + "clock timezone EST -5 0\n")
    assert tree.timezone == "Etc/GMT+5" and _zone_rows(tree) == []
    aoscx = get_codec("aruba_aoscx")
    tree = aoscx.parse(_AOSCX.format("europe/berlin") + "clock timezone pdt\n")
    assert tree.timezone == "" and len(_zone_rows(tree)) == 1
    tree = aoscx.parse(_AOSCX.format("pdt") + "clock timezone europe/berlin\n")
    assert tree.timezone == "Europe/Berlin" and _zone_rows(tree) == []
    aoss = get_codec("aruba_aoss")
    tree = aoss.parse(_AOSS.format("-300") + "time timezone 330\n")
    assert tree.timezone == "" and len(_zone_rows(tree)) == 1
    tree = aoss.parse(_AOSS.format("330") + "time timezone 0\n")
    assert tree.timezone == "UTC" and _zone_rows(tree) == []
    iosxr = get_codec("cisco_iosxr")
    tree = iosxr.parse(_IOS.format("CET Europe/Berlin") + "clock timezone PDT\n")
    assert tree.timezone == "" and len(_zone_rows(tree)) == 1
    tree = iosxr.parse(_IOS.format("PDT") + "clock timezone CET Europe/Berlin\n")
    assert tree.timezone == "Europe/Berlin" and _zone_rows(tree) == []
    # A line at a time: the NETCONF codec reads one element, not lines.
    for name in sorted(OFFSETS_ONLY - {"aruba_aoss", "cisco_iosxe"}):
        codec = get_codec(name)
        tree = codec.parse(_IOS.format("EST -5 0") + "clock timezone IST 5 30\n")
        assert tree.timezone == "" and len(_zone_rows(tree)) == 1
        tree = codec.parse(_IOS.format("IST 5 30") + "clock timezone UTC 0 0\n")
        assert tree.timezone == "UTC" and _zone_rows(tree) == []


def test_iosxr_takes_its_zone_line_and_no_other() -> None:
    """A ``clock timezone`` line is read, so no row counts it among
    the lines nothing reads; ``clock summer-time`` is such a line."""
    iosxr = get_codec("cisco_iosxr")
    tree = iosxr.parse(_IOS.format("CET Europe/Berlin"))
    assert not [r for r in tree.dropped_tier3_sections if r.startswith("clock")]
    tree = iosxr.parse(_IOS.format("PST -8") + _SUMMER)
    assert [r for r in tree.dropped_tier3_sections if r.startswith("clock summer-time")]


def test_iosxe_netconf_takes_its_zone_element_and_no_other() -> None:
    """The native ``timezone`` is read, so no row counts it among the
    elements nothing reads; ``summer-time`` beside it is such an
    element, and so is a second ``timezone``."""
    xe = get_codec("cisco_iosxe")
    tree = xe.parse(_XE.format(_xe_zone("EST", "-5", "0")))
    assert tree.timezone == "Etc/GMT+5"
    assert not [r for r in tree.dropped_tier3_sections if "clock" in r]
    tree = xe.parse(_XE.format(_xe_zone("EST", "-5", "0") + _XE_SUMMER))
    assert [r for r in tree.dropped_tier3_sections if r.endswith("<clock><summer-time>")]
    tree = xe.parse(_XE.format(_xe_zone("UTC", "0", "0") + _xe_zone("EST", "-5", "0")))
    assert tree.timezone == "UTC"
    assert [r for r in tree.dropped_tier3_sections if r.endswith("<clock><timezone>")]


def test_routeros_says_detection_is_not_translated() -> None:
    text = (
        "/system identity\nset name=r1\n/system clock\n"
        "set time-zone-autodetect=yes time-zone-name=Europe/Berlin\n"
    )
    tree = get_codec("mikrotik_routeros").parse(text)
    assert tree.timezone == "Europe/Berlin"
    assert _zone_rows(tree) == [
        "system clock time-zone-autodetect=yes: the router finds its zone "
        "from its public address at startup -- detection is not translated"
    ]


# --------------------------------------------------------------------------
# Each target's line, read as text by a reader of the test's own.
# --------------------------------------------------------------------------

def _one(pattern: str, text: str, flags: int = re.MULTILINE) -> str | None:
    found = re.findall(pattern, text, flags)
    assert len(found) <= 1, found
    return found[0] if found else None


def _read_junos(text: str) -> str | None:
    return _one(r"^set system time-zone (\S+)$", text)


def _read_vyos(text: str) -> str | None:
    # A child of the top-level ``system`` block, four spaces in.
    block = re.search(r"^system \{\n(.*?)^\}", text, re.MULTILINE | re.DOTALL)
    if block is None:
        return None
    return _one(r"^    time-zone (\S+)$", block.group(1))


def _read_opnsense(text: str) -> str | None:
    block = re.search(r"<system>(.*?)</system>", text, re.DOTALL)
    if block is None:
        return None
    return _one(r"<timezone>([^<]*)</timezone>", block.group(1), 0)


def _read_routeros(text: str) -> str | None:
    found = _one(
        r"^/system clock\nset time-zone-autodetect=no time-zone-name=(\S+)$", text,
    )
    if found is None:
        assert "time-zone-name" not in text
    return found


def _read_fortios(text: str) -> str | None:
    block = re.search(r"^config system global\n(.*?)^end$", text, re.MULTILINE | re.DOTALL)
    if block is None:
        return None
    return _one(r'^    set timezone "([^"]*)"$', block.group(1))


def _read_eos(text: str) -> str | None:
    return _one(r"^clock timezone (\S+)$", text)


def _read_aoscx(text: str) -> str | None:
    return _one(r"^clock timezone (\S+)$", text)


def _read_os10(text: str) -> str | None:
    # A name follows ``standard-timezone``; an offset is the line's
    # label, hours and minutes, given whole.
    found = _one(r"^clock timezone (\S+(?: \S+){1,2})$", text)
    if found is not None and found.startswith("standard-timezone "):
        return found.split(" ", 1)[1]
    return found


def _read_ios(text: str) -> str | None:
    # The line's label, hours and minutes, given whole.
    return _one(r"^clock timezone (\S+ \S+ \S+)$", text)


def _read_iosxe_xml(text: str) -> str | None:
    # The three leaves of the native ``timezone``, given as the CLI's
    # line gives them.
    found = re.findall(
        r"<timezone>\s*<zone>([^<]*)</zone>\s*<hours>([^<]*)</hours>"
        r"\s*<minutes>([^<]*)</minutes>\s*</timezone>",
        text,
    )
    assert len(found) <= 1, found
    return " ".join(found[0]) if found else None


def _read_iosxr(text: str) -> str | None:
    # The line's label and name, given whole.
    return _one(r"^clock timezone (\S+ \S+)$", text)


def _read_aoss(text: str) -> str | None:
    # The minutes, given whole.
    return _one(r"^time timezone (\S+)$", text)


_READERS = {
    "arista_eos": _read_eos,
    "aruba_aoscx": _read_aoscx,
    "aruba_aoss": _read_aoss,
    "cisco_iosxe": _read_iosxe_xml,
    "cisco_iosxe_cli": _read_ios,
    "cisco_iosxr": _read_iosxr,
    "cisco_nxos": _read_ios,
    "dell_os10": _read_os10,
    "juniper_junos": _read_junos,
    "vyos": _read_vyos,
    "opnsense": _read_opnsense,
    "mikrotik_routeros": _read_routeros,
    "fortigate_cli": _read_fortios,
}

#: (target, the tree's name, the text its line holds), typed by hand.
WRITTEN = [
    ("juniper_junos", "Europe/Berlin", "Europe/Berlin"),
    ("juniper_junos", "Etc/GMT+5", "GMT+5"),
    ("juniper_junos", "Etc/GMT-14", "GMT-14"),
    ("juniper_junos", "UTC", "UTC"),
    ("vyos", "Europe/Berlin", "Europe/Berlin"),
    ("vyos", "UTC", "UTC"),
    ("opnsense", "Europe/Berlin", "Europe/Berlin"),
    ("opnsense", "UTC", "Etc/UTC"),
    ("mikrotik_routeros", "Europe/Berlin", "Europe/Berlin"),
    ("mikrotik_routeros", "UTC", "UTC"),
    ("fortigate_cli", "Europe/Berlin", "Europe/Berlin"),
    ("fortigate_cli", "UTC", "UTC"),
    ("fortigate_cli", "Etc/GMT+5", "Etc/GMT+5"),
    ("arista_eos", "Europe/Berlin", "Europe/Berlin"),
    ("arista_eos", "UTC", "UTC"),
    ("arista_eos", "Etc/GMT+5", "Etc/GMT+5"),
    ("dell_os10", "Europe/Berlin", "Europe/Berlin"),
    ("dell_os10", "UTC", "UTC 0 0"),
    ("dell_os10", "Etc/GMT+5", "UTC-5 -5 0"),
    ("dell_os10", "Etc/GMT-14", "UTC+14 14 0"),
    ("dell_os10", "GMT", "GMT"),
    ("cisco_iosxe_cli", "UTC", "UTC 0 0"),
    ("cisco_iosxe_cli", "Etc/GMT+5", "UTC-5 -5 0"),
    ("cisco_iosxe_cli", "Etc/GMT-14", "UTC+14 14 0"),
    ("cisco_iosxe", "UTC", "UTC 0 0"),
    ("cisco_iosxe", "Etc/GMT+5", "UTC-5 -5 0"),
    ("cisco_iosxe", "Etc/GMT-14", "UTC+14 14 0"),
    ("cisco_nxos", "UTC", "UTC 0 0"),
    ("cisco_nxos", "Etc/GMT+5", "UTC-5 -5 0"),
    ("cisco_nxos", "Etc/GMT-12", "UTC+12 12 0"),
    ("cisco_iosxr", "Europe/Berlin", "Berlin Europe/Berlin"),
    ("cisco_iosxr", "America/Argentina/Buenos_Aires",
     "Buenos_Aires America/Argentina/Buenos_Aires"),
    ("cisco_iosxr", "UTC", "UTC UTC"),
    ("cisco_iosxr", "Etc/GMT+5", "UTC-5 Etc/GMT+5"),
    ("cisco_iosxr", "Etc/GMT-14", "UTC+14 Etc/GMT-14"),
    ("cisco_iosxr", "GMT", "GMT GMT"),
    ("aruba_aoscx", "Europe/Berlin", "europe/berlin"),
    ("aruba_aoscx", "UTC", "utc"),
    ("aruba_aoscx", "Etc/GMT+5", "etc/gmt+5"),
    ("aruba_aoscx", "America/Port-au-Prince", "america/port-au-prince"),
    ("aruba_aoss", "UTC", "0"),
    ("aruba_aoss", "Etc/GMT+5", "-300"),
    ("aruba_aoss", "Etc/GMT-14", "840"),
    ("aruba_aoss", "Etc/GMT+12", "-720"),
]


def _review_line(name: str, target: str) -> re.Pattern[str]:
    return re.compile(
        rf"^[^\S\n]*{re.escape(_REVIEWED[target])} the zone {re.escape(name)} "
        r"is not written: ",
        re.MULTILINE,
    )


@pytest.mark.parametrize("target", sorted(OFFSETS_ONLY))
@pytest.mark.parametrize("name", ["Europe/Berlin", "America/New_York", "GMT", "Etc/GMT"])
def test_a_named_zone_is_a_review_line_where_only_an_offset_is_taken(
    target: str, name: str,
) -> None:
    codec = get_codec(target)
    rendered = codec.render(CanonicalIntent(hostname="r1", timezone=name))
    assert _READERS[target](rendered) is None
    assert _review_line(name, target).search(rendered)
    assert codec.parse(rendered).timezone == ""


@pytest.mark.parametrize(("target", "name", "line"), WRITTEN, ids=_ids(WRITTEN))
def test_each_target_writes_its_line(target: str, name: str, line: str) -> None:
    codec = get_codec(target)
    rendered = codec.render(CanonicalIntent(hostname="r1", timezone=name))
    assert _READERS[target](rendered) == line
    assert codec.parse(rendered).timezone == name


@pytest.mark.parametrize("target", sorted(WIRED))
def test_no_zone_is_no_line(target: str) -> None:
    rendered = get_codec(target).render(CanonicalIntent(hostname="r1"))
    assert _READERS[target](rendered) is None


def test_the_readers_are_the_wired_codecs() -> None:
    assert set(_READERS) == WIRED
    assert {t for t, _n, _l in WRITTEN} == WIRED
    assert {c for c, _t, _n in SOURCES} == WIRED


# --------------------------------------------------------------------------
# Every pair, and the codecs that do not carry a zone.
# --------------------------------------------------------------------------

#: One source of each codec, stating Europe/Berlin, or Etc/GMT+5 where
#: the codec states only an offset: (the text, the tree's name).
_ONE_EACH = {
    **{c: (t, n) for c, t, n in SOURCES if n == "Etc/GMT+5" and c in OFFSETS_ONLY},
    **{c: (t, n) for c, t, n in SOURCES if n == "Europe/Berlin"},
}


def _carried_or_reviewed(target: str, name: str, job: object) -> None:
    """*name* is in the target's output and reads back, or -- a name an
    offset-only target does not take -- is a review line that holds the
    job and the warning that says it."""
    rendered = job.rendered or ""
    if target in OFFSETS_ONLY and tz.utc_offset_of(name) is None:
        assert _READERS[target](rendered) is None
        assert _review_line(name, target).search(rendered)
        assert job.status.value == "partial"
        command = " ".join(_REVIEWED[target].split()[1:3])
        assert any(
            w.startswith(f"Review: {command} -- the zone {name} is not written")
            for w in job.warnings
        )
        return
    assert _READERS[target](rendered) is not None
    assert get_codec(target).parse(rendered).timezone == name


@pytest.mark.parametrize("source", sorted(WIRED))
@pytest.mark.parametrize("target", sorted(WIRED))
def test_every_pair_carries_the_zone(source: str, target: str) -> None:
    text, name = _ONE_EACH[source]
    job = run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )
    _carried_or_reviewed(target, name, job)
    assert _PATH not in {p.path for p in job.validation.unsupported_paths}


@pytest.mark.parametrize("source", sorted(WIRED))
def test_onto_the_others_a_zone_holds_the_job(source: str) -> None:
    for target in sorted(set(_PUBLIC) - WIRED):
        job = run_plan_with_checked_names(
            get_codec(source), get_codec(target), _ONE_EACH[source][0], port_rename_map={},
        )
        assert job.status.value == "partial", target
        assert _PATH in {p.path for p in job.validation.unsupported_paths}, target


def _status(codec: str) -> str:
    matrix = get_codec(codec).capabilities
    if _PATH in set(matrix.supported):
        return "supported"
    if any(p.path == _PATH for p in matrix.lossy):
        return "lossy"
    if any(p.path == _PATH for p in matrix.unsupported):
        return "unsupported"
    return "undeclared"


def test_the_matrices_say_which() -> None:
    assert {c for c in _PUBLIC if _status(c) == "supported"} == WIRED
    assert {c for c in _PUBLIC if _status(c) == "unsupported"} == set(_PUBLIC) - WIRED


# --------------------------------------------------------------------------
# The committed inputs.
# --------------------------------------------------------------------------

def _inputs() -> list[tuple[str, Path]]:
    found = []
    for path in sorted(_REAL.rglob("*")):
        if not path.is_file() or path.suffix.lower() in _NOT_A_CAPTURE:
            continue
        codec = DIR_TO_CODEC_NAME.get(path.relative_to(_REAL).parts[0])
        if codec in WIRED:
            found.append((codec, path))
    return found


#: What a committed input states, read as text: the statement of each
#: source's grammar, anchored to a line.
_STATED = {
    # At the top, or in a group the config applies.
    "juniper_junos": re.compile(r"^set (?:groups \S+ )?system time-zone \S", re.MULTILINE),
    "vyos": re.compile(r"^[^\S\n]+time-zone \S", re.MULTILINE),
    "opnsense": re.compile(r"<timezone>[^<]"),
    "mikrotik_routeros": re.compile(r"time-zone-name=\S"),
    "fortigate_cli": re.compile(r"^[^\S\n]*set timezone \S", re.MULTILINE),
    "arista_eos": re.compile(r"^clock timezone \S", re.MULTILINE),
    "aruba_aoscx": re.compile(r"^clock timezone \S", re.MULTILINE),
    "aruba_aoss": re.compile(r"^time timezone \S", re.MULTILINE),
    "dell_os10": re.compile(r"^clock timezone \S", re.MULTILINE),
    "cisco_iosxe": re.compile(r"<timezone>"),
    "cisco_iosxe_cli": re.compile(r"^clock timezone \S", re.MULTILINE),
    "cisco_nxos": re.compile(r"^clock timezone \S", re.MULTILINE),
    "cisco_iosxr": re.compile(r"^clock timezone \S", re.MULTILINE),
}


def test_every_committed_zone_is_read_or_said() -> None:
    read = said = 0
    for codec, path in _inputs():
        text = path.read_text(encoding="utf-8", errors="replace")
        tree = get_codec(codec).parse(text)
        if not _STATED[codec].search(text):
            assert tree.timezone == "", path.name
            continue
        if tree.timezone:
            read += 1
        else:
            said += 1
            assert any("time zone" in r for r in tree.dropped_tier3_sections), path.name
    # The committed inputs hold both: zones read, and an index not read.
    assert read and said


def test_every_committed_zone_reaches_every_wired_target() -> None:
    asked = 0
    for codec, path in _inputs():
        text = path.read_text(encoding="utf-8", errors="replace")
        name = get_codec(codec).parse(text).timezone
        if not name:
            continue
        for target in sorted(WIRED):
            job = run_plan_with_checked_names(
                get_codec(codec), get_codec(target), text, port_rename_map={},
            )
            _carried_or_reviewed(target, name, job)
            asked += 1
    assert asked
