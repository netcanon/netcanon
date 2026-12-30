"""A port that states a switchport mode or a VLAN and an address.

A port is switched or routed.  A config merged or typed by hand can state
both on one port, and what a device makes of it is its own rule: one
refuses the second line, one clears the first, one keeps both and acts on
one.  The tree holds both, a renderer writes what it holds, and up to 0.9.0
most targets said nothing, in jobs that said ``completed``.  The pipeline
makes a row for each such port, which holds the job; the row does not say
which of the two holds on the source, since that is not read here.

Not every parser that puts both on a record read them from such a pair:
:data:`STATED_BY_THE_PORT` has the ones that did, and
:data:`LEFT_OUT` the reason for each other one.

Public surface:
    * :func:`note_what_is_no_port`
    * :func:`rows_of_ports_in_both_layers`
    * :data:`STATED_BY_THE_PORT`
    * :data:`LEFT_OUT`
"""

from __future__ import annotations

from collections.abc import Callable, Container, Iterable

from .._tier3_detection import LEFT_OUT_ROWS_SHOWN, row_that_holds_the_job
from ..canonical.intent import CanonicalInterface, CanonicalRoutingInstance
from ..limits import ticked
from ._helpers import L3_INSTANCE_TYPES, shown_name

#: The codecs whose parser puts a switchport mode or a VLAN on a port only
#: where the port's own lines state it.
STATED_BY_THE_PORT = frozenset({
    "arista_eos",
    "aruba_aoscx",
    "cisco_iosxe_cli",
    "cisco_nxos",
    "dell_os10",
    "juniper_junos",
})

#: Every other public codec, and why its ports get no row.
LEFT_OUT = {
    "aruba_aoss": (
        "a VLAN lists its ports, and whether a port with `routing` is still "
        "listed there by the device itself has not been read"
    ),
    "cisco_iosxe": "the parser reads no switchport mode or VLAN of a port",
    "cisco_iosxr": "the platform has no switchport lines; a port that is `l2transport` has a row of its own",
    "fortigate_cli": "a member of a switch has no mode or VLAN in the tree, and a VLAN is an interface",
    "mikrotik_routeros": "a bridge port has no mode or VLAN in the tree; the bridge has a row of its own",
    "opnsense": "a member of a bridge has no mode or VLAN in the tree, and a VLAN is an interface",
    "vyos": "a bridge member has no mode or VLAN in the tree; the bridge has a row of its own",
}

#: The kinds of interface that are no port: a switchport line under one is
#: not acted on, and an address is what it is there for.
_NO_PORT = frozenset({"svi", "loopback", "mgmt", "tunnel", "vtep"})


def _switched_by(iface: CanonicalInterface) -> list[str]:
    """What *iface* states of a switched port, in words."""
    said = (
        ("a switchport mode", iface.switchport_mode),
        ("an access VLAN", iface.access_vlan is not None),
        ("a list of VLANs", iface.trunk_allowed_vlans),
        ("a native VLAN", iface.trunk_native_vlan is not None),
        ("a voice VLAN", iface.voice_vlan is not None),
    )
    return [words for words, stated in said if stated]


def _routed_by(iface: CanonicalInterface, layer_two: Container[str] = ()) -> list[str]:
    """What *iface* states of a routed port, in words.  An instance of
    *layer_two* is no VRF: a switched port is in it."""
    said = (
        ("an IPv4 address", iface.ipv4_addresses or iface.dhcp_client),
        ("an IPv6 address", iface.ipv6_addresses or iface.dhcp_client_v6),
        ("a VRF", iface.vrf and iface.vrf not in layer_two),
    )
    return [words for words, stated in said if stated]


def note_what_is_no_port(
    interfaces: Iterable[CanonicalInterface], kind_of: Callable[[str], str],
) -> None:
    """Note on each of *interfaces*, as they were parsed, that states both,
    whether it is a port, for :func:`rows_of_ports_in_both_layers`.

    Before any map: the name a target or an operator gives an interface
    need not say what it is.  No other name is put to the classifier: it
    needs no reading, and one that cannot be read must not fail a job.

    Args:
        interfaces: The interfaces of the parsed tree, by the source's names.
        kind_of: The kind a name of the source is of
            (:attr:`..canonical.port_names.PortIdentity.kind`).
    """
    for iface in ticked(interfaces):
        if _switched_by(iface) and _routed_by(iface):
            iface._no_port = kind_of(iface.name) in _NO_PORT


def rows_of_ports_in_both_layers(
    interfaces: Iterable[CanonicalInterface],
    instances: Iterable[CanonicalRoutingInstance],
    source: str,
) -> list[str]:
    """One row for each port of *interfaces* that states both; past
    :data:`.._tier3_detection.LEFT_OUT_ROWS_SHOWN` of them one that counts
    the rest.  Each holds the job ``partial``.

    A port that says ``no switchport`` is routed, and has a row of its own
    for the switchport lines it keeps.  A sub-interface that states its tag
    is no switched port.  A layer-2 instance (Junos ``mac-vrf``,
    ``virtual-switch``) is no VRF: its ports are switched.

    Args:
        interfaces: The interfaces of the tree to render, by the target's
            names.
        instances: The routing instances of that tree.
        source: The name of the codec that parsed them.
    """
    if source not in STATED_BY_THE_PORT:
        return []
    layer_two: set[str] = set()
    vrfs: set[str] = set()
    for instance in ticked(instances):
        # A type the config leaves empty says nothing: the row stays.
        routed_one = not instance.instance_type or instance.instance_type in L3_INSTANCE_TYPES
        (vrfs if routed_one else layer_two).add(instance.name)
    layer_two -= vrfs
    both: dict[str, str] = {}
    for iface in ticked(interfaces):
        if iface._no_switchport or iface.dot1q_vlan is not None:
            continue
        if iface._no_port or iface.kind == "mgmt":
            continue
        switched = _switched_by(iface)
        routed = _routed_by(iface, layer_two) if switched else []
        if not routed:
            continue
        both[iface.name] = f"{switched[0]} and {routed[0]}"
    rows = [
        row_that_holds_the_job(
            f"interface {shown_name(name)}: states {said}; a port is switched "
            "or routed, and which of the two holds on the source is not read: "
            "see that the target has that one alone"
        )
        for name, said in list(both.items())[:LEFT_OUT_ROWS_SHOWN]
    ]
    more = len(both) - LEFT_OUT_ROWS_SHOWN
    if more > 0:
        rows.append(row_that_holds_the_job(
            f"interface ...: {more} more ports that state both a switched and a routed port; not listed"
        ))
    return rows
