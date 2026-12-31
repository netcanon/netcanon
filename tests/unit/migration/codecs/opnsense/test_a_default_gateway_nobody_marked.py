"""An OPNsense config that marks no gateway as upstream has a default
route all the same.

"If none of the gateways is explicitly chosen as upstream, the first non
upstream is chosen." (OPNsense manual, "Gateways".)  Up to 0.9.0 such a
gateway was a plain row, and the job said ``completed`` with no default
route in the output.  The order is the one of OPNsense 26.7.11
(``Routing/Gateways.php``, ``system.inc``), written out here by hand.

Each case is read from the output's text, not from the parser's table.
"""

from __future__ import annotations

import pytest

from netcanon.migration._tier3_detection import holds_the_job
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_LAN = "<lan><if>igb2</if><enable>1</enable><ipaddr>198.51.100.1</ipaddr><subnet>24</subnet></lan>"
_LAN6 = (
    "<lan><if>igb2</if><enable>1</enable><ipaddr>198.51.100.1</ipaddr><subnet>24</subnet>"
    "<ipaddrv6>2001:db8:2::1</ipaddrv6><subnetv6>64</subnetv6></lan>"
)
_NOT_THE_DEFAULT = (
    "<gateways><gateway_item>: a gateway that is not the default and that no static route "
    "here goes through, not translated"
)
_NOT_CERTAIN = (
    "<gateways><gateway_item>: a gateway that may be the default one, since no gateway here "
    "is marked as upstream; the output has no default route through it; the job is partial "
    "for this"
)
_LEARNED = (
    "<gateways><gateway_item>: a default gateway that an interface learns other than by "
    "DHCP, not translated; the job is partial for this"
)


def _wan(v4: str, v6: str = "", *, on: bool = True) -> str:
    return (
        f"<wan><if>igb1</if>{'<enable>1</enable>' if on else ''}<ipaddr>{v4}</ipaddr>"
        f"{'<subnet>24</subnet>' if v4[:1].isdigit() else ''}"
        f"{f'<ipaddrv6>{v6}</ipaddrv6>' if v6 else ''}"
        f"{'<subnetv6>64</subnetv6>' if ':' in v6 else ''}</wan>"
    )


def _gateway(zone: str, address: str, priority: str = "", beside: str = "") -> str:
    return (
        f"<gateway_item><interface>{zone}</interface><gateway>{address}</gateway>"
        f"<name>GW_{zone}</name>{f'<priority>{priority}</priority>' if priority else ''}"
        f"{beside}</gateway_item>"
    )


_STATIC, _DHCP = _wan("192.0.2.5"), _wan("dhcp")
_PPPOE = "<opt1><if>igb3</if><enable>1</enable><ipaddr>pppoe</ipaddr></opt1>"
_TUNNEL = "<opt1><if>{}</if><enable>1</enable></opt1>"
_MARKED, _DOWN = "<defaultgw>1</defaultgw>", "<force_down>1</force_down>"
_UP, _LAN_ROUTER = _gateway("wan", "192.0.2.1"), _gateway("lan", "198.51.100.9")


def _job(
    zones: str, gateways: str, beside: str = "", target: str = "juniper_junos",
) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec("opnsense"), get_codec(target),
        f"<opnsense><system><hostname>a</hostname></system><interfaces>{zones}</interfaces>"
        f"<gateways>{gateways}</gateways>{beside}</opnsense>",
        port_rename_map={},
    )


def _defaults(job: MigrationJob) -> list[str]:
    """The next hops of the output's default routes."""
    return [
        line.split()[-1] for line in (job.rendered or "").splitlines()
        if " static route 0.0.0.0/0 " in line or " static route ::/0 " in line
    ]


def _said(job: MigrationJob) -> list[str]:
    return [row for row in job.dropped_tier3_sections if ": a " in row]


