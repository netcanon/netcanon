"""What a FortiOS time-zone index stands for, before FortiOS 7.4.2.

Before FortiOS 7.4.2, ``config system global`` / ``set timezone`` holds
a "Number corresponding to your time zone from 00 to 86" (Fortinet,
*FortiOS CLI Reference*, ``config system global``, ``timezone``; the
list under that sentence runs to 87): an index into FortiOS's own table
of zones, each row of which is a label such as ``(GMT-8:00) Pacific
Time (US & Canada)``.  From 7.4.2 the value is a name of the tz
database (:mod:`netcanon.migration._time_zones`).  Fortinet publishes
no table from an index to such a name, and the indexes are not the tz
database's.  So an index is read only where two published tables name
one zone for it:

* Fortinet's table, as the CLI reference prints it for FortiOS 7.0.0,
  7.2.0, 7.2.13 and 7.4.1 (``docs.fortinet.com``, ``document/fortigate/
  <release>/cli-reference``, ``config system global``).  It is not the
  same table in all four: 7.2.13 prints index 49 as ``(GMT+5:00)
  Almaty, Astana`` and 50 as ``(GMT+6:00) Dhaka``, where 7.2.0 prints
  ``(GMT+6:00) Almaty, Novosibirsk`` and ``(GMT+6:00) Astana, Dhaka``,
  and adds Novosibirsk to 53; 7.2.13 and 7.4.1 add Kyiv to 31.  A row
  printed differently in any of the four is not read.
* Unicode CLDR, release 48: ``common/supplemental/windowsZones.xml``
  gives the zone of each Windows time zone under the zone's display
  name, and ``common/bcp47/timezone.xml`` that zone's name in the tz
  database (its ``iana`` attribute: ``Asia/Kathmandu`` where the first
  file writes ``Asia/Katmandu``).  A row is read where its label, with
  ``GMT`` written ``UTC`` and the hour in two digits, is one of those
  display names exactly.

That a FortiOS label means the Windows zone of the same name is
inferred from the two labels being the same; and whether FortiOS kept
the tz database's summer-time rule for a row is not established.

An index is read by this table only where the config's
``#config-version`` line names a release from 7.0.0 to before 7.4.2:
the tables of earlier releases were not read, and a config with no
such line does not say which table it was written against.  Anything
else is a row (:func:`netcanon.migration._time_zones.unread_zone_row`),
as before.

Tests: ``tests/unit/migration/codecs/fortigate_cli/test_a_zone_index.py``
holds a copy of the table made apart from this one.
"""

from __future__ import annotations

