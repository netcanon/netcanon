"""What a codec's round trip to itself has to keep: a tree's canonical
meaning, without the metadata a parse stamps and in an order no
renderer is held to.  Shared by the round-trip harnesses.

``test_real_captures.py`` (the committed real configurations),
``test_synthetic_kitchen_sink_round_trips.py`` (the synthetic kitchen
sinks), the OS10 round trips in ``test_dell_os10.py`` and the kitchen
sink round trips of ``test_cisco_nxos.py`` and ``test_cisco_iosxr.py``
each kept a copy of this, by hand, and each said it was the same as
the others.  They had drifted apart: the synthetic copy once sorted no
routing instances and kept the Tier-3 rows (2026-07-06 review, #38);
the OS10 copy kept the accounts no codec writes and sorted three lists
fewer; the NX-OS and IOS XR copies sorted two or three lists and no
port list.
A copy that is stricter fails on a correct render that the others
pass, and one that is laxer passes a loss: one copy is neither.

What a harness relaxes for its own reasons (a field its codec declares
it does not write, a VRF the parse implies) it takes out of the dump
BEFORE calling :func:`meaning`.

Not a test module (no ``test_`` prefix): pytest does not collect it.
"""

from __future__ import annotations

from typing import Any

from netcanon.migration._user_secrets import holds_no_secret
from netcanon.migration.canonical.intent import CanonicalIntent

#: The lists whose order is no part of their meaning, and the key each
#: is sorted by.  A renderer may write them in another order than the
#: source did (a natural port sort, VRFs synthesised from VLAN names),
#: and the round trip is held to what they hold, not to where.
SORTED_BY = (
    ("interfaces", "name"),
    ("vlans", "id"),
    ("static_routes", "destination"),
    ("lags", "name"),
    ("dhcp_servers", "network"),
    ("local_users", "name"),
    ("radius_servers", "host"),
    ("routing_instances", "name"),
)


def meaning(tree: CanonicalIntent | dict[str, Any]) -> dict[str, Any]:
    """The dump of *tree* that a round trip has to give back.

    Left out: the source's vendor, format and version (a parse stamps
    them; a render writes none of them back) and the Tier-3 rows (the
    notice of what the SOURCE held and was not read; the output holds
    none of it, so a second parse has none), and the names of the
    roles the source defines, for the same reason.  Left out as well, from
    the accounts: one with no password, which no codec writes
    (``test_an_account_with_no_password.py``).  Sorted: the lists of
    :data:`SORTED_BY`, and the port lists of each VLAN, the members of
    each LAG and the allowed VLANs of each interface, which are sets.

    *tree* is a tree, or a dump of one that the caller has already
    relaxed for its own reasons.  The dump is changed in place and
    returned.
    """
    d = tree.model_dump() if isinstance(tree, CanonicalIntent) else tree
    for key in (
        "source_vendor", "source_format", "source_version", "dropped_tier3_sections",
        "roles_defined",
    ):
        d.pop(key, None)
    if isinstance(d.get("local_users"), list):
        d["local_users"] = [
            user for user in d["local_users"]
            if not holds_no_secret(user["hashed_password"])
        ]
    for key, id_key in SORTED_BY:
        if isinstance(d.get(key), list):
            d[key] = sorted(d[key], key=lambda record, k=id_key: record.get(k, ""))
    for vlan in d.get("vlans", []):
        for ports in ("tagged_ports", "untagged_ports"):
            if isinstance(vlan.get(ports), list):
                vlan[ports] = sorted(vlan[ports])
    for lag in d.get("lags", []):
        if isinstance(lag.get("members"), list):
            lag["members"] = sorted(lag["members"])
    for iface in d.get("interfaces", []):
        if isinstance(iface.get("trunk_allowed_vlans"), list):
            iface["trunk_allowed_vlans"] = sorted(iface["trunk_allowed_vlans"])
    return d
