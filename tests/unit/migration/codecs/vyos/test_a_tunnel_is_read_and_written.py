"""A VyOS GRE or IP-IP tunnel is read, and written, with its two ends.

Up to 0.8.1 the VyOS parser read no ``interfaces tunnel`` stanza (it
was a row) and the renderer wrote every tunnel of another vendor as an
``ethernet`` stanza with no encapsulation and no ends, and its matrix
said so (``tunnel-type`` lossy, the ends unsupported).  Now:

* the parser reads a ``tunnel tunN`` stanza whose ``encapsulation`` is
  ``gre`` or ``ipip`` into a tunnel of the tree, with ``source-address``
  and ``remote`` as its two ends, in both the block and the ``set``
  form; a tunnel of another encapsulation (``gretap``, ``ip6gre``,
  ``sit``, ...) or of none is left out and said in a row, and so is a
  setting of a read tunnel that is not translated (``parameters``,
  ``source-interface``, an end that is not an address);
* the renderer writes a tunnel named as VyOS names one (``tunN``, the
  name the port translator gives a tunnel of another vendor) as
  ``interfaces tunnel tunN`` with ``encapsulation``, ``remote`` and
  ``source-address``; what VyOS has no form for here -- a tunnel of
  another kind or of none stated, GRE or IP-IP over IPv6, an end that
  is a host name, a source taken from an interface -- is a review line,
  said in the job's warnings, and the job is ``partial``.

Each text and each expected line below is typed by hand.
"""
from __future__ import annotations

from typing import Any

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
)
from netcanon.migration.codecs.registry import get_codec
from netcanon.migration.codecs.vyos.port_names import (
    classify_port_name,
    format_port_identity,
)
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import (
    run_plan,
    run_plan_with_checked_names,
)

PARTIAL = MigrationJobStatus.partial
COMPLETED = MigrationJobStatus.completed

BLOCK = """interfaces {
    ethernet eth0 {
        address 192.0.2.1/24
    }
    tunnel tun0 {
        address 10.9.9.1/30
        description "to-branch"
        encapsulation gre
        remote 198.51.100.7
        source-address 192.0.2.1
    }
}
system {
    host-name r1
}
"""

SET = """set interfaces ethernet eth0 address '192.0.2.1/24'
set interfaces tunnel tun0 address '10.9.9.1/30'
set interfaces tunnel tun0 description 'to-branch'
set interfaces tunnel tun0 encapsulation 'gre'
set interfaces tunnel tun0 remote '198.51.100.7'
set interfaces tunnel tun0 source-address '192.0.2.1'
set system host-name 'r1'
"""

IOSXE = """hostname r1
!
interface GigabitEthernet1
 ip address 192.0.2.1 255.255.255.0
!
interface Tunnel0
 description to-branch
 ip address 10.9.9.1 255.255.255.252
 tunnel source 192.0.2.1
 tunnel destination 198.51.100.7
 tunnel mode gre ip
!
end
"""


def _tunnels(tree: CanonicalIntent) -> list[CanonicalInterface]:
    return [i for i in tree.interfaces if i.name.startswith("tun")]


def _vyos_text(*tunnel_lines: str) -> str:
    body = "".join(f"        {line}\n" for line in tunnel_lines)
    return (
        "interfaces {\n"
        "    ethernet eth0 {\n"
        "        address 192.0.2.1/24\n"
        "    }\n"
        "    tunnel tun1 {\n"
        "        address 10.9.9.5/30\n"
        f"{body}"
        "    }\n"
        "}\n"
    )


# ---------------------------------------------------------------------------
# The parser
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("text", [BLOCK, SET], ids=["block", "set"])
def test_a_gre_tunnel_is_read_with_its_two_ends(text: str) -> None:
    tree = get_codec("vyos").parse(text)
    [tunnel] = _tunnels(tree)
    assert tunnel.name == "tun0"
    assert tunnel.interface_type == "ianaift:tunnel"
    assert tunnel.tunnel_type == "gre"
    assert tunnel.tunnel_source_address == "192.0.2.1"
    assert tunnel.tunnel_destination == "198.51.100.7"
    assert tunnel.tunnel_source_interface == ""
    assert tunnel.description == "to-branch"
    assert [(a.ip, a.prefix_length) for a in tunnel.ipv4_addresses] == [("10.9.9.1", 30)]
    assert not any("tunnel" in row for row in tree.dropped_tier3_sections)


