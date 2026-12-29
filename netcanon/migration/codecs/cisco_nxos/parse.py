"""
Parse path for Cisco NX-OS (``show running-config`` form).

Public functions: :func:`parse_intent` — raw text in,
:class:`CanonicalIntent` out, for the Nexus 3000 / 5000 / 7000 / 9000
series on NX-OS 9.x / 10.x; and :func:`without_banner_bodies` — the
text with every line of each banner and each scheduler job emptied,
which every reader of the parse is given (the codec's Tier-3 rows among
them; the probe reads the text as it came).

Note: probe is in :mod:`.codec`; this module assumes input has already
been classified as Cisco NX-OS CLI.

Phase 1 surface (see ``docs/v0.2.0-planning/03-nxos-codec/``):

* ``hostname <name>`` or ``switchname <name>`` →
  :attr:`CanonicalIntent.hostname`: NX-OS takes either ("The
  switchname command performs the same function as the hostname
  command", Cisco Nexus 9000 NX-OS Fundamentals Configuration
  Guide, Basic Device Management), and the first line of the two is
  read.  Up to 0.7.7 a ``switchname`` line was a row and the tree had
  no hostname.
* ``version <N.N(N)> Bios:version`` → :attr:`CanonicalIntent.source_version`
  (echoed on same-vendor render, #297; a fresh banner otherwise).
* ``vrf context <name>`` (top-level) → :class:`CanonicalRoutingInstance`
  (name + description + ``rd`` + ``route-target import/export/both``;
  nested per-VRF ``ip route`` → :class:`CanonicalStaticRoute` with
  ``vrf=<name>``).  ``vni`` (L3VNI) is Phase 4 and parse-and-ignore here.
* ``interface <name>`` blocks → :class:`CanonicalInterface` carrying
  ``description`` / ``shutdown`` / ``mtu`` / ``ip address X/N`` (CIDR) /
  ``ipv6 address X/N`` / ``ipv6 link-local X`` / ``vrf member <name>``.
* top-level ``vlan <id-list>`` (comma + range form) and ``vlan N / name
  <text>`` → :class:`CanonicalVlan`, plus SVI synthesis.
* top-level ``ip route <dest>/<prefix> <gw> [<pref>]`` (default VRF only)
  → :class:`CanonicalStaticRoute`.

Phases 2-4 add: L2 switchport, LAGs, SNMP, local users, HSRP, VRF
RD/RT + per-VRF static routes, VXLAN-EVPN (``vlan N / vn-segment``
+ ``interface nve1`` VTEP source-interface + per-VRF L3VNI ``vrf
context X / vni N``), and IPv4 Distributed Anycast Gateway (per-SVI
``fabric forwarding mode anycast-gateway`` → ``virtual_gateway_address``
+ the chassis-wide ``fabric forwarding anycast-gateway-mac``).  Still
declared ``unsupported``: the IPv6 anycast companion plus the Tier-3
protocol / ACL / QoS blocks.  A line in column 0 that none of these
readers takes is a row of ``dropped_tier3_sections``
(:func:`_rows_for_what_no_reader_takes`): ``vdc``, ``boot``, ``line``,
``vpc domain``, ``evpn``, a second ``hostname`` or ``switchname``.  A ``feature`` line is
taken where a reader takes what it enables (an SVI, a LAG, HSRP, a
tunnel, VXLAN, the anycast gateway), and is a row where none does
(``feature bgp``, ``feature ssh``).  The renderer writes its own
``feature`` lines, derived from the tree, and its own ``vdc``, ``line``
and ``boot`` lines, which are not the source's (the matrix declares the
loss).

Where this codec diverges from ``cisco_iosxe_cli`` (see
``02-codec-architecture.md`` § 14):

* IP addresses are **CIDR only** (``ip address X/N``), never dotted mask.
* VRF stanza keyword is ``vrf context`` (not ``vrf definition``).
* Per-interface VRF bind is ``vrf member`` (not ``vrf forwarding``).
* Physical ports are uniform ``Ethernet<slot>/<port>`` — no speed prefix.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from collections.abc import Callable

from ..._tier3_detection import is_a_nxos_section_line, unread_top_level_rows
from ..._time_zones import clock_offset_zone
from ...canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalLAG,
    CanonicalLocalUser,
    CanonicalRoutingInstance,
    CanonicalSNMP,
    CanonicalSNMPTrapHost,
    CanonicalSNMPv3User,
    CanonicalStaticRoute,
    CanonicalVlan,
    CanonicalVxlan,
)
from ...limits import ticked
from .._address_words import AddressWords
from .._helpers import (
    TRAP_PORT,
    Communities,
    ModesNotHeld,
    TrunksByName,
    Uniques,
    _is_link_local_v6,
    _normalise_mac_to_colon_hex,
    _parse_vlan_list,
    a_few_named,
    a_mode_read,
    a_tag,
    address_key,
    community_access,
    held_by,
    host_line_trap_host,
    is_a_host_name,
    keyword_stanza_rows,
    next_hop_elsewhere_rows,
    server_elsewhere_rows,
    sole_vlan_id,
    spaced_port_name,
    tags_every_native_vlan,
    tags_its_native_vlan,
    untags_its_native_vlan,
    vrf_named,
    vtep_source_by_its_interface,
    with_profiles_written_out,
    without_stanzas_of_no_one_interface,
    without_unread_tags,
)
from .._hsrp import Groups, Unread, group_number
from .._input_shape import detect_input_shape
from .._ipv6_clients import Ipv6Clients
from .._scanner import (
    Body,
    ends_anywhere,
    first_flat_stanza,
    scan_stanzas,
    without_text_bodies,
)
from .._snmp_reach import agent_off, says_nothing, users_left_out
from .._unnumbered import Unnumbered
from .._vtep import Replication, Vtep
from ..base import ParseError
from . import vrrp as _vrrp

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Regex constants — module-level so they compile once per import.
# Shapes lifted from cisco_iosxe_cli/parse.py; the IP / VRF families
# diverge per NX-OS grammar (see module docstring).
# ---------------------------------------------------------------------------

#: ``hostname <name>`` or ``switchname <name>``, one setting under two
#: words (see the module docstring).  The name is on the line: a
#: ``hostname`` line with nothing after it names nothing, where
#: ``\s+`` took the first word of the next line for the name.
_HOSTNAME_RE = re.compile(
    r"^(?:hostname|switchname)[^\S\n]+(\S+)", re.IGNORECASE | re.MULTILINE,
)
#: ``role name <name>`` in column 0: a role the config defines (not
#: ``role feature-group name``, a group of features).
#: Names only: the stanza is a Tier-3 row as before, and what the
#: role grants is not read (``CanonicalIntent.roles_defined``).
_ROLE_NAME_RE = re.compile(r"^role[^\S\n]+name[^\S\n]+(\S+)", re.MULTILINE)
#: ``version 9.2(3) Bios:version`` / ``version 10.3(9)`` — first token
#: after ``version`` is the NX-OS release string.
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

# ── Management-plane globals (promotion #4) — NX-OS render-dropped these
#    until this wire-up.  Grammar attested in the codec's own real fixtures:
#    ``ip domain-name lab.karneliuk.com``, ``ntp server 10.1.1.1 use-vrf
#    default`` / ``ntp server 10.2.2.2 prefer use-vrf default``,
#    ``logging server 10.125.1.171 6 port 7008``. ──
#: ``ip domain-name <fqdn>`` — NX-OS keeps the ``ip`` prefix (unlike IOS-XR).
_DOMAIN_RE = re.compile(r"^ip[^\S\n]+domain-name[^\S\n]+(\S+)[^\S\n]*$", re.IGNORECASE | re.MULTILINE)
#: ``ip name-server [vrf <name>] <ip> [<ip> ...]`` — multiple resolvers per line.
#: The whole match is read for the VRF (:func:`_parse_globals`), so no
#: run of white space in it crosses a line's end.
_NAME_SERVER_RE = re.compile(
    r"^ip[^\S\n]+name-server[^\S\n]+(?:vrf[^\S\n]+\S+[^\S\n]+)?(\S.*)$",
    re.IGNORECASE | re.MULTILINE,
)
#: ``ntp server <ip> [prefer] [use-vrf <name>]`` — the address is the first
#: token (group 1); the rest of the line is group 2, where a ``use-vrf``
#: names the VRF the server is reached in (:func:`_parse_globals`).
_NTP_SERVER_RE = re.compile(
    r"^ntp[^\S\n]+server[^\S\n]+(\S+)([^\n]*)", re.IGNORECASE | re.MULTILINE,
)
#: The words NX-OS writes before the VRF a server is reached in
#: (``use-vrf <name>``; ``vrf <name>`` on a resolver line), and the
#: name of its global table.  ``use-vrf default`` is read; a server
#: of any other VRF is in no output (:func:`_parse_globals`).  A
#: server line with neither is read as the global table's: no Cisco
#: page establishes which VRF a bare ``logging server`` uses, and
#: reports of ``management`` on some platforms are not Cisco's.
_VRF_WORDS = frozenset({"use-vrf", "vrf"})
_DEFAULT_VRF = "default"
#: Syslog destinations — NX-OS spells them ``logging server <ip> [severity]
#: [port N] [use-vrf X]``, but ``logging`` also fronts non-destination
#: sub-commands (``logging console``, ``logging monitor``, ``logging level``).
#: Harvest the first IP-literal token per ``logging`` line and validate with
#: :mod:`ipaddress` (mirrors cisco_iosxe_cli / arista_eos ``_SYSLOG_LINE_RE``).
_SYSLOG_LINE_RE = re.compile(r"^[^\S\n]*logging[^\S\n]+(\S.*)$", re.IGNORECASE | re.MULTILINE)

#: An interface header, and the word after the first: NX-OS takes a
#: type and its number written apart (``interface ethernet 1/2``) and
#: prints them together.  A header that names no ONE interface is taken
#: out before any reader sees it (``without_stanzas_of_no_one_interface``),
#: so every header a reader meets is one word or a type and its number.
_IFACE_RE = re.compile(r"^interface\s+(\S+)(?:\s+(\S+))?", re.IGNORECASE)


def _iface_name(m: re.Match[str]) -> str:
    """The interface an :data:`_IFACE_RE` match names: one word, or a
    type and its number written apart, joined (``ethernet 1/2`` ->
    ``ethernet1/2``).  Read a word at a time, ``interface ethernet
    1/2`` was an interface called ``ethernet``, and ``interface
    port-channel 1`` and ``interface port-channel 2`` one interface."""
    return spaced_port_name(m.group(1), m.group(2))


_DESC_RE = re.compile(r"^\s+description\s+(.+)", re.IGNORECASE)
_SHUTDOWN_RE = re.compile(r"^\s+shutdown\s*$", re.IGNORECASE)
_NO_SHUTDOWN_RE = re.compile(r"^\s+no\s+shutdown\s*$", re.IGNORECASE)
_MTU_RE = re.compile(r"^\s+mtu\s+(\d+)\s*$", re.IGNORECASE)
#: The modes a ``tunnel mode`` line is read as, by the words after
#: ``mode``: GRE and IP-in-IP over IPv4, as Cisco's Nexus 9000 NX-OS
#: Interfaces Configuration Guide gives them (``tunnel mode {gre ip |
#: ipip [ip]}``), and the one-word forms read before this table.  Any
#: other words -- ``ipip decapsulate-any``, a tunnel that carries no
#: outbound traffic; ``ipv6ip``, IPv6 over IPv4, which is not
#: ``ipip`` and was read as it up to 0.8.2; or a carrier other than
#: IPv4 -- leave the tunnel with no kind, and are a row
#: (:func:`_read_tunnel_line`).  A tunnel that states no mode line is
#: GRE: the same guide says "GRE mode is the default tunnel mode."
_TUNNEL_MODES: dict[tuple[str, ...], str] = {
    ("gre", "ip"): "gre",
    ("ipip",): "ipip",
    ("ipip", "ip"): "ipip",
    ("ipsec",): "ipsec",
    ("vxlan",): "vxlan",
}
#: The ``tunnel`` statements a row names by their word: the ones the
#: Nexus 9000 guide gives.  A line of any other is counted as a line of
#: another kind, so that a row shows no word of the text and the rows
#: are as few as these.
_TUNNEL_STATEMENTS = frozenset({
    "mode", "source", "destination", "use-vrf", "path-mtu-discovery",
})
#: How many interfaces a row of tunnel lines not read names; it counts
#: them all.
_NAMED_IN_A_TUNNEL_ROW = 3
#: ``ip address 10.10.10.1/24`` — CIDR form, NEVER dotted mask.  What
#: is after it (``secondary``, ``tag <n>``) is read by its words
#: (:func:`_on_an_address_line`).
_IP_CIDR_RE = re.compile(
    r"^\s+ip\s+address\s+(\d+\.\d+\.\d+\.\d+)/(\d{1,3})(?!\d)",
    re.IGNORECASE,
)
#: ``ip address dhcp [<options>]``: the interface takes its IPv4
#: address from a DHCP server (``CanonicalInterface.dhcp_client``).
#: Options name nothing the tree holds, and are not read.  Up to
#: 0.8.2 the line was not read at all, and the interface came out with
#: no address in a job that said nothing.
_IP_DHCP_RE = re.compile(
    r"^[^\S\n]+ip[^\S\n]+address[^\S\n]+dhcp(?:[^\S\n]|$)", re.IGNORECASE,
)
#: ``ipv6 address 2001:db8::1/64`` — CIDR form.  What is after it is
#: read by its words (:func:`_on_an_address_line`): up to 0.9.0 an
#: address with ``tag <n>`` after it was not read at all.
_IPV6_CIDR_RE = re.compile(
    r"^[^\S\n]+ipv6[^\S\n]+address[^\S\n]+([^\s/]+)/(\d{1,3})(?!\S)",
    re.IGNORECASE,
)
#: ``ipv6 link-local fe80::1``: the link-local address of an interface,
#: which NX-OS states in a line of its own and with no prefix length
#: (Cisco's "I Commands", 10.1(x)).  ``ipv6 link-local use-bia`` holds
#: no address.  Up to 0.8.2 the line was not read.
_IPV6_LINK_LOCAL_RE = re.compile(
    r"^[^\S\n]+ipv6[^\S\n]+link-local[^\S\n]+"
    r"([0-9A-Fa-f]+:[0-9A-Fa-f:.]*)(?:/\d{1,3})?[^\S\n]*$",
    re.IGNORECASE,
)
#: ``vrf member <name>`` inside an interface stanza (NX-OS form of
#: IOS-XE's ``vrf forwarding``).
_VRF_MEMBER_RE = re.compile(r"^\s+vrf\s+member\s+(\S+)\s*$", re.IGNORECASE)

# ── L2 switchport grammar (Phase 2) ──
# NX-OS Ethernet / port-channel ports default to L2 switchport; a routed
# port requires an explicit ``no switchport``.  Mirrors arista_eos's
# render-decides model: set ``switchport_mode`` only on explicit
# mode/access/trunk lines, leave it ``None`` otherwise, and let render
# emit ``no switchport`` for a physical/LAG port that carries an IP.
# ``no switchport`` itself is noted on the port's record
# (``TrunksByName.layer_line``): on a port with no address nothing
# else says that it is in no VLAN.
#: GAP 7: routed sub-interface 802.1Q tag — NX-OS writes lowercase
#: ``encapsulation dot1q <vlan>`` (e.g. under ``interface Ethernet1/1.100``),
#: once :func:`_tag_read` has read the statement whole.
_ENCAP_DOT1Q_RE = re.compile(
    r"^\s+encapsulation\s+dot1q\s+(\d+)\b", re.IGNORECASE,
)
_SWITCHPORT_MODE_RE = re.compile(
    r"^\s+switchport\s+mode\s+(\S+)", re.IGNORECASE,
)
_SWITCHPORT_ACCESS_RE = re.compile(
    r"^\s+switchport\s+access\s+vlan\s+(\d+)", re.IGNORECASE,
)
_SWITCHPORT_TRUNK_ALLOWED_RE = re.compile(
    r"^\s+switchport\s+trunk\s+allowed\s+vlan\s+(.+)", re.IGNORECASE,
)
_SWITCHPORT_TRUNK_NATIVE_RE = re.compile(
    r"^\s+switchport\s+trunk\s+native\s+vlan\s+(\d+)", re.IGNORECASE,
)
# ``channel-group N [force] [mode active|passive|on]`` declares the port
# a member of ``port-channelN``.  NX-OS mode vocab → canonical LAG modes
# (``on`` is static aggregation).  The mode is optional and ``on`` by
# default (Cisco's Nexus 9000 interfaces guide, "Configuring Port
# Channels", whose own Layer 3 example is ``channel-group 6`` alone):
# a member line with no mode, or with ``force``, was read as nothing,
# and the port left its port-channel in a job that said ``completed``.
_CHANNEL_GROUP_RE = re.compile(
    r"^\s+channel-group\s+(\d+)(?:\s+force)?(?:\s+mode\s+(\S+))?[^\S\n]*$",
    re.IGNORECASE,
)
_NXOS_LAG_MODE_MAP = {"active": "active", "passive": "passive", "on": "static"}

# ── HSRP (Phase 2c) ──
# NX-OS HSRP is a nested block under an L3 interface:
#   interface Vlan10
#     hsrp version 2          (interface-level; kept where a group needs it)
#     hsrp 10                 (2-indent — opens a group)
#       ip 10.10.10.254       (4-indent — group sub-commands)
#       priority 110
#       preempt
# Maps to CanonicalVRRPGroup(mode="hsrp").  What the words of a group
# mean, which of them the tree holds and what a group is when it states
# nothing (preemption disabled, unlike VRRP) is ``.._hsrp``'s, shared
# with the IOS-XE ``standby`` lines; see :func:`_hsrp_line`.

#: The block of an ``hsrp`` line whose group is not read: its lines are
#: the group's, and are said with it.
_UNREAD_GROUP = "unread"

# ── SNMP + local users (Phase 2b) ──
# ``snmp-server community <name> [group <group> | ro | rw]``, or a line
# of its ACLs (``use-ipv4acl <acl> [use-ipv6acl <acl>]``): the string and
# the rest of its line.
_SNMP_COMMUNITY_RE = re.compile(
    r"^snmp-server[^\S\n]+community[^\S\n]+(\S+)([^\n]*)",
    re.IGNORECASE | re.MULTILINE,
)
#: The words of a community line that say its access and nothing else.
#: ``ro`` is the role ``network-operator`` and ``rw`` ``network-admin``,
#: which is how the switch prints them; read-only where none is given
#: (Cisco, ``snmp-server community``).  Another group is a role whose
#: access is not known here, and such a community is not read.
_COMMUNITY_RO = frozenset({"ro", "group network-operator"})
_COMMUNITY_RW = frozenset({"rw", "group network-admin"})
_SNMP_LOCATION_RE = re.compile(
    r"^snmp-server[^\S\n]+location[^\S\n]+(.+)$", re.IGNORECASE | re.MULTILINE,
)
_SNMP_CONTACT_RE = re.compile(
    r"^snmp-server[^\S\n]+contact[^\S\n]+(.+)$", re.IGNORECASE | re.MULTILINE,
)
# A host the tree's trap hosts hold: one sent v1 or v2c notifications,
# with a community, or SNMPv3 ones as the user its line names where
# the community goes (`... version 3 {noauth|auth|priv} <user>`).  A
# `version 3` line that states no level and user is not read: read as
# a v2c host, as it once was, it was sent the tree's first community.
# It is a row (`host_line_trap_host`, `_snmp_host_of`).  So is a
# line that names a UDP port other than 162 (`udp-port <n>`) or a
# VRF other than `default`: the tree holds neither, and such a
# host was written in the target's global table to port 162.
# And NX-OS prints a host's VRF and source interface on lines of
# their own (`snmp-server host <ip> use-vrf <vrf>`, `... source-interface
# <if>`, beside its `traps` line): such a line is no second host -- nor
# a first, for a v3 host -- and what it states is not translated, so
# it is a row.  Where it sends the host in a VRF other than `default`,
# or filters it by one, the host's other lines are rows too
# (`_hosts_sent_elsewhere`).
_SNMP_HOST_RE = re.compile(
    r"^snmp-server[^\S\n]+host[^\S\n]+(\d+\.\d+\.\d+\.\d+)(?![\d.])"
    r"(?![^\S\n]+(?:use-vrf|filter-vrf|source-interface)\b)"
    r"([^\n]*)",
    re.IGNORECASE | re.MULTILINE,
)


def _snmp_host_of(line: str) -> CanonicalSNMPTrapHost | None:
    """The trap host an ``snmp-server host`` *line* states, or ``None``
    where it is not read (:func:`host_line_trap_host`): a ``version 3``
    line that names no level and user, and a line that names another
    VRF or UDP port, is a row.  So is a line of a host that a line of
    its own sends in another VRF (:func:`_hosts_sent_elsewhere`), which
    the parse leaves out and the rows ask after."""
    m = _SNMP_HOST_RE.match(line)
    return host_line_trap_host(
        m.group(1), m.group(2), default_vrf=_DEFAULT_VRF,
    ) if m else None


# The line NX-OS prints for a host's VRF, beside the line that states
# what the host is sent: `snmp-server host <ip> use-vrf <vrf>` (the VRF
# its notifications are sent in) or `... filter-vrf <vrf>` (only those
# that occur in it are sent), each with the port of the host it is for
# (`udp-port <n>`; 162 where it names none).
_SNMP_HOST_VRF_RE = re.compile(
    r"^snmp-server[^\S\n]+host[^\S\n]+(\d+\.\d+\.\d+\.\d+)(?![\d.])"
    r"[^\S\n]+(use-vrf|filter-vrf)\b([^\n]*)",
    re.IGNORECASE | re.MULTILINE,
)


def _hosts_sent_elsewhere(raw: str) -> frozenset[str]:
    """The addresses whose host on port 162 a line of its own sends in a
    VRF other than ``default``, or filters by one.

    The tree holds no host's VRF, and every renderer writes a host in
    the target's global table: read from its other line, such a host
    was written where its traps reach nothing.  Its lines are not read
    (rows, :func:`_rows_for_what_no_reader_takes`), whichever order they
    come in.  A ``use-vrf`` line for the host on another port leaves the
    host on 162 where it is: the line of that other host names its port,
    and is a row of its own (:func:`host_line_trap_host`).

    Args:
        raw: The config text.

    Returns:
        The hosts' addresses, as their lines write them.
    """
    moved: set[str] = set()
    for m in ticked(_SNMP_HOST_VRF_RE.finditer(raw)):
        words = m.group(3).lower().split()
        port = words[words.index("udp-port") + 1:][:1] if "udp-port" in words else []
        if port not in ([], [TRAP_PORT]):
            continue
        if m.group(2).lower() == "filter-vrf" or words[:1] != [_DEFAULT_VRF]:
            moved.add(m.group(1))
    return frozenset(moved)


# NX-OS SNMPv3 USM user:
#   snmp-server user <name> [<group>] auth <proto> <key>
#       [priv [<cipher>] <key>] [localized[V2]key] [engineID <id>]
# Keys are 0x-prefixed localized digests on the wire — preserved
# verbatim.  ``priv`` is optional (auth-no-priv users); the privacy
# CIPHER inside ``priv`` is ALSO optional — NX-OS emits ``priv <cipher>
# <key>`` (e.g. ``priv aes-128 0x…``) when a cipher is configured but the
# bare ``priv <key>`` form (no explicit cipher) just as often.  Which
# cipher a bare ``priv`` is, the text does not say: the default moved
# from DES to AES-128 ("New users (Release 10.1(1) and later) are default
# configured with AES-128 protocol", Cisco, Nexus 9000 System Management
# Configuration Guide; the Nexus 7000 8.x guide names no release for the
# same change), so the user is read with no privacy protocol beside its
# key, and every other platform's renderer says it in place of the user
# (``_usm_keys.unstated_cipher``).  The cipher must therefore match an
# enumerated token set
# (``aes-128``/``aes-192``/``aes-256``/``des``/``3des``); a greedy
# ``(\S+)\s+(\S+)`` instead swallowed the priv KEY as the "cipher" and
# the trailing ``localizedkey`` keyword as the "key", landing the real
# priv key in the un-sanitized ``priv_protocol`` field — an SNMPv3
# priv-key disclosure through the sanitizer (dogfood mesh, napalm NX-OS
# captures).  ``localizedV2key`` (NX-OS 10.x digest) is detected but not
# modelled — render always emits the older ``localizedkey`` form (lossy).
# NX-OS writes SHA-2 with a hyphen (``auth sha-256``), which this pattern
# once had no place for: such a line matched nothing and its user was lost
# with nothing said.  The one-token forms are still read, since releases up
# to 0.8.2 wrote them; so are ``aes-192`` and ``3des``, which NX-OS does
# not take and those releases wrote.
#: What an SNMPv3 user's group grants it, where the group is one of the
#: roles NX-OS has built in (``group_access``).  The group of an
#: ``snmp-server user`` line is a role (Cisco, NX-OS System Management
#: Command Reference: "defined by the role name command"), and SNMP
#: applies the role's policy to the user (Nexus 5000 System Management
#: Configuration Guide).  ``network-admin`` has "Complete read-and-write
#: access to the entire Cisco NX-OS device", ``network-operator``
#: complete read access (Nexus 9000 Security Configuration Guide).  Any
#: other role is one the config defines, or one limited to a VDC, which
#: the tree does not hold: nothing is given.
_V3_ROLE_ACCESS = {"network-admin": "read-write", "network-operator": "read"}

_SNMP_V3_USER_RE = re.compile(
    r"^snmp-server[^\S\n]+user[^\S\n]+(\S+)(?:[^\S\n]+(\S+))?"
    r"[^\S\n]+auth[^\S\n]+"
    r"(md5|sha-?224|sha-?256|sha-?384|sha-?512|sha)[^\S\n]+(\S+)"
    r"(?:[^\S\n]+priv[^\S\n]+(?:(aes-128|aes-192|aes-256|3des|des)[^\S\n]+)?(\S+))?"
    r"(?:[^\S\n]+(localized(?:V2)?key))?"
    r"(?:[^\S\n]+engineID[^\S\n]+(\S+))?[^\S\n]*$",
    re.IGNORECASE | re.MULTILINE,
)
# ``username <name> password <type> <hash> role <role>``.  NX-OS uses a
# named ``role`` (network-admin / network-operator / custom) rather than
# a numeric privilege level.
_USERNAME_RE = re.compile(
    r"^username\s+(\S+)\s+password\s+(\d+)\s+(\S+)\s+role\s+(\S+)",
    re.IGNORECASE,
)
#: NX-OS roles that map to the cross-vendor admin privilege (15).
_NXOS_ADMIN_ROLES = {"network-admin", "vdc-admin"}


def _normalise_priv_proto(proto: str | None) -> str:
    """NX-OS privacy-cipher token -> canonical short form.

    ``aes-128`` -> ``aes128`` (strip the hyphen); ``des`` / ``3des``
    pass through lower-cased.  Empty for auth-no-priv users.
    """
    if not proto:
        return ""
    return proto.lower().replace("-", "")


# ── Distributed Anycast Gateway (T2) ──
#: ``fabric forwarding anycast-gateway-mac <mac>`` (top-level) — the
#: chassis-wide anycast MAC every DAG SVI shares as its virtual L2
#: next-hop.  NX-OS emits dotted-triplet (``0001.c73a.0000``).
_FABRIC_AG_MAC_RE = re.compile(
    r"^fabric[^\S\n]+forwarding[^\S\n]+anycast-gateway-mac[^\S\n]+(?P<mac>\S+)[^\S\n]*$",
    re.IGNORECASE | re.MULTILINE,
)
#: ``fabric forwarding mode anycast-gateway`` inside an ``interface
#: Vlan<N>`` SVI marks the primary IP as the distributed anycast gateway.
_FABRIC_AG_MODE_RE = re.compile(
    r"^\s+fabric\s+forwarding\s+mode\s+anycast-gateway\s*$", re.IGNORECASE,
)


#: ``vrf context <name>`` opens a top-level VRF stanza.
_VRF_CONTEXT_RE = re.compile(r"^vrf\s+context\s+(\S+)\s*$", re.IGNORECASE)
# ``(\S.*)`` (not ``(.+)``) so the ``\s+`` separator and the value can't both
# match the same spaces -- the polynomial-ReDoS overlap CodeQL flagged
# (py/polynomial-redos #126).  The consumer ``.strip()``s the group, so a
# non-space first char is behaviour-identical for any real description.
_VRF_DESCRIPTION_RE = re.compile(r"^\s+description\s+(\S.*)$", re.IGNORECASE)
# ── VRF RD / route-target + per-VRF static route (Phase 3) ──
#: ``rd <asn>:<nn>`` / ``rd <ip>:<nn>`` / ``rd auto`` inside a ``vrf
#: context`` block.  ``auto`` is preserved verbatim as a sentinel —
#: declared lossy.  An IP-VRF ``auto`` RD derives as
#: ``<BGP router-id>:<internal VRF ID>`` (Nexus 9000 VXLAN guide); the
#: MAC-VRF form is ``<router-id>:<VLAN ID + 32767>``.  Neither is
#: resolvable from config text — the numbering field is a runtime
#: allocation index.  (Previously documented here as "BGP ASN + VRF
#: VNI", which is the ROUTE-TARGET formula.)
_VRF_RD_RE = re.compile(r"^\s+rd\s+(\S+)\s*$", re.IGNORECASE)
#: ``route-target import|export|both <rt> [evpn]`` (nested under an
#: ``address-family ... unicast`` sub-block).  ``both`` expands to
#: import + export; the trailing ``evpn`` address-family discriminator
#: is consumed but not modelled (declared lossy — the RT is preserved
#: but the L2VPN-EVPN scope reverts to IPv4 unicast cross-vendor).
_VRF_RT_RE = re.compile(
    r"^\s+route-target\s+(import|export|both)\s+(\S+)(?:\s+evpn)?\s*$",
    re.IGNORECASE,
)
#: ``address-family ipv4|ipv6 unicast`` framing inside ``vrf context`` —
#: gates the nested route-target lines on the wire but carries no
#: canonical state of its own (consumed / ignored, like IOS-XE's
#: ``address-family`` / ``exit-address-family`` markers).
_VRF_AF_RE = re.compile(r"^\s+address-family\s+\S+", re.IGNORECASE)
#: Per-VRF static route nested inside ``vrf context X`` (indented).
#: NX-OS form: ``  ip route <dest>/<prefix> <gw> [<pref>]``.  Harvested
#: onto :attr:`CanonicalStaticRoute.vrf` — the instance already exists
#: (the ``vrf context`` header created it), so the harvest can never
#: conjure a phantom routing-instance (see the per-VRF harvest memory).
_VRF_IP_ROUTE_RE = re.compile(
    # Optional group 4 = two-token gateway (``ip route <dest> <iface> <gw>``);
    # group 5 = admin distance.  ``(?=\s|$)`` boundary keeps the distance group
    # from biting a partial digit run (HEAD-review L1-9).
    r"^\s+ip\s+route\s+(\d+\.\d+\.\d+\.\d+)/(\d+)\s+(\S+)"
    r"(?:\s+(\d+\.\d+\.\d+\.\d+))?(?:\s+(\d+))?(?=\s|$)",
    re.IGNORECASE,
)
#: ``  ipv6 route <prefix>/<len> <nh> [<pref>]`` nested in a ``vrf context``
#: block (does not overlap the v4 form; ``ipv6`` != ``ip``).
_VRF_IPV6_ROUTE_RE = re.compile(
    # Optional group 3 = two-token IPv6 gateway (must contain a colon so a
    # bare distance integer in group 4 is not mistaken for it).
    r"^\s+ipv6\s+route\s+([0-9A-Fa-f:]+/\d+)\s+(\S+)"
    r"(?:\s+([0-9A-Fa-f]*:[0-9A-Fa-f:]*))?(?:\s+(\d+))?(?=\s|$)",
    re.IGNORECASE,
)
# ── VXLAN-EVPN (Phase 4) ──
#: ``vni <N>`` inside a ``vrf context`` block → the VRF's L3VNI (symmetric
#: IRB).  Authoritative VRF↔L3VNI binding; the matching ``interface nve1 /
#: member vni N associate-vrf`` line is parse-discard.
_VRF_VNI_RE = re.compile(r"^\s+vni\s+(\d+)\s*$", re.IGNORECASE)
#: ``vn-segment <vni>`` inside a ``vlan <N>`` stanza → the L2 VLAN↔VNI
#: binding.  Joined with the VLAN id to build a :class:`CanonicalVxlan`.
_VN_SEGMENT_RE = re.compile(r"^\s+vn-segment\s+(\d+)\s*$", re.IGNORECASE)
#: ``source-interface <name>`` inside ``interface nve1`` → the switch-level
#: VTEP source, broadcast onto every CanonicalVxlan record.
_NVE_SOURCE_IF_RE = re.compile(
    r"^\s+source-interface\s+(\S+)\s*$", re.IGNORECASE,
)
#: ``member vni <vni>[-<vni>] ...`` inside ``interface nve1``: the first
#: and the last VNI of the line (Cisco: "5000 or 5001-5008") and what
#: follows.  Two real forms give a group: on this line, or on a line of
#: its own below it (:data:`_NVE_MCAST_RE`).
_NVE_MEMBER_VNI_RE = re.compile(
    r"^\s+member\s+vni\s+([0-9]{1,8})(?:-([0-9]{1,8}))?(?:\s+(\S.*))?$",
    re.IGNORECASE,
)
#: What may follow on the line and is read: a group.  A second address
#: after it is a form whose meaning no Cisco page found says.
_NVE_INLINE_MCAST_RE = re.compile(
    r"mcast-group\s+(\d+\.\d+\.\d+\.\d+)\s*$", re.IGNORECASE,
)
#: ... or the L3 VNI of a VRF, harvested from ``vrf context X / vni N``.
_NVE_ASSOCIATE_VRF_RE = re.compile(r"\bassociate-vrf\b", re.IGNORECASE)
#: ``mcast-group <ip>`` on its own indented line, following a ``member vni``
#: line (the own-sub-line form) → attaches to that line's VNIs.
_NVE_MCAST_RE = re.compile(r"^\s+mcast-group\s", re.IGNORECASE)
#: ``global mcast-group <ip> L2`` inside ``interface nve1`` → the group of
#: every L2 member VNI that states no way to replicate of its own (Cisco: a
#: VNI's ``mcast-group`` "overrides the global set configuration", and so
#: does its ``ingress-replication``).  The ``L3`` form is a tenant's routed
#: multicast, which the tree does not hold.
_NVE_GLOBAL_MCAST_RE = re.compile(
    r"^\s+global\s+mcast-group\s+(\d+\.\d+\.\d+\.\d+)\s+L2\s*$", re.IGNORECASE,
)
#: ``ingress-replication protocol bgp|static`` under a ``member vni`` line.
_NVE_INGRESS_RE = re.compile(r"^\s+ingress-replication\s", re.IGNORECASE)
#: ``global ingress-replication protocol bgp`` → BGP replication for every
#: L2 member VNI that states no way of its own.
_NVE_GLOBAL_INGRESS_RE = re.compile(
    r"^\s+global\s+ingress-replication\s", re.IGNORECASE,
)
#: Any other ``member vni`` line: a list with commas, say.
_NVE_ANY_MEMBER_RE = re.compile(r"^\s+member\s+vni\s", re.IGNORECASE)
#: ``peer-ip <ip>`` inside a ``member vni N / ingress-replication protocol
#: static`` sub-block → a static head-end-replication flood-list entry for
#: the current member VNI (the alternative to multicast flood-and-learn).
#: The ``ingress-replication protocol static`` marker line itself carries no
#: data and falls through; the peer-ip lines below it are the flood-list.
_NVE_PEER_IP_RE = re.compile(
    r"^\s+peer-ip\s+(\d+\.\d+\.\d+\.\d+)\s*$", re.IGNORECASE,
)
#: ``vlan 1,10,2000`` / ``vlan 10-20`` — comma + range list (unique to
#: NX-OS / Arista in this codebase).
_VLAN_TOP_RE = re.compile(r"^vlan\s+([\d,\-]+)\s*$", re.IGNORECASE)
_VLAN_NAME_RE = re.compile(r"^\s+name\s+(.+)", re.IGNORECASE)
#: ``ip route 0.0.0.0/0 10.0.0.2 [<pref>]`` — top-level (default VRF)
#: static route.  Per-VRF routes (indented inside ``vrf context``) do
#: NOT match this top-level anchor and are deferred to Phase 3.
_STATIC_ROUTE_RE = re.compile(
    # Optional group 4 = two-token gateway (``ip route <dest> <iface> <gw>``);
    # group 5 = admin distance.  ``(?=\s|$)`` boundary as in the per-VRF form.
    r"^ip\s+route\s+(\d+\.\d+\.\d+\.\d+)/(\d+)\s+(\S+)"
    r"(?:\s+(\d+\.\d+\.\d+\.\d+))?(?:\s+(\d+))?(?=\s|$)",
    re.IGNORECASE,
)
#: ``ipv6 route <prefix>/<len> <nh> [<pref>]`` — top-level (default VRF)
#: IPv6 static route (does not overlap the v4 anchor above).
_STATIC_ROUTE_V6_RE = re.compile(
    r"^ipv6\s+route\s+([0-9A-Fa-f:]+/\d+)\s+(\S+)"
    r"(?:\s+([0-9A-Fa-f]*:[0-9A-Fa-f:]*))?(?:\s+(\d+))?(?=\s|$)",
    re.IGNORECASE,
)
_SVI_NAME_RE = re.compile(r"^Vlan(\d+)$", re.IGNORECASE)

#: Interface-name prefix → IANA ifType hint.  NX-OS uses a single
#: ``Ethernet`` prefix for every speed.
_TYPE_HINTS: tuple[tuple[str, str], ...] = (
    ("ethernet", "ianaift:ethernetCsmacd"),
    ("loopback", "ianaift:softwareLoopback"),
    ("vlan", "ianaift:l3ipvlan"),
    ("port-channel", "ianaift:ieee8023adLag"),
    ("nve", "ianaift:tunnel"),
    ("tunnel", "ianaift:tunnel"),   # ``interface Tunnel<N>`` (GRE / IP-in-IP)
    ("mgmt", "ianaift:ethernetCsmacd"),
)

#: A VRF whose name matches this heuristic is the device's management
#: (OOBM) VRF.  NX-OS convention is the literal ``management`` VRF;
#: ``mgmt`` / ``management`` are accepted case-insensitively.
_MGMT_VRF_RE = re.compile(r"^(?:management|mgmt)$", re.IGNORECASE)


#: The name of an NX-OS tunnel interface: ``Tunnel`` and its number.
#: A tunnel that states no mode line is GRE only under such a name: a
#: name that only begins with the letters (``tunnel-te1``) is no tunnel
#: NX-OS has, and is given no kind.
_NUMBERED_TUNNEL_RE = re.compile(r"tunnel\d+", re.IGNORECASE)


def _infer_type(iface_name: str) -> str:
    """Best-effort IANA ifType from the NX-OS interface-name prefix."""
    lower = iface_name.lower()
    for prefix, iftype in _TYPE_HINTS:
        if lower.startswith(prefix):
            return iftype
    return "ianaift:other"


def _is_mgmt_vrf(vrf_name: str) -> bool:
    """Return True when *vrf_name* is the NX-OS management VRF."""
    return bool(_MGMT_VRF_RE.match(vrf_name or ""))


# ---------------------------------------------------------------------------
# Text that is no line of the config
# ---------------------------------------------------------------------------

#: ``banner motd`` / ``banner exec`` in column 0 and a delimiter (Cisco:
#: "Very first char is delimiter char"; printed with one space before
#: it, and Batfish passes over any white space, so the first character
#: that is not white space).  NX-OS prints the delimiter as it was
#: typed, and a config carried over an upgrade keeps one that 10.1(x)
#: no longer takes for a new banner, so any character is one.  The
#: match ends where the delimiter begins.  ``banner motd`` with nothing
#: after it opens nothing, nor does ``no banner ...``.
_OPENS_A_BANNER_RE = re.compile(r"^banner[ \t]+(?:motd|exec)[ \t]+(?=[^ \t])", re.IGNORECASE)
#: ``scheduler job name <name>`` in column 0 opens a job, whose commands
#: are printed as they were entered -- in column 0 on 9.2(2) -- up to a
#: line that is ``end-job``, in column 0.  They run when the job runs;
#: they are not configuration in force.  (The end line is printed so in
#: published ``show running-config`` files; no Cisco page prints a job.)
_OPENS_A_JOB_RE = re.compile(r"^scheduler[ \t]+job[ \t]+name[ \t]+[^ \t]", re.IGNORECASE)

#: Said of a body that is still open at the end of the text.  It quotes
#: nothing of the text, and names no delimiter: the delimiter is the
#: operator's.
UNENDED_BODY_MESSAGE = (
    "cisco_nxos: line {line} opens a block of text -- a banner, or the "
    "commands of a scheduler job -- that runs to the end of this text: "
    "a banner ends at the next occurrence of the delimiter written "
    "after `banner motd` or `banner exec`, a job at a line that is "
    "`end-job`, and the last one opened has none.  Read as it stands, "
    "every line after line {line} is text, and no line of it is "
    "configuration.  Paste the output of `show running-config` whole."
)

#: Said of a text with no indentation whose stanzas have their bodies
#: at the left margin (:func:`_refuse_a_flat_text`).  It quotes
#: nothing of the text, and gives this parser's reason, not the
#: switch's: what the switch makes of such a text is not established
#: here.
FLAT_TEXT_MESSAGE = (
    "cisco_nxos: this text has no indentation.  No line but a comment "
    "begins with white space.  `show running-config` prints the lines of a "
    "stanza indented under it, and this parser tells which lines "
    "belong to a stanza by their indentation, so it cannot tell where "
    "a stanza of this text ends: line {line} opens one, and the line "
    "after it is at the left margin.  "
    "Paste the output of `show running-config` as the switch prints "
    "it, with its indentation."
)

#: The headers of the stanzas this parser reads by their indentation
#: (``interface``, ``vlan``, ``vrf context``).
#: In a text with no indentation, one of them followed by a line that
#: is none of them, no ``!``, no comment, no ``exit`` and no ``end``
#: has its body at the left margin
#: (:func:`.._scanner.first_flat_stanza`).
_STANZA_HEADERS = (_IFACE_RE, _VLAN_TOP_RE, _VRF_CONTEXT_RE)


def _is_the_jobs_end(text: str, number: int) -> bool:
    """Whether *text* is ``end-job`` in column 0, white space after it
    allowed."""
    return text.rstrip() == "end-job"


def _opens_a_body(text: str, number: int) -> Body | None:
    """The body of text *text* opens, or ``None``
    (:func:`without_banner_bodies`)."""
    match = _OPENS_A_BANNER_RE.match(text)
    if match is not None:
        rest = text[match.end():]
        delimiter = rest[0]
        # Anywhere on a later line, or on this one (``banner motd
        # #Welcome#``); what follows it on its line is discarded.
        return Body(ends_anywhere(delimiter), ended=delimiter in rest[1:])
    if _OPENS_A_JOB_RE.match(text):
        return Body(_is_the_jobs_end)
    return None


def without_banner_bodies(raw: str) -> str:
    """*raw* with every line of each banner and scheduler job made
    empty, keeping its number (:func:`.._scanner.without_text_bodies`).

    A banner (:data:`_OPENS_A_BANNER_RE`) ends at the first occurrence
    of its delimiter after the one that opens it, anywhere
    (:func:`.._scanner.ends_anywhere`): on the line that opens it, in
    the middle of a later line, or at its start.  The delimiter is
    compared by case.  What follows it on its line is discarded (Cisco's
    NX-API page pairs the line ``banner exec 123:12`` with the message
    ``23:``), so the whole line is the banner's.  A scheduler job
    (:data:`_OPENS_A_JOB_RE`) ends at a line that is ``end-job``.  NX-OS
    prints the delimiter as it was typed, and a typed text ends at the
    delimiter's first occurrence, so no stored text holds its own end.

    Raises:
        ParseError: A body has no end before the end of the text, or a
            line of one ends in another character than a line feed.
            Each message names the line and quotes nothing of the text.
    """
    return without_text_bodies(raw, _opens_a_body, UNENDED_BODY_MESSAGE, codec="cisco_nxos")


def _refuse_a_flat_text(raw: str) -> None:
    """Raise :class:`ParseError` for a text with no indentation whose
    stanzas have their bodies at the left margin.

    This parser reads a stanza's lines by their indentation.  Without it, it
    read a body line as a line of the top level: every interface address,
    description and VLAN membership was lost, and the VLAN names and VNIs,
    and no job said a line was not read.  Reading such a text by the mode
    each command leaves open, as the CLI is typed into, would need every
    mode's words, which no vendor page lists; what the device itself makes
    of such a text is not established here.  So it is refused, in this
    parser's words.  The shape is :func:`.._scanner.first_flat_stanza`'s,
    with this parser's headers (:data:`_STANZA_HEADERS`): a text with SOME
    lines dedented is read by its indentation.  Any white space in front of
    a line is indentation, a no-break space among them: the readers ask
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


