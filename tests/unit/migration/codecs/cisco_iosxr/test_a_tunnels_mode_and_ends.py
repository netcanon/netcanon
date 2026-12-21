"""An IOS XR tunnel's mode and two ends are read and written.

An IOS XR ``tunnel-ip`` interface states its mode and where its packets
leave from and go to: ``tunnel mode gre ipv4``, ``tunnel source
<interface>`` or ``tunnel source <IPv4 address>``, and ``tunnel
destination <IPv4 address>`` -- the forms Batfish's IOS XR grammar reads.
Up to 0.8.2 the parser read none of those lines and said nothing: a
tunnel came out with no mode and no ends on every target, IOS XR
included, in jobs that said ``completed``; and the renderer wrote none of
them (the matrix listed the ends unsupported and the mode lossy).  The
parser reads them now, any other form is a row, and the renderer writes
them back.  Another mode, and an end that is not an IPv4 address (an
IPv6 address, a host name IOS-XE takes), is a review line onto IOS XR,
written before the stanza: a ``!`` inside it ends the mode it is in.

The IOS-XE and EOS side of the same fields is pinned in
``tests/unit/migration/codecs/cisco_iosxe_cli/test_a_tunnels_two_ends.py``
and ``tests/unit/migration/codecs/arista_eos/
test_a_tunnels_ends_and_a_dhcp_address.py``.  Each check here is also
handed the defect it is for.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.cisco_iosxr import parse as xr_parse
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

XR = "cisco_iosxr"
IOS = "cisco_iosxe_cli"
EOS = "arista_eos"

#: The paths of a tunnel's mode and two ends.
_PATHS = (
    "/interfaces/interface/tunnel-type",
    "/interfaces/interface/tunnel-source-address",
    "/interfaces/interface/tunnel-source-interface",
    "/interfaces/interface/tunnel-destination",
)

_TUNNELS = """hostname r1
!
interface Loopback0
 ipv4 address 192.0.2.1 255.255.255.255
!
interface GigabitEthernet0/0/0/1
 ipv4 address 10.1.0.1 255.255.255.0
!
interface tunnel-ip0
 ipv4 address 10.9.0.1 255.255.255.252
 tunnel mode gre ipv4
 tunnel source Loopback0
 tunnel destination 198.51.100.7
!
interface tunnel-ip1
 ipv4 address 10.9.1.1 255.255.255.252
 tunnel mode gre ipv4
 tunnel source 192.0.2.1
 tunnel destination 198.51.100.8
!
interface tunnel-ip2
 ipv4 address 10.9.2.1 255.255.255.252
 tunnel mode gre ipv4
 tunnel source GigabitEthernet0/0/0/1
 tunnel destination 198.51.100.9