def test_an_ipip_tunnel_is_read() -> None:
    tree = get_codec("vyos").parse(_vyos_text(
        "encapsulation ipip", "remote 198.51.100.9", "source-address 192.0.2.1",
    ))
    [tunnel] = _tunnels(tree)
    assert (tunnel.tunnel_type, tunnel.tunnel_source_address, tunnel.tunnel_destination) == (
        "ipip", "192.0.2.1", "198.51.100.9",
    )


@pytest.mark.parametrize(
    ("lines", "named"),
    [
        (("encapsulation gretap", "remote 198.51.100.9"), "tun1 gretap"),
        (("encapsulation ip6gre", "remote 2001:db8::9"), "tun1 ip6gre"),
        (("encapsulation sit", "remote 198.51.100.9"), "tun1 sit"),
        (("remote 198.51.100.9",), "tun1 (no encapsulation)"),
    ],
    ids=["gretap", "ip6gre", "sit", "none"],
)
def test_a_tunnel_of_another_encapsulation_is_left_out_and_said(
    lines: tuple[str, ...], named: str,
) -> None:
    """A ``gretap`` tunnel carries Ethernet frames, ``ip6gre`` runs GRE
    over IPv6 and ``sit`` carries IPv6 over IPv4: none is the tree's
    ``gre`` or ``ipip``, so the tunnel is left out, not mis-typed."""
    tree = get_codec("vyos").parse(_vyos_text(*lines))
    assert _tunnels(tree) == []
    assert tree.dropped_tier3_sections == [
        f"interfaces tunnel: 1 tunnel(s) ({named}) not translated: the tree "
        "holds a gre or an ipip tunnel, and this one states another "
        "encapsulation or none",
    ]


def test_a_setting_that_is_not_translated_is_said() -> None:
    tree = get_codec("vyos").parse(_vyos_text(
        "encapsulation gre",
        "parameters {",
        "    ip {",
        "        key 7",
        "    }",
        "}",
        "remote vpn.example.test",
        "source-address 192.0.2.1",
        "source-interface eth0",
    ))
    [tunnel] = _tunnels(tree)
    assert tunnel.tunnel_type == "gre"
    assert tunnel.tunnel_destination == ""
    assert tunnel.tunnel_source_interface == ""
    [row] = [row for row in tree.dropped_tier3_sections if row.startswith("interfaces tunnel")]
    assert row.startswith("interfaces tunnel: 1 tunnel(s) (tun1) state settings that are not translated (")
    for word in ("parameters", "remote", "source-interface"):
        assert word in row
    # A row shows a word of the config, never a value under it.
    assert "vpn.example.test" not in row
    assert "eth0" not in row


# ---------------------------------------------------------------------------
# The renderer
# ---------------------------------------------------------------------------


def test_a_vyos_tunnel_comes_back_from_vyos() -> None:
    job = run_plan_with_checked_names(
        get_codec("vyos"), get_codec("vyos"), BLOCK, port_rename_map={},
    )
    assert job.status is COMPLETED, (job.error, job.warnings)
    lines = [line.strip() for line in job.rendered.splitlines()]
    at = lines.index("tunnel tun0 {")
    assert lines[at + 1:at + 7] == [
        'address "10.9.9.1/30"',
        'description "to-branch"',
        "encapsulation gre",
        "remote 198.51.100.7",
        "source-address 192.0.2.1",
        "}",
    ]
    [tunnel] = _tunnels(get_codec("vyos").parse(job.rendered))
    assert (tunnel.tunnel_type, tunnel.tunnel_source_address, tunnel.tunnel_destination) == (
        "gre", "192.0.2.1", "198.51.100.7",
    )


def test_an_ios_xe_gre_tunnel_reaches_vyos_and_comes_back() -> None:
    to_vyos = run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec("vyos"), IOSXE, port_rename_map={},
    )
    lines = [line.strip() for line in to_vyos.rendered.splitlines()]
    at = lines.index("tunnel tun0 {")
    assert lines[at + 1:at + 7] == [
        'address "10.9.9.1/30"',
        'description "to-branch"',
        "encapsulation gre",
        "remote 198.51.100.7",
        "source-address 192.0.2.1",
        "}",
    ]
    assert not [w for w in to_vyos.warnings if "tun0" in w]
    back = run_plan_with_checked_names(
        get_codec("vyos"), get_codec("cisco_iosxe_cli"), to_vyos.rendered, port_rename_map={},
    )
    text = back.rendered
    for line in (
        "interface Tunnel0",
        " tunnel source 192.0.2.1",
        " tunnel destination 198.51.100.7",
        " tunnel mode gre ip",
    ):
        assert line in text.splitlines(), line