def _is_tag_statement(statement: str) -> bool:
    """Whether *statement* is a sub-interface's tag statement,
    ``encapsulation dot1q ...`` (in any letter case)."""
    words = statement.split(None, 2)
    return (
        len(words) >= 2
        and words[0].lower() == "encapsulation"
        and words[1].lower() == "dot1q"
    )


def _tag_read(statement: str) -> tuple[int, None] | None:
    """The tag of ``encapsulation dot1q <vlan>``, read whole: one
    VLAN id and nothing after it, else ``None``.

    "encapsulation dot1q vlan-id: Configures IEEE 802.1Q VLAN
    encapsulation on the subinterface" (Cisco Nexus 9000 Series NX-OS
    Interfaces Configuration Guide, "Configuring a Subinterface"):
    one id.  Anything else -- 0, a number above 4094, a range, a
    second tag -- is not one the tree holds.
    """
    words = statement.split()
    if len(words) != 3:
        return None
    vid = a_tag(words[2])
    return None if vid is None else (vid, None)


# ---------------------------------------------------------------------------
# Lines in column 0 that nothing translates
# ---------------------------------------------------------------------------


def _addresses_in(text: str) -> list[str]:
    """The words of *text* that are IP addresses, in the order they
    come."""
    found: list[str] = []
    for token in text.split():
        try:
            ipaddress.ip_address(token)
        except ValueError:
            continue
        found.append(token)
    return found


