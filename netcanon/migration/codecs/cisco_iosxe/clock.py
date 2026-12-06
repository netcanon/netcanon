"""The time zone on IOS-XE over NETCONF, in Cisco's native model.

IOS-XE states its zone in the container ``/native/clock/timezone``
(Cisco-IOS-XE-native; the YangModels repository,
``vendor/cisco/xe/17121`` for IOS-XE 17.12): ``zone``, "Name of time
zone", a string; ``hours``, an ``int8`` from -23 to 23; and
``minutes``, from 0 to 59 -- the CLI's ``clock timezone <zone> <hours>
[<minutes>]`` as elements.  Summer time is the container
``/native/clock/summer-time`` beside it, a rule of its own.  A fourth
leaf, ``offset`` (``+`` or ``-``), is marked obsolete.

Read as the IOS-XE CLI parser reads that line
(:func:`netcanon.migration._time_zones.clock_offset_zone`): an offset
in whole hours, -12 to +14, with no ``summer-time`` beside it, is the
database's fixed zone of that offset (``-5`` is ``Etc/GMT+5``); the
label is not read.  An offset kept with a summer-time rule, one with
minutes or past those hours, an ``offset`` leaf, and a value that is
not a number, is a row and no zone.  ``summer-time`` and every other
element of ``clock`` are rows of :mod:`.not_read`.

Written as the CLI renderer writes the line
(:func:`netcanon.migration._time_zones.offset_form`): UTC and a fixed
offset under a label of ``UTC`` and the offset (``UTC-5``, ``-5``,
``0``); any other name is an XML comment that holds the job, since no
summer-time rule is derived from a name here.
"""

from __future__ import annotations

import re
from xml.etree import ElementTree as ET

from ..._comments import comment_text
from ..._said import review_line
from ..._time_zones import clock_offset_zone, offset_form, unread_zone_row
from ...limits import ticked

#: A number as the native model's ``int8`` leaves hold one.
_A_NUMBER = re.compile(r"[+-]?[0-9]{1,3}")


def _local(tag: object) -> str:
    """The local name of a Clark-notation *tag*, or ``""``."""
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _child(element: ET.Element | None, local: str) -> ET.Element | None:
    """The first child of *element* named *local*, or ``None``."""
    if element is None:
        return None
    return next((c for c in element if _local(c.tag) == local), None)


def _text(element: ET.Element | None) -> str:
    """The text of *element*, stripped, or ``""``."""
    if element is None or element.text is None:
        return ""
    return element.text.strip()


def clock_of(root: ET.Element) -> ET.Element | None:
    """The ``clock`` container of the first ``native`` element of the
    document *root*, or ``None``."""
    for element in ticked(root.iter()):
        if _local(element.tag) == "native":
            return _child(element, "clock")
    return None


def timezone_of(root: ET.Element) -> ET.Element | None:
    """The ``timezone`` container :func:`read_timezone` reads, or
    ``None``."""
    return _child(clock_of(root), "timezone")


def read_timezone(root: ET.Element) -> tuple[str, list[str]]:
    """The zone the document *root* states, and a row where it is not
    read.

    Returns:
        The name, or ``""`` and the row (none where no zone is stated).
    """
    clock = clock_of(root)
    timezone = _child(clock, "timezone")
    if timezone is None:
        return "", []
    hours = _text(_child(timezone, "hours"))
    minutes = _text(_child(timezone, "minutes"))
    if (
        _child(timezone, "offset") is not None
        or not _A_NUMBER.fullmatch(hours)
        or (minutes and not _A_NUMBER.fullmatch(minutes))
    ):
        return "", [unread_zone_row("clock timezone", "not a form this parser reads")]
    # The label is not read: a word in its place, so that a label with
    # white space in it (the leaf is any string) is no word of the line.
    stated = f"label {hours} {minutes}" if minutes else f"label {hours}"
    return clock_offset_zone(
        [stated],
        minutes_optional=True,
        summer_time=_child(clock, "summer-time") is not None,
    )


def put_timezone(native: ET.Element, name: str) -> None:
    """Write the tree's zone *name* under *native*: a ``clock`` container
    for UTC and a fixed offset, and for any other name an XML comment
    that holds the job."""
    form = offset_form(name)
    if form is None:
        native.append(ET.Comment(" " + comment_text(review_line(
            "clock timezone",
            f"the zone {name} is not written: IOS-XE takes an offset from "
            f"UTC and a summer-time rule, not a name, and no rule is derived "
            f"from the name here",
        ), "xml") + " "))
        return
    label, hours, minutes = form.split()
    timezone = ET.SubElement(ET.SubElement(native, "clock"), "timezone")
    ET.SubElement(timezone, "zone").text = label
    ET.SubElement(timezone, "hours").text = hours
    ET.SubElement(timezone, "minutes").text = minutes
