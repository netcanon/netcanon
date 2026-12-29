"""
``VyOSCodec`` — bidirectional codec for VyOS ``config.boot`` /
``show configuration`` curly-brace text.

Targets the VyOS router/firewall NOS (Debian-derived; the OSS Vyatta
successor) on VyOS 1.3 / 1.4 / rolling.  VyOS stores its configuration
as a JunOS-style **curly-brace tree** — distinct from both the
line-oriented CLI of the other text codecs AND the Junos ``set``-form
the ``juniper_junos`` codec consumes (that codec keys off ``set `` lines
and ``ge-/xe-/et-`` interface names, neither of which appears in a VyOS
``config.boot``; see :meth:`VyOSCodec.probe`).

Module layout mirrors the ``cisco_nxos`` / ``aruba_aoscx`` post-split shape:

* ``codec.py`` (this file) — the class with metadata / capabilities /
  probe / port-name delegates.
* ``parse.py`` — brace-stack walker over VyOS config text.
* ``render.py`` — canonical tree → VyOS ``config.boot`` text.
* ``port_names.py`` — cross-vendor port-name bridge (Linux-style
  ``ethN`` / ``lo`` / ``bondN`` device names).

``iter_xpaths`` is inherited from :class:`CodecBase`, which walks a
``CanonicalIntent`` via the shared ``canonical.xpath_walker`` — VyOS
introduces no new canonical xpaths, so no override is needed (#64).

This codec lands in phases (Tier-1 first, mirroring the ``aruba_aoscx``
cadence).  **Phase 1**: ``system host-name``; interfaces (``ethernet``
/ ``loopback`` / ``dummy`` with ``address`` IPv4+IPv6 CIDR / ``dhcp`` /
``dhcpv6``, ``ipv6 address autoconf`` / ``description`` / ``disable`` /
``mtu``); ``vif`` VLAN sub-interfaces;
and ``protocols static`` routes.  **Phase 2**: ``system login user``
local users (name + ``authentication encrypted-password``); ``system``
/ ``service`` ``ntp`` servers; and ``bonding bondN`` LAGs (``mode
802.3ad`` or no ``mode`` → LACP, members via both the 1.4 ``member interface`` form and
the legacy ``bond-group`` form).  **Phase 3**: ``service snmp`` (v1/v2c
community + ``location`` / ``contact`` + v3 USM users) and VRF (``vrf
name <X> { table <N> }`` routing instances + the per-interface ``vrf
<X>`` binding).  **Phase 4** flipped ``certainty`` to ``certified``
against a real-capture corpus of VyOS 1.4 ``config.boot`` files from the
MIT-licensed ``cisagov/prescup-challenges`` source (6 configs spanning
IPv4/OSPF + IPv6/BGP families).  **Phase 5** (this commit) adds
``interfaces vxlan vxlanN`` netdevs (one VNI each — ``vni`` / source /
``group`` or ``remote`` / ``port``) + block-form NTP servers, real-
validated against a 2-config ``zhouleyan/wcni-kind`` (Apache-2.0) VXLAN
tunnel pair.  **Phase 6** adds *set-form* input (``show configuration
commands``): :func:`~netcanon.migration.codecs.vyos.parse._setform_to_brace`
converts ``set <path> [value]`` lines to the equivalent curly-brace text up
front, so the brace-stack walker runs unchanged (mirroring the
``juniper_junos`` block-form→set-form front-end).  The probe disambiguates
VyOS set-form from Junos set-form (which the ``juniper_junos`` codec owns).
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
from ..._disabled_accounts import its_own_disabled_account
from ..._logins import ALLOWED_FROM_NOT_WRITTEN, REMOTE_LOGIN_NOT_WRITTEN
from ..._roles import LEVEL_BETWEEN_LEFT_OUT
from ..._snmp_clients import NONE as CLIENTS_NONE
from ..._snmp_clients import is_network
from ...canonical.intent import CanonicalIntent
from .._input_shape import detect_input_shape
from ..base import CodecBase
from ..registry import register
from . import port_names as _port_names
from .parse import parse_intent
from .render import comments_before_a_node, render_intent
from .render import refuses_snmpv3_user as _refuses_snmpv3_user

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
        "A tunnel's source taken from an interface (IOS-XE `tunnel "
        "source Loopback0`) has no VyOS form: VyOS takes the address "
        "itself (`source-address`), and its `source-interface` binds the "
        "tunnel to a device instead.  The tunnel is written with a review "
        "line where its source would be.",
        ("/interfaces/interface/tunnel-source-interface",),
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
        "No EVPN Type-5 route is written: the codec has no form for one.",
        ("/evpn-type5-routes/route",),
    ),
    (
        "VyOS has no VLAN database (`/vlans/vlan/id` is unsupported): "
        "nothing held on a VLAN record is written as a VLAN's, neither its "
        "name, its description, its port lists nor its address. A VLAN "
        "interface is written as a `vif` of its interface.",
        (
            "/vlans/vlan/name",
            "/vlans/vlan/description",
            "/vlans/vlan/tagged-ports",
            "/vlans/vlan/untagged-ports",
            "/vlans/vlan/ipv4/address/ip",
        ),
    ),
    (
        "A host sent v1/v2c informs is a review line, not a host: "
        "VyOS sends a v2c trap target traps (`trap2sink`), and an inform only to an SNMPv3 target.",
        ("/snmp/trap-host/inform",),
    ),
)


#: Every walkable path this codec writes only in some cases, or a record
#: it writes without the field, by the reason.  Spread into
#: ``_CAPS.lossy`` (severity ``warn``: the job says so and stays
#: ``completed``); ``tests/unit/migration/
#: test_a_supported_path_is_written.py`` holds the matrix to the render.
_DROPPED: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "VyOS states a tunnel's kind as the `encapsulation` of an "
        "`interfaces tunnel tunN` stanza, and the stanza is chosen by the "
        "name: a tunnel whose name does not have that form (a name the "
        "port translator cannot read, which the job lists, or a render "
        "with no port translation) is written as that name's stanza, "
        "without its kind.",
        ("/interfaces/interface/tunnel-type",),
    ),
    (
        "VyOS writes a VRF as its name and its table only: its description, "
        "route distinguisher and route targets are not written.",
        (
            "/routing-instances/instance/description",
            "/routing-instances/instance/route-distinguisher",
            "/routing-instances/instance/rt-imports",
            "/routing-instances/instance/rt-exports",
        ),
    ),
    (
        "A MAC-VRF is written as a VRF of its name, without its route "
        "distinguisher and route targets.  A `review:` line says that the "
        "source has no such VRF.",
        ("/routing-instances/instance/mac-vrf-of-no-vlan",),
    ),
)


@register
class VyOSCodec(CodecBase):
    """Bidirectional codec for VyOS ``config.boot`` curly-brace text."""

    name: ClassVar[str] = "vyos"
    #: See ``CodecBase.local_user_target_label``.
    local_user_target_label: ClassVar[str | None] = "VyOS"

    def writes_disabled_user(self, user: Any, source_vendor: str) -> bool:
        """See ``CodecBase.writes_disabled_user``: an account of a VyOS
        config, as its ``disable``."""
        return its_own_disabled_account(user, source_vendor, self)

    def writes_snmp_clients_of(self, clients: list[str]) -> bool:
        """See ``CodecBase.writes_snmp_clients_of``: any list of IPv4 or
        IPv6 networks, each a ``network`` of the community -- "Subnet of
        SNMP client(s) allowed to contact system" (VyOS, SNMP).  No form
        for an empty list is established: a community with no
        ``network`` and no ``client`` answers every host."""
        return bool(clients) and all(is_network(c) for c in clients)

    version_hint: ClassVar[str | None] = "1.3/1.4"
    input_format: ClassVar[str] = "cli-vyos"
    direction: ClassVar[str] = "bidirectional"
    certainty: ClassVar[str] = "certified"
    canonical_model: ClassVar[str] = "openconfig-lite"
    description: ClassVar[str] = (
        "Paste the contents of `/config/config.boot`, the output of "
        "`show configuration` (curly-brace), or `show configuration "
        "commands` (set-form) from a VyOS router.  VyOS is the OSS "
        "Vyatta-successor NOS.  Both grammars are accepted; VyOS set-form "
        "is distinct from Juniper's — use the `juniper_junos` codec for "
        "Juniper devices."
    )
    sample_input: ClassVar[str] = (
        "interfaces {\n"
        "    ethernet eth0 {\n"
        "        address 192.0.2.1/30\n"
        "        description \"uplink\"\n"
        "    }\n"
        "    ethernet eth1 {\n"
        "        vif 100 {\n"
        "            address 10.0.100.1/24\n"
        "        }\n"
        "    }\n"
        "    loopback lo {\n"
        "        address 192.0.2.255/32\n"
        "    }\n"
        "}\n"
        "protocols {\n"
        "    static {\n"
        "        route 0.0.0.0/0 {\n"
        "            next-hop 192.0.2.2 {\n"
        "            }\n"
        "        }\n"
        "    }\n"
        "}\n"
        "system {\n"
        "    host-name vyos-router\n"
        "}\n"
        "// vyos-config-version: \"system@27:interfaces@29\"\n"
    )
    output_extension: ClassVar[str] = "conf"

    # The render writes no logging line and no RADIUS server
    # (``/system/syslog-server`` and ``/radius-servers`` are
    # unsupported in the matrix below), so the syslog and RADIUS
    # panes show the amber banner when this codec is the target.
    # Held to the render by tests/unit/migration/test_server_rename.py.
    unsupported_rename_categories: ClassVar[frozenset[str]] = frozenset({
        "syslog", "radius",
    })

    #: VyOS interface names follow fixed lower-case patterns (``eth0``,
    #: ``bond0``): ``ETH1`` is never a second interface.
    #: See ``CodecBase.port_names_case_sensitive``.
    port_names_case_sensitive: ClassVar[bool] = False

    #: A bond whose peer needs no aggregate is a mode of its own here.
    #: See ``CodecBase.active_backup_written_as``.
    active_backup_written_as: ClassVar[str] = "itself"

    #: ``vif <vid>`` is the sub-interface and its tag at once: ``eth1.200``
    #: carries VLAN 200.  See ``CodecBase.units_are_named_by_their_tag``.
    units_are_named_by_their_tag: ClassVar[bool] = True

    _CAPS: ClassVar[CapabilityMatrix] = CapabilityMatrix(
        adapter="vyos",
        vendor_id="vyos",
        version_range="1.3/1.4",
        device_classes=[DeviceClass.router, DeviceClass.firewall],
        supported=[
            "/interfaces/interface/config/ip-mtu",  # written as the one `mtu` where the tree states no payload
            "/interfaces/interface/config/ipv6-mtu",  # the one `mtu` where no payload or IP MTU is stated
            # System
            "/system/hostname",
            # ── Promotion #12: system domain-name + name-server ──
            # (system-level only; a dhcp-server subnet's leaves feed the
            # DHCP pool, not these scalars; non-IP name-servers are filtered).
            "/system/domain",
            "/system/dns-server",
            # Interfaces — name + basic L3 (Phase 1; incl. vif VLAN
            # sub-interfaces modelled as ethN.<vid> interfaces).
            "/interfaces/interface/name",
            "/interfaces/interface/config/description",
            "/interfaces/interface/config/enabled",
            "/interfaces/interface/config/mtu",
            "/interfaces/interface/ipv4/address/ip",
            "/interfaces/interface/ipv4/address/prefix-length",
            "/interfaces/interface/ipv6/address/ip",
            "/interfaces/interface/ipv6/address/prefix-length",
            "/interfaces/interface/ipv6/address/scope",   # re-inferred from the fe80::/10 prefix on parse
            "/interfaces/interface/dhcp-client",
            "/interfaces/interface/dhcp-client-v6",
            # Static routes, of the global table and of a VRF
            # (`vrf name <X> { protocols { static { route ... } } }`),
            # with the interface of each: `interface <name>` for a
            # route out an interface, `next-hop <address> { interface
            # <name> }` beside a gateway, `blackhole` for `Null0`.
            "/routing/static-route",
            "/routing/static-route/vrf",
            "/routing/static-route/interface",
            # ── Phase 2: local users (`system login user`) ──
            "/local-users/user/name",
            "/local-users/user/hashed-password",
            # ── Phase 2: NTP servers (`system`/`service` ntp) ──
            "/system/ntp-server",
            # ``system time-zone``, a tz name (netcanon/migration/_time_zones.py).
            "/system/timezone",
            # ── Phase 2: bonding LAGs (`interfaces bonding bondN`) ──
            "/lags/lag/name",
            "/lags/lag/members",
            "/lags/lag/balancing",
            "/interfaces/interface/lag-member-of",
            # ── Phase 3: SNMP (`service snmp`) — v1/v2c + v3 USM ──
            "/snmp/community",
            "/snmp/community/read-write",
            "/snmp/community/more-than-one",
            "/snmp/location",
            "/snmp/contact",
            # ``trap-target <address> { community <c> }``, sent the first
            # community; one VyOS cannot take is a comment (render.py).
            "/snmp/trap-host",
            "/snmp/trap-host/community",
            "/snmp/trap-host/trap-only-community",
            # A host sent SNMPv3 notifications: a ``v3 trap-target`` sent
            # traps with its user's keys, beside a user the output writes
            # (``snmp_targets``); otherwise a review line.
            "/snmp/trap-host/v3-user",
            "/snmp/v3-user",
            # ── Phase 3: VRF routing-instances (`vrf name <X>`) + the
            # per-interface binding (`interfaces ethernet ethN { vrf X }`).
            "/routing-instances/instance/name",
            "/interfaces/interface/config/vrf",
            # A tunnel's two ends: `remote <address>` and
            # `source-address <address>` in an `interfaces tunnel tunN`
            # stanza, beside `encapsulation gre | ipip`.  An end that is
            # not an address, a tunnel of another kind or over IPv6, and
            # a tunnel under a name that is not `tunN` are a review line
            # (render._tunnel_leaves, render._ends_not_written).
            # /interfaces/interface/tunnel-type: written only in some
            # cases, see _DROPPED.
            "/interfaces/interface/tunnel-source-address",
            "/interfaces/interface/tunnel-destination",
            # ── Phase 5: VXLAN netdevs (`interfaces vxlan vxlanN`) — one
            # VNI per netdev (vni + source + mcast/flood + udp port).
            "/vxlan-vnis/vni",
            "/vxlan-vnis/source-address",
            "/vxlan-vnis/mcast-group",
            "/vxlan-vnis/flood-list",
            "/vxlan-vnis/udp-port",
        ],
        lossy=[
            LossyPath(
                path="/local-users/user/role",
                reason=(
                    "A local user's role is a name of the platform that defines"
                    " it.  VyOS states no role: every login user on VyOS 1.3 to"
                    " 1.5 has full configuration access and sudo.  An account "
                    "at privilege 15 is written without its role, and one below"
                    " it is a review comment rather than an administrator."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/config/ip-mtu-beside-mtu",
                reason=(
                    "VyOS has one MTU for the payload and the IP packet. An "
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
                    "VyOS has one MTU for the payload and the IP "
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
                path="/routing-instances/instance/instance-type",
                reason=(
                    "Renders the VRF as `set vrf name <name>` (see "
                    "/routing-instances/instance/name), which has no mac-vrf form, "
                    "so the mac-vrf vs vrf instance-type discriminator downgrades "
                    "to vrf on render. Declared lossy so validate_against surfaces "
                    "the loss instead of reporting severity:ok (audit e5b77d7, PR-2c)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/routing/static-route/description",
                reason=(
                    "Render emits destination + next-hop + distance only; "
                    "the static-route name / description is dropped (run3)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/config/type",
                reason=(
                    "VyOS declares no IANA ifType; the codec infers it "
                    "from the interface-name shape (`ethN` -> "
                    "ethernetCsmacd, `lo`/`dumN` -> softwareLoopback, "
                    "`bondN` -> ieee8023adLag, `tunN` -> tunnel).  "
                    "Best-effort."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/system/raw-sections/version-banner",
                reason=(
                    "The `// vyos-config-version` component-version trailer "
                    "is discarded on parse and a synthesised trailer is "
                    "emitted on render.  The `service` / `system` "
                    "management-plane nodes no reader takes (SSH / syslog / "
                    "DNS) are not translated, and each is a row of the "
                    "Tier-3 banner.  The operator must re-apply those "
                    "services on the target."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/local-users/user/privilege-level",
                reason=(
                    "VyOS `system login user` accounts have no numeric "
                    "privilege level (configured users have full access); "
                    "the codec reads a login user as privilege 15 with no "
                    "role, and as privilege 1 where the config says it is an "
                    "operator (`level operator`, `operator group <g>`).  The "
                    "`encrypted-password` hash round-trips verbatim "
                    "same-vendor; cross-vendor migration requires re-keying."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/lags/lag/mode",
                reason=(
                    "VyOS bonding `mode 802.3ad` (LACP), and a bond with no "
                    "`mode` (802.3ad is the default), map to `active`, and a "
                    "`passive` bundle comes back `active`.  `active-backup`, "
                    "`transmit-load-balance` and `adaptive-load-balance` need "
                    "no aggregate on the peer and map to `active-backup`; "
                    "`round-robin`, `xor-hash` and `broadcast` are a static "
                    "aggregate, `static`.  How each spreads its traffic is "
                    "kept, as /lags/lag/balancing."
                ),
                severity="warn",
            ),
            # ── Phase 3: SNMP v3 USM keys + engineID, VRF table id ──
            LossyPath(
                path="/snmp/v3-user/auth-passphrase",
                reason=(
                    "VyOS stores the v3 USM auth / privacy keys as an opaque "
                    "`encrypted-password` blob localised against its own agent "
                    "engine ID; it round-trips verbatim same-vendor.  A "
                    "passphrase from any source is written as "
                    "`plaintext-password`, which VyOS turns into its own key "
                    "on commit (VyOS documentation, `service snmp`).  A key "
                    "another device localised or encrypted is REFUSED on "
                    "render (the whole `user` entry is skipped with a review "
                    "comment) rather than written into a leaf where it would "
                    "authenticate nobody: re-create the v3 user and re-key it "
                    "on the target.  VyOS refuses on commit a user without a "
                    "group, an authentication key and a privacy key (vyos-1x "
                    "`service_snmp.py`), and its documentation asks for a "
                    "passphrase of at least 8 characters: such a user is a "
                    "review comment in place of the user, and the job is "
                    "`partial`."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/auth-protocol",
                reason=(
                    "VyOS `snmp v3 user ... auth type` is md5 or sha "
                    "(HMAC-SHA-96), each written as VyOS names it.  It has no "
                    "SHA-2: a user of sha224, sha256, sha384 or sha512 is a "
                    "comment with `review:` in place of the user, never "
                    "written with another hash (every SHA-2 was once written "
                    "`sha`), and the job is `partial`."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/priv-protocol",
                reason=(
                    "VyOS `snmp v3 user ... privacy type` is des or aes "
                    "(CFB128-AES-128), each written as VyOS names it.  It has "
                    "no AES-192, AES-256 or 3DES: a user of one is a comment "
                    "with `review:` in place of the user, never written with "
                    "another cipher (AES-192/256 were once written `aes` and "
                    "3DES `des`), and the job is `partial`."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/priv-passphrase",
                reason=(
                    "Same as the auth key: the VyOS privacy key is an opaque "
                    "`encrypted-password` blob; it round-trips verbatim same-"
                    "vendor, a foreign passphrase is written as "
                    "`plaintext-password`, and a foreign localised or "
                    "encrypted key is refused with the user rather than "
                    "re-emitted.  A user with no privacy key, or a privacy "
                    "key with no privacy protocol, is a review comment in "
                    "place of the user: VyOS refuses it on commit (once a "
                    "user of no privacy was written without it)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/engine-id",
                reason=(
                    "VyOS declares a single config-wide `engineid` for the "
                    "whole SNMP agent; the canonical model carries the "
                    "engineID per-user, so the codec maps the one VyOS value "
                    "onto every v3 user (and emits a single `engineid` on "
                    "render when the users share one)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/routing-instances/instance/table",
                reason=(
                    "VyOS requires a numeric `table <id>` on every `vrf name "
                    "<X>`; the canonical RoutingInstance carries no table "
                    "number, so the codec synthesises a deterministic id "
                    "(100 + sort-index) on render.  The original table id is "
                    "not preserved."
                ),
                severity="warn",
            ),
            # ── Phase 5: VXLAN ──
            LossyPath(
                path="/vxlan-vnis/source-interface",
                reason=(
                    "VyOS states the VTEP source as `source-address <ip>` "
                    "(/vxlan-vnis/source-address); its `source-interface` is "
                    "the device the VXLAN rides on.  A source interface that "
                    "only holds the source address is not written beside it; "
                    "read back, it is the one interface whose first address "
                    "that is, and none where no interface, or more than one, "
                    "has it first."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vxlan-vnis/vlan-id",
                reason=(
                    "VyOS models ONE VNI per `vxlan vxlanN` netdev with no "
                    "VLAN on the device (the L2 VLAN binding lives on a "
                    "separate `bridge`); the required canonical `vlan_id` is "
                    "synthesised from the VNI and the netdev name is "
                    "regenerated `vxlan<index>` on render — both deterministic "
                    "(same-vendor round-trip stable, cross-vendor advisory).  "
                    "A VLAN the source states (a single VXLAN device's "
                    "`vlan-to-vni`, or another vendor's VNI) is not written: "
                    "the codec writes for VyOS 1.3 too, and a `review:` line "
                    "names the VNI and the VLAN."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/dot1q-vlan",
                reason=(
                    "A routed sub-interface (Cisco `encapsulation dot1Q "
                    "N`, Junos `unit N vlan-id`) is a `vif` under its "
                    "port, and a vif's number IS its 802.1Q tag: the "
                    "port translator names it `<port>.<tag>`, so its "
                    "unit number is not kept where it is not its tag, "
                    "and two units of one port with one tag are one "
                    "vif.  Only the port translator makes that name: "
                    "a sub-interface whose name is not a VyOS port's "
                    "(the bare pipeline translates no port names) is "
                    "written under its source name with no tag."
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
            LEVEL_BETWEEN_LEFT_OUT,
            UnsupportedPath(
                path=CLIENTS_NONE,
                reason=(
                    "A community the source answers from no host: VyOS states "
                    "the networks and hosts a community answers (`network`, "
                    "`client`), and one that states neither answers every "
                    "host, so no form for none is established.  The community "
                    "is left out rather than written open to every host."
                ),
            ),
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
                    "`encapsulation dot1Q N second-dot1q M`, Junos `vlan-tags "
                    "outer N inner M`) has no form in this codec, and the "
                    "renderer leaves such a sub-interface out with a comment "
                    "line: as a `vif` of its outer tag it would take that "
                    "VLAN's single-tagged frames.  VyOS QinQ (`vif-s <id> "
                    "vif-c <id>`) is not this field: its service tag is "
                    "802.1ad, Ethertype 0x88a8 by default, and the parser "
                    "leaves a `vif-s` block out with a row."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group",
                reason=(
                    "VyOS VRRP / VRRPv3 is not modelled by the codec; the "
                    "group is dropped on migration."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/mode",
                reason=(
                    "VyOS VRRP is not modelled (see the group anchor); the "
                    "FHRP mode is dropped."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/priority",
                reason=(
                    "VyOS VRRP is not modelled (see the group anchor); the "
                    "election priority is dropped."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/preempt",
                reason=(
                    "VyOS VRRP is not modelled (see the group anchor); the "
                    "preempt flag is dropped."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/advertisement-interval",
                reason=(
                    "VyOS VRRP is not modelled (see the group anchor); the "
                    "advertisement interval is dropped."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/authentication",
                reason=(
                    "VyOS VRRP is not modelled (see the group anchor); the "
                    "FHRP authentication is dropped."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/virtual-ipv6s",
                reason=(
                    "VyOS VRRP is not modelled (see the group anchor); the "
                    "IPv6 virtual addresses are dropped."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/description",
                reason=(
                    "VyOS VRRP is not modelled (see the group anchor); the "
                    "group description is dropped."
                ),
            ),
            UnsupportedPath(
                path="/vlans/vlan/ipv4/address/secondary-ip",
                reason=(
                    "VLAN-SVI mount: VyOS models 802.1Q only as `vif` sub-"
                    "interfaces and render never emits VLAN-record L3, so a "
                    "secondary IP on a VLAN SVI is dropped with the whole VLAN "
                    "L3 surface. Declared unsupported "
                    "(blind-audit f92e97a T0-2)."
                ),
            ),
            UnsupportedPath(
                path="/vlans/vlan/ipv4/address/virtual-gateway-address",
                reason=(
                    "VLAN-SVI mount: VyOS has no anycast-gateway / VARP grammar "
                    "(cf. the unsupported interface-mount twin) and renders no "
                    "VLAN-record L3, so an anycast virtual-gateway IP on a VLAN "
                    "SVI is dropped. Declared unsupported "
                    "(blind-audit f92e97a T0-2)."
                ),
            ),
            UnsupportedPath(
                path="/vlans/vlan/ipv4/address/virtual-gateway-mac",
                reason=(
                    "VLAN-SVI mount: VyOS has no anycast/VARP virtual-MAC "
                    "grammar and renders no VLAN-record L3, so a per-address "
                    "virtual-gateway MAC on a VLAN SVI is dropped. Declared "
                    "unsupported (blind-audit f92e97a T0-2)."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/ipv4/address/virtual-gateway-address",
                reason=(
                    "VyOS has no anycast-gateway / VARP grammar; render "
                    "emits only the `address <ip>/<plen>` line, so a "
                    "canonical anycast virtual-gateway address drops "
                    "entirely while the interface + primary address survive "
                    "(silent-loss guard, Bucket-C stage 3)."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/ipv6/address/virtual-gateway-address",
                reason=(
                    "Mirror of the IPv4 case — no VyOS IPv6 anycast-gateway "
                    "grammar; the canonical anycast virtual-gateway address "
                    "drops on render (silent-loss guard, Bucket-C stage 3)."
                ),
            ),
            UnsupportedPath(
                path="/anycast-gateway-mac",
                reason=(
                    "Companion to the anycast virtual-gateway entries above: "
                    "VyOS has no VARP / distributed-anycast-gateway grammar, "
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
                reason="VyOS has no switchport access/trunk mode (L2 via bridge/vif); the mode is dropped.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/access-vlan",
                reason="VyOS models VLANs as vif <vid> sub-interfaces, not a per-port access-VLAN; dropped.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/trunk-allowed-vlans",
                reason="VyOS has no switchport trunk allowed-list (tagged VLANs are vif sub-ifaces); dropped.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/trunk-native-vlan",
                reason="VyOS has no switchport native VLAN; dropped on render.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/voice-vlan",
                reason="VyOS has no voice-VLAN; dropped on render.",
            ),
            # ── Tier-1/2 surfaces this codec drops on render — declared so the
            #    live validation report flags the loss instead of reporting
            #    `severity: ok` (2026-06 adversarial review #9). ──
            UnsupportedPath(
                path="/system/syslog-server",
                reason="Render emits no syslog config; intent.syslog_servers are dropped on migration.",
            ),
            UnsupportedPath(
                path="/dhcp-servers/pool",
                reason="Render emits no DHCP server pool; intent.dhcp_servers are dropped on migration.",
            ),
            UnsupportedPath(
                path="/radius-servers/server/host",
                reason="Render emits no RADIUS config; RADIUS host is dropped on migration.",
            ),
            UnsupportedPath(
                path="/radius-servers/server/key",
                reason="Render emits no RADIUS config; the RADIUS shared secret is dropped on migration.",
            ),
            # VLAN database — VyOS has no top-level VLAN table.
            UnsupportedPath(
                path="/vlans/vlan/id",
                reason=(
                    "VyOS has no top-level VLAN database; 802.1Q VLANs are "
                    "modelled as `vif <vid>` sub-interfaces (rendered as "
                    "`ethN.<vid>` CanonicalInterfaces), which ARE supported."
                ),
            ),
            # ── Phase 5: VXLAN — the L2 VNI binding IS supported; the EVPN
            # control-plane (per-VNI RD/RT) + symmetric-IRB L3VNI are
            # Tier-3 / out of scope for the per-netdev model.
            UnsupportedPath(
                path="/vxlan-vnis/l2vni-route-target",
                reason=(
                    "VyOS attaches EVPN per-VNI RD/route-target under "
                    "`protocols bgp ... address-family l2vpn-evpn` (Tier-3, "
                    "dropped) — the L2 VLAN<->VNI binding is supported but the "
                    "control-plane RD/RT is not auto-translated."
                ),
            ),
            UnsupportedPath(
                path="/routing-instances/instance/l3-vni",
                reason=(
                    "VyOS symmetric-IRB L3VNI (a VNI bound to a VRF for "
                    "inter-subnet routing) is out of scope for the Phase-5 "
                    "per-netdev L2-VNI model."
                ),
            ),
            # Tier-3 — never auto-translatable.
            UnsupportedPath(
                path="/routing-protocols/bgp",
                reason=(
                    "VyOS `protocols bgp` is Tier-3 — captured for the "
                    "dropped_tier3_sections banner but never auto-rendered "
                    "cross-vendor."
                ),
            ),
            UnsupportedPath(path="/routing-protocols/ospf", reason="Tier-3."),
            UnsupportedPath(
                path="/nat",
                reason=(
                    "VyOS `nat source`/`nat destination` is Tier-3 — NAT "
                    "semantics are too platform-specific to auto-translate."
                ),
            ),
            UnsupportedPath(
                path="/firewall",
                reason=(
                    "VyOS `firewall` rule-sets are Tier-3 — auto-translating "
                    "firewall policy across vendors risks subtly-permissive "
                    "rules.  Operator authors firewall policy manually."
                ),
            ),
            UnsupportedPath(
                path="/access-list/extended",
                reason="VyOS `policy` route-maps / prefix-lists are Tier-3.",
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
        # The parser converts a set form to curly braces once, and puts
        # the Tier-3 detector's rows, read from that text, before its
        # own: it is given the text as it was written, so that a row
        # that counts lines can name a line of it.
        return parse_intent(raw)

    def render(self, tree: Any) -> str:
        return render_intent(tree)

    def comments_placed(self, rendered: str) -> str:
        """Each comment before a node, and none after the trailer."""
        return comments_before_a_node(rendered)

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
        """Detect VyOS configuration text — curly-brace ``config.boot`` OR
        set-form (``show configuration commands``).

        **Curly-brace.**  Primary marker: the ``// vyos-config-version``
        trailer (present in every saved ``config.boot``; unambiguously
        VyOS).  Structural fallback (no trailer — e.g. a ``show
        configuration`` paste): a curly-brace tree with VyOS-specific
        markers (``interfaces {`` + ``ethernet ethN {`` + ``disable`` /
        ``loopback lo``).  ``;``-terminated leaves veto (that is a Junos
        curly capture; VyOS uses bare newlines).

        **Set-form** (``set `` lines).  Claimed only when a Junos-disjoint
        VyOS marker is present (an interface of VyOS's own name, as
        ``ethernet eth0``, ``bonding bond0`` or ``loopback lo``; a
        top-level ``set service``, ``set protocols static route``, or
        ``set vrf name``).  Junos-defining
        markers (``set version``, ``ge-/xe-/…`` interface names,
        ``routing-options`` / ``routing-instances`` / ``set snmp`` / ``set
        vlans``) veto the match so the ``juniper_junos`` codec keeps its
        set-form.  (``set protocols bgp|ospf|…`` is deliberately NOT a veto
        — VyOS hosts routing protocols under ``protocols`` too.)
        """
        if detect_input_shape(raw_prefix) is not None:
            return None

        if "vyos-config-version" in raw_prefix.lower():
            return (99, "VyOS config-version trailer present")

        # Set-form candidate — any `set ` line routes here.
        if re.search(r"^[^\S\n]*set[^\S\n]+\S", raw_prefix, re.MULTILINE):
            return cls._probe_setform(raw_prefix)

        # ── Curly-brace structural fallback (no `set ` lines) ──
        # Veto: Junos curly-form — `;`-terminated leaves.  VyOS NEVER
        # terminates a leaf with `;` (its grammar uses bare newlines), so
        # even a single `;`-ended line means this is a Junos
        # `show configuration` capture, not VyOS.
        if re.search(r";[^\S\n]*$", raw_prefix, re.MULTILINE):
            return None

        markers = 0
        if re.search(r"^[^\S\n]*interfaces[^\S\n]*\{", raw_prefix, re.MULTILINE):
            markers += 1
        if re.search(
            r"^[^\S\n]+ethernet[^\S\n]+eth\d+[^\S\n]*\{", raw_prefix,
            re.MULTILINE | re.IGNORECASE,
        ):
            markers += 1
        if re.search(
            r"^[^\S\n]+(?:loopback[^\S\n]+lo|dummy[^\S\n]+dum\d+|bonding[^\S\n]+bond\d+)[^\S\n]*\{",
            raw_prefix, re.MULTILINE | re.IGNORECASE,
        ):
            markers += 1
        if re.search(r"^[^\S\n]+disable[^\S\n]*$", raw_prefix, re.MULTILINE):
            markers += 1
        if re.search(
            r"^[^\S\n]+host-name[^\S\n]+\S", raw_prefix, re.MULTILINE | re.IGNORECASE,
        ):
            markers += 1

        if markers >= 2:
            return (90, f"VyOS curly-brace structural markers ({markers})")
        # A lone ``interfaces {`` is not VyOS-specific enough to claim
        # (Junos curly shares it); require >= 2 markers or the trailer.
        return None

    #: Junos-defining set-form markers — their presence means the capture
    #: belongs to the ``juniper_junos`` codec, not VyOS.  The Junos media-
    #: interface alternatives require a trailing ``-`` / digit so they do
    #: not false-match VyOS ``loopback`` / ``ethernet`` names.  Note: ``set
    #: protocols bgp|ospf|isis|…`` is deliberately NOT a veto — VyOS hosts
    #: routing protocols under ``protocols`` too, so it is shared syntax.
    _JUNOS_SETFORM_VETO: ClassVar[tuple[str, ...]] = (
        r"^set version \d",
        r"^set interfaces (?:ge-|xe-|et-|fe-|em\d|me\d|fxp\d|ae\d|lo\d|irb)",
        r"^set routing-options\b",
        r"^set routing-instances\b",
        r"^set (?:snmp|vlans|policy-options|security|chassis|"
        r"forwarding-options|class-of-service)\b",
    )

    @classmethod
    def _probe_setform(cls, raw_prefix: str) -> tuple[int, str] | None:
        """Score a ``set ``-bearing prefix as VyOS set-form, or return
        None (vetoing to ``juniper_junos``) when Junos markers are seen."""
        for pat in cls._JUNOS_SETFORM_VETO:
            if re.search(pat, raw_prefix, re.MULTILINE):
                return None

        markers = strong = 0
        # A VyOS interface is named by its type and a number (vyos-1x
        # ``interface-definitions``: ``bond[0-9]+``, ``tun[0-9]+``,
        # ``wg[0-9]+``), an ethernet port also ``lan[0-9]+`` or
        # ``eno``/``ens``/``enp``/``enx`` and more, and the loopback is
        # ``lo``.  The number is part of the name: a word boundary
        # straight after ``eth`` stands before no ``eth0``, and with one
        # there this marker held for ``lo`` alone, so a paste of VyOS
        # interfaces went to Junos.
        if re.search(
            r"^set interfaces (?:ethernet (?:(?:eth|lan)\d+\b|en[ospx]\S)|"
            r"(?:bonding bond|dummy dum|vxlan vxlan|bridge br|wireguard wg|"
            r"tunnel tun|pppoe pppoe|geneve gnv)\d+\b|loopback lo\b)",
            raw_prefix, re.MULTILINE,
        ):
            markers += 1
            strong += 1
        if re.search(r"^set service \S", raw_prefix, re.MULTILINE):
            markers += 1
            strong += 1
        if re.search(
            r"^set protocols static route6?\b", raw_prefix, re.MULTILINE
        ):
            markers += 1
            strong += 1
        if re.search(r"^set vrf name \S", raw_prefix, re.MULTILINE):
            markers += 1
            strong += 1
        if re.search(
            r"^set system (?:host-name|name-server|time-zone|login|"
            r"domain-name|domain-search)\b",
            raw_prefix, re.MULTILINE,
        ):
            markers += 1

        # Require >= 1 Junos-disjoint marker so an ambiguous
        # `set system …`-only snippet is not mis-claimed (it stays
        # undetected; the operator selects the codec manually).
        if strong >= 1:
            score = 89 if markers >= 2 else 80
            return (score, f"VyOS set-form grammar markers ({markers})")
        return None