def _check_nothing_else_holds(job: MigrationJob, zones: str) -> None:
    """No gateway holds the job; an interface that is on and takes its
    address another way than by DHCP does, by its own row."""
    holding = [row for row in job.dropped_tier3_sections if holds_the_job(row)]
    another_way = [
        f"<enable>1</enable><ipaddr>{way}</ipaddr>" in zones for way in ("pppoe", "l2tp")
    ]
    assert [row.partition(">: takes its IPv4 address by ")[0] for row in holding] == [
        "<interfaces><opt1" if _PPPOE in zones else "<interfaces><wan",
    ] * any(another_way)
    assert job.status.value == ("partial" if any(another_way) else "completed")


@pytest.mark.parametrize(("zones", "gateways", "defaults", "says"), [
    (_STATIC + _LAN, _UP, ["192.0.2.1"], []),
    # The lowest number is the most important.
    (_STATIC + _LAN, _gateway("wan", "192.0.2.1", "200") + _gateway("lan", "198.51.100.9", "90"),
     ["198.51.100.9"], [_NOT_THE_DEFAULT]),
    # Of two level ones the later; one that states none, or 0, has 255.
    (_STATIC + _LAN, _gateway("wan", "192.0.2.1", "255") + _gateway("lan", "198.51.100.9", "255"),
     ["198.51.100.9"], [_NOT_THE_DEFAULT]),
    (_STATIC + _LAN, _LAN_ROUTER + _UP, ["192.0.2.1"], [_NOT_THE_DEFAULT]),
    (_STATIC + _LAN, _UP + _gateway("lan", "198.51.100.9", "255"), ["198.51.100.9"],
     [_NOT_THE_DEFAULT]),
    (_STATIC + _LAN, _gateway("wan", "192.0.2.1", "254") + _gateway("lan", "198.51.100.9", "0"),
     ["192.0.2.1"], [_NOT_THE_DEFAULT]),
    # One address in two items is one gateway.
    (_STATIC + _LAN, _UP + _UP, ["192.0.2.1"], []),
    # The families are apart.
    (_wan("192.0.2.5", "2001:db8:1::5") + _LAN6, _UP + _gateway("wan", "2001:db8:1::1"),
     ["192.0.2.1", "2001:db8:1::1"], []),
    (_wan("192.0.2.5", "dhcp6") + _LAN, _UP, ["192.0.2.1"], []),
    # A marked one is the default, whatever the others state.
    (_STATIC + _LAN, _gateway("wan", "192.0.2.1", "255", "<defaultgw>1</defaultgw>")
     + _gateway("lan", "198.51.100.9", "1"), ["192.0.2.1"], [_NOT_THE_DEFAULT]),
    # One marked as down is passed over, whatever else it states.
    (_STATIC + _LAN, _gateway("wan", "192.0.2.1", "1", _DOWN) + _LAN_ROUTER,
     ["198.51.100.9"], [_NOT_THE_DEFAULT]),
    (_STATIC + _LAN, _gateway("wan", "192.0.2.1", "1", _MARKED + _DOWN), [], [_NOT_THE_DEFAULT]),
    (_STATIC + _LAN, _gateway("wan", "192.0.2.1", "", _MARKED + "<force_down>0</force_down>"),
     ["192.0.2.1"], []),
    # Chosen, and on a zone that is off: no default, nor the next one.
    (_wan("192.0.2.5", on=False) + _LAN,
     _gateway("wan", "192.0.2.1", "10") + _gateway("lan", "198.51.100.9", "20"),
     [], [_NOT_THE_DEFAULT]),
    (_wan("192.0.2.5", on=False) + _LAN,
     _gateway("wan", "192.0.2.1", "20") + _gateway("lan", "198.51.100.9", "10"),
     ["198.51.100.9"], [_NOT_THE_DEFAULT]),
    (_wan("192.0.2.5", on=False) + _LAN, _gateway("wan", "192.0.2.1", "", _MARKED) + _LAN_ROUTER,
     [], [_NOT_THE_DEFAULT]),
    (_wan("192.0.2.5", on=False) + _LAN, _gateway("wan", "192.0.2.1", "10", _MARKED)
     + _gateway("lan", "198.51.100.9", "20", _MARKED), [], [_NOT_THE_DEFAULT]),
    # Of the marked ones, one that is not chosen and is on such a zone.
    (_STATIC + _LAN.replace("<enable>1</enable>", ""), _gateway("wan", "192.0.2.1", "10", _MARKED)
     + _gateway("lan", "198.51.100.9", "20", _MARKED), ["192.0.2.1"], [_NOT_THE_DEFAULT]),
    # Off, on a zone that is off or on none: no candidate.
    (_STATIC + _LAN, _gateway("wan", "192.0.2.1", "1", "<disabled>1</disabled>") + _LAN_ROUTER,
     ["198.51.100.9"], []),
    (_wan("dhcp", on=False) + _LAN, _LAN_ROUTER, ["198.51.100.9"], []),
    (_wan("192.0.2.5", on=False) + _LAN, _UP, [], [_NOT_THE_DEFAULT]),
    (_STATIC + _LAN, _gateway("opt9", "192.0.2.1"), [], [_NOT_THE_DEFAULT]),
    # Beside a DHCP client, with an item for it or none: the client
    # learns the default on the target too.
    (_DHCP + _LAN, _LAN_ROUTER, [], [_NOT_THE_DEFAULT]),
    (_DHCP + _LAN, _gateway("wan", "dynamic", "10") + _gateway("lan", "198.51.100.9", "20"),
     [], [_NOT_THE_DEFAULT]),
    (_DHCP + _LAN, _gateway("wan", "dynamic", "10"), [], []),
    # What a client with no item learns has 254, and is used at a level.
    (_DHCP + _LAN, _gateway("lan", "198.51.100.9", "254"), [], [_NOT_THE_DEFAULT]),
    (_DHCP + _LAN, _gateway("wan", "dynamic", "10") + _gateway("lan", "198.51.100.9", "10"),
     [], [_NOT_THE_DEFAULT]),
    # The client's is ahead, and one learned another way is behind.
    (_DHCP + _PPPOE + _LAN, _gateway("wan", "dynamic", "10") + _gateway("opt1", "dynamic", "20")
     + _gateway("lan", "198.51.100.9", "15"), [], [_NOT_THE_DEFAULT]),
    # An interface that is off learns nothing.
    (_wan("pppoe", on=False) + _LAN, _gateway("wan", "dynamic", "10") + _LAN_ROUTER,
     ["198.51.100.9"], []),
    # Ahead of what is learned another way.
    (_wan("pppoe") + _LAN, _gateway("lan", "198.51.100.9", "253"), ["198.51.100.9"], []),
    (_wan("l2tp") + _LAN, _gateway("wan", "dynamic", "20") + _gateway("lan", "198.51.100.9", "10"),
     ["198.51.100.9"], []),
    # Two learned, the client's by the lower number.
    (_DHCP + _PPPOE, _gateway("wan", "dynamic", "10") + _gateway("opt1", "dynamic", "20"), [], []),
])
def test_the_default_route_is_the_one_opnsense_uses(
    zones: str, gateways: str, defaults: list[str], says: list[str],
) -> None:
    job = _job(zones, gateways)
    assert _defaults(job) == defaults
    assert _said(job) == says
    _check_nothing_else_holds(job, zones)


