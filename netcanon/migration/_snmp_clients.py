"""An SNMP community only some hosts may query, on a target that has no
form for which.

FortiOS answers a community's queries only from the managers of its
record (``config hosts``): a manager has to be within the address or the
range a host entry gives (Fortinet, "SNMP access to FortiGate"), and a
host entry of ``host-type trap`` is sent traps and not answered.  Its
parser reads the networks that may query into
``CanonicalSNMPCommunity.clients``, and its renderer writes them back.
RouterOS states ONE network a community answers (``addresses``), and
its parser and renderer read and write a list of one IPv4 network.
VyOS states the networks (``network``) and the hosts (``client``) a
community answers, and its parser and renderer read and write a list of
any length, IPv6 included.  Junos states a community's ``clients``,
each one granted or ``restrict``; its parser reads the entries that
grant where an entry restricts every other host, and its renderer
writes any list, closed by ``default restrict``.  A renderer that
wrote such a community without its list would answer every host --
which every one did, in a job that said ``completed``, up to this
module.  So:

* each codec says, a community at a time, whether it writes the list
  (``CodecBase.writes_snmp_clients_of``, which no codec does unless it
  says so).  At the boundary every ``render`` crosses (``CodecBase``),
  a target is handed the tree without each community whose list it
  does not write (:func:`without_restricted_communities`), whoever
  calls it: the community is left out, never written open.  Each trap
  host is first given its community by name, so that a host sent a
  left-out community is a host whose community the tree does not hold,
  which every renderer already writes as it writes such a host, and no
  host is sent the next community in its place;
* the pipeline says each community left out
  (:func:`restricted_communities_said`), and the job is ``partial``;
* the validation report walks :data:`PATH` for each such community,
  :data:`SEVERAL` for a list of more than one network, :data:`NONE`
  for an empty one and :data:`IPV6` for one that holds an IPv6 network
  (:func:`paths_of`), and a codec declares unsupported each of them it
  does not write -- all four where it writes no list
  (:data:`CLIENTS_NOT_WRITTEN`).

Every other platform's restriction (an ACL, a view, its own list of
clients) is not read at all: the community is left out at the parse,
with a row (``codecs._helpers.Communities``).  A FortiOS community could
not be: nearly every one has hosts, and FortiOS to FortiOS would have
lost them all.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable
from typing import Any

from ..models.migration import UnsupportedPath

#: The path the validation report walks for a community whose source
#: lists the hosts that may query it.
PATH = "/snmp/community/clients"

#: Walked beside :data:`PATH` for a list of more than one network.
SEVERAL = f"{PATH}/more-than-one"

#: Walked beside :data:`PATH` for an empty list: no host may query.
NONE = f"{PATH}/none"

#: Walked beside :data:`PATH` for a list that holds an IPv6 network.
IPV6 = f"{PATH}/ipv6"

#: The declarations of a codec that writes no list.
CLIENTS_NOT_WRITTEN = (
    UnsupportedPath(
        path=PATH,
        reason=(
            "Not written: the source answers this community's queries "
            "only from the hosts it lists (a FortiOS record's hosts, a "
            "RouterOS community's `addresses`, a VyOS community's "
            "`network` and `client`), and this renderer has no form for "
            "that list, so the community is left out rather than written "
            "open to every host."
        ),
    ),
    UnsupportedPath(
        path=SEVERAL,
        reason=(
            "Not written: this renderer has no form for the list of "
            "networks a community is answered from, so a community the "
            "source answers from several networks is left out."
        ),
    ),
    UnsupportedPath(
        path=NONE,
        reason=(
            "Not written: this renderer has no form for the list of "
            "networks a community is answered from, so a community the "
            "source answers from no host is left out."
        ),
    ),
    UnsupportedPath(
        path=IPV6,
        reason=(
            "Not written: this renderer has no form for the list of "
            "networks a community is answered from, so a community the "
            "source answers from an IPv6 network is left out."
        ),
    ),
)

#: Whether a target writes a community's list of clients.
WritesClients = Callable[[list[str]], bool]


def is_network(text: str, version: int | None = None) -> bool:
    """Whether *text* is an IP network, of *version* (4 or 6) where one
    is given: what a codec asks of each entry of a list before it says
    it writes the list (``CodecBase.writes_snmp_clients_of``)."""
    try:
        network = ipaddress.ip_network(text, strict=False)
    except ValueError:
        return False
    return version is None or network.version == version


def paths_of(clients: list[str] | None) -> list[str]:
    """The paths the validation report walks for a community whose
    list of clients is *clients* (``None``: any host may query)."""
    if clients is None:
        return []
    if not clients:
        return [PATH, NONE]
    out = [PATH]
    if len(clients) > 1:
        out.append(SEVERAL)
    if any(":" in c for c in clients):
        out.append(IPV6)
    return out


def _restricted(tree: Any, writes: WritesClients) -> list[tuple[int, Any]]:
    """The communities of *tree* whose source lists who may query them
    and whose list *writes* does not write, each with its number (from
    1, in the tree's order)."""
    snmp = getattr(tree, "snmp", None)
    if snmp is None:
        return []
    return [
        (number, c)
        for number, c in enumerate(snmp.communities, start=1)
        if getattr(c, "clients", None) is not None and not writes(c.clients)
    ]


def _writes_none(_clients: list[str]) -> bool:
    return False


def without_restricted_communities(
    tree: Any, writes: WritesClients = _writes_none,
) -> Any:
    """*tree* without the communities whose source lists who may query
    them, where the target does not write the list.

    Each trap host is given its community by name first: a host the
    source names none for is sent the FIRST community
    (``CanonicalSNMP.community_of``), and with the first left out it
    would be sent the next one -- a string its receiver was never given.

    Args:
        tree: The tree the target is handed.
        writes: The target's ``writes_snmp_clients_of``: whether it
            writes a list.  By default no list is written.

    Returns:
        A copy where there is anything to leave out, else *tree* itself.
    """
    if not _restricted(tree, writes) or not hasattr(tree, "model_copy"):
        return tree
    snmp = tree.snmp
    hosts = [
        host.model_copy(update={"community": snmp.community_of(host)})
        for host in snmp.trap_hosts
    ]
    kept = [c for c in snmp.communities if c.clients is None or writes(c.clients)]
    return tree.model_copy(update={
        "snmp": snmp.model_copy(update={"communities": kept, "trap_hosts": hosts}),
    })


def restricted_communities_said(tree: Any, writes: WritesClients) -> list[str]:
    """The job's warnings for the communities a target leaves out.

    Args:
        tree: The tree the target is handed.
        writes: The target's ``writes_snmp_clients_of``.

    Returns:
        One sentence a community left out, naming it by its number and
        never by its string, which is a secret.
    """
    out = []
    for number, c in _restricted(tree, writes):
        whom = (
            f"from the hosts of the {len(c.clients)} network(s) it lists"
            if c.clients else "from no host"
        )
        out.append(
            f"SNMP community {number}: the source answers its queries only "
            f"{whom}, and this target has no form for that list, so the "
            f"community is left out rather than written open to every host"
        )
    return out