#: Each index this module reads: the label Fortinet prints for it and
#: the tz database's name of the zone (see the module docstring for
#: how each row was chosen).  An index FortiOS prints that is not here
#: is not read.
ZONE_BY_INDEX: dict[str, tuple[str, str]] = {
    "02": ("(GMT-10:00) Hawaii", "Pacific/Honolulu"),
    "03": ("(GMT-9:00) Alaska", "America/Anchorage"),
    "04": ("(GMT-8:00) Pacific Time (US & Canada)", "America/Los_Angeles"),
    "05": ("(GMT-7:00) Arizona", "America/Phoenix"),
    "06": ("(GMT-7:00) Mountain Time (US & Canada)", "America/Denver"),
    "07": ("(GMT-6:00) Central America", "America/Guatemala"),
    "08": ("(GMT-6:00) Central Time (US & Canada)", "America/Chicago"),
    "10": ("(GMT-6:00) Saskatchewan", "America/Regina"),
    "12": ("(GMT-5:00) Eastern Time (US & Canada)", "America/New_York"),
    "13": ("(GMT-5:00) Indiana (East)", "America/Indiana/Indianapolis"),
    "14": ("(GMT-4:00) Atlantic Time (Canada)", "America/Halifax"),
    "17": ("(GMT-3:30) Newfoundland", "America/St_Johns"),
    "18": ("(GMT-3:00) Brasilia", "America/Sao_Paulo"),
    "22": ("(GMT-1:00) Azores", "Atlantic/Azores"),
    "26": ("(GMT+1:00) Amsterdam, Berlin, Bern, Rome, Stockholm, Vienna", "Europe/Berlin"),
    "27": ("(GMT+1:00) Belgrade, Bratislava, Budapest, Ljubljana, Prague", "Europe/Budapest"),
    "28": ("(GMT+1:00) Brussels, Copenhagen, Madrid, Paris", "Europe/Paris"),
    "29": ("(GMT+1:00) Sarajevo, Skopje, Warsaw, Zagreb", "Europe/Warsaw"),
    "30": ("(GMT+1:00) West Central Africa", "Africa/Lagos"),
    "33": ("(GMT+2:00) Cairo", "Africa/Cairo"),
    "34": ("(GMT+2:00) Harare, Pretoria", "Africa/Johannesburg"),
    "36": ("(GMT+2:00) Jerusalem", "Asia/Jerusalem"),
    "37": ("(GMT+3:00) Baghdad", "Asia/Baghdad"),
    "38": ("(GMT+3:00) Kuwait, Riyadh", "Asia/Riyadh"),
    "40": ("(GMT+3:00) Nairobi", "Africa/Nairobi"),
    "41": ("(GMT+3:30) Tehran", "Asia/Tehran"),
    "42": ("(GMT+4:00) Abu Dhabi, Muscat", "Asia/Dubai"),
    "43": ("(GMT+4:00) Baku", "Asia/Baku"),
    "44": ("(GMT+4:30) Kabul", "Asia/Kabul"),
    "45": ("(GMT+5:00) Ekaterinburg", "Asia/Yekaterinburg"),
    "48": ("(GMT+5:45) Kathmandu", "Asia/Kathmandu"),
    "54": ("(GMT+7:00) Krasnoyarsk", "Asia/Krasnoyarsk"),
    "57": ("(GMT+8:00) Kuala Lumpur, Singapore", "Asia/Singapore"),
    "58": ("(GMT+8:00) Perth", "Australia/Perth"),
    "59": ("(GMT+8:00) Taipei", "Asia/Taipei"),
    "61": ("(GMT+9:00) Yakutsk", "Asia/Yakutsk"),
    "62": ("(GMT+9:30) Adelaide", "Australia/Adelaide"),
    "63": ("(GMT+9:30) Darwin", "Australia/Darwin"),
    "64": ("(GMT+10:00) Brisbane", "Australia/Brisbane"),
    "65": ("(GMT+10:00) Canberra, Melbourne, Sydney", "Australia/Sydney"),
    "66": ("(GMT+10:00) Guam, Port Moresby", "Pacific/Port_Moresby"),
    "67": ("(GMT+10:00) Hobart", "Australia/Hobart"),
    "68": ("(GMT+10:00) Vladivostok", "Asia/Vladivostok"),
    "70": ("(GMT+11:00) Solomon Is., New Caledonia", "Pacific/Guadalcanal"),
    "71": ("(GMT+12:00) Auckland, Wellington", "Pacific/Auckland"),
    "73": ("(GMT+13:00) Nuku'alofa", "Pacific/Tongatapu"),
    "74": ("(GMT-4:00) Caracas", "America/Caracas"),
    "82": ("(GMT+12:45) Chatham Islands", "Pacific/Chatham"),
    "84": ("(GMT+3:00) Minsk", "Europe/Minsk"),
    "85": ("(GMT+3:00) Istanbul", "Europe/Istanbul"),
    "86": ("(GMT+13:00) Samoa", "Pacific/Apia"),
}

#: The first release whose table was read.
FIRST_READ = (7, 0, 0)
#: The release from which ``set timezone`` holds a name, not an index.
NAMES_FROM = (7, 4, 2)

#: What a value of digits is, at the head of every row this module makes.
_AN_INDEX = "an index into FortiOS's own table of zones (before FortiOS 7.4.2)"


def release(version: str) -> tuple[int, int, int] | None:
    """The release *version* names, as three numbers, or ``None``.

    Args:
        version: The tree's ``source_version`` (``7.2.13``), ``""``
            where the config has no ``#config-version`` line.

    Returns:
        ``(major, minor, patch)``, or ``None`` where *version* is not
        three runs of at most four digits.
    """
    parts = version.split(".")
    if len(parts) != 3:
        return None
    if not all(p.isascii() and p.isdigit() and len(p) <= 4 for p in parts):
        return None
    return int(parts[0]), int(parts[1]), int(parts[2])


def zone_of_index(index: str, version: str) -> tuple[str | None, str]:
    """The zone a FortiOS ``set timezone`` index stands for, if it is read.

    Args:
        index: The value as the config writes it, a run of ASCII digits.
        version: The release the config's ``#config-version`` line
            names, ``""`` where it has none.

    Returns:
        ``(name, "")`` where the index is read, or ``(None, why)``,
        *why* the few words :func:`unread_zone_row` takes, which never
        quote the value.
    """
    seen = release(version)
    if seen is None:
        return None, f"{_AN_INDEX}, in a config that does not say its release"
    if seen >= NAMES_FROM:
        return None, "digits, where this release takes a name of the tz database"
    if seen < FIRST_READ:
        return None, f"{_AN_INDEX}, in a release whose table was not read"
    row = ZONE_BY_INDEX.get(index)
    if row is None:
        return None, f"{_AN_INDEX}, a row of that table not read as a zone"
    return row[1], ""
