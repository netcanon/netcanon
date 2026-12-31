"""A RouterOS route line that states no destination is the default
route, and no other line is one.

RouterOS 6 prints a default route as ``add distance=1
gateway=<address>``: the destination is left out, being the default
value.  Up to 0.9.0 the parser passed over every line with no
``dst-address=`` and said nothing, so the default route was in no
target's output, in a job that said ``completed``.

A policy rule states no destination either, and one read as a default
route would send every packet somewhere nobody wrote.  So each form of
a rule is here, and each has to make no route.

The outputs are read as text, beside the output of the same config
with the destination written out.
"""

from __future__ import annotations

import pytest

from netcanon.migration._tier3_detection import holds_the_job
from netcanon.migration.canonical.intent import DISCARD_HOP
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_HEAD = """\
# jan/02/2022 10:00:00 by RouterOS 6.49.10
/interface ethernet
set [ find default-name=ether1 ] comment=uplink
/ip address
add address=192.0.2.2/24 interface=ether1 network=192.0.2.0
"""

#: The one target that writes no static route, whatever its form.
_WRITES_NO_ROUTE = {"cisco_iosxe"}

_NOT_A_ROUTE = {
    "no gateway": "/ip route\nadd distance=1",
    "a disabled line with no gateway": "/ip route\nadd disabled=yes distance=1",
    "an empty destination": '/ip route\nadd distance=1 dst-address="" gateway=192.0.2.1',
    "the values of another route": "/ip route\nadd copy-from=0 gateway=192.0.2.1",
    "a rule below the menu": "/ip route\nrule\nadd action=lookup table=main",
    "a rule with a source": "/ip route\nrule\nadd src-address=192.0.2.0/24 gateway=192.0.2.1",
}

#: Of those, the ones that name a gateway: each may be a route, so the
#: job is held.
_MAY_BE_A_ROUTE = {
    "an empty destination", "the values of another route", "a rule with a source",
}

_RULES = {
    "path ahead": "/ip route rule\nadd action=lookup-only-in-table table=main",
    "path on the line": "/ip route rule add action=lookup-only-in-table table=main",
    "path with slashes": "/ip/route/rule\nadd action=lookup-only-in-table table=main",
    "version 7": "/routing rule\nadd action=lookup-only-in-table table=main",
}


def _tree(lines: str):
    return get_codec("mikrotik_routeros").parse(f"{_HEAD}{lines}\n")


def _routes(lines: str) -> list[tuple[str, str, str, int]]:
    return [
        (r.destination, r.gateway, r.interface, r.metric)
        for r in _tree(lines).static_routes
    ]


def _job(target: str, lines: str):
    return run_plan_with_checked_names(
        get_codec("mikrotik_routeros"), get_codec(target), f"{_HEAD}{lines}\n",
        port_rename_map={},
    )


class TestTheDefaultRoute:
    @pytest.mark.parametrize("target, line", [
        ("arista_eos", "ip route 0.0.0.0/0 192.0.2.1 1"),
        ("cisco_iosxe_cli", "ip route 0.0.0.0 0.0.0.0 192.0.2.1 1"),
        ("juniper_junos", "set routing-options static route 0.0.0.0/0 next-hop 192.0.2.1"),
    ])
    def test_it_is_in_the_output(self, target: str, line: str) -> None:
        job = _job(target, "/ip route\nadd distance=1 gateway=192.0.2.1")
        assert line in [text.strip() for text in job.rendered.splitlines()]
        assert job.status.value == "completed"

    @pytest.mark.parametrize("target", list_public_codecs())
    def test_it_is_the_output_of_the_destination_written_out(self, target: str) -> None:
        bare = _job(target, "/ip route\nadd distance=1 gateway=192.0.2.1")
        stated = _job(target, "/ip route\nadd distance=1 dst-address=0.0.0.0/0 gateway=192.0.2.1")
        none = _job(target, "")
        assert bare.rendered == stated.rendered
        assert (bare.rendered == none.rendered) == (target in _WRITES_NO_ROUTE)
        assert bare.status == stated.status

    def test_the_menu_says_the_family(self) -> None:
        assert _routes("/ipv6 route\nadd distance=1 gateway=2001:db8::1") == [
            ("::/0", "2001:db8::1", "", 1),
        ]

    def test_a_route_a_gateway(self) -> None:
        assert _routes("/ip route\nadd check-gateway=ping gateway=192.0.2.1,192.0.2.9") == [
            ("0.0.0.0/0", "192.0.2.1", "", 0), ("0.0.0.0/0", "192.0.2.9", "", 0),
        ]

    def test_several_keep_their_distances(self) -> None:
        """A second default route at a higher distance is a backup."""
        lines = (
            "/ip route\nadd distance=1 gateway=192.0.2.1\n"
            "add distance=10 gateway=192.0.2.9\nadd distance=250 gateway=192.0.2.17"
        )
        assert _routes(lines) == [
            ("0.0.0.0/0", "192.0.2.1", "", 1), ("0.0.0.0/0", "192.0.2.9", "", 10),
            ("0.0.0.0/0", "192.0.2.17", "", 250),
        ]
        written = [text.strip() for text in _job("arista_eos", lines).rendered.splitlines()]
        assert [text for text in written if text.startswith("ip route ")] == [
            "ip route 0.0.0.0/0 192.0.2.1 1", "ip route 0.0.0.0/0 192.0.2.9 10",
            "ip route 0.0.0.0/0 192.0.2.17 250",
        ]

    @pytest.mark.parametrize("words", ["type=blackhole", "blackhole", "blackhole=yes"])
    def test_one_that_discards(self, words: str) -> None:
        assert _routes(f"/ip route\nadd distance=5 {words}") == [
            ("0.0.0.0/0", "", DISCARD_HOP, 5),
        ]


