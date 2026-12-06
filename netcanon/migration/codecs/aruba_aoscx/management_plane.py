"""Aruba AOS-CX: the domain, the DNS resolvers, the NTP servers and the
time zone.

The forms, from HPE's AOS-CX command reference and the committed
inputs:

* ``ip dns domain-name <name> [vrf <name>]`` -- the domain a VRF's
  resolver appends; ``vrf`` defaults to ``default``.  "If a domain
  list is defined with ``ip dns domain-list``, the domain name
  defined with this command is ignored" (HPE, ``ip dns domain-name``,
  https://arubanetworking.hpe.com/techdocs/AOS-CX/10.15/HTML/fundamentals_8400/Content/Chp_DNS/DNS_cmds/ip-dns-dom-nam.htm).
* ``ip dns server-address <address> [vrf <name>]`` -- a resolver,
  "up to six", queried "in the order that they are defined"; with no
  VRF "the default VRF is used" (HPE, ``ip dns server-address``,
  https://arubanetworking.hpe.com/techdocs/AOS-CX/10.14/HTML/fundamentals_6200/Content/Chp_DNS/DNS_cmds/ip-dns-ser-add.htm).
* ``ntp server <address or name> [key <n>] [minpoll <n>] [maxpoll <n>]
  [burst | iburst] [prefer] [version <n>]`` -- "up to eight servers",
  an IPv4 or IPv6 address or a host name (HPE, ``ntp server``,
  https://arubanetworking.hpe.com/techdocs/AOS-CX/10.14/HTML/fundamentals_8400/Content/Chp_IniCfg/NTP_cmds/ntp-ser.htm).
* ``ntp vrf <name>`` -- the one VRF the NTP client reaches every
  server in; ``no ntp vrf`` returns it to the default VRF (HPE,
  ``ntp vrf``,
  https://arubanetworking.hpe.com/techdocs/AOS-CX/10.15/HTML/fundamentals_5420-6200/Content/Chp_IniCfg/NTP_cmds/ntp-vrf-10-5.htm).
* ``ntp enable`` -- "The NTP client is disabled by default" (HPE,
  ``ntp enable``,
  https://arubanetworking.hpe.com/techdocs/AOS-CX/10.15/HTML/fundamentals_5420-6200/Content/Chp_IniCfg/NTP_cmds/ntp-ena-10.htm).

* ``clock timezone <name>`` -- the zone, a name of the tz database in
  lower case: two committed inputs print ``clock timezone
  america/los_angeles``.  HPE's command reference was not read for
  this (``netcanon/migration/_time_zones.py`` says what is not
  established).

What the tree holds is a server's address and nothing else, in the
global table (``server_elsewhere_rows``).  So the parser reads:

* a resolver of the ``default`` VRF, in the order of its lines; one of
  another VRF -- ``mgmt`` in every committed input that has one -- is
  left out, and one row says how many;
* the time servers, where ``ntp enable`` is stated and the client's
  VRF is ``default``.  Of a client that is not enabled every server is
  a statement the switch holds and does not run, left out and said
  (``left_out_rows``, kind ``unpolled``); of a client in another VRF
  every server is left out, and one row says how many.  The tree
  holds no polling, so ``burst``, ``iburst``, the poll interval and
  the version are read and not kept (as on AOS-S); nor a key or
  ``prefer``, which are not polling, and one row each says how many
  servers had one.  A line whose tail is not those options is not
  read, and keeps its row;
* the domain of the ``default`` VRF.  One of another VRF is not read,
  and keeps its row, as is one a ``default``-VRF domain list makes the
  switch ignore;
* the zone of the last ``clock timezone <name>`` line, given back its
  case (``aoscx_zone``).  A value that is not a name of the database
  is a row, which says so and does not quote it.

The renderer writes what it is given in the forms above, with no VRF:
and the zone in lower case.  A resolver or a time server AOS-CX is not
given -- one past the sixth
or the eighth, an address it does not take there -- is a review line,
said as the job's warning.  ``logging`` is not read or written: no
committed input has a syslog server, and its grammar is not
established here.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from ..._said import review
from ..._tier3_detection import left_out_rows
from ..._time_zones import aoscx_zone, unread_zone_row
from ...limits import ticked
from .._helpers import Uniques, server_elsewhere_rows

#: The VRF a line with no ``vrf`` names, and the one a server must be
#: in to be the tree's.
DEFAULT_VRF = "default"

#: How many resolvers and time servers an AOS-CX switch takes (HPE's
#: "up to six" and "up to eight", in the pages above).
MOST_RESOLVERS = 6
MOST_TIME_SERVERS = 8

#: The kind of :func:`netcanon.migration._tier3_detection.left_out_rows`
#: a time server of a client that is not enabled is left out as.
UNPOLLED = "unpolled"

#: The options of ``ntp server`` that are one word, and those that take
#: a number.  ``burst`` and ``iburst`` are one choice.
_NTP_FLAGS = frozenset({"burst", "iburst", "prefer"})
_NTP_NUMBERED = frozenset({"key", "minpoll", "maxpoll", "version"})
#: The most words those options make: ``key``, ``minpoll``, ``maxpoll``
#: and ``version`` with their numbers, one of the bursts and ``prefer``.
_MOST_NTP_OPTION_WORDS = 10


def an_address(value: str) -> bool:
    """Whether *value* is an IPv4 or IPv6 address with no scope, which
    is what ``ip dns server-address`` takes and the first of what
    ``ntp server`` takes."""
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    return getattr(address, "scope_id", None) is None


def a_domain_name(value: str) -> bool:
    """Whether *value* is shaped as a domain name: ASCII letters, digits,
    ``-`` and ``.``, beginning with a letter or a digit, and no longer
    than the 253 characters a name's text may have (RFC 1035).  ``vrf``
    alone is the first word of the VRF form."""
    return (
        0 < len(value) <= 253
        and value[0].isascii()
        and value[0].isalnum()
        and all(c.isascii() and (c.isalnum() or c in "-.") for c in value)
        and value.lower() != "vrf"
    )


def a_host(value: str) -> bool:
    """Whether *value* is what ``ntp server`` takes: an address, or a
    host name, which is shaped as a domain name and holds a letter
    (``1.2.3`` is neither)."""
    return an_address(value) or (
        a_domain_name(value) and any(c.isalpha() for c in value)
    )


def _vrf_of(tail: Sequence[str]) -> str | None:
    """The VRF a tail ``[vrf <name>]`` names: :data:`DEFAULT_VRF` for no
    tail, the name for ``vrf <name>``, and ``None`` for any other."""
    if not tail:
        return DEFAULT_VRF
    if len(tail) == 2 and tail[0].lower() == "vrf":
        return tail[1]
    return None


def _ntp_options(tail: Sequence[str]) -> set[str] | None:
    """The options of ``ntp server`` *tail* holds, each at most once, in
    lower case; ``None`` where *tail* is not such options."""
    if len(tail) > _MOST_NTP_OPTION_WORDS:
        return None
    seen: set[str] = set()
    words = iter(tail)
    for word in words:
        option = word.lower()
        if option in seen or (option in {"burst", "iburst"} and seen & {"burst", "iburst"}):
            return None
        seen.add(option)
        if option in _NTP_FLAGS:
            continue
        if option not in _NTP_NUMBERED:
            return None
        number = next(words, "")
        if not (number.isascii() and number.isdigit()):
            return None
    return seen


#: The options of a time server the tree holds no form for, and are not
#: polling: what each row says of the servers that had one.
_NOT_CARRIED = {
    "key": "authenticated with a key (key <n>): the tree has no form for a server's key",
    "prefer": "marked prefer: the tree has no form for a preferred server",
}


@dataclass
class Read:
    """What the parser takes from the management plane.

    Attributes:
        domain: The ``default`` VRF's domain, or ``""``.
        dns_servers: The ``default`` VRF's resolvers, in order.
        ntp_servers: The time servers of an enabled client in the
            ``default`` VRF, in order.
        timezone: The zone, a name of the tz database, or ``""``.
        rows: The rows for the servers left out.
        taken: The lines read, by their text: a line in column 0 no
            reader takes is a row of its own
            (``parse._rows_for_what_no_reader_takes``).
    """

    domain: str = ""
    dns_servers: list[str] = field(default_factory=list)
    ntp_servers: list[str] = field(default_factory=list)
    timezone: str = ""
    rows: list[str] = field(default_factory=list)
    taken: set[str] = field(default_factory=set)


def read_management_plane(raw: str) -> Read:
    """Read the domain, the resolvers, the time servers and the zone of
    *raw*.

    Args:
        raw: The text the readers of the parse are given, its banners
            emptied; each line in column 0 is asked, as
            ``_tier3_detection.unread_top_level_rows`` asks it.

    Returns:
        What is read, the rows for what is left out, and the lines
        taken.
    """
    read = Read()
    once = Uniques()
    resolvers_elsewhere: dict[tuple[str, str], None] = {}
    domain = ""
    domain_lines: list[str] = []
    domain_listed = False
    time_servers: dict[str, None] = {}
    # The servers that had each option the tree holds no form for.
    with_option: dict[str, dict[str, None]] = {option: {} for option in _NOT_CARRIED}
    ntp_vrf = DEFAULT_VRF
    ntp_enabled = False
    zones: list[str] = []
    zone_lines: list[str] = []
    for line in ticked(raw.splitlines()):
        if not line[:1].isalpha():
            continue
        words = line.split()
        lowered = [w.lower() for w in words[:3]]
        if lowered[:2] == ["ntp", "server"]:
            options = _ntp_options(words[3:]) if len(words) > 2 else None
            if options is not None and a_host(words[2]):
                time_servers[words[2]] = None
                for option in options & with_option.keys():
                    with_option[option][words[2]] = None
                read.taken.add(line)
        elif lowered[:2] == ["ntp", "vrf"] and len(words) == 3:
            ntp_vrf = words[2]
            read.taken.add(line)
        elif lowered == ["ntp", "enable"] and len(words) == 2:
            ntp_enabled = True
            read.taken.add(line)
        elif lowered[:2] == ["clock", "timezone"] and len(words) == 3:
            zones.append(words[2])
            zone_lines.append(line)
        elif lowered[:2] != ["ip", "dns"] or len(words) < 4:
            continue
        elif lowered[2] == "server-address":
            vrf = _vrf_of(words[4:])
            if vrf is None or not an_address(words[3]):
                continue
            if vrf == DEFAULT_VRF:
                once.add(read.dns_servers, words[3])
            else:
                resolvers_elsewhere[(vrf, words[3])] = None
            read.taken.add(line)
        elif lowered[2] == "domain-name":
            if a_domain_name(words[3]) and _vrf_of(words[4:]) == DEFAULT_VRF:
                domain = words[3]
                domain_lines.append(line)
        elif lowered[2] == "domain-list":
            domain_listed = domain_listed or _vrf_of(words[4:]) == DEFAULT_VRF
    if domain and not domain_listed:
        # A printout holds one; of two, the last is kept, as the
        # command replaces the VRF's domain.
        read.domain = domain
        read.taken.update(domain_lines)
    if zones:
        # Of several lines the last is read, as the other parsers of
        # _time_zones.py read theirs; a printout states one.
        read.timezone = aoscx_zone(zones[-1]) or ""
        if not read.timezone:
            read.rows.append(unread_zone_row(
                "clock timezone", "not a name of the tz database",
            ))
        read.taken.update(zone_lines)
    if not ntp_enabled:
        read.rows += left_out_rows((UNPOLLED, ("ntp", "server")) for _ in time_servers)
    elif ntp_vrf != DEFAULT_VRF:
        read.rows += server_elsewhere_rows("ntp server", len(time_servers), "ntp vrf <name>")
    else:
        read.ntp_servers = list(time_servers)
        for option, what in _NOT_CARRIED.items():
            if with_option[option]:
                read.rows.append(
                    f"ntp server: {len(with_option[option])} server(s) {what}; not translated",
                )
    read.rows += server_elsewhere_rows(
        "ip dns server-address", len(resolvers_elsewhere),
        "ip dns server-address <address> vrf <name>",
    )
    return read


# ---------------------------------------------------------------------------
# The renderer's half
# ---------------------------------------------------------------------------


def _review(why: str) -> str:
    return f"! review: {review(why)}"


def management_lines(
    domain: str, dns_servers: Iterable[str], ntp_servers: Iterable[str],
) -> list[str]:
    """The management plane of an AOS-CX output.

    Args:
        domain: The tree's domain; it is written as it stands
            (``one_value_tree`` has left out one that is not one word).
        dns_servers: The tree's resolvers.
        ntp_servers: The tree's time servers.

    Returns:
        The lines, none where the tree has none of these; a value
        AOS-CX is not given is a review line, said as the job's
        warning (:func:`netcanon.migration._said.review`).
    """
    lines: list[str] = []
    if domain:
        lines.append(f"ip dns domain-name {domain}")
    resolvers = 0
    for server in ticked(dns_servers):
        if not an_address(server) or ipaddress.ip_address(server).is_unspecified:
            lines.append(_review(
                "a DNS resolver of the source is not written: it is no address AOS-CX "
                "can be given there (a name, the unspecified address, or an address "
                "with a scope)",
            ))
        elif resolvers == MOST_RESOLVERS:
            lines.append(_review(
                "a DNS resolver of the source after the sixth is not written: AOS-CX "
                "takes six",
            ))
        else:
            resolvers += 1
            lines.append(f"ip dns server-address {server}")
    taken: list[str] = []
    for server in ticked(ntp_servers):
        if not a_host(server) or (
            an_address(server) and ipaddress.ip_address(server).is_unspecified
        ):
            lines.append(_review(
                "a time server of the source is not written: it is no address or host "
                "name AOS-CX can be given there",
            ))
        elif len(taken) == MOST_TIME_SERVERS:
            lines.append(_review(
                "a time server of the source after the eighth is not written: AOS-CX "
                "takes eight",
            ))
        else:
            taken.append(server)
    if taken:
        lines += [f"ntp server {server}" for server in taken]
        # The client is disabled by default; the source's servers were
        # polled, or the tree would not hold them.
        lines.append("ntp enable")
    return lines
