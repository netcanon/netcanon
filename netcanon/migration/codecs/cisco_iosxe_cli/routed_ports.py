"""
Which ports of an IOS-XE output are given ``no switchport``.

A Catalyst's ports are switched until the config says ``no switchport``,
and an address or a sub-interface needs a routed port ("must be run
before an IP address can be applied to a routed port", Cisco, Catalyst
3650 command reference).  A router's ports are routed and have no such
line: "The switchport command is not used on platforms that do not
support Cisco-routed ports" (the same page).  Both run IOS-XE, and the
text of an output does not say which it is for, so the line is written
only where something else says so:

1. **The target device is declared** and is known as a Catalyst by its
   model (:data:`_CATALYST_RE`): every port of it that has an address
   or a sub-interface, or that the source says is routed, and the same
   of a port channel.  A management port never has it, told by its role
   in the device's port list.
2. **The source is IOS-XE too**: each port keeps what the source said of
   it.  A source read over NETCONF says nothing of it, and the tree does
   not tell it from a CLI one: no port has the line, and no comment says
   so (a known limitation, on the vendor page).
3. **Otherwise** no port has it.  One comment line at the top names the
   ports that need it on a Catalyst, and the job has a warning that does
   not hold it (:attr:`RoutedLines.notice`).  So it is for a declared
   device whose model is not known as a Catalyst, whatever the source: a
   profile of an operator's own has a name of the operator's choosing.
   There is no list of routers to be silent for, since a name such a
   list missed would be silent too.

Cisco's pages were read as search excerpts, not as pages.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..._said import review
from ...canonical.intent import CanonicalIntent, CanonicalInterface
from .._helpers import a_few_named
from .._routed_ports import (
    PortsOfUnits,
    on_a_switched_port,
    ports_of_units,
    said_routed,
    with_members,
)

LINE = " no switchport"

#: A model whose ports are switched until told otherwise, by its key in
#: a model family or a target profile.
_CATALYST_RE = re.compile(
    r"(?:WS-)?C(?:2960|3560|3650|3750|3850|4500|4900|6500|6800|9[2-6]\d\d)",
    re.IGNORECASE,
)

#: Of those, the ones Cisco supports static routing on VLAN interfaces
#: only for.  Its configuration guides for the 2960-S and the 2960-X:
#: "Static routing is supported only on switched virtual interfaces
#: (SVIs) and not on physical interfaces", and the 2960-X's routing
#: template is for "0 routed interfaces".  No page read says in so many
#: words that they have no routed port, and the comment line does not
#: say it either.  The 2960-XR has routed ports.
_ROUTES_ON_VLANS_RE = re.compile(r"(?:WS-)?C2960(?:-|S|X(?!R))", re.IGNORECASE)

#: A port or a port channel by its name, whole, where no device is
#: declared.  Not ``AppGigabitEthernet``, which is a trunk to the
#: switch's own applications.
_PORT_RE = re.compile(
    r"(?:(?:Fast|Gigabit|TwoGigabit|FiveGigabit|TenGigabit|FortyGigabit)?Ethernet"
    r"|(?:TwentyFive|Hundred|FourHundred)GigE|Port-channel)\d++(?:/\d++)*+",
    re.IGNORECASE,
)
_GROUP_RE = re.compile(r"Port-channel\d++", re.IGNORECASE)

#: What a Catalyst calls its management port, in lower case (Cisco,
#: Catalyst 9300, "Configuring the Ethernet Management Port"; 2960-X,
#: the same chapter).  A router has ports of these names too.
_MANAGEMENT = frozenset({
    "gigabitethernet0/0", "tengigabitethernet0/1", "fastethernet0",
})

_ROUTES_ON_VLANS = (
    "Cisco supports static routing on this model on VLAN interfaces only: "
    "put this port in a VLAN of its own, and the address on that VLAN's "
    "interface"
)


@dataclass(frozen=True)
class RoutedLines:
    """What :func:`routed_lines` found.

    Attributes:
        interfaces: The interfaces to write, in their order; a port that
            only its sub-interfaces name has a record ahead of them where
            the target is a declared Catalyst.
        ports: The names, in lower case, that have the line.
        on_vlans_only: Whether the declared model is one Cisco supports
            static routing on VLAN interfaces only for, so that each of
            *ports* has a comment line instead.
        units: The ports the sub-interfaces stand on, where the target
            is a declared Catalyst.
        unsaid: The ports that need the line on a Catalyst and do not
            have it, where nothing says whether the target is one.
        declared: Whether a target device is declared, of a model that
            is not known as a Catalyst.
    """

    interfaces: list[CanonicalInterface]
    ports: frozenset[str] = frozenset()
    on_vlans_only: bool = False
    units: PortsOfUnits | None = None
    unsaid: list[str] = field(default_factory=list)
    declared: bool = False

    @property
    def notice(self) -> str:
        """The sentence for the ports in *unsaid*, or ``""``."""
        if not self.unsaid:
            return ""
        if self.declared:
            return (
                f"On a Catalyst switch a port with an address or a "
                f"sub-interface needs the line `no switchport`, and these "
                f"ports of the output do not have it, since the model of the "
                f"declared target device is not known here as a Catalyst: "
                f"{a_few_named(self.unsaid)}. If it is one, write "
                f"`no switchport` on each of these ports ahead of its address."
            )
        return (
            f"On a Catalyst switch a port with an address or a sub-interface "
            f"needs the line `no switchport`, and this output has it on no "
            f"port, since a router does not take it: "
            f"{a_few_named(self.unsaid)}. Declare the target device and "
            f"translate again, or on a Catalyst write `no switchport` on "
            f"each of these ports ahead of its address."
        )

    def lines(self, iface: CanonicalInterface) -> list[str]:
        """The lines of *iface*'s stanza that say it is routed, or that
        it cannot be."""
        if iface.name.lower() not in self.ports:
            return on_a_switched_port(iface, self.units, " ")
        if not self.on_vlans_only:
            return [LINE]
        if iface.lag_member_of:
            # Said on its port channel.
            return []
        return [" ! review: " + review(
            _ROUTES_ON_VLANS, f"interface {iface.name}",
        )]


def _has_an_address(iface: CanonicalInterface) -> bool:
    return bool(
        iface.ipv4_addresses or iface.ipv6_addresses
        or iface.dhcp_client or iface.dhcp_client_v6
    )


def _in_a_mode(interfaces: list[CanonicalInterface]) -> set[str]:
    """The names a record of which has a switchport mode.  A port map can
    put two source ports on one name; the mode stands there."""
    return {
        iface.name.lower() for iface in interfaces
        if iface.switchport_mode is not None
    }


def _management_ports(interfaces: list[CanonicalInterface]) -> frozenset[str]:
    """The names a Catalyst gives its management port, where the names
    of the other ports are a Catalyst's (``GigabitEthernet1/0/1``)."""
    if any(iface.name.count("/") == 2 for iface in interfaces):
        return _MANAGEMENT
    return frozenset()