!
"""

#: What each tunnel of :data:`_TUNNELS` states, typed by hand:
#: (mode, source address, source interface, destination).
_STATED = {
    "tunnel-ip0": ("gre", "", "Loopback0", "198.51.100.7"),
    "tunnel-ip1": ("gre", "192.0.2.1", "", "198.51.100.8"),
    "tunnel-ip2": ("gre", "", "GigabitEthernet0/0/0/1", "198.51.100.9"),
}

#: The lines of each tunnel, as the output writes them, in order.
_LINES = {
    "tunnel-ip0": [
        " tunnel mode gre ipv4", " tunnel source Loopback0",
        " tunnel destination 198.51.100.7",
    ],
    "tunnel-ip1": [
        " tunnel mode gre ipv4", " tunnel source 192.0.2.1",
        " tunnel destination 198.51.100.8",
    ],
    "tunnel-ip2": [
        " tunnel mode gre ipv4", " tunnel source GigabitEthernet0/0/0/1",
        " tunnel destination 198.51.100.9",
    ],
}


def _one_tunnel(*lines: str) -> str:
    body = "".join(f" {line}\n" for line in lines)
    return (
        "hostname r1\n!\ninterface tunnel-ip0\n"
        f" ipv4 address 10.9.0.1 255.255.255.252\n{body}!\n"
    )


def _tunnels(tree) -> dict[str, tuple[str, str, str, str]]:
    return {
        iface.name: (
            iface.tunnel_type,
            iface.tunnel_source_address,
            iface.tunnel_source_interface,
            iface.tunnel_destination,
        )
        for iface in tree.interfaces
        if iface.name.lower().startswith(("tunnel", "tunnel-ip"))
    }


def _rows(tree) -> list[str]:
    return [row for row in tree.dropped_tier3_sections if row.startswith("interface tunnel ")]


def _stanza(text: str, name: str) -> list[str]:
    """The lines of the ``interface <name>`` stanza of *text*."""
    lines = text.splitlines()
    start = lines.index(f"interface {name}")
    body = []
    for line in lines[start + 1:]:
        if not line.startswith(" "):
            break
        body.append(line.rstrip())
    return body


def _the_line_before(text: str, name: str) -> str:
    lines = text.splitlines()
    return lines[lines.index(f"interface {name}") - 1]


def _round_trip_problems(codec, text: str) -> list[str]:
    """What a parse, a render and a parse again lose of the mode and the
    ends, and the stanzas of the output that do not hold their lines
    in the order mode, source, destination."""
    rendered = codec.render(codec.parse(text))
    back = _tunnels(codec.parse(rendered))
    problems = [
        f"{name}: {stated} came back as {back.get(name)}"
        for name, stated in _STATED.items()
        if back.get(name) != stated
    ]
    for name, lines in _LINES.items():
        if [line for line in _stanza(rendered, name) if line in lines] != lines:
            problems.append(f"{name}: the tunnel lines are not {lines}")
    return problems


# ---------------------------------------------------------------------------
# The parser
# ---------------------------------------------------------------------------


class TestTheParser:
    def test_every_tunnel_of_the_config(self) -> None:
        tree = get_codec(XR).parse(_TUNNELS)
        assert _tunnels(tree) == _STATED
        assert _rows(tree) == []

    def test_a_later_line_of_the_same_statement_replaces_an_earlier_one(self) -> None:
        tree = get_codec(XR).parse(_one_tunnel(
            "tunnel source Loopback0", "tunnel source 192.0.2.9",
            "tunnel destination 198.51.100.1", "tunnel destination 198.51.100.2",
        ))
        assert _tunnels(tree) == {"tunnel-ip0": ("", "192.0.2.9", "", "198.51.100.2")}

    @pytest.mark.parametrize(("line", "statement"), [
        ("tunnel mode gre ipv6", "mode"),
        ("tunnel mode ipv6ip", "mode"),
        ("tunnel mode ipsec ipv4", "mode"),
        ("tunnel mode gre multipoint", "mode"),
        ("tunnel source dynamic", "source"),
        ("tunnel source 2001:db8::1", "source"),
        ("tunnel source Loopback 0", "source"),
        ("tunnel destination 2001:db8::7", "destination"),
        ("tunnel destination vpn.example.test", "destination"),
        ("tunnel destination 198.51.100.7 extra", "destination"),
    ])
    def test_a_form_not_read_is_said(self, line: str, statement: str) -> None:
        tree = get_codec(XR).parse(_one_tunnel(line))
        assert _tunnels(tree) == {"tunnel-ip0": ("", "", "", "")}
        assert _rows(tree) == [
            f"interface tunnel {statement}: 1 interface(s) (tunnel-ip0) state "
            "it in a form this parser does not read, so the tunnel is "
            "translated without it",
        ]

    def test_a_row_names_a_few_and_counts_them_all(self) -> None:
        text = "hostname r1\n!\n" + "".join(
            f"interface tunnel-ip{n}\n tunnel destination 2001:db8::{n + 1}\n!\n"
            for n in range(5)
        )
        assert _rows(get_codec(XR).parse(text)) == [
            "interface tunnel destination: 5 interface(s) (tunnel-ip0, "
            "tunnel-ip1, tunnel-ip2, ...) state it in a form this parser does "
            "not read, so the tunnel is translated without it",
        ]

    def test_the_other_tunnel_lines_are_not_ends(self) -> None:
        tree = get_codec(XR).parse(_one_tunnel(
            "tunnel mode gre ipv4", "tunnel key 5", "tunnel path-mtu-discovery",
        ))
        assert _tunnels(tree) == {"tunnel-ip0": ("gre", "", "", "")}
        assert _rows(tree) == []


# ---------------------------------------------------------------------------
# IOS XR onto IOS XR
# ---------------------------------------------------------------------------


class TestOntoItself:
    def test_the_round_trip(self) -> None:
        assert _round_trip_problems(get_codec(XR), _TUNNELS) == []

    def test_the_job(self) -> None:
        xr = get_codec(XR)
        job = run_plan_with_checked_names(xr, xr, _TUNNELS, port_rename_map={})
        assert job.status == MigrationJobStatus.completed
        assert _tunnels(xr.parse(job.rendered)) == _STATED
        assert set(_PATHS) <= set(job.validation.supported_paths)
        assert "review:" not in job.rendered


# ---------------------------------------------------------------------------
# From IOS-XE, whose tunnel names IOS XR has no form for: a map names them
# ---------------------------------------------------------------------------

_IOS = """hostname sw
!
interface Loopback0
 ip address 192.0.2.1 255.255.255.255