class _Gives:
    """A source that gives *tree* for any text."""

    def __init__(self, codec: Any, tree: CanonicalIntent) -> None:
        self._codec = codec
        self._tree = tree

    def __getattr__(self, name: str) -> Any:
        return getattr(self._codec, name)

    def parse(self, text: str) -> CanonicalIntent:
        return self._tree.model_copy(deep=True)


def _render(**tunnel: Any) -> Any:
    tree = CanonicalIntent(
        hostname="r1",
        interfaces=[
            CanonicalInterface(
                name="tun2", interface_type="ianaift:tunnel",
                ipv4_addresses=[CanonicalIPv4Address(ip="10.9.9.9", prefix_length=30)],
                **tunnel,
            ),
        ],
    )
    return run_plan(_Gives(get_codec("cisco_iosxe_cli"), tree), get_codec("vyos"), "x\n")


_WHERE = "Review: interfaces tunnel tun2 -- "


@pytest.mark.parametrize(
    ("tunnel", "said", "written"),
    [
        (
            {"tunnel_source_address": "192.0.2.1", "tunnel_destination": "198.51.100.7"},
            "the tree holds no kind for this tunnel: the source config "
            "states none, or one the tree does not hold; VyOS "
            "takes an encapsulation, and none is written.",
            ["remote 198.51.100.7", "source-address 192.0.2.1"],
        ),
        (
            {"tunnel_type": "eoip", "tunnel_destination": "198.51.100.7"},
            "the source config's tunnel is eoip, which this codec writes no "
            "VyOS tunnel for; VyOS takes an encapsulation, and none is written.",
            ["remote 198.51.100.7"],
        ),
        (
            {"tunnel_type": "gre", "tunnel_source_address": "2001:db8::1",
             "tunnel_destination": "2001:db8::2"},
            "the source config's tunnel is gre over IPv6, and VyOS's form for "
            "that depends on what the tunnel carries, which the source does not "
            "say here; VyOS takes an encapsulation, and none is written.",
            ["remote 2001:db8::2", "source-address 2001:db8::1"],
        ),
        (
            {"tunnel_type": "gre", "tunnel_source_address": "192.0.2.1",
             "tunnel_destination": "vpn.example.test"},
            "the source config's tunnel goes to vpn.example.test, which is not "
            "an address; VyOS takes an address (remote), and none is written.",
            ["encapsulation gre", "source-address 192.0.2.1"],
        ),
        (
            {"tunnel_type": "ipip", "tunnel_source_interface": "Loopback0",
             "tunnel_destination": "198.51.100.7"},
            "the source config sends this tunnel from the address of Loopback0; "
            "VyOS takes the address itself (source-address), and none is written.",
            ["encapsulation ipip", "remote 198.51.100.7"],
        ),
    ],
    ids=["no-kind", "eoip", "gre-over-ipv6", "host-name", "source-interface"],
)
def test_what_vyos_has_no_form_for_is_a_review_line(
    tunnel: dict[str, str], said: str, written: list[str],
) -> None:
    job = _render(**tunnel)
    assert job.status is PARTIAL
    assert [w for w in job.warnings if w.startswith(_WHERE)] == [_WHERE + said]
    block = job.rendered.split("tunnel tun2 {", 1)[1].split("\n    }", 1)[0]
    leaves = [
        line.strip() for line in block.splitlines()
        if line.strip() and not line.strip().startswith(("/*", "address", "description"))
    ]
    assert leaves == written
    assert said.rstrip(".") in block


def test_a_gre_tunnel_with_its_two_ends_has_no_review_line() -> None:
    job = _render(
        tunnel_type="gre", tunnel_source_address="192.0.2.1",
        tunnel_destination="198.51.100.7",
    )
    assert job.status is COMPLETED, (job.error, job.warnings)
    assert "review" not in job.rendered.split("tunnel tun2 {", 1)[1].split("\n    }", 1)[0]


# ---------------------------------------------------------------------------
# The name
# ---------------------------------------------------------------------------


def test_a_vyos_tunnel_name_is_a_tunnel() -> None:
    identity = classify_port_name("tun3")
    assert (identity.kind, identity.index) == ("tunnel", 3)
    assert format_port_identity(identity) == "tun3"
