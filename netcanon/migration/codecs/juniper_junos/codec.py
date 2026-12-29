"""
``JunosCodec`` — 7th shipped vendor.

See package ``__init__`` for scope + grammar notes.

Module layout (post-split per the codecs/README.md split-codec
convention):

* ``codec.py`` (this file) — the ``JunosCodec`` class with
  metadata (capabilities / classvars / probe / iter_xpaths /
  port-name delegates).  ``parse()`` and ``render()`` are two-
  line delegators to the corresponding functions in the sibling
  modules.
* ``parse.py`` — set-form + block-form parser.  Owns the two-pass
  groups-then-top-level dispatch (GAP 8 apply-groups
  inheritance), the block-form-to-set-form conversion (GAP 9a),
  the per-stanza ``_apply_*`` dispatchers, and the VXLAN switch-
  options back-patch post-pass (GAP-EVPN-2).
* ``render.py`` — canonical tree → Junos ``set``-form text.
  Owns the interface-range structural-collapse auto-synthesis,
  sub-interface unit splitting (GAP 4), VLAN-to-VNI mapping,
  routing-instances emission, and apply-groups round-trip
  re-emission (GAP 9b).
* ``port_names.py`` — cross-vendor port-name identity bridge
  (shared with the rename-modal orchestrator).

Parse strategy (set-form + block-form):

Junos ``set``-form is a flat sequence of ``set <space-separated
hierarchy path>`` commands.  The codec tokenises each line against a
small regex table keyed on the leading path segments (e.g.
``set interfaces``, ``set system host-name``).  Each matcher extracts
the payload and applies it to the CanonicalIntent.  Unrecognised
paths are silently ignored (Tier-3 parse-tolerance).

Block-form (curly-brace hierarchical) input is auto-detected and
converted to set-form before the normal set-form parser runs, so the
dispatch surface is identical for both grammars.

Render strategy (flat set-form, with apply-groups round-trip):

The codec emits flat Junos ``set``-form commands in a deterministic
order (system / login / interfaces / vlans / routing-options / snmp)
that round-trips through the parser.  Strings containing spaces
or shell-special characters are double-quoted per Junos convention.
Hashes stored under the ``junos:<hash>`` vendor tag get their prefix
stripped on render so parse(render(tree)) is a true round-trip.

Apply-groups inheritance (``set groups <name> ... / set apply-groups
<name>``) round-trips: parse buckets group content separately and
replays it via two-pass dispatch; render re-emits the captured group
bodies + the ``set apply-groups`` statements.
"""

from __future__ import annotations