def routed_lines(
    tree: CanonicalIntent, interfaces: list[CanonicalInterface],
) -> RoutedLines:
    """Which of *interfaces* are written as routed ports, by the three
    cases of the module's docstring.

    Args:
        tree: The tree that is rendered: its declared target device
            (``_ports_of_target``) and its source.
        interfaces: The interfaces of the output.  Not changed.
    """
    device = tree._ports_of_target
    if any(_CATALYST_RE.match(model) for model in device.values()):
        # What is stacked with a Catalyst is one.
        return _on_a_catalyst(device, interfaces)

    management = _management_ports(interfaces)

    def is_a_port(name: str) -> bool:
        return (
            _PORT_RE.fullmatch(name) is not None
            and name.lower() not in management
        )

    in_a_mode = _in_a_mode(interfaces)
    ports: frozenset[str] = frozenset()
    if tree.source_vendor == "cisco_iosxe":
        said = said_routed(
            [iface for iface in interfaces if not iface._routed_by_its_address], is_a_port,
        )
        ports = (said | {
            iface.name.lower() for iface in interfaces
            if iface.lag_member_of and iface.lag_member_of.lower() in said
        }) - in_a_mode
        if not device:
            return RoutedLines(interfaces, ports=ports)

    def may_need_it(name: str) -> bool:
        """A port of the declared device, which leaves its management
        port out by its role, or a port by its name."""
        return _is_on(device, name) if device else is_a_port(name)

    units = ports_of_units(interfaces, may_need_it)
    return RoutedLines(interfaces, ports=ports, declared=bool(device), unsaid=list(
        dict.fromkeys(
            iface.name for iface in units.interfaces
            if may_need_it(iface.name)
            and iface.name.lower() not in ports | in_a_mode
            and not iface.lag_member_of
            and (_has_an_address(iface) or iface.name.lower() in units.routed)
        )
    ))


def _is_on(device: dict[str, str], name: str) -> bool:
    """Whether *name* is a port of the declared *device*, or a port
    channel."""
    return name.lower() in device or _GROUP_RE.fullmatch(name) is not None


def _on_a_catalyst(
    device: dict[str, str], interfaces: list[CanonicalInterface],
) -> RoutedLines:
    """The lines for a declared Catalyst, *device* being the model of
    the switch each port is on, by the port's name in lower case."""

    def is_a_port(name: str) -> bool:
        return _is_on(device, name)

    units = with_members(ports_of_units(interfaces, is_a_port), is_a_port)
    return RoutedLines(
        units.interfaces,
        ports=(units.members | {
            iface.name.lower() for iface in units.interfaces
            if is_a_port(iface.name) and not iface.lag_member_of
            and (_has_an_address(iface) or iface.name.lower() in units.routed)
        }) - _in_a_mode(interfaces),
        on_vlans_only=all(
            _ROUTES_ON_VLANS_RE.match(model) for model in device.values()
            if _CATALYST_RE.match(model)
        ),
        units=units,
    )
