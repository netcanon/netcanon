"""A FortiOS time-zone index, read where two published tables agree.

The tables below are a copy made apart from
:mod:`netcanon.migration.codecs.fortigate_cli.zone_index`, so that the
module is not the oracle for itself:

* :data:`FORTIOS_7_2_0`: every row of Fortinet's table as the FortiOS
  7.2.0 CLI reference prints it (``config system global``,
  ``timezone``), in its own order;
* :data:`PRINTED_OTHERWISE`: the rows 7.2.13 or 7.4.1 prints otherwise;
* :data:`READ`: the zone of each row whose label, with ``GMT`` written
  ``UTC`` and the hour in two digits, is a display name of Unicode
  CLDR 48's ``windowsZones.xml``, by its IANA name in CLDR's
  ``bcp47/timezone.xml``.

Each index of the table goes through the parser, under a release whose
table was read and under each kind of config that is not read.
"""

from __future__ import annotations

import pytest

from netcanon.migration._time_zones import zone_name
from netcanon.migration.codecs import get_codec
from netcanon.migration.codecs.fortigate_cli.zone_index import ZONE_BY_INDEX

FORTIOS_7_2_0: dict[str, str] = {
    "01": "(GMT-11:00) Midway Island, Samoa",
    "02": "(GMT-10:00) Hawaii",
    "03": "(GMT-9:00) Alaska",
    "04": "(GMT-8:00) Pacific Time (US & Canada)",
    "05": "(GMT-7:00) Arizona",
    "81": "(GMT-7:00) Baja California Sur, Chihuahua",
    "06": "(GMT-7:00) Mountain Time (US & Canada)",
    "07": "(GMT-6:00) Central America",
    "08": "(GMT-6:00) Central Time (US & Canada)",
    "09": "(GMT-6:00) Mexico City",
    "10": "(GMT-6:00) Saskatchewan",
    "11": "(GMT-5:00) Bogota, Lima,Quito",
    "12": "(GMT-5:00) Eastern Time (US & Canada)",
    "13": "(GMT-5:00) Indiana (East)",
    "74": "(GMT-4:00) Caracas",
    "14": "(GMT-4:00) Atlantic Time (Canada)",
    "77": "(GMT-4:00) Georgetown",
    "15": "(GMT-4:00) La Paz",
    "87": "(GMT-4:00) Paraguay",
    "16": "(GMT-3:00) Santiago",
    "17": "(GMT-3:30) Newfoundland",
    "18": "(GMT-3:00) Brasilia",
    "19": "(GMT-3:00) Buenos Aires",
    "20": "(GMT-3:00) Nuuk (Greenland)",
    "75": "(GMT-3:00) Uruguay",
    "21": "(GMT-2:00) Mid-Atlantic",
    "22": "(GMT-1:00) Azores",
    "23": "(GMT-1:00) Cape Verde Is.",
    "24": "(GMT) Monrovia",
    "80": "(GMT) Greenwich Mean Time",
    "79": "(GMT) Casablanca",
    "25": "(GMT) Dublin, Edinburgh, Lisbon, London, Canary Is.",
    "26": "(GMT+1:00) Amsterdam, Berlin, Bern, Rome, Stockholm, Vienna",
    "27": "(GMT+1:00) Belgrade, Bratislava, Budapest, Ljubljana, Prague",
    "28": "(GMT+1:00) Brussels, Copenhagen, Madrid, Paris",
    "78": "(GMT+1:00) Namibia",
    "29": "(GMT+1:00) Sarajevo, Skopje, Warsaw, Zagreb",
    "30": "(GMT+1:00) West Central Africa",
    "31": "(GMT+2:00) Athens, Sofia, Vilnius",
    "32": "(GMT+2:00) Bucharest",
    "33": "(GMT+2:00) Cairo",
    "34": "(GMT+2:00) Harare, Pretoria",
    "35": "(GMT+2:00) Helsinki, Riga, Tallinn",
    "36": "(GMT+2:00) Jerusalem",
    "37": "(GMT+3:00) Baghdad",
    "38": "(GMT+3:00) Kuwait, Riyadh",
    "83": "(GMT+3:00) Moscow",
    "84": "(GMT+3:00) Minsk",
    "40": "(GMT+3:00) Nairobi",
    "85": "(GMT+3:00) Istanbul",
    "41": "(GMT+3:30) Tehran",
    "42": "(GMT+4:00) Abu Dhabi, Muscat",
    "43": "(GMT+4:00) Baku",
    "39": "(GMT+3:00) St. Petersburg, Volgograd",
    "44": "(GMT+4:30) Kabul",
    "46": "(GMT+5:00) Islamabad, Karachi, Tashkent",
    "47": "(GMT+5:30) Kolkata, Chennai, Mumbai, New Delhi",
    "51": "(GMT+5:30) Sri Jayawardenepara",
    "48": "(GMT+5:45) Kathmandu",
    "45": "(GMT+5:00) Ekaterinburg",
    "49": "(GMT+6:00) Almaty, Novosibirsk",
    "50": "(GMT+6:00) Astana, Dhaka",
    "52": "(GMT+6:30) Rangoon",
    "53": "(GMT+7:00) Bangkok, Hanoi, Jakarta",
    "54": "(GMT+7:00) Krasnoyarsk",
    "55": "(GMT+8:00) Beijing, ChongQing, HongKong, Urumgi, Irkutsk",
    "56": "(GMT+8:00) Ulaan Bataar",
    "57": "(GMT+8:00) Kuala Lumpur, Singapore",
    "58": "(GMT+8:00) Perth",
    "59": "(GMT+8:00) Taipei",
    "60": "(GMT+9:00) Osaka, Sapporo, Tokyo, Seoul",
    "62": "(GMT+9:30) Adelaide",
    "63": "(GMT+9:30) Darwin",
    "61": "(GMT+9:00) Yakutsk",
    "64": "(GMT+10:00) Brisbane",
    "65": "(GMT+10:00) Canberra, Melbourne, Sydney",
    "66": "(GMT+10:00) Guam, Port Moresby",
    "67": "(GMT+10:00) Hobart",
    "68": "(GMT+10:00) Vladivostok",
    "69": "(GMT+10:00) Magadan",
    "70": "(GMT+11:00) Solomon Is., New Caledonia",
    "71": "(GMT+12:00) Auckland, Wellington",
    "72": "(GMT+12:00) Fiji, Kamchatka, Marshall Is.",
    "00": "(GMT+12:00) Eniwetok, Kwajalein",
    "82": "(GMT+12:45) Chatham Islands",
    "73": "(GMT+13:00) Nuku'alofa",
    "86": "(GMT+13:00) Samoa",
    "76": "(GMT+14:00) Kiritimati",
}

