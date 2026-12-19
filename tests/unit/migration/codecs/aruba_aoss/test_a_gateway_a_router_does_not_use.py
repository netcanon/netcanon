"""An AOS-S default gateway is read only where the switch uses it.

HPE's AOS-S Multicast and Routing Guide ("IP route table", as its text
is indexed): the default gateway "is used only when routing is not
enabled on the switch".  Up to 0.8.1 the AOS-S parser read `ip
default-gateway` as a route to the default whatever the config stated,
so a switch that routes, with a gateway and an `ip route` to the default
that name two next hops, was written two default routes onto every
target.  Now:

* a config that states ``ip routing`` has its gateway left out, listed
  as ``disabled: ip default-gateway``;
* a config that does not, and states a gateway, has the gateway as its
  default and each other route to the default left out, listed as
  ``disabled: ip route 0.0.0.0/0`` (no HPE page found says whether such
  a switch uses it as well, and the reading that carries one default is
  taken);
* a config with no gateway keeps its routes;
* ``no ip routing`` after ``ip routing`` is a switch that does not
  route: the later line is the one the switch runs.

What each config holds is typed by hand.  Each goes onto every public
codec, whose output is read as text for the address of the default that
was left out.  The check is handed the parser that reads both, and has
to fail.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration.codecs.aruba_aoss import parse as aoss_parse
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

PUBLIC = sorted(list_public_codecs())

GATEWAY = "192.0.2.1"
ROUTE_HOP = "192.0.2.9"
OTHER = ("198.51.100.0/24", "192.0.2.8")

_BASE = (
    'hostname "s1"\n'
    "vlan 1\n"
    '   name "DEFAULT_VLAN"\n'
    "   untagged 1-4\n"
    "   ip address 192.0.2.2 255.255.255.0\n"
    "   exit\n"
)
_GW = f"ip default-gateway {GATEWAY}\n"
_DEFAULT = f"ip route 0.0.0.0 0.0.0.0 {ROUTE_HOP}\n"
_OTHER = "ip route 198.51.100.0 255.255.255.0 192.0.2.8\n"
_ROUTING = "ip routing\n"
_NOT_ROUTING = "no ip routing\n"

GATEWAY_ROW = (
    "disabled: ip default-gateway (a default gateway, which a switch that "
    "routes (`ip routing`) does not use; not translated)"
)
DEFAULT_ROW = (
    "disabled: ip route 0.0.0.0/0 (a default route of a switch that does not "
    "route (no `ip routing`) and states a default gateway, the one default "
    "such a switch is documented to use (whether it uses this route as well "
    "is not established); not translated)"
)

#: (the lines, the routes the tree holds, the rows), typed by hand.
CASES: dict[str, tuple[str, list[tuple[str, str]], list[str]]] = {
    "routes, a gateway and a default route": (
        _GW + _DEFAULT + _OTHER + _ROUTING,
        [("0.0.0.0/0", ROUTE_HOP), OTHER], [GATEWAY_ROW],
    ),
    "routes, a gateway alone": (_GW + _ROUTING, [], [GATEWAY_ROW]),
    "routes, the routing line first": (
        _ROUTING + _GW + _DEFAULT, [("0.0.0.0/0", ROUTE_HOP)], [GATEWAY_ROW],
    ),
    "does not route, a gateway and a default route": (
        _GW + _DEFAULT + _OTHER,
        [("0.0.0.0/0", GATEWAY), OTHER], [DEFAULT_ROW],
    ),
    "does not route, a gateway alone": (_GW, [("0.0.0.0/0", GATEWAY)], []),
    "does not route, no gateway": (
        _DEFAULT + _OTHER, [("0.0.0.0/0", ROUTE_HOP), OTHER], [],
    ),
    "routes, no gateway": (
        _DEFAULT + _ROUTING, [("0.0.0.0/0", ROUTE_HOP)], [],
    ),
    "routes, then the routing line taken back": (
        _ROUTING + _GW + _DEFAULT + _OTHER + _NOT_ROUTING,
        [("0.0.0.0/0", GATEWAY), OTHER], [DEFAULT_ROW],
    ),
}

#: The next hop each case leaves out, where it leaves one out.
LEFT_OUT_HOP = {
    "routes, a gateway and a default route": GATEWAY,
    "routes, a gateway alone": GATEWAY,
    "routes, the routing line first": GATEWAY,
    "does not route, a gateway and a default route": ROUTE_HOP,
    "routes, then the routing line taken back": ROUTE_HOP,
}


def _read(text: str) -> tuple[list[tuple[str, str]], list[str]]:
    tree = get_codec("aruba_aoss").parse(text)
    routes = [(route.destination, route.gateway) for route in tree.static_routes]
    rows = [row for row in tree.dropped_tier3_sections if row.startswith("disabled: ip")]
    return routes, rows


@pytest.mark.parametrize("case", sorted(CASES))
def test_each_config_holds_the_default_the_switch_uses(case: str) -> None:
    lines, routes, rows = CASES[case]
    assert _read(_BASE + lines) == (routes, rows)


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_routing_line_is_still_said(case: str) -> None:
    """The tree holds no switch's routing: ``ip routing`` stays a row."""
    lines = CASES[case][0]
    rows = get_codec("aruba_aoss").parse(_BASE + lines).dropped_tier3_sections
    assert ("ip routing" in rows) == (_ROUTING in lines)


