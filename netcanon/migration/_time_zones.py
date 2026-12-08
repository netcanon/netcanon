"""A device's time zone, by its name in the tz database.

The tree holds a zone as the tz database (IANA) names it --
``Europe/Berlin``, ``America/Argentina/Buenos_Aires``, ``Etc/GMT+5``,
``UTC`` -- in ``CanonicalIntent.timezone``, or ``""`` where the config
states none, or states one in a form this module does not read.
Twelve codecs read and write it, each from its own grammar, three of
them only the zones that are one offset from UTC all year:

======================  ==========================================  ===========
codec                   where the config states it                  UTC as
======================  ==========================================  ===========
``juniper_junos``       ``set system time-zone <name>``             ``UTC``
``vyos``                ``system { time-zone <name> }``             ``UTC``
``opnsense``            ``<system><timezone>``                      ``Etc/UTC``
``mikrotik_routeros``   ``/system clock set time-zone-name=<name>`` ``UTC``
``fortigate_cli``       ``config system global`` /                  ``UTC``
                        ``set timezone "<name>"``
``arista_eos``          ``clock timezone <name>``                   ``UTC``
``aruba_aoscx``         ``clock timezone <name in lower case>``     ``utc``
``dell_os10``           ``clock timezone <label> <h> <m>``, or      ``UTC 0 0``
                        ``clock timezone standard-timezone``
                        ``<name>``
``cisco_iosxe_cli``     ``clock timezone <label> <h> [<m>]``        ``UTC 0 0``
``cisco_iosxe``         ``/native/clock/timezone``: ``zone``,       ``UTC 0 0``
                        ``hours``, [``minutes``] (NETCONF)
``cisco_nxos``          ``clock timezone <label> <h> <m>``          ``UTC 0 0``
``cisco_iosxr``         ``clock timezone <label> <name>``, or       ``UTC UTC``
                        ``clock timezone <label> <h> [<m>]``
``aruba_aoss``          ``time timezone <minutes>``                 ``0``
======================  ==========================================  ===========

What each of those platforms takes, from its vendor:

* Junos: "time-zone (GMThour-offset | time-zone)", the offset "in the
  range from -14 to +12", and a zone given "as a continent and major
  city" or an abbreviation; the offset follows POSIX, so ``GMT+1`` is
  one hour BEHIND GMT
  (https://www.juniper.net/documentation/us/en/software/junos/time-mgmt/topics/task/time-zone-configuring.html).
  That is the sign of the tz database's own ``Etc/GMT+1``, and the
  range is the range of its ``Etc/GMT-14`` .. ``Etc/GMT+12``, so
  :func:`junos_zone` reads one as the other, exactly.  An abbreviation
  (``PDT``) is not a name of the database and is not read.
* VyOS: ``set system time-zone <timezone>``, "the Region/Location that
  best defines your location", from the names command completion lists
  (https://docs.vyos.io/en/latest/configuration/system/time-zone.html).
* OPNsense keeps the name in ``<system><timezone>``; its default is
  ``Etc/UTC``, which the renderer writes for UTC.
* RouterOS: ``time-zone-name``, a name or ``manual`` ("applies the GMT
  offset and daylight saving period configured in
  /system/clock/manual", which is not read); with
  ``time-zone-autodetect`` on, a zone found from the router's public
  address replaces a name set by hand after the next startup
  (https://manual.mikrotik.com/docs/7.25/cli-reference/system/clock/).
  The renderer writes ``time-zone-autodetect=no`` beside the name, so
  that the zone the config states is the one the router keeps.
* FortiOS: ``set timezone {string}`` in ``config system global``
  (FortiOS 7.6.6 CLI reference); before 7.4.2 the value was an index
  into FortiOS's own table of zones, "from an Integer to an Internet
  Assigned Numbers Authority (IANA) time zone Datasource" from 7.4.2
  (Fortinet Community, "Technical Tip: Setting the system time").  An
  index is read where the config's ``#config-version`` line names
  7.0.0 to 7.4.1 and Fortinet's table and Unicode CLDR's name one
  zone for it (:mod:`netcanon.migration.codecs.fortigate_cli.zone_index`);
  any other index is not read.
* EOS: ``clock timezone <name>``, a zoneinfo name (``clock timezone
  US/Pacific``; Arista, EOS 4.36.0F "System Clock and Time Protocols",
  kept in ``docs/vendor-references/arista_eos_to_cisco_iosxe_cli/``).
  The switch keeps the last such line; a value of another shape is not
  read.
* AOS-CX: ``clock timezone <name>``, the name in lower case: two
  committed inputs (HPE's own design configurations) print
  ``clock timezone america/los_angeles``.  HPE's command reference
  was not read for this; whether AOS-CX takes every name of the
  database, UTC's included, and in what case it takes one, is not
  established.  :func:`aoscx_zone` gives a name back its case: each
  run of letters capitalised, the ``US`` area, and the names of
  :data:`ONE_WORD_ZONES`, :data:`ETC_ZONES` and
  :data:`MIXED_CASE_ZONES` whole.  The renderer writes the name in
  lower case (:func:`aoscx_written`).
* OS10: ``clock timezone {standard-timezone <name> | <timezone-string>
  <hours> <minutes>}``, the hours the "hour offset from UTC, ranging
  from -23 to 23" and the minutes 0 to 59 (Dell EMC SmartFabric OS10
  User Guide 10.5.0, ``clock timezone``, whose example ``IST 5 30`` is
  east of UTC; the 10.4.1.0 guide has the offset form only).  OS10
  has no summer-time command, and "supports the DST feature only for
  standard time zones", so an offset is a fixed offset all year:
  :func:`offset_zone` reads one as the ``Etc`` name of that offset,
  where the database has one (whole hours, -12 to +14), and the label
  is a display string, not read.  :func:`offset_form` gives the line
  the renderer writes for UTC and the ``Etc/GMT`` names; any other name
  is written with ``standard-timezone``.
* IOS-XE: ``clock timezone zone hours-offset [minutes-offset]``, the
  hours "from -23 to +23", west of UTC negative (``clock timezone PST
  -8``), the zone name "limited to 7 characters"; and ``clock
  summer-time zone recurring ...`` or ``... date ...`` for summer time
  (Cisco, Catalyst 9300 System Management Configuration Guide, IOS XE
  17.12.x; Catalyst SD-WAN Qualified Command Reference, 17.2.1v, for
  the range; IOS Basic System Management Command Reference for the
  length).  A running configuration prints the minutes (``clock
  timezone PST -23 0``, Cisco 1100 Configuration Guide, 16.6.x).
* NX-OS: ``clock timezone zone-name offset-hours offset-minutes``, the
  minutes "from 0 to 59", the name "3(or more)-character
  string(Max Size 8)" (Cisco Nexus 9000 NX-OS Fundamentals
  Configuration Guide, 10.2(x); the 9.3(x) guide says a 3-character
  string), and a recurring ``clock summer-time`` beside it.  The
  guides give the hours ranges that do not agree (-14 to 12 in
  10.2(x), -23 to 23 in 9.3(x)).
  On both a zone is an offset, and summer time a rule of its own; no
  name of the database is taken.  So :func:`clock_offset_zone` reads
  an offset with no ``clock summer-time`` beside it as the ``Etc``
  name of that offset, as on OS10, and an offset with one is a row:
  which zone keeps that rule is not read from the rule.  The renderers
  write UTC and the ``Etc/GMT`` names (:func:`offset_form`), and for
  any other name a review line that holds the job
  (:func:`clock_timezone_lines`): the rule of a named zone is not
  derived here, the tz database not being shipped.
* IOS XR: ``clock timezone zone region`` on IOS XR 7.x, the zone the
  name "to be displayed when standard time is in effect" and the
  region a name of the database (``clock timezone IST
  Asia/Calcutta``; System Management Command Reference for the NCS
  5500 and for Cisco 8000).  Cisco's YANG model of it
  (``Cisco-IOS-XR-infra-infra-clock-linux-cfg``) describes the
  region as "Area File in zoneinfo package", and both as strings
  with no limit of length or pattern.  For 32-bit IOS XR Cisco
  documents ``clock timezone zone hours-offset [minutes-offset]``
  and ``clock summer-time`` beside it, as on IOS-XE (ASR 9000
  System Management Command Reference).  :func:`iosxr_clock_zone`
  reads both forms: a region as :func:`zone_name` reads a name, and
  an offset as :func:`clock_offset_zone` reads IOS-XE's.  The label
  is not read.  The renderer writes the first form
  (:func:`iosxr_clock_timezone_line`), with a label of its own:
  ``UTC`` and the offset for UTC and the ``Etc/GMT`` names, as
  :func:`offset_form` labels them, and for any other name its last
  part (``Berlin``).  What the router shows the label for, and
  whether it takes every name of the database, is not established.
* AOS-S: ``time timezone <minutes>``, an offset from UTC in minutes,
  east of UTC positive, and ``time daylight-time-rule <rule>`` for
  summer time, a named rule of its own.  Two committed inputs print
  ``time timezone 60`` beside ``time daylight-time-rule
  western-europe``, and an answer on HPE's community forum gives the
  same pair for Poland (one hour east of UTC); HPE's configuration
  guide was not read for this.  So
  :func:`minute_offset_zone` reads an offset of whole hours with no
  ``time daylight-time-rule`` beside it as the ``Etc`` name of that
  offset, and one beside a rule is a row; :func:`time_timezone_lines`
  writes UTC and the ``Etc/GMT`` names in minutes, and any other name
  as a review line that holds the job.  The range of minutes AOS-S
  takes is not quoted here, and whether it takes +14 hours (840) is
  not established.

A name is read by its SHAPE, not looked up: a server need not have the
tz database (``zoneinfo`` on Windows needs a package this project does
not ship), and a list of names typed here would go stale as the
database renames zones.  The shape is an area of the database, then one
or two parts of letters, digits, ``_``, ``+`` and ``-``; or a name of
one word from :data:`ONE_WORD_ZONES`; or a name of the ``Etc`` area,
which are listed whole.  A value of another shape -- an abbreviation,
an index, a word with a space or a quote in it -- is not read, and the
parser says so in a row of ``dropped_tier3_sections``
(:func:`unread_zone_row`) that names the path and not the value.  A
name of the right shape that the TARGET's own list does not hold is
written as it stands; whether a device refuses it is not established
for each platform, and the vendor pages say so.

What is not done here: a config that states no zone gives the tree
none, and so the output states none, and the target keeps its own
default -- UTC on Junos ("The default local time zone on a router or a
switching device is UTC", the page above), and on the others whatever
the device had.  What a platform does with a zone that is not stated is a fact
about the source, and is not read yet.  The two codecs that do not
read a zone declare ``/system/timezone`` unsupported, so a job onto
them from a config that states one is ``partial`` and says why.
"""

