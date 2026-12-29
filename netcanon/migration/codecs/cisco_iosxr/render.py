"""
Render path for Cisco IOS-XR (canonical tree → ``show running-config``).

Public function: :func:`render_intent` — :class:`CanonicalIntent` in,
IOS-XR CLI text out.

Phase 1 emits a synthesised ``!! IOS XR Configuration`` banner, hostname,
domain, interface stanzas (description / admin-state / mtu / IPv4
dotted-mask / IPv6 CIDR), a ``router static`` block (default VRF), and
the closing ``end``.

Phase 2 (this commit) adds: local-user blocks; top-level ``vrf <name>``
stanzas (description + ``address-family ipv4 unicast`` with import/export
route-target blocks); a minimal ``router bgp <asn> / vrf <name> / rd
<rd>`` block that carries the per-VRF route-distinguishers (IOS-XR keeps
the RD in the BGP process, not the ``vrf`` stanza); per-interface ``vrf
<name>`` membership; ``bundle id <N> mode <m>`` on Bundle-Ether members;
per-VRF static routes (``router static / vrf <name>``); and
``encapsulation dot1q <vid>`` on sub-interfaces.

The time zone is written as IOS XR 7.x states it, ``clock timezone
<label> <name>`` (:func:`netcanon.migration._time_zones.
iosxr_clock_timezone_line`).

The render path stays deliberately tolerant of canonical surfaces it
does NOT emit (anycast-gateway, VXLAN, SP-routing protocols beyond the
RD carrier) — a cross-vendor source tree carrying those fields renders
cleanly, simply omitting them.  The matrix declares each omission
``unsupported`` so the migrate-page banner surfaces the gap.

Per ``02-codec-architecture.md`` no ``commit`` line is emitted — the
output matches ``show running-config`` shape, which is what operators
consume.

The emitted ``router bgp`` block is a minimal RD carrier: its ASN is
derived from the first route-distinguisher's administrator field (the
near-universal ``<asn>:<nn>`` convention) so a same-vendor round-trip
re-detects the identical ``router bgp <asn>`` Tier-3 header.  The full
BGP grammar (neighbors, address-families, policies) stays unsupported.
"""

from __future__ import annotations

import ipaddress
import re

from ..._logins import format_remote_login_comment
from ..._one_value import left_out, one_value_tree, splits
from ..._roles import own_role, role_defined_line, same_platform
from ..._routing_instances import with_each_vrf_declared
from ..._said import review, review_line
from ..._time_zones import iosxr_clock_timezone_line
from ..._user_secrets import (
    classify_hash,
    format_empty_hash_comment,
    format_review_comment,
    holds_no_secret,
    is_migratable,
)
from ...canonical.intent import CanonicalIntent, CanonicalRoutingInstance
from ...canonical.transforms import synthesize_svis_from_vlan_l3
from .._helpers import (
    _prefix_to_mask,
    anycast_said,
    ip_mtu_written,
    link_local_length_reviews,
    mtu_written,
    same_vendor_version,
    tunnel_of_no_kind,
    two_vrfs_by_name,
    two_vrfs_lines,
    vrf_on_its_first_record,
    written_as_a_vrf_said,
)
from .._layer_two_ports import ports_in_no_vrf
from . import port_names as _port_names
from .dhcp_clients import NO_CLIENT, ClientLines, client_lines
from .snmp import snmp_lines

#: Canonical algorithm token -> the IOS-XR keyword + type that consumes it.
#: Keys mirror ``_TARGET_ACCEPTS["cisco_iosxr"]`` exactly (guarded).
#: ``secret 0`` is the CLEARTEXT marker, so only genuine plaintext reaches
#: it.  Type 7 is reversible and lives under ``password``, not ``secret``
#: (``secret`` takes 0/5/8/9/10 only).
_IOSXR_SECRET_FORM: dict[str, str] = {
    "plaintext": "secret 0",
    "5": "secret 5",
    "md5crypt": "secret 5",
    "8": "secret 8",
    "9": "secret 9",
    "10": "secret 10",
    "sha512": "secret 10",
    "7": "password 7",
}

#: Synthesised IOS-XR release stamped into the banner when the source
#: device's own release is unknown.  When the tree was parsed from THIS codec
#: and carries a ``source_version`` (sanitize / IOS-XR→IOS-XR re-render), that
#: real release is echoed instead, so a same-vendor pass doesn't relabel the
#: device with a constant.  Comparator-invisible (``source_version`` is
#: metadata-excluded).  Mirrors the cisco_nxos render convention.
_DEFAULT_VERSION = "6.6.2"


