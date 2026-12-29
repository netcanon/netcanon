"""Canonical-tree xpath walker — the shared ``iter_xpaths`` source.

Every codec's :meth:`iter_xpaths` yields from :func:`_walk_canonical`,
which emits a schema xpath for each populated field of a
:class:`CanonicalIntent`.  The walker is the sole input to
``migration_validate.validate_against``, so the honesty contract
("loss is visible in the report, not hidden") depends on it yielding
an xpath for every populated surface.

Relocated here from ``codecs/cisco_iosxe_cli/codec.py`` (run3
``walk-canonical-vendor-leaf``) so the shared walker no longer lives
inside a single vendor codec; ``cisco_iosxe_cli.codec`` re-exports it
for the historical import path.
"""

from __future__ import annotations

from collections.abc import Iterable

from .._logins import ALLOWED_FROM, ALLOWED_FROM_SEVERAL, REMOTE_LOGIN
from .._roles import ADMIN, LEVEL_BETWEEN
from .._routing_instances import mac_vrfs_of_no_vlan
from .._snmp_clients import paths_of as client_list_paths
from .intent import CanonicalDHCPPool, CanonicalIntent
from .transforms import ports_with_sub_interfaces


def _walk_dhcp_pool(pool: CanonicalDHCPPool) -> Iterable[str]:
    """The xpaths of one DHCP pool.

    (#24) DHCP was the one Tier-2 surface with no sub-field vocabulary,
    so a codec that drops a pool sub-field (MikroTik silently resets a
    non-default lease_time to the 86400 default) could not declare it
    honestly -- a ``/dhcp-servers/pool/lease-time`` declaration was
    flagged as a dead path by the honesty guard.  The sub-fields are
    walked where they are populated (or not the default), so that
    ``classify()`` sees them instead of failing open to "supported".
    A pool's range and the interface it is served on are among them: a
    target that writes neither hands out another set of addresses, on
    another interface or on none.  So are the runs a pool hands out beside
    its first (``more_ranges``): a target that writes one run hands out
    fewer addresses.
    """
    yield "/dhcp-servers/pool"
    if pool.start_ip or pool.end_ip:
        yield "/dhcp-servers/pool/range"
    if pool.more_ranges:
        yield "/dhcp-servers/pool/more-ranges"
    if pool.interface:
        yield "/dhcp-servers/pool/interface"
    if pool.gateway:
        yield "/dhcp-servers/pool/gateway"
    if pool.dns_servers:
        yield "/dhcp-servers/pool/dns-servers"
    if pool.domain_name:
        yield "/dhcp-servers/pool/domain-name"
    if pool.lease_time is not None and pool.lease_time != 86400:
        yield "/dhcp-servers/pool/lease-time"