from __future__ import annotations

import re

from ._said import review_line

#: The tree's name for UTC.
UTC = "UTC"

#: Names of the database that are UTC under another name; each is read
#: as :data:`UTC`, so that a job between two platforms that spell it
#: differently is no change.
UTC_ALIASES = frozenset({
    "UTC", "UCT", "Universal", "Zulu",
    "Etc/UTC", "Etc/UCT", "Etc/Universal", "Etc/Zulu",
})

#: The names of one word in the tz database (its ``backward`` and
#: fixed-offset names), and nothing else of one word.
ONE_WORD_ZONES = frozenset({
    "CET", "CST6CDT", "Cuba", "EET", "EST", "EST5EDT", "Egypt", "Eire",
    "GB", "GB-Eire", "GMT", "GMT+0", "GMT-0", "GMT0", "Greenwich",
    "HST", "Hongkong", "Iceland", "Iran", "Israel", "Jamaica", "Japan",
    "Kwajalein", "Libya", "MET", "MST", "MST7MDT", "NZ", "NZ-CHAT",
    "Navajo", "PRC", "PST8PDT", "Poland", "Portugal", "ROC", "ROK",
    "Singapore", "Turkey", "W-SU", "WET",
}) | UTC_ALIASES

#: The names of the ``Etc`` area, whole: the fixed offsets, which run
#: from ``Etc/GMT-14`` to ``Etc/GMT+12``, and the names of UTC and GMT.
ETC_ZONES = frozenset(
    {f"Etc/GMT-{n}" for n in range(1, 15)}
    | {f"Etc/GMT+{n}" for n in range(1, 13)}
    | {"Etc/GMT", "Etc/GMT0", "Etc/GMT+0", "Etc/GMT-0", "Etc/Greenwich"}
    | {name for name in UTC_ALIASES if name.startswith("Etc/")}
)