def _name_servers_of(line: str) -> list[str]:
    """The DNS servers an ``ip name-server`` *line* names: none where it
    names no address, which nothing reads."""
    m = _NAME_SERVER_RE.match(line)
    return _addresses_in(m.group(1)) if m else []


def _syslog_server_of(line: str) -> str:
    """The syslog server of a ``logging`` *line*, its first address; or
    ``""`` where it names none (``logging level aaa 5``, ``logging
    server <a host name>``), which nothing reads."""
    m = _SYSLOG_LINE_RE.match(line)
    found = _addresses_in(m.group(1)) if m else []
    return found[0] if found else ""


def _anycast_mac_read(raw: str) -> re.Match[str] | None:
    """The ``fabric forwarding anycast-gateway-mac`` line the parse
    reads, or ``None``: the first such line, where what it holds is a
    MAC (``_helpers._normalise_mac_to_colon_hex``)."""
    m = _FABRIC_AG_MAC_RE.search(raw)
    if m is None or not _normalise_mac_to_colon_hex(m.group("mac")):
        return None
    return m


#: The features whose configuration a reader of this module takes: an
#: SVI (``interface-vlan``), a LAG (``lacp``), an HSRP group, a VRRP
#: group of version 2 (``vrrp``; not ``vrrpv3``), a tunnel,
#: VXLAN (``nv overlay``, ``vn-segment-vlan-based``) and the anycast
#: gateway (``fabric forwarding``).  A ``feature`` line enables what
#: other lines configure, and goes where they go: no other platform
#: has such a line, and the NX-OS renderer derives its own from what
#: the tree holds -- none for the anycast gateway, which Cisco's VXLAN
#: BGP EVPN design guide configures with no ``feature fabric
#: forwarding`` line.  Any other ``feature`` line is a row (``feature
#: bgp``, ``feature ssh``): what it enables is not translated, or is a
#: service of the switch the target has to be given by hand.
_FEATURES_READ = frozenset({
    "fabric forwarding", "hsrp", "interface-vlan", "lacp", "nv overlay",
    "tunnel", "vn-segment-vlan-based", "vrrp",
})


