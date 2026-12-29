"""An address an interface takes from the network, where the target's
renderer writes no client for it.

A DHCP client, or an IPv6 address made from a router's advertisements, is
how an interface gets its address: without it the interface has none.
Several renderers write no client of one family or of both, or none on
some interfaces, and up to 0.9.0 most of them said nothing, in jobs that
said ``completed``; the validation report listed the path as lossy.

Which clients a target leaves out is its codec's to say
(:meth:`.base.CodecBase.clients_left_out`): only those its renderer
neither writes nor names in a comment line.  The pipeline makes the rows.

Public surface:
    * :func:`rows_of_clients_left_out`
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable

from .._tier3_detection import LEFT_OUT_ROWS_SHOWN, row_that_holds_the_job
from ..canonical.intent import CanonicalInterface
from ..limits import ticked
from ._helpers import shown_name

#: The two families, as :meth:`.base.CodecBase.clients_left_out` names them.
IPV4, IPV6 = "ipv4", "ipv6"

#: Where an interface takes its IPv6 address from, by its
#: ``dhcp_client_v6``.  Another value is not shown.
_IPV6_FROM = {
    "dhcp6": "a DHCP server",
    "slaac": "a router's advertisements",
    "track6": "the prefix another interface is given",
}

#: What a row says of the client it names, or of the two.
_ONE = "which is not translated: set it on the target by hand"
_BOTH = "neither of which is translated: set them on the target by hand"


def rows_of_clients_left_out(
    interfaces: Iterable[CanonicalInterface],
    left_out: Callable[[CanonicalInterface], Collection[str]],
) -> list[str]:
    """One row for each interface with a client *left_out* names, both
    families in it; past :data:`.._tier3_detection.LEFT_OUT_ROWS_SHOWN` of
    them one that counts the rest.  Each holds the job ``partial``.

    Args:
        interfaces: The interfaces of the tree to render, by the target's
            names.
        left_out: The families whose client of an interface is neither in
            the output nor named there.
    """
    lost: dict[str, dict[str, None]] = {}
    for iface in ticked(interfaces):
        if not (iface.dhcp_client or iface.dhcp_client_v6):
            continue
        families = left_out(iface)
        if iface.dhcp_client and IPV4 in families:
            lost.setdefault(iface.name, {})["an IPv4 address from a DHCP server"] = None
        if iface.dhcp_client_v6 and IPV6 in families:
            source = _IPV6_FROM.get(iface.dhcp_client_v6, "the network")
            lost.setdefault(iface.name, {})[f"an IPv6 address from {source}"] = None
    rows = [
        row_that_holds_the_job(
            f"interface {shown_name(name)}: takes {' and '.join(said)}, "
            + (_ONE if len(said) == 1 else _BOTH)
        )
        for name, said in list(lost.items())[:LEFT_OUT_ROWS_SHOWN]
    ]
    more = len(lost) - LEFT_OUT_ROWS_SHOWN
    if more > 0:
        rows.append(row_that_holds_the_job(
            f"interface ...: {more} more interfaces that take an address from the network; not listed"
        ))
    return rows
