"""The lines of an interface that takes its address from the network, on
AOS-CX.

By HPE's pages, read as search excerpts:

* ``ip dhcp`` stands under ``interface mgmt`` and under a VLAN interface.
  "ip dhcp is supported only on one vlan at a time" (10.13); 10.17 takes
  it on several.
* ``ipv6 dhcp`` stands under a VLAN interface (10.15 and 10.16): "For
  dhcpv6 client to get an ipv6 address, ipv6 linklocal address should be
  configured", "ipv6 dhcp is ignored when static ipv6 address is
  configured", "ipv6 dhcp is supported only on one vlan at a time".
* ``ipv6 address autoconfig`` stands under a VLAN interface and under a
  port: "A maximum of 15 autoconfigured addresses are supported", "This
  feature is not available on the management VRF" (10.10).
* ``ipv6 address link-local`` with no address behind it has the switch
  make the link-local address; with one, that is the address, and HPE's
  page says that it turns the making of one off.  So the client that makes
  its address from advertisements is not written beside any address.

The output is for no one release, so it keeps to the smallest of these
limits: the first VLAN interface that asks and is not shut down has the
client, the first of all where each is, and a review line on each other
says which has it.  A config from AOS-CX itself is
written as it was, since its switch takes what it printed; only a DHCP
client beside a static address has a review line there too.

An interface can have more than one record, where a config opens its
stanza twice.  Its client, its addresses and its LAG are looked for by its
name, and its lines stand in one stanza.

Public surface:
    * :func:`left_out`
    * :func:`client_lines`
"""

from __future__ import annotations

from collections.abc import Collection, Sequence

from ..._said import review
from ...canonical.intent import CanonicalInterface
from ...limits import ticked
from .._helpers import (
    client_beside_an_address,
    has_a_global_ipv6,
    ipv6_client_beside_an_address,
    static_ipv6_by_name,
)
from .port_names import classify_port_name

#: The line of each ``dhcp_client_v6`` AOS-CX has one for.
_IPV6_FORMS = {"slaac": "ipv6 address autoconfig", "dhcp6": "ipv6 dhcp"}
_LINK_LOCAL = "    ipv6 address link-local"

#: How many addresses made from advertisements a switch takes.
_AUTOCONFIGURED = 15
_PAST_THE_LIMIT = (
    "the source takes an IPv6 address for this interface from a router's "
    f"advertisements; AOS-CX 10.10 takes at most {_AUTOCONFIGURED} such "
    f"addresses, and {_AUTOCONFIGURED} are written above, so `ipv6 address "
    "autoconfig` is not written here"
)


def _is_a_vlan(name: str) -> bool:
    return classify_port_name(name).kind == "svi"


def _is_a_port(name: str) -> bool:
    """Whether *name* is a port's, and not a sub-interface's or a LAG's:
    the pages read show ``autoconfig`` under neither."""
    return classify_port_name(name).kind == "physical"


def left_out(iface: CanonicalInterface) -> tuple[str, ...]:
    """The families whose client on *iface* has neither a line nor a
    comment line in the output (:meth:`..base.CodecBase.clients_left_out`)."""
    if classify_port_name(iface.name).kind == "mgmt":
        return ("ipv6",)
    client = iface.dhcp_client_v6
    if _is_a_vlan(iface.name):
        return () if client in _IPV6_FORMS else ("ipv6",)
    if _is_a_port(iface.name) and client == "slaac":
        return ("ipv4",)
    return ("ipv4", "ipv6")


