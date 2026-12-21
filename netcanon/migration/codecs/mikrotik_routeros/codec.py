"""
``MikroTikRouterOSCodec`` — third real codec, Session 2 of the
vendor-config-research plan.

Module layout (post-split per the codecs/README.md split-codec
convention):

* ``codec.py`` (this file) — the ``MikroTikRouterOSCodec`` class
  with metadata (capabilities / classvars / probe / iter_xpaths /
  port-name delegates).  ``parse()`` and ``render()`` are two-line
  delegators to the corresponding functions in the sibling modules.
* ``parse.py`` — line-walker + per-section dispatchers that consume
  RouterOS ``/export`` text and produce :class:`CanonicalIntent`.
  Also hosts the shared name/type helpers (``_is_ethernet_name``,
  ``_is_vlan_name``, ``_infer_iface_type_from_name``,
  ``_sort_interfaces``) re-imported by render.py.
* ``render.py`` — canonical tree to RouterOS ``/export`` text.
* ``port_names.py`` — cross-vendor port-name identity bridge.

Input format
------------
RouterOS ``/export verbose`` output.  Line-oriented, section-oriented
grammar::

    # leading comment banner

    /system identity
    set name=router1

    /interface ethernet
    set [ find default-name=ether1 ] comment="WAN uplink" disabled=no
    set [ find default-name=ether2 ] comment="LAN trunk"  disabled=no

    /interface vlan
    add comment="Users" interface=bridge1 name=vlan10 vlan-id=10

    /ip address
    add address=192.168.10.1/24 interface=vlan10 network=192.168.10.0

    /ip route
    add dst-address=0.0.0.0/0 gateway=198.51.100.1

    /ip dns
    set servers=1.1.1.1,8.8.8.8

    /system ntp client
    set enabled=yes servers=pool.ntp.org

Tree shape
----------
Every ``parse()`` returns a :class:`CanonicalIntent`; every
``render()`` consumes one.  Same contract as every other canonical-
bridged codec.

Round-trip invariant
--------------------
``parse(render(tree)) == tree`` for the supported canonical subset
(hostname, interfaces, VLANs, static_routes, DNS/NTP servers).
RouterOS defaults that we don't model (auto-mac, distance, etc.) are
either omitted on render or stamped with the MikroTik-conventional
default, so repeated parse/render cycles stabilise after one pass.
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
from ..._logins import (
    ALLOWED_FROM,
    ALLOWED_FROM_SEVERAL,
    REMOTE_LOGIN_NOT_WRITTEN,
)
from ..._roles import level_between_not_kept
from ..._snmp_clients import IPV6 as CLIENTS_IPV6
from ..._snmp_clients import NONE as CLIENTS_NONE
from ..._snmp_clients import SEVERAL as CLIENTS_SEVERAL
from ..._snmp_clients import is_network
from ...canonical.intent import CanonicalIntent
from .._dhcp_pools import MORE_RANGES
from .._input_shape import detect_input_shape
from ..base import CodecBase
from ..registry import register
from . import port_names as _port_names
from .dhcp_pools import render_pools
from .parse import parse_intent
from .render import _quote_if_needed, render_intent, system_lo_notes
from .render import refuses_snmpv3_user as _refuses_snmpv3_user

__all__ = ["MikroTikRouterOSCodec"]


#: Every walkable path this codec writes nothing for -- a record it has
#: no form for, or a field of a record declared unsupported -- by the
#: reason.  ``CapabilityMatrix.classify`` is an exact-string match and an
#: undeclared path is ``supported``, so a record declared unsupported
#: left each field under it reported as translated.  Spread into
#: ``_CAPS.unsupported``; ``tests/unit/migration/
#: test_a_supported_path_is_written.py`` holds the matrix to the render.
_NOT_RENDERED: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "RouterOS states a tunnel's local end as an address "
        "(`local-address=`): a source that is an interface is not "
        "written, and a `# review:` line says so.",
        ("/interfaces/interface/tunnel-source-interface",),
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
        "it, and so does each interface's VRF.",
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
        "no RouterOS form for one is written by the codec.",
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
        "RouterOS writes IETF VRRP only: a group of another protocol (HSRP, "
        "CARP) is not written, a `# review:` line in `/interface vrrp` says "
        "so, and the redundancy has to be made again on the target.",
        ("/interfaces/interface/vrrp-groups/group",),
    ),
    (
        "The codec writes no tracked interface for a VRRP group: the "
        "interfaces it tracks are dropped.",
        (
            "/interfaces/interface/vrrp-groups/group/track-interfaces",
            "/interfaces/interface/vrrp-groups/group/track-decrements",
        ),
    ),
    (
        "The codec writes no virtual MAC for a VRRP group: a MAC the source "
        "set is dropped, and the group uses its platform's own.",
        ("/interfaces/interface/vrrp-groups/group/virtual-mac",),
    ),
)


@register
class MikroTikRouterOSCodec(CodecBase):
    """Codec for MikroTik RouterOS ``/export verbose`` text.

    Declares ``device_classes=[router, firewall]`` — RouterOS runs the
    gamut from SOHO routers to carrier-grade firewalls; translation
    against anything that shares ``router`` (IOS-XE, OPNsense) is
    permitted by the class guard.
    """

    name: ClassVar[str] = "mikrotik_routeros"
    #: See ``CodecBase.local_user_target_label``.
    local_user_target_label: ClassVar[str | None] = "RouterOS"
    #: See ``CodecBase.writes_vlan_parent``.
    writes_vlan_parent: ClassVar[bool] = True
    #: See ``CodecBase.writes_radius_servers``.
    writes_radius_servers: ClassVar[bool] = True
    #: ``/user`` ``address=`` is one network.  See
    #: ``CodecBase.login_hosts_held``.
    login_hosts_held: ClassVar[int | None] = 1

    def writes_disabled_user(self, user: Any, source_vendor: str) -> bool:
        """See ``CodecBase.writes_disabled_user``: an account of a RouterOS
        config, as ``disabled=yes`` on its
        ``/user`` line, which holds one network it may log in from."""
        return its_own_disabled_account(user, source_vendor, self) and (
            len(user.allowed_from) <= 1
        )

    def writes_snmp_clients_of(self, clients: list[str]) -> bool:
        """See ``CodecBase.writes_snmp_clients_of``: a list of ONE IPv4
        network, as the community's ``addresses`` (MikroTik, SNMP
        community: the addresses allowed to use it, and a request from
        any other gets no reply).  No form for several networks, or for
        none, is established, and the parser reads no IPv6 network back,
        so none is written."""
        return len(clients) == 1 and is_network(clients[0], 4)

    version_hint: ClassVar[str | None] = "7.x"
    input_format: ClassVar[str] = "cli-mikrotik"
    direction: ClassVar[str] = "bidirectional"
    certainty: ClassVar[str] = "certified"
    canonical_model: ClassVar[str] = "openconfig-lite"
    description: ClassVar[str] = (
        "Paste the output of `/export verbose` on RouterOS.  The codec "
        "parses the section/add/set grammar (/system identity, "
        "/interface ethernet, /ip address, etc)."
    )
    sample_input: ClassVar[str] = (
        '# by RouterOS 7.13\n'
        '/system identity\n'
        'set name=router1\n'
        '\n'
        '/interface ethernet\n'
        'set [ find default-name=ether1 ] comment="WAN uplink" disabled=no\n'
        '\n'
        '/ip address\n'
        'add address=198.51.100.2/30 interface=ether1\n'
        '\n'
        '/ip route\n'
        'add dst-address=0.0.0.0/0 gateway=198.51.100.1\n'
    )
    output_extension: ClassVar[str] = "rsc"

    # The render writes no logging line (``/system/syslog-server`` is
    # unsupported in the matrix below), so the syslog pane shows the
    # amber banner when this codec is the target.  Held to the render
    # by tests/unit/migration/test_server_rename.py.
    unsupported_rename_categories: ClassVar[frozenset[str]] = frozenset({"syslog"})

    #: RouterOS interface names are an operator's free text, kept apart
    #: by case.
    #: See ``CodecBase.port_names_case_sensitive``.
    port_names_case_sensitive: ClassVar[bool] = True

    #: A bond whose peer needs no aggregate is a mode of its own here.
    #: See ``CodecBase.active_backup_written_as``.
    active_backup_written_as: ClassVar[str] = "itself"

    #: A port is found by its factory name (``find default-name=``)
    #: whatever an operator has called it.
    #: See ``CodecBase.ports_keep_a_factory_name``.
    ports_keep_a_factory_name: ClassVar[bool] = True

    _CAPS: ClassVar[CapabilityMatrix] = CapabilityMatrix(
        adapter="mikrotik_routeros",
        vendor_id="mikrotik_routeros",
        version_range="7.x",
        device_classes=[DeviceClass.router, DeviceClass.firewall],
        supported=[
            "/interfaces/interface/config/ip-mtu",  # written as the one `mtu` where the tree states no payload
            "/interfaces/interface/config/ipv6-mtu",  # the one `mtu` where no payload or IP MTU is stated
            "/system/hostname",
            # Every run of a pool's ``ranges=`` is read, and each run beside
            # a pool's range follows it in ``ranges`` (.dhcp_pools).
            MORE_RANGES,
            "/system/dns-server",
            "/system/ntp-server",
            # ``/system clock`` time-zone-name (netcanon/migration/_time_zones.py).
            "/system/timezone",
            "/interfaces/interface/name",
            "/interfaces/interface/config/description",
            "/interfaces/interface/config/enabled",
            "/interfaces/interface/ipv4/address/ip",
            "/interfaces/interface/ipv4/address/prefix-length",
            "/interfaces/interface/ipv6/address/ip",         # GAP-EVPN-3
            "/interfaces/interface/ipv6/address/prefix-length",  # GAP-EVPN-3
            # ``/ip dhcp-client``; one on a GRE or IPIP tunnel is a
            # `# review:` line.
            "/interfaces/interface/dhcp-client",
            "/interfaces/interface/tunnel-type",             # /interface gre vs eoip vs ipip discriminator
            # A tunnel's ends: `local-address=` / `remote-address=`, an
            # IPv4 address each (any other is a `# review:` line).
            "/interfaces/interface/tunnel-source-address",
            "/interfaces/interface/tunnel-destination",
            # A routed sub-interface is a VLAN interface on its port
            # (`/interface vlan add interface=ether2 name=ether2.10
            # vlan-id=10`), which the parser reads back as a
            # sub-interface of the port.
            "/interfaces/interface/dot1q-vlan",
            # Its inner tag is a VLAN interface on that one (Q-in-Q,
            # "adding one VLAN interface over another"), which the
            # parser reads back as a sub-interface of the port of two
            # tags.
            "/interfaces/interface/dot1q-inner-vlan",
            "/routing/static-route",
            "/routing/static-route/gateway",      # audit e5b77d7 — next-hop round-trips
            "/routing/static-route/description",  # run3 — `comment=...`
            "/routing/static-route/metric",       # #7 — `distance=<n>` admin distance
            # The one network a user may log in from: ``/user``
            # ``address=``.
            ALLOWED_FROM,
            # Tier 2 — SNMP
            "/snmp/community",
            "/snmp/community/read-write",
            "/snmp/community/more-than-one",
            "/snmp/location",
            "/snmp/contact",
            "/snmp/trap-host",
            "/snmp/v3-user",
            # v0.2.0 Wave B — VRRP wire-up.  RouterOS exposes the
            # classic IETF VRRP primitive natively under top-level
            # ``/interface vrrp``; the codec parses + renders the
            # full canonical surface (group_id, priority, preempt,
            # advertisement_interval, IPv4/IPv6 virtual IPs, auth via
            # the ``authentication=simple|ah`` + ``password=`` pair).
            # HSRP / CARP / anycast modes have no native RouterOS
            # equivalent — the renderer surfaces them as review
            # comments instead of dropping silently.
            # /interfaces/interface/vrrp-groups/group: written only in some cases, see _DROPPED.
        ],
        lossy=[
            LossyPath(
                path="/snmp/trap-host/community",
                reason=(
                    "RouterOS sends every trap host the one community its "
                    "`trap-community` names: hosts the source sends other "
                    "communities are written only where they share one (the first "
                    "host's), and each other host is a `review:` comment line."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/trap-host/v3-user",
                reason=(
                    "RouterOS sends every trap host one `trap-version`, as the "
                    "one record `trap-community` names, at that record's "
                    "security: hosts sent SNMPv3 notifications are written "
                    "(`trap-version=3`) only where the source has no v1 / v2c "
                    "host, all as one user (the first written host's), each at "
                    "that user's own level; each other host is a `review:` "
                    "comment line "
                    "(`snmp_v3_traps`)."
                ),
                severity="warn",
            ),
            level_between_not_kept(
                "with `group=read` (a user of the RouterOS group `write` is "
                "read at level 10, and keeps the group)"
            ),
            LossyPath(
                path="/local-users/user/role",
                reason=(
                    "A local user's role is a name of the platform that defines"
                    " it.  RouterOS writes `group=full` at privilege 15 and "
                    "`group=read` below it, chosen from the privilege level.  "
                    "Only a user a RouterOS config has in `group=write` is "
                    "written there.  A custom group, or a shipped one the "
                    "config takes a right from, is read as privilege 1 and "
                    "written `read`, from a RouterOS config too."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/config/ip-mtu-beside-mtu",
                reason=(
                    "RouterOS has one MTU for the payload and the IP packet. An "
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
                    "RouterOS has one MTU for the payload and the IP "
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
                path="/lags/lag/mode",
                reason=(
                    "MikroTik bonding `mode=802.3ad` (LACP) has no passive "
                    "variant, so a `passive` bundle re-parses as `active` "
                    "(audit bb47f21 T0-1, verified by round-trip probe).  How "
                    "a bond spreads its traffic (`balance-rr`, `broadcast`, "
                    "`balance-tlb`, `balance-alb`) is kept, as "
                    "/lags/lag/balancing."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/mode",
                reason=(
                    "RouterOS renders only IETF VRRP; a cross-family source "
                    "mode (HSRP / CARP) is not written (see /interfaces/"
                    "interface/vrrp-groups/group) -- the redundancy has "
                    "to be made again on the target."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/description",
                reason=(
                    "RouterOS `/interface vrrp` carries no description / "
                    "comment field on the group; the group renders but the "
                    "operator description is dropped."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/ipv4/address/ip",
                reason=(
                    "Renders VLAN SVI / management L3 only from a sibling "
                    "interface stanza; an L3 address carried on the VLAN record "
                    "itself (the Junos irb / Aruba SVI-on-VLAN shape, folded onto "
                    "CanonicalVlan.ipv4_addresses) is dropped on render because "
                    "this codec does not synthesize an SVI from the VLAN record. "
                    "Declared lossy so validate_against surfaces the loss instead "
                    "of reporting severity:ok (blind-audit 3ec11f3 T0-2)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/ipv4/address/secondary-ip",
                reason=(
                    "VLAN-SVI mount, subsumed by the whole-SVI-L3 drop (see "
                    "/vlans/vlan/ipv4/address/ip): this codec renders no SVI "
                    "from the VLAN record, so a secondary IP carried there is "
                    "dropped with it. Declared lossy so validate_against "
                    "surfaces the loss (blind-audit f92e97a T0-2)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/ipv4/address/virtual-gateway-address",
                reason=(
                    "VLAN-SVI mount, subsumed by the whole-SVI-L3 drop (see "
                    "/vlans/vlan/ipv4/address/ip): the anycast virtual-gateway "
                    "IP carried on the VLAN record drops with the unrendered "
                    "SVI. Declared lossy (blind-audit f92e97a T0-2)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/ipv4/address/virtual-gateway-mac",
                reason=(
                    "VLAN-SVI mount, subsumed by the whole-SVI-L3 drop (see "
                    "/vlans/vlan/ipv4/address/ip): the anycast virtual-gateway "
                    "MAC carried on the VLAN record drops with the unrendered "
                    "SVI. Declared lossy (blind-audit f92e97a T0-2)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/auth-passphrase",
                reason=(
                    "`authentication-password=` takes the operator's "
                    "passphrase and RouterOS derives the localised USM key "
                    "from it, so a value that is already another agent's key "
                    "cannot be re-derived: the render refuses it (review "
                    "comment, no `add name=` line) rather than deriving a key "
                    "from a key.  A source passphrase is portable and is "
                    "emitted unchanged."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/priv-passphrase",
                reason=(
                    "Same as the auth key: the encryption password is refused "
                    "with the user unless it is a portable passphrase or came "
                    "from RouterOS itself -- re-key the v3 user on the target."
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
                path="/snmp/v3-user/group-access",
                reason=(
                    "RouterOS writes an SNMPv3 user as a `/snmp "
                    "community` entry, with no group and no view: it "
                    "reads every object, and writes where it says "
                    "`write-access=yes`, which a group that reads and "
                    "writes every object is written as.  A user whose "
                    "grant the tree does not state is written under a "
                    "`review:` line, since RouterOS lets it read every "
                    "object; and the parser reads no grant back."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/group",
                reason=(
                    "RouterOS overloads `/snmp community` for v3 users and "
                    "carries no VACM group binding there; the user renders "
                    "but the canonical group is dropped."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/auth-protocol",
                reason=(
                    "RouterOS's `authentication-protocol` is MD5, SHA1, "
                    "SHA256, SHA384 or SHA512, each written as the router "
                    "names it.  It has no SHA-224: a user of it is a `#` "
                    "comment line with `review:` in place of the user, never "
                    "written with another hash (which would authenticate no "
                    "manager), and the job is `partial`."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/v3-user/priv-protocol",
                reason=(
                    "RouterOS's `encryption-protocol` is DES, AES (AES-128) "
                    "or AES256, each written as the router names it.  It has "
                    "no AES-192 and no 3DES: a user of either is a `#` "
                    "comment line with `review:` in place of the user, never "
                    "written with another cipher (`3des` was once written "
                    "`DES`, a weaker one), and the job is `partial`."
                    "  A user from another platform whose hash (MD5, SHA-1) gives"
                    " less key than AES-256 takes is written under a `#` comment "
                    "line that asks for a check on the device, and the job is not"
                    " held: no MikroTik page found says which method RouterOS "
                    "extends such a key with, and Cisco's and the AES draft's do "
                    "not decrypt each other's users."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/config/type",
                reason=(
                    "RouterOS does not expose IANA ifType; the codec "
                    "infers it from the interface-name prefix "
                    "(etherN → ethernetCsmacd, vlanN → l3ipvlan)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/id",
                reason=(
                    "RouterOS has no VLAN apart from an /interface vlan on "
                    "a parent.  A VLAN on a bridge is read back as a VLAN; "
                    "one another platform carries on a port or a LAG is "
                    "written as an /interface vlan on it, which the parser "
                    "reads back as a routed sub-interface of the port (its "
                    "tag the VLAN's id), with no VLAN record."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/name",
                reason=(
                    "A RouterOS VLAN is an interface (/interface vlan), "
                    "and its name is that interface's (vlan10), which "
                    "other lines refer to.  Another platform's VLAN "
                    "name is written as the interface's ``comment=`` "
                    "where the interface states no description of its "
                    "own, and in a ``# review:`` line above it where it "
                    "does; the parser reads the comment as the VLAN's "
                    "description."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/description",
                reason=(
                    "RouterOS has one label for a VLAN, the ``comment=`` "
                    "of its /interface vlan.  The parser reads it as the "
                    "description of the VLAN and of its interface; the "
                    "render writes the interface's own description "
                    "there, and otherwise the VLAN's label (its name "
                    "where the source chose one, else its description).  "
                    "A label the interface's own description displaces "
                    "is written in a ``# review:`` line, and a VLAN "
                    "description beside a name of its own is lost."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/dhcp-client-v6",
                reason=(
                    "RouterOS exposes IPv6 DHCPv6 client config under "
                    "the separate /ipv6 dhcp-client section rather than "
                    "an interface-attribute, so dhcp_client_v6 does not "
                    "round-trip through MikroTik's interface stanzas."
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
                path=ALLOWED_FROM_SEVERAL,
                reason=(
                    "An account the source lets log in from several "
                    "networks (a FortiOS admin's trusted hosts): RouterOS "
                    "states one network for a user (`address`), and no form "
                    "for several is established.  The account is a review "
                    "comment, never one with a limit wider than the "
                    "source's or with none; the job names it and says how "
                    "many networks the source gives it."
                ),
            ),
            UnsupportedPath(
                path=CLIENTS_SEVERAL,
                reason=(
                    "A community the source answers from several networks: "
                    "RouterOS states one network a community answers "
                    "(`addresses`), and no form for several is established -- "
                    "community names are unique, so a second record is not "
                    "one.  The community is left out rather than written open "
                    "to every host."
                ),
            ),
            UnsupportedPath(
                path=CLIENTS_NONE,
                reason=(
                    "A community the source answers from no host: no RouterOS "
                    "form for it is established (what `read-access=no` "
                    "answers is not documented), so the community is left "
                    "out rather than written open to every host."
                ),
            ),
            UnsupportedPath(
                path=CLIENTS_IPV6,
                reason=(
                    "A community the source answers from an IPv6 network: the "
                    "RouterOS parser reads one IPv4 network in `addresses`, "
                    "and nothing is written that it cannot read back, so the "
                    "community is left out rather than written open to every "
                    "host."
                ),
            ),
            UnsupportedPath(
                path="/snmp/trap-host/trap-only-community",
                reason=(
                    "A trap host whose community is none of the device's: RouterOS "
                    "sends its traps with a community record (`trap-community`), "
                    "which answers queries, so the host is a `review:` comment line "
                    "and is not written."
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
                    "RouterOS renders no VRF / routing-instance (see "
                    "/routing-instances/instance), so the mac-vrf vs vrf "
                    "instance-type discriminator is dropped (audit e5b77d7, PR-2c)."
                ),
            ),
            # ── L2 switchport surface (ENG-01) — this codec has no
            #    Cisco-style access/trunk port model, so the per-port VLAN
            #    membership the walker yields is dropped on render.  Declared
            #    unsupported so a switch→{firewall,router} migration surfaces
            #    the L2 loss instead of reporting `severity: ok`. ──
            UnsupportedPath(
                path="/interfaces/interface/switchport-mode",
                reason="RouterOS models L2 via bridge VLAN filtering, not switchport modes; the mode is dropped.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/access-vlan",
                reason="RouterOS has no per-port access-VLAN (bridge VLAN table instead); dropped on render.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/trunk-allowed-vlans",
                reason="RouterOS tags VLANs in the bridge VLAN table; the allowed-list is dropped on render.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/trunk-native-vlan",
                reason="RouterOS PVID lives on the bridge port, not modelled here; dropped on render.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/voice-vlan",
                reason="RouterOS has no voice-VLAN; dropped on render.",
            ),
            # ── VLAN-centric L2 membership — the twin of the per-port
            #    switchport surface above.  RouterOS creates a VLAN interface
            #    on a SINGLE parent (``/interface vlan interface=ether2``); the
            #    multi-port tagged/untagged membership a switch source carries
            #    lives in RouterOS's bridge VLAN table, which this codec does
            #    not model, so the port LISTS are dropped on render.  Declared
            #    unsupported so a switch→router migration surfaces the
            #    membership loss instead of reporting ``severity: ok`` while
            #    the walker yields these paths (silent-loss naming-sensitive
            #    guard). ──
            UnsupportedPath(
                path="/vlans/vlan/tagged-ports",
                reason="RouterOS binds a VLAN interface to a single parent; "
                "multi-port tagged membership (switchport's VLAN-centric twin) "
                "is dropped on render.",
            ),
            UnsupportedPath(
                path="/vlans/vlan/untagged-ports",
                reason="RouterOS binds a VLAN interface to a single parent; "
                "multi-port untagged membership (switchport's VLAN-centric twin) "
                "is dropped on render.",
            ),
            # ── Tier-1/2 surfaces this codec drops on render — declared so the
            #    live validation report flags the loss instead of reporting
            #    `severity: ok` (2026-06 adversarial review #9). ──
            UnsupportedPath(
                path="/system/domain",
                reason="Render emits no system domain-name; intent.domain is dropped on migration.",
            ),
            UnsupportedPath(
                path="/system/syslog-server",
                reason="Render emits no logging/syslog config; intent.syslog_servers are dropped on migration.",
            ),
            UnsupportedPath(
                path="/routing-instances/instance",
                reason="Render emits no VRF/routing-instance construct; "
                "intent.routing_instances are dropped on migration.",
            ),
            UnsupportedPath(
                path="/filter/rule",
                reason=(
                    "Firewall filter rules are Tier 3 (informational) "
                    "and not auto-rendered by the canonical bridge."
                ),
            ),
            UnsupportedPath(
                path="/nat/rule",
                reason="NAT rules are Tier 3 — informational only.",
            ),
            UnsupportedPath(
                path="/vxlan-vnis/vni",
                reason=(
                    "RouterOS VXLAN exists but is rare in canonical "
                    "scope and not modelled in v1."
                ),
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
            # VRRP wired in Wave B; anycast (Wave C) + per-VRF static
            # routes remain unsupported until their respective waves.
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
                    "No VRF is read or written.  A route of another "
                    "routing table (routing-table=, routing-mark=), or "
                    "with a gateway resolved in one (<gateway>@<table>), "
                    "is left out with a row; a route of another "
                    "vendor's VRF is left out under a `# review:` "
                    "line, since the output puts nothing in a VRF.  It "
                    "was written into the main table, where it routed "
                    "traffic the source routed in another."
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
        from ..._tier3_detection import detect_tier3_sections_routeros

        intent = parse_intent(raw)
        # Surface Tier-3 `/path` blocks the parser drops (`/ip firewall`,
        # `/queue`, `/ip ipsec`, `/routing bgp/ospf/filter`).
        # Notification-only.  After them, the rows the parser itself
        # made: a VLAN interface whose tags the tree has no form for.
        intent.dropped_tier3_sections = list(dict.fromkeys([
            *detect_tier3_sections_routeros(raw),
            *intent.dropped_tier3_sections,
        ]))
        return intent

    def render(self, tree: Any) -> str:
        return render_intent(tree)

    def render_warnings(self, tree: Any) -> list[str]:
        """The warnings every target gives, and one for each review line
        the output has for a DHCP pool: one that states no whole range,
        one RouterOS can be given no range for, one that names no
        interface for its server, or one whose lease does not end
        (:func:`.dhcp_pools.render_pools`); and for ``lo``, RouterOS's
        own loopback, which is written no line: its description, and
        that it is disabled (:func:`.render.system_lo_notes`)."""
        warnings = super().render_warnings(tree)
        if isinstance(tree, CanonicalIntent):
            warnings += render_pools(
                tree.dhcp_servers, tree.interfaces, _quote_if_needed,
            )[1]
            warnings += [warning for _, warning in system_lo_notes(tree)]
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

    def is_factory_port_name(self, name: str) -> bool:
        return _port_names.is_factory_port_name(name)

    def format_port_identity(self, identity) -> str | None:
        return _port_names.format_port_identity(identity)

    # -----------------------------------------------------------------
    # Auto-detection probe (R5)
    # -----------------------------------------------------------------

    @classmethod
    def probe(cls, raw_prefix: str) -> tuple[int, str] | None:
        """Detect MikroTik RouterOS ``/export`` text.

        Unique markers: ``/system identity``, ``/interface ethernet``
        section headers, RouterOS banner ``# ... by RouterOS``, or
        the ``set [ find default-name=`` idiom.
        """
        # XML / JSON shape — shared helper tolerates leading shell-echo
        # / banner framing so real captures don't bypass the guard.
        if detect_input_shape(raw_prefix) is not None:
            return None
        # Banner comment from /export is the single strongest signal.
        # ``^#.*`` and not ``^#\s*.*``: the two overlap, so a ``#``
        # followed by a run of spaces was split between them every
        # way there is -- and ``\s`` let the banner begin on one line
        # and end on another, which no export does.
        if re.search(r"^#.*by RouterOS", raw_prefix, re.MULTILINE):
            return (98, "'# ... by RouterOS' banner header present")

        # Gather all weaker signals, pick the strongest.  Two+ section
        # headers AND the find-default-name idiom together is a very
        # strong signal; either alone is medium-strong.
        section_hits = 0
        if re.search(r"^/system identity", raw_prefix, re.MULTILINE):
            section_hits += 1
        if re.search(r"^/interface (ethernet|vlan|bridge|wireless)",
                     raw_prefix, re.MULTILINE):
            section_hits += 1
        if re.search(r"^/ip (address|route|dns)",
                     raw_prefix, re.MULTILINE):
            section_hits += 1
        has_find_idiom = "[ find default-name=" in raw_prefix

        if section_hits >= 2 and has_find_idiom:
            return (97, "multiple RouterOS sections + find-default-name idiom")
        if section_hits >= 2:
            return (95, f"{section_hits} RouterOS section headers present")
        if has_find_idiom:
            return (90, "RouterOS 'set [ find default-name=...]' idiom present")
        if section_hits == 1:
            return (80, "one RouterOS section header present")
        return None
