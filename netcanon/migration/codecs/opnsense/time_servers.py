"""OPNsense: the time servers ntpd polls.

The forms, from OPNsense's own source (``opnsense/core``) and its
manual:

* ``<system><timeservers>`` -- the servers, joined by one space: the
  page that edits them saves ``implode(' ', ...)`` of its rows and
  unsets the setting when the list is empty
  (``src/www/services_ntpd.php``).  ntpd runs where the setting is
  present (``ntpd_enabled()``, ``src/etc/inc/plugins.inc.d/ntpd.inc``),
  and "NTPs is disabled if no Time servers are configured"
  (https://docs.opnsense.org/manual/ntpd.html).  Each word of the
  setting (``explode(' ', ...)``) is written into ntpd's configuration
  as ``server <word>``, or ``pool <word>``.
* ``<ntpd><prefer>``, ``<ntpd><noselect>``, ``<ntpd><iburst>`` and
  ``<ntpd><ispool>`` -- the servers each option is for, joined the same
  way and matched to a server by its exact text (``in_array``):
  ``prefer`` "Marks the server as preferred"; ``noselect`` "Marks the
  server as unused, except for display purposes" -- it is polled and
  "discarded by the selection algorithm"; ``iburst`` is a way of
  polling; and a server is written ``pool`` where ``ispool`` names it
  or its name ends in ``.pool.ntp.org`` (``ntpd.inc``).
* the other children of ``<ntpd>`` -- the service's own settings:
  ``<interface>``, the "Interfaces to listen on and send outgoing
  queries", and those of the time OPNsense serves its own clients.

What the tree holds is a server's address or name and nothing else.
So the parser reads each word of ``<timeservers>`` that is an address
or a host name, in order, but one marked ``noselect``: the source polls
it and takes no time from it, and on another device it would be a
server like the rest.  It is left out, and one row says how many.  The
tree holds no polling, so ``iburst`` is read and not kept (as on AOS-S
and AOS-CX); nor ``prefer``, nor that a server is a pool, which are not
polling, and one row each says how many servers had one.  A word that
is no address or host name is not read, and one row says how many; a
child of ``<ntpd>`` that holds anything else, one row names.

The renderer writes the servers it is given as ``<timeservers>``,
joined by one space.  A server that is no address or host name --
which ``explode`` would cut in two, or ntpd not take -- is left out
under a review comment, said as the job's warning.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

from ..._comments import comment_text
from ..._said import review
from ...limits import ticked
from .._xml_text import counted

#: The children of ``<ntpd>`` that are lists of the servers an option
#: is for.
OPTIONS = ("prefer", "noselect", "iburst", "ispool")

#: The end of a name OPNsense always writes as a ``pool`` (``ntpd.inc``:
#: ``preg_match("/\.pool\.ntp\.org$/", $ts)``).
POOL_SUFFIX = ".pool.ntp.org"

#: How many tags of ``<ntpd>`` its row names, and how much of each.
_MOST_TAGS_NAMED = 4
_MOST_OF_A_TAG = 32


def an_address(value: str) -> bool:
    """Whether *value* is an IPv4 or IPv6 address with no scope and not
    the unspecified address: an address another device can be given as
    a time server."""
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    return getattr(address, "scope_id", None) is None and not address.is_unspecified


def a_host(value: str) -> bool:
    """Whether *value* is a time server as a word: an address
    (:func:`an_address`), or a host name -- ASCII letters, digits, ``-``
    and ``.``, beginning with a letter or a digit, holding a letter
    (``1.2.3`` is neither), and no longer than the 253 characters a
    name's text may have (RFC 1035)."""
    if an_address(value):
        return True
    return (
        0 < len(value) <= 253
        and value[0].isascii()
        and value[0].isalnum()
        and all(c.isascii() and (c.isalnum() or c in "-.") for c in value)
        and any(c.isalpha() for c in value)
    )


@dataclass
class Read:
    """What the parser takes from ``<timeservers>`` and ``<ntpd>``.

    Attributes:
        servers: The servers of the tree, in order, each once.
        rows: The rows for what is not translated.
    """

    servers: list[str] = field(default_factory=list)
    rows: list[str] = field(default_factory=list)


