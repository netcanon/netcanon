"""A switch port under a name the AOS-CX classifier cannot read keeps its VLANs.

The renderer wrote ``no routing`` and the ``vlan access`` / ``vlan trunk``
lines only where a port's name read as an AOS-CX port or LAG, so a port
left under its source name, or given a name of the operator's own, was a
stanza with no VLAN in it -- and the AOS-CX parser reads those lines under
such a name, so the codec lost them on a round trip to itself.  The output
is read here as text and with the parser.  The interfaces that are not
ports (a VLAN interface, a loopback, the management port) stay routed
whatever the tree says of their mode, and so does such a name that holds
an address.
"""

from __future__ import annotations

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
)
from netcanon.migration.codecs.registry import get_codec

_SOURCE = """hostname sw1
vlan 10
vlan 20
interface uplink-x
    no shutdown
    no routing
    vlan access 10
interface core-y
    no shutdown
    no routing
    vlan trunk native 10
    vlan trunk allowed 10,20
"""


def _stanza(text: str, name: str) -> list[str]:
    lines = text.splitlines()
    start = lines.index(f"interface {name}")
    body = []
    for line in lines[start + 1:]:
        if not line.startswith(" "):
            break
        body.append(line.strip())
    return body


def test_a_round_trip_keeps_the_vlans_of_a_name_it_cannot_read() -> None:
    codec = get_codec("aruba_aoscx")
    tree = codec.parse(_SOURCE)
    out = codec.render(tree)
    assert _stanza(out, "uplink-x") == ["no shutdown", "no routing", "vlan access 10"]
    assert _stanza(out, "core-y") == [
        "no shutdown", "no routing", "vlan trunk native 10", "vlan trunk allowed 10,20",
    ]
    again = {i.name: i for i in codec.parse(out).interfaces}
    for name, first in {i.name: i for i in tree.interfaces}.items():
        second = again[name]
        assert (second.switchport_mode, second.access_vlan, second.trunk_native_vlan,
                second.trunk_allowed_vlans) == (first.switchport_mode, first.access_vlan,
                                                first.trunk_native_vlan, first.trunk_allowed_vlans)


def test_what_is_not_a_port_stays_routed() -> None:
    """A tree that says a VLAN interface, a loopback or the management
    port switches (no parser makes one; a hand-built tree can) does not
    turn them into switch ports."""
    names = ["vlan 10", "loopback 0", "mgmt", "vxlan 1"]
    tree = CanonicalIntent(
        hostname="sw1",
        interfaces=[
            CanonicalInterface(name=n, switchport_mode="access", access_vlan=10) for n in names
        ],
    )
    out = get_codec("aruba_aoscx").render(tree)
    for name in names:
        body = _stanza(out, name)
        assert "no routing" not in body and not any(b.startswith("vlan ") for b in body), (name, body)


def test_a_name_it_cannot_read_that_holds_an_address_keeps_it() -> None:
    """A tree that says such a port switches AND holds an address says
    two things of it; two committed inputs have one.  The address is what
    the output carried before the port's VLANs were written, and it stays."""
    tree = CanonicalIntent(
        hostname="sw1",
        interfaces=[
            CanonicalInterface(
                name="uplink-x", switchport_mode="access", access_vlan=1,
                ipv4_addresses=[CanonicalIPv4Address(ip="10.0.0.2", prefix_length=30)],
            ),
        ],
    )
    body = _stanza(get_codec("aruba_aoscx").render(tree), "uplink-x")
    assert "no routing" not in body and not any(b.startswith("vlan ") for b in body), body
    assert "ip address 10.0.0.2/30" in body, body
