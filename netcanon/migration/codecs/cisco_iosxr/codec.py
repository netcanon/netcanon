"""
``CiscoIOSXRCodec`` — bidirectional codec for Cisco IOS-XR
``show running-config`` text.

Targets the ASR 9000, NCS 5500 / 540 / 560 / 5700 / 8000, and CRS
series — Cisco's service-provider routing NOS.  Distinct vendor identity
from ``cisco_iosxe`` / ``cisco_nxos``: a different CLI grammar (4-segment
port names, top-level ``vrf`` stanzas, ``route-policy`` instead of
``route-map``, ``ipv4 address`` inside interfaces), a different
``CapabilityMatrix``, and a different render path.

Module layout mirrors the ``cisco_iosxe_cli`` / ``cisco_nxos`` post-split
shape:

* ``codec.py`` (this file) — the class with metadata / capabilities /
  probe / port-name delegates.  ``parse()`` / ``render()`` are one-line
  delegators to the sibling modules.
* ``parse.py`` — line-scan + per-stanza dispatch over IOS-XR text.
* ``render.py`` — canonical tree → IOS-XR running-config text.
* ``port_names.py`` — cross-vendor 4-segment port-name bridge.

``iter_xpaths`` is inherited from :class:`CodecBase`, which walks a
``CanonicalIntent`` via the shared ``canonical.xpath_walker`` — IOS-XR
introduces no new canonical xpaths, so no override is needed (#64).

This codec lands in four phases (see
``docs/v0.2.0-planning/04-iosxr-codec/``).  **Phases 1-2 are complete.**
Phase 1: hostname, domain, interfaces (4-segment physical / Loopback /
MgmtEth / Bundle-Ether / sub-interfaces, with IPv4 dotted-mask + IPv6
CIDR + description / admin-state / mtu), and default-VRF ``router
static`` routes.  Phase 2 adds: top-level ``vrf <name>`` stanzas +
``import|export route-target`` blocks → routing-instances; the
route-distinguisher harvested from / rendered to ``router bgp <asn> /
vrf <name> / rd`` (IOS-XR keeps the RD in the BGP process, not the
``vrf`` stanza — declared lossy); per-interface ``vrf <name>``
membership; ``Bundle-Ether`` LAGs (``bundle id <N> mode <m>``); local
users (``username`` block → group + secret); per-VRF ``router static``
routes; and sub-interface ``encapsulation dot1q`` → synthesised VLAN
records.  Shipped ``bidirectional`` (not the dossier's transient
``parse_only``) because the repo forbids a ``parse_only`` + ``cli-*``
codec (``TestNoOrphanedParseOnlyCliCodec``) — same call the NX-OS codec
made.  SNMP is read and written for its communities, location,
contact and v1/v2c trap hosts (:mod:`.snmp`); SNMPv3 users, the
SP-routing / ``route-policy``
/ MPLS / ``l2vpn`` Tier-3 stanzas remain ``unsupported`` in the matrix
below — Phase 3 surfaces them on ``dropped_tier3_sections`` (the
``detect_tier3_sections_iosxr`` notification banner) rather than
translating them.  ``certainty`` is ``certified`` (Phase 4) — the
real-capture corpus in ``tests/fixtures/real/cisco_iosxr/`` spans 10
configs from two independent sources (7 ``batfish/lab-validation`` +
3 ``ios-xr/xrd-tools`` covering IS-IS / SR-MPLS / SRv6-L3VPN grammar
batfish lacks), all parsing + round-tripping cleanly — well past the
``base.py`` "≥3 real captures" bar.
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
from ..._roles import level_between_not_kept
from ..._snmp_clients import CLIENTS_NOT_WRITTEN
from ...canonical.intent import CanonicalIntent
from .._helpers import a_member_line_is_written_for
from .._input_shape import detect_input_shape
from ..base import CodecBase
from ..registry import register
from . import port_names as _port_names
from .dhcp_clients import left_out
from .parse import parse_intent, without_banner_bodies
from .render import render_intent

#: Every walkable path this codec writes nothing for -- a record it has
#: no form for, or a field of a record declared unsupported -- by the
#: reason.  ``CapabilityMatrix.classify`` is an exact-string match and an
#: undeclared path is ``supported``, so a record declared unsupported
#: left each field under it reported as translated.  Spread into
#: ``_CAPS.unsupported``; ``tests/unit/migration/
#: test_a_supported_path_is_written.py`` holds the matrix to the render.
_NOT_RENDERED: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "No HSRP is written, so neither is the version of an HSRP "
        "group (`standby version 2` on IOS-XE, `hsrp version 2` on "
        "NX-OS).",
        ("/interfaces/interface/vrrp-groups/group/hsrp-version",),
    ),
    (
        "No DHCP pool is written (`/dhcp-servers/pool` is unsupported), so "
        "no field of one is: its range, its interface, its gateway, DNS "
        "servers, domain and lease go with it.",
        (
            "/dhcp-servers/pool/range",
            "/dhcp-servers/pool/interface",
            "/dhcp-servers/pool/gateway",
            "/dhcp-servers/pool/dns-servers",
            "/dhcp-servers/pool/domain-name",
            "/dhcp-servers/pool/lease-time",
            "/dhcp-servers/pool/more-ranges",
        ),
    ),
    (
        "No IPv4 virtual gateway is written "
        "(`ipv4/address/virtual-gateway-address` is unsupported), so "
        "neither is the MAC that goes with one.",
        ("/interfaces/interface/ipv4/address/virtual-gateway-mac",),
    ),
    (
        "No IPv6 virtual gateway is written "
        "(`ipv6/address/virtual-gateway-address` is unsupported), so "
        "neither is the MAC that goes with one.",
        ("/interfaces/interface/ipv6/address/virtual-gateway-mac",),
    ),
    (
        "No VRRP group is written (`vrrp-groups/group` is unsupported), so "
        "neither are its tracked interfaces, its other virtual IPs, its "
        "virtual MAC or its VRRP version.",
        (
            "/interfaces/interface/vrrp-groups/group/track-interfaces",
            "/interfaces/interface/vrrp-groups/group/track-decrements",
            "/interfaces/interface/vrrp-groups/group/virtual-ips",
            "/interfaces/interface/vrrp-groups/group/virtual-mac",
            "/interfaces/interface/vrrp-groups/group/vrrp-version",
        ),
    ),
    (
        "No VXLAN VNI is written (`/vxlan-vnis/vni` is unsupported), so "
        "neither is its VLAN, its multicast group or its flood list.",
        (
            "/vxlan-vnis/vlan-id",
            "/vxlan-vnis/mcast-group",
            "/vxlan-vnis/flood-list",
        ),
    ),
    (
        "No SNMPv3 user is read or written on IOS XR (see "
        "/snmp/v3-user/group), so no host sent SNMPv3 notifications is "
        "either: such a host is a comment line.",
        (
            "/snmp/trap-host/v3-user",
            "/snmp/v3-user",
            "/snmp/v3-user/auth-passphrase",
            "/snmp/v3-user/engine-id",
            "/snmp/v3-user/group-access",
        ),
    ),
)


#: Every walkable path this codec writes only in some cases, or a record
#: it writes without the field, by the reason.  Spread into
#: ``_CAPS.lossy`` (severity ``warn``: the job says so and stays
#: ``completed``); ``tests/unit/migration/
#: test_a_supported_path_is_written.py`` holds the matrix to the render.
_DROPPED: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "A DHCP client (`ipv4 address dhcp`, `ipv6 address dhcp`) is "
        "read on every interface and written on a management port and on "
        "a `BVI`, the two kinds Cisco gives it for: another interface is "
        "written without one, and a row of the job names it.  Beside a static "
        "address of its family the client is left out under a review "
        "line.  Each holds the job `partial`.",
        (
            "/interfaces/interface/dhcp-client",
            "/interfaces/interface/dhcp-client-v6",
        ),
    ),
    (
        "IOS-XR EVPN is a Tier-3 `l2vpn` / `evpn` surface the codec does "
        "not model: a VRF's L3 VNI is not written.",
        ("/routing-instances/instance/l3-vni",),
    ),
    (
        "IOS-XR has no VLAN database: a VLAN is written only as the "
        "`encapsulation dot1q` tag of a sub-interface that carries it. A "
        "VLAN no sub-interface carries is not written, and no VLAN's name, "
        "description or port lists are.",
        (
            "/vlans/vlan/id",
            "/vlans/vlan/name",
            "/vlans/vlan/description",
            "/vlans/vlan/tagged-ports",
            "/vlans/vlan/untagged-ports",
        ),
    ),
    (
        "A MAC-VRF is written as a VRF of its name, with the MAC-VRF's route "
        "distinguisher and route targets: a VRF the source does not have.  A "
        "`! review:` line says so.",
        ("/routing-instances/instance/mac-vrf-of-no-vlan",),
    ),
)


@register
class CiscoIOSXRCodec(CodecBase):
    """Bidirectional codec for Cisco IOS-XR ``show running-config`` output."""

    name: ClassVar[str] = "cisco_iosxr"
    #: See ``CodecBase.local_user_target_label``.
    local_user_target_label: ClassVar[str | None] = "Cisco IOS-XR"
    version_hint: ClassVar[str | None] = "6.x / 7.x"
    input_format: ClassVar[str] = "cli-iosxr"
    direction: ClassVar[str] = "bidirectional"
    certainty: ClassVar[str] = "certified"
    canonical_model: ClassVar[str] = "openconfig-lite"
    description: ClassVar[str] = (
        "Paste the output of `show running-config` from a Cisco IOS-XR "
        "device (ASR 9000 / NCS 5500 / 8000 / 540 series).  XR uses "
        "4-segment port names (GigabitEthernet0/0/0/0), `vrf` as a "
        "top-level stanza, and `route-policy` instead of `route-map` — "
        "use the `cisco_iosxe_cli` codec for Catalyst / ASR1k / ISR "
        "captures."
    )
    sample_input: ClassVar[str] = (
        "!! IOS XR Configuration 6.6.2\n"
        "!\n"
        "hostname Router\n"
        "domain name example.com\n"
        "!\n"
        "interface Loopback0\n"
        " ipv4 address 10.255.0.1 255.255.255.255\n"
        "!\n"
        "interface GigabitEthernet0/0/0/0\n"
        " description WAN uplink\n"
        " ipv4 address 198.51.100.1 255.255.255.252\n"
        "!\n"
        "interface MgmtEth0/RP0/CPU0/0\n"
        " ipv4 address 192.168.1.1 255.255.255.0\n"
        "!\n"
        "router static\n"
        " address-family ipv4 unicast\n"
        "  0.0.0.0/0 198.51.100.2\n"
        " !\n"
        "!\n"
        "end\n"
    )
    output_extension: ClassVar[str] = "cfg"

    # The render writes no RADIUS server (``/radius-servers`` is
    # unsupported in the matrix below), so the RADIUS pane shows the
    # amber banner when this codec is the target.  Held to the render
    # by tests/unit/migration/test_server_rename.py.
    unsupported_rename_categories: ClassVar[frozenset[str]] = frozenset({"radius"})

    #: IOS XR reads an interface name in any letter case as the one interface.
    #: See ``CodecBase.port_names_case_sensitive``.
    port_names_case_sensitive: ClassVar[bool] = False

    _CAPS: ClassVar[CapabilityMatrix] = CapabilityMatrix(
        adapter="cisco_iosxr",
        vendor_id="cisco_iosxr",
        version_range="6.x / 7.x",
        device_classes=[DeviceClass.router],
        supported=[
            "/interfaces/interface/config/ip-mtu",  # an IP MTU of its own: `ipv4 mtu`
            "/interfaces/interface/config/ip-mtu-beside-mtu",  # `ipv4 mtu` beside the interface MTU
            "/interfaces/interface/config/ipv6-mtu",  # an IPv6 MTU of its own: `ipv6 mtu`
            "/interfaces/interface/config/ipv6-mtu-beside-mtu",  # `ipv6 mtu` beside the interface MTU
            # System
            "/system/hostname",
            # `clock timezone <label> <name>` (IOS XR 7.x), and the
            # offset form of 32-bit IOS XR read as IOS-XE's.
            "/system/timezone",
            # SNMP (:mod:`.snmp`): `snmp-server community <c> RO|RW`,
            # `location`, `contact`, and a v1/v2c host written with
            # `udp-port 162`, read where its line states that port.
            "/snmp/community",
            "/snmp/community/read-write",
            "/snmp/community/more-than-one",
            "/snmp/location",
            "/snmp/contact",
            "/snmp/trap-host",
            "/snmp/trap-host/inform",
            "/snmp/trap-host/community",
            # Management plane — DNS / NTP / syslog (promotion #13): parse
            # harvest + render (`domain name-server` / `ntp` block / `logging
            # <ip>`).  `/system/domain` was already wired (classify-default).
            "/system/dns-server",
            "/system/ntp-server",
            "/system/syslog-server",
            # Interfaces — name + basic L3
            "/interfaces/interface/name",
            "/interfaces/interface/config/description",
            "/interfaces/interface/config/enabled",
            "/interfaces/interface/config/mtu",
            "/interfaces/interface/ipv4/address/ip",
            "/interfaces/interface/ipv4/address/prefix-length",
            "/interfaces/interface/ipv6/address/ip",
            "/interfaces/interface/ipv6/address/prefix-length",
            # Phase 2 — per-interface VRF membership (bare `vrf <name>`)
            "/interfaces/interface/config/vrf",
            # GAP 7 — routed sub-interface 802.1Q tag on the interface
            # (`encapsulation dot1q N`), distinct from the synthesised
            # VLAN id-list below.
            "/interfaces/interface/dot1q-vlan",
            # `encapsulation dot1q N second-dot1q M`: both tags 802.1Q.
            "/interfaces/interface/dot1q-inner-vlan",
            # A tunnel's mode and two ends: `tunnel mode gre ipv4`,
            # `tunnel source <interface | IPv4>`, `tunnel destination
            # <IPv4>`.  Another mode, or an end that is not an IPv4
            # address, is a review line (render._tunnel_lines).
            "/interfaces/interface/tunnel-type",
            "/interfaces/interface/tunnel-source-address",
            "/interfaces/interface/tunnel-source-interface",
            "/interfaces/interface/tunnel-destination",
            # Phase 2 — sub-interface `encapsulation dot1q` → synthesised
            # VLAN id-list (no port membership; name always empty)
            # /vlans/vlan/id: written only in some cases, see _DROPPED.
            # /vlans/vlan/name: written only in some cases, see _DROPPED.
            # Static routes — default VRF + per-VRF (`router static / vrf`)
            "/routing/static-route",
            "/routing/static-route/vrf",
            # Phase 2 — VRF.  Name / description / route-target import+export
            # round-trip cleanly (implicit-supported).  The container
            # `/routing-instances/instance` classifies lossy (declared below —
            # the route-distinguisher must be read from / rendered to the
            # `router bgp` block), so it is intentionally NOT listed supported.
            # Phase 2 — Bundle-Ether LAGs (`bundle id <N> mode <m>`)
            "/lags/lag/name",
            "/lags/lag/members",
            "/lags/lag/mode",
            # Phase 2 — local users (`username` block → group + secret)
            "/local-users/user/name",
            "/local-users/user/hashed-password",
        ],
        lossy=[
            LossyPath(
                path="/lags/lag/balancing",
                reason=BALANCING_NOT_WRITTEN,
                severity="warn",
            ),
            level_between_not_kept(
                "with `group operator`"
            ),
            LossyPath(
                path="/local-users/user/role",
                reason=(
                    "A local user's role is a name of the platform that defines"
                    " it.  It is written as it stands only from a config of IOS"
                    " XR.  From another platform the account is given `group "
                    "root-lr` at privilege 15 and `group operator` below it, "
                    "chosen from the privilege level; the source's role is not "
                    "carried."
                    "  An account in a user group the source config defines is "
                    "written under a `review:` line onto IOS XR, since what the"
                    " group grants is not translated, and the job is `partial`."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/routing-instances/instance/instance-type",
                reason=(
                    "Renders the VRF as a plain `vrf <name>` block (see "
                    "/routing-instances/instance), which has no mac-vrf form, so "
                    "the mac-vrf vs vrf instance-type discriminator downgrades to "
                    "vrf on render. Declared lossy so validate_against surfaces the "
                    "loss instead of reporting severity:ok (audit e5b77d7, PR-2c)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/ipv4/address/ip",
                reason=(
                    "IOS XR has no VLAN interface: it routes a VLAN on a BVI, in "
                    "a bridge domain with the VLAN's ports, and neither is made "
                    "here.  An interface the source config states for the VLAN "
                    "keeps its own stanza, with the address.  An address with no "
                    "such interface is given in a comment line, and the job is "
                    "`partial`."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/ipv4/address/secondary-ip",
                reason=(
                    "As /vlans/vlan/ipv4/address/ip: a VLAN's further address "
                    "with no interface in the source config is given in a "
                    "comment line, for a BVI to be added by hand."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/ipv4/address/virtual-gateway-address",
                reason=(
                    "The shared gateway address of a VLAN with no interface in "
                    "the source config is not written: on IOS XR it goes on the "
                    "VLAN's BVI, which is not made here (see "
                    "/vlans/vlan/ipv4/address/ip)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/ipv4/address/virtual-gateway-mac",
                reason=(
                    "The MAC of a VLAN's shared gateway address is not written: "
                    "on IOS XR it goes on the VLAN's BVI, which is not made here "
                    "(see /vlans/vlan/ipv4/address/ip)."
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
            LossyPath(
                path="/interfaces/interface/config/type",
                reason=(
                    "CLI parser infers interface type from the name "
                    "prefix (GigabitEthernet -> ethernetCsmacd, Loopback "
                    "-> softwareLoopback, Bundle-Ether -> ieee8023adLag, "
                    "MgmtEth -> ethernetCsmacd, tunnel-ip/te -> tunnel) "
                    "and from the prefix alone: a sub-interface has its "
                    "port's type, and a name whose prefix is not listed "
                    "(BVI, nve) is 'other'."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/4th-port-segment",
                reason=(
                    "IOS-XR port names use 4 segments (rack/slot/"
                    "module/port) while the cross-vendor PortIdentity "
                    "supports only 3 (stack/module/port).  The RACK "
                    "segment is kept in PortIdentity.meta['iosxr_rack'] "
                    "for the same-vendor round-trip and is not carried "
                    "cross-vendor (it is 0 on every non-clustered "
                    "system).  Slot, module and port are carried onto "
                    "IOS-XE, NX-OS and Junos; on every other target "
                    "ports of two cards can share one name, and a target "
                    "that counts ports from 1 writes port 0 and port 1 "
                    "of a card as one port -- the job is partial and "
                    "lists them in fused_ports, a sub-interface with its "
                    "port.  Operators must verify port mappings via the "
                    "rename modal."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/routing-instances/instance",
                reason=(
                    "VRF declarations (`vrf <name>` + `address-family "
                    "ipv4 unicast` / `import|export route-target`) and "
                    "per-interface `vrf <name>` membership parse + render "
                    "cleanly, but `route_distinguisher` must be read from "
                    "/ rendered to the BGP block (`router bgp <asn> / vrf "
                    "<name> / rd <rd>`) — IOS-XR keeps the RD there, not "
                    "in the `vrf` stanza.  Phase 2 wires a minimal "
                    "BGP-RD harvest + a minimal `router bgp` RD-carrier "
                    "on render whose ASN is derived from the RD's "
                    "administrator field (the `<asn>:<nn>` convention); a "
                    "config whose BGP ASN differs from the RD "
                    "administrator re-emits the RD's ASN (the RD itself "
                    "round-trips), and where no RD names an AS number "
                    "the block is `router bgp 65000`, a placeholder, "
                    "under a review line.  An XR source with no "
                    "`router bgp` stanza keeps route_distinguisher='' on "
                    "round-trip.  `l3_vni` (EVPN Type-5) is not modelled "
                    "— IOS-XR EVPN is a Tier-3 `l2vpn` / `evpn` surface."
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
                path="/interfaces/interface/vrrp-groups/group",
                reason=(
                    "VRRP / FHRP redundancy groups are out of the v1 IOS-XR "
                    "scope; the group is dropped on migration."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/mode",
                reason=(
                    "VRRP / FHRP is out of the v1 IOS-XR scope (see the group "
                    "anchor); the FHRP mode is dropped."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/priority",
                reason=(
                    "VRRP / FHRP is out of the v1 IOS-XR scope (see the group "
                    "anchor); the election priority is dropped."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/preempt",
                reason=(
                    "VRRP / FHRP is out of the v1 IOS-XR scope (see the group "
                    "anchor); the preempt flag is dropped."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/advertisement-interval",
                reason=(
                    "VRRP / FHRP is out of the v1 IOS-XR scope (see the group "
                    "anchor); the advertisement interval is dropped."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/authentication",
                reason=(
                    "VRRP / FHRP is out of the v1 IOS-XR scope (see the group "
                    "anchor); the FHRP authentication is dropped."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/virtual-ipv6s",
                reason=(
                    "VRRP / FHRP is out of the v1 IOS-XR scope (see the group "
                    "anchor); the IPv6 virtual addresses are dropped."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/description",
                reason=(
                    "VRRP / FHRP is out of the v1 IOS-XR scope (see the group "
                    "anchor); the group description is dropped."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/ipv4/address/virtual-gateway-address",
                reason=(
                    "IOS-XR has no VARP / anycast-gateway grammar; render "
                    "emits only the standard `ipv4 address` line, so a "
                    "canonical anycast virtual-gateway address is dropped "
                    "entirely on render while the interface + primary "
                    "address survive (silent-loss guard, Bucket-C stage 3)."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/ipv6/address/virtual-gateway-address",
                reason=(
                    "Mirror of the IPv4 case — no IOS-XR IPv6 anycast-"
                    "gateway grammar; the canonical anycast virtual-gateway "
                    "address drops on render (silent-loss guard, Bucket-C "
                    "stage 3)."
                ),
            ),
            UnsupportedPath(
                path="/anycast-gateway-mac",
                reason=(
                    "Companion to the anycast virtual-gateway entries above: "
                    "IOS-XR has no VARP / distributed-anycast-gateway grammar, "
                    "so the chassis-wide anycast-gateway MAC is dropped on "
                    "render. Previously undeclared (classify() fail-opened to "
                    "supported) — Fable review MTX-3."
                ),
            ),
            # ── L2 switchport surface (ENG-01) — this codec has no
            #    Cisco-style access/trunk port model, so the per-port VLAN
            #    membership the walker yields is dropped on render.  Declared
            #    unsupported so a switch→{firewall,router} migration surfaces
            #    the L2 loss instead of reporting `severity: ok`. ──
            UnsupportedPath(
                path="/interfaces/interface/switchport-mode",
                reason="IOS-XR is SP-routing with no L2 switchport model (L2VPN is Tier-3); the mode is dropped.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/access-vlan",
                reason="IOS-XR has no per-port access-VLAN; VLANs are dot1q sub-interfaces — dropped.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/trunk-allowed-vlans",
                reason="IOS-XR has no switchport trunk allowed-list; dropped on render.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/trunk-native-vlan",
                reason="IOS-XR has no switchport native VLAN; dropped on render.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/voice-vlan",
                reason="IOS-XR has no voice-VLAN; dropped on render.",
            ),
            # ── Tier-1/2 surfaces this codec drops on render — declared so the
            #    live validation report flags the loss instead of reporting
            #    `severity: ok` (2026-06 adversarial review #9). ──
            UnsupportedPath(
                path="/dhcp-servers/pool",
                reason="Render emits no DHCP server pool; intent.dhcp_servers are dropped on migration.",
            ),
            UnsupportedPath(
                path="/radius-servers/server/host",
                reason="Render emits no AAA radius-server config; RADIUS host is dropped on migration.",
            ),
            UnsupportedPath(
                path="/radius-servers/server/key",
                reason="Render emits no AAA radius-server config; the RADIUS shared secret is dropped on migration.",
            ),
            # ── SNMP: no SNMPv3 user (:mod:`.snmp`) ──
            UnsupportedPath(
                path="/snmp/trap-host/trap-only-community",
                reason=(
                    "A trap host whose community is none of the device's: "
                    "whether IOS XR, as Cisco documents of IOS, makes a host "
                    "line's community that is no `snmp-server community` a "
                    "community of its own, which any host could query with, is "
                    "not established, so the host is a comment line and is not "
                    "written."
                ),
            ),
            UnsupportedPath(
                path="/snmp/v3-user/auth-protocol",
                reason=(
                    "No SNMPv3 user is read or written on IOS XR; "
                    "the SNMPv3 auth algorithm is dropped on migration."
                ),
            ),
            UnsupportedPath(
                path="/snmp/v3-user/priv-protocol",
                reason=(
                    "No SNMPv3 user is read or written on IOS XR; "
                    "the SNMPv3 privacy cipher is dropped on migration."
                ),
            ),
            UnsupportedPath(
                path="/snmp/v3-user/priv-passphrase",
                reason=(
                    "No SNMPv3 user is read or written on IOS XR; "
                    "the SNMPv3 privacy key is dropped on migration."
                ),
            ),
            UnsupportedPath(
                path="/snmp/v3-user/group",
                reason=(
                    "No SNMPv3 user is read or written on IOS XR; "
                    "the SNMPv3 VACM group is dropped on migration."
                ),
            ),
            # ── Routing protocols — Tier 3 ──
            UnsupportedPath(
                path="/routing/bgp",
                reason=(
                    "IOS-XR `router bgp <asn>` is Tier-3.  Phase 3 adds a "
                    "minimal per-VRF RD harvest; full BGP modeling stays "
                    "unsupported (per-VRF address-family + neighbor-group "
                    "templates diverge from IOS-XE)."
                ),
            ),
            UnsupportedPath(
                path="/routing/ospf",
                reason="`router ospf <pid>` parse-and-ignore (Tier-3).",
            ),
            UnsupportedPath(
                path="/routing/isis",
                reason="`router isis <name>` parse-and-ignore (Tier-3).",
            ),
            UnsupportedPath(
                path="/mpls",
                reason=(
                    "`mpls ldp` / `mpls traffic-eng` / `mpls oam` are "
                    "SP-platform fundamentals with no canonical model; "
                    "Tier-3 banner notes the dropped surface."
                ),
            ),
            # ── Policy primitives — Tier 3 ──
            UnsupportedPath(
                path="/policy/route-policy",
                reason=(
                    "IOS-XR `route-policy NAME ... end-policy` is a "
                    "structured if/elseif/else/endif DSL distinct from "
                    "IOS-XE `route-map` sequence form.  Tier-3 by design "
                    "— parity with Junos `policy-options`."
                ),
            ),
            UnsupportedPath(
                path="/policy/prefix-set",
                reason="`prefix-set NAME ... end-set` set-form list (Tier-3).",
            ),
            UnsupportedPath(
                path="/policy/community-set",
                reason="`community-set NAME ... end-set` set-form list (Tier-3).",
            ),
            UnsupportedPath(
                path="/policy/as-path-set",
                reason="`as-path-set NAME ... end-set` set-form filter (Tier-3).",
            ),
            # ── EVPN / VXLAN — out of v1 scope ──
            UnsupportedPath(
                path="/vxlan-vnis/vni",
                reason=(
                    "IOS-XR VXLAN (NCS 5500 / 540 `nve` interfaces) is "
                    "rare in the SP corpus; no canonical demand surfaced. "
                    "Parse-and-ignore in v1."
                ),
            ),
            UnsupportedPath(
                path="/vxlan-vnis/source-interface",
                reason="See /vxlan-vnis/vni — same scope.",
            ),
            UnsupportedPath(
                path="/vxlan-vnis/source-address",
                reason="See /vxlan-vnis/vni — same scope.",
            ),
            UnsupportedPath(
                path="/vxlan-vnis/udp-port",
                reason="See /vxlan-vnis/vni — same scope.",
            ),
            UnsupportedPath(
                path="/evpn-type5-routes/route",
                reason=(
                    "IOS-XR EVPN runs under top-level `l2vpn` + `evpn` + "
                    "`bridge group` stanzas — grammatically distant from "
                    "the IOS-XE / Arista / NX-OS EVPN model.  No canonical "
                    "mapping in v1."
                ),
            ),
            # ── Firewall / NAT / ACL — Tier 3 ──
            UnsupportedPath(
                path="/access-list/extended",
                reason=(
                    "IOS-XR `ipv4 access-list NAME / N permit ...` is "
                    "Tier-3 — auto-translating ACL semantics across "
                    "vendors risks shipping subtly-permissive rules.  "
                    "Operator authors firewall policy manually.  Parity "
                    "with the IOS-XE codec."
                ),
            ),
            UnsupportedPath(
                path="/access-list/ipv6",
                reason="See /access-list/extended — IPv6 variant.",
            ),
            UnsupportedPath(
                path="/firewall",
                reason=(
                    "IOS-XR firewall features are Tier-3 stateful "
                    "surfaces — never auto-translatable.  Parity with "
                    "IOS-XE codec."
                ),
            ),
            UnsupportedPath(
                path="/nat",
                reason=(
                    "IOS-XR NAT (`nat64` / `cgnat`) is Tier-3.  Operator "
                    "authors NAT manually.  Parity with IOS-XE codec."
                ),
            ),
            # -- Paths this codec writes nothing for (see _NOT_RENDERED). --
            *(
                UnsupportedPath(path=path, reason=reason)
                for reason, paths in _NOT_RENDERED
                for path in paths
            ),
        ],
    )

    @property
    def capabilities(self) -> CapabilityMatrix:
        return self._CAPS

    # -----------------------------------------------------------------
    # Parse / Render — delegate to sibling modules
    # -----------------------------------------------------------------

    def parse(self, raw: str) -> CanonicalIntent:
        from ..._tier3_detection import detect_tier3_sections_iosxr

        intent = parse_intent(raw)
        # Surface Tier-3 stanza headers the parser deliberately drops
        # (BGP / OSPF / IS-IS / MPLS / route-policy / prefix-set / ACLs /
        # l2vpn / evpn).  Notification-only — never read by render.
        # After them, what the parser itself read and left out: a
        # row for each ``interface preconfigure`` stanza, for each
        # kind of banner, and for each kind of line in column 0 that
        # no reader takes.  Read from the text the parser read: a
        # banner's lines are text, not stanzas.
        intent.dropped_tier3_sections = list(dict.fromkeys([
            *detect_tier3_sections_iosxr(without_banner_bodies(raw)),
            *intent.dropped_tier3_sections,
        ]))
        return intent

    def clients_left_out(self, iface: Any) -> tuple[str, ...]:
        """A DHCP client is written on a management port
        (:func:`.dhcp_clients.left_out`)."""
        return left_out(iface)

    def render(self, tree: Any) -> str:
        return render_intent(tree)

    def aggregate_written_for(self, lag_name: str) -> bool:
        """A member is written into the aggregate numbered by the digits
        the LAG's name ends in, and into none where it ends in none
        (:func:`.._helpers.a_member_line_is_written_for`)."""
        return a_member_line_is_written_for(lag_name)

    # -----------------------------------------------------------------
    # Cross-vendor port-name translation (delegated to .port_names)
    # -----------------------------------------------------------------

    def classify_port_name(self, name: str):
        return _port_names.classify_port_name(name)

    def format_port_identity(self, identity) -> str | None:
        return _port_names.format_port_identity(identity)

    # -----------------------------------------------------------------
    # Auto-detection probe
    # -----------------------------------------------------------------

    @classmethod
    def probe(cls, raw_prefix: str) -> tuple[int, str] | None:
        """Detect Cisco IOS-XR ``show running-config`` text.

        Primary marker: the ``!! IOS XR Configuration <version>`` banner
        is unambiguous — no other vendor emits this exact form.

        Without the banner we score IOS-XR-SPECIFIC structural markers:
        4-segment port names + the ``ipv4 address`` keyword (vs IOS-XE
        ``ip address`` / NX-OS ``ip address X/N``), ``MgmtEth`` (XR-only),
        ``Bundle-Ether``, and the ``route-policy`` / ``prefix-set`` DSL
        signatures.  These don't appear in IOS-XE / NX-OS captures, so
        the probe doesn't steal their configs.
        """
        # Reject XML / JSON early (shared shape helper).
        if detect_input_shape(raw_prefix) is not None:
            return None

        if re.search(r"^!![^\S\n]+IOS XR Configuration", raw_prefix, re.MULTILINE):
            return (98, "IOS XR Configuration banner present")

        # RANCID / oxidized collection header — a definitive vendor
        # declaration for marker-light XR captures (bare BGP / SSH
        # snippets lacking the banner and 4-segment ports).  Zero
        # false-positive (it names XR).
        if re.search(r"^![^\S\n]*RANCID-CONTENT-TYPE:[^\S\n]*cisco-xr\b",
                     raw_prefix, re.MULTILINE | re.IGNORECASE):
            return (97, "RANCID-CONTENT-TYPE: cisco-xr header")

        hits = 0
        if re.search(
            r"^interface[^\S\n]+(?:GigabitEthernet|TenGigE|HundredGigE|FortyGigE|"
            r"TwentyFiveGigE|TwoHundredGigE|FourHundredGigE|FastEthernet)"
            r"\d+/\d+/\d+/\d+\b",
            raw_prefix, re.IGNORECASE | re.MULTILINE,
        ):
            hits += 2  # 4-segment physical port — strong XR signal
        if re.search(r"^[^\S\n]+ipv4[^\S\n]+address[^\S\n]+\d", raw_prefix, re.MULTILINE):
            hits += 1
        if re.search(
            r"^interface[^\S\n]+MgmtEth\d+/(?:RP|RSP)\d+/CPU\d+/\d+",
            raw_prefix, re.IGNORECASE | re.MULTILINE,
        ):
            hits += 2  # MgmtEth — XR-only
        if re.search(r"^interface[^\S\n]+Bundle-Ether\d+",
                     raw_prefix, re.IGNORECASE | re.MULTILINE):
            hits += 1
        if re.search(r"^route-policy[^\S\n]+\S+", raw_prefix, re.MULTILINE):
            hits += 1
        if re.search(r"^end-policy[^\S\n]*$", raw_prefix, re.MULTILINE):
            hits += 1
        if re.search(r"^prefix-set[^\S\n]+\S+", raw_prefix, re.MULTILINE):
            hits += 1

        if hits >= 4:
            return (92, f"{hits} IOS-XR grammar markers (banner absent)")
        if hits >= 2:
            return (75, f"{hits} IOS-XR grammar markers")
        return None
