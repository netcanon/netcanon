"""The logical systems and the tenant systems of a Junos config, and
the interfaces the config gives one.

``[edit logical-systems <name>]`` and ``[edit tenants <name>]`` are
routers of their own on one device: an interface one of them has is in
none of the tables of the device's own configuration.  This parser
reads neither, and a target is written one table for them all.  Two
forms put an address there:

* The interface is configured under the system: ``logical-systems
  <name> interfaces ge-0/0/1 unit 5 ...``.  It is in no record of the
  tree, and a row names the system.
* The interface is configured at the top, and a routing instance of the
  system names it: ``tenants <name> routing-instances <instance>
  interface ge-0/0/1.5``.  Its record is at the top like any other, so
  up to 0.8.2 its addresses were written into the global table of every
  target, in jobs that could say ``completed``.  Now the record stays
  and what it routes is left out, as the RouterOS and FortiOS parsers do
  with an interface in a VRF they do not read.

NOT CONFIRMED.  Juniper's page on tenant systems ("Tenant Systems
Overview") says in words that the primary administrator creates the
interfaces and that the tenant's routing instance names them, which is
the second form; no command line was seen there.  The page on logical
systems ("[edit logical-systems] Hierarchy Level") could not be opened:
a search result's summary of it gives one an ``interfaces`` level of its
own.  No config this project holds has either.  Both forms are read for
both kinds of system: where a device takes one of them, the reading is
right, and where it does not, no config has it.

Every row here holds the job ``partial``
(:func:`~netcanon.migration._tier3_detection.row_that_holds_the_job`).
Any other statement of a system is a row of its level
(``set logical-systems <name> protocols``), as the statements of a
routing instance are.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Collection, Sequence
from typing import Any

from ..._tier3_detection import row_that_holds_the_job
from ...canonical.intent import CanonicalIntent
from ...limits import ticked
from .._helpers import a_few_named
from .dhcp_pools import shown_name
from .server_groups import LEFT_OUT, ServerGroups

#: The levels that hold systems by name, and what a row calls one.
SYSTEMS = {"logical-systems": "logical system", "tenants": "tenant"}

_NOT_READ = "no logical system and no tenant of a Junos config is read"


class SystemsOfTheirOwn:
    """What the statements in force say of the logical systems and the
    tenants, and what is left out for it.

    A statement that is deactivated or deleted, or of a group no
    ``apply-groups`` names, does not come here: such an interface keeps
    its addresses."""

    def __init__(self) -> None:
        #: The systems with interfaces configured under them.
        self._with_interfaces: dict[str, None] = {}
        #: Each interface a routing instance of a system names, to it.
        self._named: dict[str, str] = {}
        #: The networks the interfaces left out are in, and what the
        #: rows name.
        self._networks: set[str] = set()
        self._labels: list[str] = []
        self._in_both: list[str] = []
        self._groups: list[str] = []

    def read(self, tokens: Sequence[str]) -> None:
        """One statement of a system: *tokens*, from the top."""
        if len(tokens) < 3:
            return
        system = f"{SYSTEMS[tokens[0]]} {shown_name(tokens[1])}"
        if tokens[2] == "interfaces":
            self._with_interfaces.setdefault(system)
        elif tokens[2] == "routing-instances" and len(tokens) >= 6 and tokens[4] == "interface":
            # A system that configures an interface itself and names it
            # (``lo0.0``) takes the top's of that name as well, if there
            # is one: the reading that carries less, and a row names it.
            self._named.setdefault(tokens[5], system)

    def leave_out(
        self, intent: CanonicalIntent, irb_state: dict[int, dict[str, Any]],
        server_groups: ServerGroups,
    ) -> None:
        """Leave out what each interface :attr:`_named` routes, and the
        static routes out of it; its record stays.

        An interface a routing instance of the top names as well is that
        instance's, as it was read before.

        Args:
            intent: The tree, each interface in its routing instance and
                no routed unit folded onto its VLAN yet.
            irb_state: By unit, what the lines of ``irb`` state; the
                addresses of a unit are there a second time.
            server_groups: The DHCP server groups; an interface left out
                is marked in them, for :meth:`serves`.
        """
        if not self._named:
            return
        #: The records left without what they route, by each name a
        #: statement may give one.
        out: set[str] = set()
        records = {iface.name: iface for iface in ticked(intent.interfaces)}
        for name, system in ticked(self._named.items()):
            # Unit 0 is the device's own record, unless it carries a tag.
            held = name if name in records or not name.endswith(".0") else name[:-2]
            iface = records.get(held)
            if iface is None:
                continue
            label = f"{shown_name(name)} ({system})"
            if iface.vrf:
                self._in_both.append(label)
                continue
            self._labels.append(label)
            out.update((name, held))
            self._networks.update(
                _network(address.ip, address.prefix_length) for address in ticked(iface.ipv4_addresses)
            )
            iface.ipv4_addresses = []
            iface.ipv6_addresses = []
            iface.dhcp_client = False
            iface.dhcp_client_v6 = ""
            iface.vrrp_groups = []
            unit = held.partition(".")[2] or "0"
            entry = irb_state.get(int(unit)) if held.startswith("irb") and unit.isdecimal() else None
            if entry is not None:
                self._networks.update(_network(*pair) for pair in ticked(entry.get("ipv4", ())))
                for key in ("ipv6", "ipv4_primary", "own_mac"):
                    entry.pop(key, None)
                entry["ipv4"] = []
        if not self._labels:
            return
        intent.static_routes = [
            route for route in ticked(intent.static_routes)
            if route.gateway not in out and route.interface not in out
        ]
        server_groups.rename(lambda unit: LEFT_OUT if unit in out else unit)
        # A group's body is written back word for word onto a Junos
        # target, the addresses in it.  One that can state what is left
        # out is not kept.
        devices = {name.partition(".")[0] for name in out}
        for group, body in ticked(list(intent.group_content.items())):
            if any(_can_state(line, out, devices) for line in ticked(body)):
                del intent.group_content[group]
                self._groups.append(shown_name(group))
        intent.apply_groups = [
            group for group in ticked(intent.apply_groups) if group in intent.group_content
        ]

    def serves(self, interface: str, network: str) -> bool:
        """Whether a DHCP pool is one of an interface left out: it is on
        that interface (:func:`.server_groups.link`), or on none and of
        a network the interface was in (Junos picks a pool by the
        network a request comes from)."""
        return interface == LEFT_OUT if interface else network in self._networks

    @property
    def networks(self) -> Collection[str]:
        """The networks of the addresses left out."""
        return self._networks

    def rows(self) -> list[str]:
        """The rows of ``dropped_tier3_sections``, one a kind, each
        naming a few and counting the rest."""
        rows: list[str] = []
        if self._with_interfaces:
            rows.append(
                f"{a_few_named(list(self._with_interfaces))}: interfaces configured "
                f"under it, and {_NOT_READ}; the interfaces and their addresses "
                "are not translated"
            )
        if self._labels:
            rows.append(
                f"interfaces {a_few_named(self._labels)}: named by a routing "
                f"instance of a logical system or a tenant, and {_NOT_READ}; its "
                "addresses, DHCP client, DHCP pools and VRRP groups, and the "
                "routes out of it, are not translated"
            )
        if self._in_both:
            rows.append(
                f"interfaces {a_few_named(self._in_both)}: named by a routing "
                "instance of a logical system or a tenant and by one of the "
                "device's own, and read as in the device's own; check which "
                "it is in"
            )
        rows = [row_that_holds_the_job(row) for row in rows]
        if self._groups:
            rows.append(
                f"groups {a_few_named(self._groups)}: can state an address of an "
                "interface left out, so not written back onto a Junos target; "
                "any other statement of it that is not translated is lost there too"
            )
        return rows


def _can_state(line: Sequence[str], out: set[str], devices: set[str]) -> bool:
    """Whether a statement of a group can be of an interface left out:
    it names one (*out*) or its device (*devices*), a wildcard or a range
    that can be one, or an address pool."""
    if not line:
        return False
    if line[0].startswith("<") or line[0] == "access":
        return True
    if line[0] == "interfaces" and len(line) > 1 and (
        line[1].startswith("<") or line[1] == "interface-range" or line[1] in devices
    ):
        return True
    return any(token in out for token in line)


def _network(address: str, prefix_length: int) -> str:
    """The network *address* is in, as text; empty where it is none."""
    try:
        return str(ipaddress.ip_network(f"{address}/{prefix_length}", strict=False))
    except ValueError:
        return ""