#: The rows FortiOS 7.2.13 (all four) or 7.4.1 (31 only) prints
#: otherwise than 7.2.0: not read, whatever the release.
PRINTED_OTHERWISE = {
    "31": "(GMT+2:00) Kyiv, Athens, Sofia, Vilnius",
    "49": "(GMT+5:00) Almaty, Astana",
    "50": "(GMT+6:00) Dhaka",
    "53": "(GMT+7:00) Bangkok, Hanoi, Jakarta, Novosibirsk",
}

READ: dict[str, str] = {
    "02": "Pacific/Honolulu",
    "03": "America/Anchorage",
    "04": "America/Los_Angeles",
    "05": "America/Phoenix",
    "06": "America/Denver",
    "07": "America/Guatemala",
    "08": "America/Chicago",
    "10": "America/Regina",
    "12": "America/New_York",
    "13": "America/Indiana/Indianapolis",
    "14": "America/Halifax",
    "17": "America/St_Johns",
    "18": "America/Sao_Paulo",
    "22": "Atlantic/Azores",
    "26": "Europe/Berlin",
    "27": "Europe/Budapest",
    "28": "Europe/Paris",
    "29": "Europe/Warsaw",
    "30": "Africa/Lagos",
    "33": "Africa/Cairo",
    "34": "Africa/Johannesburg",
    "36": "Asia/Jerusalem",
    "37": "Asia/Baghdad",
    "38": "Asia/Riyadh",
    "40": "Africa/Nairobi",
    "41": "Asia/Tehran",
    "42": "Asia/Dubai",
    "43": "Asia/Baku",
    "44": "Asia/Kabul",
    "45": "Asia/Yekaterinburg",
    "48": "Asia/Kathmandu",
    "54": "Asia/Krasnoyarsk",
    "57": "Asia/Singapore",
    "58": "Australia/Perth",
    "59": "Asia/Taipei",
    "61": "Asia/Yakutsk",
    "62": "Australia/Adelaide",
    "63": "Australia/Darwin",
    "64": "Australia/Brisbane",
    "65": "Australia/Sydney",
    "66": "Pacific/Port_Moresby",
    "67": "Australia/Hobart",
    "68": "Asia/Vladivostok",
    "70": "Pacific/Guadalcanal",
    "71": "Pacific/Auckland",
    "73": "Pacific/Tongatapu",
    "74": "America/Caracas",
    "82": "Pacific/Chatham",
    "84": "Europe/Minsk",
    "85": "Europe/Istanbul",
    "86": "Pacific/Apia",
}