def _words(text: str | None) -> list[str]:
    """The words of a setting OPNsense splits on one space, the empty
    ones a run of spaces makes left out."""
    return [word for word in ticked((text or "").split(" ")) if word]


def _other_settings(ntpd: ET.Element | None) -> str | None:
    """The row for the children of ``<ntpd>`` that are not a list of
    servers and hold something, or ``None``.  It names a few of their
    tags, and never a value."""
    if ntpd is None:
        return None
    tags: dict[str, None] = {}
    for child in ticked(ntpd):
        if child.tag in OPTIONS or not ((child.text or "").strip() or len(child)):
            continue
        tag = child.tag if isinstance(child.tag, str) else "?"
        tags[tag if len(tag) <= _MOST_OF_A_TAG else tag[:_MOST_OF_A_TAG] + "..."] = None
    if not tags:
        return None
    named = [f"<{tag}>" for tag in list(tags)[:_MOST_TAGS_NAMED]]
    more = len(tags) - len(named)
    if more:
        named.append(f"and {more} more")
    return f"<ntpd>: the NTP service's own settings ({', '.join(named)}); not translated"


def read_time_servers(root: ET.Element) -> Read:
    """Read the time servers of the document *root*.

    Args:
        root: The ``<opnsense>`` element.

    Returns:
        The servers and the rows for what is left out.
    """
    read = Read()
    ntpd = root.find("ntpd")
    listed = {option: set(_words(ntpd.findtext(option))) for option in OPTIONS} if (
        ntpd is not None
    ) else {option: set() for option in OPTIONS}
    servers: dict[str, None] = {}
    unread = 0
    # The servers that had each mark the tree holds no form for.
    marked: dict[str, dict[str, None]] = {"noselect": {}, "prefer": {}, "pool": {}}
    for word in _words(root.findtext("system/timeservers")):
        if not a_host(word):
            unread += 1
            continue
        if word in listed["noselect"]:
            marked["noselect"][word] = None
            continue
        servers[word] = None
        if word in listed["prefer"]:
            marked["prefer"][word] = None
        if word in listed["ispool"] or word.endswith(POOL_SUFFIX):
            marked["pool"][word] = None
    read.servers = list(servers)
    here = "<system><timeservers>"
    if unread:
        read.rows.append(
            f"{here}: {unread} word(s) that are neither an address another device "
            f"can be given nor a host name; not translated",
        )
    if marked["noselect"]:
        read.rows.append(
            f"{here}: {len(marked['noselect'])} server(s) marked noselect in <ntpd>, "
            f"which the source polls and takes no time from: the tree has no form "
            f"for such a server; not translated",
        )
    if marked["prefer"]:
        read.rows.append(
            f"{here}: {len(marked['prefer'])} server(s) marked prefer in <ntpd>: the "
            f"tree has no form for a preferred server; not translated",
        )
    if marked["pool"]:
        read.rows.append(
            f"{here}: {len(marked['pool'])} server(s) the source runs as a pool "
            f"(named in <ntpd><ispool>, or a name under pool.ntp.org), many servers "
            f"to a name: the tree has no form for a pool, and each is translated "
            f"as one server of that name",
        )
    other = _other_settings(ntpd)
    if other is not None:
        read.rows.append(other)
    return read


# ---------------------------------------------------------------------------
# The renderer's half
# ---------------------------------------------------------------------------


def write_time_servers(sys_el: ET.Element, servers: Iterable[str]) -> None:
    """Write the tree's time servers under ``<system>``.

    Args:
        sys_el: The output's ``<system>`` element.
        servers: The tree's time servers.

    A server that is no address or host name (:func:`a_host`) is left
    out under a review comment, said as the job's warning
    (:func:`netcanon.migration._said.review`); the rest are written,
    each once, as ``<timeservers>``, joined by one space.  Nothing is
    written where none is left.
    """
    written: dict[str, None] = {}
    for server in counted(servers, sys_el, 2):
        if a_host(server):
            written[server] = None
            continue
        sys_el.append(ET.Comment(" " + comment_text("review: " + review(
            "a time server of the source is not written: it is no address or host "
            "name OPNsense can be given there",
        ), "xml") + " "))
    if written:
        ET.SubElement(sys_el, "timeservers").text = " ".join(written)