def _a_feature_read(line: str) -> bool:
    """Whether *line* is ``feature <name>`` for a feature of
    :data:`_FEATURES_READ`."""
    words = line.lower().split()
    return words[:1] == ["feature"] and " ".join(words[1:]) in _FEATURES_READ


def _port_profile_opened(line: str) -> str | None:
    """The name of the port profile a line in column 0 opens
    (``port-profile [type <type>] <name>``), or ``None``."""
    words = line.split()
    if line[:1].isspace() or not words or words[0].lower() != "port-profile":
        return None
    if len(words) == 2:
        return words[1]
    if len(words) == 4 and words[1].lower() == "type":
        return words[3]
    return None


def _port_profile_inherited(line: str) -> str | None:
    """The name of the port profile an indented ``inherit port-profile
    <name>`` line takes, or ``None``."""
    words = line.split()
    if not line[:1].isspace() or len(words) != 3:
        return None
    if [word.lower() for word in words[:2]] != ["inherit", "port-profile"]:
        return None
    return words[2]


def _port_profile_in_force(body: list[str]) -> bool:
    """Whether a port profile's lines say ``state enabled``: NX-OS
    applies a profile to the interfaces that inherit it only then."""
    return any([word.lower() for word in line.split()] == ["state", "enabled"] for line in body)


def _port_profile_own_line(line: str) -> bool:
    """Whether a line of a port profile is the profile's own
    (``state enabled``), not a line it gives an interface."""
    return line.split()[:1] == ["state"]


#: The lines in column 0 a reader of this module takes, every one of
#: them, by what each reader asks of a line: a pattern's ``match``, or
#: a function that gives what the line holds and nothing where it is
#: not read.  An ``interface`` header is a record, the VXLAN container
#: (``interface nve1``) or a row of its own (one that names no one
#: interface, or whose tag statement is not read); an ``ip route`` line
#: is a route, or counted in the row for routes whose next hop is in
#: another VRF; a ``port-profile`` header opens a profile, written out
#: into the interfaces that inherit it or a row
#: (``with_profiles_written_out``).  The readers that read one line of a kind are
#: :data:`_READ_ONCE`, and the local users are read one line a name
#: (:func:`_rows_for_what_no_reader_takes`).  A reader that is added to
#: the parse is added to one of them, and the other way round.
_TOP_LEVEL_READERS: tuple[Callable[[str], object], ...] = (
    _IFACE_RE.match,
    _CLOCK_TIMEZONE_RE.match,
    _VRF_CONTEXT_RE.match,
    _VLAN_TOP_RE.match,
    tags_every_native_vlan,
    _name_servers_of,
    _NTP_SERVER_RE.match,
    _syslog_server_of,
    _STATIC_ROUTE_RE.match,
    _STATIC_ROUTE_V6_RE.match,
    _SNMP_COMMUNITY_RE.match,
    _snmp_host_of,
    _SNMP_V3_USER_RE.match,
    _a_feature_read,
    _port_profile_opened,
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
    _DOMAIN_RE.search,
    _SNMP_LOCATION_RE.search,
    _SNMP_CONTACT_RE.search,
    _anycast_mac_read,
)

#: Words of a session, not of the configuration: a pasted ``configure
#: terminal``, ``end`` or ``write memory`` holds nothing to translate.
_SESSION_WORDS = frozenset({"configure", "end", "exit", "write"})

#: The words NX-OS configurations begin a line in column 0 with, which
#: a row may show: the top-level statements of Batfish's NX-OS grammar
#: (``CiscoNxosParser.g4``), the words the committed NX-OS inputs begin
#: such a line with (and take back with ``no``), and ``scheduler``,
#: whose job this parser reads as text.  A line that begins with
#: another word is said all the same, in a row that counts such lines
#: and shows none of their text (:func:`_rows_for_what_no_reader_takes`).
#: A word missing here costs a row its name, never the row.
_COMMAND_WORDS = frozenset({
    "aaa", "banner", "boot", "cfs", "class-map", "cli", "clock",
    "control-plane", "copp", "crypto", "errdisable", "evpn", "fabric",
    "feature", "fex", "flow", "hardware", "hostname", "icam", "interface",
    "ip", "ipv6", "key", "lacp", "license", "line", "lldp", "logging",
    "mac", "monitor", "ntp", "nv", "nxapi", "object-group", "password",
    "policy-map", "rmon", "role", "route-map", "router", "scheduler",
    "service", "snmp-server", "spanning-tree", "ssh", "switchname",
    "system", "tacacs-server", "track", "username", "userpassphrase",
    "version", "vdc", "vlan", "vpc", "vrf", "xml",
})