import re
from collections.abc import Collection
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
from ..._snmp_clients import is_network
from ...canonical.intent import CanonicalIntent
from .._dhcp_pools import MORE_RANGES
from .._input_shape import detect_input_shape
from ..base import CodecBase
from ..registry import register
from . import port_names as _port_names
from .parse import _looks_like_blockform, drop_session_lines, read_intent
from .render import (
    dhcp_pool_notices,
    dhcp_pool_warnings,
    render_intent,
    statements_of_the_groups,
    vrrp_placement_warnings,
)
from .render import refuses_snmpv3_user as _refuses_snmpv3_user
from .render import takes_password as _takes_password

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
        "Junos runs one VRRP version for every group of the device: the "
        "codec writes `protocols vrrp version-3` where most of the groups "
        "state version 3, and otherwise no version, so a group whose source "
        "states version 2 runs Junos's default, which is not established.  "
        "A group of the other version is written under a review line, and "
        "a router of version 2 and one of version 3 of one group do not "
        "peer.",
        ("/interfaces/interface/vrrp-groups/group/vrrp-version",),
    ),
    (
        "Junos states a tunnel's type by the name of its interface (`gr-` "
        "GRE, `ip-` IP-in-IP, `st0` IPsec) and writes no type otherwise: a "
        "tunnel whose name does not have that form is written without its "
        "type.",
        ("/interfaces/interface/tunnel-type",),
    ),
    (
        "Junos has two types for what another platform calls a VRF: `vrf`, "
        "for which Juniper requires a route-distinguisher and import and "
        "export policies, and `virtual-router`, which needs none of them.  A "
        "VRF of another platform with no route distinguisher, no route "
        "target and no VNI of its own is written `virtual-router`; any other "
        "keeps its type, under a `# review:` line where it lacks a "
        "distinguisher or a target.",
        ("/routing-instances/instance/instance-type",),
    ),
    (
        "A Junos `vrf-target` states one route target for both directions, "
        "or one for `import` and one for `export`.  Of a VRF with more, one "
        "is written -- a target the VRF both imports and exports, else its "
        "first -- and a `# review:` line names the others, to be stated in "
        "`vrf-import` and `vrf-export` policies.",
        (
            "/routing-instances/instance/rt-imports",
            "/routing-instances/instance/rt-exports",
        ),
    ),
    (
        "Junos states a gateway's MAC on its IRB unit and has none for the "
        "switch: the MAC a source sets once (`fabric forwarding "
        "anycast-gateway-mac` on NX-OS, `ip virtual-router mac-address` on "
        "Arista) is written on each unit that has a gateway -- as its `mac` "
        "where the gateway is the unit's own address, else as its "
        "`virtual-gateway-v4-mac` or `-v6-mac` -- and nowhere where no "
        "address of the config has a gateway.",
        ("/anycast-gateway-mac",),
    ),
    (
        "Junos writes IETF VRRP only: a group of another protocol (HSRP, "
        "CARP) is not written, a `# review:` line in its unit says so, "
        "and the redundancy has to be made again on the target.  A group's "
        "IPv4 virtual IPs are written under an IPv4 address of its "
        "interface and its IPv6 ones under an IPv6 address, so a family the "
        "interface has no address of is not written, under a review line "
        "as well.",
        ("/interfaces/interface/vrrp-groups/group",),
    ),
    (
        "The codec writes no virtual MAC for a VRRP group: a MAC the source "
        "set is dropped, and the group uses its platform's own.",
        ("/interfaces/interface/vrrp-groups/group/virtual-mac",),
    ),
    (
        "Juniper's syntax of a VRRP group has no description: the group is "
        "written without the source's.",
        ("/interfaces/interface/vrrp-groups/group/description",),
    ),
    (
        "An IPv6 virtual IP is written in a `vrrp-inet6-group` under an "
        "IPv6 address of the interface, as Juniper documents IPv6 VRRP, a "
        "link-local one as its `virtual-link-local-address`.  Where the "
        "interface has no IPv6 address the group's IPv6 virtual IPs are "
        "not written, and a review line says so; so does one for a second "
        "link-local virtual IP, an interval past 40 seconds, and an "
        "authentication, which Juniper documents for IPv4 groups only.",
        ("/interfaces/interface/vrrp-groups/group/virtual-ipv6s",),
    ),
)


