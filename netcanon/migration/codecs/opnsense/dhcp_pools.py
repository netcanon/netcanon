"""OPNsense ``<dhcpd>`` zones for a tree's DHCP pools.

OPNsense's ISC DHCP server (the ``isc-dhcp`` plugin,
``src/etc/inc/plugins.inc.d/dhcpd.inc``) serves a zone that is
enabled and whose interface has an IPv4 address (it skips any other),
and writes a ``range`` line into ``dhcpd.conf`` for the pool of each
zone it serves, with no condition on the zone stating one; the one
file serves every interface.  The GUI will not save a zone without a
range ("A valid range must be specified.", ``services_dhcp.php``).  A
zone takes one range.

So a pool of the tree that states no range, or one end of one, is
written with what it hands out (:mod:`.._dhcp_pools`): its network's
hosts less the addresses this output gives its own interfaces, and of
the runs that leaves, the largest (the lower of two as large), since a
zone takes one.  A pool OPNsense can be given no range for -- no
network to take it from, an end outside its network, nothing left once
the output's own addresses are taken out -- is not written as a zone
that OPNsense would serve, since such a zone with no range is a
``range`` line with no addresses in a file every interface's server
reads; a comment says so in its place.  On a zone OPNsense does not
serve (its interface has no IPv4 address in the output, as an OPNsense
zone on a DHCP client has none) it is written as it stands.  Each is a
``review:`` comment of the output and a warning of the job
(``OPNsenseCodec.render_warnings``), read from the same function.

A pool's lease over a day is written as the zone's ``<maxleasetime>``
as well as its ``<defaultleasetime>`` (:data:`OPNSENSE_LONGEST_LEASE`),
with a ``review:`` comment that says what to do when the zone is next
saved on OPNsense's DHCP page; the output hands out the lease, so the
comment asks for no change and is no warning.

A lease that does not end (the tree's :data:`.._dhcp_pools.INFINITE_LEASE`)
is written as that number of seconds, the closest form there is, with
a ``review:`` comment and a warning of the job: ISC dhcpd has no lease
that does not end (:data:`ISC_LEASE_END`).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from xml.etree import ElementTree as ET

from ..._comments import comment_text
from ...canonical.intent import CanonicalDHCPPool, CanonicalInterface
from ...limits import ticked
from .._dhcp_pools import (
    INFINITE_LEASE,
    Handed,
    OwnAddresses,
    as_int,
    as_text,
    what_it_hands_out,
)
from .._xml_text import counted

#: What OPNsense does with a zone written with no range.
_NO_RANGE = "and OPNsense takes no DHCP zone without its range"

#: The lease OPNsense's ``dhcpd.conf`` gives a zone that states none of
#: its own, and the longest it gives any: ``dhcpd_dhcp4_configure``
#: (``dhcpd.inc``) writes ``default-lease-time 7200;`` and
#: ``max-lease-time 86400;`` at the top of the file, and a zone's own
#: ``default-lease-time`` / ``max-lease-time`` only from a
#: ``<defaultleasetime>`` / ``<maxleasetime>`` that is not empty (PHP's
#: ``empty``, which a ``0`` is as well).  ISC dhcpd gives no lease
#: longer than the ``max-lease-time`` in force (its ``dhcpd.conf``
#: manual), so a zone's lease over a day is cut to a day unless the
#: zone states a maximum of its own.
OPNSENSE_DEFAULT_LEASE = 7200
OPNSENSE_LONGEST_LEASE = 86400

#: What OPNsense's DHCP page says of a zone's maximum that is not
#: higher than its default lease (``services_dhcp.php``).
_NOT_HIGHER = (
    "OPNsense's DHCP page will not save a maximum lease time that is not "
    "higher than the default lease time, so raise it there before the page "
    "is next saved"
)


#: The day ISC dhcpd, OPNsense's DHCP server, ends a lease of
#: 4294967295 seconds.  ``ack_lease()`` (``server/dhcp.c``, ISC DHCP
#: 4.4) records a lease of ``INFINITE_TIME`` (0xffffffff) as ending at
#: ``MAX_TIME`` (0x7fffffff, ``includes/dhcpd.h``), and tells the client
#: ``offered_expiry - cur_time`` in option 51: the seconds until then,
#: never the 0xffffffff RFC 2131 reserves for a lease that does not end.
ISC_LEASE_END = "2038-01-19"

#: What a zone's comment and the job's warning say of such a lease.
_NO_LEASE_WITHOUT_END = (
    "ISC dhcpd, OPNsense's DHCP server, has no lease that does not end, and "
    f"hands out the 4294967295 seconds written as a lease that ends on "
    f"{ISC_LEASE_END}, telling the client the seconds until then"
)


def _comment(text: str) -> ET.Element:
    """An XML comment of *text*, a space either side."""
    return ET.Comment(f" {comment_text(text, 'xml')} ")


def _range_of(
    pool: CanonicalDHCPPool, handed: Handed | str | None, label: str,
    zone_el: ET.Element, warnings: list[str],
) -> None:
    """The zone's ``<range>``: what a pool that states no whole range
    hands out, with a review comment above it, and otherwise the ends
    the pool states (none, on a zone OPNsense does not serve, for a
    pool that can be given no range)."""
    if not isinstance(handed, Handed):
        low, high = pool.start_ip, pool.end_ip
        if not (low or high):
            return
    else:
        first, last = handed.largest()
        low, high = as_text(first), as_text(last)
        said = (
            f"review: the source states {handed.stated} for this pool, which "
            f"hands out its network's addresses; written as {low}-{high}, "
            f"of {handed.span} less this output's own addresses"
        )
        if len(handed.free) > 1:
            said += (
                "; a zone takes one range, so the other runs of it are not "
                "handed out"
            )
        zone_el.append(_comment(said))
        warnings.append(
            f"OPNsense DHCP pool {label}: the source states no whole range for "
            f"it, {_NO_RANGE}; it is written as {low}-{high}, of {handed.span} "
            "less this output's own addresses; a review line in the output "
            "says so.",
        )
    range_el = ET.SubElement(zone_el, "range")
    if low:
        ET.SubElement(range_el, "from").text = low
    if high:
        ET.SubElement(range_el, "to").text = high


def render_pools(
    root: ET.Element,
    pools: Sequence[CanonicalDHCPPool],
    interfaces: Sequence[CanonicalInterface],
    zone_tag_for: Callable[[str], str],
) -> list[str]:
    """Write the ``<dhcpd>`` element of *pools* under *root*.

    Args:
        root: The document's root element.
        pools: The tree's DHCP pools.
        interfaces: The tree's interfaces, whose addresses a pool that
            states no whole range is not given; a zone whose interface
            has no IPv4 address among them is one OPNsense does not
            serve.
        zone_tag_for: The key the zone of an interface name is
            written under (``render._key_of_name``); a pool that names
            no interface is under ``lan``.

    Returns:
        One warning for each review comment written.
    """
    warnings: list[str] = []
    if not pools:
        return warnings
    own = OwnAddresses(interfaces)
    served = {
        zone_tag_for(iface.name) for iface in ticked(interfaces)
        if any(as_int(address.ip) is not None for address in iface.ipv4_addresses)
    }
    dhcpd_el = ET.SubElement(root, "dhcpd")
    for pool in counted(pools, dhcpd_el, 2):
        label = pool.interface or pool.network or "with no interface and no network"
        handed = what_it_hands_out(pool, own)
        zone_tag = zone_tag_for(pool.interface) if pool.interface else "lan"
        if isinstance(handed, str) and zone_tag in served:
            dhcpd_el.append(_comment(
                f"review: a DHCP pool of the source ({label}) is not written: "
                f"{handed}, {_NO_RANGE}",
            ))
            warnings.append(
                f"OPNsense DHCP pool {label}: it is not written: {handed}, "
                f"{_NO_RANGE}; a review line in the output says so.",
            )
            continue
        zone_el = ET.SubElement(dhcpd_el, zone_tag)
        ET.SubElement(zone_el, "enable")
        _range_of(pool, handed, label, zone_el, warnings)
        if pool.gateway:
            ET.SubElement(zone_el, "gateway").text = pool.gateway
        if pool.dns_servers:
            ET.SubElement(zone_el, "dnsserver").text = ",".join(pool.dns_servers)
        if pool.domain_name:
            ET.SubElement(zone_el, "domain").text = pool.domain_name
        if pool.lease_time == INFINITE_LEASE:
            # The closest form there is: said, since it is not the
            # lease the source hands out.
            zone_el.append(_comment(
                f"review: the lease of this pool does not end; "
                f"{_NO_LEASE_WITHOUT_END}",
            ))
            warnings.append(
                f"OPNsense DHCP pool {label}: its lease does not end; "
                f"{_NO_LEASE_WITHOUT_END}; a review line in the output "
                f"says so.",
            )
        if pool.lease_time:
            ET.SubElement(zone_el, "defaultleasetime").text = str(pool.lease_time)
            if pool.lease_time > OPNSENSE_LONGEST_LEASE:
                # OPNsense's own maximum of a day would cut the lease
                # to a day: the zone's maximum is its lease.  What the
                # comment says is for the next save of the zone's page,
                # not a loss of the output: no warning.
                zone_el.append(_comment(
                    f"review: the lease of this pool ({pool.lease_time} "
                    f"seconds) is longer than OPNsense's own maximum of a "
                    f"day, so the zone's maximum lease time is written as "
                    f"its lease; {_NOT_HIGHER}",
                ))
                ET.SubElement(zone_el, "maxleasetime").text = str(pool.lease_time)
    return warnings