#: The names of an area of the database whose letter case is not each
#: run of letters capitalised (tz database 2026f).  AOS-CX prints a
#: name in lower case, and these are the names whose case
#: :func:`aoscx_zone` cannot give back by that rule.
#: ``tests/unit/migration/test_time_zones.py`` holds the rule and this
#: set to every name of the database on the machine that runs it.
MIXED_CASE_ZONES = frozenset({
    "Africa/Dar_es_Salaam", "America/Argentina/ComodRivadavia",
    "America/Knox_IN", "America/Port-au-Prince", "America/Port_of_Spain",
    "Antarctica/DumontDUrville", "Antarctica/McMurdo", "Australia/ACT",
    "Australia/LHI", "Australia/NSW", "Brazil/DeNoronha",
    "Chile/EasterIsland", "Europe/Isle_of_Man", "Mexico/BajaNorte",
    "Mexico/BajaSur",
})

#: The names whose case is held whole, by their lower case.
_BY_LOWER_CASE = {
    name.lower(): name for name in ONE_WORD_ZONES | ETC_ZONES | MIXED_CASE_ZONES
}

#: A run of lower-case letters, which :func:`aoscx_zone` capitalises.
_LETTERS_RE = re.compile(r"[a-z]+")

#: A name of an area of the tz database and one or two parts: the
#: areas a name of two or three parts begins with (``Etc`` is listed
#: whole, in :data:`ETC_ZONES`).  ``fullmatch`` only; no part can take
#: the ``/`` between two, so the pattern does not search again inside a
#: run it has crossed.
_AREA_NAME_RE = re.compile(
    r"(?:Africa|America|Antarctica|Arctic|Asia|Atlantic|Australia|Brazil"
    r"|Canada|Chile|Europe|Indian|Mexico|Pacific|US)"
    r"(?:/[A-Za-z0-9_+\-]+){1,2}"
)