#: The words of :data:`_COMMAND_WORDS` whose second word says which of
#: their commands a line is (``feature bgp``, ``logging level``, ``vpc
#: domain``, ``line vty``).  After any other the second word is often a
#: name the operator chose (``hostname``, ``username``, ``vdc``,
#: ``route-map``), which a row does not show
#: (``_tier3_detection.command_label``).
_FAMILIES = frozenset({
    "aaa", "banner", "boot", "cfs", "cli", "clock", "copp", "crypto",
    "errdisable", "fabric", "feature", "flow", "hardware", "icam", "ip",
    "ipv6", "key", "lacp", "license", "line", "lldp", "logging", "mac",
    "monitor", "ntp", "nv", "nxapi", "object-group", "password", "rmon",
    "role", "router", "scheduler", "service", "snmp-server",
    "spanning-tree", "ssh", "system", "tacacs-server", "userpassphrase",
    "vlan", "vpc", "vrf", "xml",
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
    reads, the first ``username`` line of each name, a line a Tier-3
    pattern gives a row of its own
    (``_tier3_detection.is_a_nxos_section_line``) -- and that is not a
    word of a session (:data:`_SESSION_WORDS`) is in no output, and a
    row says so (``_tier3_detection.unread_top_level_rows``): a row of
    its command word (:data:`_COMMAND_WORDS`, :data:`_FAMILIES`), one
    for each kind of line, past ``_tier3_detection.LEFT_OUT_ROWS_SHOWN``
    of them one that counts the rest; a line that begins with a word
    NX-OS configurations are not seen to begin with is counted in one
    row, with the number of the first such line and nothing of its
    text (``_tier3_detection.no_command_row``), which is no sign that
    the text was a config.  A line that does not begin with a letter
    is no command, and is not counted.

    Up to 0.7.7 only the kinds a Tier-3 pattern named had a row, and an
    NX-OS config's vPC domain, its EVPN stanza, its prefix lists, its
    spanning tree, its ``logging`` settings, its line and CoPP
    settings and the services it enables were in no output and no row,
    in jobs that said ``completed``.  So every line is asked, not a
    list of kinds, as the Arista EOS and OS10 parsers ask them.  Not
    reached: a line of a stanza (indented) that the stanza's reader
    does not take; and a banner or a scheduler job, whose lines -- the
    one that opens it among them -- are text, emptied before any reader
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
    moved = _hosts_sent_elsewhere(raw)

    def taken(line: str) -> bool:
        # The lines come in order: a line a reader of one line read is
        # taken once, as the parse reads it once (no line before it
        # can be the same, or the reader would have read that one).
        if once.get(line):
            once[line] -= 1
            return True
        user = _USERNAME_RE.match(line)
        if user is not None:
            # The first line of a name is read, a later one is not
            # (``_parse_local_users``).
            if user.group(1) in users:
                return False
            users.add(user.group(1))
            return True
        host = _SNMP_HOST_RE.match(line)
        if host is not None and host.group(1) in moved:
            # A host another line sends in another VRF (``_parse_snmp``).
            return False
        if any(reader(line) for reader in _TOP_LEVEL_READERS):
            return True
        return is_a_nxos_section_line(line)

    return unread_top_level_rows(
        raw,
        taken=taken,
        command_words=_COMMAND_WORDS,
        families=_FAMILIES,
        session_words=_SESSION_WORDS,
    )


def parse_intent(raw: str) -> CanonicalIntent:
    """Parse NX-OS ``show running-config`` output into a
    :class:`CanonicalIntent`.

    Raises:
        ParseError: If the input is empty or looks like XML / JSON
            rather than NX-OS CLI text; or if a banner or a scheduler
            job cannot be told from the configuration
            (:func:`without_banner_bodies`); or if the text has no
            indentation (:func:`_refuse_a_flat_text`).
    """
    if not raw.strip():
        raise ParseError("cisco_nxos: empty input", snippet="")

    # A banner, or a scheduler job's commands, is text, never lines of
    # the config: every reader below -- the shape check among them -- is
    # given the text with each body's lines empty, each keeping its
    # number.
    # ``given``: the length of the text as it came, for the debug line
    # at the end.
    given = len(raw)
    raw = without_banner_bodies(raw)
    # Shape sanity: reject XML / JSON early so the operator gets a clean
    # error instead of a near-empty render.  Mirrors cisco_iosxe_cli.
    shape = detect_input_shape(raw)
    if shape is not None:
        raise ParseError(
            f"cisco_nxos: input looks like {shape.upper()}, not NX-OS "
            f"CLI.  Paste the output of `show running-config`.",
            snippet=raw.lstrip()[:120],
        )
    # A text with no indentation is refused in words, before any
    # reader takes a stanza's body for lines of the top level.
    _refuse_a_flat_text(raw)
    # Each line in column 0 that no reader below takes is a row, asked
    # before any stanza is taken out so that a row's line number is the
    # line's in the text that was pasted; the rows go after every other.
    top_level = _rows_for_what_no_reader_takes(raw)
    # A port profile an interface inherits is written out into the
    # interface's stanza, ahead of the interface's own lines, which
    # hold; the profile's stanza goes, and what is not written out (a
    # profile not in the text, one not ``state enabled``) is a row.
    # Unread, a port that took its mode and its VLANs from a profile
    # had neither on any target.
    raw, profile_rows = with_profiles_written_out(
        raw,
        keyword="port-profile",
        opens=_port_profile_opened,
        takes=_port_profile_inherited,
        absent="an interface inherits it, and the text does not define it; not translated",
        in_force=_port_profile_in_force,
        own=_port_profile_own_line,
        depth=4,
    )

    intent = CanonicalIntent(
        source_vendor="cisco_nxos",
        source_format="cli-nxos",
    )
    # A sub-interface whose tag statement is not one VLAN id
    # (``encapsulation dot1q 0``, a range, a second tag) is taken out
    # before any reader sees it, and a row says the statement: read
    # for its first number it was tag 0, or a tag no VLAN has, on
    # every target that writes one (the codec's ``parse()`` keeps the
    # row beside the Tier-3 rows).
    #
    # Before that, a header that names no ONE interface -- a range
    # (``interface Ethernet1/1-4``), a list, a keyword (``interface
    # breakout ...``), words that are not one name -- has its stanza
    # taken out, and its header line is a row: read for its first word
    # it was an interface named for the range, or ``breakout``, on
    # every target.
    raw, headers = without_stanzas_of_no_one_interface(raw)
    raw, unread = without_unread_tags(raw, _is_tag_statement, _tag_read)
    intent.dropped_tier3_sections = [
        *profile_rows, *keyword_stanza_rows(headers), *unread,
    ]

    intent.hostname = _extract_hostname(raw)
    # The names of the roles this config defines, each once: an account
    # in one is written with a comment line for the operator, since no
    # output defines it (:mod:`netcanon.migration._roles`).
    intent.roles_defined = list(dict.fromkeys(
        m.group(1) for m in ticked(_ROLE_NAME_RE.finditer(raw))
    ))
    intent.source_version = _extract_version(raw)
    # The zone of the last ``clock timezone`` line, the one the device
    # keeps: an offset all year where no ``clock summer-time`` is
    # stated, and a row otherwise.
    intent.timezone, zone_rows = clock_offset_zone(
        [m.group(1) for m in _CLOCK_TIMEZONE_RE.finditer(raw)],
        minutes_optional=False,
        summer_time=_CLOCK_SUMMER_TIME_RE.search(raw) is not None,
    )
    intent.dropped_tier3_sections += zone_rows

    # Management-plane globals (domain / DNS / NTP / syslog) — promotion #4.
    _parse_globals(raw, intent)

    # Distributed Anycast Gateway: the chassis-wide MAC (`fabric
    # forwarding anycast-gateway-mac`).  Per-SVI anycast-mode markers are
    # harvested in :func:`_parse_interfaces`.
    agm = _anycast_mac_read(raw)
    if agm:
        normalised = _normalise_mac_to_colon_hex(agm.group("mac"))
        if normalised:
            intent.anycast_gateway_mac = normalised

    # VRF declarations (``vrf context <name>`` top-level stanzas).
    # Phase 3 harvests name + description + rd + route-target; the nested
    # per-VRF ``ip route`` lines come back as the second tuple element and
    # merge into static_routes below.  ``vni`` (L3VNI) stays Phase 4.
    # Per-interface ``vrf member`` membership is set by
    # :func:`_parse_interfaces`.
    intent.routing_instances, _vrf_static_routes, _vrf_elsewhere = (
        _parse_routing_instances(raw)
    )

    # An HSRP statement the tree does not hold is said, a row for each
    # kind (``hsrp timers``, ``hsrp authentication md5 key-string 7``).
    hsrp_unread = Unread("hsrp")
    # And a VRRP one, and a group that is not in force (:mod:`.vrrp`).
    vrrp_read = _vrrp.Read()
    unread_tunnel: dict[str, dict[str, None]] = {}
    modes = ModesNotHeld(
        "the port is written in no mode, and on most targets in no VLAN",
        "cisco_nxos",
    )
    borrowed = Unnumbered()
    after = _address_words()
    clients = Ipv6Clients()
    intent.interfaces = _parse_interfaces(
        raw, hsrp_unread, unread_tunnel, modes, vrrp_read=vrrp_read,
        borrowed=borrowed, after=after, clients=clients,
    )
    intent.dropped_tier3_sections.extend(hsrp_unread.rows())
    intent.dropped_tier3_sections.extend(vrrp_read.rows())
    intent.dropped_tier3_sections.extend(modes.rows())
    intent.dropped_tier3_sections.extend(_unread_tunnel_rows(unread_tunnel))
    intent.dropped_tier3_sections.extend(borrowed.rows())
    borrowed.stay_routed(intent.interfaces)
    intent.dropped_tier3_sections.extend(after.rows())
    clients.into(intent.interfaces)
    intent.dropped_tier3_sections.extend(clients.rows())

    intent.vlans = _parse_vlans(raw)
    # Derive VLAN records from ``interface Vlan<N>`` SVIs that had no
    # matching top-level ``vlan`` stanza — same fix as iosxe_cli to
    # avoid silently dropping the SVI's L3 config on VLAN-centric
    # downstream codecs.
    _synthesize_vlans_from_svis(intent)

    # Static routes — top-level scan harvests default-VRF routes; the
    # per-VRF routes harvested from inside ``vrf context`` blocks (above)
    # carry ``vrf=<name>`` and merge in here.  The two sets are disjoint
    # by indentation (top-level ``^ip route`` vs nested ``  ip route``),
    # so no de-dup is required.  A route whose next hop is in another
    # VRF is left out of both, and a row says how many.
    _top_routes, _top_elsewhere = _parse_static_routes(raw)
    intent.static_routes = _top_routes + _vrf_static_routes
    intent.dropped_tier3_sections.extend(next_hop_elsewhere_rows(
        "ip route", _top_elsewhere + _vrf_elsewhere,
        "ip route <prefix> <next hop> vrf <name>",
    ))

    # LAGs (Phase 2) — both the ``interface port-channelN`` declaration
    # and per-member ``channel-group N mode M`` lines contribute.
    intent.lags = _parse_lags(raw)

    # SNMP (Phase 2b) — v2c communities + v3 USM users; a community an
    # ACL or another group restricts is a row.
    intent.snmp, community_rows = _parse_snmp(raw)
    intent.dropped_tier3_sections.extend(community_rows)

    # Local users (Phase 2b) — ``username ... role <role>``.
    intent.local_users = _parse_local_users(raw)

    # VXLAN-EVPN (Phase 4) — L2 VLAN↔VNI bindings from ``vlan N /
    # vn-segment <vni>`` + the ``interface nve1`` source-interface
    # (broadcast onto every record).  L3VNIs live on
    # routing_instances[].l3_vni (harvested by _parse_routing_instances).
    intent.vxlan_vnis, vni_rows = _parse_vxlan(raw)
    intent.dropped_tier3_sections.extend(vni_rows)

    # Shared switchport→VLAN projection: mirror per-port switchport state
    # into the VLAN-centric tagged/untagged lists so VLAN-centric
    # renderers can emit the membership.  The phantom-VLAN guard
    # (snapshot legitimate VLAN ids before, prune after) mirrors
    # iosxe_cli — a wide ``switchport trunk allowed`` range must not
    # inflate tree.vlans with thousands of phantom records.
    from ...canonical.transforms import (
        project_switchport_to_vlan,
        switchport_declared_vlan_ids,
    )
    # Keep every VID the switchport config declares: access / native
    # singles (e.g. a ``switchport access vlan 20`` whose VLAN has no
    # ``vlan 20`` stanza), plus the members of any ``switchport trunk
    # allowed`` list narrow enough to be a specific declaration.  Only
    # VIDs appearing solely in a WIDE range are dropped as phantoms.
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

    logger.debug(
        "cisco_nxos parsed: hostname=%r ifaces=%d vlans=%d routes=%d "
        "vrfs=%d (input=%d chars)",
        intent.hostname,
        len(intent.interfaces),
        len(intent.vlans),
        len(intent.static_routes),
        len(intent.routing_instances),
        given,
    )
    return intent


def _extract_hostname(raw: str) -> str:
    m = _HOSTNAME_RE.search(raw)
    return m.group(1) if m else ""


def _parse_globals(raw: str, intent: CanonicalIntent) -> None:
    """Harvest the NX-OS management-plane globals (promotion #4) that the
    codec render-dropped until this wire-up: ``ip domain-name`` → domain,
    ``ip name-server`` → dns_servers, ``ntp server`` → ntp_servers,
    ``logging server``/``logging <ip>`` → syslog_servers.  Mutates *intent*
    in place (keeps :func:`parse_intent` a flat sequence of phase calls)."""
    m = _DOMAIN_RE.search(raw)
    if m:
        intent.domain = m.group(1)
    # A server reached in a VRF other than ``default`` is one the tree
    # has no form for: read past its ``use-vrf``, a management VRF's
    # server was written in the global table on every target.  It is
    # left out, and one row a kind says how many.
    elsewhere: dict[str, dict[tuple[str, str], None]] = {
        "dns": {}, "ntp": {}, "syslog": {},
    }
    for m in _NAME_SERVER_RE.finditer(raw):
        # ``ip name-server 1.1.1.1 8.8.8.8`` is two resolvers on one line; a
        # trailing ``use-vrf <name>`` modifier must NOT be harvested as a
        # resolver.  IP-guard each token (mirrors the syslog loop below) so
        # ``use-vrf`` / ``management`` are skipped (HEAD-review L1-2).
        vrf = vrf_named(m.group(0).split(), _VRF_WORDS)
        if vrf not in (None, _DEFAULT_VRF):
            for token in _addresses_in(m.group(1)):
                elsewhere["dns"][(vrf, token)] = None
            continue
        intent.dns_servers.extend(_addresses_in(m.group(1)))
    for m in _NTP_SERVER_RE.finditer(raw):
        vrf = vrf_named(m.group(2).split(), _VRF_WORDS)
        if vrf not in (None, _DEFAULT_VRF):
            elsewhere["ntp"][(vrf, m.group(1))] = None
            continue
        intent.ntp_servers.append(m.group(1))
    seen_syslog = set(intent.syslog_servers)
    for m in _SYSLOG_LINE_RE.finditer(raw):
        # First IP-literal token on the ``logging`` line is the syslog host;
        # non-destination sub-commands carry no IP token.  De-dup, first-seen
        # (``seen_syslog`` set-guard keeps it O(1) per line -- perf review P2).
        found = _addresses_in(m.group(1))
        if not found:
            continue
        vrf = vrf_named(m.group(1).split(), _VRF_WORDS)
        if vrf not in (None, _DEFAULT_VRF):
            elsewhere["syslog"][(vrf, found[0])] = None
            continue
        if found[0] not in seen_syslog:
            seen_syslog.add(found[0])
            intent.syslog_servers.append(found[0])
    intent.dropped_tier3_sections.extend([
        *server_elsewhere_rows(
            "ip name-server", len(elsewhere["dns"]),
            "ip name-server <address> ... use-vrf <name>",
        ),
        *server_elsewhere_rows(
            "ntp server", len(elsewhere["ntp"]), "ntp server <host> use-vrf <name>",
        ),
        *server_elsewhere_rows(
            "logging server", len(elsewhere["syslog"]),
            "logging server <address> use-vrf <name>",
        ),
    ])


def _extract_version(raw: str) -> str:
    """Return the NX-OS release string from the ``version`` line.

    Stored as :attr:`CanonicalIntent.source_version` (metadata).  On a
    same-vendor render the device's own release is echoed rather than
    relabelled with a constant (#297); a cross-vendor render synthesises
    a fresh banner.
    """
    m = _VERSION_RE.search(raw)
    return m.group(1) if m else ""


def _parse_routing_instances(
    raw: str,
) -> tuple[list[CanonicalRoutingInstance], list[CanonicalStaticRoute], int]:
    """Extract ``vrf context <name>`` blocks + their per-VRF static routes.

    A NX-OS VRF stanza looks like::

        vrf context TENANT-A
          description tenant a
          vni 10001                       ← Phase 4 L3VNI (ignored)
          rd 65001:100                    ← Phase 3
          address-family ipv4 unicast     ← framing (ignored)
            route-target import 65001:100 ← Phase 3
            route-target export 65001:100 ← Phase 3
            route-target both auto evpn   ← Phase 3 (RT kept, evpn dropped)
          ip route 10.50.0.0/16 172.16.0.2  ← Phase 3 (per-VRF static)

    Returns ``(instances, per_vrf_routes, elsewhere)``: *elsewhere*
    counts the nested routes whose next hop is in another VRF, which
    are left out (:func:`_without_next_hop_vrf`).  Phase 3 harvests
    ``name`` / ``description`` / ``rd`` (``auto`` preserved verbatim as a
    sentinel) / ``route-target`` (``both`` expands to import + export; a
    trailing ``evpn`` discriminator is dropped) onto the instance, and
    each nested ``ip route`` onto a :class:`CanonicalStaticRoute` carrying
    ``vrf=<name>``.  ``vni`` (L3VNI) and the ``address-family`` framing
    stay parse-and-ignore (L3VNI is Phase 4).

    The per-VRF route harvest never materialises an instance — the ``vrf
    context`` header already created it — so it cannot conjure a phantom
    routing-instance on cross-vendor round-trip (see the per-VRF harvest
    memory).  Block-walker pattern mirrors ``cisco_iosxe_cli`` — open on
    the header regex, absorb indented sub-lines, close on the first
    non-indented line.
    """
    per_vrf_routes: list[CanonicalStaticRoute] = []
    elsewhere = 0

    def _on_line(line: str, current: CanonicalRoutingInstance) -> None:
        nonlocal elsewhere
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
        if _VRF_IPV6_ROUTE_RE.match(line) or _VRF_IP_ROUTE_RE.match(line):
            line, away = _without_next_hop_vrf(line, current.name)
            if away:
                elsewhere += 1
                return
        route6_m = _VRF_IPV6_ROUTE_RE.match(line)
        if route6_m:
            per_vrf_routes.append(_make_static_route_v6(
                route6_m.group(1), route6_m.group(2), route6_m.group(4),
                vrf=current.name, second_hop=route6_m.group(3),
            ))
            return
        route_m = _VRF_IP_ROUTE_RE.match(line)
        if route_m:
            per_vrf_routes.append(_make_static_route(
                route_m.group(1), route_m.group(2),
                route_m.group(3), route_m.group(5),
                vrf=current.name, second_hop=route_m.group(4),
            ))
            return
        vnim = _VRF_VNI_RE.match(line)
        if vnim:
            # ``vni <N>`` → the VRF's L3VNI (Phase 4 symmetric IRB).
            current.l3_vni = int(vnim.group(1))
            return
        if _VRF_AF_RE.match(line):
            # ``address-family ... unicast`` — wire framing only; the
            # route-target lines it brackets are matched above by indent.
            return
        # Anything else inside the block — parse-and-ignore.

    # Loop skeleton (open on `vrf context`, close on dedent, flush at EOF)
    # is the shared codecs/_scanner helper; the vendor regex cascade above
    # stays here.  The nested ``ip route`` lines feed a side-channel
    # ``per_vrf_routes`` list (closed over by ``_on_line``), and the scratch
    # IS the canonical record so ``build`` is the identity.  NX-OS does not
    # bracket VRF blocks with ``!``, so the terminator replicates the former
    # rule exactly: only a non-indented line closes a stanza.
    instances = scan_stanzas(
        raw.splitlines(),
        is_header=_VRF_CONTEXT_RE.match,
        open_scratch=lambda m: CanonicalRoutingInstance(name=m.group(1)),
        on_line=_on_line,
        build=lambda ri: ri,
        is_terminator=lambda line: bool(line) and not line[0].isspace(),
    )

    # Deduplicate each instance's route-targets, preserving first-seen
    # order.  The same RT value routinely appears under several
    # ``address-family`` sub-blocks (``ipv4 unicast`` + ``ipv6 unicast``)
    # and in both the unicast and ``... evpn`` scopes — e.g. a tenant VRF
    # with ``route-target both auto`` under ipv4-unicast, ipv6-unicast,
    # AND ``route-target both auto evpn`` yields three identical ``auto``
    # imports.  The canonical model carries a single flat per-direction
    # list with no address-family / evpn dimension (that scope is the
    # already-declared-lossy part), so those repeats are artefacts that
    # carry no canonical information.  Collapsing them (a) matches the
    # set-semantics NX-OS itself applies — importing an RT twice is
    # idempotent — and (b) keeps the same-vendor round-trip STABLE: the
    # renderer emits the compact ``both``/``import``/``export`` form, and
    # without dedup an asymmetric import-only RT interleaved between
    # ``both`` lines gets re-ordered to the tail on re-parse, drifting
    # ``rt_imports`` order (real defect surfaced by the akarneliuk
    # EVPN-VXLAN leaf capture, whose VRFs mix ``both auto`` with an
    # ``import <asn>:<vni>`` route-leak).
    for ri in instances:
        ri.rt_imports = list(dict.fromkeys(ri.rt_imports))
        ri.rt_exports = list(dict.fromkeys(ri.rt_exports))

    return instances, per_vrf_routes, elsewhere


def _new_iface_scratch(name: str) -> dict:
    """Fresh per-interface parse-time scratch dict.

    Single source of truth for the field set so the two stanza-open
    sites in :func:`_parse_interfaces` can't drift apart.
    """
    return {
        "name": name,
        "description": "",
        "enabled": True,
        "type": _infer_type(name),
        # A tunnel's mode and two ends (:func:`_read_tunnel_line`).
        "tunnel_type": "",
        "tunnel_source_address": "",
        "tunnel_source_interface": "",
        "tunnel_destination": "",
        "mtu": None,
        "ipv4": [],
        "ipv6": [],
        "vrf": "",
        "kind": "",
        "switchport_mode": None,
        "access_vlan": None,
        "dot1q_vlan": None,
        "trunk_native": None,
        "lag_member_of": None,
        # Distributed Anycast Gateway: set True by ``fabric forwarding
        # mode anycast-gateway`` → mirrors the primary IP into
        # virtual_gateway_address in _build_canonical_interface.
        "fabric_forwarding_anycast": False,
        # HSRP (Phase 2c): the interface's groups (``.._hsrp``).
        "hsrp": Groups(),
        # The group whose block the lines are in (``hsrp N``), or
        # ``_UNREAD_GROUP``, or ``None``; and the indent of its line.
        "_hsrp_gid": None,
        "_hsrp_indent": 0,
        # VRRP: the interface's ``vrrp`` groups (:mod:`.vrrp`), and the
        # block the lines are in, as for HSRP.
        "vrrp": _vrrp.Groups(),
        "_vrrp_gid": None,
        "_vrrp_indent": 0,
        # The family of the ``vrrpv3`` block open: ``ipv4`` or ``ipv6``.
        "_vrrp_family": "ipv4",
    }


def _hsrp_line(line: str, current: dict) -> bool:
    """Read *line* if it is HSRP's; ``True`` if it was.

    An ``hsrp`` line of the interface is a statement of it (``hsrp
    version 2``), or opens a group's block (``hsrp <N>``, ``hsrp <N>
    ipv4``), and the lines indented deeper than it are the group's
    statements (Cisco's Nexus HSRP guide: ``ip``, ``priority``,
    ``preempt``, ``authentication`` in "hsrp configuration mode").  An
    IPv6 group (``hsrp <N> ipv6``) is not read, and said; so is a
    group above 4095.  What the words of a group mean is ``.._hsrp``'s.
    """
    words = line.split()
    if not words:
        return False
    indent = len(line) - len(line.lstrip())
    hsrp: Groups = current["hsrp"]
    block = current["_hsrp_gid"]
    if block is not None and indent > current["_hsrp_indent"]:
        # A ``!`` line is a comment (a review line the codec writes
        # among them), not a statement of the group.
        if isinstance(block, int) and not words[0].startswith("!"):
            negated = words[0].lower() == "no" and len(words) > 1
            hsrp.group_statement(block, words[1:] if negated else words, negated=negated)
        return True
    current["_hsrp_gid"] = None
    if words[0].lower() != "hsrp" or len(words) < 2:
        return False
    current["_hsrp_indent"] = indent
    gid = group_number(words[1])
    family = words[2].lower() if len(words) == 3 else ""
    if gid is not None and (len(words) == 2 or family == "ipv4"):
        hsrp.open(gid)
        current["_hsrp_gid"] = gid
    elif gid is not None:
        hsrp.left_out("ipv6 group" if family == "ipv6" else "another statement", gid)
        current["_hsrp_gid"] = _UNREAD_GROUP
    elif words[1].isdigit():
        hsrp.left_out("a group number above 4095")
        current["_hsrp_gid"] = _UNREAD_GROUP
    else:
        hsrp.interface_statement(words[1:])
    return True


def _vrrp_line(line: str, current: dict) -> bool:
    """Read *line* if it is of a ``vrrp`` or ``vrrpv3`` group; ``True`` if
    it was.

    ``vrrp <N>`` opens the block of a group of VRRP version 2, and
    ``vrrpv3 <N> address-family ipv4`` or ``vrrpv3 <N> address-family
    ipv6`` a family of one of version 3, the two families of a number
    being one group; the lines indented deeper than it are the group's
    statements, in its configuration mode (:mod:`.vrrp`).  A ``vrrp``
    or ``vrrpv3`` line of another form, of a group outside 1-255, or of
    a number the interface has opened a group of the other version
    with, is not read: its block is said, and none of its lines is the
    interface's.  Up to 0.8.2 none of these lines was read, and a
    group's ``no shutdown`` was taken for the interface's.
    """
    words = line.split()
    if not words:
        return False
    indent = len(line) - len(line.lstrip())
    groups: _vrrp.Groups = current["vrrp"]
    block = current["_vrrp_gid"]
    if block is not None and indent > current["_vrrp_indent"]:
        # A ``!`` line is a comment (a review line the codec writes
        # among them), not a statement of the group.
        if isinstance(block, int) and not words[0].startswith("!"):
            negated = words[0].lower() == "no" and len(words) > 1
            groups.statement(
                block, words[1:] if negated else words, negated=negated,
                family=current["_vrrp_family"],
            )
        return True
    current["_vrrp_gid"] = None
    keyword = words[0].lower()
    if keyword not in ("vrrp", "vrrpv3") or len(words) < 2:
        return False
    current["_vrrp_indent"] = indent
    current["_vrrp_gid"] = _UNREAD_GROUP
    number = words[1]
    numbered = number.isascii() and number.isdigit() and len(number) <= 4
    if keyword == "vrrpv3":
        family = (
            words[3].lower()
            if len(words) == 4 and words[2].lower() == "address-family" else ""
        )
        if family in ("ipv4", "ipv6") and numbered and int(number) in _vrrp.GROUP_IDS:
            _open_vrrp(current, groups, int(number), 3, family)
        elif family in ("ipv4", "ipv6") and number.isdigit():
            groups.left_out("vrrpv3 a group number outside 1-255")
        else:
            groups.left_out("vrrpv3 group", int(number) if numbered else None)
    elif len(words) == 2 and numbered and int(number) in _vrrp.GROUP_IDS:
        _open_vrrp(current, groups, int(number), 2)
    elif len(words) == 2 and number.isdigit():
        groups.left_out("a group number outside 1-255")
    else:
        groups.left_out("another statement")
    return True


def _open_vrrp(
    current: dict, groups: _vrrp.Groups, gid: int, version: int, family: str = "ipv4",
) -> None:
    """Open the block of group *gid* of VRRP *version* -- of its
    *family*, where it is of version 3 -- unless the interface has
    opened one of the other version with that number, which is said and
    not read (:meth:`.vrrp.Groups.open`)."""
    if groups.open(gid, version, family):
        current["_vrrp_gid"] = gid
        current["_vrrp_family"] = family
    else:
        prefix = "vrrpv3 " if version == 3 else ""
        groups.left_out(prefix + "a group number of both versions", gid)


def _address_words() -> AddressWords:
    """The words NX-OS has after an address that leave it as it is."""
    return AddressWords(("tag", "route-preference"), ("secondary",))


def _on_an_address_line(line: str, current: dict, after: AddressWords) -> bool:
    """Read *line* as the interface's IPv4 or IPv6 address, and give
    *after* the words behind it (:class:`.._address_words.AddressWords`).

    An IPv6 address with a word that is not known is left out: the word
    can say that the address is not the one that is written.

    Returns:
        Whether it is an address line.
    """
    m = _IP_CIDR_RE.match(line)
    if m:
        tail = line[m.end():]
        after.read(
            current["name"], " ".join(m.group(0).split()), tail,
            held=("secondary",), kept=True,
        )
        current["ipv4"].append({
            "ip": m.group(1),
            "prefix_length": int(m.group(2)),
            "is_secondary": "secondary" in tail.lower().split(),
        })
        return True
    own = _IPV6_LINK_LOCAL_RE.match(line)
    if own:
        current["ipv6"].append(
            {"ip": own.group(1), "prefix_length": 64, "scope": "link-local"},
        )
        return True
    m = _IPV6_CIDR_RE.match(line)
    if m is None:
        return False
    if after.read(
        current["name"], " ".join(m.group(0).split()), line[m.end():],
        held=("link-local",),
    ):
        link_local = (
            "link-local" in line[m.end():].lower().split()
            or _is_link_local_v6(m.group(1))
        )
        current["ipv6"].append({
            "ip": m.group(1),
            "prefix_length": int(m.group(2)),
            "scope": "link-local" if link_local else "global",
        })
    return True


def _parse_interfaces(  # noqa: C901
    raw: str,
    hsrp_unread: Unread | None = None,
    unread_tunnel: dict[str, dict[str, None]] | None = None,
    modes: ModesNotHeld | None = None,
    *,
    vrrp_read: _vrrp.Read | None = None,
    borrowed: Unnumbered | None = None,
    after: AddressWords | None = None,
    clients: Ipv6Clients | None = None,
) -> list[CanonicalInterface]:
    """Extract ``interface <name>`` stanzas from NX-OS config text.

    Per interface: description, enabled (shutdown / no shutdown), mtu,
    IPv4 (CIDR), IPv6 (CIDR + scope), VRF membership (``vrf member``),
    and (Phase 2) L2 switchport state (mode / access-vlan / trunk-allowed
    / trunk-native) + LAG membership (``channel-group``).  The
    management-VRF heuristic promotes a physical-named port bound to the
    ``management`` VRF to ``kind="mgmt"`` (mgmt0 already classifies mgmt
    by name).  ``interface nve1`` is intercepted as a VXLAN config
    container and not materialised here (see ``_open``).

    Args:
        raw: The config text.
        hsrp_unread: Given what each interface's ``hsrp`` lines did
            not read, for the rows the caller makes of it.
        unread_tunnel: Given, by statement, each interface with a
            ``tunnel`` line that is not read, for the rows
            (:func:`_unread_tunnel_rows`).
        modes: Given each ``switchport mode`` line, for the row the
            caller makes of a mode the tree does not hold
            (:class:`.._helpers.ModesNotHeld`).
        vrrp_read: Given what each interface's ``vrrp`` and
            ``vrrpv3`` lines did not read, and each group not in
            force, for the rows (:class:`.vrrp.Read`).
        borrowed: Given each ``unnumbered`` line, for the row the caller
            makes of a port that takes its address from another
            interface (:class:`.._unnumbered.Unnumbered`).
        after: Given the words behind each address, for the rows the
            caller makes of them
            (:class:`.._address_words.AddressWords`).

    Returns:
        The interfaces, in the order of their stanzas.
    """
    if borrowed is None:
        borrowed = Unnumbered()
    if after is None:
        after = _address_words()
    if modes is None:
        modes = ModesNotHeld("", "cisco_nxos")
    # What each interface states about its trunk, by the name its
    # header writes: a stanza can be met twice, and the list is the
    # interface's.  So is its native VLAN, and the words that say a
    # native VLAN is sent tagged: ``vlan dot1q tag native`` for every
    # trunk, ``switchport trunk native vlan tag`` for one -- and ``no
    # switchport trunk native vlan tag``, by which one leaves the first.
    trunks = TrunksByName("cisco_nxos")
    if tags_every_native_vlan(raw):
        trunks.native_is_tagged()

    def _open(m: re.Match[str]) -> dict | None:
        # VTEP (``interface nve1``) is a VXLAN config container, not a
        # routed/switched port: its source-interface + member-vni
        # sub-commands are harvested by :func:`_parse_vxlan` (L2) and
        # :func:`_parse_routing_instances` (L3VNI).  Returning None leaves
        # the stanza open-but-unmaterialised so its indented body lines
        # fall through the scanner's ``current is None`` skip — mirrors
        # arista_eos's ``Vxlan1`` interception.
        name = _iface_name(m)
        if name.lower().startswith("nve"):
            return None
        scratch = _new_iface_scratch(name)
        # Which interface the stanza is of, for ``trunks``: its header
        # line, not the name read from it.
        scratch["trunk_key"] = trunks.key(m.string)
        return scratch

    def _on_line(line: str, current: dict) -> None:
        # ── HSRP nested block (Phase 2c) ──
        # ``hsrp <N>`` opens a group; its sub-commands are indented
        # deeper.  This nested-block state lives in the scratch
        # (``_hsrp_gid``), so it stays in this cascade rather than the
        # shared scanner.
        if _hsrp_line(line, current):
            return
        # ``vrrp <N>`` and ``vrrpv3 <N> ...`` blocks, the same way.
        # And a port that takes its address from another interface.
        if _vrrp_line(line, current) or borrowed.line(current["name"], line):
            return

        dm = _DESC_RE.match(line)
        if dm:
            current["description"] = dm.group(1).strip()
            return

        if _SHUTDOWN_RE.match(line):
            current["enabled"] = False
            return
        if _NO_SHUTDOWN_RE.match(line):
            current["enabled"] = True
            return

        mm = _MTU_RE.match(line)
        if mm:
            try:
                current["mtu"] = int(mm.group(1))
            except ValueError:
                pass
            return

        words = line.split()
        if len(words) >= 2 and words[0].lower() == "tunnel":
            if not _read_tunnel_line(current, words[1:]) and unread_tunnel is not None:
                statement = words[1].lower()
                label = (
                    f"tunnel {statement}" if statement in _TUNNEL_STATEMENTS
                    else "a tunnel line of another kind"
                )
                unread_tunnel.setdefault(label, {})[current["name"]] = None
            return

        if _IP_DHCP_RE.match(line):
            current["dhcp_client"] = True
            return

        if _on_an_address_line(line, current, after) or (
            clients is not None and clients.line(current["name"], line)
        ):
            return

        vm = _VRF_MEMBER_RE.match(line)
        if vm:
            current["vrf"] = vm.group(1)
            return

        # ── Distributed Anycast Gateway per-SVI marker ──
        if _FABRIC_AG_MODE_RE.match(line):
            current["fabric_forwarding_anycast"] = True
            return

        # ── GAP 7: routed sub-interface 802.1Q tag ──
        # ``encapsulation dot1q <vlan>`` on a sub-interface (e.g.
        # ``interface Ethernet1/1.100``) → dedicated dot1q_vlan, NOT
        # access_vlan (a routed sub-iface is L3, not an L2 access port).
        em = _ENCAP_DOT1Q_RE.match(line)
        if em:
            current["dot1q_vlan"] = int(em.group(1))
            return

        # ── L2 switchport (Phase 2) ──
        if trunks.layer_line(current["trunk_key"], line):
            # Routed port — leave switchport_mode None; the record is
            # noted once the config has been read.
            return
        sm = _SWITCHPORT_MODE_RE.match(line)
        if sm:
            # A mode the tree holds is held whole (``dot1q-tunnel``).
            # Another (``fex-fabric``, ``private-vlan``) stays in the
            # tree as its first word, which no renderer writes; the row
            # says it is not translated.
            stated = line.split(None, 2)[2]
            current["switchport_mode"] = (
                a_mode_read("cisco_nxos", stated) or sm.group(1).lower()
            )
            trunks.mode_line(current["trunk_key"], current["switchport_mode"])
            modes.mode_line(current["name"], stated)
            return
        am = _SWITCHPORT_ACCESS_RE.match(line)
        if am:
            current["switchport_mode"] = current["switchport_mode"] or "access"
            current["access_vlan"] = int(am.group(1))
            return
        tam = _SWITCHPORT_TRUNK_ALLOWED_RE.match(line)
        if tam:
            # The line says what the port carries WHEN it is a trunk,
            # not that it is one: an NX-OS port is an access port until
            # ``switchport mode trunk``.  Taken for a trunk (up to
            # 0.8.2), a port with a trunk line and no mode line was a
            # trunk on every target.  The mode is the mode line's; the
            # list is kept on the record (``TrunksByName``).
            trunks.allowed_line(current["trunk_key"], tam.group(1).strip())
            return
        tnm = _SWITCHPORT_TRUNK_NATIVE_RE.match(line)
        if tnm:
            # Like the allowed line, it makes no port a trunk.
            current["trunk_native"] = int(tnm.group(1))
            trunks.native_line(current["trunk_key"])
            return
        if tags_its_native_vlan(line):
            trunks.native_is_tagged(current["trunk_key"])
            return
        if untags_its_native_vlan(line):
            trunks.native_is_tagged(current["trunk_key"], tagged=False)
            return

        cgm = _CHANNEL_GROUP_RE.match(line)
        if cgm:
            current["lag_member_of"] = f"port-channel{int(cgm.group(1))}"
            trunks.member_line(
                current["trunk_key"], trunks.key(f"interface {current['lag_member_of']}"),
            )
            return

    # Loop skeleton (open on `interface`, close on dedent, flush at EOF)
    # is the shared codecs/_scanner helper; the vendor regex cascade above
    # — including the in-scratch HSRP sub-block state — stays here.  The
    # terminator replicates the former hand-rolled rule exactly: only a
    # non-indented (column-0) line closes a stanza, so an indented ``!``
    # is consumed as body (not a separator).  Behaviour-identical to the
    # previous loop.
    def _build(scratch: dict) -> CanonicalInterface:
        if hsrp_unread is not None:
            hsrp_unread.add(scratch["name"], scratch["hsrp"].kinds_left_out())
        # The groups in force; a group that is not is left out, and said.
        scratch["vrrp_groups"], not_in_force = scratch["vrrp"].built(scratch["name"])
        if vrrp_read is not None:
            vrrp_read.add(scratch["name"], scratch["vrrp"].unread)
            vrrp_read.left_out.extend(not_in_force)
        return trunks.made(scratch["trunk_key"], _build_canonical_interface(scratch))

    interfaces = scan_stanzas(
        raw.splitlines(),
        is_header=_IFACE_RE.match,
        open_scratch=_open,
        on_line=_on_line,
        build=_build,
        is_terminator=lambda line: bool(line) and not line[0].isspace(),
    )
    # A trunk with no allowed line carries what the platform's trunk
    # carries by default -- every VLAN on NX-OS -- and the list says
    # so.  An empty list is a trunk that allows NO VLAN (``switchport
    # trunk allowed vlan none``, or a ``remove`` that left nothing).
    # A port that is not a trunk and states no list has none to keep.
    # And a trunk that states no native VLAN has the platform's, VLAN
    # 1, where its list holds it: given after the list, and before
    # the ports are put on the VLANs' member lists.  A port with trunk
    # lines and no ``switchport mode trunk`` is no trunk, and is given
    # neither.
    trunks.settle()
    return interfaces


def _build_canonical_interface(raw: dict) -> CanonicalInterface:
    """Convert the parse-time scratch dict into a CanonicalInterface.

    The record is made with no allowed list.  That list is the
    interface's, which another stanza of the same name can state, and
    :func:`_parse_interfaces` gives it when every stanza has been
    read (:class:`.._helpers.TrunksByName`).
    """
    name = raw["name"]
    vrf = raw.get("vrf", "")
    kind = raw.get("kind", "")

    # Management-VRF cascade: a physical-named port bound to the
    # ``management`` VRF is semantically the OOBM port.  mgmt0 already
    # classifies as kind="mgmt" by name, so only promote when the name
    # alone would classify as "physical".  Mirrors iosxe_cli.
    if not kind and _is_mgmt_vrf(vrf):
        from . import port_names as _port_names
        ident = _port_names.classify_port_name(name)
        if ident.kind == "physical":
            kind = "mgmt"

    # HSRP groups (Phase 2c) -> CanonicalVRRPGroup(mode="hsrp"), sorted by
    # group id for deterministic ordering (the round-trip invariant does
    # not normalise vrrp_groups order); then the VRRP groups in force.
    vrrp_groups = [
        *(raw["hsrp"].built() if "hsrp" in raw else []),
        *raw.get("vrrp_groups", []),
    ]

    return CanonicalInterface(
        name=name,
        description=raw.get("description", ""),
        enabled=raw.get("enabled", True),
        interface_type=raw.get("type", ""),
        # A ``Tunnel<N>`` that states no mode line is GRE, NX-OS's
        # default (``_TUNNEL_MODES``); one that states a mode the tree
        # does not hold keeps no kind, and its row says so.  An
        # ``nve`` interface is a tunnel of another sort, and is given
        # nothing.
        tunnel_type=raw.get("tunnel_type", "") or (
            "gre"
            if _NUMBERED_TUNNEL_RE.fullmatch(name)
            and not raw.get("tunnel_mode_stated")
            else ""
        ),
        tunnel_source_address=raw.get("tunnel_source_address", ""),
        tunnel_source_interface=raw.get("tunnel_source_interface", ""),
        tunnel_destination=raw.get("tunnel_destination", ""),
        mtu=raw.get("mtu"),
        ipv4_addresses=[
            CanonicalIPv4Address(
                ip=a["ip"],
                prefix_length=a["prefix_length"],
                is_secondary=a.get("is_secondary", False),
                # DAG: the SVI's primary IP IS the distributed anycast
                # gateway, so mirror it into virtual_gateway_address
                # (X == virtual_gateway_address — see the canonical
                # docstring + the IOS-XE SD-Access shape).
                virtual_gateway_address=(
                    a["ip"] if raw.get("fabric_forwarding_anycast") else ""
                ),
            )
            for a in raw.get("ipv4", [])
        ],
        ipv6_addresses=[
            CanonicalIPv6Address(
                ip=a["ip"],
                prefix_length=a["prefix_length"],
                scope=a.get("scope", "global"),
            )
            for a in raw.get("ipv6", [])
        ],
        dhcp_client=raw.get("dhcp_client", False),
        vrf=vrf,
        kind=kind,
        switchport_mode=raw.get("switchport_mode"),
        access_vlan=raw.get("access_vlan"),
        dot1q_vlan=raw.get("dot1q_vlan"),  # GAP 7: routed-subif 802.1Q tag
        trunk_native_vlan=raw.get("trunk_native"),
        lag_member_of=raw.get("lag_member_of"),
        vrrp_groups=vrrp_groups,
    )


def _is_ipv4(word: str) -> bool:
    """Whether *word* is an IPv4 address."""
    try:
        ipaddress.IPv4Address(word)
    except ValueError:
        return False
    return True


def _read_tunnel_line(current: dict, words: list[str]) -> bool:
    """Read a ``tunnel`` line of an interface into its scratch.

    The forms are the ones Cisco's Nexus 9000 NX-OS Interfaces
    Configuration Guide gives: ``tunnel mode`` (see
    :data:`_TUNNEL_MODES`), ``tunnel source {ip-address |
    interface-name}`` and ``tunnel destination {ip-address |
    host-name}``.  An interface may be written as its type and its
    number apart (``tunnel source ethernet 1/2``, the guide's own
    example), and is read as one name.  A source is an interface or an
    address, so a line of one clears the other; a later line of the
    same statement replaces an earlier one.  Any other form -- an IPv6
    address, ``tunnel source direct``, more words -- and any other
    statement (``tunnel use-vrf``, which names the VRF the destination
    is reached in, and the tree has no place for) is not read, and the
    caller says it in a row (:func:`_unread_tunnel_rows`), never leaves
    it out in silence.  Up to 0.8.2 no source or destination was read,
    nor said, and a tunnel came out with no ends on every target, NX-OS
    included, in a job that said ``completed``.

    Args:
        current: The interface's scratch.
        words: The line's words after ``tunnel``.

    Returns:
        Whether the line was read.
    """
    statement, rest = words[0].lower(), words[1:]
    if statement == "mode":
        # A later mode line replaces an earlier one, as on the switch;
        # a stanza that states one is not given the default
        # (:func:`_build_canonical_interface`).
        current["tunnel_mode_stated"] = True
        mode = _TUNNEL_MODES.get(tuple(word.lower() for word in rest))
        current["tunnel_type"] = mode or ""
        return mode is not None
    if not rest:
        return False
    if statement == "destination":
        if len(rest) == 1 and (_is_ipv4(rest[0]) or is_a_host_name(rest[0])):
            current["tunnel_destination"] = rest[0]
            return True
        return False
    if statement != "source":
        return False
    if len(rest) == 1 and _is_ipv4(rest[0]):
        current["tunnel_source_address"] = rest[0]
        current["tunnel_source_interface"] = ""
        return True
    name = spaced_port_name(rest[0], rest[1] if len(rest) > 1 else None)
    width = 1 if name == rest[0] else 2
    if (
        width == len(rest)
        and name[0].isalpha()
        and ":" not in name
        and name.lower() != "direct"
    ):
        current["tunnel_source_interface"] = name
        current["tunnel_source_address"] = ""
        return True
    return False


def _unread_tunnel_rows(unread: dict[str, dict[str, None]]) -> list[str]:
    """One row of ``dropped_tier3_sections`` for each kind of ``tunnel``
    line that is not read: the kind, the first few interfaces and how
    many there are, never a value."""
    rows = []
    for label, names in unread.items():
        listed = list(names)
        shown = ", ".join(listed[:_NAMED_IN_A_TUNNEL_ROW])
        if len(listed) > _NAMED_IN_A_TUNNEL_ROW:
            shown += ", ..."
        rows.append(
            f"interface {label}: {len(listed)} interface(s) ({shown}) state "
            "it in a form this parser does not read, so the tunnel is "
            "translated without it"
        )
    return rows


def _lag_sort_key(name: str) -> tuple[int, int, str]:
    """Total-order sort key grouping ``port-channel<N>`` numerically.

    The verbatim *name* is the final tiebreaker so that two case-variants of
    the same channel (e.g. a ``Port-Channel3`` stub and a synthesized
    ``port-channel3``) sort deterministically instead of relying on
    hash-randomized set-iteration order."""
    m = re.match(r"^port-channel(\d+)$", name, re.IGNORECASE)
    return (0, int(m.group(1)), name) if m else (1, 0, name)


def _parse_lags(raw: str) -> list[CanonicalLAG]:
    """Build :class:`CanonicalLAG` records from NX-OS config.

    Two signals, either sufficient (mirrors cisco_iosxe_cli):
      * an ``interface port-channel<N>`` stanza declares the LAG exists;
      * a ``channel-group <N> mode <m>`` line under a physical port
        declares that port a member of ``port-channel<N>``.

    ``interface port-channel<N>.<M>`` is a sub-interface of the LAG, an
    interface and no LAG of its own.

    Mode is the first member's mode (NX-OS ``on`` → canonical
    ``static``); an empty LAG keeps :attr:`CanonicalLAG.mode` default.
    """
    members_by_lag: dict[str, list[str]] = {}
    once = Uniques()
    mode_by_lag: dict[str, str] = {}
    declared: set[str] = set()
    current_iface: str | None = None

    def _note_header(name: str) -> None:
        if name.lower().startswith("port-channel"):
            # Canonicalise stub-header casing to the channel-group-synthesised
            # form (lowercase ``port-channel<N>``) so an upstream-rendered
            # ``interface Port-Channel3`` stub and the ``channel-group 3``
            # member binding collapse to ONE CanonicalLAG instead of two
            # case-differing twins.
            m = re.match(r"^port-channel(\d+)$", name, re.IGNORECASE)
            if m:
                declared.add(f"port-channel{int(m.group(1))}")

    for line in ticked(raw.splitlines()):
        m = _IFACE_RE.match(line)
        if m:
            current_iface = _iface_name(m)
            _note_header(current_iface)
            continue
        if current_iface is None:
            continue
        if line and not line[0].isspace():
            current_iface = None
            m = _IFACE_RE.match(line)
            if m:
                current_iface = _iface_name(m)
                _note_header(current_iface)
            continue
        cgm = _CHANNEL_GROUP_RE.match(line)
        if cgm:
            lag_name = f"port-channel{int(cgm.group(1))}"
            mode = _NXOS_LAG_MODE_MAP.get((cgm.group(2) or "on").lower(), "active")
            members = members_by_lag.setdefault(lag_name, [])
            if current_iface:
                once.add(members, current_iface)
            mode_by_lag.setdefault(lag_name, mode)

    lags: list[CanonicalLAG] = []
    for lag_name in sorted(declared | set(members_by_lag), key=_lag_sort_key):
        lag = CanonicalLAG(
            name=lag_name, members=list(members_by_lag.get(lag_name, [])),
        )
        if lag_name in mode_by_lag:
            lag.mode = mode_by_lag[lag_name]
        lags.append(lag)
    return lags


def _parse_vlans(raw: str) -> list[CanonicalVlan]:
    """Extract VLAN definitions from NX-OS config text.

    NX-OS declares VLANs two ways, often both in one config:

    1. A bare id-list line: ``vlan 1,10,2000`` / ``vlan 10-20`` (declares
       the VLANs exist; no per-VLAN body).
    2. A single-id stanza with a name: ``vlan 10 / name PROD``.

    Both feed the same :class:`CanonicalVlan` set, de-duplicated by id.
    A named single-id stanza wins the ``name`` for its id.
    """
    vlans_by_id: dict[int, CanonicalVlan] = {}
    order: list[int] = []

    def _touch(vid: int) -> CanonicalVlan:
        v = vlans_by_id.get(vid)
        if v is None:
            v = CanonicalVlan(id=vid, name="")
            vlans_by_id[vid] = v
            order.append(vid)
        return v

    lines = raw.splitlines()
    current_id: int | None = None

    for line in ticked(lines):
        tm = _VLAN_TOP_RE.match(line)
        if tm:
            ids = _parse_vlan_list(tm.group(1))
            for vid in ids:
                if 1 <= vid <= 4094:
                    _touch(vid)
            # A single-id ``vlan N`` line opens a stanza whose indented
            # ``name`` sub-command (if any) applies to N.
            current_id = ids[0] if len(ids) == 1 else None
            continue

        if current_id is not None:
            nm = _VLAN_NAME_RE.match(line)
            if nm:
                _touch(current_id).name = nm.group(1).strip()
                continue
            # Any non-indented line closes the stanza.
            if line and not line[0].isspace():
                current_id = None

    return [vlans_by_id[vid] for vid in order]


def _synthesize_vlans_from_svis(intent: CanonicalIntent) -> None:
    """Derive VLAN records from ``interface Vlan<N>`` SVIs.

    Mirrors ``cisco_iosxe_cli._synthesize_vlans_from_svis``: an SVI whose
    VLAN has no top-level ``vlan`` stanza still implies the VLAN exists
    (and carries its L3 config), so create / merge a record.
    """
    existing_by_id: dict[int, CanonicalVlan] = {v.id: v for v in intent.vlans}
    once = Uniques()
    for iface in intent.interfaces:
        m = _SVI_NAME_RE.match(iface.name)
        if not m:
            continue
        vid = int(m.group(1))
        if not (1 <= vid <= 4094):
            continue
        existing = existing_by_id.get(vid)
        if existing is None:
            synthesised = CanonicalVlan(
                id=vid,
                name=iface.description,
                ipv4_addresses=list(iface.ipv4_addresses),
            )
            intent.vlans.append(synthesised)
            existing_by_id[vid] = synthesised
            continue
        for addr in iface.ipv4_addresses:
            once.add(existing.ipv4_addresses, addr, address_key)


def _make_static_route(
    dest_ip: str,
    prefix: str,
    gw_or_iface: str,
    metric_str: str | None,
    vrf: str = "",
    second_hop: str | None = None,
) -> CanonicalStaticRoute:
    """Build a :class:`CanonicalStaticRoute` from matched NX-OS tokens.

    Shared by the default-VRF top-level scan (:func:`_parse_static_routes`)
    and the per-VRF harvest inside ``vrf context`` blocks
    (:func:`_parse_routing_instances`).  A next-hop that parses as an
    IPv4 address becomes ``gateway``; otherwise it's an egress
    ``interface`` (directly-attached next-hop).  In the two-token
    ``ip route <dest> <iface> <gateway>`` form ``second_hop`` carries the
    trailing dotted-quad gateway and ``gw_or_iface`` is the egress interface
    (HEAD-review L1-9).  The trailing integer (if any) is the route
    preference / administrative distance → ``metric``.
    """
    metric = int(metric_str) if metric_str else 0
    gateway = ""
    iface = ""
    if second_hop:
        iface = gw_or_iface
        gateway = second_hop
    else:
        try:
            ipaddress.IPv4Address(gw_or_iface)
            gateway = gw_or_iface
        except ipaddress.AddressValueError:
            iface = gw_or_iface
    return CanonicalStaticRoute(
        destination=f"{dest_ip}/{prefix}",
        gateway=gateway,
        interface=iface,
        metric=metric,
        vrf=vrf,
    )


def _make_static_route_v6(
    dest: str,
    gw_or_iface: str,
    metric_str: str | None,
    vrf: str = "",
    second_hop: str | None = None,
) -> CanonicalStaticRoute:
    """Build a :class:`CanonicalStaticRoute` from matched ``ipv6 route``
    tokens.  ``dest`` is already ``<prefix>/<len>`` form; a next-hop that
    parses as an IPv6 address becomes ``gateway``, otherwise an egress
    ``interface`` (directly-attached next-hop).  In the two-token
    ``ipv6 route <dest> <iface> <gateway>`` form ``second_hop`` carries the
    trailing IPv6 gateway and ``gw_or_iface`` is the egress interface
    (HEAD-review L1-9)."""
    metric = int(metric_str) if metric_str else 0
    gateway = ""
    iface = ""
    if second_hop:
        iface = gw_or_iface
        gateway = second_hop
    else:
        try:
            ipaddress.IPv6Address(gw_or_iface)
            gateway = gw_or_iface
        except ipaddress.AddressValueError:
            iface = gw_or_iface
    return CanonicalStaticRoute(
        destination=dest,
        gateway=gateway,
        interface=iface,
        metric=metric,
        vrf=vrf,
    )


#: The words of an NX-OS route line whose value follows them: a value
#: spelled ``vrf`` is no VRF keyword.
_ROUTE_WORDS_WITH_A_VALUE = frozenset({"name", "tag", "track"})


def _without_next_hop_vrf(line: str, own: str) -> tuple[str, bool]:
    """*line* without the ``vrf <name>`` of its next hop, and whether
    that VRF is another than *own*.

    NX-OS writes ``ip route <prefix> {<next hop> | <interface>
    [<next hop>]} [name <n>] [tag <t>] [<preference>] [track <n>]
    [vrf <name>]``, the VRF being "the VRF for the next hop, if it is
    different from the present VRF" (Cisco, Nexus 9000 "Configuring
    Static Routing"); the 9.3 command reference writes it right after
    the next hop.  Read past, the words were lost and the route was
    written as a route to a next hop of its own VRF, and a preference
    after them was lost with them.  A route whose next hop is in
    another VRF is one the tree has no form for; a ``vrf`` that names
    the route's own VRF is taken out, and the line read without it.

    Args:
        line: An ``ip route`` or ``ipv6 route`` line, at the top level
            or in a ``vrf context``.
        own: The VRF the route is in (``default`` at the top level).

    Returns:
        ``(line, elsewhere)``: the line, without its next hop's VRF
        where that is *own*; and whether the next hop is in another
        VRF.
    """
    words = line.split()
    at = 3
    while at < len(words) - 1:
        word = words[at].lower()
        if word in _ROUTE_WORDS_WITH_A_VALUE:
            at += 2
        elif word == "vrf":
            if words[at + 1] != own:
                return line, True
            indent = line[: len(line) - len(line.lstrip())]
            return indent + " ".join(words[:at] + words[at + 2:]), False
        else:
            at += 1
    return line, False


def _parse_static_routes(raw: str) -> tuple[list[CanonicalStaticRoute], int]:
    """Extract top-level ``ip route`` lines (default VRF) from NX-OS text.

    NX-OS form: ``ip route <dest>/<prefix> <gw> [<pref>]``.  The trailing
    integer (if present) is the route preference / administrative
    distance and maps to :attr:`CanonicalStaticRoute.metric`.

    Per-VRF static routes (indented inside a ``vrf context`` block) do
    NOT match the top-level ``^ip route`` anchor — they are harvested by
    :func:`_parse_routing_instances` (Phase 3) onto
    ``CanonicalStaticRoute.vrf`` and merged into the route list by the
    caller.

    Returns:
        ``(routes, elsewhere)``: the routes, and how many were left out
        because their next hop is in another VRF
        (:func:`_without_next_hop_vrf`).
    """
    routes: list[CanonicalStaticRoute] = []
    elsewhere = 0
    for line in ticked(raw.splitlines()):
        if _STATIC_ROUTE_V6_RE.match(line) or _STATIC_ROUTE_RE.match(line):
            line, away = _without_next_hop_vrf(line, "default")
            if away:
                elsewhere += 1
                continue
        m6 = _STATIC_ROUTE_V6_RE.match(line)
        if m6:
            routes.append(_make_static_route_v6(
                m6.group(1), m6.group(2), m6.group(4),
                second_hop=m6.group(3),
            ))
            continue
        m = _STATIC_ROUTE_RE.match(line)
        if not m:
            continue
        routes.append(_make_static_route(
            m.group(1), m.group(2), m.group(3), m.group(5),
            second_hop=m.group(4),
        ))
    return routes, elsewhere


def _parse_vxlan(raw: str) -> tuple[list[CanonicalVxlan], list[str]]:
    """Build :class:`CanonicalVxlan` records from NX-OS VXLAN grammar.

    The L2 VLAN↔VNI bindings come from ``vlan <N> / vn-segment <vni>``;
    the switch-level VTEP source comes from ``interface nve1 /
    source-interface <X>`` and broadcasts onto every record (per the
    CanonicalVxlan per-switch convention).  L3VNIs (``vrf context X /
    vni N``) are NOT L2 records — they live on
    :attr:`CanonicalRoutingInstance.l3_vni` (harvested by
    :func:`_parse_routing_instances`).  The ``interface nve1`` ``member
    vni N`` lines carry the L2 overlay multicast group (``mcast-group``),
    harvested onto :attr:`CanonicalVxlan.mcast_group` in either the inline
    (``member vni N mcast-group X``) or the own-sub-line form.  Static
    head-end replication (``member vni N / ingress-replication protocol
    static / peer-ip X``) is harvested onto :attr:`CanonicalVxlan.flood_list`
    (the multicast alternative).  A line may name a run of VNIs
    (``member vni 5001-5008``), and what it says is each one's.  A
    ``global mcast-group X L2`` line is the group of each member VNI
    that states neither.  A VNI whose way is not stated, or stated in a
    form that is not read, has neither and is marked so
    (``_replication_unknown``): no group and no flood list is head-end
    replication, and the renderers that state it would state what the
    source does not.  The ``suppress-arp`` sub-flag remains
    parse-discard (declared lossy).

    Returns:
        The records, one a VLAN with a VNI; and a row where a line that
        says how a VNI replicates is in a form that is not read.
    """
    # Pass 1: vlan_id → vni from ``vlan N / vn-segment <vni>``.
    vn_by_vlan: dict[int, int] = {}
    current_id: int | None = None
    for line in ticked(raw.splitlines()):
        tm = _VLAN_TOP_RE.match(line)
        if tm:
            # Only whether the line opens a stanza of ONE VLAN: the
            # list is expanded, and counted, where the VLANs are read
            # (``_parse_vlans``).  Expanded here as well, ``vlan
            # 2-2502`` was charged as 5,002 ids.
            current_id = sole_vlan_id(tm.group(1))
            continue
        if current_id is not None:
            sm = _VN_SEGMENT_RE.match(line)
            if sm:
                vn_by_vlan[current_id] = int(sm.group(1))
                continue
            if line and not line[0].isspace():
                current_id = None

    # Pass 2: the VTEP's source interface, and how each L2 member VNI
    # replicates broadcast, from ``interface nve1``.
    nve = _read_nve(raw)
    how = nve.replication(sorted(set(vn_by_vlan.values())))
    records = []
    for vid, vni in sorted(vn_by_vlan.items()):
        said = how[vni]
        record = CanonicalVxlan(
            vlan_id=vid,
            vni=vni,
            source_interface=nve.source_interface,
            mcast_group=said.group,
            flood_list=list(said.peers),
        )
        record._replication_unknown = said.unknown
        records.append(record)
    return records, nve.rows()


def _read_nve(raw: str) -> Vtep:
    """Read the lines of ``interface nve1``, by member line.

    Args:
        raw: The config text.

    Returns:
        What it states; a member of a VRF (``associate-vrf``) in none
        of it, since the L3 VNI is read from ``vrf context``.
    """
    nve = Vtep()
    in_nve = False
    current: Replication | None = None
    for line in ticked(raw.splitlines()):
        im = _IFACE_RE.match(line)
        if im:
            in_nve = _iface_name(im).lower().startswith("nve")
            current = None
            continue
        if line and not line[0].isspace():
            in_nve = False
            current = None
            continue
        if not in_nve:
            continue
        sm = _NVE_SOURCE_IF_RE.match(line)
        if sm:
            nve.source_interface = sm.group(1)
            continue
        gm = _NVE_GLOBAL_MCAST_RE.match(line)
        if gm:
            nve.every.group = gm.group(1)
            continue
        if _NVE_GLOBAL_INGRESS_RE.match(line):
            nve.every.head_end = True
            continue
        if _NVE_ANY_MEMBER_RE.match(line):
            current = _member_line(nve, line)
            continue
        if current is None:
            continue
        if _NVE_MCAST_RE.match(line):
            _group_of(nve, current, line.strip())
        elif _NVE_INGRESS_RE.match(line):
            current.head_end = True
        else:
            pm = _NVE_PEER_IP_RE.match(line)
            if pm:
                # Static head-end replication: one peer of the list.
                current.peers.append(pm.group(1))
    return nve


def _member_line(nve: Vtep, line: str) -> Replication | None:
    """Enter one ``member vni`` line in *nve*.

    Args:
        nve: What the stanza states so far; changed in place.
        line: The line.

    Returns:
        Where the lines under it go, or ``None`` for an L3 VNI's line
        and for one whose numbers are not read.
    """
    if _NVE_ASSOCIATE_VRF_RE.search(line):
        return None
    mm = _NVE_MEMBER_VNI_RE.match(line)
    if mm is None:
        nve.numbers_not_read()
        return None
    said = nve.member(mm.group(1), mm.group(2))
    if mm.group(3):
        _group_of(nve, said, mm.group(3))
    return said


def _group_of(nve: Vtep, said: Replication, text: str) -> None:
    """Read ``mcast-group <group>`` into *said*; any other text is a
    form with no reading, counted in *nve*."""
    gm = _NVE_INLINE_MCAST_RE.match(text)
    if gm:
        said.group = gm.group(1)
    else:
        nve.not_read(said)


#: ``snmp-server user <name> use-ipv4acl <acl> [use-ipv6acl <acl>]`` (or
#: ``use-acl``): a line of its own that names the hosts a user is
#: answered from (Cisco, Nexus 9000 System Management Configuration
#: Guide, "Filtering SNMP Requests", as its text is indexed).
_SNMP_V3_USER_ACL_RE = re.compile(
    r"^snmp-server[^\S\n]+user[^\S\n]+(\S+)[^\S\n]+"
    r"(use-(?:ipv4acl|ipv6acl|acl)[^\S\n]+\S[^\n]*)",
    re.IGNORECASE | re.MULTILINE,
)

#: ``[no] snmp-server protocol enable``: SNMP is on until the ``no`` form
#: (the same guide, "Disabling SNMP").
_SNMP_PROTOCOL_RE = re.compile(
    r"^(no[^\S\n]+)?snmp-server[^\S\n]+protocol[^\S\n]+enable[^\S\n]*$",
    re.IGNORECASE | re.MULTILINE,
)


def _what_is_not_answered(raw: str, snmp: CanonicalSNMP) -> list[str]:
    """Take out of *snmp*, in place, the users an ACL limits
    (:data:`_SNMP_V3_USER_ACL_RE`) and everything where SNMP is switched
    off (:data:`_SNMP_PROTOCOL_RE`; the last such line holds), and give
    the rows."""
    limited: set[str] = set()
    # A user's IPv4 and IPv6 lists may stand on two lines; no page found
    # says that the second takes the first back, so each is named.
    lists: dict[str, None] = {}
    for m in ticked(_SNMP_V3_USER_ACL_RE.finditer(raw)):
        limited.add(m.group(1))
        lists.setdefault(held_by(m.group(2).split()))
    rows = users_left_out(
        snmp, limited, "snmp-server user",
        "answered only to the hosts of an ACL (snmp-server user <name> "
        f"{a_few_named([name for name in lists if name]) or 'use-ipv4acl'}), "
        "which the tree has no form for",
    )
    off = False
    for m in ticked(_SNMP_PROTOCOL_RE.finditer(raw)):
        off = bool(m.group(1))
    if off:
        rows += agent_off(
            snmp, "SNMP is switched off on the source (no snmp-server protocol enable)",
        )
    return rows


def _parse_snmp(raw: str) -> tuple[CanonicalSNMP | None, list[str]]:
    """Extract SNMP config from NX-OS text (v2c communities + v3 USM).

    Mirrors cisco_iosxe_cli conventions: privacy cipher normalised to
    the canonical short form, opaque keys preserved verbatim, location
    / contact quote-stripped.  The ``engineID`` (NX-OS colon-decimal) is
    preserved verbatim for the same-vendor round-trip; it is declared
    lossy cross-vendor.  Every ``snmp-server community`` line is read,
    one record a string; a community that a line of its own restricts
    to an ACL, or gives a group other than the two roles, is left out,
    and counted in a row (:class:`.._helpers.Communities`).  So is a
    user a line of its own restricts to an ACL, and all of it where SNMP
    is switched off (:func:`_what_is_not_answered`).

    Returns:
        The SNMP record, or ``None`` when no ``snmp-server`` lines are
        present so the tree doesn't carry an empty stub; and the rows
        for what is left out.
    """
    communities = Communities(default=False)
    for m in ticked(_SNMP_COMMUNITY_RE.finditer(raw)):
        words = m.group(2).split()
        access, why = community_access(words, _COMMUNITY_RO, _COMMUNITY_RW)
        communities.state(m.group(1), access, why, by=held_by(words))
    rows = communities.rows("snmp-server community")
    read = communities.read()
    location_m = _SNMP_LOCATION_RE.search(raw)
    contact_m = _SNMP_CONTACT_RE.search(raw)
    moved = _hosts_sent_elsewhere(raw)
    hosts = [
        host for host in (
            host_line_trap_host(address, rest, default_vrf=_DEFAULT_VRF)
            for address, rest in ticked(_SNMP_HOST_RE.findall(raw))
            if address not in moved
        )
        if host is not None
    ]
    v3_matches = list(_SNMP_V3_USER_RE.finditer(raw))
    if not (read or location_m or contact_m or hosts or v3_matches):
        return None, rows
    snmp = CanonicalSNMP(communities=read)
    if location_m:
        snmp.location = location_m.group(1).strip().strip('"')
    if contact_m:
        snmp.contact = contact_m.group(1).strip().strip('"')
    # Each host with the community its line sends it, or the v3 user
    # it is sent notifications as.
    snmp.trap_hosts = hosts
    from ..._usm_keys import LOCALISED, PLAINTEXT  # lazy: policy module
    for m in v3_matches:
        name, group, auth_p, auth_pw, priv_p, priv_pw, marker, eng = m.groups()
        # The trailing keyword is the agent's CLAIM about its own value:
        # present, the digest is already localised against THIS engine ID;
        # absent, the value is a passphrase the Nexus localises on commit.
        # Record which was read -- re-deriving it from the value's shape is
        # the fail-open #460 closed, and three committed captures carry the
        # keyword over a sanitised, word-like value.
        kind = LOCALISED if marker else PLAINTEXT
        snmp.v3_users.append(CanonicalSNMPv3User(
            name=name,
            group=group or "",
            group_access=_V3_ROLE_ACCESS.get(group or "", ""),
            # ``sha-256`` is SHA-256, as ``aes-128`` is AES-128.
            auth_protocol=(auth_p or "").lower().replace("-", ""),
            auth_passphrase=auth_pw or "",
            auth_kind=kind,
            priv_protocol=_normalise_priv_proto(priv_p),
            priv_passphrase=priv_pw or "",
            priv_kind=kind,
            engine_id=eng or "",
        ))
    rows += _what_is_not_answered(raw, snmp)
    return (None if says_nothing(snmp) else snmp), rows


def _parse_local_users(raw: str) -> list[CanonicalLocalUser]:
    """Extract ``username <name> password <type> <hash> role <role>``.

    NX-OS uses a named ``role`` rather than a numeric privilege; we map
    ``network-admin`` / ``vdc-admin`` -> 15 and everything else -> 1
    (lossy — cross-vendor renderers expecting numeric privilege
    round-trip non-admin roles as 1).  The hash is preserved with its
    type-digit prefix (``5 $5$...``) so a same-vendor round-trip
    reconstructs the line; type 0 (the plaintext marker) is stored bare,
    mirroring cisco_iosxe_cli to avoid the ``password 0 0 X``
    double-prefix bug.
    """
    users: list[CanonicalLocalUser] = []
    seen: set[str] = set()
    for line in ticked(raw.splitlines()):
        m = _USERNAME_RE.match(line)
        if not m:
            continue
        name = m.group(1)
        if name in seen:
            continue
        seen.add(name)
        hash_type = m.group(2)
        payload = m.group(3)
        role = m.group(4)
        if hash_type and hash_type != "0":
            hashed = f"{hash_type} {payload}"
        else:
            hashed = payload
        users.append(CanonicalLocalUser(
            name=name,
            privilege_level=15 if role.lower() in _NXOS_ADMIN_ROLES else 1,
            hashed_password=hashed,
            role=role,
        ))
    return users
