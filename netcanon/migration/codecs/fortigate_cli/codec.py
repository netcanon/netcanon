"""
``FortiGateCLICodec`` — 5th real codec, Session D.

See package ``__init__`` for scope and structural notes.

Module layout (post-split):

* ``codec.py`` (this file) — the ``FortiGateCLICodec`` class with
  metadata (capabilities / classvars / probe / port-name delegates).
  ``parse()`` and ``render()`` are two-line delegators to the
  corresponding functions in the sibling modules.
* ``parse.py`` — block-model tokeniser + per-stanza dispatchers that
  consume FortiOS text and mutate :class:`CanonicalIntent`.
* ``render.py`` — canonical tree to FortiOS CLI text.
* ``vlan_heuristics.py`` — ifType inference + VLAN-naming helpers
  shared between parse and render.
* ``port_names.py`` — cross-vendor port-name identity bridge
  (shared with the rename-modal orchestrator).

Test-import symbols (``_parse_blocks``, ``_prefix_to_mask``,
``_mask_to_prefix``) are re-exported here so
``tests/unit/migration/test_fortigate_cli.py`` doesn't need updating
for the split.  The canonical home is :mod:`.parse`; this module's
re-exports are purely for backwards compatibility.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any, ClassVar

from ....models.migration import (
    CapabilityMatrix,
    DeviceClass,
    LossyPath,
    UnsupportedPath,
)
from ..._bonds import BALANCING_NOT_WRITTEN
from ..._logins import ALLOWED_FROM, ALLOWED_FROM_SEVERAL, REMOTE_LOGIN_NOT_WRITTEN
from ..._snmp_clients import IPV6 as CLIENTS_IPV6
from ...canonical.intent import CanonicalIntent
from .._dhcp_pools import MORE_RANGES
from .._input_shape import detect_input_shape
from ..base import CodecBase
from ..registry import register
from . import port_names as _port_names
from .dhcp_pools import render_pools
from .parse import (
    _mask_to_prefix,
    _parse_blocks,
    _prefix_to_mask,
    parse_intent,
    without_quoted_values,
)
from .render import _esc, render_intent
from .render import refuses_snmpv3_user as _refuses_snmpv3_user

# Re-export the internal helpers that tests pin against the codec's
# structural contract (see module docstring).
__all__ = [
    "FortiGateCLICodec",
    "_mask_to_prefix",
    "_parse_blocks",
    "_prefix_to_mask",
]


#: Every walkable path this codec writes nothing for -- a record it has
#: no form for, or a field of a record declared unsupported -- by the
#: reason.  ``CapabilityMatrix.classify`` is an exact-string match and an
#: undeclared path is ``supported``, so a record declared unsupported
#: left each field under it reported as translated.  Spread into
#: ``_CAPS.unsupported``; ``tests/unit/migration/
#: test_a_supported_path_is_written.py`` holds the matrix to the render.
_NOT_RENDERED: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "FortiOS makes a tunnel interface from `config system gre-tunnel` "
        "or an IPsec phase1-interface, which this output writes none of "
        "(see `/interfaces/interface/tunnel-type`): the tunnel's source "
        "and destination are not written.",
        (
            "/interfaces/interface/tunnel-source-address",
            "/interfaces/interface/tunnel-source-interface",
            "/interfaces/interface/tunnel-destination",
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
        "No VRF is written (`/routing-instances/instance` is unsupported), "
        "so no field of one is and no interface is placed in one: its name, "
        "description, route distinguisher, route targets and L3 VNI go with "
        "it, and so does each interface's VRF.  No VRF is read either: an "
        "interface in a VRF other than 0 (`set vrf <id>`) is kept without "
        "its addresses, DHCP client and VRRP groups, and the DHCP pools on "
        "it and the routes out it are left out, each with a row.",
        (
            "/routing-instances/instance/name",
            "/routing-instances/instance/description",
            "/routing-instances/instance/route-distinguisher",
            "/routing-instances/instance/rt-imports",
            "/routing-instances/instance/rt-exports",
            "/routing-instances/instance/l3-vni",
            "/interfaces/interface/config/vrf",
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
        "No EVPN Type-5 route is written: the codec has no form for one.",
        ("/evpn-type5-routes/route",),
    ),
    (
        "A host sent v1/v2c informs is a review line, not a host: "
        "no FortiOS form for one is written by the codec.",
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
        "No HSRP is written, so neither is the version of an HSRP "
        "group (`standby version 2` on IOS-XE, `hsrp version 2` on "
        "NX-OS).",
        ("/interfaces/interface/vrrp-groups/group/hsrp-version",),
    ),
    (
        "FortiOS writes IETF VRRP only: a group of another protocol (HSRP, "
        "CARP) is not written, a `# review:` line in its `config vrrp` says "
        "so, and the redundancy has to be made again on the target.",
        ("/interfaces/interface/vrrp-groups/group",),
    ),
    (
        "An IPv6 virtual IP is written as `set vrip6` in the interface's "
        "`config vrrp`, beside `set version 3`.  Fortinet documents IPv6 "
        "VRRP in the interface's `config ipv6` / `config vrrp6`, so the "
        "line is not one the device takes; and the parser reads no group "
        "that has no `vrip`, so a group with IPv6 virtual IPs only does not "
        "come back.",
        ("/interfaces/interface/vrrp-groups/group/virtual-ipv6s",),
    ),
)


def _is_ipv4_network(text: str) -> bool:
    try:
        ipaddress.IPv4Network(text, strict=False)
    except ValueError:
        return False
    return True


@register
class FortiGateCLICodec(CodecBase):
    """Codec for FortiGate CLI (``config/edit/set/next/end``)."""

    name: ClassVar[str] = "fortigate_cli"
    #: See ``CodecBase.local_user_target_label``.
    local_user_target_label: ClassVar[str | None] = "FortiOS"
    #: See ``CodecBase.writes_vlan_parent``.
    writes_vlan_parent: ClassVar[bool] = True
    #: See ``CodecBase.writes_radius_servers``.
    writes_radius_servers: ClassVar[bool] = True

    gives_remote_login_lines = True
    login_hosts_held = None

    def writes_snmp_clients_of(self, clients: list[str]) -> bool:
        """See ``CodecBase.writes_snmp_clients_of``: a community record's
        ``config hosts`` entries of ``host-type`` ``any`` or ``query``,
        each an IPv4 address and mask.  A list that holds a network of
        another family is not written: its entry would be left out, and
        the community answered from fewer hosts than the source states.
        """
        return all(_is_ipv4_network(c) for c in clients)

    version_hint: ClassVar[str | None] = "7.x"
    input_format: ClassVar[str] = "cli-fortigate"
    direction: ClassVar[str] = "bidirectional"
    certainty: ClassVar[str] = "certified"
    canonical_model: ClassVar[str] = "openconfig-lite"
    description: ClassVar[str] = (
        "Paste FortiOS CLI export (`config/edit/set/next/end` grammar).  "
        "The codec parses system global, dns, ntp, interface, and "
        "router static blocks.  Firewall policies are Tier 3 and not "
        "yet auto-translated."
    )
    sample_input: ClassVar[str] = (
        '#config-version=FGT60E-7.4\n'
        'config system global\n'
        '    set hostname "fgt-edge"\n'
        'end\n'
        'config system interface\n'
        '    edit "port1"\n'
        '        set alias "WAN"\n'
        '        set ip 198.51.100.2 255.255.255.252\n'
        '        set status up\n'
        '    next\n'
        'end\n'
        'config router static\n'
        '    edit 1\n'
        '        set dst 0.0.0.0 0.0.0.0\n'
        '        set gateway 198.51.100.1\n'
        '    next\n'
        'end\n'
    )
    output_extension: ClassVar[str] = "conf"

    # The render writes no ``config log syslogd setting``
    # (``/system/syslog-server`` is unsupported in the matrix below),
    # so the syslog pane shows the amber banner when FortiOS is the
    # target.  Held to the render by
    # tests/unit/migration/test_server_rename.py.
    unsupported_rename_categories: ClassVar[frozenset[str]] = frozenset({"syslog"})

    # local_users is not declared — the
    # FortiGate CLI codec round-trips CanonicalLocalUser through
    # ``config system admin`` blocks (see :mod:`.parse._apply_system_admin`
    # and the matching :mod:`.render` path that emits ``edit "NAME" /
    # set password ENC ... / set accprofile "..."``).  Coverage locked
    # in by ``tests/unit/migration/test_local_users_wire_through.py``
    # (TestFortiGateLocalUsersParseRender).  A prior pre-Option-A
    # declaration had this list as ``{"local_users"}`` under the
    # incorrect assumption that user handling was Tier-3-only —
    # cleared as part of Option A.

    #: FortiOS interface names are an operator's free text, kept apart by
    #: case: ``DMZ`` and ``dmz`` are two interfaces.
    #: See ``CodecBase.port_names_case_sensitive``.
    port_names_case_sensitive: ClassVar[bool] = True

    #: A bond whose peer needs no aggregate is a redundant interface
    #: here.  See ``CodecBase.active_backup_written_as``.
    active_backup_written_as: ClassVar[str] = "itself"

    _CAPS: ClassVar[CapabilityMatrix] = CapabilityMatrix(
        adapter="fortigate_cli",
        vendor_id="fortigate",
        version_range="7.x",
        device_classes=[DeviceClass.firewall, DeviceClass.router],
        supported=[
            "/interfaces/interface/config/ip-mtu",  # written as the one `mtu` where the tree states no payload
            "/interfaces/interface/config/ipv6-mtu",  # the one `mtu` where no payload or IP MTU is stated
            "/system/hostname",
            # Every run a pool hands out is read, and each run beside a
            # pool's range is an ``ip-range`` entry of its own (.dhcp_pools).
            MORE_RANGES,
            "/system/dns-server",
            "/system/ntp-server",
            # ``config system global`` / ``set timezone``, a tz name
            # (netcanon/migration/_time_zones.py).
            "/system/timezone",
            "/interfaces/interface/name",
            "/interfaces/interface/config/enabled",
            "/interfaces/interface/ipv4/address/ip",
            "/interfaces/interface/ipv4/address/prefix-length",
            # Additional interface IPs via ``config secondaryip`` (promotion #3).
            # The VLAN-SVI twin + the IPv6 twin stay unsupported (below).
            "/interfaces/interface/ipv4/address/secondary-ip",
            "/interfaces/interface/ipv6/address/ip",         # GAP-EVPN-3
            "/interfaces/interface/ipv6/address/prefix-length",  # GAP-EVPN-3
            # Per-interface MTU — parse (`set mtu N` →
            # CanonicalInterface.mtu) + render (`set mtu-override enable`
            # + `set mtu N`) both wired; see
            # tests/unit/migration/test_mtu_wire_through.py
            # ::TestFortiGateMTUParseRender and the MTU worked example in
            # docs/adding-a-canonical-field.md.  The `mtu-override enable`
            # gate is a FortiOS render-side quirk, not a lossiness — full
            # round-trip parity, so `supported` (matches cisco_iosxe_cli /
            # arista_eos / juniper_junos, which carry mtu implicitly).
            "/interfaces/interface/config/mtu",
            "/interfaces/interface/dhcp-client-v6",          # set ip6-mode dhcp
            # A routed sub-interface is a VLAN interface on its port
            # (`edit "port1.100"` / `set vlanid 200` / `set interface
            # "port1"`), which the parser reads back as a
            # sub-interface of the port.
            "/interfaces/interface/dot1q-vlan",
            # Its inner tag (Q-in-Q) is a VLAN interface on the VLAN
            # interface of its port and outer tag (Fortinet, "QinQ
            # 802.1Q in 802.1Q"; `vlan-protocol` is 8021q unless
            # stated), which the parser reads back as a sub-interface of
            # the port of two tags.  Where the output has no VLAN
            # interface of the outer tag on the port, one is written for
            # it.  A comment in the unit says what Fortinet says of the
            # NPU offload on a hardware FortiGate; it holds no job.
            "/interfaces/interface/dot1q-inner-vlan",
            # A port's own address beside its VLAN interfaces: `set ip`
            # on the port, read back on the port.
            "/interfaces/interface/address-beside-sub-interfaces",
            "/routing/static-route",
            "/routing/static-route/gateway",     # audit e5b77d7 — next-hop round-trips
            "/routing/static-route/interface",   # run3 — `set device <iface>`
            # Tier 2 — SNMP
            "/snmp/community",
            "/snmp/community/more-than-one",
            "/snmp/location",
            "/snmp/contact",
            "/snmp/trap-host",
            "/snmp/trap-host/community",
            # A host sent SNMPv3 notifications: a ``notify-hosts``
            # address of its user's entry, sent at the user's level
            # (``snmp_notify``); otherwise a review line.
            "/snmp/trap-host/v3-user",
            "/snmp/v3-user",
            # Tier 2 — local admin users.  FortiGate admin accounts
            # map to CanonicalLocalUser: super_admin accprofile →
            # privilege 15; other profiles → privilege 1 with the
            # profile name preserved in ``role`` for a FortiGate
            # target (the role is declared lossy above, for any other
            # source).  Hashes carry the ``fortios:`` tag.
            "/local-users/user/name",
            "/local-users/user/hashed-password",
            # The networks an admin may log in from: ``trusthost<N>``
            # and ``ip6-trusthost<N>``.
            ALLOWED_FROM,
            ALLOWED_FROM_SEVERAL,
            # -- Wave B (v0.2.0) -- VRRP groups (FHRP) --
            # Nested ``config vrrp / edit N`` block inside ``config
            # system interface / edit X``.  Parses ``vrip``, ``vrip6``,
            # ``priority``, ``preempt``, ``adv-interval``,
            # ``authentication``, ``vrdst`` into :class:`CanonicalVRRPGroup`;
            # render emits the inverse.  Anycast-gateway companion
            # paths stay ``unsupported`` — FortiGate is a firewall /
            # edge platform with no native anycast surface (HA is
            # delivered via VRRP groups, not anycast-MAC fabrics).
            # /interfaces/interface/vrrp-groups/group: written only in some cases, see _DROPPED.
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
                    " it.  An admin profile is written as it stands only from a"
                    " config of a FortiGate.  From another platform an account "
                    "at privilege 15 is given `super_admin`, and one below it "
                    "is a review comment, since FortiOS documents no built-in "
                    "profile below super_admin (prof_admin can change the "
                    "configuration); the source's role is not carried."
                    "  An account in an admin profile the source config defines"
                    " (any but the factory `prof_admin` and `super_admin`) is "
                    "written under a `review:` line onto a FortiGate, since "
                    "what the profile grants is not translated, and the job is "
                    "`partial`."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/config/ip-mtu-beside-mtu",
                reason=(
                    "FortiOS has one MTU for the payload and the IP packet. An "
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
                    "FortiOS has one MTU for the payload and the IP "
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
                path="/interfaces/interface/ipv6/address/scope",
                reason=(
                    "Renders the IPv6 address but parse hardcodes scope=global "
                    "(never re-infers link-local from the fe80::/10 prefix), so the "
                    "link-local vs global discriminator is lost. Declared lossy so "
                    "validate_against surfaces the loss instead of reporting "
                    "severity:ok (audit e5b77d7, PR-2c)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/mode",
                reason=(
                    "FortiOS renders only IETF VRRP; a cross-family source "
                    "mode (HSRP / CARP) is not written (see /interfaces/"
                    "interface/vrrp-groups/group) -- the redundancy has "
                    "to be made again on the target."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/description",
                reason=(
                    "FortiOS `config vrrp` carries no per-group description; "
                    "the group renders but the operator description is dropped."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/id",
                reason=(
                    "FortiOS has no VLAN apart from a VLAN interface on a "
                    "parent (`set vlanid` / `set interface`).  A VLAN on a "
                    "switch interface (`set type switch`) is read back as a "
                    "VLAN; one another platform carries on a port or a LAG "
                    "is written as a VLAN interface on it, which the parser "
                    "reads back as a routed sub-interface of the port (its "
                    "tag the VLAN's id), with no VLAN record."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/name",
                reason=(
                    "A FortiOS VLAN is an interface (`set type vlan`), "
                    "and its name is that interface's, which other lines "
                    "refer to.  Another platform's VLAN name is written "
                    "as the interface's alias, which holds 25 characters, "
                    "where the interface states no description of its "
                    "own, and in a `# review:` line beside the alias "
                    "where it does; the parser reads the alias as the "
                    "VLAN's description."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/description",
                reason=(
                    "FortiOS has one label for a VLAN, the alias of its "
                    "interface (25 characters).  The parser reads it as "
                    "the description of the VLAN and of its interface; "
                    "the render writes the interface's own description "
                    "there, and otherwise the VLAN's label (its name "
                    "where the source chose one, else its description).  "
                    "A label the interface's own description displaces "
                    "is written in a `# review:` line, and a VLAN "
                    "description beside a name of its own is lost."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/community/read-write",
                reason=(
                    "FortiOS SNMP is read-only: a community that writes on "
                    "the source is written as a read community, with a "
                    "`# review:` line that says so."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/auth-passphrase",
                reason=(
                    "`set auth-pwd \"ENC <v>\"` claims the value is encrypted "
                    "under this FortiGate's key, true only of a value this "
                    "device produced, so a key belonging to another agent is "
                    "REFUSED on render (review comment, no `edit` block) "
                    "rather than emitted behind a claim that would make it "
                    "authenticate nobody.  A source PASSPHRASE is portable and "
                    "is emitted WITHOUT the `ENC` prefix, which is how an "
                    "operator types one and FortiOS encrypts it on save."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/priv-passphrase",
                reason=(
                    "Same as the auth key: a foreign privacy key is refused "
                    "with the user, and a portable passphrase is emitted "
                    "without the `ENC` prefix for FortiOS to encrypt."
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
                path="/snmp/v3-user/priv-protocol",
                reason=(
                    "FortiOS `priv-proto` is des, aes (AES-128) or aes256, "
                    "each written as FortiOS names it.  It has no AES-192 "
                    "and no 3DES: a user of one is a `#` comment line with "
                    "`review:` in place of the user, never written with "
                    "another cipher (3DES was once written `aes` and AES-192 "
                    "`aes192`, which FortiOS does not take), and the job is "
                    "`partial`.  FortiOS's `aes256cisco` is AES-256 that "
                    "extends a key its hash is too short for with Cisco's "
                    "method, and `aes256` with another; each is read and "
                    "written back as itself.  A user from another vendor "
                    "whose hash is too short for AES-256 is written with "
                    "the keyword of its source's method: `aes256cisco` from "
                    "IOS-XE, and from a source whose method no vendor page "
                    "names, `aes256` under a comment line that asks for a "
                    "check on the device."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/group-access",
                reason=(
                    "FortiOS writes an SNMPv3 user with no group, so what "
                    "the source's group grants it (to read every object, "
                    "or to read and write it) is not written; the user "
                    "has what FortiOS gives one."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/group",
                reason=(
                    "FortiOS `config system snmp user` carries no VACM group "
                    "(users are grouped implicitly by security-level); the "
                    "user renders but the canonical group is dropped."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/config/description",
                reason=(
                    "FortiOS limits alias to 25 characters; longer "
                    "descriptions from other vendors will be truncated."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/config/type",
                reason=(
                    "FortiOS has no IANA ifType; read from 'set type' "
                    "(physical, vlan, aggregate, redundant, loopback, "
                    "tunnel) or the vlanid sub-setting, and otherwise "
                    "inferred from the name's shape."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/tunnel-type",
                reason=(
                    "FortiOS expresses tunnels in separate top-level "
                    "sections (config system gre-tunnel, config vpn ipsec "
                    "phase1-interface) rather than as encap discriminator "
                    "on a tunnel interface — tunnel_type does not survive "
                    "render-into-FortiGate."
                ),
                severity="warn",
            ),
            # -- Wave B (v0.2.0) -- VRRP per-group lossy edges --
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/virtual-ips",
                reason=(
                    "FortiOS ``config vrrp / edit N`` accepts a single "
                    "``set vrip`` line per group.  Multi-IP canonical "
                    "groups (IOS-XE repeated ``vrrp N ip X`` for "
                    "secondaries; Junos ``virtual-address [ X Y Z ]``) "
                    "emit the first VIP and drop the tail with a "
                    "``# review:`` line — operator must split into "
                    "multiple groups manually if redundancy on all "
                    "addresses is required."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/virtual-mac",
                reason=(
                    "FortiOS uses ``set vrrp-virtual-mac enable/disable`` "
                    "as an interface-wide toggle (defaults to disable, "
                    "meaning FortiOS uses its own NPU MAC instead of "
                    "00:00:5E:00:01:VRID).  The canonical "
                    "``virtual_mac`` per-group override has no FortiOS "
                    "equivalent and is silently dropped — cross-vendor "
                    "renders into FortiGate cannot pin a custom VRID "
                    "MAC at the group level."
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
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/track-decrements",
                reason=(
                    "FortiOS VRRP tracks no interface (``set vrdst`` watches "
                    "a destination's route), so a tracked interface's "
                    "decrement is not written either."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/track-interfaces",
                reason=(
                    "FortiOS VRRP watches the route to a destination address "
                    "(``set vrdst``), not an interface, so a group that tracks "
                    "an interface is written without it, under a ``# review:`` "
                    "line.  (Up to 0.8.1 the first tracked interface was "
                    "written as ``set vrdst <interface>``.)"
                ),
            ),
            UnsupportedPath(
                path=CLIENTS_IPV6,
                reason=(
                    "A community the source answers from an IPv6 network: a "
                    "record's `config hosts` entries are IPv4 addresses and "
                    "masks, and `config hosts6` is not read or written, so the "
                    "community is left out rather than answered from fewer "
                    "hosts than the source states."
                ),
            ),
            UnsupportedPath(
                path="/snmp/trap-host/trap-only-community",
                reason=(
                    "A trap host whose community is none of the device's: a FortiOS "
                    "community record answers queries from its hosts, so a record "
                    "made for it would let the host query with a string the source "
                    "only sent; the host is a `review:` comment line, not written."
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
                path="/routing-instances/instance/instance-type",
                reason=(
                    "FortiGate models tenancy as VDOMs, not VRFs, and renders no "
                    "routing-instance (see /routing-instances/instance), so the "
                    "mac-vrf vs vrf instance-type discriminator is dropped "
                    "(audit e5b77d7, PR-2c)."
                ),
            ),
            UnsupportedPath(
                path="/vlans/vlan/ipv4/address/secondary-ip",
                reason=(
                    "VLAN-SVI mount: FortiOS models one IP per interface (cf. "
                    "the unsupported interface-mount twin), so a secondary IP "
                    "on a VLAN SVI is dropped — a whole-subnet reachability "
                    "loss. Declared unsupported (blind-audit f92e97a T0-2)."
                ),
            ),
            UnsupportedPath(
                path="/vlans/vlan/ipv4/address/virtual-gateway-address",
                reason=(
                    "VLAN-SVI mount: FortiGate is a firewall/edge platform with "
                    "no anycast-gateway fabric primitive (cf. the unsupported "
                    "interface-mount twin), so an anycast virtual-gateway IP on "
                    "a VLAN SVI cannot be modelled. Declared unsupported "
                    "(blind-audit f92e97a T0-2)."
                ),
            ),
            UnsupportedPath(
                path="/vlans/vlan/ipv4/address/virtual-gateway-mac",
                reason=(
                    "VLAN-SVI mount: FortiOS has no anycast/VARP virtual-MAC "
                    "surface (see the unsupported system-wide "
                    "/anycast-gateway-mac), so a per-address virtual-gateway "
                    "MAC on a VLAN SVI is dropped. Declared unsupported "
                    "(blind-audit f92e97a T0-2)."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/ipv6/address/secondary-ip",
                reason=(
                    "Render emits one IPv6 address per interface; "
                    "is_secondary addresses are dropped (run3)."
                ),
            ),
            # ── L2 switchport surface (ENG-01) — this codec has no
            #    Cisco-style access/trunk port model, so the per-port VLAN
            #    membership the walker yields is dropped on render.  Declared
            #    unsupported so a switch→{firewall,router} migration surfaces
            #    the L2 loss instead of reporting `severity: ok`. ──
            UnsupportedPath(
                path="/interfaces/interface/switchport-mode",
                reason="FortiOS has no switchport access/trunk mode — every port is L3; the mode is dropped.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/access-vlan",
                reason="FortiOS has no per-port access-VLAN; the port→VLAN binding is dropped on render.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/trunk-allowed-vlans",
                reason="FortiOS trunks via stacked VLAN child-interfaces, not an allowed-list; dropped.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/trunk-native-vlan",
                reason="FortiOS has no native-VLAN on a routed port; dropped on render.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/voice-vlan",
                reason="FortiOS has no per-port voice-VLAN; dropped on render.",
            ),
            # ── VLAN-centric L2 membership — the twin of the per-port
            #    switchport surface above.  FortiOS models a VLAN as a single-
            #    parent child interface (``set interface <phys>`` +
            #    ``set vlanid N``), so a VLAN that spans several switch ports
            #    collapses to one sub-interface and the tagged/untagged port
            #    LISTS are dropped on render.  Declared unsupported so a
            #    switch→firewall migration surfaces the membership loss
            #    instead of reporting ``severity: ok`` while the walker yields
            #    these paths (silent-loss naming-sensitive guard). ──
            UnsupportedPath(
                path="/vlans/vlan/tagged-ports",
                reason="FortiOS binds a VLAN to a single parent child-interface; "
                "multi-port tagged membership (switchport's VLAN-centric twin) "
                "is dropped on render.",
            ),
            UnsupportedPath(
                path="/vlans/vlan/untagged-ports",
                reason="FortiOS binds a VLAN to a single parent child-interface; "
                "multi-port untagged membership (switchport's VLAN-centric twin) "
                "is dropped on render.",
            ),
            # ── Tier-1/2 surfaces this codec drops on render — declared so the
            #    live validation report flags the loss instead of reporting
            #    `severity: ok` (2026-06 adversarial review #9). ──
            UnsupportedPath(
                path="/system/syslog-server",
                reason="Render emits no logging/syslog config; intent.syslog_servers are dropped on migration.",
            ),
            UnsupportedPath(
                path="/routing-instances/instance",
                reason="Render emits no VRF/routing-instance construct "
                "(VDOMs not modelled); intent.routing_instances are "
                "dropped on migration.",
            ),
            UnsupportedPath(
                path="/filter/rule",
                reason=(
                    "FortiGate policy rules (config firewall policy) are "
                    "Tier 3 — policy semantics differ fundamentally from "
                    "other vendors (session-based, zone-aware, UTM-enabled)."
                ),
            ),
            UnsupportedPath(
                path="/nat/rule",
                reason=(
                    "FortiGate NAT lives inside firewall policy and "
                    "address/VIP objects — not auto-translatable."
                ),
            ),
            UnsupportedPath(
                path="/vxlan-vnis/vni",
                reason="VXLAN not modelled — FortiGate is a firewall codec.",
            ),
            UnsupportedPath(
                path="/vxlan-vnis/source-interface",
                reason="VXLAN not modelled (see /vxlan-vnis/vni).",
            ),
            UnsupportedPath(
                path="/vxlan-vnis/source-address",
                reason="VXLAN not modelled (see /vxlan-vnis/vni).",
            ),
            UnsupportedPath(
                path="/vxlan-vnis/udp-port",
                reason="VXLAN not modelled (see /vxlan-vnis/vni).",
            ),
            # -- Ship-before-wire (v0.2.0) -- anycast / per-VRF static routes --
            # VRRP groups WIRED in Wave B (see ``supported`` block).
            # Anycast paths remain unsupported because FortiGate is a
            # firewall / edge platform — anycast-gateway is a fabric
            # primitive on data-centre switches (Arista VARP, NX-OS
            # DAG, Junos enhanced-IP), not on edge firewalls.
            UnsupportedPath(
                path="/interfaces/interface/ipv4/address/virtual-gateway-address",
                reason=(
                    "Anycast-gateway virtual IPv4 companion parses-and-"
                    "ignores in v1.  Schema exists on "
                    "CanonicalIPv4Address; wire-up scheduled for v0.2.0 "
                    "Wave C (see docs/v0.2.0-planning/02-anycast-gateway/)."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/ipv6/address/virtual-gateway-address",
                reason=(
                    "IPv6 anycast-gateway virtual IP companion parses-"
                    "and-ignores in v1.  Schema exists on "
                    "CanonicalIPv6Address; wire-up scheduled for v0.2.0 "
                    "Wave C."
                ),
            ),
            UnsupportedPath(
                path="/anycast-gateway-mac",
                reason=(
                    "System-wide anycast-gateway MAC parses-and-ignores "
                    "in v1.  Schema exists on CanonicalIntent; wire-up "
                    "scheduled for v0.2.0 Wave C."
                ),
            ),
            UnsupportedPath(
                path="/routing/static-route/vrf",
                reason=(
                    "No VRF is read or written.  A FortiOS route of a "
                    "VRF other than 0 (`set vrf <id>` on the route, or "
                    "on the interface its `set device` names) is left "
                    "out, with a row; a route of another vendor's VRF is left out "
                    "under a `# review:` line, since the output puts "
                    "nothing in a VRF.  It was written into the global "
                    "table, where it routed traffic the source routed "
                    "in another."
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
        from ..._tier3_detection import detect_tier3_sections_fortios

        intent = parse_intent(raw)
        # Surface Tier-3 `config` blocks the parser drops (firewall
        # policies, VIPs, VPN, UTM profiles, router policy/route-maps).
        # Notification-only.  Read from the text the parser read: a line
        # of a quoted value (a replacement message, a certificate) is
        # text, not a stanza.  After them, the rows the parser itself
        # made: a VLAN interface whose tag the tree has no form for, and
        # each block at the top no reader takes -- one the patterns name
        # is given their row, kept once here.
        intent.dropped_tier3_sections = list(dict.fromkeys([
            *detect_tier3_sections_fortios(without_quoted_values(raw)),
            *intent.dropped_tier3_sections,
        ]))
        return intent

    def render(self, tree: Any) -> str:
        return render_intent(tree)

    def render_warnings(self, tree: Any) -> list[str]:
        """The warnings every target gives, and one for each review line
        the output has for a DHCP pool: one FortiOS can be given no range
        for, a lease it does not take, a pool with no interface, DNS
        servers past the fourth (:func:`.dhcp_pools.render_pools`)."""
        warnings = super().render_warnings(tree)
        if isinstance(tree, CanonicalIntent):
            warnings += render_pools(tree.dhcp_servers, tree.interfaces, _esc)[1]
        return warnings

    def refuses_snmpv3_user(self, user: Any, source_vendor: str) -> bool:
        """The question the renderer asks of an SNMPv3 user
        (:func:`.render.refuses_snmpv3_user`)."""
        return _refuses_snmpv3_user(user, source_vendor)

    # -----------------------------------------------------------------
    # Cross-vendor port-name translation
    # -----------------------------------------------------------------
    # Implementation extracted to :mod:`.port_names` — these methods
    # delegate so the codec class stays focused on parse/render.

    def classify_port_name(self, name: str):
        return _port_names.classify_port_name(name)

    def format_port_identity(self, identity) -> str | None:
        return _port_names.format_port_identity(identity)

    # -----------------------------------------------------------------
    # Auto-detection probe (R5)
    # -----------------------------------------------------------------

    @classmethod
    def probe(cls, raw_prefix: str) -> tuple[int, str] | None:
        """Detect FortiOS CLI.

        Signals:
            * ``#config-version=`` banner on the first line (unique)
            * ``config system global`` stanza header
            * ``config/edit/set/next/end`` 5-keyword grammar presence
        """
        # XML / JSON shape — shared helper tolerates leading shell-echo
        # / banner framing so real captures don't bypass the guard.
        if detect_input_shape(raw_prefix) is not None:
            return None
        if raw_prefix.startswith("#config-version="):
            return (98, "FortiOS '#config-version=' banner present")
        hits = 0
        if re.search(r"^config[^\S\n]+system[^\S\n]+global[^\S\n]*$",
                     raw_prefix, re.MULTILINE):
            hits += 1
        if re.search(r"^config[^\S\n]+system[^\S\n]+interface[^\S\n]*$",
                     raw_prefix, re.MULTILINE):
            hits += 1
        if re.search(r"^[^\S\n]*edit[^\S\n]+\"?\S+\"?[^\S\n]*$",
                     raw_prefix, re.MULTILINE):
            hits += 1
        if re.search(r"^[^\S\n]*(next|end)[^\S\n]*$", raw_prefix, re.MULTILINE):
            hits += 1
        if hits >= 3:
            return (92, f"{hits} FortiOS grammar markers present")
        if hits == 2:
            return (75, "partial FortiOS grammar match")
        return None