#: The longest name read.  The longest name of the database is 32
#: characters; past this a value is not a zone, whatever its shape.
LONGEST = 64

#: Junos's offset form: ``GMT``, a sign and a number of hours.
_JUNOS_OFFSET_RE = re.compile(r"GMT([+-])([0-9]{1,2})")

#: An offset as ``clock timezone <label> <hours> <minutes>`` writes it:
#: a signed number of hours and a number of minutes.  ``fullmatch``
#: only.
_OFFSET_HOURS_RE = re.compile(r"[+-]?[0-9]{1,2}")
_OFFSET_MINUTES_RE = re.compile(r"[0-9]{1,2}")
#: An offset as AOS-S's ``time timezone <minutes>`` writes it: a
#: signed number of minutes.  ``fullmatch`` only.
_OFFSET_IN_MINUTES_RE = re.compile(r"[+-]?[0-9]{1,4}")

#: A fixed offset of the database: ``Etc/GMT``, a sign and a number of
#: hours, the sign POSIX's (``Etc/GMT+5`` is five hours BEHIND UTC).
_ETC_OFFSET_RE = re.compile(r"Etc/GMT([+-])([0-9]{1,2})")


def zone_name(written: str) -> str | None:
    """The tree's name for a zone a config writes, or ``None`` where
    *written* is not a name of the tz database by its shape.

    A name of UTC is read as :data:`UTC`; any other name is kept as it
    is written, its letter case included (the database's names are
    case-sensitive).

    Args:
        written: The value as the config writes it, its quotes taken
            off.

    Returns:
        The name, or ``None``.
    """
    if not written or len(written) > LONGEST:
        return None
    if written in UTC_ALIASES:
        return UTC
    if written in ONE_WORD_ZONES or written in ETC_ZONES:
        return written
    if _AREA_NAME_RE.fullmatch(written):
        return written
    return None


