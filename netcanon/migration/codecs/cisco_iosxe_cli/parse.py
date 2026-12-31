"""
Parse path for Cisco IOS-XE CLI (``show running-config`` form).

Public functions: :func:`parse_intent` — raw text in,
:class:`CanonicalIntent` out, stable across IOS 15.x / IOS-XE 16.x /
17.x; and :func:`without_banner_bodies` — the text with every line of
each banner, and of each other body of text a config prints (a menu's
title or prompt, a line's message, a busy message, a web
authentication banner, a macro), emptied, which every reader of the
parse is given (the codec's Tier-3 rows among them; the probe reads the
text as it came).

Note: probe is in :mod:`.codec`; this module assumes input has already
been classified as Cisco IOS-XE CLI.

Handles hostname, interfaces (physical / SVI / Loopback / Port-channel /
Tunnel; a type and its number written apart, ``interface ethernet
1/11``, are one name), VLANs (top-level + SVI-synthesised), static routes
(what follows the destination is read by
:func:`_route_after_destination`),
``ip default-gateway``, SNMP (each community with its access / location
/ contact / trap-host / v3 USM), local users, DHCP pools, RADIUS servers (modern named
stanza + legacy one-liner), LAGs (``Port-channelN`` declarations +
per-member ``channel-group N mode M`` lines), classic single-line
**VRRP groups** (``vrrp N ip X / priority / preempt / description /
timers / track / authentication``) on interface stanzas, and a
**distributed anycast gateway**: the ``mac-address`` of a VLAN
interface of a VXLAN fabric (:func:`_gateways_by_their_mac`), or the
NX-OS lines this codec wrote up to 0.8.2.

A line in column 0 that none of these readers takes, and that no Tier-3
pattern names, is a row of ``dropped_tier3_sections``
(:func:`_rows_for_what_no_reader_takes`): ``spanning-tree``, ``line``,
``ip ssh``, ``ip http``, ``service``, ``logging`` settings, a second
``hostname``.  A community a view or an ACL restricts is counted in a
row of its own (:func:`_parse_snmp`).

Extracted verbatim from ``codec.py`` during the parse/render split;
behaviour is identical to the prior in-class implementation.  The
codec module's ``parse()`` method is now a one-line delegator to
:func:`parse_intent`.

Internal helpers (``_extract_hostname``, ``_parse_interfaces``,
``_parse_vlans``, ``_synthesize_vlans_from_svis``, ``_parse_lags``,
``_parse_static_routes``, ``_parse_dhcp_pools``,
``_parse_radius_servers``, ``_parse_local_users``, ``_parse_snmp``)
and the module-level regex constants (``_IFACE_RE`` etc.) live here
because they are parse-only.  ``_mask_to_prefix`` lives here too —
the render path uses the inverse helper ``_prefix_to_mask`` from
:mod:`.render` and the two never cross sibling boundaries.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from collections.abc import Callable
from typing import Any

from ..._radius_secrets import IOSXE_ENVELOPE
from ..._tier3_detection import (
    is_an_iosxe_cli_section_line,
    left_out_rows,
    row_that_holds_the_job,
    unread_top_level_rows,
)
from ..._time_zones import clock_offset_zone
from ...canonical.intent import (
    CanonicalDHCPPool,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalLAG,
    CanonicalLocalUser,
    CanonicalRADIUSServer,
    CanonicalRoutingInstance,
    CanonicalSNMP,
    CanonicalSNMPTrapHost,
    CanonicalStaticRoute,
    CanonicalVlan,
    CanonicalVRRPGroup,
    CanonicalVxlan,
)
from ...limits import ticked
from .._address_lines import AddressLines
from .._helpers import (
    VRRP_VERSION_NOT_STATED,
    Communities,
    ModesNotHeld,
    Tags,
    TrunksByName,
    Uniques,
    UpOrDown,
    _is_link_local_v6,
    _mask_to_prefix,
    _normalise_mac_to_colon_hex,
    a_few_named,
    a_mode_read,
    a_tag,
    address_key,
    community_access,
    held_by,
    host_line_trap_host,
    ip_mtu_read,
    ipv6_mtu_read,
    keyword_stanza_rows,
    next_hop_elsewhere_rows,
    second_dot1q_tags,
    server_elsewhere_rows,
    spaced_port_name,
    tags_every_native_vlan,
    tags_its_native_vlan,
    untags_its_native_vlan,
    v3_groups_of,
    vrf_named,
    vtep_source_by_its_interface,
    with_profiles_written_out,
    without_keyword_or_range_stanzas,
    without_unread_tags,
)
from .._hsrp import GROUP_STATEMENTS, Groups, Unread, group_number, read_key
from .._input_shape import detect_input_shape
from .._layer_two_services import LayerTwoWords, layer_two_rows
from .._one_interface import members_as_recorded, one_interface, rows_of_headers
from .._route_words import states_a_route, unread_routes_row, vrf_of_a_route
from .._scanner import (
    Body,
    ends_anywhere,
    first_flat_stanza,
    scan_stanzas,
    without_text_bodies,
)
from .._server_groups import rows_of_server_groups
from .._snmp_reach import may_be_off_rows
from .._vlan_stanzas import VlanStanzas
from .._vtep import Vtep
from ..base import ParseError
from .dhcp_pools import Pools, a_top_line, pools_of, read_pool_line, read_top
from .radius_groups import rows_of_servers_not_read, servers_by_table

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# CLI parser internals
# ---------------------------------------------------------------------------

#: ``interface <name>``.  The second group is the word after the
#: name: its number, when the type and the number are written apart
#: (:func:`_header_name`).
_IFACE_RE = re.compile(r"^interface\s+(\S+)(?:\s+(\S+))?", re.IGNORECASE)
#: What puts a port into a layer 2 service: ``service instance 10
#: ethernet`` or ``service instance trunk 1 ethernet``, a block with the
#: tags it takes and the bridge domain it joins, and ``xconnect <peer>
#: <id>``, one end of a pseudowire.
_LAYER_TWO = LayerTwoWords(
    on_the_port={("service", "instance"): 1, ("xconnect",): 0},
    without={
        "service instance": (
            "the tags each takes and the bridge domain it joins are not in the output"
        ),
        "xconnect": "the pseudowire each is an end of is not in the output",
    },
)
_DESC_RE = re.compile(r"^\s+description\s+(.+)", re.IGNORECASE)
_IP_RE = re.compile(
    r"^\s+ip\s+address\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+\.\d+\.\d+\.\d+)(?!\S)",
    re.IGNORECASE,
)
#: ``ip address dhcp [client-id <interface>] [hostname <name>]``: the
#: interface takes its IPv4 address from a DHCP server
#: (``CanonicalInterface.dhcp_client``).  The renderer writes the bare
#: form; the options name nothing the tree holds, and are not read.
_IP_ADDRESS_DHCP_RE = re.compile(
    r"^[^\S\n]+ip[^\S\n]+address[^\S\n]+dhcp(?:[^\S\n]|$)", re.IGNORECASE,
)
# GAP-EVPN-3: ``ipv6 address 2001:db8::1/64`` (global) or
# ``ipv6 address fe80::1 link-local`` (explicit link-local; bare
# address with no prefix on IOS-XE).  Captures the address-token
# (with optional /N suffix).  What is after it is read by its words
# (:func:`_on_an_ipv6_line`), and the lines that state no address
# (``ipv6 address dhcp``) are read ahead of it
# (:class:`.._address_lines.AddressLines`).
_IPV6_RE = re.compile(r"^\s+ipv6\s+address\s+(\S+)", re.IGNORECASE)
_SHUTDOWN_RE = re.compile(r"^\s+shutdown\s*$", re.IGNORECASE)
_NO_SHUTDOWN_RE = re.compile(r"^\s+no\s+shutdown\s*$", re.IGNORECASE)
#: ``mtu 9000``, the payload; ``ip mtu 1440``, the largest IPv4
#: packet, its header included (``CanonicalInterface.ip_mtu``); and
#: ``ipv6 mtu 1400``, the largest IPv6 packet
#: (``CanonicalInterface.ipv6_mtu``).
_MTU_RE = re.compile(r"^\s+(ip\s+|ipv6\s+)?mtu\s+(\d+)\s*$", re.IGNORECASE)
_MTU_OF = {"ip": "ip_mtu", "ipv6": "ipv6_mtu"}
# Tunnel mode discriminator.  IOS-XE syntax:
#   ``tunnel mode gre ip``
#   ``tunnel mode ipip``
#   ``tunnel mode ipsec ipv4`` / ``tunnel mode ipsec ipv6``
#   ``tunnel mode vxlan``
# Populates ``CanonicalInterface.tunnel_type`` through
# :data:`_TUNNEL_MODES`, which is read by the mode's words.  Only
# meaningful inside an ``interface Tunnel<N>`` stanza.
_TUNNEL_MODE_RE = re.compile(
    r"^[^\S\n]+tunnel[^\S\n]+mode[^\S\n]+(\S(?:.*\S)?)[^\S\n]*$",
    re.IGNORECASE,
)

#: A tunnel mode the tree holds, by its words, as the tree's kind.
#: Cisco's Interface and Hardware Component Command Reference, of
#: ``tunnel mode``: "The default is GRE tunneling."  A running
#: config prints GRE as ``gre ip``, or no line at all.  The tree's kind
#: holds no address family (the two ends do), so ``gre ipv6`` and
#: ``ipsec ipv6`` are the kinds of their IPv4 forms.  Any other mode
#: is one the tree does not hold, and is said: ``gre multipoint`` (a
#: tunnel with no one destination), ``ipv6ip`` (IPv6 over IPv4, which
#: is not ``ipip``), ``ipip decapsulate-any``, ``mpls`` and the rest.
_TUNNEL_MODES = {
    "gre": "gre",
    "gre ip": "gre",
    "gre ipv6": "gre",
    "ipip": "ipip",
    "ipsec ipv4": "ipsec",
    "ipsec ipv6": "ipsec",
    "vxlan": "vxlan",
}

#: A ``tunnel`` statement of an interface that is not its mode or one
#: of its ends: its first word, whole, however long (a row names only
#: the words of :data:`_TUNNEL_SETTINGS`).  The tree holds none of them.
_TUNNEL_SETTING_RE = re.compile(
    r"^[^\S\n]+tunnel[^\S\n]+([A-Za-z][A-Za-z0-9-]*)",
    re.IGNORECASE,
)

#: The ``tunnel`` settings a row names by their word.  Any other word
#: is said as "another setting", so that a row quotes no word a
#: config made up and the rows stay few: one a statement.
_TUNNEL_SETTINGS = frozenset({
    "bandwidth", "checksum", "key", "mpls", "path-mtu-discovery",
    "protection", "route-via", "tos", "ttl", "vrf",
})
# A tunnel's two ends.  Cisco's Interface and Hardware Component Command
# Reference: ``tunnel source {ip-address | ipv6-address | interface-type
# interface-number | dynamic}`` and ``tunnel destination {host-name |
# ip-address | ipv6-address | dynamic}``.  The type and number of an
# interface may be written apart, so a second word is taken here and
# :func:`_read_tunnel_end` decides what the words are.  White space that
# is not a newline, as the readers of this parser take for indentation
# (a no-break space included).
_TUNNEL_END_RE = re.compile(
    r"^[^\S\n]+tunnel[^\S\n]+(source|destination)[^\S\n]+(\S+)"
    r"(?:[^\S\n]+(\S+))?[^\S\n]*$",
    re.IGNORECASE,
)

# ── VRRP grammar — classic single-line per-attribute form ──
# IOS-XE supports two surfaces:
#   * Classic (v15.x onward): ``vrrp <VRID> <sub-cmd>`` lines under an
#     ``interface`` stanza.  Each sub-cmd carries one attribute.
#   * VRRPv3 (``fhrp version vrrp v3``): a ``vrrp <VRID> address-family
#     {ipv4|ipv6}`` block with the group's statements indented under
#     it, to ``exit-vrrp`` (:func:`_vrrp_af_body`).
# ``vrrp <VRID> ipv6 <address>`` is read, and no Cisco page found has
# it: this codec wrote it up to 0.8.2.
# See docs/v0.2.0-planning/01-vrrp-canonical/02-per-vendor-grammar.md
# § "Cisco IOS-XE" for the full grammar reference.
_VRRP_IP_RE = re.compile(
    r"^\s+vrrp\s+(?P<group>\d+)\s+ip\s+(?P<ip>\S+)"
    # Non-capturing: the ``secondary`` trailer must be consumed for the
    # line to match, but the VRRP-VIP path doesn't model secondary VIPs,
    # so there's no named group to read (R-13 / CC-02: was an unused
    # ``(?P<secondary>…)`` capture).
    r"(?:\s+secondary)?\s*$",
    re.IGNORECASE,
)
_VRRP_IPV6_RE = re.compile(
    r"^\s+vrrp\s+(?P<group>\d+)\s+ipv6\s+(?P<ip>\S+)\s*$",
    re.IGNORECASE,
)
_VRRP_PRIORITY_RE = re.compile(
    r"^\s+vrrp\s+(?P<group>\d+)\s+priority\s+(?P<priority>\d+)\s*$",
    re.IGNORECASE,
)
_VRRP_PREEMPT_RE = re.compile(
    r"^\s+(?P<no>no\s+)?vrrp\s+(?P<group>\d+)\s+preempt\b.*$",
    re.IGNORECASE,
)
# ``(?P<text>\S.*)`` NOT ``(?P<text>.+?)\s*$``: the lazy body overlapping the
# trailing ``\s*$`` backtracks O(n^2) on a space-padded line (the #337 ReDoS
# shape); the consumer ``.strip()``s so the trailing trim is redundant here.
_VRRP_DESCRIPTION_RE = re.compile(
    r"^\s+vrrp\s+(?P<group>\d+)\s+description\s+(?P<text>\S.*)$",
    re.IGNORECASE,
)
#: ``vrrp <group> authentication {<text> | text <text> | md5 {key-chain
#: <name> | key-string [0 | 7] <key> [timeout <seconds>]}}`` (Cisco's
#: First Hop Redundancy Protocols command reference), the words after
#: ``authentication`` read as ``standby``'s are (``.._hsrp.read_key``).
_VRRP_AUTH_RE = re.compile(
    r"^\s+vrrp\s+(?P<group>\d+)\s+authentication\s+(?P<words>\S.*)$",
    re.IGNORECASE,
)
_VRRP_TRACK_RE = re.compile(
    r"^\s+vrrp\s+(?P<group>\d+)\s+track\s+(?P<object>\S+)"
    r"(?:\s+decrement\s+(?P<dec>\d+))?\s*$",
    re.IGNORECASE,
)
#: ``track <object> interface <name> line-protocol`` in column 0: an
#: object that is up while the interface's line protocol is up (Cisco,
#: "Configuring Enhanced Object Tracking").  A VRRP group names the
#: object by its number (:data:`_VRRP_TRACK_RE`); the tree holds the
#: interface (:func:`_tracked_objects_resolved`).
_TRACK_LINE_PROTOCOL_RE = re.compile(
    r"^track[^\S\n]+(?P<object>\d+)[^\S\n]+interface[^\S\n]+(?P<name>\S+)"
    r"[^\S\n]+line-protocol[^\S\n]*$",
    re.MULTILINE | re.IGNORECASE,
)
#: A line under the one before it (``delay up 5`` under a ``track``
#: object), matched where that line ends.
_A_LINE_UNDER_IT_RE = re.compile(r"\r?\n[^\S\n]+\S")
_VRRP_TIMERS_RE = re.compile(
    r"^\s+vrrp\s+(?P<group>\d+)\s+timers\s+advertise\s+"
    r"(?P<msec>msec\s+)?(?P<value>\d+)\s*$",
    re.IGNORECASE,
)
# The header of a VRRPv3 group's block: ``vrrp <VRID> address-family
# {ipv4|ipv6}``, its statements indented under it, to ``exit-vrrp``
# (Cisco's VRRPv3 guides and the TAC example: ``address <ip>
# primary``, ``priority``, ``timers advertise`` in milliseconds,
# ``track <object> decrement <n>``, ``vrrpv2``).  Read by
# :func:`_vrrp_af_body`.
_VRRP_AF_RE = re.compile(
    r"^\s+vrrp\s+(?P<group>\d+)\s+address-family\s+(?P<af>ipv4|ipv6)\s*$",
    re.IGNORECASE,
)

# ── Anycast-gateway grammar ──
# A Catalyst has no line for "this is an anycast gateway": the VLAN
# interface holds the same address and the same ``mac-address`` on every
# switch of the fabric (Cisco, "BGP EVPN VXLAN Configuration Guide",
# IOS XE 17, "Configuring EVPN VXLAN Integrated Routing and Bridging":
# "you manually configure the same MAC address on the Layer 2 VNI VLAN
# SVI on all the VTEPs"; "LISP VXLAN Fabric Configuration Guide", IOS XE
# 17.9, "Configuring Fabric Edge Node", for the interface with a ``lisp
# mobility`` line).
_OWN_MAC_RE = re.compile(r"^\s+mac-address\s+(?P<mac>\S+)\s*$", re.IGNORECASE)
_LISP_MOBILITY_RE = re.compile(
    r"^\s+lisp\s+mobility\s+(?!liveness\b)\S", re.IGNORECASE,
)
# The NX-OS form, ``fabric forwarding anycast-gateway-mac <MAC>`` for the
# switch and ``fabric forwarding mode anycast-gateway`` on the interface.
# No Cisco guide of a Catalyst has either; this codec wrote both up to
# 0.8.2, so a config it made is still read.
_FABRIC_AG_MAC_RE = re.compile(
    r"^fabric[^\S\n]+forwarding[^\S\n]+anycast-gateway-mac[^\S\n]+(?P<mac>\S+)[^\S\n]*$",
    re.IGNORECASE | re.MULTILINE,
)
_FABRIC_AG_MODE_RE = re.compile(
    r"^\s+fabric\s+forwarding\s+mode\s+anycast-gateway\s*$",
    re.IGNORECASE,
)
def _is_tag_statement(statement: str) -> bool:
    """Whether *statement* is a sub-interface's tag statement,
    ``encapsulation dot1Q ...`` (IOS-XE writes a capital Q; any letter
    case is read).

    Its tags are read whole by :func:`_tags_read`, and a stanza whose
    statement is not read whole is taken out before any reader sees it
    (``without_unread_tags``): ``second-dot1q any``, a range or a list
    of inner tags.
    """
    words = statement.split(None, 2)
    return (
        len(words) >= 2
        and words[0].lower() == "encapsulation"
        and words[1].lower() == "dot1q"
    )


def _native_tag(statement: str) -> int | None:
    """The tag of ``encapsulation dot1Q <tag> native``, else ``None``.

    Cisco: "native: To make a subinterface the default handler of
    untagged packets coming to the port, use this keyword" (Catalyst
    9400 VLAN Configuration Guide, "Configuring Layer 3
    Subinterfaces"), the tree's ``dot1q_native``.
    """
    words = statement.split()
    if (
        len(words) == 4
        and [w.lower() for w in words[:2]] == ["encapsulation", "dot1q"]
        and words[3].lower() == "native"
    ):
        return a_tag(words[2])
    return None


def _tags_read(statement: str) -> Tags | None:
    """The tags of an ``encapsulation dot1Q`` statement, read whole:
    :func:`~netcanon.migration.codecs._helpers.second_dot1q_tags`, and
    the one tag of the ``native`` form (:func:`_native_tag`)."""
    tags = second_dot1q_tags(statement)
    if tags is not None:
        return tags
    native = _native_tag(statement)
    return None if native is None else (native, None)


def _one_native_per_port(interfaces: list[CanonicalInterface]) -> list[str]:
    """Keep ``dot1q_native`` on the first sub-interface of a port that
    says ``native``, and return a row for each other.

    "For a given physical interface, only one subinterface can have
    the encapsulation as native" (Cisco, the same page): a device
    prints no second, and the tree holds one.  A pasted text can hold
    two; the second is translated as a sub-interface of its tag, and
    its ``native`` is said.
    """
    ports: set[str] = set()
    rows: list[str] = []
    for iface in ticked(interfaces):
        if not iface.dot1q_native:
            continue
        port = iface.name.rpartition(".")[0] or iface.name
        if port in ports:
            iface.dot1q_native = False
            rows.append(
                f"interface {iface.name}: encapsulation dot1Q "
                f"{iface.dot1q_vlan} native -- a second native "
                f"sub-interface of {port}; written without native"
            )
        ports.add(port)
    return rows


def _parse_iface_l3_markers(line: str, current: dict[str, Any]) -> bool:
    """Consume a routed-interface L3 marker line into *current*; return
    ``True`` if the line was handled.

    They live here (extracted from ``_on_line`` to keep it under
    the cyclomatic-complexity gate):

    * ``mac-address`` and ``lisp mobility <name>`` — what makes the
      interface an anycast gateway, asked when the whole text has been
      read (:func:`_gateways_by_their_mac`).
    * ``fabric forwarding mode anycast-gateway`` — the NX-OS marker this
      codec wrote up to 0.8.2.  Sets a flag; at stanza-close
      (``_build_canonical_interface``) every IPv4 address gets
      ``virtual_gateway_address = ip`` (the interface's own address IS
      the anycast address).
    * ``encapsulation dot1Q <vlan> [second-dot1q <inner> | native]``
      (GAP 7) — the 802.1Q tags of a routed sub-interface (e.g.
      ``GigabitEthernet0/1.100``).  Stored on the dedicated
      ``dot1q_vlan`` and ``dot1q_inner_vlan`` fields, NOT access_vlan
      (an L2 concept); ``native`` is ``dot1q_native``.  Only the
      interface's own line is its statement: a ``service instance``
      under it has an ``encapsulation`` of its own, indented deeper.
    """
    if _FABRIC_AG_MODE_RE.match(line):
        current["fabric_forwarding_anycast"] = True
        return True
    own_mac = _OWN_MAC_RE.match(line)
    if own_mac:
        mac = _normalise_mac_to_colon_hex(own_mac.group("mac"))
        if mac and len(line) - len(line.lstrip()) == current["body_indent"]:
            current["own_mac"] = mac
        return bool(mac)
    if _LISP_MOBILITY_RE.match(line):
        current["lisp_mobility"] = True
        return True
    statement = line.strip()
    if _is_tag_statement(statement):
        if len(line) - len(line.lstrip()) == current["body_indent"]:
            tags = _tags_read(statement)
            if tags is not None:
                current["dot1q_vlan"], current["dot1q_inner_vlan"] = tags
                current["dot1q_native"] = _native_tag(statement) is not None
        return True
    return False


#: Interface-name prefix → IANA ifType hint.
_TYPE_HINTS: dict[str, str] = {
    "gigabitethernet": "ianaift:ethernetCsmacd",
    "fastethernet": "ianaift:ethernetCsmacd",
    "tengigabitethernet": "ianaift:ethernetCsmacd",
    "twentyfivegige": "ianaift:ethernetCsmacd",
    "fortygigabitethernet": "ianaift:ethernetCsmacd",
    "hundredgige": "ianaift:ethernetCsmacd",
    "ethernet": "ianaift:ethernetCsmacd",
    "loopback": "ianaift:softwareLoopback",
    "vlan": "ianaift:l3ipvlan",
    "port-channel": "ianaift:ieee8023adLag",
    "tunnel": "ianaift:tunnel",
    "bdi": "ianaift:l3ipvlan",
}


#: The name of an IOS tunnel interface: ``Tunnel`` and its number.  A
#: tunnel that states no mode line is GRE only under such a name: the
#: type a prefix gives (:data:`_TYPE_HINTS`) is a guess, and a name IOS
#: has no tunnel interface for (``tunnel-ip6``) is given no kind.
_NUMBERED_TUNNEL_RE = re.compile(r"tunnel\d+", re.IGNORECASE)


def _infer_type(iface_name: str) -> str:
    """Best-effort IANA ifType from the interface name prefix."""
    lower = iface_name.lower()
    for prefix, iftype in _TYPE_HINTS.items():
        if lower.startswith(prefix):
            return iftype
    return "ianaift:other"


#: The patterns applied to the whole text under ``re.MULTILINE`` read
#: one line each: the white space between their words is ``[^\S\n]``,
#: never ``\s``, which crosses a line break -- a ``hostname`` line with
#: no value was read with the NEXT line's first word for the hostname,
#: and that line was in no row (:func:`_rows_for_what_no_reader_takes`
#: asks a line at a time).
_HOSTNAME_RE = re.compile(r"^hostname[^\S\n]+(\S+)", re.IGNORECASE | re.MULTILINE)
#: Running-config ``version 17.9`` header — first token after a column-0
#: ``version`` keyword is the IOS/IOS-XE release.  Partial/tolerance
#: captures omit the header, so absence is honest (→ ``""``).
_VERSION_RE = re.compile(r"^version[^\S\n]+(\S+)", re.IGNORECASE | re.MULTILINE)
#: A ``clock timezone`` line, whatever follows the command, and a
#: ``clock summer-time`` line (:func:`netcanon.migration._time_zones.
#: clock_offset_zone`).  ``match`` on one line, ``finditer`` and
#: ``search`` over the text.
_CLOCK_TIMEZONE_RE = re.compile(
    r"^clock[^\S\n]+timezone(?=[^\S\n]|$)([^\n]*)$", re.MULTILINE,
)
_CLOCK_SUMMER_TIME_RE = re.compile(
    r"^clock[^\S\n]+summer-time(?=[^\S\n]|$)", re.MULTILINE,
)
#: A stanza of one VLAN; a header of several (``vlan 20-22,30``) is
#: asked for first (:data:`.._vlan_stanzas.VLAN_LIST_RE`).
_VLAN_RE = re.compile(r"^vlan\s+(\d+)", re.IGNORECASE)
_VLAN_NAME_RE = re.compile(r"^\s+name\s+(.+)", re.IGNORECASE)

# ── VXLAN / EVPN overlay (promotion #16) ──
#: ``vlan configuration <N>`` opens the L2/L3 VNI binding block (distinct
#: from the ``vlan <N>`` VLAN-database stanza — ``_VLAN_RE`` deliberately
#: won't match it because ``configuration`` is not a digit).
_VLAN_CONFIG_RE = re.compile(r"^vlan\s+configuration\s+(\d+)\s*$", re.IGNORECASE)
#: ``member [evpn-instance <M>] vni <V>`` inside ``vlan configuration`` →
#: the VLAN↔VNI binding.  The optional ``evpn-instance <M>`` marks an L2
#: VNI; a bare ``member vni <V>`` marks the L3VNI core VLAN.  Both spellings
#: carry the same canonical ``vlan_id → vni`` mapping; the L2-vs-L3VNI
#: distinction is taken from the ``interface nve1`` member line instead.
_VLAN_CONFIG_MEMBER_RE = re.compile(
    r"^\s+member\s+(?:evpn-instance\s+\d+\s+)?vni\s+(\d+)\s*$", re.IGNORECASE,
)
#: ``source-interface <name>`` inside ``interface nve1`` → the switch-level
#: VTEP source, broadcast onto every L2 CanonicalVxlan record.
_NVE_SOURCE_IF_RE = re.compile(r"^\s+source-interface\s+(\S+)\s*$", re.IGNORECASE)
#: ``member vni <V>[-<V>] ...`` inside ``interface nve1``: which VNIs the
#: line is of, and what it says of them (:func:`_member_line`).
_NVE_MEMBER_RE = re.compile(r"^\s+member\s+vni\s+(\S+)(.*)$", re.IGNORECASE)
#: One VNI, or a run (Cisco, IOS XE VxLAN Support: ``member vni {range |
#: startnumber-endnumber}``).
_VNIS_RE = re.compile(r"([0-9]{1,8})(?:-([0-9]{1,8}))?")
#: A multicast group: the word of Cisco's examples and of the configs
#: read here, and the one that guide's syntax line has.
_GROUP_WORDS = frozenset({"mcast-group", "multicast-group"})
_IPV4_RE = re.compile(r"[0-9]{1,3}(?:\.[0-9]{1,3}){3}")


def _header_name(m: re.Match[str]) -> str:
    """The interface an :data:`_IFACE_RE` match names: its first word,
    or the first two as one name when they are a type and its number
    (``interface ethernet 1/11``; see ``spaced_port_name``)."""
    return spaced_port_name(m.group(1), m.group(2))


def _is_ipv4_literal(token: str) -> bool:
    """True if ``token`` parses as a bare IPv4 address (a static-route
    next-hop gateway).  Disambiguates the two-token ``ip route <dest> <mask>
    <iface> <gateway>`` form — a trailing dotted-quad after an egress
    interface is the gateway, not an admin distance."""
    try:
        ipaddress.IPv4Address(token)
        return True
    except ipaddress.AddressValueError:
        return False


def _is_ipv6_literal(token: str) -> bool:
    """True if ``token`` parses as a bare IPv6 address (the ``ipv6 route``
    two-token next-hop gateway)."""
    try:
        ipaddress.IPv6Address(token)
        return True
    except ipaddress.AddressValueError:
        return False


_STATIC_ROUTE_RE = re.compile(
    r"^ip\s+route\s+(?:vrf\s+(\S+)\s+)?"
    r"(\d+\.\d+\.\d+\.\d+)\s+(\d+\.\d+\.\d+\.\d+)\s+(\S+)"
    # group 5: trailing tokens (admin distance / name / tag / ...).  ``(\s.*)?``
    # not ``(.*)`` so the next-hop ``(\S+)`` and the trailing group can't both
    # match the same non-space run -- that overlap was the polynomial ReDoS
    # CodeQL flagged (py/polynomial-redos #128).  ``(.*)`` after a greedy
    # ``(\S+)`` already began at the first space, so ``(\s.*)?`` captures the
    # identical value (None when absent, normalised by ``or ""`` downstream).
    r"(\s.*)?$",
    re.IGNORECASE,
)
# IPv6 static route: ``ipv6 route [vrf <NAME>] <prefix>/<len> <nh> [tail]``.
# The destination is already prefix (CIDR) form — no dotted mask, unlike the
# IPv4 form.  Kept separate so ``ip route`` (v4) and ``ipv6 route`` (v6) never
# overlap (``ipv6`` != ``ip``).  Same ``(\s.*)?`` trailing-token shape as the
# v4 RE to avoid the polynomial-ReDoS overlap CodeQL flagged (#128).
_STATIC_ROUTE_V6_RE = re.compile(
    r"^ipv6\s+route\s+(?:vrf\s+(\S+)\s+)?"
    r"([0-9A-Fa-f:]+/\d+)\s+(\S+)"
    r"(\s.*)?$",
    re.IGNORECASE,
)
# ``ip default-gateway X`` is the default route of a device that does
# not route: Cisco defines it "when IP routing is disabled" (IOS XE IP
# Routing Configuration Guide, "Basic IP Routing"), and points a device
# that routes to ``ip default-network`` or a route to 0.0.0.0/0
# instead.  It is read as a route to the default only where the device
# does not route (:func:`_one_default`), in the CanonicalStaticRoute
# shape the AOS-S renderer writes back as its own gateway line.
_DEFAULT_GATEWAY_RE = re.compile(
    r"^ip\s+default-gateway\s+(\d+\.\d+\.\d+\.\d+)",
    re.IGNORECASE,
)
# Whether the device routes: the config's own line, the later of the
# two where it has both.  With neither, the platform's default, where
# the config names the platform.  "By default, IP routing is disabled
# on the device" on a Catalyst 9300 (its IP Routing Configuration
# Guide, 17.17); a stack member's ``switch <n> provision`` line names
# a stackable Catalyst, and the other stackable families are taken to
# share the 9300's default (not established).  On a router the
# ``ip routing`` command's default is "IP routing is enabled" (Cisco
# IOS IP Routing: Protocol-Independent Command Reference, as read
# for IOS XE 17.6), so a router prints ``no ip routing`` where it
# does not route; a router is known by the product id of its
# ``license udi pid`` line (CSR 1000v, Catalyst 8000V, ISR, ASR 1000,
# Catalyst 8200, 8300 and 8500).
_IP_ROUTING_RE = re.compile(r"(no[ \t]+)?ip[ \t]+routing[ \t]*$", re.IGNORECASE)
_STACK_MEMBER_RE = re.compile(
    r"switch[ \t]+[0-9]{1,6}[ \t]+provision[ \t]+\S", re.IGNORECASE,
)
_ROUTER_PID_RE = re.compile(
    r"license[ \t]+udi[ \t]+pid[ \t]+(?:CSR1000V|C8000V|ISR|ASR1|C8[2-5]00)",
    re.IGNORECASE,
)
_SWITCHPORT_ACCESS_RE = re.compile(
    r"^\s+switchport\s+access\s+vlan\s+(\d+)", re.IGNORECASE
)
#: ``switchport voice vlan <N>`` — per-port voice VLAN for IP-phone
#: traffic.  The renderer already emits this line; parsing it closes the
#: round-trip asymmetry (blind-audit ``65f9c01`` #11: a real config's
#: voice binding parsed to ``None`` and the loss reported ``severity: ok``).
_SWITCHPORT_VOICE_RE = re.compile(
    r"^\s+switchport\s+voice\s+vlan\s+(\d+)", re.IGNORECASE
)
_SWITCHPORT_TRUNK_ALLOWED_RE = re.compile(
    r"^\s+switchport\s+trunk\s+allowed\s+vlan\s+(.+)", re.IGNORECASE
)
_SWITCHPORT_TRUNK_NATIVE_RE = re.compile(
    r"^\s+switchport\s+trunk\s+native\s+vlan\s+(\d+)", re.IGNORECASE
)
_SWITCHPORT_MODE_RE = re.compile(
    r"^\s+switchport\s+mode\s+(\S+)", re.IGNORECASE
)
# ``channel-group N mode M`` declares this physical port as a member of
# LAG ``Port-channelN``.  Cisco's mode vocabulary:
#   active  -> LACP active  (canonical: "active")
#   passive -> LACP passive (canonical: "passive")
#   on      -> static        (canonical: "static")
#   auto/desirable -> PAgP (Cisco-proprietary; we fold to "active")
_CHANNEL_GROUP_RE = re.compile(
    r"^\s+channel-group\s+(\d+)\s+mode\s+(\S+)", re.IGNORECASE,
)
_CISCO_LAG_MODE_MAP = {
    "active": "active",
    "passive": "passive",
    "on": "static",
    "auto": "active",       # PAgP → best-effort equivalent
    "desirable": "active",  # PAgP → best-effort equivalent
}
# ``username NAME privilege N [secret|password] [HASHTYPE] HASH``
# Captures:
#   group 1 = user name
#   group 2 = privilege level (digits; optional — defaults to 1)
#   group 3 = secret/password keyword (drives hash interpretation)
#   group 4 = hash-type digit (optional — Cisco uses 0=plaintext,
#             5=MD5, 7=reversible, 8=PBKDF2, 9=scrypt).  We preserve
#             it verbatim so the target codec can tell a plaintext
#             default from a real hash.
#   group 5 = hash payload itself
#   group 6 = ``nopassword`` -- an account with no password (Cisco:
#             "No password is required for this user to log in"),
#             read as one that holds no secret, so that every target
#             writes a review line in its place.  It used to match
#             nothing, and the account was in no output and no job.
# ``secret`` is preferred on IOS-XE (strong hashing); ``password`` is
# legacy + reversible and should trigger a lossy-path warning on
# render targets that refuse weak hashes.
_LOCAL_USER_RE = re.compile(
    r"^username\s+(\S+)"
    r"(?:\s+privilege\s+(\d+))?"
    r"\s+(?:(secret|password)\s+(?:(\d+)\s+)?(\S.*)|(nopassword)\s*)$",
    re.IGNORECASE,
)

# Top-level system-services lines.  Cisco IOS-XE accepts ``ip name-server``
# either at global scope OR under a DHCP pool stanza (already handled
# inside :func:`_parse_dhcp_pools`).  The top-level form may carry an
# optional ``vrf <name>`` qualifier between ``name-server`` and the IP
# list, and Cisco accepts MULTIPLE servers space-separated on one line —
# e.g. ``ip name-server 1.1.1.1 8.8.8.8`` is two servers, not one.
# The words after ``name-server`` are group 1; a first word ``vrf``
# puts the servers in that VRF (:func:`_parse_globals`).
_TOP_NAME_SERVER_RE = re.compile(
    r"^ip[^\S\n]+name-server[^\S\n]+(\S.*)$",
    re.IGNORECASE | re.MULTILINE,
)
# ``ip domain name X`` is the modern (post-12.4T) form.  ``ip
# domain-name X`` (hyphenated) is the legacy form Cisco IOS shipped
# with for years and which still appears in real captures from older
# devices and from operators who learned the syntax pre-12.4T.  Accept
# both — they mean the same thing.
_TOP_DOMAIN_RE = re.compile(
    r"^ip[^\S\n]+domain(?:[^\S\n]+name|-name)[^\S\n]+(\S+)[^\S\n]*$",
    re.IGNORECASE | re.MULTILINE,
)
#: ``ntp server [vrf <name>] <host>``: the VRF is group 1, the server
#: group 2.
_TOP_NTP_SERVER_RE = re.compile(
    r"^ntp[^\S\n]+server[^\S\n]+(?:vrf[^\S\n]+(\S+)[^\S\n]+)?(\S+)",
    re.IGNORECASE | re.MULTILINE,
)

#: The word IOS-XE writes before the VRF a server is reached in.  The
#: global table has no name there: IOS-XE knows no table ``default``
#: (``% IP routing table default does not exist``), so a server of
#: any named VRF is in another table (:func:`_parse_globals`).
_VRF_WORDS = frozenset({"vrf"})
# Syslog destinations.  The IOS / IOS-XE / IOS-XR / NX-OS families all spell
# the target host differently — ``logging <ip>`` (classic / IOS-XR),
# ``logging host <ip>``, ``logging host {ipv4|ipv6|<vrf>} <ip>``,
# ``logging vrf <name> host <ip>``, ``logging server <ip>`` (NX-OS) — and the
# very same ``logging`` keyword introduces a large family of NON-destination
# sub-commands (``logging buffered 5000``, ``logging trap 6``, ``logging
# console 3``, ``logging facility local0``, ``logging message 1222444`` …).
# Rather than enumerate every sub-command, harvest the FIRST IP-literal token
# on any ``logging`` line and validate it with :mod:`ipaddress` (see
# :func:`_parse_globals`): a numeric sub-command argument (buffer size,
# severity level, message id, UDP port) is never a valid IPv4/IPv6 literal, so
# the guard rejects the noise structurally.  Mirrors the opnsense resolved-
# next-hop IP guard.
_SYSLOG_LINE_RE = re.compile(
    r"^[^\S\n]*logging[^\S\n]+(\S.*)$", re.IGNORECASE | re.MULTILINE,
)


def _syslog_host(rest: str) -> str | None:
    """The syslog host a ``logging`` line names: the first word of
    *rest* (what follows ``logging``) that is an IP address, or
    ``None`` where the line names none (``logging buffered 5000``)."""
    for token in rest.split():
        try:
            ipaddress.ip_address(token)
        except ValueError:
            continue
        return token
    return None

# ``vrf definition <name>`` opens a VRF stanza; sub-commands include
# ``description X``, ``rd <rd>``, ``route-target {import|export|both}
# <rt>``, and ``address-family ipv4 / exit-address-family`` markers
# (the markers themselves carry no canonical state — they just gate
# the RT import/export sub-block on the wire).
#
# Classic IOS 12 (and IOS-XE configs migrated from it) open the identical
# stanza with the legacy top-level ``ip vrf <name>`` — RD + route-targets
# hang directly under it with no address-family framing.  Accept both
# openers so a legacy config's VRFs aren't dropped from routing_instances.
# The trailing ``\s*$`` keeps this disjoint from the interface-level
# ``ip vrf forwarding <name>`` membership line (two tokens after ``ip vrf``,
# and that line is indented — this header is column-0).
_VRF_DEFINITION_RE = re.compile(
    r"^(?:ip\s+vrf|vrf\s+definition)\s+(\S+)\s*$", re.IGNORECASE,
)
# ``(\S.*)`` (not ``(.+)``) so the ``\s+`` separator and the value can't both
# match the same spaces -- the polynomial-ReDoS overlap CodeQL flagged
# (py/polynomial-redos #127).  The consumer ``.strip()``s the group, so a
# non-space first char is behaviour-identical for any real description.
_VRF_DESCRIPTION_RE = re.compile(
    r"^\s+description\s+(\S.*)$", re.IGNORECASE,
)
_VRF_RD_RE = re.compile(
    r"^\s+rd\s+(\S+)\s*$", re.IGNORECASE,
)
# ``route-target both X`` is shorthand for "import X" + "export X" —
# canonicalise by appending to BOTH lists.
_VRF_RT_RE = re.compile(
    r"^\s+route-target\s+(import|export|both)\s+(\S+)\s*$",
    re.IGNORECASE,
)

# ``vrf forwarding <name>`` inside an interface stanza assigns the
# interface to a VRF.  IOS-XE legacy form is ``ip vrf forwarding
# <name>``; both still appear in real captures.
_IFACE_VRF_FORWARDING_RE = re.compile(
    r"^\s+(?:ip\s+)?vrf\s+forwarding\s+(\S+)\s*$", re.IGNORECASE,
)

# Heuristic: a VRF whose name matches one of these is semantically the
# device's out-of-band management VRF.  Cisco operator convention is
# ``Mgmt-vrf`` (the default OOBM VRF on Catalyst 9000 / 9300 / 9500
# platforms) but real captures also use ``mgmt``, ``management``,
# ``MGMTVRF``, ``mgmt_vrf``, etc.  Matching is case-insensitive on the
# canonical regex form ``mgmt(-_)?vrf?`` plus the bare names ``mgmt`` /
# ``management``.  Conservative on purpose — we only promote when the
# VRF name is unambiguously management, never on user-defined VRFs
# that merely START with ``Mgmt`` (e.g. ``MgmtTenant_A``).
_MGMT_VRF_RE = re.compile(
    r"^(?:mgmt[-_]?vrf|management(?:[-_]?vrf)?|mgmt)$",
    re.IGNORECASE,
)


#: The port a Catalyst has for its management, whose name reads as any
#: front port's: only the VRF it is in says which it is.
_MANAGEMENT_PORT = "gigabitethernet0/0"

#: What other platforms call theirs, in lower case.  "The Gigabit Ethernet
#: Management port is always GigabitEthernet0" (Cisco, on the ASR 920);
#: ``FastEthernet0`` is the 2960-X's (Cisco, "Configuring the Ethernet
#: Management Port").  ``FastEthernet1`` in ``mgmtVrf`` is a Catalyst
#: 4500's by a config in Cisco's community, and by no page of Cisco's
#: that was read.  A small router has front ports of these names.
_OTHER_MANAGEMENT_PORTS = frozenset({"gigabitethernet0", "fastethernet0", "fastethernet1"})

#: The VRFs that Cisco's own software makes for the management port, in
#: lower case: ``Mgmt-intf`` "is dedicated to the Management Ethernet
#: interface; no other interfaces can join this VRF" (Cisco, ASR 1000),
#: a Catalyst has ``Mgmt-vrf``, a Catalyst 4500 ``mgmtVrf``.  An operator
#: may put a router's front port in a VRF called ``management``.
_MADE_FOR_MANAGEMENT = frozenset({"mgmt-intf", "mgmt-vrf", "mgmtvrf"})


def _is_the_management_port(name: str, vrf_name: str) -> bool:
    """Whether the port *name* in the VRF *vrf_name* is the device's
    management port.

    :func:`_parse_interfaces` gives such a port ``kind="mgmt"``, so that
    the port translation gives it the target's management port (AOS-S
    ``oobm``, say).  :data:`_MANAGEMENT_PORT` is one in any VRF whose name
    says management (``_MGMT_VRF_RE``) and in ``Mgmt-intf``, a port of
    :data:`_OTHER_MANAGEMENT_PORTS` only in a VRF of
    :data:`_MADE_FOR_MANAGEMENT`.
    """
    made = vrf_name.lower() in _MADE_FOR_MANAGEMENT
    if name.lower() == _MANAGEMENT_PORT:
        return made or bool(_MGMT_VRF_RE.match(vrf_name))
    return made and name.lower() in _OTHER_MANAGEMENT_PORTS


# ---------------------------------------------------------------------------
# Text that is no line of the config
# ---------------------------------------------------------------------------

#: A line that opens a body of text written between two delimiters, up
#: to the delimiter (Cisco: "one or more blank spaces and a delimiting
#: character", "terminating the message with the second occurrence of
#: the delimiting character").  In column 0: ``banner`` and a type
#: (``exec``, ``incoming``, ``login``, ``motd``, ``prompt-timeout``,
#: ``slip-ppp``, ``config-save``), or ``banner`` and the delimiter
#: itself (a MOTD banner: the word after ``banner`` is no type, nor
#: ``text`` / ``title``); ``aaa authentication banner`` /
#: ``fail-message``; ``menu <name> title`` / ``prompt``; and
#: ``busy-message <host>`` (O'Reilly's *Cisco IOS in a Nutshell*: "The
#: delimiter marks the beginning and end of the message" -- a
#: third-party book; that IOS-XE takes the command is not established).
#: At any indentation, since neither is a command of the top level: a
#: line's ``vacant-message`` / ``refuse-message``, and a web
#: authentication parameter map's ``banner text`` / ``banner title``.
#: The device prints those indented; a text whose indentation was lost
#: has them in column 0, where ``text`` and ``title`` after ``banner``
#: are still those words, never a delimiter.  The match ends where the
#: delimiter begins.  A keyword with nothing after it (``banner motd``,
#: a bare ``vacant-message``) opens nothing, nor does a ``no`` form, nor
#: ``exec-banner`` / ``motd-banner``.
_OPENS_A_DELIMITED_BODY_RE = re.compile(
    r"^(?:banner[ \t]+"
    r"(?:(?:exec|incoming|login|motd|prompt-timeout|slip-ppp|config-save)[ \t]+"
    r"|(?!(?:exec|incoming|login|motd|prompt-timeout|slip-ppp|config-save|text|title)(?![^ \t])))"
    r"|aaa[ \t]+authentication[ \t]+(?:banner|fail-message)[ \t]+"
    r"|menu[ \t]+[^ \t]+[ \t]+(?:title|prompt)[ \t]+"
    r"|busy-message[ \t]+[^ \t]+[ \t]+"
    r"|[ \t]*(?:vacant-message|refuse-message|banner[ \t]+(?:text|title))[ \t]+)"
    r"(?=[^ \t])",
    re.IGNORECASE,
)
#: ``macro name <name>`` in column 0 opens a macro, whose commands are
#: printed as they were typed, in column 0 or not, up to a line that is
#: ``@`` (Cisco: "Use the @ character to end the macro").  The commands
#: run when the macro is applied; they are not configuration in force.
#: (Cisco documents ``macro name`` for the Catalyst switches of IOS;
#: that IOS-XE prints it the same way is inferred.)
_OPENS_A_MACRO_RE = re.compile(r"^macro[ \t]+name[ \t]+[^ \t]", re.IGNORECASE)
#: ``crypto isakmp client configuration group <name>`` in column 0 opens
#: an Easy VPN server's group, which ends at the next line that begins
#: in column 0.  An indented ``banner`` in it opens a body written
#: between two delimiters, as the global ``banner`` does: Cisco's Easy
#: VPN configuration guide gives ``banner c banner-text c``, typed in
#: ISAKMP group configuration mode.  No Cisco page shows it printed;
#: that a device prints ``^C`` round its text, as it does round every
#: global banner's, is inferred, and the body is read as a global
#: banner's is either way -- to the next occurrence of the delimiter
#: after ``banner``, the two characters ``^C`` as one.  In the group,
#: ``text`` and ``title`` after ``banner`` are no web authentication
#: words: the first character is the delimiter, as the device takes a
#: typed one.  A group's ``banner`` whose indentation was lost is a
#: column-0 ``banner``, read the same way.
_OPENS_A_GROUP_RE = re.compile(
    r"^crypto[ \t]+isakmp[ \t]+client[ \t]+configuration[ \t]+group[ \t]+[^ \t]",
    re.IGNORECASE,
)
_OPENS_A_GROUP_BANNER_RE = re.compile(r"^[ \t]+banner[ \t]+(?=[^ \t])", re.IGNORECASE)
#: ``macro auto execute <trigger>`` in column 0 with a brace on its line
#: opens an Auto Smartports macro whose body is a shell function written
#: between braces, run when the trigger fires (Cisco: ``macro auto
#: execute event_trigger {function body}``).  No printed form of it was
#: found, and a function can hold braces of its own (``${VAR}``), so
#: where its body ends -- and so where the configuration goes on --
#: cannot be told: such a line is refused (:data:`AUTO_MACRO_MESSAGE`).
#: The forms with no body (``builtin``, ``remote``) hold no brace, and
#: open nothing.
_OPENS_AN_AUTO_MACRO_RE = re.compile(r"^macro[ \t]+auto[ \t]+execute[ \t]", re.IGNORECASE)

#: The delimiter IOS prints for every ``banner`` and ``aaa
#: authentication`` text, whatever was typed: the two characters ``^``
#: and ``C``.  No Cisco page says so; every committed and published
#: printout shows it, and Ansible's ``ios_banner`` reads it so (no
#: committed capture holds the byte 0x03).  It is ONE delimiter: a body
#: ends at the next ``^C``, and a ``^`` alone in it is text.  That is
#: what the device holds (the printer writes ``^C`` round the stored
#: text); Batfish and ciscoconfparse2 end the body at a ``^`` alone,
#: which is how the device would read the printed text if it were
#: loaded again (Cisco does not say; inferred).  The two differ only for
#: a body that holds a ``^`` with no ``C`` after it.  A web
#: authentication ``banner text`` / ``title`` is printed with a caret
#: before the TYPED character (Cisco: "The caret symbol (^) displays in
#: the configuration output before the delimiting character that you
#: entered"), so ``^c`` there is a caret, and ends at the next one.
_PRINTED_DELIMITER = "^C"
#: What a device writes round a stored text.  A text that holds one
#: ends there, early, and the one the device wrote after it is left on
#: a line outside every body (:data:`ORPHAN_MESSAGE`).
_DEVICE_DELIMITERS = (_PRINTED_DELIMITER, "\x03")

#: Said of a body that is still open at the end of the text.  It quotes
#: nothing of the text, and names no delimiter: the delimiter is the
#: operator's.
UNENDED_BODY_MESSAGE = (
    "cisco_iosxe_cli: line {line} opens a block of text -- a banner, "
    "a menu title or prompt, a line's vacant or refuse message, a busy "
    "message, a web authentication banner, or a macro -- that runs to "
    "the end of this text: a banner and the others end at the next "
    "occurrence of the delimiter written after their keyword (the "
    "device prints a banner's as a caret and a capital C), and a macro "
    "at a line that is `@`, and the last one opened has none.  Read as "
    "it stands, every line after line {line} is text, and no line of it "
    "is configuration.  Paste the output of `show running-config` whole."
)
#: Said of a line outside every body that holds what a device writes
#: round a stored text, after a body that delimiter opened.
ORPHAN_MESSAGE = (
    "cisco_iosxe_cli: line {line} is outside every banner, and holds "
    "what ends one (a caret and a capital C, as the device prints it, "
    "or the byte 3): the text of the banner that line {opened} opens "
    "holds it too, and so ended before its end, and where it really "
    "ends, and where the configuration goes on, cannot be told.  Change "
    "the banner on the device so that its text does not hold those "
    "characters, or remove the banner's lines from the text you paste."
)
#: Said of a line that opens an Auto Smartports macro with a body
#: (:data:`_OPENS_AN_AUTO_MACRO_RE`).  It quotes nothing of the text.
AUTO_MACRO_MESSAGE = (
    "cisco_iosxe_cli: line {line} opens an Auto Smartports macro, "
    "`macro auto execute` with a body in braces: a shell function that "
    "runs when its event fires, and is not configuration in force.  How "
    "a device prints that body, and so where it ends, is not "
    "established, and read as lines of the config a line of it would "
    "be configuration on the target.  Paste the output of `show "
    "running-config` with the macro's lines removed: this line, the "
    "lines of its body and the line of its closing brace."
)

#: Said of a text with no indentation whose stanzas have their bodies
#: at the left margin (:func:`_refuse_a_flat_text`).  It quotes
#: nothing of the text, and gives this parser's reason, not the
#: device's: what the device makes of such a text is not established
#: here.
FLAT_TEXT_MESSAGE = (
    "cisco_iosxe_cli: this text has no indentation.  No line but a comment "
    "begins with white space.  `show running-config` prints the lines of a "
    "stanza indented under it, and this parser tells which lines "
    "belong to a stanza by their indentation, so it cannot tell where "
    "a stanza of this text ends: line {line} opens one, and the line "
    "after it is at the left margin.  "
    "Paste the output of `show running-config` as the device prints "
    "it, with its indentation."
)


def _is_the_macros_end(text: str, number: int) -> bool:
    """Whether *text* is ``@``, white space after it allowed."""
    return text.rstrip() == "@"


def _openers() -> Callable[[str, int], Body | None]:
    """The ``opens`` of one pass (:func:`without_banner_bodies`).

    It remembers the line of the last body each of
    :data:`_DEVICE_DELIMITERS` opened, and refuses a later line outside
    every body that holds that delimiter (:data:`ORPHAN_MESSAGE`).  Not
    seen so: a stored text whose part after its own ``^C`` opens another
    body, which then takes the ``^C`` the device wrote for its end.  It
    remembers too whether the lines are in an Easy VPN group
    (:data:`_OPENS_A_GROUP_RE`), whose indented ``banner`` opens a body;
    and it refuses a line that opens an Auto Smartports macro with a
    body (:data:`AUTO_MACRO_MESSAGE`).
    """
    opened: dict[str, int] = {}
    in_group = False

    def opens(text: str, number: int) -> Body | None:
        nonlocal in_group
        # A line in column 0 ends a group, or opens one.
        if text[:1] not in ("", " ", "\t"):
            in_group = _OPENS_A_GROUP_RE.match(text) is not None
        match = _OPENS_A_GROUP_BANNER_RE.match(text) if in_group else None
        if match is None:
            match = _OPENS_A_DELIMITED_BODY_RE.match(text)
        if match is not None:
            rest = text[match.end():]
            delimiter = _PRINTED_DELIMITER if rest.startswith(_PRINTED_DELIMITER) else rest[0]
            if delimiter in _DEVICE_DELIMITERS:
                opened[delimiter] = number
            # ``banner motd ^Ctext^C``: the body ends on its own line.
            return Body(ends_anywhere(delimiter), ended=delimiter in rest[len(delimiter):])
        if _OPENS_A_MACRO_RE.match(text):
            return Body(_is_the_macros_end)
        if _OPENS_AN_AUTO_MACRO_RE.match(text) and "{" in text:
            raise ParseError(
                AUTO_MACRO_MESSAGE.format(line=number),
                path=f"line {number}", snippet="",
            )
        for delimiter, at in opened.items():
            if delimiter in text:
                raise ParseError(
                    ORPHAN_MESSAGE.format(line=number, opened=at),
                    path=f"line {number}", snippet="",
                )
        return None

    return opens


def without_banner_bodies(raw: str) -> str:
    """*raw* with every line of each banner and other body of text made
    empty, keeping its number (:func:`.._scanner.without_text_bodies`).

    A body written between two delimiters (:data:`_OPENS_A_DELIMITED_BODY_RE`)
    ends at the first occurrence of the delimiter after the one that
    opens it, anywhere (:func:`.._scanner.ends_anywhere`): on the line
    that opens it, in the middle of a later line, or at its start.  The
    delimiter is the first character after the keyword that is not
    white space, compared by case; the two characters ``^C`` are one
    (:data:`_PRINTED_DELIMITER`).  An Easy VPN group's ``banner``, indented
    under ``crypto isakmp client configuration group``
    (:data:`_OPENS_A_GROUP_BANNER_RE`), is read the same way; its printed
    form is inferred.  A macro (:data:`_OPENS_A_MACRO_RE`) ends at a line
    that is ``@``.  An Auto Smartports macro with a body (``macro auto
    execute``, :data:`_OPENS_AN_AUTO_MACRO_RE`) is refused: where it
    ends cannot be told.  Not handled: ``crypto pki certificate chain``
    (its body is hexadecimal words and ``quit``, indented, which no
    reader takes).

    Raises:
        ParseError: A body has no end before the end of the text; a
            line of one ends in another character than a line feed; a
            line outside every body holds what a device writes round
            a banner's text, after a banner it opened
            (:data:`ORPHAN_MESSAGE`); or a line opens an Auto Smartports
            macro with a body (:data:`AUTO_MACRO_MESSAGE`).  Each
            message names the line and quotes nothing of the text.
    """
    return without_text_bodies(raw, _openers(), UNENDED_BODY_MESSAGE, codec="cisco_iosxe_cli")


def _refuse_a_flat_text(raw: str) -> None:
    """Raise :class:`ParseError` for a text with no indentation whose
    stanzas have their bodies at the left margin.

    This parser reads a stanza's lines by their indentation.  Without it, it
    read a body line as a line of the top level: every interface address,
    description and VLAN membership was lost, and every VLAN name, and no
    job said a line was not read.  Reading such a text by the mode each
    command leaves open, as the CLI is typed into, would need every mode's
    words, which no vendor page lists; what the device itself makes of such
    a text is not established here.  So it is refused, in this parser's
    words.  The shape is :func:`.._scanner.first_flat_stanza`'s, with this
    parser's headers (:data:`_STANZA_HEADERS`): a text with SOME lines
    dedented is read by its indentation.  Any white space in front of a line
    is indentation, a no-break space among them: the readers ask
    ``str.isspace`` and ``\\s``, and read a text so indented as it was
    printed.

    Raises:
        ParseError: For a text of that shape.  The message gives the
            number of the line that opens the first such stanza and
            quotes nothing of the text.
    """
    # The module's tuple, read at the call: a test that changes it
    # changes what is asked.
    flat_at = first_flat_stanza(raw, _STANZA_HEADERS, any_white_space=True)
    if flat_at is not None:
        raise ParseError(
            FLAT_TEXT_MESSAGE.format(line=flat_at),
            path=f"line {flat_at}", snippet="",
        )


def parse_intent(raw: str) -> CanonicalIntent:
    """Parse IOS-XE ``show running-config`` output into a
    :class:`CanonicalIntent`.

    Raises:
        ParseError: If the input doesn't look like IOS config at all
            (e.g. XML or JSON); or if a banner, or another body of text,
            cannot be told from the configuration
            (:func:`without_banner_bodies`); or if the text has no
            indentation (:func:`_refuse_a_flat_text`).
    """
    if not raw.strip():
        raise ParseError(
            "cisco_iosxe_cli: empty input",
            snippet="",
        )
    # A banner (or a menu's text, a line's message, a macro) is text,
    # never lines of the config: every reader below -- the shape check
    # and the keyword stanzas among them -- is given the text with each
    # body's lines empty, each keeping its number.
    # ``given``: the length of the text as it came, for the debug line
    # at the end.
    given = len(raw)
    raw = without_banner_bodies(raw)
    # Shape sanity: reject XML / JSON early so the operator gets a
    # clean error instead of a "completed with zero supported paths"
    # near-empty render.  Uses the shared shape helper so leading
    # shell echo / banners / motd lines don't bypass the check
    # (Round 4.2 fix — pre-helper, ``stripped.startswith("<")`` missed
    # captures with leading ``cat /conf/config.xml\\n<?xml ...`` framing).
    shape = detect_input_shape(raw)
    if shape is not None:
        raise ParseError(
            f"cisco_iosxe_cli: input looks like {shape.upper()}, "
            f"not IOS CLI.  Use the cisco_iosxe (NETCONF) codec for "
            f"XML input.",
            snippet=raw.lstrip()[:120],
        )
    # A text with no indentation is refused in words, before any
    # reader takes a stanza's body for lines of the top level.
    _refuse_a_flat_text(raw)
    # Each line in column 0 that no reader below takes is a row, asked
    # before any stanza is taken out so that a row's line number is the
    # line's in the text that was pasted; the rows go after every other.
    top_level = _rows_for_what_no_reader_takes(raw)
    # An interface template an interface binds (``source template``) is
    # written out into the interface's stanza, ahead of the interface's
    # own lines, which hold; the template's stanza goes, and a template
    # the text does not define is a row.  Unread, a port that took its
    # mode and its VLANs from a template had neither on any target.
    raw, profile_rows = with_profiles_written_out(
        raw,
        keyword="template",
        opens=_template_opened,
        takes=_template_sourced,
        absent=(
            "an interface sources it, and the text does not define it: a "
            "built-in template is printed only once it is changed; not translated"
        ),
    )

    intent = CanonicalIntent(
        source_vendor="cisco_iosxe",
        source_format="cli-ios",
    )

    # A stanza whose header begins with a keyword (``interface range
    # ...``, ``interface breakout ...``) names no interface: read as
    # one it was an interface called ``range`` or ``breakout``.  Nor
    # does a header with a range or a list where a name goes
    # (``interface GigabitEthernet1/0/1 - 2``) name ONE.  Such a stanza
    # is taken out of the text every reader below is given and is not
    # translated, and its header line is a row of
    # ``dropped_tier3_sections``, which holds the job where lines of a
    # range are lost.
    raw, headers = without_keyword_or_range_stanzas(raw)
    # So is a sub-interface whose tag statement is not read whole
    # (``second-dot1q any``, a range or a list): written with its first
    # tag alone it was another sub-interface on every target.  Its row
    # says the statement.
    raw, unread = without_unread_tags(raw, _is_tag_statement, _tags_read)
    intent.dropped_tier3_sections = [
        *profile_rows, *keyword_stanza_rows(headers), *unread,
    ]

    # System-level fields
    intent.hostname = _extract_hostname(raw)
    intent.source_version = _extract_version(raw)
    # The zone of the last ``clock timezone`` line, the one the device
    # keeps: an offset all year where no ``clock summer-time`` is
    # stated, and a row otherwise.
    intent.timezone, zone_rows = clock_offset_zone(
        [m.group(1) for m in _CLOCK_TIMEZONE_RE.finditer(raw)],
        minutes_optional=True,
        summer_time=_CLOCK_SUMMER_TIME_RE.search(raw) is not None,
    )
    intent.dropped_tier3_sections += zone_rows

    # Top-level system services: domain name, DNS resolvers, NTP
    # servers.  Mirrors arista_eos prior art — same wire syntax in the
    # IOS family.  Without these, a Cisco-CLI capture round-tripping
    # through any other codec drops these fields silently.
    _parse_globals(raw, intent)

    # The switch's anycast MAC in the NX-OS form this codec wrote up to
    # 0.8.2; the interface's marker of that form is handled inside
    # :func:`_parse_interfaces`.
    m = _anycast_mac_read(raw)
    if m:
        intent.anycast_gateway_mac = _normalise_mac_to_colon_hex(m.group("mac"))

    # VRF definitions (``vrf definition <name>`` top-level stanzas).
    # Per-interface ``vrf forwarding <name>`` membership is set by
    # :func:`_parse_interfaces`; this helper harvests the parent
    # declarations + their RD / RT metadata.
    intent.routing_instances = _parse_routing_instances(raw)

    # Interfaces.  An HSRP statement the tree does not hold is said, a
    # row for each kind (``standby timers``, ``standby track``, ...).
    # So is a tunnel's end, mode or setting that is not read.
    standby_unread = Unread("standby")
    vrrp_unread = Unread("vrrp")
    unread_tunnel: dict[str, list[str]] = {}
    decremented: dict[tuple[str, int], dict[str, int]] = {}
    vrrp_blocks = _VrrpBlocks()
    modes = ModesNotHeld(
        "the port is written in no mode, and on most targets in no VLAN",
        "cisco_iosxe_cli",
    )
    own_macs: dict[str, tuple[str, bool]] = {}
    stated = AddressLines()
    intent.interfaces = _parse_interfaces(
        raw, standby_unread, vrrp_unread, unread_tunnel, decremented, vrrp_blocks, modes,
        own_macs, stated,
    )
    intent.dropped_tier3_sections.extend(modes.rows())
    intent.dropped_tier3_sections.extend(rows_of_headers(
        raw, _IFACE_RE.match, _header_name, intent.interfaces,
    ))
    intent.dropped_tier3_sections.extend(
        _tracked_objects_resolved(raw, intent.interfaces, decremented),
    )
    intent.dropped_tier3_sections.extend(layer_two_rows(
        raw, _IFACE_RE.match, _header_name, _LAYER_TWO,
    ))
    intent.dropped_tier3_sections.extend(_one_native_per_port(intent.interfaces))
    intent.dropped_tier3_sections.extend(standby_unread.rows())
    intent.dropped_tier3_sections.extend(vrrp_unread.rows())
    intent.dropped_tier3_sections.extend(_unread_tunnel_rows(unread_tunnel))
    intent.dropped_tier3_sections.extend(stated.finish(intent.interfaces))
    intent.dropped_tier3_sections.extend(vrrp_blocks.rows())
    intent.dropped_tier3_sections.extend(
        left_out_rows(vrrp_blocks.left_out, rest="disabled-vrrp"),
    )
    intent.dropped_tier3_sections.extend(_vrrp_v3_held(raw, intent.interfaces))

    # VXLAN-EVPN overlay (promotion #16).  ``interface nve1`` was
    # intercepted by _parse_interfaces (no generic CanonicalInterface);
    # its overlay body + the ``vlan configuration`` VLAN↔VNI bindings are
    # harvested here.  L3VNIs land on the matching routing_instance's
    # l3_vni (parsed just above), so this must run after routing_instances.
    intent.vxlan_vnis, _l3vni_by_vrf, vtep_rows = _parse_vxlan(raw)
    intent.dropped_tier3_sections.extend(vtep_rows)
    for ri in intent.routing_instances:
        if ri.name in _l3vni_by_vrf:
            ri.l3_vni = _l3vni_by_vrf[ri.name]

    # The interfaces a ``mac-address`` makes an anycast gateway: after the
    # VLANs' VNIs, which say it, and before the VLAN records take the
    # interfaces' addresses.
    intent.dropped_tier3_sections.extend(_gateways_by_their_mac(intent, own_macs))

    # VLANs (top-level `vlan N / name X` stanzas)
    vlans = _parse_vlans(raw)
    intent.vlans = vlans.vlans
    intent.dropped_tier3_sections.extend(vlans.rows())

    # Synthesize VLAN records for any `interface Vlan<N>` SVIs that
    # didn't have a matching top-level stanza.  Without this, VLAN-
    # centric downstream codecs (Aruba, OPNsense) can't find the
    # SVI's IP and silently drop it.  See translator-plans.txt
    # "KNOWN DATA-LOSS BUGS / BUG 1".
    _synthesize_vlans_from_svis(intent)

    # Static routes.  One the router does not install is left out,
    # and a row says so; so is one whose next hop is in another VRF
    # or comes from DHCP.
    intent.static_routes, routes_left_out, route_rows = _parse_static_routes(raw)
    intent.dropped_tier3_sections.extend(
        left_out_rows(routes_left_out, rest="distance-255"),
    )
    intent.dropped_tier3_sections.extend(route_rows)

    # SNMP (Tier 2); a community a view or an ACL restricts is a row.
    intent.snmp, community_rows = _parse_snmp(raw)
    intent.dropped_tier3_sections.extend(community_rows)

    # Local users (Tier 2).
    intent.local_users, account_rows = _accounts_with_their_limits(
        raw, _parse_local_users(raw),
    )
    intent.dropped_tier3_sections.extend(account_rows)

    # DHCP server pools (Tier 2): what each hands out, and on which
    # interface, from the interfaces read above.
    intent.dhcp_servers, pool_rows, pools_left_out = _parse_dhcp_pools(
        raw, intent.interfaces,
    )
    intent.dropped_tier3_sections.extend(pool_rows)
    intent.dropped_tier3_sections.extend(
        left_out_rows(pools_left_out, rest="disabled"),
    )

    # RADIUS servers (Tier 2).  Handles both modern named-server
    # syntax and legacy `radius-server host` one-liner.  A server that
    # only a group of a VRF asks is in no output, and is said.
    radius_servers = _parse_radius_servers(raw)
    intent.radius_servers, radius_rows = servers_by_table(raw, radius_servers)
    intent.dropped_tier3_sections.extend(radius_rows)
    intent.dropped_tier3_sections.extend(
        rows_of_servers_not_read(raw, (name for name, _server in radius_servers)),
    )
    intent.dropped_tier3_sections.extend(rows_of_server_groups(raw, a_vrf_is_said=True))

    # LAGs (Tier 2) — both the `interface Port-channelN` declaration
    # and the per-member `channel-group N mode M` lines contribute.
    # See translator-plans.txt BUG 2.
    intent.lags = members_as_recorded(_parse_lags(raw, intent), intent.interfaces)

    # Bug 3 transpose: mirror per-port switchport state into the
    # VLAN-centric tagged_ports / untagged_ports lists so VLAN-
    # centric renderers (Aruba, OPNsense) can emit the membership.
    # Without this, per-interface `switchport access vlan 20` /
    # `switchport trunk allowed vlan 11,20` never reaches the
    # target config.  See translator-plans.txt BUG 3.
    #
    # Phantom-VLAN guard: ``project_switchport_to_vlan`` synthesises
    # bare :class:`CanonicalVlan` records for any VID referenced by a
    # ``switchport ... vlan`` line that didn't have a matching top-
    # level ``vlan <N>`` stanza (or SVI).  The shared transform's
    # built-in guard only suppresses synthesis for the exact full
    # ``1-4094`` / ``2-4094`` "trunk all" sentinel; partial wide ranges
    # (e.g. ``switchport trunk allowed vlan 100-3000``) silently
    # inflate ``tree.vlans`` from a handful of legitimate entries to
    # thousands of phantom records — flagged by the arista_eos source
    # Phase 4b agent as a top-3 fix (15 source VLANs → 4093 canonical
    # VLANs in the worst real-capture case).  Snapshot the legitimate
    # VLAN ids (explicit stanzas + SVI-synthesised) BEFORE projection,
    # then prune any VLAN whose id wasn't in the snapshot AFTER.  The
    # ``tagged_ports`` / ``untagged_ports`` membership info added to
    # the surviving VLANs is preserved — only the phantom-only entries
    # introduced by the projection get dropped.  ``trunk_allowed_vlans``
    # on the per-interface side is not touched by this guard, so the
    # full L2 attribute round-trips back out unchanged.
    # "Legitimate" = explicit ``vlan <N>`` stanzas + SVIs (already in
    # ``intent.vlans``) PLUS every VID a port is bound to as an ``access``
    # or trunk ``native`` VLAN.  Those access/native VIDs are single,
    # operator-declared VLANs (the C9300 running-config case: VLANs used
    # only via ``switchport access vlan 20`` with the database in
    # ``vlan.dat`` and no SVI) — keeping them recovers the real VLANs while
    # still pruning VIDs that appear solely in a WIDE ``trunk allowed``
    # range as possible phantoms.  A narrow trunk-allowed list is itself a
    # specific declaration, so its members are kept too.
    from ...canonical.transforms import (
        project_switchport_to_vlan,
        switchport_declared_vlan_ids,
    )
    # See ``canonical.transforms.switchport_declared_vlan_ids``.
    legitimate_vlan_ids = (
        {v.id for v in intent.vlans} | switchport_declared_vlan_ids(intent)
    )
    project_switchport_to_vlan(intent, keep=legitimate_vlan_ids)
    intent.vlans = [v for v in intent.vlans if v.id in legitimate_vlan_ids]

    intent.dropped_tier3_sections.extend(top_level)

    # The VTEP's source interface sends from its first address: the
    # address a target that states one (AOS-CX, VyOS) writes.
    vtep_source_by_its_interface(intent)

    # Parse-end summary: lets ops answer "did parse succeed?" from
    # a debug-level log line without needing to inspect the
    # response JSON.  Zero counts across the board on a non-empty
    # input usually mean a grammar the codec doesn't handle —
    # same signal the real-capture harness enforces at test time.
    logger.debug(
        "cisco_iosxe_cli parsed: hostname=%r ifaces=%d vlans=%d "
        "routes=%d lags=%d users=%d snmp=%s (input=%d chars)",
        intent.hostname,
        len(intent.interfaces),
        len(intent.vlans),
        len(intent.static_routes),
        len(intent.lags),
        len(intent.local_users),
        "yes" if intent.snmp else "no",
        given,
    )
    return intent


def _gateways_by_their_mac(
    intent: CanonicalIntent, own_macs: dict[str, tuple[str, bool]],
) -> list[str]:
    """Give each interface of *own_macs* that is a distributed anycast
    gateway its ``virtual_gateway_address``, and say the others.

    IOS-XE has no word for such a gateway.  Cisco's guides make one by
    the same address and the same ``mac-address`` on every switch, on the
    VLAN interface of a Layer 2 VNI (BGP EVPN) or on one with a ``lisp
    mobility`` line (LISP).  So an interface that states a MAC is read as
    one where its VLAN has a VNI here or it has that line, it has an IPv4
    address, and no VRRP or HSRP group makes a gateway of its own there.

    The MAC of the first is the switch's (``anycast_gateway_mac``) where
    no NX-OS line has stated one; another MAC is the address's own.

    Args:
        intent: The tree, with its interfaces and its VNIs.
        own_macs: By interface, the MAC it states and whether it has a
            ``lisp mobility`` line.

    Returns:
        The row of ``dropped_tier3_sections`` that names the interfaces
        whose MAC is not translated; none where every one is a gateway.
    """
    with_a_vni = {f"vlan{record.vlan_id}" for record in intent.vxlan_vnis}
    others: list[str] = []
    for iface in intent.interfaces:
        if iface.name not in own_macs:
            continue
        mac, lisp = own_macs[iface.name]
        in_a_fabric = lisp or iface.name.lower() in with_a_vni
        if not (in_a_fabric and iface.ipv4_addresses) or iface.vrrp_groups:
            others.append(iface.name)
            continue
        if not intent.anycast_gateway_mac:
            intent.anycast_gateway_mac = mac
        for address in iface.ipv4_addresses:
            address.virtual_gateway_address = address.ip
            if mac != intent.anycast_gateway_mac:
                address.virtual_gateway_mac = mac
    if not others:
        return []
    return [
        f"mac-address: {a_few_named(others)} -- a MAC an interface states "
        "is read only where it is that of an IPv4 anycast gateway: the VLAN "
        "interface of a Layer 2 VNI, or one with a `lisp mobility` line; "
        "not translated",
    ]


def _anycast_mac_read(raw: str) -> re.Match[str] | None:
    """The ``fabric forwarding anycast-gateway-mac`` line the parse
    reads, or ``None``: the first such line, where what it holds is a
    MAC (``_helpers._normalise_mac_to_colon_hex``)."""
    m = _FABRIC_AG_MAC_RE.search(raw)
    if m is None or not _normalise_mac_to_colon_hex(m.group("mac")):
        return None
    return m


def _extract_hostname(raw: str) -> str:
    m = _HOSTNAME_RE.search(raw)
    return m.group(1) if m else ""


def _extract_version(raw: str) -> str:
    """Return the IOS/IOS-XE release from the running-config ``version`` line.

    Stored as :attr:`CanonicalIntent.source_version` (metadata only); render
    synthesises its own preamble rather than echoing this, so it is
    informational.  Returns ``""`` for partial captures with no header.
    """
    m = _VERSION_RE.search(raw)
    return m.group(1) if m else ""


def _parse_globals(raw: str, intent: CanonicalIntent) -> None:
    """Harvest top-level system-services lines into ``intent``.

    Three cross-vendor scalars / lists currently dropped on the floor
    by the cisco_iosxe_cli parser before this helper landed:

    * ``ip name-server [vrf <name>] <ip> [<ip> ...]`` →
      :attr:`CanonicalIntent.dns_servers`.  Cisco accepts MULTIPLE
      servers space-separated on one line — split and extend.
    * ``ip domain name <fqdn>`` (modern) / ``ip domain-name <fqdn>``
      (legacy hyphenated form) → :attr:`CanonicalIntent.domain`.
      Both forms still surface in real captures.
    * ``ntp server [vrf <name>] <ip>`` →
      :attr:`CanonicalIntent.ntp_servers`.  One server per line
      (unlike name-server).  Mirrors arista_eos prior art.
    * ``logging <ip>`` / ``logging host [ipv4|ipv6|<vrf>] <ip>`` /
      ``logging vrf <name> host <ip>`` / ``logging server <ip>`` →
      :attr:`CanonicalIntent.syslog_servers`.  See :data:`_SYSLOG_LINE_RE`
      for why the harvest is an IP-literal guard rather than a keyword
      grammar — the ``logging`` keyword also introduces dozens of non-
      destination sub-commands.  De-duplicated, first-seen order preserved.

    A server a line reaches in a VRF (``vrf <name>``, any name:
    :data:`_VRF_WORDS`) is one the tree has no form for: a canonical
    server is an address, written in the target's global table.  Read
    past its VRF, a management VRF's resolver, time server or syslog
    server was written in the global table on every target, in a job
    that said nothing.  It is left out, and one row a kind says how
    many (:func:`~netcanon.migration.codecs._helpers.server_elsewhere_rows`).

    The helper mutates ``intent`` in place — keeps :func:`parse_intent`
    a flat sequence of phase calls.
    """
    elsewhere: dict[str, dict[tuple[str, str], None]] = {
        "dns": {}, "ntp": {}, "syslog": {},
    }
    for m in _TOP_NAME_SERVER_RE.finditer(raw):
        # Cisco allows multiple servers space-separated on one line:
        # ``ip name-server 1.1.1.1 8.8.8.8 9.9.9.9`` is three resolvers.
        words = m.group(1).split()
        if words[0].lower() in _VRF_WORDS:
            vrf = words[1] if len(words) > 1 else ""
            for token in words[2:]:
                elsewhere["dns"][(vrf, token)] = None
            continue
        for token in words:
            intent.dns_servers.append(token)
    m = _TOP_DOMAIN_RE.search(raw)
    if m:
        intent.domain = m.group(1)
    for m in _TOP_NTP_SERVER_RE.finditer(raw):
        if m.group(1) is not None:
            elsewhere["ntp"][(m.group(1), m.group(2))] = None
            continue
        intent.ntp_servers.append(m.group(2))
    seen_syslog = set(intent.syslog_servers)
    for m in _SYSLOG_LINE_RE.finditer(raw):
        # Harvest the first token on the ``logging`` line that is a valid
        # IPv4/IPv6 literal — that is the destination host.  Non-destination
        # sub-commands (buffer sizes, severities, message ids) carry no IP
        # token, so they contribute nothing.  De-dup, first-seen order
        # (``seen_syslog`` set-guard keeps it O(1) per line -- perf review P2).
        host = _syslog_host(m.group(1))
        if host is None:
            continue
        vrf = vrf_named(m.group(1).split(), _VRF_WORDS)
        if vrf is not None:
            elsewhere["syslog"][(vrf, host)] = None
            continue
        if host not in seen_syslog:
            seen_syslog.add(host)
            intent.syslog_servers.append(host)
    intent.dropped_tier3_sections.extend([
        *server_elsewhere_rows(
            "ip name-server", len(elsewhere["dns"]),
            "ip name-server vrf <name> <address> ...",
        ),
        *server_elsewhere_rows(
            "ntp server", len(elsewhere["ntp"]), "ntp server vrf <name> <host>",
        ),
        *server_elsewhere_rows(
            "logging host", len(elsewhere["syslog"]),
            "logging host <address> vrf <name>",
        ),
    ])


def _parse_routing_instances(raw: str) -> list[CanonicalRoutingInstance]:
    """Extract ``vrf definition <name>`` blocks from IOS config text.

    A Cisco IOS-XE VRF stanza looks like::

        vrf definition TENANT_A
         description tenant a
         rd 65000:1
         address-family ipv4
          route-target export 65000:1
          route-target import 65000:1
         exit-address-family

    We harvest::

        CanonicalRoutingInstance(
            name="TENANT_A",
            description="tenant a",
            route_distinguisher="65000:1",
            rt_exports=["65000:1"],
            rt_imports=["65000:1"],
        )

    The ``address-family`` / ``exit-address-family`` markers carry no
    canonical state on their own — they're wire-syntax framing for the
    nested route-target lines.  ``route-target both X`` is shorthand
    for "import X" + "export X" and we expand it canonically.

    Mirrors the block-walker pattern used by :func:`_parse_dhcp_pools`
    and :func:`_parse_radius_servers`: open on the header regex, absorb
    indented sub-lines, close on the first non-indented / ``!`` line.
    """
    def _on_line(line: str, current: CanonicalRoutingInstance) -> None:
        dm = _VRF_DESCRIPTION_RE.match(line)
        if dm:
            current.description = dm.group(1).strip()
            return
        rm = _VRF_RD_RE.match(line)
        if rm:
            current.route_distinguisher = rm.group(1)
            return
        rtm = _VRF_RT_RE.match(line)
        if rtm:
            direction = rtm.group(1).lower()
            rt = rtm.group(2)
            if direction in ("import", "both"):
                current.rt_imports.append(rt)
            if direction in ("export", "both"):
                current.rt_exports.append(rt)
            return

    # Loop skeleton (open on `vrf definition`, close on `!`/dedent, flush
    # at EOF) is the shared codecs/_scanner helper; the vendor regex
    # cascade above stays here.  The scratch IS the canonical record, so
    # ``build`` is the identity.  Cisco's ``exit-address-family`` is itself
    # indented so it doesn't close the VRF stanza (only the inner
    # address-family block, which we don't track) — the terminator
    # replicates the former rule exactly.  Behaviour-identical.
    return scan_stanzas(
        raw.splitlines(),
        is_header=_VRF_DEFINITION_RE.match,
        open_scratch=lambda m: CanonicalRoutingInstance(name=m.group(1)),
        on_line=_on_line,
        build=lambda ri: ri,
        is_terminator=lambda line: line.startswith("!") or (line and not line[0].isspace()),
    )


def _parse_vxlan(raw: str) -> tuple[list[CanonicalVxlan], dict[str, int], list[str]]:
    """Harvest the IOS-XE EVPN-VXLAN overlay (promotion #16).

    Returns ``(l2_records, l3vni_by_vrf, rows)``:

    * ``l2_records`` — one :class:`CanonicalVxlan` per VLAN↔VNI binding.
      The ``vlan_id → vni`` mapping comes from ``vlan configuration <N> /
      member [evpn-instance <M>] vni <V>``; the VTEP ``source-interface``
      and per-VNI ``mcast-group`` come from ``interface nve1``.  The VLAN
      an L3 VNI is on (``member vni <V>`` with no EVPN instance) is one of
      them, as it is of an NX-OS source: left out up to 0.8.2, it was in
      no output, and Cisco has the VNI of ``member vni <V> vrf <name>``
      match the one of that VLAN.  So is a binding whose VNI the VTEP has
      no line for, marked as one whose way to replicate broadcast is not
      stated (``_replication_unknown``).  A line of a run of VNIs says it
      of each; a VNI whose line is in a form that is not read is marked
      as that.
    * ``l3vni_by_vrf`` — ``{vrf_name: l3vni}`` from the ``interface nve1``
      ``member vni <V> vrf <name>`` lines (the L3VNI→VRF binding, wired onto
      :attr:`CanonicalRoutingInstance.l3_vni` by the caller).
    * ``rows`` — a Tier-3 row where a line that says how VNIs replicate
      is in a form that is not read.

    ``interface nve1`` itself is intercepted in :func:`_parse_interfaces`
    (``_open`` returns ``None``) so it never materialises as a generic
    interface; this function is the sole consumer of its overlay body.
    """
    # Pass 1: vni → vlan_id from ``vlan configuration <N> / member ... vni``.
    vlan_by_vni: dict[int, int] = {}
    current_vlan: int | None = None
    for line in ticked(raw.splitlines()):
        cm = _VLAN_CONFIG_RE.match(line)
        if cm:
            current_vlan = int(cm.group(1))
            continue
        if current_vlan is not None:
            mm = _VLAN_CONFIG_MEMBER_RE.match(line)
            if mm:
                vlan_by_vni[int(mm.group(1))] = current_vlan
                continue
            if line and not line[0].isspace():
                current_vlan = None

    # Pass 2: ``interface nve1`` — VTEP source, L2 mcast, L3VNI→VRF.
    vtep = Vtep()
    l3vni_by_vrf: dict[str, int] = {}
    in_nve = False
    for line in ticked(raw.splitlines()):
        im = _IFACE_RE.match(line)
        if im:
            in_nve = im.group(1).lower().startswith("nve")
            continue
        if line and not line[0].isspace():
            in_nve = False
            continue
        if not in_nve:
            continue
        sm = _NVE_SOURCE_IF_RE.match(line)
        if sm:
            vtep.source_interface = sm.group(1)
            continue
        vm = _NVE_MEMBER_RE.match(line)
        if vm:
            _member_line(vtep, vm.group(1), vm.group(2).split(), l3vni_by_vrf)

    how = vtep.replication(sorted(vlan_by_vni))
    records = []
    for vni in ticked([*vtep.one, *(vni for vni in vlan_by_vni if vni not in vtep.one)]):
        if vni not in vlan_by_vni:
            continue
        record = CanonicalVxlan(
            vlan_id=vlan_by_vni[vni],
            vni=vni,
            source_interface=vtep.source_interface,
            mcast_group=how[vni].group,
        )
        record._replication_unknown = how[vni].unknown
        records.append(record)
    return records, l3vni_by_vrf, vtep.rows()


def _member_line(
    vtep: Vtep, vnis: str, says: list[str], l3vni_by_vrf: dict[str, int],
) -> None:
    """Read one ``member vni`` line of ``interface nve1``.

    A VNI with no word after it, and one with ``ingress-replication``
    (``protocol bgp`` or not), is one BGP EVPN replicates.  ``vrf <name>``
    makes the VNI that VRF's L3 VNI.  A second address after a group is
    the last of a range of groups; Cisco says that the VNIs map to it one
    to one or many to one, and not which VNI has which group, so the line
    is not read.

    Args:
        vtep: What the stanza states so far; changed in place.
        vnis: The word after ``member vni``.
        says: The words after it.
        l3vni_by_vrf: The L3 VNI of each VRF; changed in place.
    """
    named = _VNIS_RE.fullmatch(vnis)
    if named is None:
        vtep.numbers_not_read()
        return
    said = vtep.member(named.group(1), named.group(2))
    kind = says[0].lower() if says else "ingress-replication"
    if kind == "vrf" and named.group(2) is None and len(says) > 1:
        # A VRF's has no VLAN's broadcast to replicate: nothing is missing.
        said.head_end = True
        l3vni_by_vrf[says[1]] = int(named.group(1))
    elif kind == "ingress-replication":
        said.head_end = True
    elif (
        kind in _GROUP_WORDS
        and _IPV4_RE.fullmatch("".join(says[1:2]))
        # A word after the group (``local-routing``) is no address.
        and not re.search(r"[.:]", "".join(says[2:3]))
    ):
        said.group = says[1]
    else:
        vtep.not_read(said)


def _on_an_ipv6_line(line: str, current: dict[str, Any], stated: AddressLines) -> bool:
    """Read *line* as the interface's IPv6 address, and give *stated* the
    words behind it (:meth:`.._address_lines.AddressLines.read`).

    IOS-XE uses CIDR form natively (``ipv6 address 2001:db8::1/64``) --
    unlike its dotted-mask IPv4 form.  ``ipv6 address fe80::1
    link-local`` has no prefix length, and takes the implicit /64.

    The scope is the address's own as well as the keyword's: RFC 4291
    §2.4 reserves fe80::/10, and carrier configs write ``ipv6 address
    FE80::.../126`` without the keyword.

    An address with a word that is not known (``anycast``) is left out:
    the word can say that the address is not the one that is written.

    Returns:
        Whether it is an ``ipv6 address`` line.
    """
    m = _IPV6_RE.match(line)
    if m is None:
        return False
    ip, slash, length = m.group(1).partition("/")
    tail = line[m.end():]
    link_local = "link-local" in tail.lower().split() or _is_link_local_v6(ip)
    if not (length.isdecimal() if slash else link_local):
        return True
    if stated.read(
        current["name"], " ".join(m.group(0).split()), tail, held=("link-local",),
    ):
        current["ipv6"].append({
            "ip": ip,
            "prefix_length": int(length) if slash else 64,
            "scope": "link-local" if link_local else "global",
        })
    return True


def _parse_interfaces(  # noqa: C901
    raw: str,
    standby_unread: Unread | None = None,
    vrrp_unread: Unread | None = None,
    unread_tunnel: dict[str, list[str]] | None = None,
    decremented: dict[tuple[str, int], set[str]] | None = None,
    vrrp_blocks: _VrrpBlocks | None = None,
    modes: ModesNotHeld | None = None,
    own_macs: dict[str, tuple[str, bool]] | None = None,
    stated: AddressLines | None = None,
) -> list[CanonicalInterface]:
    """Extract interface stanzas from IOS config text.

    Args:
        raw: The config text.
        standby_unread: Given what each interface's ``standby`` lines
            did not read, for the rows the caller makes of it.
        vrrp_unread: The same of its ``vrrp <group> authentication``
            lines.
        unread_tunnel: Given, by statement (``tunnel source dynamic``,
            ``tunnel mode``, ``tunnel key``), the interfaces whose
            tunnel states an end, a mode or a setting that is not read,
            for the rows the caller makes of it
            (:func:`_unread_tunnel_rows`).
        decremented: Given, by interface and VRRP group, each object
            the group tracks with its decrement, for
            :func:`_tracked_objects_resolved` to give the interface the
            object stands for.
        vrrp_blocks: Given what the VRRPv3 blocks did not read, and
            the groups shut in them, for the rows the caller makes
            of it (:class:`_VrrpBlocks`).  A shut group is left out
            whether or not it is given.
        modes: Given each ``switchport mode`` line, for the row the
            caller makes of a mode the tree does not hold
            (:class:`.._helpers.ModesNotHeld`).
        own_macs: Given, by interface, the MAC its ``mac-address`` line
            states and whether it has a ``lisp mobility`` line, for
            :func:`_gateways_by_their_mac`.
        stated: Given what each interface states of its addresses
            beside those of the tree, and the words behind each address,
            for the records and the rows
            (:class:`.._address_lines.AddressLines`).
    """
    if stated is None:
        stated = AddressLines()
    if unread_tunnel is None:
        unread_tunnel = {}
    if modes is None:
        modes = ModesNotHeld("", "cisco_iosxe_cli")
    # What each interface states about its trunk, by the name its
    # header writes: a stanza can be met twice, and the list is the
    # interface's.  So is its native VLAN, and the words that say a
    # native VLAN is sent tagged: ``vlan dot1q tag native`` for every
    # trunk, ``switchport trunk native vlan tag`` for one -- and ``no
    # switchport trunk native vlan tag``, by which one leaves the first.
    trunks = TrunksByName("cisco_iosxe_cli")
    # Up or shut is the interface's too, whichever stanza says it.
    states = UpOrDown()
    if tags_every_native_vlan(raw):
        trunks.native_is_tagged()

    def _open(m: re.Match[str]) -> dict[str, Any] | None:
        iface_name = _header_name(m)
        # VTEP (``interface nve1``) is a VXLAN-EVPN overlay container, not a
        # routed/switched port: its source-interface + member-vni sub-commands
        # are harvested by :func:`_parse_vxlan`.  Returning None leaves the
        # stanza open-but-unmaterialised (``scan_stanzas`` skips its indented
        # body while ``current is None``) so it does NOT become a generic
        # CanonicalInterface — mirrors cisco_nxos's nve1 interception
        # (promotion #16).
        if iface_name.lower().startswith("nve"):
            return None
        return {
            "name": iface_name,
            # Which interface the stanza is of, for ``trunks``: its header
            # line, not the name read from it.
            "trunk_key": trunks.key(m.string),
            "description": "",
            "enabled": True,
            "type": _infer_type(iface_name),
            "ipv4": [],
            "switchport_mode": None,
            "access_vlan": None,
            "voice_vlan": None,
            # ``None`` until an allowed line is read in THIS stanza,
            # then the interface's list so far: what tells an access
            # port from a port with trunk lines when the stanza is
            # built.  The record's own list is the interface's, given
            # when every stanza has been read (``trunks.settle``).
            "trunk_allowed": None,
            "trunk_native": None,
            "lag_member_of": None,
            "mtu": None,
            "ip_mtu": None,
            "ipv6_mtu": None,
            "ipv6": [],
            "vrf": "",
            "kind": "",
            "dhcp_client": False,
            "tunnel_type": "",
            # A tunnel's two ends (``_read_tunnel_end``).
            "tunnel_source_address": "",
            "tunnel_source_interface": "",
            "tunnel_destination": "",
            # VRRP groups: dict keyed by group_id so multiple sub-
            # commands on the same VRID converge on the same scratch
            # record.  Materialised into list[CanonicalVRRPGroup] at
            # :func:`_build_canonical_interface` time.
            "vrrp_groups": {},
            # The kinds of ``authentication`` line not read, by group.
            "vrrp_unread": [],
            # HSRP groups, from the ``standby`` lines (``.._hsrp``).
            "hsrp": Groups(),
            # The NX-OS anycast-gateway marker this codec wrote up to
            # 0.8.2: at stanza-close time every IPv4 address gets
            # ``virtual_gateway_address = ip``.
            "fabric_forwarding_anycast": False,
            # The interface's ``mac-address``, and whether it has a
            # ``lisp mobility`` line: what makes it an anycast gateway
            # (:func:`_gateways_by_their_mac`).
            "own_mac": "",
            "lisp_mobility": False,
            # The indent of the stanza's first body line: the
            # interface's own lines are there, a submode's deeper.
            "body_indent": None,
            # The VRRPv3 group whose ``address-family`` block is open
            # (:func:`_vrrp_af_body`), or ``None``.
            "vrrp_af": None,
        }

    def _native_line(line: str, current: dict[str, Any]) -> bool:
        """``switchport trunk native vlan N``, or the words that say
        whether the native VLAN is sent tagged.  ``True`` if *line*
        was one."""
        nm = _SWITCHPORT_TRUNK_NATIVE_RE.match(line)
        if nm:
            current["trunk_native"] = int(nm.group(1))
            trunks.native_line(current["trunk_key"])
            return True
        if tags_its_native_vlan(line):
            trunks.native_is_tagged(current["trunk_key"])
            return True
        if untags_its_native_vlan(line):
            trunks.native_is_tagged(current["trunk_key"], tagged=False)
            return True
        return False

    def _state_line(line: str, current: dict[str, Any]) -> bool:
        """The interface's ``description``, ``shutdown`` or ``no
        shutdown``.  ``True`` if *line* was one.  A ``shutdown`` or a
        ``no shutdown`` that stands deeper than the stanza's first line
        is a submode's (a ``service instance``, a VRRPv3 group) and
        says nothing of the port."""
        dm = _DESC_RE.match(line)
        if dm:
            current["description"] = dm.group(1).strip()
            return True
        up = _NO_SHUTDOWN_RE.match(line) is not None
        if up or _SHUTDOWN_RE.match(line):
            if len(line) - len(line.lstrip()) <= current["body_indent"]:
                states.line(current["name"], up=up)
            return True
        return False

    def _note_body_indent(line: str, current: dict[str, Any]) -> None:
        # The indent of the stanza's first body line: the
        # interface's own lines are there, a submode's deeper.
        if current["body_indent"] is None and line.strip():
            current["body_indent"] = len(line) - len(line.lstrip())

    def _on_ipv4_line(line: str, current: dict[str, Any]) -> bool:
        # An interface's IPv4 address: a static one, or ``ip address
        # dhcp``.  True when the line was one of them.
        im = _IP_RE.match(line)
        if im:
            ip_str = im.group(1)
            mask_str = im.group(2)
            prefix_len = _mask_to_prefix(mask_str, vendor="cisco_iosxe_cli")
            # IOS-XE accepts one primary + multiple secondary addresses
            # per interface (``ip address X.X.X.X MASK [secondary]``).
            # The render-side companion in :mod:`.render` re-derives the
            # ``secondary`` keyword *positionally* (index>=1), so cisco
            # self-round-trips are unaffected by the flag below.  We DO
            # capture ``is_secondary`` into the canonical model now (R-13)
            # so the fact survives a cross-vendor hop to a codec whose
            # render honours the flag explicitly (e.g. arista_eos's plain
            # ``ip address`` branch).  Per Cisco IP Addressing Services
            # Configuration Guide, IOS-XE 17.x — ``ip address ip-address
            # mask [secondary [vrf vrf-name]]``.
            tail = line[im.end():]
            stated.read(
                current["name"], " ".join(im.group(0).split()), tail,
                held=("secondary",), kept=True,
            )
            current["ipv4"].append(
                {
                    "ip": ip_str,
                    "prefix_length": prefix_len,
                    "is_secondary": "secondary" in tail.lower().split(),
                },
            )
            return True
        # ``ip address dhcp``: the line the renderer writes for
        # ``dhcp_client``, read back.
        if _IP_ADDRESS_DHCP_RE.match(line):
            current["dhcp_client"] = True
            return True
        return False

    def _on_line(line: str, current: dict[str, Any]) -> None:
        _note_body_indent(line, current)
        # A line of a VRRPv3 group's block is the group's, whatever
        # its words: ``description`` and ``shutdown`` there are not
        # the interface's.
        if _vrrp_af_body(line, current) or _state_line(line, current):
            return

        mm = _MTU_RE.match(line)
        if mm:
            try:
                key = _MTU_OF.get((mm.group(1) or "").strip().lower(), "mtu")
                current[key] = int(mm.group(2))
            except ValueError:
                pass
            return

        if _on_ipv4_line(line, current):
            return

        if _tunnel_line(line, current, unread_tunnel):
            return
        # The statements with no address of their own come first: the
        # pattern of an address takes any word (``dhcp``) for one.
        if stated.line(current["name"], line) or _on_an_ipv6_line(line, current, stated):
            return

        if trunks.layer_line(current["trunk_key"], line):
            # A routed port of a switch: noted on its record once the
            # config has been read.  Up to 0.8.2 the line was not read,
            # and a port with no address was in a VLAN on the target.
            return

        sm = _SWITCHPORT_MODE_RE.match(line)
        if sm:
            # A mode the tree holds is held whole (``dynamic auto``,
            # ``dot1q-tunnel``).  Another (``private-vlan``) stays in
            # the tree as its first word, which no renderer writes;
            # the row says it is not translated.
            mode = line.split(None, 2)[2]
            current["switchport_mode"] = (
                a_mode_read("cisco_iosxe_cli", mode) or sm.group(1).lower()
            )
            trunks.mode_line(current["trunk_key"], current["switchport_mode"])
            modes.mode_line(current["name"], mode)
            return

        am = _SWITCHPORT_ACCESS_RE.match(line)
        if am:
            current["access_vlan"] = int(am.group(1))
            return

        vm = _SWITCHPORT_VOICE_RE.match(line)
        if vm:
            current["voice_vlan"] = int(vm.group(1))
            return

        tm = _SWITCHPORT_TRUNK_ALLOWED_RE.match(line)
        if tm:
            current["trunk_allowed"] = trunks.allowed_line(
                current["trunk_key"], tm.group(1).strip(),
            )
            return

        if _native_line(line, current):
            return

        cgm = _CHANNEL_GROUP_RE.match(line)
        if cgm:
            current["lag_member_of"] = f"Port-channel{int(cgm.group(1))}"
            trunks.member_line(
                current["trunk_key"], trunks.key(f"interface {current['lag_member_of']}"),
            )
            return

        vfm = _IFACE_VRF_FORWARDING_RE.match(line)
        if vfm:
            vrf_name = vfm.group(1)
            current["vrf"] = vrf_name
            stated.vrf(current["name"], vrf_name)
            # A Catalyst's management port is ``GigabitEthernet0/0``, a
            # name that reads as a front port's (kind ``physical``), and
            # the management VRF it is in tells it apart, so the parser
            # says its kind.  Of any other port the VRF says where its
            # traffic is routed and not what it is: up to 0.9.0 a front
            # port in such a VRF was taken for the management port too,
            # and came out under the target's name for that one.  The VRF
            # stated last is the port's, so a second line takes it back.
            current["kind"] = "mgmt" if _is_the_management_port(current["name"], vrf_name) else ""
            return

        # ── VRRP dispatch (classic single-line per-attribute form) ──
        # Each sub-command updates the per-VRID scratch dict on
        # ``current["vrrp_groups"]``.  The dispatch order MUST stay
        # specific-first: ``vrrp N ip X`` must lose to ``vrrp N ipv6 X``
        # only when ipv6 is checked first, and the priority / preempt /
        # description / auth / track / timers regexes are mutually
        # exclusive so order between them doesn't matter.  An HSRP
        # ``standby`` line goes to its own reader.
        if _fhrp_line(line, current):
            return

        # Routed-interface L3 markers: an anycast gateway's lines and
        # the GAP-7 sub-interface 802.1Q tag.  Extracted to a helper to
        # keep _on_line under the cyclomatic-complexity gate.
        if _parse_iface_l3_markers(line, current):
            return

    # Loop skeleton (open on `interface`, close on `!`-comment / dedent,
    # flush at EOF) is the shared codecs/_scanner helper; the vendor regex
    # cascade above — including the per-VRID VRRP scratch state threaded
    # through _dispatch_vrrp_line — stays here.  The terminator replicates
    # the former hand-rolled rule verbatim (a column-0 `!` or any
    # non-indented line closes the stanza).  Behaviour-identical to the
    # previous loop.
    # The version of a classic group, whose lines state none
    # (:func:`_vrrp_version_of`).
    classic_version = (
        None if _FHRP_VRRP_V3_RE.search(raw)
        else VRRP_VERSION_NOT_STATED["cisco_iosxe_cli"]
    )

    def _build(scratch: dict[str, Any]) -> CanonicalInterface:
        scratch["classic_vrrp_version"] = classic_version
        if vrrp_blocks is not None:
            vrrp_blocks.add(scratch)
        _primaries_first(scratch)
        _shut_families_left_out(scratch)
        if standby_unread is not None:
            standby_unread.add(scratch["name"], scratch["hsrp"].kinds_left_out())
        if vrrp_unread is not None:
            vrrp_unread.add(scratch["name"], scratch["vrrp_unread"])
        if scratch.get("tunnel_mode_stated") and not scratch["tunnel_type"]:
            # Its last mode line states a mode the tree does not hold.
            unread_tunnel.setdefault("tunnel mode", []).append(scratch["name"])
        if own_macs is not None and scratch["own_mac"]:
            own_macs[scratch["name"]] = (scratch["own_mac"], scratch["lisp_mobility"])
        if decremented is not None:
            for gid, group in scratch["vrrp_groups"].items():
                for number, value in group.get("decrements", {}).items():
                    decremented.setdefault((scratch["name"], gid), {})[number] = value
        return trunks.made(scratch["trunk_key"], _build_canonical_interface(scratch))

    interfaces = scan_stanzas(
        raw.splitlines(),
        is_header=_IFACE_RE.match,
        open_scratch=_open,
        on_line=_on_line,
        build=_build,
        is_terminator=lambda line: line.startswith("!") or (line and not line[0].isspace()),
        one_of=lambda m: one_interface(_header_name(m)),
        place=("body_indent", "vrrp_af"),
    )
    # A trunk with no allowed line carries what the platform's trunk
    # carries by default -- every VLAN on IOS-XE -- and the list says
    # so.  An empty list is a trunk that allows NO VLAN (``switchport
    # trunk allowed vlan none``, or a ``remove`` that left nothing).
    # A port that is not a trunk and states no list has none to keep.
    # And a trunk that states no native VLAN has the platform's, VLAN
    # 1, where its list holds it: given after the list, and before
    # the ports are put on the VLANs' member lists.  A port in
    # another mode is given none, whatever trunk lines it keeps.  Nor
    # is a routed port (``no switchport``), whose switchport lines are
    # set aside and said.
    states.settle(interfaces)
    kept_lines = trunks.settle()
    if modes is not None:
        modes.routed(kept_lines)
    return interfaces


def _tunnel_line(
    line: str, current: dict[str, Any], unread_tunnel: dict[str, list[str]],
) -> bool:
    """Read a ``tunnel mode`` line, or a ``tunnel source`` or
    ``tunnel destination`` line (:func:`_read_tunnel_end`), into the
    stanza's scratch; any other ``tunnel`` statement is said.

    A mode is read by its words (:data:`_TUNNEL_MODES`).  One the tree
    does not hold leaves the tunnel with no kind, and is said
    (*unread_tunnel*); so is a ``tunnel`` setting (``key``,
    ``protection``, ``vrf``, ...), which the tree has no field for.  A
    stanza that states any mode line is marked, so that the default
    (GRE) is given only to a tunnel that states none
    (:func:`_build_canonical_interface`).

    ``tunnel mode <encap>`` only appears inside an ``interface
    Tunnel<N>`` stanza; the canonical field is ignored on non-tunnel
    interfaces.

    Returns:
        Whether the line was one of them.
    """
    tmm = _TUNNEL_MODE_RE.match(line)
    if tmm:
        # A later mode line replaces an earlier one, as on the device.
        current["tunnel_mode_stated"] = True
        # A mode the tree does not hold is said when the stanza is
        # built, from the last mode line it states.
        current["tunnel_type"] = _TUNNEL_MODES.get(
            " ".join(tmm.group(1).lower().split()), "",
        )
        return True
    tem = _TUNNEL_END_RE.match(line)
    if tem:
        _read_tunnel_end(current, tem.group(1), tem.group(2), tem.group(3), unread_tunnel)
        return True
    tsm = _TUNNEL_SETTING_RE.match(line)
    if tsm:
        word = tsm.group(1).lower()
        if word == "mode":
            # A mode line of no form this parser reads (no mode after
            # it): a mode is stated, and none the tree holds.
            current["tunnel_mode_stated"] = True
            current["tunnel_type"] = ""
        elif word in ("source", "destination"):
            # A form of the line that is not read: said in the end's
            # own row.
            unread_tunnel.setdefault(f"tunnel {word}", []).append(current["name"])
        else:
            statement = (
                f"tunnel {word}" if word in _TUNNEL_SETTINGS
                else "tunnel (another setting)"
            )
            unread_tunnel.setdefault(statement, []).append(current["name"])
        return True
    return False


def _read_tunnel_end(
    current: dict[str, Any],
    end: str,
    first: str,
    second: str | None,
    unread_tunnel: dict[str, list[str]],
) -> None:
    """Read a ``tunnel source`` or ``tunnel destination`` line into
    the stanza's scratch.

    A source is an address or an interface, and a destination an
    address or a host name; each goes to its own field.  ``dynamic``
    says the address is applied dynamically, which the tree has no
    form for: it is no address and no interface.  An interface may be
    its type and number written apart (``Loopback 0``,
    :func:`spaced_port_name`); two words that are not one name, or a
    destination of two words, are no form of the statement this
    parser reads.  What is not read is said (*unread_tunnel*), never
    left out in silence.  A later line of the same end replaces an
    earlier one, as on the device.

    Args:
        current: The stanza's scratch.
        end: ``source`` or ``destination``, as written.
        first: The first word after it.
        second: The word after that, or ``None``.
        unread_tunnel: Interface names by statement, for the rows.
    """
    end = end.lower()
    if first.lower() == "dynamic" and second is None:
        unread_tunnel.setdefault(f"tunnel {end} dynamic", []).append(current["name"])
        return
    if end == "destination":
        if second is None:
            current["tunnel_destination"] = first
            return
    elif second is None and _is_an_address(first):
        current["tunnel_source_address"] = first
        current["tunnel_source_interface"] = ""
        return
    else:
        name = spaced_port_name(first, second)
        if second is None or name != first:
            current["tunnel_source_interface"] = name
            current["tunnel_source_address"] = ""
            return
    unread_tunnel.setdefault(f"tunnel {end}", []).append(current["name"])


def _unread_tunnel_rows(unread_tunnel: dict[str, list[str]]) -> list[str]:
    """One row of ``dropped_tier3_sections`` for each ``tunnel``
    statement that is not read -- a form of an end, a mode the tree
    does not hold, a setting: the statement, a few of the interfaces
    that state it and how many more, and what is not translated.  The
    words of the line after the statement are not quoted."""
    return [
        f"{statement}: {a_few_named(list(dict.fromkeys(names)))} -- "
        + _why_a_tunnel_line_is_not_read(statement)
        for statement, names in unread_tunnel.items()
    ]


def _why_a_tunnel_line_is_not_read(statement: str) -> str:
    """What a row of :func:`_unread_tunnel_rows` says of *statement*."""
    if statement.endswith(" dynamic"):
        return (
            "the tree has no form for an end applied dynamically, so the "
            "tunnel is translated without it"
        )
    if statement == "tunnel mode":
        return (
            "a mode the tree does not hold (it holds GRE, IP-in-IP, IPsec "
            "and VXLAN), so the tunnel is translated with no kind"
        )
    if statement in ("tunnel source", "tunnel destination"):
        return (
            "a form of the line this parser does not read, so the tunnel "
            "is translated without it"
        )
    return "a setting the tree does not hold, so the tunnel is translated without it"


def _fhrp_line(line: str, current: dict[str, Any]) -> bool:
    """Whether *line* is a VRRP or an HSRP statement of the interface,
    which is then read into ``current``."""
    return _dispatch_vrrp_line(line, current) or _standby_line(line, current["hsrp"])


def _dispatch_vrrp_line(line: str, current: dict[str, Any]) -> bool:
    """Try each VRRP sub-command regex against *line*.

    Returns True iff one matched and ``current["vrrp_groups"]`` was
    updated.  Separates the (relatively bulky) VRRP grammar handling
    from the main per-interface loop so the loop's other branches stay
    readable.  ``current`` is the parse-time scratch dict for the
    current interface stanza; mutation happens in place.
    """
    def _group(gid: int) -> dict[str, Any]:
        return _vrrp_group(current, gid)

    # ipv6 first — ``vrrp N ipv6 X`` would otherwise be greedy-matched
    # by ``vrrp N ip X`` (both regexes anchor on ``\s+ip``).
    m = _VRRP_IPV6_RE.match(line)
    if m:
        g = _group(int(m.group("group")))
        g["virtual_ipv6s"].append(m.group("ip"))
        return True
    m = _VRRP_IP_RE.match(line)
    if m:
        g = _group(int(m.group("group")))
        g["virtual_ips"].append(m.group("ip"))
        return True
    m = _VRRP_PRIORITY_RE.match(line)
    if m:
        g = _group(int(m.group("group")))
        g["priority"] = int(m.group("priority"))
        return True
    m = _VRRP_PREEMPT_RE.match(line)
    if m:
        g = _group(int(m.group("group")))
        g["preempt"] = not bool(m.group("no"))
        return True
    m = _VRRP_DESCRIPTION_RE.match(line)
    if m:
        g = _group(int(m.group("group")))
        # Strip surrounding quotes (operator quoting convention).
        g["description"] = m.group("text").strip().strip('"')
        return True
    m = _VRRP_AUTH_RE.match(line)
    if m:
        gid = int(m.group("group"))
        kind, _group(gid)["authentication"] = read_key(m.group("words").split())
        if kind:
            current["vrrp_unread"].append((kind, gid))
        return True
    m = _VRRP_TRACK_RE.match(line)
    if m:
        g = _group(int(m.group("group")))
        # The OBJECT's number, which _tracked_objects_resolved turns
        # into the interface it tracks once the whole config is read,
        # and its decrement: the one the line states, or 10, Cisco's
        # default for this VRRPv2 line ("vrrp track", "The default
        # decrement value is 10").
        g["track_interfaces"].append(m.group("object"))
        # A run of digits too long to be a priority, or digits other
        # than ASCII, is 0: outside 1 through 255, which a row says.
        dec = m.group("dec")
        g.setdefault("decrements", {})[m.group("object")] = (
            _VRRP2_TRACK_DECREMENT if dec is None
            else int(dec) if dec.isascii() and len(dec) <= 3
            else 0
        )
        return True
    m = _VRRP_TIMERS_RE.match(line)
    if m:
        g = _group(int(m.group("group")))
        # ``timers advertise msec <MS>`` drops to default 1s (lossy
        # sub-second values).  See per-vendor-grammar § "msec form".
        if m.group("msec"):
            g["advertisement_interval"] = 1
        else:
            g["advertisement_interval"] = int(m.group("value"))
        return True
    # A VRRPv3 group's block opens here; :func:`_vrrp_af_body` reads
    # the lines under it.
    m = _VRRP_AF_RE.match(line)
    if m:
        gid = int(m.group("group"))
        af = m.group("af").lower()
        group = _group(gid)
        group.setdefault("families", {}).setdefault(af, [])
        # The form of version 3 alone: "When VRRPv3 is in use, VRRPv2
        # is unavailable" (Cisco, "VRRPv3 Protocol Support").
        group["vrrp_version"] = 3
        current["vrrp_af"] = {
            "group": gid, "af": af, "indent": len(line) - len(line.lstrip()),
        }
        return True
    return False


#: ``fhrp version vrrp v3``, in column 0: the device runs VRRP version 3,
#: whose groups are written in the ``vrrp <id> address-family`` form,
#: each held as version 3 (:func:`_vrrp_v3_held`).
_FHRP_VRRP_V3_RE = re.compile(
    r"^fhrp[^\S\n]+version[^\S\n]+vrrp[^\S\n]+v3[^\S\n]*$",
    re.IGNORECASE | re.MULTILINE,
)


def _vrrp_v3_held(raw: str, interfaces: list[CanonicalInterface]) -> list[str]:
    """The row for a ``fhrp version vrrp v3`` line that no group holds:
    a config with no group of version 3 (none, or each with
    ``vrrpv2``) has nothing to carry it to a target.  Up to 0.8.2 the
    line was counted among the lines of no command the parser knows.
    """
    if _FHRP_VRRP_V3_RE.search(raw) is None:
        return []
    if any(
        group.vrrp_version == 3
        for iface in interfaces for group in iface.vrrp_groups
    ):
        return []
    return ["fhrp version vrrp v3"]


def _vrrp_version_of(group: dict[str, Any], classic: int | None) -> int | None:
    """The VRRP version of the scratch *group*.

    A group of the ``address-family`` form is version 3, the form of
    version 3 alone -- but ``None`` where it states ``vrrpv2``, which a
    row says.  A group of the classic form (``vrrp <id> ip``) states no
    version, and is given *classic*: the platform's own
    (``VRRP_VERSION_NOT_STATED``) where the config has no ``fhrp version
    vrrp v3``, ``None`` where it has.  A classic group with an IPv6
    virtual address states what version 2 has not, and has none.
    """
    if group.get("vrrpv2") or group.get("mode", "vrrp") != "vrrp":
        return None
    if "families" in group:
        return group.get("vrrp_version")
    return None if group.get("virtual_ipv6s") else classic


def _vrrp_group(current: dict[str, Any], gid: int) -> dict[str, Any]:
    """Get-or-create the scratch sub-dict of VRRP group *gid* on the
    interface scratch *current*."""
    return current["vrrp_groups"].setdefault(gid, {
        "group_id": gid,
        "mode": "vrrp",
        "virtual_ips": [],
        "virtual_ipv6s": [],
        "virtual_mac": "",
        "priority": 100,
        "preempt": True,
        "advertisement_interval": 1,
        "authentication": "",
        "track_interfaces": [],
        "description": "",
    })


#: The first word of a statement under a VRRPv3 group that is named in
#: a row: a keyword, never a value.
_A_KEYWORD_RE = re.compile(r"[a-z][a-z0-9-]{0,31}")
#: A number a VRRPv3 statement gives: ASCII digits, few enough to read
#: (``str.isdigit`` takes digits ``int`` refuses, and ``int`` refuses
#: a run of thousands).
_A_NUMBER_RE = re.compile(r"[0-9]{1,6}")


def _vrrp_af_body(line: str, current: dict[str, Any]) -> bool:
    """Read *line* into the VRRPv3 group whose block is open on the
    interface scratch *current*; ``True`` if it was a line of the
    block.

    The block is the lines indented under ``vrrp <VRID>
    address-family {ipv4|ipv6}``, to ``exit-vrrp`` (as the device
    prints it; ``exit`` as one types it) or to a line no deeper than
    the header.  A line that begins ``!`` is a comment.  Every other
    line of it is the group's: when the block's header was read and
    its lines were not, a group came out with no address, and a
    group's ``description`` or ``shutdown`` was read as the
    INTERFACE's -- its description replaced, the interface down on
    every target -- in a job that said nothing of it.

    What is read: ``address <ip> [primary|secondary]`` (the primary
    first; an IPv6 address without a prefix length it is written
    with), ``priority``, ``preempt`` and ``no preempt`` (preemption
    is on where nothing is stated), ``description``, ``timers
    advertise <ms>`` (milliseconds in this mode: Cisco's TAC example
    reads ``timers advertise 1000`` back as "Advertisement interval
    is 1000 msec"; the tree holds whole seconds), ``track <object>
    [decrement <n>]`` as the classic form's, ``vrrpv2`` (which asks for
    version 2 beside version 3: the tree holds one version, so such a
    group is held with none, and a row says so), and
    ``shutdown``: a group
    shut in a family backs up none of that family's addresses, and is
    left out and said where it is shut in every family it has.  A
    preempt delay, a prefix length, an interval that is not whole
    seconds, a setting the two families of one group state
    differently, and any other statement are said in rows
    (:class:`_VrrpBlocks`).
    """
    block = current.get("vrrp_af")
    stripped = line.strip()
    if block is None or not stripped:
        return False
    if stripped.lower() in ("exit-vrrp", "exit"):
        current["vrrp_af"] = None
        return True
    if len(line) - len(line.lstrip()) <= block["indent"]:
        current["vrrp_af"] = None
        return False
    if stripped.startswith("!"):
        return True
    gid, af = block["group"], block["af"]
    group = _vrrp_group(current, gid)
    seen = current.setdefault("vrrp_af_seen", [])

    def _say(kind: str, word: str = "") -> None:
        seen.append(((kind, word), gid))

    words = stripped.split()
    head = words[0].lower()
    rest = [w.lower() for w in words[1:]]

    def _set(key: str, value: Any) -> None:
        # One record holds both families of a group: the first
        # family to state a setting keeps it, and a row says where
        # the other states it otherwise.
        stated = group.setdefault("stated", {})
        if key in stated and stated[key][0] != af and stated[key][1] != value:
            _say("differs", key.replace("_", " "))
            return
        stated[key] = (af, value)
        group[key] = value

    if head == "address" and _vrrp_address(words[1:], af, group):
        if "/" in words[1]:
            _say("address prefix")
        return True
    if head == "priority" and len(rest) == 1 and _A_NUMBER_RE.fullmatch(rest[0]) \
            and int(rest[0]) <= 255:
        _set("priority", int(rest[0]))
        return True
    if head == "preempt":
        _set("preempt", True)
        if rest:
            _say("preempt delay")
        return True
    if head == "no" and rest[:1] == ["preempt"]:
        _set("preempt", False)
        return True
    if head == "description" and len(words) > 1:
        _set("description", stripped.split(None, 1)[1].strip())
        return True
    if head == "timers" and rest[:1] == ["advertise"]:
        value = [w for w in rest[1:] if w != "msec"]
        if len(value) == 1 and _A_NUMBER_RE.fullmatch(value[0]) \
                and int(value[0]) % 1000 == 0 and int(value[0]) >= 1000:
            _set("advertisement_interval", int(value[0]) // 1000)
        else:
            _say("timers advertise")
        return True
    if head == "track" and len(rest) in (1, 3) and (
        len(rest) == 1 or (rest[1] == "decrement" and _A_NUMBER_RE.fullmatch(rest[2]))
    ):
        group["track_interfaces"].append(words[1])
        # A VRRPv3 ``track`` states its decrement or none; Cisco's
        # pages give no default for it, so none is filled in.
        if len(rest) == 3:
            group.setdefault("decrements", {})[words[1]] = int(rest[2])
        return True
    if head == "shutdown" and not rest:
        group.setdefault("shut", {})[af] = None
        return True
    if head == "no" and rest == ["shutdown"]:
        group.get("shut", {}).pop(af, None)
        return True
    if head == "vrrpv2" and not rest:
        group["vrrpv2"] = True
        _say("vrrpv2")
        return True
    word = head if _A_KEYWORD_RE.fullmatch(head) else "a statement"
    _say("another", word)
    return True


def _vrrp_address(words: list[str], af: str, group: dict[str, Any]) -> bool:
    """Read ``address <ip> [primary|secondary]`` of family *af* into
    *group*: the primary first.  ``False`` where the words are not
    such an address (the line is then said, not read).  An IPv6
    address written with a prefix length is held without it, as
    every parser holds a virtual IPv6 address; the caller says so.
    """
    if not words or len(words) > 2 or (len(words) == 2 and words[1].lower() not in (
        "primary", "secondary",
    )):
        return False
    try:
        if af == "ipv4":
            ipaddress.IPv4Address(words[0])
        else:
            ipaddress.IPv6Interface(words[0])
    except ValueError:
        return False
    address = words[0].split("/", 1)[0]
    group.setdefault("families", {}).setdefault(af, []).append(address)
    if len(words) == 2 and words[1].lower() == "primary":
        group.setdefault("primaries", {})[af] = address
    # A set beside the list: a list read for every line that adds
    # to it costs the square of its lines.
    held = group.setdefault("held", set())
    if (af, address) not in held:
        held.add((af, address))
        group["virtual_ips" if af == "ipv4" else "virtual_ipv6s"].append(address)
    return True


#: What a row of :class:`_VrrpBlocks` says of each kind it names.
_VRRP_BLOCK_WHY = {
    "preempt delay": "the delay is not translated; the group preempts at once",
    "address prefix": (
        "the prefix length of a virtual IPv6 address is not translated; "
        "the address is"
    ),
    "timers advertise": (
        "an interval that is not whole seconds is not translated; "
        "the group is translated with the default of 1 second"
    ),
    "differs": (
        "the ipv4 and ipv6 families of the group state it "
        "differently; the tree holds one group, with the first"
    ),
    "vrrpv2": (
        "the group runs VRRP version 3 and answers routers of version 2 "
        "beside it; the tree holds one version, and the group is "
        "translated with none"
    ),
    "another": "not translated",
}


class _VrrpBlocks:
    """What the VRRPv3 blocks of a config left out or did not read,
    for ``dropped_tier3_sections``: a row a kind, a few of the groups
    and how many more, never a value.
    """

    def __init__(self) -> None:
        self._places: dict[str, dict[str, None]] = {}
        self._words: dict[str, dict[str, None]] = {}
        self.left_out: list[tuple[str, tuple[str, ...]]] = []

    def add(self, scratch: dict[str, Any]) -> None:
        """Take what the interface *scratch* did not read, and the
        families shut in it, for the rows (the shut families are
        taken out by :func:`_shut_families_left_out`)."""
        name = scratch["name"]
        for (kind, word), gid in scratch.get("vrrp_af_seen", []):
            self._places.setdefault(kind, {})[f"{name} vrrp {gid}"] = None
            if word:
                self._words.setdefault(kind, {})[word] = None
        for gid, group in scratch["vrrp_groups"].items():
            for af in group.get("shut", {}):
                self.left_out.append(("disabled-vrrp", (
                    "interface", name, "vrrp", str(gid), "address-family", af,
                )))

    def rows(self) -> list[str]:
        """One row a kind."""
        rows = []
        for kind, places in self._places.items():
            words = list(self._words.get(kind, {}))
            what = f"vrrp address-family {a_few_named(words)}" if words else (
                f"vrrp address-family {kind}"
            )
            rows.append(
                f"{what}: {a_few_named(list(places))} -- {_VRRP_BLOCK_WHY[kind]}"
            )
        return rows


def _primaries_first(scratch: dict[str, Any]) -> None:
    """Put the primary address of each VRRPv3 family of *scratch*
    first, once its interface has been read: moved at each line, a
    list costs the square of its lines.  The last ``primary`` a
    family states is its primary."""
    for group in scratch["vrrp_groups"].values():
        for af, primary in group.get("primaries", {}).items():
            held = group["virtual_ips" if af == "ipv4" else "virtual_ipv6s"]
            held.remove(primary)
            held.insert(0, primary)


def _shut_families_left_out(scratch: dict[str, Any]) -> None:
    """Take out of *scratch*, in place, the addresses of each VRRPv3
    family that is shut, and each group shut in every family it has.
    """
    for gid, group in list(scratch["vrrp_groups"].items()):
        shut = group.get("shut")
        if not shut:
            continue
        families = group.get("families", {})
        if all(af in shut for af in families):
            del scratch["vrrp_groups"][gid]
            continue
        for af in shut:
            key = "virtual_ips" if af == "ipv4" else "virtual_ipv6s"
            gone = set(families.get(af, ()))
            group[key] = [address for address in group[key] if address not in gone]


def _standby_line(line: str, hsrp: Groups) -> bool:
    """Read *line* into *hsrp* if it is an HSRP statement; ``True`` if
    it was.

    IOS-XE writes each statement of a group on a line of its own,
    ``standby [<group>] <statement>``: "If you do not configure a group
    number, the default group number is 0" (Cisco's HSRP guide).  A
    line ``standby <statement>`` whose statement is not a group's
    (``version``, ``use-bia``, ``delay``) is the interface's.  What the
    words mean, and which of them the tree holds, is ``.._hsrp``'s.
    """
    head = line.lstrip()[:7].lower()
    if head != "standby" and not head.startswith("no"):
        return False
    words = line.split()
    negated = words[0].lower() == "no"
    if negated:
        words = words[1:]
    if len(words) < 2 or words[0].lower() != "standby":
        return False
    words = words[1:]
    gid = group_number(words[0])
    if gid is not None and len(words) > 1:
        hsrp.group_statement(gid, words[1:], negated=negated)
    elif gid is not None:
        hsrp.left_out("another statement", gid)
    elif words[0].lower() in GROUP_STATEMENTS:
        hsrp.group_statement(0, words, negated=negated)
    elif negated:
        hsrp.left_out("another statement")
    else:
        hsrp.interface_statement(words)
    return True


#: The decrement of a VRRPv2 ``vrrp <group> track <object>`` line that
#: states none: Cisco, IP Application Services command reference,
#: "vrrp track" ("The default decrement value is 10").
_VRRP2_TRACK_DECREMENT = 10


def _tracked_objects_resolved(
    raw: str,
    interfaces: list[CanonicalInterface],
    decremented: dict[tuple[str, int], dict[str, int]] | None = None,
) -> list[str]:
    """Give each VRRP group the interfaces it tracks, in place, from the
    objects it names; return the rows of ``dropped_tier3_sections`` for
    what that leaves out.

    An IOS-XE VRRP group tracks an OBJECT (``vrrp <group> track
    <object> [decrement <n>]``), and the object, a line of the top
    level, says what it tracks (Cisco, "Configuring Enhanced Object
    Tracking").  One that tracks an interface's line protocol
    (:data:`_TRACK_LINE_PROTOCOL_RE`) stands for that interface, which
    is what ``track_interfaces`` holds and what the VRRP of the other
    platforms tracks.  Any other object -- an IP SLA, a route, an
    interface's IP routing, a list of objects, or a number the config
    defines no object for -- is no interface: the group is left
    without it, and a row names the group and the object.  Up to 0.8.2
    the object's NUMBER was put where an interface name goes and
    written as one: ``track interface 10`` on Junos, in a job that
    said ``completed``.

    An object with lines of its own (``delay up 5``) still stands for
    its interface, and a row says that those lines are not translated.
    Where the config defines an object twice, the later line is the
    object, as it is on the device.

    A group that tracks such an object by a decrement (``decrement
    20``, or 10 where a VRRPv2 line states none) holds it for the
    interface (``track_decrements``): the amount can decide which
    router is master.  A decrement outside Cisco's 1 through 255 is not
    held, and a row says so.  Up to 0.8.2 no decrement was held, and
    up to 0.8.2 nothing said so either.

    Args:
        raw: The configuration text.
        interfaces: The interfaces read from it; their groups hold the
            object numbers :func:`_dispatch_vrrp_line` read.
        decremented: By interface and group, each object the group
            tracks with its decrement.

    Returns:
        The rows: at most one for objects that stand for no interface,
        one for objects whose own lines are not translated, and one for
        decrements outside 1 through 255.
    """
    objects: dict[str, str] = {}
    with_lines: dict[str, bool] = {}
    for m in ticked(_TRACK_LINE_PROTOCOL_RE.finditer(raw)):
        objects[m.group("object")] = m.group("name")
        with_lines[m.group("object")] = (
            _A_LINE_UNDER_IT_RE.match(raw, m.end()) is not None
        )
    left: list[str] = []
    used: dict[str, None] = {}
    by_decrement: dict[str, None] = {}
    for iface in ticked(interfaces):
        for group in iface.vrrp_groups:
            names: list[str] = []
            stated = (decremented or {}).get((iface.name, group.group_id), {})
            costs: dict[str, int] = {}
            for number in group.track_interfaces:
                name = objects.get(number)
                if name is None:
                    left.append(f"{iface.name} vrrp {group.group_id} track {number}")
                    continue
                used[number] = None
                names.append(name)
                value = stated.get(number)
                if value is None:
                    continue
                if 1 <= value <= 255:
                    costs[name] = value
                else:
                    by_decrement[f"{iface.name} vrrp {group.group_id}"] = None
            group.track_interfaces = list(dict.fromkeys(names))
            group.track_decrements = costs
    rows: list[str] = []
    if left:
        rows.append(
            f"vrrp track (on {a_few_named(left)}): an object that tracks "
            "no interface's line protocol -- an IP SLA, a route, an "
            "interface's IP routing, a list, or one the config does not "
            "define; not translated"
        )
    delayed = [f"track {number}" for number in used if with_lines[number]]
    if delayed:
        rows.append(
            f"{a_few_named(delayed)}: the lines under the object (a delay) "
            "are not translated; a VRRP group that tracks it tracks the "
            "interface"
        )
    if by_decrement:
        # The words of the EOS parser's row for the same statement.
        rows.append(
            f"interface vrrp track ... decrement: {len(by_decrement)} "
            f"group(s) ({a_few_named(list(by_decrement))}) track by a "
            "decrement that is not 1 through 255: what is tracked is "
            "translated, the decrement is not"
        )
    return rows


def _build_canonical_interface(raw: dict[str, Any]) -> CanonicalInterface:
    """Convert the parse-time dict into a CanonicalInterface.

    Final-pass shaping happens here so anything stanza-wide that
    influences per-address state (the anycast-gateway marker this codec
    wrote up to 0.8.2) is applied AFTER every ``ip address`` line has
    been collected: the marker can stand before or after them.

    The record is made with no allowed list.  That list is the
    interface's, which another stanza of the same name can state, and
    :func:`_parse_interfaces` gives it when every stanza has been
    read (:class:`.._helpers.TrunksByName`).
    """
    # IPv4 addresses — apply the anycast-gateway marker last so
    # ordering on the wire doesn't matter.  The interface's own address
    # IS the anycast gateway, so it is in ``virtual_gateway_address``
    # too, as from NX-OS (see CanonicalIPv4Address docstring).
    fabric_anycast = raw.get("fabric_forwarding_anycast", False)
    ipv4_addrs: list[CanonicalIPv4Address] = []
    for a in raw.get("ipv4", []):
        vga = a["ip"] if fabric_anycast else ""
        ipv4_addrs.append(CanonicalIPv4Address(
            ip=a["ip"],
            prefix_length=a["prefix_length"],
            is_secondary=a.get("is_secondary", False),
            virtual_gateway_address=vga,
        ))

    # VRRP groups — materialise the per-VRID scratch dicts into the
    # canonical model.  Sorted by group_id for deterministic ordering
    # (operator-natural; rendered output is stable across re-runs).
    vrrp_groups: list[CanonicalVRRPGroup] = []
    for gid in sorted(raw.get("vrrp_groups", {})):
        g = raw["vrrp_groups"][gid]
        vrrp_groups.append(CanonicalVRRPGroup(
            group_id=g["group_id"],
            mode=g.get("mode", "vrrp"),
            virtual_ips=list(g.get("virtual_ips", [])),
            virtual_ipv6s=list(g.get("virtual_ipv6s", [])),
            virtual_mac=g.get("virtual_mac", ""),
            priority=g.get("priority", 100),
            preempt=g.get("preempt", True),
            advertisement_interval=g.get("advertisement_interval", 1),
            authentication=g.get("authentication", ""),
            track_interfaces=list(g.get("track_interfaces", [])),
            description=g.get("description", ""),
            vrrp_version=_vrrp_version_of(g, raw.get("classic_vrrp_version")),
        ))
    # HSRP groups after them, from the ``standby`` lines.
    if "hsrp" in raw:
        vrrp_groups.extend(raw["hsrp"].built())

    # IOS treats an interface carrying `switchport access vlan N` as an
    # access port even when the explicit `switchport mode access` line is
    # absent (extremely common in real configs -- operators set the access
    # VLAN and rely on the default).  Without inferring the mode here the
    # canonical interface carries access_vlan but switchport_mode=None, and
    # target renderers that gate L2 membership on switchport_mode=="access"
    # (e.g. juniper_junos) silently drop the VLAN membership.  Only fill the
    # gap: never override an explicit mode; leave ports that also carry
    # trunk config untouched (their mode is genuinely ambiguous without the
    # explicit line); and skip sub-interfaces (names with a "."), since real
    # IOS rejects `switchport` on a sub-interface -- an access_vlan there
    # came from a cross-vendor source's logical unit (e.g. Junos
    # `ge-0/0/1.100`), not an L2 access port, and inferring access mode
    # would desync round-trip membership against that source.
    switchport_mode = raw.get("switchport_mode")
    if (
        switchport_mode is None
        and raw.get("access_vlan") is not None
        and not raw.get("trunk_allowed")
        and raw.get("trunk_native") is None
        and "." not in raw.get("name", "")
    ):
        switchport_mode = "access"

    return CanonicalInterface(
        name=raw["name"],
        description=raw.get("description", ""),
        enabled=raw.get("enabled", True),
        interface_type=raw.get("type", ""),
        ipv4_addresses=ipv4_addrs,
        ipv6_addresses=[
            CanonicalIPv6Address(
                ip=a["ip"],
                prefix_length=a["prefix_length"],
                scope=a.get("scope", "global"),
            )
            for a in raw.get("ipv6", [])
        ],
        switchport_mode=switchport_mode,
        access_vlan=raw.get("access_vlan"),
        dot1q_vlan=raw.get("dot1q_vlan"),  # GAP 7: routed-subif 802.1Q tag
        dot1q_inner_vlan=raw.get("dot1q_inner_vlan"),  # ``second-dot1q``
        dot1q_native=raw.get("dot1q_native", False),  # ``native``
        voice_vlan=raw.get("voice_vlan"),
        trunk_native_vlan=raw.get("trunk_native"),
        lag_member_of=raw.get("lag_member_of"),
        mtu=raw.get("mtu"),
        ip_mtu=ip_mtu_read(
            "cisco_iosxe_cli", raw.get("ip_mtu"), raw.get("mtu"),
            ipv4=bool(ipv4_addrs),
        ),
        ipv6_mtu=ipv6_mtu_read(raw.get("ipv6_mtu"), raw.get("mtu")),
        vrf=raw.get("vrf", ""),
        kind=raw.get("kind", ""),
        dhcp_client=raw.get("dhcp_client", False),
        # A tunnel that states no mode line is GRE, Cisco's default
        # (``_TUNNEL_MODES``), under a name IOS gives a tunnel
        # (:data:`_NUMBERED_TUNNEL_RE`); one that states a mode the tree
        # does not hold keeps no kind, and its row says so.
        tunnel_type=raw.get("tunnel_type", "") or (
            "gre"
            if _NUMBERED_TUNNEL_RE.fullmatch(raw["name"])
            and not raw.get("tunnel_mode_stated")
            else ""
        ),
        tunnel_source_address=raw.get("tunnel_source_address", ""),
        tunnel_source_interface=raw.get("tunnel_source_interface", ""),
        tunnel_destination=raw.get("tunnel_destination", ""),
        vrrp_groups=vrrp_groups,
    )


def _parse_vlans(raw: str) -> VlanStanzas:
    """Read the VLANs an IOS config text declares.

    Looks for ``vlan <id>`` and ``vlan <list>`` stanzas followed by
    indented ``name`` sub-commands.  A VLAN met twice is one record.
    """
    vlans = VlanStanzas()
    for line in ticked(raw.splitlines()):
        if vlans.opens_several(line) or vlans.shut_by_its_id(line):
            continue
        vm = _VLAN_RE.match(line)
        if vm:
            vlans.open(int(vm.group(1)))
            continue
        if vlans.is_open:
            nm = _VLAN_NAME_RE.match(line)
            if nm:
                vlans.says("name", nm.group(1).strip())
            elif line and not line[0].isspace():
                vlans.close()
            else:
                vlans.service_line(line)
    vlans.close()
    return vlans


_SVI_NAME_RE = re.compile(r"^Vlan(\d+)$", re.IGNORECASE)


def _synthesize_vlans_from_svis(intent: CanonicalIntent) -> None:
    """Post-parse pass that derives VLAN records from ``interface
    Vlan<N>`` stanzas.

    On Cisco IOS, a VLAN can exist two ways:

    1. Explicit L2 database entry — ``vlan 11 / name Users``
    2. Implicit, via the SVI alone — ``interface Vlan11 / ip address
       X / description Users``

    :func:`_parse_vlans` only catches form (1).  Without this helper
    the L3 data attached to form (2) would get silently dropped by
    any VLAN-centric downstream codec (Aruba, OPNsense) because its
    renderer looks for the IP under ``tree.vlans``, not under the
    ``Vlan<N>`` interface itself.

    Behaviour:
        * SVI with no existing VLAN record → create one with the
          SVI's IPs attached.
        * SVI with an existing VLAN record (matching id) → merge
          the SVI's IPs in.  The top-level stanza's ``name`` wins
          over the SVI's (they're semantically different — VLAN
          name is an L2 tag, SVI description is an L3 interface
          hint — but with no better info we keep whichever came
          first).
        * SVI with no IP (e.g. ``interface Vlan1 / no ip address``)
          still creates/touches a VLAN record so "this VLAN exists"
          is preserved end-to-end.
    """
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
                # SVI description is a reasonable fallback for the
                # VLAN name when no explicit stanza was present.
                name=iface.description,
                ipv4_addresses=list(iface.ipv4_addresses),
            )
            intent.vlans.append(synthesised)
            existing_by_id[vid] = synthesised
            continue
        # Merge SVI IPs into existing VLAN record.  De-dupe in case
        # the same IP was declared both places.
        for addr in iface.ipv4_addresses:
            once.add(existing.ipv4_addresses, addr, address_key)


def _parse_lags(raw: str, intent: CanonicalIntent) -> list[CanonicalLAG]:
    """Build :class:`CanonicalLAG` records from Cisco CLI.

    Sources of truth in a Cisco config:
      * ``interface Port-channelN`` stanza declares the LAG exists
        (and carries the LAG's description / switchport / IP state
        via the existing interface parse path — that's already on
        ``intent.interfaces``).  ``interface Port-channelN.M`` is a
        sub-interface OF that LAG, an interface and no LAG of its own:
        read as one, it was an empty LAG that Junos wrote as ``aeM``.
      * ``channel-group N mode M`` under a physical interface declares
        that physical port a member of Port-channelN.

    A LAG must exist if EITHER signal is present (Cisco allows defining
    Port-channelN explicitly OR lazily via member channel-group lines).

    Mode is whatever the members agree on; if members disagree, the
    first member's mode wins (rare in practice, but pathological
    configs shouldn't crash us).  If no physical members exist (empty
    LAG stanza), mode defaults to ``CanonicalLAG.mode`` default.
    """
    # Scan: for each `interface X` stanza, note its channel-group (if any).
    members_by_lag: dict[str, list[str]] = {}
    once = Uniques()
    mode_by_lag: dict[str, str] = {}
    declared_lag_names: set[str] = set()

    current_iface: str | None = None
    for line in ticked(raw.splitlines()):
        m = _IFACE_RE.match(line)
        if m:
            current_iface = _header_name(m)
            if current_iface.lower().startswith("port-channel"):
                # Canonicalise stub-header casing to the channel-group-
                # synthesised form (``Port-channel<N>``) so a case-variant
                # stub (e.g. an upstream-rendered ``Port-Channel3``) and the
                # member binding collapse to ONE CanonicalLAG.
                pcm = re.match(
                    r"^port-channel(\d+)$", current_iface, re.IGNORECASE
                )
                if pcm:
                    declared_lag_names.add(f"Port-channel{int(pcm.group(1))}")
            continue
        if current_iface is None:
            continue
        if line.startswith("!") or (line and not line[0].isspace()):
            current_iface = None
            continue
        cgm = _CHANNEL_GROUP_RE.match(line)
        if cgm:
            lag_name = f"Port-channel{int(cgm.group(1))}"
            cisco_mode = cgm.group(2).lower()
            canonical_mode = _CISCO_LAG_MODE_MAP.get(cisco_mode, "active")
            # Real configs (and Batfish's grammar-kitchen-sink fixtures)
            # can stack multiple `channel-group N mode M` lines on a
            # single physical interface — either as a historical artefact
            # of mode changes or as test-config variants.  Dedupe so the
            # member list has one entry per physical port.
            members = members_by_lag.setdefault(lag_name, [])
            once.add(members, current_iface)
            # First member's mode wins.
            mode_by_lag.setdefault(lag_name, canonical_mode)

    all_lag_names = declared_lag_names | set(members_by_lag)
    lags: list[CanonicalLAG] = []
    for lag_name in sorted(all_lag_names, key=_lag_sort_key):
        lag = CanonicalLAG(
            name=lag_name,
            members=list(members_by_lag.get(lag_name, [])),
        )
        if lag_name in mode_by_lag:
            lag.mode = mode_by_lag[lag_name]
        lags.append(lag)
    return lags


def _lag_sort_key(name: str) -> tuple[str, int, str]:
    """Stable sort key that groups ``Port-channel<N>`` numerically."""
    m = re.match(r"^(port-channel|trk|bond|lag|lagg)(\d+)$", name, re.IGNORECASE)
    if m:
        return (m.group(1).lower(), int(m.group(2)), name)
    return ("", 0, name)


def _is_an_address(word: str) -> bool:
    """Whether *word* is an IPv4 or an IPv6 address.

    What follows a type word in a route is its number or the
    gateway, and an address begins with a digit as a number does:
    ``Dialer 10.0.0.1`` joined was a route out ``Dialer10.0.0.1``
    with no gateway.  Both families are asked, whichever the line
    is: an address of the other family is no number either.
    """
    return _is_ipv4_literal(word) or _is_ipv6_literal(word)


#: The administrative distance of a route IOS does not install.
_NOT_INSTALLED = 255


def _route_path(family: str, vrf: str, dest: str) -> list[str]:
    """The words a row names a route by: ``ip route [vrf <name>]
    <destination>``, the destination as a prefix."""
    return [family, "route", *(["vrf", vrf] if vrf else []), dest]


def _route_after_destination(
    words: list[str], is_address: Callable[[str], bool], own: str,
) -> tuple[str, str, int, str, bool, bool]:
    """Read what follows the destination of an ``ip route`` or
    ``ipv6 route`` line.

    IOS writes ``{address | interface [address]} [dhcp] [global]
    [distance] [name <NAME>] [tag <T>] [track <N>] [permanent]``, and
    for IPv6 ``[nexthop-vrf [<name> | default]]`` after the next hop.
    The first word is the next hop: an address, an interface, or the
    keyword ``dhcp``.

    * An interface may be a type and its number written apart
      (``loopback 66``).  The two are one name, and the number after
      them is the distance: taken a word at a time the interface was
      ``loopback`` and the distance 66 (``spaced_port_name``).  An
      address is no number: in ``Dialer 10.0.0.1`` the second word is
      the gateway, and the interface is the first word alone.
    * After an interface, an address is the gateway
      (``<iface> <gateway>``); the first bare number is the
      administrative distance, kept on ``metric``, and a second is
      read past; ``name <NAME>`` is kept on ``description``; ``tag``
      and ``track`` are read past with their values.
    * ``dhcp``, in the first place or after an interface, says the
      next hop is the one a DHCP server hands out: Cisco's command
      reference has the keyword "enables a Dynamic Host Configuration
      Protocol (DHCP) server to assign a static route to a default
      gateway (option 3)", and its example writes it after an
      interface, whose next hop is then learned from DHCP.  It is no
      interface, and the canonical route has no way to say "from
      DHCP", so such a route is said to come FROM DHCP and left out.
      Up to 0.8.2 the word was kept where an interface goes, and
      written onto other platforms as a route out an interface called
      ``dhcp`` in jobs that said ``completed``; after an interface it
      was read past, and the route went out that port with no next
      hop.  The word is never joined to a distance after it (``dhcp
      200`` is not ``dhcp200``), and ``name dhcp`` is a route's name.
    * ``global`` says the next hop is in the global table, and
      ``nexthop-vrf`` names the VRF it is in (``default`` for the
      global table).  A route whose next hop is in a table other than
      its own is one the tree has no form for: read past, the word
      made a route of the VRF to the Internet a route to a next hop
      of the VRF itself.  Such a route is said to be ELSEWHERE.
      ``nexthop-vrf`` with no name after it says the next hop is in a
      VRF and not which, and is taken for elsewhere too.

    Args:
        words: The words of the line after the destination; at least
            one.
        is_address: Whether a word is an address of the line's family.
        own: The route's own VRF, ``""`` for the global table.

    Returns:
        ``(gateway, interface, distance, name, elsewhere, from_dhcp)``.
    """
    first, tail = words[0], words[1:]
    gateway = ""
    iface = ""
    from_dhcp = False
    if is_address(first):
        gateway = first
    elif first.lower() == "dhcp":
        from_dhcp = True
    else:
        number = tail[0] if tail and not _is_an_address(tail[0]) else None
        iface = spaced_port_name(first, number)
        if iface != first:
            tail = tail[1:]
    metric = 0
    description = ""
    elsewhere = False
    t = 0
    while t < len(tail):
        tok = tail[t].lower()
        if tok == "name" and t + 1 < len(tail):
            description = tail[t + 1]
            t += 2
        elif tok in ("tag", "track") and t + 1 < len(tail):
            t += 2  # keyword + its value — not modelled
        elif tok == "global":
            elsewhere = elsewhere or own != ""
            t += 1
        elif tok == "nexthop-vrf":
            stated = tail[t + 1] if t + 1 < len(tail) else ""
            if stated and not stated.isdigit():
                table = "" if stated.lower() == "default" else stated
                elsewhere = elsewhere or table != own
                t += 2
            else:
                elsewhere = True
                t += 1
        elif tok == "dhcp":
            from_dhcp = True
            t += 1
        elif gateway == "" and is_address(tail[t]):
            gateway = tail[t]
            t += 1
        elif tail[t].isdigit() and metric == 0:
            metric = int(tail[t])
            t += 1
        else:
            t += 1
    return gateway, iface, metric, description, elsewhere, from_dhcp


def _from_dhcp_rows(counts: dict[str, int]) -> list[str]:
    """The rows that say how many static routes are not translated
    because their next hop comes from DHCP (``ip route <prefix> <mask>
    [<interface>] dhcp``), one for each family that has any.

    Such a route is in force on the source, so a row is a section, not
    a statement left out, and it holds the job.  It counts, and quotes
    nothing of a line.

    Args:
        counts: How many routes of each family (``ip``, ``ipv6``) were
            left out.

    Returns:
        A row for each family whose count is not 0.
    """
    return [
        row_that_holds_the_job(
            f"{family} route: {count} route(s) whose next hop is learned from "
            f"DHCP ({family} route ... dhcp): the tree has no form for one; "
            "not translated"
        )
        for family, count in counts.items() if count
    ]


def _parse_static_routes(
    raw: str,
) -> tuple[list[CanonicalStaticRoute], list[tuple[str, list[str]]], list[str]]:
    """Extract ``ip route`` and ``ip default-gateway`` lines from IOS config text.

    Handles the optional ``vrf <NAME>`` qualifier
    (``ip route vrf <NAME> <dest> <mask> <gw>``).  The VRF name lands on
    :attr:`CanonicalStaticRoute.vrf` and round-trips through render
    (v0.2.0 — graduated the per-VRF static-route surface from
    ``unsupported`` to ``supported`` on this codec).
    What follows the destination is read by
    :func:`_route_after_destination`.  A route whose next hop is in
    another VRF (``global``, ``nexthop-vrf``) is left out, and a row
    says how many (:func:`next_hop_elsewhere_rows`); so is a route
    whose next hop comes from DHCP (``dhcp``, :func:`_from_dhcp_rows`),
    and a line that states a route and that neither pattern takes (no
    next hop, a destination with ``/<length>``, a ``topology``):
    :func:`unread_routes_row`.

    A route of administrative distance 255 is one the router does not
    install: Cisco gives 255 as the distance of a source the router
    does not believe, whose route it keeps out of the routing table
    ("Understand Administrative Distance", document 15986).  It is a
    statement the source holds and does not run, and is left out.
    Kept, it was written onto targets that install it (IOS XR takes 1
    to 254, and wrote 254).

    An ``ip default-gateway`` is a route to the default only where the
    device does not route, and one default is kept either way
    (:func:`_one_default`).

    Returns:
        ``(routes, left_out, rows)``: the routes; ``(kind, path)`` for
        each route the router does not install and each default the
        device does not use, for
        :func:`netcanon.migration._tier3_detection.left_out_rows`; and
        the rows for the routes whose next hop is in another VRF or
        comes from DHCP, and for the route lines not read.
    """
    routes: list[CanonicalStaticRoute] = []
    left_out: list[tuple[str, list[str]]] = []
    elsewhere = 0
    from_dhcp = {"ip": 0, "ipv6": 0}
    not_read: list[str] = []
    gateways: list[CanonicalStaticRoute] = []
    routing: bool | None = None
    platform_routes: bool | None = None
    for line in ticked(raw.splitlines()):
        stated = _IP_ROUTING_RE.match(line)
        if stated:
            routing = stated.group(1) is None
            continue
        if _STACK_MEMBER_RE.match(line):
            platform_routes = False
            continue
        if _ROUTER_PID_RE.match(line):
            platform_routes = True
            continue
        m6 = _STATIC_ROUTE_V6_RE.match(line)
        if m6:
            vrf = m6.group(1) or ""
            dest = m6.group(2)  # already <prefix>/<len> form
            gateway, iface, metric, description, away, dhcp = _route_after_destination(
                [m6.group(3), *(m6.group(4) or "").split()], _is_ipv6_literal, vrf,
            )
            if metric == _NOT_INSTALLED:
                left_out.append(("distance-255", _route_path("ipv6", vrf, dest)))
                continue
            if dhcp:
                from_dhcp["ipv6"] += 1
                continue
            if away:
                elsewhere += 1
                continue
            routes.append(CanonicalStaticRoute(
                destination=dest,
                gateway=gateway,
                interface=iface,
                vrf=vrf,
                metric=metric,
                description=description,
            ))
            continue
        m = _STATIC_ROUTE_RE.match(line)
        if m:
            vrf = m.group(1) or ""
            dest_ip = m.group(2)
            mask = m.group(3)
            gw_or_iface = m.group(4)
            prefix_len = _mask_to_prefix(mask, vendor="cisco_iosxe_cli")
            dest = f"{dest_ip}/{prefix_len}"
            gateway, iface, metric, description, away, dhcp = _route_after_destination(
                [gw_or_iface, *(m.group(5) or "").split()], _is_ipv4_literal, vrf,
            )
            if metric == _NOT_INSTALLED:
                left_out.append(("distance-255", _route_path("ip", vrf, dest)))
                continue
            if dhcp:
                from_dhcp["ip"] += 1
                continue
            if away:
                elsewhere += 1
                continue
            routes.append(CanonicalStaticRoute(
                destination=dest,
                gateway=gateway,
                interface=iface,
                vrf=vrf,
                metric=metric,
                description=description,
            ))
            continue
        m = _DEFAULT_GATEWAY_RE.match(line)
        if m:
            # ``ip default-gateway X`` -> 0.0.0.0/0 via X, where the
            # device does not route (:func:`_one_default`).  Aruba's
            # renderer re-collapses this back to the native
            # ``ip default-gateway`` form.
            gateways.append(CanonicalStaticRoute(
                destination="0.0.0.0/0",
                gateway=m.group(1),
            ))
            routes.append(gateways[-1])
            continue
        in_vrf = vrf_of_a_route(line)
        if in_vrf is not None:
            not_read.append(in_vrf)
    routes, defaults_left_out = _one_default(
        routes, gateways, routing if routing is not None else platform_routes,
    )
    left_out.extend(defaults_left_out)
    rows = next_hop_elsewhere_rows(
        "ip route", elsewhere,
        "ip route vrf <name> ... <next hop> global, ipv6 route ... nexthop-vrf <name>",
    )
    rows.extend(_from_dhcp_rows(from_dhcp))
    if not_read:
        rows.append(unread_routes_row("ip route", len(not_read), dict.fromkeys(not_read)))
    return routes, left_out, rows


def _one_default(
    routes: list[CanonicalStaticRoute],
    gateways: list[CanonicalStaticRoute],
    routing: bool | None,
) -> tuple[list[CanonicalStaticRoute], list[tuple[str, list[str]]]]:
    """Keep the one default the device uses, and say what is left out.

    A device that routes does not use its default gateway
    (:data:`_DEFAULT_GATEWAY_RE`): each route an ``ip
    default-gateway`` line made is left out.  A device that does not
    route uses its gateway: where it states one, each other route to
    the default of the global table is left out, since no Cisco page
    found says whether such a device uses it as well, and written for
    a target that routes the two would be two defaults.  Where the
    config says neither (no routing line, and a platform it does not
    name), a gateway beside a route to the default is left out and the
    route is kept: no route is dropped on an inference, and one
    default is written.  A gateway that is the only default is kept,
    and a config with no gateway keeps its routes.

    Args:
        routes: The routes read, in the order of their lines.
        gateways: The routes the ``ip default-gateway`` lines made.
        routing: Whether the device routes (:data:`_IP_ROUTING_RE`),
            or ``None`` where the config does not say.

    Returns:
        ``(routes, left_out)``: the routes kept, and ``(kind, path)``
        for each route left out, as
        :func:`netcanon.migration._tier3_detection.left_out_rows`
        takes them (the path names no address).
    """
    if not gateways:
        return routes, []
    made = {id(route) for route in gateways}

    def is_other_default(route: CanonicalStaticRoute) -> bool:
        return (
            route.destination == "0.0.0.0/0" and not route.vrf
            and id(route) not in made
        )

    if routing is None and not any(is_other_default(route) for route in routes):
        return routes, []
    if routing is None or routing:
        kind = "router-gateway" if routing else "unstated-gateway"
        kept = [route for route in ticked(routes) if id(route) not in made]
        return kept, [(kind, ["ip", "default-gateway"])] * len(gateways)
    kept = [route for route in ticked(routes) if not is_other_default(route)]
    left_out = len(routes) - len(kept)
    return kept, [("host-default", ["ip", "route", "0.0.0.0/0"])] * left_out


# -- SNMP parse helpers (shared via re-export for sibling codecs if needed)

# Each reads one line (``[^\S\n]``, never ``\s``): see _HOSTNAME_RE.
# ``snmp-server community <string> [view <v>] [RO | RW] [ipv6 <acl>]
# [<acl>]``, the string and the rest of its line.
_SNMP_COMMUNITY_RE = re.compile(
    r'^snmp-server[^\S\n]+community[^\S\n]+(\S+)([^\n]*)',
    re.IGNORECASE | re.MULTILINE,
)
#: The words of a community line that say its access and nothing else.
#: "An SNMP community string permits read-only access to all objects"
#: where neither is given (Cisco, ``snmp-server community``).
_COMMUNITY_RO = frozenset({"ro"})
_COMMUNITY_RW = frozenset({"rw"})
_SNMP_LOCATION_RE = re.compile(
    r'^snmp-server[^\S\n]+location[^\S\n]+(.+)$', re.IGNORECASE | re.MULTILINE,
)
_SNMP_CONTACT_RE = re.compile(
    r'^snmp-server[^\S\n]+contact[^\S\n]+(.+)$', re.IGNORECASE | re.MULTILINE,
)
# A host the tree's trap hosts hold: one sent v1 or v2c notifications,
# with a community, or SNMPv3 ones as the user its line names where
# the community goes (`... version 3 {noauth|auth|priv} <user>`).  A
# `version 3` line that states no level and user is not read: read as
# a v2c host, as it once was, it was sent the tree's first community.
# It is a row (`host_line_trap_host`, `_snmp_host_of`).  So is a
# line that names a VRF (`vrf <name>`: the global table has no
# name on such a line) or a UDP port other than 162 (`udp-port
# <n>`): the tree holds neither, and such a host was written in
# the target's global table to port 162, where its traps reach
# nothing.
_SNMP_HOST_RE = re.compile(
    r'^snmp-server[^\S\n]+host[^\S\n]+(\d+\.\d+\.\d+\.\d+)(?![\d.])'
    r'([^\n]*)',
    re.IGNORECASE | re.MULTILINE,
)


def _snmp_host_of(line: str) -> CanonicalSNMPTrapHost | None:
    """The trap host an ``snmp-server host`` *line* states, or ``None``
    where it is not read (:func:`host_line_trap_host`): a ``version 3``
    line that names no level and user, and a line that names another
    VRF or UDP port, is a row."""
    m = _SNMP_HOST_RE.match(line)
    return host_line_trap_host(m.group(1), m.group(2)) if m else None


# SNMPv3 user line.  Canonical shape on Cisco IOS-XE CLI:
#
#   snmp-server user <name> <group> v3
#       [auth {md5|sha|sha-2 {256|384|512}} <pass>]
#       [priv {des|3des|aes {128|192|256}} <pass>]
#
# The ``auth`` and ``priv`` clauses are both optional (noAuthNoPriv
# is expressible).  ``auth sha-2 256/384/512`` (from 17.10.1a) and
# ``priv aes 128/192/256`` use two tokens; every other name is one.
# A ``sha-2`` line once matched nothing, so the user was lost unsaid.
# ``sha224`` to ``sha512`` as one token are no Cisco form; they are
# read because releases of this codec up to 0.8.2 wrote them.
#
# ``encrypted`` is an optional keyword immediately after ``v3`` and BEFORE the
# auth clause, per the Cisco command reference:
#     snmp-server user <n> <grp> {v1|v2c|v3 [encrypted] [auth {md5|sha} <p>]}
#                                [priv ...]
# It says the value that follows is the stored, already-derived key rather than
# a passphrase.  This regex used to have no place for it and ended ``\s*$``, so
# a line carrying it matched NOTHING and the whole user disappeared -- a silent
# loss, not a degraded one.  (An older comment here claimed the trailer "lands
# in the passphrase bucket and round-trips back out on render"; it did not, and
# the keyword is not a trailer.)
#
# ``access [ipv6 <acl>] [priv <acl>] <acl>`` after the keys restricts the
# hosts the user is answered from.  Up to 0.8.2 such a line matched nothing
# either, and the user was lost unsaid; it is read now, and the user is left
# out with a row, as a user whose group restricts it is (``V3Groups``).
_SNMP_V3_USER_RE = re.compile(
    r"^snmp-server[^\S\n]+user[^\S\n]+(\S+)[^\S\n]+(\S+)[^\S\n]+v3"
    r"(?:[^\S\n]+(encrypted))?"
    r"(?:[^\S\n]+auth[^\S\n]+"
    r"(md5|sha-2[^\S\n]+(?:256|384|512)|sha|sha224|sha256|sha384|sha512)"
    r"[^\S\n]+(\S+))?"
    r"(?:[^\S\n]+priv[^\S\n]+(des|3des|aes)(?:[^\S\n]+(128|192|256))?[^\S\n]+(\S+))?"
    r"(?:[^\S\n]+(access)(?=[^\S\n]|$)[^\n]*|[^\S\n]*)$",
    re.IGNORECASE | re.MULTILINE,
)


_DHCP_POOL_HEADER_RE = re.compile(
    r"^ip\s+dhcp\s+pool\s+(\S+)", re.IGNORECASE,
)
def _parse_dhcp_pools(
    raw: str, interfaces: list[CanonicalInterface],
) -> tuple[list[CanonicalDHCPPool], list[str], list[tuple[str, list[str]]]]:
    """Read the ``ip dhcp pool`` stanzas as the server hands them out.

    A pool serves every address of its ``network`` that is not excluded
    (``ip dhcp excluded-address``) and not the device's own, on the
    interface whose subnet it is: :mod:`.dhcp_pools`, which cites
    Cisco's configuration guide, makes the tree's run of addresses and
    the interface from them.

    Returns:
        The pools; the rows of what the tree has no place for; and the
        statements left out because they are not in force (every pool,
        under ``no service dhcp``).
    """
    lines = raw.splitlines()
    stated = Pools()
    # Loop skeleton (open on ``ip dhcp pool``, close on ``!`` or a line
    # in column 0, flush at the end) is the shared codecs/_scanner
    # helper.  A pool entered again is the same pool.
    scan_stanzas(
        lines,
        is_header=_DHCP_POOL_HEADER_RE.match,
        open_scratch=lambda m: stated.pool(m.group(1)),
        on_line=read_pool_line,
        build=lambda pool: pool,
        is_terminator=lambda line: line.startswith("!") or (line and not line[0].isspace()),
    )
    return pools_of(stated.stated(), read_top(lines), interfaces)


# Modern IOS-XE RADIUS: named stanza
#   radius server <name>
#    address ipv4 <ip> auth-port <N> acct-port <N>
#    key [0|6|7] <secret>
# 0 (or no type) is the secret as typed, 7 is Cisco's reversible type 7,
# 6 is AES under the device's own master key (see _radius_key).
_RADIUS_SERVER_HEADER_RE = re.compile(
    r"^radius\s+server\s+(\S+)", re.IGNORECASE,
)

#: The headers of the stanzas this parser reads by their indentation
#: (``interface``, ``vlan``, ``vlan configuration``, ``vrf definition`` /
#: ``ip vrf``, ``ip dhcp pool``, ``radius server``).
#: In a text with no indentation, one of them followed by a line that
#: is none of them, no ``!``, no comment, no ``exit`` and no ``end``
#: has its body at the left margin
#: (:func:`.._scanner.first_flat_stanza`).
_STANZA_HEADERS = (
    _IFACE_RE, _VLAN_RE, _VLAN_CONFIG_RE, _VRF_DEFINITION_RE,
    _DHCP_POOL_HEADER_RE, _RADIUS_SERVER_HEADER_RE,
)
_RADIUS_ADDRESS_RE = re.compile(
    r"^\s+address\s+ipv4\s+(\d+\.\d+\.\d+\.\d+)"
    r"(?:\s+auth-port\s+(\d+))?"
    r"(?:\s+acct-port\s+(\d+))?",
    re.IGNORECASE,
)
_RADIUS_KEY_RE = re.compile(
    r"^\s+key\s+(?:(\d+)\s+)?(\S.*)$",
    re.IGNORECASE,
)
# Legacy IOS: single line
#   radius-server host <ip> [auth-port <N>] [acct-port <N>]
#       [key [0|7] <secret>]
_RADIUS_HOST_LEGACY_RE = re.compile(
    r"^radius-server\s+host\s+(\d+\.\d+\.\d+\.\d+)"
    r"(?:\s+auth-port\s+(\d+))?"
    r"(?:\s+acct-port\s+(\d+))?"
    r"(?:\s+key\s+(?:(\d+)\s+)?(\S.*))?",
    re.IGNORECASE,
)


def _radius_key(key_type: str, key_val: str) -> str:
    """The canonical value of ``key [<type>] <value>``.

    Type 0, or none, is the secret as typed.  Any other type is a form
    only an IOS-XE device reads -- 7 is Cisco's reversible type 7, 6 is
    AES under the device's own master key -- and is carried behind
    :data:`IOSXE_ENVELOPE` with its type, so that no other platform
    takes it for the secret and an IOS-XE output writes it back as it
    was.  Until 2026-10 the type was kept IN the value (``7 <blob>``),
    which the RADIUS policy read as a literal secret, and the legacy
    form dropped it, so an IOS-XE output wrote the blob as plaintext.
    """
    if not key_val:
        return ""
    if not key_type or key_type == "0":
        return key_val
    return f"{IOSXE_ENVELOPE}{key_type} {key_val}"


def _parse_radius_servers(raw: str) -> list[tuple[str, CanonicalRADIUSServer]]:
    """Extract RADIUS server definitions from IOS CLI text, each with the
    name it is defined under (``""`` for the legacy one-liner, which has
    none): a group names a server by it (:mod:`.radius_groups`).

    Handles both the modern named-stanza form (``radius server NAME`` /
    ``address ipv4 ...`` / ``key ...``) and the legacy one-liner
    (``radius-server host X auth-port N key SECRET``).
    """
    servers: list[tuple[str, CanonicalRADIUSServer]] = []
    current: CanonicalRADIUSServer | None = None
    name = ""

    for line in ticked(raw.splitlines()):
        # Modern header opens a new stanza.
        header = _RADIUS_SERVER_HEADER_RE.match(line)
        if header:
            if current is not None and current.host:
                servers.append((name, current))
            current = CanonicalRADIUSServer(host="")
            name = header.group(1)
            continue

        # Legacy single-line form.
        legacy = _RADIUS_HOST_LEGACY_RE.match(line)
        if legacy:
            # Flush any in-progress modern stanza before recording legacy.
            if current is not None and current.host:
                servers.append((name, current))
                current = None
            host = legacy.group(1)
            auth_port = int(legacy.group(2) or 1812)
            acct_port = int(legacy.group(3) or 1813)
            key = _radius_key(
                legacy.group(4) or "", (legacy.group(5) or "").strip(),
            )
            servers.append(("", CanonicalRADIUSServer(
                host=host,
                auth_port=auth_port,
                acct_port=acct_port,
                key=key,
            )))
            continue

        if current is None:
            continue

        # Modern-stanza body.
        if line.startswith("!") or (line and not line[0].isspace()):
            if current.host:
                servers.append((name, current))
            current = None
            continue
        am = _RADIUS_ADDRESS_RE.match(line)
        if am:
            current.host = am.group(1)
            if am.group(2):
                current.auth_port = int(am.group(2))
            if am.group(3):
                current.acct_port = int(am.group(3))
            continue
        km = _RADIUS_KEY_RE.match(line)
        if km:
            current.key = _radius_key(km.group(1) or "", km.group(2).strip())

    if current is not None and current.host:
        servers.append((name, current))
    return servers


def _parse_local_users(raw: str) -> list[CanonicalLocalUser]:
    """Extract ``username NAME privilege N secret|password ...`` lines.

    ``username NAME [privilege N] nopassword`` is an account with no
    secret, and is read as one (an empty ``hashed_password``): every
    target writes a review line in its place
    (:func:`netcanon.migration._user_secrets.holds_no_secret`).

    Cisco IOS privilege scale is 1-15 (15 = full admin).  We map that
    to CanonicalLocalUser.privilege_level verbatim and set the
    canonical ``role`` to ``admin`` for privilege 15, ``operator`` for
    anything else — gives VLAN-centric target codecs (Aruba AOS-S
    manager/operator distinction) a deterministic mapping without
    guessing.

    Hashed passwords are preserved verbatim including the Cisco
    type-digit prefix (``5 $1$..``, ``7 091C08``, ``9 $9$..``) so a
    lossless round-trip back to a Cisco target can reconstruct the
    original command.  Other codecs that render plaintext or BCrypt
    hashes can reject these as lossy.
    """
    users: list[CanonicalLocalUser] = []
    seen_names: set[str] = set()
    for line in ticked(raw.splitlines()):
        m = _LOCAL_USER_RE.match(line)
        if not m:
            continue
        name = m.group(1)
        # Cisco sometimes emits multiple lines per user (e.g. adding
        # ssh pubkeys).  Dedupe by name — first wins.
        if name in seen_names:
            continue
        seen_names.add(name)
        privilege_str = m.group(2)
        privilege = int(privilege_str) if privilege_str else 1
        # m.group(3) is the "secret" or "password" keyword.  The render
        # path always normalises to "secret" (IOS-XE-preferred form) on
        # re-emit, so the canonical model does not distinguish them.
        hash_type = m.group(4) or ""
        # ``nopassword``: no secret at all (group 5 is then empty).
        hash_payload = (m.group(5) or "").strip()
        # Preserve the type digit as part of the opaque hash so the
        # target codec's render can reconstruct if needed.  Type 0
        # ("password 0 X" / "secret 0 X") is Cisco's wire-explicit
        # spelling of *plaintext* — the device hashes on commit, and
        # the canonical model already represents plaintext as a bare
        # value with no leading-digit prefix.  Preserving the "0 "
        # prefix would (a) confuse classify_hash (it only recognises
        # 5/7/8/9 as hash markers and treats "0 cisco" as a plaintext
        # literal whose text happens to start with "0 "), and (b)
        # cause render._split_cisco_hash to re-emit the prefix on top
        # of a fresh "secret 0 " marker, producing "secret 0 0 cisco"
        # and breaking parse↔render symmetry.  Strip it here so type 0
        # round-trips through the plaintext path.
        if hash_type and hash_type != "0":
            hashed = f"{hash_type} {hash_payload}"
        else:
            hashed = hash_payload
        users.append(CanonicalLocalUser(
            name=name,
            privilege_level=privilege,
            hashed_password=hashed,
            # IOS-XE states a privilege level and no role: a role
            # made up here was written by other targets as a name of
            # theirs (netcanon/migration/_roles.py).
        ))
    return users


#: Any ``username`` line: the name is group 1, the words after it group 2.
_USERNAME_WORDS_RE = re.compile(r"^username\s+(\S+)\s+(\S.*)$", re.IGNORECASE)

#: A privilege level, 0 to 15.
_A_LEVEL_RE = re.compile(r"1[0-5]|[0-9]")

#: The words of a ``username`` line that hold the account to less than
#: its privilege level says, and what the tree has no form for: it runs
#: one command and is logged out, is in a CLI view, may log in from an
#: access list's hosts only, may log in once, or has the attributes of
#: an ``aaa attribute list``, a privilege level of its own among those
#: such a list can hold (Cisco, ``username``, in the IOS XE 17.14
#: command reference of the Catalyst 9200:
#: https://www.cisco.com/c/en/us/td/docs/switches/lan/catalyst9200/software/release/17-14/command_reference/b_1714_9200_cr/security_commands.html).
_HOLDS_AN_ACCOUNT_TO_LESS = (
    "autocommand", "view", "access-class", "one-time", "aaa",
)


def _accounts_with_their_limits(
    raw: str, users: list[CanonicalLocalUser],
) -> tuple[list[CanonicalLocalUser], list[str]]:
    """*users* without those another ``username`` line holds to less, and
    the row that counts them.

    IOS-XE prints an account's options on lines of their own.  Cisco's
    own example of an account for somebody who may see the configuration
    and nothing else is ``privilege 15`` with ``autocommand show
    running-config`` (User Security Configuration Guide, "Configuring
    Security with Passwords, Privileges, and Logins":
    https://cisco.com/c/en/us/td/docs/ios-xml/ios/sec_usr_cfg/configuration/xe-17/sec-usr-cfg-xe-17-book/sec-cfg-sec-4cli.html).
    Up to 0.8.1 the first line was read and the second was a row, so that
    the account was a full administrator of every target.

    A later line that states a lower privilege level gives the account
    that level, as the router does.
    """
    if not users:
        return users, []
    held: dict[str, str] = {}
    level: dict[str, int] = {}
    for line in ticked(raw.splitlines()):
        m = _USERNAME_WORDS_RE.match(line)
        if m is None:
            continue
        words = m.group(2).lower().split()
        for at, word in enumerate(words):
            if word in ("secret", "password"):
                break  # the rest is the password
            if word in _HOLDS_AN_ACCOUNT_TO_LESS:
                held.setdefault(m.group(1), word)
                break
            if word == "privilege" and _A_LEVEL_RE.fullmatch(" ".join(words[at + 1 : at + 2])):
                level[m.group(1)] = int(words[at + 1])
    kept = [user for user in users if user.name not in held]
    for user in kept:
        user.privilege_level = min(
            user.privilege_level, level.get(user.name, user.privilege_level),
        )
    if len(kept) == len(users):
        return kept, []
    by = dict.fromkeys(held[user.name] for user in users if user.name in held)
    return kept, [
        f"username ... {', '.join(by)}: {len(users) - len(kept)} accounts held "
        f"to less than their privilege level says are not translated, since "
        f"without that limit each would have every right of the level"
    ]


def _parse_snmp(raw: str) -> tuple[CanonicalSNMP | None, list[str]]:
    """Extract SNMP server config from IOS CLI text.

    Every ``snmp-server community`` line is read, one record a string;
    a community whose line names a view or an ACL is left out, and
    counted in a row (:class:`.._helpers.Communities`).  So is an
    SNMPv3 user whose group restricts it to a view, an ACL or a context,
    or whose line names an ACL (:class:`.._helpers.V3Groups`).

    Returns:
        The SNMP record, or None when no snmp-server lines are present
        so the downstream canonical tree doesn't carry an empty stub;
        and the rows for the communities and users left out.
    """
    communities = Communities(default=False)
    for m in ticked(_SNMP_COMMUNITY_RE.finditer(raw)):
        words = m.group(2).split()
        access, why = community_access(words, _COMMUNITY_RO, _COMMUNITY_RW)
        communities.state(m.group(1), access, why, by=held_by(words))
    location_m = _SNMP_LOCATION_RE.search(raw)
    contact_m = _SNMP_CONTACT_RE.search(raw)
    hosts = [
        host for host in (
            host_line_trap_host(address, rest)
            for address, rest in ticked(_SNMP_HOST_RE.findall(raw))
        )
        if host is not None
    ]
    # SNMPv3 users — each match is (name, group, auth_proto, auth_pass,
    # priv_proto, priv_keybits, priv_pass).  Last three are empty when
    # the user is auth-no-priv; middle two empty when no-auth-no-priv.
    v3_matches = list(_SNMP_V3_USER_RE.finditer(raw))
    rows = communities.rows("snmp-server community")
    read = communities.read()
    if not (read or location_m or contact_m or hosts or v3_matches):
        return None, rows
    from ...canonical.intent import CanonicalSNMPv3User  # lazy local import
    snmp = CanonicalSNMP(communities=read)
    if location_m:
        snmp.location = location_m.group(1).strip().strip('"')
    if contact_m:
        snmp.contact = contact_m.group(1).strip().strip('"')
    # Each host with the community its line sends it, or the v3 user
    # it is sent notifications as.
    snmp.trap_hosts = hosts
    from ..._usm_keys import LOCALISED  # lazy: policy module
    # A user whose line names an ACL is left out (below).
    with_an_acl: set[str] = set()
    for m in v3_matches:
        name, group, enc, auth_p, auth_pw, priv_p, priv_bits, priv_pw, acl = m.groups()
        if acl:
            with_an_acl.add(name)
        # ``encrypted`` marks the value as the stored, already-derived key;
        # without it the slot holds the operator's passphrase and the codec
        # default applies.
        kind = LOCALISED if enc else ""
        # Cisco spells ``aes 128`` / ``aes 192`` / ``aes 256`` as two
        # tokens; canonicalise to the single-token form.  ``3des`` /
        # ``des`` are single tokens; preserved.  Missing priv_bits
        # with ``aes`` falls back to aes128 (Cisco default).
        # ``sha-2 256`` is SHA-256: the canonical name is the size after
        # ``sha``.
        auth_p = (auth_p or "").lower()
        if auth_p.startswith("sha-2"):
            auth_p = "sha" + auth_p.split()[-1]
        if priv_p and priv_p.lower() == "aes":
            priv_p_norm = f"aes{priv_bits}" if priv_bits else "aes128"
        elif priv_p:
            priv_p_norm = priv_p.lower()
        else:
            priv_p_norm = ""
        snmp.v3_users.append(CanonicalSNMPv3User(
            name=name,
            group=group,
            auth_protocol=auth_p,
            auth_passphrase=auth_pw or "",
            auth_kind=kind,
            priv_protocol=priv_p_norm,
            priv_passphrase=priv_pw or "",
            priv_kind=kind,
        ))
    rows += v3_groups_of(raw).keep(snmp, "snmp-server user", with_an_acl)
    rows += may_be_off_rows(raw, snmp)
    if not (read or location_m or contact_m or snmp.trap_hosts or snmp.v3_users):
        return None, rows
    return snmp, rows


# ---------------------------------------------------------------------------
# Lines in column 0 that nothing translates
# ---------------------------------------------------------------------------


def _a_syslog_line(line: str) -> bool:
    """Whether *line* is a ``logging`` line :func:`_parse_globals`
    reads: one that names a host's address."""
    m = _SYSLOG_LINE_RE.match(line)
    return m is not None and _syslog_host(m.group(1)) is not None


def _template_opened(line: str) -> str | None:
    """The name of the interface template a line in column 0 opens
    (``template <name>``), or ``None``."""
    words = line.split()
    if line[:1].isspace() or len(words) != 2 or words[0].lower() != "template":
        return None
    return words[1]


def _template_sourced(line: str) -> str | None:
    """The name of the template an indented ``source template <name>``
    line binds, or ``None``."""
    words = line.split()
    if not line[:1].isspace() or len(words) != 3:
        return None
    if [word.lower() for word in words[:2]] != ["source", "template"]:
        return None
    return words[2]


#: The lines in column 0 a reader of this module takes, every one of
#: them, by what each reader asks of a line: a pattern's ``match``, or
#: a function that says whether the line is read.  An ``interface``
#: header is a record, the VXLAN container (``interface nve1``) or a
#: row of its own (``interface range``, a sub-interface whose tag is
#: not read); a ``template`` header opens an interface template,
#: written out into the interfaces that bind it or a row
#: (``with_profiles_written_out``); a ``vlan``, ``vlan configuration``, ``vrf definition``,
#: ``ip dhcp pool`` or ``radius server`` line is the header of a stanza
#: whose lines are read; an ``ip route`` line is a route, or counted in
#: the row for routes the router does not install, whose next hop is
#: in another VRF or comes from DHCP, or whose line is not read; ``ip dhcp excluded-address`` is read or counted in a
#: row of its own; a ``logging`` line is a syslog host where it names
#: one's address.  The readers that read one line of a kind are
#: :data:`_READ_ONCE`, and the local users are read one line a name
#: (:func:`_rows_for_what_no_reader_takes`).  A reader that is added to
#: the parse is added to one of them, and the other way round.
_TOP_LEVEL_READERS: tuple[Callable[[str], object], ...] = (
    _IFACE_RE.match,
    _CLOCK_TIMEZONE_RE.match,
    _template_opened,
    _VRF_DEFINITION_RE.match,
    _VLAN_RE.match,
    _VLAN_CONFIG_RE.match,
    tags_every_native_vlan,
    _TOP_NAME_SERVER_RE.match,
    _TOP_NTP_SERVER_RE.match,
    _a_syslog_line,
    _STATIC_ROUTE_RE.match,
    _STATIC_ROUTE_V6_RE.match,
    states_a_route,
    _DEFAULT_GATEWAY_RE.match,
    _SNMP_COMMUNITY_RE.match,
    _snmp_host_of,
    _SNMP_V3_USER_RE.match,
    _DHCP_POOL_HEADER_RE.match,
    a_top_line,
    _RADIUS_SERVER_HEADER_RE.match,
    _RADIUS_HOST_LEGACY_RE.match,
    _FHRP_VRRP_V3_RE.match,
)

#: The readers that read the first line of their kind and no other,
#: each giving the match it reads or ``None``: the tree holds one
#: hostname, release, domain, SNMP location and contact, and one
#: anycast-gateway MAC.  A later line of the kind is in no output, and
#: a row says so.  Every ``snmp-server community`` line is read, or
#: counted in the row of communities left out (:func:`_parse_snmp`).
_READ_ONCE: tuple[Callable[[str], re.Match[str] | None], ...] = (
    _HOSTNAME_RE.search,
    _VERSION_RE.search,
    _TOP_DOMAIN_RE.search,
    _SNMP_LOCATION_RE.search,
    _SNMP_CONTACT_RE.search,
    _anycast_mac_read,
)

#: Words of a session, not of the configuration: a pasted ``configure
#: terminal``, ``end`` or ``write memory`` holds nothing to translate.
_SESSION_WORDS = frozenset({"configure", "end", "exit", "write"})

#: A line the device prints around the configuration, not a line of
#: it: ``Building configuration...`` and ``Current configuration : N
#: bytes`` above ``show running-config``, ``Using N out of N bytes``
#: above ``show startup-config`` (Cisco's command reference prints it
#: with and without the ``uncompressed size``), and the markers it
#: prints around the ``boot`` lines.  Batfish's Cisco IOS grammar skips
#: a line that begins with any of them (``Cisco_ignored.g4``).  Matched
#: whole, after the line's trailing white space.
_PRINTOUT_RE = re.compile(
    r"Building configuration\.\.\."
    r"|Current configuration[ \t]*:[ \t]*\d{1,12}[ \t]+bytes"
    r"|Using[ \t]+\d{1,12}[ \t]+out[ \t]+of[ \t]+\d{1,12}[ \t]+bytes"
    r"(?:,[ \t]*uncompressed[ \t]+size[ \t]*=[ \t]*\d{1,12}[ \t]+bytes)?"
    r"|boot-start-marker|boot-end-marker",
)

#: The words IOS-XE configurations begin a line in column 0 with, which
#: a row may show: the words the committed IOS-XE inputs begin such a
#: line with, the words this module's readers and the IOS-XE Tier-3
#: patterns read, and words of the top-level commands Batfish's Cisco
#: IOS grammar reads (``CiscoParser.g4``'s stanzas, and the lines
#: ``Cisco_ignored.g4`` skips).  A line that begins with another word is
#: said all the same, in a row that counts such lines and shows none of
#: their text (:func:`_rows_for_what_no_reader_takes`).  A word missing
#: here costs a row its name, never the row.
_COMMAND_WORDS = frozenset({
    "aaa", "access-list", "alias", "app-hosting", "archive", "banner",
    "bfd", "boot", "call-home", "cdp", "class-map", "clock",
    "control-plane", "crypto", "cts", "device-tracking", "diagnostic",
    "dot1x", "enable", "errdisable", "event", "fabric", "file", "flow",
    "hardware", "hostname", "interface", "iox", "ip", "ipv6", "key",
    "kron", "l2vpn", "license", "line", "lldp", "logging", "login", "mac",
    "memory", "mlag", "mmi", "monitor", "mpls", "multilink",
    "netconf-yang", "network-clock", "ntp", "object-group", "parser",
    "platform", "policy-map", "port-channel", "power", "privilege",
    "process", "radius", "radius-server", "redundancy", "restconf",
    "route-map", "router", "sampler", "scheduler", "sdm", "service",
    "snmp-server", "spanning-tree", "stack-power", "stackwise-virtual",
    "subscriber", "switch", "switchport", "system", "table-map", "tacacs",
    "tacacs-server", "telemetry", "template", "time-range", "track",
    "transceiver", "udld", "username", "version", "vlan", "vrf", "vstack",
    "vtp", "wsma", "zone", "zone-pair",
})

#: The words of :data:`_COMMAND_WORDS` whose second word says which of
#: their commands a line is (``ip ssh``, ``spanning-tree mode``,
#: ``line vty``, ``router ospf``).  After any other the second word is
#: often a name the operator chose (``hostname``, ``username``,
#: ``sampler``, ``template``, ``route-map``), which a row does not show
#: (``_tier3_detection.command_label``).  ``logging`` is not one:
#: IOS-XE takes a syslog host's address or its NAME straight after the
#: word (``logging <host>``), and a name is a value.
_FAMILIES = frozenset({
    "aaa", "alias", "app-hosting", "banner", "bfd", "boot", "cdp",
    "clock", "control-plane", "crypto", "cts", "device-tracking",
    "diagnostic", "dot1x", "enable", "errdisable", "event", "fabric",
    "file", "flow", "hardware", "ip", "ipv6", "key", "kron", "l2vpn",
    "license", "line", "lldp", "login", "mac", "memory", "mlag", "mmi",
    "monitor", "mpls", "multilink", "netconf-yang", "network-clock",
    "ntp", "object-group", "parser", "platform", "port-channel", "power",
    "privilege", "process", "radius", "radius-server", "router",
    "scheduler", "sdm", "service", "snmp-server", "spanning-tree",
    "stack-power", "subscriber", "switchport", "system", "tacacs",
    "tacacs-server", "telemetry", "transceiver", "udld", "vlan", "vstack",
    "vtp", "wsma", "zone", "zone-pair",
})


def _line_at(raw: str, start: int) -> str:
    """The line of *raw* that begins at *start*, as
    ``str.splitlines`` gives it."""
    end = raw.find("\n", start)
    return raw[start : end if end != -1 else len(raw)].splitlines()[0]


def _rows_for_what_no_reader_takes(raw: str) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for the lines in column
    0 that nothing translates.

    A line in column 0 is a statement of the top level, or the header
    of a stanza whose lines are under it.  One that no reader takes --
    :data:`_TOP_LEVEL_READERS`, the line each of :data:`_READ_ONCE`
    reads, the first ``username`` line of each name in the form
    :func:`_parse_local_users` reads, a line a Tier-3 pattern gives a
    row of its own (``_tier3_detection.is_an_iosxe_cli_section_line``)
    -- and that is not a word of a session (:data:`_SESSION_WORDS`) or
    a line the device prints around the configuration
    (:data:`_PRINTOUT_RE`) is in no output, and a row says so
    (``_tier3_detection.unread_top_level_rows``): a row of its command
    word (:data:`_COMMAND_WORDS`, :data:`_FAMILIES`), one for each kind
    of line, past ``_tier3_detection.LEFT_OUT_ROWS_SHOWN`` of them one
    that counts the rest; a line that begins with a word IOS-XE
    configurations are not seen to begin with is counted in one row,
    with the number of the first such line and nothing of its text
    (``_tier3_detection.no_command_row``), which is no sign that the
    text was a config.  A line that does not begin with a letter (a
    ``!``) is no command, and is not counted.

    Up to 0.7.7 only the kinds a Tier-3 pattern named had a row, and an
    IOS-XE config's spanning tree, its ``line``, SSH, HTTP and AAA
    settings, its ``logging`` settings, its routing protocols
    (``router ospf``, ``router bgp``), a second SNMP community and a
    second line of a local user were in no output and no row, in jobs
    that said
    ``completed``.  So every line is asked, not a list of kinds, as the
    Arista EOS, Cisco NX-OS, Aruba AOS-CX, Cisco IOS XR, Aruba AOS-S
    and OS10 parsers ask them.  Not reached: a line of a stanza
    (indented) that the stanza's reader does not take; and a banner, a
    menu's text, a line's message or a macro, whose lines -- the one
    that opens it among them -- are text, emptied before any reader
    (:func:`without_banner_bodies`).

    Args:
        raw: The text the readers are given, its bodies emptied
            (:func:`without_banner_bodies`) and before any stanza is
            taken out of it, so that a line has the number it has in the
            text that was pasted.

    Returns:
        The rows, in the order their lines come; the row that counts
        lines with no known command word last.
    """
    once: dict[str, int] = {}
    for read in _READ_ONCE:
        m = read(raw)
        if m is not None:
            line = _line_at(raw, m.start())
            once[line] = once.get(line, 0) + 1
    users: set[str] = set()

    def taken(line: str) -> bool:
        # The lines come in order: a line a reader of one line read is
        # taken once, as the parse reads it once (no line before it
        # can be the same, or the reader would have read that one).
        if once.get(line):
            once[line] -= 1
            return True
        user = _LOCAL_USER_RE.match(line)
        if user is not None:
            # The first line of a name is read, a later one is not
            # (``_parse_local_users``).
            if user.group(1) in users:
                return False
            users.add(user.group(1))
            return True
        if any(reader(line) for reader in _TOP_LEVEL_READERS):
            return True
        if _PRINTOUT_RE.fullmatch(line.rstrip()):
            return True
        return is_an_iosxe_cli_section_line(line)

    return unread_top_level_rows(
        raw,
        taken=taken,
        command_words=_COMMAND_WORDS,
        families=_FAMILIES,
        session_words=_SESSION_WORDS,
    )