@pytest.mark.parametrize(("zones", "gateways", "says"), [
    # Ahead of what the DHCP client learns, with an item for that or none.
    (_DHCP + _LAN, _gateway("lan", "198.51.100.9", "253"), _NOT_CERTAIN),
    (_DHCP + _LAN, _gateway("wan", "dynamic") + _gateway("lan", "198.51.100.9", "254"),
     _NOT_CERTAIN),
    (_DHCP + _LAN, _gateway("wan", "dynamic", "20") + _gateway("lan", "198.51.100.9", "10"),
     _NOT_CERTAIN),
    # Behind an address learned another way, with an item for it or none.
    (_wan("pppoe") + _LAN, _gateway("lan", "198.51.100.9", "254"), _NOT_CERTAIN),
    (_wan("pppoe") + _LAN, _LAN_ROUTER, _NOT_CERTAIN),
    (_wan("l2tp") + _LAN, _gateway("wan", "dynamic") + _LAN_ROUTER, _NOT_CERTAIN),
    (_wan("192.0.2.5", "idassoc6") + _LAN6, _gateway("lan", "2001:db8:2::9"), _NOT_CERTAIN),
    # Nothing but what is learned another way.
    (_wan("pppoe") + _LAN, _gateway("wan", "dynamic"), _LEARNED),
    (_DHCP + _PPPOE, _gateway("wan", "dynamic", "20") + _gateway("opt1", "dynamic", "10"), _LEARNED),
    (_DHCP + _PPPOE, _gateway("wan", "dynamic") + _gateway("opt1", "dynamic", "20"), _LEARNED),
    # One of the two that learn is no DHCP client; and a tunnel states no
    # address, but has an item for the gateway it learns.
    (_DHCP + _PPPOE + _LAN, _LAN_ROUTER, _NOT_CERTAIN),
    (_STATIC + _TUNNEL.format("ovpnc1"), _UP + _gateway("opt1", "dynamic"), _NOT_CERTAIN),
])
def test_a_default_the_config_does_not_settle_holds_the_job(
    zones: str, gateways: str, says: str,
) -> None:
    job = _job(zones, gateways)
    assert _defaults(job) == []
    assert _said(job) == [says]
    assert holds_the_job(says)
    assert job.status.value == "partial"