def _version_token(tree: CanonicalIntent) -> str:
    """The IOS-XR release to stamp: the device's own when same-vendor and
    known, else the synthetic default (review #63 — shared helper)."""
    return same_vendor_version(
        tree, vendor_id="cisco_iosxr", default=_DEFAULT_VERSION
    )

#: Canonical LAG mode → IOS-XR ``bundle id ... mode`` keyword (inverse of
#: parse._IOSXR_LAG_MODE_MAP; canonical ``static`` → XR ``on``).
_CANON_TO_IOSXR_BUNDLE_MODE = {
    "active": "active",
    "passive": "passive",
    "static": "on",
    # IOS XR has no active-backup bond: a static bundle, said in the
    # job's warnings (netcanon.migration._bonds).
    "active-backup": "on",
}

#: Fallback BGP ASN when no route-distinguisher exposes a numeric
#: administrator field (e.g. all RDs are IP-based ``<ip>:<nn>``).
_FALLBACK_BGP_ASN = "65000"


def _render_ntp_syslog(tree: CanonicalIntent) -> list[str]:
    """NTP block + syslog lines (promotion #13).  XR render-dropped these
    until the wire-up; the NTP block mirrors the real fixture (``ntp`` /
    indented ``server <ip>``), syslog is the bare ``logging <ip>`` form.
    (DNS ``domain name-server`` is emitted inline with the domain line.)"""
    out: list[str] = []
    if tree.ntp_servers:
        out.append("ntp")
        out.extend(f" server {srv}" for srv in tree.ntp_servers)
        out.append("!")
    if tree.syslog_servers:
        out.extend(f"logging {srv}" for srv in tree.syslog_servers)
        out.append("!")
    return out


def render_intent(tree: CanonicalIntent) -> str:
    """Render a :class:`CanonicalIntent` as Cisco IOS-XR config text."""
    # A name that is not one word where IOS XR reads one is written as
    # one, at every place it goes; an address is left out; a VRF
    # description, whose place no Cisco page describes, is written and
    # said.  Policy: :mod:`netcanon.migration._one_value`.
    tree, one_value_said = one_value_tree(
        tree, "IOS XR",
        names=("hostname", "routing_instances[].name"),
        addresses=(
            "domain", "ntp_servers", "syslog_servers", "dns_servers",
            "static_routes[].gateway",
        ),
        # Cisco's IOS XR guide prints a location of several words
        # unquoted (``snmp-server location Building 3/Room 214``); no
        # page found shows a contact of more than one word.
        unread_text=("routing_instances[].description", "snmp.contact"),
    )
    # A port of an instance that is no VRF is in none.
    tree, one_value_said = ports_in_no_vrf(tree, one_value_said)
    # A VRF the source uses and does not declare is declared.
    if not same_platform(tree.source_vendor, "cisco_iosxr"):
        tree = with_each_vrf_declared(tree)
    hostname = tree.hostname or "Router"
    lines: list[str] = []

    # ── Banner ──
    lines.append(f"!! IOS XR Configuration {_version_token(tree)}")
    lines += [f"! {said}" for said in one_value_said]
    lines.append("!")
    lines.append(f"hostname {hostname}")
    if tree.timezone:
        lines.append(iosxr_clock_timezone_line(tree.timezone))
    if tree.domain:
        lines.append(f"domain name {tree.domain}")
    lines.extend(f"domain name-server {srv}" for srv in tree.dns_servers)
    lines.append("!")
    lines.extend(_render_ntp_syslog(tree))
    if tree.snmp is not None:
        snmp = snmp_lines(tree.snmp)
        if snmp:
            lines.extend(snmp)
            lines.append("!")

    # ── Local users (Phase 2) ──
    # An account written in a role the source config defines has a
    # comment line for the operator above it: the output does not
    # define the role (:func:`netcanon.migration._roles.role_defined_line`).
    defined = frozenset(tree.roles_defined)
    for user in tree.local_users:
        block = _render_local_user(user, tree.source_vendor)
        if block[0].startswith("username ") and (note := role_defined_line(
            user, tree.source_vendor, defined, "cisco_iosxr", "exclamation",
        )):
            lines.append(note)
        lines.extend(block)

    # ── VRF stanzas (Phase 2) — emit in tree order so a same-vendor
    # round-trip preserves routing_instances ordering (the round-trip
    # invariant does NOT normalise that list). ──
    for ri in tree.routing_instances:
        lines.extend(_render_vrf(ri))

    # ── Interfaces (XR show-output-ish order) ──
    lag_mode_by_name = {lag.name: lag.mode for lag in tree.lags}
    two_vrfs = two_vrfs_by_name(tree.interfaces)
    ordered = vrf_on_its_first_record(
        _sort_interfaces_iosxr(tree.interfaces), switches=False,
    )
    clients = client_lines(ordered)
    for place, iface in enumerate(ordered):
        # Ahead of the stanza: a ``!`` inside it ends the mode it is in.
        lines.extend(two_vrfs_lines(
            iface.name, two_vrfs.pop(iface.name.lower(), ()), "vrf", "",
        ))
        lines.extend(_render_interface(
            iface, lag_mode_by_name, tree.source_vendor, clients.get(place, NO_CLIENT),
        ))
    lines.extend(_vlan_address_reviews(tree))

    # ── Static routes (default VRF + per-VRF) ──
    lines.extend(_render_router_static(tree.static_routes))

    # ── router bgp — minimal per-VRF RD carrier (Phase 2) ──
    lines.extend(_render_bgp_rd(tree.routing_instances))

    # ── Footer ──
    lines.append("end")

    return "\n".join(lines) + "\n"


