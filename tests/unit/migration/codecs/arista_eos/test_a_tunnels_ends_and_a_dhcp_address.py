"""An EOS tunnel's two ends and a DHCP client address are read and written.

Arista's AVD writes a tunnel's ends after its mode -- ``tunnel source
interface <name>`` or ``tunnel source <address>``, then ``tunnel
destination <address>`` -- and a DHCP client as the interface's ``ip
address`` line, ``ip address dhcp``.  Up to 0.8.1 the EOS parser read
none of those lines and said nothing: a tunnel came out with no ends,
and a DHCP interface with no address, on every target, EOS included, in
jobs that said ``completed``.  The parser reads them now, any other form
of a tunnel's end is a row, and the renderer writes them back.  A
destination that is a host name (IOS-XE takes one) is a review line
onto EOS.  A ``tunnel mode`` is read by its words: one the tree does
not hold (more words than the mode, or ``ipv6ip``, IPv6 over IPv4,
which was read as ``ipip`` up to 0.8.1) leaves the tunnel with no
kind and is a row.  What EOS takes for a tunnel that states no mode
line is not established, and such a tunnel keeps no kind.

The IOS-XE side of the same three fields is pinned in
``tests/unit/migration/codecs/cisco_iosxe_cli/test_a_tunnels_two_ends.py``.
Each check here is also handed the defect it is for.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.arista_eos import parse as eos_parse
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

EOS = "arista_eos"
IOS = "cisco_iosxe_cli"

#: The three paths of a tunnel's ends.
_ENDS = (
    "/interfaces/interface/tunnel-source-address",
    "/interfaces/interface/tunnel-source-interface",
    "/interfaces/interface/tunnel-destination",
)

_TUNNELS = """hostname leaf
!
interface Ethernet1
   no switchport
   ip address 10.1.0.1/24
!
interface Loopback0
   ip address 192.0.2.1/32
!
interface Tunnel0
   mtu 1400
   ip address 10.9.0.1/30
   tunnel mode gre
   tunnel source interface Loopback0
   tunnel destination 198.51.100.7
!
interface Tunnel1
   ip address 10.9.1.1/30
   tunnel mode gre
   tunnel source 192.0.2.1
   tunnel destination 198.51.100.8
!
interface Tunnel2
   ip address 10.9.2.1/30
   tunnel mode gre
   tunnel source interface Ethernet1
   tunnel destination 2001:db8::7
!
"""

#: What each tunnel of :data:`_TUNNELS` states, typed by hand:
#: (source address, source interface, destination).
_STATED = {
    "Tunnel0": ("", "Loopback0", "198.51.100.7"),
    "Tunnel1": ("192.0.2.1", "", "198.51.100.8"),
    "Tunnel2": ("", "Ethernet1", "2001:db8::7"),
}

#: The lines of each end, as the output writes them.
_LINES = {
    "Tunnel0": ["   tunnel source interface Loopback0", "   tunnel destination 198.51.100.7"],
    "Tunnel1": ["   tunnel source 192.0.2.1", "   tunnel destination 198.51.100.8"],
    "Tunnel2": ["   tunnel source interface Ethernet1", "   tunnel destination 2001:db8::7"],
}

_DHCP = """hostname leaf
!
interface Ethernet1
   no switchport
   ip address dhcp