def aoscx_zone(written: str) -> str | None:
    """The tree's name for an AOS-CX ``clock timezone`` value, or
    ``None``.

    AOS-CX prints the name in lower case.  A value in lower case is
    given back its case: a name of :data:`ONE_WORD_ZONES`,
    :data:`ETC_ZONES` or :data:`MIXED_CASE_ZONES` whole, any other by
    capitalising each run of letters (``us`` is the area ``US``).  A
    value with a capital letter in it is read as it stands.  Either
    way the name is then read by :func:`zone_name`.

    Args:
        written: The value as the config writes it.

    Returns:
        The name, or ``None``.
    """
    if not written or len(written) > LONGEST:
        return None
    if written != written.lower():
        return zone_name(written)
    whole = _BY_LOWER_CASE.get(written)
    if whole is not None:
        return zone_name(whole)
    cased = _LETTERS_RE.sub(lambda run: run.group(0).capitalize(), written)
    if cased.startswith("Us/"):
        cased = "US" + cased[2:]
    return zone_name(cased)


def aoscx_written(name: str) -> str:
    """How AOS-CX writes the tree's zone *name*: in lower case, as
    its printout has it."""
    return name.lower()


def junos_zone(written: str) -> str | None:
    """The tree's name for a Junos ``time-zone`` value, or ``None``.

    ``GMT+N`` and ``GMT-N`` are the database's ``Etc/GMT+N`` and
    ``Etc/GMT-N`` (both POSIX, both the same sign), within the range
    Junos takes, -14 to +12; ``GMT+0`` and ``GMT-0`` are names of
    their own.  Any other value is read by :func:`zone_name`.

    Args:
        written: The value as the config writes it, its quotes taken
            off.

    Returns:
        The name, or ``None``.
    """
    match = _JUNOS_OFFSET_RE.fullmatch(written)
    if match is not None:
        sign, hours = match.group(1), int(match.group(2))
        if hours == 0:
            return zone_name(f"GMT{sign}0")
        if (sign == "-" and hours <= 14) or (sign == "+" and hours <= 12):
            return f"Etc/GMT{sign}{hours}"
        return None
    return zone_name(written)


def junos_written(name: str) -> str:
    """How Junos writes the tree's zone *name*: ``Etc/GMT+N`` as its
    own ``GMT+N`` (the form its documentation gives), any other name
    as it is."""
    if name.startswith("Etc/GMT") and name[7:8] in ("+", "-") and name[8:].isdigit():
        return name[4:]
    return name


def offset_zone(hours: str, minutes: str) -> str | None:
    """The tree's name for a fixed offset from UTC, or ``None`` where no
    name of the database is that offset.

    The offset is *hours* east of UTC (``-5`` is five hours behind) and
    *minutes* more, as ``clock timezone <label> <hours> <minutes>``
    writes it.  A whole number of hours from -12 to +14 is the
    database's ``Etc`` name of it, whose sign is the other way round
    (``-5`` is ``Etc/GMT+5``), and no offset at all is :data:`UTC`.  An
    offset with minutes, or past those hours, is held by no name.

    Args:
        hours: The hours as the config writes them, a sign and one or
            two digits.
        minutes: The minutes as the config writes them.

    Returns:
        The name, or ``None``.
    """
    if not _OFFSET_HOURS_RE.fullmatch(hours) or not _OFFSET_MINUTES_RE.fullmatch(minutes):
        return None
    east = int(hours)
    if int(minutes) != 0:
        return None
    if east == 0:
        return UTC
    if -12 <= east <= 14:
        return f"Etc/GMT{'+' if east < 0 else '-'}{abs(east)}"
    return None


