"""
The ports an output writes as routed ones though no address of their
own says so, for a target whose ports are switched until the config says
otherwise (EOS, NX-OS, a Catalyst): the ones sub-interfaces stand on,
the ones the source says are routed (:func:`said_routed`) and the
members of a routed port channel (:func:`with_members`).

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
from dataclasses import dataclass, replace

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
        routed: The ports that are in no switchport mode and carry a
            sub-interface or are said to be routed
            (:func:`said_routed`).
        switched: The mode of each port that carries one and is
            written as a switched port.
        members: The members of a routed port channel, for a target
            that wants its line on each of them as well
            (:func:`with_members`).
    """

    interfaces: list[CanonicalInterface]
    routed: frozenset[str]
    switched: dict[str, str]
    members: frozenset[str] = frozenset()


def said_routed(
    interfaces: list[CanonicalInterface], is_a_port: Callable[[str], bool],
    *, by_an_ipv6_client: bool = False,
) -> frozenset[str]:
    """The ports of *interfaces* the source says are routed (``no
    switchport``), in lower case: they are in no VLAN.

    A port map can put two source ports on one name.  Where a record of
    the name has a switchport mode, or is a member of a LAG, the name is
    not among them: the mode stands.

    Args:
        interfaces: The interfaces of the output.
        is_a_port: Whether a name is a port or a port channel of the
            target.
        by_an_ipv6_client: Whether a port that takes an IPv6 address
            from the network is one of them.  An interface with an
            address is routed, and this is for a target that writes no
            such client, whose output has nothing else that says so.
    """
    said = {
        iface.name.lower() for iface in interfaces
        if (iface._no_switchport or (by_an_ipv6_client and iface.dhcp_client_v6))
        and is_a_port(iface.name)
    }
    if not said:
        return frozenset()
    return frozenset(said - {
        iface.name.lower() for iface in interfaces
        if iface.switchport_mode is not None or iface.lag_member_of
    })


def with_members(
    ports: PortsOfUnits, is_a_port: Callable[[str], bool],
) -> PortsOfUnits:
    """*ports* with the members of each port channel that is written as
    a routed one.

    NX-OS wants the members of a port channel to be all switched or all
    routed, and the steps for a routed one have ``no switchport`` on the
    member ahead of ``channel-group`` (Cisco, Nexus 9000 Interfaces
    Configuration Guide, read as a search excerpt).  A Catalyst's steps
    are the same (Catalyst 9300, "Configuring EtherChannels", read the
    same way).  A member whose port channel is not among the interfaces
    is left as it is.
    """
    in_a_mode = {
        iface.name.lower() for iface in ports.interfaces
        if iface.switchport_mode is not None
    }
    routed = {
        iface.name.lower() for iface in ports.interfaces
        if is_a_port(iface.name) and (
            iface.ipv4_addresses or iface.ipv6_addresses
            or iface.dhcp_client or iface.dhcp_client_v6
            or iface.name.lower() in ports.routed
        )
    } - in_a_mode
    return replace(ports, members=frozenset(
        iface.name.lower() for iface in ports.interfaces
        if iface.lag_member_of and iface.lag_member_of.lower() in routed
    ))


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
        routed=frozenset(
            name for name in ports if modes[name] is None
        ) | said_routed(interfaces, is_a_port),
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
