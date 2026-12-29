"""
``ArubaAOSCXCodec`` — bidirectional codec for Aruba AOS-CX
``show running-config`` text.

Targets the modern Aruba switch portfolio (6000 / 6100 / 6200 / 6300 /
6400 / 8100 / 8320 / 8325 / 8360 / 8400 / 9300 / CX-10000) on AOS-CX
10.x.  **Distinct vendor identity from ``aruba_aoss``** — AOS-CX is a
ground-up redesign (explicitly inspired by Arista EOS), NOT a successor
to the ProVision/AOS-S grammar; the two share nothing beyond the vendor
logo.  Use the ``aruba_aoss`` codec for legacy ArubaOS-Switch (16.x)
captures.

Module layout mirrors the ``cisco_nxos`` post-split shape:

* ``codec.py`` (this file) — the class with metadata / capabilities /
  probe / port-name delegates.  ``parse()`` / ``render()`` are one-line
  delegators to the sibling modules.
* ``parse.py`` — line-scan + per-stanza dispatch over AOS-CX text.
* ``render.py`` — canonical tree → AOS-CX running-config text.
* ``port_names.py`` — cross-vendor port-name bridge (the multi-token
  ``vlan N`` / ``lag N`` / ``1/1/1`` name shapes).

``iter_xpaths`` is inherited from :class:`CodecBase`, which walks a
``CanonicalIntent`` via the shared ``canonical.xpath_walker`` — AOS-CX
introduces no new canonical xpaths, so no override is needed (#64).

This codec landed in phases (Tier-1 first, mirroring the ``cisco_nxos``
cadence).  **Phase 1**: hostname, basic-L3 interfaces (description /
admin-state / mtu / IPv4 + IPv6 CIDR / ``vrf attach``), VLANs (id + name
+ description), top-level ``vrf`` declarations (name), and default-VRF
static routes.  **Phase 2**: the L2 switchport surface (``no routing`` +
``vlan access`` / ``vlan trunk native`` / ``vlan trunk allowed``) with
VLAN-centric port projection, LAGs (``interface lag N`` + per-port ``lag
N`` + ``lacp mode``), and local users (``user <name> group <group>
password ciphertext <blob>``).  **Phase 2b**: SNMP — v2c community,
``system-location`` / ``system-contact``, and ``snmpv3 user`` USM users
(``auth-pass`` / ``priv-pass`` ciphertext).  **Phase 3**: the
``active-gateway`` anycast surface (the VSX/EVPN distributed gateway —
``active-gateway ip <vip>`` mirrors into ``virtual_gateway_address`` +
``active-gateway ip mac <mac>`` -> ``anycast_gateway_mac``, and
``active-gateway ipv6 <vip>`` onto the IPv6 address that holds it; reuses the
certified NX-OS DAG / IOS-XE SD-Access canonical surface).  **Phase 4**
(this commit): the L2 VXLAN VLAN↔VNI binding (``interface vxlan 1`` /
``source ip <X>`` / ``vni <VNI>`` / nested ``vlan <VLAN>`` ->
:class:`CanonicalVxlan`), and a real-capture corpus (the Apache-2.0
``aruba/aoscx-ansible-dcn-workflows`` reference fabric — VXLAN leaves +
active-gateway cores) wired into ``test_real_captures``.  ``certainty``
is now ``certified`` — the supported surface round-trips on the real
corpus (the active-gateway surface, synthetic-only through Phase 3, is
now exercised by the real arch4 core configs).  A VRF's ``rd`` and
``route-target ... evpn`` lines and the symmetric-IRB L3 VNI (``vni N``
/ ``routing`` / ``vrf <name>``) are read and written (HPE, AOS-CX 10.06
VXLAN EVPN Guide).  Still deferred: the per-VLAN L2VNI RD/RT
(``auto``-derived, no canonical home), VSX, and VRRP.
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
        "No HSRP is written, so neither is the version of an HSRP "
        "group (`standby version 2` on IOS-XE, `hsrp version 2` on "
        "NX-OS).",
        ("/interfaces/interface/vrrp-groups/group/hsrp-version",),
    ),
    (
        "No generic tunnel is written "
        "(`/interfaces/interface/tunnel-type` is unsupported), so neither "
        "is either end of one: its source and its destination.",
        (
            "/interfaces/interface/tunnel-source-address",
            "/interfaces/interface/tunnel-source-interface",
            "/interfaces/interface/tunnel-destination",
        ),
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
        "No EVPN Type-5 route is written: the codec has no form for one.",
        ("/evpn-type5-routes/route",),
    ),
)


#: Every walkable path this codec writes only in some cases, or a record
#: it writes without the field, by the reason.  Spread into
#: ``_CAPS.lossy`` (severity ``warn``: the job says so and stays
#: ``completed``); ``tests/unit/migration/
#: test_a_supported_path_is_written.py`` holds the matrix to the render.
_DROPPED: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "The codec reads and writes a DHCP client on the management port "
        "and on a VLAN interface (`ip dhcp`): another interface is written "
        "without one, and so is each VLAN interface after the first, since "
        "AOS-CX 10.13 takes one at a time; the job names it and is "
        "`partial`.",
        ("/interfaces/interface/dhcp-client",),
    ),
    (
        "The codec reads and writes an IPv6 address made from a router's "
        "advertisements on a port and a VLAN interface (`ipv6 address "
        "autoconfig`, at most 15 of them) and a DHCPv6 client on one VLAN "
        "interface (`ipv6 dhcp`): any other is left out, the job names it "
        "and is `partial`.",
        ("/interfaces/interface/dhcp-client-v6",),
    ),
    (
        "A MAC-VRF is written as a VRF of its name.  Its route "
        "distinguisher and route targets are an EVPN instance's, which "
        "AOS-CX states under `evpn` / `vlan`: they are left out, and a "
        "`! review:` line says so.",
        ("/routing-instances/instance/mac-vrf-of-no-vlan",),
    ),
)


@register
class ArubaAOSCXCodec(CodecBase):
    """Bidirectional codec for Aruba AOS-CX ``show running-config`` output.

    Separate ``vendor_id=aruba_aoscx`` from ``aruba_aoss`` — its own
    vendor row in ``netcanon/migration/vendors/aruba_aoscx.yaml``.
    """

    name: ClassVar[str] = "aruba_aoscx"
    #: See ``CodecBase.local_user_target_label``.
    local_user_target_label: ClassVar[str | None] = "ArubaOS-CX"
    version_hint: ClassVar[str | None] = "10.x"
    input_format: ClassVar[str] = "cli-aoscx"
    direction: ClassVar[str] = "bidirectional"
    certainty: ClassVar[str] = "certified"
    canonical_model: ClassVar[str] = "openconfig-lite"
    description: ClassVar[str] = (
        "Paste the output of `show running-config` from an Aruba AOS-CX "
        "switch (6000 / 8000 / 9300 / CX-10000 series).  AOS-CX is "
        "Aruba's modern NOS; its grammar is distinct from the legacy "
        "ArubaOS-Switch (use the `aruba_aoss` codec for AOS-S / ProVision "
        "captures)."
    )
    sample_input: ClassVar[str] = (
        "!\n"
        "!Version ArubaOS-CX Virtual.10.13.1000\n"
        "!export-password: default\n"
        "hostname Aruba-Leaf1\n"
        "!\n"
        "vrf RED\n"
        "vlan 1\n"
        "vlan 10\n"
        "    name PROD\n"
        "    description Production servers\n"
        "interface 1/1/1\n"
        "    no shutdown\n"
        "    mtu 9198\n"
        "    ip address 192.0.2.1/31\n"
        "interface vlan 10\n"
        "    no shutdown\n"
        "    vrf attach RED\n"
        "    ip address 10.10.10.1/24\n"
        "interface loopback 0\n"
        "    ip address 192.0.2.255/32\n"
        "ip route 0.0.0.0/0 192.0.2.2\n"
    )
    output_extension: ClassVar[str] = "cfg"
    #: See ``CodecBase.writes_vlans_out_of_service``.
    writes_vlans_out_of_service: ClassVar[bool] = True

    # The render writes no logging line and no RADIUS server
    # (``/system/syslog-server`` and ``/radius-servers`` are
    # unsupported in the matrix below), so the syslog and RADIUS
    # panes show the amber banner when this codec is the target.
    # Held to the render by tests/unit/migration/test_server_rename.py.
    unsupported_rename_categories: ClassVar[frozenset[str]] = frozenset({
        "syslog", "radius",
    })

    #: AOS-CX names are numbers and fixed lower-case words (``lag1``,
    #: ``vlan10``, ``mgmt``): another case is never another interface.
    #: See ``CodecBase.port_names_case_sensitive``.
    port_names_case_sensitive: ClassVar[bool] = False

    #: HPE's ``interface`` command for a sub-interface (AOS-CX
    #: Fundamentals Guide, sub-interface chapter, 6300/6400 and the
    #: 8100, 83xx and 10000 series) numbers it 1 to 4094.  See
    #: ``CodecBase.largest_unit``.
    largest_unit: ClassVar[int | None] = 4094

    _CAPS: ClassVar[CapabilityMatrix] = CapabilityMatrix(
        adapter="aruba_aoscx",
        vendor_id="aruba_aoscx",
        version_range="10.x",
        device_classes=[DeviceClass.switch, DeviceClass.router],
        supported=[
            "/interfaces/interface/config/ip-mtu",  # an IP MTU of its own: `ip mtu`
            "/interfaces/interface/config/ip-mtu-beside-mtu",  # `ip mtu` beside the interface MTU
            "/interfaces/interface/dot1q-vlan",  # a sub-interface's `encapsulation dot1q <VLAN-ID>`
            # System
            "/system/hostname",
            # The domain, the resolvers and the time servers of the
            # ``default`` VRF (``.management_plane``): a server of
            # another VRF, and a time server of a client that is not
            # enabled, are left out with a row.
            "/system/domain",
            "/system/dns-server",
            "/system/ntp-server",
            # ``clock timezone <name>``, the name in lower case
            # (netcanon/migration/_time_zones.py).
            "/system/timezone",
            # Interfaces — name + basic L3 (Phase 1)
            "/interfaces/interface/name",
            "/interfaces/interface/config/description",
            "/interfaces/interface/config/enabled",
            "/interfaces/interface/config/mtu",
            "/interfaces/interface/ipv4/address/ip",
            "/interfaces/interface/ipv4/address/prefix-length",
            "/interfaces/interface/ipv6/address/ip",
            "/interfaces/interface/ipv6/address/prefix-length",
            "/interfaces/interface/config/vrf",
            # VLANs — id + name + description (Phase 1)
            "/vlans/vlan/id",
            "/vlans/vlan/name",
            "/vlans/vlan/description",
            # Static routes, of the global table and of a VRF
            "/routing/static-route",
            "/routing/static-route/vrf",   # ``ip route ... vrf <name>``
            # VRF — its name, and the `rd` and `route-target ... evpn`
            # lines of its stanza; an instance that is not a VRF (a
            # MAC-VRF) has its RD and route-targets in a comment line
            # that holds the job.
            "/routing-instances/instance/name",
            "/routing-instances/instance/route-distinguisher",
            "/routing-instances/instance/rt-imports",
            "/routing-instances/instance/rt-exports",
            # The L3 VNI (`vni N` / `routing` / `vrf <name>` under
            # `interface vxlan 1`); one AOS-CX cannot take is a comment
            # line that holds the job.
            "/routing-instances/instance/l3-vni",
            # ── Phase 2: L2 switchport + VLAN port membership ──
            "/interfaces/interface/switchport-mode",
            "/interfaces/interface/access-vlan",
            "/interfaces/interface/trunk-allowed-vlans",
            "/interfaces/interface/trunk-native-vlan",
            "/interfaces/interface/lag-member-of",
            "/vlans/vlan/tagged-ports",
            "/vlans/vlan/untagged-ports",
            # A VLAN record's address: written as ``interface vlan <N>``
            # (synthesize_svis_from_vlan_l3) where the tree has none.
            "/vlans/vlan/ipv4/address/ip",
            # The first address of a VLAN is its primary one and is
            # written so (`_primary_address`).
            "/vlans/vlan/ipv4/address/secondary-ip",
            # ── Phase 2: LAGs (`interface lag N`) ──
            "/lags/lag/name",
            "/lags/lag/members",
            # /lags/lag/mode is LOSSY, not supported — see the lossy list
            # below (cross-vendor render gap: a foreign-named LAG with no
            # kind-`lag` interface re-parses as static; audit bb47f21 T0-1).
            # ── Phase 2: local users (`user X group G password ciphertext`) ──
            "/local-users/user/name",
            "/local-users/user/hashed-password",
            # ── Phase 2b: SNMP (v2c community + v3 USM) ──
            "/snmp/community",
            "/snmp/community/read-write",
            "/snmp/community/more-than-one",
            "/snmp/location",
            "/snmp/contact",
            "/snmp/v3-user",
            # `snmp-server host <address> trap version v2c community <c>`
            # (:mod:`.snmp_trap_hosts`); a community the switch answers
            # no query with is on the host line alone.
            "/snmp/trap-host",
            "/snmp/trap-host/inform",
            "/snmp/trap-host/community",
            "/snmp/trap-host/trap-only-community",
            # ── Phase 3: active-gateway anycast (VSX/EVPN distributed
            # gateway) — `active-gateway ip <vip>` goes on the address
            # whose network holds it, one an address
            # (``parse._gateways_of_v4``), + `active-gateway ip mac <mac>`. ──
            "/interfaces/interface/ipv4/address/virtual-gateway-address",
            # The same on a VLAN record's address: the interface written
            # for it (synthesize_svis_from_vlan_l3) holds the record whole.
            "/vlans/vlan/ipv4/address/virtual-gateway-address",
            # `active-gateway ipv6 <vip>`, on the first global address
            # that holds it, with `active-gateway ipv6 mac <mac>`.
            "/interfaces/interface/ipv6/address/virtual-gateway-address",
            "/anycast-gateway-mac",
            # ── Phase 4: VXLAN L2 VLAN↔VNI binding (`interface vxlan 1`
            # / `vni <VNI>` / nested `vlan <VLAN>`). ──
            "/vxlan-vnis/vni",
            # `source ip <address>`; an address that is not IPv4 is a
            # comment line that says why and holds the job.
            "/vxlan-vnis/source-address",
            # `vtep-peer <address>` under `vni <N>`, a line a peer (HPE,
            # AOS-CX 10.06 VXLAN EVPN Guide); a peer that is not IPv4 is
            # a comment line that says so and holds the job.
            "/vxlan-vnis/flood-list",
        ],
        lossy=[
            LossyPath(
                path="/lags/lag/balancing",
                reason=BALANCING_NOT_WRITTEN,
                severity="warn",
            ),
            level_between_not_kept(
                "with `group operators`"
            ),
            LossyPath(
                path="/local-users/user/role",
                reason=(
                    "A local user's role is a name of the platform that defines"
                    " it.  It is written as it stands only from a config of "
                    "AOS-CX.  From another platform the account is given `group"
                    " administrators` at privilege 15 and `group operators` "
                    "below it, chosen from the privilege level; the source's "
                    "role is not carried."
                    "  An account in a user group the source config defines is "
                    "written under a `review:` line onto AOS-CX, since what the"
                    " group grants is not translated, and the job is `partial`."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/lags/lag/mode",
                reason=(
                    "AOS-CX emits the LAG `lacp mode` only for a kind-`lag` "
                    "interface present in the tree, so a same-vendor bundle "
                    "round-trips cleanly. The loss is cross-vendor: a source "
                    "whose LAG lives only in `tree.lags` under a foreign name "
                    "(e.g. `Port-Channel1`) has no matching AOS-CX `interface "
                    "lag N` stanza, so no `lacp mode` line is rendered and the "
                    "mode re-parses as `static` from the surviving member "
                    "`lag N` reference (audit bb47f21 T0-1)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/routing-instances/instance/instance-type",
                reason=(
                    "Renders every routing instance as a `vrf <name>` stanza: "
                    "AOS-CX has no mac-vrf syntax, so the mac-vrf vs vrf "
                    "instance-type discriminator downgrades to vrf on render "
                    "(a mac-vrf's RD and route-targets are left out under a "
                    "comment line that holds the job). Declared lossy so "
                    "validate_against surfaces the loss instead of reporting "
                    "severity:ok (audit e5b77d7, PR-2c)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/ipv4/address/virtual-gateway-mac",
                reason=(
                    "Written on the VLAN interface made for the VLAN record "
                    "(synthesize_svis_from_vlan_l3) as on an interface of "
                    "the tree: one MAC an interface, and the parser reads "
                    "one MAC a device, so a per-address MAC is not read back."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/ipv6/address/virtual-gateway-mac",
                reason=(
                    "Mirror of the IPv4 case: an IPv6 active gateway is "
                    "written with its address's own MAC, else the "
                    "switch-wide one (`active-gateway ipv6 mac <mac>`); "
                    "AOS-CX holds one such MAC an interface, so a second "
                    "on one interface is a `! review:` line, and the "
                    "parser reads one MAC a device back."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/ipv4/address/virtual-gateway-mac",
                reason=(
                    "An active gateway is written with its address's own "
                    "MAC (a Junos unit states one), else the switch-wide "
                    "one (canonical anycast_gateway_mac), as "
                    "`active-gateway ip mac <mac>` under the interface.  "
                    "AOS-CX holds one such MAC an interface: a second "
                    "MAC on one interface is not written, and a "
                    "`! review:` line says so.  The parser reads one MAC "
                    "a device (anycast_gateway_mac) and names in a row an "
                    "interface whose MAC is not the device's, so a "
                    "per-address MAC is not read back."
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
            LossyPath(
                path="/interfaces/interface/config/type",
                reason=(
                    "AOS-CX declares no IANA ifType; the codec infers it "
                    "from the interface-name shape (`1/1/1` -> "
                    "ethernetCsmacd, `vlan N` -> l3ipvlan, `lag N` -> "
                    "ieee8023adLag, `loopback N` -> softwareLoopback, "
                    "`mgmt` -> ethernetCsmacd, `vxlan N` -> tunnel).  "
                    "Inference is best-effort and may not catch every "
                    "IANA type."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/system/raw-sections/version-banner",
                reason=(
                    "The `!Version ArubaOS-CX <release>` banner + the "
                    "`!export-password` / service footer lines (`ssh "
                    "server`, `https-server`, `clock` other than "
                    "`clock timezone`, "
                    "`spanning-tree`, `system interface-group`) are "
                    "discarded on parse and a synthesised banner is "
                    "emitted on render.  The parsed `source_version` is "
                    "metadata only; the operator must re-apply "
                    "management-plane services on the target device."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/local-users/user/privilege-level",
                reason=(
                    "AOS-CX uses a named `group` (administrators / "
                    "operators / auditors / custom) instead of a numeric "
                    "privilege.  The codec maps administrators -> 15 and "
                    "everything else -> 1, so cross-vendor renderers "
                    "expecting numeric privilege round-trip non-admin "
                    "groups as 1.  The named group round-trips losslessly "
                    "same-vendor.  The `password ciphertext` blob is "
                    "AES-encrypted with the device key (portable "
                    "same-device only); cross-vendor migration requires "
                    "re-keying on the target."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/auth-passphrase",
                reason=(
                    "`auth-pass ciphertext <blob>` CLAIMS the value is "
                    "encrypted under "
                    "this device's key, which holds only for a key this "
                    "switch produced: a key belonging to another agent is "
                    "therefore REFUSED on render (review comment, no `snmpv3 "
                    "user` line) rather than emitted behind a claim that "
                    "would make it authenticate nobody.  A source PASSPHRASE "
                    "is portable and renders through `auth-pass plaintext`, "
                    "which the switch encrypts itself -- previously it was "
                    "mislabelled `ciphertext` and stored as a blob."
                ),
                severity="warn",
            ),
            # ``/snmp/v3-user/auth-protocol`` is not here: AOS-CX has
            # every canonical authentication protocol (md5, sha, and
            # since 10.13 sha224 to sha512), each written as the switch
            # names it.
            LossyPath(
                path="/snmp/v3-user/priv-protocol",
                reason=(
                    "AOS-CX's `priv` is des, aes (AES-128), or since 10.13 "
                    "aes192 or aes256, each written as the switch names it. "
                    " It has no 3DES: a user of it is a `!` comment line "
                    "with `review:` in place of the user, never written with "
                    "another cipher (`3des` was once written `des`, a weaker "
                    "one), and the job is `partial`.  At its default "
                    "`snmpv3 security-level auth-privacy` the switch admits "
                    "only a user with privacy, and the output does not "
                    "change that level: a user with none is written under "
                    "a `review:` line.  A user with no authentication, or "
                    "with a protocol and not its key, is a `review:` line "
                    "in place of the user (one with no authentication was "
                    "once left out unsaid, and an empty key slot once "
                    "written)."
                    "  A user from another platform whose hash (MD5, SHA-1;"
                    " SHA-224 for AES-256) gives"
                    " less key than AES-192 or AES-256 takes is written under a "
                    "`!` comment line that asks for a check on the device, and "
                    "the job is not held: no HPE page found says which method "
                    "AOS-CX extends such a key with, and Cisco's and the AES "
                    "draft's do not decrypt each other's users."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/priv-passphrase",
                reason=(
                    "Same as the auth key: the privacy value is a "
                    "`ciphertext` blob encrypted with the device key "
                    "(portable same-device only), so a foreign key is refused "
                    "with its user rather than re-emitted, and a portable "
                    "passphrase renders through `priv-pass plaintext` for the "
                    "switch to encrypt.  Re-key the user on the target."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/group-access",
                reason=(
                    "AOS-CX `snmpv3 user` syntax carries no VACM group: "
                    "a user reads (`access-level ro`) or reads and writes "
                    "(`access-level rw`), every object where it is given "
                    "no view.  A group that reads every object is written "
                    "`ro`, one that writes it `rw` (which writes only the "
                    "objects the switch lets SNMP set); a group that "
                    "grants no access, or a grant the source states in "
                    "no form the tree carries, is written `ro` under a "
                    "`review:` line.  A user the switch gives a view "
                    "states no grant."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/group",
                reason=(
                    "AOS-CX `snmpv3 user` syntax carries no VACM group "
                    "binding; the user renders but the canonical group is "
                    "dropped on render."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/trap-host/v3-user",
                reason=(
                    "`snmp-server host <address> trap version v3 user <name>` "
                    "states no level: the switch sends at the level of the "
                    "user's keys.  A host is written so beside a user the "
                    "output writes at the host's own level (`priv` with a "
                    "privacy protocol, `auth` without); each other host is a "
                    "`!` comment line with `review:` naming the host and the "
                    "user, and the job is `partial`."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vxlan-vnis/source-interface",
                reason=(
                    "AOS-CX states the VTEP source as an IPv4 *address* "
                    "(`interface vxlan 1 / source ip <X>`), not an interface "
                    "name like NX-OS / Arista (`source-interface loopbackN`), "
                    "so the interface is not written: the address is "
                    "(/vxlan-vnis/source-address).  Read back, the source "
                    "interface is the one interface whose first address "
                    "that is, and none where no interface, or more than "
                    "one, has it first."
                ),
                severity="warn",
            ),
            # -- VXLAN BUM-replication underlay (silent-loss guard) --
            # Render emits the ``interface vxlan 1`` VTEP (source ip +
            # per-VNI ``vni``/``vlan`` bindings and ``vtep-peer`` flood
            # peers) but not a multicast group, so that drops while the
            # VNI binding (declared supported above) survives — declared
            # here so the validation report warns instead of reporting
            # ``severity: ok``.
            LossyPath(
                path="/vxlan-vnis/mcast-group",
                reason=(
                    "Render emits the VTEP `source ip` + per-VNI "
                    "`vni <N>` / nested `vlan <V>` bindings and a VNI's "
                    "static flood peers (`vtep-peer`), but not a "
                    "multicast underlay: a per-VNI multicast group "
                    "drops on render while the VLAN↔VNI binding survives.  "
                    "The operator re-applies the multicast underlay "
                    "on the target."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vxlan-vnis/udp-port",
                reason=(
                    "Render emits the `interface vxlan 1` VTEP + per-VNI "
                    "`vni`/`vlan` bindings but no UDP-port override, so a "
                    "non-default VXLAN UDP port (e.g. the legacy 8472) is "
                    "dropped on render and re-parses as the IANA default "
                    "4789.  The VLAN↔VNI binding survives; only the custom "
                    "port is lost.  Previously undeclared (classify() "
                    "fail-opened to supported) — Fable review MTX-2."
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
            UnsupportedPath(
                path="/interfaces/interface/config/ipv6-mtu",
                reason=(
                    "Whether AOS-CX has an IPv6 MTU of its own, and how a "
                    "config states it, is not established, so the renderer "
                    "writes none: an interface's IPv6 MTU of its own (IOS-XE or "
                    "IOS XR `ipv6 mtu`, Junos `family inet6 mtu`) is not in the "
                    "output."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/config/ipv6-mtu-beside-mtu",
                reason=(
                    "Whether AOS-CX has an IPv6 MTU of its own, and how a "
                    "config states it, is not established, so the renderer "
                    "writes none: an interface's IPv6 MTU of its own (IOS-XE or "
                    "IOS XR `ipv6 mtu`, Junos `family inet6 mtu`) is not in the "
                    "output."
                ),
            ),
            *CLIENTS_NOT_WRITTEN,
            UnsupportedPath(
                path="/interfaces/interface/address-beside-sub-interfaces",
                reason=(
                    "HPE's sub-interface guide for AOS-CX says an L3 "
                    "interface that has sub-interfaces takes no IP address "
                    "configuration.  So the address a source gives a port "
                    "or a LAG beside its sub-interfaces is not written: "
                    "the stanza gives it in a `! review:` line, and it is "
                    "reported as a drop."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/dot1q-native",
                reason=(
                    "Which routed sub-interface takes the untagged frames of "
                    "its port (IOS-XE `encapsulation dot1Q N native`, Junos "
                    "`native-vlan-id N` with the unit of that `vlan-id`): HPE "
                    "documents no such form for an AOS-CX sub-interface, "
                    "whose `encapsulation dot1q <VLAN-ID>` states one tag.  "
                    "The sub-interface is written with its tag, and which "
                    "takes the untagged frames is reported as a drop."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/dot1q-inner-vlan",
                reason=(
                    "HPE documents one tag for an AOS-CX sub-interface "
                    "(`encapsulation dot1q <VLAN-ID>`), so the inner tag of "
                    "a Q-in-Q sub-interface has no form here: a source's "
                    "inner tag is reported as a drop."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/mode",
                reason=(
                    "AOS-CX VRRP is a deferred phase (the group anchor is "
                    "unsupported); the FHRP mode is dropped on migration."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/priority",
                reason=(
                    "AOS-CX VRRP is a deferred phase (the group anchor is "
                    "unsupported); the master-election priority is dropped."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/preempt",
                reason=(
                    "AOS-CX VRRP is a deferred phase (the group anchor is "
                    "unsupported); the preempt flag is dropped."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/advertisement-interval",
                reason=(
                    "AOS-CX VRRP is a deferred phase (the group anchor is "
                    "unsupported); the advertisement interval is dropped."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/authentication",
                reason=(
                    "AOS-CX VRRP is a deferred phase (the group anchor is "
                    "unsupported); the FHRP authentication secret is dropped."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/virtual-ipv6s",
                reason=(
                    "AOS-CX VRRP is a deferred phase (the group anchor is "
                    "unsupported); the IPv6 virtual addresses are dropped."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/description",
                reason=(
                    "AOS-CX VRRP is a deferred phase (the group anchor is "
                    "unsupported); the group description is dropped."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/voice-vlan",
                reason=(
                    "This codec does not model AOS-CX per-port voice VLAN; "
                    "dropped on render (blind-audit 65f9c01 #11)."
                ),
            ),
            # ── Tier-1/2 surfaces this codec drops on render — declared so the
            #    live validation report flags the loss instead of reporting
            #    `severity: ok` (2026-06 adversarial review #9). ──
            UnsupportedPath(
                path="/system/syslog-server",
                reason="Render emits no logging/syslog config; intent.syslog_servers are dropped on migration.",
            ),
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
            # ── VRF description + RD / route-target + per-VRF static ──
            UnsupportedPath(
                path="/routing-instances/instance/description",
                reason=(
                    "The `vrf <name>` stanza is read for its `rd` and its "
                    "`route-target ... evpn` lines only; no VRF "
                    "description is read or written."
                ),
            ),
            # ── FHRP VRRP (later phase — distinct from active-gateway) ──
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group",
                reason=(
                    "AOS-CX VRRP (`vrrp <vrid> address-family` under an "
                    "SVI) is a later phase; the `active-gateway` anycast "
                    "surface (the VSX/EVPN distributed gateway) IS "
                    "supported."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/tunnel-type",
                reason=(
                    "AOS-CX's tunnel interface is not modelled.  From an "
                    "AOS-CX source `interface tunnel <n>` is read for its "
                    "address, and its mode, source and destination are "
                    "named in an `interface tunnel:` row; onto AOS-CX a "
                    "tunnel of another vendor is not written, and the job "
                    "says so and is partial."
                ),
            ),
            # ── VXLAN / EVPN — the L2 VLAN↔VNI binding and the L3 VNI are
            # supported; the per-VLAN L2VNI RD/RT is not. ──
            UnsupportedPath(
                path="/vxlan-vnis/l2vni-route-target",
                reason=(
                    "The per-VLAN L2VNI route-distinguisher / route-target "
                    "(`evpn / vlan N / rd auto / route-target export|import "
                    "...`) is almost always `auto`-derived and has no "
                    "cross-vendor canonical home — NX-OS / Arista / Junos all "
                    "auto-derive the L2VNI RD/RT from the VNI too.  The "
                    "VLAN↔VNI binding (`/vxlan-vnis/vni`) IS translated; the "
                    "RD/RT is dropped (re-derived on the target)."
                ),
            ),
            # ── Tier-3 — never auto-translatable ──
            UnsupportedPath(
                path="/routing-protocols/bgp",
                reason=(
                    "AOS-CX `router bgp <asn>` (incl. the EVPN address-"
                    "family) is Tier-3 — captured for the "
                    "dropped_tier3_sections banner but never auto-rendered "
                    "cross-vendor."
                ),
            ),
            UnsupportedPath(path="/routing-protocols/ospf", reason="Tier-3."),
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
                reason="Tier-3 (mirrors cisco_nxos).",
            ),
            UnsupportedPath(
                path="/qos",
                reason=(
                    "QoS (`class` / `policy` / `apply qos`) is Tier-3 — "
                    "too platform-specific to auto-translate."
                ),
            ),
            UnsupportedPath(
                path="/nat",
                reason="AOS-CX does not host typical edge NAT.",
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
        from ..._tier3_detection import detect_tier3_sections_aoscx

        intent = parse_intent(raw)
        # Surface Tier-3 stanza headers the parser deliberately drops
        # (BGP / OSPF / ACLs / class / policy).  Notification-only —
        # never read by any render-side code.  Read from the text the
        # parser read: a banner's lines are text, not stanzas.  After
        # them, the rows the parser itself made: a sub-interface whose
        # tag statement is not one VLAN id, the routes and VTEPs it
        # left out, and each kind of line in column 0 that no reader
        # takes.
        intent.dropped_tier3_sections = list(dict.fromkeys([
            *detect_tier3_sections_aoscx(without_banner_bodies(raw)),
            *intent.dropped_tier3_sections,
        ]))
        return intent

    def clients_left_out(self, iface: Any) -> tuple[str, ...]:
        """By the kind of the interface (:func:`.dhcp_clients.left_out`)."""
        return left_out(iface)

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
        """Detect Aruba AOS-CX ``show running-config`` text.

        Primary marker: the ``!Version ArubaOS-CX <release>`` banner is
        the first content line of every AOS-CX ``show running-config``
        and is unambiguously AOS-CX.

        Without the banner we fall back to AOS-CX-SPECIFIC structural
        markers — the ``interface <m>/<s>/<p>`` member/slot/port triple,
        ``interface lag N``, the ``vlan access`` / ``vlan trunk`` L2
        grammar, ``vrf attach``, and the ``no routing`` keyword.  These
        do not collide with the legacy ``aruba_aoss`` codec (which keys
        off a ``;`` banner + bare-numeric ``interface N`` + ``untagged``)
        or the Arista codec (which requires ``interface Ethernet`` /
        ``! device: ... EOS-``).
        """
        # Reject XML / JSON early (shared shape helper).
        if detect_input_shape(raw_prefix) is not None:
            return None

        lowered = raw_prefix.lower()

        # Definitive banner.
        if "!version arubaos-cx" in lowered:
            return (99, "AOS-CX !Version banner present")

        # Structural fallback (no banner — e.g. an operator paste).
        markers = 0
        if re.search(r"^interface[^\S\n]+\d+/\d+/\d+\b", raw_prefix, re.MULTILINE):
            markers += 1  # member/slot/port triple
        if re.search(
            r"^interface[^\S\n]+lag[^\S\n]+\d+", raw_prefix,
            re.MULTILINE | re.IGNORECASE,
        ):
            markers += 1
        if re.search(
            r"^[^\S\n]+vlan[^\S\n]+(?:access|trunk)\b", raw_prefix,
            re.MULTILINE | re.IGNORECASE,
        ):
            markers += 1
        if re.search(
            r"^[^\S\n]+vrf[^\S\n]+attach[^\S\n]+\S+", raw_prefix,
            re.MULTILINE | re.IGNORECASE,
        ):
            markers += 1
        if re.search(
            r"^[^\S\n]+no[^\S\n]+routing[^\S\n]*$", raw_prefix,
            re.MULTILINE | re.IGNORECASE,
        ):
            markers += 1

        if markers >= 2:
            return (90, f"AOS-CX structural markers ({markers})")
        if markers == 1:
            return (60, "one AOS-CX structural marker")
        return None