!
"""


def _one_tunnel(*lines: str) -> str:
    body = "".join(f"   {line}\n" for line in lines)
    return f"hostname leaf\n!\ninterface Tunnel0\n   ip address 10.9.0.1/30\n{body}!\n"


def _ends(tree) -> dict[str, tuple[str, str, str]]:
    return {
        iface.name: (
            iface.tunnel_source_address,
            iface.tunnel_source_interface,
            iface.tunnel_destination,
        )
        for iface in tree.interfaces
        if iface.name.startswith("Tunnel")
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


def _round_trip_problems(codec, text: str) -> list[str]:
    """What a parse, a render and a parse again lose of the ends, and
    the stanzas of the output that do not hold their lines in AVD's
    order: the mode, the source, the destination."""
    rendered = codec.render(codec.parse(text))
    back = _ends(codec.parse(rendered))
    problems = [
        f"{name}: {stated} came back as {back.get(name)}"
        for name, stated in _STATED.items()
        if back.get(name) != stated
    ]
    for name, lines in _LINES.items():
        stanza = _stanza(rendered, name)
        if [line for line in stanza if line in lines] != lines:
            problems.append(f"{name}: the lines of its ends are not {lines}")
        elif stanza.index("   tunnel mode gre") > stanza.index(lines[0]):
            problems.append(f"{name}: an end before the mode")
    return problems


# ---------------------------------------------------------------------------
# The parser
# ---------------------------------------------------------------------------


class TestTheParser:
    def test_every_tunnel_of_the_config(self) -> None:
        tree = get_codec(EOS).parse(_TUNNELS)
        assert _ends(tree) == _STATED
        assert _rows(tree) == []

    def test_a_later_line_of_the_same_end_replaces_an_earlier_one(self) -> None:
        tree = get_codec(EOS).parse(_one_tunnel(
            "tunnel source interface Loopback0", "tunnel source 192.0.2.9",
            "tunnel destination 198.51.100.1", "tunnel destination 198.51.100.2",
        ))
        assert _ends(tree) == {"Tunnel0": ("192.0.2.9", "", "198.51.100.2")}

    @pytest.mark.parametrize(("line", "end"), [
        ("tunnel destination vpn.example.test", "destination"),
        ("tunnel source vpn.example.test", "source"),
        ("tunnel source Loopback0", "source"),
        ("tunnel source interface Loopback 0", "source"),
        ("tunnel destination 198.51.100.7 extra", "destination"),
    ])
    def test_a_form_not_read_is_said(self, line: str, end: str) -> None:
        tree = get_codec(EOS).parse(_one_tunnel("tunnel mode gre", line))
        assert _ends(tree) == {"Tunnel0": ("", "", "")}
        assert _rows(tree) == [
            f"interface tunnel {end}: 1 interface(s) (Tunnel0) state it in a "
            "form this parser does not read, so the tunnel is translated "
            "without it",
        ]

    def test_a_row_names_a_few_and_counts_them_all(self) -> None:
        text = "hostname leaf\n!\n" + "".join(
            f"interface Tunnel{n}\n   tunnel destination vpn{n}.example.test\n!\n"
            for n in range(5)
        )
        assert _rows(get_codec(EOS).parse(text)) == [
            "interface tunnel destination: 5 interface(s) (Tunnel0, Tunnel1, "
            "Tunnel2, ...) state it in a form this parser does not read, so "
            "the tunnel is translated without it",
        ]

    def test_the_other_tunnel_lines_are_not_ends(self) -> None:
        tree = get_codec(EOS).parse(_one_tunnel("tunnel mode gre", "tunnel path-mtu-discovery"))
        assert _ends(tree) == {"Tunnel0": ("", "", "")}
        assert _rows(tree) == []

    def test_a_dhcp_address(self) -> None:
        (port,) = get_codec(EOS).parse(_DHCP).interfaces
        assert (port.name, port.dhcp_client, port.ipv4_addresses) == ("Ethernet1", True, [])


# ---------------------------------------------------------------------------
# EOS onto EOS
# ---------------------------------------------------------------------------


class TestTheMode:
    @pytest.mark.parametrize("mode", ["gre", "ipip", "ipsec", "vxlan", "GRE"])
    def test_a_mode_the_tree_holds(self, mode: str) -> None:
        tree = get_codec(EOS).parse(_one_tunnel(f"tunnel mode {mode}"))
        assert _kind(tree) == mode.lower()
        assert _rows(tree) == []

    @pytest.mark.parametrize("mode", ["ipv6ip", "gre multipoint", "ipip decapsulate-any"])
    def test_a_mode_the_tree_does_not_hold_is_said(self, mode: str) -> None:
        tree = get_codec(EOS).parse(_one_tunnel(f"tunnel mode {mode}"))
        assert _kind(tree) == ""
        assert _rows(tree) == [
            "interface tunnel mode: 1 interface(s) (Tunnel0) state it in a "
            "form this parser does not read, so the tunnel is translated "
            "without it",
        ]

    def test_the_last_mode_line_is_the_mode(self) -> None:
        tree = get_codec(EOS).parse(_one_tunnel("tunnel mode gre", "tunnel mode ipv6ip"))
        assert _kind(tree) == ""
        tree = get_codec(EOS).parse(_one_tunnel("tunnel mode ipv6ip", "tunnel mode gre"))
        assert _kind(tree) == "gre"

    def test_a_tunnel_with_no_mode_line_keeps_no_kind(self) -> None:
        # Not established for EOS: no default is filled in.
        tree = get_codec(EOS).parse(_one_tunnel("tunnel source 192.0.2.9"))
        assert _kind(tree) == ""


def _kind(tree) -> str:
    return next(i.tunnel_type for i in tree.interfaces if i.name == "Tunnel0")


class TestOntoItself:
    def test_the_round_trip(self) -> None:
        assert _round_trip_problems(get_codec(EOS), _TUNNELS) == []

    def test_the_job(self) -> None:
        eos = get_codec(EOS)
        job = run_plan_with_checked_names(eos, eos, _TUNNELS, port_rename_map={})
        assert job.status == MigrationJobStatus.completed
        assert _ends(eos.parse(job.rendered)) == _STATED
        assert set(_ENDS) <= set(job.validation.supported_paths)

    def test_a_dhcp_address(self) -> None:
        eos = get_codec(EOS)
        job = run_plan_with_checked_names(eos, eos, _DHCP, port_rename_map={})
        assert job.status == MigrationJobStatus.completed
        assert _stanza(job.rendered, "Ethernet1") == ["   no switchport", "   ip address dhcp"]
        assert "/interfaces/interface/dhcp-client" in job.validation.supported_paths


# ---------------------------------------------------------------------------
# Between EOS and IOS-XE, the other codec that writes the ends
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
!
interface Tunnel1
 ip address 10.9.1.1 255.255.255.252
 tunnel source 192.0.2.1
 tunnel destination vpn.example.test
!
interface GigabitEthernet1/0/1
 no switchport
 ip address dhcp
!
end
"""


