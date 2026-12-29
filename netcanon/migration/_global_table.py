"""The VRF that is a platform's global table: ``default``, on six of them.

In the canonical tree a port or a route of the global table names no
VRF.  EOS, AOS-CX, IOS XR, NX-OS, OS10 and VyOS have a name for that
table, and a config may write it: ``vrf member default`` on an NX-OS
port says where the port is anyway.  Up to 0.9.0 the parsers read the
name as any other, and each target made a VRF of it: ``vrf definition
default`` on IOS-XE, a table of its own, and on Junos an instance and on
VyOS a VRF of a name the device refuses.  The port or the route left the
global table in a job that said ``completed``.

What a name stands for is a fact about the SOURCE, so it is settled at
the boundary every parse crosses (``CodecBase.parse``), for every
parser in one place (:func:`without_the_name_of_the_global_table`).  It
is settled before anything compares the routes of one table
(:mod:`._route_distances`, :mod:`._stated_twice`): a route in
``default`` and one that names no VRF are in the same.

:data:`GLOBAL_TABLE` is the one place that says on which platforms the
name is the platform's, each with what says so.

Guarded by ``tests/unit/migration/test_the_vrf_default_is_the_global_table.py``.
"""

from __future__ import annotations

from typing import Any, NamedTuple

from ._tier3_detection import row_that_holds_the_job
from .limits import ticked


class GlobalTable(NamedTuple):
    """How a platform names its global table.

    Attributes:
        name: The name, as it is written.  Another letter case is another
            name here: NX-OS says its VRF names are case-sensitive, and
            for the others the rule was not read.
        stanza: Where a config states something of that VRF itself, for a
            row to name, or ``""`` where a VRF of that name cannot be made:
            a record or a route of one is then left as it is.
    """

    name: str
    stanza: str


#: The platforms that call their global table by a VRF name, by codec.
#: The ONE place this is written.
#:
#: A codec that is not here is named, with its reason, in
#: ``NO_NAME_FOR_IT`` in the test module above, which fails for a public
#: codec that is in neither.
GLOBAL_TABLE: dict[str, GlobalTable] = {
    # A search excerpt of Arista's manual (the page could not be read):
    # EOS makes the default VRF itself, and ``default`` is its keyword.
    # A committed input has ``ip name-server vrf default``, and the
    # readers of logging and NTP servers take it so.
    "arista_eos": GlobalTable(
        "default", "`vrf instance default`, `vrf default` under `router bgp`, `vxlan vrf default`",
    ),
    # Search excerpts of HPE's IP routing guide (the pages could not be
    # read): the default VRF is named ``default``, and is meant where no
    # VRF is named.  Committed inputs have ``ssh server vrf default``,
    # ``https-server vrf default``, ``snmp-server vrf default`` and a
    # control-plane access list of it; the route parser takes it so.
    "aruba_aoscx": GlobalTable("default", "`vrf default`, also under `router bgp` or a `vni`"),
    # Cisco, ASR 9000 static routing commands (read): "You cannot create
    # a VRF named default, but you can reference the default VRF."  A
    # static route entered with no VRF belongs to the default VRF.
    "cisco_iosxr": GlobalTable("default", "`vrf default`"),
    # Cisco, Nexus 9000 9.x, "Configuring Layer 3 Virtualization" (read):
    # "All Layer 3 interfaces exist in the default VRF until they are
    # assigned to another VRF."
    "cisco_nxos": GlobalTable("default", "`vrf context default`"),
    # A search excerpt of Dell's user guide 10.5.2 (the page could not be
    # read): "OS10 initially assigns all physical interfaces and all
    # logical interfaces to the default VRF instance".  Committed inputs
    # print ``ip vrf default`` with nothing under it.
    "dell_os10": GlobalTable("default", "`ip vrf default`"),
    # vyos-1x: ``verify_vrf`` passes ``default`` over where an interface
    # names it, and ``default`` is in the ``reserved_names`` of
    # ``conf_mode/vrf.py`` (read): ``vrf name default`` fails to commit.
    "vyos": GlobalTable("default", ""),
}


def _row(name: str, stanza: str, lost: list[str], described: bool) -> str:
    """The row for what a config states of the VRF *name* itself."""
    kinds = [*lost, "description"] if described else lost
    row = (
        f"vrf {name}: the {', '.join(kinds)} of the default VRF ({stanza}): that VRF is "
        "the global table, for which the tree has none; not translated"
    )
    return row_that_holds_the_job(row) if lost else row


def without_the_name_of_the_global_table(tree: Any, codec_name: str) -> None:
    """Put what *tree* has in the VRF that is the source's global table
    in no VRF, which is how the tree says it.

    A port, a static route and an EVPN prefix route lose the name; a port
    keeps a note that a line stated it (``_named_global``), since AOS-CX
    and NX-OS have their management port elsewhere with no line.  The
    record of the VRF goes; where it states a route distinguisher, a route
    target or a VNI, a row says so and holds the job, and one of a
    description alone holds none.  The EVPN instance of a VLAN is no VRF
    (``mac-vrf``), and is called after its VLAN, which may be ``default``:
    it is left.

    Args:
        tree: The tree a parser made.  It is changed in place.
        codec_name: The codec whose parser made it.
    """
    table = GLOBAL_TABLE.get(codec_name)
    if table is None:
        return
    for iface in ticked(getattr(tree, "interfaces", None) or ()):
        if iface.vrf == table.name:
            iface.vrf = ""
            iface._named_global = True
    if not table.stanza:
        return
    for records in (getattr(tree, "static_routes", None), getattr(tree, "evpn_type5_routes", None)):
        for route in ticked(records or ()):
            if route.vrf == table.name:
                route.vrf = ""
    instances = getattr(tree, "routing_instances", None) or []
    of_the_table = [
        record for record in ticked(instances)
        if record.name == table.name and record.instance_type != "mac-vrf"
    ]
    if not of_the_table:
        return
    ids = {id(record) for record in of_the_table}
    tree.routing_instances = [record for record in ticked(instances) if id(record) not in ids]
    lost = [kind for kind, stated in (
        ("route distinguisher", any(r.route_distinguisher for r in of_the_table)),
        ("route targets", any(r.rt_imports or r.rt_exports for r in of_the_table)),
        ("VNI", any(r.l3_vni for r in of_the_table)),
    ) if stated]
    described = any(record.description for record in of_the_table)
    if lost or described:
        tree.dropped_tier3_sections.append(_row(table.name, table.stanza, lost, described))