def _render_local_user(user, source_vendor: str = "") -> list[str]:
    """Render one ``username`` block.

    Emits ``group <role>`` (the IOS-XR user group as it stands, from a
    tree read by the IOS-XR parser; from any other source, one derived
    from the privilege level, since another platform's role is a group
    IOS XR does not have -- :mod:`netcanon.migration._roles`) and the
    secret in the form :data:`_IOSXR_SECRET_FORM` maps its algorithm to.

    The secret passes the shared :func:`is_migratable` gate first.  This
    codec used to render any value without a leading type digit as
    ``secret 0 <value>`` — the CLEARTEXT marker — so a foreign digest
    became the literal password.  A secret IOS-XR cannot consume now drops
    the whole ``username`` block (a block with no secret is a passwordless
    account) and leaves a review comment, and so does an account the
    source gives no password.
    """
    role = own_role(user, source_vendor, "cisco_iosxr") or (
        "root-lr" if user.privilege_level >= 15 else "operator"
    )
    # Name, group and secret are one word each; the block is left out
    # whole rather than altered.  Policy: :mod:`netcanon.migration._one_value`.
    # An account the source gives no password is a review line,
    # never the account without one.
    if user.remote_login is not None:
        return [format_remote_login_comment(user, "exclamation", "Cisco IOS-XR")]
    if holds_no_secret(user.hashed_password):
        return [format_empty_hash_comment(
            user.name, comment_syntax="exclamation", target_label="Cisco IOS-XR",
        )]
    payload = classify_hash(user.hashed_password)[1]
    # A secret this target cannot take at all is the hash gate's to
    # say (below); this asks only of one it would write.
    if splits(user.name) or splits(role) or (
        splits(payload)
        and is_migratable(user.hashed_password, "cisco_iosxr")
    ):
        return ["! " + left_out(f"username {user.name}", "Cisco IOS-XR")]
    algorithm, payload = classify_hash(user.hashed_password)
    if not is_migratable(user.hashed_password, "cisco_iosxr"):
        return [format_review_comment(
            user.name, algorithm,
            comment_syntax="exclamation", target_label="Cisco IOS-XR",
        )]
    return [
        f"username {user.name}",
        f" group {role}",
        f" {_IOSXR_SECRET_FORM[algorithm]} {payload}",
        "!",
    ]


