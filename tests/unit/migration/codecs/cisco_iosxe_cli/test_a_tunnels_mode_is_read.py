"""A tunnel's mode is read by its words, and a tunnel with no mode line is GRE.

The IOS-XE CLI parser read ``tunnel mode`` by its first word: ``gre
multipoint`` (a tunnel with no one destination) was GRE, ``ipv6ip``
(IPv6 over IPv4) was IP-in-IP, and a tunnel that states no mode line
had no kind, though GRE is what IOS takes for it.  A job from IOS-XE to
IOS-XE wrote a multipoint tunnel as ``tunnel mode gre ip``, a tunnel to
one destination, in a job that said ``completed``; and a ``tunnel key``
or ``tunnel protection`` line was left out with nothing said.

Cisco's Interface and Hardware Component Command Reference, of
``tunnel mode``: "The default is GRE tunneling."  So:

* a tunnel that states no mode line is GRE -- under a name IOS gives a
  tunnel, ``Tunnel`` and its number; a name the parser takes for a
  tunnel by its first letters alone (``tunnel-ip6``, which IOS has no
  interface for) is given no kind;
* a mode line is read by its words: ``gre``, ``gre ip`` and ``gre
  ipv6`` are GRE, ``ipip`` is IP-in-IP, ``ipsec ipv4`` and ``ipsec
  ipv6`` are IPsec, and ``vxlan`` is VXLAN (the tree's kind holds no
  address family; the ends do);
* any other mode leaves the tunnel with no kind, and is said in a row
  of ``dropped_tier3_sections`` that names the interface and quotes
  nothing of the mode.  The last mode line of a stanza is the one, as
  on the device;
* a ``tunnel`` setting the tree does not hold (``key``, ``protection``,
  ``vrf``, ...) is said in a row of its own; a word the parser does not
  name is said as "another setting", so that no row quotes a word the
  config made up.

What the target then writes for a tunnel of no kind is the target's.
Onto IOS-XE and NX-OS it is a tunnel with no mode line, which each
takes for GRE, and onto RouterOS a GRE tunnel; each writes a review
line beside it that says so (the same for a kind the target has no
line for), and the job is ``partial``.  Onto VyOS it is a tunnel with
no encapsulation, under a comment line.  The NX-OS and EOS parsers,
read the same way, are pinned in ``cisco_nxos/test_a_tunnels_two_ends.py``
and ``arista_eos/test_a_tunnels_ends_and_a_dhcp_address.py``.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

IOS = "cisco_iosxe_cli"


def _one_tunnel(*lines: str) -> str:
    body = "".join(f"{line}\n" for line in lines)
    return (
        "hostname sw\n!\n"
        "interface Loopback0\n ip address 192.0.2.1 255.255.255.255\n!\n"
        f"interface Tunnel0\n ip address 10.9.0.1 255.255.255.252\n{body}!\nend\n"
    )


def _by_name(tree, name: str):
    return next(iface for iface in tree.interfaces if iface.name == name)


def _rows(rows: list[str]) -> list[str]:
    return [row for row in rows if row.startswith("tunnel ")]


def _parse(text: str):
    return get_codec(IOS).parse(text)


#: The row for a mode the tree does not hold, on ``Tunnel0``, whole.
_NOT_HELD = (
    "tunnel mode: Tunnel0 -- a mode the tree does not hold (it holds GRE, "
    "IP-in-IP, IPsec and VXLAN), so the tunnel is translated with no kind"
)


def _a_setting(statement: str, names: str = "Tunnel0") -> str:
    return (
        f"{statement}: {names} -- a setting the tree does not hold, so the "
        "tunnel is translated without it"
    )


# ---------------------------------------------------------------------------
# The parser
# ---------------------------------------------------------------------------


class TestTheMode:
    def test_a_tunnel_with_no_mode_line_is_gre(self) -> None:
        tree = _parse(_one_tunnel(" tunnel source Loopback0", " tunnel destination 198.51.100.7"))
        assert _by_name(tree, "Tunnel0").tunnel_type == "gre"
        assert _rows(tree.dropped_tier3_sections) == []

    def test_an_interface_that_is_not_a_tunnel_has_no_kind(self) -> None:
        tree = _parse(_one_tunnel())
        assert _by_name(tree, "Loopback0").tunnel_type == ""

    @pytest.mark.parametrize(("name", "kind"), [
        ("Tunnel7", "gre"),
        ("tunnel12", "gre"),
        ("tunnel-ip6", ""),
        ("Tunnel-te1", ""),
        ("Tunnel", ""),
    ])
    def test_the_default_is_for_a_tunnel_ios_has(self, name: str, kind: str) -> None:
        # The batfish interface input has ``interface tunnel-ip6`` with
        # nothing under it: GRE there was a default given to a guess.
        tree = _parse(f"hostname sw\n!\ninterface {name}\n description x\n!\nend\n")
        assert _by_name(tree, name).tunnel_type == kind

    @pytest.mark.parametrize(
        ("mode", "kind"),
        [
            ("gre", "gre"),
            ("gre ip", "gre"),
            ("gre ipv6", "gre"),
            ("ipip", "ipip"),
            ("ipsec ipv4", "ipsec"),
            ("ipsec ipv6", "ipsec"),
            ("vxlan", "vxlan"),
            ("GRE  IP", "gre"),
        ],
    )
    def test_a_mode_the_tree_holds(self, mode: str, kind: str) -> None:
        tree = _parse(_one_tunnel(f" tunnel mode {mode}"))
        assert _by_name(tree, "Tunnel0").tunnel_type == kind
        assert _rows(tree.dropped_tier3_sections) == []

    @pytest.mark.parametrize(
        "mode",
        [
            "gre multipoint",
            "gre multipoint ipv6",
            "ipv6ip",
            "ipv6ip 6to4",
            "ipip decapsulate-any",
            "mpls traffic-eng",
            "ipv6",
            "ethernet gre ipv4",
        ],
    )
    def test_a_mode_the_tree_does_not_hold(self, mode: str) -> None:
        tree = _parse(_one_tunnel(f" tunnel mode {mode}"))
        assert _by_name(tree, "Tunnel0").tunnel_type == ""
        # The row is whole: it quotes nothing of the mode.
        assert _rows(tree.dropped_tier3_sections) == [_NOT_HELD]

    def test_a_mode_line_with_no_mode(self) -> None:
        tree = _parse(_one_tunnel(" tunnel mode"))
        assert _by_name(tree, "Tunnel0").tunnel_type == ""
        assert _rows(tree.dropped_tier3_sections) == [_NOT_HELD]

    @pytest.mark.parametrize(
        ("lines", "kind", "rows"),
        [
            ((" tunnel mode gre multipoint", " tunnel mode gre ip"), "gre", []),
            ((" tunnel mode gre ip", " tunnel mode gre multipoint"), "", [_NOT_HELD]),
        ],
    )
    def test_the_last_mode_line_is_the_one(
        self, lines: tuple[str, ...], kind: str, rows: list[str],
    ) -> None:
        tree = _parse(_one_tunnel(*lines))
        assert _by_name(tree, "Tunnel0").tunnel_type == kind
        assert _rows(tree.dropped_tier3_sections) == rows


class TestTheSettings:
    @pytest.mark.parametrize(
        ("line", "statement"),
        [
            (" tunnel key 5", "tunnel key"),
            (" tunnel protection ipsec profile P1", "tunnel protection"),
            (" tunnel vrf BLUE", "tunnel vrf"),
            (" tunnel path-mtu-discovery", "tunnel path-mtu-discovery"),
            (" tunnel bandwidth transmit 1000", "tunnel bandwidth"),
            (" Tunnel TTL 8", "tunnel ttl"),
            (" tunnel made-up-word 7", "tunnel (another setting)"),
            # However long its word, a setting is said.
            (" tunnel " + "w" * 80 + " 7", "tunnel (another setting)"),
        ],
    )
    def test_a_setting_the_tree_does_not_hold(self, line: str, statement: str) -> None:
        tree = _parse(_one_tunnel(" tunnel mode gre ip", line))
        assert _by_name(tree, "Tunnel0").tunnel_type == "gre"
        assert _rows(tree.dropped_tier3_sections) == [_a_setting(statement)]

    def test_a_row_quotes_no_value(self) -> None:
        tree = _parse(_one_tunnel(
            " tunnel key 4242", " tunnel protection ipsec profile PROFILE-X",
            " tunnel zzzqqq 9",
        ))
        said = "\n".join(_rows(tree.dropped_tier3_sections))
        for word in ("4242", "PROFILE-X", "zzzqqq"):
            assert word not in said

    def test_one_row_a_statement(self) -> None:
        tree = _parse(
            "interface Tunnel0\n tunnel key 5\n!\n"
            "interface Tunnel1\n tunnel key 6\n tunnel key 7\n!\n"
        )
        assert _rows(tree.dropped_tier3_sections) == [
            _a_setting("tunnel key", "Tunnel0, Tunnel1"),
        ]


# ---------------------------------------------------------------------------
# What a job writes
# ---------------------------------------------------------------------------


def _job(target: str, *lines: str):
    return run_plan_with_checked_names(
        get_codec(IOS), get_codec(target), _one_tunnel(*lines), port_rename_map={},
    )


def _kept(target: str, *lines: str):
    # The name is kept by an entry: with none, the port translator
    # gives NX-OS no name for an IOS-XE tunnel, and drops it.
    return run_plan_with_checked_names(
        get_codec(IOS), get_codec(target), _one_tunnel(*lines),
        port_rename_map={"Tunnel0": "Tunnel0"},
    )


def _stripped(rendered: str) -> list[str]:
    return [line.strip() for line in rendered.splitlines()]


class TestTheJob:
    def test_a_multipoint_tunnel_is_not_written_to_one_destination(self) -> None:
        job = _job(IOS, " tunnel source Loopback0", " tunnel mode gre multipoint")
        assert "tunnel mode gre ip" not in _stripped(job.rendered)
        assert _NOT_HELD in job.dropped_tier3_sections

    def test_a_tunnel_with_no_mode_line_onto_itself(self) -> None:
        ios = get_codec(IOS)
        job = _job(IOS, " tunnel source Loopback0", " tunnel destination 198.51.100.7")
        # IOS takes GRE for it either way; the tree is the same again.
        assert _by_name(ios.parse(job.rendered), "Tunnel0").tunnel_type == "gre"

    def test_a_tunnel_with_no_mode_line_onto_vyos(self) -> None:
        job = _job("vyos", " tunnel source 192.0.2.1", " tunnel destination 198.51.100.7")
        lines = _stripped(job.rendered)
        assert "encapsulation gre" in lines
        assert not [line for line in lines if "no kind for this tunnel" in line]

    @pytest.mark.parametrize(("target", "line"), [
        (IOS, "! review: the tunnel's kind is not in the tree: it is written "
              "with no mode line, which IOS takes for GRE"),
        ("cisco_nxos", "! review: the tunnel's kind is not in the tree: it is "
                       "written with no mode line, which NX-OS takes for GRE"),
        ("mikrotik_routeros", "# review: the tunnel's kind is not in the tree: "
                              "it is written as a GRE tunnel"),
    ])
    def test_a_multipoint_tunnel_written_as_gre_is_said(
        self, target: str, line: str,
    ) -> None:
        job = _kept(
            target, " tunnel source 192.0.2.1", " tunnel destination 198.51.100.7",
            " tunnel mode gre multipoint",
        )
        assert _stripped(job.rendered).count(line) == 1
        assert job.status.value == "partial"
        assert [w for w in job.warnings if "the tunnel's kind is not in the tree" in w]

    @pytest.mark.parametrize("target", [IOS, "cisco_nxos", "mikrotik_routeros"])
    def test_a_gre_tunnel_has_no_such_line(self, target: str) -> None:
        job = _kept(
            target, " tunnel source 192.0.2.1", " tunnel destination 198.51.100.7",
        )
        assert "interface Tunnel0" in job.rendered or "name=Tunnel0" in job.rendered
        assert "the tunnel's kind" not in job.rendered

    @pytest.mark.parametrize("target", [IOS, "cisco_nxos"])
    def test_a_name_that_is_no_tunnel_has_no_such_line(self, target: str) -> None:
        # ``tunnel-ip6`` is no tunnel either platform has: a stanza
        # with no mode line under it is not made a GRE tunnel, and
        # nothing says it is.
        text = "hostname sw\n!\ninterface tunnel-ip6\n description x\n!\nend\n"
        job = run_plan_with_checked_names(
            get_codec(IOS), get_codec(target), text,
            port_rename_map={"tunnel-ip6": "tunnel-ip6"},
        )
        assert "interface tunnel-ip6" in job.rendered
        assert "the tunnel's kind" not in job.rendered

    def test_an_ipsec_tunnel_onto_nxos_is_said(self) -> None:
        # NX-OS writes no IPsec mode line, and a tunnel with none is GRE.
        job = _kept(
            "cisco_nxos", " tunnel source 192.0.2.1",
            " tunnel destination 198.51.100.7", " tunnel mode ipsec ipv4",
        )
        assert _stripped(job.rendered).count(
            "! review: the tunnel's kind is ipsec, which this codec does not "
            "write: it is written with no mode line, which NX-OS takes for GRE"
        ) == 1
        assert job.status.value == "partial"

    def test_an_ipsec_tunnel_onto_routeros_is_said(self) -> None:
        job = _kept(
            "mikrotik_routeros", " tunnel source 192.0.2.1",
            " tunnel destination 198.51.100.7", " tunnel mode ipsec ipv4",
        )
        assert _stripped(job.rendered).count(
            "# review: the tunnel's kind is ipsec, which this codec does not "
            "write: it is written as a GRE tunnel"
        ) == 1

    def test_a_multipoint_tunnel_onto_vyos_is_said(self) -> None:
        job = _job(
            "vyos", " tunnel source 192.0.2.1", " tunnel destination 198.51.100.7",
            " tunnel mode gre multipoint",
        )
        lines = _stripped(job.rendered)
        assert not [line for line in lines if line.startswith("encapsulation")]
        assert [line for line in lines if "no kind for this tunnel" in line]
        assert job.status.value == "partial"