def _hop(text: str, hop: str) -> bool:
    return re.search(rf"(?<![\d.]){re.escape(hop)}(?![\d.])", text) is not None


@pytest.mark.parametrize("target", PUBLIC)
@pytest.mark.parametrize("case", sorted(LEFT_OUT_HOP))
def test_no_target_writes_the_default_left_out(case: str, target: str) -> None:
    job = run_plan(get_codec("aruba_aoss"), get_codec(target), _BASE + CASES[case][0])
    assert job.rendered is not None, job.error
    assert not _hop(job.rendered, LEFT_OUT_HOP[case])


def test_the_check_fails_where_both_are_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Handed the parser as it was, the check sees two defaults: in
    the tree, and in the output, where the address the case leaves
    out is found on two targets that write each route."""
    monkeypatch.setattr(aoss_parse, "_one_default", lambda intent, gateways, routing: [])
    case = "routes, a gateway and a default route"
    routes, rows = _read(_BASE + CASES[case][0])
    assert routes == [("0.0.0.0/0", GATEWAY), ("0.0.0.0/0", ROUTE_HOP), OTHER]
    assert rows == []
    for target in ("cisco_iosxe_cli", "juniper_junos"):
        job = run_plan(get_codec("aruba_aoss"), get_codec(target), _BASE + CASES[case][0])
        assert job.rendered is not None, job.error
        assert _hop(job.rendered, LEFT_OUT_HOP[case]), target


def test_a_committed_config_that_routes_holds_its_own_default_once() -> None:
    """A committed 2930F config states ``ip routing``, a gateway and an
    ``ip route`` to the default: its default is the route's, once, and
    the gateway is a row."""
    path = (
        Path(__file__).parents[4]
        / "fixtures/real/aruba_aoss/hpe_community_2930f_wc1607_intervlan.cfg"
    )
    text = path.read_text(encoding="utf-8")
    assert re.search(r"^ip routing\s*$", text, re.MULTILINE)
    assert re.search(r"^ip default-gateway \S+", text, re.MULTILINE)
    stated = re.findall(
        r"^ip route 0\.0\.0\.0 0\.0\.0\.0 (\S+)\s*$", text, re.MULTILINE,
    )
    routes, rows = _read(text)
    assert [hop for destination, hop in routes if destination == "0.0.0.0/0"] == stated
    assert rows == [GATEWAY_ROW]