def client_lines(
    interfaces: Sequence[CanonicalInterface], carriers: Collection[str], *, own: bool,
) -> dict[int, list[str]]:
    """The client lines of each interface, by the place in *interfaces* of
    the record whose stanza has them.  The management port is not among
    them.

    Args:
        interfaces: The records in the order the output has them, the IPv6
            client of a name on one of them only
            (:func:`.._helpers.client_on_its_first_record`).
        carriers: The names of the ports that have sub-interfaces.
        own: Whether the config is from AOS-CX, whose limits it then keeps.
    """
    asks_v4, static_v4, members, shut = set(), set(), set(), set()
    for iface in ticked(interfaces):
        name = iface.name.lower()
        if not iface.enabled:
            shut.add(name)
        if iface.dhcp_client and _is_a_vlan(name):
            asks_v4.add(name)
        if iface.ipv4_addresses:
            static_v4.add(name)
        if iface.lag_member_of:
            members.add(name)
    static_v6 = static_ipv6_by_name(interfaces)
    lines: dict[int, list[str]] = {}
    # The VLAN interface that has each of the two DHCP clients.
    asking: dict[str, list[str]] = {"ip dhcp": [], "ipv6 dhcp": []}
    for iface in ticked(interfaces):
        name = iface.name.lower()
        if name in asks_v4 and name not in static_v4:
            asking["ip dhcp"].append(iface.name)
        if (
            iface.dhcp_client_v6 == "dhcp6" and _is_a_vlan(name)
            and not has_a_global_ipv6(static_v6.get(name, []))
            and not _why_the_port_takes_none(iface, name in members, iface.name in carriers)
        ):
            asking["ipv6 dhcp"].append(iface.name)
    holder = {form: _first_in_service(names, shut) for form, names in asking.items()}
    autoconfigured = 0

    for place, iface in enumerate(ticked(interfaces)):
        name = iface.name.lower()
        found: list[str] = []
        if name in asks_v4:
            asks_v4.discard(name)
            if name in static_v4:
                found.append(_said(iface, client_beside_an_address("ip dhcp")))
            elif not own and name != holder["ip dhcp"].lower():
                found.append(_said(iface, _another_has_it("ip dhcp", holder["ip dhcp"])))
            else:
                found.append("    ip dhcp")
        client = iface.dhcp_client_v6
        if client in _IPV6_FORMS and "ipv6" not in left_out(iface):
            form = _IPV6_FORMS[client]
            stated = static_v6.get(name, [])
            beside = bool(stated) if client == "slaac" else has_a_global_ipv6(stated)
            why = _why_the_port_takes_none(iface, name in members, iface.name in carriers)
            if why:
                found.append(_said(iface, (
                    "the source takes an IPv6 address for this port from a router's "
                    f"advertisements; {why}, so `{form}` is not written here"
                )))
            elif beside and not (own and client == "slaac"):
                found.append(_said(iface, ipv6_client_beside_an_address(client, form)))
            elif client == "slaac":
                autoconfigured += 1
                past = autoconfigured > _AUTOCONFIGURED and not own
                found.append(_said(iface, _PAST_THE_LIMIT) if past else f"    {form}")
            elif not own and name != holder[form].lower():
                found.append(_said(iface, _another_has_it(form, holder[form])))
            else:
                # A link-local address the interface states is one.
                found += [f"    {form}"] if stated else [_LINK_LOCAL, f"    {form}"]
        if found:
            lines[place] = found
    return lines


def _why_the_port_takes_none(iface: CanonicalInterface, member: bool, carrier: bool) -> str:
    """Why a port has no address of its own in the output, or an empty
    text, as for a VLAN interface."""
    if iface.switchport_mode in ("access", "trunk"):
        return "the port is written as a switched one"
    if member:
        return "the port is a member of a LAG"
    if carrier:
        return "AOS-CX takes no address on a port that has sub-interfaces"
    return ""


def _first_in_service(names: Sequence[str], shut: Collection[str]) -> str:
    """The first of *names* that is not in *shut*, which holds names in lower
    case, or the first of all where each is: a client on an interface that
    is shut down asks for nothing."""
    up = (name for name in ticked(names) if name.lower() not in shut)
    return next(up, "".join(names[:1]))


def _another_has_it(form: str, holder: str) -> str:
    """The words of the review line of a VLAN interface that is a DHCP
    client on the source, where *holder* is the one in the output."""
    family, takes = (
        ("an address", "AOS-CX 10.13 takes a DHCP client on one VLAN at a time, 10.17 on several")
        if form == "ip dhcp" else
        ("an IPv6 address", "AOS-CX 10.16 takes a DHCPv6 client on one VLAN at a time")
    )
    return (
        f"the source takes {family} for this interface from a DHCP server; {takes}, "
        f"and {holder} has it here, so `{form}` is not written -- add it if the "
        "switch takes another"
    )


def _said(iface: CanonicalInterface, text: str) -> str:
    return "    ! review: " + review(text, f"interface {iface.name}")
