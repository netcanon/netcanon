"""Which gateway of an OPNsense config is its default route.

``<defaultgw>`` marks a gateway as an upstream one.  Where none in force
is marked, OPNsense uses another: "If none of the gateways is explicitly
chosen as upstream, the first non upstream is chosen."  (OPNsense manual,
"Gateways".)  Which one that is, OPNsense's own code says
(``Routing/Gateways.php``: ``newKey``, ``getGateways``, ``getDefaultGW``;
``system.inc``: ``system_routing_configure``), and this module follows it
for IPv4 and for IPv6 apart, as it stands in OPNsense 26.7.11 (whether
older releases do the same is UNVERIFIED):

* A static route in force that states the default replaces the default
  gateway, a marked one too: the output has the route, and no other.
* A gateway that is disabled or marked as down (``<force_down>``) is
  passed over, and so is one an interface learns that has learned none.
  A static route still goes through one that is marked as down.
* A marked gateway comes before one that is not; then the lower
  ``<priority>``, where one that states none has 255; and of two level
  ones the LATER, for all that the manual says "first".
* The gateway an interface learns comes after all of those, so that of
  two level ones it is used.  With a ``<gateway_item>`` it has the
  item's number; with none 254, or 255 on a tunnel.
* A gateway on an interface that is off is not passed over, and is
  refused once it is chosen: there is no default route then, and the
  next gateway is not used.

What is made of the one that is chosen, where none is marked:

* It has an address, and no interface is a DHCP client: it is the
  default route.  Beside a DHCP client a row holds the job, since the
  target learns a default route there that OPNsense does not use.
* A DHCP client learns it: the target learns it too.
* It is learned in another way: a row holds the job.  A tunnel with no
  item for what it learns may have learned nothing, which the config
  does not say, and the row holds there too.

Every marked gateway in force is written as a default route, unless the
one OPNsense would choose is on an interface that is off.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Sequence
from dataclasses import dataclass
from xml.etree import ElementTree as ET

from ...limits import ticked

#: What a gateway is: the default route; one that may be, which the
#: config does not settle; one learned, and the default; one that is not,
#: beside a DHCP client whose gateway is.
IS_THE_DEFAULT = "default"
NOT_CERTAIN = "not certain"
IS_LEARNED = "learned"
BESIDE_A_CLIENT = "beside a client"

#: The element of a zone that holds its address, by IP version.
_ADDRESS_OF = {4: "ipaddr", 6: "ipaddrv6"}

_PRIORITY_RE = re.compile(r"[0-9]{1,3}")

#: The number of a gateway that states none, and of one an interface
#: learns that has no item in the config.
_NONE_STATED = 255
_LEARNED_WITH_NO_ITEM = 254

#: The devices of a tunnel, whose learned gateway has the higher number.
_TUNNELS = ("gre", "gif", "ovpn", "wg", "ipsec")


@dataclass(frozen=True)
class _Candidate:
    """A gateway that is not passed over.  *index* is its place in the
    list, past the end of it for one that has no item; *address* is
    empty for one that is learned."""

    index: int
    zone: str
    address: str
    priority: int
    marked: bool = False


def _version(text: str) -> int | None:
    try:
        return ipaddress.ip_address(text).version
    except ValueError:
        return None


def _text(element: ET.Element, tag: str) -> str:
    return (element.findtext(tag) or "").strip()


def _is_on(zone: ET.Element) -> bool:
    return zone.find("enable") is not None


def _order(one: _Candidate) -> tuple[int, bool, int]:
    """OPNsense uses the lowest, of the marked ones where there are any."""
    return (one.priority, bool(one.address), -one.index)


def _number(item: ET.Element) -> int:
    stated = _text(item, "priority")
    return (int(stated) if _PRIORITY_RE.fullmatch(stated) else 0) or _NONE_STATED


def _with_an_item(
    gateways: Sequence[ET.Element], zones: dict[str, bool], version: int,
) -> list[_Candidate]:
    """The candidates of *version* among *gateways*; *zones* says of each
    zone whether it is on."""
    found = []
    for index, item in ticked(enumerate(gateways)):
        if _text(item, "disabled") == "1" or _text(item, "force_down") == "1":
            continue
        address, zone = _text(item, "gateway"), _text(item, "interface")
        marked = _text(item, "defaultgw") == "1"
        learned = address.lower() in ("", "dynamic")
        # A marked one whose address cannot be read is a default gateway
        # all the same, and has the row of one.
        of = _version(address) or (
            (6 if _text(item, "ipprotocol") == "inet6" else 4) if learned or marked else None
        )
        if of != version or (zone not in zones and not marked) or (learned and not zones.get(zone, True)):
            continue
        found.append(_Candidate(index, zone, "" if learned else address, _number(item), marked))
    return found


def _with_no_item(
    zones: Sequence[ET.Element], version: int, known: set[str], after: int,
) -> list[_Candidate]:
    """What the zones that are on may learn and have no item for: a zone
    whose address is a word, and a tunnel."""
    found = []
    for zone in ticked(zones):
        if not _is_on(zone) or zone.tag in known:
            continue
        address = _text(zone, _ADDRESS_OF[version])
        tunnel = _text(zone, "if").startswith(_TUNNELS)
        if (address and _version(address) is None) or (tunnel and (
            address or not any(_text(zone, tag) for tag in _ADDRESS_OF.values())
        )):
            found.append(_Candidate(
                after, zone.tag, "", _NONE_STATED if tunnel else _LEARNED_WITH_NO_ITEM,
            ))
    return found


def _of_a_family(
    with_an_item: list[_Candidate], with_none: list[_Candidate],
    clients: frozenset[str], on: dict[str, bool],
) -> dict[int, str]:
    marked = [one for one in with_an_item if one.marked]
    if marked:
        if not on.get(min(marked, key=_order).zone, True):
            return {}
        return {
            one.index: IS_THE_DEFAULT if one.address else IS_LEARNED
            for one in marked if on.get(one.zone, True)
        }
    learned = [one for one in with_an_item if not one.address] + with_none
    static = [one for one in with_an_item if one.address]
    if not static:
        if not learned or min(learned, key=_order).zone in clients:
            return {}
        return {one.index: IS_LEARNED for one in with_an_item}
    best = min(static, key=_order)
    first = min([best, *learned], key=_order)
    if first is best:
        if not on[best.zone]:
            return {}
        what = NOT_CERTAIN if any(one.zone in clients for one in learned) else IS_THE_DEFAULT
    elif all(one.zone in clients for one in learned if one.priority == first.priority):
        what = BESIDE_A_CLIENT
    else:
        what = NOT_CERTAIN
    return {one.index: what for one in static if one.address == best.address}


def _states_the_default(network: str, version: int) -> bool:
    try:
        stated = ipaddress.ip_network(network, strict=False)
    except ValueError:
        return False
    return stated.version == version and stated.prefixlen == 0


def default_gateways(
    gateways: Sequence[ET.Element], zones: Sequence[ET.Element],
    clients: tuple[frozenset[str], frozenset[str]], routed: Sequence[str],
) -> dict[int, str]:
    """What each of *gateways* is, by its place in the list; one that is
    not there is not the default.

    Args:
        gateways: Every ``<gateway_item>`` of the config, in order.
        zones: The elements of ``<interfaces>``.
        clients: The zones that are DHCP clients on every target, for
            IPv4 and for IPv6.
        routed: The destination of each static route in force.

    Returns:
        One of :data:`IS_THE_DEFAULT`, :data:`NOT_CERTAIN`,
        :data:`IS_LEARNED` and :data:`BESIDE_A_CLIENT` for a place.
    """
    on = {zone.tag: _is_on(zone) for zone in ticked(zones)}
    said: dict[int, str] = {}
    for version, of_family in zip((4, 6), clients, strict=True):
        if any(_states_the_default(network, version) for network in ticked(routed)):
            continue
        found = _with_an_item(gateways, on, version)
        if found:
            known = {one.zone for one in found if not one.address}
            said.update(_of_a_family(
                found, _with_no_item(zones, version, known, len(gateways)), of_family, on,
            ))
    return said