def _walk_canonical(intent: CanonicalIntent) -> Iterable[str]:  # noqa: C901
    """Yield schema xpaths for every populated field of a CanonicalIntent.

    This is the input to :func:`netcanon.services.migration_validate.
    validate_against` — the validator classifies each yielded xpath
    against the *target* codec's :class:`CapabilityMatrix` so the
    interactive migration report can surface lossy / unsupported
    surfaces before the operator commits.  The honesty contract
    ("loss is visible in the report, not hidden") therefore depends on
    this walker yielding an xpath for **every** populated surface — a
    field the walker skips can never be flagged, no matter how the
    target declares it.  So the walker covers all of Tier 1 + Tier 2:
    system scalars, every interface sub-field, VLANs, static routes,
    SNMP (incl. v3 sub-fields), DHCP pools, LAGs, local users, RADIUS
    servers, VXLAN VNIs, EVPN Type-5 routes, and routing-instances.

    Each yield is guarded on the field being populated, so the walker
    emits xpaths only for data the source config actually carried — an
    empty surface yields nothing and so classifies as neither lossy nor
    unsupported (there is nothing to lose).

    The xpath vocabulary is the granular hyphenated shape the codec
    capability matrices declare (e.g. ``/lags/lag/mode``,
    ``/local-users/user/role``); :meth:`CapabilityMatrix.classify` is
    exact-string-match, so the walker and the matrices must speak the
    same strings for a declaration to be reachable.

    Kept at module level (rather than relocating to :mod:`.parse` or
    :mod:`.render`) so that the
    ``from netcanon.migration.codecs.cisco_iosxe_cli.codec import _walk_canonical``
    import surface every cross-codec ``iter_xpaths`` consumer relies
    on stays intact.  Used by the OPNsense / Aruba / FortiGate / Arista /
    Juniper / MikroTik / Cisco-NETCONF codecs.

    Note: ``run_full_mesh.py``'s cross-mesh field-disposition matrix
    does NOT consume this walker — it compares ``model_dump()`` output
    and reads each matrix's ``unsupported`` declarations directly — so
    expanding this walker affects only the live validation report.
    """
    # ── Tier 1 — system scalars ──
    if intent.hostname:
        yield "/system/hostname"
    if intent.domain:
        yield "/system/domain"
    for _ in intent.dns_servers:
        yield "/system/dns-server"
    for _ in intent.ntp_servers:
        yield "/system/ntp-server"
    if intent.timezone:
        yield "/system/timezone"
    for _ in intent.syslog_servers:
        yield "/system/syslog-server"
    carriers = ports_with_sub_interfaces(intent)
    for iface in intent.interfaces:
        yield "/interfaces/interface/name"
        if iface.description:
            yield "/interfaces/interface/config/description"
        yield "/interfaces/interface/config/enabled"
        if iface.interface_type:
            yield "/interfaces/interface/config/type"
        for idx, addr in enumerate(iface.ipv4_addresses):
            yield "/interfaces/interface/ipv4/address/ip"
            yield "/interfaces/interface/ipv4/address/prefix-length"
            # Additional addresses: single-address platforms (FortiGate /
            # OPNsense) render only the primary and silently drop every
            # extra address — a whole-subnet reachability loss.  The
            # discriminator is CARDINALITY, not the is_secondary flag:
            # IPv4 sources that don't model a primary/secondary distinction
            # (Junos / OPNsense parse) leave is_secondary False on every
            # address, so a flag-gated walk emitted nothing for a genuinely
            # multi-address interface and the loss reported 'ok' (audit
            # 276eaeb T0-1).  Walk the secondary xpath for every address
            # beyond the first so those codecs' unsupported declaration
            # fires regardless of whether the flag was set.
            if idx > 0 or addr.is_secondary:
                yield "/interfaces/interface/ipv4/address/secondary-ip"
            if addr.virtual_gateway_address:
                yield (
                    "/interfaces/interface/ipv4/address/"
                    "virtual-gateway-address"
                )
            if addr.virtual_gateway_mac:
                yield (
                    "/interfaces/interface/ipv4/address/"
                    "virtual-gateway-mac"
                )
        for idx6, addr6 in enumerate(iface.ipv6_addresses):   # GAP-EVPN-3
            yield "/interfaces/interface/ipv6/address/ip"
            yield "/interfaces/interface/ipv6/address/prefix-length"
            # link-local vs global scope discriminator (audit e5b77d7,
            # PR-2c walk-expansion).  scope defaults "global" (always
            # populated), so a codec that renders the address but hardcodes
            # the scope (FortiGate / VyOS pin "global") or drops it on the
            # NETCONF stub declares it lossy -- losing the link-local marker
            # is no longer silently 'ok'.  Codecs that re-infer scope from
            # the fe80::/10 prefix on parse round-trip it and stay supported.
            if addr6.scope:
                yield "/interfaces/interface/ipv6/address/scope"
            # Cardinality discriminator (see the IPv4 note above): IPv6 has
            # no `secondary` keyword at all, so is_secondary is structurally
            # never set — only the address count reveals the drop (audit
            # 276eaeb T0-1).
            if idx6 > 0 or addr6.is_secondary:
                yield "/interfaces/interface/ipv6/address/secondary-ip"
            if addr6.virtual_gateway_address:
                yield (
                    "/interfaces/interface/ipv6/address/"
                    "virtual-gateway-address"
                )
            if addr6.virtual_gateway_mac:
                yield (
                    "/interfaces/interface/ipv6/address/"
                    "virtual-gateway-mac"
                )
        if iface.dhcp_client_v6:
            yield "/interfaces/interface/dhcp-client-v6"
        if iface.tunnel_type:
            yield "/interfaces/interface/tunnel-type"
        # A tunnel's two ends.  Each is its own path: a codec can write
        # an address and have no form for an interface.
        if iface.tunnel_source_address:
            yield "/interfaces/interface/tunnel-source-address"
        if iface.tunnel_source_interface:
            yield "/interfaces/interface/tunnel-source-interface"
        if iface.tunnel_destination:
            yield "/interfaces/interface/tunnel-destination"
        if iface.mtu is not None:
            yield "/interfaces/interface/config/mtu"
        if iface.ip_mtu is not None:
            yield "/interfaces/interface/config/ip-mtu"
            # A platform with one MTU writes the payload where both
            # are stated, and the IP MTU has no line.
            if iface.mtu is not None:
                yield "/interfaces/interface/config/ip-mtu-beside-mtu"
        if iface.ipv6_mtu is not None:
            yield "/interfaces/interface/config/ipv6-mtu"
            # A platform with one MTU writes the payload, else the IP
            # MTU, else the IPv6 MTU: where the number it writes is
            # another, the IPv6 MTU has no line.
            other = iface.mtu if iface.mtu is not None else iface.ip_mtu
            if other is not None and other != iface.ipv6_mtu:
                yield "/interfaces/interface/config/ipv6-mtu-beside-mtu"
        if iface.vrf:
            yield "/interfaces/interface/config/vrf"
        if iface.lag_member_of:
            yield "/interfaces/interface/lag-member-of"
        if iface.dhcp_client:
            yield "/interfaces/interface/dhcp-client"
        # Per-interface switchport view (the transpose of the VLAN-centric
        # ``/vlans/vlan/{tagged,untagged}-ports`` surface).  Switch codecs
        # declare these ``supported``; router / firewall codecs that drop
        # them declare ``unsupported`` — so walking them surfaces the L2
        # loss when a switch config is migrated to a routed target.  The
        # spelling matches the existing nxos / aoscx matrix declarations
        # (no ``config/`` segment).
        if iface.switchport_mode:
            yield "/interfaces/interface/switchport-mode"
        if iface.access_vlan is not None:
            yield "/interfaces/interface/access-vlan"
        if iface.dot1q_vlan is not None:
            yield "/interfaces/interface/dot1q-vlan"
        if iface.dot1q_inner_vlan is not None:
            yield "/interfaces/interface/dot1q-inner-vlan"
        if iface.dot1q_native:
            yield "/interfaces/interface/dot1q-native"
        # An address of its own on a port or a LAG that has
        # sub-interfaces, which AOS-CX does not take.
        if iface.name in carriers and (iface.ipv4_addresses or iface.ipv6_addresses):
            yield "/interfaces/interface/address-beside-sub-interfaces"
        if iface.trunk_allowed_vlans:
            yield "/interfaces/interface/trunk-allowed-vlans"
        if iface.trunk_native_vlan is not None:
            yield "/interfaces/interface/trunk-native-vlan"
        if iface.voice_vlan is not None:
            yield "/interfaces/interface/voice-vlan"
        for grp in iface.vrrp_groups:
            yield "/interfaces/interface/vrrp-groups/group"
            # FHRP family discriminator + election / timer params (audit
            # e5b77d7, PR-2b walk-expansion).  mode/priority/preempt/advert
            # are always populated (schema defaults), so a target codec that
            # renders only its native FHRP family (or no FHRP at all) declares
            # them lossy/unsupported -- a cross-family downgrade or a dropped
            # election parameter is no longer silently 'ok'.
            yield "/interfaces/interface/vrrp-groups/group/mode"
            yield "/interfaces/interface/vrrp-groups/group/priority"
            yield "/interfaces/interface/vrrp-groups/group/preempt"
            yield "/interfaces/interface/vrrp-groups/group/advertisement-interval"
            if grp.authentication:
                yield "/interfaces/interface/vrrp-groups/group/authentication"
            if grp.virtual_ipv6s:
                yield "/interfaces/interface/vrrp-groups/group/virtual-ipv6s"
            if grp.description:
                yield "/interfaces/interface/vrrp-groups/group/description"
            # Sub-field losses several codecs declare lossy (FortiGate /
            # AOS-S keep one VIP + drop secondaries / virtual-mac / track
            # objects).  Walk them only when the loss condition holds, so
            # the lossy declaration actually fires in the live report
            # instead of being unreachable (2026-06 adversarial review #9).
            if len(grp.virtual_ips) > 1:
                yield "/interfaces/interface/vrrp-groups/group/virtual-ips"
            if grp.virtual_mac:
                yield "/interfaces/interface/vrrp-groups/group/virtual-mac"
            if grp.track_interfaces:
                yield "/interfaces/interface/vrrp-groups/group/track-interfaces"
            if grp.track_decrements:
                yield "/interfaces/interface/vrrp-groups/group/track-decrements"
            # Version 1 is Cisco's default and every other protocol's
            # nothing: walked where the group states version 2.
            if grp.hsrp_version == 2:
                yield "/interfaces/interface/vrrp-groups/group/hsrp-version"
            # Walked where something states a VRRP version: with none
            # (``None``) a target writes none, and the group runs the
            # target's own default.
            if grp.vrrp_version is not None:
                yield "/interfaces/interface/vrrp-groups/group/vrrp-version"
    for vlan in intent.vlans:
        yield "/vlans/vlan/id"
        yield "/vlans/vlan/name"
        if vlan.description:
            yield "/vlans/vlan/description"
        for _ in vlan.tagged_ports:
            yield "/vlans/vlan/tagged-ports"
        for _ in vlan.untagged_ports:
            yield "/vlans/vlan/untagged-ports"
        # VLAN SVI / management L3 address (the VLAN-record IP, distinct from
        # interfaces[].ipv4_addresses).  The Junos ``irb`` + Aruba SVI-on-VLAN
        # shapes fold the SVI's L3 here via project_svi_to_vlan, and only a
        # renderer that calls synthesize_svis_from_vlan_l3, or
        # with_vlan_interfaces, makes the VLAN's
        # interface of it again.  Codecs that render L3 only from a
        # sibling interface drop it on render — so this MUST be walked, else
        # validate_against classifies the unwalked path as "supported" and
        # reports severity:ok while the SVI/management IP silently vanishes
        # (the same fail-surfaced principle as the {tagged,untagged}-ports
        # twin above; blind-audit 3ec11f3 T0-2).  Droppers declare it lossy.
        for idx, addr in enumerate(vlan.ipv4_addresses):
            yield "/vlans/vlan/ipv4/address/ip"
            # VLAN-SVI L3 sub-fields — the twin of the interface-mount walk
            # above.  Previously the VLAN-SVI mount yielded ONLY .../ip while
            # the interface mount walked all five, so a dropped secondary IP /
            # anycast virtual-gateway-address / virtual-gateway-mac carried on
            # a VLAN record rode the classify() default to "supported" and
            # validate_against reported severity:ok while the value vanished
            # (blind-audit f92e97a T0-2).  Walk them (conditionally, mirroring
            # the interface loop) so the loss surfaces; droppers declare them
            # lossy/unsupported per the per-codec capability matrix.
            # Cardinality discriminator (MTX-5): mirror the interface-mount
            # walk (idx > 0 or is_secondary). VLAN-centric sources that don't
            # model a primary/secondary distinction leave is_secondary False
            # on every SVI address, so a flag-only gate emitted nothing for a
            # genuinely multi-address SVI and the dropped secondary rode the
            # classify() default to "supported" (severity:ok) — the same hole
            # the interface-mount twin closed at line 96.
            if idx > 0 or addr.is_secondary:
                yield "/vlans/vlan/ipv4/address/secondary-ip"
            if addr.virtual_gateway_address:
                yield "/vlans/vlan/ipv4/address/virtual-gateway-address"
            if addr.virtual_gateway_mac:
                yield "/vlans/vlan/ipv4/address/virtual-gateway-mac"
    forwarding = {
        (route.vrf, route.destination)
        for route in intent.static_routes if not route.discards
    }
    for route in intent.static_routes:
        yield "/routing/static-route"
        # Next-hop gateway (audit e5b77d7, PR-2c walk-expansion).  Walk it
        # when populated so a codec that renders no <staticroutes> at all
        # (OPNsense) or no static routes whatsoever (the NETCONF stub) has
        # its lossy/unsupported declaration fire instead of classify()
        # fail-opening the dropped next-hop to 'supported'.
        if route.gateway:
            yield "/routing/static-route/gateway"
        if route.vrf:
            yield "/routing/static-route/vrf"
        # Sub-field losses (run3 audit): several codecs render only the
        # destination + next-hop and silently drop the admin distance
        # (metric), the operator route name (description), and/or
        # interface-nexthop (connected) routes.  Walk them only when
        # populated so the per-codec lossy/unsupported declaration fires
        # in the live report instead of classify() defaulting to
        # 'supported' (a silent loss reported severity: ok).
        if route.metric:
            yield "/routing/static-route/metric"
        if route.description:
            yield "/routing/static-route/description"
        # The route that discards is out of ``Null0`` by name only: a
        # target writes its own form for it, or none, which is not the
        # question of whether it writes a route out of an interface.
        # Walked as one path, a target that writes ``blackhole`` but no
        # route out of a routed port had to call both lossy, and the
        # one it wrote was reported as a loss (AOS-S, up to 0.8.2).
        # And one that discards beside a route of its destination that
        # forwards (a floating discard under a next hop, the usual
        # backstop) is a second question: a target that takes discard
        # OR next hops for a destination (Junos) writes one of the two.
        if route.discards:
            yield "/routing/static-route/discard"
            if (route.vrf, route.destination) in forwarding:
                yield "/routing/static-route/discard/beside-a-next-hop"
        elif route.interface:
            yield "/routing/static-route/interface"
    if intent.anycast_gateway_mac:
        yield "/anycast-gateway-mac"
    # ── Tier 2 — emit only what's populated ──
    if intent.snmp is not None:
        # Each community; one that writes, and each past the first (a
        # target that takes one community), walked so that a codec that
        # cannot carry them says so.
        for number, community in enumerate(intent.snmp.communities):
            yield "/snmp/community"
            if community.read_write:
                yield "/snmp/community/read-write"
            if number:
                yield "/snmp/community/more-than-one"
            # One the source lets only the hosts it lists query, and
            # whether the list is of several networks or of none: a
            # target with no form for the list leaves it out
            # (`netcanon.migration._snmp_clients`).
            yield from client_list_paths(community.clients)
        if intent.snmp.location:
            yield "/snmp/location"
        if intent.snmp.contact:
            yield "/snmp/contact"
        # Each trap host; one the source sends a community of its own
        # (not the first, which every host was sent up to 0.8.2), and
        # one whose community is none of the device's communities (a
        # target whose form would make it one that answers queries
        # cannot carry it), walked so that a codec that cannot carry
        # them says so.
        # And one sent SNMPv3 notifications as a user, which a target
        # with no form for a v3 host line cannot carry.
        # And one sent informs, which a target with no form for an
        # inform cannot carry.
        for host in intent.snmp.trap_hosts:
            yield "/snmp/trap-host"
            if host.notification == "inform":
                yield "/snmp/trap-host/inform"
            if host.v3_user:
                yield "/snmp/trap-host/v3-user"
                continue
            if host.community and host.community != intent.snmp.trap_community:
                yield "/snmp/trap-host/community"
            community = intent.snmp.community_of(host)
            if community and not intent.snmp.is_a_read_community(community):
                yield "/snmp/trap-host/trap-only-community"
        for v3 in intent.snmp.v3_users:
            yield "/snmp/v3-user"
            # Sub-field losses (audit e5b77d7, PR-2a walk-expansion): codecs
            # that render the v3-user but DOWNGRADE the auth/priv algorithm,
            # re-key the opaque passphrase, or drop the VACM group declare
            # these lossy/unsupported.  Walk them only when populated so the
            # declaration fires in the live report instead of classify()
            # fail-opening to 'supported' (a silent crypto downgrade).
            if v3.auth_protocol:
                yield "/snmp/v3-user/auth-protocol"
            if v3.auth_passphrase:
                yield "/snmp/v3-user/auth-passphrase"
            if v3.priv_protocol:
                yield "/snmp/v3-user/priv-protocol"
            if v3.priv_passphrase:
                yield "/snmp/v3-user/priv-passphrase"
            if v3.group:
                yield "/snmp/v3-user/group"
            if v3.group_access:
                yield "/snmp/v3-user/group-access"
            if v3.engine_id:
                yield "/snmp/v3-user/engine-id"
    for pool in intent.dhcp_servers:
        yield from _walk_dhcp_pool(pool)
    for lag in intent.lags:
        yield "/lags/lag/name"
        yield "/lags/lag/members"
        yield "/lags/lag/mode"
        if lag.balancing != "hash":
            yield "/lags/lag/balancing"
    for user in intent.local_users:
        yield "/local-users/user/name"
        if user.role:
            yield "/local-users/user/role"
        if user.hashed_password:
            yield "/local-users/user/hashed-password"
        yield "/local-users/user/privilege-level"
        if 1 < user.privilege_level < ADMIN:
            yield LEVEL_BETWEEN
        if user.remote_login is not None:
            yield REMOTE_LOGIN
        if user.allowed_from:
            yield ALLOWED_FROM
        if len(user.allowed_from) > 1:
            yield ALLOWED_FROM_SEVERAL
    for _ in intent.radius_servers:
        yield "/radius-servers/server/host"
        yield "/radius-servers/server/key"
    for vx in intent.vxlan_vnis:
        yield "/vxlan-vnis/vni"
        if vx.source_interface:
            yield "/vxlan-vnis/source-interface"
        if vx.source_address:
            yield "/vxlan-vnis/source-address"
        if vx.mcast_group:
            yield "/vxlan-vnis/mcast-group"
        if vx.flood_list:
            yield "/vxlan-vnis/flood-list"
        yield "/vxlan-vnis/udp-port"
        yield "/vxlan-vnis/vlan-id"
    for _ in intent.evpn_type5_routes:
        yield "/evpn-type5-routes/route"
    # The rd and the route targets of a MAC-VRF no VLAN is called after,
    # which EOS has no place for.
    for _ in mac_vrfs_of_no_vlan(intent):
        yield "/routing-instances/instance/mac-vrf-of-no-vlan"
    for inst in intent.routing_instances:
        yield "/routing-instances/instance"
        yield "/routing-instances/instance/name"
        # Instance-type discriminator (audit e5b77d7, PR-2c walk-expansion):
        # mac-vrf vs vrf.  Defaults "vrf" (always populated), so a codec that
        # renders the routing-instance anchor but cannot represent the type
        # (most CLI VRF renderers emit a plain `vrf NAME`) declares it lossy,
        # and a codec that renders no routing-instance at all declares it
        # unsupported -- only Arista (mac-vrf/vrf branch) and Junos (explicit
        # `instance-type`) round-trip it and stay supported.
        if inst.instance_type:
            yield "/routing-instances/instance/instance-type"
        if inst.description:
            yield "/routing-instances/instance/description"
        if inst.route_distinguisher:
            yield "/routing-instances/instance/route-distinguisher"
        if inst.rt_imports:
            yield "/routing-instances/instance/rt-imports"
        if inst.rt_exports:
            yield "/routing-instances/instance/rt-exports"
        if inst.l3_vni is not None:
            yield "/routing-instances/instance/l3-vni"
