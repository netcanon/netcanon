"""An NX-OS tunnel's two ends are read and written.

An NX-OS tunnel interface states where its packets leave from and go
to: ``tunnel source {ip-address | interface-name}`` and ``tunnel
destination {ip-address | host-name}``, as Cisco's Nexus 9000 NX-OS
Interfaces Configuration Guide gives them -- an interface written as
its type and its number apart (``tunnel source ethernet 1/2``) in the
guide's own example.  Up to 0.8.1 the parser read the tunnel's mode and
neither end, and said nothing: a tunnel came out with no ends on every
target, NX-OS included, in jobs that said ``completed``; and the
renderer wrote neither (the matrix listed both unsupported).  The
parser reads them now, any other form or statement is a row, and the
renderer writes them back.  An end that is an IPv6 address is a review
line onto NX-OS.  A ``tunnel mode`` line with words the parser does not
read (``ipip decapsulate-any``, a tunnel that carries no outbound
traffic) is a row too, where it used to be read as a plain mode.

The IOS-XE, EOS and IOS XR side of the same fields is pinned in
``tests/unit/migration/codecs/cisco_iosxe_cli/test_a_tunnels_two_ends.py``
and beside it.  Each check here is also handed the defect it is for.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.cisco_nxos import parse as nxos_parse
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

NXOS = "cisco_nxos"
IOS = "cisco_iosxe_cli"

#: The paths of a tunnel's two ends.
_PATHS = (
    "/interfaces/interface/tunnel-source-address",
    "/interfaces/interface/tunnel-source-interface",
    "/interfaces/interface/tunnel-destination",
)

_TUNNELS = """hostname n1
feature tunnel
interface loopback0
  ip address 192.0.2.1/32
interface Ethernet1/2
  no switchport
  ip address 192.0.2.55/24
interface Tunnel0
  ip address 10.9.0.1/30
  tunnel source loopback0
  tunnel destination 198.51.100.7
  tunnel mode gre ip
interface Tunnel1
  ip address 10.9.1.1/30
  tunnel source 192.0.2.1
  tunnel destination vpn.example.test
interface Tunnel2
  ip address 10.9.2.1/30
  tunnel source ethernet 1/2
  tunnel destination 198.51.100.9
  tunnel mode ipip