@pytest.mark.parametrize("device", ["gre0", "gif0", "ovpnc1", "wg0"])
def test_a_tunnel_with_no_item_may_have_learned_a_gateway(device: str) -> None:
    """What it learns has 255, and is used at a level.  (Junos has no
    name for such a tunnel, so the target is one that has.)"""
    zones = _STATIC + _TUNNEL.format(device)
    settled = _job(zones, _gateway("wan", "192.0.2.1", "254"), target="arista_eos")
    level = _job(zones, _UP, target="arista_eos")
    assert "ip route 0.0.0.0/0 192.0.2.1" in (settled.rendered or "")
    assert (_said(settled), settled.status.value) == ([], "completed")
    assert "ip route 0.0.0.0/0" not in (level.rendered or "")
    assert (_said(level), level.status.value) == ([_NOT_CERTAIN], "partial")
    # One with an IPv4 address of its own and no more learns none of IPv6.
    own = zones.replace(f"<if>{device}</if>", f"<if>{device}</if><ipaddr>10.9.0.1</ipaddr><subnet>24</subnet>")
    six = _job(own, _gateway("wan", "2001:db8:1::1"), target="arista_eos")
    assert "ipv6 route ::/0 2001:db8:1::1" in (six.rendered or "")
    assert (_said(six), six.status.value) == ([], "completed")


def _route(network: str, gateway: str, beside: str = "") -> str:
    return (
        f"<staticroutes><route><network>{network}</network><gateway>{gateway}</gateway>"
        f"{beside}</route></staticroutes>"
    )


