"""The static routes an IOS-XE NETCONF document states, which the parser
does not read: a row for each place that states one, and the job is
``partial`` for it.

A document states them in the model of whoever wrote it, and in more
than one where the device answers in each:

* the native ``<ip><route>``, whose entries, in a VRF too, have a
  ``<prefix>`` (the IOS XE 17.17 programmability guide prints both);
* the native ``<ipv6><route>``.  UNVERIFIED: no page read names what is
  below it, so any value there has a row that holds the job.  A mere
  setting of IPv6 static routing has it too, which errs towards saying
  more, and the row says "static route settings";
* OpenConfig's and the IETF's ``<static-routes>``, whose entries have a
  ``<prefix>`` (``static``) or a ``<destination-prefix>`` (``route``,
  RFC 8349, and RFC 8022 and its drafts before it).

A container that states no destination holds no route: a device may
answer with the containers alone.  A ``<state>`` below one is what the
device does, not what it is told.  :mod:`.not_read` has a row for an
element above each of these all the same, which names it and does not
say that a route is lost.
"""

from __future__ import annotations

from collections.abc import Iterator
from xml.etree import ElementTree as ET

from ..._tier3_detection import opnsense_element_row, row_that_holds_the_job
from ...limits import tick

#: The leaf that is the destination of a route, by the native IPv4
#: model, OpenConfig and the IETF's.
_DESTINATION = frozenset({"prefix", "destination-prefix"})

#: The native elements that hold a ``<route>`` container.
_NATIVE_FAMILIES = frozenset({"ip", "ipv6"})

#: How many tags of a place its row shows, and how many places have a
#: row of their own: a document is nested as deep, and states as many,
#: as its text says.
_DEEPEST = 16
_SHOWN = 20


def _local(element: ET.Element) -> str:
    """The local name of *element*; ``""`` for a comment or a processing
    instruction, whose tag is not a string."""
    return element.tag.rpartition("}")[2] if isinstance(element.tag, str) else ""


def _states_a_route(container: ET.Element, *, any_value: bool) -> bool:
    """Whether *container* holds the destination of a route, or, where
    *any_value*, a value at all."""
    waiting = list(container)
    while waiting:
        tick()
        element = waiting.pop()
        name = _local(element)
        if not name or name == "state":
            continue
        if (any_value or name in _DESTINATION) and (element.text or "").strip():
            return True
        waiting.extend(element)
    return False


def _places(root: ET.Element) -> Iterator[str]:
    """Each container of static routes of *root* that states one, in
    document order: its path, and what it states."""
    path = [_local(root)]
    levels = [iter(root)]
    while levels:
        tick()
        child = next(levels[-1], None)
        if child is None:
            levels.pop()
            path.pop()
            continue
        name = _local(child)
        if not name:
            continue
        native = name == "route" and path[-2:-1] == ["native"] and path[-1] in _NATIVE_FAMILIES
        if native or name == "static-routes":
            unnamed = native and path[-1] == "ipv6"
            if _states_a_route(child, any_value=unnamed):
                place = opnsense_element_row([*path[:_DEEPEST], name], holds=True)
                yield f"{place}: static route{' settings' if unnamed else 's'}"
            continue
        path.append(name)
        levels.append(iter(child))


def static_route_rows(root: ET.Element) -> list[str]:
    """The rows for the static routes the document *root* states, one a
    place, by its tags and never a value; past :data:`_SHOWN` places one
    row counts the rest."""
    places = list(dict.fromkeys(_places(root)))
    rows = [
        f"{place}, which this parser does not read; not translated"
        for place in places[:_SHOWN]
    ]
    if more := len(places) - len(rows):
        rows.append(f"({more} more places with static routes, which this parser does not read; not translated)")
    return [row_that_holds_the_job(row) for row in rows]