class TestFromIOS:
    def test_the_ends(self) -> None:
        job = run_plan_with_checked_names(
            get_codec(IOS), get_codec(EOS), _IOS, port_rename_map={},
        )
        assert _ends(get_codec(EOS).parse(job.rendered)) == {
            "Tunnel0": ("", "Loopback0", "198.51.100.7"),
            "Tunnel1": ("192.0.2.1", "", ""),
        }

    def test_a_host_name_is_a_review_line(self) -> None:
        job = run_plan_with_checked_names(
            get_codec(IOS), get_codec(EOS), _IOS, port_rename_map={},
        )
        assert job.status == MigrationJobStatus.partial
        said = (
            "the tunnel's destination is a host name (vpn.example.test), and "
            "this codec writes an address only: the tunnel is written without it"
        )
        assert [line for line in _stanza(job.rendered, "Tunnel1") if "review:" in line] == [
            f"   ! review: {said}",
        ]
        assert f"Review: interface Tunnel1 -- {said}." in job.warnings

    def test_a_dhcp_address(self) -> None:
        job = run_plan_with_checked_names(
            get_codec(IOS), get_codec(EOS), _IOS, port_rename_map={},
        )
        (port,) = [
            iface for iface in get_codec(EOS).parse(job.rendered).interfaces
            if iface.dhcp_client
        ]
        assert port.name.startswith("Ethernet")
        assert "   no switchport" in _stanza(job.rendered, port.name)
        assert "/interfaces/interface/dhcp-client" not in {
            p.path for p in job.validation.lossy_paths
        }


class TestOntoIOS:
    def test_the_ends(self) -> None:
        job = run_plan_with_checked_names(
            get_codec(EOS), get_codec(IOS), _TUNNELS,
            port_rename_map={"Ethernet1": "GigabitEthernet1/0/1"},
        )
        assert _ends(get_codec(IOS).parse(job.rendered)) == {
            "Tunnel0": ("", "Loopback0", "198.51.100.7"),
            "Tunnel1": ("192.0.2.1", "", "198.51.100.8"),
            "Tunnel2": ("", "GigabitEthernet1/0/1", "2001:db8::7"),
        }


# ---------------------------------------------------------------------------
# Each check is handed the defect it is for
# ---------------------------------------------------------------------------


class TestTheChecksCanFail:
    def test_a_parser_that_reads_no_end(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(eos_parse, "_read_tunnel_end", lambda *_args: None)
        assert _ends(get_codec(EOS).parse(_TUNNELS)) != _STATED

    def test_a_renderer_that_writes_no_destination(self, monkeypatch: pytest.MonkeyPatch) -> None:
        eos = get_codec(EOS)
        real = eos.render

        def without(tree, *args, **kwargs):
            return "\n".join(
                line for line in real(tree, *args, **kwargs).splitlines()
                if not line.startswith("   tunnel destination")
            )

        monkeypatch.setattr(eos, "render", without)
        assert _round_trip_problems(eos, _TUNNELS) != []

    def test_a_renderer_that_writes_an_end_before_the_mode(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        eos = get_codec(EOS)
        real = eos.render

        def ends_first(tree, *args, **kwargs):
            out = real(tree, *args, **kwargs).splitlines()
            mode = out.index("   tunnel mode gre")
            out.insert(mode, out.pop(mode + 1))
            return "\n".join(out)

        monkeypatch.setattr(eos, "render", ends_first)
        assert _round_trip_problems(eos, _TUNNELS) != []