"""

#: What each tunnel of :data:`_TUNNELS` states, typed by hand: mode,
#: source address, source interface, destination.
_STATED = {
    "Tunnel0": ("gre", "", "loopback0", "198.51.100.7"),
    "Tunnel1": ("", "192.0.2.1", "", "vpn.example.test"),
    "Tunnel2": ("ipip", "", "ethernet1/2", "198.51.100.9"),
}

#: The tunnel lines of each stanza of the output, typed by hand.
_LINES = {
    "Tunnel0": [
        "  tunnel mode gre ip", "  tunnel source loopback0",
        "  tunnel destination 198.51.100.7",
    ],
    "Tunnel1": ["  tunnel source 192.0.2.1", "  tunnel destination vpn.example.test"],
    "Tunnel2": [
        "  tunnel mode ipip", "  tunnel source ethernet1/2",
        "  tunnel destination 198.51.100.9",
    ],
}


def _one_tunnel(*lines: str) -> str:
    body = "".join(f"  {line}\n" for line in lines)
    return f"hostname n1\ninterface Tunnel0\n  ip address 10.9.0.1/30\n{body}"


def _tunnels(tree) -> dict[str, tuple[str, str, str, str]]:
    return {
        iface.name: (
            iface.tunnel_type,
            iface.tunnel_source_address,
            iface.tunnel_source_interface,
            iface.tunnel_destination,
        )
        for iface in tree.interfaces
        if iface.name.lower().startswith("tunnel")
    }


def _rows(tree) -> list[str]:
    return [row for row in tree.dropped_tier3_sections if row.startswith("interface ")
            and "tunnel" in row.split(":", 1)[0]]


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


def _round_trip_problems(codec, text: str) -> list[str]:
    """What a parse, a render and a parse again lose of the mode and the
    ends, and the stanzas of the output whose tunnel lines are not the
    ones typed above."""
    rendered = codec.render(codec.parse(text))
    back = _tunnels(codec.parse(rendered))
    problems = [
        f"{name}: {stated} came back as {back.get(name)}"
        for name, stated in _STATED.items()
        if back.get(name) != stated
    ]
    for name, lines in _LINES.items():
        written = [line for line in _stanza(rendered, name) if line.startswith("  tunnel ")]
        if written != lines:
            problems.append(f"{name}: the tunnel lines are {written}, not {lines}")
    return problems


# ---------------------------------------------------------------------------
# The parser
# ---------------------------------------------------------------------------


class TestTheParser:
    def test_every_tunnel_of_the_config(self) -> None:
        tree = get_codec(NXOS).parse(_TUNNELS)
        assert _tunnels(tree) == _STATED
        assert _rows(tree) == []

    def test_a_later_line_of_the_same_statement_replaces_an_earlier_one(self) -> None:
        tree = get_codec(NXOS).parse(_one_tunnel(
            "tunnel source loopback0", "tunnel source 192.0.2.9",
            "tunnel destination 198.51.100.1", "tunnel destination 198.51.100.2",
        ))
        assert _tunnels(tree) == {"Tunnel0": ("", "192.0.2.9", "", "198.51.100.2")}

    @pytest.mark.parametrize(("line", "label"), [
        ("tunnel mode ipip decapsulate-any", "tunnel mode"),
        ("tunnel mode gre", "tunnel mode"),
        ("tunnel mode gre ipv6", "tunnel mode"),
        ("tunnel source direct", "tunnel source"),
        ("tunnel source 2001:db8::1", "tunnel source"),
        ("tunnel source loopback0 extra", "tunnel source"),
        ("tunnel destination 2001:db8::7", "tunnel destination"),
        ("tunnel destination 198.51.100.7 extra", "tunnel destination"),
        ("tunnel destination", "tunnel destination"),
        ("tunnel use-vrf blue", "tunnel use-vrf"),
        ("tunnel path-mtu-discovery 25 1500", "tunnel path-mtu-discovery"),
        ("tunnel keepalive 10", "a tunnel line of another kind"),
    ])
    def test_a_line_not_read_is_said(self, line: str, label: str) -> None:
        tree = get_codec(NXOS).parse(_one_tunnel(line))
        assert _tunnels(tree) == {"Tunnel0": ("", "", "", "")}
        assert _rows(tree) == [
            f"interface {label}: 1 interface(s) (Tunnel0) state it in a form "
            "this parser does not read, so the tunnel is translated without it",
        ]

    def test_a_row_names_a_few_and_counts_them_all(self) -> None:
        text = "hostname n1\n" + "".join(
            f"interface Tunnel{n}\n  tunnel use-vrf blue\n" for n in range(5)
        )
        assert _rows(get_codec(NXOS).parse(text)) == [
            "interface tunnel use-vrf: 5 interface(s) (Tunnel0, Tunnel1, "
            "Tunnel2, ...) state it in a form this parser does not read, so "
            "the tunnel is translated without it",
        ]

    def test_a_row_shows_no_word_of_a_statement_it_does_not_know(self) -> None:
        tree = get_codec(NXOS).parse(_one_tunnel("tunnel s3cretword 1"))
        assert all("s3cretword" not in row for row in tree.dropped_tier3_sections)


# ---------------------------------------------------------------------------
# NX-OS onto NX-OS
# ---------------------------------------------------------------------------


class TestOntoItself:
    def test_the_round_trip(self) -> None:
        assert _round_trip_problems(get_codec(NXOS), _TUNNELS) == []

    def test_the_job(self) -> None:
        nxos = get_codec(NXOS)
        job = run_plan_with_checked_names(nxos, nxos, _TUNNELS, port_rename_map={})
        assert job.status == MigrationJobStatus.completed
        assert _tunnels(nxos.parse(job.rendered)) == _STATED
        assert set(_PATHS) <= set(job.validation.supported_paths)
        assert "review:" not in job.rendered


# ---------------------------------------------------------------------------
# From IOS-XE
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
 tunnel destination 2001:db8::7
!
interface Tunnel2
 ip address 10.9.2.1 255.255.255.252
 tunnel source 2001:db8::1
 tunnel destination vpn.example.test
!
end
"""

