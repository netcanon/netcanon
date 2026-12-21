"""A RouterOS tunnel's two ends are read and written.

RouterOS states a tunnel's ends on its ``add`` line, ``local-address=``
and ``remote-address=``, under ``/interface gre``, ``/interface eoip``
and ``/interface ipip`` (MikroTik's pages type both as an IP address).
Up to 0.8.2 the parser read neither and the renderer wrote the
placeholder ``remote-address=0.0.0.0``: RouterOS to RouterOS gave a
tunnel to a real far end as one to nowhere, in a job that said
``completed``, and no row named the line's other keys.

The checks read the output's ``add`` lines with a reader of this
module's own, never the codec's parser.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.mikrotik_routeros import render as ros_render
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

ROS = get_codec("mikrotik_routeros")
IOS = get_codec("cisco_iosxe_cli")
PARTIAL = MigrationJobStatus.partial
_MENUS = ("/interface gre", "/interface eoip", "/interface ipip")
_PAIR = re.compile(r'([\w-]+)=("[^"]*"|\S+)')

_TUNNELS = (
    "/system identity\nset name=r1\n"
    "/interface gre\n"
    "add local-address=192.0.2.1 name=gre1 remote-address=198.51.100.9\n"
    "/interface eoip\n"
    "add name=eoip1 remote-address=198.51.100.10 tunnel-id=7\n"
    "/interface ipip\n"
    "add ipsec-secret=fakeSecret local-address=192.0.2.1 name=ipip1 "
    "remote-address=198.51.100.11\n"
    "/ip address\nadd address=172.16.0.1/30 interface=gre1\n"
)

_AT_ITS_DEFAULTS = (
    "/interface gre\n"
    'add allow-fast-path=yes clamp-tcp-mss=yes dont-fragment=no ipsec-secret="" '
    "keepalive=10s,10 l2mtu=65535 local-address=0.0.0.0 mtu=auto name=gre1 "
    "remote-address=198.51.100.9\n"
)


def _ios(source: str, destination: str) -> str:
    return (
        "hostname r1\ninterface Tunnel1\n ip address 172.16.0.1 255.255.255.252\n"
        f" tunnel source {source}\n tunnel destination {destination}\n!\n"
    )


def _ends(text: str) -> dict[str, tuple[str, str]]:
    """Each tunnel ``add`` line of *text* by its name: its local and
    remote address, ``""`` where the line has none."""
    ends: dict[str, tuple[str, str]] = {}
    menu = ""
    for line in text.splitlines():
        if line.startswith("/"):
            menu = line.strip()
        elif menu in _MENUS and line.startswith("add "):
            pairs = dict(_PAIR.findall(line))
            ends[pairs["name"].strip('"')] = (
                pairs.get("local-address", ""), pairs.get("remote-address", ""),
            )
    return ends


def _rows(text: str) -> list[str]:
    return [
        r for r in ROS.parse(text).dropped_tier3_sections
        if r.startswith(_MENUS)
    ]


class TestFromRouterOS:
    def test_the_ends_are_read(self) -> None:
        tree = ROS.parse(_TUNNELS)
        held = {
            i.name: (i.tunnel_source_address, i.tunnel_destination)
            for i in tree.interfaces if i.tunnel_type
        }
        assert held == {
            "gre1": ("192.0.2.1", "198.51.100.9"),
            "eoip1": ("", "198.51.100.10"),
            "ipip1": ("192.0.2.1", "198.51.100.11"),
        }

    def test_routeros_to_routeros_writes_them_back(self) -> None:
        job = run_plan_with_checked_names(ROS, ROS, _TUNNELS, port_rename_map={})
        assert _ends(job.rendered) == _ends(_TUNNELS)
        assert "endpoint placeholder" not in job.rendered

    def test_the_keys_not_read_are_a_row_by_name_and_never_by_value(self) -> None:
        assert _rows(_TUNNELS) == [
            "/interface eoip: tunnel-id of 1 tunnel(s) (eoip1) not read; not translated",
            "/interface ipip: ipsec-secret of 1 tunnel(s) (ipip1) not read; not translated",
        ]
        job = run_plan_with_checked_names(ROS, ROS, _TUNNELS, port_rename_map={})
        assert "fakeSecret" not in " ".join(job.dropped_tier3_sections)
        assert "fakeSecret" not in job.rendered

    def test_a_line_at_its_defaults_has_no_row(self) -> None:
        assert _rows(_AT_ITS_DEFAULTS) == []
        tree = ROS.parse(_AT_ITS_DEFAULTS)
        gre = next(i for i in tree.interfaces if i.name == "gre1")
        # GRE's default local address states no end.
        assert (gre.tunnel_source_address, gre.tunnel_destination) == ("", "198.51.100.9")

    def test_an_end_that_is_not_an_address_is_named(self) -> None:
        text = "/interface gre\nadd name=gre1 remote-address=far-end\n"
        assert _rows(text) == [
            "/interface gre: remote-address of 1 tunnel(s) (gre1) not read; not translated",
        ]


class TestOntoRouterOS:
    def test_an_ios_xe_tunnels_ends_are_written(self) -> None:
        job = run_plan_with_checked_names(
            IOS, ROS, _ios("192.0.2.1", "198.51.100.9"), port_rename_map={},
        )
        assert ("192.0.2.1", "198.51.100.9") in _ends(job.rendered).values()

    @pytest.mark.parametrize(("source", "destination", "named"), [
        ("192.0.2.1", "2001:db8::9", "2001:db8::9"),
        ("Loopback0", "198.51.100.9", "Loopback0"),
    ])
    def test_an_end_the_line_cannot_hold_is_a_review_line_and_holds_the_job(
        self, source: str, destination: str, named: str,
    ) -> None:
        text = _ios(source, destination)
        tree = IOS.parse(text)
        tunnel = next(i for i in tree.interfaces if i.name == "Tunnel1")
        assert named in (
            tunnel.tunnel_source_interface, tunnel.tunnel_source_address,
            tunnel.tunnel_destination,
        )
        job = run_plan_with_checked_names(IOS, ROS, text, port_rename_map={})
        reviews = [ln for ln in job.rendered.splitlines() if ln.startswith("# review:")]
        # The port translator gives an interface its RouterOS name
        # (``Loopback0`` is ``loopback0``).
        assert any(named.lower() in ln.lower() for ln in reviews)
        assert job.status is PARTIAL
        assert any(named.lower() in w.lower() for w in job.warnings)

    def test_the_matrix_says_which_ends_are_written(self) -> None:
        classify = ROS.capabilities.classify
        assert classify("/interfaces/interface/tunnel-source-address") == "supported"
        assert classify("/interfaces/interface/tunnel-destination") == "supported"
        assert classify("/interfaces/interface/tunnel-source-interface") == "unsupported"


class TestTheCheckCanFail:
    def test_a_renderer_that_writes_no_end_is_seen(self, monkeypatch) -> None:
        monkeypatch.setattr(
            ros_render, "_tunnel_ends", lambda iface: (["remote-address=0.0.0.0"], []),
        )
        job = run_plan_with_checked_names(ROS, ROS, _TUNNELS, port_rename_map={})
        assert _ends(job.rendered) != _ends(_TUNNELS)
