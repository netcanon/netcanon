"""An IOS-XE default gateway is read only where the device uses it.

Cisco defines ``ip default-gateway`` "when IP routing is disabled"
(IOS XE IP Routing Configuration Guide, "Basic IP Routing").  Up to
0.8.2 the IOS-XE parser read it as a route to the default whatever the
config stated, so a device that routes, with a gateway and an ``ip
route`` to the default that name two next hops, was written two default
routes onto every target.  Whether the device routes is the config's
own line where it has one (``ip routing``, ``no ip routing``), and
otherwise the platform's default where the config names the platform:
a Catalyst stack member (``switch <n> provision``) does not route by
default, a router (its ``license udi pid``) does.  Now:

* a device that routes has its gateway left out, listed as
  ``disabled: ip default-gateway``;
* a device that does not, and states a gateway, has the gateway as its
  default and each other route to the default of the global table left
  out, listed as ``disabled: ip route 0.0.0.0/0``;
* a config that says neither keeps a route to the default and leaves
  out a gateway beside it, listed as ``disabled: ip default-gateway``
  with a reason of its own; a gateway that is its only default is kept;
* a config with no gateway keeps its routes.

What each config holds is typed by hand.  Each goes onto every public
codec, whose output is read as text for the address of the default that
was left out.  The check is handed the parser that reads both, and has
to fail.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration.codecs.cisco_iosxe_cli import parse as iosxe_parse
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

PUBLIC = sorted(list_public_codecs())

GATEWAY = "192.0.2.1"
ROUTE_HOP = "192.0.2.9"
OTHER = ("198.51.100.0/24", "192.0.2.8")
VRF_DEFAULT = ("0.0.0.0/0", "192.0.2.7")

_BASE = (
    "hostname r1\n"
    "!\n"
    "interface GigabitEthernet1\n"
    " ip address 192.0.2.2 255.255.255.0\n"
    "!\n"
)
_GW = f"ip default-gateway {GATEWAY}\n"
_DEFAULT = f"ip route 0.0.0.0 0.0.0.0 {ROUTE_HOP}\n"
_OTHER = "ip route 198.51.100.0 255.255.255.0 192.0.2.8\n"
_VRF_DEFAULT = "ip route vrf Mgmt-vrf 0.0.0.0 0.0.0.0 192.0.2.7\n"
_ROUTING = "ip routing\n"
_NO_ROUTING = "no ip routing\n"
_ROUTER = "license udi pid C8000V sn FAKESERIAL\n"
_STACK = "switch 1 provision c9300-24ux\n"

ROUTER_ROW = (
    "disabled: ip default-gateway (a default gateway, which a device that "
    "routes does not use (`ip routing`, or a router that states neither "
    "`ip routing` nor `no ip routing`); not translated)"
)
HOST_ROW = (
    "disabled: ip route 0.0.0.0/0 (a default route of a device that does "
    "not route (`no ip routing`, or a Catalyst stack member that states "
    "neither) and states a default gateway, the one default such a device "
    "is documented to use (whether it uses this route as well is not "
    "established); not translated)"
)
UNSTATED_ROW = (
    "disabled: ip default-gateway (a default gateway beside a route to the "
    "default, of a config that states neither `ip routing` nor `no ip "
    "routing` and names no platform; the route is kept (whether the device "
    "uses the gateway is not established); not translated)"
)

#: (the lines, the routes the tree holds, the rows), typed by hand.
CASES: dict[str, tuple[str, list[tuple[str, str]], list[str]]] = {
    "routes, a gateway and a default route": (
        _ROUTING + _GW + _DEFAULT + _OTHER,
        [("0.0.0.0/0", ROUTE_HOP), OTHER], [ROUTER_ROW],
    ),
    "routes, a gateway alone": (_ROUTING + _GW, [], [ROUTER_ROW]),
    "routes, no gateway": (
        _ROUTING + _DEFAULT, [("0.0.0.0/0", ROUTE_HOP)], [],
    ),
    "does not route, a gateway and a default route": (
        _NO_ROUTING + _GW + _DEFAULT + _OTHER,
        [("0.0.0.0/0", GATEWAY), OTHER], [HOST_ROW],
    ),
    "does not route, a gateway alone": (
        _NO_ROUTING + _GW, [("0.0.0.0/0", GATEWAY)], [],
    ),
    "does not route, a default of a VRF": (
        _NO_ROUTING + _GW + _VRF_DEFAULT,
        [("0.0.0.0/0", GATEWAY), VRF_DEFAULT], [],
    ),
    "a router, a gateway alone": (_ROUTER + _GW, [], [ROUTER_ROW]),
    "a router, a gateway and a default route": (
        _ROUTER + _GW + _DEFAULT, [("0.0.0.0/0", ROUTE_HOP)], [ROUTER_ROW],
    ),
    "a router that does not route": (
        _ROUTER + _NO_ROUTING + _GW + _DEFAULT,
        [("0.0.0.0/0", GATEWAY)], [HOST_ROW],
    ),
    "a stack member, a gateway and a default route": (
        _STACK + _GW + _DEFAULT, [("0.0.0.0/0", GATEWAY)], [HOST_ROW],
    ),
    "a stack member that routes": (
        _STACK + _ROUTING + _GW + _DEFAULT,
        [("0.0.0.0/0", ROUTE_HOP)], [ROUTER_ROW],
    ),
    "says neither, a gateway and a default route": (
        _GW + _DEFAULT + _OTHER,
        [("0.0.0.0/0", ROUTE_HOP), OTHER], [UNSTATED_ROW],
    ),
    "says neither, a gateway alone": (_GW, [("0.0.0.0/0", GATEWAY)], []),
    "says neither, no gateway": (
        _DEFAULT + _OTHER, [("0.0.0.0/0", ROUTE_HOP), OTHER], [],
    ),
}

#: The next hop each case leaves out, where it leaves one out.
LEFT_OUT_HOP = {
    "routes, a gateway and a default route": GATEWAY,
    "routes, a gateway alone": GATEWAY,
    "does not route, a gateway and a default route": ROUTE_HOP,
    "a router, a gateway alone": GATEWAY,
    "a stack member, a gateway and a default route": ROUTE_HOP,
    "says neither, a gateway and a default route": GATEWAY,
}


def _read(text: str) -> tuple[list[tuple[str, str]], list[str]]:
    tree = get_codec("cisco_iosxe_cli").parse(text)
    routes = [(route.destination, route.gateway) for route in tree.static_routes]
    rows = [row for row in tree.dropped_tier3_sections if row.startswith("disabled: ip")]
    return routes, rows


@pytest.mark.parametrize("case", sorted(CASES))
def test_each_config_holds_the_default_the_device_uses(case: str) -> None:
    lines, routes, rows = CASES[case]
    assert _read(_BASE + lines + "end\n") == (routes, rows)


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_routing_line_is_still_said(case: str) -> None:
    """The tree holds no device's routing: the line stays a row."""
    lines = CASES[case][0]
    rows = get_codec("cisco_iosxe_cli").parse(_BASE + lines + "end\n").dropped_tier3_sections
    stated = lines.splitlines()
    assert ("ip routing" in rows) == (_ROUTING.strip() in stated)
    assert ("no ip routing" in rows) == (_NO_ROUTING.strip() in stated)


