"""
The static routes of an EOS config: ``ip route`` and ``ipv6 route``.

The page of Ansible's ``arista.eos.eos_static_routes`` prints lines of these
forms as a switch's ``show running-config`` (the addresses are ours)::

    ip route vrf testvrf 192.0.2.0/24 Null0 90 name testroute
    ip route vrf testvrf 198.51.100.0/24 Ethernet1 tag 50
    ip route 198.51.100.0/24 192.0.2.1 label 17 33
    ip route 203.0.113.0/24 Nexthop-Group testgrp

That the number after ``label <n>`` is the distance is INFERRED: the page
says it in no sentence, and its structured form of that very line has 17 for
the label and 33 for the distance.  A distance after a name or a tag is read
as well; that EOS prints one there is not established (UNVERIFIED), and
neither is where ``track`` stands.

Read by a pattern that knew one number after the next hop, the distance of a
labelled route was lost, and ``Nexthop-Group`` was the interface the route
went out of.  ``egress-vrf <name>`` ahead of the next hop names the VRF the
next hop is in (Arista, "Static Inter-VRF Route").
"""

from __future__ import annotations

from .._route_words import RouteWords, StaticRoutes, begins_a_destination, ip_route_line

_WORDS = RouteWords(
    takes={"name": 1, "tag": 1, "label": 1, "track": 1},
    not_carried={
        "label": "the MPLS label the source gives each is not in the output",
        "track": "the source takes each down while what it tracks is down, the output does not",
    },
    after_the_distance=frozenset({"track"}),
    no_form_for={"nexthop-group": "a next-hop group"},
)


def static_routes() -> StaticRoutes:
    """An empty record of a config's routes."""
    return StaticRoutes(
        "ip route", _WORDS, "ip route [vrf <name>] <prefix> egress-vrf <name> <next hop>",
    )


def _read(line: str) -> tuple[list[str], int, str] | None:
    """The words of the route *line* from its destination on, its family
    and its VRF (``""`` for the global table); ``None`` for a line in
    column 0 that is no route, and for an indented one."""
    found = None if line[:1].isspace() else ip_route_line(line)
    if found is None:
        return None
    words, version = found
    vrf = ""
    if words[0].lower() == "vrf" and len(words) > 2:
        vrf, words = words[1], words[2:]
    return (words, version, vrf) if begins_a_destination(words[0]) else None


def is_a_route(line: str) -> bool:
    """Whether *line* is a route: one that is read, or one a row of its
    own counts."""
    return _read(line) is not None


def take_a_route(routes: StaticRoutes, line: str) -> None:
    """Read *line* into *routes* where it is a route."""
    found = _read(line)
    if found is not None:
        routes.add(*found)
