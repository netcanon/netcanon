"""
The static routes of an NX-OS config: ``ip route`` and ``ipv6 route``, at
the top level and in a ``vrf context``.

Cisco, *Nexus 9000 Series NX-OS Unicast Routing Configuration Guide 9.x*,
"Configuring Static Routing"::

    ip route {ip-prefix | ip-addr/ip-mask} {...}
        [name nexthop-name] [tag tag-value] [pref] [track number]
        [vrf name]

The preference stands after a name and a tag.  Read right behind the next
hop only, it was lost where either was stated: a backup route became the
equal of the route it stands behind.  The 9.3 command reference writes
``vrf <name>`` right after the next hop, so it is read there too.
"""

from __future__ import annotations

import re

from .._route_words import RouteWords, StaticRoutes, begins_a_destination

_WORDS = RouteWords(
    takes={"name": 1, "tag": 1, "track": 1, "vrf": 1},
    not_carried={
        "track": "the source takes each down while the object it tracks is down, the output does not",
    },
    after_the_distance=frozenset({"track"}),
    interface_after_address=re.compile(
        r"(?:ethernet|port-channel|vlan|loopback|tunnel|mgmt|null)\d", re.IGNORECASE,
    ),
)

_VERSIONS = {"ip": 4, "ipv6": 6}


def static_routes() -> StaticRoutes:
    """An empty record of a config's routes."""
    return StaticRoutes("ip route", _WORDS, "ip route <prefix> <next hop> vrf <name>")


def _words_of(line: str) -> list[str] | None:
    """The words of *line* where it begins ``ip route`` or ``ipv6 route``
    and goes on, else ``None``."""
    if line.lstrip()[:2].lower() != "ip":
        return None
    words = line.split()
    if len(words) < 3 or words[0].lower() not in _VERSIONS or words[1].lower() != "route":
        return None
    return words


def is_a_route(line: str) -> bool:
    """Whether *line*, at the top level, is a route: one that is read, or
    one a row of its own counts."""
    words = None if line[:1].isspace() else _words_of(line)
    return bool(words) and begins_a_destination(words[2])


def take_a_route(routes: StaticRoutes, line: str, vrf: str) -> bool:
    """Read *line* into *routes* where it is one of static routing.

    Args:
        routes: The config's routes.
        line: Any line of the config.
        vrf: The ``vrf context`` it is in, ``""`` at the top level.

    Returns:
        Whether the line was taken.
    """
    words = _words_of(line)
    if not words:
        return False
    if begins_a_destination(words[2]):
        routes.add(words[2:], _VERSIONS[words[0].lower()], vrf)
        return True
    if vrf:
        # At the top level the rows for lines nobody reads say it.
        routes.a_setting()
    return bool(vrf)
