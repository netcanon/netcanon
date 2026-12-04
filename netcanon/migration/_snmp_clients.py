"""An SNMP community only some hosts may query, on a target that has no
form for which.

FortiOS answers a community's queries only from the managers of its
record (``config hosts``): a manager has to be within the address or the
range a host entry gives (Fortinet, "SNMP access to FortiGate"), and a
host entry of ``host-type trap`` is sent traps and not answered.  Its
parser reads the networks that may query into
``CanonicalSNMPCommunity.clients``, and its renderer writes them back.
No other renderer writes such a list, and a renderer that wrote the
community without it would answer every host -- which every one did, in
a job that said ``completed``, up to this module.  So:

* at the boundary every ``render`` crosses (``CodecBase``), a target
  whose ``writes_snmp_clients`` is ``False`` is handed the tree without
  such a community (:func:`without_restricted_communities`), whoever
  calls it: the community is left out, never written open.  Each trap
  host is first given its community by name, so that a host sent the
  left-out community is a host whose community the tree does not hold,
  which every renderer already writes as it writes such a host, and no
  host is sent the next community in its place;
* the pipeline says each community left out
  (:func:`restricted_communities_said`), and the job is ``partial``;
* the validation report walks ``/snmp/community/clients`` for each such
  community, and every codec that does not write it declares it
  unsupported (:data:`CLIENTS_NOT_WRITTEN`).

Every other platform's restriction (an ACL, a view, its own list of
clients) is not read at all: the community is left out at the parse,
with a row (``codecs._helpers.Communities``).  A FortiOS community could
not be: nearly every one has hosts, and FortiOS to FortiOS would have
lost them all.
"""

from __future__ import annotations

from typing import Any

from ..models.migration import UnsupportedPath

#: The path the validation report walks for a community whose source
#: lists the hosts that may query it.
PATH = "/snmp/community/clients"

#: The declaration of a codec that does not write the list.
CLIENTS_NOT_WRITTEN = UnsupportedPath(
    path=PATH,
    reason=(
        "Not written: the source answers this community's queries only "
        "from the hosts it lists (a FortiOS record's hosts), and this "
        "renderer has no form for that list, so the community is left out "
        "rather than written open to every host."
    ),
)


def _restricted(tree: Any) -> list[tuple[int, Any]]:
    """The communities of *tree* whose source lists who may query them,
    each with its number (from 1, in the tree's order)."""
    snmp = getattr(tree, "snmp", None)
    if snmp is None:
        return []
    return [
        (number, c)
        for number, c in enumerate(snmp.communities, start=1)
        if getattr(c, "clients", None) is not None
    ]


def without_restricted_communities(tree: Any) -> Any:
    """*tree* without the communities whose source lists who may query
    them, for a target that has no form for the list.

    Each trap host is given its community by name first: a host the
    source names none for is sent the FIRST community
    (``CanonicalSNMP.community_of``), and with the first left out it
    would be sent the next one -- a string its receiver was never given.

    Returns:
        A copy where there is anything to leave out, else *tree* itself.
    """
    if not _restricted(tree) or not hasattr(tree, "model_copy"):
        return tree
    snmp = tree.snmp
    hosts = [
        host.model_copy(update={"community": snmp.community_of(host)})
        for host in snmp.trap_hosts
    ]
    kept = [c for c in snmp.communities if c.clients is None]
    return tree.model_copy(update={
        "snmp": snmp.model_copy(update={"communities": kept, "trap_hosts": hosts}),
    })


def restricted_communities_said(tree: Any, writes: bool) -> list[str]:
    """The job's warnings for the communities a target leaves out.

    Args:
        tree: The tree the target is handed.
        writes: The target's ``writes_snmp_clients``.

    Returns:
        One sentence a community left out, naming it by its number and
        never by its string, which is a secret.
    """
    if writes:
        return []
    out = []
    for number, c in _restricted(tree):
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
