"""
Parse path for Dell SmartFabric OS10 (``show running-configuration`` form).

Public functions: :func:`parse_intent` — raw text in,
:class:`CanonicalIntent` out, for OS10 10.5.x on the S-series
(S3048-ON / S4100 / S5200 / S5232F) and Z-series; and
:func:`without_banner_bodies` — the text with every line of each banner
emptied, which every reader of the parse is given (the codec's Tier-3
rows among them; the probe reads the text as it came).

Note: probe lives in :mod:`.codec`; this module assumes the input has
already been classified as Dell OS10 CLI.

Phase 1 surface (see ``docs/vendor-research/dell_os10/30-codec-plan.md``
§ 8): hostname, ``! Version`` banner, interfaces (description / admin
state / mtu / IPv4 + IPv6 CIDR / ``ip vrf forwarding`` / L2 switchport /
``channel-group``), VLANs (SVI-derived + switchport projection), LAGs,
top-level VRF declarations, and static routes; SNMP (communities,
location, contact, trap hosts, v3 users), local users, VRRP groups
and the management plane (``ip domain-name``, ``ip name-server``,
``ntp server`` and ``logging server``, each in its bare form: see
:func:`_parse_management_plane`) were added after it.  A line in
column 0 that none of these readers
takes is a row of ``dropped_tier3_sections``
(:func:`_rows_for_what_no_reader_takes`).

Grammar notes — every one of these was MEASURED across the 14 OS10
captures held OUT-OF-TREE at ``local/dell-os10/configs/`` (gitignored —
they carry real password hashes), not inferred from another vendor:

* **``interface breakout`` and ``interface range`` are not interfaces.**
  Both sit at column 0 and begin with the word ``interface``
  (``interface breakout 1/1/1 map 100g-1x`` ×148, ``interface range
  ethernet1/1/1-1/1/12`` ×10).  A naive ``^interface\\s+(\\S+)`` header
  anchor creates phantom interfaces named ``breakout`` / ``range`` and
  absorbs the real config that follows.  A header that names no ONE
  interface -- a keyword, a range or a list where a name goes, words
  that are no one name -- has its stanza taken out before any reader
  sees it, and its header line is a section row of
  ``dropped_tier3_sections`` (:func:`_without_headers_of_no_one_interface`);
  up to 0.7.7 such a stanza was in no record and no row.  Every
  ``interface breakout`` line is one row between them, the label the
  Tier-3 detector gives them.  An ``interface range`` of Ethernet ports
  configures each port it names, and is written out first as a stanza
  for each port (:func:`_ranges_written_out`); up to 0.8.2 it was taken
  out with a row, and the ports it named, their VLANs and their LAG
  were in no output.  Two of the ``interface range`` lines are
  written with a space in front, after a ``!``; such a header is read
  as one at column 0 (:func:`_range_header_at_column_0`).

* **An indented ``!`` does NOT close a stanza.**  Device dumps separate
  an SVI's L3 block from its VRRP block with a one-space ``!``::

      interface vlan101
       ip address 172.22.56.2/27
       !
       vrrp-group 11
        priority 150
      !

  A rule that closed the stanza on ``line.strip() == "!"`` would close
  it at the INDENTED separator and silently drop everything after it
  (the shared :func:`..._scanner._default_terminator` once did).  This
  module passes a column-0-only terminator of its own (same rule
  ``cisco_nxos`` uses).

* **Interface keyword case and spacing are not stable.**  The SVI header
  appears as ``interface vlan700`` ×161 (device output), ``interface Vlan
  700`` ×28 and ``interface vlan 700`` ×24 (operator-authored).  Parse
  accepts all three and normalises to the device form ``vlan700`` so one
  VLAN cannot enter the canonical tree under two names.  Any other type
  and its number written apart are one name too, in lower case: Dell
  types ``OS10(config)# interface ethernet 1/1/14`` and the prompt
  names ``eth1/1/14`` (Dell KB 000201923), so ``interface ethernet
  1/1/14`` is ``ethernet1/1/14``, as the switch prints it.  Up to 0.7.7
  such a stanza was in no record and no row.

* **``switchport access vlan`` on a TRUNK port is the native VLAN**, not
  an access VLAN — the same semantic as Cisco's ``switchport trunk
  native vlan``, spelled differently.  Both real trunk examples carry it
  (``port-channel100``: ``mode trunk`` + ``access vlan 1`` + ``trunk
  allowed vlan 32,34,47,461``).  The raw value is stashed on the scratch
  and resolved in :func:`_build_canonical_interface` once the stanza has
  closed, so the mapping does not depend on line ORDER within the
  stanza.  OS10 emits no ``switchport trunk native vlan`` line at all
  (measured: 0 occurrences), so this is the only route to a native VLAN.

* **A trunk's allowed list holds its access VLAN.**  The allowed line
  of OS10 names TAGGED VLANs and the access line states the untagged
  one beside it (``BESIDE_THE_LIST`` in ``NATIVE_VLAN_AND_THE_LIST``,
  :mod:`.._helpers`), while in the tree a trunk's list is everything
  the port carries and a native VLAN outside it is not carried.  So
  the access VLAN is added to the list the allowed line states
  (:func:`.._helpers.trunk_list_read`): ``access vlan 1`` beside
  ``trunk allowed vlan 32,34`` is native 1 and the list ``1,32,34``,
  and a trunk with an access line and no allowed line is the list of
  that one VLAN.  ``no switchport access vlan`` takes back an access
  VLAN stated above it in the stanza, and the trunk then has no
  native VLAN.

* **``management route`` is not ``ip route``.**  It outnumbers ``ip
  route`` 8:2 in the corpus and installs a default into the management
  VRF only.  Parsing it as a global static route would put a
  management-only default into the global RIB.  It is harvested onto
  ``CanonicalStaticRoute.vrf="management"`` — OS10's own name for that
  VRF — which preserves the operator's intent without polluting the
  global table.

* **OS10 declares no top-level ``vlan <id>`` stanza.**  Unlike NX-OS /
  Arista there is no ``vlan 10 / name PROD`` form and no ``tagged`` /
  ``untagged`` member lines (measured: 0 of each).  VLANs are implied by
  ``interface vlan<N>`` SVIs and by per-port switchport membership, so
  :func:`_synthesize_vlans_from_svis` plus the shared switchport
  projection are the ONLY sources of ``intent.vlans``.

* ``no ip address`` / ``no ip address dhcp`` are negations, not
  addresses.  The address regexes require a literal ``/<prefix>`` so
  none of them match.  ``ip address dhcp`` is the interface's DHCP
  client (``dhcp_client``), ``ipv6 address autoconfig`` (×10) and
  ``ipv6 address dhcp`` its IPv6 one (``dhcp_client_v6``,
  :mod:`.._ipv6_clients`).

* **A sub-interface's tag is read where the text states one.**  Dell's
  OS10 user guides document no sub-interface (the interface types they
  list are Ethernet, Fibre Channel, management, VLAN, loopback,
  port-channel, GRE tunnel and null), and no capture has one: whether
  the switch takes one is NOT established.  A pasted text can hold one
  all the same (``interface ethernet1/1/1.54`` with ``encapsulation
  dot1q 300``), and read with no tag it went after its port onto
  another vendor as an interface of no VLAN, and between two OS10
  configs the tag was lost with nothing said.  So the tag is read whole
  (one VLAN id, 1 to 4094, and nothing after it), as the AOS-CX parser
  reads one, under a name ``<port>.<n>`` whose port is a port, a
  breakout lane or a LAG (:func:`_is_a_sub_interface`); a statement not
  read whole takes its stanza out with a row
  (:func:`.._helpers.without_unread_tags`).  The renderer writes no tag
  -- the capability matrix declares ``dot1q-vlan`` unsupported -- so a
  job onto OS10 lists the tag in its validation report.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from bisect import bisect_left
from collections.abc import Callable

from ..._tier3_detection import (
    IN_NO_STANZA_RUNS_SHOWN,
    in_no_stanza_row,
    is_a_dellos10_section_line,
    left_out_rows,
    row_that_holds_the_job,
    unread_top_level_rows,
)
from ..._time_zones import offset_zone, unread_zone_row, zone_name
from ...canonical.intent import (
    DISCARD_HOP,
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
    CanonicalVRRPGroup,
    is_discard_hop,
)
from ...limits import charge, distinct, ticked
from .._address_lines import AddressLines
from .._helpers import (
    Communities,
    TrunksByName,
    Uniques,
    UpOrDown,
    _is_link_local_v6,
    _mask_to_prefix,
    a_tag,
    address_key,
    community_access,
    held_by,
    host_line_trap_host,
    keyword_stanza_rows,
    mtu_read,
    one_interface_named,
    rows_of_kept_switchport_lines,
    server_elsewhere_rows,
    spaced_port_name,
    trunk_list_read,
    v3_groups_of,
    without_stanzas_of_no_one_interface,
    without_unread_tags,
)
from .._hsrp import Unread, group_number
from .._input_shape import detect_input_shape
from .._one_interface import one_interface, rows_of_headers
from .._route_words import states_a_route, unread_routes_row, vrf_of_a_route
from .._scanner import Body, first_flat_stanza, scan_stanzas, without_text_bodies
from ..base import ParseError
from . import port_names as _port_names

logger = logging.getLogger(__name__)

_VENDOR = "dell_os10"

# ---------------------------------------------------------------------------
# Top-level globals
# ---------------------------------------------------------------------------

_HOSTNAME_RE = re.compile(r"^hostname[^\S\n]+(\S+)", re.IGNORECASE | re.MULTILINE)
#: ``userrole <name> inherit <role>`` in column 0: a role the config
#: defines.
#: Names only: the stanza is a Tier-3 row as before, and what the
#: role grants is not read (``CanonicalIntent.roles_defined``).
_USERROLE_RE = re.compile(r"^userrole[^\S\n]+(\S+)", re.MULTILINE)
#: A ``clock timezone`` line, whatever follows the command
#: (:func:`_time_zone_of`).  ``match`` on one line, ``finditer`` over the
#: text.
_CLOCK_TIMEZONE_RE = re.compile(
    r"^clock[^\S\n]+timezone(?=[^\S\n]|$)([^\n]*)$", re.MULTILINE,
)
#: ``! Version 10.5.1.0`` — the first line of a device dump.  Operator-authored
#: configs carry no banner and yield an empty ``source_version``.
_VERSION_RE = re.compile(r"^![^\S\n]*Version[^\S\n]+(\S+)[^\S\n]*$", re.IGNORECASE | re.MULTILINE)

#: ``ip vrf <name>`` at column 0 declares a VRF.  ``ip vrf default`` is the
#: global RIB stated explicitly (an OS10 tell, ×8) and is NOT a VRF record;
#: ``ip vrf forwarding`` is the per-interface bind and must not match here.
_VRF_DECL_RE = re.compile(
    r"^ip[^\S\n]+vrf[^\S\n]+(?!forwarding\b|default[^\S\n]*$)(\S+)[^\S\n]*$",
    re.IGNORECASE | re.MULTILINE,
)

# ---------------------------------------------------------------------------
# Interface stanza
# ---------------------------------------------------------------------------

#: Interface header.  Two guards, both load-bearing:
#:
#:   1. the negative lookahead rejects ``breakout`` / ``range``, which are
#:      column-0 ``interface ...`` commands that declare no interface;
#:   2. the trailing ``\s*$`` requires the header to END after the name (or
#:      after a second word that begins with a digit), so any other
#:      multi-token ``interface <verb> ...`` form fails closed instead of
#:      becoming a phantom port.
#:
#: Group 2 captures the number of a type written apart from it
#: (``interface Vlan 700``, ``interface ethernet 1/1/14``); it is
#: ``None`` for the device form.  A header the readers are given
#: names one interface: every other has had its stanza taken out
#: (:func:`_without_headers_of_no_one_interface`).
_IFACE_RE = re.compile(
    r"^interface\s+(?!breakout\b|range\b)(\S+)(?:\s+(\d\S*))?\s*$",
    re.IGNORECASE,
)

#: Splits a single-token SVI name (``vlan700``) so the keyword's case can be
#: normalised without disturbing the index.
_SVI_SPLIT_RE = re.compile(r"^vlan(\d+)$", re.IGNORECASE)
#: Matches an already-normalised SVI name, for VLAN synthesis.
_SVI_NAME_RE = re.compile(r"^vlan(\d+)$")

# ``(\S.*)`` rather than ``(.+)`` keeps the ``\s+`` separator and the value
# from both matching the same run of spaces — the polynomial-ReDoS overlap
# CodeQL flags (py/polynomial-redos).  Consumers ``.strip()`` the group, so
# requiring a non-space first character is behaviour-identical.
_DESC_RE = re.compile(r"^\s+description\s+(\S.*)$", re.IGNORECASE)
_SHUTDOWN_RE = re.compile(r"^\s+shutdown\s*$", re.IGNORECASE)
_NO_SHUTDOWN_RE = re.compile(r"^\s+no\s+shutdown\s*$", re.IGNORECASE)
_MTU_RE = re.compile(r"^\s+mtu\s+(\d+)\s*$", re.IGNORECASE)
#: ``ip address 10.0.0.122/24`` — CIDR, like NX-OS / Arista.  The leading
#: ``\s+`` means ``no ip address`` (negation) can never match.  What is
#: after the address is read by its words (:func:`_on_an_address_line`).
_IP_CIDR_RE = re.compile(
    r"^\s+ip\s+address\s+(\d+\.\d+\.\d+\.\d+)/(\d+)(?!\S)",
    re.IGNORECASE,
)
#: ``ip address dhcp``: the interface takes its IPv4 address from a
#: DHCP server (``CanonicalInterface.dhcp_client``; Dell's OS10 guide
#: gives it in INTERFACE mode, from 10.3.0E).  Up to 0.8.2 the line
#: was not read, and the interface came out with no address in a job
#: that said nothing.  ``no ip address dhcp`` begins with ``no``.
_IP_DHCP_RE = re.compile(
    r"^[^\S\n]+ip[^\S\n]+address[^\S\n]+dhcp[^\S\n]*$", re.IGNORECASE,
)
#: ``ipv6 address 2001:db8::1/64``.  The mandatory ``/<len>`` excludes
#: ``ipv6 address autoconfig``, which :mod:`.._ipv6_clients` reads.
#: What is after the address is read by its words.
_IPV6_CIDR_RE = re.compile(
    r"^\s+ipv6\s+address\s+([^\s/]+)/(\d+)(?!\S)",
    re.IGNORECASE,
)
_VRF_FORWARDING_RE = re.compile(
    r"^\s+ip\s+vrf\s+forwarding\s+(\S+)\s*$", re.IGNORECASE,
)
_SWITCHPORT_MODE_RE = re.compile(
    r"^\s+switchport\s+mode\s+(access|trunk)\s*$", re.IGNORECASE,
)
_SWITCHPORT_ACCESS_RE = re.compile(
    r"^\s+switchport\s+access\s+vlan\s+(\d+)\s*$", re.IGNORECASE,
)
#: ``no switchport access vlan``: the port's access VLAN is taken
#: back.  The line carries no id.
_NO_SWITCHPORT_ACCESS_RE = re.compile(
    r"^\s+no\s+switchport\s+access\s+vlan\s*$", re.IGNORECASE,
)
_SWITCHPORT_TRUNK_ALLOWED_RE = re.compile(
    r"^\s+switchport\s+trunk\s+allowed\s+vlan\s+(\S.*)$", re.IGNORECASE,
)
_CHANNEL_GROUP_RE = re.compile(
    r"^\s+channel-group\s+(\d+)\s+mode\s+(\S+)", re.IGNORECASE,
)
# ── VRRP (Phase 3b) ──
# OS10 runs REAL VRRP, so no HSRP normalisation is needed — unlike the
# NX-OS codec, whose every FHRP group becomes an `hsrp` block.  The group
# is a nested block inside an L3 interface::
#
#     interface vlan101
#      ip address 172.22.56.2/27
#      !                              <- INDENTED separator, not a terminator
#      vrrp-group 11
#       priority 150
#       virtual-address 172.22.56.1
#       no preempt
#
#: ``vrrp-group <1-255>`` opens a group.  Sub-command indent is NOT stable
#: (``virtual-address`` is printed both deeper than the ``vrrp-group``
#: line and at its own indent across the corpus), so the block is tracked
#: by state in the scratch: a line that begins with one of these words is
#: the open group's at any depth, a line of any other word that is
#: indented deeper than the ``vrrp-group`` line is the group's too, and
#: any other line closes it (:func:`_on_vrrp_line`).  The words are those
#: of Dell's OS10 user guide for the INTERFACE-VRRP mode, and are compared
#: whole:
#: ``priority-flow-control mode on`` is on 24 ordinary data ports of the
#: corpus.  A guide's example types ``authentication simple-text``, its
#: command page ``authentication-type simple-text``.
_VRRP_STATEMENTS = frozenset({
    "advertise-interval", "authentication", "authentication-type",
    "preempt", "priority", "track", "virtual-address",
})

#: ``vrrp version``, in column 0: the VRRP version of the whole switch,
#: not of a group (``docs/vendor-research/dell_os10/10-grammar.md`` §7).
#: A line of it is read (:data:`_TOP_LEVEL_READERS`); the version it
#: states, 2 or 3 (:data:`_VRRP_VERSION_VALUE_RE`), is held on each VRRP
#: group of the config, and where no group holds it a row says so
#: (:func:`_vrrp_version_held`).
_VRRP_VERSION_RE = re.compile(r"^vrrp[^\S\n]+version\b", re.MULTILINE)
_VRRP_VERSION_VALUE_RE = re.compile(
    r"^vrrp[^\S\n]+version[^\S\n]+([23])[^\S\n]*$", re.MULTILINE,
)

#: OS10 ``channel-group ... mode`` vocabulary → canonical LAG modes.
#: ``on`` (static aggregation) is accepted for completeness though the
#: corpus carries only ``active`` (×63) and ``passive`` (×18).
_OS10_LAG_MODE_MAP = {"active": "active", "passive": "passive", "on": "static"}

# ---------------------------------------------------------------------------
# Static routes
# ---------------------------------------------------------------------------

#: ``ip route [vrf <name>] <dest>{/<len>|<mask>} <next-hop...> [<distance>]``.
#: The next-hop tail is captured whole and tokenised by
#: :func:`_split_nexthop` because OS10's next hop is several words
#: (``ip route 10.1.1.0/24 10.1.1.2 interface vlan 12``) that a fixed
#: ``(\S+)`` group would silently fail to match, dropping the route.
#:
#: The tail is ``\S(?:.*\S)?`` -- from its first character that is not
#: white space to its last -- and not a lazy ``\S.*?`` in front of
#: ``\s*$``: the lazy form re-reads the rest of the line for every
#: character it takes, and a run of spaces inside a route line then costs
#: its square.  The two capture the same text.
_IP_ROUTE_RE = re.compile(
    r"^ip\s+route\s+(?:vrf\s+(?P<vrf>\S+)\s+)?"
    r"(?P<dest>\d+\.\d+\.\d+\.\d+)"
    r"(?:/(?P<plen>\d+)|\s+(?P<mask>\d+\.\d+\.\d+\.\d+))"
    r"\s+(?P<rest>\S(?:.*\S)?)\s*$",
    re.IGNORECASE,
)
#: ``ipv6 route [vrf <name>] <prefix>/<len> <next-hop...> [<distance>]``.
_IPV6_ROUTE_RE = re.compile(
    r"^ipv6\s+route\s+(?:vrf\s+(?P<vrf>\S+)\s+)?"
    r"(?P<dest>[0-9A-Fa-f:]+/\d+)\s+(?P<rest>\S(?:.*\S)?)\s*$",
    re.IGNORECASE,
)
#: The next hop of a route that discards: ``interface null 0`` (Dell,
#: SmartFabric OS10 User Guide, ``ip route``: "interface null 0" is
#: the null-interface next hop), then the route's distance if any.
#: ``null 0`` and ``null0`` without the keyword are read alike.  Each
#: run of white space is bounded by a word on both sides.
_DISCARD_NEXT_HOP_RE = re.compile(
    r"(?:interface[ \t]+)?null[ \t]*0(?:[ \t]+(?P<distance>[0-9]{1,10}))?",
    re.IGNORECASE,
)
#: ``management route <dest>/<len> <gateway>`` — the management-VRF default.
#: Trailing whitespace is real in the corpus, hence ``\s*$``.
_MGMT_ROUTE_RE = re.compile(
    r"^management\s+route\s+(?P<dest>\d+\.\d+\.\d+\.\d+)/(?P<plen>\d+)"
    r"\s+(?P<rest>\S(?:.*\S)?)\s*$",
    re.IGNORECASE,
)

#: The VRF a ``management route`` installs into.  OS10's own name for the
#: out-of-band table; see the module docstring.
_MANAGEMENT_VRF = "management"

#: A route's distance, in the digits ``int`` is sure to take: Dell's
#: range is 1 to 255, and a longer run (or a digit of another script)
#: is no distance of the switch's.
_ROUTE_DISTANCE_RE = re.compile(r"[0-9]{1,10}")

# ---------------------------------------------------------------------------
# Local users + SNMP (Phase 3a)
# ---------------------------------------------------------------------------

#: ``username <name> password <secret> role <role> [priv-lvl <0-15>]``.
#:
#: BOTH tails are optional, and for different reasons.  ``priv-lvl`` is
#: genuinely optional in the grammar — 2 of the 8 real ``username`` lines
#: omit it (``username netops password <x> role sysadmin``) — so a
#: parser that requires it silently drops those accounts.  ``password`` is
#: made optional so that a CROSS-VENDOR user carrying no secret, which the
#: render emits without a password clause, is still read back; otherwise
#: the account would vanish on re-parse.
_USERNAME_RE = re.compile(
    r"^username\s+(\S+)(?:\s+password\s+(\S+))?\s+role\s+(\S+)"
    r"(?:\s+priv-lvl\s+(\d+))?\s*$",
    re.IGNORECASE,
)
#: The roles OS10 gives privilege level 15 where the line states none
#: (Dell's User Guide, ``username password role``: level 1 for
#: ``netoperator``, 15 for the other three it ships).  What each may do is
#: the role's; only ``sysadmin`` is an administrator of another platform
#: (:data:`netcanon.migration._roles.FULL_RIGHTS_ROLES`).
_OS10_ADMIN_ROLES = frozenset({"sysadmin", "secadmin", "netadmin"})

# ``snmp-server community <name> {ro | rw} [acl <acl>]``: the string and
# the rest of its line.
_SNMP_COMMUNITY_RE = re.compile(
    r"^snmp-server[^\S\n]+community[^\S\n]+(\S+)([^\n]*)",
    re.IGNORECASE | re.MULTILINE,
)
#: The words of a community line that say its access and nothing else.
#: OS10 requires one of them and documents no default, so a line with
#: neither is not read (``Communities(default=None)``).
_COMMUNITY_RO = frozenset({"ro"})
_COMMUNITY_RW = frozenset({"rw"})
_SNMP_LOCATION_RE = re.compile(
    r"^snmp-server[^\S\n]+location[^\S\n]+(\S.*)$", re.IGNORECASE | re.MULTILINE,
)
_SNMP_CONTACT_RE = re.compile(
    r"^snmp-server[^\S\n]+contact[^\S\n]+(\S.*)$", re.IGNORECASE | re.MULTILINE,
)
# A host the tree's trap hosts hold: one sent v1 or v2c notifications,
# with a community, or SNMPv3 ones as the user its line names where
# the community goes (`... version 3 {noauth|auth|priv} <user>`).  A
# `version 3` line that states no level and user is not read: read as
# a v2c host, as it once was, it was sent the tree's first community.
# It is a row (`host_line_trap_host`, `_snmp_host_of`).  So is a
# line that names a VRF or a UDP port other than 162 (`udp-port
# <n>`): the tree holds neither, and such a host was written in
# the target's global table to port 162.  No Dell page read names
# the global table on such a line, so every VRF named is another.
_SNMP_HOST_RE = re.compile(
    r"^snmp-server[^\S\n]+host[^\S\n]+(\d+\.\d+\.\d+\.\d+)(?![\d.])"
    r"([^\n]*)",
    re.IGNORECASE | re.MULTILINE,
)


def _snmp_host_of(line: str) -> CanonicalSNMPTrapHost | None:
    """The trap host an ``snmp-server host`` *line* states, or ``None``
    where it is not read (:func:`host_line_trap_host`): a ``version 3``
    line that names no level and user, and a line that names another
    VRF or UDP port, is a row."""
    m = _SNMP_HOST_RE.match(line)
    return host_line_trap_host(m.group(1), m.group(2)) if m else None


#: ``snmp-server user <name> <group> <security-model>
#:      [auth {md5|sha} <key>] [priv {des|aes} <key>] [localized] [access <acl>]``
#: (10.5.2 User Guide L9085).
#:
#: ⚠️ The trailing ``localized`` keyword is the agent's statement about its
#: OWN value: present, the key is already localised against THIS switch's
#: engine ID and cannot travel (L8942); absent, the value is a passphrase
#: the switch localises itself on commit.  The keyword is captured and
#: recorded per value — re-deriving the kind from the value's SHAPE is the
#: #460 fail-open, and a sanitised digest looks exactly like a word.
#:
#: The privacy cipher is an ENUMERATED token, never a bare ``(\S+)``: a
#: greedy pair would swallow the priv KEY as the cipher and the trailing
#: ``localized`` as the key, landing real key material in the unsanitised
#: ``priv_protocol`` field (the NX-OS disclosure this shape exists to
#: avoid).
_SNMP_V3_USER_RE = re.compile(
    r"^snmp-server[^\S\n]+user[^\S\n]+(\S+)[^\S\n]+(\S+)[^\S\n]+(\d+)"
    r"(?:[^\S\n]+auth[^\S\n]+(md5|sha)[^\S\n]+(\S+))?"
    r"(?:[^\S\n]+priv[^\S\n]+(des|aes)[^\S\n]+(\S+))?"
    r"(?:[^\S\n]+(localized))?"
    r"(?:[^\S\n]+access[^\S\n]+(\S+))?[^\S\n]*$",
    re.IGNORECASE | re.MULTILINE,
)

#: Interface-name prefix → IANA ifType hint.  OS10 uses one ``ethernet``
#: prefix for every speed.
_TYPE_HINTS: tuple[tuple[str, str], ...] = (
    ("ethernet", "ianaift:ethernetCsmacd"),
    ("mgmt", "ianaift:ethernetCsmacd"),
    ("port-channel", "ianaift:ieee8023adLag"),
    ("vlan", "ianaift:l3ipvlan"),
    ("loopback", "ianaift:softwareLoopback"),
)


def _infer_type(iface_name: str) -> str:
    """Best-effort IANA ifType from the OS10 interface-name prefix."""
    lower = iface_name.lower()
    for prefix, iftype in _TYPE_HINTS:
        if lower.startswith(prefix):
            return iftype
    return "ianaift:other"


def _column_zero_terminator(line: str) -> bool:
    """Close a stanza only on a non-indented (column-0) line.

    OS10 device dumps use a ONE-SPACE ``!`` to separate an SVI's L3
    block from its nested VRRP block, so a rule that also closed on a
    bare ``!`` at any depth would close the stanza at that separator and
    drop the rest of the interface.  The shared
    :func:`_default_terminator` once did; it now closes on column 0 only
    as well, and this module keeps its own so that its rule does not
    rest on the shared one.  Same rule ``cisco_nxos`` applies, for the
    same reason.
    """
    return bool(line) and not line[0].isspace()


def _iface_name(m: re.Match[str]) -> str:
    """Normalised interface name from an :data:`_IFACE_RE` match.

    Collapses the three measured SVI spellings (``vlan700`` ×161, ``Vlan
    700`` ×28, ``vlan 700`` ×24) onto the device-emitted ``vlan700`` so a
    single VLAN cannot enter the canonical tree under two names — and so
    a render can emit the form a real device produces.  Every other OS10
    interface type is already lower-case and single-token in 100% of
    captures and passes through verbatim; written apart from its number
    (``interface ethernet 1/1/14``, as Dell types it), it is joined to
    it (:func:`.._helpers.spaced_port_name`) in lower case, as the
    switch prints it, so that a header names the interface it names in
    either spelling.  Up to 0.7.7 a spaced ``vlan``, ``port-channel`` or
    ``loopback`` header was read in lower case, and it still is:
    ``interface Port-Channel 10`` is the LAG that ``channel-group 10``
    makes, ``port-channel10``.
    """
    return _interface_name(m.group(1), m.group(2))


def _interface_name(first: str, second: str | None) -> str:
    """The interface that *first* (and *second*, a number written
    apart from its type) names, as :func:`_iface_name` reads a header:
    the one rule for a header and for a route's next hop, so that a
    route and the interface it goes out of are one name in the tree.
    A name with a *second* word is in lower case, as the switch prints
    it."""
    name = spaced_port_name(first, second)
    if second is not None:
        name = name.lower()
    svi = _SVI_SPLIT_RE.match(name)
    if svi:
        return f"vlan{svi.group(1)}"
    return name


# ---------------------------------------------------------------------------
# Text that is no line of the config
# ---------------------------------------------------------------------------

#: ``banner motd`` / ``banner login`` in column 0, and the delimiter.
#: Dell prints the two characters ``^C`` there, whatever was typed;
#: a generated config has one other character (CANU's ``^``).  The
#: match ends where the delimiter begins.  ``banner motd disable`` /
#: ``banner login disable`` is a command of one line, and opens
#: nothing; nor does ``banner motd`` with nothing after it, nor ``no
#: banner ...``.
_OPENS_A_BANNER_RE = re.compile(r"^banner[ \t]+(?:motd|login)[ \t]+(?=[^ \t])", re.IGNORECASE)
#: The delimiter Dell prints: two characters, one delimiter.
_PRINTED_DELIMITER = "^C"
#: OS10's comment mark: a line that is ``!`` alone, after a banner
#: delimited by ``!``, is a comment as likely as it is that banner's
#: real end, so it is not refused (a known limitation).
_COMMENT_MARK = "!"

#: Said of a banner that is still open at the end of the text.  Each
#: sentence quotes nothing of the text, and names no delimiter: the
#: delimiter is the operator's.
UNENDED_BODY_MESSAGE = (
    "dell_os10: line {line} opens a banner that runs to the end of "
    "this text: a banner ends at a line that holds nothing but the "
    "delimiter written after `banner motd` or `banner login`, in "
    "column 0, and this one has none.  Read as it stands, every line "
    "after line {line} is the banner's text, and no line of it is "
    "configuration.  Paste the output of `show running-configuration` "
    "whole."
)
#: Said of a banner line with more than its delimiter after its type.
MORE_ON_THE_OPENER_MESSAGE = (
    "dell_os10: line {line} opens a banner with more than its delimiter "
    "after `banner motd` or `banner login`.  `show running-configuration` "
    "prints that line with the delimiter after it and nothing else, and "
    "the banner's text on the lines below; so where this banner ends, "
    "and where the configuration goes on, cannot be told.  Paste the "
    "output of `show running-configuration` whole."
)
#: Said of a line outside every banner that is the delimiter of a
#: banner opened before it.
ORPHAN_MESSAGE = (
    "dell_os10: line {line} is outside every banner, and holds nothing "
    "but the delimiter of the banner that line {opened} opens: that "
    "banner's text holds a line of its delimiter alone too, and so "
    "ended before its end, and where it really ends, and where the "
    "configuration goes on, cannot be told.  Change the banner on the "
    "switch so that no line of its text is the delimiter alone, or "
    "remove the banner's lines from the text you paste."
)

#: Said of a text with no indentation whose stanzas have their bodies
#: at the left margin (:func:`_refuse_a_flat_text`).  It quotes
#: nothing of the text, and gives this parser's reason, not the
#: switch's: what the switch makes of such a text is not established
#: here.
FLAT_TEXT_MESSAGE = (
    "dell_os10: this text has no indentation.  No line but a comment "
    "begins with white space.  `show running-configuration` prints the lines of a "
    "stanza indented under it, and this parser tells which lines "
    "belong to a stanza by their indentation, so it cannot tell where "
    "a stanza of this text ends: line {line} opens one, and the line "
    "after it is at the left margin.  "
    "Paste the output of `show running-configuration` as the switch prints "
    "it, with its indentation."
)

#: The headers of the stanzas this parser reads by their indentation
#: (``interface``, a VLAN and a LAG among them).
#: In a text with no indentation, one of them followed by a line that
#: is none of them, no ``!``, no comment, no ``exit`` and no ``end``
#: has its body at the left margin
#: (:func:`.._scanner.first_flat_stanza`).
_STANZA_HEADERS = (_IFACE_RE,)


def _ends_at_a_line_of(delimiter: str) -> Callable[[str, int], bool]:
    """A banner that ends at a line that is *delimiter* and nothing else,
    in column 0, white space after it allowed (Dell: "a line that
    contains only the delimiter character"; the white space is
    inferred).  A line with white space in front of it is the banner's
    text: the safe side, since the banner then runs on to a later line,
    or is refused."""

    def ends(text: str, number: int) -> bool:
        return text.rstrip() == delimiter

    return ends


def _openers() -> Callable[[str, int], Body | None]:
    """The ``opens`` of one pass (:func:`without_banner_bodies`).

    It remembers the line of the last banner each delimiter opened, and
    refuses a later line outside every banner that is that delimiter
    alone (:data:`ORPHAN_MESSAGE`; the comment mark excepted): a stored
    text with a line of the delimiter alone ends there, early, and the
    line the switch printed after the text is left behind.  Not seen
    so: a stored text whose part after that line opens another banner,
    which then takes the line the switch printed for its end.
    """
    opened: dict[str, int] = {}

    def opens(text: str, number: int) -> Body | None:
        match = _OPENS_A_BANNER_RE.match(text)
        if match is None:
            if opened:
                alone = text.rstrip()
                if alone in opened and alone != _COMMENT_MARK:
                    raise ParseError(
                        ORPHAN_MESSAGE.format(line=number, opened=opened[alone]),
                        path=f"line {number}", snippet="",
                    )
            return None
        delimiter = text[match.end():].rstrip()
        if delimiter.lower() == "disable":
            return None
        if len(delimiter) > 1 and delimiter != _PRINTED_DELIMITER:
            raise ParseError(
                MORE_ON_THE_OPENER_MESSAGE.format(line=number),
                path=f"line {number}", snippet="",
            )
        opened[delimiter] = number
        return Body(_ends_at_a_line_of(delimiter))

    return opens


def without_banner_bodies(raw: str) -> str:
    """*raw* with every line of each banner made empty, keeping its
    number (:func:`.._scanner.without_text_bodies`).

    A banner (:data:`_OPENS_A_BANNER_RE`) ends at a line that is its
    delimiter and nothing else, in column 0, white space after it
    allowed.  The delimiter in the middle of a line does not end it
    (inferred from Dell's wording).  The last line of the text may have
    no line end.

    Raises:
        ParseError: A banner has no end before the end of the text; its
            line has more than its delimiter after its type; a line of
            one ends in another character than a line feed; or a line
            outside every banner is the delimiter of one opened before
            it (:data:`ORPHAN_MESSAGE`).  Each message names the line
            and quotes nothing of the text.
    """
    return without_text_bodies(
        raw, _openers(), UNENDED_BODY_MESSAGE,
        codec="dell_os10", command="show running-configuration",
    )


#: The one row every ``interface breakout`` line makes between them:
#: the label the Tier-3 detector gives them (``_tier3_detection``).  A
#: row a line would be a row for every port a switch splits.
_BREAKOUT_ROW = "interface breakout"


def _range_header_at_column_0(raw: str) -> str:
    """*raw* with each ``interface range`` header that is written with
    white space in front of it moved to column 0.

    Two committed inputs write one so, after a ``!``, with the range's
    lines below it at the same depth.  The readers end a stanza at a
    line in column 0 only, so such a header was read as no header at
    all: its stanza was in no record and no row.  Whether the switch
    reads the line as the header is not established (no Dell page
    says how a pasted line's indentation is taken); moved to column 0
    it is a header -- inside an open stanza too, which it then ends,
    where a range's lines would otherwise have been read as that
    stanza's.  A range of Ethernet ports is then written out as a
    stanza for each port (:func:`_ranges_written_out`), and any other
    is taken out and said (:func:`_without_headers_of_no_one_interface`).
    Only
    ``range`` is moved: an indented ``interface`` line is also a line
    of other contexts (``track <n>`` / ``interface <port>
    line-protocol``), which this parser does not read.

    Returns:
        *raw* itself when it has no such line.
    """
    lines = raw.splitlines(keepends=True)
    moved = False
    for at, line in enumerate(ticked(lines)):
        if not line[:1].isspace():
            continue
        words = line.split(None, 2)
        if len(words) > 1 and words[0].lower() == "interface" and words[1].lower() == "range":
            lines[at] = line.lstrip()
            moved = True
    return "".join(lines) if moved else raw


#: One item of the list an ``interface range ethernet`` line names, its
#: white space taken out: a port (``1/1/3``, a lane ``1/1/1:2``), or a
#: run of ports from one to another (``1/1/1-1/1/12``,
#: ``1/1/1:1-1/1/1:4``).  Each number is at most nine digits.
_RANGE_ITEM_RE = re.compile(
    r"^(\d{1,9})/(\d{1,9})/(\d{1,9})(?::(\d{1,9}))?"
    r"(?:-(\d{1,9})/(\d{1,9})/(\d{1,9})(?::(\d{1,9}))?)?$"
)

#: The first words of a line that sets what ONE interface holds: an
#: address, a VRRP group, a sub-interface's tag.  A range whose lines
#: hold one is not written out port by port (:func:`_range_ports`).
_ONE_INTERFACE_ONLY: tuple[tuple[str, ...], ...] = (
    ("ip", "address"), ("ipv6", "address"), ("vrrp-group",), ("encapsulation",),
)


def _ethernet_runs(line: str) -> list[tuple[str, int, int]] | None:
    """The runs of ports an ``interface range ethernet`` *line* names,
    or ``None`` where the line is not one or an item of its list is not
    read whole.

    Each run is ``(prefix, first, last)``: the names ``<prefix><n>``
    for each ``n`` from ``first`` to ``last``.  An item is one port or
    lane, or a run in which only the last number changes and does not
    go down (:data:`_RANGE_ITEM_RE`): ``1/1/1-1/1/12`` is the twelve
    ports of slot 1/1, ``1/1/1:1-1/1/1:4`` the four lanes of port
    1/1/1.  A run that changes another number (``1/1/1-1/2/4``) names
    ports this reading does not know the order of, and the line is not
    read.  The list is read with its white space taken out: Dell KB
    000196765 types ``interface range ethernet 1/1/3, 1/1/14-1/1/15``,
    and the committed inputs write ``ethernet1/1/13-1/1/14``.
    """
    words = line.split(None, 2)
    if len(words) < 3 or words[0].lower() != "interface" or words[1].lower() != "range":
        return None
    items = "".join(words[2].split())
    if items[:8].lower() != "ethernet":
        return None
    runs: list[tuple[str, int, int]] = []
    for item in items[8:].split(","):
        match = _RANGE_ITEM_RE.match(item)
        if match is None:
            return None
        node, slot, port, lane, node_2, slot_2, port_2, lane_2 = (
            None if n is None else int(n) for n in match.groups()
        )
        if node_2 is None:
            if lane is None:
                runs.append((f"ethernet{node}/{slot}/", port, port))
            else:
                runs.append((f"ethernet{node}/{slot}/{port}:", lane, lane))
        elif (node, slot) != (node_2, slot_2) or (lane is None) != (lane_2 is None):
            return None
        elif lane is None and port <= port_2:
            runs.append((f"ethernet{node}/{slot}/", port, port_2))
        elif lane is not None and port == port_2 and lane <= lane_2:
            runs.append((f"ethernet{node}/{slot}/{port}:", lane, lane_2))
        else:
            return None
    return runs


def _for_one_interface_only(line: str) -> bool:
    """Whether *line* sets what one interface holds
    (:data:`_ONE_INTERFACE_ONLY`)."""
    words = tuple(line.lower().split())
    return any(words[:len(first)] == first for first in _ONE_INTERFACE_ONLY)


def _range_ports(header: str, runs: list[tuple[str, int, int]], body: list[str]) -> list[str] | None:
    """The ports an ``interface range ethernet`` stanza whose list
    reads as *runs* is written out for, each once (Dell: overlapping
    ranges are merged); or ``None`` where a line of its *body* sets
    what one interface holds (:func:`_for_one_interface_only`).

    What is written is counted before it is made: the lines
    (``copies``), then the different ports
    (:func:`...limits.distinct`) -- ``ethernet1/1/1-1/1/999999999`` is
    a billion ports in a few bytes, refused before one is written.

    Raises:
        LimitExceeded: The lines or the ports pass the limit in force.
    """
    if any(_for_one_interface_only(line) for line in body):
        return None
    said = " ".join(header.split())
    charge(
        "copies", sum(last - first + 1 for _, first, last in runs) * (len(body) + 1), said,
        "lines of an interface range written out for each of its ports",
    )
    names = list(dict.fromkeys(
        f"{prefix}{n}" for prefix, first, last in runs for n in range(first, last + 1)
    ))
    distinct("ports", names, said)
    return names


def _blocks(raw: str) -> list[tuple[str | None, list[str]]]:
    """*raw* as ``(header, lines)`` blocks: a line in column 0 and the
    lines after it up to the next one, each ending in a line break --
    a stanza ends where the interface readers end one.  Lines before
    the first line in column 0 are a block with no header."""
    end = "\r\n" if "\r\n" in raw else "\n"
    blocks: list[tuple[str | None, list[str]]] = [(None, [])]
    for line in ticked(raw.splitlines(keepends=True)):
        if not line.endswith(("\n", "\r")):
            line += end
        if line[:1].isspace():
            blocks[-1][1].append(line)
        else:
            blocks.append((line, []))
    return blocks


def _own_port(header: str | None) -> str | None:
    """The port a stanza's *header* names, as the interface readers name
    it, in lower case; or ``None`` for a header that names no one
    interface."""
    if header is None or not one_interface_named(header):
        return None
    match = _IFACE_RE.match(header.rstrip("\r\n"))
    return _iface_name(match).lower() if match else None


def _ranges_written_out(raw: str) -> str:
    """*raw* with each ``interface range ethernet`` stanza in column 0
    written out port by port, so that each port it names reads every
    line of it (:func:`_range_ports`).

    Such a stanza configures every port it names with its lines (Dell:
    "bulk configuration"), and a port named in no other stanza was in
    no record: taken out with a row (up to 0.8.2), its VLANs and its
    LAG were in no output.  A port's lines are kept in the order the
    text applies them, in ONE stanza of the port: a range's lines go
    at the end of the port's own stanza before the range, or at the
    top of its first own stanza after it, or -- for a port with no
    stanza of its own -- into one stanza written where the first range
    that names it is.  So a port that a range names and a stanza of
    its own configures is one record, as on the switch, where the two
    applied in turn; written out beside it, it was two, and a target
    wrote the port twice (OPNsense assigned it twice, FortiOS dropped
    the second).  Not written out, and so still taken out with a row
    (:func:`_without_headers_of_no_one_interface`): a range of
    port-channels or VLANs (OS10 creates no interface by a range, so
    such a stanza configures interfaces another stanza declares, which
    this reading does not join), a list not read whole
    (:func:`_ethernet_runs`), and a range whose lines set what one
    interface holds.

    Returns:
        *raw* itself when it has no such stanza.
    """
    blocks = _blocks(raw)
    ranges: dict[int, list[str]] = {}
    for at, (header, body) in enumerate(ticked(blocks)):
        runs = None if header is None else _ethernet_runs(header)
        ports = None if runs is None else _range_ports(header or "", runs, body)
        if ports is not None:
            ranges[at] = ports
    if not ranges:
        return raw
    own: dict[str, list[int]] = {}
    for at, (header, _body) in enumerate(ticked(blocks)):
        port = _own_port(header)
        if port is not None and at not in ranges:
            own.setdefault(port, []).append(at)
    # Lines a range gives a port's own stanza: at its top, at its end.
    top: dict[int, list[str]] = {}
    tail: dict[int, list[str]] = {}
    # A port no stanza of its own names: its lines, and the range whose
    # place its stanza is written in.
    made: dict[str, list[str]] = {}
    made_at: dict[int, list[str]] = {}
    for at, ports in ranges.items():
        body = blocks[at][1]
        for port in ticked(ports):
            homes = own.get(port)
            if homes:
                # ``homes`` is in text order: the last own stanza
                # before the range, found without a pass over them all
                # (a port can have thousands, and so can its ranges).
                before = bisect_left(homes, at)
                if before:
                    tail.setdefault(homes[before - 1], []).extend(body)
                else:
                    top.setdefault(homes[0], []).extend(body)
            elif port in made:
                made[port].extend(body)
            else:
                made[port] = list(body)
                made_at.setdefault(at, []).append(port)
    end = "\r\n" if "\r\n" in raw else "\n"
    written: list[str] = []
    for at, (header, body) in enumerate(ticked(blocks)):
        if at in ranges:
            for port in made_at.get(at, ()):
                written.append(f"interface {port}{end}")
                written.extend(made[port])
            continue
        if header is not None:
            written.append(header)
        written.extend(top.get(at, ()))
        written.extend(body)
        written.extend(tail.get(at, ()))
    return "".join(written)


def _without_headers_of_no_one_interface(raw: str) -> tuple[str, list[str]]:
    """*raw* without each ``interface`` stanza whose header names no
    ONE interface, and the rows of ``dropped_tier3_sections`` that say
    them.

    ``interface range ethernet1/1/1-1/1/12`` configures every port it
    names (Dell KB 000196765 types ``interface range ethernet
    1/1/14-1/1/15`` and ``interface range ethernet 1/1/3,
    1/1/14-1/1/15``), and is written out first as a stanza for each
    port (:func:`_ranges_written_out`); one that is not written out
    is said here.  ``interface breakout 1/1/49 map 10g-4x`` splits a
    port.  Neither header names an interface a record can be made
    for, and nor does a range or a list where a name goes, or words
    that are no one name (:func:`.._helpers.one_interface_named`).
    Each such stanza is taken out before any reader sees it, its
    body with it (:func:`.._helpers.without_stanzas_of_no_one_interface`),
    as on NX-OS and EOS.  It is in force where it was typed and is not
    translated, so its header line is a section row, which holds the
    job where lines of a range are lost
    (:func:`.._helpers.keyword_stanza_rows`), except that every
    ``interface breakout`` line is one row between them
    (:data:`_BREAKOUT_ROW`).

    Returns:
        ``(text, rows)``: *raw* itself and no row when it has no such
        stanza.
    """
    raw, headers = without_stanzas_of_no_one_interface(
        _ranges_written_out(_range_header_at_column_0(raw))
    )
    breakout = [header for header in headers if header.split()[1].lower() == "breakout"]
    rows = keyword_stanza_rows({
        header: stated for header, stated in headers.items() if header not in breakout
    })
    if breakout:
        rows.append(_BREAKOUT_ROW)
    return raw, rows


def _refuse_a_flat_text(raw: str) -> None:
    """Raise :class:`ParseError` for a text with no indentation whose
    stanzas have their bodies at the left margin.

    This parser reads a stanza's lines by their indentation.  Without it, it
    read a body line as a line of the top level: every interface address,
    description, VLAN membership and LAG member was lost, and no job said a
    line was not read.  Reading such a text by the mode each command leaves
    open, as the CLI is typed into, would need every mode's words, which no
    vendor page lists; what the device itself makes of such a text is not
    established here.  So it is refused, in this parser's words.  The shape
    is :func:`.._scanner.first_flat_stanza`'s, with this parser's headers
    (:data:`_STANZA_HEADERS`): a text with SOME lines dedented is read by
    its indentation.  Any white space in front of a line is indentation, a
    no-break space among them: the readers ask ``str.isspace`` and ``\\s``,
    and read a text so indented as it was printed.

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


#: ``ip vrf default`` names the global table, which every target has: it
#: states nothing to translate (no committed input has anything under
#: it), and :data:`_VRF_DECL_RE` makes no VRF of it.
_GLOBAL_TABLE_RE = re.compile(r"^ip[ \t]+vrf[ \t]+default[ \t]*$", re.IGNORECASE)

#: The management plane, in the forms Dell's User Guide gives (10.4.1.0,
#: the command reference of each: ``ip domain-name``, ``ip
#: name-server``, ``ntp server``, ``logging server``) and the committed
#: inputs print: ``ip domain-name <name>``, ``ip name-server <ip> [<ip>
#: ...]``, ``ntp server <host>`` and ``logging server <host>``, where a
#: host is ``{hostname | ipv4-address | ipv6-address}`` (:func:`a_host`)
#: and a name server an address.  Each is read in that bare form only.
#: A tail says something the tree cannot hold -- a VRF (``ip
#: name-server vrf <name> <ip>``, ``logging server ... vrf <name>``), an
#: NTP key or ``prefer``, a syslog transport, port or severity -- and
#: written without it the server would be another statement, so a line
#: with one is not read and keeps its row
#: (:func:`_rows_for_what_no_reader_takes`).  So does a value the form
#: does not take.
_DOMAIN_NAME_RE = re.compile(
    r"^ip[ \t]+domain-name[ \t]+(\S+)[ \t]*$", re.IGNORECASE,
)
_NAME_SERVER_RE = re.compile(
    r"^ip[ \t]+name-server[ \t]+(\S(?:.*\S)?)[ \t]*$", re.IGNORECASE,
)
_NTP_SERVER_RE = re.compile(r"^ntp[ \t]+server[ \t]+(\S+)[ \t]*$", re.IGNORECASE)
_LOGGING_SERVER_RE = re.compile(
    r"^logging[ \t]+server[ \t]+(\S+)[ \t]*$", re.IGNORECASE,
)
#: ``ntp enable vrf <name>``: the VRF the NTP client is in, and so every
#: server of it (:func:`_parse_management_plane`).  The line keeps its
#: row: that the client is on is in no tree.
_NTP_ENABLE_VRF_RE = re.compile(
    r"^ntp[ \t]+enable[ \t]+vrf[ \t]+(\S+)[ \t]*$", re.IGNORECASE,
)
_DEFAULT_VRF = "default"


def an_address(value: str) -> bool:
    """Whether *value* is an IPv4 or IPv6 address, which is what the
    management-plane forms this codec reads and writes take."""
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def a_domain_name(value: str) -> bool:
    """Whether *value* is shaped as a domain name: ASCII letters,
    digits, ``-`` and ``.``, beginning with a letter or a digit, and
    no longer than the 253 characters a name's text may have (RFC
    1035).  ``vrf`` alone is the first word of the VRF form."""
    return (
        0 < len(value) <= 253
        and value[0].isascii()
        and value[0].isalnum()
        and all(c.isascii() and (c.isalnum() or c in "-.") for c in value)
        and value.lower() != "vrf"
    )


def a_host(value: str) -> bool:
    """Whether *value* is what ``ntp server`` and ``logging server``
    take: Dell's User Guide (10.4.1.0) gives ``{hostname |
    ipv4-address | ipv6-address}`` for each, and a host name in its
    examples.  A host name is shaped as a domain name and holds a
    letter: ``1.2.3`` is neither an address nor a name."""
    return an_address(value) or (
        a_domain_name(value) and any(c.isalpha() for c in value)
    )


def _domain_name_of(line: str) -> str:
    """The domain of an ``ip domain-name <name>`` line, or ``""``."""
    m = _DOMAIN_NAME_RE.match(line)
    return m.group(1) if m and a_domain_name(m.group(1)) else ""


def _name_servers_of(line: str) -> list[str]:
    """The resolvers of an ``ip name-server <ip> [<ip> ...]`` line, or
    ``[]`` where a word of it is not an address (``vrf <name>``)."""
    m = _NAME_SERVER_RE.match(line)
    if not m:
        return []
    servers = m.group(1).split()
    return servers if all(an_address(s) for s in ticked(servers)) else []


def _ntp_server_of(line: str) -> str:
    """The server of an ``ntp server <host>`` line, or ``""``."""
    m = _NTP_SERVER_RE.match(line)
    return m.group(1) if m and a_host(m.group(1)) else ""


def _logging_server_of(line: str) -> str:
    """The server of a ``logging server <host>`` line, or ``""``."""
    m = _LOGGING_SERVER_RE.match(line)
    return m.group(1) if m and a_host(m.group(1)) else ""


#: The lines in column 0 a reader of this module takes, by what each
#: reader asks of a line: a pattern's ``match``, or a function that
#: gives what the line holds and nothing where it is not read.  A line
#: none of them takes is translated by nothing
#: (:func:`_rows_for_what_no_reader_takes`).  A reader that is added to
#: the parse is added here, and the other way round.  An ``interface``
#: header is not here: it is a record or a row of its own
#: (:func:`_an_interface_header_is_said`).
_TOP_LEVEL_READERS: tuple[Callable[[str], object], ...] = (
    _HOSTNAME_RE.match,
    _VRRP_VERSION_RE.match,
    _VRF_DECL_RE.match,
    _GLOBAL_TABLE_RE.match,
    _IP_ROUTE_RE.match,
    _IPV6_ROUTE_RE.match,
    _MGMT_ROUTE_RE.match,
    states_a_route,
    _USERNAME_RE.match,
    _SNMP_COMMUNITY_RE.match,
    _SNMP_LOCATION_RE.match,
    _SNMP_CONTACT_RE.match,
    _snmp_host_of,
    _SNMP_V3_USER_RE.match,
    _domain_name_of,
    _name_servers_of,
    _ntp_server_of,
    _logging_server_of,
    _CLOCK_TIMEZONE_RE.match,
)

#: Words of a session, not of the configuration: a pasted ``configure
#: terminal``, ``end`` or ``write memory`` holds nothing to translate.
_SESSION_WORDS = frozenset({"configure", "end", "exit", "write"})

#: The words OS10 configurations begin a line in column 0 with, which a
#: row may show: a line that begins with another word is said all the
#: same, in a row that counts such lines and shows none of their text
#: (:func:`_rows_for_what_no_reader_takes`).  A word missing here costs
#: a row its name, never the row.
_COMMAND_WORDS = frozenset({
    "aaa", "alias", "banner", "bfd", "boot", "class-map", "clock",
    "control-plane", "crypto", "dcbx", "default", "dot1x", "enable",
    "errdisable", "evpn", "exec-timeout", "hardware", "hash-algorithm",
    "hostname",
    "interface", "ip", "ipv6", "iscsi", "line", "lldp", "load-balancing",
    "logging", "login", "mac", "management", "monitor", "nve", "ntp",
    "object-group", "password-attributes", "policy-map", "port-group",
    "qos-map", "radius-server", "rest", "route-map", "router",
    "scale-profile", "service", "sflow", "snmp-server", "spanning-tree",
    "support-assist", "system", "system-user", "tacacs-server",
    "telemetry", "track", "trust", "uplink-state-group", "username",
    "userrole", "virtual-network", "vlt-domain", "vrrp", "wred", "ztd",
})

#: The words of :data:`_COMMAND_WORDS` whose second word says which of
#: their commands a line is (``ntp server``, ``logging server``, ``clock
#: timezone``, ``snmp-server enable``).  After any other the second word
#: is often a name the operator chose, which a row does not show
#: (``_tier3_detection.command_label``).
_FAMILIES = frozenset({
    "aaa", "banner", "bfd", "boot", "clock", "crypto", "dcbx", "default",
    "enable", "evpn", "hardware", "interface", "ip", "ipv6", "iscsi",
    "line", "lldp", "logging", "login", "mac", "management", "monitor",
    "ntp", "password-attributes", "radius-server", "rest", "router",
    "service", "snmp-server", "spanning-tree", "system", "tacacs-server",
})


def _an_interface_header_is_said(line: str) -> bool:
    """Whether the ``interface`` header *line* is a record
    (:data:`_IFACE_RE`) or the header of a stanza that is taken out and
    has a row of its own (:func:`_without_headers_of_no_one_interface`:
    one that names no one interface)."""
    return bool(_IFACE_RE.match(line)) or (
        len(line.split(None, 2)) > 1 and not one_interface_named(line)
    )


def _taken(line: str) -> bool:
    """Whether a reader of this module takes the line in column 0
    *line* (:data:`_TOP_LEVEL_READERS`, an ``interface`` header that
    :func:`_an_interface_header_is_said`), or a Tier-3 pattern gives it
    a row of its own (``_tier3_detection.is_a_dellos10_section_line``)."""
    if line.split(None, 1)[0].lower() == "interface" and _an_interface_header_is_said(line):
        return True
    if any(reader(line) for reader in _TOP_LEVEL_READERS):
        return True
    return is_a_dellos10_section_line(line)


#: Words an OS10 line inside a stanza begins with, which the row of
#: lines in no stanza may show beside :data:`_COMMAND_WORDS`
#: (:func:`_rows_for_lines_in_no_stanza`).  A word missing here costs a
#: run its word in the row, never the row.
_STANZA_WORDS = frozenset({
    "advertise-interval", "bandwidth", "channel-group", "class",
    "description", "ets", "flowcontrol", "mtu", "no", "pause", "pfc-cos",
    "preempt", "priority", "priority-flow-control", "service-policy",
    "shutdown", "switchport", "virtual-address", "vrf", "vrrp-group",
})


def _rows_for_lines_in_no_stanza(raw: str) -> list[str]:
    """The row of ``dropped_tier3_sections`` for the indented lines of
    *raw* that are in no stanza: under a comment line in column 0 (a
    ``!``), or before the first line in column 0.

    The readers read a stanza's lines under its header, and a line in
    column 0 ends the stanza (:func:`_column_zero_terminator`), so an
    indented line after a ``!`` there is in no stanza, and no reader
    takes it.  Four committed inputs hold such lines: a ``vrrp-group``
    and its ``virtual-address`` after the ``!`` that ends an
    ``interface Vlan`` stanza, the ``class`` lines of a policy-map
    after the ``!`` that ends it, and single lines.  Up to 0.8.2 they
    were in no record and no row.  Whether the switch runs such a line
    in the mode the lines above it opened is not established (no
    vendor page found says how OS10 takes the indentation of a pasted
    text), so the lines are not read: ONE row counts them
    (``_tier3_detection.in_no_stanza_row``), and names the first line
    of each of the first runs of them by its number and, where it is a
    word of :data:`_COMMAND_WORDS` or :data:`_STANZA_WORDS`, its first
    word -- never another word, which can be anything that was pasted.
    A run is the lines under one such ``!``.  A line that does not
    begin with a letter and a word of a session (:data:`_SESSION_WORDS`)
    are not counted, as in column 0
    (:func:`_rows_for_what_no_reader_takes`).  The row is no sign that
    the text was a config.

    Args:
        raw: The text with its banners emptied and each indented
            ``interface range`` header moved to column 0
            (:func:`_range_header_at_column_0`, which has the range's
            lines read and said elsewhere), whose lines have the
            numbers they have in the text that was pasted.

    Returns:
        One row, or none.
    """
    count = 0
    runs: list[tuple[int, str]] = []
    more = 0
    # Before the first line in column 0, a line is in no stanza too.
    in_none = True
    in_run = False
    for number, line in enumerate(ticked(raw.splitlines()), start=1):
        if not line[:1].isspace():
            if line:
                in_none = line.startswith("!")
                in_run = False
            continue
        if not in_none:
            continue
        words = line.split(None, 1)
        if not words or not words[0][:1].isalpha():
            continue
        word = words[0].lower()
        if word in _SESSION_WORDS:
            continue
        count += 1
        if in_run:
            continue
        in_run = True
        if len(runs) < IN_NO_STANZA_RUNS_SHOWN:
            known = word in _COMMAND_WORDS or word in _STANZA_WORDS
            runs.append((number, word if known else ""))
        else:
            more += 1
    return [in_no_stanza_row(count, runs, more)] if count else []


def _rows_for_what_no_reader_takes(raw: str) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for the lines in column
    0 that nothing translates.

    A line in column 0 is a statement of the top level, or the header
    of a stanza whose lines are under it.  One that no reader takes
    (:func:`_taken`) and that is not a word of a session
    (:data:`_SESSION_WORDS`) is in no output, and a row says so
    (``_tier3_detection.unread_top_level_rows``): a row of its command
    word (:data:`_COMMAND_WORDS`, :data:`_FAMILIES`), one for each
    kind of line, past ``_tier3_detection.LEFT_OUT_ROWS_SHOWN`` of
    them one that counts the rest; a line that begins with a word OS10
    configurations are not seen to begin with is counted in one row,
    with the number of the first such line and nothing of its text
    (``_tier3_detection.no_command_row``), which is no sign that the
    text was a config.  A line that does not begin with a letter is
    no command, and is not counted.

    Up to 0.7.7 only the kinds a pattern named had a row, and an OS10
    config's NTP and syslog servers, its DNS, its time zone, its
    spanning tree, its DCBX and LLDP settings and its VXLAN overlay
    (``nve``, ``virtual-network``) were in no output and no row, in
    jobs that said ``completed``.  So every line is asked, not a list
    of kinds: a list says nothing of a kind nobody put on it.  Not
    reached: a line of a stanza (indented) that the stanza's reader
    does not take.  An indented line in NO stanza is the row of
    :func:`_rows_for_lines_in_no_stanza`.

    Args:
        raw: The text the readers are given, before any stanza is
            taken out of it, so that a line has the number it has in
            the text that was pasted.

    Returns:
        The rows, in the order their lines come; the row that counts
        lines with no known command word last.
    """
    return unread_top_level_rows(
        raw,
        taken=_taken,
        command_words=_COMMAND_WORDS,
        families=_FAMILIES,
        session_words=_SESSION_WORDS,
    )


def parse_intent(raw: str) -> CanonicalIntent:
    """Parse Dell OS10 ``show running-configuration`` output into a
    :class:`CanonicalIntent`.

    Raises:
        ParseError: If the input is empty or looks like XML / JSON rather
            than OS10 CLI text; or if a banner cannot be told from the
            configuration (:func:`without_banner_bodies`); or if the text
            has no indentation (:func:`_refuse_a_flat_text`).
    """
    if not raw.strip():
        raise ParseError("dell_os10: empty input", snippet="")

    # A banner is text, never lines of the config: every reader below --
    # the shape check among them -- is given the text with each banner's
    # lines empty, each keeping its number.
    # ``given``: the length of the text as it came, for the debug line
    # at the end.
    given = len(raw)
    raw = without_banner_bodies(raw)
    shape = detect_input_shape(raw)
    if shape is not None:
        raise ParseError(
            f"dell_os10: input looks like {shape.upper()}, not Dell OS10 "
            f"CLI.  Paste the output of `show running-configuration`.",
            snippet=raw.lstrip()[:120],
        )
    # A text with no indentation is refused in words, before any
    # reader takes a stanza's body for lines of the top level.
    _refuse_a_flat_text(raw)

    intent = CanonicalIntent(
        source_vendor="dell_os10",
        source_format="cli-dellos10",
    )

    # A line in column 0 that no reader below takes is a row, after
    # the others; counted here, where every line has its number.
    unread = _rows_for_what_no_reader_takes(raw)
    # And an indented line in no stanza (under a ``!`` in column 0, or
    # before the first line in column 0): one row, after those.
    unread += _rows_for_lines_in_no_stanza(_range_header_at_column_0(raw))

    # A header that names no one interface (``interface range ...``,
    # ``interface breakout ...``, a range where a name goes) has its
    # stanza taken out of the text every reader below is given, and
    # is a section row.
    raw, intent.dropped_tier3_sections = _without_headers_of_no_one_interface(raw)
    # A sub-interface whose tag statement is not one VLAN id
    # (``encapsulation dot1q 0``, a number above 4094, a second word)
    # is taken out before any reader sees it, and a row says the
    # statement: read for its first number it was a tag no VLAN has,
    # or another tag than the one stated.
    raw, untagged_rows = without_unread_tags(raw, _is_tag_statement, _tag_read)
    intent.dropped_tier3_sections += untagged_rows

    intent.hostname = _extract_hostname(raw)
    # The names of the roles this config defines, each once: an account
    # in one is written with a comment line for the operator, since no
    # output defines it (:mod:`netcanon.migration._roles`).
    intent.roles_defined = list(dict.fromkeys(
        m.group(1) for m in ticked(_USERROLE_RE.finditer(raw))
    ))
    intent.source_version = _extract_version(raw)
    intent.routing_instances = _parse_routing_instances(raw)
    intent.dropped_tier3_sections += _rows_of_ports_under_a_vrf(raw)
    intent.interfaces, vrrp_rows = _parse_interfaces(raw)
    vrrp_rows += _vrrp_version_held(raw, intent.interfaces)
    intent.dropped_tier3_sections.extend(rows_of_headers(
        raw, _IFACE_RE.match, _iface_name, intent.interfaces,
    ))
    intent.static_routes, route_rows = _parse_static_routes(raw)
    intent.dropped_tier3_sections.extend(route_rows)
    intent.lags = _parse_lags(raw)
    intent.local_users = _parse_local_users(raw)
    intent.snmp, community_rows = _parse_snmp(raw)
    intent.dropped_tier3_sections.extend(community_rows)
    _parse_management_plane(raw, intent)
    intent.timezone, zone_rows = _parse_time_zone(raw)
    intent.dropped_tier3_sections += zone_rows
    intent.dropped_tier3_sections += vrrp_rows
    intent.dropped_tier3_sections += unread

    # OS10 has no top-level ``vlan <id>`` stanza, so every VLAN record is
    # derived — from an SVI, or from per-port switchport membership.
    intent.vlans = []
    _synthesize_vlans_from_svis(intent)

    # Shared switchport→VLAN projection, with the phantom-VLAN guard:
    # snapshot the legitimate ids first, project, then prune.  A wide
    # ``switchport trunk allowed vlan 1-4094`` must not inflate
    # ``intent.vlans`` with thousands of phantom records, but a single
    # operator-declared access / native VLAN with no SVI is legitimate
    # and has to survive — as are the members of a narrow ``switchport
    # trunk allowed`` list, which is a specific declaration rather than
    # the "allow everything" idiom.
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

    logger.debug(
        "dell_os10 parsed: hostname=%r ifaces=%d vlans=%d routes=%d "
        "lags=%d vrfs=%d (input=%d chars)",
        intent.hostname,
        len(intent.interfaces),
        len(intent.vlans),
        len(intent.static_routes),
        len(intent.lags),
        len(intent.routing_instances),
        given,
    )
    return intent


def _extract_hostname(raw: str) -> str:
    m = _HOSTNAME_RE.search(raw)
    return m.group(1) if m else ""


def _time_zone_of(rest: str) -> tuple[str | None, str]:
    """The tree's name for the zone a ``clock timezone`` line states,
    and why not where it is ``None``.

    OS10 takes ``clock timezone {standard-timezone <name> |
    <timezone-string> <hours> <minutes>}`` (Dell EMC SmartFabric OS10
    User Guide 10.5.0).  A name is read by its shape
    (:func:`netcanon.migration._time_zones.zone_name`); an offset is a
    fixed one, OS10 having no summer-time command, and is read as the
    database's name of that offset (:func:`offset_zone`), its label not
    at all.

    Args:
        rest: What follows ``clock timezone`` on the line.

    Returns:
        The name, or ``None`` and a few words for the row.
    """
    words = rest.split()
    if len(words) == 2 and words[0] == "standard-timezone":
        name = zone_name(words[1])
        return name, "" if name else "not a name of the tz database"
    if len(words) == 3:
        name = offset_zone(words[1], words[2])
        return name, "" if name else "an offset the tz database has no name for"
    return None, "not a form this parser reads"


def _parse_time_zone(raw: str) -> tuple[str, list[str]]:
    """The zone of the last ``clock timezone`` line, the one a switch
    keeps, and a row where it is not read: the row names the command,
    never the value, and the tree holds no zone."""
    stated = [m.group(1) for m in _CLOCK_TIMEZONE_RE.finditer(raw)]
    if not stated:
        return "", []
    name, why = _time_zone_of(stated[-1])
    if name is None:
        return "", [unread_zone_row("clock timezone", why)]
    return name, []


def _extract_version(raw: str) -> str:
    """Return the OS10 release from the ``! Version 10.5.1.0`` banner.

    Stored as :attr:`CanonicalIntent.source_version` (metadata, excluded
    from every comparator) so a same-vendor render can echo the device's
    own release rather than relabelling it with a constant (#297).
    """
    m = _VERSION_RE.search(raw)
    return m.group(1) if m else ""


def _parse_routing_instances(raw: str) -> list[CanonicalRoutingInstance]:
    """Extract column-0 ``ip vrf <name>`` declarations.

    ``ip vrf default`` is excluded by :data:`_VRF_DECL_RE` — OS10 states
    the global RIB as an explicit stanza (it is one of the markers that
    identifies an OS10 config at all), but it is not a VRF and must not
    become a routing-instance record.

    The per-interface ``ip vrf forwarding <name>`` bind is harvested by
    :func:`_parse_interfaces` onto ``CanonicalInterface.vrf``; it never
    materialises an instance here, so a config that binds a port to a VRF
    it never declared cannot conjure a phantom routing-instance.
    """
    seen: set[str] = set()
    instances: list[CanonicalRoutingInstance] = []
    for m in _VRF_DECL_RE.finditer(raw):
        name = m.group(1)
        if name in seen:
            continue
        seen.add(name)
        instances.append(CanonicalRoutingInstance(name=name))
    return instances


def _rows_of_ports_under_a_vrf(raw: str) -> list[str]:
    """The row for the ``interface`` lines under ``ip vrf <name>``, or none.

    By Dell's steps ``interface management`` there puts the management port
    in VRF ``management`` (read as a search excerpt; no page or config found
    shows the line as the switch prints it).  It is not read, so an output
    has the port, and its address, in one routing table with the front
    ports: the row holds the job.
    """
    count = 0
    in_a_vrf = False
    for line in ticked(raw.splitlines()):
        if line[:1].isspace():
            count += in_a_vrf and [w.lower() for w in line.split(None, 1)[:1]] == ["interface"]
        elif line:
            in_a_vrf = _VRF_DECL_RE.match(line) is not None
    if not count:
        return []
    return [row_that_holds_the_job(
        f"ip vrf interface: {count} line(s) that put an interface in a VRF from "
        "the VRF's side (`interface management` under `ip vrf management`) are "
        "not read -- check which VRF the interface is in in the output",
    )]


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
    """The tag of ``encapsulation dot1q <VLAN-ID>``, read whole: one
    VLAN id, 1 to 4094, and nothing after it, else ``None``.

    Dell's OS10 guides document no such statement (see the module
    docstring); the form is the one IOS-XE, NX-OS and AOS-CX give a
    sub-interface of one tag, and nothing else is read as a tag the
    tree holds.
    """
    words = statement.split()
    if len(words) != 3:
        return None
    vid = a_tag(words[2])
    return None if vid is None else (vid, None)


def _is_a_sub_interface(name: str) -> bool:
    """Whether *name* is ``<port>.<n>``, the part before the dot a name
    the classifier reads as a port, a breakout lane or a LAG
    (``ethernet1/1/1.54``, ``port-channel10.20``).  A tag statement is
    read onto such a name only."""
    port, dot, unit = name.rpartition(".")
    return (
        bool(dot) and unit.isascii() and unit.isdigit()
        and _port_names.classify_port_name(port).kind
        in ("physical", "breakout", "lag")
    )


def _on_tag_line(current: dict, line: str) -> bool:
    """Read *line* of the stanza *current* if it is a tag statement,
    and say whether it was one.

    The tag of a sub-interface is its ``dot1q_vlan``.  A statement that
    is not read whole has taken its stanza out already
    (``without_unread_tags``), and one in a stanza that is no
    sub-interface of a port is not read onto it.
    """
    statement = line.strip()
    if not _is_tag_statement(statement):
        return False
    tags = _tag_read(statement)
    if tags is not None and _is_a_sub_interface(current["name"]):
        current["dot1q_vlan"] = tags[0]
    return True


def _new_iface_scratch(name: str) -> dict:
    """Fresh per-interface parse-time scratch dict.

    Single source of truth for the field set so the stanza-open site and
    the build step cannot drift apart.
    """
    return {
        "name": name,
        "description": "",
        "enabled": True,
        "type": _infer_type(name),
        "mtu": None,
        "ipv4": [],
        "ipv6": [],
        "vrf": "",
        "switchport_mode": None,
        # Raw ``switchport access vlan <N>`` value.  Resolved to EITHER
        # access_vlan or trunk_native_vlan at build time — see
        # _build_canonical_interface.
        "access_vlan_raw": None,
        "lag_member_of": None,
        # The 802.1Q tag of a sub-interface (``encapsulation dot1q``).
        "dot1q_vlan": None,
        # VRRP (Phase 3b): {gid: {virtual_ips, priority, preempt,
        # interval}}.
        "vrrp_groups": {},
        "_vrrp_gid": None,   # active group while inside a vrrp-group block
        # The indent of the ``vrrp-group`` or ``vrrp-ipv6-group`` line
        # whose block is open; ``None`` where none is.
        "_vrrp_indent": None,
    }


def _vrrp_interval(words: list[str]) -> int | None:
    """The seconds of ``advertise-interval <seconds>`` (1 to 255) or
    ``advertise-interval centisecs <n>``, from the *words* after the
    command; ``None`` where they are no whole number of seconds, which is
    what the tree holds."""
    if len(words) == 1:
        seconds = group_number(words[0])
    elif len(words) == 2 and words[0].lower() == "centisecs":
        hundredths = group_number(words[1])
        seconds = None if hundredths is None or hundredths % 100 else hundredths // 100
    else:
        return None
    return seconds if seconds and seconds <= 255 else None


def _vrrp_version_held(raw: str, interfaces: list[CanonicalInterface]) -> list[str]:
    """Hold the VRRP version the switch is set to on each VRRP group of
    *interfaces*, in place, and give the row for a ``vrrp version`` line
    that no group holds.

    OS10 sets the version for the whole switch (``vrrp version 2|3``),
    and the tree holds it on each group (``vrrp_version``), so that a
    target writes it where it can.  The last line that states 2 or 3 is
    the one held, as a later line replaces an earlier one typed at the
    switch.  A ``vrrp version`` line is in no output where the config
    has no VRRP group to hold it, or where it states no version OS10
    takes: the row ``vrrp version`` says so, as it said of every such
    line up to 0.8.2.

    Args:
        raw: The text the readers are given.
        interfaces: The interfaces of the config, their groups made.

    Returns:
        ``["vrrp version"]`` where a line of it is not held, else ``[]``.
    """
    if _VRRP_VERSION_RE.search(raw) is None:
        return []
    version = None
    for m in ticked(_VRRP_VERSION_VALUE_RE.finditer(raw)):
        version = int(m.group(1))
    groups = [group for iface in interfaces for group in iface.vrrp_groups]
    if version is None or not groups:
        return ["vrrp version"]
    for group in groups:
        group.vrrp_version = version
    return []


def _on_vrrp_line(current: dict, line: str, unread: Unread) -> bool:
    """Read *line* of the stanza *current* if it is of a VRRP group, and
    say whether it was one.

    Tracked by scratch state, and by depth only where depth says it: the
    sub-command indent is not stable across the corpus, and four inputs
    print a group's ``virtual-address`` at the indent of its
    ``vrrp-group`` line.  A statement of the group that is not read
    leaves the group open and has a row.  Up to 0.8.2 it closed the group
    with nothing said, and what the group states after it was read by
    nobody: the priority after a ``track`` line, for one, so that the
    group had priority 100.

    A line indented deeper than the line that opened the block is the
    block's, whatever its word, and is never handed back to the
    interface's readers.  Up to 0.8.2 a word the group does not take
    closed it, and the interface read the line: a ``shutdown`` indented
    under a group shut the port on every target, a ``description`` there
    was the interface's, and every line under a ``vrrp-ipv6-group`` went
    to the interface.  Whether OS10's VRRP mode takes ``shutdown`` is not
    established; a running-config prints only lines the device took, so
    a group with ``shutdown`` under it is read as not in force, and is
    left out and said (:func:`_parse_interfaces`): a live gateway on the
    target would be the worse error.  ``no shutdown`` there and any other
    word have a row, and the group stays open.  A line at the indent of
    the block's own line, or shallower, that is not one of the group's
    words closes the block and is the interface's, as before.

    Args:
        current: The scratch of the interface.
        line: A line of its stanza.
        unread: The statements that are not read, for the rows of the
            whole config.  A row shows no value: a key is one.
    """
    words = line.split()
    word = words[0].lower() if words else "!"
    # As the readers count it: any white space is indentation.
    indent = len(line) - len(line.lstrip())
    if word == "vrrp-group" and len(words) == 2:
        current["_vrrp_indent"] = indent
        current["_vrrp_gid"] = gid = group_number(words[1])
        if gid is None:
            unread.add(current["name"], [("a group number above 4095", None)])
        else:
            # OS10 preempts by default, so only ``no preempt`` is printed.
            current["vrrp_groups"].setdefault(
                gid, {"virtual_ips": [], "priority": 100, "preempt": True, "interval": 1},
            )
        return True
    if word == "vrrp-ipv6-group":
        # A group of its own, with statements of the same names.
        current["_vrrp_indent"] = indent
        current["_vrrp_gid"] = None
        unread.add(current["name"], [("ipv6 group", group_number(words[-1]))])
        return True
    block = current["_vrrp_indent"]
    if block is None:
        return False
    deeper = indent > block
    gid = current["_vrrp_gid"]
    if gid is None:
        # An IPv6 group, or a group whose number is not read: what is
        # indented under it is said by the block's own row.
        if deeper:
            return True
        current["_vrrp_indent"] = None
        return False
    if word.startswith("!"):
        return True
    stated = word != "no" or len(words) == 1
    if not stated:
        word = words[1].lower()
    if word not in _VRRP_STATEMENTS:
        if not deeper:
            current["_vrrp_gid"] = current["_vrrp_indent"] = None
            return False
        if word == "shutdown" and len(words) == (1 if stated else 2):
            if stated:
                current["vrrp_groups"][gid]["shutdown"] = True
            else:
                unread.add(current["name"], [("no shutdown", gid)])
            return True
        unread.add(current["name"], [("another statement", gid)])
        return True
    group, rest = current["vrrp_groups"][gid], words[1:]
    if word == "preempt" and len(words) == (1 if stated else 2):
        group["preempt"] = stated
        return True
    if stated and word == "virtual-address":
        # Up to TEN addresses on one line (10.5.2 User Guide).
        group["virtual_ips"].extend(rest)
        return True
    if stated and word == "priority" and len(rest) == 1:
        priority = group_number(rest[0])
        if priority is not None:
            group["priority"] = priority
            return True
    interval = _vrrp_interval(rest) if stated and word == "advertise-interval" else None
    if interval is not None:
        group["interval"] = interval
        return True
    known = stated and word != "preempt"
    unread.add(
        current["name"],
        [(word.removesuffix("-type") if known else "another statement", gid)],
    )
    return True


def _parse_interfaces(raw: str) -> tuple[list[CanonicalInterface], list[str]]:
    """Extract ``interface <name>`` stanzas from OS10 config text.

    Per interface: description, admin state, mtu, IPv4 / IPv6 (CIDR), VRF
    bind, L2 switchport state, ``channel-group`` LAG membership and VRRP
    groups.

    Returns:
        The interfaces, and the rows of ``dropped_tier3_sections`` for the
        statements of their VRRP groups that are not read, and for each
        group with a ``shutdown`` indented under it, which is left out
        (:func:`_on_vrrp_line`), and for each IPv6 address the switch
        makes itself (:mod:`.._made_addresses`), and each interface with
        two IPv6 clients (:mod:`.._ipv6_clients`).
    """
    vrrp_unread = Unread("vrrp")
    stated = AddressLines()
    # ``("disabled-vrrp", path)`` for each group that is left out.
    vrrp_left_out: list[tuple[str, tuple[str, ...]]] = []
    # What each interface states about its trunk, by the name its
    # header writes: a stanza can be met twice, and the list is the
    # interface's.
    trunks = TrunksByName("dell_os10")
    # Up or shut is the interface's too, whichever stanza says it.
    states = UpOrDown()

    def _open(m: re.Match[str]) -> dict:
        scratch = _new_iface_scratch(_iface_name(m))
        # Which interface the stanza is of, for ``trunks``: its header
        # line, not the name read from it.
        scratch["trunk_key"] = trunks.key(m.string)
        return scratch

    def _on_line(line: str, current: dict) -> None:
        if _on_vrrp_line(current, line, vrrp_unread):
            return
        if _on_tag_line(current, line) or stated.line(current["name"], line):
            return

        dm = _DESC_RE.match(line)
        if dm:
            # Operator-authored configs quote descriptions containing
            # spaces (``description "mgmt 10.0.1.0/24"``); device output
            # does not.  Strip symmetric quotes so the two dialects agree.
            current["description"] = dm.group(1).strip().strip('"')
            return

        if _NO_SHUTDOWN_RE.match(line):
            states.line(current["name"], up=True)
            return
        if _SHUTDOWN_RE.match(line):
            states.line(current["name"], up=False)
            return

        mm = _MTU_RE.match(line)
        if mm:
            current["mtu"] = int(mm.group(1))
            return

        if _IP_DHCP_RE.match(line):
            current["dhcp_client"] = True
            return

        if _on_an_address_line(line, current, stated):
            return

        vm = _VRF_FORWARDING_RE.match(line)
        if vm:
            current["vrf"] = vm.group(1)
            stated.vrf(current["name"], vm.group(1))
            return

        if trunks.layer_line(current["trunk_key"], line):
            # Routed port.  OS10 defaults physical / LAG ports to L2, so
            # the routed intent is stated explicitly: noted on the
            # record once the config has been read.  Not on a member of
            # a port channel, where OS10 prints the line whatever the
            # port channel is.
            return
        sm = _SWITCHPORT_MODE_RE.match(line)
        if sm:
            current["switchport_mode"] = sm.group(1).lower()
            trunks.mode_line(current["trunk_key"], current["switchport_mode"])
            return
        am = _SWITCHPORT_ACCESS_RE.match(line)
        if am:
            # Stash only — whether this is the access VLAN or the trunk
            # NATIVE VLAN depends on the stanza's final switchport mode,
            # which may be declared on a later line.
            current["access_vlan_raw"] = int(am.group(1))
            return
        if _NO_SWITCHPORT_ACCESS_RE.match(line):
            # Takes back what an access line above it stated: the
            # device applies each line as it meets it.  A trunk is
            # then left with no native VLAN, which is what this
            # codec's renderer writes the line for.
            current["access_vlan_raw"] = None
            return
        tam = _SWITCHPORT_TRUNK_ALLOWED_RE.match(line)
        if tam:
            current["switchport_mode"] = current["switchport_mode"] or "trunk"
            trunks.allowed_line(current["trunk_key"], tam.group(1).strip())
            return

        cgm = _CHANNEL_GROUP_RE.match(line)
        if cgm:
            current["lag_member_of"] = f"port-channel{int(cgm.group(1))}"
            return

    def _build(scratch: dict) -> CanonicalInterface:
        for gid, group in sorted(scratch["vrrp_groups"].items()):
            if group.get("shutdown"):
                vrrp_left_out.append((
                    "disabled-vrrp",
                    ("interface", scratch["name"], "vrrp-group", str(gid)),
                ))
        return trunks.made(scratch["trunk_key"], _build_canonical_interface(scratch))

    interfaces = scan_stanzas(
        raw.splitlines(),
        is_header=_IFACE_RE.match,
        open_scratch=_open,
        on_line=_on_line,
        build=_build,
        is_terminator=_column_zero_terminator,
        one_of=lambda m: one_interface(_iface_name(m)),
        place=("_vrrp_gid", "_vrrp_indent"),
    )
    # A trunk with no allowed line carries what the platform's trunk
    # carries by default: on OS10 its untagged (access) VLAN and no
    # tagged VLAN, which is the empty list.  A port that is not a
    # trunk and states no list has none to keep.  Nor has a routed
    # port (``no switchport``), whose switchport lines are set aside
    # and said.
    states.settle(interfaces)
    kept_lines = trunks.settle()
    # The allowed line names the tagged VLANs; the list of the tree
    # is what the trunk carries, so the access VLAN goes into it.
    for iface in interfaces:
        if iface.switchport_mode == "trunk":
            iface.trunk_allowed_vlans = trunk_list_read(
                _VENDOR, iface.trunk_allowed_vlans, iface.trunk_native_vlan,
            )
    return interfaces, [
        *rows_of_kept_switchport_lines(kept_lines),
        *vrrp_unread.rows(), *left_out_rows(vrrp_left_out), *stated.finish(interfaces),
    ]


def _on_an_address_line(line: str, current: dict, stated: AddressLines) -> bool:
    """Read *line* as the interface's IPv4 or IPv6 address, and give
    *stated* the words behind it (:meth:`.._address_lines.AddressLines.read`).

    An IPv6 address with a word that is not known is left out: the word
    can say that the address is not the one that is written.

    Returns:
        Whether it is an address line.
    """
    m = _IP_CIDR_RE.match(line)
    if m:
        tail = line[m.end():]
        stated.read(
            current["name"], " ".join(m.group(0).split()), tail,
            held=("secondary",), kept=True,
        )
        current["ipv4"].append({
            "ip": m.group(1),
            "prefix_length": int(m.group(2)),
            "is_secondary": "secondary" in tail.lower().split(),
        })
        return True
    m = _IPV6_CIDR_RE.match(line)
    if m is None:
        return False
    tail = line[m.end():]
    if stated.read(
        current["name"], " ".join(m.group(0).split()), tail, held=("link-local",),
    ):
        link_local = "link-local" in tail.lower().split() or _is_link_local_v6(m.group(1))
        current["ipv6"].append({
            "ip": m.group(1),
            "prefix_length": int(m.group(2)),
            "scope": "link-local" if link_local else "global",
        })
    return True


def _build_canonical_interface(raw: dict) -> CanonicalInterface:
    """Convert the parse-time scratch dict into a :class:`CanonicalInterface`.

    Resolves the ``switchport access vlan`` ambiguity here, once the whole
    stanza has been seen, so the outcome does not depend on the order the
    switchport lines appeared in:

    * mode ``trunk``  → the value is the NATIVE (untagged) VLAN, which
      :func:`_parse_interfaces` then adds to the trunk's list;
    * otherwise       → it is the access VLAN, and the port is an access
      port even if no explicit ``switchport mode access`` line was given
      (OS10 defaults a switched port to access).

    Mapping the trunk case to ``access_vlan`` would invert the port's L2
    semantics on every downstream codec — the class of defect #239 fixed
    for Junos.

    The record is made with no allowed list.  That list is the
    interface's, which another stanza of the same name can state, and
    :func:`_parse_interfaces` gives it when every stanza has been
    read (:class:`.._helpers.TrunksByName`).
    """
    mode = raw.get("switchport_mode")
    access_raw = raw.get("access_vlan_raw")
    access_vlan = None
    trunk_native = None
    if access_raw is not None:
        if mode == "trunk":
            trunk_native = access_raw
        else:
            access_vlan = access_raw
            mode = mode or "access"

    # VRRP groups (Phase 3b) → CanonicalVRRPGroup(mode="vrrp").  OS10 runs
    # real VRRP, so the canonical mode is the wire protocol, not a
    # normalisation.  Sorted by group id for deterministic ordering (the
    # round-trip invariant does not normalise vrrp_groups order).  A
    # group with a ``shutdown`` under it is not in force, and is left out
    # (its row is made by :func:`_parse_interfaces`).
    vrrp_groups = [
        CanonicalVRRPGroup(
            group_id=gid,
            mode="vrrp",
            virtual_ips=list(g.get("virtual_ips", [])),
            priority=g.get("priority", 100),
            preempt=g.get("preempt", True),
            advertisement_interval=g.get("interval", 1),
        )
        for gid, g in sorted(raw.get("vrrp_groups", {}).items())
        if not g.get("shutdown")
    ]

    return CanonicalInterface(
        name=raw["name"],
        description=raw.get("description", ""),
        enabled=raw.get("enabled", True),
        interface_type=raw.get("type", ""),
        # The link MTU is a frame size; the tree's MTU is the payload.
        # Copied as it stood, ``mtu 1522`` -- Dell's link MTU for an IP
        # MTU of 1500 on a tagged member -- was ``mtu 1522`` on IOS-XE,
        # a payload 22 bytes larger.
        mtu=(
            mtu_read("dell_os10", raw["mtu"])
            if raw.get("mtu") is not None and _port_names.mtu_is_a_frame(raw["name"])
            else raw.get("mtu")
        ),
        ipv4_addresses=[
            CanonicalIPv4Address(
                ip=a["ip"],
                prefix_length=a["prefix_length"],
                is_secondary=a.get("is_secondary", False),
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
        vrf=raw.get("vrf", ""),
        switchport_mode=mode,
        access_vlan=access_vlan,
        trunk_native_vlan=trunk_native,
        lag_member_of=raw.get("lag_member_of"),
        vrrp_groups=vrrp_groups,
        dot1q_vlan=raw.get("dot1q_vlan"),
    )


def _lag_sort_key(name: str) -> tuple[int, int, str]:
    """Total-order sort key grouping ``port-channel<N>`` numerically."""
    m = re.match(r"^port-channel(\d+)$", name, re.IGNORECASE)
    return (0, int(m.group(1)), name) if m else (1, 0, name)


def _parse_lags(raw: str) -> list[CanonicalLAG]:
    """Build :class:`CanonicalLAG` records from OS10 config.

    Two signals, either sufficient:

    * an ``interface port-channel<N>`` stanza declares the LAG exists;
    * a ``channel-group <N> mode <m>`` line under a physical port declares
      that port a member of ``port-channel<N>``.

    Mode is the first member's mode; an empty LAG keeps
    :attr:`CanonicalLAG.mode`'s default.
    """
    members_by_lag: dict[str, list[str]] = {}
    once = Uniques()
    mode_by_lag: dict[str, str] = {}
    declared: set[str] = set()
    current_iface: str | None = None

    def _note_header(name: str) -> None:
        m = re.match(r"^port-channel(\d+)$", name, re.IGNORECASE)
        if m:
            declared.add(f"port-channel{int(m.group(1))}")

    for line in ticked(raw.splitlines()):
        hm = _IFACE_RE.match(line)
        if hm:
            current_iface = _iface_name(hm)
            _note_header(current_iface)
            continue
        if current_iface is None:
            continue
        if _column_zero_terminator(line):
            current_iface = None
            continue
        cgm = _CHANNEL_GROUP_RE.match(line)
        if cgm:
            lag_name = f"port-channel{int(cgm.group(1))}"
            mode = _OS10_LAG_MODE_MAP.get(cgm.group(2).lower(), "active")
            members = members_by_lag.setdefault(lag_name, [])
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


def _is_address(word: str) -> bool:
    """Whether *word* is an IPv4 or an IPv6 address."""
    try:
        ipaddress.ip_address(word)
    except ValueError:
        return False
    return True


def _split_nexthop(rest: str) -> tuple[str, str, int] | None:
    """Split a static route's next-hop tail into ``(gateway, interface, metric)``.

    Dell gives the next hop of ``ip route`` (SmartFabric OS10 User
    Guide, "Configure static routing") as an address, ``interface``
    and an interface's type and number, or both, the address first,
    then the route's preference (1 to 255)::

        10.1.1.2                          → gateway
        10.1.1.2 200                      → gateway + distance
        interface vlan 12                 → interface vlan12
        interface ethernet 1/1/5 200      → interface ethernet1/1/5 + distance
        10.1.1.2 interface vlan 12        → gateway + interface vlan12
        interface null 0                  → the route that discards

    The type and its number written apart are one name, the one the
    header ``interface vlan 12`` makes (:func:`_interface_name`), so
    that the route goes out an interface of the tree; joined
    (``interface vlan12``) they are the same name.  Up to 0.8.2 the
    keyword was kept in the name and the type's number taken for the
    distance: ``interface vlan 10`` was a route out of ``interface
    vlan`` at distance 10, and with an address before it the address
    was in the name too.

    The forms this module's renderer wrote up to 0.8.2 are read as
    well: an interface with no keyword (``ethernet1/1/1``, ``ethernet
    1/1/1``) and an interface before its address (``ethernet1/1/1
    10.1.1.1``).  So is ``management route``'s own next hop, a word
    (``managementethernet``) with no keyword.

    ``interface null 0`` is Dell's form for a route that drops what it
    matches (:data:`_DISCARD_NEXT_HOP_RE`), read as the tree's route
    out of :data:`~netcanon.migration.canonical.intent.DISCARD_HOP`.

    Returns:
        The next hop, or ``None`` for a tail that is no next hop the
        parser reads: no address and no interface, an ``interface``
        keyword or a word that is no address with no number to it, a null interface beside an
        address, a distance that is no number of the switch's, or a
        word after the distance.  Such a route is left out and counted
        in a row (:func:`_parse_static_routes`), never read in part.
    """
    null = _DISCARD_NEXT_HOP_RE.fullmatch(rest)
    if null:
        distance = null.group("distance")
        return "", DISCARD_HOP, int(distance) if distance else 0
    words = rest.split()
    gateway = ""
    if words and _is_address(words[0]):
        gateway = words.pop(0)
    keyword = bool(words) and words[0].lower() == "interface"
    if keyword:
        words.pop(0)
    interface = ""
    # After an address, an interface is named only by the keyword:
    # neither Dell's form nor this codec's old one writes a bare name
    # there.
    if words and (keyword or not gateway) and not _ROUTE_DISTANCE_RE.fullmatch(words[0]):
        first = words.pop(0)
        second = words[0] if words else None
        if second is not None and spaced_port_name(first, second) != first:
            words.pop(0)
        else:
            second = None
        interface = _interface_name(first, second)
    # A word with no number in it is no interface's name, but for the
    # management route's own.
    if (keyword or interface.lower() not in ("", "managementethernet")) and not any(
        c.isdigit() for c in interface
    ):
        return None
    if interface and not gateway and words and _is_address(words[0]):
        gateway = words.pop(0)
    metric = 0
    if words and _ROUTE_DISTANCE_RE.fullmatch(words[0]):
        metric = int(words.pop(0))
    if words or not (gateway or interface) or (gateway and is_discard_hop(interface)):
        return None
    return gateway, interface, metric


def _parse_static_routes(raw: str) -> tuple[list[CanonicalStaticRoute], list[str]]:
    """Extract ``ip route`` / ``ipv6 route`` / ``management route`` lines.

    ``management route`` is harvested with ``vrf="management"`` rather
    than as a global route — see the module docstring.  ``ip route``
    accepts both the dominant CIDR form and the legacy dotted-mask form
    the OS10 manual documents (10.5.2 User Guide L15622); no capture in
    the corpus exercises the dotted-mask form, so it is covered by a
    synthetic unit test instead.

    Returns:
        The routes, and the row for the route lines that are not read
        (:func:`unread_routes_row`; none where every line is): no
        pattern takes the line, or :func:`_split_nexthop` does not read
        what follows the destination.  Such a line is left out whole:
        read in part, its words were an interface's name.  The route is
        in force on the switch, so the row holds the job.
    """
    routes: list[CanonicalStaticRoute] = []
    not_read: dict[str, str] = {}
    for line in ticked(raw.splitlines()):
        m6 = _IPV6_ROUTE_RE.match(line)
        mm = None if m6 else _MGMT_ROUTE_RE.match(line)
        m4 = None if m6 or mm else _IP_ROUTE_RE.match(line)
        if m6:
            destination, vrf, rest = m6.group("dest"), m6.group("vrf") or "", m6.group("rest")
        elif mm:
            destination = f"{mm.group('dest')}/{mm.group('plen')}"
            vrf, rest = _MANAGEMENT_VRF, mm.group("rest")
        elif m4:
            plen = m4.group("plen")
            if plen is None:
                # Legacy dotted-mask form.  A malformed / non-contiguous mask
                # raises ParseError naming this codec (shared helper).
                plen = _mask_to_prefix(m4.group("mask"), vendor=_VENDOR)
            destination = f"{m4.group('dest')}/{int(plen)}"
            vrf, rest = m4.group("vrf") or "", m4.group("rest")
        else:
            in_vrf = vrf_of_a_route(line)
            if in_vrf is not None:
                not_read[line.strip()] = in_vrf
            continue
        next_hop = _split_nexthop(rest)
        if next_hop is None:
            not_read[line.strip()] = vrf
            continue
        gateway, iface, metric = next_hop
        routes.append(CanonicalStaticRoute(
            destination=destination,
            gateway=gateway,
            interface=iface,
            metric=metric,
            vrf=vrf,
        ))
    if not not_read:
        return routes, []
    return routes, [unread_routes_row(
        "ip route", len(not_read), dict.fromkeys(not_read.values()),
        "its destination, its next hop or a word after it",
    )]


def _parse_local_users(raw: str) -> list[CanonicalLocalUser]:
    """Extract ``username ... role ...`` lines.

    OS10 carries a REAL numeric privilege (``priv-lvl 0-15``) alongside the
    named role, unlike NX-OS which has only the role — so the canonical
    privilege level is read directly when stated.  When it is omitted (2 of
    the 8 real lines), it is the one the switch gives the role
    (:data:`_OS10_ADMIN_ROLES`).  Up to 0.8.1 a ``netadmin`` with none was
    read at 1, and written back to OS10 as ``role netadmin priv-lvl 1``.

    ``system-user linuxadmin`` is deliberately NOT modelled here.  It is the
    switch's underlying Linux shell account, not a NOS login, and there is
    no canonical field that would distinguish it on render — emitting it
    back as a plain ``username`` would silently convert a shell account into
    a NOS operator.  Its drop is surfaced through
    ``dropped_tier3_sections`` instead (the label is the bare keyword, so no
    hash reaches the banner).
    """
    users: list[CanonicalLocalUser] = []
    seen: set[str] = set()
    for line in ticked(raw.splitlines()):
        m = _USERNAME_RE.match(line)
        if not m:
            continue
        name, secret, role, priv = m.groups()
        if name in seen:
            continue
        seen.add(name)
        users.append(CanonicalLocalUser(
            name=name,
            hashed_password=secret or "",
            role=role,
            privilege_level=(
                int(priv) if priv
                else (15 if role.lower() in _OS10_ADMIN_ROLES else 1)
            ),
        ))
    return users


def _parse_snmp(raw: str) -> tuple[CanonicalSNMP | None, list[str]]:
    """Extract SNMP config (v2c communities + v3 USM users).

    Every ``snmp-server community`` line is read, one record a string,
    with its access; a community whose line names an ACL, or that
    states no access (which OS10 requires), is left out and counted in
    a row (:class:`.._helpers.Communities`).  So is an SNMPv3 user whose
    group restricts it to a view, or whose line names an ACL
    (:class:`.._helpers.V3Groups`).

    Returns:
        The SNMP record, or ``None`` when the config carries no
        ``snmp-server`` line, so the tree does not gain an empty stub;
        and the rows for the communities and users left out.

    ⚠️ The per-line ``localized`` keyword is recorded into ``auth_kind`` /
    ``priv_kind`` rather than inferred from the value.  One keyword governs
    the whole line, so it applies to both keys the user carries.

    Note on corpus coverage: the 14 OS10 captures held contain exactly one
    ``snmp-server user`` line, and it carries NO ``localized`` marker — so
    the marked branch is attested by Dell's manual (L9085) and covered
    synthetically, not by a real capture.  ``snmp-server community`` appears
    in no capture at all and is likewise manual-attested.
    """
    communities = Communities(default=None)
    for m in ticked(_SNMP_COMMUNITY_RE.finditer(raw)):
        words = m.group(2).split()
        access, why = community_access(words, _COMMUNITY_RO, _COMMUNITY_RW)
        communities.state(m.group(1), access, why, by=held_by(words))
    rows = communities.rows("snmp-server community")
    read = communities.read()
    location_m = _SNMP_LOCATION_RE.search(raw)
    contact_m = _SNMP_CONTACT_RE.search(raw)
    hosts = [
        host for host in (
            host_line_trap_host(address, rest)
            for address, rest in ticked(_SNMP_HOST_RE.findall(raw))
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

    # A user whose line names an ACL is left out (below).
    with_an_acl: set[str] = set()
    for m in v3_matches:
        name, group, _model, auth_p, auth_pw, priv_p, priv_pw, marker, acl = m.groups()
        if acl:
            with_an_acl.add(name)
        kind = LOCALISED if marker else PLAINTEXT
        snmp.v3_users.append(CanonicalSNMPv3User(
            name=name,
            group=group or "",
            auth_protocol=(auth_p or "").lower(),
            auth_passphrase=auth_pw or "",
            auth_kind=kind,
            priv_protocol=(priv_p or "").lower(),
            priv_passphrase=priv_pw or "",
            priv_kind=kind,
        ))
    rows += v3_groups_of(raw).keep(snmp, "snmp-server user", with_an_acl)
    if not (read or location_m or contact_m or snmp.trap_hosts or snmp.v3_users):
        return None, rows
    return snmp, rows


def _parse_management_plane(raw: str, intent: CanonicalIntent) -> None:
    """Read the domain, the resolvers, the NTP servers and the syslog
    servers from their bare forms (:func:`_domain_name_of` and the
    readers beside it), each server once and in the order its lines
    come.  A printout holds one ``ip domain-name``; of two, the last is
    kept, and which one a switch keeps is not established.  Mutates
    *intent* in place.

    ``ntp enable vrf <name>`` puts the client in a VRF, and the tree has
    none for a server: read past it, a management VRF's servers were
    written in the global table on every target.  They are left out, and a
    row counts them."""
    once = Uniques()
    ntp_vrf = _DEFAULT_VRF
    for line in ticked(raw.splitlines()):
        if domain := _domain_name_of(line):
            intent.domain = domain
        elif servers := _name_servers_of(line):
            for server in servers:
                once.add(intent.dns_servers, server)
        elif server := _ntp_server_of(line):
            once.add(intent.ntp_servers, server)
        elif server := _logging_server_of(line):
            once.add(intent.syslog_servers, server)
        elif client := _NTP_ENABLE_VRF_RE.match(line):
            ntp_vrf = client.group(1)
    if ntp_vrf.lower() != _DEFAULT_VRF:
        intent.dropped_tier3_sections += server_elsewhere_rows(
            "ntp server", len(intent.ntp_servers), "ntp enable vrf <name>",
        )
        intent.ntp_servers = []


def _synthesize_vlans_from_svis(intent: CanonicalIntent) -> None:
    """Derive VLAN records from ``interface vlan<N>`` SVIs.

    OS10 declares no top-level ``vlan <id>`` stanza (measured: 0 across
    the corpus), so an SVI is the only place a VLAN's identity and its L3
    config are stated.  The SVI's description becomes the VLAN name —
    that is the only human label OS10 carries for a VLAN — and its IPv4
    addresses are mirrored onto the VLAN record so VLAN-centric target
    codecs can render the SVI.  Where the config holds an SVI's stanza
    more than once, OS10 applies them in turn: the name is the last
    description one of them states.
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
        if iface.description:
            existing.name = iface.description
        for addr in iface.ipv4_addresses:
            once.add(existing.ipv4_addresses, addr, address_key)
