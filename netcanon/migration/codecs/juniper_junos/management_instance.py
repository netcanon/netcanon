"""The routing instance Junos has for its management port, ``mgmt_junos``.

``set system management-instance`` confines the management port to it
(Juniper, management-instance statement; read as a search excerpt).  No
line names the port in the instance: "supports only the em0 and fxp0
interfaces", and the port is refused as an interface of a routing instance
an operator writes (:func:`.port_names.is_in_the_management_instance`).
That the port, with its addresses, is in ``mgmt_junos`` wherever the
statement is in force is INFERRED from those: Juniper's pages as they were
read say where the port is confined to, not what becomes of its addresses.
The static routes of the port are stated in the instance by the operator.

Up to 0.9.0 the statement was a row of what is not read, and the port was
in the global table of every output, its routes in a VRF ``mgmt_junos``
no interface was in.
"""
from __future__ import annotations

from ...canonical.intent import CanonicalIntent, CanonicalInterface
from .._helpers import a_few_named, ticked
from .._management_vrf import give_the_port_its_vrf, states_an_address
from .port_names import is_in_the_management_instance

__all__ = ["MANAGEMENT_INSTANCE", "is_put_there_by_the_statement", "put_the_port_there"]

#: The instance's name, which Junos keeps for it.
MANAGEMENT_INSTANCE = "mgmt_junos"


def put_the_port_there(intent: CanonicalIntent, stated: bool) -> list[str]:
    """Put the management port of *intent* in ``mgmt_junos`` where the
    config has the statement (*stated*).

    Without it the port stays in the table it is in, as on the device,
    and so do the routes: where the instance has some, the port and they
    are in two tables, which a row says.

    Args:
        intent: The tree of the config, with its interfaces, routes and
            routing instances.  Changed.
        stated: Whether ``set system management-instance`` is in force.

    Returns:
        The rows of ``dropped_tier3_sections`` for it: at most one.
    """
    ports = [i for i in ticked(intent.interfaces) if is_in_the_management_instance(i.name)]
    if stated:
        for port in ports:
            give_the_port_its_vrf(intent, port, MANAGEMENT_INSTANCE)
            # An ``interface`` line for it says no more than the statement.
            port._vrf_unstated = port.vrf == MANAGEMENT_INSTANCE
        if any(port.vrf == MANAGEMENT_INSTANCE for port in ports):
            return []
        return [
            f"system management-instance: puts no port in {MANAGEMENT_INSTANCE} here (no em0 or "
            "fxp0 with an address or a route, or another instance names it); not translated"
        ]
    routes = sum(r.vrf == MANAGEMENT_INSTANCE for r in ticked(intent.static_routes))
    outside = [
        port.name for port in ports
        if port.vrf != MANAGEMENT_INSTANCE and states_an_address(port)
    ]
    if not (routes and outside):
        return []
    return [
        f"routing-instances {MANAGEMENT_INSTANCE}: {routes} static route(s) in it, and no "
        f"`system management-instance` that puts {a_few_named(outside)} there; the port "
        f"and the routes are in two tables, as the config has them"
    ]


def is_put_there_by_the_statement(iface: CanonicalInterface) -> bool:
    """Whether *iface*, of a Junos config, is in ``mgmt_junos`` by the
    statement (:func:`put_the_port_there` alone marks one so)."""
    return iface._vrf_unstated