_HEAD = "#config-version=FG100E-{}-FW-build1-1:opmode=0:vdom=0:user=admin\n"
_BODY = 'config system global\n    set hostname "r1"\n    set timezone {}\nend\n'


def _parse(index: str, release: str | None):
    head = _HEAD.format(release) if release is not None else ""
    return get_codec("fortigate_cli").parse(head + _BODY.format(index))


def _zone_rows(tree) -> list[str]:
    return [r for r in tree.dropped_tier3_sections if "time zone" in r]


def test_the_copy_is_whole() -> None:
    assert len(FORTIOS_7_2_0) == 88
    assert sorted(FORTIOS_7_2_0) == [f"{n:02d}" for n in range(88)]
    assert set(READ) <= set(FORTIOS_7_2_0)
    assert not set(READ) & set(PRINTED_OTHERWISE)


def test_the_module_reads_what_the_copy_reads() -> None:
    assert {i: z for i, (_, z) in ZONE_BY_INDEX.items()} == READ
    for index, (label, _) in ZONE_BY_INDEX.items():
        assert label == FORTIOS_7_2_0[index], index


def test_every_name_is_a_name_of_the_tz_database() -> None:
    for name in READ.values():
        assert zone_name(name) == name


@pytest.mark.parametrize("release", ["7.0.0", "7.2.13", "7.4.1"])
@pytest.mark.parametrize("index", sorted(FORTIOS_7_2_0))
def test_each_index_is_read_or_said(index: str, release: str) -> None:
    tree = _parse(index, release)
    if index in READ:
        assert tree.timezone == READ[index]
        assert _zone_rows(tree) == []
    else:
        assert tree.timezone == ""
        assert len(_zone_rows(tree)) == 1
        assert "not read as a zone" in _zone_rows(tree)[0]


@pytest.mark.parametrize(("release", "words"), [
    (None, "does not say its release"),
    ("6.4.9", "whose table was not read"),
    ("6.99.99", "whose table was not read"),
    ("7.4.2", "takes a name of the tz database"),
    ("7.6.6", "takes a name of the tz database"),
    pytest.param("9" * 100 + ".0.0", "does not say its release", id="long-run"),
])
def test_an_index_in_a_config_whose_table_was_not_read_is_said(
    release: str | None, words: str,
) -> None:
    tree = _parse("04", release)
    assert tree.timezone == ""
    rows = _zone_rows(tree)
    assert len(rows) == 1 and words in rows[0]
    # The row names the path and never the value.
    assert " 04" not in rows[0]


def test_a_row_printed_otherwise_is_not_read() -> None:
    for index in PRINTED_OTHERWISE:
        assert index not in READ
        assert _parse(index, "7.2.0").timezone == ""


def test_the_committed_index_is_read() -> None:
    from pathlib import Path

    path = (Path(__file__).resolve().parents[4] / "fixtures" / "real"
            / "fortigate" / "user_contrib_fg100e_fos7213.conf")
    text = path.read_text(encoding="utf-8")
    assert "    set timezone 04\n" in text.replace("\r\n", "\n")
    tree = get_codec("fortigate_cli").parse(text)
    assert tree.timezone == "America/Los_Angeles"
    assert _zone_rows(tree) == []