def _render_vrf(ri: CanonicalRoutingInstance) -> list[str]:
    """Render one top-level ``vrf <name>`` stanza.

    Emits ``description`` and, when the VRF carries route-targets, an
    ``address-family ipv4 unicast`` sub-block with ``import route-target``
    / ``export route-target`` blocks (each RT on its own line, ``!``-
    terminated — the IOS-XR shape).  The ``route_distinguisher`` is NOT
    emitted here; it lives in the ``router bgp`` block (see
    :func:`_render_bgp_rd`).  ``l3_vni`` is ignored — IOS-XR EVPN is a
    Tier-3 ``l2vpn`` / ``evpn`` surface the codec does not model.
    """
    # A line before the stanza: a ``!`` inside it ends the mode.
    said = written_as_a_vrf_said(ri, f"vrf {ri.name}", with_targets=True)
    block = [f"! review: {said}"] if said else []
    block.append(f"vrf {ri.name}")
    if ri.description:
        block.append(f" description {ri.description}")
    if ri.rt_imports or ri.rt_exports:
        block.append(" address-family ipv4 unicast")
        if ri.rt_imports:
            block.append("  import route-target")
            for rt in ri.rt_imports:
                block.append(f"   {rt}")
            block.append("  !")
        if ri.rt_exports:
            block.append("  export route-target")
            for rt in ri.rt_exports:
                block.append(f"   {rt}")
            block.append("  !")
        block.append(" !")
    block.append("!")
    return block


def _derive_bgp_asn(instances: list[CanonicalRoutingInstance]) -> str:
    """Pick the BGP ASN for the RD-carrier block from the RDs themselves.

    Uses the first route-distinguisher whose administrator field is a
    plain integer (the ``<asn>:<nn>`` convention, where the administrator
    equals the BGP ASN in virtually every real deployment).  Returns
    ``""`` when every RD is IP-based (``<ip>:<nn>``): the caller writes
    :data:`_FALLBACK_BGP_ASN` and says so.  Deriving rather than storing
    keeps the BGP ASN out of the canonical schema while letting a
    same-vendor round-trip reproduce the ``router bgp <asn>`` header.
    """
    for ri in instances:
        if ri.route_distinguisher:
            admin = ri.route_distinguisher.split(":")[0]
            if admin.isdigit():
                return admin
    return ""


def _render_bgp_rd(instances: list[CanonicalRoutingInstance]) -> list[str]:
    """Render the minimal ``router bgp`` block carrying per-VRF RDs.

    IOS-XR stores the route-distinguisher under ``router bgp <asn> / vrf
    <name> / rd <rd>``, not in the ``vrf`` stanza — so the RD only
    round-trips when this block is emitted.  Returns an empty list when
    no routing-instance carries an RD (an XR source with no ``router
    bgp`` keeps ``route_distinguisher=''``; declared lossy in the matrix).
    Instances are emitted in tree order to keep the round-trip stable.

    Where no RD names an AS number the block's AS is
    :data:`_FALLBACK_BGP_ASN`, a number the source never stated, and a
    review line ahead of the block says it is a placeholder.  Up to
    0.8.2 nothing said so, and the job was ``completed``, from IOS XR
    onto IOS XR as well.
    """
    with_rd = [ri for ri in instances if ri.route_distinguisher]
    if not with_rd:
        return []
    asn = _derive_bgp_asn(with_rd)
    block = []
    if not asn:
        asn = _FALLBACK_BGP_ASN
        block.append("! review: " + review(
            f"no route distinguisher names an AS number, and the tree holds "
            f"none: the AS of router bgp {asn} is a placeholder, to be "
            f"replaced with the router's own",
            "router bgp",
        ))
    block.append(f"router bgp {asn}")
    for ri in with_rd:
        block.append(f" vrf {ri.name}")
        block.append(f"  rd {ri.route_distinguisher}")
        block.append("  address-family ipv4 unicast")
        block.append("  !")
        block.append(" !")
    block.append("!")
    return block


def _vlan_address_reviews(tree: CanonicalIntent) -> list[str]:
    """A review line for each VLAN whose address is on no interface of
    *tree* (a Junos `irb` unit a VLAN binds, folded onto the VLAN; a
    ``Vlan10`` IOS XR has no name for).

    IOS XR has no VLAN interface.  It routes a VLAN on a BVI, which is
    the routed interface of a bridge domain that holds the VLAN's
    ports, and this codec makes neither: the address is written
    nowhere.  Up to 0.8.2 no line said so, and a job whose VLAN had no
    switch port was ``completed``.
    """
    return [
        "! review: " + review(
            f"{svi.name}: "
            f"{', '.join(f'{a.ip}/{a.prefix_length}' for a in svi.ipv4_addresses)} "
            f"is on no interface of this output: IOS XR routes a VLAN on a "
            f"BVI, in a bridge domain with the VLAN's ports, and neither is "
            f"made here; add both by hand"
        )
        for svi in synthesize_svis_from_vlan_l3(tree, "vlan {}".format)
    ]


