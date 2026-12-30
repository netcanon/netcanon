"""
The words of an IOS XR static route, below ``router static``.

Cisco, *Routing Command Reference for the XR 12000 Series Router, Release
4.3.x*, ``route (static)``::

    prefix/mask [vrf vrf-name] {ip-address | type interface-path-id
        [ip-address | type interface-path-id]} [track track-object-name]
        [tunnel-id tunnel-id] [vrflabel vrf-label] [distance]
        [description text] [tag tag] [permanent]

``metric <n>`` is not on that page; the examples of Ansible's
``iosxr_static_routes`` module show it, printed behind the distance.  Read
as the words came, the number after ``metric`` or ``vrflabel`` was the
route's distance, and with no interface on the line the word itself was
the interface.
"""

from __future__ import annotations

from .._route_words import RouteWords, StaticRoutes

_WORDS = RouteWords(
    takes={
        "vrf": 1, "track": 1, "tunnel-id": 1, "vrflabel": 1, "metric": 1,
        "description": 1, "tag": 1, "permanent": 0,
    },
    not_carried={
        "track": "the source takes each down while the object it tracks is down, the output does not",
        "tunnel-id": "the source sends each into the tunnel it names, the output does not",
        "vrflabel": "the MPLS label the source gives each is not in the output",
        "metric": (
            "of routes with the same distance the source prefers one by it, "
            "in the output they are equal"
        ),
    },
    after_the_distance=frozenset({"metric", "description", "tag", "permanent"}),
    free_text=frozenset({"description"}),
    after_free_text=frozenset({"metric", "tag", "permanent"}),
)


def static_routes() -> StaticRoutes:
    """An empty record of a config's routes."""
    return StaticRoutes("router static", _WORDS, "<prefix> vrf <name> <next hop>")