class TestItIsLeftOutAsAnyRouteIs:
    @pytest.mark.parametrize("menu, dest, gateway", [
        ("ip route", "0.0.0.0/0", "192.0.2.1"), ("ipv6 route", "::/0", "2001:db8::1"),
    ])
    def test_a_disabled_one(self, menu: str, dest: str, gateway: str) -> None:
        tree = _tree(f"/{menu}\nadd disabled=yes distance=1 gateway={gateway}")
        assert tree.static_routes == []
        (row,) = tree.dropped_tier3_sections
        assert row.startswith(f"disabled: {menu} {dest} ")

    @pytest.mark.parametrize("words, said", [
        ("gateway=192.0.2.1 routing-mark=red", "routing table other than main"),
        ("gateway=192.0.2.1 routing-table=red", "routing table other than main"),
        ("gateway=192.0.2.1@red", "routing table other than main"),
        ("type=unreachable", "unreachable or prohibit"),
        ("gateway=192.0.2.1 odd-word", "no key=value and not blackhole"),
    ])
    def test_one_the_tree_cannot_hold(self, words: str, said: str) -> None:
        tree = _tree(f"/ip route\nadd distance=1 {words}")
        assert tree.static_routes == []
        (row,) = tree.dropped_tier3_sections
        assert row.startswith("/ip route: 1 ") and said in row

    @pytest.mark.parametrize("key", ["routing-mark", "routing-table"])
    def test_an_ipv6_one_of_another_table(self, key: str) -> None:
        tree = _tree(f"/ipv6 route\nadd distance=1 gateway=2001:db8::1 {key}=red")
        assert tree.static_routes == []
        (row,) = tree.dropped_tier3_sections
        assert row.startswith("/ipv6 route: 1 route(s) in a routing table other than main")


class TestWhatIsNoDefaultRoute:
    @pytest.mark.parametrize("lines", _NOT_A_ROUTE.values(), ids=_NOT_A_ROUTE)
    def test_it_is_counted_in_a_row(self, lines: str) -> None:
        tree = _tree(lines)
        assert tree.static_routes == []
        (row,) = [r for r in tree.dropped_tier3_sections if "no destination" in r]
        assert row.startswith("/ip route: 1 line(s) with no destination")
        assert "192.0.2" not in row

    @pytest.mark.parametrize("what", _NOT_A_ROUTE)
    def test_one_that_may_be_a_route_holds_the_job(self, what: str) -> None:
        tree = _tree(_NOT_A_ROUTE[what])
        (row,) = [r for r in tree.dropped_tier3_sections if "no destination" in r]
        assert holds_the_job(row) == (what in _MAY_BE_A_ROUTE)

    def test_a_disabled_one_does_not(self) -> None:
        tree = _tree('/ip route\nadd disabled=yes dst-address="" gateway=192.0.2.1')
        (row,) = [r for r in tree.dropped_tier3_sections if "no destination" in r]
        assert not holds_the_job(row)

    @pytest.mark.parametrize("lines", _RULES.values(), ids=_RULES)
    def test_a_rule_is_no_route(self, lines: str) -> None:
        tree = _tree(lines)
        assert tree.static_routes == []
        assert not [r for r in tree.dropped_tier3_sections if "no destination" in r]

    def test_a_route_with_a_destination_has_no_row(self) -> None:
        tree = _tree("/ip route\nadd dst-address=198.51.100.0/24 gateway=192.0.2.1")
        assert tree.dropped_tier3_sections == []
