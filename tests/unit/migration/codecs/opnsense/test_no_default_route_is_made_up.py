"""OPNsense output has a default route only where the source has one.

Where no gateway of a family is marked as upstream, OPNsense uses one of
the others as the default route.  Up to 0.9.0 a config with one static
route and no default, written for OPNsense, had such a gateway, and the
job said ``completed``.  Each gateway of a family with no default route
is marked as down now: OPNsense passes over it, and routes through it
still (26.7.11, ``getDefaultGW`` and ``system_routing_configure``).

What OPNsense would use is worked out here from the output's text.
"""

from __future__ import annotations

from xml.etree import ElementTree as ET

import pytest

from netcanon.migration.canonical.intent import (
    DISCARD_HOP,
    CanonicalInterface,
    CanonicalIPv6Address,
    CanonicalStaticRoute,
)
from netcanon.migration.codecs._xml_text import xml_text
from netcanon.migration.codecs.opnsense.static_routes import render_routes
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_V4, _V6 = "192.0.2.1", "2001:db8:f::1"
_NET4, _NET6 = "203.0.113.0/24", "2001:db8:a::/48"


def _route(destination: str, gateway: str = "", **more: object) -> CanonicalStaticRoute:
    return CanonicalStaticRoute(destination=destination, gateway=gateway, **more)


def _text(*routes: CanonicalStaticRoute, zones: tuple[tuple[str, CanonicalInterface], ...] = ()) -> str:
    root = ET.Element("opnsense")
    render_routes(root, list(routes), list(zones))
    return xml_text(root)


def _down(text: str) -> list[str]:
    return [
        item.findtext("gateway") or "" for item in ET.fromstring(text).iterfind("gateways/gateway_item")
        if item.findtext("force_down") == "1"
    ]


def _marked(text: str) -> list[str]:
    return [
        item.findtext("gateway") or "" for item in ET.fromstring(text).iterfind("gateways/gateway_item")
        if item.findtext("defaultgw") == "1"
    ]


@pytest.mark.parametrize(("routes", "marked", "down"), [
    ([_route(_NET4, _V4)], [], [_V4]),
    ([_route(_NET4, _V4), _route("198.51.100.0/24", "192.0.2.2")], [], [_V4, "192.0.2.2"]),
    # A default route of the family, through that gateway or another,
    # ahead of the route or after it.
    ([_route(_NET4, _V4), _route("0.0.0.0/0", _V4)], [_V4], []),
    ([_route(_NET4, _V4), _route("0.0.0.0/0", "192.0.2.2")], ["192.0.2.2"], []),
    ([_route("0.0.0.0/0", "192.0.2.2"), _route(_NET4, _V4)], ["192.0.2.2"], []),
    # The families are apart.
    ([_route("0.0.0.0/0", _V4), _route(_NET6, _V6)], [_V4], [_V6]),
    ([_route("::/0", _V6), _route(_NET4, _V4)], [_V6], [_V4]),
    ([_route(_NET4, _V4), _route(_NET6, _V6)], [], [_V4, _V6]),
    # A default route that discards is one.
    ([_route("0.0.0.0/0", interface=DISCARD_HOP), _route(_NET4, _V4), _route(_NET6, _V6)], [], [_V6]),
    ([_route("0.0.0.0/0", interface=DISCARD_HOP), _route("::/0", interface=DISCARD_HOP),
      _route(_NET4, _V4), _route(_NET6, _V6)], [], []),
    # One of a VRF is not written, and is none.
    ([_route("0.0.0.0/0", _V4, vrf="R"), _route(_NET4, _V4)], [], [_V4]),
])
def test_each_gateway_of_a_family_with_no_default_is_marked_as_down(
    routes: list[CanonicalStaticRoute], marked: list[str], down: list[str],
) -> None:
    text = _text(*routes)
    assert (_marked(text), _down(text)) == (marked, down)
    # Said once a family, beside the setting.
    families = {6 if ":" in address else 4 for address in down}
    assert text.count("<!-- force_down: ") == len(families)
    for family in families:
        assert text.count(f"this output has no IPv{family} default route") == 1


def _zone(tag: str, name: str, address: str) -> tuple[str, CanonicalInterface]:
    return tag, CanonicalInterface(
        name=name, ipv6_addresses=[CanonicalIPv6Address(ip=address, prefix_length=64)],
    )


def test_a_default_route_that_is_left_out_is_none() -> None:
    """OPNsense takes no far IPv6 gateway, so the default through one is
    left out under a comment -- unless a route ahead of it is on the
    gateway's own subnet, and writes it."""
    zones = (_zone("wan", "igb1", "2001:db8:1::5"), _zone("lan", "igb2", "2001:db8:2::5"))
    far = _route("::/0", "2001:db8:2::9", interface="igb1")
    near = _route(_NET6, "2001:db8:2::9", interface="igb2")
    other = _route("2001:db8:b::/48", "2001:db8:1::1", interface="igb1")
    for routes, marked, down in (
        ((far, other), [], ["2001:db8:1::1"]),
        ((far, near), [], ["2001:db8:2::9"]),
        ((near, far, other), ["2001:db8:2::9"], []),
        ((near.model_copy(update={"interface": "igb1"}), far, other), [], ["2001:db8:1::1"]),
    ):
        text = _text(*routes, zones=zones)
        assert (_marked(text), _down(text)) == (marked, down)
        assert ("outside the subnet of igb1" in text) is (not marked)


def _job(target: str, text: str, source: str = "cisco_iosxe_cli") -> MigrationJob:
    return run_plan_with_checked_names(get_codec(source), get_codec(target), text, port_rename_map={})


_IOSXE = (
    "hostname a\n!\ninterface GigabitEthernet1/0/1\n no switchport\n"
    " ip address 192.0.2.5 255.255.255.0\n!\nip route 203.0.113.0 255.255.255.0 192.0.2.1\n{}end\n"
)


def test_a_config_with_one_route_and_no_default_stays_so() -> None:
    """It needs nothing of the operator, and what is read back from the
    output has the one route."""
    job = _job("opnsense", _IOSXE.format(""))
    assert job.status.value == "completed"
    assert not [line for line in job.warnings if "force_down" in line]
    assert _down(job.rendered or "") == [_V4]
    tree = get_codec("opnsense").parse(job.rendered or "")
    assert [(route.destination, route.gateway) for route in tree.static_routes] == [(_NET4, _V4)]
    again = _job("juniper_junos", job.rendered or "", "opnsense")
    assert [line for line in (again.rendered or "").splitlines() if " static route " in line] == [
        f"set routing-options static route {_NET4} next-hop {_V4}",
    ]


def test_a_config_that_has_a_default_has_no_gateway_down() -> None:
    job = _job("opnsense", _IOSXE.format("ip route 0.0.0.0 0.0.0.0 192.0.2.2\n"))
    text = job.rendered or ""
    assert (_marked(text), _down(text)) == (["192.0.2.2"], [])
    assert "force_down" not in text