#: The review lines of the output, typed by hand, by the stanza each
#: is in.
_SAID = {
    "Tunnel1": (
        "  ! review: the tunnel's destination is 2001:db8::7, and this codec "
        "writes an IPv4 address or a host name only: the tunnel is written "
        "without it"
    ),
    "Tunnel2": (
        "  ! review: the tunnel's source is 2001:db8::1, and this codec "
        "writes an interface or an IPv4 address only: the tunnel is written "
        "without it"
    ),
}


class TestFromIOS:
    def _job(self):
        return run_plan_with_checked_names(
            get_codec(IOS), get_codec(NXOS), _IOS,
            port_rename_map={name: name for name in ("Tunnel0", "Tunnel1", "Tunnel2")},
        )

    def test_the_ends(self) -> None:
        job = self._job()
        # A tunnel IOS states no mode line for is GRE
        # (cisco_iosxe_cli/test_a_tunnels_mode_is_read.py).
        assert _tunnels(get_codec(NXOS).parse(job.rendered)) == {
            "Tunnel0": ("gre", "", "loopback0", "198.51.100.7"),
            "Tunnel1": ("gre", "192.0.2.1", "", ""),
            "Tunnel2": ("gre", "", "", "vpn.example.test"),
        }

    def test_what_is_not_written_is_a_review_line_in_the_stanza(self) -> None:
        job = self._job()
        assert job.status == MigrationJobStatus.partial
        for name, line in _SAID.items():
            assert [ln for ln in _stanza(job.rendered, name) if "review" in ln] == [line]
        assert [ln for ln in _stanza(job.rendered, "Tunnel0") if "review" in ln] == []

    def test_each_is_a_warning(self) -> None:
        warnings = self._job().warnings
        for name, line in _SAID.items():
            why = line.split("review: ", 1)[1]
            assert f"Review: interface {name} -- {why}." in warnings


# ---------------------------------------------------------------------------
# From NX-OS onto IOS-XE, which writes the ends too
# ---------------------------------------------------------------------------


class TestOntoIOS:
    def test_the_ends(self) -> None:
        job = run_plan_with_checked_names(
            get_codec(NXOS), get_codec(IOS), _TUNNELS, port_rename_map={},
        )
        ends = _tunnels(get_codec(IOS).parse(job.rendered))
        assert ends["Tunnel0"] == ("gre", "", "Loopback0", "198.51.100.7")
        # Of no kind in the tree, so written with no mode line, which IOS
        # reads as GRE.
        assert ends["Tunnel1"] == ("gre", "192.0.2.1", "", "vpn.example.test")
        # The source port's name is the translator's to move, as every
        # name of the config is; whatever it moved to, it is a name.
        assert ends["Tunnel2"][0] == "ipip"
        assert ends["Tunnel2"][2] and ends["Tunnel2"][3] == "198.51.100.9"


# ---------------------------------------------------------------------------
# Each check is handed the defect it is for
# ---------------------------------------------------------------------------


class TestTheChecksCanFail:
    def test_a_parser_that_reads_no_tunnel_line(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(nxos_parse, "_read_tunnel_line", lambda *_args: False)
        tree = get_codec(NXOS).parse(_TUNNELS)
        assert _tunnels(tree) != _STATED
        assert len(_rows(tree)) == 3

    def test_a_renderer_that_writes_no_destination(self, monkeypatch: pytest.MonkeyPatch) -> None:
        nxos = get_codec(NXOS)
        real = nxos.render

        def without(tree, *args, **kwargs):
            return "\n".join(
                line for line in real(tree, *args, **kwargs).splitlines()
                if not line.startswith("  tunnel destination")
            )

        monkeypatch.setattr(nxos, "render", without)
        assert _round_trip_problems(nxos, _TUNNELS) != []
