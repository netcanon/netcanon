"""
``AristaEOSCodec`` — 6th shipped codec.

See package ``__init__`` for scope + grammar-departure notes.

Module layout (post-split):

* ``codec.py`` (this file) — the ``AristaEOSCodec`` class with
  metadata (capabilities / classvars / probe / port-name delegates).
  ``parse()`` and ``render()`` are two-line delegators to the
  corresponding functions in the sibling modules.
* ``parse.py`` — line-scan + per-stanza dispatch over EOS
  ``show running-config`` text.  Hosts the regex constants, the
  router-bgp + interface walkers, and helpers like
  ``_infer_iface_type`` / ``_expand_vlan_list``.
* ``render.py`` — canonical tree → EOS CLI text.
* ``dhcp_pools.py`` — the DHCP server (``dhcp server [vrf <name>]``,
  its subnets, an interface's ``dhcp server ipv4``) read as the tree's
  pools and written from them, both ways in one module.

Structural strategy: EOS CLI is line-oriented with ``!`` delimiters,
nearly identical to Cisco IOS syntax for the subset we model.  The
parser therefore leans on the Cisco IOS-XE CLI patterns but diverges
where the grammar does:

  * ``ip address <ip>/<prefix>`` (CIDR) not ``ip address A.B.C.D MASK``.
  * ``username X role <name>`` replaces Cisco's ``privilege <N>``.
  * ``no switchport`` explicit L2→L3 flip.
  * Port-channel / LAG stanzas use ``channel-group N mode active``
    identical to Cisco, but the resulting LAG is ``Port-Channel<N>``
    (capital C) per EOS convention.

Tier-3 / silently-ignored top-level stanzas: ``router bgp``,
``router ospf``, ``mlag configuration``, ``vxlan``, ``management api
http-commands``, ``spanning-tree ...``, ``aaa ...``, ``daemon ...``.
Parse-and-ignore is load-bearing — the real-capture fixture exercises
all of these and the codec must tolerate them.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

from ....models.migration import (
    CapabilityMatrix,
    DeviceClass,
    LossyPath,
    UnsupportedPath,
)
from ..._bonds import BALANCING_NOT_WRITTEN
from ..._logins import ALLOWED_FROM_NOT_WRITTEN, REMOTE_LOGIN_NOT_WRITTEN
from ..._snmp_clients import CLIENTS_NOT_WRITTEN
from ...canonical.intent import (
    CanonicalEvpnType5Route,  # noqa: F401 — reserved for GAP 6+ follow-up
    CanonicalIntent,
)
from .._dhcp_pools import MORE_RANGES
from .._input_shape import detect_input_shape
from ..base import CodecBase
from ..registry import register
from . import port_names as _port_names
from .dhcp_pools import render_pools
from .parse import parse_intent, without_bodies
from .render import lag_channel, render_intent
from .render import refuses_snmpv3_user as _refuses_snmpv3_user

#: Every walkable path this codec writes only in some cases, or a record
#: it writes without the field, by the reason.  Spread into
#: ``_CAPS.lossy`` (severity ``warn``: the job says so and stays
#: ``completed``); ``tests/unit/migration/
#: test_a_supported_path_is_written.py`` holds the matrix to the render.
_DROPPED: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "No HSRP is written, so neither is the version of an HSRP "
        "group (`standby version 2` on IOS-XE, `hsrp version 2` on "
        "NX-OS).",
        ("/interfaces/interface/vrrp-groups/group/hsrp-version",),
    ),
    (
        "EOS states a VRRP version for a group's IPv4 addresses alone: a "
        "group of version 3 is written `vrrp <id> ipv4 version 3`, and one "
        "of version 2, EOS's default, with no line.  EOS runs a group's "
        "IPv6 addresses in version 3 whatever is stated, so a group of "
        "version 2 that has an IPv6 address runs those in version 3, and a "
        "router of version 2 and one of version 3 of one group do not peer.",
        ("/interfaces/interface/vrrp-groups/group/vrrp-version",),
    ),
    (
        "EOS writes IETF VRRP only: a group of another protocol (HSRP, "
        "CARP) is not written, a `! review:` line in its interface says so, "
        "and the redundancy has to be made again on the target.",
        ("/interfaces/interface/vrrp-groups/group",),
    ),
    (
        "EOS tracks an object by a decrement or a shutdown (`vrrp <id> "
        "tracked-object <object> decrement <n>`): an interface the source "
        "tracks by a decrement is written, with the `track` object it "
        "needs, and one it tracks by none is not; a `! review:` line says "
        "so.",
        ("/interfaces/interface/vrrp-groups/group/track-interfaces",),
    ),
    (
        "No EOS statement gives a VRRP group a MAC of its own: the group "
        "is written, and answers with the MAC VRRP gives it; a `! review:` "
        "line says so.",
        ("/interfaces/interface/vrrp-groups/group/virtual-mac",),
    ),
    (
        "Arista's `ipv6 address` takes an address, a prefix or "
        "`auto-config`: an interface that makes its address from router "
        "advertisements is written so.  One that takes it from a DHCPv6 "
        "server is not, under a `! review:` line that holds the job, "
        "unless an EOS config stated `ipv6 address dhcp`.",
        ("/interfaces/interface/dhcp-client-v6",),
    ),
)


@register
class AristaEOSCodec(CodecBase):
    """Bidirectional codec for Arista EOS ``show running-config``."""

    name: ClassVar[str] = "arista_eos"
    #: See ``CodecBase.local_user_target_label``.
    local_user_target_label: ClassVar[str | None] = "Arista EOS"
    #: See ``CodecBase.writes_radius_servers``.
    writes_radius_servers: ClassVar[bool] = True
    version_hint: ClassVar[str | None] = "EOS 4.20+"
    input_format: ClassVar[str] = "cli-arista"
    direction: ClassVar[str] = "bidirectional"
    certainty: ClassVar[str] = "certified"
    canonical_model: ClassVar[str] = "openconfig-lite"
    description: ClassVar[str] = (
        "Paste the output of `show running-config` from an Arista EOS "
        "device.  The codec parses hostname, interfaces, VLANs, static "
        "routes, SNMP, and local-user grammar; BGP / OSPF / MLAG / VXLAN "
        "stanzas pass through as Tier-3 parse-and-ignore blocks."
    )
    sample_input: ClassVar[str] = (
        "! Command: show running-config\n"
        "! device: sw1 (DCS-7050SX-64, EOS-4.27.0F)\n"
        "!\n"
        "hostname sw1\n"
        "!\n"
        "vlan 10\n"
        "   name USERS\n"
        "!\n"
        "interface Ethernet1\n"
        "   description uplink\n"
        "   no switchport\n"
        "   ip address 10.0.0.1/31\n"
        "!\n"
        "interface Loopback0\n"
        "   ip address 172.16.0.1/32\n"
        "!\n"
        "ip routing\n"
        "ip route 0.0.0.0/0 10.0.0.2\n"
        "end\n"
    )
    output_extension: ClassVar[str] = "cfg"

    #: EOS reads an interface name in any letter case as the one interface.
    #: See ``CodecBase.port_names_case_sensitive``.
    port_names_case_sensitive: ClassVar[bool] = False

    #: See ``CodecBase.vlans_have_only_a_name``.
    vlans_have_only_a_name: ClassVar[bool] = True
    #: See ``CodecBase.writes_vlans_out_of_service``.
    writes_vlans_out_of_service: ClassVar[bool] = True

    _CAPS: ClassVar[CapabilityMatrix] = CapabilityMatrix(
        adapter="arista_eos",
        vendor_id="arista_eos",
        version_range="4.20+",
        device_classes=[DeviceClass.switch, DeviceClass.router],
        supported=[
            "/interfaces/interface/config/ip-mtu",  # written as the one `mtu` where the tree states no payload
            "/interfaces/interface/config/ipv6-mtu",  # the one `mtu` where no payload or IP MTU is stated
            "/system/hostname",
            "/system/dns-server",
            "/system/ntp-server",
            "/system/syslog-server",   # promotion #11 — `logging host <ip>` harvest + render
            # ``clock timezone <name>``, a tz name (netcanon/migration/_time_zones.py).
            "/system/timezone",
            "/interfaces/interface/name",
            "/interfaces/interface/config/description",
            "/interfaces/interface/config/enabled",
            "/interfaces/interface/ipv4/address/ip",
            # The first address of a VLAN is its primary one and is
            # written so (`_primary_address`).
            "/vlans/vlan/ipv4/address/secondary-ip",
            "/interfaces/interface/ipv4/address/prefix-length",
            "/interfaces/interface/ipv6/address/ip",         # GAP-EVPN-3
            "/interfaces/interface/ipv6/address/prefix-length",  # GAP-EVPN-3
            "/interfaces/interface/dhcp-client",             # `ip address dhcp`
            # /interfaces/interface/dhcp-client-v6: written only in some cases, see _DROPPED.
            "/interfaces/interface/tunnel-type",             # GRE / IPIP / IPSEC / VXLAN discriminator
            # A tunnel's ends: `tunnel source [interface] X`,
            # `tunnel destination X` (a host name is a review line).
            "/interfaces/interface/tunnel-source-address",
            "/interfaces/interface/tunnel-source-interface",
            "/interfaces/interface/tunnel-destination",
            "/interfaces/interface/config/vrf",   # GAP 6
            "/interfaces/interface/dot1q-vlan",   # GAP 7: routed-subif `encapsulation dot1q vlan N`
            "/interfaces/interface/dot1q-inner-vlan",  # `encapsulation dot1q vlan N inner M`
            "/vlans/vlan/id",
            "/vlans/vlan/name",
            "/routing/static-route",
            "/routing/static-route/vrf",   # per-VRF ``ip route vrf X ...`` (donor: cisco_iosxe_cli #24)
            "/routing/static-route/interface",   # interface next-hop ``ip route <dest> Null0`` (donor: cisco_iosxe_cli)
            "/snmp/community",
            "/snmp/community/read-write",
            "/snmp/community/more-than-one",
            "/snmp/location",
            "/snmp/contact",
            "/snmp/trap-host",
            "/snmp/trap-host/inform",
            "/snmp/trap-host/community",
            "/snmp/trap-host/trap-only-community",
            "/snmp/trap-host/v3-user",
            "/snmp/v3-user",
            "/local-users/user/name",
            "/local-users/user/hashed-password",
            "/vxlan-vnis/vni",                   # GAP 6 demoted
            "/vxlan-vnis/source-interface",      # GAP-EVPN-2
            # The VTEP's address is written as the interface that holds
            # it, and read back from that interface's first address; a
            # VTEP the source names no interface for is a comment line
            # that says why and holds the job.
            "/vxlan-vnis/source-address",
            "/vxlan-vnis/udp-port",              # GAP-EVPN-2
            "/routing-instances/instance",       # GAP 6 demoted
            "/dhcp-servers/pool",                # Cluster E.1-A
            # Every run of a pool is a ``range`` of its subnet, and a
            # subnet's ranges are read back as runs.
            MORE_RANGES,
            # -- v0.2.0 Wave B (VRRP) -- per-codec wire-up landed --
            # /interfaces/interface/vrrp-groups/group: written only in some cases, see _DROPPED.
            # -- v0.2.0 Wave C (VARP / anycast-gateway) --
            "/interfaces/interface/ipv4/address/virtual-gateway-address",
            # The same on a VLAN record's address: the interface written
            # for it (synthesize_svis_from_vlan_l3) holds the record whole.
            "/vlans/vlan/ipv4/address/virtual-gateway-address",
            "/interfaces/interface/ipv6/address/virtual-gateway-address",
            "/anycast-gateway-mac",
        ],
        lossy=[
            LossyPath(
                path="/lags/lag/balancing",
                reason=BALANCING_NOT_WRITTEN,
                severity="warn",
            ),
            LossyPath(
                path="/local-users/user/role",
                reason=(
                    "A local user's role is a name of the platform that defines"
                    " it.  It is written as it stands only from a config of "
                    "EOS.  From another platform the account is given `role "
                    "network-admin` at privilege 15 and `role network-operator`"
                    " below it, chosen from the privilege level; the source's "
                    "role is not carried."
                    "  An account in a role the source config defines is "
                    "written under a `review:` line onto EOS, since what the "
                    "role grants is not translated, and the job is `partial`."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/config/ip-mtu-beside-mtu",
                reason=(
                    "EOS has one MTU for the payload and the IP packet. An "
                    "interface whose source states an IP MTU apart from its MTU "
                    "(IOS-XE or AOS-CX `ip mtu`, IOS XR `ipv4 mtu`, Junos "
                    "`family inet mtu`, or AOS-CX's default IP MTU of 1500 "
                    "under a raised `mtu`) is written with the MTU, and IP "
                    "packets up to the MTU are sent: its IP MTU of its own is "
                    "not in the output."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/config/ipv6-mtu-beside-mtu",
                reason=(
                    "EOS has one MTU for the payload and the IP "
                    "packet of either family. An interface whose source "
                    "states an IPv6 MTU apart from its MTU or its IP MTU "
                    "(IOS-XE or IOS XR `ipv6 mtu`, Junos `family inet6 "
                    "mtu`) is written with that MTU, and IPv6 packets up "
                    "to it are sent: its IPv6 MTU of its own is not in the "
                    "output."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/routing-instances/instance/description",
                reason=(
                    "The VRF/routing-instance is harvested with its rd + "
                    "route-targets (which render under `router bgp / vrf`), "
                    "but EOS render has no `vrf instance <name> / description` "
                    "emit path, so a description parsed from a legacy "
                    "`vrf definition` stanza is dropped on render (#21)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/mode",
                reason=(
                    "Arista EOS renders only IETF VRRP; a cross-family source "
                    "mode (HSRP / CARP) is not written (see "
                    "/interfaces/interface/vrrp-groups/group) -- the "
                    "redundancy has to be made again on the target."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/ipv4/address/virtual-gateway-mac",
                reason=(
                    "EOS has no virtual MAC an address: `ip virtual-router "
                    "mac-address` is one for the switch, which "
                    "/anycast-gateway-mac holds, so the MAC of one "
                    "VLAN-record address is not written (as on an "
                    "interface's address)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/description",
                reason=(
                    "Render emits the VLAN name but not a separate "
                    "description line.  Where the VLAN's name is only the "
                    "name of an interface of the config, or empty, its "
                    "description is written as its name (_vlan_labels: an "
                    "OPNsense <descr>, a RouterOS comment, a FortiOS "
                    "alias); any other "
                    "description drops on render (silent-loss guard, "
                    "Bucket-C stage 2)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/auth-passphrase",
                reason=(
                    "`snmp-server user ... auth <proto> <value>` takes the "
                    "operator's passphrase and EOS derives the localised key "
                    "from it at commit, so a value that is already another "
                    "agent's key cannot be re-derived.  The render refuses "
                    "such a key (review comment, no `snmp-server user` line) "
                    "rather than feeding a digest through key derivation; a "
                    "source passphrase is portable and is emitted unchanged.  "
                    "EOS's own `auth <proto> <key> localized <engineID>` "
                    "display form is not parsed, so a key survives only in "
                    "the passphrase slot same-vendor."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/priv-passphrase",
                reason=(
                    "Same as the auth key: the privacy value is refused with "
                    "the user unless it is a portable passphrase or came from "
                    "EOS itself -- re-key the v3 user on the target."
                    "  A user whose hash (MD5, SHA-1; SHA-224 for AES-256) gives"
                    " less key than AES-192"
                    " or AES-256 takes is written only where its source extends "
                    "the key as EOS does, with the AES draft's method (an "
                    "inference from Arista's AVD, which makes the localised keys "
                    "an EOS config holds): from IOS-XE or FortiOS `aes256cisco` "
                    "(Cisco's method) it is a `!` comment line with `review:` in "
                    "place of the user, and the job is `partial`; from a platform"
                    " whose method is not established, it is written under a `!` "
                    "comment line that asks for a check on the device."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/engine-id",
                reason=(
                    "The SNMPv3 USM user round-trips but a per-user "
                    "engineID is not emitted on render (engineIDs are "
                    "device-assigned / global), so the canonical engine_id "
                    "drops (silent-loss guard, Bucket-C stage 2)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/routing/static-route/description",
                reason=(
                    "Render emits destination + next-hop only; the static-"
                    "route name / description is dropped (run3)."
                ),
                severity="warn",
            ),
            # -- v0.2.0 Wave C (VARP) -- per-IP MAC overrides --
            # EOS only supports a system-wide virtual-router MAC
            # (``ip virtual-router mac-address`` — see the
            # ``/anycast-gateway-mac`` supported entry above).
            # Per-IP MAC overrides (Junos-style ``virtual-gateway-v4-
            # mac`` / ``-v6-mac`` per-address) have no Arista
            # equivalent — cross-vendor renders from Junos surface a
            # review banner on the migrate page.
            LossyPath(
                path="/interfaces/interface/ipv4/address/virtual-gateway-mac",
                reason=(
                    "EOS only supports a system-wide virtual-router "
                    "MAC (``ip virtual-router mac-address``).  Per-IP "
                    "MAC overrides (Junos-style ``virtual-gateway-"
                    "v4-mac``) drop on render — cross-vendor sources "
                    "carrying per-IP MACs surface a review banner so "
                    "the operator can either consolidate to a single "
                    "system-wide MAC or pick a vendor target that "
                    "preserves per-IP overrides."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/ipv6/address/virtual-gateway-mac",
                reason=(
                    "Mirror of the IPv4 case.  EOS shares one "
                    "system-wide virtual-router MAC across IPv4 and "
                    "IPv6 anycast — no per-IP override grammar."
                ),
                severity="warn",
            ),
            # -- VXLAN BUM-replication underlay (silent-loss guard) --
            # Render emits the ``interface Vxlan1`` VLAN<->VNI bindings
            # (+ source-interface + udp-port) but not the flood/multicast
            # underlay, so those sub-details drop while the VNI binding
            # (declared supported above) survives — declared here so the
            # validation report warns instead of reporting ``severity: ok``.
            LossyPath(
                path="/vxlan-vnis/mcast-group",
                reason=(
                    "Render emits the per-VNI VLAN<->VNI bindings "
                    "(``vxlan vlan <V> vni <N>``) + source-interface + "
                    "udp-port, but not the multicast underlay "
                    "(``vxlan vlan <V> multicast-group <ip>``): the BUM "
                    "multicast group drops on render while the VLAN<->VNI "
                    "binding survives.  Cross-vendor sources carrying a "
                    "multicast underlay surface a review banner so the "
                    "operator can re-apply flood/multicast on the target."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vxlan-vnis/flood-list",
                reason=(
                    "Companion to /vxlan-vnis/mcast-group: the ingress-"
                    "replication (head-end) flood list "
                    "(``vxlan flood vtep <ip> …``) is not emitted, so a "
                    "source using static VTEP flood-lists loses them on "
                    "render while the VLAN<->VNI binding survives."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/config/type",
                reason=(
                    "EOS interface names don't encode speed; the parser "
                    "defaults to 'gig' speed-hint for all Ethernet<N> "
                    "ports.  Target codecs that care about speed "
                    "(Cisco's GigabitEthernet / TenGigabitEthernet "
                    "distinction) may emit less-specific prefixes."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/evpn-type5-routes/route",
                reason=(
                    "EVPN Type-5 IP-prefix advertisements use a "
                    "VRF-property canonical model: "
                    "CanonicalRoutingInstance.l3_vni captures the "
                    "L3 VNI; Type-5 announcements are IMPLICIT — "
                    "any subnet carried by a VRF-assigned interface "
                    "(CanonicalInterface.vrf) whose VRF has a "
                    "non-None l3_vni gets announced.  The "
                    "CanonicalEvpnType5Route per-prefix record is "
                    "a lossy-by-default extension point: no codec "
                    "populates it today (would require route-map / "
                    "policy-statement parsing to derive which "
                    "prefixes specific policies export); consumers "
                    "that need explicit per-prefix semantics should "
                    "infer from VRF membership + l3_vni rather than "
                    "relying on this list.  Operators porting "
                    "route-map-based prefix selection across "
                    "vendors will see a review-required banner."
                ),
                severity="warn",
            ),
            # -- Paths written only in some cases (see _DROPPED). --
            *(
                LossyPath(path=path, reason=reason, severity="warn")
                for reason, paths in _DROPPED
                for path in paths
            ),
        ],
        unsupported=[
            *REMOTE_LOGIN_NOT_WRITTEN,
            *ALLOWED_FROM_NOT_WRITTEN,
            *CLIENTS_NOT_WRITTEN,
            UnsupportedPath(
                path="/interfaces/interface/dot1q-native",
                reason=(
                    "Which routed sub-interface takes the untagged frames of "
                    "its port (IOS-XE `encapsulation dot1Q N native`, Junos "
                    "`native-vlan-id N` with the unit of that `vlan-id`): this "
                    "codec writes no form for it, so the sub-interface is "
                    "written for its tag alone and nothing in the output sends "
                    "the port's untagged frames to it.  Declared so that it is "
                    "reported as a drop."
                ),
            ),
            UnsupportedPath(
                path="/routing-instances/instance/mac-vrf-of-no-vlan",
                reason=(
                    "EOS states the route distinguisher and the route "
                    "targets of a MAC-VRF under `vlan <id>` of `router "
                    "bgp`.  Where no VLAN of the config is called after the "
                    "MAC-VRF (Junos names one as it likes, and one can hold "
                    "several VLANs), the three are not written, and a "
                    "`! review:` line names the MAC-VRF."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/voice-vlan",
                reason=(
                    "This codec does not model EOS per-port voice VLAN "
                    "(``switchport phone``); dropped on render (blind-audit "
                    "65f9c01 #11)."
                ),
            ),
            # ── Tier-1 surfaces this codec drops on render — declared so the
            #    live validation report flags the loss instead of reporting
            #    `severity: ok` (2026-06 adversarial review #9). ──
            UnsupportedPath(
                path="/routing/bgp",
                reason=(
                    "BGP stanzas parse-and-ignore in v1 — neighbor "
                    "tables, redistribution, address-families are "
                    "silently dropped."
                ),
            ),
            UnsupportedPath(
                path="/routing/ospf",
                reason=(
                    "OSPF areas / redistribution / interface-level "
                    "cost tuning parse-and-ignore in v1."
                ),
            ),
            UnsupportedPath(
                path="/access-list/extended",
                reason=(
                    "Arista EOS extended ACLs (`ip access-list <name>` "
                    "with `permit/deny tcp/udp/ip ...` ACEs) are Tier 3 "
                    "— auto-translation across vendors risks shipping "
                    "subtly-permissive rules.  Operator must author "
                    "firewall policy manually."
                ),
            ),
            UnsupportedPath(
                path="/access-list/standard",
                reason=(
                    "Standard ACLs (numbered 1-99 / 1300-1999, or "
                    "named `ip access-list standard <name>`) are "
                    "Tier 3 — see `/access-list/extended`."
                ),
            ),
            UnsupportedPath(
                path="/access-list/ipv6",
                reason=(
                    "IPv6 access-lists (`ipv6 access-list <name>`) "
                    "are Tier 3 — see `/access-list/extended`."
                ),
            ),
            # (Per-VRF static routes flipped to ``supported`` — see the
            # supported list above — alongside VRRP + anycast-gateway in
            # Wave B/C.  ``ip route vrf X ...`` now parses onto
            # CanonicalStaticRoute.vrf and renders the ``vrf`` qualifier.)
        ],
    )

    @property
    def capabilities(self) -> CapabilityMatrix:
        return self._CAPS

    # -----------------------------------------------------------------
    # Parse / Render — delegate to sibling modules
    # -----------------------------------------------------------------

    def parse(self, raw: str) -> CanonicalIntent:
        from ..._tier3_detection import detect_tier3_sections_iosxe_cli

        intent = parse_intent(raw)
        # Surface Tier-3 stanza headers (ACLs, route-maps, crypto, QoS)
        # the parser deliberately drops — see
        # netcanon/migration/_tier3_detection.py.  Notification-only.
        # Read from the text the parser read: a banner's (or any other
        # body's) lines up to its ``EOF`` are text, not stanzas.  After
        # them, the rows the parser itself made: a sub-interface whose
        # tag statement it does not read whole, and each line in column
        # 0 that no reader takes.
        intent.dropped_tier3_sections = list(dict.fromkeys([
            *detect_tier3_sections_iosxe_cli(without_bodies(raw)),
            *intent.dropped_tier3_sections,
        ]))
        return intent

    def render(self, tree: Any) -> str:
        return render_intent(tree)

    def aggregate_written_for(self, lag_name: str) -> bool:
        """A member is written into ``channel-group <N>`` only where
        the LAG's name is a ``Port-Channel<N>`` or a name EOS reads
        as one (:func:`.render.lag_channel`)."""
        return lag_channel(lag_name) is not None

    def render_warnings(self, tree: Any) -> list[str]:
        """The warnings every target gives, and one for each review
        line of the output's DHCP server: a pool not written, not
        served on the interface the source serves it on, or written
        without a range, a lease, a domain or DNS servers it states
        (:mod:`.dhcp_pools`)."""
        warnings = super().render_warnings(tree)
        if isinstance(tree, CanonicalIntent):
            from ...canonical.transforms import synthesize_svis_from_vlan_l3
            interfaces = [*tree.interfaces, *synthesize_svis_from_vlan_l3(tree)]
            warnings += render_pools(tree.dhcp_servers, interfaces).warnings
        return warnings

    def refuses_snmpv3_user(self, user: Any, source_vendor: str) -> bool:
        """The question the renderer asks of an SNMPv3 user
        (:func:`.render.refuses_snmpv3_user`)."""
        return _refuses_snmpv3_user(user, source_vendor)

    # -----------------------------------------------------------------
    # Cross-vendor port-name translation
    # -----------------------------------------------------------------

    def classify_port_name(self, name: str):
        return _port_names.classify_port_name(name)

    def format_port_identity(self, identity) -> str | None:
        return _port_names.format_port_identity(identity)

    # -----------------------------------------------------------------
    # Auto-detection probe (R5)
    # -----------------------------------------------------------------

    @classmethod
    def probe(cls, raw_prefix: str) -> tuple[int, str] | None:
        """Detect Arista EOS running-config.

        Signals:
          * ``! device: ... EOS-`` banner in the header (strongest —
            EOS is the only vendor that stamps this line on `show
            running-config` output).
          * ``transceiver qsfp default-mode 4x10G`` / ``Arista`` /
            ``daemon TerminAttr`` — EOS-native stanzas.
          * ``Port-Channel`` (capital C) distinct from Cisco's ``Port-
            channel`` (lower c).
        """
        # XML / JSON shape — shared helper tolerates leading shell-echo
        # / banner framing so real captures don't bypass the guard.
        if detect_input_shape(raw_prefix) is not None:
            return None
        if re.search(r"^![^\S\n]*device:.*EOS-", raw_prefix, re.MULTILINE):
            return (98, "Arista EOS '! device: ... EOS-' banner present")
        # EOS software image: the ``.swi`` (SWitch Image) extension on a
        # ``boot system`` line is Arista-unique (Cisco boots ``.bin``), and
        # real captures carry it even without the ``! device:`` banner.
        # Tolerate a leading ``! `` (the boot line is often a header comment).
        # Without this, marker-light EOS configs (mlag/BGP topologies) fell
        # through to cisco_iosxe_cli — surfaced by the dogfood detection
        # label-noise sweep (batfish eos_mlag / arista-originator detected as
        # cisco_iosxe_cli at margin 70-90).
        if re.search(r"^!?[^\S\n]*boot system\b.*\.swi\b", raw_prefix, re.MULTILINE):
            return (95, "Arista EOS boot image (.swi)")
        # RANCID / oxidized collection header — an explicit, operator-tool
        # vendor declaration (real config repos carry it).  Zero false-positive
        # (it names the vendor) and higher-signal than IOS-lookalike content,
        # so marker-light EOS (dhcp-relay / interface / misc feature snippets)
        # stops falling through to cisco_iosxe_cli.  Same dogfood label-noise
        # finding as the .swi marker above.
        if re.search(r"^![^\S\n]*RANCID-CONTENT-TYPE:[^\S\n]*arista\b",
                     raw_prefix, re.MULTILINE | re.IGNORECASE):
            return (97, "RANCID-CONTENT-TYPE: arista header")
        hits = 0
        if re.search(r"^daemon TerminAttr", raw_prefix, re.MULTILINE):
            hits += 1
        if re.search(
            r"^transceiver qsfp default-mode", raw_prefix, re.MULTILINE,
        ):
            hits += 1
        if re.search(
            r"^interface Ethernet\d+(?:/\d+)?[^\S\n]*$",
            raw_prefix, re.MULTILINE,
        ):
            hits += 1
        if re.search(
            r"^interface Port-Channel\d+[^\S\n]*$",
            raw_prefix, re.MULTILINE,
        ):
            hits += 1
        if re.search(
            r"^management api http-commands[^\S\n]*$",
            raw_prefix, re.MULTILINE,
        ):
            hits += 1
        if hits >= 3:
            return (92, f"{hits} Arista EOS grammar markers present")
        if hits == 2:
            return (72, "partial Arista EOS grammar match")
        return None