def utc_offset_of(name: str) -> int | None:
    """The hours east of UTC that the tree's zone *name* always is, for
    :data:`UTC` and the ``Etc/GMT`` names of an offset; ``None`` for any
    other name, which a platform takes by its name.

    The inverse of :func:`offset_zone`: ``offset_zone(str(h), "0")`` is
    *name* again.
    """
    if name == UTC:
        return 0
    match = _ETC_OFFSET_RE.fullmatch(name)
    if match is None or name not in ETC_ZONES:
        return None
    hours = int(match.group(2))
    if hours == 0:
        return None
    return -hours if match.group(1) == "+" else hours


def offset_form(name: str) -> str | None:
    """``<label> <hours> 0``, the words after ``clock timezone`` with
    which a platform that states a zone as an offset (IOS-XE, NX-OS,
    OS10) writes the tree's zone *name*; ``None`` for a name that is not
    one offset all year.

    The label is ``UTC`` and the offset (``UTC-5``), which the device
    shows and does not read as the offset.  It is at most six
    characters, inside Cisco's limits; whether IOS-XE, NX-OS and OS10
    take a sign and digits in it is not stated by Cisco or Dell, and not
    established.  The minutes are written, as a running configuration
    prints them.
    """
    hours = utc_offset_of(name)
    if hours is None:
        return None
    return f"{_offset_label(hours)} {hours} 0"


def _offset_label(hours: int) -> str:
    """``UTC`` and the offset (``UTC-5``), the label a renderer
    writes for a zone that is *hours* east of UTC all year."""
    return "UTC" if hours == 0 else f"UTC{hours:+d}"


def clock_timezone_lines(name: str, platform: str) -> list[str]:
    """The lines with which IOS-XE or NX-OS is given the tree's zone
    *name*: ``clock timezone`` for one that is an offset all year
    (:func:`offset_form`), and for any other a review line that holds the
    job -- the platform takes no name, and the summer-time rule of a
    named zone is not derived here.

    Args:
        name: The zone, a name of the tz database.
        platform: The platform's name, for the review line.

    Returns:
        The lines, ``!`` comments included.
    """
    form = offset_form(name)
    if form is not None:
        return [f"clock timezone {form}"]
    return ["! " + review_line(
        "clock timezone",
        f"the zone {name} is not written: {platform} takes an offset from "
        f"UTC and a summer-time rule, not a name, and no rule is derived "
        f"from the name here",
    )]


def clock_offset_zone(
    stated: list[str], *, minutes_optional: bool, summer_time: bool,
) -> tuple[str, list[str]]:
    """The zone the last ``clock timezone <label> <hours> [<minutes>]``
    line of an IOS-XE or NX-OS config states, and a row where it is not
    read.

    An offset with no ``clock summer-time`` in the config is the ``Etc``
    name of that offset (:func:`offset_zone`); its label is not read.
    With one, the zone is not one offset all year, and which zone keeps
    that rule is not read from the rule: a row, and no zone.  The row
    names the command and never the value.

    Args:
        stated: What follows ``clock timezone`` on each such line, in
            the config's order.
        minutes_optional: Whether the platform takes the line without
            its minutes (IOS-XE does; NX-OS does not).
        summer_time: Whether the config states ``clock summer-time``.

    Returns:
        The name, or ``""`` and the row.
    """
    if not stated:
        return "", []
    words = stated[-1].split()
    name: str | None = None
    if summer_time:
        why = "an offset kept with a summer-time rule, which is no one zone"
    elif len(words) == 3 or (minutes_optional and len(words) == 2):
        name = offset_zone(words[1], words[2] if len(words) == 3 else "0")
        why = "an offset the tz database has no name for"
    else:
        why = "not a form this parser reads"
    if name is None:
        return "", [unread_zone_row("clock timezone", why)]
    return name, []