@pytest.mark.parametrize(("zones", "gateways", "route", "defaults", "says"), [
    # The other gateway has the lower number; both have one number; there
    # is one gateway only.
    (_STATIC + _LAN, _gateway("wan", "192.0.2.1", "20") + _gateway("lan", "198.51.100.9", "10"),
     _route("0.0.0.0/0", "GW_wan"), ["192.0.2.1"], [_NOT_THE_DEFAULT]),
    (_STATIC + _LAN, _gateway("wan", "192.0.2.1", "255") + _gateway("lan", "198.51.100.9", "255"),
     _route("0.0.0.0/0", "GW_wan"), ["192.0.2.1"], [_NOT_THE_DEFAULT]),
    (_STATIC + _LAN, _UP, _route("0.0.0.0/0", "GW_wan"), ["192.0.2.1"], []),
    (_STATIC + _LAN, _UP, _route("0.0.0.0/0", "198.51.100.9"), ["198.51.100.9"],
     [_NOT_THE_DEFAULT]),
    (_wan("pppoe") + _LAN, _LAN_ROUTER, _route("0.0.0.0/0", "GW_lan"), ["198.51.100.9"], []),
    # A marked one gives way too, and one of the other family does not.
    (_STATIC + _LAN, _gateway("wan", "192.0.2.1", "", _MARKED), _route("0.0.0.0/0", "198.51.100.9"),
     ["198.51.100.9"], [_NOT_THE_DEFAULT]),
    (_STATIC + _LAN, _gateway("wan", "192.0.2.1", "", _MARKED), _route("::/0", "2001:db8:2::9"),
     ["192.0.2.1", "2001:db8:2::9"], []),
    # IPv6, whose gateways are apart from those of IPv4.
    (_wan("192.0.2.5", "2001:db8:1::5") + _LAN6,
     _gateway("wan", "2001:db8:1::1", "20") + _gateway("lan", "2001:db8:2::9", "10"),
     _route("::/0", "GW_wan"), ["2001:db8:1::1"], [_NOT_THE_DEFAULT]),
    (_wan("192.0.2.5", "2001:db8:1::5") + _LAN6, _UP + _gateway("lan", "2001:db8:2::9"),
     _route("::/0", "2001:db8:1::1"), ["192.0.2.1", "2001:db8:1::1"], [_NOT_THE_DEFAULT]),
    # A route that is off states nothing, nor does one of another network
    # or of a word.
    (_STATIC + _LAN, _UP, _route("LAN_NETS", "198.51.100.9"), ["192.0.2.1"], []),
    (_STATIC + _LAN, _UP, _route("0.0.0.0/0", "198.51.100.9", "<disabled>1</disabled>"),
     ["192.0.2.1"], []),
    (_STATIC + _LAN, _UP, _route("0.0.0.0/1", "198.51.100.9"), ["192.0.2.1"], []),
])
def test_a_static_route_that_states_the_default_is_the_only_one(
    zones: str, gateways: str, route: str, defaults: list[str], says: list[str],
) -> None:
    job = _job(zones, gateways, route)
    assert _defaults(job) == defaults
    assert _said(job) == says
    _check_nothing_else_holds(job, zones)


def test_such_a_route_that_is_not_carried_makes_no_other_the_default() -> None:
    gateways = _gateway("wan", "dynamic") + _LAN_ROUTER
    job = _job(_wan("pppoe") + _LAN, gateways, _route("0.0.0.0/0", "GW_wan"))
    assert _defaults(job) == []
    assert job.status.value == "partial"
    assert any("a static route through a gateway with no address" in row for row in _said(job))


def test_a_route_through_such_a_gateway_is_carried_beside_the_row() -> None:
    job = _job(
        _wan("pppoe") + _LAN, _LAN_ROUTER,
        "<staticroutes><route><network>203.0.113.0/24</network><gateway>GW_lan</gateway>"
        "</route></staticroutes>",
    )
    assert " static route 203.0.113.0/24 next-hop 198.51.100.9" in (job.rendered or "")
    assert _said(job) == [_NOT_CERTAIN]
    assert job.status.value == "partial"


def test_a_route_goes_through_a_gateway_that_is_marked_as_down() -> None:
    job = _job(
        _STATIC + _LAN, _gateway("lan", "198.51.100.9", "", _DOWN), _route("203.0.113.0/24", "GW_lan"),
    )
    assert " static route 203.0.113.0/24 next-hop 198.51.100.9" in (job.rendered or "")
    assert (_defaults(job), _said(job), job.status.value) == ([], [], "completed")


def test_what_else_such_a_gateway_holds_is_a_row_where_it_is_read() -> None:
    """Its interface and its priority decide which is the default, and
    are no rows; its weight is one, unless the whole gateway is."""
    route = (
        "<staticroutes><route><network>203.0.113.0/24</network><gateway>GW_lan</gateway>"
        "</route></staticroutes>"
    )
    weight = "<gateways><gateway_item><weight>"
    for zones, priority, beside, rows in (
        (_STATIC + _LAN, "10", "", [weight]),
        (_wan("pppoe") + _LAN, "255", route, [_NOT_CERTAIN, weight]),
        (_wan("pppoe") + _LAN, "255", "", [_NOT_CERTAIN]),
    ):
        heavy = _gateway("lan", "198.51.100.9", priority, "<weight>2</weight>")
        job = _job(zones, heavy, beside)
        assert [row for row in job.dropped_tier3_sections if "gateway_item" in row] == rows
