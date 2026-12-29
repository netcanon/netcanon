"""
The ports of a routing instance that is no VRF, in the output of a target
that states a port's VRF on the port.

A Junos config lists the ports of an EVPN MAC-VRF or of a virtual switch
under the instance, as it lists those of a VRF, and the tree holds both in
``CanonicalInterface.vrf``.  Such a port is switched.  Up to 0.9.0 the
seven renderers that write a VRF line on a port wrote one for it too: a
port in an access VLAN and in a VRF at once, and on EOS in a VRF the
output did not have, in a job that could say ``completed``.

:func:`ports_in_no_vrf` takes such a port out of the instance and says so,
one line an instance.  The instance itself is written as before, with its
own line (:func:`.._helpers.written_as_a_vrf_said`).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .._said import review_line
from ..limits import ticked
from ._helpers import L3_INSTANCE_TYPES, a_few_named, shown_name


def instances_that_are_no_vrf(tree: Any) -> dict[str, str]:
    """``{name: type}`` of the routing instances of *tree* that are no
    routing table of their own.  A name that a VRF has too is a VRF's, and
    so is an instance whose type the config leaves empty."""
    others: dict[str, str] = {}
    vrfs: set[str] = set()
    for instance in ticked(tree.routing_instances):
        if not instance.instance_type or instance.instance_type in L3_INSTANCE_TYPES:
            vrfs.add(instance.name)
        else:
            others.setdefault(instance.name, instance.instance_type)
    return {name: kind for name, kind in others.items() if name not in vrfs}


def ports_in_no_vrf(tree: Any, said: Iterable[str] = ()) -> tuple[Any, list[str]]:
    """*tree* with each port of an instance that is no VRF in none, and
    *said* with one line more for each such instance that had ports.

    A port with an address, or a client that is given one, keeps the
    instance: in no VRF its address would be in the global table.

    Args:
        tree: The tree to render.  It is not changed.
        said: The comment lines the renderer has for the head of its
            output.

    Returns:
        The tree to render from here on, and the comment lines.
    """
    lines = list(said)
    others = instances_that_are_no_vrf(tree)
    if not others:
        return tree, lines
    routed = {
        iface.name.lower() for iface in ticked(tree.interfaces)
        if iface.ipv4_addresses or iface.ipv6_addresses
        or iface.dhcp_client or iface.dhcp_client_v6
    }
    taken_out: dict[str, dict[str, None]] = {}
    interfaces = []
    for iface in ticked(tree.interfaces):
        if iface.vrf in others and iface.name.lower() not in routed:
            taken_out.setdefault(iface.vrf, {})[iface.name] = None
            iface = iface.model_copy(update={"vrf": ""})
        interfaces.append(iface)
    if not taken_out:
        return tree, lines
    for instance, names in taken_out.items():
        ports = a_few_named([shown_name(name) for name in names])
        are, them = ("is", "it") if len(names) == 1 else ("are", "them")
        lines.append(review_line(
            f"routing instance {instance}",
            f"{ports} {are} in it on the source; it is of type "
            f"{others[instance]}, not a VRF, and a line that puts a port in a "
            f"VRF would be wrong for {them}: none is written",
        ))
    return tree.model_copy(update={"interfaces": interfaces}), lines
