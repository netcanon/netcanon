"""A VLAN interface whose parent the target has no form for.

RouterOS (``/interface vlan ... interface=``), FortiOS (``set interface``
under a VLAN interface) and OPNsense (a ``<vlan>``'s ``<if>``) state the
interface a VLAN interface rides on, and their parsers keep it as
``CanonicalInterface.vlan_parent``.  A VLAN interface on a PORT is a
sub-interface (``dot1q_vlan``), whose name carries its port onto every
target.  One on a bridge, a hardware switch, a zone or another VLAN
interface is a
VLAN interface like a switch's: no other renderer writes a parent for
it, and where no port of the tree carries its VLAN either, the output
has the VLAN interface on no port at all -- the bridge's ports, which
the source sends the VLAN out of, are in no line of it.

The pipeline says so, one warning for each such parent, and the job is
``partial``: what ``run_plan`` asks of a target that has no form for
the parent (``CodecBase.writes_vlan_parent``).  Where a port of the tree
carries the VLAN, the output's own membership lines say where it goes,
and nothing is said.  Where the port-name translator has no name for
the parent on the target (a bridge onto Junos or IOS XR), it drops the
name from the tree, and the job is already ``partial`` for it with the
parent listed (``unresolved_ports``): there is no parent left to say
here, and the warning is not repeated.  Guarded by
``tests/unit/migration/test_a_vlan_parent_lost_is_said.py``.
"""
from __future__ import annotations

from typing import Any

from .codecs._helpers import a_few_named

_VLAN_INTERFACE = "ianaift:l3ipvlan"


def _vlan_of(iface: Any, target: Any, vlan_named: dict[str, int]) -> int | None:
    """The VLAN of VLAN interface *iface* in the tree *target* is
    handed: the number of its name as the target reads it, or the VLAN
    named after it."""
    ident = target.classify_port_name(iface.name)
    if ident.kind == "svi" and ident.index is not None:
        return int(ident.index)
    return vlan_named.get(iface.name)


def vlan_parents_lost(tree: Any, target: Any) -> list[str]:
    """The job's warnings for the parents of VLAN interfaces that
    *target* leaves out with nothing else to say where the VLAN goes.

    Args:
        tree: The tree the target is handed.
        target: The target codec; nothing is said where its
            ``writes_vlan_parent`` is set.

    Returns:
        One sentence for each parent, naming it and a few of the VLAN
        interfaces on it, and nothing where the target writes a parent.
    """
    if getattr(target, "writes_vlan_parent", False):
        return []
    interfaces = list(getattr(tree, "interfaces", None) or [])
    riders = [
        iface for iface in interfaces
        if iface.vlan_parent
        and iface.vlan_parent != iface.name
        and iface.dot1q_vlan is None
        and iface.interface_type == _VLAN_INTERFACE
    ]
    if not riders:
        return []
    vlans = list(getattr(tree, "vlans", None) or [])
    vlan_named = {vlan.name: vlan.id for vlan in vlans if vlan.name}
    wanted = {
        iface.name: _vlan_of(iface, target, vlan_named) for iface in riders
    }
    ids = {vid for vid in wanted.values() if vid is not None}
    rider_names = set(wanted)
    carried: set[int] = set()
    for vlan in vlans:
        if vlan.id in ids and (
            set(vlan.tagged_ports) - rider_names
            or set(vlan.untagged_ports) - rider_names
        ):
            carried.add(vlan.id)
    for iface in interfaces:
        if iface.name in rider_names:
            continue
        if iface.access_vlan in ids:
            carried.add(iface.access_vlan)
        if iface.trunk_native_vlan in ids:
            carried.add(iface.trunk_native_vlan)
        if iface.trunk_allowed_vlans:
            carried |= ids.intersection(iface.trunk_allowed_vlans)
    on_parent: dict[str, list[str]] = {}
    for iface in riders:
        if wanted[iface.name] not in carried:
            on_parent.setdefault(iface.vlan_parent, []).append(iface.name)
    return [
        f"{len(names)} VLAN interface(s) on {parent} "
        f"({a_few_named(names)}): this target has no form for the "
        "interface a VLAN interface rides on, and no port of the output "
        "carries their VLAN, so they reach no port"
        for parent, names in on_parent.items()
    ]