def _hop(text: str, hop: str) -> bool:
    return re.search(rf"(?<![\d.]){re.escape(hop)}(?![\d.])", text) is not None


@pytest.mark.parametrize("target", PUBLIC)
@pytest.mark.parametrize("case", sorted(LEFT_OUT_HOP))
def test_no_target_writes_the_default_left_out(case: str, target: str) -> None:
    job = run_plan(
        get_codec("cisco_iosxe_cli"), get_codec(target), _BASE + CASES[case][0] + "end\n",
    )
    assert job.rendered is not None, job.error
    assert not _hop(job.rendered, LEFT_OUT_HOP[case])


def test_the_check_fails_where_both_are_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Handed the parser as it was, the check sees two defaults."""
    monkeypatch.setattr(
        iosxe_parse, "_one_default", lambda routes, gateways, routing: (routes, []),
    )
    routes, rows = _read(_BASE + CASES["routes, a gateway and a default route"][0])
    assert routes == [("0.0.0.0/0", GATEWAY), ("0.0.0.0/0", ROUTE_HOP), OTHER]
    assert rows == []


def test_a_committed_stack_member_keeps_its_gateway() -> None:
    """A committed Catalyst 9300 config states ``switch 1 provision``, a
    gateway, no routing line and no ``ip route`` to the default: the
    gateway is its default, and nothing is left out."""
    path = (
        Path(__file__).parents[4]
        / "fixtures/real/cisco_iosxe/user_contrib_cat9300_iosxe1712.txt"
    )
    text = path.read_text(encoding="utf-8")
    assert re.search(r"^switch 1 provision \S+", text, re.MULTILINE)
    assert not re.search(r"^(no )?ip routing\s*$", text, re.MULTILINE)
    assert not re.search(r"^ip route 0\.0\.0\.0 0\.0\.0\.0 ", text, re.MULTILINE)
    stated = re.findall(r"^ip default-gateway (\S+)\s*$", text, re.MULTILINE)
    assert len(stated) == 1
    routes, rows = _read(text)
    assert [hop for destination, hop in routes if destination == "0.0.0.0/0"] == stated
    assert rows == []