@register
class JunosCodec(CodecBase):
    """Bidirectional codec for Juniper Junos ``set``-form configuration."""

    name: ClassVar[str] = "juniper_junos"
    #: See ``CodecBase.local_user_target_label``.
    local_user_target_label: ClassVar[str | None] = "Junos"
    version_hint: ClassVar[str | None] = "Junos 18.x+"
    input_format: ClassVar[str] = "cli-junos-set"
    direction: ClassVar[str] = "bidirectional"
    certainty: ClassVar[str] = "certified"
    canonical_model: ClassVar[str] = "openconfig-lite"
    description: ClassVar[str] = (
        "Paste Junos configuration text — either `set`-form (output of "
        "`show configuration | display set` on any Junos EX/QFX/MX/SRX "
        "device) or block-form (hierarchical curly-brace) directly.  "
        "Block-form is auto-detected and converted to set-form ahead "
        "of the normal parser, so operators with block-form exports "
        "from `show configuration` need no preprocessing."
    )
    sample_input: ClassVar[str] = (
        "set version 23.2R1.14\n"
        "set system host-name sw-edge-01\n"
        "set system root-authentication encrypted-password "
        '"$6$abcd$fake"\n'
        "set system login user netadmin class super-user\n"
        "set system login user netadmin authentication "
        'encrypted-password "$6$efgh$fake"\n'
        "set interfaces em0 unit 0 family inet address "
        "192.0.2.1/24\n"
        "set interfaces ge-0/0/0 description \"uplink to core\"\n"
        "set interfaces ge-0/0/0 unit 0 family inet address "
        "10.0.0.1/31\n"
        "set interfaces lo0 unit 0 family inet address "
        "172.16.0.1/32\n"
        "set vlans USERS vlan-id 10\n"
        "set vlans VOICE vlan-id 20\n"
        "set routing-options static route 0.0.0.0/0 next-hop "
        "10.0.0.2\n"
        "set snmp community public authorization read-only\n"
        'set snmp location "Rack 4 DC1"\n'
    )
    output_extension: ClassVar[str] = "conf"

    # The render writes no RADIUS server (``/radius-servers`` is
    # unsupported in the matrix below), so the RADIUS pane shows the
    # amber banner when this codec is the target.  Held to the render
    # by tests/unit/migration/test_server_rename.py.
    unsupported_rename_categories: ClassVar[frozenset[str]] = frozenset({"radius"})

    #: Junos names every interface itself, in lower case: ``GE-0/0/2`` is
    #: never a second interface, it is ``ge-0/0/2`` misspelt.
    #: See ``CodecBase.port_names_case_sensitive``.
    port_names_case_sensitive: ClassVar[bool] = False

    #: See ``CodecBase.vlans_have_only_a_name``.
    vlans_have_only_a_name: ClassVar[bool] = True

    #: Juniper's ``unit`` statement at ``[edit interfaces
    #: interface-name]``: "Range: 0 through 16,384".  A page of the 13.2
    #: guide gives "0 through 16,385 for all other static interface
    #: types" (and 65,535 for demux and PPPoE only); the lower figure
    #: is the one both pages admit.  See ``CodecBase.largest_unit``.
    largest_unit: ClassVar[int | None] = 16384

    _CAPS: ClassVar[CapabilityMatrix] = CapabilityMatrix(
        adapter="juniper_junos",
        vendor_id="juniper_junos",
        version_range="18.x+",
        # `firewall` is third, not first: Junos ships on EX / QFX switches and
        # MX routers as well as SRX firewalls, so it is switch-primary under
        # the scope test in AGENTS.md (clause (b) fails — Junos IS a switching
        # NOS in its own right).  It is declared at all because the codec does
        # cover SRX: `jnprautomate_mnha_vsrx_a_junos.set` parses to 15
        # interfaces with 36 `set security *` stanzas surfaced as Tier 3.
        # Was missing here while `vendors/juniper_junos.yaml` (which names the
        # SRX series in its header) had it — drift closed by the agreement
        # guard in tests/unit/migration/test_scope_boundary.py.
        device_classes=[DeviceClass.switch, DeviceClass.router, DeviceClass.firewall],
        supported=[
            "/interfaces/interface/config/ip-mtu",  # an IP MTU of its own: `family inet mtu`
            "/interfaces/interface/config/ip-mtu-beside-mtu",  # `family inet mtu` beside the interface MTU
            "/interfaces/interface/config/ipv6-mtu",  # an IPv6 MTU of its own: `family inet6 mtu`
            "/interfaces/interface/config/ipv6-mtu-beside-mtu",  # `family inet6 mtu` beside the interface MTU
            "/system/hostname",
            # ``set system time-zone``: a tz name, or GMT and an offset
            # (netcanon/migration/_time_zones.py).
            "/system/timezone",
            # `set system syslog host <ip>` — parse+render; was implicit-
            # supported, declared explicit alongside promotions #1/#11.
            "/system/syslog-server",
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
            "/interfaces/interface/dhcp-client-v6",          # IPv6 dhcpv6-client, by its client-type
            # `unit N tunnel source|destination <address>` under a gr- or
            # ip- device: read and written.  A host-name destination,
            # or a tunnel under another name, is a review line.
            "/interfaces/interface/tunnel-source-address",
            "/interfaces/interface/tunnel-destination",
            # /interfaces/interface/tunnel-type: written only in some cases, see _DROPPED.
            "/interfaces/interface/config/vrf",   # GAP 6
            # GAP 7: routed sub-interface 802.1Q tag (`unit N vlan-id`).
            # Junos is the first (source) codec wired for this dedicated
            # surface; other codecs declare it unsupported (ship-before-wire)
            # until their `encapsulation dot1Q`-equivalent is wired.
            "/interfaces/interface/dot1q-vlan",
            # `unit N vlan-tags outer X inner Y`, under the parent's
            # `stacked-vlan-tagging` / `flexible-vlan-tagging`.
            "/interfaces/interface/dot1q-inner-vlan",
            # The unit a routed device's `native-vlan-id` names, under
            # `flexible-vlan-tagging`.
            "/interfaces/interface/dot1q-native",
            "/vlans/vlan/id",
            "/vlans/vlan/name",
            # `set vlans <NAME> description`, read and written.  Where
            # the name is only an interface's, the description is
            # written as the name instead (_vlan_labels).
            "/vlans/vlan/description",
            "/routing/static-route",
            # v0.2.0 — per-VRF binding (set routing-instances <NAME> routing-options static)
            "/routing/static-route/vrf",
            "/snmp/community",
            "/snmp/community/read-write",
            "/snmp/community/more-than-one",
            "/snmp/location",
            "/snmp/contact",
            "/snmp/trap-host",
            "/snmp/trap-host/community",
            "/snmp/trap-host/trap-only-community",
            # A host sent SNMPv3 notifications: a target address, its
            # parameters, a notify entry and its group's notify view
            # (`snmp_notify`).
            "/snmp/trap-host/v3-user",
            "/snmp/v3-user",
            "/local-users/user/name",
            "/local-users/user/hashed-password",
            "/vxlan-vnis/vni",                   # GAP 6
            "/vxlan-vnis/source-interface",      # GAP-EVPN-2
            # The VTEP's address is written as the interface that holds
            # it, and read back from that interface's first address; a
            # VTEP the source names no interface for is a comment line
            # that says why and holds the job.
            "/vxlan-vnis/source-address",
            "/vxlan-vnis/udp-port",              # GAP-EVPN-2
            "/routing-instances/instance",       # GAP 6
            # /routing-instances/instance/instance-type: written otherwise in
            # some cases, see _DROPPED.
            "/dhcp-servers/pool",                # Cluster E.1-B
            # Every run of a pool is a range of its own (``r1`` the
            # largest, then ``r2`` and on), read back by its name.
            MORE_RANGES,
            # LACP mode round-trips: active/passive emit a `lacp` line, and a
            # static (non-LACP) bundle emits none + re-parses as static
            # (promotion #5 — a bundle with no lacp line is static, not active).
            "/lags/lag/mode",
            # -- v0.2.0 Wave B: classic FHRP redundancy groups --
            # /interfaces/interface/vrrp-groups/group: written only in some cases, see _DROPPED.
            # -- v0.2.0 Wave C: anycast-gateway companions --
            "/interfaces/interface/ipv4/address/virtual-gateway-address",
            "/interfaces/interface/ipv4/address/virtual-gateway-mac",
            "/interfaces/interface/ipv6/address/virtual-gateway-address",
            "/interfaces/interface/ipv6/address/virtual-gateway-mac",
        ],
        lossy=[
            LossyPath(
                path="/lags/lag/balancing",
                reason=BALANCING_NOT_WRITTEN,
                severity="warn",
            ),
            level_between_not_kept(
                "with `class read-only` (with `class operator` for a user "
                "of the RouterOS group `write`)"
            ),
            LossyPath(
                path="/local-users/user/role",
                reason=(
                    "A local user's role is a name of the platform that defines"
                    " it.  A login class is written as it stands only from a "
                    "config of Junos.  From another platform the account is "
                    "given `super-user` at privilege 15 and `read-only` below "
                    "it (`operator` for a user of the RouterOS group `write`), "
                    "chosen from the privilege level; the source's role is not "
                    "carried."
                    "  An account in a login class the source config defines is"
                    " written under a `review:` line onto Junos, since what the"
                    " class grants is not translated, and the job is `partial`."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/mode",
                reason=(
                    "Junos renders only IETF VRRP; a cross-family source mode "
                    "(HSRP / CARP) is not written (see /interfaces/interface/"
                    "vrrp-groups/group) -- the redundancy has to be made "
                    "again on the target."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/auth-passphrase",
                reason=(
                    "`authentication-key` holds the value Junos itself stored "
                    "for one of its own keys, so a key produced by another "
                    "agent cannot be written there: the render refuses it "
                    "(review comment, and the user's VACM binding is dropped "
                    "with it) rather than emitting a key that authenticates "
                    "nobody.  A source PASSPHRASE is portable and is routed "
                    "through `authentication-password`, from which Junos "
                    "derives the key on commit.  A Junos config that stores a "
                    "passphrase in that leaf still classifies as unportable "
                    "(the kind is inferred per-codec, not per-line), so it "
                    "fails closed cross-vendor."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/priv-passphrase",
                reason=(
                    "Same as the auth key: a foreign privacy key is refused "
                    "with the user, and a portable passphrase is routed "
                    "through `privacy-password` instead of `privacy-key`."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/priv-protocol",
                reason=(
                    "Junos's privacy statements are `privacy-des`, "
                    "`privacy-3des`, `privacy-aes128` and, from 24.2R1 on "
                    "the platforms Juniper lists, `privacy-aes256`; it has "
                    "no AES-192.  A user of AES-192 is a `#` comment line "
                    "with `review:` in place of the user, never written "
                    "with another cipher, and the job is `partial`.  Up to "
                    "0.8.2 such a user was written `privacy-aes192`, which "
                    "Junos does not have."
                    "  A user from another platform whose hash (MD5, SHA-1, SHA-224) gives"
                    " less key than AES-256 takes is written under a `#` comment "
                    "line that asks for a check on the device, and the job is not"
                    " held: no Juniper page found says which method Junos extends"
                    " such a key with, and Cisco's and the AES draft's do not "
                    "decrypt each other's users."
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
                    "Render emits destination, next hop and preference only; "
                    "the static-route name / description is dropped (run3)."
                ),
                severity="warn",
            ),
            # -- VXLAN BUM-replication underlay (silent-loss guard) --
            # Render emits ``set vlans <V> vxlan vni <N>`` + switch-options
            # vtep-source-interface / vxlan-port, but not the flood/multicast
            # underlay, so those sub-details drop while the VNI binding
            # (declared supported above) survives — declared here so the
            # validation report warns instead of reporting ``severity: ok``.
            LossyPath(
                path="/vxlan-vnis/mcast-group",
                reason=(
                    "Render emits the VLAN<->VNI bindings "
                    "(``set vlans <V> vxlan vni <N>``) + switch-options "
                    "vtep-source-interface / vxlan-port, but not the "
                    "multicast underlay: the per-VNI multicast group drops "
                    "on render while the VLAN<->VNI binding survives.  A "
                    "cross-vendor source carrying a multicast underlay "
                    "surfaces a review banner so the operator can re-apply "
                    "EVPN multicast-mode on the target."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vxlan-vnis/flood-list",
                reason=(
                    "Companion to /vxlan-vnis/mcast-group: ingress-"
                    "replication / head-end flood VTEP lists are not "
                    "emitted, so a source carrying static flood VTEPs loses "
                    "them on render while the VLAN<->VNI binding survives."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/subinterfaces/subinterface",
                reason=(
                    "Unit 0 collapses into the parent (common case "
                    "— most Junos interfaces have exactly one unit).  "
                    "GAP 4 materialises units 1+ as distinct "
                    "CanonicalInterface entries named "
                    "``<parent>.<unit>``, and GAP 7 captures the "
                    "per-unit 802.1Q tag (``unit N vlan-id``) on "
                    "``/interfaces/interface/dot1q-vlan`` (round-trips), "
                    "and an inner one (``vlan-tags outer X inner Y``) on "
                    "``/interfaces/interface/dot1q-inner-vlan``.  A unit "
                    "whose tag statement matches more than one tag (a "
                    "range, a list, a TPID other than 0x8100) is left "
                    "out, with a row.  Per-unit subinterface attributes "
                    "beyond the address + 802.1Q tags remain unmodelled."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/groups",
                reason=(
                    "Apply-groups inheritance is wired for the full "
                    "dispatch surface via GAP 8's two-pass parse "
                    "(system / login / interfaces / protocols / "
                    "SNMP / routing-options / routing-instances / "
                    "vlans).  Unsupported surfaces under ``set "
                    "groups <g>`` (policy-options, firewall filters, "
                    "RADIUS server options beyond host) still "
                    "parse-and-ignore."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/evpn-type5-routes/route",
                reason=(
                    "EVPN Type-5 IP-prefix advertisements use a "
                    "VRF-property canonical model: "
                    "CanonicalRoutingInstance.l3_vni captures the "
                    "L3 VNI (populated from ``set routing-instances "
                    "<vrf> protocols evpn ip-prefix-routes vni "
                    "<N>``); Type-5 announcements are IMPLICIT for "
                    "any interface bound to the VRF via "
                    "CanonicalInterface.vrf.  The per-prefix "
                    "CanonicalEvpnType5Route list is a lossy-by-"
                    "default extension point: no codec populates it "
                    "today (would require ``set policy-options "
                    "policy-statement`` parsing to derive which "
                    "prefixes specific export policies select).  "
                    "Consumers needing explicit per-prefix semantics "
                    "should infer from VRF membership + l3_vni "
                    "rather than relying on this list."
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
                path="/interfaces/interface/tunnel-source-interface",
                reason=(
                    "Juniper's `tunnel (Interfaces)` statement page says "
                    "an interface name may stand for the source address, "
                    "and shows no such line, so the codec writes a source "
                    "address only: a tunnel whose source is an interface "
                    "(IOS-XE `tunnel source Loopback0`) is written without "
                    "it, under a review line."
                ),
            ),
            UnsupportedPath(
                path="/snmp/trap-host/inform",
                reason=(
                    "A host sent v1/v2c informs is a review line, not a "
                    "host: a trap group sends its targets traps, and Junos "
                    "sends an inform only through SNMPv3 (`type inform`), "
                    "which the tree holds no inform of."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/voice-vlan",
                reason=(
                    "This codec does not model Junos voice VLAN (VoIP / "
                    "ELS VLAN membership); dropped on render (blind-audit "
                    "65f9c01 #11)."
                ),
            ),
            UnsupportedPath(
                path="/routing/static-route/interface",
                reason=(
                    "Render emits ``next-hop <gateway>`` only; a gateway-less "
                    "/ interface-only (connected) static route is dropped "
                    "(run3).  A route that discards is a path of its own "
                    "(/routing/static-route/discard), written ``discard``."
                ),
            ),
            UnsupportedPath(
                path="/routing/static-route/discard/beside-a-next-hop",
                reason=(
                    "Juniper documents ``discard`` and ``next-hop`` as "
                    "forms of a route (static (Routing Options)) and does "
                    "not say whether one route takes both, so a route that "
                    "discards beside a next hop of the same destination -- "
                    "a floating discard under a gateway -- is left out "
                    "under a ``# review:`` line and the next hops are "
                    "written."
                ),
            ),
            # ── Tier-1/2 surfaces this codec drops on render — declared so the
            #    live validation report flags the loss instead of reporting
            #    `severity: ok` (2026-06 adversarial review #9). ──
            UnsupportedPath(
                path="/radius-servers/server/host",
                reason="Render emits no AAA radius-server config; RADIUS host is dropped on migration.",
            ),
            UnsupportedPath(
                path="/radius-servers/server/key",
                reason="Render emits no AAA radius-server config; the RADIUS shared secret is dropped on migration.",
            ),
            UnsupportedPath(
                path="/routing/bgp",
                reason=(
                    "BGP / IS-IS / OSPF / MPLS stanzas parse-and-"
                    "ignore in v1.  Junos routing-options are "
                    "syntactically rich (policy-options, policy-"
                    "statement, BFD) and warrant a dedicated "
                    "follow-up commit."
                ),
            ),
            UnsupportedPath(
                path="/firewall/filter",
                reason=(
                    "Junos firewall filters are Tier-3 — the grammar "
                    "(family / term / from / then) is distinct from "
                    "ACL models in other codecs and defers."
                ),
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
        from ..._tier3_detection import detect_tier3_sections_junos

        intent, as_read = read_intent(raw)
        # Surface Tier-3 `set` lines the parser drops (`set firewall`,
        # `set security policies`, `set policy-options`, `set
        # class-of-service`).  Notification-only.  Ahead of them, the
        # statements the parser left out because the source had them
        # deactivated: in the source, and not translated.
        #
        # The detector's patterns begin ``set ``, so it is handed the
        # set-form the parser read and not the text as it came: given
        # a hierarchical config it found nothing, and the list of what
        # was not translated was empty for a firewall's whole policy.
        # That text is also without the lines of a deactivated
        # statement, which has its row already.  The parser's rows
        # name every other level no reader takes; one of them is the
        # detector's row where an applied group gives such a section
        # and the top of the text does as well: one row each.
        intent.dropped_tier3_sections = list(dict.fromkeys([
            *intent.dropped_tier3_sections,
            *detect_tier3_sections_junos(as_read),
        ]))
        return intent

    def render(self, tree: Any) -> str:
        return render_intent(tree)

    def render_warnings(self, tree: Any) -> list[str]:
        """The warnings every target gives, one for each DHCP pool
        the output has a review line for: a pool that states one end
        of its range, or that can be given no address
        (:mod:`.dhcp_pools`); and one for each VRRP group written
        under an address whose subnet does not hold its virtual
        address (``render.vrrp_placement_warnings``)."""
        warnings = super().render_warnings(tree)
        if isinstance(tree, CanonicalIntent):
            warnings += dhcp_pool_warnings(tree)
            warnings += vrrp_placement_warnings(tree)
        return warnings

    def notices(self, tree: Any) -> list[str]:
        """A sentence for the lines of the apply-groups that are not
        written because their DHCP pool is written outside the group
        (:mod:`.pools_in_groups`) and that lose nothing by it."""
        if not isinstance(tree, CanonicalIntent):
            return []
        return [*super().notices(tree), *dhcp_pool_notices(tree)]

    def statements_of_the_groups(self, tree: Any) -> Collection[tuple[str, ...]]:
        """Those of the applied groups, whose bodies this renderer writes
        back between two Junos configs (:mod:`.pools_in_groups`)."""
        return statements_of_the_groups(tree) if isinstance(tree, CanonicalIntent) else ()

    def takes_password(self, hashed: str) -> bool:
        """The question the renderer asks of a password
        (:func:`.render.takes_password`)."""
        return _takes_password(hashed)

    def refuses_snmpv3_user(self, user: Any, source_vendor: str) -> bool:
        """The question the renderer asks of an SNMPv3 user
        (:func:`.render.refuses_snmpv3_user`)."""
        return _refuses_snmpv3_user(user, source_vendor)

    def writes_snmp_clients_of(self, clients: list[str]) -> bool:
        """See ``CodecBase.writes_snmp_clients_of``: any list of
        networks, each a ``clients`` entry of the community, closed by
        ``default restrict`` (Juniper, SNMP Communities: it denies every
        client not granted), which is also the form of a list of none.

        An entry may be an IPv6 network: the ``clients`` statement's
        reference names IPv4 and IPv6 client addresses, and Juniper's
        own example restricts an IPv6 one.  Another of its pages asks
        for an IPv4 address there; if a device refuses an IPv6 entry,
        the commit fails, and if it ignores one, ``default restrict``
        refuses that manager -- neither answers a host the source does
        not."""
        return all(is_network(c) for c in clients)

    # -----------------------------------------------------------------
    # Cross-vendor port-name translation
    # -----------------------------------------------------------------

    def classify_port_name(self, name: str):
        return _port_names.classify_port_name(name)

    def format_port_identity(self, identity) -> str | None:
        return _port_names.format_port_identity(identity)

    def place_loopbacks(self, loopbacks, taken):
        return _port_names.place_loopbacks(loopbacks, taken)

    # -----------------------------------------------------------------
    # Auto-detection probe (R5)
    # -----------------------------------------------------------------

    @classmethod
    def probe(cls, raw_prefix: str) -> tuple[int, str] | None:
        """Detect Junos config, in set-form or as the device prints it.

        Signals:
          * ``set version <X>`` banner on the first non-comment line.
          * ``set system host-name`` — universal Junos line shape.
          * ``set interfaces <media>-<fpc>/<pic>/<port>`` (or a type
            and its number: ``em0``, ``ae1``, ``lo0``; or ``irb``) —
            Junos-specific port naming.
          * The hierarchical form of ``show configuration``: its
            ``## Last commit:`` line with a second sign of Junos
            beside it (a ``set`` line; or a line that ends in ``{``
            and one that ends in ``;``, which is what the parser
            asks of the hierarchical form), or two of ``version X;``,
            ``system {`` and ``host-name X;``.  One of the two has
            to end in ``;`` — VyOS writes ``system {`` as well, and
            ends no statement with one.  The last two on one line
            (``system { host-name r1; }``, which no device prints and
            ``load merge terminal`` takes) are both.

        The lines of a terminal session are dropped first, as the
        parser drops them: a ``{master:0}`` line above the prompt is
        not the first brace of a JSON document.
        """
        raw_prefix = drop_session_lines(raw_prefix)
        # XML / JSON shape — shared helper tolerates leading shell-echo
        # / banner framing so real captures don't bypass the guard.
        # Asked after the form, as the parser asks: a group's wildcard
        # (``<ge-0/0/*> {``) in the first lines of a hierarchical
        # config is no XML element, and the parser reads that config.
        if detect_input_shape(raw_prefix) is not None and not _looks_like_blockform(raw_prefix):
            return None
        # RANCID / oxidized collection header — the Junos comment char is
        # ``#`` (with or without a following space).  A definitive vendor
        # declaration that claims block-form / marker-light captures the
        # set-form structural markers below don't match (RANCID collects
        # the hierarchical config; the parser converts block->set-form).
        if re.search(r"^#[^\S\n]*RANCID-CONTENT-TYPE:[^\S\n]*juniper\b",
                     raw_prefix, re.MULTILINE | re.IGNORECASE):
            return (97, "RANCID-CONTENT-TYPE: juniper header")
        if re.search(
            r"^set version \d",
            raw_prefix, re.MULTILINE,
        ):
            return (90, "Junos 'set version X' banner present")
        hits = 0
        if re.search(
            r"^set system host-name[^\S\n]+\S+",
            raw_prefix, re.MULTILINE,
        ):
            hits += 1
        # A Junos port is named by its media and a dash (``ge-0/0/0``),
        # or by its type and a number (``em0``, ``ae1``, ``lo0``).  The
        # bare prefix counted VyOS's ``ethernet eth0``, ``loopback lo``
        # and ``geneve gnv0`` as Junos ports.
        if re.search(
            r"^set interfaces (?:ge-|xe-|et-|fe-|em\d|me\d|fxp\d|ae\d|lo\d|irb\b)",
            raw_prefix, re.MULTILINE,
        ):
            hits += 1
        if re.search(
            r"^set (?:routing-options|protocols|policy-options|firewall)",
            raw_prefix, re.MULTILINE,
        ):
            hits += 1
        if re.search(
            r"^set vlans \S+ vlan-id \d+",
            raw_prefix, re.MULTILINE,
        ):
            hits += 1
        if hits >= 3:
            return (88, f"{hits} Junos set-form grammar markers")
        if hits == 2:
            return (68, "partial Junos set-form grammar match")
        # The hierarchical form.  It was read by ``parse`` and known
        # to no probe, so a pasted ``show configuration`` was offered
        # no codec at all.
        #
        # The last-commit line is a comment, and by itself says only
        # that somebody wrote it: a page of prose that quotes the
        # line, or another vendor's config stamped with it, is not a
        # Junos config.  It counts beside a second sign.
        if re.search(r"^## Last commit: ", raw_prefix, re.MULTILINE) and (
            re.search(r"^set ", raw_prefix, re.MULTILINE)
            or (
                re.search(r"\{[ \t\r]*$", raw_prefix, re.MULTILINE)
                and re.search(r";[ \t\r]*$", raw_prefix, re.MULTILINE)
            )
        ):
            return (92, "Junos '## Last commit' line of show configuration")
        # A line may end in a carriage return: ``$`` does not stand
        # before one.
        ended = 0
        if re.search(
            r'^version (?:"[^"\n]{1,80}"|[^\s;"]+);[ \t\r]*(?:#[^\n]*)?$', raw_prefix, re.MULTILINE,
        ):
            ended += 1
        if re.search(r"^[ \t]+host-name [^\s;]+;[ \t\r]*$", raw_prefix, re.MULTILINE):
            ended += 1
        opened = bool(re.search(r"^system \{[ \t\r]*$", raw_prefix, re.MULTILINE))
        # The two on one line, as an operator types them.
        if re.search(r"^system[ \t]*\{[ \t]*host-name[ \t]+[^\s;{}]+;", raw_prefix, re.MULTILINE):
            ended, opened = ended + 1, True
        if ended and ended + opened >= 2:
            return (86, "Junos hierarchical (block-form) statements")
        return None
