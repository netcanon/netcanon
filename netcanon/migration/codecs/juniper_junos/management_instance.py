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

``me0`` and ``vme`` are management ports too, and no page that was read
says whether the statement moves them (UNVERIFIED).  They are left in the
table their own lines give them, and a row says so and holds the job
(:func:`rows_of_ports_it_may_move`), except between two Junos configs,
where the statement is written back.

Up to 0.9.0 the statement was a row of what is not read, and the port was
in the global table of every output, its routes in a VRF ``mgmt_junos``
no interface was in.
"""
from __future__ import annotations

from collections.abc import Iterable

from ..._roles import same_platform
from ..._tier3_detection import row_that_holds_the_job
from ...canonical.intent import CanonicalIntent, CanonicalInterface
from .._helpers import a_few_named, ticked
from .._management_vrf import give_the_port_its_vrf, states_an_address
from .port_names import is_in_the_management_instance, may_be_in_the_management_instance

__all__ = [
    "MANAGEMENT_INSTANCE",
    "STATEMENT",
    "is_put_there_by_the_statement",
    "may_be_put_there",
    "put_the_port_there",
    "rows_of_ports_it_may_move",
]

#: The instance's name, which Junos keeps for it.
MANAGEMENT_INSTANCE = "mgmt_junos"

#: The statement, its words.
STATEMENT = ("system", "management-instance")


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
        unknown = _note_the_ports_it_may_move(intent)
        if unknown or any(port.vrf == MANAGEMENT_INSTANCE for port in ports):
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


def _note_the_ports_it_may_move(intent: CanonicalIntent) -> bool:
    """Note ``me0`` and ``vme`` of *intent*, where the config gives one an
    address, or routes to ``mgmt_junos``, and names it in no instance.

    Returns:
        Whether there is one.
    """
    routed = any(r.vrf == MANAGEMENT_INSTANCE for r in ticked(intent.static_routes))
    found = False
    for port in ticked(intent.interfaces):
        if may_be_in_the_management_instance(port.name) and not port.vrf and (
            routed or states_an_address(port)
        ):
            port._maybe_in_management_instance = port.name
            found = True
    return found


def may_be_put_there(iface: CanonicalInterface) -> bool:
    """Whether the statement stands in the config *iface* is from, and it
    is not known whether it moves *iface*."""
    return bool(iface._maybe_in_management_instance)


def rows_of_ports_it_may_move(
    interfaces: Iterable[CanonicalInterface], source_vendor: str, target: str,
) -> list[str]:
    """The row for ``me0`` and ``vme`` of a Junos config with the
    statement, on a target that is not Junos: at most one, and it holds
    the job.  Junos has the statement back.

    Args:
        interfaces: The interfaces of the tree to render, every map applied:
            a port an entry leaves out has no table to look at.
        source_vendor: The tree's ``source_vendor``.
        target: The name of the target's codec.
    """
    names = [i._maybe_in_management_instance for i in ticked(interfaces) if may_be_put_there(i)]
    if not names or same_platform(source_vendor, target):
        return []
    return [row_that_holds_the_job(
        f"system management-instance: whether it puts {a_few_named(names)} in {MANAGEMENT_INSTANCE} "
        "is not known here, and the output follows the port's own lines, which name no instance; "
        "check on the device which table the port and its default route are in"
    )]


def is_put_there_by_the_statement(iface: CanonicalInterface) -> bool:
    """Whether *iface*, of a Junos config, is in ``mgmt_junos`` by the
    statement (:func:`put_the_port_there` alone marks one so)."""
    return iface._vrf_unstated