def iosxr_clock_zone(
    stated: list[str], *, summer_time: bool,
) -> tuple[str, list[str]]:
    """The zone the last ``clock timezone`` line of an IOS XR config
    states, and a row where it is not read.

    ``<label> <region>``, where the region is not a number, is the
    form of IOS XR 7.x: the region is the zone, read as
    :func:`zone_name` reads a name.  Any other form is read as
    IOS-XE's ``<label> <hours> [<minutes>]``, the form of 32-bit IOS
    XR (:func:`clock_offset_zone`, ``clock summer-time`` included).
    The label is not read.  The row names the command and never the
    value.

    Args:
        stated: What follows ``clock timezone`` on each such line, in
            the config's order.
        summer_time: Whether the config states ``clock summer-time``.

    Returns:
        The name, or ``""`` and the row.
    """
    if not stated:
        return "", []
    words = stated[-1].split()
    if len(words) == 2 and not _OFFSET_HOURS_RE.fullmatch(words[1]):
        name = zone_name(words[1])
        if name is None:
            return "", [unread_zone_row(
                "clock timezone", "not a name of the tz database",
            )]
        return name, []
    return clock_offset_zone(
        stated, minutes_optional=True, summer_time=summer_time,
    )


def iosxr_clock_timezone_line(name: str) -> str:
    """``clock timezone <label> <name>``, the line with which IOS XR
    7.x is given the tree's zone *name*.

    The label is the name the router shows, which the tree does not
    hold: for UTC and the ``Etc/GMT`` names the label
    :func:`offset_form` writes (``UTC``, ``UTC-5``), and for any
    other name its last part (``Berlin`` for ``Europe/Berlin``).
    """
    hours = utc_offset_of(name)
    label = name.rsplit("/", 1)[-1] if hours is None else _offset_label(hours)
    return f"clock timezone {label} {name}"


def minute_offset_zone(
    stated: list[str], *, summer_time: bool,
) -> tuple[str, list[str]]:
    """The zone the last ``time timezone <minutes>`` line of an AOS-S
    config states, and a row where it is not read.

    An offset of whole hours with no ``time daylight-time-rule`` in the
    config is the ``Etc`` name of that offset (:func:`offset_zone`).
    With a rule, the zone is not one offset all year, and which zone
    keeps that rule is not read from the rule: a row, and no zone.  The
    row names the command and never the value.

    Args:
        stated: What follows ``time timezone`` on each such line, in
            the config's order.
        summer_time: Whether the config states ``time
            daylight-time-rule``.

    Returns:
        The name, or ``""`` and the row.
    """
    if not stated:
        return "", []
    words = stated[-1].split()
    name: str | None = None
    if summer_time:
        why = "an offset kept with a daylight-time rule, which is no one zone"
    elif len(words) == 1 and _OFFSET_IN_MINUTES_RE.fullmatch(words[0]):
        minutes = int(words[0])
        if minutes % 60 == 0:
            name = offset_zone(str(minutes // 60), "0")
        why = "an offset the tz database has no name for"
    else:
        why = "not a form this parser reads"
    if name is None:
        return "", [unread_zone_row("time timezone", why)]
    return name, []


def time_timezone_lines(name: str) -> list[str]:
    """The lines with which AOS-S is given the tree's zone *name*:
    ``time timezone <minutes>`` for one that is an offset all year
    (:func:`utc_offset_of`), and for any other a review line that holds
    the job -- AOS-S takes no name, and the daylight-time rule of a
    named zone is not derived here.

    Args:
        name: The zone, a name of the tz database.

    Returns:
        The lines, ``;`` comments included.
    """
    hours = utc_offset_of(name)
    if hours is not None:
        return [f"time timezone {hours * 60}"]
    return ["; " + review_line(
        "time timezone",
        f"the zone {name} is not written: AOS-S takes an offset from UTC "
        f"in minutes and a daylight-time rule, not a name, and no rule is "
        f"derived from the name here",
    )]


def opnsense_written(name: str) -> str:
    """How OPNsense writes the tree's zone *name*: UTC as
    ``Etc/UTC``, its default, and any other name as it is."""
    return "Etc/UTC" if name == UTC else name


def unread_zone_row(path: str, why: str) -> str:
    """The row of ``dropped_tier3_sections`` for a zone a config
    states in a form that is not read.

    The row names the path and says what the value is not; it never
    quotes the value, which is whatever was pasted.

    Args:
        path: Where the config states the zone, as its grammar writes
            the path (``system time-zone``).
        why: What the value is, in a few words (``not a name of the tz
            database``).

    Returns:
        The row.
    """
    return f"{path}: {why} -- the time zone is not translated"