!
interface Tunnel0
 ip address 10.9.0.1 255.255.255.252
 tunnel source Loopback0
 tunnel destination 198.51.100.7
 tunnel mode gre ip
!
interface Tunnel1
 ip address 10.9.1.1 255.255.255.252
 tunnel source 192.0.2.1
 tunnel destination vpn.example.test
!
interface Tunnel2
 ip address 10.9.2.1 255.255.255.252
 tunnel source 2001:db8::1
 tunnel destination 198.51.100.9
 tunnel mode ipip
!
end
"""

_NAMED = {"Tunnel0": "tunnel-ip0", "Tunnel1": "tunnel-ip1", "Tunnel2": "tunnel-ip2"}

#: The review lines of the output, typed by hand, by the interface each
#: is written before.
_SAID = {
    "tunnel-ip1": (
        "! interface tunnel-ip1 -- review: the tunnel's destination is "
        "vpn.example.test, and this codec writes an IPv4 address only: the "
        "tunnel is written without it"
    ),
    "tunnel-ip2": (
        "! interface tunnel-ip2 -- review: the tunnel's source is "
        "2001:db8::1, and this codec writes an interface or an IPv4 address "
        "only: the tunnel is written without it"
    ),
}


class TestFromIOS:
    def _job(self):
        return run_plan_with_checked_names(
            get_codec(IOS), get_codec(XR), _IOS, port_rename_map=_NAMED,
        )

    def test_the_mode_and_the_ends(self) -> None:
        job = self._job()
        # A tunnel IOS states no mode line for is GRE
        # (cisco_iosxe_cli/test_a_tunnels_mode_is_read.py).
        assert _tunnels(get_codec(XR).parse(job.rendered)) == {
            "tunnel-ip0": ("gre", "", "Loopback0", "198.51.100.7"),
            "tunnel-ip1": ("gre", "192.0.2.1", "", ""),
            "tunnel-ip2": ("", "", "", "198.51.100.9"),
        }

    def test_what_is_not_written_is_a_review_line_before_the_stanza(self) -> None:
        job = self._job()
        assert job.status == MigrationJobStatus.partial
        assert _the_line_before(job.rendered, "tunnel-ip1") == _SAID["tunnel-ip1"]
        mode = (
            "! interface tunnel-ip2 -- review: the tunnel's mode is ipip, and "
            "this codec writes GRE over IPv4 only: the tunnel is written "
            "without its mode"
        )
        lines = job.rendered.splitlines()
        at = lines.index("interface tunnel-ip2")
        assert lines[at - 2:at] == [mode, _SAID["tunnel-ip2"]]
        for name in ("tunnel-ip0", "tunnel-ip1", "tunnel-ip2"):
            assert [line for line in _stanza(job.rendered, name) if "review" in line] == []

    def test_each_is_a_warning(self) -> None:
        warnings = self._job().warnings
        for line in _SAID.values():
            place, why = line[2:].split(" -- review: ")
            assert f"Review: {place} -- {why}." in warnings

    def test_with_no_entry_the_names_are_not_settled(self) -> None:
        job = run_plan_with_checked_names(
            get_codec(IOS), get_codec(XR), _IOS, port_rename_map={},
        )
        assert job.status == MigrationJobStatus.partial
        assert sorted(job.unresolved_ports) == ["Tunnel0", "Tunnel1", "Tunnel2"]


# ---------------------------------------------------------------------------
# From IOS XR onto the two other codecs that write the ends
# ---------------------------------------------------------------------------


class TestOntoTheOthers:
    def test_onto_ios(self) -> None:
        job = run_plan_with_checked_names(
            get_codec(XR), get_codec(IOS), _TUNNELS, port_rename_map={},
        )
        assert job.status == MigrationJobStatus.completed
        assert _tunnels(get_codec(IOS).parse(job.rendered)) == {
            "Tunnel0": ("gre", "", "Loopback0", "198.51.100.7"),
            "Tunnel1": ("gre", "192.0.2.1", "", "198.51.100.8"),
            "Tunnel2": ("gre", "", "GigabitEthernet0/0/1", "198.51.100.9"),
        }

    def test_onto_eos(self) -> None:
        job = run_plan_with_checked_names(
            get_codec(XR), get_codec(EOS), _TUNNELS,
            port_rename_map={"GigabitEthernet0/0/0/1": "Ethernet2"},
        )
        assert job.status == MigrationJobStatus.completed
        assert _tunnels(get_codec(EOS).parse(job.rendered)) == {
            "Tunnel0": ("gre", "", "Loopback0", "198.51.100.7"),
            "Tunnel1": ("gre", "192.0.2.1", "", "198.51.100.8"),
            "Tunnel2": ("gre", "", "Ethernet2", "198.51.100.9"),
        }


# ---------------------------------------------------------------------------
# Each check is handed the defect it is for
# ---------------------------------------------------------------------------


class TestTheChecksCanFail:
    def test_a_parser_that_reads_no_tunnel_line(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(xr_parse, "_read_tunnel_line", lambda *_args: False)
        tree = get_codec(XR).parse(_TUNNELS)
        assert _tunnels(tree) != _STATED
        assert len(_rows(tree)) == 3

    def test_a_renderer_that_writes_no_destination(self, monkeypatch: pytest.MonkeyPatch) -> None:
        xr = get_codec(XR)
        real = xr.render

        def without(tree, *args, **kwargs):
            return "\n".join(
                line for line in real(tree, *args, **kwargs).splitlines()
                if not line.startswith(" tunnel destination")
            )

        monkeypatch.setattr(xr, "render", without)
        assert _round_trip_problems(xr, _TUNNELS) != []

    def test_a_renderer_that_writes_the_mode_last(self, monkeypatch: pytest.MonkeyPatch) -> None:
        xr = get_codec(XR)
        real = xr.render

        def mode_last(tree, *args, **kwargs):
            out = real(tree, *args, **kwargs).splitlines()
            mode = out.index(" tunnel mode gre ipv4")
            out.insert(mode + 2, out.pop(mode))
            return "\n".join(out)

        monkeypatch.setattr(xr, "render", mode_last)
        assert _round_trip_problems(xr, _TUNNELS) != []
