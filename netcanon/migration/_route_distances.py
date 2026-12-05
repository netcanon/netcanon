"""What a static route that states no distance has for one, by platform.

In the canonical tree a static route's ``metric`` -- its administrative
distance -- of 0 is "not stated", and each renderer writes "not stated"
as its TARGET's own default: 5 on Junos, 10 on FortiOS, 1 on most
others.  For a destination with one next hop that is right: no distance
anybody wrote decides anything.  For a destination whose next hops mix
a stated and an unstated distance it is not.  An IOS-XE route that
states none (1 on the router) beside a floating route of distance 3
came out on Junos at 5 beside 3, the backup in front, in a job that
said nothing.

What a platform does with a distance that is not there is a fact about
the SOURCE.  So at the boundary every parse crosses
(``CodecBase.parse``), where some next hops of a destination state a
distance and some do not, the others are given the source platform's
own default (:func:`fill_unstated_distances`), and which of them is the
backup is the same on every target.  A destination none of whose next
hops states a distance keeps "not stated", and its output is as it
was.

:data:`ROUTE_THAT_STATES_NO_DISTANCE` is the one place a platform's
default is written, each from the vendor's own page.  Where no vendor
page that could be read states it, the row is
:data:`NOT_ESTABLISHED`: nothing is filled in, and such a destination
is what it was before (a known limitation, not a guess).  The Junos
parser gives a next hop its platform's default itself, earlier, since
it decides a qualified next hop's preference there; its constant is
held to this table by a test.

Guarded by ``tests/unit/migration/test_a_route_keeps_its_distance.py``.
"""

from __future__ import annotations

from typing import Any

from .limits import ticked

#: A platform whose default distance for a static route no vendor page
#: that could be read states (:data:`ROUTE_THAT_STATES_NO_DISTANCE`).
NOT_ESTABLISHED = "not established"

#: The distance of a static route whose config states none, by codec:
#: the platform's own default.  The ONE place this is written.
#:
#: A codec that is not here is named, with its reason, in
#: ``NO_DISTANCE`` in the test module above, which fails for a public
#: codec that is in neither.
ROUTE_THAT_STATES_NO_DISTANCE: dict[str, int | str] = {
    # Arista's own pages could not be read; only third-party tooling
    # states a default (1).
    "arista_eos": NOT_ESTABLISHED,
    # HPE Aruba Networking Central, "Configuring Static Routing on
    # AOS-CX": "The default administrative distance for static IP
    # routes is 1".
    "aruba_aoscx": 1,
    # HPE Aruba Networking Central, static routing on AOS-Switches:
    # the same sentence.
    "aruba_aoss": 1,
    # Cisco, "What Is Administrative Distance?" (document 15986): a
    # static route, 1.
    "cisco_iosxe_cli": 1,
    # Cisco IOS XR Routing Configuration Guide, "Implementing Static
    # Routes": "Static routes have a default administrative distance
    # of 1."  (Read in a copy of the guide; the page on cisco.com was
    # not reached.)
    "cisco_iosxr": 1,
    # Cisco Nexus 3000 Series NX-OS Unicast Routing Configuration
    # Guide, "Configuring Static Routing": the same sentence.
    "cisco_nxos": 1,
    # Dell's own pages show a static route at distance 1 in `show ip
    # route`, which is not a statement of the default.
    "dell_os10": NOT_ESTABLISHED,
    # FortiOS CLI reference (7.2.4), `config router static`: `distance`,
    # 1 to 255, default 10.
    "fortigate_cli": 10,
    # Juniper, "preference (Routing Options)": "Default: 5 (for static
    # routes)".
    "juniper_junos": 5,
    # MikroTik's pages that state a static route's default could not
    # be read (they redirect), and the current manual states none.
    "mikrotik_routeros": NOT_ESTABLISHED,
    # VyOS documentation, "Static": "The default distance is 1."
    "vyos": 1,
}


def fill_unstated_distances(tree: Any, codec_name: str) -> None:
    """Give each static route of *tree* that states no distance its
    platform's default, where another next hop of the same destination
    states one.

    A destination is its VRF and its prefix, as the parser wrote them.
    A destination none of whose next hops states a distance is left as
    it is, and so is every route of a platform whose default is not
    established (:data:`NOT_ESTABLISHED`) or that is not in the table.

    Args:
        tree: The tree a parser made; one with no ``static_routes`` is
            left as it is.
        codec_name: The codec whose parser made it, which says whose
            default applies.
    """
    default = ROUTE_THAT_STATES_NO_DISTANCE.get(codec_name)
    if not isinstance(default, int):
        return
    routes = getattr(tree, "static_routes", None)
    if not routes:
        return
    stated = {
        (route.vrf, route.destination) for route in ticked(routes) if route.metric
    }
    if not stated:
        return
    for route in ticked(routes):
        if not route.metric and (route.vrf, route.destination) in stated:
            route.metric = default