#: The largest administrative distance IOS XR takes on a static route.
_MOST_DISTANCE = 254


def _static_route_line(route) -> str:
    """Format one static-route leaf: ``<dest> [<interface>] [<gateway>] [<distance>]``.

    Empty components drop out (interface-only for ``Null0`` / blackhole;
    gateway-only for a plain next-hop).  The administrative distance
    (metric) trails the next-hop and is emitted only when set.  IOS XR
    takes 1 to 254, so a larger one is written as 254, which the
    router installs, and :func:`_distance_review_lines` says so.
    """
    parts = [route.destination]
    parts.extend(t for t in (route.interface, route.gateway) if t)
    if route.metric:
        parts.append(str(min(route.metric, _MOST_DISTANCE)))
    return " ".join(parts).rstrip()


def _distance_review_lines(routes: list) -> list[str]:
    """A review line for each route whose distance IOS XR cannot take.

    A route of a distance past 254 is written with 254: a route the
    source may hold as a last resort, or not install at all (a
    platform that keeps a route of distance 255 out of its table),
    is a route IOS XR installs.  The lines are written at the top
    level, before ``router static``: a ``!`` inside the block ends
    the mode it is in.
    """
    return [
        "! review: " + review(
            f"static route {route.destination}"
            f"{' vrf ' + route.vrf if route.vrf else ''} has administrative "
            f"distance {route.metric} in the source; IOS XR takes 1 to "
            f"{_MOST_DISTANCE}, and it is written with {_MOST_DISTANCE}"
        )
        for route in routes
        if route.metric > _MOST_DISTANCE
    ]


def _render_router_static(routes: list) -> list[str]:
    """Render the ``router static`` block (default VRF + per-VRF).

    Default-VRF routes sit under ``address-family ipv4 unicast``; per-VRF
    routes (``CanonicalStaticRoute.vrf`` set) nest under ``vrf <name> /
    address-family ipv4 unicast``.  Per-VRF groups are emitted in
    first-seen order; the round-trip harness compares routes id-sorted by
    destination, so cosmetic ordering doesn't register as drift.
    """
    default_routes = [r for r in routes if not r.vrf]
    vrf_routes: dict[str, list] = {}
    for r in routes:
        if r.vrf:
            vrf_routes.setdefault(r.vrf, []).append(r)
    if not default_routes and not vrf_routes:
        return []

    def _emit_afs(rs: list, indent: str) -> list[str]:
        """Emit ``address-family {ipv4,ipv6} unicast`` sub-blocks.  IOS-XR
        files a route under the AF matching its destination — a v6 prefix
        under ``address-family ipv4 unicast`` is invalid CLI."""
        blk: list[str] = []
        for af, family in (("ipv4", False), ("ipv6", True)):
            af_routes = [
                r for r in rs if (":" in (r.destination or "")) == family
            ]
            if not af_routes:
                continue
            blk.append(f"{indent}address-family {af} unicast")
            for r in af_routes:
                blk.append(f"{indent} {_static_route_line(r)}")
            blk.append(f"{indent}!")
        return blk

    out = [*_distance_review_lines(routes), "router static"]
    out.extend(_emit_afs(default_routes, " "))
    for vrf_name, vroutes in vrf_routes.items():
        out.append(f" vrf {vrf_name}")
        out.extend(_emit_afs(vroutes, "  "))
        out.append(" !")
    out.append("!")
    return out


def _stated_mtu(iface) -> int:
    """The ``mtu`` of *iface* for the tree's MTU, the payload: the
    Ethernet header added, and 4 bytes for each tag this renderer writes
    on a sub-interface, its ``second-dot1q`` included (Cisco: the L2
    MTU "includes 14 bytes for an
    Ethernet interface"; "add 4 bytes for each VLAN tag").  Copied as
    it stood, IOS-XE ``mtu 9000`` was IOS XR ``mtu 9000``, which Cisco
    itself gives as "a max IP packet size of 8986 bytes".  Not an
    interface whose number counts no Ethernet header here
    (:func:`.port_names.mtu_counts_a_header`)."""
    if not _port_names.mtu_counts_a_header(iface.name):
        return iface.mtu
    tags = 0 if iface.dot1q_vlan is None else 1 + (iface.dot1q_inner_vlan is not None)
    return mtu_written("cisco_iosxr", iface.mtu, tags=tags)


