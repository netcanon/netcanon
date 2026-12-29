"""
``CiscoNXOSCodec`` — bidirectional codec for Cisco NX-OS
``show running-config`` text.

Targets the Nexus 3000 / 5000 / 7000 / 9000 series and the Nexus 9000V
virtual platform.  Distinct vendor identity from ``cisco_iosxe`` — a
different CLI grammar, a different ``CapabilityMatrix``, and a different
render path (use the ``cisco_iosxe_cli`` codec for Catalyst / ASR / ISR
captures).

Module layout mirrors the ``cisco_iosxe_cli`` post-split shape:

* ``codec.py`` (this file) — the class with metadata / capabilities /
  probe / port-name delegates.  ``parse()`` / ``render()`` are one-line
  delegators to the sibling modules.
* ``parse.py`` — line-scan + per-stanza dispatch over NX-OS text.
* ``render.py`` — canonical tree → NX-OS running-config text.
* ``port_names.py`` — cross-vendor port-name bridge.

``iter_xpaths`` is inherited from :class:`CodecBase`, which walks a
``CanonicalIntent`` via the shared ``canonical.xpath_walker`` — NX-OS
introduces no new canonical xpaths, so no override is needed (#64).

This codec lands in four phases (see
``docs/v0.2.0-planning/03-nxos-codec/``).  **All four phases are
complete**: Phase 1 (hostname, basic-L3 interfaces, VLANs, ``vrf
context`` name+description, default-VRF static routes), Phase 2a (L2
switchport with the NX-OS default-flip, VLAN-centric port projection,
LAG / ``channel-group`` membership), Phase 2b (SNMPv2c community + v3
USM users + local-users), Phase 2c (HSRP via
``CanonicalVRRPGroup(mode="hsrp")``), Phase 3 (VRF RD / route-target +
per-VRF static routes nested inside ``vrf context``), and Phase 4
(VXLAN-EVPN — ``vlan N / vn-segment`` VLAN↔VNI bindings, the ``interface
nve1`` VTEP source-interface, and per-VRF L3VNI ``vrf context X / vni
N``, plus the ``vtep`` PortKind), and the IPv4 Distributed Anycast
Gateway (per-SVI ``fabric forwarding mode anycast-gateway`` + the
chassis-wide ``fabric forwarding anycast-gateway-mac``).  Only the IPv6
anycast companion + the Tier-3 protocol / ACL / QoS blocks remain
``unsupported`` in the matrix below.  ``certainty`` is ``certified`` —
round-trip-validated against 6 real `batfish/lab-validation` captures
(Apache-2.0) spanning four distinct NX-OS 9.x scenarios (HSRP, EVPN
L2VNI, EVPN L3VNI, BGP-redistribute) in
``tests/fixtures/real/cisco_nxos/``.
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
from .parse import parse_intent, without_banner_bodies
from .render import refuses_snmpv3_user as _refuses_snmpv3_user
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
        "NX-OS takes a DHCP client (`ip address dhcp`) on a physical "
        "Ethernet port, mgmt0 or a VLAN interface, ten on a switch at most "
        "(Cisco's Nexus 9000 interfaces guide): a client there is written.  "
        "One on another kind of interface, past the tenth, or beside a "
        "static address is not, and a review line in the stanza says so.",
        ("/interfaces/interface/dhcp-client",),
    ),
    (
        "NX-OS takes a DHCPv6 client (`ipv6 address use-link-local-only`, "
        "then `ipv6 address dhcp`) where it takes an IPv4 one, ten on a "
        "switch at most: a client there is written and read back.  Beside "
        "a static IPv6 address, on another kind of interface, and past the "
        "tenth it is not, and a review line in the stanza says so.  An "
        "address made from a router's advertisements or from a delegated "
        "prefix has no form, and a row of the job names the interface.  "
        "Each makes the job `partial`.",
        ("/interfaces/interface/dhcp-client-v6",),
    ),
    (
        "The MAC of a virtual gateway is written only with the gateway the "
        "codec writes, a Distributed Anycast Gateway that is the "
        "interface's own address (see "
        "`ipv4/address/virtual-gateway-address`): the MAC of any other "
        "virtual gateway is dropped with it.",
        ("/interfaces/interface/ipv4/address/virtual-gateway-mac",),
    ),
    (
        "The first-hop group the codec writes, HSRP or VRRP, tracks no "
        "interface: the interfaces a group tracks are dropped.",
        (
            "/interfaces/interface/vrrp-groups/group/track-interfaces",
            "/interfaces/interface/vrrp-groups/group/track-decrements",
        ),
    ),
    (
        "The first-hop group the codec writes, HSRP or VRRP, has no "
        "virtual MAC: a MAC the source set is dropped, and the group "
        "uses its protocol's own.",
        ("/interfaces/interface/vrrp-groups/group/virtual-mac",),
    ),
    (
        "A MAC-VRF is written as a VRF of its name, with the MAC-VRF's route "
        "distinguisher and route targets: a VRF the source does not have.  A "
        "`! review:` line says so.",
        ("/routing-instances/instance/mac-vrf-of-no-vlan",),
    ),
)


@register
class CiscoNXOSCodec(CodecBase):
    """Bidirectional codec for Cisco NX-OS ``show running-config`` output.

    Separate ``vendor_id=cisco_nxos`` from the IOS-XE codecs — its own
    vendor row in ``definitions/vendors.yaml``.
    """

    name: ClassVar[str] = "cisco_nxos"
    #: See ``CodecBase.local_user_target_label``.
    local_user_target_label: ClassVar[str | None] = "Cisco NX-OS"
    version_hint: ClassVar[str | None] = "9.x / 10.x"
    input_format: ClassVar[str] = "cli-nxos"
    direction: ClassVar[str] = "bidirectional"
    certainty: ClassVar[str] = "certified"
    canonical_model: ClassVar[str] = "openconfig-lite"
    description: ClassVar[str] = (
        "Paste the output of `show running-config` from a Cisco Nexus "
        "switch.  NX-OS is Cisco's data-center NOS; its grammar is "
        "distinct from IOS-XE (use the `cisco_iosxe_cli` codec for "
        "Catalyst / ASR / ISR captures)."
    )
    sample_input: ClassVar[str] = (
        "!Command: show running-config\n"
        "version 9.3(11) Bios:version\n"
        "hostname Nexus-Leaf1\n"
        "vdc Nexus-Leaf1 id 1\n"
        "\n"
        "feature interface-vlan\n"
        "\n"
        "vlan 1,10\n"
        "vlan 10\n"
        "  name PROD\n"
        "\n"
        "vrf context management\n"
        "\n"
        "interface Vlan10\n"
        "  no shutdown\n"
        "  ip address 10.10.10.1/24\n"
        "\n"
        "interface Ethernet1/1\n"
        "  no shutdown\n"
        "  ip address 192.0.2.1/31\n"
        "\n"
        "interface mgmt0\n"
        "  vrf member management\n"
        "  ip address 192.0.2.10/24\n"
    )
    output_extension: ClassVar[str] = "cfg"

    # The render writes no RADIUS server (``/radius-servers`` is
    # unsupported in the matrix below), so the RADIUS pane shows the
    # amber banner when this codec is the target.  Held to the render
    # by tests/unit/migration/test_server_rename.py.
    unsupported_rename_categories: ClassVar[frozenset[str]] = frozenset({"radius"})

    #: NX-OS reads an interface name in any letter case as the one interface.
    #: See ``CodecBase.port_names_case_sensitive``.
    port_names_case_sensitive: ClassVar[bool] = False

    #: Cisco's Nexus 9000 NX-OS Interfaces Configuration Guide (Release
    #: 10.2(x), "Configuring Layer 3 Interfaces") numbers a
    #: sub-interface, ``interface ethernet <slot>/<port>.<number>``,
    #: "from 1 to 4094".  See ``CodecBase.largest_unit``.
    largest_unit: ClassVar[int | None] = 4094

    #: See ``CodecBase.vlans_have_only_a_name``.
    vlans_have_only_a_name: ClassVar[bool] = True
    #: See ``CodecBase.writes_vlans_out_of_service``.
    writes_vlans_out_of_service: ClassVar[bool] = True

    _CAPS: ClassVar[CapabilityMatrix] = CapabilityMatrix(
        adapter="cisco_nxos",
        vendor_id="cisco_nxos",
        version_range="9.x+",
        device_classes=[DeviceClass.switch, DeviceClass.router],
        supported=[
            "/interfaces/interface/config/ip-mtu",  # written as the one `mtu` where the tree states no payload
            "/interfaces/interface/config/ipv6-mtu",  # the one `mtu` where no payload or IP MTU is stated
            # System
            "/system/hostname",
            # ``clock timezone``: UTC and an offset all year; a named zone is
            # a review line (netcanon/migration/_time_zones.py).
            "/system/timezone",
            # Management plane — domain / DNS / NTP / syslog (promotion #4):
            # parse harvest + render (`ip domain-name` / `ip name-server` /
            # `ntp server` / `logging server`), grammar from the codec's own
            # real fixtures.
            "/system/domain",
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
            "/interfaces/interface/config/vrf",
            # Interfaces — L2 switchport + LAG membership (Phase 2a)
            "/interfaces/interface/switchport-mode",
            "/interfaces/interface/access-vlan",
            "/interfaces/interface/dot1q-vlan",  # GAP 7: routed-subif `encapsulation dot1q N`
            # A tunnel's two ends: `tunnel source <interface | IPv4>`,
            # `tunnel destination <IPv4 | host name>`.  An IPv6 end is a
            # review line (render._tunnel_end_lines).
            "/interfaces/interface/tunnel-source-address",
            "/interfaces/interface/tunnel-source-interface",
            "/interfaces/interface/tunnel-destination",
            "/interfaces/interface/trunk-allowed-vlans",
            "/interfaces/interface/trunk-native-vlan",
            "/interfaces/interface/lag-member-of",
            # VLANs (id/name + Phase-2a port projection)
            "/vlans/vlan/id",
            "/vlans/vlan/name",
            "/vlans/vlan/tagged-ports",
            "/vlans/vlan/untagged-ports",
            # A VLAN record's address: written as ``interface Vlan<N>``
            # (synthesize_svis_from_vlan_l3) where the tree has none.
            "/vlans/vlan/ipv4/address/ip",
            # The first address of a VLAN is its primary one and is
            # written so (`_primary_address`).
            "/vlans/vlan/ipv4/address/secondary-ip",
            # LAGs (Phase 2a)
            "/lags/lag/name",
            "/lags/lag/members",
            "/lags/lag/mode",
            # SNMP (Phase 2b) — v2c community + v3 USM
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
            # Local users (Phase 2b)
            "/local-users/user/name",
            "/local-users/user/hashed-password",
            # VRF (name + description + rt-exports).  route-distinguisher and
            # rt-imports classify lossy (declared below), so they are
            # intentionally NOT listed supported.
            "/routing-instances/instance/name",
            "/routing-instances/instance/description",
            "/routing-instances/instance/rt-exports",
            # Static routes (default VRF + Phase-3 per-VRF)
            "/routing/static-route",
            "/routing/static-route/vrf",
            # VXLAN-EVPN (Phase 4) — L2 VLAN↔VNI + VTEP + L3VNI.  The `vni`
            # identity classifies lossy (declared below — per-VNI sub-flags
            # normalise to BGP-EVPN defaults), so it is intentionally NOT
            # listed supported.
            "/vxlan-vnis/source-interface",
            "/vxlan-vnis/mcast-group",
            "/vxlan-vnis/flood-list",
            # The VTEP's address is written as the interface that holds
            # it, and read back from that interface's first address; a
            # VTEP the source names no interface for is a comment line
            # that says why and holds the job.
            "/vxlan-vnis/source-address",
            "/routing-instances/instance/l3-vni",
            # Distributed Anycast Gateway (T2) — `fabric forwarding
            # anycast-gateway-mac` is the chassis-wide MAC (dotted-triplet ↔
            # canonical colon-hex).  The per-SVI `fabric forwarding mode
            # anycast-gateway` (virtual_gateway_address == primary IP) is
            # declared LOSSY below — a separate cross-vendor VARP VIP drops.
            "/anycast-gateway-mac",
        ],
        lossy=[
            LossyPath(
                path="/lags/lag/balancing",
                reason=BALANCING_NOT_WRITTEN,
                severity="warn",
            ),
            level_between_not_kept(
                "with `role network-operator`"
            ),
            LossyPath(
                path="/local-users/user/role",
                reason=(
                    "A local user's role is a name of the platform that defines"
                    " it.  It is written as it stands only from a config of "
                    "NX-OS.  From another platform the account is given `role "
                    "network-admin` at privilege 15 and `role network-operator`"
                    " below it, chosen from the privilege level; the source's "
                    "role is not carried."
                    "  An account in a role the source config defines is "
                    "written under a `review:` line onto NX-OS, since what the "
                    "role grants is not translated, and the job is `partial`."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/config/ip-mtu-beside-mtu",
                reason=(
                    "NX-OS has one MTU for the payload and the IP packet. An "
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
                    "NX-OS has one MTU for the payload and the IP "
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
                path="/vxlan-vnis/udp-port",
                reason=(
                    "The NX-OS NVE render emits the VTEP source-interface + "
                    "per-VNI `member vni` bindings but no `vxlan udp-port` "
                    "override, so a non-default VXLAN UDP port (e.g. the "
                    "legacy 8472) is dropped on render and re-parses as the "
                    "IANA default 4789. The VNI binding survives; only the "
                    "custom port is lost. Declared lossy so validate_against "
                    "surfaces the drop instead of reporting severity:ok "
                    "(was mis-declared supported — Fable review MTX-1)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/routing-instances/instance/instance-type",
                reason=(
                    "Renders the VRF as `vrf context <name>` (see "
                    "/routing-instances/instance/name), which has no mac-vrf form, "
                    "so the mac-vrf vs vrf instance-type discriminator downgrades "
                    "to vrf on render. Declared lossy so validate_against surfaces "
                    "the loss instead of reporting severity:ok (audit e5b77d7, PR-2c)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/mode",
                reason=(
                    "NX-OS writes a VRRP group as a `vrrp` group (version "
                    "2) or a `vrrpv3 <N> address-family ipv4|ipv6` group "
                    "(version 3) -- one version for the switch, the one most "
                    "groups state, a group of the other version written in "
                    "it under a `! review:` line -- and HSRP as HSRP; a CARP "
                    "group, a VRRP group the switch's form does not hold (an "
                    "IPv6 address on a switch of version 2, IPv6 addresses "
                    "none of which is link-local, a number past 255) and "
                    "every VRRP group of an interface "
                    "that has such a group or an HSRP one is written as "
                    "HSRP, under a `! review:` line in the group that says "
                    "so -- the FHRP protocol changes, verify the redundancy "
                    "intent survived."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/advertisement-interval",
                reason=(
                    "A `vrrp` group is written with its advertisement "
                    "interval (1 to 255 seconds), a `vrrpv3` group with "
                    "`timers advertise` in milliseconds (1 to 40 seconds); "
                    "another is said in a `! review:` line.  An HSRP group "
                    "is written with no "
                    "hello timer: the interval is dropped (the target uses "
                    "its default)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/virtual-ipv6s",
                reason=(
                    "A VRRP group's IPv6 virtual addresses are written in a "
                    "`vrrpv3 <group> address-family ipv6` group where the "
                    "switch is written to version 3 and one of them is "
                    "link-local (Cisco: link local is the primary address), "
                    "the link-local one `primary` and the others bare.  "
                    "Otherwise the group is written as HSRP and its IPv6 "
                    "addresses are not written (NX-OS states them in an "
                    "`hsrp <group> ipv6` group, which the codec does not "
                    "write), and a `! review:` line in the group says so."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/virtual-ips",
                reason=(
                    "An HSRP group is written with every virtual IPv4 "
                    "address (the first as `ip <address>`, the others "
                    "`secondary`), and so is a `vrrpv3` group (`address "
                    "<ip> primary`, then `address <ip> secondary`).  A "
                    "`vrrp` group takes one virtual IPv4 "
                    "address: the first is written, and a `! review:` line "
                    "in the group names the others, which are not in the "
                    "output."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/description",
                reason=(
                    "Neither the NX-OS HSRP group nor the `vrrp` group the "
                    "codec writes carries a description, and the codec "
                    "writes none in a `vrrpv3` group, which has a "
                    "`description` statement; the group renders but the "
                    "operator description is dropped."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/ipv4/address/virtual-gateway-address",
                reason=(
                    "Written on the VLAN interface made for the VLAN record "
                    "(synthesize_svis_from_vlan_l3), as an interface's own "
                    "is: an anycast gateway that is the address itself is "
                    "`fabric forwarding mode anycast-gateway`; one beside "
                    "the address (the Arista/Junos shape) has no NX-OS "
                    "equivalent and is not written."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/ipv4/address/virtual-gateway-mac",
                reason=(
                    "The MAC of a virtual gateway is written only with the "
                    "gateway the codec writes (see "
                    "`ipv4/address/virtual-gateway-address`), and NX-OS "
                    "states one for the switch: the MAC of one VLAN-record "
                    "address is not written."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/ipv4/address/virtual-gateway-address",
                reason=(
                    "Distributed Anycast Gateway (virtual_gateway_address "
                    "== the interface's primary IP) round-trips via `fabric "
                    "forwarding mode anycast-gateway`, but a SEPARATE "
                    "cross-vendor VARP virtual IP (virtual_gateway_address "
                    "!= the interface IP, the Arista/Junos shape) has no "
                    "NX-OS equivalent and drops on render.  Demoted from "
                    "supported to lossy so the separate-VIP loss is "
                    "surfaced instead of reported severity:ok (silent-loss "
                    "guard, Bucket-C stage 3)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/tunnel-type",
                reason=(
                    "`gre` and `ipip` round-trip via `tunnel mode gre ip` / "
                    "`tunnel mode ipip` (with `feature tunnel`).  `ipsec` / "
                    "`vxlan` / `eoip` have no clean NX-OS interface-encap "
                    "equivalent and drop on render — the residual lossy "
                    "surface (silent-loss guard, Bucket-C stage 3)."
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
                path="/routing/static-route/description",
                reason=(
                    "Render emits destination + next-hop + metric only; the "
                    "static-route name / description is dropped (run3)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/config/type",
                reason=(
                    "NX-OS interface-type is inferred from the name "
                    "prefix (Ethernet -> ethernetCsmacd, loopback -> "
                    "softwareLoopback, Vlan -> l3ipvlan, port-channel -> "
                    "ieee8023adLag, nve -> tunnel, mgmt -> "
                    "ethernetCsmacd).  Inference is best-effort and may "
                    "not catch every IANA type."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/system/raw-sections/vdc",
                reason=(
                    "NX-OS `vdc <name> id N / limit-resource ...` is N7K "
                    "virtualisation grammar with no canonical primitive.  "
                    "Phase 1 discards the source block and synthesises a "
                    "default single-VDC `vdc <hostname> id 1` wrapper on "
                    "render; verbatim same-vendor preservation in "
                    "raw_sections lands in a later phase."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/system/raw-sections/features",
                reason=(
                    "NX-OS `feature <name>` declarations are derived on "
                    "render from the canonical-tree shape (any SVI -> "
                    "`feature interface-vlan`, etc).  Source `feature` "
                    "lines that aren't motivated by a canonical surface "
                    "(e.g. `feature scp-server`, `feature telnet`) are "
                    "dropped; the operator must re-authorise management-"
                    "API features on the target device."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/local-users/user/privilege-level",
                reason=(
                    "NX-OS uses a named `role` (network-admin / "
                    "network-operator / custom) instead of a numeric "
                    "privilege.  The codec maps network-admin / vdc-admin "
                    "-> 15 and everything else -> 1, so cross-vendor "
                    "renderers expecting numeric privilege round-trip "
                    "non-admin roles as privilege 1.  The named role "
                    "round-trips losslessly same-vendor."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/auth-passphrase",
                reason=(
                    "A USM key is localised against the agent's own "
                    "engine ID, so a key from another vendor cannot be "
                    "re-used: the render refuses it (review comment, no "
                    "`snmp-server user` line) rather than emitting it behind "
                    "`localizedkey`, which would claim the digest was already "
                    "this agent's.  A source PASSPHRASE is portable and is "
                    "emitted without that keyword, letting NX-OS localise it.  "
                    "NX-OS 10.x introduced the `localizedV2key` digest "
                    "format; the v1 codec normalises to the older "
                    "`localizedkey` form on render.  Operators migrating "
                    "between OS versions or vendors must re-key SNMPv3 "
                    "users on the target device."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/priv-passphrase",
                reason=(
                    "Same as the auth key: the NX-OS privacy key uses the "
                    "`localizedkey` digest form, so operators migrating "
                    "between OS versions or vendors must re-key the SNMPv3 "
                    "user on the target device."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/priv-protocol",
                reason=(
                    "NX-OS's `priv` is `des` or `aes-128`, and `aes-256` "
                    "from 10.5(2); it has no AES-192 and no 3DES.  A user "
                    "of either is a review line in place of the user, the "
                    "job's warnings say so and the job is partial: written "
                    "with another cipher, the user would match no manager.  "
                    "Up to 0.8.2 such a user was written `priv aes-192` or "
                    "`priv 3des`, keywords NX-OS does not take."
                    "  A user from another platform whose hash (MD5, SHA-1, SHA-224) gives"
                    " less key than AES-256 takes is written under a `!` comment "
                    "line that asks for a check on the device, and the job is not"
                    " held: no NX-OS page found says which method NX-OS extends "
                    "such a key with, and Cisco's and the AES draft's do not "
                    "decrypt each other's users."
                    "  A user whose `priv` names no cipher (NX-OS prints `priv "
                    "<key>` as often as `priv aes-128 <key>`, and its default "
                    "moved from DES to AES-128 at 10.1(1) on the Nexus 9000) is "
                    "read with no privacy protocol, written back as it stands "
                    "onto NX-OS, and onto every other platform is a comment line "
                    "with `review:` in place of the user, and the job is "
                    "`partial`."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/group",
                reason=(
                    "An NX-OS SNMPv3 user's group is a role: a user whose "
                    "source group reads and writes every object is "
                    "written in `network-admin`, one whose group reads it "
                    "in `network-operator`, so the source's group name is "
                    "not kept.  A user whose group's grant the tree does "
                    "not hold is written in its own group under a comment "
                    "line with `review:`."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/engine-id",
                reason=(
                    "NX-OS emits engineID in colon-decimal "
                    "(`128:0:0:9:...`); cross-vendor sources typically "
                    "use hex.  Preserved verbatim same-vendor; "
                    "cross-vendor render may emit a syntactically-valid "
                    "but functionally-incorrect engineID requiring "
                    "re-keying."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group",
                reason=(
                    "NX-OS writes a VRRP group of version 2 as a `vrrp` "
                    "group (`vrrp N / priority / authentication text / "
                    "advertisement-interval / address <vip> / no "
                    "shutdown`), a VRRP group of version 3 as a `vrrpv3 N "
                    "address-family ipv4` group (`address <vip> primary / "
                    "address <vip> secondary / priority / preempt / timers "
                    "advertise / no shutdown`) and, for its IPv6 addresses, "
                    "a `vrrpv3 N address-family ipv6` group (`address <link-"
                    "local> primary / address <vip>` and the same settings), "
                    "and an HSRP group as an `hsrp` block.  The switch runs "
                    "one VRRP version, the one most groups state; a group of "
                    "the other version, or of none stated, is written in it "
                    "under a `! review:` line.  A CARP group, a VRRP group "
                    "with an IPv6 address on a switch of version 2 or with "
                    "no link-local IPv6 address, a VRRP group numbered past "
                    "255, and every VRRP group "
                    "of an interface that has such a group or an HSRP "
                    "one (NX-OS takes one first-hop protocol on an "
                    "interface) is written as HSRP, under a `! review:` "
                    "line in the group that says so -- the redundancy "
                    "intent for the virtual IP survives, but the wire "
                    "protocol changes.  What NX-OS does not take (a "
                    "priority of 0 or 255; in a `vrrp` group an MD5 key or "
                    "a second virtual address; in a `vrrpv3` group any key "
                    "or an interval past 40 seconds) is said in a `! "
                    "review:` line.  A statement of a group the parser does "
                    "not read (timers of a `vrrp` group, a preempt delay, a "
                    "type-7 key, an interval of no whole second, settings "
                    "a group's two families state differently, an HSRP "
                    "group of IPv6 addresses, tracking) is said in a row of "
                    "the job, and a group or family that is not enabled is "
                    "left out and said; the "
                    "virtual MAC and tracked interfaces are not written."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/vrrp-version",
                reason=(
                    "NX-OS's `vrrp` group is VRRP version 2 and its "
                    "`vrrpv3` group version 3, and a switch runs one of "
                    "them: the codec writes the version most of the groups "
                    "it writes in a VRRP form state (3 where as many state "
                    "each, 2 where none states one), and a group whose "
                    "source states the other version, or none, is written "
                    "in it under a `! review:` line that says so."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/routing-instances/instance/route-distinguisher",
                reason=(
                    "NX-OS supports `rd auto` as well as an explicit "
                    "`rd <asn>:<nn>`.  Per the Nexus 9000 VXLAN guide, an "
                    "IP-VRF `auto` RD derives as "
                    "`<BGP router-id>:<internal VRF ID>` -- the numbering "
                    "field is the device's RUNTIME VRF allocation index and "
                    "appears nowhere in the config text, so it can never be "
                    "resolved from a capture.  (This reason previously said "
                    "'BGP ASN + VRF VNI', which is the ROUTE-TARGET formula, "
                    "not the RD one.)  The codec preserves `auto` verbatim; "
                    "renderers must NOT synthesise a value -- #482 drops it "
                    "with a review comment on targets whose grammar has no "
                    "`auto` form.  An explicit RD round-trips losslessly."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/routing-instances/instance/rt-imports",
                reason=(
                    "NX-OS `route-target both <rt> evpn` advertises the RT "
                    "in both the IPv4-unicast AND the L2VPN-EVPN address-"
                    "family.  The `evpn` discriminator does not round-trip "
                    "cross-vendor — the RT value is preserved but the "
                    "address-family scope reverts to IPv4 unicast on a "
                    "cross-vendor target.  Same-vendor RTs round-trip "
                    "(the `both`/import/export split is reconstructed)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vxlan-vnis/vni",
                reason=(
                    "NX-OS `interface nve1 / member vni N` keeps how a VNI "
                    "replicates broadcast (a multicast group, a list of "
                    "peers, or `ingress-replication protocol bgp` where the "
                    "source has it replicate so) but not its `suppress-arp` "
                    "flag, and the output is BGP-EVPN on every render "
                    "(constant `host-reachability protocol bgp`), so a "
                    "source of legacy flood-and-learn is normalised to it.  "
                    "The VLAN↔VNI binding itself round-trips via `vlan N / "
                    "vn-segment`."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/evpn-type5-routes/route",
                reason=(
                    "EVPN Type-5 (IP-prefix) announcements are modelled as "
                    "a VRF property via `CanonicalRoutingInstance.l3_vni` "
                    "(`vrf context X / vni N` + `interface nve1 / member "
                    "vni N associate-vrf`), not per-prefix records.  The "
                    "codec does not enumerate per-prefix "
                    "`CanonicalEvpnType5Route` entries (no route-map / "
                    "prefix-filter parsing in v1); the supported canonical "
                    "alternative is the l3_vni VRF binding."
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
                path="/interfaces/interface/dot1q-inner-vlan",
                reason=(
                    "The inner 802.1Q tag of a Q-in-Q sub-interface (Cisco "
                    "IOS-XE `encapsulation dot1Q N second-dot1q M`, Junos "
                    "`vlan-tags outer N inner M`): the NX-OS sub-interface "
                    "statement this codec reads and writes, `encapsulation "
                    "dot1q <id>`, is one tag, so a source's inner tag is "
                    "reported as a drop."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/voice-vlan",
                reason=(
                    "This codec does not model NX-OS per-port voice VLAN; "
                    "dropped on render (blind-audit 65f9c01 #11)."
                ),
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
            # ── IPv6 anycast — IPv4 DAG is supported; v6 form deferred ──
            UnsupportedPath(
                path="/interfaces/interface/ipv6/address/virtual-gateway-address",
                reason=(
                    "IPv4 Distributed Anycast Gateway is supported (per-SVI "
                    "`fabric forwarding mode anycast-gateway` mirrors the "
                    "primary IPv4 into virtual_gateway_address + the "
                    "chassis-wide `fabric forwarding anycast-gateway-mac`).  "
                    "The IPv6 anycast companion parses-and-ignores in v1 — "
                    "no fixture coverage today; parity with the IOS-XE "
                    "codec's identical IPv6-anycast deferral."
                ),
            ),
            # ── Tier-3 — never auto-translatable ──
            UnsupportedPath(
                path="/routing-protocols/bgp",
                reason=(
                    "NX-OS `router bgp <asn>` is Tier-3 — captured for "
                    "the dropped_tier3_sections notification banner but "
                    "never auto-rendered cross-vendor."
                ),
            ),
            UnsupportedPath(path="/routing-protocols/ospf", reason="Tier-3."),
            UnsupportedPath(path="/routing-protocols/eigrp", reason="Tier-3."),
            UnsupportedPath(path="/routing-protocols/isis", reason="Tier-3."),
            UnsupportedPath(
                path="/access-list/extended",
                reason=(
                    "ACLs are Tier-3 — auto-translating ACL semantics "
                    "across vendors risks shipping subtly-permissive "
                    "rules.  Operator authors firewall policy manually."
                ),
            ),
            UnsupportedPath(
                path="/access-list/standard",
                reason="Tier-3 (mirrors cisco_iosxe_cli).",
            ),
            UnsupportedPath(path="/access-list/ipv6", reason="Tier-3."),
            UnsupportedPath(
                path="/firewall",
                reason=(
                    "NX-OS does not host a stateful firewall; declared "
                    "unsupported for consistency with the cross-vendor "
                    "capability surface."
                ),
            ),
            UnsupportedPath(
                path="/nat",
                reason="NX-OS does not host typical edge NAT.",
            ),
            UnsupportedPath(
                path="/qos",
                reason=(
                    "QoS (`class-map type qos` / `policy-map type qos` / "
                    "`service-policy`) is Tier-3 — DC-grade QoS is too "
                    "platform-specific to auto-translate."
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
        from ..._tier3_detection import detect_tier3_sections_nxos

        intent = parse_intent(raw)
        # Surface Tier-3 stanza headers the parser deliberately drops
        # (BGP / OSPF / EIGRP / ACLs / route-maps / QoS).  Notification-
        # only — never read by any render-side code.  Read from the text
        # the parser read: a banner's lines are text, not stanzas.
        # After them, the rows the parser itself made: a sub-interface
        # whose tag statement is not one VLAN id, and each kind of line
        # in column 0 that no reader takes.
        intent.dropped_tier3_sections = list(dict.fromkeys([
            *detect_tier3_sections_nxos(without_banner_bodies(raw)),
            *intent.dropped_tier3_sections,
        ]))
        return intent

    def clients_left_out(self, iface: Any) -> tuple[str, ...]:
        """An IPv6 client NX-OS has no line for: an address from a router's
        advertisements or from a delegated prefix.  Any other is written,
        or a comment line says why not."""
        return () if iface.dhcp_client_v6 == "dhcp6" else ("ipv6",)

    def render(self, tree: Any) -> str:
        return render_intent(tree)

    def aggregate_written_for(self, lag_name: str) -> bool:
        """A member is written into the aggregate numbered by the digits
        the LAG's name ends in, and into none where it ends in none
        (:func:`.._helpers.a_member_line_is_written_for`)."""
        return a_member_line_is_written_for(lag_name)

    def refuses_snmpv3_user(self, user: Any, source_vendor: str) -> bool:
        """The question the renderer asks of an SNMPv3 user
        (:func:`.render.refuses_snmpv3_user`)."""
        return _refuses_snmpv3_user(user, source_vendor)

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
        """Detect Cisco NX-OS ``show running-config`` text.

        Primary marker: ``!Command: show running-config`` is the first
        line of every modern NX-OS ``show running-config`` and is
        unambiguously NX-OS (IOS-XE classic emits ``Building
        configuration...`` / ``Current configuration :`` instead, which
        we treat as a hard NOT-NX-OS signal).

        Without the banner we fall back to NX-OS-SPECIFIC structural
        markers (`feature <name>` / `vdc <name> id N` / `vrf context` /
        `interface nve1`).  The bare CIDR-address form is only a bonus
        on top of those — never sufficient alone — so the probe does not
        steal captures from the CIDR-using Arista / Aruba codecs.
        """
        lowered = raw_prefix.lower()

        # Reject XML / JSON early (shared shape helper).
        if detect_input_shape(raw_prefix) is not None:
            return None

        # IOS-XE classic banners are a hard NOT-NX-OS signal.
        if "building configuration" in lowered:
            return None
        if "current configuration :" in lowered:
            return None

        # NX-OS-specific structural markers.
        nxos_specific = 0
        if re.search(r"^feature[^\S\n]+\S+", raw_prefix, re.MULTILINE | re.IGNORECASE):
            nxos_specific += 1
        if re.search(r"^vdc[^\S\n]+\S+[^\S\n]+id[^\S\n]+\d+", raw_prefix,
                     re.MULTILINE | re.IGNORECASE):
            nxos_specific += 1
        if re.search(r"^vrf[^\S\n]+context[^\S\n]+\S+", raw_prefix,
                     re.MULTILINE | re.IGNORECASE):
            nxos_specific += 1
        if re.search(r"^interface[^\S\n]+nve1\b", raw_prefix,
                     re.MULTILINE | re.IGNORECASE):
            nxos_specific += 1
        # NX-API management plane (``nxapi http port`` / ``feature nxapi``)
        # is NX-OS-exclusive and commonly the FIRST management line — it
        # lands inside the 500-byte probe window even when the `feature`
        # feature-set lines sit deeper in the config.
        if re.search(r"^nxapi\b", raw_prefix, re.MULTILINE | re.IGNORECASE):
            nxos_specific += 1

        if "!command: show running-config" in lowered:
            if nxos_specific >= 1:
                return (98, "NX-OS !Command banner + structural markers")
            # Banner alone is still unambiguous, but require a CIDR
            # interface address as a minimal structural sanity check so
            # a bare banner pasted with non-NX-OS body doesn't claim it.
            if re.search(r"^[^\S\n]+ip[^\S\n]+address[^\S\n]+\d+\.\d+\.\d+\.\d+/\d+",
                         raw_prefix, re.MULTILINE | re.IGNORECASE):
                return (98, "NX-OS !Command banner + CIDR addressing")
            return (90, "NX-OS !Command banner")

        # RANCID / oxidized collection header — a definitive vendor
        # declaration (real config repos prepend it), higher-signal than
        # IOS-lookalike structure.  Without it, marker-light NX-OS (bare
        # BGP / NTP / SSH snippets carrying only `feature X` or nothing
        # structural) scored 0-70 here and lost the alphabetical tie to
        # `cisco_iosxe_cli` (dogfood detection sweep).  Mirrors the
        # arista_eos RANCID marker; zero false-positive (it names NX-OS).
        if re.search(r"^![^\S\n]*RANCID-CONTENT-TYPE:[^\S\n]*cisco-nx\b",
                     raw_prefix, re.MULTILINE | re.IGNORECASE):
            return (97, "RANCID-CONTENT-TYPE: cisco-nx header")

        # No banner — lean on NX-OS-specific markers only.
        if nxos_specific >= 2:
            return (90, f"NX-OS structural markers ({nxos_specific})")
        if nxos_specific == 1:
            return (70, "one NX-OS structural marker")
        return None
