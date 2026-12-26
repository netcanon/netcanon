"""
The ports that sub-interfaces stand on, for a target whose ports are
switched until the config says otherwise (EOS, NX-OS).

A sub-interface works only on a routed port there: "the parent
interface must be configured as a routed port" (Arista, EOS User
Manual, "Ethernet Ports"), and "configure the parent interface as a
routed interface" (Cisco, Nexus 9000 Interfaces Configuration Guide);
both read as search excerpts, not on the page.  Most ports that carry
sub-interfaces have no address of their own, so a renderer that asks
the port's own record alone writes them as switched ports, and the
sub-interfaces with their addresses do nothing.  Up to 0.8.2 both
renderers did.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .._said import review
from ..canonical.intent import CanonicalInterface
from ..canonical.port_names import split_unit


@dataclass(frozen=True)
class PortsOfUnits:
    """What :func:`ports_of_units` found.  Names are in lower case.

    Attributes:
        interfaces: The interfaces to write, in their order: the ones
            asked about, and ahead of a port's first sub-interface a
            record of the port where it had none.
        routed: The ports that carry a sub-interface and are in no
            switchport mode.
        switched: The mode of each port that carries one and is
            written as a switched port.
    """

    interfaces: list[CanonicalInterface]
    routed: frozenset[str]
    switched: dict[str, str]


def ports_of_units(
    interfaces: list[CanonicalInterface],
    is_a_port: Callable[[str], bool],
    *,
    is_written: Callable[[CanonicalInterface], bool] = lambda _iface: True,
    says_routed: Callable[[CanonicalInterface], bool] = lambda _iface: False,
) -> PortsOfUnits:
    """The ports that the sub-interfaces of *interfaces* stand on.

    Args:
        interfaces: The interfaces of the output.  Not changed.
        is_a_port: Whether a name is a port or a port channel of the
            target.  A tunnel's unit, or a unit of a name the target
            does not have, stands on nothing that takes the line.
        is_written: Whether the output has a stanza for a
            sub-interface; one it leaves out makes no port.
        says_routed: Whether the renderer writes an interface that is
            in a switchport mode as a routed port all the same.
    """
    modes: dict[str, str | None] = {}
    routed_already: set[str] = set()
    for iface in interfaces:
        name = iface.name.lower()
        modes[name] = modes.get(name) or iface.switchport_mode
        if says_routed(iface):
            routed_already.add(name)
    listed: list[CanonicalInterface] = []
    ports: set[str] = set()
    for iface in interfaces:
        found = split_unit(iface.name)
        if found and is_a_port(found[0]) and is_written(iface):
            name = found[0].lower()
            ports.add(name)
            if name not in modes:
                modes[name] = None
                listed.append(CanonicalInterface(name=found[0]))
        listed.append(iface)
    return PortsOfUnits(
        interfaces=listed,
        routed=frozenset(name for name in ports if modes[name] is None),
        switched={
            name: mode for name in ports
            if (mode := modes[name]) and name not in routed_already
        },
    )


def on_a_switched_port(
    iface: CanonicalInterface, ports: PortsOfUnits | None, indent: str,
) -> list[str]:
    """The review line, if any, for a sub-interface whose port is
    written as a switched one.

    The source can state both of one port (a Junos port with a trunk on
    unit 0 and an address on unit 100).  The port keeps its mode, and
    the line holds the job.
    """
    found = split_unit(iface.name)
    mode = ports.switched.get(found[0].lower()) if ports and found else None
    if found is None or mode is None:
        return []
    return [f"{indent}! review: " + review(
        f"a sub-interface needs a routed port under it, and {found[0]} is "
        f"written as a switched port (mode {mode}): give the VLAN an "
        f"interface of its own, or take the switchport lines off the port",
        f"interface {iface.name}",
    )]