def _render_interface(
    iface, lag_mode_by_name: dict, source_vendor: str, clients: ClientLines = NO_CLIENT,
) -> list[str]:
    """Render one ``interface <name>`` stanza (``!``-terminated).

    IPv4 emits the dotted-mask form (``ipv4 address X Y``); IPv6 emits
    CIDR.  ``vrf <name>`` precedes the addresses, as in Cisco's steps
    (the router refuses a change of VRF while an address is there), and
    is in the first stanza of a name
    (:func:`.._helpers.vrf_on_its_first_record`).  A sub-interface (name contains ``.``) re-emits
    ``encapsulation dot1q <unit>`` when its unit number matches a
    synthesised VLAN id — the near-universal unit==tag convention; a
    sub-interface whose dot1q tag differs from its unit re-emits the unit
    (lossy, operator-visible).  Bundle members re-emit ``bundle id <N>
    mode <m>``.  Sub-commands are single-space indented per XR convention.
    A tunnel's mode and two ends follow its addresses
    (:func:`_tunnel_lines`); a review line for what of them is not
    written, for the prefix length of a link-local address, or for an
    address that is its own anycast gateway (:func:`.._helpers.anycast_said`),
    goes before the stanza, since a ``!`` inside it ends the mode it is in.

    Args:
        iface: The interface.
        lag_mode_by_name: Each bundle's mode, by its name.
        source_vendor: The tree's ``source_vendor``, for whether a
            tunnel of no kind is said (:func:`_tunnel_lines`).
        clients: The lines of the addresses it takes from a DHCP server
            (:func:`.dhcp_clients.client_lines`).

    Returns:
        The stanza's lines, its review lines first.
    """
    tunnel, said = _tunnel_lines(iface, source_vendor)
    said += [
        f"! review: {text}" for text in link_local_length_reviews("IOS XR", iface)
    ]
    said += [
        f"! review: {text}"
        for text in anycast_said(
            [*iface.ipv4_addresses, *iface.ipv6_addresses], f"interface {iface.name}",
        )
    ]
    said += clients.said
    block = [*said, f"interface {iface.name}"]
    if iface.description:
        block.append(f" description {iface.description}")
    if not iface.enabled:
        block.append(" shutdown")
    if iface.mtu is not None:
        block.append(f" mtu {_stated_mtu(iface)}")
    if iface.vrf:
        block.append(f" vrf {iface.vrf}")
    # GAP 7: routed sub-interface 802.1Q tag.  Emitted directly from the
    # dedicated dot1q_vlan field (was previously inferred from the
    # sub-iface unit number matching a synthesised VLAN id, which dropped
    # the tag whenever unit != tag).
    # A Q-in-Q sub-interface's inner tag is ``second-dot1q`` on the same
    # line ("Configuring 802.1Q VLAN Interfaces", NCS 5000 7.10.x:
    # ``encapsulation dot1q 100 second-dot1q 200`` with an ``ipv4
    # address``).
    if iface.dot1q_vlan is not None:
        second = (
            f" second-dot1q {iface.dot1q_inner_vlan}"
            if iface.dot1q_inner_vlan is not None else ""
        )
        block.append(f" encapsulation dot1q {iface.dot1q_vlan}{second}")
    block.extend(clients.ipv4)
    for addr in iface.ipv4_addresses:
        line = f" ipv4 address {addr.ip} {_prefix_to_mask(addr.prefix_length, vendor='cisco_iosxr')}"
        if addr.is_secondary:
            line += " secondary"
        block.append(line)
    ip_mtu = ip_mtu_written("cisco_iosxr", iface)
    if ip_mtu is not None:
        block.append(f" ipv4 mtu {ip_mtu}")
    block.extend(clients.ipv6)
    # A link-local address is said to be one on IOS XR, and has no prefix
    # length (Cisco's ASR 9000 command reference).  Up to 0.8.2 it was
    # written as a global one.
    for addr in iface.ipv6_addresses:
        block.append(
            f" ipv6 address {addr.ip} link-local" if addr.scope == "link-local"
            else f" ipv6 address {addr.ip}/{addr.prefix_length}"
        )
    if iface.ipv6_mtu is not None:
        block.append(f" ipv6 mtu {iface.ipv6_mtu}")
    block.extend(tunnel)
    if iface.lag_member_of:
        m = re.search(r"(?<!\d)(\d+)\s*$", iface.lag_member_of)
        if m:
            mode = _CANON_TO_IOSXR_BUNDLE_MODE.get(
                lag_mode_by_name.get(iface.lag_member_of, "active"), "active",
            )
            block.append(f" bundle id {m.group(1)} mode {mode}")
    block.append("!")
    return block


