"""
``CiscoIOSXECodec`` — first real adapter (NETCONF / OpenConfig wire format).

Public tree shape
-----------------
``parse()`` returns a :class:`CanonicalIntent` — the same cross-vendor
canonical model every other codec in the registry produces.  Callers
(the migration pipeline, validators, per-pane override transforms)
work exclusively against the canonical tree and never see the
NETCONF-specific intermediate.

Internal parse representation
-----------------------------
Inside ``parse()``, the XML is first walked into a transient nested
dict that mirrors the OpenConfig interface structure, namespace-
stripped for readability::

    {
        "interfaces": {
            "interface": [
                {
                    "name": "GigabitEthernet0/0/0",
                    "config": {
                        "name": "GigabitEthernet0/0/0",
                        "description": "WAN uplink",
                        "enabled": True,
                        "type": "ianaift:ethernetCsmacd",
                    },
                    "subinterfaces": {
                        "subinterface": [
                            {
                                "index": 0,
                                "ipv4": {
                                    "addresses": {
                                        "address": [
                                            {
                                                "ip": "10.0.0.1",
                                                "config": {
                                                    "ip": "10.0.0.1",
                                                    "prefix-length": 24,
                                                },
                                            }
                                        ]
                                    }
                                },
                            }
                        ]
                    },
                },
            ]
        }
    }

This nested form is then projected onto a :class:`CanonicalIntent`
via ``_iface_dict_to_canonical`` before ``parse()`` returns.

Why nested rather than flat xpaths?
    Round-trip correctness: element order in lists matters for
    downstream textual diffs, and XML is fundamentally hierarchical.
    A flat xpath map loses the hierarchy during the parse walk.

Why namespace-stripped?
    The parser normalises by stripping Clark-notation prefixes; the
    renderer attaches the canonical OpenConfig namespaces back on
    output.  This keeps the internal walk insensitive to whichever
    prefix a given device's response happens to use.

Render coverage (Phase 0.5 stub)
--------------------------------
``render()`` accepts both :class:`CanonicalIntent` (the canonical
shape ``parse()`` emits) and the legacy nested-dict shape.  A
:class:`CanonicalIntent` is written as a NETCONF ``<config>`` element
(the one an ``<edit-config>`` carries) holding the OpenConfig
``<interfaces>`` subtree and, where the tree has SNMP, the native
``<native><snmp-server>`` subtree (:mod:`.snmp`); the legacy dict as a
bare ``<interfaces>`` fragment.  Output is deterministic — child
ordering is stable so downstream textual diff stages produce
reproducible results.  Coverage is intentionally narrow (interface +
addresses, SNMP); the remaining modules grow in later phases.

``parse()`` reads the OpenConfig ``<interfaces>`` subtree and the native
``snmp-server`` container (:mod:`.snmp`).

Round-trip invariant (proven in unit tests):
    The intent returned by ``parse(render(intent))`` reproduces the
    supported subset of the original intent.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, ClassVar
from xml.etree import ElementTree as ET

from defusedxml.common import DefusedXmlException

from ....models.migration import (
    CapabilityMatrix,
    DeviceClass,
    LossyPath,
    UnsupportedPath,
)
from ..._logins import ALLOWED_FROM_NOT_WRITTEN, REMOTE_LOGIN_NOT_WRITTEN
from ..._roles import LEVEL_BETWEEN
from ..._snmp_clients import CLIENTS_NOT_WRITTEN
from ...canonical.transforms import with_vlan_interfaces
from ...limits import ticked
from .. import _xml_text
from .._helpers import (
    VRRP_VERSION_NOT_STATED,
    Uniques,
    address_key,
    anycast_written_as_its_own,
    mtu_read,
    mtu_written,
)
from .._xml_read import read_xml
from ..base import CodecBase, ParseError, RenderError
from ..cisco_iosxe_cli import port_names as _cli_port_names
from ..registry import register
from .clock import read_timezone
from .not_read import not_read_rows
from .snmp import put_native, read_snmp
from .static_routes import static_route_rows

if TYPE_CHECKING:
    from ...canonical.intent import CanonicalIntent, CanonicalInterface

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Namespaces — canonical OpenConfig interfaces + IP augment modules.
# ---------------------------------------------------------------------------
# The parser strips these on the way in; the renderer puts the
# ``openconfig-interfaces`` namespace back on the root element and
# leaves the rest unprefixed (XML namespace inheritance).  This is
# enough to round-trip against a real Cisco IOS-XE 17.x response
# without having to track which exact prefix the device used.
_NS_IF = "http://openconfig.net/yang/interfaces"
_NS_IP = "http://openconfig.net/yang/interfaces/ip"
#: ``openconfig-vlan``, whose ``<vlan><config><vlan-id>`` under a
#: sub-interface is its 802.1Q tag.
_NS_VLAN = "http://openconfig.net/yang/vlan"
#: The NETCONF base namespace, of the ``<config>`` element the render
#: writes (RFC 6241).
_NS_NC = "urn:ietf:params:xml:ns:netconf:base:1.0"
#: The prefix each namespace of the output is written with.
_PREFIXES = {_NS_IF: "", _NS_IP: "oc-ip", _NS_VLAN: "oc-vlan"}

#: OpenConfig system-state software version, e.g.
#: ``openconfig-system:system/state/software-version``.  Unlike the CLI
#: sibling (``cisco_iosxe_cli``), the NETCONF/OpenConfig wire format
#: carries the release in a ``<software-version>`` element, not a
#: ``version`` line — so we match the element namespace-agnostically.
#: Interface-only ``<interfaces>`` fragments carry no system subtree, so
#: absence is the honest common case (→ ``""``); a full ``get-config``
#: reply that includes ``<system>`` yields the release.  The element text
#: is captured with a single greedy ``[^<]+`` (stops at the closing tag)
#: and stripped in Python — NOT wrapped in ``\s*``, whose overlap with
#: ``[^<]`` is a polynomial-ReDoS backtracking hazard on hostile input.
_VERSION_RE = re.compile(
    r"<(?:[\w.-]+:)?software-version>([^<]+)</", re.IGNORECASE
)


def _extract_version(raw: str) -> str:
    """Return the IOS-XE release from an OpenConfig ``<software-version>``
    element, or ``""`` when the payload carries no system subtree.

    Stored as :attr:`CanonicalIntent.source_version` (metadata only); the
    render path does not echo it, so it is informational.
    """
    m = _VERSION_RE.search(raw)
    return m.group(1).strip() if m else ""


#: Every walkable leaf of a surface this render writes no record of, by
#: the reason it is dropped.  ``CapabilityMatrix.classify`` is an
#: exact-string match and an undeclared path is ``supported``, so a field
#: marker (``/local_users``) or a record's own path (``/lags``,
#: ``/vrrp-groups/group``) leaves each leaf under it reported as
#: translated: a job onto this codec listed its local users, LAGs, VRFs,
#: VXLAN and DHCP pools among the paths it would emit.  Spread into
#: ``_CAPS.unsupported``; ``tests/unit/migration/codecs/cisco_iosxe/
#: test_capability_matrix_honesty.py`` holds the matrix to the render,
#: every walkable path.
_NOT_RENDERED: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "The NETCONF render writes no tunnel encapsulation (see "
        "`/interfaces/interface/tunnel-type`), and no end of a tunnel: "
        "its source and its destination are not written.",
        (
            "/interfaces/interface/tunnel-source-address",
            "/interfaces/interface/tunnel-source-interface",
            "/interfaces/interface/tunnel-destination",
        ),
    ),
    (
        "The OpenConfig render writes no `<system><aaa>` subtree: every "
        "local user is dropped, with its name, role, privilege and "
        "password hash.",
        (
            "/local-users/user/name",
            "/local-users/user/role",
            "/local-users/user/privilege-level",
            LEVEL_BETWEEN,
            "/local-users/user/hashed-password",
        ),
    ),
    (
        "The OpenConfig render writes no openconfig-if-aggregate "
        "augment: every LAG is dropped, with its mode, its balancing "
        "and its members.",
        ("/lags/lag/name", "/lags/lag/mode", "/lags/lag/members",
         "/lags/lag/balancing"),
    ),
    (
        "The OpenConfig render writes no DHCP pool: every pool is "
        "dropped, with its range, its interface, its gateway, DNS "
        "servers, domain and lease.",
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
        "The OpenConfig render writes no `<network-instances>`: every "
        "VRF is dropped, with its route distinguisher, route targets "
        "and L3 VNI.",
        (
            "/routing-instances/instance/name",
            "/routing-instances/instance/description",
            "/routing-instances/instance/route-distinguisher",
            "/routing-instances/instance/rt-imports",
            "/routing-instances/instance/rt-exports",
            "/routing-instances/instance/mac-vrf-of-no-vlan",
            "/routing-instances/instance/l3-vni",
        ),
    ),
    (
        "The OpenConfig render writes no static route: each is dropped, "
        "with its interface, metric and description, a route that "
        "discards included.",
        (
            "/routing/static-route/interface",
            "/routing/static-route/discard",
            "/routing/static-route/discard/beside-a-next-hop",
            "/routing/static-route/metric",
            "/routing/static-route/description",
        ),
    ),
    (
        "The OpenConfig render writes no `<vlans>` subtree: every VLAN "
        "is dropped, with its description and members.  Its address is "
        "written on its interface.",
        (
            "/vlans/vlan/description",
            "/vlans/vlan/tagged-ports",
            "/vlans/vlan/untagged-ports",
        ),
    ),
    (
        "The OpenConfig render writes no VXLAN: every VNI is dropped, "
        "with its VLAN, multicast group and flood list.",
        (
            "/vxlan-vnis/vlan-id",
            "/vxlan-vnis/mcast-group",
            "/vxlan-vnis/flood-list",
        ),
    ),
    (
        "No SNMPv3 user is read or written over NETCONF (see "
        "/snmp/v3-user/group): one is dropped, with its passphrases and "
        "engine ID, and a host sent SNMPv3 notifications is an XML "
        "comment.",
        (
            "/snmp/trap-host/v3-user",
            "/snmp/v3-user",
            "/snmp/v3-user/auth-passphrase",
            "/snmp/v3-user/engine-id",
            "/snmp/v3-user/group-access",
        ),
    ),
    (
        "OpenConfig's VRRP group config has no virtual MAC leaf: a group "
        "is written without its MAC, under a review comment.",
        ("/interfaces/interface/vrrp-groups/group/virtual-mac",),
    ),
    (
        "The anycast gateway is not rendered (see "
        "/interfaces/interface/ipv4/address/virtual-gateway-address): "
        "its MAC is dropped with it.",
        (
            "/interfaces/interface/ipv4/address/virtual-gateway-mac",
            "/interfaces/interface/ipv6/address/virtual-gateway-mac",
        ),
    ),
    (
        "The OpenConfig render writes an interface's name, description, "
        "enabled, type and addresses only: its VRF binding, DHCP client "
        "and LAG membership are dropped, as its switchport and 802.1Q "
        "fields are.  A row of the job names an interface whose DHCP client "
        "is dropped, and the job is `partial`.",
        (
            "/interfaces/interface/config/vrf",
            "/interfaces/interface/dhcp-client",
            "/interfaces/interface/dhcp-client-v6",
            "/interfaces/interface/lag-member-of",
        ),
    ),
    (
        "A host sent v1/v2c informs is a review line, not a host: "
        "where an `informs` leaf goes in an `ip-community` entry is not established.",
        ("/snmp/trap-host/inform",),
    ),
)


@register
class CiscoIOSXECodec(CodecBase):
    """Adapter for Cisco IOS-XE 17.x OpenConfig NETCONF.

    Declares device_classes=[router, switch] — IOS-XE platforms
    routinely fulfil both roles (ISR, Catalyst 9K).  See
    :class:`DeviceClass` for the taxonomy.
    """

    name: ClassVar[str] = "cisco_iosxe"
    version_hint: ClassVar[str | None] = "17.x"
    input_format: ClassVar[str] = "xml-netconf"
    description: ClassVar[str] = (
        "Paste an OpenConfig NETCONF `<interfaces>` fragment or a full "
        "`<rpc-reply><data>…</data></rpc-reply>` response.  This is "
        "the MACHINE-READABLE format returned by a device's "
        "`netconf get-config`; it is NOT the same as "
        "`show running-config`."
    )
    sample_input: ClassVar[str] = (
        '<?xml version="1.0"?>\n'
        '<interfaces xmlns="http://openconfig.net/yang/interfaces">\n'
        '  <interface>\n'
        '    <name>GigabitEthernet0/0/0</name>\n'
        '    <config>\n'
        '      <name>GigabitEthernet0/0/0</name>\n'
        '      <description>WAN uplink</description>\n'
        '      <enabled>true</enabled>\n'
        '    </config>\n'
        '    <subinterfaces>\n'
        '      <subinterface>\n'
        '        <index>0</index>\n'
        '        <ipv4 xmlns="http://openconfig.net/yang/interfaces/ip">\n'
        '          <addresses><address>\n'
        '            <ip>198.51.100.1</ip>\n'
        '            <config><ip>198.51.100.1</ip><prefix-length>30</prefix-length></config>\n'
        '          </address></addresses>\n'
        '        </ipv4>\n'
        '      </subinterface>\n'
        '    </subinterfaces>\n'
        '  </interface>\n'
        '</interfaces>\n'
    )
    output_extension: ClassVar[str] = "xml"

    #: An interface is keyed by its type and number; another letter case
    #: is never another interface.
    #: See ``CodecBase.port_names_case_sensitive``.
    port_names_case_sensitive: ClassVar[bool] = False

    #: The platform's bound, as the CLI codec states it: Cisco's
    #: ``interface`` command reference numbers a sub-interface "in
    #: the range 1 to 4294967293", below the largest index OpenConfig
    #: holds (:data:`_INDEX_MAX`).  See ``CodecBase.largest_unit``.
    largest_unit: ClassVar[int | None] = 4294967293

    #: The OpenConfig render writes no LAG (a declared loss).  See
    #: ``CodecBase.active_backup_written_as``.
    active_backup_written_as: ClassVar[str] = "nothing"

    direction: ClassVar[str] = "bidirectional"
    certainty: ClassVar[str] = "best_effort"
    canonical_model: ClassVar[str] = "openconfig-lite"

    # The NETCONF/OpenConfig codec is a Phase-0.5 stub — three categories
    # are unsupported as rename targets:
    #
    # ``"snmpv3"`` — no SNMPv3 user is read or written (:mod:`.snmp`
    #   reads and writes the v1/v2c surface of the native model only).
    #   Matches the capability-matrix ``/snmp/v3-user`` ``Unsupported``
    #   declaration.
    #
    # ``"ntp"`` and ``"dns"`` — no NTP or DNS server is read or written;
    #   the matrix declares ``/system/ntp-server`` and
    #   ``/system/dns-server`` ``Unsupported``.
    #
    # ``"ports"`` was here until #482 on the grounds that
    #   classify_port_name + format_port_identity were inherited no-ops.
    #   It is GONE because they no longer are — both now delegate to the
    #   CLI sibling's shared port-name bridge (see "Cross-vendor
    #   port-name translation" below).  The declaration collapsed N
    #   per-port warnings into one amber banner, which read as a
    #   cosmetic UI hint but was sitting on top of total interface loss:
    #   ``strip_unmappable`` defaults to True, so "no native
    #   representation" DELETED each name.  Measured before the fix: 96%
    #   of 441 interfaces across five source codecs, 100% from
    #   arista_eos / cisco_nxos / aruba_aoscx.
    unsupported_rename_categories: ClassVar[frozenset[str]] = frozenset({
        "snmpv3", "ntp", "dns",
        # No logging line either (``/system/syslog-server`` unsupported).
        "syslog",
        # Nor a RADIUS server (``/radius-servers`` unsupported).
        "radius",
    })

    #: Declared capability matrix.  Paths are canonical schema paths
    #: matching what :meth:`iter_xpaths` yields on a ``CanonicalIntent``
    #: tree.  (After the canonical-bridge migration the NETCONF codec
    #: emits the same tree shape as the CLI codec.)
    #:
    #: Render-coverage honesty (Wave 10γ-2): this codec is a Phase 0.5
    #: stub whose ``_render_canonical()`` emits ONLY the
    #: ``openconfig-interfaces`` subtree and the v1/v2c SNMP and the
    #: time zone of the native model (:mod:`.snmp`, :mod:`.clock`).
    #: Every other canonical surface
    #: (system/hostname, system/dns-server, system/ntp-server, vlans,
    #: routing/static-route, SNMPv3, lags, local_users, radius_servers,
    #: dhcp_servers, routing_instances, vxlan_vnis, evpn_type5_routes)
    #: lands on the canonical tree but is silently dropped by render.
    #: The matrix below honestly declares those surfaces ``unsupported``
    #: with both granular xpaths (matching :func:`_walk_canonical`'s
    #: shapes for :func:`validate_against` classification) AND
    #: top-level field xpaths (matching ``run_full_mesh.py``'s
    #: field-disposition shape).  The granular xpaths are every leaf
    #: the walker yields under each surface (``_NOT_RENDERED``), since a
    #: record's own path does not cover its leaves.  Wave 10β-A flagged
    #: the previous ``supported``-but-unrendered declarations as
    #: artifactual matrix-honesty violations; this declaration is the
    #: fix.
    _CAPS: ClassVar[CapabilityMatrix] = CapabilityMatrix(
        adapter="cisco_iosxe",
        vendor_id="cisco_iosxe",
        version_range="16.3+",
        device_classes=[DeviceClass.router, DeviceClass.switch],
        supported=[
            # Only paths the render path ACTUALLY emits to XML.  Walk
            # ``_render_canonical()`` to verify every entry below.
            "/interfaces/interface/name",
            "/interfaces/interface/config/description",
            "/interfaces/interface/config/enabled",
            "/interfaces/interface/config/type",
            # An interface's payload MTU, as OpenConfig ``config/mtu``.
            # A sub-interface has no MTU leaf in OpenConfig: its MTU is
            # a comment line, and the job says it.
            "/interfaces/interface/config/mtu",
            # A sub-interface ``<port>.<index>`` is written under its
            # port's ``<subinterfaces>``, its tag as openconfig-vlan
            # ``<vlan><config><vlan-id>``, and read back.
            "/interfaces/interface/dot1q-vlan",
            "/interfaces/interface/ipv4/address/ip",
            "/interfaces/interface/ipv4/address/prefix-length",
            # A VLAN's address, on ``Vlan<N>``: one is made for a VLAN
            # that has none (``with_vlan_interfaces``).
            "/vlans/vlan/ipv4/address/ip",
            "/vlans/vlan/ipv4/address/secondary-ip",
            "/interfaces/interface/ipv6/address/ip",         # GAP-EVPN-3
            "/interfaces/interface/ipv6/address/prefix-length",  # GAP-EVPN-3
            # SNMP, in the native model (:mod:`.snmp`): `community-config`
            # with its `permission`, `location`, `contact`, and a v1/v2c
            # host as a `host-config` `ip-community` entry.
            "/snmp/community",
            "/snmp/community/read-write",
            "/snmp/community/more-than-one",
            "/snmp/location",
            "/snmp/contact",
            "/snmp/trap-host",
            "/snmp/trap-host/community",
            # The time zone, in the native model (:mod:`.clock`):
            # `/native/clock/timezone`, an offset from UTC.  A named
            # zone is a review comment that holds the job.
            "/system/timezone",
            # VRRP (openconfig-if-ip ``address/vrrp/vrrp-group``): a group
            # is written under the address that serves it and read back.
            # The group itself is lossy (below): a group of another
            # protocol, or out of OpenConfig's ranges, is not written.
            "/interfaces/interface/vrrp-groups/group/preempt",
            "/interfaces/interface/vrrp-groups/group/virtual-ips",
            "/interfaces/interface/vrrp-groups/group/virtual-ipv6s",
        ],
        lossy=[
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group",
                reason=(
                    "OpenConfig models VRRP only, in its own ranges: an HSRP "
                    "or CARP group, or a VRRP group OpenConfig cannot be told "
                    "(an id outside 1-255, no virtual address, a family the "
                    "interface has no address of), is not written, under a "
                    "review comment, and the redundancy has to be made again "
                    "on the target."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/mode",
                reason=(
                    "OpenConfig models VRRP only: an HSRP or CARP group is "
                    "not written, under a review comment, and the redundancy "
                    "has to be made again on the target."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/hsrp-version",
                reason=(
                    "No HSRP is written, so neither is the version of an "
                    "HSRP group (`standby version 2` on IOS-XE, `hsrp "
                    "version 2` on NX-OS)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/vrrp-version",
                reason=(
                    "The codec writes no VRRP version: a group whose "
                    "source states version 2 or 3 runs the target's own "
                    "default, and a router of version 2 and one of "
                    "version 3 of one group do not peer."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/priority",
                reason=(
                    "OpenConfig's priority is 1-254: a priority of 0 or 255 "
                    "(the address owner) is not written, under a review "
                    "comment, and the device's default applies."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/advertisement-interval",
                reason=(
                    "OpenConfig's interval is 1-4095 centiseconds and the "
                    "tree's is whole seconds: an interval read from NETCONF "
                    "is rounded to the nearest second, and one of more than "
                    "40 seconds is not written, under a review comment."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/track-decrements",
                reason=(
                    "OpenConfig's interface-tracking holds one "
                    "priority-decrement a group (0-254), and the tree one a "
                    "tracked interface: it is written where every interface "
                    "a group tracks has one, the same, of 1-254, and read "
                    "onto each of them.  Otherwise the tracking is written "
                    "with none (OpenConfig's default of 0 changes no "
                    "priority) under a review comment, and a decrement of 0 "
                    "read from NETCONF, which the tree does not hold, is "
                    "counted in a row of the sections not translated."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/vrrp-groups/group/track-interfaces",
                reason=(
                    "A tracked interface is written (interface-tracking "
                    "track-interface) with its group's one "
                    "priority-decrement; where its group's interfaces do "
                    "not share one of 1-254 the tracking is written with "
                    "none (OpenConfig's default of 0 changes no priority), "
                    "and a review comment says to set it on the device."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/ipv6/address/scope",
                reason=(
                    "The Phase-0.5 stub renders the IPv6 address (openconfig "
                    "ip/prefix-length) but emits no scope and does not re-infer "
                    "link-local from the fe80::/10 prefix on parse, so the "
                    "link-local vs global discriminator is lost. Declared lossy so "
                    "the loss surfaces instead of reporting severity:ok "
                    "(audit e5b77d7, PR-2c)."
                ),
                severity="warn",
            ),
            LossyPath(
                path="/interfaces/interface/tunnel-type",
                reason=(
                    "The OpenConfig/NETCONF render emits only "
                    "name/enabled/type/description + IP addresses and models "
                    "no tunnel-encapsulation augment, so a canonical "
                    "tunnel_type drops on render while the interface "
                    "identity survives (silent-loss guard, Bucket-C "
                    "stage 3)."
                ),
                severity="warn",
            ),
        ],
        unsupported=[
            *REMOTE_LOGIN_NOT_WRITTEN,
            *ALLOWED_FROM_NOT_WRITTEN,
            UnsupportedPath(
                path="/interfaces/interface/config/ipv6-mtu",
                reason=(
                    "The NETCONF codec carries no IPv6 MTU between OpenConfig "
                    "and the tree: an interface's IPv6 MTU of its own (IOS-XE "
                    "or IOS XR `ipv6 mtu`, Junos `family inet6 mtu`) is not in "
                    "the output."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/config/ipv6-mtu-beside-mtu",
                reason=(
                    "The NETCONF codec carries no IPv6 MTU between OpenConfig "
                    "and the tree: an interface's IPv6 MTU of its own (IOS-XE "
                    "or IOS XR `ipv6 mtu`, Junos `family inet6 mtu`) is not in "
                    "the output."
                ),
            ),
            *CLIENTS_NOT_WRITTEN,
            UnsupportedPath(
                path="/snmp/trap-host/trap-only-community",
                reason=(
                    "A trap host whose community is none of the device's: "
                    "Cisco documents IOS releases that make a host line's "
                    "community that is no `snmp-server community` a "
                    "community of its own, which any host could query with, "
                    "so the host is an XML comment and is not written."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/config/ip-mtu",
                reason=(
                    "The NETCONF codec carries no IP MTU between OpenConfig and "
                    "the tree: an interface's IP MTU (IOS-XE or AOS-CX `ip "
                    "mtu`, IOS XR `ipv4 mtu`, Junos `family inet mtu`) is not "
                    "in the output."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/config/ip-mtu-beside-mtu",
                reason=(
                    "The NETCONF codec carries no IP MTU between OpenConfig and "
                    "the tree: an interface's IP MTU (IOS-XE or AOS-CX `ip "
                    "mtu`, IOS XR `ipv4 mtu`, Junos `family inet mtu`) is not "
                    "in the output."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/dot1q-native",
                reason=(
                    "Which routed sub-interface takes the untagged frames of "
                    "its port (IOS-XE `encapsulation dot1Q N native`, Junos "
                    "`native-vlan-id N` with the unit of that `vlan-id`): "
                    "OpenConfig's `<vlan><config><vlan-id>` has no form for "
                    "it, so the sub-interface is written with its tag and "
                    "not as the one that takes untagged frames.  Declared "
                    "so that it is reported as a drop."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/dot1q-inner-vlan",
                reason=(
                    "The inner 802.1Q tag of a Q-in-Q sub-interface (Cisco "
                    "`encapsulation dot1Q N second-dot1q M`, Junos `vlan-tags "
                    "outer N inner M`): OpenConfig's one `<vlan-id>` would "
                    "take the outer VLAN's frames alone, so such a "
                    "sub-interface is not written, and a comment line says "
                    "it.  Declared so that it is reported as a drop."
                ),
            ),
            UnsupportedPath(
                path="/routing/static-route/gateway",
                reason=(
                    "Phase 0.5 stub render does not walk intent.static_routes "
                    "(see /routing/static-route), so the next-hop gateway is "
                    "dropped with the route (audit e5b77d7, PR-2c)."
                ),
            ),
            UnsupportedPath(
                path="/routing-instances/instance/instance-type",
                reason=(
                    "Phase 0.5 stub render emits no <network-instances> (see "
                    "/routing-instances/instance), so the mac-vrf vs vrf "
                    "instance-type discriminator is dropped (audit e5b77d7, PR-2c)."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/authentication",
                reason=(
                    "OpenConfig's VRRP group config (openconfig-if-ip "
                    "ip-vrrp-config) has no authentication leaf, and this "
                    "codec writes OpenConfig only: a group is written without "
                    "it, under a review comment that names the group and not "
                    "the key."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/vrrp-groups/group/description",
                reason=(
                    "OpenConfig's VRRP group config has no description leaf: "
                    "a group is written without it, under a review comment."
                ),
            ),
            # A VLAN's address is written on its interface (`Vlan<N>`,
            # made for a VLAN that has none); a gateway beside it is not.
            UnsupportedPath(
                path="/vlans/vlan/ipv4/address/virtual-gateway-address",
                reason=(
                    "No anycast gateway is written in OpenConfig (see the "
                    "interface path): the VLAN's own address is, on "
                    "`Vlan<N>`, and the virtual gateway beside it is not."
                ),
            ),
            UnsupportedPath(
                path="/vlans/vlan/ipv4/address/virtual-gateway-mac",
                reason=(
                    "No anycast gateway is written in OpenConfig, so "
                    "neither is the MAC that goes with one."
                ),
            ),
            # ── L2 switchport surface (ENG-01 completion, v0.4.0 self-audit).
            #    This OpenConfig/NETCONF stub renders only name/enabled/type
            #    per interface and drops every per-port VLAN-membership
            #    attribute the walker yields.  The 5 sibling L3-style targets
            #    (cisco_iosxr, vyos, fortigate_cli, opnsense, mikrotik_routeros)
            #    declare these unsupported; this stub was the miss — undeclared
            #    they defaulted to `supported`, so a switch→iosxe migration
            #    reported `severity: ok` while the membership was silently
            #    dropped on render. ──
            UnsupportedPath(
                path="/interfaces/interface/switchport-mode",
                reason="Phase 0.5 OpenConfig stub renders no switchport model; the mode is dropped.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/access-vlan",
                reason="Phase 0.5 OpenConfig stub renders no per-port access-VLAN; dropped on render.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/trunk-allowed-vlans",
                reason="Phase 0.5 OpenConfig stub renders no switchport trunk allowed-list; dropped on render.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/trunk-native-vlan",
                reason="Phase 0.5 OpenConfig stub renders no switchport native VLAN; dropped on render.",
            ),
            UnsupportedPath(
                path="/interfaces/interface/voice-vlan",
                reason="Phase 0.5 OpenConfig stub renders no voice-VLAN; dropped on render.",
            ),
            # ── Granular Tier-1/2 drops the walker now yields (2026-06
            #    adversarial review #9): the stub already carries the
            #    underscore field-markers below for run_full_mesh, but the
            #    live classifier needs the exact granular walker strings. ──
            UnsupportedPath(
                path="/system/domain",
                reason="Phase 0.5 stub render emits only interfaces; intent.domain dropped on render.",
            ),
            UnsupportedPath(
                path="/system/syslog-server",
                reason="Phase 0.5 stub render emits only interfaces; intent.syslog_servers dropped on render.",
            ),
            UnsupportedPath(
                path="/dhcp-servers/pool",
                reason="Phase 0.5 stub render emits only interfaces; intent.dhcp_servers dropped on render.",
            ),
            UnsupportedPath(
                path="/radius-servers/server/host",
                reason="Phase 0.5 stub render emits only interfaces; RADIUS host dropped on render.",
            ),
            UnsupportedPath(
                path="/radius-servers/server/key",
                reason="Phase 0.5 stub render emits only interfaces; RADIUS shared secret dropped on render.",
            ),
            # ── Granular xpaths (match _walk_canonical's emitted shapes
            # so validate_against classifies render-time leaves as
            # unsupported when source-side data is present). ──
            UnsupportedPath(
                path="/system/hostname",
                reason=(
                    "Phase 0.5 stub render emits only the "
                    "openconfig-interfaces subtree.  intent.hostname "
                    "is dropped on render — no `<system>` element in "
                    "the output XML.  Flips to `supported` once "
                    "_render_canonical() walks intent.hostname into "
                    "an openconfig-system `<system><config><hostname>` "
                    "child."
                ),
            ),
            UnsupportedPath(
                path="/system/dns-server",
                reason=(
                    "Phase 0.5 stub render emits no `<system><dns>` "
                    "element.  intent.dns_servers dropped on render."
                ),
            ),
            UnsupportedPath(
                path="/system/ntp-server",
                reason=(
                    "Phase 0.5 stub render emits no `<system><ntp>` "
                    "element.  intent.ntp_servers dropped on render."
                ),
            ),
            UnsupportedPath(
                path="/vlans/vlan/id",
                reason=(
                    "The OpenConfig output has no `<vlans>` subtree, so no "
                    "VLAN is defined in it.  The interface of a VLAN that "
                    "has an address, `Vlan<N>`, is written: define the "
                    "VLAN itself on the device."
                ),
            ),
            UnsupportedPath(
                path="/vlans/vlan/name",
                reason="No VLAN is defined in the output: see /vlans/vlan/id.",
            ),
            UnsupportedPath(
                path="/routing/static-route",
                reason=(
                    "Phase 0.5 stub render does not walk "
                    "intent.static_routes or emit "
                    "`<network-instances>/<protocols><protocol "
                    "identifier=STATIC>`.  Render-side wire-up gap."
                ),
            ),
            # ── SNMP: no SNMPv3 user (:mod:`.snmp`).  The ``cisco_iosxe_cli``
            # sibling codec reads and writes one. ──
            UnsupportedPath(
                path="/snmp/v3-user/auth-protocol",
                reason=(
                    "No SNMPv3 user is read or written over NETCONF; "
                    "the SNMPv3 auth algorithm is dropped on migration."
                ),
            ),
            UnsupportedPath(
                path="/snmp/v3-user/priv-protocol",
                reason=(
                    "No SNMPv3 user is read or written over NETCONF; "
                    "the SNMPv3 privacy cipher is dropped on migration."
                ),
            ),
            UnsupportedPath(
                path="/snmp/v3-user/priv-passphrase",
                reason=(
                    "No SNMPv3 user is read or written over NETCONF; "
                    "the SNMPv3 privacy key is dropped on migration."
                ),
            ),
            UnsupportedPath(
                path="/snmp/v3-user/group",
                reason=(
                    "No SNMPv3 user is read or written over NETCONF; "
                    "the SNMPv3 VACM group is dropped on migration."
                ),
            ),
            UnsupportedPath(
                path="/vxlan-vnis/vni",
                reason=(
                    "VXLAN not modelled in this NETCONF/OpenConfig "
                    "stub codec.  CLI sibling defers VXLAN wire-up "
                    "until Catalyst demand arrives; NETCONF stays "
                    "in lockstep."
                ),
            ),
            UnsupportedPath(
                path="/vxlan-vnis/source-interface",
                reason="VXLAN not modelled in this codec (see /vxlan-vnis/vni).",
            ),
            UnsupportedPath(
                path="/vxlan-vnis/source-address",
                reason="VXLAN not modelled in this codec (see /vxlan-vnis/vni).",
            ),
            UnsupportedPath(
                path="/vxlan-vnis/udp-port",
                reason="VXLAN not modelled in this codec (see /vxlan-vnis/vni).",
            ),
            UnsupportedPath(
                path="/routing-instances/instance",
                reason=(
                    "Phase 0.5 stub render does not walk "
                    "intent.routing_instances or emit "
                    "`<network-instances>`.  VRF wire-up parallels "
                    "the cisco_iosxe_cli sibling's deferral."
                ),
            ),
            UnsupportedPath(
                path="/evpn-type5-routes/route",
                reason=(
                    "EVPN Type-5 advertisement requires VXLAN render "
                    "wire-up plus VRF render wire-up — both deferred "
                    "in this Phase 0.5 stub."
                ),
            ),
            # ── Top-level field xpaths (match run_full_mesh.py's
            # ``f\"/{field}\" in unsupported_xpaths`` shape so the
            # cross-mesh field-disposition matrix flips
            # ``unsupported_in_target=True`` for cells targeting this
            # codec). ──
            UnsupportedPath(
                path="/hostname",
                reason="Top-level field marker — see /system/hostname.",
            ),
            UnsupportedPath(
                path="/domain",
                reason=(
                    "Phase 0.5 stub render emits no "
                    "`<system><config><domain-name>`.  intent.domain "
                    "dropped on render."
                ),
            ),
            UnsupportedPath(
                path="/dns_servers",
                reason="Top-level field marker — see /system/dns-server.",
            ),
            UnsupportedPath(
                path="/ntp_servers",
                reason="Top-level field marker — see /system/ntp-server.",
            ),
            UnsupportedPath(
                path="/syslog_servers",
                reason=(
                    "Phase 0.5 stub render emits no "
                    "`<system><logging>`.  intent.syslog_servers "
                    "dropped on render."
                ),
            ),
            UnsupportedPath(
                path="/vlans",
                reason="Top-level field marker — see /vlans/vlan/id.",
            ),
            UnsupportedPath(
                path="/static_routes",
                reason="Top-level field marker — see /routing/static-route.",
            ),
            UnsupportedPath(
                path="/lags",
                reason=(
                    "Phase 0.5 stub render does not walk intent.lags "
                    "or emit the openconfig-if-aggregate augment.  "
                    "Render-side wire-up gap."
                ),
            ),
            UnsupportedPath(
                path="/local_users",
                reason=(
                    "Phase 0.5 stub render does not walk "
                    "intent.local_users or emit "
                    "`<system><aaa><authentication><users>`.  "
                    "Render-side wire-up gap."
                ),
            ),
            UnsupportedPath(
                path="/radius_servers",
                reason=(
                    "Phase 0.5 stub render does not walk "
                    "intent.radius_servers or emit "
                    "`<system><aaa><server-groups>`.  Render-side "
                    "wire-up gap."
                ),
            ),
            UnsupportedPath(
                path="/dhcp_servers",
                reason=(
                    "Phase 0.5 stub render does not walk "
                    "intent.dhcp_servers; OpenConfig has no "
                    "first-class DHCP-server model in widely-deployed "
                    "releases either."
                ),
            ),
            UnsupportedPath(
                path="/routing_instances",
                reason=(
                    "Top-level field marker — see "
                    "/routing-instances/instance."
                ),
            ),
            UnsupportedPath(
                path="/vxlan_vnis",
                reason="Top-level field marker — see /vxlan-vnis/vni.",
            ),
            UnsupportedPath(
                path="/evpn_type5_routes",
                reason="Top-level field marker — see /evpn-type5-routes/route.",
            ),
            # ── ACL / firewall (Tier 3 — not auto-translatable) ──
            UnsupportedPath(
                path="/access-list",
                reason=(
                    "OpenConfig `acl` / IETF `ietf-access-control-list` "
                    "subtrees are Tier 3 — auto-translating ACL "
                    "semantics across vendors risks shipping subtly-"
                    "permissive rules.  Operator must author firewall "
                    "policy manually."
                ),
            ),
            UnsupportedPath(
                path="/firewall",
                reason=(
                    "Zone-based firewall configuration (CBAC / ZBF) is "
                    "Tier 3 — stateful zone-pair semantics don't "
                    "translate cleanly to interface-attached stateless "
                    "ACL targets.  Operator must author firewall "
                    "policy manually."
                ),
            ),
            # -- Anycast gateway (OpenConfig has no leaf) / per-VRF static routes --
            UnsupportedPath(
                path="/interfaces/interface/ipv4/address/virtual-gateway-address",
                reason=(
                    "OpenConfig's interfaces IP model (openconfig-if-ip) "
                    "has no anycast-gateway leaf, and Cisco's IOS-XE "
                    "deviations add none; this codec writes OpenConfig "
                    "only, so the anycast gateway is not written (route "
                    "an EVPN fabric through cisco_iosxe_cli)."
                ),
            ),
            UnsupportedPath(
                path="/interfaces/interface/ipv6/address/virtual-gateway-address",
                reason=(
                    "OpenConfig's interfaces IP model (openconfig-if-ip) "
                    "has no anycast-gateway leaf, and Cisco's IOS-XE "
                    "deviations add none; this codec writes OpenConfig "
                    "only, so the anycast gateway is not written (route "
                    "an EVPN fabric through cisco_iosxe_cli)."
                ),
            ),
            UnsupportedPath(
                path="/anycast-gateway-mac",
                reason=(
                    "OpenConfig's interfaces IP model (openconfig-if-ip) "
                    "has no anycast-gateway leaf, and Cisco's IOS-XE "
                    "deviations add none; this codec writes OpenConfig "
                    "only, so the anycast gateway is not written (route "
                    "an EVPN fabric through cisco_iosxe_cli)."
                ),
            ),
            UnsupportedPath(
                path="/routing/static-route/vrf",
                reason=(
                    "No static route is written (see "
                    "/routing/static-route), so the VRF of one is not."
                ),
            ),
            # ── Every other walkable leaf the render drops (see
            # _NOT_RENDERED). ──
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
    # Parse
    # -----------------------------------------------------------------

    def parse(self, raw: str) -> CanonicalIntent:
        """Parse a NETCONF ``<get-config>`` response (or bare openconfig
        ``<interfaces>`` fragment) into a :class:`CanonicalIntent`.

        Accepts two input shapes:

        1. Full NETCONF reply::

            <rpc-reply><data><interfaces ...>...</interfaces></data></rpc-reply>

        2. Bare OpenConfig fragment::

            <interfaces xmlns="http://openconfig.net/yang/interfaces">...

        Raises:
            ParseError: If the XML is malformed or the ``<interfaces>``
                root isn't findable.
        """
        from ...canonical.intent import (
            CanonicalIntent,
        )
        try:
            root = read_xml(raw)
        except DefusedXmlException as exc:
            raise ParseError(
                f"cisco_iosxe: refusing potentially-malicious XML "
                f"(entity-bomb / XXE attempt): {exc}",
                snippet=raw[:120],
            ) from exc
        except ET.ParseError as exc:
            raise ParseError(
                f"cisco_iosxe: malformed XML: {exc}",
                snippet=raw[:120],
            ) from exc

        # Walk down to the <interfaces> element regardless of envelope.
        interfaces_el = _find_interfaces(root)
        if interfaces_el is None:
            raise ParseError(
                "cisco_iosxe: no <interfaces> element found "
                "(expected at top level or under <rpc-reply>/<data>)",
                snippet=raw[:120],
            )

        intent = CanonicalIntent(
            source_vendor="cisco_iosxe",
            source_format="xml-netconf",
        )
        intent.source_version = _extract_version(raw)
        vrrp_not_read = 0
        ipv6_vrrp = False
        for idx, iface_el in ticked(enumerate(interfaces_el.findall(_q("interface")))):
            raw_iface = _parse_interface(iface_el, idx=idx)
            intent.interfaces.append(_iface_dict_to_canonical(raw_iface))
            intent.interfaces.extend(_units_to_canonical(raw_iface))
            vrrp_not_read += _vrrp_not_read(raw_iface)
            ipv6_vrrp = ipv6_vrrp or _holds_an_ipv6_vrrp_group(raw_iface)
        if ipv6_vrrp and _says_it_is_iosxe(root):
            _every_vrrp_group_version_3(intent)
        # Synthesise CanonicalVlan records from ``Vlan<N>`` SVI
        # interfaces.  OpenConfig models a routed SVI as a regular
        # ``<interface>`` with ``<type>ianaift:l2vlan</type>``; this
        # stub codec does not yet parse a separate ``<vlans>`` subtree.
        # Without this synthesis VLAN-centric target codecs (Aruba
        # AOS-S, OPNsense, FortiGate) silently drop the VLAN — their
        # renderers iterate ``tree.vlans`` to emit ``vlan N`` blocks
        # and skip ``Vlan<N>`` entries in the per-interface loop.
        # Mirrors ``_synthesize_vlans_from_svis`` in the cisco_iosxe_cli
        # sibling parser; both codecs feed the same canonical bridge,
        # so behaviour stays consistent regardless of which wire-format
        # the operator captured from.
        _synthesize_vlans_from_svis(intent)
        # What the document states that no reader takes is a row each
        # (:mod:`.not_read`): a switchport, a LAG member's aggregate
        # id, a VLAN interface's routed-vlan addresses, every native
        # element but SNMP.  The substring hook is kept for parity with
        # the CLI codecs, and finds nothing.
        from ..._tier3_detection import detect_tier3_sections_iosxe_xml
        # SNMP, from the native ``snmp-server`` container (:mod:`.snmp`):
        # what it leaves out is counted in rows that show no value.
        intent.snmp, snmp_rows = read_snmp(root)
        # The time zone, from the native ``clock`` container
        # (:mod:`.clock`): an offset from UTC, or a row.
        intent.timezone, zone_rows = read_timezone(root)
        intent.dropped_tier3_sections = (
            detect_tier3_sections_iosxe_xml(raw)
            + not_read_rows(root, interfaces_el)
            + static_route_rows(root)
            + snmp_rows
            + zone_rows
        )
        if vrrp_not_read:
            intent.dropped_tier3_sections.append(
                f"interfaces vrrp: {vrrp_not_read} VRRP group(s) with a "
                "preempt-delay, accept-mode, priority-decrement, virtual "
                "address or other setting this codec does not read; not "
                "translated"
            )
        logger.debug(
            "cisco_iosxe parsed: hostname=%r ifaces=%d vlans=%d "
            "routes=%d lags=%d users=%d snmp=%s (input=%d chars)",
            intent.hostname,
            len(intent.interfaces),
            len(intent.vlans),
            len(intent.static_routes),
            len(intent.lags),
            len(intent.local_users),
            "yes" if intent.snmp else "no",
            len(raw),
        )
        return intent

    # -----------------------------------------------------------------
    # Render
    # -----------------------------------------------------------------

    def clients_left_out(self, iface: Any) -> tuple[str, ...]:
        """No client is written."""
        return ("ipv4", "ipv6")

    def render(self, tree: dict[str, Any] | CanonicalIntent) -> str:
        """Render *tree* as OpenConfig NETCONF XML.

        Accepts either a :class:`CanonicalIntent` (the modern canonical
        shape used by the migration pipeline) or a legacy dict with
        ``{"interfaces": {"interface": [...]}}`` top-level shape (the
        pre-canonical shape retained for backward compatibility with
        Phase 1 callers).

        Output shape: for a :class:`CanonicalIntent`, a NETCONF
        ``<config>`` element holding the openconfig ``<interfaces>``
        subtree and, where the tree has SNMP, the native
        ``<native><snmp-server>`` subtree (:mod:`.snmp`), each with its
        namespace declared: the element an ``<edit-config>`` carries,
        as it stands.  For the legacy dict, a bare ``<interfaces>``
        root.

        The output is deterministic (stable child ordering) — required
        for the textual diff stage downstream.

        Raises:
            RenderError: If *tree* doesn't have the expected top-level
                ``interfaces.interface`` shape.
        """
        # Accept CanonicalIntent (new canonical shape) or legacy dict.
        from ...canonical.intent import CanonicalIntent
        if isinstance(tree, CanonicalIntent):
            return self._render_canonical(tree)
        if not isinstance(tree, dict) or "interfaces" not in tree:
            raise RenderError(
                "cisco_iosxe: tree missing top-level 'interfaces' key",
                yang_path="/interfaces",
            )
        root = ET.Element(f"{{{_NS_IF}}}interfaces")
        iface_list = tree["interfaces"].get("interface", [])
        for iface in ticked(iface_list):
            _render_interface(iface, root)
        return _xml_text.xml_text(root, _PREFIXES)

    def _render_canonical(self, intent) -> str:
        """Render a CanonicalIntent to OpenConfig NETCONF XML."""
        # One ``<config>`` element, as an ``<edit-config>`` carries it:
        # the OpenConfig interfaces, then the native SNMP (:mod:`.snmp`),
        # each subtree with its own default namespace.
        config = ET.Element("config", xmlns=_NS_NC)
        root = ET.SubElement(config, f"{{{_NS_IF}}}interfaces")
        # A sub-interface of a port (``<port>.<index>``) is written
        # under its port's ``<subinterfaces>`` once every port has its
        # element: OpenConfig has no interface of that name.
        ports: dict[str, ET.Element] = {}
        units: list[tuple[str, int, Any]] = []
        # How many records are still to be written into the element of
        # each name; with the last one it is kept as its text.
        interfaces = with_vlan_interfaces(intent).interfaces
        to_come: dict[str, int] = {}
        for iface in ticked(interfaces):
            for name in _elements_of(iface.name):
                to_come[name] = to_come.get(name, 0) + 1

        def written(iface: Any) -> None:
            for name in _elements_of(iface.name):
                to_come[name] -= 1
                if not to_come[name] and name in ports:
                    _xml_text.settle(ports[name], 2, _PREFIXES)

        # A VLAN's address is its interface's.  Up to 0.8.2 a Junos VLAN
        # whose routed interface is an ``irb`` unit had no element here.
        for iface in interfaces:
            unit = _unit_of(iface.name)
            if unit is not None:
                units.append((*unit, iface))
                continue
            self._render_interface(root, ports, iface, _NO_PLACE_FOR_A_TAG)
            written(iface)
        for port, index, iface in units:
            port_el = ports.get(port)
            if port_el is None:
                if not _A_PORT_THE_DEVICE_HAS.match(port):
                    # An element for the port would be an interface the
                    # config configures nothing under (a tunnel, an
                    # ``irb``): the unit is written under its own name,
                    # as the CLI codec writes ``interface st0.1``.
                    self._render_interface(
                        root, ports, iface,
                        f"OpenConfig writes a sub-interface under its interface, "
                        f"and {port} is neither an interface of this config nor a port",
                    )
                    written(iface)
                    continue
                port_el = ports[port] = _interface_element(root, port)
            _render_unit(port_el, index, iface)
            written(iface)
        put_native(config, intent.snmp, intent.timezone)
        return _xml_text.xml_text(config, _PREFIXES)

    @staticmethod
    def _render_interface(
        root: ET.Element, ports: dict[str, ET.Element], iface: Any, no_tag_why: str,
    ) -> None:
        """Write *iface* as an interface of its own name, under *root*,
        and keep its element in *ports*.  A tag it has is said, with
        *no_tag_why*: an interface of OpenConfig has no place for one."""
        iface_el = ports.get(iface.name)
        if iface_el is None:
            iface_el = ports[iface.name] = _interface_element(root, iface.name)
        cfg_el = iface_el.find(_q("config"))
        held = len(cfg_el)
        if iface.description:
            ET.SubElement(cfg_el, f"{{{_NS_IF}}}description").text = iface.description
        ET.SubElement(cfg_el, f"{{{_NS_IF}}}enabled").text = (
            "true" if iface.enabled else "false"
        )
        if iface.interface_type:
            ET.SubElement(cfg_el, f"{{{_NS_IF}}}type").text = iface.interface_type
        if iface.mtu is not None:
            ET.SubElement(cfg_el, f"{{{_NS_IF}}}mtu").text = str(
                mtu_written("cisco_iosxe", iface.mtu)
            )
        for leaf in cfg_el[held:]:
            _count(leaf, 4)
        v4_els: list[tuple[Any, ET.Element]] = []
        v6_els: list[tuple[Any, ET.Element]] = []
        if iface.ipv4_addresses or iface.ipv6_addresses:
            si_el = ET.SubElement(_subinterfaces(iface_el), f"{{{_NS_IF}}}subinterface")
            ET.SubElement(si_el, f"{{{_NS_IF}}}index").text = "0"
            _count(si_el, 4)
            v4_els, v6_els = _write_addresses(si_el, iface)
        if iface.vrrp_groups:
            _render_vrrp(iface, iface_el, v4_els, v6_els)
        if iface.dot1q_vlan is not None:
            _said(
                iface_el,
                f"its 802.1Q tag {iface.dot1q_vlan} is not written: {no_tag_why}",
                iface.name,
            )

    # -----------------------------------------------------------------
    # iter_xpaths — schema paths, no list-key predicates
    # -----------------------------------------------------------------

    def iter_xpaths(self, tree: Any) -> Iterable[str]:
        """Yield schema xpaths for every leaf in *tree*.

        Accepts both :class:`CanonicalIntent` (what ``parse()`` returns
        after the canonical-bridge migration) and the legacy nested
        dict shape (for back-compat with callers still handing us
        pre-canonical trees).
        """
        from ...canonical.intent import CanonicalIntent
        if isinstance(tree, CanonicalIntent):
            # Shared canonical walker, from its real home — a non-vendor
            # package — not through cisco_iosxe_cli (#64).
            from ...canonical.xpath_walker import _walk_canonical
            yield from _walk_canonical(tree)
            return
        if not isinstance(tree, dict):
            return
        yield from _walk(tree, "")

    # -----------------------------------------------------------------
    # Cross-vendor port-name translation
    # -----------------------------------------------------------------
    # IOS-XE NETCONF and IOS-XE CLI are the SAME PLATFORM in two wire
    # formats.  An OpenConfig ``<name>GigabitEthernet0/0/0</name>`` and a
    # CLI ``interface GigabitEthernet0/0/0`` name the same port with the
    # same grammar, so the port-name bridge is shared with the CLI
    # sibling rather than duplicated.  Delegating (not subclassing) keeps
    # the two codecs' parse/render independent while guaranteeing the two
    # can never disagree about what a Cisco port name looks like.
    #
    # (#482) Before this existed, the codec inherited CodecBase's
    # defaults: ``classify_port_name`` -> kind="unknown" and
    # ``format_port_identity`` -> None.  Because ``strip_unmappable``
    # defaults to True, "no native representation" means the name is
    # DELETED, so every foreign port name was dropped on the way in --
    # measured at 96% of 441 interfaces across five source codecs, with
    # arista_eos, cisco_nxos and aruba_aoscx all losing 100%.  The result
    # was a ~60-byte render carrying zero interfaces while the job still
    # reported ``completed``.  This codec is offered in the operator
    # target dropdown, so that was a silent outage, not a stub gap.

    def classify_port_name(self, name: str):
        return _cli_port_names.classify_port_name(name)

    def format_port_identity(self, identity) -> str | None:
        return _cli_port_names.format_port_identity(identity)

    # -----------------------------------------------------------------
    # Auto-detection probe (R5)
    # -----------------------------------------------------------------

    @classmethod
    def probe(cls, raw_prefix: str) -> tuple[int, str] | None:
        """Detect OpenConfig NETCONF XML by its namespace signature."""
        lowered = raw_prefix.lower()
        if "openconfig.net/yang" in lowered:
            return (
                95,
                "OpenConfig YANG namespace found — NETCONF payload",
            )
        # <rpc-reply> / <data> is the NETCONF envelope, but this stub can
        # ONLY consume an OpenConfig `<interfaces>` payload.  A NETCONF reply
        # carrying some OTHER payload (e.g. an IOS-XR `<cli>` cli-cfg blob)
        # has no `<interfaces>` element, so claiming it here just routes it
        # to a parse that fails with "no <interfaces> element found" — a
        # confident mis-detection.  Require the `<interfaces>` element to be
        # present before claiming the envelope (dogfood mesh: IOS-XR-cli-in-
        # NETCONF was mis-detected as cisco_iosxe).
        if ("<rpc-reply" in lowered or "<data>" in lowered) and (
            "<interfaces" in lowered
        ):
            return (70, "NETCONF envelope with <interfaces> payload")
        # Bare OpenConfig-shaped <interfaces> with XML namespace.
        if ("<interfaces" in lowered and "xmlns" in lowered
                and "<interface>" in lowered):
            return (75, "OpenConfig-shaped <interfaces> XML fragment")
        return None


# ---------------------------------------------------------------------------
# Helpers — parsing, rendering, walking.  Kept at module level (not
# instance methods) because they are pure and more readable as functions.
# ---------------------------------------------------------------------------


def _q(local: str, ns: str = _NS_IF) -> str:
    """Build a Clark-notation qualified name for ``findall`` / ``find``."""
    return f"{{{ns}}}{local}"


def _strip_ns(tag: str) -> str:
    """Strip the ``{ns}`` prefix from a Clark-notation tag."""
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _find_interfaces(root: ET.Element) -> ET.Element | None:
    """Locate the ``<interfaces>`` element under either a NETCONF
    envelope or a bare fragment.  Namespace-aware."""
    if _strip_ns(root.tag) == "interfaces":
        return root
    # Dig through common NETCONF envelopes.
    for _path in ("./data/interfaces", "./{*}data/{*}interfaces"):
        # ElementTree's wildcard `{*}` requires Python 3.8+ for findall,
        # but stability matters — fall back to hand-walk.
        pass
    # Hand-walk to avoid version-specific findall behaviour.
    for child in root.iter():
        if _strip_ns(child.tag) == "interfaces":
            return child
    return None


def _parse_interface(el: ET.Element, idx: int = 0) -> dict[str, Any]:
    """Parse a single ``<interface>`` element into the internal shape.

    Args:
        el: The ``<interface>`` element to parse.
        idx: 0-based index of this element in its ``<interfaces>``
            parent.  Used only to give a useful location string in
            any :class:`ParseError` raised from here.
    """
    out: dict[str, Any] = {}
    # Top-level <name> key of the list — must be present AND non-empty.
    name_el = el.find(_q("name"))
    name_text = (name_el.text or "").strip() if name_el is not None else ""
    if not name_text:
        # Summary of the offending element to help locate it in the
        # original payload; capped so the snippet stays banner-friendly.
        snippet = ET.tostring(el, encoding="unicode")
        if len(snippet) > 200:
            snippet = snippet[:200] + "…"
        raise ParseError(
            f"cisco_iosxe: <interface>[{idx}] missing required non-empty "
            f"<name> element",
            path=f"/interfaces/interface[{idx}]/name",
            snippet=snippet,
        )
    out["name"] = name_text

    # <config> block
    config_el = el.find(_q("config"))
    if config_el is not None:
        out["config"] = _parse_config(config_el, iface_idx=idx)

    # <subinterfaces><subinterface>... block (optional)
    subs_el = el.find(_q("subinterfaces"))
    if subs_el is not None:
        subinterfaces: list[dict[str, Any]] = []
        for si_el in ticked(subs_el.findall(_q("subinterface"))):
            subinterfaces.append(
                _parse_subinterface(si_el, iface_idx=idx)
            )
        out["subinterfaces"] = {"subinterface": subinterfaces}

    return out


#: Accepted spellings of a YANG boolean per RFC 7950 §9.6.  Anything else
#: is a parser error — "yes"/"no"/"1"/"0" are NOT valid and must fail
#: loudly so operators don't ship a config they thought was enabled but
#: actually ended up disabled (or vice versa).
_YANG_TRUE = {"true"}
_YANG_FALSE = {"false"}


def _parse_config(el: ET.Element, iface_idx: int = 0) -> dict[str, Any]:
    """Parse an interface ``<config>`` block."""
    out: dict[str, Any] = {}
    for child in el:
        tag = _strip_ns(child.tag)
        if tag == "name":
            out["name"] = child.text or ""
        elif tag == "description":
            out["description"] = child.text or ""
        elif tag == "enabled":
            # OC enabled is YANG boolean — STRICT parsing.  Accept
            # "true" / "false" case-insensitively but reject anything
            # else.  Silently coercing "yes" to False (or to True) is
            # the kind of bug that ships a disabled interface to
            # production and wastes a night debugging.
            raw = (child.text or "").strip().lower()
            if raw in _YANG_TRUE:
                out["enabled"] = True
            elif raw in _YANG_FALSE:
                out["enabled"] = False
            else:
                raise ParseError(
                    f"cisco_iosxe: <enabled> must be YANG boolean "
                    f"'true' or 'false', got {child.text!r}",
                    path=(
                        f"/interfaces/interface[{iface_idx}]/config/enabled"
                    ),
                    snippet=(child.text or "")[:120],
                )
        elif tag == "type":
            out["type"] = (child.text or "").strip()
        elif tag == "mtu":
            # OpenConfig's ``mtu`` is a uint16; IOS-XE has no MTU of 0.
            text = (child.text or "").strip()
            if not (text.isascii() and text.isdigit() and len(text) <= 5
                    and 1 <= int(text) <= 65535):
                raise ParseError(
                    "cisco_iosxe: an interface <mtu> is not a number from "
                    "1 to 65535",
                    path=f"/interfaces/interface[{iface_idx}]/config/mtu",
                    snippet=text[:120],
                )
            out["mtu"] = int(text)
    return out


def _parse_subinterface(el: ET.Element, iface_idx: int = 0) -> dict[str, Any]:
    """Parse a single ``<subinterface>`` element."""
    out: dict[str, Any] = {}
    idx_el = el.find(_q("index"))
    if idx_el is not None and idx_el.text is not None:
        try:
            out["index"] = int(idx_el.text.strip())
        except ValueError as e:
            raise ParseError(
                f"cisco_iosxe: non-integer subinterface <index> {idx_el.text!r}",
                path=(
                    f"/interfaces/interface[{iface_idx}]"
                    "/subinterfaces/subinterface/index"
                ),
                snippet=(idx_el.text or "")[:120],
            ) from e

    # <config>: the sub-interface's description and ``enabled``
    # (its ``index`` is the key's, above).
    cfg_el = el.find(_q("config"))
    if cfg_el is not None:
        sub_cfg: dict[str, Any] = {}
        for child in cfg_el:
            tag = _strip_ns(child.tag)
            if tag == "description":
                sub_cfg["description"] = child.text or ""
            elif tag == "enabled":
                raw = (child.text or "").strip().lower()
                if raw in _YANG_TRUE:
                    sub_cfg["enabled"] = True
                elif raw in _YANG_FALSE:
                    sub_cfg["enabled"] = False
                else:
                    raise ParseError(
                        "cisco_iosxe: a subinterface <enabled> must be YANG "
                        "boolean 'true' or 'false'",
                        path=(
                            f"/interfaces/interface[{iface_idx}]"
                            "/subinterfaces/subinterface/config/enabled"
                        ),
                        snippet=(child.text or "")[:120],
                    )
        out["config"] = sub_cfg

    # <vlan><config><vlan-id>: the 802.1Q tag of a routed sub-interface
    # (openconfig-vlan), IOS-XE ``encapsulation dot1Q <tag>``.
    vlan_el = _first_child_by_tag(el, "vlan")
    vlan_cfg = _first_child_by_tag(vlan_el, "config") if vlan_el is not None else None
    tag_el = _first_child_by_tag(vlan_cfg, "vlan-id") if vlan_cfg is not None else None
    if tag_el is not None:
        tag_text = (tag_el.text or "").strip()
        if not (
            tag_text.isascii() and tag_text.isdigit() and len(tag_text) <= 4
            and 1 <= int(tag_text) <= 4094
        ):
            raise ParseError(
                "cisco_iosxe: a subinterface <vlan-id> is not a VLAN id "
                "from 1 to 4094",
                path=(
                    f"/interfaces/interface[{iface_idx}]"
                    "/subinterfaces/subinterface/vlan/config/vlan-id"
                ),
            )
        out["vlan"] = {"config": {"vlan-id": int(tag_text)}}

    # <ipv4> block — IP augment namespace, but we strip and treat uniformly.
    ipv4_el = None
    ipv6_el = None
    for child in el:
        local = _strip_ns(child.tag)
        if local == "ipv4":
            ipv4_el = child
        elif local == "ipv6":
            ipv6_el = child
    if ipv4_el is not None:
        out["ipv4"] = _parse_ipv4(ipv4_el, iface_idx=iface_idx)
    # GAP-EVPN-3: IPv6 sibling — same OpenConfig
    # ip-augment shape (addresses/address/ip + config/prefix-length).
    if ipv6_el is not None:
        out["ipv6"] = _parse_ipv6(ipv6_el, iface_idx=iface_idx)
    return out


def _parse_ipv4(el: ET.Element, iface_idx: int = 0) -> dict[str, Any]:
    """Parse an ``<ipv4><addresses>`` subtree."""
    addresses: list[dict[str, Any]] = []
    addrs_el = None
    for child in el:
        if _strip_ns(child.tag) == "addresses":
            addrs_el = child
            break
    if addrs_el is not None:
        for addr_el in addrs_el:
            if _strip_ns(addr_el.tag) != "address":
                continue
            addr: dict[str, Any] = {}
            ip_el = _first_child_by_tag(addr_el, "ip")
            if ip_el is not None and ip_el.text:
                addr["ip"] = ip_el.text.strip()
            cfg_el = _first_child_by_tag(addr_el, "config")
            if cfg_el is not None:
                cfg: dict[str, Any] = {}
                for c in cfg_el:
                    tag = _strip_ns(c.tag)
                    if tag == "ip" and c.text:
                        cfg["ip"] = c.text.strip()
                    elif tag == "prefix-length" and c.text:
                        pl_text = c.text.strip()
                        pl_path = (
                            f"/interfaces/interface[{iface_idx}]/"
                            f"subinterfaces/subinterface/ipv4/addresses/"
                            f"address/config/prefix-length"
                        )
                        try:
                            pl = int(pl_text)
                        except ValueError as e:
                            raise ParseError(
                                f"cisco_iosxe: non-integer prefix-length "
                                f"{c.text!r}",
                                path=pl_path,
                                snippet=pl_text[:120],
                            ) from e
                        # IPv4 prefix length is a YANG inet:ipv4-prefix,
                        # formally 0..32.  Silently accepting 99 or -1
                        # lets a bogus input reach render time where
                        # ElementTree serialises it cleanly and nobody
                        # notices until the device rejects the edit.
                        if not 0 <= pl <= 32:
                            raise ParseError(
                                f"cisco_iosxe: prefix-length {pl} out of "
                                f"range [0, 32] for IPv4",
                                path=pl_path,
                                snippet=pl_text[:120],
                            )
                        cfg["prefix-length"] = pl
                addr["config"] = cfg
            vrrp_el = _first_child_by_tag(addr_el, "vrrp")
            if vrrp_el is not None:
                addr["vrrp"] = _parse_vrrp(vrrp_el, iface_idx)
            addresses.append(addr)
    return {"addresses": {"address": addresses}}


def _parse_ipv6(el: ET.Element, iface_idx: int = 0) -> dict[str, Any]:
    """Parse an ``<ipv6><addresses>`` subtree (GAP-EVPN-3).

    Mirrors :func:`_parse_ipv4` exactly; the only differences are the
    canonical address-form (RFC 4291 colon-hex) and the wider prefix
    range (0-128).  Link-local scope is not yet inferred from the wire
    here — OpenConfig models it separately, and this stub treats every
    IPv6 address as global until a real-fixture demand surfaces.
    """
    addresses: list[dict[str, Any]] = []
    addrs_el = None
    for child in el:
        if _strip_ns(child.tag) == "addresses":
            addrs_el = child
            break
    if addrs_el is not None:
        for addr_el in addrs_el:
            if _strip_ns(addr_el.tag) != "address":
                continue
            addr: dict[str, Any] = {}
            ip_el = _first_child_by_tag(addr_el, "ip")
            if ip_el is not None and ip_el.text:
                addr["ip"] = ip_el.text.strip()
            cfg_el = _first_child_by_tag(addr_el, "config")
            if cfg_el is not None:
                cfg: dict[str, Any] = {}
                for c in cfg_el:
                    tag = _strip_ns(c.tag)
                    if tag == "ip" and c.text:
                        cfg["ip"] = c.text.strip()
                    elif tag == "prefix-length" and c.text:
                        pl_text = c.text.strip()
                        pl_path = (
                            f"/interfaces/interface[{iface_idx}]/"
                            f"subinterfaces/subinterface/ipv6/addresses/"
                            f"address/config/prefix-length"
                        )
                        try:
                            pl = int(pl_text)
                        except ValueError as e:
                            raise ParseError(
                                f"cisco_iosxe: non-integer ipv6 "
                                f"prefix-length {c.text!r}",
                                path=pl_path,
                                snippet=pl_text[:120],
                            ) from e
                        if not 0 <= pl <= 128:
                            raise ParseError(
                                f"cisco_iosxe: prefix-length {pl} out of "
                                f"range [0, 128] for IPv6",
                                path=pl_path,
                                snippet=pl_text[:120],
                            )
                        cfg["prefix-length"] = pl
                addr["config"] = cfg
            vrrp_el = _first_child_by_tag(addr_el, "vrrp")
            if vrrp_el is not None:
                addr["vrrp"] = _parse_vrrp(vrrp_el, iface_idx)
            addresses.append(addr)
    return {"addresses": {"address": addresses}}


def _first_child_by_tag(el: ET.Element, local_tag: str) -> ET.Element | None:
    """Return the first child whose local-name equals *local_tag*."""
    for child in el:
        if _strip_ns(child.tag) == local_tag:
            return child
    return None


# ---------------------------------------------------------------------------
# Render — nested dict → ElementTree
# ---------------------------------------------------------------------------


#: The largest sub-interface index OpenConfig holds (a uint32).
_INDEX_MAX = 4_294_967_295


#: Why a tag on an interface that is no sub-interface is not written.
_NO_PLACE_FOR_A_TAG = (
    "only a sub-interface of a port, named <port>.<index> with an index "
    "from 1, has a place for one"
)

#: The names of a unit's port that the port is written for where the
#: tree has no record of it: a port of one of IOS-XE's Ethernet types,
#: which the device has whatever the config says -- a router's
#: ``GigabitEthernet3`` as well as a switch's ``GigabitEthernet1/0/1``,
#: and the first of these the port classifier does not read -- and a
#: port channel, as the Junos parser keeps a record of a LAG.  Any other
#: port (a Junos ``st0``, an ``irb``) would be an interface made for its
#: unit, which the config configures nothing under.
_A_PORT_THE_DEVICE_HAS = re.compile(
    r"^(?:FastEthernet|GigabitEthernet|TwoGigabitEthernet|FiveGigabitEthernet|"
    r"TenGigabitEthernet|TwentyFiveGigE|FortyGigabitEthernet|HundredGigE|"
    r"FourHundredGigE|Ethernet)\d+(?:/\d+){0,3}$"
    r"|^Port-channel\d+$",
    re.IGNORECASE,
)


def _unit_of(name: str) -> tuple[str, int] | None:
    """The port and the index of a sub-interface named ``<port>.<index>``,
    as the parser names one (:func:`_units_to_canonical`), or ``None``
    for any other name.

    An index is 1 to :data:`_INDEX_MAX`, written in ten digits at most
    (``UNIT_MAX_DIGITS``): index 0 is the port's own addressing, and a
    name that ends in ``.0`` stays an interface of its own.
    """
    port, dot, digits = name.rpartition(".")
    if not (dot and port and digits.isascii() and digits.isdigit() and len(digits) <= 10):
        return None
    index = int(digits)
    if not 1 <= index <= _INDEX_MAX:
        return None
    return port, index


def _elements_of(name: str) -> tuple[str, ...]:
    """The names of the ``<interface>`` elements the interface *name* may
    be written into: its own, and a sub-interface's port's."""
    unit = _unit_of(name)
    return (name,) if unit is None else (name, unit[0])


def _count(element: ET.Element, depth: int, last: bool = False) -> None:
    """Count the text of *element*, *depth* levels below ``<config>``,
    before the output is written (:func:`.._xml_text.count_ahead`): each
    interface, sub-interface, address, VRRP group and comment when it is
    made, and what is put into it later when that is made.  *last*:
    nothing is put into it later."""
    _xml_text.count_ahead(element, depth, _PREFIXES, last)


def _interface_element(root: ET.Element, name: str) -> ET.Element:
    """A new ``<interface>`` under *root*, with its name and a
    ``<config>`` that holds the name."""
    iface_el = ET.SubElement(root, f"{{{_NS_IF}}}interface")
    ET.SubElement(iface_el, f"{{{_NS_IF}}}name").text = name
    cfg_el = ET.SubElement(iface_el, f"{{{_NS_IF}}}config")
    ET.SubElement(cfg_el, f"{{{_NS_IF}}}name").text = name
    _count(iface_el, 2)
    return iface_el


def _subinterfaces(iface_el: ET.Element) -> ET.Element:
    """The ``<subinterfaces>`` of *iface_el*, made the first time."""
    subs_el = iface_el.find(_q("subinterfaces"))
    if subs_el is None:
        subs_el = ET.SubElement(iface_el, f"{{{_NS_IF}}}subinterfaces")
    return subs_el


def _write_addresses(
    si_el: ET.Element, iface: Any,
) -> tuple[list[tuple[Any, ET.Element]], list[tuple[Any, ET.Element]]]:
    """Write *iface*'s IPv4 and IPv6 addresses under the sub-interface
    *si_el*, and give each address with its element, by family."""
    v4_els: list[tuple[Any, ET.Element]] = []
    v6_els: list[tuple[Any, ET.Element]] = []
    if iface.ipv4_addresses:
        ipv4_el = ET.SubElement(si_el, f"{{{_NS_IP}}}ipv4")
        addrs_el = ET.SubElement(ipv4_el, f"{{{_NS_IP}}}addresses")
        for addr in iface.ipv4_addresses:
            a_el = ET.SubElement(addrs_el, f"{{{_NS_IP}}}address")
            v4_els.append((addr, a_el))
            ET.SubElement(a_el, f"{{{_NS_IP}}}ip").text = addr.ip
            ac_el = ET.SubElement(a_el, f"{{{_NS_IP}}}config")
            ET.SubElement(ac_el, f"{{{_NS_IP}}}ip").text = addr.ip
            ET.SubElement(ac_el, f"{{{_NS_IP}}}prefix-length").text = str(addr.prefix_length)
            _count(a_el, 7, last=not iface.vrrp_groups)
            # An address that is its own anycast gateway is written as
            # this switch's own, so it is said
            # (:func:`.._helpers.anycast_written_as_its_own`).
            if why := anycast_written_as_its_own(addr):
                _said(addrs_el, why, f"interface {iface.name}")
    # GAP-EVPN-3: IPv6 sibling under same subinterface.
    if iface.ipv6_addresses:
        ipv6_el = ET.SubElement(si_el, f"{{{_NS_IP}}}ipv6")
        v6_addrs_el = ET.SubElement(ipv6_el, f"{{{_NS_IP}}}addresses")
        for v6 in iface.ipv6_addresses:
            a_el = ET.SubElement(v6_addrs_el, f"{{{_NS_IP}}}address")
            v6_els.append((v6, a_el))
            ET.SubElement(a_el, f"{{{_NS_IP}}}ip").text = v6.ip
            ac_el = ET.SubElement(a_el, f"{{{_NS_IP}}}config")
            ET.SubElement(ac_el, f"{{{_NS_IP}}}ip").text = v6.ip
            ET.SubElement(ac_el, f"{{{_NS_IP}}}prefix-length").text = str(v6.prefix_length)
            _count(a_el, 7, last=not iface.vrrp_groups)
            if why := anycast_written_as_its_own(v6):
                _said(v6_addrs_el, why, f"interface {iface.name}")
    return v4_els, v6_els


def _render_unit(port_el: ET.Element, index: int, iface: Any) -> None:
    """Write the sub-interface *iface*, index *index*, under its port's
    element *port_el*: its description and ``enabled``, its 802.1Q tag
    (``openconfig-vlan`` ``<vlan><config><vlan-id>``), its addresses and
    its VRRP groups.

    Said and not written: a sub-interface of two tags (Q-in-Q), which
    OpenConfig's one ``<vlan-id>`` would make a sub-interface of the
    outer VLAN's frames alone -- the unit is left out, as the AOS-CX and
    NX-OS renderers leave it out; and a payload MTU, which OpenConfig
    holds for an interface and not for a sub-interface.
    """
    if iface.dot1q_inner_vlan is not None:
        _said(
            port_el,
            f"the source config matches two 802.1Q tags here "
            f"({iface.dot1q_vlan}, then {iface.dot1q_inner_vlan}) and this codec "
            f"writes no form for two; as a sub-interface of one tag it would "
            f"take the frames of VLAN {iface.dot1q_vlan} alone, so it is not written",
            iface.name,
        )
        return
    si_el = ET.SubElement(_subinterfaces(port_el), f"{{{_NS_IF}}}subinterface")
    ET.SubElement(si_el, f"{{{_NS_IF}}}index").text = str(index)
    cfg_el = ET.SubElement(si_el, f"{{{_NS_IF}}}config")
    ET.SubElement(cfg_el, f"{{{_NS_IF}}}index").text = str(index)
    if iface.description:
        ET.SubElement(cfg_el, f"{{{_NS_IF}}}description").text = iface.description
    ET.SubElement(cfg_el, f"{{{_NS_IF}}}enabled").text = (
        "true" if iface.enabled else "false"
    )
    if iface.dot1q_vlan is not None:
        vlan_el = ET.SubElement(si_el, f"{{{_NS_VLAN}}}vlan")
        vlan_cfg = ET.SubElement(vlan_el, f"{{{_NS_VLAN}}}config")
        ET.SubElement(vlan_cfg, f"{{{_NS_VLAN}}}vlan-id").text = str(iface.dot1q_vlan)
    _count(si_el, 4)
    if iface.mtu is not None:
        _said(
            si_el,
            f"its MTU {iface.mtu} is not written: OpenConfig holds an MTU "
            "for an interface and not for a sub-interface",
            iface.name,
        )
    v4_els, v6_els = _write_addresses(si_el, iface)
    if iface.vrrp_groups:
        _render_vrrp(iface, si_el, v4_els, v6_els)
    _xml_text.settle(si_el, 4, _PREFIXES)


def _render_interface(iface: dict[str, Any], parent: ET.Element) -> None:
    iface_el = ET.SubElement(parent, f"{{{_NS_IF}}}interface")
    name = iface.get("name")
    if name is None:
        raise RenderError(
            "cisco_iosxe: interface dict missing 'name'",
            yang_path="/interfaces/interface/name",
        )
    ET.SubElement(iface_el, f"{{{_NS_IF}}}name").text = name

    cfg = iface.get("config")
    if cfg is not None:
        cfg_el = ET.SubElement(iface_el, f"{{{_NS_IF}}}config")
        if "name" in cfg:
            ET.SubElement(cfg_el, f"{{{_NS_IF}}}name").text = cfg["name"]
        if "description" in cfg:
            ET.SubElement(cfg_el, f"{{{_NS_IF}}}description").text = cfg[
                "description"
            ]
        if "enabled" in cfg:
            ET.SubElement(cfg_el, f"{{{_NS_IF}}}enabled").text = (
                "true" if cfg["enabled"] else "false"
            )
        if "type" in cfg:
            ET.SubElement(cfg_el, f"{{{_NS_IF}}}type").text = cfg["type"]
        if "mtu" in cfg:
            ET.SubElement(cfg_el, f"{{{_NS_IF}}}mtu").text = str(cfg["mtu"])

    subs = iface.get("subinterfaces")
    if subs is not None:
        subs_el = ET.SubElement(iface_el, f"{{{_NS_IF}}}subinterfaces")
        for si in subs.get("subinterface", []):
            _render_subinterface(si, subs_el)


def _render_subinterface(si: dict[str, Any], parent: ET.Element) -> None:
    si_el = ET.SubElement(parent, f"{{{_NS_IF}}}subinterface")
    if "index" in si:
        ET.SubElement(si_el, f"{{{_NS_IF}}}index").text = str(si["index"])
    if "ipv4" in si:
        _render_ipv4(si["ipv4"], si_el)


def _render_ipv4(ipv4: dict[str, Any], parent: ET.Element) -> None:
    ipv4_el = ET.SubElement(parent, f"{{{_NS_IP}}}ipv4")
    addrs = ipv4.get("addresses", {}).get("address", [])
    if addrs:
        addrs_el = ET.SubElement(ipv4_el, f"{{{_NS_IP}}}addresses")
        for a in addrs:
            a_el = ET.SubElement(addrs_el, f"{{{_NS_IP}}}address")
            if "ip" in a:
                ET.SubElement(a_el, f"{{{_NS_IP}}}ip").text = a["ip"]
            cfg = a.get("config")
            if cfg is not None:
                cfg_el = ET.SubElement(a_el, f"{{{_NS_IP}}}config")
                if "ip" in cfg:
                    ET.SubElement(cfg_el, f"{{{_NS_IP}}}ip").text = cfg["ip"]
                if "prefix-length" in cfg:
                    ET.SubElement(
                        cfg_el, f"{{{_NS_IP}}}prefix-length"
                    ).text = str(cfg["prefix-length"])


# ---------------------------------------------------------------------------
# iter_xpaths — nested dict → schema xpath generator
# ---------------------------------------------------------------------------


#: Keys that are LIST-WRAPPER dicts (contain a single list under their
#: singular name).  When walking, we descend into each list element
#: without emitting the wrapper in the xpath.
_LIST_WRAPPERS = {
    "interfaces": "interface",
    "subinterfaces": "subinterface",
    "addresses": "address",
}


def _iface_dict_to_canonical(raw: dict[str, Any]) -> CanonicalInterface:
    """Convert one parsed-interface dict into a :class:`CanonicalInterface`.

    The NETCONF parser builds a nested dict matching the OpenConfig
    tree shape; the canonical bridge needs a flat :class:`CanonicalInterface`.
    Lives here as a helper so the public ``parse()`` call remains a
    one-liner.
    """
    from ...canonical.intent import CanonicalInterface

    cfg = raw.get("config", {})
    own = [
        subif for subif in raw.get("subinterfaces", {}).get("subinterface", [])
        if subif.get("index", 0) == 0
    ]
    # Sub-interface 0 is the port itself on IOS-XE: a description or an
    # ``enabled`` its ``<config>`` states is the port's, the port's own
    # leaf first.
    sub_cfg = next((subif["config"] for subif in own if "config" in subif), {})
    iface = CanonicalInterface(
        name=raw.get("name", ""),
        description=cfg.get("description") or sub_cfg.get("description", ""),
        enabled=bool(cfg.get("enabled", True)) and bool(sub_cfg.get("enabled", True)),
        interface_type=cfg.get("type", ""),
    )
    if "mtu" in cfg:
        iface.mtu = mtu_read("cisco_iosxe", cfg["mtu"])
    _put_addresses(iface, own)
    return iface


def _units_to_canonical(raw: dict[str, Any]) -> list[CanonicalInterface]:
    """Each sub-interface of one parsed-interface dict whose index is not
    0, as an interface of its own: ``<name>.<index>``, as IOS-XE names
    the sub-interface, with its 802.1Q tag where the document states one
    (``dot1q_vlan``) and its addresses and VRRP groups.

    Until this, the addresses of every sub-interface were put on the
    port itself, beside the port's own, and the tag was not read.
    Sub-interface 0 is the port's own addressing (OpenConfig), and stays
    on the port (:func:`_iface_dict_to_canonical`).  Two sub-interfaces
    of one index are one interface.  A sub-interface's type is its
    port's: OpenConfig holds a type for an interface and not for a
    sub-interface, and the CLI parsers give a sub-interface the type of
    its port's name.
    """
    from ...canonical.intent import CanonicalInterface

    by_index: dict[int, list[dict[str, Any]]] = {}
    for subif in raw.get("subinterfaces", {}).get("subinterface", []):
        index = subif.get("index", 0)
        if index != 0:
            by_index.setdefault(index, []).append(subif)
    units: list[CanonicalInterface] = []
    for index, subifs in by_index.items():
        unit = CanonicalInterface(
            name=f"{raw.get('name', '')}.{index}",
            interface_type=raw.get("config", {}).get("type", ""),
        )
        sub_cfg = next((subif["config"] for subif in subifs if "config" in subif), {})
        unit.description = sub_cfg.get("description", "")
        unit.enabled = bool(sub_cfg.get("enabled", True))
        unit.dot1q_vlan = next(
            (
                subif["vlan"]["config"]["vlan-id"]
                for subif in subifs if "vlan" in subif
            ),
            None,
        )
        _put_addresses(unit, subifs)
        units.append(unit)
    return units


def _put_addresses(iface: CanonicalInterface, subifs: list[dict[str, Any]]) -> None:
    """Put the addresses and the VRRP groups of the sub-interface dicts
    *subifs* on *iface*."""
    from ...canonical.intent import CanonicalIPv4Address, CanonicalIPv6Address

    for subif in subifs:
        ipv4 = subif.get("ipv4", {})
        addresses = ipv4.get("addresses", {}).get("address", [])
        for addr in addresses:
            addr_cfg = addr.get("config", {})
            ip = addr_cfg.get("ip") or addr.get("ip")
            prefix = addr_cfg.get("prefix-length")
            if ip is None or prefix is None:
                continue
            iface.ipv4_addresses.append(CanonicalIPv4Address(
                ip=ip,
                prefix_length=int(prefix),
            ))
        # GAP-EVPN-3: IPv6 sibling — same nested shape as v4.
        ipv6 = subif.get("ipv6", {})
        v6_addresses = ipv6.get("addresses", {}).get("address", [])
        for addr in v6_addresses:
            addr_cfg = addr.get("config", {})
            ip = addr_cfg.get("ip") or addr.get("ip")
            prefix = addr_cfg.get("prefix-length")
            if ip is None or prefix is None:
                continue
            iface.ipv6_addresses.append(CanonicalIPv6Address(
                ip=ip,
                prefix_length=int(prefix),
                scope="global",
            ))
    iface.vrrp_groups = _vrrp_groups(subifs)


#: The ``openconfig-if-ip`` VRRP leaves this codec reads, with their
#: YANG ranges (``ip-vrrp-config``, revision 2026-10-05):
#: ``virtual-router-id`` 1-255, ``priority`` 1-254,
#: ``advertisement-interval`` 1-4095 centiseconds, ``preempt-delay``
#: 0-3600, and in ``interface-tracking`` ``priority-decrement`` 0-254.
_VRRP_RANGES: dict[str, tuple[int, int]] = {
    "virtual-router-id": (1, 255),
    "priority": (1, 254),
    "advertisement-interval": (1, 4095),
    "preempt-delay": (0, 3600),
    "priority-decrement": (0, 254),
}


def _vrrp_leaf(el: ET.Element, iface_idx: int) -> tuple[str, Any] | None:
    """One leaf of a VRRP ``config`` element, as ``(name, value)``:
    a number in its YANG range, a YANG boolean, or the text of an
    address or an interface name.  None for a leaf this codec does not
    read.

    Raises:
        ParseError: A number out of its range, or a boolean that is not
            ``true`` or ``false`` -- a text no device prints.
    """
    tag = _strip_ns(el.tag)
    text = (el.text or "").strip()
    path = (
        f"/interfaces/interface[{iface_idx}]/subinterfaces/subinterface/"
        f"ip/addresses/address/vrrp/vrrp-group/{tag}"
    )
    if tag in _VRRP_RANGES:
        low, high = _VRRP_RANGES[tag]
        if (
            not (text.isascii() and text.isdigit())
            or len(text) > 5
            or not low <= int(text) <= high
        ):
            raise ParseError(
                f"cisco_iosxe: VRRP {tag} {text[:20]!r} is not a number "
                f"{low}-{high}",
                path=path,
                snippet=text[:120],
            )
        return tag, int(text)
    if tag in ("preempt", "accept-mode"):
        if text not in ("true", "false"):
            raise ParseError(
                f"cisco_iosxe: VRRP {tag} {text[:20]!r} is not true or false",
                path=path,
                snippet=text[:120],
            )
        return tag, text == "true"
    if tag in ("virtual-address", "track-interface"):
        return tag, text
    return None


def _parse_vrrp(el: ET.Element, iface_idx: int = 0) -> list[dict[str, Any]]:
    """The ``<vrrp><vrrp-group>`` entries of one address
    (``openconfig-if-ip``): each group's ``config`` leaves, and the
    interfaces its ``interface-tracking`` names.

    Returns:
        One dict a group: its leaves by YANG name, ``virtual-address``
        and ``track-interface`` as lists, ``priority-decrement`` from
        the tracking, and ``unread`` true where a ``config`` holds a
        leaf this codec does not read (``virtual-link-local``, say).  A
        group with no ``virtual-router-id`` in its config takes the
        list key's.
    """
    groups: list[dict[str, Any]] = []
    for group_el in el:
        if _strip_ns(group_el.tag) != "vrrp-group":
            continue
        group: dict[str, Any] = {"virtual-address": [], "track-interface": []}
        holders = [_first_child_by_tag(group_el, "config")]
        tracking = _first_child_by_tag(group_el, "interface-tracking")
        if tracking is not None:
            holders.append(_first_child_by_tag(tracking, "config"))
        for holder in holders:
            for leaf_el in holder if holder is not None else ():
                leaf = _vrrp_leaf(leaf_el, iface_idx)
                if leaf is None:
                    group["unread"] = True
                    continue
                name, value = leaf
                if name in ("virtual-address", "track-interface"):
                    if value:
                        group[name].append(value)
                else:
                    group[name] = value
        key_el = _first_child_by_tag(group_el, "virtual-router-id")
        if "virtual-router-id" not in group and key_el is not None:
            leaf = _vrrp_leaf(key_el, iface_idx)
            if leaf is not None:
                group["virtual-router-id"] = leaf[1]
        if "virtual-router-id" not in group:
            raise ParseError(
                "cisco_iosxe: a VRRP group with no virtual-router-id",
                path=(
                    f"/interfaces/interface[{iface_idx}]/subinterfaces/"
                    "subinterface/ip/addresses/address/vrrp/vrrp-group"
                ),
            )
        groups.append(group)
    return groups


def _addresses_of(subifs: list[dict[str, Any]], family: str) -> list[dict[str, Any]]:
    """Every parsed address of *family* (``ipv4`` / ``ipv6``) on the
    subinterfaces *subifs*, in their order."""
    return [
        addr
        for subif in subifs
        for addr in subif.get(family, {}).get("addresses", {}).get("address", [])
    ]


def _virtual_address(text: str, family: str) -> str | None:
    """*text* as an address of *family*, or None: a VRRP virtual
    address is written into every target's config, so a text that is
    not one address is not read."""
    import ipaddress

    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return None
    return str(address) if address.version == (4 if family == "ipv4" else 6) else None


def _vrrp_groups(subifs: list[dict[str, Any]]) -> list[Any]:
    """The interface's VRRP groups, one record a group id.

    OpenConfig puts a group under the address it serves, IPv4 and IPv6
    apart; the tree holds one group a protocol id with both families'
    virtual addresses, as the IOS-XE CLI writes ``vrrp 10 ip`` and
    ``vrrp 10 ipv6`` on one interface.  The first entry of an id gives
    its priority, preemption, interval and tracking; the others add
    their virtual addresses and tracked interfaces.  The interval is in
    centiseconds and the tree's in seconds: it is rounded to the
    nearest second, and is never less than one.  OpenConfig holds one
    ``priority-decrement`` a group's tracking, and the tree one a
    tracked interface: an entry's decrement of 1-254 is held for each
    interface it is the first entry of the id to track.  A decrement
    of 0, OpenConfig's default, lowers no priority and is a value the
    tree does not hold (1-255): such an interface is held with no
    decrement, and :func:`_vrrp_not_read` counts its group.
    """
    from ...canonical.intent import CanonicalVRRPGroup

    by_id: dict[int, Any] = {}
    kept = Uniques()
    for family, field in (("ipv4", "virtual_ips"), ("ipv6", "virtual_ipv6s")):
        for addr in _addresses_of(subifs, family):
            for raw in addr.get("vrrp", []):
                gid = raw["virtual-router-id"]
                group = by_id.get(gid)
                if group is None:
                    centis = raw.get("advertisement-interval", 100)
                    group = by_id[gid] = CanonicalVRRPGroup(
                        group_id=gid,
                        mode="vrrp",
                        vrrp_version=VRRP_VERSION_NOT_STATED["cisco_iosxe"],
                        priority=raw.get("priority", 100),
                        preempt=raw.get("preempt", True),
                        advertisement_interval=max(1, (centis + 50) // 100),
                    )
                held = getattr(group, field)
                for text in raw["virtual-address"]:
                    address = _virtual_address(text, family)
                    if address is not None:
                        kept.add(held, address)
                decrement = raw.get("priority-decrement", 0)
                for name in raw["track-interface"]:
                    if kept.add(group.track_interfaces, name) and decrement:
                        group.track_decrements[name] = decrement
    return list(by_id.values())


#: The start of the namespace of each of Cisco's own IOS-XE YANG models
#: (``Cisco-IOS-XE-native`` and the models that augment it), in
#: Clark notation.  An element in one is the document saying it is
#: IOS-XE's; OpenConfig alone is not, since :meth:`CiscoIOSXECodec.probe`
#: takes any OpenConfig document, whoever printed it.
_IOSXE_MODEL_NS = "{http://cisco.com/ns/yang/Cisco-IOS-XE-"


def _says_it_is_iosxe(root: ET.Element) -> bool:
    """Whether the document *root* holds an element of one of Cisco's
    IOS-XE models (:data:`_IOSXE_MODEL_NS`)."""
    return any(
        isinstance(element.tag, str) and element.tag.startswith(_IOSXE_MODEL_NS)
        for element in ticked(root.iter())
    )


def _holds_an_ipv6_vrrp_group(raw_iface: dict[str, Any]) -> bool:
    """Whether an IPv6 address of the parsed interface holds a VRRP
    group: an entry under ``ipv6/addresses/address/vrrp``, whether or
    not a virtual address of it was read."""
    subifs = raw_iface.get("subinterfaces", {}).get("subinterface", [])
    return any(addr.get("vrrp") for addr in _addresses_of(subifs, "ipv6"))


def _every_vrrp_group_version_3(intent: CanonicalIntent) -> None:
    """Make every VRRP group of *intent* version 3: the version an
    IOS-XE device runs where it holds a group of IPv6.

    OpenConfig's VRRP group has no version, and IOS-XE runs one for the
    whole device.  "VRRPv3 supports IPv4 and IPv6 address families
    while VRRPv2 only supports IPv4 addresses", and "When VRRPv3 is in
    use, VRRPv2 is unavailable" (Cisco's Network Services configuration
    guide, IOS XE 17.x, "VRRPv3 Protocol Support"; the 17.14.x guide
    for the Catalyst 9300 says the same).  So a document of IOS-XE's
    that holds a group of IPv6 (:func:`_holds_an_ipv6_vrrp_group`) runs
    version 3 for each of its groups, those of IPv4 alone included.  A
    group that also answers routers of version 2 (``vrrpv2``) is one
    OpenConfig cannot show, and it is read as version 3 alone.  Called
    once, after the last interface; the parser leaves a group with its
    row of :data:`.._helpers.VRRP_VERSION_NOT_STATED` otherwise.
    """
    for iface in ticked(intent.interfaces):
        for group in iface.vrrp_groups:
            group.vrrp_version = 3


def _vrrp_not_read(raw_iface: dict[str, Any]) -> int:
    """How many VRRP groups of the parsed interface hold a leaf the tree
    has no field for, at a value that does something: a
    ``preempt-delay`` above 0, ``accept-mode`` true, a leaf this codec
    does not read, or a virtual address that is not an address of its
    family.  And a tracking the tree cannot hold as it stands
    (:func:`_vrrp_groups`): a ``priority-decrement`` above 0 with no
    interface to hold it, tracked interfaces at a decrement of 0
    (stated, or OpenConfig's default), which a target given no
    decrement would lower by its own default, and an interface an
    earlier entry of the group gave another decrement."""
    subifs = raw_iface.get("subinterfaces", {}).get("subinterface", [])
    count = 0
    given: dict[tuple[int, str], int] = {}
    for family in ("ipv4", "ipv6"):
        for addr in _addresses_of(subifs, family):
            for raw in addr.get("vrrp", []):
                decrement = raw.get("priority-decrement", 0)
                names = raw["track-interface"]
                gid = raw["virtual-router-id"]
                another = [
                    name
                    for name in names
                    if given.setdefault((gid, name), decrement) != decrement
                ]
                if (
                    raw.get("preempt-delay", 0)
                    or raw.get("accept-mode", False)
                    or bool(decrement) != bool(names)
                    or another
                    or raw.get("unread", False)
                    or any(
                        _virtual_address(text, family) is None
                        for text in raw["virtual-address"]
                    )
                ):
                    count += 1
    return count


def _said(parent: ET.Element, why: str, where: str) -> None:
    """Append a ``review:`` XML comment that says *why* to *parent*, and
    say it as a warning of the job (:func:`~netcanon.migration._said.review`)."""
    from ..._comments import comment_text
    from ..._said import review

    text = "review: " + review(why, where)
    comment = ET.Comment(f" {comment_text(text, 'xml')} ")
    parent.append(comment)
    # Three levels down, or deeper.
    _count(comment, 3)


def _serving(addresses: list[tuple[Any, ET.Element]], vip: str) -> ET.Element | None:
    """The element of the address among *addresses* (``(record,
    element)`` pairs) whose subnet holds *vip*, else of the first
    primary address, else of the first; None where there is none."""
    import ipaddress

    if not addresses:
        return None
    try:
        target = ipaddress.ip_address(vip)
    except ValueError:
        target = None
    for record, element in addresses:
        try:
            network = ipaddress.ip_interface(
                f"{record.ip}/{record.prefix_length}"
            ).network
        except ValueError:
            continue
        if target is not None and target.version == network.version and target in network:
            return element
    for record, element in addresses:
        if not getattr(record, "is_secondary", False):
            return element
    return addresses[0][1]


def _render_vrrp(
    iface: Any,
    iface_el: ET.Element,
    v4: list[tuple[Any, ET.Element]],
    v6: list[tuple[Any, ET.Element]],
) -> None:
    """Write the interface's VRRP groups under the addresses they serve
    (``openconfig-if-ip``: ``address/vrrp/vrrp-group``), and say in a
    ``review:`` comment what is not written.

    A group's IPv4 virtual addresses go under the IPv4 address whose
    subnet holds the first of them, its IPv6 ones under an IPv6 address
    alike, each entry with the group's priority, preemption, interval
    and tracked interfaces.  Not written, and said: a group of another
    protocol (HSRP, CARP: OpenConfig models VRRP only), an id outside
    1-255, virtual addresses of a family the interface has no address
    of, a priority outside 1-254 (OpenConfig's range: 255, the address
    owner, is the device's to take), an interval of more than 40
    seconds (4095 centiseconds), the tracking's decrement where it is
    not one for the group (:func:`_one_decrement`: OpenConfig holds one
    a group, and its default of 0 changes no priority), and
    a description, authentication or virtual MAC (``ip-vrrp-config``
    has no leaf for them).  ``accept-mode`` is not written: Cisco's
    IOS-XE deviations mark it not supported.
    """
    where = f"interface {iface.name}"
    vrrp_of: dict[int, ET.Element] = {}
    for group in iface.vrrp_groups:
        gid = group.group_id
        if group.mode != "vrrp":
            _said(iface_el, f"{group.mode} group {gid} is not written: the OpenConfig "
                  "model this codec writes has VRRP only", where)
            continue
        if not 1 <= gid <= 255:
            _said(iface_el, f"VRRP group {gid} is not written: a VRRP group id is 1-255",
                  where)
            continue
        placed = False
        for vips, addresses, family in (
            (group.virtual_ips, v4, "IPv4"),
            (group.virtual_ipv6s, v6, "IPv6"),
        ):
            if not vips:
                continue
            a_el = _serving(addresses, vips[0])
            if a_el is None:
                _said(iface_el, f"VRRP group {gid}: its {family} virtual addresses are "
                      f"not written, as the interface has no {family} address for "
                      "them to sit under", where)
                continue
            _vrrp_group_element(group, vips, a_el, vrrp_of)
            placed = True
        if not group.virtual_ips and not group.virtual_ipv6s:
            _said(iface_el, f"VRRP group {gid} is not written: it has no virtual "
                  "address", where)
            continue
        if not placed:
            continue
        if not 1 <= group.priority <= 254:
            _said(iface_el, f"VRRP group {gid}: priority {group.priority} is not "
                  "written (OpenConfig's range is 1-254), so the device's default "
                  "applies", where)
        if group.advertisement_interval * 100 > 4095:
            _said(iface_el, f"VRRP group {gid}: an advertisement interval of "
                  f"{group.advertisement_interval} seconds is not written "
                  "(OpenConfig's range is 1-4095 centiseconds)", where)
        if group.track_interfaces and _one_decrement(group) is None:
            _said(iface_el, f"VRRP group {gid}: its tracked interfaces are written "
                  f"with no priority-decrement ({_why_no_decrement(group)}, and "
                  "OpenConfig's default of 0 changes no priority); set it on "
                  "the device", where)
        unwritten = [
            what
            for what, value in (
                ("description", group.description),
                ("authentication", group.authentication),
                ("virtual MAC", group.virtual_mac),
            )
            if value
        ]
        if unwritten:
            _said(iface_el, f"VRRP group {gid}: its {', '.join(unwritten)} "
                  "is not written (OpenConfig's VRRP config has no leaf for it)",
                  where)


def _vrrp_group_element(
    group: Any, vips: list[str], a_el: ET.Element, vrrp_of: dict[int, ET.Element],
) -> None:
    """One ``vrrp-group`` of *group* with the virtual addresses *vips*,
    under the address element *a_el* (one ``vrrp`` container an
    address, kept in *vrrp_of*)."""
    vrrp_el = vrrp_of.get(id(a_el))
    if vrrp_el is None:
        vrrp_el = vrrp_of[id(a_el)] = ET.SubElement(a_el, f"{{{_NS_IP}}}vrrp")
    gid = str(group.group_id)
    g_el = ET.SubElement(vrrp_el, f"{{{_NS_IP}}}vrrp-group")
    ET.SubElement(g_el, f"{{{_NS_IP}}}virtual-router-id").text = gid
    c_el = ET.SubElement(g_el, f"{{{_NS_IP}}}config")
    ET.SubElement(c_el, f"{{{_NS_IP}}}virtual-router-id").text = gid
    _count(g_el, 9)
    for vip in vips:
        vip_el = ET.SubElement(c_el, f"{{{_NS_IP}}}virtual-address")
        vip_el.text = vip
        _count(vip_el, 11)
    if 1 <= group.priority <= 254:
        ET.SubElement(c_el, f"{{{_NS_IP}}}priority").text = str(group.priority)
    ET.SubElement(c_el, f"{{{_NS_IP}}}preempt").text = (
        "true" if group.preempt else "false"
    )
    if group.advertisement_interval >= 1 and group.advertisement_interval * 100 <= 4095:
        ET.SubElement(c_el, f"{{{_NS_IP}}}advertisement-interval").text = str(
            group.advertisement_interval * 100
        )
    if group.track_interfaces:
        t_el = ET.SubElement(g_el, f"{{{_NS_IP}}}interface-tracking")
        tc_el = ET.SubElement(t_el, f"{{{_NS_IP}}}config")
        for name in group.track_interfaces:
            track_el = ET.SubElement(tc_el, f"{{{_NS_IP}}}track-interface")
            track_el.text = name
            _count(track_el, 12)
        decrement = _one_decrement(group)
        if decrement is not None:
            ET.SubElement(tc_el, f"{{{_NS_IP}}}priority-decrement").text = str(decrement)
    _xml_text.settle(g_el, 9, _PREFIXES)


def _one_decrement(group: Any) -> int | None:
    """The one ``priority-decrement`` that says *group*'s tracking as
    the tree holds it, or None where there is none.

    OpenConfig's ``interface-tracking`` holds one decrement a group,
    0-254, and the tree one a tracked interface, 1-255: the group's
    tracking is said by one only where every interface it tracks has a
    decrement, and the same one, of at most 254."""
    values = {group.track_decrements.get(name) for name in group.track_interfaces}
    if len(values) != 1:
        return None
    (value,) = values
    return value if value is not None and value <= 254 else None


def _why_no_decrement(group: Any) -> str:
    """Why :func:`_one_decrement` gives *group* none, in words that
    show no value."""
    values = {group.track_decrements.get(name) for name in group.track_interfaces}
    if None in values:
        return "no decrement is held for one of them"
    if len(values) > 1:
        return "OpenConfig holds one decrement a group, and theirs differ"
    return "the decrement is outside OpenConfig's 0-254"


#: Match an ``Vlan<N>`` SVI interface name.  Cisco IOS-XE OpenConfig
#: models the SVI as a regular ``<interface>`` with
#: ``<type>ianaift:l2vlan</type>``; the VLAN id is encoded only in
#: the name suffix.  Mirrors the cisco_iosxe_cli sibling parser's
#: ``_SVI_NAME_RE``; kept independently here to avoid a cross-codec
#: import.
import re as _re  # noqa: E402

_SVI_NAME_RE = _re.compile(r"^Vlan(\d+)$", _re.IGNORECASE)


def _synthesize_vlans_from_svis(intent: CanonicalIntent) -> None:
    """Populate ``intent.vlans`` from ``Vlan<N>`` SVI CanonicalInterfaces.

    See module-level :meth:`CiscoIOSXECodec.parse` callsite for
    rationale.  Behaviour mirrors the same-named helper in the
    cisco_iosxe_cli sibling (``parse.py``):

    * SVI with no existing VLAN record -> create one with the SVI's
      IPs attached.
    * SVI with an existing VLAN record (matching id) -> merge the
      SVI's IPs in.
    """
    from ...canonical.intent import CanonicalVlan
    existing_by_id: dict[int, CanonicalVlan] = {
        v.id: v for v in intent.vlans
    }
    once = Uniques()
    for iface in intent.interfaces:
        m = _SVI_NAME_RE.match(iface.name)
        if not m:
            continue
        vid = int(m.group(1))
        existing = existing_by_id.get(vid)
        if existing is None:
            synthesised = CanonicalVlan(
                id=vid,
                # SVI description is a reasonable fallback for the VLAN
                # name when no top-level ``<vlans>`` stanza is present.
                name=iface.description,
                ipv4_addresses=list(iface.ipv4_addresses),
            )
            intent.vlans.append(synthesised)
            existing_by_id[vid] = synthesised
            continue
        for addr in iface.ipv4_addresses:
            once.add(existing.ipv4_addresses, addr, address_key)


def _walk(node: Any, prefix: str) -> Iterable[str]:
    """Yield schema xpaths under *prefix*.

    OpenConfig schema paths contain no list-key predicates — matching
    what's declared in the capability matrix — so a list named
    ``/interfaces/interface/*`` yields a SINGLE path per leaf
    regardless of how many interfaces are present.  Callers that need
    occurrence counts get them via iteration order (e.g. three
    interfaces each with a description yield the same path 3 times).
    """
    if isinstance(node, dict):
        for key, val in node.items():
            child_path = f"{prefix}/{key}"
            if key in _LIST_WRAPPERS and isinstance(val, dict):
                # e.g. "interfaces": {"interface": [...]}
                inner_key = _LIST_WRAPPERS[key]
                items = val.get(inner_key, [])
                if not isinstance(items, list):
                    continue
                for item in items:
                    yield from _walk(item, child_path + f"/{inner_key}")
            elif isinstance(val, (dict, list)):
                yield from _walk(val, child_path)
            else:
                yield child_path
    elif isinstance(node, list):
        # Bare list (shouldn't happen under the canonical tree, but be
        # defensive for forward-compatibility).
        for item in node:
            yield from _walk(item, prefix)
