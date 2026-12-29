"""
``CiscoIOSXECLICodec`` — bidirectional codec for Cisco IOS-XE
``show running-config`` text.

Direction: ``bidirectional``.  Certified.

Module layout (post-split):

* ``codec.py`` (this file) — the ``CiscoIOSXECLICodec`` class with
  metadata (capabilities / classvars / probe / port-name delegates).
  ``parse()`` and ``render()`` are one-line delegators to the
  corresponding functions in the sibling modules.
* ``parse.py`` — line-scan + per-stanza dispatch over IOS-XE
  ``show running-config`` text.  Hosts the regex constants, the
  per-block parsers (interfaces / VLANs / SVIs / LAGs / static
  routes / SNMP / DHCP / RADIUS / local users), and helpers like
  ``_infer_type`` / ``_mask_to_prefix``.
* ``render.py`` — canonical tree → IOS-XE running-config text.
  Hosts the render-only helpers (``_prefix_to_mask`` /
  ``_cidr_to_dest_mask`` / ``_extract_lag_number`` /
  ``_split_cisco_hash``).
* ``port_names.py`` — cross-vendor port-name bridge.

``_walk_canonical`` (the canonical-tree xpath walker reused by every
other codec's ``iter_xpaths`` implementation) now lives in
:mod:`netcanon.migration.canonical.xpath_walker` and is **re-exported**
here, so the historical
``from netcanon.migration.codecs.cisco_iosxe_cli.codec import _walk_canonical``
import surface every cross-codec consumer relies on stays intact.

Parser strategy
---------------
IOS ``show running-config`` is a line-oriented, indentation-significant
format.  Interfaces are delimited by ``interface <name>`` lines and
terminated by ``!`` comment lines.  See :mod:`.parse` for the full
walk.  The render path emits the same ``!``-delimited stanzas an
operator would paste back into a console.

Limitations:
    * Routing protocols (BGP/OSPF), ACLs, crypto, AAA-policy,
      QoS, and route-maps are silently skipped on parse and not
      emitted on render — out of canonical scope.
    * Subnet mask → prefix-length conversion handles standard
      contiguous masks only (``255.255.255.0`` → ``/24``).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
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
from ...canonical.intent import CanonicalIntent
from ...canonical.xpath_walker import _walk_canonical
from .._dhcp_pools import MORE_RANGES
from .._helpers import a_member_line_is_written_for
from .._input_shape import detect_input_shape
from ..base import CodecBase
from ..registry import register
from . import port_names as _port_names
from .dhcp_pools import render_pools
from .parse import parse_intent, without_banner_bodies
from .render import _cidr_to_dest_mask, render_intent
from .render import refuses_snmpv3_user as _refuses_snmpv3_user
from .routed_ports import routed_lines

#: Every walkable path this codec writes nothing for -- a record it has
#: no form for, or a field of a record declared unsupported -- by the
#: reason.  ``CapabilityMatrix.classify`` is an exact-string match and an
#: undeclared path is ``supported``, so a record declared unsupported
#: left each field under it reported as translated.  Spread into
#: ``_CAPS.unsupported``; ``tests/unit/migration/
#: test_a_supported_path_is_written.py`` holds the matrix to the render.
_NOT_RENDERED: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "No IPv6 virtual gateway is written "
        "(`ipv6/address/virtual-gateway-address` is unsupported), so "
        "neither is the MAC that goes with one.",
        ("/interfaces/interface/ipv6/address/virtual-gateway-mac",),
    ),
)


#: Every walkable path this codec writes only in some cases, or a record
#: it writes without the field, by the reason.  Spread into
#: ``_CAPS.lossy`` (severity ``warn``: the job says so and stays
#: ``completed``); ``tests/unit/migration/
#: test_a_supported_path_is_written.py`` holds the matrix to the render.
_DROPPED: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "The MAC of a virtual gateway is written only with the gateway the "
        "codec writes, an anycast gateway that is the interface's own "
        "address (see `ipv4/address/virtual-gateway-address`), as the "
        "`mac-address` of that interface: the MAC of any other virtual "
        "gateway is dropped with it.  IOS-XE has no line for a MAC of the "
        "whole switch, so one that no such interface uses is not written.",
        (
            "/interfaces/interface/ipv4/address/virtual-gateway-mac",
            "/anycast-gateway-mac",
        ),
    ),
    (
        "IOS-XE writes VRRP (`vrrp`) and HSRP (`standby`): a group of "
        "another protocol (CARP) is not written, a `! review:` line in its "
        "interface says so, and the redundancy has to be made again on the "
        "target.",
        ("/interfaces/interface/vrrp-groups/group",),
    ),
    (
        "The codec writes a virtual MAC for an HSRP group only (`standby "
        "<group> mac-address`): the MAC of a VRRP group is dropped, and the "
        "group uses its platform's own.",
        ("/interfaces/interface/vrrp-groups/group/virtual-mac",),
    ),
    (
        "IOS-XE takes an IPv6 virtual address of a VRRP group in version 3 "
        "alone, as a `vrrp <group> address-family ipv6` block whose primary "
        "address is link-local.  A group whose source states a link-local "
        "virtual address is written so, with each other address the "
        "interface has a subnet for; any other address is not written, and "
        "a `! review:` line says so.  The version is the device's, so every "
        "other VRRP group is version 3 too, which has no authentication.",
        ("/interfaces/interface/vrrp-groups/group/virtual-ipv6s",),
    ),
    (
        "A MAC-VRF is written as a VRF of its name, with the MAC-VRF's route "
        "distinguisher and route targets: a VRF the source does not have.  A "
        "`! review:` line says so.",
        ("/routing-instances/instance/mac-vrf-of-no-vlan",),
    ),
)


@register
class CiscoIOSXECLICodec(CodecBase):
    """Bidirectional codec for Cisco IOS-XE ``show running-config`` output.

    Shares ``vendor_id=cisco_iosxe`` with the NETCONF codec — both
    target the same vendor YAML.
    """

    name: ClassVar[str] = "cisco_iosxe_cli"
    #: See ``CodecBase.local_user_target_label``.
    local_user_target_label: ClassVar[str | None] = "Cisco IOS-XE"
    #: See ``CodecBase.writes_radius_servers``.
    writes_radius_servers: ClassVar[bool] = True
    version_hint: ClassVar[str | None] = "15.x / 16.x / 17.x"
    input_format: ClassVar[str] = "cli-ios"
    direction: ClassVar[str] = "bidirectional"
    certainty: ClassVar[str] = "certified"
    canonical_model: ClassVar[str] = "openconfig-lite"
    description: ClassVar[str] = (
        "Paste the output of `show running-config`.  This is the text "
        "your existing backup collector already captures — you can also "
        "pick a stored Cisco config from the dropdown."
    )
    sample_input: ClassVar[str] = (
        '!\n'
        'version 17.9\n'
        'hostname Router\n'
        '!\n'
        'interface GigabitEthernet0/0/0\n'
        ' description WAN uplink\n'
        ' ip address 198.51.100.1 255.255.255.252\n'
        ' no shutdown\n'
        '!\n'
        'interface Loopback0\n'
        ' description Router-ID\n'
        ' ip address 10.255.0.1 255.255.255.255\n'
        '!\n'
        'end\n'
    )
    output_extension: ClassVar[str] = "cfg"

    #: IOS reads an interface name in any letter case as the one interface.
    #: See ``CodecBase.port_names_case_sensitive``.
    port_names_case_sensitive: ClassVar[bool] = False

    #: Cisco's ``interface`` command reference (the Interface and
    #: Hardware Component book, with ASR 1000 and ISR 4000 history;
    #: the IOS XE Catalyst SD-WAN reference for 17.x says the same)
    #: gives a sub-interface number "in the range 1 to 4294967293".
    #: See ``CodecBase.largest_unit``.
    largest_unit: ClassVar[int | None] = 4294967293

    #: See ``CodecBase.vlans_have_only_a_name``.
    vlans_have_only_a_name: ClassVar[bool] = True
    #: See ``CodecBase.writes_vlans_out_of_service``.
    writes_vlans_out_of_service: ClassVar[bool] = True

    _CAPS: ClassVar[CapabilityMatrix] = CapabilityMatrix(
        adapter="cisco_iosxe_cli",
        vendor_id="cisco_iosxe",
        version_range="15.x+",
        device_classes=[DeviceClass.router, DeviceClass.switch],
        supported=[
            "/interfaces/interface/config/ip-mtu",  # an IP MTU of its own: `ip mtu`
            "/interfaces/interface/config/ip-mtu-beside-mtu",  # `ip mtu` beside the interface MTU
            "/interfaces/interface/config/ipv6-mtu",  # an IPv6 MTU of its own: `ipv6 mtu`
            "/interfaces/interface/config/ipv6-mtu-beside-mtu",  # `ipv6 mtu` beside the interface MTU
            "/system/hostname",
            # ``clock timezone``: UTC and an offset all year; a named zone is
            # a review line (netcanon/migration/_time_zones.py).
            "/system/timezone",
            "/system/syslog-server",   # promotion #1 — `logging host <ip>` harvest + render
            "/interfaces/interface/name",
            "/interfaces/interface/config/description",
            "/interfaces/interface/config/enabled",
            "/interfaces/interface/ipv4/address/ip",
            "/interfaces/interface/ipv4/address/prefix-length",
            "/interfaces/interface/ipv6/address/ip",         # GAP-EVPN-3
            "/interfaces/interface/ipv6/address/prefix-length",  # GAP-EVPN-3
            "/interfaces/interface/dhcp-client-v6",          # IPv6 DHCPv6 / SLAAC
            # Every run a pool hands out is read, and a pool's runs are
            # written as the exclusions around them (.dhcp_pools).
            MORE_RANGES,
            "/interfaces/interface/tunnel-type",             # GRE / IPIP / IPSEC / VXLAN discriminator
            # A tunnel's two ends: `tunnel source`, `tunnel destination`.
            "/interfaces/interface/tunnel-source-address",
            "/interfaces/interface/tunnel-source-interface",
            "/interfaces/interface/tunnel-destination",
            "/interfaces/interface/dot1q-vlan",              # GAP 7: routed-subif `encapsulation dot1Q N`
            "/interfaces/interface/dot1q-inner-vlan",        # `encapsulation dot1Q N second-dot1q M`
            "/interfaces/interface/dot1q-native",            # `encapsulation dot1Q N native`
            # ``switchport voice vlan <N>`` — parsed (_SWITCHPORT_VOICE_RE)
            # and rendered, so it fully round-trips same-vendor (blind-audit
            # 65f9c01 #11; targets that can't carry it declare it unsupported).
            # The sibling L2 surfaces (switchport-mode / access-vlan / trunk-*)
            # also round-trip but ride the classify() default; declared here
            # because the audit named voice-vlan specifically.
            "/interfaces/interface/voice-vlan",
            "/vlans/vlan/id",
            "/vlans/vlan/name",
            "/routing/static-route",
            "/routing/static-route/vrf",          # v0.2.0 — per-VRF binding (ip route vrf <NAME>)
            # Tier 2 — SNMP
            "/snmp/community",
            "/snmp/community/read-write",
            "/snmp/community/more-than-one",
            "/snmp/location",
            "/snmp/contact",
            "/snmp/trap-host",
            "/snmp/trap-host/inform",
            "/snmp/trap-host/community",
            "/snmp/trap-host/v3-user",
            "/snmp/v3-user",
            # Wave B (v0.2.0) — VRRP groups.  Parses the
            # ``vrrp <vrid> ip|ipv6|priority|preempt|description|
            # authentication|track|timers`` family inside ``interface``
            # stanzas; renders the classic single-line per-attribute
            # form (15.x onward), or the blocks of version 3 where a
            # group has an IPv6 virtual address to write.  HSRP
            # ``standby`` lines are read and written through ``_hsrp.py``.
            # /interfaces/interface/vrrp-groups/group: written only in some cases, see _DROPPED.
            # NB: ``/interfaces/interface/ipv4/address/virtual-gateway-address``
            # is declared LOSSY below — an anycast gateway is written only
            # where it is the interface's own address (vga == ip); a separate
            # cross-vendor VARP VIP (vga != ip) drops on render.
            # /anycast-gateway-mac: written only in some cases, see _DROPPED.
            # VXLAN-EVPN (promotion #16) — L2 VLAN↔VNI + VTEP source +
            # per-VNI multicast group.  Parse intercepts ``interface nve1``
            # (mirrors cisco_nxos) and correlates the ``vlan configuration N
            # / member [evpn-instance M] vni V`` bindings; render re-emits
            # both.  The L3VNI→VRF binding (``member vni V vrf <name>``) rides
            # /routing-instances/instance/l3-vni.  Head-end static ingress-
            # replication (/vxlan-vnis/flood-list) + a custom VXLAN UDP port
            # (/vxlan-vnis/udp-port) are declared lossy below.
            "/vxlan-vnis/vni",
            "/vxlan-vnis/source-interface",
            "/vxlan-vnis/mcast-group",
            # The VTEP's address is written as the interface that holds
            # it, and read back from that interface's first address; a
            # VTEP the source names no interface for is a comment line
            # that says why and holds the job.
            "/vxlan-vnis/source-address",
            "/routing-instances/instance/l3-vni",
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
                    " it.  IOS-XE writes a local account's privilege level and "
                    "no role, from any source; a role the source names is not "
                    "carried."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/routing-instances/instance/instance-type",
                reason=(
                    "Renders the VRF as `vrf definition <name>` (see "
                    "/routing-instances/instance), which has no mac-vrf form, so "
                    "the mac-vrf vs vrf instance-type discriminator downgrades to "
                    "vrf on render. Declared lossy so validate_against surfaces the "
                    "loss instead of reporting severity:ok (audit e5b77d7, PR-2c)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/mode",
                reason=(
                    "Cisco IOS-XE CLI renders VRRP (`vrrp`) and HSRP "
                    "(`standby`); a CARP group is not written (see "
                    "/interfaces/interface/vrrp-groups/group) -- the "
                    "redundancy has to be made again on the target."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/ipv4/address/virtual-gateway-address",
                reason=(
                    "Written on the VLAN interface made for the VLAN record "
                    "(synthesize_svis_from_vlan_l3), as an interface's own "
                    "is: an anycast gateway that is the address itself is "
                    "the interface's `mac-address`; one beside the address "
                    "(the Arista/Junos shape) has no IOS-XE equivalent and "
                    "is a review comment. The secondary-IP flag survives "
                    "(positional ` secondary` token), so it stays supported."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/ipv4/address/virtual-gateway-mac",
                reason=(
                    "The MAC of a virtual gateway is written only with the "
                    "gateway the codec writes, an anycast gateway that is "
                    "the address itself (see "
                    "`ipv4/address/virtual-gateway-address`): the MAC of any "
                    "other is dropped with it."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/ipv4/address/virtual-gateway-address",
                reason=(
                    "An anycast gateway that is the interface's own address "
                    "(virtual_gateway_address == the interface IP) is written "
                    "as the interface's `mac-address`, the same on every "
                    "switch, and read back where the interface's VLAN has a "
                    "VNI or the interface a `lisp mobility` line; a SEPARATE "
                    "cross-vendor VARP virtual IP (virtual_gateway_address "
                    "!= the interface IP, the Arista/Junos shape) has no "
                    "IOS-XE equivalent and drops on render (emitted as a "
                    "review comment only).  Demoted from supported to lossy "
                    "so the separate-VIP loss is surfaced instead of "
                    "reported severity:ok (silent-loss guard, Bucket-C "
                    "stage 3)."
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
                path="/snmp/v3-user/auth-protocol",
                reason=(
                    "IOS-XE's `auth` is `md5`, `sha` (SHA-1) or, from "
                    "17.10.1a, `sha-2 256|384|512`, each written as the "
                    "syntax line names it.  It has no SHA-224, and pairs "
                    "SHA-2 with AES encryption only: a user of SHA-224, or "
                    "of SHA-2 with DES or 3DES, is a `!` comment line with "
                    "`review:` in place of the user, never written with "
                    "another hash (every SHA-2 was once written `sha256` "
                    "and the like, which IOS-XE does not take), and the "
                    "job is `partial`."
                    "  A user whose hash (MD5, SHA-1) gives less key than AES-192"
                    " or AES-256 takes is written only where its source extends "
                    "the key as IOS-XE does, with Cisco's method (Cisco, AES and "
                    "3-DES Encryption Support for SNMP Version 3): from Arista "
                    "EOS (the AES draft's method) or written FortiOS `aes256` it "
                    "is a `!` comment line with `review:` in place of the user, "
                    "and the job is `partial`; from a platform whose method no "
                    "vendor page names, it is written under a `!` comment line "
                    "that asks for a check on the device."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/auth-passphrase",
                reason=(
                    "`snmp-server user <n> <grp> v3 auth <proto> <value>` "
                    "takes the operator's passphrase and IOS-XE derives the "
                    "localised USM key from it, so a value that is already "
                    "another agent's key cannot be re-derived: the render "
                    "refuses it (review comment, no `snmp-server user` line) "
                    "rather than deriving a key from a key.  A source "
                    "passphrase is portable and is emitted unchanged."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/priv-passphrase",
                reason=(
                    "Same as the auth key: the privacy value is refused with "
                    "the user unless it is a portable passphrase or came from "
                    "IOS-XE itself -- re-key the v3 user on the target."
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
                    "Parse/render round-trip a single-token ``ip route ... "
                    "name <X>`` route label, but an IOS-XE route name is a "
                    "single whitespace-free token — a multi-word description "
                    "(e.g. a Junos free-text route description) cannot be "
                    "represented and is dropped (run3)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/config/type",
                reason=(
                    "CLI parser infers interface type from the name prefix "
                    "(GigabitEthernet → ethernetCsmacd, Loopback → "
                    "softwareLoopback) but cannot detect all IANA types."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/evpn-type5-routes/route",
                reason=(
                    "EVPN Type-5 per-prefix records are a VRF-"
                    "property canonical model via "
                    "CanonicalRoutingInstance.l3_vni; IOS-XE would "
                    "derive Type-5 intent from ``router bgp / "
                    "address-family l2vpn evpn`` + per-VRF route-"
                    "target configuration.  No codec populates per-"
                    "prefix records today — lossy-by-default "
                    "extension point pending future route-map "
                    "parsing."
                ),
                severity="warn",
            ),
            # VXLAN-EVPN sub-field losses (promotion #16).  The NVE render
            # emits the VTEP + per-VNI ``member vni`` bindings, so the VNI
            # identity + multicast group survive; these two sub-details do
            # not (mirrors the cisco_nxos declarations).
            LossyPath(
                path="/vxlan-vnis/udp-port",
                reason=(
                    "The IOS-XE NVE render emits the VTEP source-interface + "
                    "per-VNI `member vni` bindings but no `vxlan udp-port` "
                    "override, so a non-default VXLAN UDP port (e.g. the "
                    "legacy 8472) is dropped on render and re-parses as the "
                    "IANA default 4789.  The VNI binding survives; only the "
                    "custom port is lost (mirrors cisco_nxos MTX-1)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vxlan-vnis/flood-list",
                reason=(
                    "IOS-XE EVPN relies on BGP-EVPN head-end auto-discovery "
                    "(`host-reachability protocol bgp`); the NVE render emits "
                    "multicast flood-and-learn (`member vni N mcast-group`) "
                    "when set and `member vni N ingress-replication` when "
                    "not, and has no per-VNI static ingress-replication "
                    "peer-list grammar, so an explicit flood_list of VTEP peer "
                    "IPs is dropped on render while the VNI identity survives "
                    "(promotion #16)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/routing-instances/instance",
                reason=(
                    "VRF declarations (``vrf definition <name>`` "
                    "with ``rd`` + ``address-family ipv4`` + "
                    "``route-target import/export``) and per-"
                    "interface ``vrf forwarding <name>`` are parsed "
                    "into ``CanonicalIntent.routing_instances`` "
                    "(see ``parse._parse_routing_instances``) and "
                    "rendered back to ``vrf definition`` blocks "
                    "(see ``render`` VRF emission loop).  Cross-"
                    "vendor render to Junos ``set routing-instances "
                    "<name> instance-type vrf`` confirmed bidir-"
                    "ectional via Wave 10β-B (commit `40de39c`).  "
                    "Lossy rather than supported because the "
                    "``address-family ipv4`` / ``address-family ipv6`` "
                    "blocks inside ``vrf definition`` are not read and "
                    "EVPN ``l2vpn evpn`` sub-stanzas are parse-and-"
                    "ignore: a VRF is written with the families its "
                    "interfaces' addresses and its routes use (ipv4 "
                    "also where route targets are written, or nothing "
                    "in the VRF is IPv6), so a family the source "
                    "enabled with nothing in it is not carried, and a "
                    "route target of the ipv6 block is written under "
                    "ipv4 (per-VRF static-route membership DOES "
                    "round-trip via the supported "
                    "``/routing/static-route/vrf`` surface).  Basic VRF + "
                    "RD + RT_imports/exports + description "
                    "round-trip cleanly."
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
                path="/snmp/trap-host/trap-only-community",
                reason=(
                    "A trap host whose community is none of the device's: IOS "
                    "inserts a host line's community that is no `snmp-server "
                    "community` as a community of its own (Cisco, `snmp-server "
                    "host`), which any host could query with, so the host is a "
                    "`review:` comment line and is not written."
                ),
            ),
            # ── Tier-1 surfaces this codec drops on render — declared so the
            #    live validation report flags the loss instead of reporting
            #    `severity: ok` (2026-06 adversarial review #9). ──
            UnsupportedPath(
                path="/interfaces/interface/subinterfaces/subinterface/ipv6",
                reason="Phase 0.5 scope — IPv4 only.",
            ),
            # ── ACL / firewall / NAT (Tier 3 — not auto-translatable) ──
            UnsupportedPath(
                path="/access-list/extended",
                reason=(
                    "Cisco IOS-XE extended ACLs "
                    "(`ip access-list extended <name>` or numbered "
                    "100-199 / 2000-2699) are Tier 3 — auto-"
                    "translating ACL semantics across vendors risks "
                    "shipping subtly-permissive rules.  Operator must "
                    "author firewall policy manually."
                ),
            ),
            UnsupportedPath(
                path="/access-list/standard",
                reason=(
                    "Standard ACLs (numbered 1-99 / 1300-1999, or "
                    "named) are Tier 3 — see `/access-list/extended`."
                ),
            ),
            UnsupportedPath(
                path="/access-list/ipv6",
                reason=(
                    "IPv6 access-lists (`ipv6 access-list <name>`) "
                    "are Tier 3 — see `/access-list/extended`."
                ),
            ),
            UnsupportedPath(
                path="/firewall",
                reason=(
                    "Zone-based firewall (`zone-pair security` / "
                    "`policy-map type inspect`) is Tier 3 — stateful "
                    "zone-pair semantics don't translate cleanly "
                    "across vendors.  Operator must author firewall "
                    "policy manually."
                ),
            ),
            UnsupportedPath(
                path="/nat",
                reason=(
                    "NAT configuration (`ip nat inside source` / "
                    "`ip nat outside source` / `ip nat pool`) is "
                    "Tier 3 — NAT semantics are tightly coupled to "
                    "interface zone designations and don't translate "
                    "cleanly cross-vendor.  Operator must author NAT "
                    "policy manually."
                ),
            ),
            # -- Ship-before-wire (v0.2.0) -- IPv6 anycast --
            # (per-VRF static routes graduated to ``supported`` in
            # v0.2.0 — see ``/routing/static-route/vrf`` above.)
            UnsupportedPath(
                path="/interfaces/interface/ipv6/address/virtual-gateway-address",
                reason=(
                    "IPv6 anycast-gateway virtual IP companion parses-"
                    "and-ignores in v1.  IOS-XE IPv6 anycast "
                    "is rare in production captures (the corpus has "
                    "zero fixtures exercising it); wire-up deferred "
                    "until demand arrives.  IPv4 anycast IS "
                    "supported (see ``/interfaces/interface/ipv4/"
                    "address/virtual-gateway-address`` in the "
                    "``supported`` list)."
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
        from ..._tier3_detection import detect_tier3_sections_iosxe_cli

        intent = parse_intent(raw)
        # Surface Tier-3 stanza headers the parser deliberately drops
        # (ACLs, NAT, QoS, route-maps, crypto).  Notification-only —
        # never read by any render-side code.  After them, the rows
        # the parser itself made: the header of a stanza a keyword
        # opens (``interface range ...``), and each kind of line in
        # column 0 that no reader takes.  Read from the text the
        # parser read: a banner's lines are text, not stanzas.
        intent.dropped_tier3_sections = list(dict.fromkeys([
            *detect_tier3_sections_iosxe_cli(without_banner_bodies(raw)),
            *intent.dropped_tier3_sections,
        ]))
        return intent

    def render(self, tree: Any) -> str:
        return render_intent(tree)

    def aggregate_written_for(self, lag_name: str) -> bool:
        """A member is written into the aggregate numbered by the digits
        the LAG's name ends in, and into none where it ends in none
        (:func:`.._helpers.a_member_line_is_written_for`)."""
        return a_member_line_is_written_for(lag_name)

    def render_warnings(self, tree: Any) -> list[str]:
        """The warnings every target gives, and one for each DHCP pool
        the output has a review line for: a pool not served on the
        interface the source serves it on, or whose range is not
        inside its network (:mod:`.dhcp_pools`)."""
        warnings = super().render_warnings(tree)
        if isinstance(tree, CanonicalIntent):
            from ...canonical.transforms import synthesize_svis_from_vlan_l3
            interfaces = [*tree.interfaces, *synthesize_svis_from_vlan_l3(tree)]
            warnings += render_pools(tree.dhcp_servers, interfaces, _cidr_to_dest_mask)[1]
        return warnings

    def notices(self, tree: Any) -> list[str]:
        """The ports that need ``no switchport`` on a Catalyst, where
        nothing says whether the target is one (:mod:`.routed_ports`)."""
        if not isinstance(tree, CanonicalIntent):
            return []
        notice = routed_lines(tree, tree.interfaces).notice
        return [notice] if notice else []

    # -----------------------------------------------------------------
    # iter_xpaths — same shape as the NETCONF codec
    # -----------------------------------------------------------------

    def iter_xpaths(self, tree: Any) -> Iterable[str]:
        """Yield schema xpaths from a :class:`CanonicalIntent`."""
        if isinstance(tree, CanonicalIntent):
            yield from _walk_canonical(tree)
        elif isinstance(tree, dict):
            # Back-compat fallback for old-shape trees.
            from ..cisco_iosxe.codec import _walk
            yield from _walk(tree, "")

    def refuses_snmpv3_user(self, user: Any, source_vendor: str) -> bool:
        """The question the renderer asks of an SNMPv3 user
        (:func:`.render.refuses_snmpv3_user`)."""
        return _refuses_snmpv3_user(user, source_vendor)

    # -----------------------------------------------------------------
    # Cross-vendor port-name translation
    # -----------------------------------------------------------------
    # Implementation extracted to :mod:`.port_names` (see that
    # module's docstring for the full form-by-form reference).
    # These methods delegate so the codec class stays focused on
    # parse/render.

    def classify_port_name(self, name: str):
        return _port_names.classify_port_name(name)

    def format_port_identity(self, identity) -> str | None:
        return _port_names.format_port_identity(identity)

    # -----------------------------------------------------------------
    # Auto-detection probe (R5)
    # -----------------------------------------------------------------

    @classmethod
    def probe(cls, raw_prefix: str) -> tuple[int, str] | None:
        """Detect Cisco IOS CLI ``show running-config`` text.

        Strong signals (all Cisco-specific; ``show running-config`` is
        intentionally NOT one of them — that phrase is the command
        operators run on Aruba, Arista, and others, so its presence in
        a paste means "this is some vendor's running-config" rather
        than "this is Cisco's running-config"):

          * ``Building configuration...`` banner
          * ``Current configuration : <N> bytes`` banner
          * ``! Last configuration change at ...`` banner line
          * ``service timestamps`` directive (Cisco-specific syntax)
          * ``interface GigabitEthernet`` / ``TenGigabitEthernet`` /
            etc. — Cisco interface naming
          * ``ip address X.X.X.X Y.Y.Y.Y`` (dotted-decimal mask form;
            Aruba uses CIDR ``/24`` form)
          * ``switchport`` mode keyword (Cisco specific)
          * ``no shutdown`` form

        Weaker signals: ``!`` stanza delimiter, leading ``hostname``.
        """
        lowered = raw_prefix.lower()
        # XML or JSON - not IOS CLI.  Uses the shared shape helper so
        # captures with leading shell echo / banner / motd framing
        # don't bypass the guard (Round 4.2 fix).
        if detect_input_shape(raw_prefix) is not None:
            return None

        # If the input carries a recognisable Aruba banner anywhere in
        # the first few KiB, defer to Aruba's probe.  This guards the
        # common paste case where the operator copies a full session
        # transcript including the prompt + `show running-config` echo
        # — the string "show running-config" is the OPERATOR'S
        # COMMAND, not an IOS-specific banner, so reasoning from its
        # presence alone produced false positives.  Aruba's own probe
        # will still claim the input via its own banner match.
        if re.search(
            r"^;[^\S\n]*(J[A-Z]?\d+[A-Z]*|hpStack_\w+)[^\S\n]+Configuration",
            raw_prefix, re.MULTILINE,
        ):
            return None

        # Defer to IOS-XR when an XR-EXCLUSIVE marker is present.  None of
        # these appear in genuine IOS-XE running-config — the `!! IOS XR
        # Configuration` banner, 4-segment physical ports
        # (`GigabitEthernet0/0/0/0`; IOS-XE tops out at 3 segments),
        # `MgmtEth` management ports, and the `route-policy` /
        # `end-policy` / `prefix-set` routing DSL are all XR-only.
        # Batfish-extracted XR captures otherwise share enough generic
        # Cisco banners / interface shapes to tie IOS-XE here and lose
        # the alphabetical tie-break, silently mis-detecting XR as XE
        # (2026-06 review #21).  (The bare `ipv4 address` keyword is
        # deliberately NOT in this list: Batfish's IOS-XE interface
        # coverage fixture mixes it in, so it isn't reliably exclusive.)
        if re.search(
            r"^!![^\S\n]+IOS XR Configuration"
            r"|^interface[^\S\n]+(?:GigabitEthernet|TenGigE|HundredGigE|"
            r"FortyGigE|TwentyFiveGigE|TwoHundredGigE|FourHundredGigE|"
            r"FastEthernet)\d+/\d+/\d+/\d+\b"
            r"|^interface[^\S\n]+MgmtEth\d"
            r"|^route-policy[^\S\n]+\S+"
            r"|^end-policy[^\S\n]*$"
            r"|^prefix-set[^\S\n]+\S+",
            raw_prefix, re.IGNORECASE | re.MULTILINE,
        ):
            return None

        # Same alphabetical-tie-break hazard as the XR block above, but for
        # NX-OS and AOS-CX: a bannerless containerlab / golden-config
        # capture (no ``!Command: show running-config`` NX-OS banner, no
        # ``!Version ArubaOS-CX`` banner) caps its own vendor's structural
        # probe at 90 and TIES IOS-XE's generic ``no shutdown`` /
        # ``interface loopback`` / ``switchport`` markers at 90 — then
        # loses the alphabetical tie-break (``cisco_iosxe_cli`` <
        # ``cisco_nxos``) and silently mis-detects as IOS-XE.  Each marker
        # below is exclusive to the other vendor and never appears in
        # genuine IOS-XE running-config, so deferring (return None) cannot
        # regress IOS-XE detection:
        #   NX-OS  — ``feature nv overlay`` / ``feature vn-segment-vlan-
        #            based`` (IOS-XE has no ``feature`` command at all),
        #            ``nv overlay evpn`` (IOS-XE uses ``l2vpn evpn``), and
        #            the ``vn-segment <vni>`` VLAN→VNI binding (IOS-XE uses
        #            ``vlan configuration N / member vni``).
        #   AOS-CX — ``interface lag <N>`` (IOS-XE uses ``Port-channel``) and
        #            the per-interface ``vrf attach`` (IOS-XE uses ``vrf
        #            forwarding``).
        # ``interface nve1`` is deliberately NOT in this list: IOS-XE
        # Catalyst VXLAN-EVPN also uses ``interface nve1`` + ``member vni``,
        # so it is shared, not NX-OS-exclusive (a real IOS-XE EVPN leaf
        # fixture carries it).
        if re.search(
            r"^feature[^\S\n]+nv[^\S\n]+overlay\b"
            r"|^feature[^\S\n]+vn-segment-vlan-based\b"
            r"|^nv[^\S\n]+overlay[^\S\n]+evpn\b"
            r"|^[^\S\n]+vn-segment[^\S\n]+\d+"
            r"|^interface[^\S\n]+lag[^\S\n]+\d"
            r"|^[^\S\n]+vrf[^\S\n]+attach\b"
            r"|^nxapi\b",  # NX-API mgmt plane — NX-OS-exclusive
            raw_prefix, re.IGNORECASE | re.MULTILINE,
        ):
            return None

        # GENERAL NX-OS `feature <name>` keyword: IOS-XE has NO `feature`
        # command at all (see the comment above), so it is NX-OS-exclusive
        # and we defer.  GUARD: a dotted-decimal mask (`ip address A.B.C.D
        # M.M.M.M`) is IOS-EXCLUSIVE (NX-OS only writes CIDR `/N`), so a
        # config carrying BOTH `feature` and a dotted mask is an IOS /
        # synthetic hybrid — keep it here rather than hand it to the
        # CIDR-only NX-OS parser.  Without this, marker-light NX-OS
        # (`feature bgp` BGP snippets, no `!Command` banner) tied
        # cisco_iosxe_cli at 70/90 on generic IOS-shape markers and lost
        # the alphabetical tie-break (dogfood detection sweep, 38 configs).
        if (re.search(r"^feature[^\S\n]+\S+", raw_prefix,
                      re.IGNORECASE | re.MULTILINE)
                and not re.search(
                    r"^[^\S\n]+ip[^\S\n]+address[^\S\n]+\d+\.\d+\.\d+\.\d+[^\S\n]+\d+\.\d+\.\d+\.\d+",
                    raw_prefix, re.IGNORECASE | re.MULTILINE)):
            return None

        # Defer to Dell SmartFabric OS10.  OS10's `show running-
        # configuration` opens with `! Version 10.5.1.0` then `! Last
        # configuration change at ...` — and that second line is scored
        # weight 2 by _IOS_BANNER_HITS, which ALONE clears the `>= 2`
        # threshold and returned 95 ("IOS-specific banner sequence
        # detected") on real Dell OS10 captures: of 14 OS10 configs
        # measured, 12 were claimed by this probe (6 of them at 95) and
        # none were correct.  The banner table's comment justifies
        # that marker as Cisco-specific because "Aruba uses `;` for
        # comments, not `!`" — true of Aruba, NOT true of Dell.
        #
        # With no `dell_os10` codec in tree the honest answer is "no
        # candidate", not a confident wrong one: the #460 fail-open shape
        # is the WRONG codec sure of itself, which here would parse a Dell
        # switch as Cisco and emit silent garbage.
        #
        # Each marker below is OS10-exclusive and was verified to appear
        # ZERO times across every committed fixture and test, so deferring
        # cannot regress IOS-XE detection:
        #   `interface breakout <port> map <profile>` — OS10 port splitting
        #   `system-user linuxadmin`                  — OS10's Linux account
        #   `vlt-domain` / `vlt-port-channel`         — Dell MLAG (Cisco: vPC)
        #   `ip vrf default`                          — OS10 states the
        #       default VRF as an explicit stanza; IOS-XE never does (and
        #       `[^\S\n]*$` pins it so a real VRF named "default-x" can't match)
        #   column-0 `vrrp version` / `vrrp delay reload` — OS10 configures
        #       VRRP globally; IOS-XE has no such top-level command (its
        #       `vrrp <grp> version` is INDENTED under an interface)
        if re.search(
            r"^interface[^\S\n]+breakout[^\S\n]+\S+[^\S\n]+map\b"
            r"|^system-user[^\S\n]+linuxadmin\b"
            r"|^vlt-domain[^\S\n]+\d+"
            r"|^[^\S\n]*vlt-port-channel[^\S\n]+\d+"
            r"|^ip[^\S\n]+vrf[^\S\n]+default[^\S\n]*$"
            r"|^vrrp[^\S\n]+(?:version[^\S\n]+\d|delay[^\S\n]+reload[^\S\n]+\d)",
            raw_prefix, re.IGNORECASE | re.MULTILINE,
        ):
            return None

        # Second OS10 deferral, and deliberately CASE-SENSITIVE.
        #
        # The markers above are all config COMMANDS.  A capture that
        # happens to use none of them still gives itself away by its port
        # naming: OS10 writes lower-case three-segment names
        # (`interface ethernet1/1/1`, `interface mgmt1/1/1`).  IOS-XE
        # never does -- its names are capitalised and two-segment
        # (`GigabitEthernet0/0/0`), and its management port is
        # `GigabitEthernet0` or `Management0`.
        #
        # Case matters and this must NOT join the IGNORECASE block above:
        # NX-OS writes `Ethernet1/1/1` with a capital E on breakout-capable
        # modular chassis, so a case-insensitive form of this marker would
        # start declining real NX-OS captures -- the exact over-reach #475
        # was written to avoid.
        #
        # Found by committing the first real OS10 corpus: the whole-file
        # detection guard caught `canu_sw-leaf-bmc-001.cfg` being claimed
        # at 90 while dell_os10 scored 75.  Measured blast radius over all
        # 99 committed fixtures: exactly ONE verdict changes, the Dell
        # capture this is for.
        if re.search(
            r"^interface[^\S\n]+(?:ethernet|mgmt)\d+/\d+/\d+",
            raw_prefix, re.MULTILINE,
        ):
            return None

        # Defer to Dell Force10 OS9 / FTOS.  Same shape as the OS10
        # deferral above, one NOS generation earlier, and it arrives by a
        # different marker: OS9 has no `! Last configuration change at`
        # line, but it DOES emit `service timestamps` — another weight-2
        # entry in _IOS_BANNER_HITS, again enough on its own to clear the
        # `>= 2` threshold and return 95.  Measured over the 41-entry dev
        # corpus: the four real S4810 captures were each claimed at
        # confidence 95 with reason "IOS-specific banner sequence
        # detected", and mis-parsed into 90 interfaces collapsed onto 5
        # distinct names (Force10 writes `interface TenGigabitEthernet
        # 0/1` with a SPACE, so the Cisco regex takes the type and drops
        # the number), 0 VLANs, 0 IPv4 addresses.
        #
        # There is no `dell_os9` codec, so the honest answer is "no
        # candidate" rather than a confident wrong one.
        #
        # Marker selection is deliberately narrow.  Both entries are from
        # the Force10 `stack-unit` family, are the only two candidates
        # that fall INSIDE the 500-byte probe window on all four real
        # captures (offsets 86-89 and 376-379), and were verified to
        # appear ZERO times anywhere under tests/, netcanon/, tools/ or
        # docs/.  Measured effect: 4 of 4 dev captures fixed, and 0 of
        # the 90 committed fixtures change anywhere in their candidate
        # ranking.
        #
        # ⚠️ A `! Version 9.x(y)` banner clause was evaluated and
        # REJECTED.  It adds zero recall (these two markers already fix
        # 4/4) and it is the one marker shape that can collide: NX-OS
        # writes `version 9.2(3)` / `version 9.3(12)`, which differ from
        # the Force10 banner only by the leading `!`.  A collector,
        # sanitiser, or operator that comments out an NX-OS version line
        # would turn it into an OS9 match and silence a correct NX-OS
        # detection.  The veto fails toward "decline", so a missed marker
        # is safe and a false marker is not.
        if re.search(
            r"^boot[^\S\n]+system[^\S\n]+stack-unit[^\S\n]+\d"
            r"|^logging[^\S\n]+coredump[^\S\n]+stack-unit[^\S\n]+\d",
            raw_prefix, re.IGNORECASE | re.MULTILINE,
        ):
            return None

        # RANCID / oxidized collection header naming bare ``cisco`` —
        # IOS / IOS-XE classic, distinct from ``cisco-nx`` / ``cisco-xr``
        # (which the deferral blocks above already routed to the NX-OS /
        # XR probes).  ``[^\S\n]*$`` pins the bare value so ``cisco-nx`` /
        # ``cisco-xr`` can't match here.  A definitive vendor declaration.
        if re.search(r"^![^\S\n]*RANCID-CONTENT-TYPE:[^\S\n]*cisco[^\S\n]*$",
                     raw_prefix, re.MULTILINE | re.IGNORECASE):
            return (97, "RANCID-CONTENT-TYPE: cisco header")

        # Cisco-specific banners — each unambiguous on its own.  The
        # ``show running-config`` echo is now ONLY a confidence
        # multiplier alongside one of these; on its own it's not
        # diagnostic.  See _IOS_BANNER_HITS for the full list.
        cisco_banner_hits = 0
        for pattern, weight in _IOS_BANNER_HITS:
            if pattern in lowered:
                cisco_banner_hits += weight
        if cisco_banner_hits >= 4:
            return (
                98,
                "multiple IOS-specific banners "
                "(Building / Current / Last change / service timestamps)",
            )
        if cisco_banner_hits >= 2:
            return (
                95,
                "IOS-specific banner sequence detected",
            )
        # Strong IOS-shape markers (one enough for medium confidence).
        strong_hits = 0
        if re.search(r"^interface[^\S\n]+(gigabit|fastether|tengigabit|"
                     r"loopback|vlan|port-channel|tunnel|serial)",
                     raw_prefix, re.IGNORECASE | re.MULTILINE):
            strong_hits += 1
        if re.search(r"^[^\S\n]+ip[^\S\n]+address[^\S\n]+\d+\.\d+\.\d+\.\d+[^\S\n]+\d+\.",
                     raw_prefix, re.IGNORECASE | re.MULTILINE):
            strong_hits += 1
        if re.search(r"^[^\S\n]+(no[^\S\n]+)?shutdown[^\S\n]*$",
                     raw_prefix, re.IGNORECASE | re.MULTILINE):
            strong_hits += 1
        if re.search(r"^[^\S\n]+switchport[^\S\n]+",
                     raw_prefix, re.IGNORECASE | re.MULTILINE):
            strong_hits += 1
        # If the operator's prompt-echo carries ``show running-config``
        # AND we see at least one Cisco-shape structural marker, we
        # have stronger evidence than structure alone.  This is the
        # path that previously fired at 95 on bare ``show running-
        # config`` text.
        if "show running-config" in lowered and strong_hits >= 1:
            return (
                90,
                f"'show running-config' header + "
                f"{strong_hits} IOS structural marker(s)",
            )
        if strong_hits >= 2:
            return (90, f"{strong_hits} strong IOS CLI markers present")
        if strong_hits == 1:
            return (70, "one IOS CLI marker present")
        # Weakest fallback — `hostname` + `!` is plausible IOS but also
        # plausible many other CLI dialects.  Keep the score low.
        if (re.search(r"^hostname[^\S\n]+\S+", raw_prefix, re.IGNORECASE | re.MULTILINE)
                and "!" in raw_prefix):
            return (45, "leading 'hostname' + '!' delimiters — possible IOS")
        return None


#: Cisco-specific IOS banner / directive substrings used by the
#: detection probe.  Each entry is ``(lowered_substring, weight)``.
#: When the cumulative weight reaches a threshold the probe returns a
#: high-confidence detection.  Curated to be Cisco-unique (Aruba /
#: Arista / Junos do NOT emit any of these strings):
#:
#:   * ``Building configuration...`` — Cisco IOS / IOS-XE banner
#:     emitted by the device when ``show running-config`` runs
#:   * ``Current configuration : <N> bytes`` — second-line Cisco
#:     banner companion to ``Building configuration...``
#:   * ``! Last configuration change at`` — Cisco's commit-history
#:     comment (Aruba uses ``;`` for comments, not ``!``)
#:   * ``service timestamps`` — Cisco-specific top-of-config
#:     directive controlling logging/debug message formatting
#:
#: Each contributes weight 2, and the thresholds are `>= 4` -> 98,
#: `>= 2` -> 95.  So 98 is "TWO banners present" and 95 is "ONE".
#: (This comment previously said two/four -- wrong by a factor of two in
#: both halves, and the error mattered: it made a single shared line look
#: insufficient to trigger a confident claim, which is exactly how Dell
#: OS10 (#475, via `! Last configuration change at`) and then Dell OS9
#: (#482, via `service timestamps`) each scored 95 off ONE marker.)
_IOS_BANNER_HITS: tuple[tuple[str, int], ...] = (
    ("building configuration", 2),
    ("current configuration :", 2),
    ("! last configuration change at", 2),
    ("service timestamps", 2),
)


# ``_walk_canonical`` was relocated to
# ``netcanon/migration/canonical/xpath_walker.py`` (run3
# ``walk-canonical-vendor-leaf``) so the shared canonical-tree walker
# no longer lives inside a vendor codec.  It is imported at module top
# and re-exported from here, keeping the historical
# ``from ...cisco_iosxe_cli.codec import _walk_canonical`` path that the
# cross-codec ``iter_xpaths`` consumers + honesty tests rely on intact.