def _is_ipv4(value: str) -> bool:
    """Whether *value* is an IPv4 address."""
    try:
        ipaddress.IPv4Address(value)
    except ValueError:
        return False
    return True


def _tunnel_lines(iface, source_vendor: str) -> tuple[list[str], list[str]]:
    """The lines of a tunnel's mode and two ends, and the review lines
    for what of them is not written.

    The forms are the ones Batfish's IOS XR grammar reads: ``tunnel mode
    gre ipv4``, ``tunnel source <interface>`` or ``tunnel source <IPv4
    address>``, and ``tunnel destination <IPv4 address>``.  Another mode
    (IP-in-IP, IPsec, EoIP, VXLAN), and an end that is not an IPv4
    address (an IPv6 address, a host name IOS-XE takes), have no form
    this codec writes: the tunnel is written without it, under a review
    line that says so.  Up to 0.8.2 no line of them was written, and the
    matrix listed the ends unsupported and the mode lossy.  What IOS XR
    makes of a tunnel with no mode line is not established, so a tunnel
    the tree holds no kind for is written with none under a review line
    as well -- unless the tree is IOS XR's own, whose parser reads no
    mode line as no kind.

    Args:
        iface: The tunnel interface.
        source_vendor: The tree's ``source_vendor``.

    Returns:
        The stanza's lines, then the review lines.
    """
    lines: list[str] = []
    said: list[str] = []
    where = f"interface {iface.name}"
    if iface.tunnel_type == "gre":
        lines.append(" tunnel mode gre ipv4")
    elif (
        not iface.tunnel_type
        and iface.interface_type == "ianaift:tunnel"
        and not same_platform(source_vendor, "cisco_iosxr")
    ):
        said.append("! " + review_line(where, tunnel_of_no_kind("IOS XR")))
    elif iface.tunnel_type:
        said.append("! " + review_line(
            where,
            f"the tunnel's mode is {iface.tunnel_type}, and this codec writes "
            "GRE over IPv4 only: the tunnel is written without its mode",
        ))
    if iface.tunnel_source_interface:
        lines.append(f" tunnel source {iface.tunnel_source_interface}")
    elif iface.tunnel_source_address:
        if _is_ipv4(iface.tunnel_source_address):
            lines.append(f" tunnel source {iface.tunnel_source_address}")
        else:
            said.append("! " + review_line(
                where,
                f"the tunnel's source is {iface.tunnel_source_address}, and "
                "this codec writes an interface or an IPv4 address only: the "
                "tunnel is written without it",
            ))
    destination = iface.tunnel_destination
    if destination:
        if _is_ipv4(destination):
            lines.append(f" tunnel destination {destination}")
        else:
            said.append("! " + review_line(
                where,
                f"the tunnel's destination is {destination}, and this codec "
                "writes an IPv4 address only: the tunnel is written without it",
            ))
    return lines, said


#: Interface-kind render order: Loopback → MgmtEth → physical →
#: Bundle-Ether → everything else (sub-interfaces / tunnels / unknown).
_KIND_ORDER: dict[str, int] = {
    "loopback": 0,
    "mgmt": 1,
    "physical": 2,
    "lag": 3,
}


def _sort_interfaces_iosxr(interfaces: list):
    """Return *interfaces* in an XR-natural order.

    Ordering is cosmetic — the round-trip invariant compares canonical
    meaning, not text order — but matching the device's grouping makes
    diffs reviewable.  Keys off ``classify_port_name(name).kind`` then
    the structural indices then the verbatim name.
    """
    def _key(iface):
        ident = _port_names.classify_port_name(iface.name)
        kind_rank = _KIND_ORDER.get(ident.kind, 9)
        nums = (
            ident.stack or 0,
            ident.module or 0,
            ident.port or 0,
            ident.index or 0,
        )
        return (kind_rank, nums, iface.name)

    return sorted(interfaces, key=_key)
