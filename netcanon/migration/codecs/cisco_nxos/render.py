"""
Render path for Cisco NX-OS (canonical tree → ``show running-config``).

Public function: :func:`render_intent` — :class:`CanonicalIntent` in,
NX-OS CLI text out.

Phase 1 emits the supported subset declared in the capability matrix:
hostname, a synthesised banner / version / ``vdc`` wrapper, render-derived
``feature`` lines, default-VRF static routes, coalesced VLANs (+ names),
``vrf context`` blocks (name + description + rd + route-target + nested
per-VRF static routes), and interface stanzas with description /
admin-state / mtu / IPv4 (CIDR) / IPv6 / ``vrf member``.

The render path emits the full Phase 2-4 surface (L2 switchport / LAG /
SNMP / local-users / HSRP / VRF RD-RT / per-VRF static / VXLAN-EVPN +
L3VNI) plus IPv4 Distributed Anycast Gateway (per-SVI ``fabric
forwarding mode anycast-gateway`` + the chassis-wide ``fabric forwarding
anycast-gateway-mac``).  It stays deliberately tolerant of the canonical
surfaces it does NOT emit (IPv6 anycast, Tier-3 protocols): a
cross-vendor source tree carrying those fields renders cleanly, simply
omitting them.  The matrix declares each omission ``unsupported`` so the
migrate-page banner surfaces the gap.

``feature`` lines are render-derived (NOT modelled canonically — see
``03-canonical-mapping.md`` § 5); the ``vdc`` / ``line`` / ``boot``
footers are synthesised defaults so the output is a syntactically-valid
single-VDC NX-OS config even for a cross-vendor source.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Collection, Iterable

from ..._bonds import ACTIVE_BACKUP, active_backup_review
from ..._logins import format_remote_login_comment
from ..._one_value import left_out, one_value_tree, splits
from ..._roles import own_role, role_defined_line, same_platform
from ..._routing_instances import with_each_vrf_declared
from ..._said import review, review_line
from ..._time_zones import clock_timezone_lines
from ..._user_secrets import (
    classify_hash,
    format_empty_hash_comment,
    format_review_comment,
    holds_no_secret,
    is_migratable,
)
from ..._usm_keys import (
    PLAINTEXT,
    aes_key_fit,
    protocols_lacked,
    user_usm_is_migratable,
    user_usm_kind,
)
from ..._vrrp_keys import why_not_written
from ...canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalRoutingInstance,
    CanonicalVRRPGroup,
)
from ...canonical.transforms import synthesize_svis_from_vlan_l3
from .._helpers import (
    _coalesce_vlan_ids,
    _is_link_local_v6,
    a_mode_not_written,
    client_beside_an_address,
    client_on_its_first_record,
    every_native_vlan_tagged,
    ipv6_client_beside_an_address,
    is_a_host_name,
    is_a_numbered_tunnel,
    its_list_is_a_trunks,
    kept_access_line,
    kept_trunk_lines,
    link_local_length_reviews,
    mode_not_written_review,
    native_vlan_stated,
    no_trap_community,
    no_vtep_source,
    one_mtu_written,
    replication_not_known,
    replication_of_an_l3_vni,
    same_vendor_version,
    second_host_line_doubted,
    static_ipv6_by_name,
    switchport_trunk_allowed_value,
    switchport_trunk_native_value,
    tunnel_written_as_gre,
    two_tags_left_out,
    two_vrfs_by_name,
    two_vrfs_lines,
    v3_grant_stated,
    v3_group_not_declared,
    v3_trap_host_words,
    v3_trap_user_not_written,
    vni_vlan_not_stated,
    vrf_on_its_first_record,
    vtep_source_address_of,
    wants_no_untagged_vlan,
    written_as_a_vrf_said,
    written_as_another_protocol,
)
from .._hsrp import V1_GROUP_MAX
from .._layer_two_ports import ports_in_no_vrf
from .._management_vrf import ManagementVrfs
from .._routed_ports import (
    PortsOfUnits,
    on_a_switched_port,
    ports_of_units,
    with_members,
)
from .._vlan_service import SHUTDOWN, SUSPEND, ServiceForms
from . import port_names as _port_names
from . import vrrp as _vrrp

#: Written where a native line would be, on a trunk that carries no
#: VLAN untagged and whose list holds VLAN 1, in an output that cannot
#: say ``vlan dot1q tag native`` of every trunk
#: (:func:`.._helpers.every_native_vlan_tagged`).  What it says of
#: NX-OS is Cisco's (the vendor reference's VLAN page): a trunk with no
#: native VLAN ID uses the default VLAN, which is VLAN1, and the global
#: line changes the native VLAN of all trunks on the device.
_NO_UNTAGGED_REVIEW = (
    "this trunk carries no VLAN untagged in the translated "
    "config; on NX-OS a trunk with no native line uses the default VLAN, "
    "VLAN 1, and this one's allowed list holds VLAN 1; vlan dot1q tag "
    "native would tag it, and changes the native VLAN of every trunk of "
    "the device -- check what this port is to carry untagged"
)

#: The kinds of interface NX-OS takes ``ip address dhcp`` on.  Cisco's
#: Nexus 9000 interfaces guide (7.x, "Limitations for Using DHCP Client
#: on Interfaces"): the client "is supported only on physical Ethernet
#: interfaces, management interfaces, and SVIs".  A sub-interface, a
#: port-channel and a loopback are none of them.
_TAKES_A_DHCP_CLIENT = frozenset({"physical", "mgmt", "svi"})

#: The same guide: a Nexus 9000 "supports a maximum of 10 IPv4 and 10
#: IPv6 DHCP clients" (7.0(3)I4(1) and later).
_DHCP_CLIENTS_A_SWITCH_TAKES = 10

#: Written in the stanza of an interface that has a static IPv4 address
#: and takes one from a DHCP server as well: the static address is
#: written, and the client is not.
_DHCP_BESIDE_AN_ADDRESS_REVIEW = client_beside_an_address("ip address dhcp")

#: Written in the stanza of an interface of a kind NX-OS takes no DHCP
#: client on (:data:`_TAKES_A_DHCP_CLIENT`).
_DHCP_ON_THIS_INTERFACE_REVIEW = (
    "the source takes an address for this interface from a DHCP "
    "server; NX-OS takes a DHCP client only on a physical Ethernet "
    "port, mgmt0 or a VLAN interface, so `ip address dhcp` is not "
    "written here"
)

#: Written in the stanza of a client past the tenth
#: (:data:`_DHCP_CLIENTS_A_SWITCH_TAKES`).
_DHCP_PAST_THE_LIMIT_REVIEW = (
    "the source takes an address for this interface from a DHCP "
    "server; a Nexus 9000 takes at most 10 IPv4 DHCP clients, and 10 "
    "are written above, so `ip address dhcp` is not written here"
)

#: The lines of an IPv6 DHCP client.  The same guide (7.x and 10.7(x),
#: "Configuring a DHCP Client on an Interface"): "you must configure with
#: the ipv6 address use-link-local-only command before the ipv6 address
#: dhcp command"; and "the dynamic configuration has to be the first
#: config", or the static addresses are cleared, so the two stand ahead
#: of every address of the stanza.
_IPV6_CLIENT_LINES = ("  ipv6 address use-link-local-only", "  ipv6 address dhcp")

#: As :data:`_DHCP_ON_THIS_INTERFACE_REVIEW` and
#: :data:`_DHCP_PAST_THE_LIMIT_REVIEW`, for IPv6.
_DHCPV6_ON_THIS_INTERFACE_REVIEW = (
    "the source takes an IPv6 address for this interface from a DHCP "
    "server; NX-OS takes a DHCP client only on a physical Ethernet "
    "port, mgmt0 or a VLAN interface, so `ipv6 address dhcp` is not "
    "written here"
)
_DHCPV6_PAST_THE_LIMIT_REVIEW = (
    "the source takes an IPv6 address for this interface from a DHCP "
    "server; a Nexus 9000 takes at most 10 IPv6 DHCP clients, and 10 "
    "are written above, so `ipv6 address dhcp` is not written here"
)

#: Canonical algorithm token -> NX-OS ``password <type>`` digit.  Keys mirror
#: ``_TARGET_ACCEPTS["cisco_nxos"]`` exactly (guarded).  Type 0 is NX-OS's
#: CLEARTEXT marker, so only a genuine plaintext password may reach it.
_NXOS_PASSWORD_TYPE: dict[str, str] = {
    "plaintext": "0",
    "5": "5",
    "md5crypt": "5",
    "sha256crypt": "5",
}

#: Synthesised NX-OS release stamped into the banner when the source device's
#: own release is unknown.  When the tree was parsed from THIS codec and
#: carries a ``source_version`` (i.e. sanitize / NX-OS→NX-OS re-render), that
#: real release is echoed instead — otherwise a same-vendor pass silently
#: relabels the device's config with a constant.  Comparator-invisible
#: (``source_version`` is metadata-excluded from every comparator).
_DEFAULT_VERSION = "9.3(11)"


def _version_token(tree: CanonicalIntent) -> str:
    """The NX-OS release to stamp: the device's own when same-vendor and
    known, else the synthetic default (review #63 — shared helper)."""
    return same_vendor_version(
        tree, vendor_id="cisco_nxos", default=_DEFAULT_VERSION
    )

#: Canonical LAG mode -> NX-OS ``channel-group ... mode`` keyword
#: (inverse of parse._NXOS_LAG_MODE_MAP; canonical ``static`` -> ``on``).
_CANON_TO_NXOS_LAG_MODE = {
    "active": "active",
    "passive": "passive",
    "static": "on",
    # No active-backup bond on NX-OS: a static aggregate, said in a
    # review line (netcanon.migration._bonds).
    ACTIVE_BACKUP: "on",
}

#: Each canonical SNMPv3 authentication protocol and the NX-OS ``auth``
#: keyword for it.  NX-OS writes SHA-2 with a hyphen: ``sha-256`` from
#: 9.3(7), and ``sha-224``, ``sha-384`` and ``sha-512`` in the 10.3(x)
#: guide on (Cisco, NX-OS System Management Configuration Guide, SNMP).
#: Up to 0.8.2 each was written as one token (``auth sha256``), which is
#: not a keyword NX-OS takes.
_SNMPV3_AUTH = {
    "md5": "md5", "sha": "sha",
    "sha224": "sha-224", "sha256": "sha-256",
    "sha384": "sha-384", "sha512": "sha-512",
}
#: Each canonical SNMPv3 privacy protocol NX-OS has, and its ``priv``
#: keyword (the inverse of ``parse._normalise_priv_proto``).  The guide
#: offers "a choice of DES or 128-bit AES", and ``aes-256`` from 10.5(2);
#: it names no AES-192 and no 3DES.  A user of one of those is a review
#: line in place of the user, never a user with a keyword NX-OS refuses.
_SNMPV3_PRIV = {
    "des": "des",
    "aes": "aes-128", "aes128": "aes-128",
    "aes256": "aes-256",
}


def _render_management_plane(tree: CanonicalIntent) -> list[str]:
    """Domain / DNS / NTP / syslog lines (promotion #4).  NX-OS render-dropped
    these until the wire-up; grammar mirrors the codec's own real fixtures
    (``ip domain-name`` / ``ip name-server`` / ``ntp server`` / ``logging
    server``).  Parse harvests each back (see ``_parse_globals``).  Returns a
    trailing ``""`` separator only when at least one line was emitted."""
    out: list[str] = []
    if tree.domain:
        out.append(f"ip domain-name {tree.domain}")
    out.extend(f"ip name-server {srv}" for srv in tree.dns_servers)
    out.extend(f"ntp server {srv}" for srv in tree.ntp_servers)
    out.extend(f"logging server {srv}" for srv in tree.syslog_servers)
    if out:
        out.append("")
    return out


def _clock_lines(tree: CanonicalIntent) -> list[str]:
    """The zone's lines and the blank line after them, or none where the
    tree holds no zone (:func:`netcanon.migration._time_zones.
    clock_timezone_lines`)."""
    if not tree.timezone:
        return []
    return [*clock_timezone_lines(tree.timezone, "NX-OS"), ""]


#: ``state suspend`` and ``shutdown`` under a VLAN, as two settings (Cisco,
#: *Nexus 9000 Layer 2 Switching* 6.x, read as a search excerpt): not for
#: the default VLAN, and on the Nexus 6000 not above 1001.
_SERVICE = ServiceForms("cisco_nxos", "NX-OS", {
    SUSPEND: ((2, 1001),), SHUTDOWN: ((2, 1001),),
})


def render_intent(tree: CanonicalIntent) -> str:
    """Render a :class:`CanonicalIntent` as Cisco NX-OS config text."""
    # A name that is not one word where NX-OS reads one is written as
    # one, at every place it goes; an address is left out; a contact,
    # whose place Cisco's pages disagree on, is written and said.
    # Policy: :mod:`netcanon.migration._one_value`.
    tree, one_value_said = one_value_tree(
        tree, "NX-OS",
        names=("hostname", "vlans[].name", "routing_instances[].name"),
        addresses=(
            "domain", "ntp_servers", "syslog_servers", "dns_servers",
            "static_routes[].gateway",
        ),
        unread_text=("snmp.contact",),
    )
    # A port of an instance that is no VRF is in none.
    tree, one_value_said = ports_in_no_vrf(tree, one_value_said)
    # The management port goes in NX-OS's own VRF for it.
    own = same_platform(tree.source_vendor, "cisco_nxos")
    tree, moved_from = (tree, "") if own else _MANAGEMENT_VRFS.moved(tree)
    # A VRF the source uses and does not declare is declared, but for the
    # one NX-OS has for its management port.
    if not own:
        tree = with_each_vrf_declared(tree, ("management",), two_tags=False)
    else:
        # ``mgmt0`` with no VRF line is in ``management``, so the line a
        # config has on it for the global table is written back.
        tree = _MANAGEMENT_VRFS.with_the_global_table_named(tree, "cisco_nxos")
    hostname = tree.hostname or "switch"
    lines: list[str] = []

    # ── Banner / version / vdc wrapper ──
    lines.append("!Command: show running-config")
    lines += [f"! {said}" for said in one_value_said]
    lines.append("")
    lines.append(f"version {_version_token(tree)} Bios:version")
    lines.append(f"hostname {hostname}")
    lines.append(f"vdc {hostname} id 1")
    lines.append("")
    lines += _clock_lines(tree)

    # ── Management plane — domain / DNS / NTP / syslog (promotion #4) ──
    lines.extend(_render_management_plane(tree))

    # An address the tree holds on a VLAN record (a Junos ``irb`` unit
    # folded onto its VLAN, an AOS-S VLAN's ``ip address``) with no
    # ``Vlan<N>`` interface beside it is written as one, as EOS and
    # IOS-XE do: NX-OS states a VLAN's L3 on ``interface Vlan<N>``
    # only.  Non-mutating -- rendered alongside ``tree.interfaces``.
    synth_svis = synthesize_svis_from_vlan_l3(tree)

    # ── Render-derived feature block ──
    features = _derive_features(tree, synth_svis)
    for feat in features:
        lines.append(f"feature {feat}")
    if features:
        lines.append("")

    # ── Distributed Anycast Gateway — chassis-wide MAC ──
    # The per-SVI `fabric forwarding mode anycast-gateway` markers are
    # emitted inside the interface stanzas below; both are needed for the
    # DAG fabric to function.  Canonical colon-hex → NX-OS dotted-triplet.
    if tree.anycast_gateway_mac:
        dotted = _mac_to_dotted_triplet(tree.anycast_gateway_mac)
        if dotted:
            lines.append(f"fabric forwarding anycast-gateway-mac {dotted}")
            lines.append("")

    # ── Local users + SNMP (Phase 2b) ──
    lines.extend(_local_user_lines(tree))
    if tree.local_users:
        lines.append("")
    if tree.snmp is not None:
        snmp_lines = _render_snmp(tree.snmp, tree.source_vendor)
        if snmp_lines:
            lines.extend(snmp_lines)
            lines.append("")

    # ── Static routes (default VRF only) ──
    default_vrf_routes = [r for r in tree.static_routes if not r.vrf]
    for route in default_vrf_routes:
        lines.append(_render_static_route(route))
    if default_vrf_routes:
        lines.append("")

    # ── Native VLANs sent tagged ──
    # A trunk that carries no VLAN untagged and whose list holds VLAN 1
    # is said so by the one form Cisco documents for it on the Nexus
    # 9000 (the vendor reference's VLAN page) -- which says it of EVERY
    # trunk of the device, and so is written only where it is true of
    # every one.  Elsewhere such a trunk has a review line.
    tag_every_native = every_native_vlan_tagged("cisco_nxos", tree.interfaces)
    if tag_every_native:
        lines.append("vlan dot1q tag native")
        lines.append("")

    # ── VLANs (coalesced id-list + per-name / vn-segment stanzas) ──
    # A VLAN gets a body stanza when it has a name and/or a VXLAN VNI
    # (``vn-segment``).  VXLAN vlan-ids that lack a top-level vlan record
    # are still declared (the id-list + a body stanza) so the
    # vn-segment binding survives cross-vendor sources.
    vni_by_vlan = {x.vlan_id: x.vni for x in tree.vxlan_vnis}
    all_vlan_ids = sorted({v.id for v in tree.vlans} | set(vni_by_vlan))
    lines.extend(_derived_vni_vlans(tree))
    if all_vlan_ids:
        lines.extend(
            f"! {said}" for said in _SERVICE.left_in(tree.vlans, tree.source_vendor)
        )
        lines.append(f"vlan {_coalesce_vlan_ids(all_vlan_ids)}")
        names = {v.id: v.name for v in tree.vlans if v.name}
        service = {v.id: _SERVICE.lines(v, tree.source_vendor) for v in tree.vlans}
        for vid in all_vlan_ids:
            name = names.get(vid)
            vni = vni_by_vlan.get(vid)
            off = service.get(vid)
            if name or off or vni is not None:
                lines.append(f"vlan {vid}")
                if name:
                    lines.append(f"  name {name}")
                if vni is not None:
                    lines.append(f"  vn-segment {vni}")
                lines.extend(f"  {line}" for line in off or ())
        lines.append("")

    # ── VRF contexts (name + description + rd + route-target + per-VRF
    # static routes) ──
    # Emit in tree order (= source order on a same-vendor round-trip).
    # The round-trip invariant does NOT normalise routing_instances
    # ordering, so re-sorting here would register as canonical drift.
    # Per-VRF static routes (CanonicalStaticRoute.vrf set) nest inside
    # their VRF's block — the default-VRF routes were emitted above.
    routes_by_vrf: dict[str, list] = {}
    for r in tree.static_routes:
        if r.vrf:
            routes_by_vrf.setdefault(r.vrf, []).append(r)
    rendered_vrfs: set[str] = set()
    if tree.routing_instances or routes_by_vrf:
        for ri in tree.routing_instances:
            lines.extend(_render_vrf_context(ri, routes_by_vrf.get(ri.name, [])))
            rendered_vrfs.add(ri.name)
        # A static route of a VRF that has no record stands in a ``vrf
        # context`` of its own: NX-OS states it nowhere else.  Of another
        # platform that is ``management`` alone, every other VRF having
        # its record by now; of an NX-OS config, any.
        for vrf_name, routes in routes_by_vrf.items():
            if vrf_name not in rendered_vrfs:
                lines.extend(_render_vrf_context(
                    CanonicalRoutingInstance(name=vrf_name), routes,
                ))
                rendered_vrfs.add(vrf_name)
        lines.append("")

    # ── Interfaces (NX-OS sort order) ──
    lag_mode_by_name = {lag.name: lag.mode for lag in tree.lags}
    # A trunk may be given the review line where the output does not
    # say the line for every trunk, and no record of its interface
    # has a native VLAN.
    stated = native_vlan_stated(tree.interfaces)
    interfaces = [*tree.interfaces, *synth_svis]
    # ``vrf member`` clears the addresses the interface has by then, those
    # of an earlier stanza too, so it is in the first stanza of a name
    # that is not a switched port's.
    two_vrfs = two_vrfs_by_name(interfaces)
    units = with_members(ports_of_units(
        vrf_on_its_first_record(_sort_interfaces_nxos(interfaces)), _is_a_port,
        is_written=lambda unit: unit.dot1q_inner_vlan is None,
    ), _is_a_port)
    ordered = client_on_its_first_record(_sort_interfaces_nxos(units.interfaces))
    no_room = _dhcp_clients_past_the_limit(ordered)
    static_v6 = static_ipv6_by_name(ordered)
    no_room_v6 = _ipv6_clients_past_the_limit(ordered, static_v6)
    vrrp_version = _switch_vrrp_version(ordered)
    for iface in ordered:
        # A unit of two tags has no form here; under its outer tag
        # alone it would take another VLAN's frames.
        two_tags = two_tags_left_out(iface, "a sub-interface of one tag")
        if two_tags:
            lines.append("! " + two_tags)
            continue
        lines.extend(_render_interface(
            iface, lag_mode_by_name, not tag_every_native and iface.name not in stated,
            dhcp_room=iface.name not in no_room, vrrp_version=vrrp_version,
            units=units, managed=() if own else _in_the_management_vrf(iface, moved_from),
            ahead=[
                *two_vrfs_lines(
                    iface.name, two_vrfs.pop(iface.name.lower(), ()), "vrf member", "  ",
                    clears=True,
                ),
                *_ipv6_client_lines(
                    iface, iface.name.lower() in static_v6, iface.name not in no_room_v6,
                ),
            ],
        ))

    # ── VTEP (interface nve1) — Phase 4 VXLAN-EVPN ──
    lines.extend(_render_nve(tree))

    # ── Footers (synthesised defaults) ──
    lines.append("line console")
    lines.append("line vty")
    lines.append(f"boot nxos bootflash:/nxos.{_version_token(tree)}.bin")

    return "\n".join(lines) + "\n"


def _derive_features(
    tree: CanonicalIntent, synth_svis: list | tuple = (),
) -> list[str]:
    """Return the sorted ``feature`` list the render must emit.

    NX-OS feature-gates are derived from the canonical-tree shape (not a
    canonical primitive — see ``03-canonical-mapping.md`` § 5): any SVI →
    ``interface-vlan``, any LAG → ``lacp``, a group written in a VRRP
    form → ``vrrp`` or ``vrrpv3``, by the version the switch is written
    to (:func:`_switch_vrrp_version`), and one written as HSRP → ``hsrp``
    (:func:`_writes_vrrp`), and
    any VXLAN VNI / L3VNI → ``nv overlay`` + ``vn-segment-vlan-based``.

    Args:
        tree: The tree being rendered.
        synth_svis: The SVIs written for VLAN records' addresses
            (:func:`synthesize_svis_from_vlan_l3`), which need
            ``interface-vlan`` as the tree's own do.

    Returns:
        The feature names, sorted.
    """
    features: set[str] = set()
    if any(_is_svi(i.name) for i in [*tree.interfaces, *synth_svis]):
        features.add("interface-vlan")
    # A tunnel interface is invalid on a real Nexus without ``feature
    # tunnel``.  Fire on EITHER the ``Tunnel`` name prefix (a bare ``interface
    # TunnelN`` whose canonical carries no tunnel_type) OR a GRE/IP-in-IP encap
    # (``tunnel_type`` set on an ``ianaift:tunnel`` interface).  The second arm
    # matches the same predicate the ``tunnel mode`` emitter uses, so a tunnel
    # whose canonical NAME does not start with "tunnel" (e.g. MikroTik
    # ``gre-tunnel1``) no longer emits ``tunnel mode gre ip`` without its
    # feature gate (HEAD-review Fid-F9).  It deliberately does NOT match
    # ``nve1`` — a VXLAN VTEP is ``interface_type=="ianaift:tunnel"`` but
    # carries no ``tunnel_type`` and is gated by ``feature nv overlay``.
    if any(
        i.name.lower().startswith("tunnel")
        or (i.tunnel_type and i.interface_type == "ianaift:tunnel")
        for i in tree.interfaces
    ):
        features.add("tunnel")
    if tree.lags:
        features.add("lacp")
    version = _switch_vrrp_version([*tree.interfaces, *synth_svis])
    if any(i.vrrp_groups and not _writes_vrrp(i, version) for i in tree.interfaces):
        features.add("hsrp")
    if any(_writes_vrrp(i, version) for i in tree.interfaces):
        features.add("vrrpv3" if version == 3 else "vrrp")
    if tree.vxlan_vnis or any(
        ri.l3_vni is not None for ri in tree.routing_instances
    ):
        features.add("nv overlay")
        features.add("vn-segment-vlan-based")
    return sorted(features)


def _is_svi(name: str) -> bool:
    return _port_names.classify_port_name(name).kind == "svi"


def _render_static_route(route) -> str:
    """Render one static route as ``ip route DEST/N GW [pref]`` (or
    ``ipv6 route`` for an IPv6 destination).

    ``destination`` is already CIDR (``X/N``).  Next-hop is the gateway
    IP, or the interface name for a directly-attached next-hop.  A
    non-zero ``metric`` re-emits as the trailing preference token.  NX-OS
    keys the address family off the keyword: an IPv6 destination must use
    ``ipv6 route`` (``ip route <v6>`` is invalid and rejected on commit).
    """
    nexthop = route.gateway or route.interface
    # Two-token next-hop ``<iface> <gateway>``: emit BOTH, interface first, per
    # the ``ip route <dest> <iface> <gateway>`` grammar — else a route carrying
    # both fields drops the interface (HEAD-review L1-9 render half).
    if route.interface and route.gateway:
        nexthop = f"{route.interface} {route.gateway}"
    keyword = "ipv6 route" if ":" in (route.destination or "") else "ip route"
    out = f"{keyword} {route.destination} {nexthop}".rstrip()
    if route.metric:
        out += f" {route.metric}"
    return out


def _derived_vni_vlans(tree: CanonicalIntent) -> list[str]:
    """A review line for each VNI whose VLAN the source does not state
    (:func:`~netcanon.migration.codecs._helpers.vni_vlan_not_stated`),
    which the VLAN stanzas below declare all the same."""
    return [
        f"! review: {why}"
        for x in tree.vxlan_vnis
        if (why := vni_vlan_not_stated(x))
    ]


def _local_user_lines(tree: CanonicalIntent) -> list[str]:
    """A line for each local user.  An account written in a role the
    source config defines has a comment line for the operator above
    it: the output does not define the role
    (:func:`netcanon.migration._roles.role_defined_line`)."""
    lines: list[str] = []
    defined = frozenset(tree.roles_defined)
    for user in tree.local_users:
        line = _render_local_user(user, tree.source_vendor)
        if not line.startswith("!") and (note := role_defined_line(
            user, tree.source_vendor, defined, "cisco_nxos", "exclamation",
        )):
            lines.append(note)
        lines.append(line)
    return lines


def _render_local_user(user, source_vendor: str = "") -> str:
    """Render a ``username <name> password <type> <hash> role <role>``.

    The secret goes through the shared :func:`is_migratable` gate first.
    This codec used to re-emit any value without a leading type digit as
    ``password 0 <value>`` — NX-OS's CLEARTEXT marker — so a foreign digest
    (a VyOS ``$6$``, an OPNsense bcrypt, a FortiGate ``ENC`` blob) became
    the literal password.  A secret NX-OS cannot consume now drops the
    account and leaves a review comment instead; a consumable one is
    re-tagged from :data:`_NXOS_PASSWORD_TYPE`.  ``role`` is emitted as it
    stands only from a tree read by the NX-OS parser, and otherwise
    derived from the privilege level (network-admin >= 15, else
    network-operator): another platform's role is a role NX-OS does
    not have (:mod:`netcanon.migration._roles`).
    """
    role = own_role(user, source_vendor, "cisco_nxos") or (
        "network-admin" if user.privilege_level >= 15 else "network-operator"
    )
    # Name, password and role are one word each on this line: a second
    # word of a password is read as the next keyword (`secret scrypt` sets
    # the password `secret`).  The account is left out whole rather than
    # altered.  Policy: :mod:`netcanon.migration._one_value`.
    # An account the source gives no password is a review line,
    # never the account without one.
    if user.remote_login is not None:
        return format_remote_login_comment(user, "exclamation", "Cisco NX-OS")
    if holds_no_secret(user.hashed_password):
        return format_empty_hash_comment(
            user.name, comment_syntax="exclamation", target_label="Cisco NX-OS",
        )
    payload = classify_hash(user.hashed_password)[1]
    # A secret this target cannot take at all is the hash gate's to
    # say (below); this asks only of one it would write.
    if splits(user.name) or splits(role) or (
        splits(payload)
        and is_migratable(user.hashed_password, "cisco_nxos")
    ):
        return "! " + left_out(f"username {user.name}", "Cisco NX-OS")
    algorithm, payload = classify_hash(user.hashed_password)
    if not is_migratable(user.hashed_password, "cisco_nxos"):
        return format_review_comment(
            user.name, algorithm,
            comment_syntax="exclamation", target_label="Cisco NX-OS",
        )
    htype = _NXOS_PASSWORD_TYPE[algorithm]
    return f"username {user.name} password {htype} {payload} role {role}"


def _render_snmp(snmp, source_vendor: str = "") -> list[str]:
    """Render NX-OS ``snmp-server`` lines (v2c community + v3 USM users).

    v3 privacy cipher denormalises canonical -> NX-OS (``aes128`` ->
    ``aes-128``); opaque keys re-emit verbatim with the ``localizedkey``
    keyword (the 10.x ``localizedV2key`` digest is not modelled —
    declared lossy).  ``engineID`` (colon-decimal) re-emits verbatim.
    """
    lines: list[str] = []
    # A community is one word: `snmp-server community public rw` is a
    # READ-WRITE community `public`.  One that holds white space is left
    # out, with every trap host that would carry it.  A read-only
    # community is the default (role ``network-operator``); a read-write
    # one is given the role the switch prints for ``rw``.
    for c in snmp.communities:
        if splits(c.community):
            lines.append("! " + left_out("an SNMP community", "Cisco NX-OS"))
        elif c.read_write:
            lines.append(
                f"snmp-server community {c.community} group network-admin",
            )
        else:
            lines.append(f"snmp-server community {c.community}")
    if snmp.location:
        lines.append(f"snmp-server location {snmp.location}")
    if snmp.contact:
        lines.append(f"snmp-server contact {snmp.contact}")
    # NX-OS needs `traps version 2c <community>`; a bare
    # `snmp-server host <ip>` is rejected AND silently discarded
    # the community.  Authentic corpus form:
    # `snmp-server host 10.1.1.1 traps version 2c networktocode`.
    # Where the tree holds no community the host is a comment line:
    # none is invented (`no_trap_community`).
    # Each host is sent its own community.  A second host of one
    # address, sent another community, is written under a doubt line:
    # no NX-OS page found says whether that line adds a receiver or
    # replaces the first (`second_host_line_doubted`).  A host sent
    # SNMPv3 notifications names its user (`traps version 3 {noauth |
    # auth | priv} <user>`), and is written only beside that user: the
    # hosts go here, and are made after the users (`_trap_host_lines`).
    hosts_at = len(lines)
    users_written: set[str] = set()
    for user in snmp.v3_users:
        # ⚠️ An SNMPv3 USM key is localised against the agent's OWN engine ID.
        # This render emitted whatever key it was handed and then appended
        # ``localizedkey``, which tells the Nexus "this digest is already mine"
        # — true only for an NX-OS source.  A foreign digest (Junos, VyOS), an
        # AOS-CX ciphertext blob or a FortiGate ``ENC`` value produced a v3 user
        # that commits clean and authenticates nobody.  A PASSPHRASE is the one
        # portable shape: emitted WITHOUT the keyword, NX-OS localises it
        # itself, so those now migrate correctly instead of being mislabelled.
        # Policy: :mod:`netcanon.migration._usm_keys`.
        if refuses_snmpv3_user(user, source_vendor):
            kind = user_usm_kind(user, source_vendor)
            lines.append(
                f"! snmpv3 user {user.name} -- review: a {kind} USM key is "
                f"bound to the source agent's engine ID and cannot be re-used "
                f"on NX-OS; re-create this user and re-key it on the target"
            )
            continue
        # Name, group and both passphrases are one word each here.
        if any(
            splits(v) for v in (
                user.name, user.group, user.auth_passphrase,
                user.priv_passphrase,
            )
        ):
            lines.append(
                "! " + left_out(f"snmpv3 user {user.name}", "Cisco NX-OS")
            )
            continue
        # A protocol NX-OS has no keyword for is said in place of the user:
        # written with another, the user matches no manager (3DES and
        # AES-192 used to be written as keywords NX-OS refuses).
        lacked = protocols_lacked(user, _SNMPV3_AUTH, _SNMPV3_PRIV)
        if lacked:
            lines.append("! " + review_line(
                f"snmpv3 user {user.name}",
                f"Cisco NX-OS has no {' and no '.join(lacked)}, and a user "
                f"written with another would not match its manager; "
                f"re-create this user on the target",
            ))
            continue
        # AES-256 with a hash too short for the key: how NX-OS extends it
        # is not established, so a source that names its method is
        # written with a line that asks for a check.
        fit = aes_key_fit(user, source_vendor, "cisco_nxos", "Cisco NX-OS")
        if fit.refused:
            lines.append("! " + fit.refused)
            continue
        if fit.doubted:
            lines.append("! " + fit.doubted)
        # One keyword covers the whole line, so it must describe the least
        # portable key the user carries.
        localised = user_usm_kind(user, source_vendor) != PLAINTEXT
        # The group is a role.  Where the tree states what the source's
        # group grants, the user is written in the role built in for
        # that; where it does not, a group named as a built-in role
        # would give the user the role's access, which nothing says the
        # source's group gave, and another is a role this output does
        # not declare.  A user with no group is written with no role, as
        # the source wrote it: from NX-OS that is what the source had,
        # and from another platform the user has the role NX-OS gives a
        # user of none, which nothing says the source gave, and a line
        # says so.
        role = _V3_ACCESS_ROLE.get(user.group_access, user.group)
        if not v3_grant_stated(user) and user.group in _V3_ACCESS_ROLE.values():
            lines.append("! " + review_line(
                f"snmpv3 user {user.name}",
                f"its group is named {user.group}, a role NX-OS has built "
                f"in, and the source states no grant of the group that the "
                f"tree can carry, or that it grants no access: written in "
                f"it, the user would have the role's access; re-create this "
                f"user in a role on the target",
            ))
            continue
        if user.group and not v3_grant_stated(user):
            lines.append("! " + v3_group_not_declared(
                user, user.group, "Cisco NX-OS", no_entry_is_no_access=False,
            ))
        elif not user.group and source_vendor != "cisco_nxos":
            lines.append("! " + review_line(
                f"snmpv3 user {user.name}",
                "the source states no group for it, and this output writes "
                "it in no role, so it has the role NX-OS gives such a user; "
                "put it in a role on NX-OS with what the user may read",
            ))
        line = f"snmp-server user {user.name}"
        if role:
            line += f" {role}"
        if user.auth_protocol:
            auth = _SNMPV3_AUTH[user.auth_protocol.lower()]
            line += f" auth {auth} {user.auth_passphrase}"
            # Emit ``priv`` whenever a privacy passphrase is set — gating on
            # ``priv_protocol`` instead would DROP the key for the bare
            # ``priv <key>`` (no explicit cipher) form, whose canonical
            # ``priv_protocol`` is empty.  The cipher token is emitted only
            # when present (``priv aes-128 <key>``); absent it round-trips
            # the bare form (``priv <key>``), whose cipher is the device's
            # default -- DES before 10.1(1), AES-128 for a user made from it
            # (see the parser's ``_SNMP_V3_USER_RE``).  Only an NX-OS source
            # reaches here so: from another platform such a user is said in
            # place of the user (``_usm_keys.unstated_cipher``).
            if user.priv_passphrase:
                if user.priv_protocol:
                    priv = _SNMPV3_PRIV[fit.protocol]
                    line += f" priv {priv} {user.priv_passphrase}"
                else:
                    line += f" priv {user.priv_passphrase}"
            # Claim the key is pre-localised only when it actually is.  A
            # passphrase carrying this keyword is stored as a digest, and
            # authentication then fails on the target.
            if localised:
                line += " localizedkey"
        if user.engine_id:
            line += f" engineID {user.engine_id}"
        lines.append(line)
        users_written.add(user.name)
    lines[hosts_at:hosts_at] = _trap_host_lines(snmp, users_written)
    return lines


#: The role NX-OS has built in for what an SNMPv3 user's group grants
#: (``group_access``): the group of an ``snmp-server user`` line is a
#: role, ``network-admin`` reads and writes the whole device, and
#: ``network-operator`` reads it (the parser's ``_V3_ROLE_ACCESS``).
_V3_ACCESS_ROLE = {"read-write": "network-admin", "read": "network-operator"}


def _trap_host_lines(snmp, users_written: set[str]) -> list[str]:
    """The ``snmp-server host`` lines of *snmp*'s trap hosts.

    Args:
        snmp: The tree's SNMP block.
        users_written: The v3 users the output writes, by name: a host
            sent SNMPv3 notifications as another is a comment line
            (:func:`v3_trap_user_not_written`).
    """
    lines: list[str] = []
    written: dict[str, set[str]] = {}
    for host in snmp.trap_hosts:
        # A host sent informs is `informs` after its address, in its
        # line and in any review line that stands for it.
        where = f"snmp-server host {host.address}" + (
            " informs" if host.notification == "inform" else ""
        )
        if host.v3_user:
            if host.v3_user not in users_written:
                lines.append(v3_trap_user_not_written("!", where, host.v3_user))
                continue
            sent = v3_trap_host_words(host)
        else:
            community = snmp.community_of(host)
            if splits(community):
                lines.append("! " + left_out(where, "Cisco NX-OS"))
                continue
            if not community:
                lines.append(no_trap_community("!", where))
                continue
            sent = f"version 2c {community}"
        # `{informs | traps}`: `informs` is in `where`.
        if host.notification != "inform":
            sent = f"traps {sent}"
        before = written.setdefault(host.address, set())
        if before and sent not in before:
            lines.append(second_host_line_doubted("!", where, "Cisco NX-OS"))
        before.add(sent)
        lines.append(f"{where} {sent}")
    return lines


def _render_vrf_context(ri: CanonicalRoutingInstance, routes=None) -> list[str]:
    """Render a ``vrf context <name>`` block.

    Emits ``description``, ``vni`` (the Phase-4 L3VNI for symmetric IRB),
    ``rd`` (the ``auto`` sentinel re-emits verbatim), an ``address-family
    ipv4 unicast`` sub-block with ``route-target`` lines (the compact
    ``both <rt>`` form when an RT is in both import + export), and any
    per-VRF static routes nested inside the block.  The source's ``evpn``
    address-family discriminator is NOT re-emitted (declared lossy — the
    RT survives, the L2VPN-EVPN scope reverts to IPv4 unicast).
    """
    said = written_as_a_vrf_said(ri, f"vrf context {ri.name}", with_targets=True)
    block = [f"! review: {said}"] if said else []
    block.append(f"vrf context {ri.name}")
    if ri.description:
        block.append(f"  description {ri.description}")
    if ri.l3_vni is not None:
        block.append(f"  vni {ri.l3_vni}")
    if ri.route_distinguisher:
        block.append(f"  rd {ri.route_distinguisher}")
    rt_lines = _render_route_targets(ri.rt_imports, ri.rt_exports)
    if rt_lines:
        block.append("  address-family ipv4 unicast")
        block.extend(rt_lines)
    for route in routes or []:
        block.append(f"  {_render_static_route(route)}")
    return block


def _render_route_targets(imports: list, exports: list) -> list[str]:
    """Return ``route-target`` lines for an ``address-family`` sub-block.

    An RT present in BOTH import + export collapses to the compact
    ``route-target both <rt>`` form (matching how operators write it and
    how :func:`parse._parse_routing_instances` re-expands it); the
    import-only and export-only remainders follow.  Lines are indented
    four spaces (nested under ``address-family ipv4 unicast``).
    """
    exported, imported = set(exports), set(imports)
    both = [rt for rt in imports if rt in exported]
    imp_only = [rt for rt in imports if rt not in exported]
    exp_only = [rt for rt in exports if rt not in imported]
    lines: list[str] = []
    for rt in both:
        lines.append(f"    route-target both {rt}")
    for rt in imp_only:
        lines.append(f"    route-target import {rt}")
    for rt in exp_only:
        lines.append(f"    route-target export {rt}")
    return lines


def _render_nve(tree: CanonicalIntent) -> list[str]:
    """Render the ``interface nve1`` VTEP stanza from VXLAN + L3VNI data.

    NX-OS uses exactly one VTEP (``nve1``).  L2 VNIs come from
    ``tree.vxlan_vnis`` (one ``member vni <vni>`` each, joined to a VLAN
    via the ``vlan N / vn-segment`` lines rendered earlier); L3VNIs come
    from ``routing_instances[].l3_vni`` (``member vni <l3vni>
    associate-vrf``).  ``source-interface`` is the switch-level VTEP
    source (broadcast across every CanonicalVxlan record); when no record
    states one, none is written and a review line stands where it would
    go (``no_vtep_source``).  ``host-reachability protocol bgp`` is
    the constant modern BGP-EVPN head-end default.  Per-VNI flooding is
    emitted from the canonical record: ``mcast-group`` (multicast
    flood-and-learn) when set, else a ``ingress-replication protocol
    static`` / ``peer-ip`` block when ``flood_list`` is set (static
    head-end replication), else ``ingress-replication protocol bgp``
    (head-end replication to the VTEPs that BGP names, which on NX-OS is
    a statement of its own: Cisco's guide has the command enable it for
    the VNI, so a bare ``member vni`` does not say it).  Where an NX-OS
    source states no way for a VNI, neither does the output; where it
    states one in a form the parser does not read, a review line says
    so.  A VLAN's VNI that is a VRF's L3 VNI is that alone
    (``associate-vrf``): NX-OS puts the ``vn-segment`` of an L3 VNI on a
    VLAN of its own, which extends no VLAN.  The per-VNI
    ``suppress-arp`` sub-flag is not
    modelled (declared lossy).  Returns an empty list when the switch
    carries no overlay.
    """
    l3_vnis = sorted(
        ri.l3_vni for ri in tree.routing_instances if ri.l3_vni is not None
    )
    routed = set(l3_vnis)
    if not tree.vxlan_vnis and not l3_vnis:
        return []
    source_iface = next(
        (x.source_interface for x in tree.vxlan_vnis if x.source_interface), "",
    )
    block = [
        "interface nve1",
        "  no shutdown",
        "  host-reachability protocol bgp",
        f"  source-interface {source_iface}" if source_iface
        else no_vtep_source(
            "  ", "source-interface", vtep_source_address_of(tree.vxlan_vnis),
        ),
    ]
    for v in sorted(tree.vxlan_vnis, key=lambda x: x.vni):
        if v.vni in routed:
            why = replication_of_an_l3_vni(v)
            if why:
                block.append(f"  ! review: {why}")
            continue
        block.append(f"  member vni {v.vni}")
        if v.mcast_group:
            block.append(f"    mcast-group {v.mcast_group}")
        elif v.flood_list:
            block.append("    ingress-replication protocol static")
            for peer in v.flood_list:
                block.append(f"      peer-ip {peer}")
        elif not v._replication_unknown:
            block.append("    ingress-replication protocol bgp")
        elif v._replication_unknown == "not read":
            block.append(f"    ! review: {replication_not_known(v)}")
    for l3 in l3_vnis:
        block.append(f"  member vni {l3} associate-vrf")
    return block


#: "Only the mgmt 0 interface can be in the management VRF", and that port
#: can be in no other (Cisco, *Nexus 9000 Series NX-OS Unicast Routing
#: Configuration Guide*, 9.x, "Management VRF").
_MANAGEMENT_VRFS = ManagementVrfs(
    "NX-OS", lambda name: _port_names.classify_port_name(name).kind == "mgmt",
    closed={"management": "by Cisco's guide"}, own="management", alone="by Cisco's guide",
    moves=True,
)


def _in_the_management_vrf(iface: CanonicalInterface, moved_from: str) -> list[str]:
    """The review line of an interface that is in the management port's
    VRF and is not that port, or that is the port and is in another, or
    was in the source (*moved_from*; :data:`_MANAGEMENT_VRFS`)."""
    said = _MANAGEMENT_VRFS.says(iface, moved_from=moved_from)
    return [f"  ! review: {said}"] if said else []


def _is_a_port(name: str) -> bool:
    """Whether *name* is an NX-OS port or port channel, which a config
    says is routed: not a sub-interface, ``mgmt0`` or a loopback."""
    return "." not in name and _port_names.classify_port_name(name).kind in (
        "physical", "lag",
    )


def _render_switchport_lines(
    iface, may_review: bool = False, units: PortsOfUnits | None = None,
) -> list[str]:
    """The L2 switchport config lines for an interface (empty for the
    inherently-L3 kinds: SVI / loopback / mgmt / VTEP / tunnel).

    *may_review*: the output does not say ``vlan dot1q tag native``,
    and no record of this interface has a native VLAN
    (:func:`.._helpers.native_vlan_stated`), so a trunk that carries no
    VLAN untagged and whose list holds VLAN 1 is given a review line.

    Extracted from ``_render_interface`` to keep it under the cyclomatic-
    complexity gate.  Physical, LAG, and unknown cross-vendor names default
    to L2 on NX-OS, so a routed one gets an explicit ``no switchport``:
    one with an address, and of *units* one that carries sub-interfaces
    or that the source says is routed, and the members of a routed port
    channel (:func:`.._routed_ports.with_members`).
    """
    # A tunnel is asked for by its name: the classifier has no such kind,
    # so up to 0.8.2 a tunnel with an address was given ``no switchport``.
    kind = _port_names.classify_port_name(iface.name).kind
    if kind in ("svi", "loopback", "mgmt", "vtep") or is_a_numbered_tunnel(iface.name):
        return []
    out: list[str] = []
    if iface.switchport_mode == "access":
        if iface.access_vlan is not None:
            out.append(f"  switchport access vlan {iface.access_vlan}")
        else:
            out.append("  switchport mode access")
    elif iface.switchport_mode == "trunk":
        out.append("  switchport mode trunk")
        # No native line for VLAN 1 on a trunk whose list holds it:
        # that is the platform's default, and no real capture prints
        # the line.  A native VLAN the list leaves out is written
        # whatever its id (stated, and not carried).
        native_vlan = switchport_trunk_native_value(
            "cisco_nxos", iface.trunk_allowed_vlans, iface.trunk_native_vlan,
        )
        if native_vlan is not None:
            out.append(f"  switchport trunk native vlan {native_vlan}")
        elif may_review and wants_no_untagged_vlan(
            "cisco_nxos", iface.trunk_allowed_vlans, iface.trunk_native_vlan,
        ):
            out.append("  ! review: " + review(
                _NO_UNTAGGED_REVIEW, f"interface {iface.name}",
            ))
        # The list means what it says.  No VLAN is ``none``.  Every
        # VLAN is no line at all: it is the default and what the
        # device prints, and ``1-4094`` names the ids NX-OS keeps for
        # itself, which it does not take in a list.  Any other list is
        # written as ranges.
        vlist = switchport_trunk_allowed_value(
            "cisco_nxos", iface.trunk_allowed_vlans, coalesce=True,
        )
        if vlist is not None:
            out.append(f"  switchport trunk allowed vlan {vlist}")
        # An access line on a trunk: NX-OS keeps it without acting on
        # it, and so does the output.  Up to 0.8.2 it was dropped.
        out.extend(kept_access_line(iface.access_vlan, indent="  "))
    elif iface.switchport_mode == "dot1q-tunnel":
        # A Q-in-Q port: its access VLAN is its outer VLAN.
        out.append("  switchport mode dot1q-tunnel")
        if iface.access_vlan is not None:
            out.append(f"  switchport access vlan {iface.access_vlan}")
    elif a_mode_not_written("cisco_nxos", iface.switchport_mode):
        out.append("  ! review: " + mode_not_written_review("NX-OS", iface))
    elif (
        iface.ipv4_addresses or iface.ipv6_addresses
        or iface.dhcp_client or iface.dhcp_client_v6
        or (iface.vrf and iface._no_switchport and _is_a_port(iface.name))
    ):
        # Routed physical / LAG port — state the L3 intent explicitly.
        # A DHCP client is routed as well, and so is a port with an IPv6
        # client: up to 0.9.0 it came out switched.  And so is the stanza
        # that has the VRF of a port another stanza has as switched.
        out.append("  no switchport")
        return out
    elif units and iface.name.lower() in (
        units.members if iface.lag_member_of else units.routed
    ):
        out.append("  no switchport")
    if iface.switchport_mode != "trunk":
        # Trunk lines on a port that is not a trunk: NX-OS keeps them
        # without acting on them, and so does the output.
        out.extend(kept_trunk_lines(
            iface.trunk_allowed_vlans, iface.trunk_native_vlan,
            indent="  ", coalesce=True,
            as_a_trunk=its_list_is_a_trunks(iface.switchport_mode),
        ))
    return out


def _render_interface(
    iface, lag_mode_by_name: dict, may_review: bool = False, dhcp_room: bool = True,
    vrrp_version: int = 2, units: PortsOfUnits | None = None,
    ahead: Iterable[str] = (), managed: Iterable[str] = (),
) -> list[str]:
    """Render one interface stanza (*may_review* and *units*, the ports
    that sub-interfaces stand on: see :func:`_render_switchport_lines`;
    *dhcp_room*: see :func:`_dhcp_client_lines`; *vrrp_version*: the
    VRRP version the switch is written to,
    :func:`_switch_vrrp_version`; *ahead*: the lines ahead of its
    addresses, :func:`_two_vrfs_lines` and :func:`_ipv6_client_lines`;
    *managed*: the line ahead of its VRF where that is the management
    port's, :func:`_in_the_management_vrf`).

    Switchport handling is kind-aware: only physical / LAG ports take
    ``switchport`` config.  A routed physical/LAG port (no switchport
    mode but carrying an IP or sub-interfaces) gets an explicit ``no switchport`` — NX-OS
    defaults those ports to L2, so the routed intent must be stated.
    SVIs / loopbacks / mgmt0 are inherently L3 and emit no switchport
    line.  ``no switchport`` and ``vrf member`` precede ``ip address``
    (NX-OS rejects an IP on an L2 port and wipes it on a VRF change).
    """
    block = [f"interface {iface.name}"]
    if iface.description:
        block.append(f"  description {iface.description}")
    if not iface.enabled:
        block.append("  shutdown")
    else:
        block.append("  no shutdown")
    # One MTU here: the IP MTU where the tree states no payload.
    mtu = one_mtu_written(iface)
    if mtu is not None:
        block.append(f"  mtu {mtu}")

    block.extend(_tunnel_mode_lines(iface))

    block.extend(_render_switchport_lines(iface, may_review, units))
    block.extend(on_a_switched_port(iface, units, indent="  "))

    block.extend(managed)
    if iface.vrf:
        block.append(f"  vrf member {iface.vrf}")
    # GAP 7: routed sub-interface 802.1Q tag (lowercase dot1q on NX-OS).
    if iface.dot1q_vlan is not None:
        block.append(f"  encapsulation dot1q {iface.dot1q_vlan}")
    block.extend(ahead)
    for addr in iface.ipv4_addresses:
        line = f"  ip address {addr.ip}/{addr.prefix_length}"
        if addr.is_secondary:
            line += " secondary"
        block.append(line)
    block.extend(_dhcp_client_lines(iface, dhcp_room))
    # ── Distributed Anycast Gateway per-SVI marker ──
    # The primary IP IS the distributed gateway (virtual_gateway_address
    # == ip — the DAG / SD-Access mirror shape), so emit the per-SVI
    # `fabric forwarding mode anycast-gateway` line once.  A cross-vendor
    # source whose virtual_gateway_address differs from the IP (Junos /
    # Arista VARP separate VIP) has no DAG equivalent and is skipped.
    if any(
        a.virtual_gateway_address and a.virtual_gateway_address == a.ip
        for a in iface.ipv4_addresses
    ):
        block.append("  fabric forwarding mode anycast-gateway")
    # A link-local address has a line of its own on NX-OS, with no prefix
    # length (Cisco's "I Commands", 10.1(x)).  Up to 0.8.2 it was written
    # as a global one, ``ipv6 address fe80::1/64``.
    block.extend(
        f"  ! review: {said}" for said in link_local_length_reviews("NX-OS", iface)
    )
    for addr in iface.ipv6_addresses:
        block.append(
            f"  ipv6 link-local {addr.ip}" if addr.scope == "link-local"
            else f"  ipv6 address {addr.ip}/{addr.prefix_length}"
        )
    block.extend(_tunnel_end_lines(iface))

    # ── First-hop groups ── an interface whose groups are each a VRRP
    # group NX-OS's VRRP forms hold is written in the form of the
    # switch's version (:func:`_writes_vrrp`, :func:`_vrrp_lines`).  Any other
    # interface's groups are written as NX-OS ``hsrp`` blocks, and a
    # group of another protocol says so, and why, in a review line
    # (:func:`.._helpers.written_as_another_protocol`): HSRP does not
    # peer with VRRP or CARP.
    if _writes_vrrp(iface, vrrp_version):
        for group in iface.vrrp_groups:
            block.extend(_vrrp_lines(iface.name, group, vrrp_version))
        hsrp_groups = []
    else:
        hsrp_groups = iface.vrrp_groups
    # "HSRP version 1 supports group numbers from 0 to 255" (Cisco's
    # Nexus HSRP guide), so a group above it needs ``hsrp version 2``,
    # a statement of the interface, which is written as well where a
    # group holds it (``hsrp_version``: version 1 and version 2 routers
    # of one group do not talk); and a second address of a group is
    # a ``secondary`` one -- ``ip <address>`` again sets the group's
    # one primary address.
    if any(
        g.hsrp_version == 2 or g.group_id > V1_GROUP_MAX
        for g in hsrp_groups
    ):
        block.append("  hsrp version 2")
    for group in hsrp_groups:
        block.append(f"  hsrp {group.group_id}")
        said = written_as_another_protocol(
            group, "hsrp", f"interface {iface.name}, hsrp {group.group_id}",
            _no_vrrp_form(group, vrrp_version) or _ONE_PROTOCOL_AN_INTERFACE,
        )
        if said:
            block.append(f"    ! review: {said}")
        for idx, vip in enumerate(group.virtual_ips):
            block.append(f"    ip {vip}" + (" secondary" if idx else ""))
        if group.priority != 100:
            block.append(f"    priority {group.priority}")
        if group.preempt:
            block.append("    preempt")
        if group.authentication:
            scheme, _, key = group.authentication.partition(":")
            if scheme in ("md5", "plain") and splits(key):
                # The key is one word; the group is kept without it.
                block.append(
                    "    ! " + left_out(
                        f"hsrp {group.group_id} authentication", "Cisco NX-OS",
                    )
                )
            elif scheme == "md5" and key:
                # ``key-string {0 | 7} <text>`` (the Nexus HSRP guide):
                # the key is written as typed, type 0.
                block.append(f"    authentication md5 key-string 0 {key}")
            elif scheme == "plain" and key:
                block.append(f"    authentication text {key}")
            else:
                # The value is a secret: the line says where, never what.
                block.append(
                    f"    ! hsrp {group.group_id} authentication -- review: "
                    + review(
                        why_not_written(group.authentication, "NX-OS"),
                        f"interface {iface.name}, hsrp {group.group_id} "
                        f"authentication",
                    )
                )
        block.extend(_ipv6_virtual_addresses_left_out(iface.name, group))

    if iface.lag_member_of:
        m = re.search(r"(?<!\d)(\d+)\s*$", iface.lag_member_of)
        if m:
            canonical = lag_mode_by_name.get(iface.lag_member_of, "active")
            mode = _CANON_TO_NXOS_LAG_MODE.get(canonical, "active")
            block.append(f"  channel-group {m.group(1)} mode {mode}")
            if canonical == ACTIVE_BACKUP:
                block.append(
                    f"  ! {active_backup_review(f'port-channel{m.group(1)}')}"
                )
    return block


def _takes_a_dhcp_client(iface) -> bool:
    """Whether NX-OS takes a DHCP client on *iface*'s kind of interface."""
    return _port_names.classify_port_name(iface.name).kind in _TAKES_A_DHCP_CLIENT


def _dhcp_clients_past_the_limit(interfaces: list) -> set[str]:
    """The names of the interfaces whose ``ip address dhcp`` would be
    written past the tenth, in the order the output writes them."""
    written = [
        i.name for i in interfaces
        if i.dhcp_client and not i.ipv4_addresses and _takes_a_dhcp_client(i)
    ]
    return set(written[_DHCP_CLIENTS_A_SWITCH_TAKES:])


def _ipv6_clients_past_the_limit(interfaces: list, static_v6: Collection[str]) -> set[str]:
    """The same for ``ipv6 address dhcp``; *static_v6* holds the names, in
    lower case, of the interfaces that state an IPv6 address."""
    written = [
        i.name for i in interfaces
        if i.dhcp_client_v6 == "dhcp6" and i.name.lower() not in static_v6
        and _takes_a_dhcp_client(i)
    ]
    return set(written[_DHCP_CLIENTS_A_SWITCH_TAKES:])


def _tunnel_mode_lines(iface) -> list[str]:
    """A tunnel's mode line, or the review line that stands for it.

    NX-OS spells GRE ``tunnel mode gre ip`` and IP-in-IP ``tunnel mode
    ipip``.  Only gre/ipip have a clean NX-OS interface-encap
    equivalent; ipsec/vxlan/eoip carry no such line (declared lossy on
    /interfaces/interface/tunnel-type).  A tunnel written with no mode
    line is GRE on the switch ("GRE mode is the default tunnel
    mode."), so one of such a kind, or of no kind in the tree, is GRE
    there: a review line says so.  An ``nve`` interface is a tunnel of
    another sort, and has none.

    Returns:
        The lines of the stanza, none for an interface that is not a
        tunnel.
    """
    if iface.interface_type != "ianaift:tunnel":
        return []
    kind = iface.tunnel_type.lower()
    if kind == "gre":
        return ["  tunnel mode gre ip"]
    if kind == "ipip":
        return ["  tunnel mode ipip"]
    if not is_a_numbered_tunnel(iface.name):
        return []
    return ["  ! review: " + review(
        tunnel_written_as_gre(kind, "NX-OS"), f"interface {iface.name}",
    )]


def _dhcp_client_lines(iface, room: bool) -> list[str]:
    """``ip address dhcp`` where *iface* takes its IPv4 address from a
    DHCP server and NX-OS takes a client there, or the review line that
    says why it is not written: beside a static address, on a kind of
    interface NX-OS takes none on, or past the tenth (*room* is False).

    Up to 0.8.2 the codec wrote no client, and the interface came out
    with no address (its matrix declared the path).
    """
    if not iface.dhcp_client:
        return []
    if iface.ipv4_addresses:
        text = _DHCP_BESIDE_AN_ADDRESS_REVIEW
    elif not _takes_a_dhcp_client(iface):
        text = _DHCP_ON_THIS_INTERFACE_REVIEW
    elif not room:
        text = _DHCP_PAST_THE_LIMIT_REVIEW
    else:
        return ["  ip address dhcp"]
    return ["  ! review: " + review(text, f"interface {iface.name}")]


def _ipv6_client_lines(iface, beside: bool, room: bool) -> list[str]:
    """The lines of the DHCPv6 client *iface* is, or the review line that
    says why they are not written, as :func:`_dhcp_client_lines` does for
    IPv4.  *beside* is whether the interface states an IPv6 address; a
    link-local one counts, since the client's own first line says that the
    switch makes that address.  A client NX-OS has no line for is the
    pipeline's to say (``CiscoNXOSCodec.clients_left_out``)."""
    if iface.dhcp_client_v6 != "dhcp6":
        return []
    if beside:
        text = ipv6_client_beside_an_address("dhcp6", "ipv6 address dhcp")
    elif not _takes_a_dhcp_client(iface):
        text = _DHCPV6_ON_THIS_INTERFACE_REVIEW
    elif not room:
        text = _DHCPV6_PAST_THE_LIMIT_REVIEW
    else:
        return list(_IPV6_CLIENT_LINES)
    return ["  ! review: " + review(text, f"interface {iface.name}")]


#: Why a VRRP group the ``vrrp`` form holds is written as HSRP all the
#: same: another group of its interface is written as HSRP, and Cisco's
#: guidelines for VRRP say "Do not configure more than one first-hop
#: redundancy protocol on the same interface." (10.6(x)).
_ONE_PROTOCOL_AN_INTERFACE = (
    "another group of this interface is written as HSRP, and NX-OS takes "
    "one first-hop redundancy protocol on an interface"
)

#: What the review line of a group whose source states no VRRP version
#: says (``vrrp_version`` None), on a switch written to version 2.
_NO_VERSION_STATED = (
    "the source states no VRRP version for the group; it is written in "
    "NX-OS's vrrp form, which is VRRP version 2, and a router of the group "
    "that runs version 3 does not peer with it -- check the version the "
    "group's other routers run"
)

#: The same, on a switch written to version 3.
_NO_VERSION_STATED_V3 = (
    "the source states no VRRP version for the group; it is written in "
    "NX-OS's vrrpv3 form, which is VRRP version 3, as most of the groups "
    "here state, and a router of the group that runs version 2 does not "
    "peer with it -- check the version the group's other routers run"
)


def _switch_vrrp_version(interfaces) -> int:
    """The VRRP version the output sets the switch to: the version most
    of the groups written in a VRRP form state (``vrrp_version``), 3
    where as many state 2 as 3, and 2 where none states one.

    NX-OS runs one version at a time: "When VRRPv3 is in use, VRRPv2 is
    unavailable; you must disable any VRRPv2 configuration before
    configuring VRRPv3" (Cisco's Nexus 9000 NX-OS Unicast Routing
    Configuration Guide, Release 10.6(x), "Configure VRRPv3").  A group
    whose source states the other version is written in the switch's
    form, under a review line that says so (:func:`_vrrp_lines`); a
    group that states none is written so too, under the line of
    :data:`_NO_VERSION_STATED` or :data:`_NO_VERSION_STATED_V3`.  The
    rule is OS10's, which has one version for the whole switch as well.
    Only the groups of an interface the version 3 form holds count
    (:func:`_writes_vrrp`): one written as HSRP runs no VRRP.  That form
    holds every group the version 2 form does, and a group with an IPv6
    virtual address too, which is written as HSRP where the switch is
    still written to version 2.
    """
    stated = [
        group.vrrp_version for iface in interfaces if _writes_vrrp(iface, 3)
        for group in iface.vrrp_groups if group.vrrp_version is not None
    ]
    if not stated:
        return 2
    return max((stated.count(version), version) for version in set(stated))[1]


def _no_vrrp_form(group: CanonicalVRRPGroup, version: int) -> str:
    """Why NX-OS's VRRP form of *version*, the switch's
    (:func:`_switch_vrrp_version`), does not hold *group*; ``""`` where
    it does.

    The forms are VRRP version 2 (``feature vrrp``, "the VRRPv2
    configuration" of Cisco's guide, Release 10.1(x)) and version 3
    (``feature vrrpv3``, ``vrrpv3 <1-255> address-family ipv4`` and
    ``... ipv6``, 10.6(x)): a group numbered 1 to 255.  A group with an
    IPv6 virtual address is held by version 3 alone -- version 2 takes
    none -- and only where one of its IPv6 addresses is link-local:
    "link local is the primary address" (Cisco's NX-API REST SDK
    guide, Release 10.6(x), "Configuring VRRPv3"), and no page of
    Cisco's read says NX-OS makes one up, so none is made up here.
    CARP is no protocol of NX-OS.  An HSRP
    group is not a VRRP group, and has a reason too: it is written as
    HSRP, under no line (:func:`.._helpers.written_as_another_protocol`
    says nothing of a group of its own protocol).  Whether the group
    runs version 2 or 3 is no reason: the switch's version decides its
    form (:func:`_switch_vrrp_version`).
    """
    mode = group.mode or "vrrp"
    if mode != "vrrp":
        return f"NX-OS has no {mode.upper()}" if mode != "hsrp" else "an HSRP group"
    if group.virtual_ipv6s and version != 3:
        return (
            "NX-OS's vrrp group, which is VRRP version 2, takes no IPv6 "
            "virtual address, and the switch is written to version 2"
        )
    if group.virtual_ipv6s and not any(_is_link_local_v6(a) for a in group.virtual_ipv6s):
        return (
            "NX-OS's vrrpv3 group of IPv6 addresses takes a link-local "
            "address as its primary -- Cisco's NX-API REST guide, "
            "10.6(x): link local is the primary address -- and none of "
            "the group's IPv6 virtual addresses is link-local"
        )
    if group.group_id not in _vrrp.GROUP_IDS:
        return "NX-OS numbers a VRRP group from 1 to 255"
    return ""


def _writes_vrrp(iface, version: int) -> bool:
    """Whether the groups of *iface* are written in the VRRP form of
    *version*: it has some, and the form holds each
    (:func:`_no_vrrp_form`).

    One protocol an interface: where one group is written as HSRP, each
    is ("Do not configure more than one first-hop redundancy protocol on
    the same interface", Cisco's guidelines for VRRP, 10.6(x)), and each
    VRRP group says why in its review line.
    """
    return bool(iface.vrrp_groups) and not any(
        _no_vrrp_form(group, version) for group in iface.vrrp_groups
    )


def _vrrp_lines(name: str, group: CanonicalVRRPGroup, version: int = 2) -> list[str]:
    """The block of *group*, a group of interface *name* that NX-OS's
    VRRP forms hold, in the form of *version*, the switch's
    (:func:`_switch_vrrp_version`): the ``vrrp`` block below, or the
    ``vrrpv3`` one (:func:`_vrrpv3_lines`).  A group whose source states
    the other version says so in a review line, which holds the job.

    The ``vrrp <group>`` block's statements are in the order of Cisco's
    example (Release 10.6(x),
    "Configure VRRP"): ``priority``, ``authentication text``,
    ``advertisement-interval``, ``address``, ``no shutdown`` -- a group
    "is disabled by default" (10.1(x)).  Each is written only where it
    is not the default ("Priority 100", "Preemption Enabled",
    "Advertisement interval 1 second", "No authentication").  What the
    form does not take is said, and not written:

    * a group whose source states no version, or version 3: it is
      written as version 2, which the source's other routers may not
      run;
    * a priority of 0 or 255: NX-OS takes 1 to 254;
    * an MD5 key: "VRRP supports two authentication functions: no
      authentication and plain text authentication" (10.6(x));
    * an interval past 255 seconds;
    * a virtual address after the first: "You can configure one virtual
      IPv4 address for a VRRP group" (10.6(x)).

    A tracked interface, a virtual MAC and a description are not
    written, as for an HSRP group (the capability matrix declares them).
    """
    if version == 3:
        return _vrrpv3_lines(name, group)
    where = f"interface {name}, vrrp {group.group_id}"
    block = [f"  vrrp {group.group_id}"]
    if group.vrrp_version is None:
        block.append("    ! review: " + review(_NO_VERSION_STATED, where))
    elif group.vrrp_version != 2:
        block.append("    ! review: " + review(_other_version(group.vrrp_version, 2), where))
    if group.priority != 100:
        if group.priority in _vrrp.PRIORITIES:
            block.append(f"    priority {group.priority}")
        else:
            block.append("    ! review: " + review(
                f"priority {group.priority} is not written: NX-OS takes a "
                f"VRRP priority from 1 to 254, and the group has the "
                f"default, 100",
                where,
            ))
    if not group.preempt:
        block.append("    no preempt")
    if group.authentication:
        scheme, _, key = group.authentication.partition(":")
        if scheme == "md5" and key:
            # The value is a secret: the line says where, never what.
            block.append("    ! review: " + review(
                "the group's MD5 key is not written: NX-OS authenticates a "
                "VRRP group by a text key alone, and the group is written "
                "with no key",
                where,
            ))
        elif scheme == "plain" and splits(key):
            # The key is one word; the group is kept without it.
            block.append(
                "    ! " + left_out(
                    f"vrrp {group.group_id} authentication", "Cisco NX-OS",
                )
            )
        elif scheme == "plain" and key:
            block.append(f"    authentication text {key}")
        else:
            block.append(
                f"    ! vrrp {group.group_id} authentication -- review: "
                + review(
                    why_not_written(group.authentication, "NX-OS"),
                    f"{where} authentication",
                )
            )
    if group.advertisement_interval != 1:
        if group.advertisement_interval in _vrrp.INTERVALS:
            block.append(
                f"    advertisement-interval {group.advertisement_interval}"
            )
        else:
            block.append("    ! review: " + review(
                f"an advertisement interval of "
                f"{group.advertisement_interval} seconds is not written: "
                f"NX-OS takes 1 to 255, and the group has the default, 1",
                where,
            ))
    if group.virtual_ips:
        block.append(f"    address {group.virtual_ips[0]}")
    if len(group.virtual_ips) > 1:
        block.append("    ! review: " + review(
            f"the virtual addresses of the group after its first "
            f"({', '.join(group.virtual_ips[1:])}) are not written: an NX-OS "
            f"vrrp group takes one virtual IPv4 address",
            where,
        ))
    block.append("    no shutdown")
    return block


def _other_version(stated: int, written: int) -> str:
    """The words of the review line of a group whose source states VRRP
    version *stated*, written to a switch of version *written*."""
    return (
        f"the source states VRRP version {stated} for the group, and the "
        f"switch is written to version {written}: NX-OS runs one VRRP "
        f"version at a time, written as the version most of the groups "
        f"here state, so the other routers of this group have to run "
        f"version {written} too"
    )


def _vrrpv3_lines(name: str, group: CanonicalVRRPGroup) -> list[str]:
    """The ``vrrpv3 <group> address-family ipv4`` block of *group*, a
    group of interface *name* that NX-OS's version 3 form holds, its
    ``vrrpv3 <group> address-family ipv6`` block where it has IPv6
    virtual addresses (:func:`_vrrpv3_families`), and a review line,
    which holds the job, for what the form does not take.

    The statements of each block are those of Cisco's "Configure
    VRRPv3" (Release 10.6(x)), in the order of its task: the addresses
    (a secondary address needs a primary one first), ``priority``
    where it is not the
    default, 100, ``preempt`` or ``no preempt`` -- both written, as no
    page of Cisco's read says what a version 3 group does where neither
    is stated -- ``timers advertise <milliseconds>`` where the interval
    is not the default, 1000, and ``no shutdown``.  ``no shutdown`` is
    written with no review line: it leaves the group running whichever
    default a group has, which Cisco's version 3 pages do not state; the
    form itself is inferred from NX-OS's ``no`` convention and was not
    seen in a printed running-config.  What the form does not take is
    said, and not written:

    * a group whose source states no version, or version 2: it is
      written as version 3, which the source's other routers may not
      run;
    * a priority of 0 or 255: NX-OS takes 1 to 254;
    * any key: Cisco gives authentication for version 2 alone;
    * an interval past 40 seconds: ``timers advertise`` takes 100 to
      40950 milliseconds.

    A tracked interface, a virtual MAC and a description are not
    written, as for a ``vrrp`` group (the capability matrix declares
    them).  The settings are the group's, so each block states them;
    a review line is written once, in the group's first block.
    """
    where = f"interface {name}, vrrpv3 {group.group_id}"
    block: list[str] = []
    for index, (family, addresses) in enumerate(_vrrpv3_families(group)):
        first = index == 0
        block.append(f"  vrrpv3 {group.group_id} address-family {family}")
        if first and group.vrrp_version is None:
            block.append("    ! review: " + review(_NO_VERSION_STATED_V3, where))
        elif first and group.vrrp_version != 3:
            block.append("    ! review: " + review(_other_version(group.vrrp_version, 3), where))
        block.extend(addresses)
        if group.priority != 100:
            if group.priority in _vrrp.PRIORITIES:
                block.append(f"    priority {group.priority}")
            elif first:
                block.append("    ! review: " + review(
                    f"priority {group.priority} is not written: NX-OS takes a "
                    f"VRRP priority from 1 to 254, and the group has the "
                    f"default, 100",
                    where,
                ))
        block.append("    preempt" if group.preempt else "    no preempt")
        if group.advertisement_interval != 1:
            if group.advertisement_interval in _vrrp.V3_INTERVALS:
                block.append(
                    f"    timers advertise {group.advertisement_interval * 1000}"
                )
            elif first:
                block.append("    ! review: " + review(
                    f"an advertisement interval of "
                    f"{group.advertisement_interval} seconds is not written: "
                    f"NX-OS's vrrpv3 group takes 100 to 40950 milliseconds, "
                    f"and the group has the default, 1 second",
                    where,
                ))
        if first and group.authentication:
            # The value is a secret: the line says where, never what.
            block.append("    ! review: " + review(
                "the group's key is not written: Cisco gives authentication "
                "for a VRRP group of version 2 alone, and the group is "
                "written with none",
                where,
            ))
        block.append("    no shutdown")
    return block


def _vrrpv3_families(group: CanonicalVRRPGroup) -> list[tuple[str, list[str]]]:
    """The families of *group*'s ``vrrpv3`` blocks, each with its
    address lines.

    IPv4 where the group has an IPv4 virtual address or no address at
    all: ``address <ip> primary``, then ``address <ip> secondary`` for
    each after it (``address <ip_addr> [ primary ]`` and ``address
    <ip_addr> secondary``, the command reference of Releases 10.2(x)
    and 10.5(x)).

    IPv6 where it has an IPv6 one: its first link-local address
    ``primary`` -- "link local is the primary address" (Cisco's NX-API
    REST SDK guide, Release 10.6(x)) -- then every other one with no
    word after it, in the group's order.  The reference gives two
    address statements in that mode, ``address <ipv6_addr> primary``
    and ``address <ipv6_addr>``; the guide's ``address ip-address [
    primary | secondary ]`` (10.6(x), "Create VRRPv3 groups") is for
    either family, and the NX-API guide writes each global address with
    no word after it.  That is the one form all three take, so
    ``secondary`` is not written in this family.  No printed
    running-config of such a group was seen.  :func:`_no_vrrp_form`
    holds a group with no link-local address out of this form.
    """
    families: list[tuple[str, list[str]]] = []
    if group.virtual_ips or not group.virtual_ipv6s:
        families.append(("ipv4", [
            f"    address {vip} " + ("secondary" if idx else "primary")
            for idx, vip in enumerate(group.virtual_ips)
        ]))
    if group.virtual_ipv6s:
        addresses = group.virtual_ipv6s
        first = next(i for i, a in enumerate(addresses) if _is_link_local_v6(a))
        families.append(("ipv6", [
            f"    address {addresses[first]} primary",
            *(f"    address {a}" for i, a in enumerate(addresses) if i != first),
        ]))
    return families


def _ipv6_virtual_addresses_left_out(
    name: str, group: CanonicalVRRPGroup,
) -> list[str]:
    """A review line, which holds the job, where HSRP group *group* of
    interface *name* has IPv6 virtual addresses: NX-OS states them in
    a group of its own (``hsrp <group> ipv6``), which is not written."""
    if not group.virtual_ipv6s:
        return []
    return ["    ! review: " + review(
        f"the IPv6 virtual addresses of group {group.group_id} are not "
        f"written: NX-OS states them in an hsrp ipv6 group, which the "
        f"renderer does not write",
        f"interface {name}, hsrp {group.group_id}",
    )]


def _is_ipv4(value: str) -> bool:
    """Whether *value* is an IPv4 address."""
    try:
        ipaddress.IPv4Address(value)
    except ValueError:
        return False
    return True


def _tunnel_end_lines(iface) -> list[str]:
    """The lines of a tunnel's two ends, and a review line for an end
    that is not written.

    The forms are the ones Cisco's Nexus 9000 NX-OS Interfaces
    Configuration Guide gives: ``tunnel source {ip-address |
    interface-name}`` and ``tunnel destination {ip-address |
    host-name}``.  An end that is an IPv6 address has no form there
    (the guide names IPv4 as the one passenger protocol and says
    nothing of an IPv6 end), so the tunnel is written without it, under
    a review line in the stanza.  Up to 0.8.2 neither end was written,
    and the matrix listed both unsupported.
    """
    lines: list[str] = []
    where = f"interface {iface.name}"
    if iface.tunnel_source_interface:
        lines.append(f"  tunnel source {iface.tunnel_source_interface}")
    elif iface.tunnel_source_address:
        if _is_ipv4(iface.tunnel_source_address):
            lines.append(f"  tunnel source {iface.tunnel_source_address}")
        else:
            lines.append("  ! review: " + review(
                f"the tunnel's source is {iface.tunnel_source_address}, and "
                "this codec writes an interface or an IPv4 address only: the "
                "tunnel is written without it",
                where,
            ))
    destination = iface.tunnel_destination
    if destination:
        if _is_ipv4(destination) or is_a_host_name(destination):
            lines.append(f"  tunnel destination {destination}")
        else:
            lines.append("  ! review: " + review(
                f"the tunnel's destination is {destination}, and this codec "
                "writes an IPv4 address or a host name only: the tunnel is "
                "written without it",
                where,
            ))
    return lines


def _mac_to_dotted_triplet(mac: str) -> str:
    """Convert a canonical colon-hex MAC to NX-OS dotted-triplet form.

    NX-OS emits MAC addresses as ``aabb.ccdd.eeff``; the canonical model
    stores colon-hex (``aa:bb:cc:dd:ee:ff``).  Returns empty string for
    malformed input so the caller skips the emit rather than poisoning
    the wire.  Forked from cisco_iosxe_cli per the duplicate-rather-than-
    lift convention.
    """
    if not mac:
        return ""
    hex_only = re.sub(r"[^0-9a-fA-F]", "", mac).lower()
    if len(hex_only) != 12:
        return ""
    return f"{hex_only[0:4]}.{hex_only[4:8]}.{hex_only[8:12]}"


#: Interface-kind render order (``02-codec-architecture.md`` § 4.1):
#: SVIs, then the VTEP, then physical Ethernet, then port-channels, then
#: the mgmt port, then loopbacks.  Unknown kinds sort last.
_KIND_ORDER: dict[str, int] = {
    "svi": 0,
    "vtep": 1,
    "physical": 2,
    "breakout": 2,
    "lag": 3,
    "mgmt": 4,
    "loopback": 5,
}


def _sort_interfaces_nxos(interfaces: list):
    """Return *interfaces* in NX-OS show-output order.

    Keys off ``classify_port_name(name).kind`` then the numeric index so
    round-tripped output mirrors a real capture's ordering.  Ordering is
    cosmetic — the round-trip invariant compares canonical meaning, not
    text — but matching the device makes diffs reviewable.
    """
    def _key(iface):
        ident = _port_names.classify_port_name(iface.name)
        kind_rank = _KIND_ORDER.get(ident.kind, 99)
        # Build a numeric tuple from whatever positional fields the
        # identity carries so e.g. Ethernet1/2 sorts before Ethernet1/10.
        nums = (
            ident.stack or 0,
            ident.module or 0,
            ident.port or 0,
            ident.index or 0,
        )
        return (kind_rank, nums, iface.name)

    return sorted(interfaces, key=_key)


def refuses_snmpv3_user(user, source_vendor: str) -> bool:
    """Whether an SNMPv3 user is written as a review line in place of
    the user, because a key of it cannot be used on Cisco NX-OS
    (:mod:`netcanon.migration._usm_keys`).

    The renderer asks it, and the codec's
    :meth:`~netcanon.migration.codecs.base.CodecBase.refuses_snmpv3_user`
    asks it of the same tree for the job's warning.
    """
    return bool(user.auth_protocol) and not user_usm_is_migratable(
        user, source_vendor, "cisco_nxos",
    )
