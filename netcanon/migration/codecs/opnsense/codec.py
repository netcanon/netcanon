"""
``OPNsenseCodec`` — second real adapter (XML wire format).

See package ``__init__`` for scope and structural notes.

Module layout (post-split):

* ``codec.py`` (this file) — the ``OPNsenseCodec`` class with
  metadata (capabilities / classvars / probe / port-name delegates).
  ``parse()`` and ``render()`` are two-line delegators to the
  corresponding functions in the sibling modules.
* ``parse.py`` — XML-to-CanonicalIntent.  Owns the bounded
  envelope-trim helper that rescues legacy paramiko-shell backups
  with PTY-echo preamble + shell-prompt postamble noise.
* ``render.py`` — CanonicalIntent (or legacy dict) to ``config.xml``
  text.  Emits the OPNsense convention (no XML declaration, two-space
  indent, stable block order) to keep round-trip diffs friendly.
* ``port_names.py`` — cross-vendor port-name identity bridge
  (shared with the rename-modal orchestrator).

Test-import symbols (``_trim_xml_envelope``, ``_trim_xml_prologue``)
are re-exported here so existing tests in
``tests/unit/migration/test_opnsense.py`` and the integration suite
don't need updating for the split.  The canonical home is
:mod:`.parse`; this module's re-exports are purely for backwards
compatibility.

Tree shape (canonical model)
----------------------------
Every codec parses INTO and renders FROM :class:`CanonicalIntent`.
OPNsense's native ``<wan>``/``<lan>``/``<optN>`` zone-keyed
interfaces are flattened into a list of :class:`CanonicalInterface`
records on parse and reconstituted as zone elements on render.
Round-trip invariant: ``parse(render(intent))`` reproduces the
canonical fields the codec wires through.

DHCP server zones (``<dhcpd>/<wan>``, ``<dhcpd>/<lan>``, ``<dhcpd>/<optN>``)
parse to :class:`CanonicalDHCPPool` records; the canonical surface is the
same list-of-pools shape every other codec uses.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, ClassVar
from xml.etree import ElementTree as ET

from ....models.migration import (
    CapabilityMatrix,
    DeviceClass,
    LossyPath,
    UnsupportedPath,
)
from ..._bonds import BALANCING_NOT_WRITTEN
from ..._disabled_accounts import its_own_disabled_account
from ..._logins import ALLOWED_FROM_NOT_WRITTEN, REMOTE_LOGIN_NOT_WRITTEN
from ..._roles import level_between_not_kept
from ..._snmp_clients import CLIENTS_NOT_WRITTEN
from ...canonical.intent import CanonicalIntent
from .._dhcp_pools import MORE_RANGES, MORE_RANGES_NOT_WRITTEN
from ..base import CodecBase
from ..registry import register
from . import port_names as _port_names
from .dhcp_pools import render_pools
from .parse import (
    _trim_xml_envelope,
    _trim_xml_prologue,
    parse_intent,
)
from .render import render_intent, zone_key_of

# Re-export the internal helpers that tests pin against the codec's
# structural contract (see module docstring).
__all__ = [
    "OPNsenseCodec",
    "_trim_xml_envelope",
    "_trim_xml_prologue",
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
        "No tunnel is written (`/interfaces/interface/tunnel-type` is "
        "unsupported), so neither is either end of one: its source and "
        "its destination.",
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
        "No SNMPv3 user is written (`/snmp/v3-user` is unsupported), so "
        "neither is its authentication passphrase, its engine ID or what "
        "its group grants it.",
        (
            "/snmp/v3-user/auth-passphrase",
            "/snmp/v3-user/engine-id",
            "/snmp/v3-user/group-access",
        ),
    ),
    (
        "A trap host sent SNMPv3 notifications as a user is a comment "
        "line, not a host: the codec writes no form for one.",
        ("/snmp/trap-host/v3-user",),
    ),
    (
        "A host sent v1/v2c informs is a review line, not a host: "
        "the codec writes no form for one.",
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
        "A CARP group is written with one virtual IP (`<subnet>`): its "
        "other virtual IPs are not written, and a review comment names "
        "them.",
        ("/interfaces/interface/vrrp-groups/group/virtual-ips",),
    ),
    (
        "A CARP group is written with an IPv4 virtual IP only: an IPv6 "
        "virtual IP beside one is not written, and a review comment names "
        "it.",
        ("/interfaces/interface/vrrp-groups/group/virtual-ipv6s",),
    ),
    (
        "A CARP group is written with no password (`<password>`): the "
        "group's authentication is dropped, and has to be set on the "
        "device.",
        ("/interfaces/interface/vrrp-groups/group/authentication",),
    ),
    (
        "A CARP group tracks no interface in the form the codec writes: the "
        "interfaces a group tracks are dropped.",
        (
            "/interfaces/interface/vrrp-groups/group/track-interfaces",
            "/interfaces/interface/vrrp-groups/group/track-decrements",
        ),
    ),
    (
        "CARP takes its MAC from the group's VHID: a virtual MAC the source "
        "set is dropped.",
        ("/interfaces/interface/vrrp-groups/group/virtual-mac",),
    ),
)


@register
class OPNsenseCodec(CodecBase):
    """Adapter for OPNsense ``config.xml`` (25.x).

    Declares ``device_classes=[firewall, router]`` — OPNsense's primary
    role is firewalling but it's also a competent L3 router (even
    without FRR installed).
    """

    name: ClassVar[str] = "opnsense"
    #: See ``CodecBase.local_user_target_label``.
    local_user_target_label: ClassVar[str | None] = "OPNsense"
    #: See ``CodecBase.writes_vlan_parent``.
    writes_vlan_parent: ClassVar[bool] = True
    #: See ``CodecBase.writes_radius_servers``.
    writes_radius_servers: ClassVar[bool] = True
    version_hint: ClassVar[str | None] = "25.x"
    input_format: ClassVar[str] = "xml-opnsense"
    direction: ClassVar[str] = "bidirectional"
    certainty: ClassVar[str] = "certified"
    canonical_model: ClassVar[str] = "openconfig-lite"
    description: ClassVar[str] = (
        "Paste the contents of an OPNsense config.xml "
        "(root element <opnsense>)."
    )
    sample_input: ClassVar[str] = (
        '<?xml version="1.0"?>\n'
        '<opnsense>\n'
        '  <system>\n'
        '    <hostname>fw01</hostname>\n'
        '    <domain>example.com</domain>\n'
        '  </system>\n'
        '  <interfaces>\n'
        '    <wan>\n'
        '      <if>em0</if>\n'
        '      <descr>Upstream</descr>\n'
        '      <enable/>\n'
        '      <ipaddr>198.51.100.2</ipaddr>\n'
        '      <subnet>30</subnet>\n'
        '    </wan>\n'
        '  </interfaces>\n'
        '</opnsense>\n'
    )
    output_extension: ClassVar[str] = "xml"

    # OPNsense doesn't round-trip SNMPv3 USM users: the XML store
    # doesn't carry them (see /snmp/v3-user entry in capability
    # matrix unsupported[] above).  Declaring ``"snmpv3"`` here
    # surfaces the amber pane-compat banner when OPNsense is
    # selected as the target so operators see the gap BEFORE
    # committing overrides that won't render.
    # Nor does its render write a syslog server (``/system/syslog-server``
    # unsupported), so the syslog pane shows the banner too.
    unsupported_rename_categories: ClassVar[frozenset[str]] = frozenset({
        "snmpv3", "syslog",
    })

    # Historical note: local_users was removed from this frozenset
    # as part of Option A — OPNsense's parse + render both
    # round-trip CanonicalLocalUser via ``<system><user>`` blocks.
    # Coverage locked in by ``tests/unit/migration/
    # test_local_users_wire_through.py``.

    #: BSD device names and OPNsense's assigned names are given by the
    #: system, in lower case: ``IGB0`` is never a second interface.
    #: See ``CodecBase.port_names_case_sensitive``.
    port_names_case_sensitive: ClassVar[bool] = False

    #: A bond whose peer needs no aggregate is a mode of its own here.
    #: See ``CodecBase.active_backup_written_as``.
    active_backup_written_as: ClassVar[str] = "itself"

    _CAPS: ClassVar[CapabilityMatrix] = CapabilityMatrix(
        adapter="opnsense",
        vendor_id="opnsense",
        version_range="24.x+",
        device_classes=[DeviceClass.firewall, DeviceClass.router],
        supported=[
            "/interfaces/interface/config/ip-mtu",  # written as the one `mtu` where the tree states no payload
            "/interfaces/interface/config/ipv6-mtu",  # the one `mtu` where no payload or IP MTU is stated
            "/system/hostname",
            "/system/domain",
            "/system/dns-server",
            "/system/ntp-server",  # <system><timeservers>, joined by one space
            "/system/timezone",  # <system><timezone>, UTC as Etc/UTC (_time_zones.py)
            "/interfaces/interface/name",
            "/interfaces/interface/config/enabled",
            "/interfaces/interface/ipv4/address/ip",
            "/interfaces/interface/ipv4/address/prefix-length",
            "/interfaces/interface/ipv6/address/ip",         # GAP-EVPN-3
            "/interfaces/interface/ipv6/address/prefix-length",  # GAP-EVPN-3
            # OPNsense <ipaddrv6>{dhcp6|slaac|track6|6rd|6to4}</ipaddrv6>
            "/interfaces/interface/dhcp-client-v6",
            # A routed sub-interface is a VLAN device on its port
            # (`<vlan>` with `<if>igb1</if>`, `<tag>N</tag>` and
            # `<vlanif>igb1.100</vlanif>`), which the parser reads back
            # as a sub-interface of the port.  OPNsense's VLAN form
            # refuses a device name with a dot in it when the VLAN is
            # saved, and a review comment in the device says so.
            "/interfaces/interface/dot1q-vlan",
            # Its inner tag (Q-in-Q) is a VLAN device on the device of
            # its port and outer tag, which says <proto>802.1q</proto>
            # ("you would stack a vlan on top of a vlan", OPNsense
            # manual); the parser reads that back as a sub-interface of
            # the port of two tags.  Where the output has no device of
            # the outer tag on the port, one is written for it.
            "/interfaces/interface/dot1q-inner-vlan",
            # Tier 2 — SNMP (OPNsense snmpd plugin)
            "/snmp/community",
            "/snmp/location",
            "/snmp/contact",
            "/snmp/trap-host",
            # Tier 2 — local users (OPNsense <system><user> blocks).
            # Parse maps <groupname="admins"> → privilege 15; render
            # emits name / password / scope / groupname.  Hashes are
            # passed through verbatim under a ``bcrypt:`` tag so
            # target renderers can route appropriately.
            "/local-users/user/name",
            "/local-users/user/hashed-password",
            # Wave B (v0.2.0) — CARP groups on /virtualip/vip.
            # OPNsense's BSD-CARP HA primitive parses + renders round-trip
            # through CanonicalVRRPGroup with ``mode="carp"``, but the path
            # is declared lossy below (non-CARP modes drop on render — the
            # mode-restriction caveat), so it classifies lossy and is
            # intentionally NOT listed supported.
        ],
        lossy=[
            LossyPath(
                path="/lags/lag/balancing",
                reason=BALANCING_NOT_WRITTEN,
                severity="warn",
            ),
            LossyPath(
                path="/routing/static-route/metric",
                reason=(
                    "An OPNsense static route has no distance (a gateway's "
                    "priority chooses among default gateways only), so a "
                    "route is written without it, and OPNsense installs one "
                    "route a destination: of several routes to one "
                    "destination the one with the lowest distance is "
                    "written, and each other is left out under a `review:` "
                    "comment."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/snmp/community/read-write",
                reason=(
                    "The snmpd element takes a read community only: a "
                    "community that writes on the source is written "
                    "read-only, with a `review:` comment that says so."
                ),
                severity="warn",
            ),
            level_between_not_kept(
                "in the group `users`"
            ),
            LossyPath(
                path="/local-users/user/role",
                reason=(
                    "A local user's role is a name of the platform that defines"
                    " it.  OPNsense writes `<groupname>admins</groupname>` at "
                    "privilege 15 and `users` below it, chosen from the "
                    "privilege level from any source, an OPNsense one included:"
                    " a custom group is not carried."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/config/ip-mtu-beside-mtu",
                reason=(
                    "OPNsense has one MTU for the payload and the IP packet. An "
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
                    "OPNsense has one MTU for the payload and the IP "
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
                path="/dhcp-servers/pool",
                reason=(
                    "OPNsense keys a DHCP pool by the zone of its interface. "
                    "A pool whose interface is no interface of the output "
                    "serves nothing there, and one that names no interface "
                    "is written under `<lan>`, a zone the output has only "
                    "if an interface is called that; read back, such a pool "
                    "is left out. Bind the pool to an interface, or move it "
                    "on the target."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/lags/lag/mode",
                reason=(
                    "OPNsense `lagg` uses a single `lacp` proto with no "
                    "active/passive distinction, so a `passive` LACP bundle "
                    "re-parses as `active` (audit bb47f21 T0-1, verified by "
                    "round-trip probe).  `fec`, which lagg(4) makes an "
                    "alias of `loadbalance`, comes back `loadbalance`, and "
                    "`none`, which passes no traffic, is read as a static "
                    "aggregate that is shut.  `roundrobin` and `broadcast` "
                    "are kept, as /lags/lag/balancing."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/mode",
                reason=(
                    "OPNsense renders only BSD CARP; a non-CARP source mode "
                    "(VRRP / HSRP) is skipped on render and the whole group "
                    "drops -- verify the redundancy was re-created on the "
                    "target."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/preempt",
                reason=(
                    "OPNsense's CARP `<vip>` grammar has no preempt element; "
                    "the group renders but the preempt flag is dropped on "
                    "render."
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
                path="/vlans/vlan/id",
                reason=(
                    "OPNsense has no VLAN apart from a VLAN device on a "
                    "parent (<vlan> with <if> and <tag>).  A VLAN on a "
                    "bridge, or on a zone's key (<if>lan</if>, written "
                    "where the config has no port), is read back as a "
                    "VLAN; one another platform "
                    "carries on a port or a LAG is written as a VLAN device "
                    "on it, which the parser reads back as a routed "
                    "sub-interface of the port (its tag the VLAN's id), "
                    "with no VLAN record."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/description",
                reason=(
                    "A <vlan>'s <descr>.  It goes with the VLAN: where the "
                    "VLAN is read back as a sub-interface of its port "
                    "(see /vlans/vlan/id), the <descr> is the "
                    "sub-interface's description."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/vlans/vlan/name",
                reason=(
                    "An OPNsense <vlan> has no name of its own: the parser "
                    "names a VLAN after its device (<vlanif>), and the "
                    "render writes another vendor's VLAN name as the "
                    "<descr> where the VLAN has no description, and drops "
                    "it where it has one."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/config/description",
                reason=(
                    "OPNsense imposes no length limit on description text; "
                    "other vendors (Cisco 240 chars, Juniper 900) may "
                    "truncate on render."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/tunnel-type",
                reason=(
                    "OPNsense's <interfaces> block does not encode tunnel "
                    "encapsulation — tunnel_type is not surfaced on parse "
                    "or render.  Tunnel interfaces (GRE, IPIP, IPSEC) live "
                    "under separate Tier-3 OPNsense sections."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group",
                reason=(
                    "OPNsense's <virtualip> hosts CARP-only HA groups in "
                    "the v1 wire-up.  CanonicalVRRPGroup records with "
                    "mode='vrrp' or mode='hsrp' are not written on render, "
                    "and a review comment under <virtualip> says so — "
                    "OPNsense has no native HSRP wire protocol, and its "
                    "pure-VRRP mode under <virtualip> is rarely deployed "
                    "and not yet emitted by this codec.  Only mode='carp' "
                    "round-trips.  Additionally, the advskew↔priority "
                    "mapping (priority = 254 - advskew) preserves "
                    "relative HA-pair ordering but not exact election "
                    "timing — VRRP priorities are advisory weights, CARP "
                    "advskews are advertisement-interval offsets, so "
                    "cross-protocol migration loses the timing semantics."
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
            UnsupportedPath(path=MORE_RANGES, reason=MORE_RANGES_NOT_WRITTEN),
            *CLIENTS_NOT_WRITTEN,
            UnsupportedPath(
                path="/snmp/trap-host/community",
                reason=(
                    "The snmpd element holds one community, its read community: a "
                    "trap host the source sends another community is a `review:` "
                    "comment, not written."
                ),
            ),
            UnsupportedPath(
                path="/snmp/trap-host/trap-only-community",
                reason=(
                    "The snmpd element holds one community, its read community: a "
                    "trap host the source sends another community is a `review:` "
                    "comment, not written."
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
                    "OPNsense renders no VRF / routing-instance (see "
                    "/routing-instances/instance), so the mac-vrf vs vrf "
                    "instance-type discriminator is dropped (audit e5b77d7, PR-2c)."
                ),
            ),
            # ---- static routes ----
            #
            # Written as OPNsense routes them (static_routes.py): a
            # <gateways><gateway_item> on the zone that holds the next
            # hop, and a <staticroutes><route> that names the gateway; a
            # default route is the gateway's <defaultgw>, and a route
            # that discards goes through the built-in Null4 / Null6.
            # The route, its gateway, its description and the route
            # that discards are supported; its metric is lossy (below),
            # and what follows is not written.
            UnsupportedPath(
                path="/routing/static-route/interface",
                reason=(
                    "An OPNsense route goes through a gateway, and a gateway "
                    "has an address: a route out of an interface alone "
                    "(connected) is not written, a reachability loss said in "
                    "a `review:` comment.  A route with a next hop is written "
                    "through a gateway on the interface it names, which the "
                    "parser does not read back as the route's interface."
                ),
            ),
            UnsupportedPath(
                path="/routing/static-route/discard/beside-a-next-hop",
                reason=(
                    "An OPNsense route has no metric, so a route that "
                    "discards beside a route of the same destination that "
                    "forwards (a floating discard under a next hop) cannot "
                    "be ordered under it: the discard is left out under a "
                    "review comment and the next hop is written."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/ipv4/address/secondary-ip",
                reason=(
                    "Render emits one IPv4 address per interface; "
                    "is_secondary addresses are dropped — a whole-subnet "
                    "reachability loss (run3)."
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
                reason="OPNsense (BSD) has no Cisco-style access/trunk port mode; dropped on render.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/access-vlan",
                reason="OPNsense models VLANs as <vlans> child-interfaces, not a per-port access-VLAN; dropped.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/trunk-allowed-vlans",
                reason="OPNsense uses the allowed-list only as a parent-binding hint; not preserved on the port.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/trunk-native-vlan",
                reason="OPNsense has no native-VLAN concept; dropped on render.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/voice-vlan",
                reason="OPNsense has no voice-VLAN; dropped on render.",
            ),
            # ── VLAN-centric L2 membership — the twin of the per-port
            #    switchport surface above.  OPNsense binds each VLAN to ONE
            #    parent interface (``<vlans><vlan><if>em1</if><tag>10</tag>``),
            #    so a VLAN that spans several switch ports collapses to a
            #    single sub-interface and the tagged/untagged port LISTS are
            #    dropped on render.  Declared unsupported so a
            #    switch→firewall migration surfaces the membership loss
            #    instead of reporting ``severity: ok`` while the walker yields
            #    these paths (silent-loss naming-sensitive guard). ──
            UnsupportedPath(
                path="/vlans/vlan/tagged-ports",
                reason="OPNsense binds a VLAN to a single parent sub-interface; "
                "multi-port tagged membership (switchport's VLAN-centric twin) "
                "is dropped on render.",
            ),
            UnsupportedPath(
                path="/vlans/vlan/untagged-ports",
                reason="OPNsense binds a VLAN to a single parent sub-interface; "
                "multi-port untagged membership (switchport's VLAN-centric twin) "
                "is dropped on render.",
            ),
            # ── Tier-1/2 surfaces this codec drops on render — declared so the
            #    live validation report flags the loss instead of reporting
            #    `severity: ok` (2026-06 adversarial review #9).  NB: domain,
            #    dns and ntp DO round-trip (declared supported; ntp since its
            #    <timeservers> are read and written, time_servers.py). ──
            UnsupportedPath(
                path="/system/syslog-server",
                reason="Render emits no remote-syslog config; intent.syslog_servers are dropped on migration.",
            ),
            UnsupportedPath(
                path="/routing-instances/instance",
                reason="Render emits no VRF/routing-instance construct; "
                "intent.routing_instances are dropped on migration.",
            ),
            UnsupportedPath(
                path="/filter/rule",
                reason=(
                    "Firewall rules require the netcanon-ext YANG module "
                    "(Phase 2) — OpenConfig has no firewall model."
                ),
            ),
            UnsupportedPath(
                path="/nat/outbound",
                reason=(
                    "NAT table translation needs netcanon-ext + careful "
                    "semantic mapping to target stateful engines."
                ),
            ),
            UnsupportedPath(
                path="/snmp/community/more-than-one",
                reason=(
                    "The snmpd element takes one community: a community "
                    "past the first is not written, and a `review:` "
                    "comment counts them."
                ),
            ),
            UnsupportedPath(
                path="/snmp/v3-user",
                reason=(
                    "OPNsense's SNMPv3 user store lives in the bsnmpd "
                    "/ net-snmp plugin's own configuration format "
                    "(``/usr/local/etc/snmpd.conf`` createUser lines), "
                    "not in the config.xml this codec reads.  Tier-3 "
                    "carry-through is not wired; operators re-declare "
                    "v3 users on the target after migration."
                ),
            ),
            UnsupportedPath(
                path="/snmp/v3-user/auth-protocol",
                reason=(
                    "SNMPv3 users are not in OPNsense config.xml (see "
                    "/snmp/v3-user); the auth algorithm is dropped on migration."
                ),
            ),
            UnsupportedPath(
                path="/snmp/v3-user/priv-protocol",
                reason=(
                    "SNMPv3 users are not in OPNsense config.xml (see "
                    "/snmp/v3-user); the privacy cipher is dropped on migration."
                ),
            ),
            UnsupportedPath(
                path="/snmp/v3-user/priv-passphrase",
                reason=(
                    "SNMPv3 users are not in OPNsense config.xml (see "
                    "/snmp/v3-user); the privacy key is dropped on migration."
                ),
            ),
            UnsupportedPath(
                path="/snmp/v3-user/group",
                reason=(
                    "SNMPv3 users are not in OPNsense config.xml (see "
                    "/snmp/v3-user); the VACM group is dropped on migration."
                ),
            ),
            UnsupportedPath(
                path="/vxlan-vnis/vni",
                reason="VXLAN not modelled — OPNsense is a firewall codec.",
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
            # (Note: VRRP/HSRP/CARP was here but moved to supported[] with
            # a LossyPath in Wave B — see CARP wire-up above.)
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
                    "OPNsense's config.xml has no VRF model, so a route of "
                    "a VRF is not written: a review comment says so where "
                    "it would be."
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

    def writes_disabled_user(self, user: Any, source_vendor: str) -> bool:
        """See ``CodecBase.writes_disabled_user``: an account of an OPNsense
        config, as its ``<disabled>``."""
        return its_own_disabled_account(user, source_vendor, self)

    @property
    def capabilities(self) -> CapabilityMatrix:
        return self._CAPS

    # -----------------------------------------------------------------
    # Parse / Render — delegate to sibling modules
    # -----------------------------------------------------------------

    def parse(self, raw: str) -> CanonicalIntent:
        # The parser gives every row: the Tier-3 detector's (`<filter>`,
        # `<nat>`, `<ipsec>`, ...) for a tag it did not meet itself,
        # what its readers left out (a DHCP pool whose zone is assigned
        # to no device), and each element no reader takes.
        return parse_intent(raw)

    def render(self, tree: Any) -> str:
        return render_intent(tree)

    def render_warnings(self, tree: Any) -> list[str]:
        """The warnings every target gives, and one for each review
        comment the output has for a DHCP pool: one that states no whole
        range, or one OPNsense can be given no range for
        (:func:`.dhcp_pools.render_pools`, written into an element that
        is then let go)."""
        warnings = super().render_warnings(tree)
        if isinstance(tree, CanonicalIntent):
            warnings += render_pools(
                ET.Element("opnsense"), tree.dhcp_servers, tree.interfaces,
                zone_key_of(tree),
            )
        return warnings

    # -----------------------------------------------------------------
    # iter_xpaths
    # -----------------------------------------------------------------

    def iter_xpaths(self, tree: Any) -> Iterable[str]:
        """Yield schema xpaths from a :class:`CanonicalIntent` or legacy dict."""
        if isinstance(tree, CanonicalIntent):
            # Shared canonical walker, imported from its real home — a
            # non-vendor package — not through cisco_iosxe_cli (#64).
            from ...canonical.xpath_walker import _walk_canonical
            yield from _walk_canonical(tree)
            return
        if not isinstance(tree, dict):
            return
        for key, val in tree.items():
            yield from _walk(val, f"/{key}")

    # -----------------------------------------------------------------
    # Cross-vendor port-name translation
    # -----------------------------------------------------------------
    # Implementation extracted to :mod:`.port_names` — these methods
    # delegate so the codec class stays focused on parse/render.

    def classify_port_name(self, name: str):  # -> PortIdentity
        """Classify an OPNsense interface name into a :class:`PortIdentity`.

        Thin instance-method wrapper around the module-level
        :func:`port_names.classify_port_name`.  Extracted so the
        cross-vendor orchestrator can import the pure function
        without dragging in the parser / renderer; consistent with
        the other CLI codecs.  See ``port_names.py`` for the full
        pattern inventory and docstring."""
        return _port_names.classify_port_name(name)

    def format_port_identity(self, identity) -> str | None:
        """Render a :class:`PortIdentity` as an OPNsense BSD-device name.

        Thin instance-method wrapper around
        :func:`port_names.format_port_identity`; see that module for
        the rendering rules (driver default, SVI parent fallback,
        kinds OPNsense can't represent)."""
        return _port_names.format_port_identity(identity)

    # -----------------------------------------------------------------
    # Auto-detection probe (R5)
    # -----------------------------------------------------------------

    @classmethod
    def probe(cls, raw_prefix: str) -> tuple[int, str] | None:
        """Detect OPNsense config.xml by its unique ``<opnsense>`` root."""
        lowered = raw_prefix.lower()
        # The <opnsense> tag is nearly unique to this vendor — only
        # false-positive would be a doc about OPNsense, which won't
        # survive the actual parse() anyway.
        if "<opnsense>" in lowered or "<opnsense " in lowered:
            return (98, "root element <opnsense> matches OPNsense config.xml")
        return None


# ---------------------------------------------------------------------------
# iter_xpaths walker — kept here because iter_xpaths() lives on the codec
# class and the legacy dict path is the only consumer.
# ---------------------------------------------------------------------------


def _walk(node: Any, prefix: str) -> Iterable[str]:
    """Recursively yield schema xpaths under *prefix*."""
    if isinstance(node, dict):
        # /interfaces/interface is the only list-wrapper in this adapter.
        if prefix == "/interfaces" and isinstance(
            node.get("interface"), list
        ):
            for item in node["interface"]:
                yield from _walk(item, "/interfaces/interface")
            return
        for key, val in node.items():
            yield from _walk(val, f"{prefix}/{key}")
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item, prefix)
    else:
        # Leaf value.
        yield prefix
