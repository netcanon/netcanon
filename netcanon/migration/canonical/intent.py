"""
Canonical Intent Dict — the shared tree shape for cross-vendor translation.

Every codec's ``parse()`` emits this shape; every codec's ``render()``
consumes it.  This module defines the schema as pydantic models so the
shape is documented, validated, and JSON-serialisable.

Design principles (from vendor-config-research.txt):

1.  **VLAN-centric membership.**  VLANs carry their port lists (tagged /
    untagged), NOT the other way around.  Aruba AOS-S and OPNsense work
    this way natively; Cisco's per-interface ``switchport`` assignment
    gets transposed on parse.

2.  **Opaque interface IDs.**  Each vendor uses a different naming scheme
    (``GigabitEthernet0/0/0``, ``port1``, ``em0``, ``ether1``, ``1``).
    The canonical dict stores the vendor-native name as-is; mapping
    between naming schemes is the ``rename_interfaces`` transform's job.

3.  **Tier-tagged sections.**  Each top-level section declares its
    translation tier (1 = auto-translatable, 2 = needs-review,
    3 = informational-only).  The pipeline uses this to drive the
    validation report and the UI's "MANUAL REVIEW REQUIRED" banner.

4.  **Lossless round-trip within a vendor.**  ``parse(render(tree)) == tree``
    for the supported subset.  Cross-vendor translation is inherently
    lossy (different feature sets); the canonical dict preserves
    everything the source had so the loss is visible in the report,
    not hidden.

Scope (Tier 1 — auto-translatable):
    hostname, domain, dns_servers, ntp_servers, timezone, syslog_servers,
    interfaces (name, description, enabled, ipv4 + ipv6 addresses, vrf
    binding), vlans (id, name, port membership), static_routes.

Scope (Tier 2 — auto-translate with review banner):
    dhcp_servers, snmp, lags, local_users, radius_servers, vxlan_vnis,
    evpn_type5_routes, routing_instances.

Scope (Tier 3 — parse for display, never auto-render):
    firewall_rules, nat_rules, vpn, routing_protocols (informational).
    Per-codec parsers ALSO surface a ``dropped_tier3_sections`` list on
    :class:`CanonicalIntent` — best-effort heuristic detection of
    Tier-3 stanza headers in the source bytes (see
    :mod:`netcanon.migration._tier3_detection`).  This is a notification
    surface only: the migrate page renders it as a "detected but not
    translated" banner so operators see what was silently dropped.  It
    is NEVER read by render-side code or any transform.

Schema extensions (ship-before-wire):
    ``vxlan_vnis`` and ``evpn_type5_routes`` are top-level Tier 2 lists
    added to support EVPN-VXLAN fabric migrations (Arista ↔ NX-OS ↔
    Junos).  ``routing_instances`` + :attr:`CanonicalInterface.vrf`
    are the cross-vendor VRF primitive (Junos ``routing-instances``,
    Cisco ``vrf definition``, Arista ``vrf instance``).  Shipped
    schema-first; the codecs that have wired these up now populate them
    (e.g. cisco_nxos, cisco_iosxr, arista_eos, juniper_junos), while
    codecs without the wire-up still list them under ``unsupported`` in
    their :class:`CapabilityMatrix` — so the UI's Unsupported-path
    banner surfaces the gap on those targets.

Schema extensions (wire-through in same commit as schema):
    :class:`CanonicalSNMPv3User` + :attr:`CanonicalSNMP.v3_users`
    — the SNMPv3 User-based Security Model surface.  Wired on every
    bidirectional codec that has a documented v3 grammar (Arista
    EOS, Aruba AOS-S, FortiGate, MikroTik RouterOS, Juniper Junos)
    as well as the Cisco IOS-XE CLI codec, whose v3-user surface is
    parse-only (parsed, not yet rendered) though the codec itself is
    bidirectional.  The v3 users of OPNsense's SNMP plugin are not in
    scope; its capability matrix lists ``/snmp/v3-user`` as
    unsupported.  Rename surface (fifth per-pane category) lives
    in :mod:`netcanon.migration.canonical.snmpv3_user_names`.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, PrivateAttr, field_validator, model_validator

from ..limits import charge

# ---------------------------------------------------------------------------
# Tier 1 — auto-translatable
# ---------------------------------------------------------------------------


class CanonicalIPv4Address(BaseModel):
    """A single IPv4 address + prefix on an interface (Tier 1 — auto-translatable IP primitive).

    Attributes:
        ip: Dotted-quad form (e.g. ``"10.1.1.1"``).
        prefix_length: Subnet prefix length (0-32).
        is_secondary: True if this address is a secondary (additional)
            address on the interface rather than the primary.  In a
            tree a parser made, the FIRST address of an interface or
            of a VLAN is the primary one and every other is marked,
            also where the platform states them as equals (Junos,
            RouterOS, VyOS, AOS-S): ``CodecBase.parse`` brings the
            tree to that form (``_primary_address.py``).
        virtual_gateway_address: Anycast-gateway virtual IP companion
            to this address.  Junos ``family inet address X/M
            virtual-gateway-address Y`` and Arista ``ip
            virtual-router address Y`` populate this with ``Y``;
            Arista ``ip address virtual X/M``, an NX-OS SVI under
            ``fabric forwarding mode anycast-gateway``, an IOS-XE one
            with the fabric's ``mac-address`` and a Junos ``irb`` unit
            with its ``mac`` mirror the address into this field
            (``X == virtual_gateway_address``).
            A record with a gateway has an address: a blank ``ip``
            here is a line with no address in it on every target.
            Empty string means no anycast companion.  Wired in v0.2.0
            (Wave B/C): Arista VARP, Cisco IOS-XE CLI, and Junos declare
            this xpath ``supported`` and populate it; codecs without an
            anycast grammar declare it ``unsupported``.  Anycast is a sibling concept to VRRP
            (:class:`CanonicalVRRPGroup`) and lives on the address
            record because it is a property of the IP, not a
            router-group election — see ``docs/v0.2.0-planning/``
            for the design rationale.
        virtual_gateway_mac: Optional MAC override for the anycast
            gateway.  Junos per-unit ``virtual-gateway-v4-mac``
            populates this; system-wide MAC overrides (Arista
            ``ip virtual-router mac-address``, NX-OS
            ``fabric forwarding anycast-gateway-mac``) cascade into
            every address record on parse and hoist back to the
            top-level :attr:`CanonicalIntent.anycast_gateway_mac` on
            render.  Empty string means "use vendor default".
    """

    ip: str
    prefix_length: int = Field(ge=0, le=32)
    is_secondary: bool = False
    virtual_gateway_address: str = ""
    virtual_gateway_mac: str = ""


class CanonicalIPv6Address(BaseModel):
    """Single IPv6 address declaration on a CanonicalInterface (Tier 1 — auto-translatable IP primitive).

    Mirrors the :class:`CanonicalIPv4Address` shape; differs only in
    the address type (RFC 4291 colon-hex form rather than dotted-quad)
    and the optional ``scope`` discriminator that distinguishes
    global / link-local addresses on the wire.

    Attributes:
        ip: Address in RFC 4291 colon-hex form (e.g.
            ``"2001:db8::1"``, ``"fe80::1"``).  No prefix-length
            suffix here; that lives on ``prefix_length``.
        prefix_length: Subnet prefix length (0-128).
        scope: Address scope discriminator.  ``"global"`` (the
            default) for routable addresses; ``"link-local"`` for
            ``fe80::/10`` addresses that must not leave the
            attached link.  Vendors emit link-local explicitly via
            different keywords (Cisco / Arista ``link-local``,
            Junos ``family inet6 address X/Y`` then auto-detect by
            prefix); the canonical model normalises to this enum.
        is_secondary: True if this address is a secondary address
            (Cisco / Arista trailer; Junos multi-address per unit).
            See :attr:`CanonicalIPv4Address.is_secondary`.
        virtual_gateway_address: IPv6 anycast-gateway companion.
            Junos ``family inet6 address X/M virtual-gateway-
            address Y`` populates this.  Empty string = no anycast
            companion.  Ship-before-wire (v0.2.0).  See
            :attr:`CanonicalIPv4Address.virtual_gateway_address`.
        virtual_gateway_mac: Optional MAC override; Junos per-unit
            ``virtual-gateway-v6-mac`` populates this.  See
            :attr:`CanonicalIPv4Address.virtual_gateway_mac`.
    """

    ip: str
    prefix_length: int = Field(ge=0, le=128)
    scope: str = "global"  # 'global' | 'link-local'
    is_secondary: bool = False
    virtual_gateway_address: str = ""
    virtual_gateway_mac: str = ""


class CanonicalInterface(BaseModel):
    """A network interface — physical, VLAN SVI, LAG, loopback, tunnel.

    Tier 1 — auto-translatable cross-vendor primitive.

    Each record is counted as it is made (``model_post_init``): an
    interface is the heaviest thing one short line of a config makes,
    every parser makes them in many places, a renderer makes one for
    a port that only a VLAN names, and this is the one place they all
    pass.  The count is held to the ``interfaces`` limit of
    :mod:`netcanon.migration.limits` while a parse or a render is in
    progress, and is nothing outside one.  A copy is not counted.

    Attributes:
        name: Vendor-native name (opaque).  For renamed MikroTik ports
            this is the renamed name (e.g. ``"Access Point"``), not the
            factory default (``ether2``).
        default_name: MikroTik factory default-name (``ether1``,
            ``sfp-sfpplus1``) — used by the renderer to emit the
            ``set [ find default-name=X ]`` lookup.  Empty for vendors
            / interface types where the concept doesn't apply.
        zone_key: The key an OPNsense config assigns the interface
            under (``wan``, ``lan``, ``opt3``: the tag of its element
            in ``<interfaces>``), which every rule and service of the
            config names it by.  Used by the OPNsense renderer to
            write the zone under the same key; empty for a tree of
            another vendor, which has no such key.
        description: Free-text interface description.
        enabled: ``True`` if the interface is administratively up.
        interface_type: IANA-ifType discriminator (e.g.
            ``"ethernetCsmacd"``, ``"softwareLoopback"``).
        mtu: Interface MTU in bytes, counting the PAYLOAD: the
            largest IP packet the interface carries, with no Ethernet
            header, tag or FCS (IOS-XE ``mtu 1500``, Junos ``mtu
            1514``).  A codec whose platform counts more converts at
            its edge (``MTU_BEYOND_THE_PAYLOAD`` in
            ``codecs/_helpers.py``).  ``None`` = use vendor default.
        ip_mtu: The largest IPv4 packet the interface sends, where it
            is not the payload ``mtu`` says: IOS-XE and AOS-CX ``ip
            mtu``, IOS XR ``ipv4 mtu``, Junos ``family inet mtu``.  It
            counts the IP packet, its header included, on every
            platform.  ``None`` = the payload (``mtu``, or the
            platform's default where that is ``None``); a parser
            leaves it ``None`` where the config states the payload
            itself, and fills it where its platform's IP MTU is a
            setting of its own that the config does not state
            (``IP_MTU_THAT_IS_NOT_STATED`` in ``codecs/_helpers.py``).
        ipv6_mtu: The largest IPv6 packet the interface sends, its
            header included, where it is not the payload ``mtu`` says:
            IOS-XE and IOS XR ``ipv6 mtu``, Junos ``family inet6 mtu``.
            ``None`` = the payload; a parser leaves it ``None`` where
            the config states none, or states the payload itself
            (``ipv6_mtu_read`` in ``codecs/_helpers.py``).
        ipv4_addresses: IPv4 address records on this interface.
        ipv6_addresses: IPv6 address records on this interface.
        switchport_mode: Switchport state.  ``"access"`` | ``"trunk"`` |
            ``"dot1q-tunnel"`` (a Q-in-Q port, whose ``access_vlan`` is
            its outer VLAN) | ``"dynamic auto"`` | ``"dynamic
            desirable"`` (a port that negotiates whether it is a trunk)
            | ``None`` (means "not a switchport" — routed port).  An
            IOS-XE or NX-OS parser keeps the first word of a mode the
            tree does not hold (``private-vlan``), which no renderer
            writes (``codecs/_helpers.py``, ``SWITCHPORT_MODES``).
        access_vlan: VLAN ID for an L2 access-mode switchport.  This is
            the layer-2 access-port membership — NOT the 802.1Q tag on a
            routed sub-interface (see ``dot1q_vlan``).  ``switchport_mode``
            is ``"access"`` when this is meaningful.
        dot1q_vlan: 802.1Q VLAN tag on a ROUTED (layer-3) sub-interface —
            the vendor-neutral form of Cisco ``encapsulation dot1Q N``,
            Junos ``unit N vlan-id N``, Arista ``encapsulation dot1q vlan
            N``.  Distinct from ``access_vlan``: this interface routes
            tagged traffic (carries an IP), it is not an L2 access port.
            ``None`` = untagged / not a tagged routed sub-interface.
            Kept separate so a routed sub-interface never mis-renders as
            ``switchport access vlan N`` on a switchport-centric target
            (GAP 7).
        dot1q_inner_vlan: The inner 802.1Q tag of a routed
            sub-interface that matches two (Q-in-Q): the tag inside
            the outer one, which is ``dot1q_vlan``.  Cisco
            ``encapsulation dot1Q <outer> second-dot1q <inner>``,
            Arista ``encapsulation dot1q vlan <outer> inner <inner>``,
            Junos ``vlan-tags outer <outer> inner <inner>``.  Both
            tags are 802.1Q tags (TPID 0x8100): an 802.1ad service
            tag (VyOS ``vif-s``, IOS XR ``dot1ad``, a Junos TPID of
            ``0x88a8``) is not this field.  ``None`` = one tag, or
            none.  Never set without ``dot1q_vlan``.  A statement
            that matches more than one inner tag (``any``, a range,
            a list) has no form here: the parser leaves such a
            sub-interface out, with a row of
            ``dropped_tier3_sections``, rather than keep its first
            value.
        dot1q_native: ``True`` on the routed sub-interface that also
            takes the UNTAGGED frames that arrive on its port.  Cisco
            IOS-XE ``encapsulation dot1Q <tag> native`` ("To make a
            subinterface the default handler of untagged packets
            coming to the port, use this keyword", Cisco, Catalyst
            9400 VLAN Configuration Guide, "Configuring Layer 3
            Subinterfaces"); Junos ``native-vlan-id <tag>`` on a
            device whose units carry tags, with the unit of ``vlan-id
            <tag>`` ("The logical interface on which untagged packets
            are to be received must be configured with the same
            native VLAN ID", Juniper, "Configuring Tagged Interface
            with multiple tagged vlans and native vlan").  What such
            a sub-interface SENDS untagged is not established.  Only
            with ``dot1q_vlan`` and without ``dot1q_inner_vlan``, on
            one sub-interface of a port at most.  It is not
            ``trunk_native_vlan``, which is a switchport's: held
            there, a routed port's native VLAN was written onto
            IOS-XE as ``switchport trunk native vlan`` and dropped by
            other targets with nothing said.
        trunk_allowed_vlans: VLAN IDs allowed on trunk.  On a trunk
            the list means what it says: ``[]`` is NO VLAN, every id
            (1-4094) is EVERY VLAN, and any other list is the list.
            There is no value for "not stated": the parser knows its
            platform and puts what the platform does with a trunk
            that states no list (``TRUNK_THAT_STATES_NO_LIST`` in
            ``codecs/_helpers.py``), and a renderer writes its
            target's form for each of the three.  The list is what
            the trunk CARRIES, its native VLAN among them: a native
            VLAN the list does not hold is stated and not carried.
            A platform whose text states the untagged VLAN beside
            its list -- OS10's access VLAN of a trunk, AOS-S's
            ``untagged`` -- has that VLAN put into the list by its
            parser and taken out again by its renderer
            (``NATIVE_VLAN_AND_THE_LIST`` in ``codecs/_helpers.py``).
            On a port that NEGOTIATES a trunk (IOS-XE ``dynamic
            auto`` and ``dynamic desirable``) it is what the port
            carries once it is one, and means what it means on a
            trunk (``its_list_is_a_trunks`` in
            ``canonical/transforms.py``).  On a port in another mode,
            or in none, it is a list stated for later, or empty.
        trunk_native_vlan: Native (untagged) VLAN ID on trunk: which
            of the VLANs of ``trunk_allowed_vlans`` goes without a
            tag.  In a tree a parser made, ``None`` says the port
            carries NO VLAN untagged, as far as its platform's text
            AND its platform's default go: a parser whose platform
            gives a trunk a native VLAN when it states none puts
            that VLAN here, for a port that says it is a trunk and
            whose list holds it
            (``TRUNK_THAT_STATES_NO_NATIVE`` in
            ``codecs/_helpers.py``).  There is no value for "not
            stated".  A native VLAN is carried only where the list
            holds it, so a trunk's untagged VLAN is read with
            ``trunk_untagged_vlan`` (``canonical/transforms.py``),
            never from this field alone.  A routed port's untagged
            frames are not this field: see ``dot1q_native``.
        voice_vlan: Voice VLAN ID for IP phone traffic.
        lag_member_of: LAG / port-channel name if this interface is
            bundled, otherwise ``None``.
        vlan_parent: The interface a VLAN interface rides on, where the
            config states it apart from the VLAN interface's name --
            RouterOS ``/interface vlan add interface=bridge
            name=mgmtvlan11 vlan-id=11``.  ``None`` where the config
            does not state one, and where the name itself says it
            (``GigabitEthernet0/1.100``, ``ge-0/0/1.100``).  A
            reference to another interface: the port-name sweep
            renames it with that interface, and clears it where that
            interface is dropped.  A renderer that has to name a
            parent and finds none here chooses one itself.
        dhcp_client: ``True`` if the interface acquires its IPv4 via
            DHCP rather than static configuration.
        dhcp_client_v6: IPv6 dynamic-address mode.  ``""`` = static /
            unset; otherwise one of:

            * ``"dhcp6"`` — stateful DHCPv6
            * ``"slaac"`` — router-advert autoconfiguration
            * ``"track6"`` — OPNsense ``track interface``
            * ``"6rd"`` — RFC 5969 6rd tunnel
            * ``"6to4"`` — RFC 3056 6to4 tunnel

            OPNsense surfaces every value via ``<ipaddrv6>``; Cisco
            IOS-XE / Arista EOS populate ``"dhcp6"`` from ``ipv6
            address dhcp`` and ``"slaac"`` from ``ipv6 address
            autoconfig``; Junos populates ``"dhcp6"`` from ``family
            inet6 dhcpv6-client`` and ``"slaac"`` from its
            ``client-type autoconfig``; FortiGate populates ``"dhcp6"``
            from ``set ip6-mode dhcp`` and ``"slaac"`` from ``set
            autoconf enable``; VyOS populates ``"dhcp6"`` from
            ``address dhcpv6`` and ``"slaac"`` from ``ipv6 address
            autoconf``.  String literal (not enum) to keep the
            schema simple and round-trip-safe; valid values are
            documented here.
        tunnel_type: Tunnel encapsulation discriminator for vendor-
            specific tunnel sub-types.  ``""`` = unset (renderers
            fall back to a sensible default, typically GRE);
            otherwise one of:

            * ``"gre"`` — RFC 2784 GRE
            * ``"eoip"`` — MikroTik Ethernet-over-IP
            * ``"ipip"`` — RFC 2003 IP-in-IP
            * ``"ipsec"`` — transport-mode IPsec tunnel
            * ``"vxlan"`` — RFC 7348

            Disambiguates which RouterOS section the MikroTik render
            emits (``/interface gre`` vs ``/interface eoip`` vs
            ``/interface ipip``); Cisco IOS-XE / Arista populate
            from ``tunnel mode {gre ip|ipip|ipsec|vxlan}``; Junos
            populates from interface-name prefix (``gr-`` → gre,
            ``ip-`` → ipip, ``st0`` → ipsec).  Only meaningful when
            ``interface_type == 'ianaift:tunnel'``.
        tunnel_source_address: The address a tunnel's packets leave
            from, where the config states one (IOS-XE ``tunnel source
            192.0.2.1``).  ``""`` = not stated.  An address and never a
            word of the config: a keyword in its place (IOS-XE
            ``tunnel source dynamic``) is not read into it, and the
            parser says the line in ``dropped_tier3_sections``.
        tunnel_source_interface: The interface whose address a
            tunnel's packets leave from, where the config states an
            interface (IOS-XE ``tunnel source Loopback0``).  A port
            name: the port translator moves it with the port it names,
            and a drop of that port clears it and says so.  A tunnel
            has one source, so at most one of the two source fields is
            set.
        tunnel_destination: The far end of a tunnel: an address, or a
            host name on a platform that takes one (IOS-XE ``tunnel
            destination {host-name | ip-address | ipv6-address}``).
            ``""`` = not stated.  A codec that writes a tunnel without
            its ends, or writes no tunnel, declares the three paths
            unsupported: a tunnel with no destination carries nothing.
        vrf: VRF / routing-instance membership; empty = global /
            default VRF.  Matches a
            :attr:`CanonicalRoutingInstance.name` declared at the
            top level.
        kind: Logical role override.  ``""`` (default) means "infer
            from name via the codec's ``classify_port_name``"; any
            other value (matches :data:`PortKind`) overrides the
            inferred kind during cross-vendor port-name translation.
            Used when the source vendor encodes the role in CONTEXT
            rather than in the interface name — e.g. Cisco IOS-XE
            ``GigabitEthernet0/0`` with ``vrf forwarding Mgmt-vrf``
            is semantically a mgmt port, but the name alone
            classifies as ``physical``.  The parser sets
            ``kind="mgmt"`` so the rename mesh can cascade to every
            target's existing kind=mgmt handling (Aruba ``oobm``
            block, Junos management VRF, etc).
        hardware_switch_member: ``True`` on a port the source
            config lists as a port of a hardware switch -- a
            port switched in silicon with the others, with no
            address of its own (FortiOS ``config system
            virtual-switch``).  Read from that listing, never
            from the port's name.  A hint for the port
            translator, which says beside such a port's new
            name that the membership does not go with it; no
            renderer writes it, and no other codec reads it.
        vrrp_groups: Ship-before-wire (v0.2.0).  Classic FHRP
            redundancy groups (VRRP / HSRP / CARP) on this
            interface.  Anycast-gateway is NOT here — it lives on
            :attr:`CanonicalIPv4Address.virtual_gateway_address`
            (anycast is an IP property, not a router-group
            election).  See :class:`CanonicalVRRPGroup` for full
            grammar / cross-vendor mapping.  Codecs without per-
            codec wire-up still declare ``/interfaces/interface/
            vrrp-groups/group`` as ``unsupported`` in their
            CapabilityMatrix.
    """

    name: str
    default_name: str = ""
    zone_key: str = ""
    description: str = ""
    enabled: bool = True
    interface_type: str = ""
    mtu: int | None = None
    ip_mtu: int | None = None
    ipv6_mtu: int | None = None
    ipv4_addresses: list[CanonicalIPv4Address] = Field(default_factory=list)
    ipv6_addresses: list[CanonicalIPv6Address] = Field(default_factory=list)
    switchport_mode: str | None = None
    access_vlan: int | None = None
    dot1q_vlan: int | None = None
    dot1q_inner_vlan: int | None = None
    dot1q_native: bool = False
    trunk_allowed_vlans: list[int] = Field(default_factory=list)
    trunk_native_vlan: int | None = None
    voice_vlan: int | None = None
    lag_member_of: str | None = None
    vlan_parent: str | None = None
    dhcp_client: bool = False
    dhcp_client_v6: str = ""
    tunnel_type: str = ""
    tunnel_source_address: str = ""
    tunnel_source_interface: str = ""
    tunnel_destination: str = ""
    vrf: str = ""
    kind: str = ""
    hardware_switch_member: bool = False
    vrrp_groups: list[CanonicalVRRPGroup] = Field(default_factory=list)
    #: The VLAN this interface is the routed interface of, where the
    #: port translator has read it from the source config.  Its name
    #: says it on most platforms (``Vlan10``) and no longer does once
    #: an entry of the port map has given it another; a renderer asks
    #: :func:`~netcanon.migration.canonical.transforms.its_vlan`, which
    #: asks here first.  A note for the renderers, in no answer of the
    #: API.
    _of_vlan: int | None = PrivateAttr(default=None)
    #: The ``set alias`` of a FortiOS interface whose ``set description``
    #: is the description here, ``""`` where it states no alias, and
    #: ``None`` on any other interface.  For the FortiOS renderer, the
    #: one that writes both lines.  What walks the fields of the tree
    #: does not see it: the renderer writes it on one line itself, and
    #: the sanitiser empties it.  In no answer of the API.
    _alias: str | None = PrivateAttr(default=None)
    #: Whether the source says that the port is routed (``no
    #: switchport`` on IOS-XE, EOS, NX-OS and OS10, a unit 0 of ``family
    #: inet`` or ``inet6`` on Junos): it is in no VLAN,
    #: which on a port with no address nothing else in the tree says.
    #: Set as well for a port whose address the parser leaves out,
    #: borrowed or made by the device (:func:`~netcanon.migration.codecs.
    #: _made_addresses.stay_routed`).
    #: Never set for a port in a switchport mode or for a member of a
    #: LAG (:meth:`.._helpers.TrunksByName.settle`).  A renderer asks
    #: :func:`~netcanon.migration.codecs._routed_ports.said_routed`.
    #: A note for the renderers, in no answer of the API.
    _no_switchport: bool = PrivateAttr(default=False)
    #: Whether the source's own name for the interface is one of no port:
    #: a VLAN interface, a loopback, a management port, a tunnel.  Noted
    #: by the pipeline before any map, since not every target's classifier
    #: reads the name it is given (AOS-S ``oobm``, an operator's word), and
    #: only where the interface states a switched and a routed port.
    #: In no answer of the API.
    _no_port: bool = PrivateAttr(default=False)
    #: Whether ``_no_switchport`` rests on an address that was left out and
    #: not on a line of the source.  An IOS-XE config goes back to
    #: IOS-XE with the lines it has: a router takes no ``no switchport``.
    #: A note for the renderers, in no answer of the API.
    _routed_by_its_address: bool = PrivateAttr(default=False)
    #: Whether ``vrf`` is where the source's platform keeps its management
    #: port, and no line of the config names it (AOS-CX ``mgmt``).  A
    #: renderer that writes the port in its own platform's VRF then has
    #: nothing to say of the name.
    #: A note for the renderers, in no answer of the API.
    _vrf_unstated: bool = PrivateAttr(default=False)
    #: Whether a line of the config names the global table for this port
    #: (``vrf attach default``).  ``vrf`` is empty then, as it is with no
    #: such line: the two are one for every port but the management port
    #: of AOS-CX and NX-OS, which with no line is in a VRF of its own.
    #: Only the renderers of those two read it, for that port.
    #: A note for the renderers, in no answer of the API.
    _named_global: bool = PrivateAttr(default=False)
    #: The name the source gives this port, where a statement of it may
    #: move the port to another routing table and it is not known whether
    #: it does (Junos ``me0`` and ``vme`` under ``system
    #: management-instance``); empty otherwise.  The pipeline makes a row
    #: of it (:mod:`netcanon.migration.codecs.juniper_junos.management_instance`).
    #: A note for the pipeline, in no answer of the API.
    _maybe_in_management_instance: str = PrivateAttr(default="")

    def model_post_init(self, context: Any, /) -> None:
        charge("interfaces", 1, self.__dict__.get("name", ""))


class CanonicalVlan(BaseModel):
    """A VLAN definition with membership (Tier 1 — auto-translatable L2 primitive).

    Membership is VLAN-centric (which ports are in this VLAN) per the
    canonical convention — see module docstring.
    """

    id: int = Field(ge=1, le=4094)
    name: str = ""
    description: str = ""
    # Port lists use vendor-native interface names (opaque strings).
    tagged_ports: list[str] = Field(default_factory=list)
    untagged_ports: list[str] = Field(default_factory=list)
    # SVI addressing (the VLAN interface's L3 config).
    ipv4_addresses: list[CanonicalIPv4Address] = Field(default_factory=list)
    #: The source has the VLAN out of service: ``state suspend`` (EOS,
    #: IOS-XE, NX-OS) and ``shutdown`` (AOS-CX, IOS-XE, NX-OS) in its own
    #: stanza, two settings of which neither lifts the other.  Notes for
    #: the renderers, in no answer of the API
    #: (:mod:`netcanon.migration.codecs._vlan_service`).
    _suspended: bool = PrivateAttr(default=False)
    _shut: bool = PrivateAttr(default=False)
    #: A VLAN map moved it here: the source has no VLAN of this id, or
    #: another one, so its lines are not known to stand for this id.
    _renumbered: bool = PrivateAttr(default=False)


#: The interface the tree names as the next hop of a route that
#: discards what it matches, sending nothing back: the name IOS-XE,
#: NX-OS, EOS and IOS XR give it.  Every other parser reads its own
#: silent form into it (AOS-S and VyOS ``blackhole``, AOS-CX
#: ``nullroute``, FortiOS ``set blackhole enable``, RouterOS
#: ``blackhole``, OS10 ``interface null 0``, Junos ``discard``), and
#: every renderer writes its own form for it
#: (:attr:`CanonicalStaticRoute.discards`).  A form that answers with
#: an ICMP error (``reject``, ``unreachable``, ``prohibit``) is not
#: this route, and is left out with a row where it is read.
DISCARD_HOP = "Null0"
#: The spellings of :data:`DISCARD_HOP` a config may hold: any letter
#: case, and a space before the number.
_DISCARD_HOP_RE = re.compile(r"null[ \t]*0", re.IGNORECASE)


def is_discard_hop(name: str) -> bool:
    """Whether *name* is :data:`DISCARD_HOP`, in any of its spellings."""
    return bool(_DISCARD_HOP_RE.fullmatch(name))


class CanonicalStaticRoute(BaseModel):
    """A single static route entry (Tier 1 — auto-translatable routing primitive).

    Attributes:
        destination: CIDR notation: "10.0.0.0/24" or "0.0.0.0/0".
        gateway: Next-hop IP; empty for a route out of an interface
            alone, the route that discards included.
        interface: Outgoing interface name (vendor-native).  With no
            gateway, :data:`DISCARD_HOP` is the route that discards
            (:attr:`discards`), whatever the source's word for it.
        metric: Administrative distance / metric.
        description: Operator-supplied description (Cisco ``ip route
            ... name X``, Junos ``static route ... description X``).
        vrf: VRF / routing-instance the route belongs to.  Empty
            string = global routing table (the common case).
            Populated by codecs that emit per-VRF static routes
            (Cisco IOS-XE ``ip route vrf <NAME> ...``, Junos
            ``set routing-instances <NAME> routing-options static
            route ...``, NX-OS ``vrf context <NAME> / ip route
            ...``).  Ship-before-wire (v0.2.0) — codecs without the
            wire-up still emit all routes with ``vrf=""`` and
            declare the per-VRF surface ``unsupported`` in their
            capability matrix until updated.  Adding this field
            also closes the existing IOS-XE ``/routing-instances/
            instance`` lossy declaration's per-VRF-static-route
            sub-surface.
    """

    destination: str
    gateway: str = ""
    interface: str = ""
    metric: int = 0
    description: str = ""
    vrf: str = ""

    @property
    def discards(self) -> bool:
        """Whether this is the route that discards: out of
        :data:`DISCARD_HOP`, in any of its spellings, with no gateway.
        A renderer writes its target's silent form for it, never an
        interface called ``Null0`` (written so onto AOS-CX, OS10,
        FortiOS and RouterOS up to 0.8.2, none of which has one)."""
        return not self.gateway and is_discard_hop(self.interface)


# ---------------------------------------------------------------------------
# Tier 2 — auto-translate with review banner
# ---------------------------------------------------------------------------


class CanonicalDHCPRange(BaseModel):
    """A run of addresses a DHCP pool hands out beside its first
    (:attr:`CanonicalDHCPPool.more_ranges`).

    Attributes:
        start_ip: The first address of the run.
        end_ip: The last.
    """

    start_ip: str = ""
    end_ip: str = ""


class CanonicalDHCPPool(BaseModel):
    """A DHCP server pool (Tier 2 — translate-with-review; cross-vendor option grammar diverges).

    Attributes:
        interface: Interface serving this pool.
        network: Subnet served, in CIDR form (e.g.
            ``"192.168.10.0/24"``).
        start_ip: First IP in the dynamic range.
        end_ip: Last IP in the dynamic range.
        gateway: Default gateway advertised to clients.
        dns_servers: DNS resolvers advertised to clients.
        lease_time: Lease duration in seconds (default 86400 = 1 day).
        domain_name: DNS search domain advertised to clients.
        more_ranges: The runs the pool hands out beside
            ``start_ip``-``end_ip``, each stating both ends, in address
            order, none meeting another or that run.  A pool can hand
            out several runs (an IOS-XE pool with an exclusion in the
            middle of its network, Junos or FortiOS ranges, a RouterOS
            ``ranges=`` of several).  Such a pool holds its largest run
            in ``start_ip``-``end_ip``, so that a target that takes one
            run is given the largest, and the others here.  Empty for a
            pool of one run, or of none.  Walked as
            ``/dhcp-servers/pool/more-ranges``; a renderer that writes
            one run declares that path unsupported, which holds the job.
    """

    interface: str = ""
    network: str = ""
    start_ip: str = ""
    end_ip: str = ""
    gateway: str = ""
    dns_servers: list[str] = Field(default_factory=list)
    lease_time: int = 86400
    domain_name: str = ""
    more_ranges: list[CanonicalDHCPRange] = Field(default_factory=list)
    #: The name a Junos config gives the pool, by which the renderer
    #: finds it in the lines of a configuration group that it writes
    #: back (:mod:`~netcanon.migration.codecs.juniper_junos.
    #: pools_in_groups`).  ``""`` for a pool of any other platform.
    #: A note for that renderer, in no answer of the API.
    _name: str = PrivateAttr(default="")
    #: Whether a Junos config itself has the pool on an interface whose
    #: primary address is in another network
    #: (:func:`~netcanon.migration.codecs.juniper_junos.dhcp_pools.
    #: note_what_is_not_of_the_primary`).  A note likewise.
    _beside_the_primary: bool = PrivateAttr(default=False)


class CanonicalSNMPv3User(BaseModel):
    """An SNMPv3 User-based Security Model (USM) user.

    Tier 2 — translate-with-review; per-vendor hash + key grammar diverges.

    The v3 identity unit — where SNMPv1/v2c identity is a shared
    community string, v3 identity is a named user with per-user
    authentication + privacy keys.  Vendors diverge on grammar but
    converge on the same USM surface:

    * Cisco IOS / IOS-XE CLI / Arista EOS:
      ``snmp-server user <name> <group> v3 auth {md5|sha} <pass>
      priv {des|aes {128|192|256} | 3des} <pass>``
    * Aruba AOS-S:
      ``snmpv3 user <name> auth {md5|sha} <pass> priv {aes|des}
      <pass>`` (+ ``snmpv3 group <group> user <name> sec-model ver3``).
    * FortiGate:
      ``config system snmp user / edit <name> / set security-level
      {no-auth-no-priv|auth-no-priv|auth-priv} / set auth-proto
      {md5|sha|sha224|sha256|sha384|sha512} / set auth-pwd ENC <hash>
      / set priv-proto {aes|aes256|aes256cisco|des} / set priv-pwd
      ENC <hash>``
    * MikroTik RouterOS:
      ``/snmp community / add name=<name> security={authorized|private}
      authentication-protocol={MD5|SHA1} authentication-password=
      "<pass>" encryption-protocol={AES|DES} encryption-password=
      "<pass>"`` (RouterOS keeps v1/v2c communities and v3 users in
      one menu; ``security`` says which, ``none`` being a community).
    * Juniper Junos:
      ``set snmp v3 usm local-engine user <name> authentication-
      {md5|sha|sha224|sha256} authentication-key "<key>"`` +
      ``set snmp v3 usm local-engine user <name> privacy-{des|aes128|
      aes192|aes256} privacy-key "<key>"`` +
      ``set snmp v3 vacm security-to-group security-model usm
      security-name <name> group <group>``.

    Only the cross-vendor-stable surface lives on this model.
    Per-vendor extras (Cisco views, Junos VACM access rules,
    FortiGate trap/query ports) belong in the codec's render-path
    logic or in ``raw_sections`` if they carry no cross-vendor
    semantic.

    Password handling mirrors :class:`CanonicalLocalUser.hashed_password`:
    codecs preserve whatever opaque hash / encrypted blob the source
    emitted and pass it through verbatim to the target.  Same-vendor
    round-trip is lossless; cross-vendor migration typically
    requires re-keying on the target device (hashes are salted with
    vendor-specific constants).  Plaintext passwords from the source
    are NEVER accepted — operators inject secrets via their
    credentials manager, not via the migration tree.

    Attributes:
        name: USM securityName / username.  Opaque identity string.
        group: SNMP group the user belongs to for VACM access
            control.  Optional; Aruba and Cisco require a group,
            Junos carries it via ``security-to-group``, RouterOS
            doesn't model groups.  Empty string = "no group"
            (codec renders a default group or omits the VACM line).
        auth_protocol: Authentication hash algorithm.  Normalised
            to lower-case short form: ``""`` (no auth), ``"md5"``,
            ``"sha"`` (= SHA-1), ``"sha224"``, ``"sha256"``,
            ``"sha384"``, ``"sha512"``.  Empty = no-auth-no-priv.
        auth_passphrase: Opaque pre-hashed / encrypted
            authentication key from the source config.  Never
            plaintext.
        priv_protocol: Privacy cipher.  Normalised to lower-case
            short form: ``""`` (no priv), ``"des"``, ``"3des"``,
            ``"aes"`` (= AES-128 default), ``"aes128"``,
            ``"aes192"``, ``"aes256"``, ``"aes256c"`` (AES-256 that
            extends a key its hash is too short for with Cisco's
            method, FortiOS ``aes256cisco``; ``"aes256"`` says nothing
            of the method, :func:`netcanon.migration._usm_keys.aes_key_fit`).
            Empty with a non-empty auth_protocol = auth-no-priv.
        priv_passphrase: Opaque pre-hashed / encrypted privacy
            key.  Never plaintext.
        auth_kind / priv_kind: PROVENANCE of the corresponding key --
            what the source LINE said the value is, recorded per value
            instead of inferred per codec.  ``""`` means the source
            grammar carried no marker, so
            :mod:`netcanon.migration._usm_keys` falls back to that
            codec's default kind; otherwise one of ``plaintext`` /
            ``localised`` / ``ciphertext`` / ``encrypted``.  Three
            grammars mark the kind on the line itself -- NX-OS
            ``localizedkey``, AOS-CX ``auth-pass ciphertext|plaintext``
            and Junos ``authentication-key`` vs
            ``authentication-password`` -- and discarding that marker
            cost both directions: a same-vendor re-render relabelled a
            passphrase as a pre-localised digest, and a genuine
            passphrase was refused cross-vendor.  NEVER inferred from
            the value's shape -- a sanitised digest reads like a word,
            which is the fail-open #460 closed.
        engine_id: Optional SNMPv3 engineID (hex string).  Most
            vendors derive the engineID from the device; operators
            override only in specialised environments.  Empty =
            vendor-default engineID.
        group_access: What the user's group grants it, where the
            source states that in a form every target that declares
            a group can write: ``"read"`` (the group reads every
            object) or ``"read-write"`` (it reads and writes every
            object).  ``"none"`` where the user meets no entry of its
            group -- a group the config does not declare, or one with
            no entry at the strongest level the user's keys give or a
            weaker one -- which RFC 3415 refuses every object
            (``noAccessEntry``).  ``""`` where the source does not say:
            an entry that names no read view (the platform's default
            view), a role the parser does not know, a platform with no
            groups.
            A user whose group restricts it to some objects is not in
            the tree at all (``V3Groups`` in
            ``netcanon/migration/codecs/_helpers.py``).  A target that
            declares groups writes, for a stated access, the group and
            a view of every object at the user's own level; for
            ``"none"`` the group, and no entry the user meets, which
            refuses it the same; for ``""`` it writes the user under a
            review line that holds the job, the group being one the
            output does not declare.  A target with no group that
            grants nothing says so in a review line for ``"none"`` too.
    """

    name: str
    group: str = ""
    group_access: str = ""                          # "" | "none" | "read" | "read-write"
    auth_protocol: str = ""                         # "" | "md5" | "sha" | ...
    auth_passphrase: str = ""                       # opaque hash, never plaintext
    auth_kind: str = ""                             # "" = infer from source codec
    priv_protocol: str = ""                         # "" | "des" | "aes" | ...
    priv_passphrase: str = ""                       # opaque hash, never plaintext
    priv_kind: str = ""                             # "" = infer from source codec
    engine_id: str = ""                             # hex; empty = vendor default


class CanonicalSNMPCommunity(BaseModel):
    """One SNMPv1/v2c community: its string and whether it may write.

    A device holds several communities, each with its own access
    (``public`` read-only beside a read-write ``private`` is the usual
    pair), and up to 0.8.2 the tree held one string: a later community
    was in no output, and a read-write one came out read-only.

    Attributes:
        community: The community string, a shared secret.  The field
            is named for what it is, so that a reader that finds
            secrets by name finds it.
        read_write: Whether the community may set MIB objects.  A
            parser resolves a line that states no access to what its
            platform does with one (read-only on every platform whose
            vendor says, the codec's ``_parse`` notes the source), and
            a platform that has no form for write access (FortiOS, an
            OPNsense read community) reads every community as
            read-only.
        clients: The networks whose managers may query the community,
            each ``<address>/<prefix length>``, in address order; or
            ``None`` where the source lets any host query it.  FortiOS
            states one list a community (the hosts of its record, a
            manager having to be within one of them), and its parser
            fills this; an empty list is a community no host may
            query.  RouterOS states one network (``addresses``), and
            its parser fills a list of one IPv4 network.  VyOS states
            networks and hosts (``network``, ``client``), and its
            parser fills a list of all of them, IPv4 first, IPv6
            included.  Junos states ``clients`` entries that grant or
            restrict, and its parser fills a list of those that grant
            where an entry restricts every other host.  A target that
            does not write the list leaves
            the community out rather than write it open to every host
            (:mod:`netcanon.migration._snmp_clients`).

    What else restricts a community (an ACL, a MIB view, another
    platform's list of clients, a RouterOS list of several networks
    or an IPv6 one, a VyOS ``client`` with no ``network``, a Junos
    list that no entry closes or that restricts a narrower network)
    has no place here: a community whose
    source states one is not read, and a row says so, since written
    without it the community would be open to every host, or to every
    object.
    """

    community: str
    read_write: bool = False
    clients: list[str] | None = None


class CanonicalSNMPTrapHost(BaseModel):
    """A host the device sends SNMP notifications to: v1/v2c ones with a
    community, or SNMPv3 ones as a user.

    A host line names its own community (``snmp-server host <addr> ...
    <community>`` on IOS-XE, EOS, NX-OS and OS10, ``community`` on an
    AOS-S host line or a VyOS ``trap-target``, the name of the Junos
    trap group, the record a FortiOS host is under, RouterOS
    ``trap-community``), and it is often not one of the device's read
    communities.  Up to 0.8.2 the tree held a host as an address only,
    and every host was sent the first community: a string its receiver
    was not given, and a read credential sent to a host that had only
    been sent traps.

    A host sent SNMPv3 notifications names a USER where the community
    goes, and a security level (``snmp-server host <addr> ... version 3
    {noauth | auth | priv} <user>`` on IOS-XE, EOS, NX-OS and OS10; the
    record RouterOS ``trap-community`` names under ``trap-version=3``).
    Up to 0.8.2 such a host was a row and no trap host; read as a v2c
    host, as it once was, it was sent the first community.  Such a host
    has no community, and is sent none (:meth:`CanonicalSNMP.community_of`).

    Attributes:
        address: The host's address, as the source writes it.
        community: The community its traps are sent with, a shared
            secret; named for what it is, as on
            :class:`CanonicalSNMPCommunity`, so that a reader that
            finds secrets by name finds it.  ``""``: the source names
            none for this host (an OPNsense ``traphost``, a VyOS
            ``trap-target`` with no ``community``, a RouterOS ``/snmp``
            that states no ``trap-community``), and it is sent the
            tree's first community, as every host was before
            (:meth:`CanonicalSNMP.community_of`); or the host is sent
            SNMPv3 notifications (``v3_user``), and is sent none.
        v3_user: The SNMPv3 user its notifications are sent as, by name
            (the user's keys are on its :class:`CanonicalSNMPv3User`,
            where the config states one).  ``""``: a v1/v2c host.
        security_level: With ``v3_user``, the level its notifications
            are sent at: ``"noauth"`` (noAuthNoPriv), ``"auth"``
            (authNoPriv) or ``"priv"`` (authPriv).  ``""`` without.
        notification: The kind of notification the host is sent:
            ``"trap"``, which the device sends once and nothing
            acknowledges, or ``"inform"``, which the host
            acknowledges and the device sends again until it does
            (Cisco ``snmp-server host <address> informs``, AOS-CX
            ``inform``, AOS-S ``inform`` after the community).  One
            address sent both is two hosts.  Only a v1/v2c host is
            sent informs in the tree: an SNMPv3 inform is sent as a
            user of the RECEIVER's engine (the receiver is
            authoritative for a notification it acknowledges, RFC
            3414), whose keys the tree does not hold, so every
            parser leaves one out in a row.  Up to 0.8.2 the tree
            held no kind, and an inform host was read as a trap host
            and written as one on every target, in jobs that said
            nothing; a target with no form for an inform says so in
            a review line and writes no host.
    """

    address: str
    community: str = ""
    v3_user: str = ""
    security_level: Literal["", "noauth", "auth", "priv"] = ""
    notification: Literal["trap", "inform"] = "trap"

    @model_validator(mode="after")
    def _a_v3_host_is_sent_no_community(self) -> CanonicalSNMPTrapHost:
        """A host is sent v1/v2c notifications with a community or v3
        ones as a user, never both, and a v3 host states its level.

        ``TypeError`` rather than ``ValueError``: pydantic quotes the
        input of a validation error, and the community is a secret.
        """
        if self.v3_user:
            if self.notification == "inform":
                raise TypeError(
                    "an SNMPv3 inform is sent as a user of the receiver's "
                    "engine, which the tree does not hold"
                )
            if self.community:
                raise TypeError(
                    "a trap host sent SNMPv3 notifications as a user is "
                    "sent no community"
                )
            if not self.security_level:
                raise TypeError(
                    "a trap host sent SNMPv3 notifications states its "
                    "security level"
                )
        elif self.security_level:
            raise TypeError(
                "a security level is a trap host's only with an SNMPv3 user"
            )
        return self


class CanonicalSNMP(BaseModel):
    """SNMP configuration (Tier 2 — translate-with-review; v3 USM key grammar diverges).

    Models both SNMPv1/v2c (the :attr:`communities`) and SNMPv3 (the
    :attr:`v3_users` USM list).  The two are independent — a device
    can carry v2c community-string configuration alongside one or more
    v3 users — and codecs parse / render them independently.

    A trap host is sent its traps with its own community, or with the
    FIRST community where the source names none for it
    (:meth:`community_of`), or as an SNMPv3 user and with no community.
    """

    #: The v1/v2c communities, in the order the source states them,
    #: one record a community string.  Empty: the source has none.
    communities: list[CanonicalSNMPCommunity] = Field(default_factory=list)
    location: str = ""
    contact: str = ""
    #: The hosts sent notifications, in the order the source states
    #: them: v1/v2c ones with a community, SNMPv3 ones as a user
    #: (:class:`CanonicalSNMPTrapHost`).  A bare address is read as a
    #: host the source names no community for
    #: (:meth:`_a_bare_address_is_a_host`).
    trap_hosts: list[CanonicalSNMPTrapHost] = Field(default_factory=list)
    #: SNMPv3 User-based Security Model users.  Empty list means the
    #: source config had no v3 users (pure v1/v2c).  See
    #: :class:`CanonicalSNMPv3User` for the per-user schema.  Rename
    #: surface lives in
    #: :mod:`netcanon.migration.canonical.snmpv3_user_names` (fifth
    #: per-pane category after ports / vlans / local_users /
    #: snmp_community).
    v3_users: list[CanonicalSNMPv3User] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _one_string_is_gone(cls, data: object) -> object:
        """Refuse the shape the tree had up to 0.8.2 (``community=...``).

        A model ignores a field it does not have, so a caller that still
        passes one string would build an SNMP block with no community and
        hear nothing.  ``TypeError`` rather than ``ValueError``: pydantic
        quotes the input of a validation error, and this input holds a
        secret.
        """
        if isinstance(data, dict) and "community" in data:
            raise TypeError(
                "CanonicalSNMP has no field 'community': pass "
                "communities=[CanonicalSNMPCommunity(community=...)]"
            )
        return data

    @field_validator("trap_hosts", mode="before")
    @classmethod
    def _a_bare_address_is_a_host(cls, value: object) -> object:
        """Read a bare address as a host the source names no community
        for: what the list held up to 0.8.2, and what such a host still
        means (it is sent the first community)."""
        if isinstance(value, list):
            return [
                {"address": item} if isinstance(item, str) else item
                for item in value
            ]
        return value

    @property
    def trap_community(self) -> str:
        """The first community, which a host the source names no
        community for is sent its traps with (:meth:`community_of`), or
        ``""`` where there is none, and then no community is invented
        for such a host (``codecs._helpers.no_trap_community``)."""
        return self.communities[0].community if self.communities else ""

    def community_of(self, host: CanonicalSNMPTrapHost) -> str:
        """The community *host* is sent its traps with: its own, or the
        first where the source names none for it, or ``""`` where
        neither is known -- or where the host is sent SNMPv3
        notifications as a user (:attr:`CanonicalSNMPTrapHost.v3_user`),
        which are sent with no community.  A renderer asks for the user
        first; one that does not writes such a host as a host it has no
        community for, never with the first community."""
        if host.v3_user:
            return ""
        return host.community or self.trap_community

    def is_a_read_community(self, community: str) -> bool:
        """Whether *community* is one of :attr:`communities`.  A trap
        host's community that is not is a string the device sends and
        does not answer: written as a community where the target keeps
        one per community (a FortiOS record, a RouterOS
        ``trap-community``), or on a platform that inserts a host
        line's unknown community as a community of its own (IOS), it
        would answer queries the source did not."""
        return any(c.community == community for c in self.communities)

    def settle_trap_hosts(self) -> None:
        """Give, in place, no community of its own to each trap host
        whose community is the first: such a host is sent the first
        either way (:meth:`community_of`), and a host line that names
        the first is the same statement as one that names none.  One
        form for one statement, so that a parser that reads a host
        line's community and one whose grammar has none for a host make
        one tree of the same config, and a config comes back from its
        own codec as it went.  Called on every parsed tree, at the
        boundary every ``parse`` crosses."""
        first = self.trap_community
        if not first:
            return
        for host in self.trap_hosts:
            if host.community == first:
                host.community = ""


class CanonicalLAG(BaseModel):
    """A LAG / port-channel / trunk / bonding group (Tier 2 — translate-with-review; LACP mode + naming diverge).

    Attributes:
        name: Vendor-native LAG name (e.g. ``Port-Channel1``,
            ``ae0``, ``bond0``, ``Trk1``).
        members: Member interface names, vendor-native.
        mode: What the bond needs of its peer.  ``"active"``
            (default — LACP active), ``"passive"`` (LACP passive),
            ``"static"`` (no LACP: a static aggregate, frames hashed
            over every member, the peer's ports grouped as one too, as
            Cisco ``mode on``), or ``"active-backup"`` (the peer's
            ports need no aggregate: Linux ``active-backup`` /
            ``balance-tlb`` / ``balance-alb``, FreeBSD ``failover``, a
            FortiOS redundant interface).
            See :mod:`netcanon.migration._bonds`.
        balancing: How this end shares what it sends among the
            members, where the LAG's kind leaves a choice
            (:mod:`netcanon.migration._bonds`).  ``"hash"``
            (default): an aggregate sends each flow down one
            member, chosen by a hash of its headers, and an
            active-backup bond sends through one member at a
            time.  A static aggregate may instead take turns
            (``"round-robin"``) or send every frame on every
            member (``"broadcast"``); an active-backup bond may
            spread what it sends by each member's load
            (``"transmit-load-balance"``, Linux ``balance-tlb``),
            and what it receives as well
            (``"adaptive-load-balance"``, ``balance-alb``).
    """

    name: str
    members: list[str] = Field(default_factory=list)
    mode: str = "active"
    balancing: str = "hash"


class CanonicalVRRPGroup(BaseModel):
    """A classic FHRP redundancy group on an interface — VRRP / HSRP / CARP.

    Tier 2 — FHRP redundancy; cross-vendor grammar diverges.

    Models the universal L3 redundancy primitive across the shipped
    bidirectional codecs.  Every vendor has equivalent grammar; the
    canonical surface stores the shared semantics + a ``mode``
    discriminator that lets cross-vendor migration translate between
    wire protocols where the operator's intent ("provide redundancy
    for this IP") survives even when the underlying protocol differs.

    Distinct from anycast-gateway, which lives on
    :attr:`CanonicalIPv4Address.virtual_gateway_address` and friends.
    Classic FHRP is a router-group election (group ID, priority,
    preempt); anycast is an IP-address property (every leaf has it,
    no election).  The two surfaces co-exist on the same
    :class:`CanonicalInterface` for fabrics that combine both.

    Cross-vendor grammar reference (the canonical fields here map
    to all of these forms):

    * Cisco IOS-XE ``interface X / vrrp 10 ip 192.168.1.254 /
      vrrp 10 priority 110 / vrrp 10 preempt``.
    * Arista EOS ``interface VlanN / vrrp 10 ipv4 192.168.1.254 /
      vrrp 10 priority-level 110``.
    * Juniper Junos ``set interfaces irb unit N family inet
      address X vrrp-group 10 virtual-address Y / priority 110 /
      preempt``.
    * Aruba AOS-S ``vlan N / vrrp vrid 10 / backup /
      virtual-ip-address Y / priority 110 / enable``.
    * FortiGate ``config system interface / edit X / config vrrp /
      edit 10 / set vrip Y / set priority 110 / set preempt enable
      / next / end``.
    * MikroTik RouterOS ``/interface vrrp add interface=ether1
      vrid=10 priority=110 v3-protocol=ipv4``.
    * OPNsense (BSD CARP) ``<virtualip><vip><mode>carp</mode>
      <vhid>10</vhid><advskew>0</advskew><password>...
      </password><subnet>Y</subnet></vip></virtualip>`` — modelled
      via ``mode="carp"`` discriminator (semantically related but
      wire-protocol-distinct from IETF VRRP).

    Attributes:
        group_id: FHRP group number.  Required.  VRRP VRID and CARP VHID
            are 1-255, but HSRP (``mode="hsrp"``) runs 0-4095 (group 0 is
            valid; HSRPv2 extends the ceiling to 4095), so the field bound is
            the union (0-4095).  A VRRP / CARP source never emits a group
            outside 1-255, so the wider range only ever admits a legitimate
            HSRP group — it needs no per-mode validation.
        mode: Wire-protocol discriminator.  String literal (not enum)
            so codecs can extend it without a schema change.  Known
            values: ``"vrrp"`` (default — IETF VRRPv2 / VRRPv3),
            ``"hsrp"`` (Cisco proprietary, used on NX-OS and IOS
            classic), ``"carp"`` (BSD Common Address Redundancy
            Protocol, OPNsense / pfSense).  Anycast is NOT a mode
            here — see :attr:`CanonicalIPv4Address.
            virtual_gateway_address` for that surface.
        virtual_ips: IPv4 virtual addresses (>= 1 required), the
            primary first.  Most vendors permit one; IOS-XE and EOS
            state each further one as a ``secondary`` (``vrrp N ipv4
            X secondary``).  Junos accepts ``virtual-address
            [ X Y Z ]``, and AOS-S a ``virtual-ip-address`` line
            each.
        virtual_ipv6s: IPv6 virtual addresses for VRRPv3 / anycast-v6
            fallback.  Empty list = IPv4-only group (classic VRRPv2).
        virtual_mac: Optional MAC override for the virtual gateway.
            Junos ``virtual-gateway-v4-mac`` populates this directly
            on the group.  Arista's chassis-wide
            ``ip virtual-router mac-address`` cascades into every
            group on parse and hoists back to top-level on render.
            Empty string = vendor-default (``00:00:5E:00:01:<VRID>``
            for IETF VRRP; ``00:00:0C:07:AC:<group>`` for HSRP).
        priority: FHRP priority (0-255 — the VRRP/HSRP/GLBP union).
            Higher wins the election; vendor default is 100.  VRRP itself
            configures 1-254 (255 = the auto-assigned address owner, 0 = the
            master-release sentinel), but HSRP / GLBP permit the full 0-255
            as an operator-set value, so the canonical bound is the union.
            A VRRP/CARP codec with no native representation for 255/0 maps
            it (e.g. AOS-S ``owner`` <-> 255) or clamps on render.
        preempt: Whether a higher-priority router preempts the
            current master.  Vendor defaults vary (Cisco: true,
            Junos: false); the canonical default mirrors the most
            common operator intent.
        advertisement_interval: Election heartbeat interval in
            seconds.  VRRPv2 default is 1; VRRPv3 supports
            sub-second values which we round to the nearest second.
        authentication: The key the routers of the group share, as
            ``<scheme>:<value>`` (e.g. ``"plain:secret123"``,
            ``"md5:secret123"``, ``"carp-key:bytes"``).  Empty string =
            no authentication.  The schemes are listed in
            :mod:`netcanon.migration._vrrp_keys`, which says which of
            them another platform can be given: a key as an operator
            types it, never one in the form a device stores it
            (``"junos:md5:$9$..."``).
        track_interfaces: Vendor-native interface names whose state
            decrements the priority on failure.  IOS-XE ``track``
            objects, Junos ``track interface``, Arista
            ``vrrp N tracked-object <object>`` and ``vrrp N track
            Ethernet1``.
        track_decrements: By a name of ``track_interfaces``, how much
            the group's priority is lowered when that interface goes
            down: IOS-XE ``vrrp N track <object> decrement 20`` (10
            where a VRRPv2 line states none, Cisco's default), Junos
            ``track interface <name> priority-cost 20``, Arista
            ``vrrp N tracked-object <object> decrement 20``.  A tracked
            interface that is not a key here has no decrement the
            source states or its platform documents a default for, and
            a target writes its own default.  Every key is a name of
            ``track_interfaces``; each value is 1 through 255.  Up to
            0.8.2 no decrement was held, and a row said so.
        description: Operator-supplied description.
        hsrp_version: The HSRP version of the group's interface, 1 or
            2: a statement of the interface in both Cisco grammars
            (``standby version 2``, ``hsrp version 2``), held on each
            of its groups.  1, Cisco's default, where the config
            states none, and for a group of another protocol.  A
            version 1 router and a version 2 router of one group do
            not talk to each other.
        vrrp_version: The VRRP version the group runs, 2 or 3, where
            what the tree came from states it: OS10's ``vrrp version``
            (a setting of the whole switch, held on each of its
            groups), an IOS-XE group of the ``vrrp <id>
            address-family`` form (version 3: Cisco, "When VRRPv3 is
            in use, VRRPv2 is unavailable"), RouterOS ``version=`` and
            ``v3-protocol=ipv6`` (MikroTik: "Valid only if the
            `version` is 3").  ``None`` where nothing states one, and
            a target then writes none: the group runs the target's own
            default.  Version 2 (RFC 3768) is IPv4 alone, and a
            version 2 router and a version 3 router of one group do not
            take each other's advertisements unless one of them is set
            to (RFC 5798, section 8.4).  Up to 0.8.2 no version was
            held, and a RouterOS output ran version 3 for a group of
            version 2.
        virtual_ip_prefix: Prefix length (0-32) of the IPv4 VIP when the
            vendor carries the VIP with its own mask (MikroTik ``/ip address
            add address=X/Y interface=vrrpN``).  ``0`` = unset; the renderer
            then falls back to the parent interface's prefix.  Only MikroTik
            populates it today — other vendors' VRRP VIPs have no independent
            mask (#22).
        virtual_ip6_prefix: IPv6 counterpart (0-128); ``0`` = unset (renderer
            falls back to the parent v6 prefix / ``/128`` host form).

    Wired in v0.2.0 (Wave B/C): the seven bidirectional codecs declare
    ``/interfaces/interface/vrrp-groups/group`` ``supported``/``lossy``
    and round-trip it; the Cisco IOS-XE NETCONF stub declares it
    ``unsupported``.  (Wave B of the v0.2.0 plan, documented in
    ``docs/v0.2.0-planning/``.)
    """

    group_id: int = Field(ge=0, le=4095)
    mode: str = "vrrp"  # "vrrp" | "hsrp" | "carp"
    virtual_ips: list[str] = Field(default_factory=list)
    virtual_ipv6s: list[str] = Field(default_factory=list)
    virtual_mac: str = ""
    priority: int = Field(default=100, ge=0, le=255)
    preempt: bool = True
    advertisement_interval: int = 1
    authentication: str = ""
    track_interfaces: list[str] = Field(default_factory=list)
    description: str = ""
    # (#22) VIP prefix carried on the group when the vendor models the VIP
    # with its own mask (MikroTik).  0 = unset -> render falls back to the
    # parent interface prefix.  Walked only when non-zero (see xpath_walker).
    virtual_ip_prefix: int = Field(default=0, ge=0, le=32)
    virtual_ip6_prefix: int = Field(default=0, ge=0, le=128)
    hsrp_version: int = Field(default=1, ge=1, le=2)
    vrrp_version: int | None = Field(default=None, ge=2, le=3)
    track_decrements: dict[str, int] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _each_decrement_is_of_a_tracked_interface(self) -> CanonicalVRRPGroup:
        for name, decrement in self.track_decrements.items():
            if name not in self.track_interfaces:
                raise ValueError(
                    "a track decrement is of an interface the group does "
                    "not track"
                )
            if not 1 <= decrement <= 255:
                raise ValueError("a track decrement is 1 through 255")
        return self


class CanonicalRemoteLogin(BaseModel):
    """How the source has a remote server check an account's login.

    Read from a FortiOS admin (``set remote-auth enable``); no other
    parser fills it.  :mod:`netcanon.migration._logins`.

    Attributes:
        group: The user group whose servers check the login (``set
            remote-group``); empty where the source names none.
        any_member: The one entry stands for every member of the group
            (``set wildcard enable``), and its name is nobody's login.
        server_kind: What the group's servers are, where the source's own
            config gives one answer: every member of the group is a
            server of that kind.  Empty where it does not (a group of
            two kinds, a local user in it, a SAML server, a group the
            config does not define).
    """

    group: str = ""
    any_member: bool = False
    server_kind: Literal["", "radius", "ldap", "tacacs+"] = ""


class CanonicalLocalUser(BaseModel):
    """A local user account (Tier 2 — translate-with-review; password hash format is vendor-specific).

    Attributes:
        name: Username (opaque identity string).
        privilege_level: Vendor-specific privilege number.  ``15`` =
            admin on Cisco IOS / IOS-XE / NX-OS; default ``1`` =
            read-only on those platforms.  Other vendors map this
            into their native role model.
        hashed_password: Opaque pre-hashed / encrypted password from
            the source config.  Never plaintext — operators inject
            secrets via their credentials manager, not via the
            migration tree.
        role: Role/group name in the vendor's native authorisation
            model (e.g. ``"manager"``, ``"operator"``, ``"admin"``,
            ``"super-user"``).
        remote_login: Set where a remote server checks this account's
            login; ``None`` for a local account.  ``hashed_password`` is
            then a BACKUP, for when that server cannot be reached, and
            never the account's everyday password: a renderer asks for
            this field first, and writes no such account
            (:mod:`netcanon.migration._logins`).
        allowed_from: The networks the account may log in from, each as
            ``<address>/<prefix length>``; empty for any (a FortiOS
            admin's ``trusthost<N>`` and ``ip6-trusthost<N>``, a
            RouterOS user's ``address=``; no other parser fills it).
            The job says each account whose list is not in the output.
        disabled: The source holds the account locked, so no one logs in
            with it (RouterOS, OPNsense and VyOS; no other parser sets
            it).  A renderer is handed such an account only where its
            codec says it writes it back disabled
            (``CodecBase.writes_disabled_user``); everywhere else it is
            left out of the tree, with a row
            (:mod:`netcanon.migration._disabled_accounts`).
    """

    name: str
    privilege_level: int = 1
    hashed_password: str = ""
    role: str = ""
    remote_login: CanonicalRemoteLogin | None = None
    allowed_from: list[str] = Field(default_factory=list)
    disabled: bool = False


class CanonicalRADIUSServer(BaseModel):
    """A RADIUS server definition (Tier 2 — translate-with-review; key hash format is vendor-specific).

    Attributes:
        host: RADIUS server IP address or hostname.
        key: Shared secret (opaque) — pre-hashed / encrypted by the
            source vendor's storage format; never plaintext.
        auth_port: Authentication UDP port (RFC 2865 default 1812).
        acct_port: Accounting UDP port (RFC 2866 default 1813).
    """

    host: str
    key: str = ""
    auth_port: int = 1812
    acct_port: int = 1813


class CanonicalVxlan(BaseModel):
    """A VLAN-to-VNI mapping for an EVPN-VXLAN overlay (Tier 2 — ship-before-wire; cross-vendor VTEP grammar diverges).

    Models the association between a Layer-2 VLAN and the VXLAN Network
    Identifier (VNI) that carries its broadcast/unknown-unicast/multicast
    traffic across a fabric.  Vendors diverge sharply on grammar:

    * Arista EOS declares mappings on the VLAN (``vlan 100 vxlan vni
      10100``) or inside an ``interface Vlan``-to-VTEP binding.
    * Cisco NX-OS uses ``vn-segment <vni>`` inside the VLAN stanza and
      declares the VTEP under ``interface nve1``.
    * Junos declares ``vxlan vni <vni>`` inside ``vlans <name>`` plus
      a separate ``switch-options`` or ``routing-instance`` VRF target.

    Only the cross-vendor-stable fields live on this model.  Vendor-
    native extras (ingress-replication protocol choice, learning mode,
    source-interface) belong in the codec's render-path logic or in
    ``raw_sections`` if they carry no cross-vendor semantic.

    Attributes:
        vlan_id: The VLAN the VNI maps to.  Matches
            :attr:`CanonicalVlan.id` for discoverability; codecs that
            emit VNI mappings should keep both records in sync.
        vlan_derived: Whether ``vlan_id`` is an id the parser derived
            from the VNI because the source states no VLAN for it (a
            VyOS ``vxlan`` device with a ``vni`` of its own, which VyOS
            binds to a bridge), since the field is required.  ``False``
            where the source states the VNI's VLAN, as every other
            parser's VNIs and a VyOS single VXLAN device's
            ``vlan-to-vni`` map do.  A derived id is one no other VNI of
            the config is on.  A renderer that writes a derived id
            as the VNI's VLAN says so
            (:func:`netcanon.migration.codecs._helpers.vni_vlan_not_stated`),
            and Junos, which binds a VNI to a VLAN, leaves such a VNI
            out.  Up to 0.8.2 the source vendor stood for this, and a
            VyOS VNI whose VLAN the config states could not be held.
        vni: The 24-bit VXLAN Network Identifier (1-16777215).
        mcast_group: Underlay multicast group for BUM replication, or
            empty string for head-end / ingress replication.  Stored as
            dotted-quad (e.g. ``"239.1.1.100"``).
        flood_list: Explicit VTEP IPs for head-end replication, in
            preference order.  Empty when multicast-only.
        source_interface: VTEP source interface name in operator-form
            (Arista ``Loopback0``, Junos ``lo0.0``, NX-OS ``loopback0``).
            Opaque string — cross-vendor renders accept whatever the
            source codec emitted; the port-rename orchestrator
            (``translate_port_names``) rewrites this field alongside the
            other port-name references when a rename/drop is applied, so
            a cross-platform rename keeps the VTEP binding valid.  Empty
            string means no source is known (the source states none,
            or the operator's map dropped it): a renderer writes no
            source line and invents none -- the EOS, IOS-XE CLI and
            NX-OS renderers write a review line in its place.  This
            is a switch-level / global attribute on the
            VTEP — codecs populate it on EVERY CanonicalVxlan record
            for that switch so the value survives even when only a
            subset of VNIs is consumed downstream.  Always an
            interface's NAME: a platform that states the source as an
            address (AOS-CX ``source ip``, VyOS ``source-address``)
            puts the address in ``source_address``, and the name of
            the one interface whose first address it is here
            (:func:`netcanon.migration.codecs._helpers.vtep_source_by_its_address`),
            or nothing.  Up to 0.8.2 the address was put here, and EOS,
            IOS-XE, NX-OS and Junos wrote it where an interface name
            goes.
        source_address: The address the VTEP's packets leave from
            (``192.0.2.1``), or empty where none is known.  Filled by
            every parser that reads a VTEP: from the config's own
            address where it states one, and otherwise from the first
            address of the interface ``source_interface`` names (EOS,
            NX-OS, IOS-XE and Junos source a VTEP from that address:
            :func:`netcanon.migration.codecs._helpers.vtep_source_by_its_interface`).
            Written by a target that states the source as an address
            (AOS-CX, VyOS); the sanitiser redacts it as it redacts an
            interface's address.  Same per-switch broadcast model as
            ``source_interface``.
        udp_port: VXLAN UDP destination port.  Defaults to 4789 (the
            IANA-assigned standard); operators occasionally override
            (e.g. legacy 8472 from early Linux VXLAN deployments).
            Same per-switch broadcast model as ``source_interface``.
    """

    vlan_id: int = Field(ge=1, le=4094)
    vlan_derived: bool = False                      # True: vlan_id derived from the VNI (VyOS), not stated
    vni: int = Field(ge=1, le=16777215)
    mcast_group: str = ""                           # empty = no mcast; use flood_list
    flood_list: list[str] = Field(default_factory=list)
    source_interface: str = ""                      # opaque per-vendor name (Loopback0 / lo0.0 / loopback0)
    source_address: str = ""                        # the VTEP's own address (AOS-CX source ip, VyOS source-address)
    udp_port: int = 4789                            # IANA default; rare operator override
    #: Why no group and no flood list is not head-end replication here:
    #: ``"not stated"`` (an NX-OS or IOS-XE VNI with no line that says
    #: how it replicates broadcast) or ``"not read"`` (a line the NX-OS
    #: parser has no reading for).  Empty from every other parser, and
    #: for an IOS-XE ``member vni`` line that names no way, which is what
    #: this project wrote for head-end replication.  The parser's own
    #: note for the renderers that state head-end replication in words
    #: (NX-OS, IOS-XE CLI); in no answer of the API.
    _replication_unknown: str = PrivateAttr(default="")


class CanonicalRoutingInstance(BaseModel):
    """A VRF / routing-instance declaration (Tier 2 — ship-before-wire; per-vendor RD/RT grammar diverges).

    Cross-vendor model for the L3 isolation primitive that every
    enterprise router + DC switch carries under a different name:

    * Cisco IOS / IOS-XE: ``vrf definition <name>`` with
      ``rd <rd>`` + ``address-family ipv4 / route-target import/export``.
    * Cisco NX-OS: ``vrf context <name>`` with the same sub-commands.
    * Arista EOS: ``vrf instance <name>`` + ``ip routing vrf <name>``
      (RD + RTs live under ``router bgp`` per address-family).
    * Juniper Junos: ``set routing-instances <name> instance-type
      vrf`` + ``route-distinguisher <rd>`` + ``vrf-target target:<rt>``
      + ``interface <iface>``.

    Per-interface VRF membership lives on :attr:`CanonicalInterface.vrf`
    rather than a redundant ``interfaces`` list here — matches the
    ``lag_member_of`` pattern (interface carries the back-pointer;
    codec render walks ``tree.interfaces`` to synthesise the parent-
    side stanza).  Empty ``CanonicalRoutingInstance.name`` means
    global / default VRF (never emitted as a record).

    Attributes:
        name: VRF / routing-instance identifier (opaque string).
        instance_type: Junos-facing classification — ``vrf``,
            ``virtual-router``, ``l2vpn``, ``mac-vrf``.  Defaults to
            ``"vrf"`` (the cross-vendor baseline).  Codecs that don't
            model the variants emit / accept only ``"vrf"``.
        route_distinguisher: BGP RD (``<asn>:<nn>`` or ``<ip>:<nn>``
            form), or empty if the VRF is local (no MP-BGP export).
        rt_imports: BGP Route-Target import communities.
        rt_exports: BGP Route-Target export communities.
        description: Free-text description; preserved verbatim on
            round-trip for vendors that support it (Junos, Cisco).
    """

    name: str
    instance_type: str = "vrf"
    route_distinguisher: str = ""
    rt_imports: list[str] = Field(default_factory=list)
    rt_exports: list[str] = Field(default_factory=list)
    description: str = ""
    # Layer-3 VNI for EVPN Type-5 (symmetric IRB) routing.  Arista
    # emits this as ``vxlan vrf <name> vni <N>`` inside the Vxlan
    # interface stanza; Junos emits it as ``set routing-instances
    # <name> protocols evpn ip-prefix-routes vni <N>``.  None = no
    # L3 VNI (the VRF doesn't participate in Type-5 announcements).
    l3_vni: int | None = None


class CanonicalEvpnType5Route(BaseModel):
    """An EVPN Type-5 (IP Prefix) advertisement (Tier 2 — ship-before-wire; per-vendor BGP grammar diverges).

    Type-5 routes carry L3 prefix advertisements across an EVPN fabric
    and are the cross-vendor primitive for "advertise this VRF's subnets
    through BGP-EVPN".  Type-2 (MAC/IP) is emitted automatically from
    VLAN-to-VNI bindings and does not need its own canonical record.

    Vendors diverge on where the intent is expressed:

    * Arista EOS:  ``router bgp <asn> / vrf <name> / neighbor ...
      activate`` + ``router bgp <asn> / address-family evpn / neighbor
      ... activate`` + per-VRF RT import/export under ``vrf``.
    * Cisco NX-OS:  ``vrf context <name>`` carries ``address-family
      ipv4 unicast`` with ``route-target import/export evpn`` lines.
    * Junos:  ``routing-instances <vrf>`` with ``vrf-target target:...``
      plus ``protocols evpn``.

    This record stores the minimum common surface.  Richer semantics
    (ECMP, next-hop-unchanged, route-filter rewrites) stay in each
    codec's raw path until a concrete cross-vendor need surfaces.

    Attributes:
        vrf: The VRF / routing-instance / tenant name the prefix
            belongs to (opaque string; matches the VRF name declared
            elsewhere in the tree).
        prefix: The IPv4 CIDR being advertised (e.g. ``"10.1.0.0/16"``).
            IPv6 prefixes are accepted as-is; codecs decide how to
            emit them based on the address-family stanza they own.
        rt_imports: BGP Route-Target import communities (e.g.
            ``["65001:100", "65001:200"]``).
        rt_exports: BGP Route-Target export communities.
    """

    vrf: str
    prefix: str                                     # CIDR; IPv4 or IPv6
    rt_imports: list[str] = Field(default_factory=list)
    rt_exports: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Top-level canonical intent dict
# ---------------------------------------------------------------------------


class CanonicalIntent(BaseModel):
    """The complete canonical intent tree (root container — translation tiers apply to its child surfaces).

    This is what every codec's ``parse()`` returns and every codec's
    ``render()`` consumes.  The pydantic model validates the shape at
    the codec boundary so malformed trees fail loudly.

    Tier 3 (informational) data lives in ``raw_sections`` — a dict of
    section-name → raw text that the pipeline carries through for
    display but never auto-renders.

    Attributes:
        hostname: Tier 1 — device hostname.
        domain: Tier 1 — DNS domain name.
        dns_servers: Tier 1 — DNS resolver IPs in operator-stated
            order.
        ntp_servers: Tier 1 — NTP peer IPs / hostnames.
        timezone: Tier 1 — the zone the config states, as the tz
            database (IANA) names it (``"Europe/London"``,
            ``"Etc/GMT+5"``, ``"UTC"``), or ``""`` where the config
            states none or states one in a form that is not read
            (``netcanon/migration/_time_zones.py``).  Read and written
            on ``juniper_junos``, ``vyos``, ``opnsense``,
            ``mikrotik_routeros``, ``fortigate_cli``, ``arista_eos``,
            ``dell_os10``, ``aruba_aoscx`` and ``cisco_iosxr``, and on
            ``cisco_iosxe_cli``, ``cisco_iosxe``,
            ``cisco_nxos`` and ``aruba_aoss`` for UTC and a zone that
            is one offset all year; every other ``CapabilityMatrix``
            declares
            ``/system/timezone`` unsupported — see
            docs/CAPABILITIES.md.
        syslog_servers: Tier 1 — syslog destination IPs.  Wired
            (parse harvest + render emit + declared-``supported``) on
            ``juniper_junos`` (``set system syslog host <ip>``),
            ``cisco_iosxe_cli`` and ``arista_eos`` (``logging host <ip>``,
            promotions #1/#11), ``cisco_nxos`` (``logging server <ip>``,
            #4), ``cisco_iosxr`` (bare ``logging <ip>``, #13),
            ``dell_os10`` (bare ``logging server <host>``) and
            ``aruba_aoss`` (bare ``logging <ip>``).  The other
            codecs all declare it ``unsupported`` and surface the
            cross-vendor banner on a source-side value (there is no
            implicit-drop "rest" — every codec declares this path).  Not yet a
            universal round-trip guarantee — see docs/CAPABILITIES.md.
        interfaces: Tier 1 — per-interface configuration records.
        vlans: Tier 1 — VLAN definitions with port membership.
        static_routes: Tier 1 — static route entries.
        dhcp_servers: Tier 2 — DHCP server pool definitions.
        snmp: Tier 2 — SNMPv1/v2c + v3 USM configuration.  ``None``
            when source config had no SNMP block.
        lags: Tier 2 — LAG / port-channel definitions.
        local_users: Tier 2 — local user accounts.
        radius_servers: Tier 2 — RADIUS server definitions.
        vxlan_vnis: Tier 2 (ship-before-wire) — VLAN-to-VNI mappings
            for EVPN-VXLAN overlay.  Populated by the codecs that have
            wired VXLAN (e.g. cisco_nxos, vyos); codecs without the
            wire-up list them under ``unsupported`` in their
            CapabilityMatrix.
        evpn_type5_routes: Tier 2 (ship-before-wire) — EVPN Type-5
            IP-prefix advertisements.  Same wire-up status as
            ``vxlan_vnis``.
        routing_instances: Tier 2 (ship-before-wire) — cross-vendor
            VRF model; see :class:`CanonicalRoutingInstance`
            docstring for the vendor-shape comparison.  Per-interface
            membership lives on :attr:`CanonicalInterface.vrf`, not
            a redundant list here.
        anycast_gateway_mac: Wired in v0.2.0 (Wave B/C) — system-wide
            anycast-gateway MAC.  Vendors that declare it at chassis
            scope populate this from their grammar:

            * Arista EOS: ``ip virtual-router mac-address
              00:1c:73:00:dc:01``
            * Cisco NX-OS DAG: ``fabric forwarding anycast-gateway-
              mac 0001.c73a.0000``
            * Cisco IOS-XE: none for the switch; the ``mac-address``
              of the first interface that is an anycast gateway is read
              as it, and it is written on each such interface
            * Junos: none for the switch either; the ``mac`` of the
              first ``irb`` unit that is an anycast gateway is read as
              it, and it is written on each unit that has a gateway.
              The MAC of a ``virtual-gateway-address``
              (``virtual-gateway-v4-mac``) is on
              :attr:`CanonicalIPv4Address.virtual_gateway_mac`

            Empty string = "use vendor default" (Arista:
            ``00:00:00:00:00:00`` implicit until operator sets one;
            NX-OS: required by commit-time
            validator before any SVI can use anycast).  Stored in
            colon-hex canonical form (``00:1c:73:00:dc:01``); per-
            vendor renderers re-emit in their native format (NX-OS
            dotted-quad ``0001.c73a.0000``, etc).  Per-address
            overrides on
            :attr:`CanonicalIPv4Address.virtual_gateway_mac` take
            precedence (Junos per-unit override pattern).  Each
            codec's CapabilityMatrix says at
            ``/anycast-gateway-mac`` whether it writes it.
        raw_sections: Tier 3 — informational-only stanzas
            (section-name → raw text).  Carried through for display
            but never auto-rendered.
        dropped_tier3_sections: Tier-3 stanza HEADERS detected in
            source but not modelled by the canonical schema.
            Populated by every codec's ``parse()`` via the per-
            vendor detector in
            :mod:`netcanon.migration._tier3_detection`.  Surfaced to
            the operator via the migrate page's "Detected in source
            but not translated" banner so the silent-drop is
            visible.  Empty list means the parser saw nothing
            Tier-3 in the input.  This is a NOTIFICATION-ONLY
            surface — render-side code MUST NOT read it.  A parser
            may also put here a row for a statement it read and
            left out on purpose -- the Junos parser, for one the
            source had deactivated; the IOS XR parser, for an
            ``interface preconfigure`` stanza; the IOS XR and EOS
            parsers, for a sub-interface that states no tag -- made by
            ``_tier3_detection.left_out_row``.  Such a row is not a
            section header, names no secret, and is told apart with
            ``is_left_out_row``.  A parser may likewise add a
            section of its own (an ``interface range`` or
            ``interface breakout`` header in a text read as IOS-XE
            or IOS XR, an OPNsense ``<dhcpd>`` zone that has no
            device, each kind of OS10, EOS, NX-OS, AOS-CX, IOS XR,
            AOS-S or IOS-XE line in column 0 that no reader takes,
            each RouterOS menu that no handler reads, each FortiOS
            ``config`` block at the top that no reader takes, each
            VyOS node in the top two levels that no reader takes,
            each Junos statement, at the top or in an applied group,
            that no reader takes, by its path, each OPNsense element
            at the top, under ``<system>`` or under ``<OPNsense>``
            that no reader takes, by its path);
            the codec's
            ``parse()`` (the VyOS and OPNsense parsers themselves)
            puts a parser's rows after the detector's, each once --
            the Junos codec puts them before it.  The row that counts
            lines of no command the parser knows, FortiOS
            statements in no config block or ``next`` and ``end``
            lines that close nothing, VyOS lines in no
            configuration node or Junos lines in no hierarchy level,
            is no sign that the text was a
            config, and is told apart with ``is_no_command_row``.
        source_vendor: ``vendor_id`` of the codec that produced this
            tree (metadata, populated by parse).
        source_format: ``input_format`` of the source codec
            (metadata).
        source_version: OS version hint from the parser (metadata;
            empty when undetectable).
        apply_groups: Vendor-provenance hint (ship-before-wire for
            most codecs).  GAP 9b (Junos): preserve the apply-groups
            STATEMENT on parse so render emits an equivalent
            structure to what the operator originally wrote.
        roles_defined: The names of the roles the source config
            DEFINES for itself (a Junos ``login class``, an EOS
            ``role``, an NX-OS ``role name``, an AOS-CX
            ``user-group``, an OS10 ``userrole``, an IOS XR
            ``usergroup``, a FortiOS ``accprofile`` other than
            the factory ``prof_admin``), in the order read, each
            once.  Names only: what a role grants is a Tier-3
            row, never translated.  A renderer that writes an
            account's role as the source states it (a target of
            the source's platform, :mod:`netcanon.migration._roles`)
            writes a comment line for the operator beside an
            account in such a role, since the output does not
            define it.  Filled by the parsers of the platforms
            whose renderer writes a role as it stands; empty
            for every other, and for a tree stored before the
            field was added.
        group_content: Vendor-provenance hint paired with
            :attr:`apply_groups`.  GAP 9b (Junos): preserve the
            GROUP CONTENT on parse so render emits an equivalent
            structure.  Content is flattened into the canonical
            tree by GAP 8's two-pass parse AND stored here as the
            original group-scoped set-line tails; render uses the
            content-bucket to emit ``set groups <G> ...`` and
            suppresses the top-level emission of the same data to
            avoid duplicate semantics on re-parse.
    """

    # ── Tier 1 — auto-translatable ──
    hostname: str = ""
    domain: str = ""
    dns_servers: list[str] = Field(default_factory=list)
    ntp_servers: list[str] = Field(default_factory=list)
    timezone: str = ""
    syslog_servers: list[str] = Field(default_factory=list)
    interfaces: list[CanonicalInterface] = Field(default_factory=list)
    vlans: list[CanonicalVlan] = Field(default_factory=list)
    static_routes: list[CanonicalStaticRoute] = Field(default_factory=list)

    # ── Tier 2 — auto-translate with review ──
    dhcp_servers: list[CanonicalDHCPPool] = Field(default_factory=list)
    snmp: CanonicalSNMP | None = None
    lags: list[CanonicalLAG] = Field(default_factory=list)
    local_users: list[CanonicalLocalUser] = Field(default_factory=list)
    radius_servers: list[CanonicalRADIUSServer] = Field(default_factory=list)
    # ── Tier 2 (ship-before-wire) — EVPN-VXLAN fabric schema ──
    vxlan_vnis: list[CanonicalVxlan] = Field(default_factory=list)
    evpn_type5_routes: list[CanonicalEvpnType5Route] = Field(default_factory=list)
    # ── Tier 2 (ship-before-wire) — VRF / routing-instance schema ──
    routing_instances: list[CanonicalRoutingInstance] = Field(default_factory=list)

    # ── Ship-before-wire (v0.2.0) — anycast-gateway system MAC ──
    anycast_gateway_mac: str = ""

    # ── Tier 3 — informational only (never auto-rendered) ──
    raw_sections: dict[str, str] = Field(default_factory=dict)
    dropped_tier3_sections: list[str] = Field(default_factory=list)

    # ── Metadata ──
    source_vendor: str = ""
    source_format: str = ""
    source_version: str = ""

    # ── The roles the source config defines (names only) ──
    roles_defined: list[str] = Field(default_factory=list)

    # ── Vendor-provenance hints (ship-before-wire for most codecs) ──
    apply_groups: list[str] = Field(default_factory=list)
    group_content: dict[str, list[list[str]]] = Field(default_factory=dict)

    #: The declared target device: the model of the switch each of its
    #: ports is on, by the port's name in lower case, without its
    #: management ports.  Empty where no device is declared.  A note for
    #: the renderers, in no answer of the API: IOS-XE is on switches and
    #: on routers, whose ports are not written alike
    #: (:mod:`netcanon.migration.codecs.cisco_iosxe_cli.routed_ports`).
    _ports_of_target: dict[str, str] = PrivateAttr(default_factory=dict)
    #: What the parser found stated in applied groups alone and holds
    #: nowhere else: lost, unless the target writes the groups back
    #: (:mod:`netcanon.migration.codecs._lost_statements`).  A note for the
    #: pipeline, in no answer of the API.
    _lost_unless_in_a_group: list[Any] = PrivateAttr(default_factory=list)
    #: The rows of the parser for a kind of login server whose section
    #: is in the text and defines none (FortiOS prints an empty ``config
    #: user ldap``): such a row holds no job
    #: (:mod:`netcanon.migration._login_servers`).  A note for the
    #: pipeline, in no answer of the API.
    _of_no_login_server: list[str] = PrivateAttr(default_factory=list)
    #: What the port translator left out of the output for a name
    #: another interface has there, as ``(place, why)``: a comment line
    #: each of the output says, and a warning of the job
    #: (:func:`netcanon.migration._said.with_what_was_left_out`).  A
    #: note for the renderers, in no answer of the API.
    _left_out: list[tuple[str, str]] = PrivateAttr(default_factory=list)
    #: By the place of such a line, the interface it is of and its VLAN,
    #: for a VLAN's interface the target has no name for: a VLAN map
    #: drops or renumbers the line with the VLAN
    #: (``port_names.renumber_what_was_left_out``).
    _left_out_of_a_vlan: dict[str, tuple[int, CanonicalInterface]] = PrivateAttr(
        default_factory=dict,
    )
